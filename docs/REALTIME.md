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

**9. Costs are capped.** `--max-instances 1` means a flood of requests can
never start more than one container, and `--min-instances 0` means nothing
runs (or bills) between emails. The price is a cold start of a few seconds
on the first email after a quiet spell, which is still "near real time".

---

## Decision for you: what should the watch cover?

`GMAIL_WATCH_LABEL_IDS` decides which emails make Gmail send a notification.

| Option | Setting | Good | Watch out |
|---|---|---|---|
| **A. All mail** (recommended to start) | leave empty | Works no matter how your mail is labelled, archived or filtered. Nothing to keep in sync | One small Cloud Run request per incoming email (and when you read or archive mail), all far inside the free tier |
| **B. Your bank label** | the label's id, e.g. `Label_12` | Notifications mean "bank email arrived", fewer requests | Only works if a Gmail **filter** puts the label on bank emails as they arrive. If the filter is missing or wrong, push sees nothing and only the daily run catches it |
| C. Inbox | `INBOX` | | Breaks the moment bank emails skip the inbox. Not recommended |

Either way the service filters by sender, archived mail is found (Gmail
history includes mail that never touched the inbox), and the daily search
still runs as the safety net. To find a label's id, run `finops labels`.

---

## Setup (about 45 minutes, once)

You'll need the [gcloud CLI](https://cloud.google.com/sdk/docs/install),
signed in with `gcloud auth login`, and your `.env` from SETUP.md.

### Step 1. Billing, and a budget alert first

Pub/Sub and Cloud Run have free tiers that comfortably cover one person's
mail, but **Google requires a billing account linked to the project to use
them**. Before anything else:

1. Google Cloud console, **Billing**: link a billing account to the `finops`
   project.
2. **Billing, Budgets & alerts, Create budget**: scope it to the `finops`
   project, amount **USD 1**, alerts at 50%, 90% and 100%. You get an email
   if anything ever starts costing money.

### Step 2. Turn on the APIs

```bash
export PROJECT_ID=your-finops-project-id
export REGION=asia-southeast1        # Singapore, next to your Supabase database
gcloud config set project $PROJECT_ID
gcloud services enable pubsub.googleapis.com run.googleapis.com \
  cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
```

### Step 3. The Pub/Sub topic Gmail publishes to

```bash
gcloud pubsub topics create gmail-finops
# Gmail publishes as this Google-owned account; it needs permission on YOUR topic.
gcloud pubsub topics add-iam-policy-binding gmail-finops \
  --member=serviceAccount:gmail-api-push@system.gserviceaccount.com \
  --role=roles/pubsub.publisher
```

### Step 4. Two service accounts, each with one job

```bash
# What the Cloud Run service runs as. It only needs to read its secrets.
gcloud iam service-accounts create finops-run
# What Pub/Sub signs its push requests as. It only needs to invoke the service.
gcloud iam service-accounts create finops-push-invoker
```

### Step 5. Put the secrets in Secret Manager

Type each value when prompted (`read -s` keeps it out of your shell history
and off the screen):

```bash
for name in finops-db-password finops-gmail-client-secret finops-gmail-refresh-token; do
  read -rsp "$name: " value; echo
  printf %s "$value" | gcloud secrets create $name --data-file=-
  gcloud secrets add-iam-policy-binding $name \
    --member=serviceAccount:finops-run@$PROJECT_ID.iam.gserviceaccount.com \
    --role=roles/secretmanager.secretAccessor
done
```

### Step 6. Deploy the service

From the repository folder:

```bash
gcloud run deploy finops-push --source . --region $REGION \
  --no-allow-unauthenticated \
  --service-account finops-run@$PROJECT_ID.iam.gserviceaccount.com \
  --min-instances 0 --max-instances 1 --memory 512Mi --timeout 120 \
  --set-env-vars "SUPABASE_DB_HOST=<session pooler host>,SUPABASE_DB_USER=postgres.<project-ref>,SUPABASE_DB_SSLMODE=require" \
  --set-env-vars "GMAIL_CLIENT_ID=<client id>,GMAIL_ADDRESS=<your gmail address>" \
  --set-env-vars "PUSH_SERVICE_ACCOUNT=finops-push-invoker@$PROJECT_ID.iam.gserviceaccount.com" \
  --set-secrets "SUPABASE_DB_PASSWORD=finops-db-password:latest,GMAIL_CLIENT_SECRET=finops-gmail-client-secret:latest,GMAIL_REFRESH_TOKEN=finops-gmail-refresh-token:latest"
```

