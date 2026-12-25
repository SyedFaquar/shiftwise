# Secret handling

Shiftwise keeps credentials out of git, logs, manifests, and quarantine files.

## Policy

- Do not commit `.env`, `.env.*`, `*.tfvars`, `*.tfvars.json`, Terraform state,
  private keys, cloud credential files, or files whose names contain
  `credentials` or `secret`.
- Read database, R2, Cloudflare, HCP Terraform, and BLS credentials only from
  environment variables. In GitHub Actions those values come from GitHub
  Secrets.
- Never print a connection string, API key, token, or password. Runtime errors
  redact those values before they reach stderr.
- Landing manifests and quarantine `reason.json` files store file metadata and
  contract failures only. They must never include credential values.
- CI runs gitleaks on the repository contents and, on pull requests, on the
  diff against the base branch. Pre-commit runs the same scanner on staged
  changes.

## Runtime sources

| Secret | Source |
| --- | --- |
| `SUPABASE_DB_URL` / `SUPABASE_RO_DB_URL` | Environment or GitHub Secrets |
| `R2_BUCKET` / `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` / `R2_ACCOUNT_ID` / `R2_ENDPOINT_URL` | Environment or GitHub Secrets |
| `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` | Environment or GitHub Secrets |
| `TF_API_TOKEN` / `TF_TOKEN_app_terraform_io` / `TF_CLOUD_ORGANIZATION` | Environment or GitHub Secrets |
| `BLS_API_KEY` | Optional environment or GitHub Secrets |
| `ANTHROPIC_API_KEY` / `CLAUDE_CODE_OAUTH_TOKEN` | Optional GitHub Secrets for the agent CI loop |
| `AGENT_LOOP_TOKEN` | Optional fine-grained PAT for agent-fix pushes |

Local extract and land runs can use the filesystem backend when no R2 variables
are set. If any R2 variable is set, every required R2 variable must be present;
partial R2 configuration raises an error and does not fall back to local disk.

## PII rejection

If a landing file contains a PII column, including compact aliases and nested
JSON keys, the pipeline writes only a metadata `reason.json` record: filename,
checksum, timestamp, and matched column names. The original payload is deleted
from `landing/` and is never copied to `raw/` or `quarantine/`.

Unrecognized folders, unparseable files, and extra non-contract columns are
also metadata-only rejections. Those payloads are never copied into
`quarantine/`. A non-PII original stays in `landing/` so a mistyped drop can
be recovered.
