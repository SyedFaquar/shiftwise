# Snowflake setup

Phase 3 provisions Snowflake with Terraform and loads raw objects with key-pair
service users. No password, private key, or `.tfvars` file belongs in git.

## 30-day trial

1. Start a Snowflake 30-day trial and note the organization name and account
   name from the account URL (`https://<org>-<account>.snowflakecomputing.com`).
2. Create a Terraform admin user that can use `ACCOUNTADMIN`. Prefer key-pair
   authentication over a password.
3. Generate RSA key pairs locally. Keep private keys on disk outside the repo
   or in a password manager. Example:

```bash
openssl genrsa 2048 | openssl pkcs8 -topk8 -inform PEM -out shiftwise_loader.p8 -nocrypt
openssl rsa -in shiftwise_loader.p8 -pubout -out shiftwise_loader.pub
```

Repeat for the transformer, reporter, and Terraform admin users. `.gitignore`
already blocks `*.pem`, `*.key`, and `*.p8` is covered by local secret handling
— still keep those files outside the repository.

4. Create HCP Terraform workspace `shiftwise-snowflake`.

## GitHub Secrets

| Secret | Used by |
| --- | --- |
| `SNOWFLAKE_ORGANIZATION_NAME` | Terraform plan and warehouse jobs |
| `SNOWFLAKE_ACCOUNT_NAME` | Terraform plan and warehouse jobs |
| `SNOWFLAKE_ACCOUNT` | Required `org-account` identifier for the loader and dbt `prod` target |
| `SNOWFLAKE_TERRAFORM_USER` | Terraform admin user |
| `SNOWFLAKE_TERRAFORM_PRIVATE_KEY` | Terraform admin private key PEM |
| `SNOWFLAKE_LOADER_PUBLIC_KEY` | Loader RSA public key |
| `SNOWFLAKE_TRANSFORMER_PUBLIC_KEY` | Transformer RSA public key |
| `SNOWFLAKE_REPORTER_PUBLIC_KEY` | Reporter RSA public key |
| `SNOWFLAKE_USER` | Runtime loader or dbt user, usually `SHIFTWISE_LOADER` or `SHIFTWISE_TRANSFORMER` |
| `SNOWFLAKE_PRIVATE_KEY` | Matching runtime private key PEM |
| `TF_API_TOKEN` / `TF_CLOUD_ORGANIZATION` | HCP Terraform remote state |

Public keys may include PEM headers. Terraform strips the header, footer, and
newlines before sending the key to Snowflake.

## Apply and run prod

```bash
terraform -chdir=infra/terraform/snowflake init
terraform -chdir=infra/terraform/snowflake apply
```

Then export the loader variables and run:

```bash
export SHIFTWISE_WAREHOUSE_TARGET=prod
export SNOWFLAKE_ACCOUNT="<org>-<account>"
export SNOWFLAKE_USER="SHIFTWISE_LOADER"
export SNOWFLAKE_PRIVATE_KEY="$(cat /secure/path/shiftwise_loader.p8)"
make load

export SNOWFLAKE_USER="SHIFTWISE_TRANSFORMER"
export SNOWFLAKE_PRIVATE_KEY="$(cat /secure/path/shiftwise_transformer.p8)"
export SNOWFLAKE_ROLE="TRANSFORMER"
DBT_TARGET=prod make build
```

Local `make load` and `make build` default to DuckDB at `transform/dev.duckdb`
when Snowflake variables are unset. Partial Snowflake configuration raises an
error and does not fall back to DuckDB.

## Load idempotency

The loader records every object in `state/load_manifest.jsonl` with status,
row count, checksum, version, target, and load timestamp. Re-runs skip an
object only when that same target already recorded the key and checksum **and**
the target warehouse table still contains the file. A DuckDB load therefore
does not block a later Snowflake load, and deleting `dev.duckdb` reloads the
same raw objects. Snowflake `COPY` history is not the source of truth; that
history expires after 64 days.

`SNOWFLAKE_ACCOUNT` must be the `<org>-<account>` identifier. dbt `prod` reads
that variable directly and does not fall back to organization and account name.
