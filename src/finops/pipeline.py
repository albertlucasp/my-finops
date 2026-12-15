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
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, datetime, timedelta

from finops.config import PipelineSettings
from finops.db import Repository
from finops.gmail_client import MailSource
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

        newest: tuple[datetime, str] | None = None
        for message_id in todo:
            msg = mail.get_message(message_id)
            outcome = parse_message(msg)
            repo.save_message(msg, outcome.status, outcome.note, PARSER_VERSION,
                              outcome.transaction)  # fmt: skip
            stats[outcome.status] += 1
            if outcome.status in ("failed", "unsupported"):
                log.warning("%s %s (%s): %s", outcome.status, message_id, msg.subject,
                            outcome.note)  # fmt: skip
            if newest is None or msg.internal_ts > newest[0]:
                newest = (msg.internal_ts, msg.message_id)

        # Advance only after everything above is stored.
        if newest is not None:
            repo.set_watermark(SOURCE, newest[0], newest[1])
        repo.finish_run(run_id, "succeeded", dict(stats), None)
    except Exception as exc:
        repo.finish_run(run_id, "failed", dict(stats), repr(exc)[:2000])
        raise
    log.info("Ingest finished: %s", dict(stats))
    return stats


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
