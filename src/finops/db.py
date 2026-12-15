"""All SQL the Python side runs lives here (the "repository" pattern).

The pipeline talks to a Repository object, never to SQL directly. That
keeps the orchestration logic readable and lets tests swap in an
in-memory fake.

Idempotency is enforced by the database, not by Python: every write is an
INSERT ... ON CONFLICT (primary key) DO UPDATE. Running the same email
through twice produces the same single row.
"""

from __future__ import annotations

import csv
import hashlib
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import psycopg
from psycopg.types.json import Jsonb

from finops.models import EmailMessage, ParsedTransaction

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "sql" / "migrations"


class Repository(Protocol):
    def get_watermark(self, source: str) -> datetime | None: ...
    def set_watermark(self, source: str, ts: datetime, message_id: str) -> None: ...
    def known_message_ids(self, ids: list[str]) -> set[str]: ...
    def save_message(
        self,
        msg: EmailMessage,
        parse_status: str,
        parse_note: str | None,
        parser_version: str,
        txn: ParsedTransaction | None,
    ) -> None: ...
    def iter_stored_messages(self, statuses: tuple[str, ...]) -> list[EmailMessage]: ...
    def start_run(self, command: str, gmail_query: str | None) -> int: ...
    def finish_run(
        self, run_id: int, status: str, stats: dict[str, int], error: str | None
    ) -> None: ...


def connect(conninfo: str) -> psycopg.Connection:
    # autocommit=True + explicit `with conn.transaction():` blocks is the
    # psycopg 3 recommended style: a read is never left holding an open
    # transaction, and every multi-statement write is visibly atomic.
    return psycopg.connect(conninfo, autocommit=True)


