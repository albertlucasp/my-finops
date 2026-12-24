# 0006. Alerting through the daily job's failure email

**Status:** accepted (Dec 2026)

## Context
Failures need to reach you: a sync that crashes, push that silently stops,
an expiring watch, a bank changing its email layout.

## Decision
The daily GitHub Actions job ends with `finops health`. It reads the run log
and sync state the pipeline already writes and fails the job if: a run failed
or got stuck, an email failed to parse, the Gmail watch expires within a day,
or push (when watching all mail) has been quiet for 48 hours. dbt source
freshness fails it after 7 days with no bank transaction. A red job makes
GitHub email you.

## Alternatives considered
- **Cloud Monitoring alert policies:** react within minutes, but add another
  system to learn and can carry a small monthly charge per condition.
- **A message to a chat app:** needs a bot and another secret.

## Consequences
- Alerts arrive once a day, not within minutes. For a personal tracker
  backed by a daily safety net, that's the right trade-off.
- GitHub sends scheduled-workflow failure emails to the person who last
  changed the schedule; check Settings, Notifications, Actions is on.
