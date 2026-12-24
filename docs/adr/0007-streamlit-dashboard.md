# 0007. A local, read-only Streamlit dashboard

**Status:** accepted (Dec 2026)

## Context
Supabase's table editor shows the marts, but not trends or what needs a
category.

## Decision
A Streamlit page on your laptop, reading only the marts and the run log,
over a session Postgres itself keeps read-only. Its SQL is in
`dashboard/queries.py`, tested in CI against real marts.

## Alternatives considered
- **Metabase or Superset:** better for teams, but a server to run.
- **Evidence:** nice static reports, but a second language (JS/Markdown).
- **Hosting Streamlit publicly:** would expose your finances without a
  sign-in in front.

## Consequences
- One Python dependency, refreshes every minute, nothing to host.
- Only reachable from your laptop. A hosted version would need a sign-in
  (for example Cloud Run behind Google's Identity-Aware Proxy).
