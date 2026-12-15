"""In-memory stand-ins for Gmail and Postgres, so pipeline logic is testable offline."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from finops.models import EmailMessage, ParsedTransaction


class FakeMail:
    """Honours the `after:<epoch>` part of a query, like Gmail does."""

    def __init__(self, messages: list[EmailMessage]) -> None:
        self.messages = {m.message_id: m for m in messages}
        self.fetched: list[str] = []
        self.queries: list[str] = []
        self.fail_on: str | None = None

    def list_message_ids(self, query: str):
        self.queries.append(query)
        after = datetime.fromtimestamp(int(re.search(r"after:(\d+)", query).group(1)), tz=UTC)
        hits = [m for m in self.messages.values() if m.internal_ts > after]
        # Gmail returns newest first; the pipeline must not depend on order.
        return iter(m.message_id for m in sorted(hits, key=lambda m: m.internal_ts, reverse=True))

    def get_message(self, message_id: str) -> EmailMessage:
        if message_id == self.fail_on:
            raise ConnectionError("network dropped")
        self.fetched.append(message_id)
        return self.messages[message_id]


class FakeRepo:
    def __init__(self) -> None:
        self.watermarks: dict[str, tuple[datetime, str]] = {}
        self.messages: dict[str, tuple[EmailMessage, str, str | None]] = {}
        self.transactions: dict[str, ParsedTransaction] = {}
        self.runs: list[dict] = []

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
