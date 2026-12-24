"""`finops health`: the alarm.

The daily GitHub job runs this last. If any check fails it exits 1, the job
turns red, and GitHub emails you. That's the whole alerting system: no
extra service, no extra cost, and it uses the run log the pipeline already
writes.

Each check catches a failure the others can't see:

- failed runs        a sync crashed (bad credentials, database down, a bug)
- stuck runs         a sync started and never finished (killed mid-run)
- failed emails      a bank changed its email layout; data is missing
- watch expiring     push will stop within a day unless renewed
- push quiet         push is configured on all mail, yet nothing arrived for
                     two days: the receiver or Pub/Sub is broken

Running out of bank transactions for a week is checked by dbt's source
freshness in the same job.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def run_checks(
    conn: psycopg.Connection,
    push_configured: bool,
    watch_all_mail: bool,
    now: datetime | None = None,
    window_hours: int = 26,
    quiet_hours: int = 48,
) -> list[Check]:
    now = now or datetime.now(UTC)
    since = now - timedelta(hours=window_hours)
    checks: list[Check] = []

    failed = conn.execute(
        """select count(*), max(started_at) from ops.ingestion_runs
           where status = 'failed' and started_at >= %s""",
        (since,),
    ).fetchone()
    detail = f"{failed[0]} failed in the last {window_hours}h"
    if failed[0]:
        detail += f", latest at {failed[1]:%Y-%m-%d %H:%M} UTC"
    checks.append(Check("failed runs", failed[0] == 0, detail))

    stuck = conn.execute(
        """select count(*) from ops.ingestion_runs
           where status = 'running' and started_at < %s""",
        (now - timedelta(hours=1),),
    ).fetchone()[0]
    checks.append(Check("stuck runs", stuck == 0, f"{stuck} running for over an hour"))

    bad_emails = conn.execute(
        "select count(*) from raw.gmail_messages where parse_status = 'failed'"
    ).fetchone()[0]
    detail = f"{bad_emails} bank emails failed to parse (finops reparse after a fix)"
    checks.append(Check("failed emails", bad_emails == 0, detail))

    if push_configured:
        row = conn.execute(
            "select watch_expiration from ops.gmail_sync_state where source = 'gmail'"
        ).fetchone()
        expires = row[0] if row else None
        ok = expires is not None and expires > now + timedelta(hours=24)
        checks.append(Check("watch expiring", ok,
                            f"Gmail watch expires {expires:%Y-%m-%d %H:%M} UTC" if expires
                            else "no Gmail watch recorded (run finops watch)"))  # fmt: skip

        if watch_all_mail:
            last_push = conn.execute(
                "select max(started_at) from ops.ingestion_runs where command = 'push'"
            ).fetchone()[0]
            ok = last_push is not None and last_push >= now - timedelta(hours=quiet_hours)
            checks.append(Check("push quiet", ok,
                                f"last push sync {last_push:%Y-%m-%d %H:%M} UTC" if last_push
                                else "no push sync has ever run"))  # fmt: skip
    return checks
