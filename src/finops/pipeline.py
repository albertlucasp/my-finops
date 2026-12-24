"""Orchestration: the incremental, idempotent ingest loop.

    watermark -> Gmail query -> fetch new messages -> parse -> upsert -> advance watermark

Key ideas (each explained in the README):

1. Watermark. ops.ingestion_state remembers the newest email time we have
   fully processed. Each run asks Gmail only for mail after that point, so
   a daily run touches a handful of emails, not your whole inbox.

2. Overlap (lookback). We query from `watermark - lookback_days`, not from
   the watermark itself. Gmail's `after:` filter is coarse and emails can
   arrive late, so a small overlap guarantees nothing slips through the gap.

3. Idempotency. The overlap means we see some emails twice. That is safe
   because every write is an upsert keyed on Gmail's message id. Together:
   at-least-once delivery + idempotent writes = effectively exactly-once.

4. Advance last. The watermark moves only after every message in the run
   is stored. If the run crashes halfway, the next run starts from the old
   watermark and simply redoes the work (idempotency makes that harmless).

Two ways in, one way of storing:

- run_ingest: the batch path. Searches Gmail by sender and date. Runs daily
  as a safety net, and on its own if push isn't set up.
- run_push_sync: the near-real-time path. Called for every Gmail push
  notification, reads Gmail's change history instead of searching.

Both hand each email to _load_one, so a transaction looks the same however
it arrived, and both take the same lock so they never move a watermark at
the same time.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta

from finops.config import PipelineSettings
from finops.db import Repository, SyncRepository
from finops.gmail_client import HistoryExpiredError, MailSource, MessageGoneError, PushMailSource
from finops.models import EmailMessage
from finops.parsers import PARSER_VERSION, parse_message

log = logging.getLogger(__name__)

SOURCE = "gmail"


def build_query(senders: tuple[str, ...], since: datetime) -> str:
    """Gmail search string. `after:` accepts a Unix timestamp in seconds."""
    from_clause = " OR ".join(senders)
    return f"from:({from_clause}) after:{int(since.timestamp())}"


def compute_since(
    watermark: datetime | None, settings: PipelineSettings, now: datetime
) -> datetime:
    if watermark is None:
        return now - timedelta(days=settings.initial_backfill_days)
    return watermark - timedelta(days=settings.lookback_days)


def run_ingest(
    mail: MailSource,
    repo: Repository,
    settings: PipelineSettings,
    now: datetime | None = None,
    reprocess_known: bool = False,
) -> Counter:
    """Run one incremental ingest. Returns counts per outcome."""
    now = now or datetime.now(UTC)
    since = compute_since(repo.get_watermark(SOURCE), settings, now)
    query = build_query(settings.senders, since)
    run_id = repo.start_run("ingest", query)
    stats: Counter = Counter()
    log.info("Gmail query: %s", query)

    try:
        ids = list(dict.fromkeys(mail.list_message_ids(query)))  # dedupe, keep order
        stats["seen"] = len(ids)
        # Skip the Gmail fetch for emails already stored (the overlap window).
        # This is an optimisation only; correctness comes from the upserts.
        known = set() if reprocess_known else repo.known_message_ids(ids)
        todo = [i for i in ids if i not in known]
        stats["new"] = len(todo)

        newest: EmailMessage | None = None
        for message_id in todo:
            msg = _load_one(mail, repo, message_id, stats)
            if newest is None or msg.internal_ts > newest.internal_ts:
                newest = msg

        # Advance only after everything above is stored.
        if newest is not None:
            repo.set_watermark(SOURCE, newest.internal_ts, newest.message_id)
        repo.finish_run(run_id, "succeeded", dict(stats), None)
    except Exception as exc:
        repo.finish_run(run_id, "failed", dict(stats), repr(exc)[:2000])
        raise
    log.info("Ingest finished: %s", dict(stats))
    return stats


def _load_one(mail: MailSource, repo: Repository, message_id: str, stats: Counter) -> EmailMessage:
    """Fetch, parse and store one email. Shared by the batch and push paths,
    so both produce exactly the same rows."""
    msg = mail.get_message(message_id)
    outcome = parse_message(msg)
    repo.save_message(msg, outcome.status, outcome.note, PARSER_VERSION, outcome.transaction)
    stats[outcome.status] += 1
    if outcome.status in ("failed", "unsupported"):
        # The note can quote a value from the email (e.g. an unreadable amount),
        # so it stays in raw.gmail_messages.parse_note and out of the logs.
        log.warning("%s %s (%s); see raw.gmail_messages.parse_note", outcome.status,
                    message_id, msg.subject)  # fmt: skip
    return msg


def run_push_sync(
    mail: PushMailSource,
    repo: SyncRepository,
    settings: PipelineSettings,
    notified_history_id: int,
    now: datetime | None = None,
) -> Counter:
    """Handle one Gmail push notification ("the mailbox is now at historyId N").

        lock -> history since last processed id -> keep bank senders -> parse -> upsert
             -> advance history id (and the time watermark) -> unlock

    The notification carries no message content, only a change counter, so
    it's treated as a doorbell: it says *when* to look, Gmail's history API
    says *what* arrived. That makes the handler safe to call any number of
    times, in any order: a duplicate or out-of-date notification finds
    nothing new and returns.
    """
    with repo.sync_lock():
        start = repo.get_history_id(SOURCE)
        if start is not None and notified_history_id <= start:
            return Counter(already_processed=1)

        if start is None:
            # First notification ever: there's no history id to start from, so
            # catch up by search instead and start counting from here.
            stats = run_ingest(mail, repo, settings, now=now)
            repo.set_history_id(SOURCE, notified_history_id)
            stats["fallback_search"] = 1
            return stats

        run_id = repo.start_run("push", f"history since {start}")
        stats: Counter = Counter()
        try:
            try:
                ids, latest = mail.added_message_ids(start)
            except HistoryExpiredError:
                # Push was down for over a week: history is gone, but search isn't.
                log.warning("Gmail history %s expired; falling back to search", start)
                repo.finish_run(run_id, "succeeded", {}, "history expired: used search")
                stats = run_ingest(mail, repo, settings, now=now)
                repo.set_history_id(SOURCE, notified_history_id)
                stats["fallback_search"] = 1
                return stats

            stats["seen"] = len(ids)
            known = repo.known_message_ids(ids)
            todo = [i for i in ids if i not in known]
            senders = {s.lower() for s in settings.senders}
            newest: EmailMessage | None = None
            for message_id in todo:
                try:
                    if mail.get_sender(message_id) not in senders:
                        stats["ignored"] += 1  # not a bank email; body never downloaded
                        continue
                    stats["new"] += 1
                    msg = _load_one(mail, repo, message_id, stats)
                except MessageGoneError:
                    stats["gone"] += 1  # deleted before we got to it
                    continue
                if newest is None or msg.internal_ts > newest.internal_ts:
                    newest = msg

            # Advance last, exactly like the batch path.
            if newest is not None:
                repo.set_watermark(SOURCE, newest.internal_ts, newest.message_id)
            repo.set_history_id(SOURCE, max(latest, notified_history_id))
            repo.finish_run(run_id, "succeeded", dict(stats), None)
        except Exception as exc:
            repo.finish_run(run_id, "failed", dict(stats), repr(exc)[:2000])
            raise
    log.info("Push sync finished: %s", dict(stats))
    return stats


def renew_watch(
    mail: PushMailSource, repo: SyncRepository, topic: str, label_ids: list[str]
) -> datetime:
    """(Re)start the Gmail watch and remember when it expires.

    The first time, the history id Gmail returns becomes the starting point.
    After that it's left alone (record_watch never moves it), so nothing that
    arrived between two renewals is skipped.
    """
    history_id, expiration = mail.watch(topic, label_ids)
    repo.record_watch(SOURCE, history_id, expiration, label_ids)
    return expiration


def run_reparse(repo: Repository, statuses: tuple[str, ...]) -> Counter:
    """Re-run the parsers over stored emails, without calling Gmail.

    Typical use: you fixed a parser, now turn yesterday's 'failed' rows into
    transactions:  finops reparse --status failed --status unsupported
    """
    run_id = repo.start_run("reparse", None)
    stats: Counter = Counter()
    try:
        for msg in repo.iter_stored_messages(statuses):
            outcome = parse_message(msg)
            repo.save_message(msg, outcome.status, outcome.note, PARSER_VERSION,
                              outcome.transaction)  # fmt: skip
            stats["seen"] += 1
            stats[outcome.status] += 1
        repo.finish_run(run_id, "succeeded", dict(stats), None)
    except Exception as exc:
        repo.finish_run(run_id, "failed", dict(stats), repr(exc)[:2000])
        raise
    return stats
