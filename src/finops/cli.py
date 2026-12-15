"""Command-line entry point:  finops <command>   (or  python -m finops <command>)

  finops migrate                 create/upgrade the raw + ops tables
  finops ingest                  pull new bank emails since the watermark
  finops reparse [--status S]    re-run parsers on stored emails (no Gmail calls)
  finops load-manual FILE.csv    upsert manual entries (e-wallet, cash, ...)

Exit codes: 0 ok, 1 error, 2 ingest finished but some emails failed to
parse (so the scheduled job shows red and you notice).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from finops.config import ConfigError, DbSettings, GmailSettings, PipelineSettings
from finops.db import PostgresRepository, connect, load_manual_csv, migrate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="finops", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply SQL migrations")
    ingest = sub.add_parser("ingest", help="incremental load from Gmail")
    ingest.add_argument(
        "--reprocess-known",
        action="store_true",
        help="re-fetch emails already stored in the lookback window",
    )
    reparse = sub.add_parser("reparse", help="re-parse stored emails")
    reparse.add_argument(
        "--status",
        action="append",
        choices=["parsed", "skipped", "unsupported", "failed"],
        help="which stored emails to re-parse (repeatable; default: failed)",
    )
    manual = sub.add_parser("load-manual", help="import a manual-entries CSV")
    manual.add_argument("path", type=Path)
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # The Google client logs every HTTP call at INFO; keep the output readable.
    logging.getLogger("googleapiclient").setLevel(logging.WARNING)

    try:
        return _run(args)
    except ConfigError as exc:
        # A missing secret is a setup problem, not a bug: one clear line,
        # no stack trace.
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    with connect(DbSettings.from_env().conninfo()) as conn:
        if args.command == "migrate":
            applied = migrate(conn)
            print(f"Applied migrations: {applied or 'none (already up to date)'}")
            return 0

        repo = PostgresRepository(conn)
        if args.command == "ingest":
            from finops.gmail_client import GmailClient
            from finops.pipeline import run_ingest

            gmail = GmailClient(GmailSettings.from_env())
            settings = PipelineSettings.from_env()
            stats = run_ingest(gmail, repo, settings, reprocess_known=args.reprocess_known)
            print(f"Ingest: {dict(stats)}")
            return 2 if stats.get("failed") else 0

        if args.command == "reparse":
            from finops.pipeline import run_reparse

            stats = run_reparse(repo, tuple(args.status or ["failed"]))
            print(f"Reparse: {dict(stats) or 'nothing to re-parse'}")
            return 0

        if args.command == "load-manual":
            n = load_manual_csv(conn, args.path)
            print(f"Upserted {n} manual rows from {args.path}")
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
