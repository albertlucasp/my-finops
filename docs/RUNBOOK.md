# Runbook

What to do when something goes wrong, and how to make routine changes.
Every alert arrives the same way: the **Daily pipeline** job in GitHub
Actions turns red and GitHub emails you. Open the run; the **Health checks**
step lists each check as `OK` or `FAIL`.

Useful queries (Supabase SQL editor):

```sql
-- The last runs, newest first
select run_id, command, status, started_at, messages_seen, parsed, failed, error
from ops.ingestion_runs order by run_id desc limit 20;

-- Push state
select * from ops.gmail_sync_state;
```

Logs of the receiver:
`gcloud run services logs read finops-push --region asia-southeast1 --limit 50`
(or Cloud Console, Logging, filter `resource.labels.service_name="finops-push"`).

---

## FAIL failed runs

A sync crashed. Read `error` on the failed row.

| Error mentions | Cause | Fix |
|---|---|---|
| `invalid_grant` | Gmail refresh token revoked or expired | SETUP.md step 4 for a new token; update the GitHub secret **and** `gcloud secrets versions add finops-gmail-refresh-token --data-file=-` |
| `password authentication failed`, `could not connect` | Supabase password changed or project paused (free projects pause after a week of no activity) | Restore the project in Supabase; if the password changed, update the GitHub secret and the `finops-db-password` secret |
| anything else | A bug | Open an issue with the error; the next successful run catches up by itself |

After a fix nothing needs replaying: the next push or daily run picks up
from the watermarks.

## FAIL stuck runs

A run started and never finished (the machine was killed mid-run). The data
is safe (writes are transactional). Mark it so the check clears:

```sql
update ops.ingestion_runs set status = 'failed', finished_at = now(),
       error = 'marked failed by hand: stuck'
where status = 'running' and started_at < now() - interval '1 hour';
```

## FAIL failed emails

A bank changed its email layout. The email is stored; only parsing failed.

1. `select message_id, subject, parse_note from raw.gmail_messages where parse_status = 'failed';`
2. Fix the parser (README, "Adding a new bank or email type"), merge.
3. `finops reparse --status failed` with your `.env`.

## FAIL watch expiring

The Gmail watch wasn't renewed. Check the **Renew the Gmail push watch** step
in the same run. Usually the `GMAIL_PUSH_TOPIC` variable is missing or the
refresh token failed. Renew by hand with `finops watch`.

## FAIL push quiet

Push is configured on all mail but nothing arrived for 48 hours.

1. Pub/Sub, subscription `gmail-finops-push`: are deliveries failing? The
   metrics tab shows the response codes.
   - 401/403: the token or audience doesn't match; `terraform plan` shows drift.
   - 5xx: read the receiver logs.
2. Dead letters: `gcloud pubsub subscriptions pull gmail-finops-dead-letter-sub --limit 5`
   shows notifications that failed 10 times. They hold only a `historyId`;
   once the cause is fixed there is nothing to replay. Acknowledge them:
   `gcloud pubsub subscriptions seek gmail-finops-dead-letter-sub --time=$(date -u +%Y-%m-%dT%H:%M:%SZ)`.
3. Watch: `select watch_expiration from ops.gmail_sync_state;` In the past?
   Run `finops watch`.

## Freshness error (7 days without a bank transaction)

Either you really made no BCA or Permata transaction in a week, or emails
stopped arriving. Check that bank notifications are still reaching Gmail
(and not being deleted by a filter), then `finops ingest -v`.

---

## Routine changes

### Deploy a new receiver version

```bash
export TAG=$(git rev-parse --short HEAD)
gcloud builds submit --tag asia-southeast1-docker.pkg.dev/$PROJECT_ID/finops/finops-push:$TAG
cd infra && terraform plan -var image=asia-southeast1-docker.pkg.dev/$PROJECT_ID/finops/finops-push:$TAG
terraform apply -var image=...      # same value, after reading the plan
```

Tagging images with the git commit means every running version maps to code
you can read. Roll back by applying the previous tag.

### Rotate a secret

```bash
read -rsp "new value: " v; echo; printf %s "$v" | gcloud secrets versions add finops-db-password --data-file=-
gcloud run services update finops-push --region asia-southeast1   # new revision reads "latest"
```

Update the matching GitHub secret too, so the daily job keeps working.

### Change what the watch covers

Set or clear `GMAIL_WATCH_LABEL_IDS` (GitHub variable and `.env`), then
`finops watch`. See docs/REALTIME.md for the choice.

### Pause push

`gcloud pubsub subscriptions update gmail-finops-push --push-endpoint=""`
switches the subscription to pull, so nothing calls the receiver. The daily
batch keeps working on its own. Re-run `terraform apply` to restore push.
