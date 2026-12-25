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
| `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` / `R2_ACCOUNT_ID` | Environment or GitHub Secrets |
| `CLOUDFLARE_API_TOKEN` / `CLOUDFLARE_ACCOUNT_ID` | Environment or GitHub Secrets |
| `TF_API_TOKEN` / `TF_CLOUD_ORGANIZATION` | Environment or GitHub Secrets |
| `BLS_API_KEY` | Optional environment or GitHub Secrets |

Local extract and land runs can use the filesystem backend when R2 variables
are unset. That path needs no cloud credentials.
