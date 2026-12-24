terraform {
  required_version = ">= 1.6"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.0"
    }
  }

  # State stays on your laptop (terraform.tfstate, git-ignored). For one
  # person and one project that's enough; see docs/adr/0005-terraform.md for
  # when to move it to a bucket.
}

provider "google" {
  project = var.project_id
  region  = var.region
}
