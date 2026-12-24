"""Fill a LOCAL Postgres with synthetic data, so you can run the whole pipeline
and the dashboard without Gmail, Supabase or any secret.

    python scripts/load_demo_data.py         # then: cd dbt && dbt build

What it does, using the same code paths as the real pipeline:

1. `migrate` creates the raw and ops tables.
2. `run_ingest` reads the synthetic bank emails from tests/fixtures through a
   fake Gmail, so the parsers, the upsert and the watermark all really run.
3. It generates about six months of made-up manual entries (salary, food,
   transport, bills...) and loads them with `load_manual_csv`.

Safe to run twice: every write is an upsert, so nothing is duplicated.

It refuses to run against anything but a database on this machine, because
synthetic rows in your real Supabase database would mix with your real money.
"""

from __future__ import annotations

import argparse
import csv
import random
import sys
import tempfile
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The fixtures live in tests/, which isn't part of the installed package.
sys.path.insert(0, str(ROOT))

from finops.config import DbSettings, PipelineSettings  # noqa: E402
from finops.db import MANUAL_COLUMNS, PostgresRepository, connect, load_manual_csv, migrate  # noqa: E402
from finops.pipeline import run_ingest  # noqa: E402
from tests.fakes import FakeMail  # noqa: E402
from tests.fixtures import emails as E  # noqa: E402

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# (counterparty, account, category, min, max, times per month). Amounts in IDR.
EXPENSES = [
    ("Warung nasi", "cash", "Food & drinks", 15_000, 35_000, 14),
    ("Coffee shop", "gopay", "Food & drinks", 25_000, 55_000, 6),
    ("Food delivery", "gopay", "Food & drinks", 35_000, 90_000, 5),
    ("Ojek ride", "gopay", "Transport & fuel", 12_000, 30_000, 12),
    ("Commuter train", "cash", "Transport & fuel", 5_000, 10_000, 10),
    ("Minimarket", "ovo", "Groceries & daily needs", 20_000, 120_000, 5),
    ("Laundry", "cash", "Groceries & daily needs", 25_000, 45_000, 3),
    ("Online marketplace", "jago", "Shopping", 50_000, 400_000, 2),
    ("Cinema", "ovo", "Entertainment", 45_000, 90_000, 1),
    ("Pharmacy", "cash", "Health", 20_000, 150_000, 1),
]
# (day of month, counterparty, account, direction, category, amount)
MONTHLY_FIXED = [
    (2, "Phone data plan", "ovo", "debit", "Bills & subscriptions", 100_000),
    (5, "Electricity token", "jago", "debit", "Bills & subscriptions", 200_000),
    (10, "Video streaming", "jago", "debit", "Bills & subscriptions", 65_000),
    (25, "Employer payroll", "bca", "credit", "Salary", 8_000_000),
]


def month_starts(today: date, months: int) -> list[date]:
    first = today.replace(day=1)
    out = []
    for _ in range(months):
        out.append(first)
        first = (first - timedelta(days=1)).replace(day=1)
    return sorted(out)


def synthetic_manual_rows(today: date, months: int = 6, seed: int = 42) -> list[dict[str, str]]:
    """Made-up but realistic entries. Same seed + same day = same rows."""
    rng = random.Random(seed)
    rows: list[dict[str, str]] = []

    def add(d: date, account: str, direction: str, amount: int, who: str, cat: str, note: str):
        if d <= today:  # dbt tests reject future-dated transactions
            rows.append({"txn_date": d.isoformat(), "account": account, "direction": direction,
                         "amount": str(amount), "counterparty": who, "category": cat,
                         "note": note})  # fmt: skip

    for start in month_starts(today, months):
        next_month = (start + timedelta(days=32)).replace(day=1)
        days_in_month = (next_month - start).days
        for day, who, account, direction, cat, amount in MONTHLY_FIXED:
            add(start.replace(day=day), account, direction, amount, who, cat, "demo monthly")
        for who, account, cat, low, high, per_month in EXPENSES:
            for i in range(per_month):
                d = start + timedelta(days=rng.randrange(days_in_month))
                amount = rng.randrange(low, high + 1, 500)
                # `i` in the note keeps two identical purchases on one day distinct
                add(d, account, "debit", amount, who, cat, f"demo #{i}")
        # Moving savings to a digital bank, logged by hand on both sides with no
        # category: the dashboard flags it as a possible transfer between your
        # own accounts (mart_possible_own_transfers), as it would in real life.
        add(start.replace(day=26), "bca", "debit", 500_000, "Move to Jago", "", "demo savings")
        add(start.replace(day=26), "jago", "credit", 500_000, "From BCA", "", "demo savings")
        if rng.random() < 0.6:  # tutoring, some months
            d = start + timedelta(days=rng.randrange(days_in_month))
            add(
                d,
                "jago",
                "credit",
                rng.choice([250_000, 500_000]),
                "Tutoring",
                "Side income",
                "demo",
            )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--months", type=int, default=6, help="months of manual entries")
    args = parser.parse_args(argv)

    db = DbSettings.from_env()
    if db.host not in LOCAL_HOSTS:
        print(f"Refusing to load demo data into {db.host!r}: only a local database "
              f"({', '.join(sorted(LOCAL_HOSTS))}) is allowed.", file=sys.stderr)  # fmt: skip
        return 1

    today = date.today()
    with connect(db.conninfo()) as conn:
        print(f"Migrations applied: {migrate(conn) or 'none (already up to date)'}")

        # Spread the fixture emails over the last two weeks so the watermark moves.
        now = datetime.now(UTC)
        start = now - timedelta(days=14)
        msgs = [replace(m, internal_ts=start + timedelta(hours=i)) for i, m in enumerate(E.ALL)]
        stats = run_ingest(FakeMail(msgs), PostgresRepository(conn),
                           PipelineSettings(initial_backfill_days=30), now=now)  # fmt: skip
        print(f"Ingest (fake Gmail): {dict(stats)}")

        rows = synthetic_manual_rows(today, args.months)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo_manual.csv"
            with path.open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=MANUAL_COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
            print(f"Manual entries upserted: {load_manual_csv(conn, path)}")

    print("Done. Next: cd dbt && dbt build, then streamlit run src/finops/dashboard/app.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
