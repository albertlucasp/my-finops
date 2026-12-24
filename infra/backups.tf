# Off-site backups, written nightly by .github/workflows/backup.yml.
#
# GitHub proves who it is with a short-lived OIDC token and Google swaps it
# for a short-lived credential (Workload Identity Federation). No long-lived
# Google key exists anywhere, so there's nothing to leak or rotate.

resource "google_storage_bucket" "backups" {
  name                        = "${var.project_id}-finops-backups"
  location                    = var.backup_location
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced" # can never be made public by mistake

  lifecycle_rule {
    condition {
      age = 30
    }
    action {
      type = "Delete"
    }
  }
  depends_on = [google_project_service.apis]
}

resource "google_service_account" "backup" {
  account_id   = "finops-backup"
  display_name = "finops nightly backup (GitHub Actions)"
  description  = "Can create objects in the backup bucket. Cannot read, list or delete them."
}

resource "google_storage_bucket_iam_member" "backup_writes" {
  bucket = google_storage_bucket.backups.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.backup.email}"
}

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  depends_on                = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "my-finops"
  display_name                       = "my-finops backup workflow"

  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.workflow"   = "assertion.job_workflow_ref"
  }
  # Only the backup workflow in this one repository can get in. A pull request
  # from a fork can't request a token at all, and other workflows don't match.
  attribute_condition = "assertion.repository == '${var.github_repository}' && assertion.job_workflow_ref.startsWith('${var.github_repository}/.github/workflows/backup.yml@')"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }
}

resource "google_service_account_iam_member" "github_becomes_backup" {
  service_account_id = google_service_account.backup.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}
