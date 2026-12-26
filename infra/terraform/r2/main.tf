# One R2 bucket holds every Shiftwise object prefix. Prefixes are logical
# folders, not separate buckets:
#
#   landing/     inbound client files waiting for contract checks
#   raw/         append-only accepted extracts (Supabase, files, public APIs)
#   quarantine/  files that failed a data contract, plus reason.json
#   exports/     later-phase mart and regulatory extracts
#   state/       watermarks.json and the landing manifest
#
# Raw objects are append-only. Fixes happen in dbt, never by editing a landed key.

resource "cloudflare_r2_bucket" "shiftwise" {
  account_id    = var.cloudflare_account_id
  name          = var.bucket_name
  location      = var.bucket_location
  storage_class = var.storage_class
}
