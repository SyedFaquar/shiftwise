variable "cloudflare_account_id" {
  description = "Cloudflare account ID that owns the R2 bucket. Supply via TF_VAR_cloudflare_account_id."
  type        = string
}

variable "bucket_name" {
  description = "R2 bucket name for Shiftwise landing, raw, quarantine, exports, and state prefixes."
  type        = string
  default     = "shiftwise-analytics"
}

variable "bucket_location" {
  description = "Optional R2 location hint. Honored only on first create."
  type        = string
  default     = "enam"
}

variable "storage_class" {
  description = "Default storage class for newly uploaded objects."
  type        = string
  default     = "Standard"
}
