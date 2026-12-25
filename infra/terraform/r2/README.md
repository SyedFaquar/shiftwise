# Shiftwise R2 landing bucket

Terraform for the Cloudflare R2 bucket used by Phase 2 extract and landing.

## Remote state

State lives in HCP Terraform workspace `shiftwise-r2`. Set:

- `TF_CLOUD_ORGANIZATION` — HCP Terraform organization
- `TF_API_TOKEN` — HCP Terraform API token stored as a GitHub Secret
- `TF_TOKEN_app_terraform_io` — Terraform CLI auth variable; CI maps `TF_API_TOKEN` onto this name
- `CLOUDFLARE_API_TOKEN` — Cloudflare API token with R2 write access
- `TF_VAR_cloudflare_account_id` — Cloudflare account ID

Do not commit tokens, account IDs, or `*.tfvars` files. Credentials stay in
GitHub Secrets.

## Prefixes

| Prefix | Role |
| --- | --- |
| `landing/` | Inbound client files before contract checks |
| `raw/` | Append-only accepted extracts |
| `quarantine/` | Parseable contract-failure payloads plus metadata `reason.json` |
| `exports/` | Later-phase mart and report files |
| `state/` | `watermarks.json` and the landing manifest |

## Local commands

```bash
terraform -chdir=infra/terraform/r2 fmt -check
terraform -chdir=infra/terraform/r2 init -backend=false
terraform -chdir=infra/terraform/r2 validate
```

`terraform plan` needs the credentials above. CI skips plan when they are unset.

The HCP Terraform workspace must use **local execution mode**, or
`CLOUDFLARE_API_TOKEN` must be set as a workspace environment variable.
Otherwise remote runs never receive the Cloudflare token from the CI job.