def migrate(conn: psycopg.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply sql/migrations/*.sql in name order, each once, tracked in ops.schema_migrations."""
    applied: list[str] = []
    with conn.transaction():
        conn.execute("create schema if not exists ops")
        conn.execute(
            """create table if not exists ops.schema_migrations (
                   version text primary key,
                   applied_at timestamptz not null default now())"""
        )
    done = {r[0] for r in conn.execute("select version from ops.schema_migrations").fetchall()}
    for path in sorted(migrations_dir.glob("*.sql")):
        if path.name in done:
            continue
        with conn.transaction():
            conn.execute(path.read_text())
            conn.execute("insert into ops.schema_migrations (version) values (%s)", (path.name,))
        applied.append(path.name)
    return applied


class PostgresRepository:
    def __init__(self, conn: psycopg.Connection) -> None:
        self.conn = conn

    # -- watermark ------------------------------------------------------
    def get_watermark(self, source: str) -> datetime | None:
        row = self.conn.execute(
            "select watermark_ts from ops.ingestion_state where source = %s", (source,)
        ).fetchone()
        return row[0] if row else None

    def set_watermark(self, source: str, ts: datetime, message_id: str) -> None:
        # GREATEST(): the watermark can only move forward, even if an older
        # message is (re)processed later. Monotonic state is easier to reason about.
        with self.conn.transaction():
            self.conn.execute(
                """insert into ops.ingestion_state (source, watermark_ts, last_message_id)
                   values (%s, %s, %s)
                   on conflict (source) do update set
                       watermark_ts = greatest(ops.ingestion_state.watermark_ts,
                                               excluded.watermark_ts),
                       last_message_id = case
                           when excluded.watermark_ts >= ops.ingestion_state.watermark_ts
                           then excluded.last_message_id
                           else ops.ingestion_state.last_message_id end,
                       updated_at = now()""",
                (source, ts, message_id),
            )

    # -- messages -------------------------------------------------------
    def known_message_ids(self, ids: list[str]) -> set[str]:
        if not ids:
            return set()
        rows = self.conn.execute(
            "select message_id from raw.gmail_messages where message_id = any(%s)", (ids,)
        ).fetchall()
        return {r[0] for r in rows}

    def save_message(
        self,
        msg: EmailMessage,
        parse_status: str,
        parse_note: str | None,
        parser_version: str,
        txn: ParsedTransaction | None,
    ) -> None:
        """Upsert the raw email and its parsed transaction in ONE database transaction.

        Both rows commit together or not at all, so raw.bank_transactions can
        never point at an email that isn't stored, and a crash mid-write
        leaves nothing half-done.
        """
        with self.conn.transaction():
            self.conn.execute(
                """insert into raw.gmail_messages (message_id, thread_id, internal_ts, sender,
                       subject, body_html, body_text, parse_status, parse_note, parser_version)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (message_id) do update set
                       parse_status = excluded.parse_status,
                       parse_note = excluded.parse_note,
                       parser_version = excluded.parser_version,
                       last_seen_at = now()""",
                (msg.message_id, msg.thread_id, msg.internal_ts, msg.sender, msg.subject,
                 msg.body_html, msg.body_text, parse_status, parse_note, parser_version),
            )  # fmt: skip
            if txn is None:
                # A re-parse can turn a previously parsed email into skipped
                # (e.g. after a bug fix); remove its stale transaction row.
                self.conn.execute(
                    "delete from raw.bank_transactions where message_id = %s", (msg.message_id,)
                )
                return
            self.conn.execute(
                """insert into raw.bank_transactions (message_id, source_bank, txn_type, status,
                       txn_ts, direction, amount, fee, counterparty, counterparty_detail,
                       reference_no, raw_fields, parser_version)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (message_id) do update set
                       source_bank = excluded.source_bank,
                       txn_type = excluded.txn_type,
                       status = excluded.status,
                       txn_ts = excluded.txn_ts,
                       direction = excluded.direction,
                       amount = excluded.amount,
                       fee = excluded.fee,
                       counterparty = excluded.counterparty,
                       counterparty_detail = excluded.counterparty_detail,
                       reference_no = excluded.reference_no,
                       raw_fields = excluded.raw_fields,
                       parser_version = excluded.parser_version,
                       loaded_at = now()""",
                (msg.message_id, txn.source_bank, txn.txn_type, txn.status, txn.txn_ts,
                 txn.direction, txn.amount, txn.fee, txn.counterparty, txn.counterparty_detail,
                 txn.reference_no, Jsonb(txn.raw_fields), parser_version),
            )  # fmt: skip

    def iter_stored_messages(self, statuses: tuple[str, ...]) -> list[EmailMessage]:
        rows = self.conn.execute(
            """select message_id, thread_id, internal_ts, sender, subject, body_html, body_text
               from raw.gmail_messages where parse_status = any(%s) order by internal_ts""",
            (list(statuses),),
        ).fetchall()
        return [EmailMessage(*r) for r in rows]

    # -- run log --------------------------------------------------------
    def start_run(self, command: str, gmail_query: str | None) -> int:
        with self.conn.transaction():
            row = self.conn.execute(
                """insert into ops.ingestion_runs (command, gmail_query)
                   values (%s, %s) returning run_id""",
                (command, gmail_query),
            ).fetchone()
        return int(row[0])

    def finish_run(
        self, run_id: int, status: str, stats: dict[str, int], error: str | None
    ) -> None:
        with self.conn.transaction():
            self.conn.execute(
                """update ops.ingestion_runs set finished_at = now(), status = %s,
                       messages_seen = %s, messages_new = %s, parsed = %s, skipped = %s,
                       unsupported = %s, failed = %s, error = %s
                   where run_id = %s""",
                (status, stats.get("seen", 0), stats.get("new", 0), stats.get("parsed", 0),
                 stats.get("skipped", 0), stats.get("unsupported", 0), stats.get("failed", 0),
                 error, run_id),
            )  # fmt: skip


# ---------------------------------------------------------------------------
# Manual entries (e-wallets, cash, banks that send no email)
# ---------------------------------------------------------------------------
MANUAL_COLUMNS = ("txn_date", "account", "direction", "amount", "counterparty", "category", "note")


def manual_row_id(row: dict[str, str]) -> str:
    """Deterministic id from the row's content, so importing the same CSV twice is a no-op.

    Two genuinely identical purchases on the same day (same amount, same shop,
    same note) would collide; give one of them a different note, or put your
    own value in a `manual_id` column, which always wins.
    """
    if row.get("manual_id"):
        return row["manual_id"].strip()
    basis = "|".join((row.get(c) or "").strip().lower() for c in MANUAL_COLUMNS)
    return "csv-" + hashlib.sha256(basis.encode()).hexdigest()[:16]


def load_manual_csv(conn: psycopg.Connection, path: Path) -> int:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    with conn.transaction():
        for row in rows:
            direction = row["direction"].strip().lower()
            if direction not in ("debit", "credit"):
                raise ValueError(f"direction must be debit or credit, got {row['direction']!r}")
            conn.execute(
                """insert into raw.manual_transactions (manual_id, txn_date, account, direction,
                       amount, counterparty, category, note)
                   values (%s, %s, %s, %s, %s, %s, %s, %s)
                   on conflict (manual_id) do update set
                       txn_date = excluded.txn_date, account = excluded.account,
                       direction = excluded.direction, amount = excluded.amount,
                       counterparty = excluded.counterparty, category = excluded.category,
                       note = excluded.note""",
                (manual_row_id(row), date.fromisoformat(row["txn_date"].strip()),
                 row["account"].strip().lower(), direction, Decimal(row["amount"].strip()),
                 (row.get("counterparty") or "").strip() or None,
                 (row.get("category") or "").strip() or None,
                 (row.get("note") or "").strip() or None),
            )  # fmt: skip
    return len(rows)
