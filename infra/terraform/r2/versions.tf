terraform {
  required_version = ">= 1.6.0"

  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 5.30"
    }
  }

  # HCP Terraform remote state. Organization comes from TF_CLOUD_ORGANIZATION
  # or from `terraform login`; it is never hardcoded here.
  cloud {
    workspaces {
      name = "shiftwise-r2"
    }
  }
}
