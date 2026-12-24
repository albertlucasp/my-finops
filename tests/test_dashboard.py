"""Dashboard smoke test: every query runs against the real marts, and the
Streamlit page renders without an exception.

Needs the marts to exist, so CI runs it after `dbt build`, with
FINOPS_DASHBOARD_TEST=1. Locally: load demo data, dbt build, then
FINOPS_DASHBOARD_TEST=1 pytest tests/test_dashboard.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("FINOPS_DASHBOARD_TEST") != "1",
    reason="set FINOPS_DASHBOARD_TEST=1 after dbt build to run",
)

APP = Path(__file__).resolve().parents[1] / "src" / "finops" / "dashboard" / "app.py"


@pytest.fixture(scope="module")
def conn():
    from finops.config import DbSettings
    from finops.dashboard.queries import open_readonly

    with open_readonly(DbSettings.from_env().conninfo()) as c:
        yield c


def test_queries_return_rows(conn):
    from finops.dashboard import queries as q

    months = q.monthly_cashflow(conn)
    assert months, "dbt build should have produced at least one month"
    latest = months[-1]["txn_month"]
    assert q.spend_by_category(conn, latest)
    assert q.transactions(conn, latest)
    q.category_trend(conn)
    q.uncategorized(conn)
    q.possible_own_transfers(conn)
    assert q.pipeline_health(conn)["latest_txn_date"] is not None


def test_dashboard_connection_cannot_write(conn):
    import psycopg

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        conn.execute("create table public.should_not_exist (x int)")


def test_page_renders_without_errors():
    st_testing = pytest.importorskip("streamlit.testing.v1")
    at = st_testing.AppTest.from_file(str(APP), default_timeout=30).run()
    assert not at.exception, at.exception
    assert len(at.metric) == 4
