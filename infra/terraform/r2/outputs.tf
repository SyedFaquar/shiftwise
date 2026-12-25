output "bucket_name" {
  description = "R2 bucket that stores Shiftwise landing-zone objects."
  value       = cloudflare_r2_bucket.shiftwise.name
}

output "bucket_id" {
  description = "Cloudflare R2 bucket identifier."
  value       = cloudflare_r2_bucket.shiftwise.id
}

output "object_prefixes" {
  description = "Logical prefixes inside the bucket. R2 has no real directories; these are key prefixes."
  value = {
    landing    = "landing/"
    raw        = "raw/"
    quarantine = "quarantine/"
    exports    = "exports/"
    state      = "state/"
  }
}
