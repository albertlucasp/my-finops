# Near-real-time ingestion (Gmail push)

The batch pipeline reads your bank emails once a day. This adds a second,
faster path: Gmail tells Google Pub/Sub the moment a new email lands, Pub/Sub
calls a small web service on Cloud Run, and the transaction is in Postgres
within seconds. The daily job stays on as a safety net.

Do **[SETUP.md](SETUP.md)** first. This guide reuses the same Google Cloud
project, OAuth client, Supabase database and refresh token.

---

## How it works

```mermaid
sequenceDiagram
    autonumber
    participant G as Gmail
    participant P as Pub/Sub topic
    participant R as Cloud Run<br/>finops-push
    participant DB as Supabase Postgres

    G->>P: "mailbox changed, historyId = N"
    P->>R: POST /pubsub/push (signed token)
    R->>R: check the token is from our subscription
    R->>DB: take sync lock, read last historyId
    R->>G: history since last id (messageAdded only)
    R->>G: sender of each new message (metadata only)
    R->>G: full body, bank senders only
    R->>DB: upsert raw rows, advance historyId + watermark
    R-->>P: 204 (acknowledged)
    Note over DB: marts are views, so the dashboard<br/>sees the row on its next refresh
```

Every hour, GitHub Actions re-runs the search-based ingest (the healing
loop), and every night it backs up the database (docs/adr/0008).

And once a day, GitHub Actions:

1. **renews the Gmail watch** (`finops watch`). Gmail stops a watch after 7 days.
2. **runs the batch ingest** (search by sender and date) to catch anything
   push missed.
3. **runs `dbt build`**, so every data test still runs daily.

### Design decisions (and why)

**1. The notification is a doorbell, not a parcel.** Gmail's notification
carries no email, only a change counter (`historyId`). The service uses it
to decide *when* to look, and asks Gmail's history API *what* arrived since
the last counter it fully processed. That makes the handler safe to call
twice, late, or out of order: an old or repeated notification finds nothing
new and returns.

**2. History, not search, on the fast path.** Gmail's search index can lag a
few seconds behind a new email, so searching right after a notification can
miss it. The history API is exact. Search stays on the daily batch path,
where a few seconds don't matter, and as the fallback when history has
expired (Gmail keeps it for about a week).

**3. Two watermarks, both only move forward.** `ops.ingestion_state` tracks
time (for search), `ops.gmail_sync_state` tracks Gmail's `historyId` (for
push). Both use `GREATEST()`, and both move only after the emails are
stored. A crash halfway means Pub/Sub retries and the work is redone, which
the upserts make harmless. Push also moves the time watermark, so the next
daily run doesn't re-search what push already loaded.

**4. One lock for both paths.** The push service and the daily job can run
at the same moment and both move the watermarks. A Postgres advisory lock
(`pg_advisory_lock`) is a named lock kept in the database, so it works across
machines with no extra infrastructure.

**5. Least data.** The watch may cover your whole mailbox (see the decision
below), so most messages it reports aren't from a bank. The service reads
only their `From` header (`format=metadata`) and never downloads their body.
The OAuth scope is still `gmail.readonly`.

**6. The endpoint is public, so it checks who's calling.** Cloud Run is
deployed with `--no-allow-unauthenticated`, so Google rejects any request
without a valid token from an account allowed to invoke it. The app then
checks the token itself too (signature, audience, service account), in case
the service is ever redeployed with public access by mistake. Turning the
check off (`PUSH_VERIFY_TOKEN=false`) is refused on Cloud Run.

**7. Retries are the error handling.** The handler returns 204 only after the
emails are stored. Any failure returns 500, and Pub/Sub retries with
backoff. A malformed message would fail forever, so it's acknowledged and
logged instead of retried.

**8. Marts became views.** A pushed transaction appears in every report the
moment it's stored, without running dbt. At personal scale a view is
computed in milliseconds. If it ever gets slow, the next step is an
`incremental` `fct_transactions` rebuilt after each sync.

**9. Failures stay visible.** Logs are JSON lines Cloud Logging can filter
(`severity`, `history_id`, `delivery_attempt`) and never contain email
bodies, amounts or names. A notification that fails 10 times moves to a
dead-letter topic. The daily job's `finops health` turns red if a sync
failed, push went quiet, or the watch is about to expire
(docs/adr/0006-alerting-through-the-daily-job.md).

**10. Costs are capped.** `--max-instances 1` means a flood of requests can
never start more than one container, and `--min-instances 0` means nothing
runs (or bills) between emails. The price is a cold start of a few seconds
on the first email after a quiet spell, which is still "near real time".

---

## Decision for you: what should the watch cover?

`GMAIL_WATCH_LABEL_IDS` decides which emails make Gmail send a notification.

| Option | Setting | Good | Watch out |
|---|---|---|---|
| **A. All mail** (recommended to start) | leave empty | Works no matter how your mail is labelled, archived or filtered. Nothing to keep in sync | One small Cloud Run request per incoming email (and when you read or archive mail), all far inside the free tier |
| **B. Your bank label** | the label's id, e.g. `Label_12` | Notifications mean "bank email arrived", so the service only wakes for bank mail | Only works if a Gmail **filter** puts the label on bank emails as they arrive. If the filter misses one, push sees nothing and the hourly search catches it up to an hour later |
| C. Inbox | `INBOX` | | Breaks the moment bank emails skip the inbox. Not recommended |

Either way the service filters by sender, archived mail is found (Gmail
history includes mail that never touched the inbox), and the hourly search
still runs as the safety net, so neither choice can lose a transaction; they
differ in how many requests wake the service and in what a missing filter
costs (a delay of up to an hour with B). To find a label's id, run
`finops labels`.

