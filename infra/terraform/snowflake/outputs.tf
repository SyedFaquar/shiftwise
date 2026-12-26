output "database_name" {
  description = "Shiftwise warehouse database."
  value       = snowflake_database.shiftwise.name
}

output "warehouse_name" {
  description = "XSMALL warehouse used by loader and dbt roles."
  value       = snowflake_warehouse.shiftwise.name
}

output "schemas" {
  description = "Warehouse schemas provisioned in SHIFTWISE."
  value       = sort(tolist(local.schemas))
}

output "resource_monitor" {
  description = "Monthly credit monitor that suspends the warehouse at 100 percent quota."
  value       = snowflake_resource_monitor.monthly.name
}

output "load_stage" {
  description = "Internal stage used by PUT and COPY INTO."
  value       = snowflake_stage_internal.load.fully_qualified_name
}

output "roles" {
  description = "Least-privilege warehouse roles."
  value = {
    loader      = snowflake_account_role.loader.name
    transformer = snowflake_account_role.transformer.name
    reporter    = snowflake_account_role.reporter.name
  }
}

output "service_users" {
  description = "Key-pair service users. Private keys are never stored in Terraform outputs."
  value = {
    loader      = snowflake_service_user.loader.name
    transformer = snowflake_service_user.transformer.name
    reporter    = snowflake_service_user.reporter.name
  }
}
