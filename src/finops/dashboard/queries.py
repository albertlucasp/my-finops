"""Every SQL query the dashboard runs, kept apart from the Streamlit page.

Why a separate module? The page (app.py) is about layout; this file is about
data. Splitting them means the queries can be tested against a real Postgres
in CI without starting a browser, and a wrong number can be traced to one
place.

The dashboard only reads the marts that dbt builds (plus the ops run log for
pipeline health). It never reads raw email bodies and never writes.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row

Row = dict[str, Any]


def open_readonly(conninfo: str) -> psycopg.Connection:
    """A connection that the database itself refuses to write with.

    `default_transaction_read_only` makes Postgres reject INSERT/UPDATE/DELETE
    on this session, so even a buggy query can't change your data. It's set
    with SET after connecting (not as a startup option) because Supabase's
    session pooler doesn't pass startup options through.
    """
    conn = psycopg.connect(conninfo, autocommit=True, row_factory=dict_row)
    conn.execute("set default_transaction_read_only = on")
    return conn


def _all(conn: psycopg.Connection, sql: str, params: tuple = ()) -> list[Row]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def monthly_cashflow(conn: psycopg.Connection) -> list[Row]:
    """One row per month, oldest first: income, expense, net, savings rate."""
    return _all(
        conn,
        """select txn_month, income, expense, net, savings_rate, transaction_count
           from marts.mart_monthly_cashflow
           order by txn_month""",
    )


def spend_by_category(conn: psycopg.Connection, month: date) -> list[Row]:
    """Spending in one month by category, biggest first."""
    return _all(
        conn,
        """select category, amount, transaction_count, share_of_month
           from marts.mart_monthly_spend_by_category
           where txn_month = %s
           order by amount desc""",
        (month,),
    )


def category_trend(conn: psycopg.Connection) -> list[Row]:
    """Spending per month and category, for the stacked trend chart."""
    return _all(
        conn,
        """select txn_month, category, amount
           from marts.mart_monthly_spend_by_category
           order by txn_month, category""",
    )


def transactions(conn: psycopg.Connection, month: date) -> list[Row]:
    """Every movement in one month, newest first, transfers included."""
    return _all(
        conn,
        """select txn_date, account, flow_kind, category, counterparty, signed_amount,
                  amount, direction, source_system
           from marts.fct_transactions
           where txn_month = %s
           order by txn_date desc, txn_ts desc nulls last, transaction_id""",
        (month,),
    )


def uncategorized(conn: psycopg.Connection) -> list[Row]:
    """Who keeps landing in 'Uncategorized': the to-do list for category rules."""
    return _all(
        conn,
        """select counterparty, count(*) as transactions, sum(amount) as amount,
                  max(txn_date) as last_seen
           from marts.fct_transactions
           where category = 'Uncategorized'
           group by counterparty
           order by sum(amount) desc""",
    )


def pipeline_health(conn: psycopg.Connection) -> Row:
    """Is the data fresh, and did the last run go well?"""
    rows = _all(
        conn,
        """select
               (select max(txn_date) from marts.fct_transactions)       as latest_txn_date,
               (select max(txn_date) from marts.fct_transactions
                 where source_system = 'gmail')                         as latest_bank_txn_date,
               r.started_at as last_run_at, r.status as last_run_status,
               r.parsed as last_run_parsed, r.failed as last_run_failed,
               (select count(*) from raw.gmail_messages
                 where parse_status = 'failed')                         as failed_emails
           from (select 1) one
           left join lateral (
               select started_at, status, parsed, failed from ops.ingestion_runs
               order by run_id desc limit 1
           ) r on true""",
    )
    return rows[0]


def possible_own_transfers(conn: psycopg.Connection) -> list[Row]:
    """Same-amount pairs between your accounts that may be double-counted."""
    return _all(
        conn,
        """select out_date, from_account, to_account, amount, out_category, in_category
           from marts.mart_possible_own_transfers
           order by out_date desc""",
    )
