# 0005. Terraform for the cloud pieces, state on your laptop

**Status:** accepted (Dec 2026)

## Context
The push path needs about 20 Google Cloud resources (topic, subscriptions,
service, three IAM roles per identity, secrets, registry). Click-ops or a
list of `gcloud` commands drifts and can't be reviewed.

## Decision
- `infra/` describes every resource in Terraform; CI checks formatting and
  validity on every PR. `terraform plan` runs on your laptop before an apply,
  because it needs your Google credentials.
- Secret **values** are never in Terraform (they'd be stored in plain text in
  the state). Terraform makes empty secrets; you add values with `gcloud`.
- State is a local file, git-ignored.

## Alternatives considered
- **Remote state in a GCS bucket:** the norm for teams (locking, no lost
  file). For one person on one laptop it adds a bucket to bootstrap. Move to
  it if you ever apply from CI or a second machine.
- **gcloud scripts:** fewer concepts, but no plan/diff before a change and no
  record of what exists.

## Consequences
- Lose the state file and Terraform forgets what it made (the resources keep
  running; `terraform import` brings them back). Keep a backup of
  `infra/terraform.tfstate`.
