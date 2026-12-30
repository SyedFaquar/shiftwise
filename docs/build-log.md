# Shiftwise build log

Record incidents, surprises, and phase outcomes here. Architecture decisions
belong in `docs/adr/`.

## 2026-12-25 — Phase 0: Setup and conventions

- Scaffolded the repository layout, Python tooling (`uv`, `ruff`, `sqlfluff`,
  `pytest`, `pre-commit`), and CI v0.
- Documented engineering conventions in `CLAUDE.md` and `AGENTS.md`.
- Accepted ADR 0001: product data is simulated; public labor-market benchmarks
  are real; zero PII.
- Added the 8-employer roster and config invariant tests.
- Deferred simulator engine logic, Supabase migrations, Terraform, dbt models,
  and the Streamlit app to later phases.
- CI checkout now fetches `refs/pull/<n>/merge` on pull requests so the default
  token can retrieve the merge commit.
- Replaced `actions/checkout@v4` with a SHA-256 `git init` / `git fetch` step.
  The official checkout action initializes a SHA-1 repository, which cannot
  fetch from this SHA-256 remote.

## 2026-12-25 — Phase 1: Simulated product source

- Added the Supabase operational schema and data contract for employers,
  workers, shifts, transfers, payroll runs, and payroll lines.
- Implemented a seeded simulator calibrated with BLS industry quit rates and
  state minimum wages.
- Kept hidden engagement scores out of operational tables.
- Planted extract defects and wrote `defects_manifest.jsonl` as the answer key.
- `make simulate` writes local JSONL and optionally upserts clean tables when
  `SUPABASE_DB_URL` is set. R2 landing stays in Phase 2.
- Supabase credentials now come from the `SUPABASE_DB_URL` GitHub secret.
  `.env.example` was removed. The load workflow is manual
  (`Simulate and load Supabase`).

## 2026-12-25 — Phase 2: Extract and landing

- Added Terraform for the Cloudflare R2 bucket and documented `landing/`,
  `raw/`, `quarantine/`, `exports/`, and `state/` prefixes.
- Implemented incremental Supabase extracts with a 1-hour watermark overlap
  and Parquet writes under `raw/supabase/`.
- Added client HR, settlement, and payroll-deduction contracts, plus landing,
  checksum skip, versioning, quarantine `reason.json`, and the manifest.
- Shipped a thin BLS JOLTS quits-by-industry extractor. DOL, Indeed, and Open
  States stay later-phase work.
- Accepted ADR 0003: watermark overlap instead of log-based CDC. ADR 0002
  already records the operational source schema.
- Expanded Phase 2 tests for watermark boundaries, empty inputs, malformed
  files, retry exhaustion, and landing version edge cases.
- Audited tracked files for hardcoded credentials and found none. Hardened
  `.gitignore`, added gitleaks pre-commit and CI scans, and redacted runtime
  secrets from errors, manifests, and quarantine files.
- Fixed pre-merge review findings: PII hard-reject and payload purge, late
  overlap rows, logical file versioning, recoverable landing, BLS sentinels
  and idempotency, partial R2 config errors, and stricter contract parsing.
- Tightened landing after the latest review: delete from `landing/` only when
  PII is detected, reject unknown columns under a strict allowlist, key
  versions on the full path below `landing/`, catch Parquet `OSError` and
  JSON `OverflowError`, and record a BLS `A -> B -> A` revert as a new
  snapshot.
- Stopped echoing cell values in contract errors, treated invalid hashed
  IDs as metadata-only rejections, allowed previously quarantined files to
  land after a contract update, and stopped sniffing non-data files such
  as `README.md`.

## 2026-12-26 — Address PII leak in file landing

- PR #3 merged with incomplete address-column detection. Exact `address`
  headers were rejected, but compact or abbreviated forms such as
  `homeaddress`, `addressline1`, `addr`, and `city` were treated as ordinary
  extra columns. Those files stayed in `landing/` with raw address values.
- Tightened column matching for compact, prefixed, and suffixed address and
  other PII aliases, sniff Parquet schemas on parse failure, and added
  regression tests that require metadata-only quarantine with no raw PII
  bytes in `quarantine/` or `raw/`.
- `pii_columns()` now returns the matched PII rule tokens rather than raw
  header strings. A headerless CSV whose first row is treated as column
  names can no longer write values such as `12 Oak Street` or `Kansas City`
  into `reason.json` or `state/manifest.jsonl`.

