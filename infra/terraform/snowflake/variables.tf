variable "snowflake_organization_name" {
  description = "Snowflake organization name. Supply via TF_VAR_snowflake_organization_name or SNOWFLAKE_ORGANIZATION_NAME."
  type        = string
}

variable "snowflake_account_name" {
  description = "Snowflake account name. Supply via TF_VAR_snowflake_account_name or SNOWFLAKE_ACCOUNT_NAME."
  type        = string
}

variable "snowflake_user" {
  description = "Terraform admin user that authenticates with a key pair. Supply via TF_VAR_snowflake_user."
  type        = string
}

variable "snowflake_role" {
  description = "Role used by Terraform. ACCOUNTADMIN is required to attach a resource monitor."
  type        = string
  default     = "ACCOUNTADMIN"
}

variable "snowflake_private_key" {
  description = "PEM private key for the Terraform admin user. Never commit this value."
  type        = string
  sensitive   = true
}

variable "loader_rsa_public_key" {
  description = "RSA public key for SHIFTWISE_LOADER. PEM headers are stripped automatically. Never commit the matching private key."
  type        = string
}

variable "transformer_rsa_public_key" {
  description = "RSA public key for SHIFTWISE_TRANSFORMER. PEM headers are stripped automatically. Never commit the matching private key."
  type        = string
}

variable "reporter_rsa_public_key" {
  description = "RSA public key for SHIFTWISE_REPORTER. PEM headers are stripped automatically. Never commit the matching private key."
  type        = string
}

variable "monthly_credit_quota" {
  description = "Monthly warehouse credit quota. The resource monitor suspends SHIFTWISE_WH at 100 percent of this quota."
  type        = number
  default     = 10
}

variable "database_name" {
  description = "Shiftwise warehouse database name."
  type        = string
  default     = "SHIFTWISE"
}

variable "warehouse_name" {
  description = "Shiftwise warehouse name."
  type        = string
  default     = "SHIFTWISE_WH"
}
