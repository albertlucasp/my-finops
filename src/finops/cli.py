"""Command-line entry point:  finops <command>   (or  python -m finops <command>)

  finops migrate                 create/upgrade the raw + ops tables
  finops ingest                  pull new bank emails since the watermark
  finops reparse [--status S]    re-run parsers on stored emails (no Gmail calls)
  finops load-manual FILE.csv    upsert manual entries (e-wallet, cash, ...)
  finops watch                   start/renew Gmail push notifications (daily)
  finops labels                  list Gmail label ids (to pick GMAIL_WATCH_LABEL_IDS)
  finops health                  exit 1 if anything needs attention (daily job's alarm)

Exit codes: 0 ok, 1 error, 2 ingest finished but some emails failed to
parse (so the scheduled job shows red and you notice).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from finops.config import ConfigError, DbSettings, GmailSettings, PipelineSettings, PushSettings
from finops.db import PostgresRepository, connect, load_manual_csv, migrate
from finops.logs import setup_logging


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
    sub.add_parser("watch", help="start or renew the Gmail push watch")
    sub.add_parser("labels", help="list Gmail label ids and names")
    sub.add_parser("health", help="check runs, parse failures and the push watch")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    # The Google client's chatty HTTP logs are turned down inside setup_logging.
    setup_logging("DEBUG" if args.verbose else None)

    try:
        return _run(args)
    except ConfigError as exc:
        # A missing secret is a setup problem, not a bug: one clear line,
        # no stack trace.
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace) -> int:
    if args.command == "labels":  # Gmail only, no database needed
        from finops.gmail_client import GmailClient

        for label_id, name in GmailClient(GmailSettings.from_env()).list_labels():
            print(f"{label_id:<24} {name}")
        return 0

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
            # Same lock as the push service, so the two never overlap.
            with repo.sync_lock():
                stats = run_ingest(gmail, repo, settings, reprocess_known=args.reprocess_known)
            print(f"Ingest: {dict(stats)}")
            return 2 if stats.get("failed") else 0

        if args.command == "watch":
            from finops.gmail_client import GmailClient
            from finops.pipeline import renew_watch

            push = PushSettings.from_env(receiver=False)
            labels = list(push.watch_label_ids)
            expires = renew_watch(GmailClient(GmailSettings.from_env()), repo, push.topic, labels)
            scope = f"labels {labels}" if labels else "all mail (filtered by sender)"
            print(f"Gmail watch on {scope} active until {expires.isoformat()}")
            return 0

        if args.command == "health":
            from finops.health import run_checks

            push = (
                PushSettings.from_env(receiver=False)
                if os.environ.get("GMAIL_PUSH_TOPIC")
                else None
            )
            all_mail = push is not None and not push.watch_label_ids
            checks = run_checks(conn, push_configured=push is not None, watch_all_mail=all_mail)
            for c in checks:
                print(f"{'OK  ' if c.ok else 'FAIL'} {c.name}: {c.detail}")
            return 0 if all(c.ok for c in checks) else 1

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
