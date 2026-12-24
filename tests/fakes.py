"""In-memory stand-ins for Gmail and Postgres, so pipeline logic is testable offline."""

from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import UTC, datetime

from finops.gmail_client import HistoryExpiredError, MessageGoneError
from finops.models import EmailMessage, ParsedTransaction


class FakeMail:
    """Honours the `after:<epoch>` part of a query, like Gmail does."""

    def __init__(self, messages: list[EmailMessage]) -> None:
        self.messages = {m.message_id: m for m in messages}
        self.fetched: list[str] = []
        self.queries: list[str] = []
        self.fail_on: str | None = None
        self.deleted: set[str] = set()

    def list_message_ids(self, query: str):
        self.queries.append(query)
        after = datetime.fromtimestamp(int(re.search(r"after:(\d+)", query).group(1)), tz=UTC)
        hits = [m for m in self.messages.values() if m.internal_ts > after]
        # Gmail returns newest first; the pipeline must not depend on order.
        return iter(m.message_id for m in sorted(hits, key=lambda m: m.internal_ts, reverse=True))

    def get_message(self, message_id: str) -> EmailMessage:
        if message_id == self.fail_on:
            raise ConnectionError("network dropped")
        if message_id in self.deleted:
            raise MessageGoneError(message_id)
        self.fetched.append(message_id)
        return self.messages[message_id]


class FakePushMail(FakeMail):
    """Adds Gmail's change history: each delivered message gets the next historyId."""

    def __init__(self, messages: list[EmailMessage] | None = None, start_history: int = 100):
        super().__init__([])
        self.history: list[tuple[int, str]] = []  # (history_id, message_id)
        self.history_id = start_history
        self.oldest_kept = 0  # history at or below this has "expired"
        self.sender_lookups: list[str] = []
        self.watches: list[tuple[str, list[str]]] = []
        for m in messages or []:
            self.deliver(m)

    def deliver(self, m: EmailMessage) -> int:
        """A new email lands in the mailbox; returns the historyId it created."""
        self.history_id += 1
        self.messages[m.message_id] = m
        self.history.append((self.history_id, m.message_id))
        return self.history_id

    def added_message_ids(self, start_history_id: int):
        if start_history_id < self.oldest_kept:
            raise HistoryExpiredError(str(start_history_id))
        ids = [mid for hid, mid in self.history if hid > start_history_id]
        return ids, self.history_id

    def get_sender(self, message_id: str) -> str:
        if message_id in self.deleted:
            raise MessageGoneError(message_id)
        self.sender_lookups.append(message_id)
        return self.messages[message_id].sender

    def watch(self, topic: str, label_ids: list[str]):
        self.watches.append((topic, label_ids))
        return self.history_id, datetime(2027, 1, 1, tzinfo=UTC)


class FakeRepo:
    def __init__(self) -> None:
        self.watermarks: dict[str, tuple[datetime, str]] = {}
        self.messages: dict[str, tuple[EmailMessage, str, str | None]] = {}
        self.transactions: dict[str, ParsedTransaction] = {}
        self.runs: list[dict] = []
        self.history_ids: dict[str, int] = {}
        self.watch_info: dict[str, tuple] = {}
        self.lock_depth = 0

    def get_watermark(self, source):
        wm = self.watermarks.get(source)
        return wm[0] if wm else None

    def set_watermark(self, source, ts, message_id):
        current = self.watermarks.get(source)
        if current is None or ts >= current[0]:
            self.watermarks[source] = (ts, message_id)

    def known_message_ids(self, ids):
        return {i for i in ids if i in self.messages}

    def save_message(self, msg, parse_status, parse_note, parser_version, txn):
        self.messages[msg.message_id] = (msg, parse_status, parse_note)
        if txn is None:
            self.transactions.pop(msg.message_id, None)
        else:
            self.transactions[msg.message_id] = txn

    def iter_stored_messages(self, statuses):
        return [m for m, s, _ in self.messages.values() if s in statuses]

    def start_run(self, command, gmail_query):
        self.runs.append({"command": command, "query": gmail_query, "status": "running"})
        return len(self.runs)

    def finish_run(self, run_id, status, stats, error):
        self.runs[run_id - 1].update(status=status, stats=stats, error=error)

    def get_history_id(self, source):
        return self.history_ids.get(source)

    def set_history_id(self, source, history_id):
        self.history_ids[source] = max(history_id, self.history_ids.get(source, history_id))

    def record_watch(self, source, history_id, expiration, label_ids):
        self.history_ids.setdefault(source, history_id)
        self.watch_info[source] = (expiration, label_ids)

    @contextmanager
    def sync_lock(self):
        self.lock_depth += 1
        try:
            yield
        finally:
            self.lock_depth -= 1
