# Operational source contract

These tables are the Phase 1 product source. Clean copies are written to
`simulator/output/operational/` and optionally upserted to Supabase. Dirty
extract copies live in `simulator/output/extract/` with
`defects_manifest.jsonl`.

Worker identifiers are SHA-256 hashes. The source stores no person names, SSNs,
or bank details.

Phase 2 adds `updated_at` on every operational table so incremental extracts
can watermark on that column. Grain is unchanged. Naive timestamps without an
explicit offset are treated as UTC in staging.

## employers

- Grain: one row = one employer
- Primary key: `employer_id`
- Source: `simulator/config/employers.yaml`

## workers

- Grain: one row = one worker employment spell
- Primary key: `worker_id`
- `worker_id` is a hashed ID. A rehire after termination gets a new spell ID.
- `terminated_date` is null while the spell is active.

## shifts

- Grain: one row = one shift
- Primary key: `shift_id`
- `gross_pay_usd` = `hours_worked` * `hourly_wage_usd`
- No shifts occur before the employer `go_live_date`.

## transfers

- Grain: one row = one earned-wage transfer
- Primary key: `transfer_id`
- Amounts are limited to a share of accrued unpaid wages in the open pay period.
- Status values: `settled`

## payroll_runs

- Grain: one row = one employer pay period
- Primary key: `payroll_run_id`
- Pay frequency comes from the employer roster: `weekly` or `biweekly`.

## payroll_lines

- Grain: one row = one worker in one payroll run
- Primary key: `payroll_line_id`
- `net_pay_usd` = `gross_pay_usd` - `transfer_deduction_usd`
- Do not sum running balances from this table. Aggregate shift and transfer
  events, then compute pay.

## Non-operational outputs

- `simulator/output/simulator_truth/hidden_engagement.jsonl`: one row = one
  worker spell engagement score. Not loaded to Supabase.
- `simulator/output/extract/defects_manifest.jsonl`: one row = one planted
  defect in the dirty extract.
- `simulator/output/checksums.json`: SHA-256 hashes for idempotent re-runs.
