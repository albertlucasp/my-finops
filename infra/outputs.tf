output "gmail_push_topic" {
  description = "Put this in GMAIL_PUSH_TOPIC (.env and the GitHub variable)."
  value       = google_pubsub_topic.gmail.id
}

output "service_url" {
  value = google_cloud_run_v2_service.push.uri
}

output "image_repository" {
  description = "Push the receiver image here."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

# The three values below go into GitHub repository VARIABLES (not secrets:
# none of them grants access on its own) for the backup workflow.
output "gcp_backup_bucket" {
  value = google_storage_bucket.backups.name
}

output "gcp_backup_service_account" {
  value = google_service_account.backup.email
}

output "gcp_workload_identity_provider" {
  value = google_iam_workload_identity_pool_provider.github.name
}
