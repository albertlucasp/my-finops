variable "project_id" {
  description = "The Google Cloud project that already holds your Gmail OAuth client (SETUP.md)."
  type        = string
}

variable "region" {
  description = "Where Cloud Run runs. Singapore sits next to Supabase's ap-southeast-1."
  type        = string
  default     = "asia-southeast1"
}

variable "image" {
  description = "Container image for the receiver, e.g. asia-southeast1-docker.pkg.dev/<project>/finops/finops-push:<git sha>."
  type        = string
}

variable "gmail_address" {
  description = "The mailbox being watched. Notifications for any other mailbox are dropped."
  type        = string
}

variable "supabase_db_host" {
  description = "Supabase session pooler host."
  type        = string
}

variable "supabase_db_user" {
  description = "Supabase session pooler user, postgres.<project-ref>."
  type        = string
}

variable "gmail_client_id" {
  description = "OAuth client id from SETUP.md step 3 (not secret; the client secret is)."
  type        = string
}

variable "billing_account_id" {
  description = "Optional. Your billing account id (XXXXXX-XXXXXX-XXXXXX). When set, a budget alert is created."
  type        = string
  default     = ""
}

variable "budget_amount" {
  description = "Monthly budget, in your billing account's currency, that emails you at 50%, 90% and 100%. 15000 is about USD 1 if the account is in IDR."
  type        = number
  default     = 15000
}

variable "github_repository" {
  description = "owner/name of the repository whose backup workflow may write backups."
  type        = string
  default     = "albertlucasp/my-finops"
}

variable "backup_location" {
  description = "Where backups are stored. US-CENTRAL1 is inside Cloud Storage's free tier (5 GB); a Singapore bucket would cost a fraction of a cent a month for this size."
  type        = string
  default     = "US-CENTRAL1"
}
