terraform {
  required_version = ">= 1.6.0"

  required_providers {
    snowflake = {
      source  = "snowflakedb/snowflake"
      version = "~> 2.25"
    }
  }

  # HCP Terraform remote state. Organization comes from TF_CLOUD_ORGANIZATION
  # or from `terraform login`; it is never hardcoded here.
  cloud {
    workspaces {
      name = "shiftwise-snowflake"
    }
  }
}

provider "snowflake" {
  organization_name = var.snowflake_organization_name
  account_name      = var.snowflake_account_name
  user              = var.snowflake_user
  role              = var.snowflake_role
  authenticator     = "SNOWFLAKE_JWT"
  private_key       = var.snowflake_private_key
}
