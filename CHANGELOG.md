# Changelog

## 2.0.0 (in development, branch `v2-realtime`)

Builds on v1 without removing anything: the batch pipeline, its commands and
its tables all work as before.

**Added**
- Near-real-time ingestion: Gmail push, Pub/Sub, a FastAPI receiver on Cloud
  Run (`src/finops/realtime/`, docs/REALTIME.md).
- `ops.gmail_sync_state` (migration 002) for the push watermark and watch.
- `finops watch`, `finops labels`, `finops health`.
- Read-only Streamlit dashboard (`src/finops/dashboard/`).
- `scripts/load_demo_data.py`: try everything locally with no secrets.
- Terraform for every cloud resource (`infra/`), with a dead-letter topic and
  a budget alert.
- JSON logs in the cloud, a runbook and architecture decision records.
- Hourly reconciliation (catches missed pushes, keeps Supabase active),
  nightly restore-tested backups to a private bucket via keyless GitHub
  auth, optional Healthchecks.io silence alarm.
- `mart_possible_own_transfers`: flags same-amount pairs between your own
  accounts that may be counted as both spending and income.

**Changed**
- dbt marts are views instead of tables, so pushed transactions appear
  immediately (docs/adr/0004-marts-as-views.md).
- The daily job also renews the Gmail watch and ends with health checks.
- Batch and push share one loader and one database lock.
- Source freshness now fails the daily job after 7 days without a bank
  transaction (it warned after 3 and still does).

## 1.0.0 (`main`)

The daily batch pipeline: Gmail API search, Supabase Postgres, dbt staging,
intermediate and marts, pytest and dbt tests, GitHub Actions CI and a daily
schedule.
