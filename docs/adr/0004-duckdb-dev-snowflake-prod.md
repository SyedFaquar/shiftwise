# ADR 0004: DuckDB for local warehouse work, Snowflake for prod

- Status: Accepted
- Date: 2026-12-26
- Deciders: Shiftwise Analytics
- Related: ADR 0003, Phase 3 warehouse foundation

## Context

Phase 3 must load append-only `raw/` objects into a warehouse and build dbt
staging models. The project still has to run on a laptop and in CI without a
live Snowflake trial. Snowflake `COPY` history expires after 64 days, so it
cannot be the idempotency key. Staging SQL also has to stay portable for the
later MotherDuck switch.

## Decision

Shiftwise uses **DuckDB as the default `dev` warehouse** and **Snowflake as
`prod`**.

- `make load` writes the same `raw` tables and metadata columns
  (`_file_name`, `_file_version`, `_file_checksum`, `_loaded_at`) to
  `transform/dev.duckdb` unless Snowflake is fully configured or
  `SHIFTWISE_WAREHOUSE_TARGET=prod`.
- Partial Snowflake configuration raises an error, matching the R2 rule.
- Idempotency lives in `state/load_manifest.jsonl`, not in Snowflake load
  history.
- dbt `profiles.yml` is environment-driven. Staging models use cross-database
  macros so MotherDuck later is a target change.
- Settlement staging keeps every file version. Reconciliation stays in Phase 4.

## Consequences

### Positive

- Local `simulate` → `extract` → `land` → `load` → `build` works without
  Snowflake credentials.
- Re-running `make load` with no new files is a no-op even after 64 days.
- Least-privilege Snowflake roles and key-pair users stay in Terraform.

### Negative

- DuckDB types are stored as strings in `raw` and cast in staging, matching
  the portable COPY path.
- Live Snowflake apply still needs a human-owned trial, key pairs, and GitHub
  Secrets.

### Neutral

- Raw objects in R2 remain append-only. Fixes still happen in dbt.

## Alternatives considered

- Require Snowflake for every local run: rejected because CI and laptop work
  should not depend on a trial account.
- Trust Snowflake `COPY` history for idempotency: rejected because that
  history expires after 64 days.
- Deduplicate settlement files in staging: rejected because version handling
  belongs to the Phase 4 reconciliation table.
