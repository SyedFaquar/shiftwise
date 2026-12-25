# ADR 0002: Operational source schema and local-first simulator

- Status: Accepted
- Date: 2026-12-25
- Deciders: Shiftwise Analytics
- Related: ADR 0001, Phase 1 simulated product source

## Context

Phase 1 must create a reproducible operational source for the fictional
earned-wage access product. Later phases extract, land, warehouse, and model
that source. The project also needs to run in CI and on a laptop without live
Supabase or Cloudflare credentials.

ADR 0001 requires seeded generation, hashed worker IDs, zero PII, industry quit
calibration, state minimum wages, a hidden engagement score, and a planted
defects answer key.

## Decision

Phase 1 writes a **local-first operational source** and treats Supabase as an
optional load target.

- `make simulate` always generates seeded JSONL under `simulator/output/`.
- Clean operational tables match the Supabase schema in
  `supabase/migrations/`.
- A dirty extract copy plus `defects_manifest.jsonl` is the data-quality answer
  key for later quarantine work.
- Hidden engagement scores stay in `simulator_truth/` and are not loaded into
  operational tables.
- If `SUPABASE_DB_URL` is set from GitHub Secrets, the simulator applies
  migrations and upserts the clean tables. If it is unset, generation still
  succeeds.
- Cloudflare R2 landing stays in Phase 2.

Operational grain:

- `employers`: one row = one employer
- `workers`: one row = one worker employment spell
- `shifts`: one row = one shift
- `transfers`: one row = one earned-wage transfer
- `payroll_runs`: one row = one employer pay period
- `payroll_lines`: one row = one worker in one payroll run

## Consequences

### Positive

- CI can test the simulator without cloud secrets.
- Re-runs with the same seed overwrite local output with identical checksums.
- Later DQ work can score planted defects against a known manifest.

### Negative

- Local JSONL is the Phase 1 system of record until Phase 2 lands files in R2.
- A live Supabase project is optional, so schema drift is only caught when a
  database URL is configured.

### Neutral

- Phase 1 uses documented calibration constants, not live API pulls. Phase 2
  adds a thin BLS JOLTS extract; remaining public sources stay later work.

## Alternatives considered

- Require Supabase for every simulate run: rejected because CI and local setup
  should not depend on cloud credentials.
- Write R2 objects in Phase 1: rejected because landing zones and Terraform are
  Phase 2.
- Store the hidden engagement score on `workers`: rejected because product
  analytics should not treat a simulator latent variable as an operational field.
