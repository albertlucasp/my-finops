"""End-to-end against a real Postgres (CI starts one as a service container).

Runs only when FINOPS_INTEGRATION=1, because it TRUNCATES the raw tables.
Never point it at your real Supabase database.

It deliberately leaves the synthetic data in place afterwards, so the CI
job can run `dbt build` on top of it and exercise every model and test.
"""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from finops.config import DbSettings, PipelineSettings
from finops.db import PostgresRepository, connect, load_manual_csv, migrate
from finops.pipeline import run_ingest
from tests.fakes import FakeMail
from tests.fixtures import emails as E

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("FINOPS_INTEGRATION") != "1",
                       reason="set FINOPS_INTEGRATION=1 and SUPABASE_DB_* to run"),
]  # fmt: skip

EXAMPLE_CSV = Path(__file__).resolve().parents[1] / "data" / "manual_transactions.example.csv"


@pytest.fixture(scope="module")
def conn():
    # Module scope: wipe once, then every test adds to the same tables, so the
    # data from all tests is still there for `dbt build` afterwards.
    with connect(DbSettings.from_env().conninfo()) as c:
        migrate(c)
        c.execute("truncate raw.bank_transactions, raw.gmail_messages, raw.manual_transactions,"
                  " ops.ingestion_state, ops.ingestion_runs")  # fmt: skip
        yield c


def test_ingest_twice_gives_identical_tables(conn):
    start = datetime(2026, 12, 1, tzinfo=UTC)
    msgs = [replace(m, internal_ts=start + timedelta(hours=i)) for i, m in enumerate(E.ALL)]
    mail, repo = FakeMail(msgs), PostgresRepository(conn)
    settings = PipelineSettings(initial_backfill_days=60)
    now = datetime(2026, 12, 15, tzinfo=UTC)

    run_ingest(mail, repo, settings, now=now)
    # Force a full re-write of every row: the strongest idempotency check.
    run_ingest(mail, repo, settings, now=now, reprocess_known=True)

    n_msgs = conn.execute("select count(*) from raw.gmail_messages").fetchone()[0]
    n_txns = conn.execute("select count(*) from raw.bank_transactions").fetchone()[0]
    assert n_msgs == len(msgs)
    assert n_txns == 13  # parsed emails only; skipped/unsupported have no row

    wm = conn.execute("select watermark_ts from ops.ingestion_state").fetchone()[0]
    assert wm == max(m.internal_ts for m in msgs)
    runs = conn.execute("select status from ops.ingestion_runs order by run_id").fetchall()
    assert [r[0] for r in runs] == ["succeeded", "succeeded"]


def test_manual_csv_import_is_idempotent(conn):
    n = load_manual_csv(conn, EXAMPLE_CSV)
    load_manual_csv(conn, EXAMPLE_CSV)
    assert conn.execute("select count(*) from raw.manual_transactions").fetchone()[0] == n
