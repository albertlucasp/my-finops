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
