locals {
  schemas = toset([
    "RAW",
    "STAGING",
    "INTERMEDIATE",
    "MARTS",
    "REPORTS",
    "OPS",
    "SNAPSHOTS",
  ])

  transform_schemas = toset([
    "STAGING",
    "INTERMEDIATE",
    "MARTS",
    "REPORTS",
    "OPS",
    "SNAPSHOTS",
  ])

  report_schemas = toset([
    "MARTS",
    "REPORTS",
    "OPS",
  ])

  loader_rsa_public_key      = trimspace(replace(replace(replace(var.loader_rsa_public_key, "-----BEGIN PUBLIC KEY-----", ""), "-----END PUBLIC KEY-----", ""), "\n", ""))
  transformer_rsa_public_key = trimspace(replace(replace(replace(var.transformer_rsa_public_key, "-----BEGIN PUBLIC KEY-----", ""), "-----END PUBLIC KEY-----", ""), "\n", ""))
  reporter_rsa_public_key    = trimspace(replace(replace(replace(var.reporter_rsa_public_key, "-----BEGIN PUBLIC KEY-----", ""), "-----END PUBLIC KEY-----", ""), "\n", ""))
}

resource "snowflake_database" "shiftwise" {
  name    = var.database_name
  comment = "Shiftwise Analytics warehouse. RAW is append-only; later layers are rebuilt by dbt."
}

resource "snowflake_schema" "shiftwise" {
  for_each = local.schemas

  database = snowflake_database.shiftwise.name
  name     = each.value
  comment  = "Shiftwise ${each.value} schema"
}

resource "snowflake_resource_monitor" "monthly" {
  name            = "SHIFTWISE_MONTHLY"
  credit_quota    = var.monthly_credit_quota
  frequency       = "MONTHLY"
  start_timestamp = "IMMEDIATELY"
  suspend_trigger = 100
}

resource "snowflake_warehouse" "shiftwise" {
  name             = var.warehouse_name
  warehouse_size   = "XSMALL"
  auto_suspend     = 60
  auto_resume      = "true"
  resource_monitor = snowflake_resource_monitor.monthly.name
  comment          = "XSMALL warehouse for Shiftwise loads and dbt builds."
}

resource "snowflake_stage_internal" "load" {
  name     = "SHIFTWISE_LOAD_STAGE"
  database = snowflake_database.shiftwise.name
  schema   = snowflake_schema.shiftwise["RAW"].name
  comment  = "Internal stage for Parquet PUT and COPY INTO RAW tables."
}

resource "snowflake_account_role" "loader" {
  name    = "LOADER"
  comment = "Write access to SHIFTWISE.RAW and the internal load stage."
}

resource "snowflake_account_role" "transformer" {
  name    = "TRANSFORMER"
  comment = "Read RAW and write STAGING, INTERMEDIATE, MARTS, REPORTS, OPS, and SNAPSHOTS."
}

resource "snowflake_account_role" "reporter" {
  name    = "REPORTER"
  comment = "Read-only access to MARTS, REPORTS, and OPS."
}

resource "snowflake_service_user" "loader" {
  name              = "SHIFTWISE_LOADER"
  default_role      = snowflake_account_role.loader.name
  default_warehouse = snowflake_warehouse.shiftwise.name
  default_namespace = "${snowflake_database.shiftwise.name}.RAW"
  rsa_public_key    = local.loader_rsa_public_key
  comment           = "Service user for the raw warehouse loader. Private key stays in GitHub Secrets."
}

resource "snowflake_service_user" "transformer" {
  name              = "SHIFTWISE_TRANSFORMER"
  default_role      = snowflake_account_role.transformer.name
  default_warehouse = snowflake_warehouse.shiftwise.name
  default_namespace = "${snowflake_database.shiftwise.name}.STAGING"
  rsa_public_key    = local.transformer_rsa_public_key
  comment           = "Service user for dbt transforms. Private key stays in GitHub Secrets."
}

resource "snowflake_service_user" "reporter" {
  name              = "SHIFTWISE_REPORTER"
  default_role      = snowflake_account_role.reporter.name
  default_warehouse = snowflake_warehouse.shiftwise.name
  default_namespace = "${snowflake_database.shiftwise.name}.MARTS"
  rsa_public_key    = local.reporter_rsa_public_key
  comment           = "Read-only service user for marts and reports. Private key stays in GitHub Secrets."
}

resource "snowflake_grant_account_role" "loader_user" {
  role_name = snowflake_account_role.loader.name
  user_name = snowflake_service_user.loader.name
}

resource "snowflake_grant_account_role" "transformer_user" {
  role_name = snowflake_account_role.transformer.name
  user_name = snowflake_service_user.transformer.name
}

resource "snowflake_grant_account_role" "reporter_user" {
  role_name = snowflake_account_role.reporter.name
  user_name = snowflake_service_user.reporter.name
}

