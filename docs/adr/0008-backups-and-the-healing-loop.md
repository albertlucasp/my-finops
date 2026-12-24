# 0008. Nightly tested backups, an hourly healing loop, a silence alarm

**Status:** accepted (Dec 2026)

## Context
- Supabase's free plan keeps **no backups** and pauses a project after 7
  days without activity.
- Gmail drops some push notifications by design; with only a daily search,
  a dropped one could hide a transaction for up to 24 hours.
- An alert that comes from a failing job can't fire if the job never runs
  (GitHub stops schedules after 60 quiet days, and only runs them from the
  default branch).

## Decision
- **Hourly reconciliation** (`reconcile.yml`): the same search-based ingest,
  every hour. It turns "missed by push" into "late by under an hour", warns
  when it found something push missed, and its hourly query keeps Supabase
  active.
- **Nightly backup** (`backup.yml`): `pg_dump` of `raw` and `ops` only (dbt
  rebuilds the rest from git), restored into a throwaway Postgres and checked
  by row counts **before** upload, then written to a private bucket that
  deletes copies after 30 days. GitHub reaches Google through Workload
  Identity Federation, so there is no Google key to leak; the account it
  becomes can create objects in that bucket and do nothing else.
- **Silence alarm** (optional, Healthchecks.io free tier): both jobs ping on
  success; if the pings stop, Healthchecks emails you.

## Alternatives considered
- **Cloud Scheduler jobs calling the service:** more punctual than GitHub's
  cron, but the reconciliation would need Gmail credentials in a second
  place and a new authenticated endpoint. Worth it if GitHub's schedule ever
  proves unreliable (3 jobs are free).
- **Encrypted backups as GitHub artifacts:** no Google setup, but the
  repository is public, so the (encrypted) file would be downloadable by
  anyone.
- **Supabase Pro ($25/month):** daily backups and no pausing, for money.

## Consequences
- Worst case after losing the database: restore last night's backup, then
  `finops ingest` reloads everything since from Gmail. Only manual entries
  made since the backup are lost. This works because Gmail keeps every bank
  email, so don't delete them.
- The bucket defaults to `US-CENTRAL1` to stay inside the free tier; set
  `backup_location` to Singapore if you'd rather keep the data in Asia (a
  fraction of a cent a month at this size).
