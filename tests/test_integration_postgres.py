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
from finops.db import SYNC_LOCK_KEY, PostgresRepository, connect, load_manual_csv, migrate
from finops.pipeline import SOURCE, renew_watch, run_ingest, run_push_sync
from tests.fakes import FakeMail, FakePushMail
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
                  " ops.ingestion_state, ops.ingestion_runs, ops.gmail_sync_state")  # fmt: skip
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


def test_push_sync_against_postgres(conn):
    # A bank email arriving by push, after the batch tests above loaded theirs.
    repo = PostgresRepository(conn)
    mail = FakePushMail(start_history=5_000)
    renew_watch(mail, repo, "projects/p/topics/gmail", [])
    new = replace(E.ALL[0], message_id="push-1",
                  internal_ts=datetime(2026, 12, 14, tzinfo=UTC))  # fmt: skip
    hid = mail.deliver(new)

    stats = run_push_sync(mail, repo, PipelineSettings(), hid)
    again = run_push_sync(mail, repo, PipelineSettings(), hid)  # Pub/Sub redelivery

    assert stats["parsed"] == 1 and again["already_processed"] == 1
    assert repo.get_history_id(SOURCE) == hid
    row = conn.execute("select count(*) from raw.bank_transactions where message_id = 'push-1'")
    assert row.fetchone()[0] == 1
    last = conn.execute("select command, status from ops.ingestion_runs order by run_id desc")
    assert last.fetchone() == ("push", "succeeded")


def test_sync_lock_is_exclusive_across_connections(conn):
    repo = PostgresRepository(conn)
    with connect(DbSettings.from_env().conninfo()) as other, repo.sync_lock():
        got = other.execute("select pg_try_advisory_lock(%s)", (SYNC_LOCK_KEY,)).fetchone()[0]
        assert got is False  # a second process would have to wait
    with connect(DbSettings.from_env().conninfo()) as other:
        assert other.execute("select pg_try_advisory_lock(%s)", (SYNC_LOCK_KEY,)).fetchone()[0]


def test_http_push_end_to_end(conn, monkeypatch):
    """Pub/Sub envelope in, transaction row out: the whole near-real-time path
    except Google itself (fake Gmail, real HTTP handler, real Postgres)."""
    pytest.importorskip("fastapi")
    import base64
    import json

    from fastapi.testclient import TestClient

    from finops.config import PushSettings
    from finops.realtime import app as service

    repo = PostgresRepository(conn)
    mail = FakePushMail(start_history=repo.get_history_id(SOURCE) or 9_000)
    hid = mail.deliver(replace(E.ALL[2], message_id="push-http-1",
                               internal_ts=datetime(2026, 12, 14, 1, tzinfo=UTC)))  # fmt: skip
    monkeypatch.setattr(service, "_gmail", lambda: mail)
    monkeypatch.setattr(service, "_settings",
                        lambda: (PushSettings(verify_token=False), PipelineSettings()))  # fmt: skip

    data = base64.urlsafe_b64encode(json.dumps({"emailAddress": "me@x.com",
                                                "historyId": hid}).encode()).decode()  # fmt: skip
    r = TestClient(service.app).post("/pubsub/push", json={"message": {"data": data}})

    assert r.status_code == 204
    n = conn.execute("select count(*) from raw.bank_transactions where message_id = 'push-http-1'")
    assert n.fetchone()[0] == 1


def test_health_checks(conn):
    from finops.health import run_checks

    now = datetime.now(UTC)
    by_name = {c.name: c for c in run_checks(conn, push_configured=True, watch_all_mail=True,
                                             now=now)}  # fmt: skip
    # The tests above left a push run and a watch expiring in 2027.
    assert by_name["failed runs"].ok and by_name["stuck runs"].ok
    assert by_name["push quiet"].ok and by_name["watch expiring"].ok

    conn.execute("insert into ops.ingestion_runs (command, status, started_at)"
                 " values ('push', 'failed', now())")  # fmt: skip
    conn.execute("insert into ops.ingestion_runs (command, status, started_at)"
                 " values ('ingest', 'running', now() - interval '3 hours')")  # fmt: skip
    later = {c.name: c for c in run_checks(conn, True, True, now=now + timedelta(days=3))}
    assert not later["push quiet"].ok  # nothing pushed for three days
    again = {c.name: c for c in run_checks(conn, True, True, now=now)}
    assert not again["failed runs"].ok and not again["stuck runs"].ok

    # Leave the run log clean for dbt and the dashboard test that follow.
    conn.execute("delete from ops.ingestion_runs where status in ('failed', 'running')")
