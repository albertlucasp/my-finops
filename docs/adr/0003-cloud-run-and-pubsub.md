# 0003. Pub/Sub push to one Cloud Run service, capped at one instance

**Status:** accepted (Dec 2026)

## Context
Gmail push can only publish to Google Pub/Sub. Something with an HTTPS
endpoint must receive the messages, and the laptop doesn't run all day.

## Decision
- A Pub/Sub **push** subscription calls a small FastAPI service on **Cloud
  Run** in `asia-southeast1`, next to the Supabase database.
- `min-instances 0, max-instances 1`: nothing runs between emails, and a flood
  of requests can't multiply cost.
- Authentication twice: Cloud Run only accepts tokens from the invoker service
  account, and the app verifies the token itself too.
- Retries with backoff (10 s to 10 min); after 10 failed deliveries a message
  moves to a dead-letter topic instead of retrying forever.
- Secrets live in Secret Manager, readable only by the runtime service account.

## Alternatives considered
- **Pull subscription read by a scheduled job:** no public endpoint, but back
  to polling latency.
- **Supabase Edge Function:** no Google Cloud service to run, but it's
  TypeScript, so the parsers would exist twice.
- **AWS Lambda behind Pub/Sub:** possible, but two clouds for one job.

## Consequences
- **Google requires a billing account** even inside the free tier. A budget
  alert is part of the Terraform. One person's mail is far below the free
  tier (Cloud Run 2 million requests a month, Pub/Sub 10 GiB).
- A cold start of a few seconds on the first email after a quiet spell.
- A dead-lettered message only holds a `historyId`, so nothing is lost; the
  next sync or the daily search picks the emails up.
