# ADR 0007: Worker history, missing extracts, and usage cohorts

- Status: Accepted
- Date: 2026-12-30
- Deciders: Shiftwise Analytics
- Related: ADR 0004, ADR 0006, Phase 5 workers, products, and history

## Context

Phase 5 tracks how workers change over time and how employers adopt the
earned-wage product. Weekly client HR extracts can omit a worker without
that worker having left. Usage events can arrive a few days late. Cohort
follow-up months near the data-through date do not yet have a full month of
history. The warehouse still has to run on DuckDB and Snowflake.

## Decision

Shiftwise uses SCD Type 2 worker windows reconstructed from weekly HR
extracts, with a dbt check snapshot on the current row.

- `int_workers__extract_changes` compares each weekly extract with the
  previous extract for the same employer. Change types are `new`, `changed`,
  and `missing`.
- A worker missing from an extract is flagged `needs_review`. Absence is not
  a termination. Only a termination date counts as an exit.
- `int_workers__current` and `workers_snapshot` carry forward the last-known
  role, location, pay rate, and status when a worker is missing from the
  latest extract. Operational defaults apply only when the worker never
  appeared in a weekly extract. A missing week must not open a snapshot
  change.
- A worker who returns after a missing week is labeled `new` relative to the
  previous extract, because that extract did not contain the worker.
- `workers_snapshot` uses the check strategy on role, location, pay rate,
  and status, and does not invalidate hard deletes.
- `dim_worker` is one row per worker and validity window, with `valid_from`,
  `valid_to`, and `is_current`. The first extract window starts on the hire
  date. Later windows start on the extract date of the change. `valid_to` is
  exclusive. Facts join the window valid on the event date.
- The latest `dim_worker` window stays `is_current` after termination. The
  window remains open because no later HR version exists; `terminated_date`
  and `employment_status` record the exit.
- When no weekly extract exists, `dim_worker` falls back to the operational
  worker spell so Phase 4 money fixtures still build.
- Product usage is `ewa`: a settled or reversed transfer on a day the worker
  was employed and enrolled. Incremental usage models reprocess a 3-day
  lookback for late events.
- `mart_adoption_cohorts` adoption_rate is cohort workers divided by workers
  enrolled at that employer on or before the last day of the first-use month
  and not terminated before that month started. Late first use still uses
  that enrolled population. `is_mature` is true only after one full follow-up
  month. The Adoption page greys out immature rows and excludes them from
  averages.
- The row-count anomaly test compares today with a zero-filled trailing 7
  calendar days. It skips when fewer than 7 calendar days of history exist.
  A zero trailing average fails when today has any rows. The test is attached
  to `fct_shifts`, where daily volume is large enough for a 50-200% band.
  Product-usage days are often 0-2 events, so that fact keeps grain and
  relationship tests instead of the volume band.

## Consequences

### Positive

- Role, location, pay, and status history is queryable without treating a
  dropped extract row as a quit.
- Point-in-time joins keep fact grain stable.
- Late events inside three days still land on incremental re-runs.

### Negative

- Events later than the 3-day lookback need a full refresh.
- Sample Parquet must include `mart_adoption_cohorts` for Community Cloud.

### Neutral

- Operational worker extracts stay current-state. History lives in weekly
  HR files and `dim_worker`.

## Alternatives considered

- Treat a missing extract row as termination: rejected because weekly files
  can drop a worker who later returns.
- Snapshot-only SCD2 without weekly reconstruction: rejected because a
  single `dbt build` would not replay historical extracts into two
  `dim_worker` rows after a role change.
- Average immature cohorts into headline rates: rejected because short
  follow-up understates repeat use.