resource "snowflake_grant_account_role" "loader_sysadmin" {
  role_name        = snowflake_account_role.loader.name
  parent_role_name = "SYSADMIN"
}

resource "snowflake_grant_account_role" "transformer_sysadmin" {
  role_name        = snowflake_account_role.transformer.name
  parent_role_name = "SYSADMIN"
}

resource "snowflake_grant_account_role" "reporter_sysadmin" {
  role_name        = snowflake_account_role.reporter.name
  parent_role_name = "SYSADMIN"
}

resource "snowflake_grant_privileges_to_account_role" "loader_warehouse" {
  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.loader.name
  on_account_object {
    object_type = "WAREHOUSE"
    object_name = snowflake_warehouse.shiftwise.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "transformer_warehouse" {
  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.transformer.name
  on_account_object {
    object_type = "WAREHOUSE"
    object_name = snowflake_warehouse.shiftwise.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "reporter_warehouse" {
  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.reporter.name
  on_account_object {
    object_type = "WAREHOUSE"
    object_name = snowflake_warehouse.shiftwise.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_database" {
  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.loader.name
  on_account_object {
    object_type = "DATABASE"
    object_name = snowflake_database.shiftwise.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "transformer_database" {
  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.transformer.name
  on_account_object {
    object_type = "DATABASE"
    object_name = snowflake_database.shiftwise.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "reporter_database" {
  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.reporter.name
  on_account_object {
    object_type = "DATABASE"
    object_name = snowflake_database.shiftwise.name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_raw_schema" {
  privileges        = ["USAGE", "CREATE TABLE"]
  account_role_name = snowflake_account_role.loader.name
  on_schema {
    schema_name = snowflake_schema.shiftwise["RAW"].fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_raw_tables" {
  privileges        = ["SELECT", "INSERT"]
  account_role_name = snowflake_account_role.loader.name
  on_schema_object {
    all {
      object_type_plural = "TABLES"
      in_schema          = snowflake_schema.shiftwise["RAW"].fully_qualified_name
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_raw_future_tables" {
  privileges        = ["SELECT", "INSERT"]
  account_role_name = snowflake_account_role.loader.name
  on_schema_object {
    future {
      object_type_plural = "TABLES"
      in_schema          = snowflake_schema.shiftwise["RAW"].fully_qualified_name
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "loader_stage" {
  privileges        = ["READ", "WRITE"]
  account_role_name = snowflake_account_role.loader.name
  on_schema_object {
    object_type = "STAGE"
    object_name = snowflake_stage_internal.load.fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "transformer_raw_schema" {
  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.transformer.name
  on_schema {
    schema_name = snowflake_schema.shiftwise["RAW"].fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "transformer_raw_tables" {
  privileges        = ["SELECT"]
  account_role_name = snowflake_account_role.transformer.name
  on_schema_object {
    all {
      object_type_plural = "TABLES"
      in_schema          = snowflake_schema.shiftwise["RAW"].fully_qualified_name
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "transformer_raw_future_tables" {
  privileges        = ["SELECT"]
  account_role_name = snowflake_account_role.transformer.name
  on_schema_object {
    future {
      object_type_plural = "TABLES"
      in_schema          = snowflake_schema.shiftwise["RAW"].fully_qualified_name
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "transformer_schemas" {
  for_each = local.transform_schemas

  privileges        = ["USAGE", "CREATE TABLE", "CREATE VIEW"]
  account_role_name = snowflake_account_role.transformer.name
  on_schema {
    schema_name = snowflake_schema.shiftwise[each.value].fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "transformer_future_tables" {
  for_each = local.transform_schemas

  privileges        = ["SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE"]
  account_role_name = snowflake_account_role.transformer.name
  on_schema_object {
    future {
      object_type_plural = "TABLES"
      in_schema          = snowflake_schema.shiftwise[each.value].fully_qualified_name
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "reporter_schemas" {
  for_each = local.report_schemas

  privileges        = ["USAGE"]
  account_role_name = snowflake_account_role.reporter.name
  on_schema {
    schema_name = snowflake_schema.shiftwise[each.value].fully_qualified_name
  }
}

resource "snowflake_grant_privileges_to_account_role" "reporter_tables" {
  for_each = local.report_schemas

  privileges        = ["SELECT"]
  account_role_name = snowflake_account_role.reporter.name
  on_schema_object {
    all {
      object_type_plural = "TABLES"
      in_schema          = snowflake_schema.shiftwise[each.value].fully_qualified_name
    }
  }
}

resource "snowflake_grant_privileges_to_account_role" "reporter_future_tables" {
  for_each = local.report_schemas

  privileges        = ["SELECT"]
  account_role_name = snowflake_account_role.reporter.name
  on_schema_object {
    future {
      object_type_plural = "TABLES"
      in_schema          = snowflake_schema.shiftwise[each.value].fully_qualified_name
    }
  }
}