## 2026-12-26 — Phase 3: Warehouse foundation

- Added Snowflake Terraform for `SHIFTWISE`, layer schemas, an `XSMALL`
  warehouse, a monthly credit monitor, least-privilege roles, and RSA
  key-pair service users. Remote state uses HCP workspace
  `shiftwise-snowflake`.
- Implemented `make load` with a DuckDB default and a Snowflake `PUT` /
  `COPY INTO` path. Idempotency uses `state/load_manifest.jsonl` so re-runs
  stay no-ops after Snowflake's 64-day `COPY` history window.
- Initialized the dbt project with DuckDB `dev` and Snowflake `prod`
  targets, source freshness, and `stg_` models for operational tables, BLS
  JOLTS, and landed files. Settlement staging keeps every file version.
- Accepted ADR 0004: DuckDB locally, Snowflake in prod, MotherDuck later as
  a config switch.
- Expanded tests for partial Snowflake config, load idempotency, malformed
  raw objects, settlement versions, late updates, and timezone casts.
- Fixed pre-merge review findings: target-scoped load skips, latest file
  period and numeric versions, dropped-row handling, extract heartbeats,
  landed JSON objects, naive UTC timestamps, full raw object keys, and
  Snowflake `COPY INTO` safeguards.
- Fixed the final pre-merge findings: logical-file versioning, extract-time
  freshness split by Supabase and BLS, DuckDB offset timestamps, and
  `nulls last` ordering for undated files.
- Fixed two targeted pre-merge findings: Snowflake timestamps with a space
  before the offset now parse as timezone-aware, loader sessions force UTC,
  and raw-row inserts commit with `loaded_files` so an interrupted load
  cannot duplicate rows.
- Replaced DuckDB `starts_with` in `file_version_number` with a portable
  `left(...)` prefix check so Snowflake prod can build HR and payroll
  staging models.
- Moved source `freshness` and loaded-at settings under `config` so dbt 1.12
  builds without `PropertyMovedToConfigDeprecation` warnings.

## 2026-12-26 — Phase 4a/4b: Money models, reconciliation, and Maryland report

- Added conformed `dim_employer`, `dim_pay_period`, and `dim_date` models,
  incremental `fct_ewa_transfers`, payroll deduction and settlement facts,
  and `int_ewa__ledger`.
- Added `mart_reconciliation` and `mart_reconciliation_breaks`. A non-zero
  difference on the latest settlement file version fails the build; the same
  difference on an earlier version only warns.
- Documented the running-balance grain trap (`$50` + `$80` + `$60` ≠ `$190`)
  and added a singular test that still-owed equals transfers minus deductions.
- Added the Maryland annual EWA report, field seed, tie-out checks, and ADR
  0005 for the advisory date conflict.
- Simulator now writes clean settlement and payroll-deduction landing files
  and plants settlement defects on selected v1 files.
- Pre-merge review fixes: incremental transfer merges catch late reversals and
  late payroll runs; missing past-due settlement files fail reconciliation;
  breaks cover unknown and reversed-still-settled lines; `as_of` no longer
  leaks future reversals; deduction files are authoritative for a payroll run.
- Second review pass: settlement snapshots resolve each logical file's own
  version, reconciliation uses `reconciliation_as_of` instead of the Maryland
  report `as_of`, and unmapped or wrong-period settlement lines emit breaks.
- Third review pass: logical-file versions are global, so a `v2` correction
  that removes or moves a settlement line replaces the earlier period snapshot.
- Fourth review pass: reversed transfers owe zero, open periods stay pending
  until pay date plus grace, unassigned transfers break after grace, and
  incremental merges pick up corrected payroll-run dates.
- Fifth review pass: transfers with no payroll run wait `unassigned_grace_days`
  (35) before a `missing_pay_period` break, and reversed transfers no longer
  pull that grace window earlier.

## 2026-12-28 — Phase 4c: Exports and Streamlit v1

- Added `export_marts.py` to write marts and reports to `exports/latest/` and
  to file the Maryland report once under
  `exports/filed/<state>/<period>/<run_id>.parquet` with input checksums.
- A re-run with the same `run_id` refuses to overwrite a filed report.
- Streamlit v1 reads only Parquet: Overview health strip, Reconciliation
  drill-down, and the Maryland report with tie-out.
