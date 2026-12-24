# Architecture decision records

One short page per decision that shaped the system: what was decided, why,
and what it costs. Read them before changing the part they cover; write a
new one (next number) when you reverse or replace a decision.

| # | Decision |
|---|---|
| [0001](0001-elt-with-emails-as-source.md) | ELT from bank notification emails into Postgres, transformed with dbt |
| [0002](0002-push-as-doorbell-batch-as-safety-net.md) | Gmail push for speed, daily search as the safety net |
| [0003](0003-cloud-run-and-pubsub.md) | Pub/Sub push to one Cloud Run service, capped at one instance |
| [0004](0004-marts-as-views.md) | Marts are views, not tables |
| [0005](0005-terraform.md) | Terraform for the cloud pieces, state on your laptop |
| [0006](0006-alerting-through-the-daily-job.md) | Alerting through the daily job's failure email |
| [0007](0007-streamlit-dashboard.md) | A local, read-only Streamlit dashboard |
| [0008](0008-backups-and-the-healing-loop.md) | Nightly tested backups, an hourly healing loop, a silence alarm |
