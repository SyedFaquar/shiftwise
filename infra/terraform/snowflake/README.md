# Shiftwise Snowflake warehouse

Terraform for the Phase 3 Snowflake warehouse: database `SHIFTWISE`, schemas,
an `XSMALL` warehouse, a monthly credit monitor, least-privilege roles, and
RSA key-pair service users.

## Remote state

State lives in HCP Terraform workspace `shiftwise-snowflake`. Set:

- `TF_CLOUD_ORGANIZATION` — HCP Terraform organization
- `TF_API_TOKEN` — HCP Terraform API token stored as a GitHub Secret
- `TF_TOKEN_app_terraform_io` — Terraform CLI auth variable; CI maps `TF_API_TOKEN` onto this name
- `TF_VAR_snowflake_organization_name` / `SNOWFLAKE_ORGANIZATION_NAME`
- `TF_VAR_snowflake_account_name` / `SNOWFLAKE_ACCOUNT_NAME`
- `TF_VAR_snowflake_user` — Terraform admin user
- `TF_VAR_snowflake_private_key` — admin private key PEM
- `TF_VAR_loader_rsa_public_key`
- `TF_VAR_transformer_rsa_public_key`
- `TF_VAR_reporter_rsa_public_key`

Do not commit private keys, public-key files that sit next to private keys,
tokens, or `*.tfvars` files. Credentials stay in GitHub Secrets. See
[docs/snowflake-setup.md](../../../docs/snowflake-setup.md).

## Objects

| Object | Role |
| --- | --- |
| `SHIFTWISE` | Warehouse database |
| `RAW` … `SNAPSHOTS` | Layer schemas |
| `SHIFTWISE_WH` | `XSMALL`, `auto_suspend = 60`, `auto_resume = true` |
| `SHIFTWISE_MONTHLY` | Suspends the warehouse at 100% of `monthly_credit_quota` |
| `LOADER` / `TRANSFORMER` / `REPORTER` | Least-privilege roles |
| `SHIFTWISE_LOADER` and siblings | Service users with RSA public keys |

## Local commands

```bash
terraform -chdir=infra/terraform/snowflake fmt -check
terraform -chdir=infra/terraform/snowflake init -backend=false
terraform -chdir=infra/terraform/snowflake validate
```

`terraform plan` needs the credentials above. CI skips plan when they are unset
and still runs `fmt` and `validate`.

The HCP Terraform workspace must use **local execution mode**, or the Snowflake
admin key must be set as a workspace variable. Otherwise remote runs never
receive the key from the CI job.
