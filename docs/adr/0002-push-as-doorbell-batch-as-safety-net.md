# 0002. Gmail push for speed, daily search as the safety net

**Status:** accepted (Dec 2026)

## Context
A daily batch shows yesterday's spending. The goal is to see a transaction
within a minute. Gmail can notify a Pub/Sub topic on every mailbox change,
but Google says notifications can be delayed or dropped, and they carry no
email content, only a `historyId`.

## Decision
- Treat each notification as a doorbell: on every one, read Gmail's history
  since the last fully processed `historyId`, keep bank senders, store with
  the same code as the batch path.
- Keep the daily search-based ingest as reconciliation. It catches anything
  push missed and is the fallback when history has expired.
- One Postgres advisory lock serialises both paths; both watermarks only move
  forward and only after the data is stored.

## Alternatives considered
- **Search on each notification:** simpler, but Gmail's search index can lag
  seconds behind a new email, so it would miss the very email that rang.
- **Poll every few minutes:** no Google Cloud needed, but minutes not seconds,
  and GitHub's scheduler can run late or skip.
- **Push only, no batch:** one less moving part, but a dropped notification
  would lose a transaction until someone noticed.

## Consequences
- Idempotent at every step: duplicate, late or out-of-order notifications
  are harmless.
- Two paths to understand, sharing one loader.
- Needs a Google Cloud billing account (see 0003).