The service starts, but it would reject every notification with
"PUSH_AUDIENCE ... required": the service URL didn't exist until now. Set
it, and allow the invoker account to call the service:

```bash
export URL=$(gcloud run services describe finops-push --region $REGION --format 'value(status.url)')
gcloud run services update finops-push --region $REGION --update-env-vars PUSH_AUDIENCE=$URL
gcloud run services add-iam-policy-binding finops-push --region $REGION \
  --member=serviceAccount:finops-push-invoker@$PROJECT_ID.iam.gserviceaccount.com \
  --role=roles/run.invoker
```

### Step 7. The push subscription

```bash
gcloud pubsub subscriptions create gmail-finops-push --topic gmail-finops \
  --push-endpoint=$URL/pubsub/push \
  --push-auth-service-account=finops-push-invoker@$PROJECT_ID.iam.gserviceaccount.com \
  --push-auth-token-audience=$URL \
  --ack-deadline=120 --min-retry-delay=10s --max-retry-delay=600s
```

### Step 8. Create the new table and start the watch

On your laptop, with `.env` filled in:

```bash
finops migrate                         # adds ops.gmail_sync_state
echo "GMAIL_PUSH_TOPIC=projects/$PROJECT_ID/topics/gmail-finops" >> .env
# Option B only: echo "GMAIL_WATCH_LABEL_IDS=Label_12" >> .env
finops watch
```

Then in GitHub, **Settings, Secrets and variables, Actions, Variables**, add
`GMAIL_PUSH_TOPIC` with the same value (and `GMAIL_WATCH_LABEL_IDS` for
option B), so the daily job renews the watch.

### Step 9. Check it works

1. Send yourself any email. With option A, within a few seconds:
   ```sql
   select started_at, command, status, messages_seen, error
   from ops.ingestion_runs order by run_id desc limit 5;
   ```
   shows a `push` run. It was ignored (not a bank), which proves the path.
2. Make a small QRIS payment. A `push` run with `parsed = 1` appears and the
   transaction is in `marts.fct_transactions`.
3. Logs: `gcloud run services logs read finops-push --region $REGION`.

---

## Troubleshooting

| What you see | Likely cause | Fix |
|---|---|---|
| `finops watch` says the topic doesn't exist or permission denied | Step 3 binding missing, or the topic path has a typo | Re-run the `add-iam-policy-binding` in Step 3; the topic must be `projects/<id>/topics/gmail-finops` |
| Pub/Sub shows deliveries failing with 401/403 | Invoker binding (Step 6) or audience mismatch | Check `PUSH_AUDIENCE` equals the service URL exactly, and the subscription's audience is the same URL |
| No `push` runs at all | Watch expired or never started | `finops watch` again; check the daily job's "Renew the Gmail push watch" step ran |
| Option B: bank emails arrive but no push run | The Gmail filter didn't put the label on them | Fix the filter, or switch to option A |
| A `push` run with `fallback_search` | History expired (push was down over a week) | Nothing to do; the search caught up |
| Pub/Sub deliveries fail with 401 on an old project | The Pub/Sub service agent can't mint tokens | Grant `roles/iam.serviceAccountTokenCreator` on `finops-push-invoker` to `service-<project-number>@gcp-sa-pubsub.iam.gserviceaccount.com` |

## Turning it off

`gcloud pubsub subscriptions delete gmail-finops-push` stops deliveries; the
watch expires by itself within 7 days once the daily job no longer renews it
(remove the `GMAIL_PUSH_TOPIC` variable). The daily batch keeps working on
its own.