---

## Setup (about 45 minutes, once)

Every Google Cloud resource is described in Terraform under `infra/`
(why: docs/adr/0005-terraform.md). You need the
[gcloud CLI](https://cloud.google.com/sdk/docs/install) and
[Terraform](https://developer.hashicorp.com/terraform/install), and your
`.env` from SETUP.md.

### Step 1. Billing, first

Pub/Sub and Cloud Run have free tiers that comfortably cover one person's
mail, but **Google requires a billing account linked to the project to use
them**. In the Google Cloud console, **Billing**, link a billing account to
the `finops` project. Note its id (`XXXXXX-XXXXXX-XXXXXX`): Terraform uses it
to create a budget alert that emails you if anything ever costs money.

### Step 2. Sign in and fill in the variables

```bash
gcloud auth login
gcloud auth application-default login     # the credentials Terraform uses
export PROJECT_ID=your-finops-project-id
gcloud config set project $PROJECT_ID
cd infra
cp terraform.tfvars.example terraform.tfvars    # git-ignored; fill it in
terraform init
```

### Step 3. Create the registry and the empty secrets

The service can't start until its image and secret values exist, so these
go first:

```bash
terraform apply -target=google_project_service.apis \
  -target=google_artifact_registry_repository.images -target=google_secret_manager_secret.s
```

Add the three secret values. `read -s` keeps them out of your shell history
and off the screen:

```bash
for name in finops-db-password finops-gmail-client-secret finops-gmail-refresh-token; do
  read -rsp "$name: " value; echo
  printf %s "$value" | gcloud secrets versions add $name --data-file=-
done
```

### Step 4. Build the image

From the repository root, Cloud Build builds the Dockerfile in Google's
cloud (no Docker needed on your laptop):

```bash
export TAG=$(git rev-parse --short HEAD)
gcloud builds submit --tag asia-southeast1-docker.pkg.dev/$PROJECT_ID/finops/finops-push:$TAG
```

Put that full image name in `image` in `terraform.tfvars`.

### Step 5. Create everything else

```bash
cd infra
terraform plan      # read it: ~20 resources to add, nothing to change or destroy
terraform apply
```

This creates the topic (with Gmail's permission to publish), the receiver,
its two service accounts, the push subscription with retries and a
dead-letter topic, and the budget alert.

### Step 6. Create the new table and start the watch

On your laptop, with `.env` filled in:

```bash
finops migrate                         # adds ops.gmail_sync_state
echo "GMAIL_PUSH_TOPIC=$(cd infra && terraform output -raw gmail_push_topic)" >> .env
# Option B only: echo "GMAIL_WATCH_LABEL_IDS=Label_12" >> .env
finops watch
```

Then in GitHub, **Settings, Secrets and variables, Actions, Variables**, add
`GMAIL_PUSH_TOPIC` with the same value (and `GMAIL_WATCH_LABEL_IDS` for
option B), so the daily job renews the watch and checks push health.

### Step 7. Backups and the silence alarm

From `terraform output`, add three GitHub repository **variables**:
`GCP_BACKUP_BUCKET`, `GCP_BACKUP_SERVICE_ACCOUNT` and
`GCP_WORKLOAD_IDENTITY_PROVIDER`. Then **Actions, Nightly backup, Run
workflow** once and check it's green.

Optional but recommended: create two checks on
[healthchecks.io](https://healthchecks.io) (free), "reconcile" with a period
of 1 hour and a grace of 2 hours, and "backup" with a period of 1 day. Put
their ping URLs in the GitHub **secrets** `HEALTHCHECKS_RECONCILE_URL` and
`HEALTHCHECKS_BACKUP_URL`. If GitHub ever stops running the jobs, the pings
stop and Healthchecks emails you.

### Step 8. Check it works

1. Send yourself any email. With option A, within a few seconds:
   ```sql
   select started_at, command, status, messages_seen, error
   from ops.ingestion_runs order by run_id desc limit 5;
   ```
   shows a `push` run. It was ignored (not a bank), which proves the path.
2. Make a small QRIS payment. A `push` run with `parsed = 1` appears and the
   transaction is in `marts.fct_transactions`.
3. `finops health` prints all `OK`.

Day-to-day operations (deploys, secret rotation, alerts) are in
[RUNBOOK.md](RUNBOOK.md).

---

## Troubleshooting

| What you see | Likely cause | Fix |
|---|---|---|
| `finops watch` says the topic doesn't exist or permission denied | Wrong `GMAIL_PUSH_TOPIC`, or Gmail's publish permission missing | Use `terraform output gmail_push_topic`; `terraform apply` restores the permission |
| Pub/Sub shows deliveries failing with 401/403 | Invoker binding or audience changed by hand | `terraform plan` shows the drift; `terraform apply` puts it back |
| No `push` runs at all | Watch expired or never started | `finops watch` again; check the daily job's "Renew the Gmail push watch" step ran |
| Option B: bank emails arrive but no push run | The Gmail filter didn't put the label on them | Fix the filter, or switch to option A |
| A `push` run with `fallback_search` | History expired (push was down over a week) | Nothing to do; the search caught up |

## Turning it off

Remove the `GMAIL_PUSH_TOPIC` GitHub variable (the watch then expires within
7 days), then `terraform destroy` in `infra/`. Cloud Run's deletion
protection stops the destroy until you set `deletion_protection = false` on
the service and apply once. The daily batch keeps working on its own.