- Measured settlement-defect detection on the small seeded fixture: **6 / 6
  (100%)**. Maryland tie-out: **13 / 13** checks passed.
- Committed sample Parquet and `app/requirements.txt` so the owner can deploy
  on Streamlit Community Cloud. The live URL stays a README placeholder until
  that manual deploy.
- Accepted ADR 0006: the app reads exports, not the warehouse.

## 2026-12-28 — Phase 4c review fixes

- `make publish-landing SOURCE=landing_v1` then `make land`, followed by the
  clean files, is now the documented path. The README flow detects 6 / 6
  settlement defects.
- `make export` only refreshes `exports/latest/`. Filing is
  `make file-report RUN_ID=...`, and an empty report or failed tie-out is
  refused.
- A filing retry uploads a missing remote copy when the checksum matches.
- The app counts distinct break transfers, uses the latest file version for
  dollars, treats old data-through dates as stale, labels committed sample
  data, and busts the Parquet cache when `export_manifest.json` changes.
- Sample Parquet moved to `exports/sample/` so a local export cannot overwrite
  the Community Cloud fixture.

## 2026-12-28 — Phase 4c second review fixes

- README and deploy docs now run `make extract` after `make simulate`. The
  README command test parses that block and runs the documented `make` steps.
- If BLS is unreachable, `make extract` still finishes the operational pull
  and warns. BLS freshness only warns when the extract never landed.
- `make export` stores filed-input checksums in `export_manifest.json`.
  `make file-report` copies those checksums and does not open the warehouse.
- Re-filing reuses an existing checksums file when the content matches aside
  from `filed_at`, and refuses a checksums file whose `report_sha256` does
  not match the report.
- Publishing `landing_v1` skips files whose checksum already landed.

## 2026-12-28 — Phase 4c third review fixes

- Filing refuses an export whose manifest checksum does not match the report
  file. `make export` writes a staging directory and swaps it into
  `exports/latest/` so the manifest and files stay together.
- `make extract` skips BLS only for connection, DNS, timeout, and HTTP 5xx
  failures. Other BLS errors still fail the command.
- Filing locks each run id, writes Parquet and checksums atomically, and
  recovers a partial local file when no sidecar exists. Tie-out refusal uses
  `rpt_md_tieout` rows, not the health flag.
- The app handles unreadable Parquet, includes Parquet mtimes in the cache
  token, and matches stale and reconciliation copy to the actual rules.
- `make file-report` reads Parquet on the calling thread and collects garbage
  before exit so Arrow scanner workers cannot abort the process after a
  successful filing.
- Export publish uses a per-run staging directory, an export lock, and an
  atomic directory exchange so `exports/latest/` stays readable. A missing
  `latest/` is restored from `.latest-previous` when that copy exists.
- Filing checks every manifest-listed Parquet file and checksum. Corrupt
  checksums JSON and invalid report periods raise handled export errors.
- `make extract` treats BLS `REQUEST_NOT_PROCESSED` as an API failure.
- The README landing test stubs BLS with `SHIFTWISE_BLS_FIXTURE` so `make test`
  does not depend on the live BLS API. Production extract still fail-closes on
  `REQUEST_NOT_PROCESSED`.
- `make extract` skips BLS for any `httpx.TransportError`, including proxy
  blocks and dropped connections. HTTP 401, `REQUEST_NOT_PROCESSED`, and
  parser bugs still fail the command.
- Export and filing locks import `fcntl` lazily and fall back to `msvcrt` on
  Windows so other pipeline commands can start.

## 2026-12-30 — Phase 5: Workers, products, and history

- Simulator now writes weekly client HR extracts with role, location, pay
  rate, and status, including planted role, location, and pay changes, a
  worker missing for one extract, and a real termination.
- Added extract-change capture, a check snapshot on current worker
  attributes, and SCD Type 2 `dim_worker`. Missing extract rows stay review
  flags. Only a termination date is an exit.
- Shifts and transfers join the worker window valid on the event date.
  Fan-out tests keep fact row counts unchanged.
- Added daily product usage with a 3-day late-event lookback and adoption
  cohorts that flag immature follow-up months.
- Enforced mart contracts, added grain and money-integrity tests, and
  published Streamlit Adoption plus dbt docs workflow sources.
- Accepted ADR 0007 for SCD2, missing-versus-terminated, lookback, and
  cohort maturity.
