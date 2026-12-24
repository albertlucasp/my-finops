# Everything the near-real-time path needs in Google Cloud, and nothing else.
# Each block says what problem it solves; docs/adr/ has the longer why.
#
# Secret VALUES are never in Terraform (they'd land in the state file in
# plain text). Terraform creates empty secrets; you add the values with
# gcloud. See docs/REALTIME.md for the order of steps.

data "google_project" "this" {}

locals {
  pubsub_agent = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
  # A fixed audience string instead of the service URL: the URL only exists
  # after the service is created, and the service needs the audience as an
  # env var, which would be a dependency loop.
  push_audience = "finops-push"
  secrets       = ["finops-db-password", "finops-gmail-client-secret", "finops-gmail-refresh-token"]
}

# -- APIs -----------------------------------------------------------------------
resource "google_project_service" "apis" {
  for_each = toset(concat(
    ["run.googleapis.com", "pubsub.googleapis.com", "secretmanager.googleapis.com",
      "artifactregistry.googleapis.com", "cloudbuild.googleapis.com", "iam.googleapis.com",
    "iamcredentials.googleapis.com", "sts.googleapis.com", "storage.googleapis.com"],
    var.billing_account_id == "" ? [] : ["billingbudgets.googleapis.com"],
  ))
  service            = each.value
  disable_on_destroy = false
}

# -- Identities: one per job, each with only the permission it needs -------------
resource "google_service_account" "run" {
  account_id   = "finops-run"
  display_name = "finops push receiver (runtime)"
  description  = "What the Cloud Run service runs as. Can read its three secrets, nothing else."
}

resource "google_service_account" "invoker" {
  account_id   = "finops-push-invoker"
  display_name = "finops Pub/Sub push identity"
  description  = "What Pub/Sub signs push requests as. Can invoke the receiver, nothing else."
}

# -- Secrets (values added by you with gcloud, never by Terraform) ----------------
resource "google_secret_manager_secret" "s" {
  for_each  = toset(local.secrets)
  secret_id = each.value
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "run_reads" {
  for_each  = google_secret_manager_secret.s
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.run.email}"
}

# -- Where the container image lives ------------------------------------------
resource "google_artifact_registry_repository" "images" {
  repository_id = "finops"
  format        = "DOCKER"
  location      = var.region
  # Keep the 3 newest images so storage stays inside the free 0.5 GB.
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 3
    }
  }
  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "604800s"
    }
  }
  depends_on = [google_project_service.apis]
}

# -- The receiver --------------------------------------------------------------
resource "google_cloud_run_v2_service" "push" {
  name             = "finops-push"
  location         = var.region
  ingress          = "INGRESS_TRAFFIC_ALL" # Pub/Sub reaches it over the internet...
  custom_audiences = [local.push_audience]
  # ...but no allUsers invoker binding exists, so Google rejects any request
  # without a token from an account granted roles/run.invoker below.

  template {
    service_account = google_service_account.run.email
    timeout         = "120s"

    scaling {
      min_instance_count = 0 # nothing runs, or bills, between emails
      max_instance_count = 1 # a flood of requests can't multiply the cost
    }

    containers {
      image = var.image

      resources {
        limits   = { cpu = "1", memory = "512Mi" }
        cpu_idle = true # CPU billed only while handling a request
      }

      dynamic "env" {
        for_each = {
          SUPABASE_DB_HOST     = var.supabase_db_host
          SUPABASE_DB_USER     = var.supabase_db_user
          SUPABASE_DB_SSLMODE  = "require"
          GMAIL_CLIENT_ID      = var.gmail_client_id
          GMAIL_ADDRESS        = var.gmail_address
          PUSH_AUDIENCE        = local.push_audience
          PUSH_SERVICE_ACCOUNT = google_service_account.invoker.email
          LOG_FORMAT           = "json"
        }
        content {
          name  = env.key
          value = env.value
        }
      }

      dynamic "env" {
        for_each = {
          SUPABASE_DB_PASSWORD = "finops-db-password"
          GMAIL_CLIENT_SECRET  = "finops-gmail-client-secret"
          GMAIL_REFRESH_TOKEN  = "finops-gmail-refresh-token"
        }
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.s[env.value].secret_id
              version = "latest"
            }
          }
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.run_reads]
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  name     = google_cloud_run_v2_service.push.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.invoker.email}"
}

# -- Pub/Sub ---------------------------------------------------------------------
resource "google_pubsub_topic" "gmail" {
  name                       = "gmail-finops"
  message_retention_duration = "86400s"
  depends_on                 = [google_project_service.apis]
}

# Gmail publishes as this Google-owned account; it needs permission on our topic.
resource "google_pubsub_topic_iam_member" "gmail_publishes" {
  topic  = google_pubsub_topic.gmail.id
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:gmail-api-push@system.gserviceaccount.com"
}

# Dead letters: a notification that fails 10 deliveries in a row is parked
# here instead of being retried forever. Its content is only a historyId, so
# nothing is lost: the next successful sync or the daily search picks the
# emails up. The value is that a stuck failure stops burning retries and
# stays visible (see docs/RUNBOOK.md).
resource "google_pubsub_topic" "dead_letter" {
  name                       = "gmail-finops-dead-letter"
  message_retention_duration = "604800s"
  depends_on                 = [google_project_service.apis]
}

resource "google_pubsub_subscription" "dead_letter" {
  name                       = "gmail-finops-dead-letter-sub"
  topic                      = google_pubsub_topic.dead_letter.id
  message_retention_duration = "604800s"
  expiration_policy {
    ttl = "" # never expire
  }
}

resource "google_pubsub_subscription" "push" {
  name                       = "gmail-finops-push"
  topic                      = google_pubsub_topic.gmail.id
  ack_deadline_seconds       = 120
  message_retention_duration = "604800s"

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.push.uri}/pubsub/push"
    oidc_token {
      service_account_email = google_service_account.invoker.email
      audience              = local.push_audience
    }
  }

  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "600s"
  }

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead_letter.id
    max_delivery_attempts = 10
  }

  expiration_policy {
    ttl = "" # never expire, even if no email arrives for a month
  }

  depends_on = [google_cloud_run_v2_service_iam_member.invoker]
}

# Pub/Sub's own service agent moves messages to the dead-letter topic, mints
# the push tokens, and must be allowed to do both.
resource "google_pubsub_topic_iam_member" "agent_dead_letters" {
  topic  = google_pubsub_topic.dead_letter.id
  role   = "roles/pubsub.publisher"
  member = local.pubsub_agent
}

resource "google_pubsub_subscription_iam_member" "agent_acks_source" {
  subscription = google_pubsub_subscription.push.id
  role         = "roles/pubsub.subscriber"
  member       = local.pubsub_agent
}

resource "google_service_account_iam_member" "agent_mints_tokens" {
  service_account_id = google_service_account.invoker.name
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = local.pubsub_agent
}

# -- Cost guard (optional) -----------------------------------------------------
resource "google_billing_budget" "finops" {
  count           = var.billing_account_id == "" ? 0 : 1
  billing_account = var.billing_account_id
  display_name    = "finops"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      # No currency code: it uses your billing account's currency.
      units = tostring(var.budget_amount)
    }
  }

  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.9
  }
  threshold_rules {
    threshold_percent = 1.0
  }

  depends_on = [google_project_service.apis]
}
