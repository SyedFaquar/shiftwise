# Shiftwise Analytics

> **Simulated Data Notice**
>
> Employer, worker, shift, transfer, and payroll data in this project are
> **synthetically generated** for a fictional earned-wage access app. Public
> labor-market benchmarks (BLS JOLTS, DOL, Indeed, and Open States) are **real**.
> See [ADR 0001](docs/adr/0001-simulated-product-data.md).

Shiftwise Analytics is a phased warehouse and reporting project. A seeded
simulator produces operational product events. A pipeline lands those events and
public benchmarks, dbt models them, and a Streamlit app reads consumer marts
from Parquet exports.

**Live app:** [https://shiftwise-pddzmjcfkpkcpkjuale8kf.streamlit.app/](https://shiftwise-pddzmjcfkpkcpkjuale8kf.streamlit.app/)

## Architecture

```mermaid
flowchart LR
  simulator[Simulator] --> supabase[Supabase]
  simulator --> r2Landing[R2 landing]
  publicApis[Public APIs] --> pipeline[Pipeline extract / land / load]
  supabase --> pipeline
  r2Landing --> pipeline
  pipeline --> r2Zones[R2 raw / quarantine / exports]
  r2Zones --> warehouse[Warehouse: Snowflake then MotherDuck]
  warehouse --> exports[Parquet exports]
  exports --> streamlit[Streamlit app]
  warehouse --> dbtDocs[dbt docs]
```

## Roadmap

| Phase | Focus | Outcome |
| --- | --- | --- |
| 0 | Setup and conventions | Repo scaffold, CI, ADRs, employer roster |
| 1 | Simulated product source | Seeded simulator and Supabase operational schema |
| 2 | Extract and landing | Terraform R2 prefixes, incremental Supabase pulls, file contracts, and a thin BLS JOLTS extract |
| 3 | Warehouse foundation | Snowflake Terraform, raw loader, dbt project, and staging models |
| 4 | Money models, reconciliation, and Streamlit v1 | Reconciliation marts, Maryland report, Parquet exports, and the first app |
| 5 | Workers, products, and history | SCD Type 2 workers, usage cohorts, and dbt docs |
| 6 | Analytics | Remaining public extracts, client ROI, and the Nevada report |
| 7 | Automation | Nightly runs, alerts, and MotherDuck as a config switch |
| 8 | Production hardening | Failure drills, case study, and operational runbooks |

## Quickstart

```bash
make setup
make lint
make test
make simulate
make extract
make publish-landing SOURCE=landing_v1
make land
make publish-landing SOURCE=landing_clean
make land
make load
make build
make export
make file-report RUN_ID=md-2026-annual
make publish-app-data
make app
```

`make setup` runs `uv sync`. `make simulate` writes seeded operational JSONL to
`simulator/output/`, defective settlement v1 files under
`simulator/output/landing_v1/`, and clean settlement and payroll-deduction
files under `simulator/output/landing_clean/`. Land the v1 files first, then
the clean files: both sets use the same file names, so each publish needs its
own `make land`. `make extract` pulls operational tables and BLS JOLTS quits
into local storage or Cloudflare R2. If the BLS site is unreachable,
`make extract` still finishes the operational pull and prints a warning; the
Phase 4 money models and Maryland report do not need BLS. Re-running the
quickstart skips `landing_v1` files that already landed, so settlement versions
do not pile up. `make land` validates files in `landing/` against a strict column allowlist
and writes accepted objects to `raw/`. Parseable contract failures can copy to `quarantine/`. PII,
unparseable, unknown-folder, and extra-column rejections keep only metadata
`reason.json`. `make load` copies new `raw/` objects into DuckDB by default,
or into Snowflake when key-pair variables are set. `make build` runs
`dbt build` for staging, money models, reconciliation marts, and the
Maryland annual report, then source freshness. `make export` writes marts and
reports to `exports/latest/`. `make file-report RUN_ID=...` files the Maryland
report once under `exports/filed/md/<period>/<run_id>.parquet` and refuses an
empty report or a failed tie-out. `make publish-app-data` copies the
app-required tables from a complete, verified `exports/latest/` into
`exports/published/` for Community Cloud.
`make app` starts Streamlit against `exports/latest/` when present, otherwise
the committed published export in `exports/published/`, otherwise the sample
in `exports/sample/`. The app never queries DuckDB or Snowflake.
Supabase loads use the
`SUPABASE_DB_URL` GitHub secret through the **Simulate and load Supabase**
workflow. R2 access uses `R2_BUCKET`, `R2_ACCESS_KEY_ID`,
`R2_SECRET_ACCESS_KEY`, and either `R2_ACCOUNT_ID` or `R2_ENDPOINT_URL`.
Snowflake setup is documented in [docs/snowflake-setup.md](docs/snowflake-setup.md).
Never commit secrets. Credential handling is documented in
[docs/security.md](docs/security.md).

## Repository layout

```text
.claude/commands/     AI command prompts for grain, models, and tie-out
docs/                 ADRs, data contracts, analysis briefs, build log
simulator/            Product-data simulator and employer config
pipeline/             Extract, land, and load jobs
transform/            dbt project, DuckDB dev target, and staging models
app/                  Streamlit v1: Overview, Reconciliation, and State report
exports/sample/       Committed sample Parquet fallback
exports/published/    Committed full-run Parquet for Community Cloud
exports/latest/       Local `make export` output, gitignored
supabase/migrations/  Operational schema
infra/terraform/      Cloudflare R2, Snowflake warehouse, and HCP Terraform remote state
tests/                Pytest suite
```

## Grain trap: never sum running balances

A worker who draws earned wages can show a running outstanding balance of
`$50`, then `$80`, then `$60` after a payroll recovery. Summing those
snapshots produces `$190`. The correct outstanding amount is the latest
balance, `$60`, or equivalently the sum of transfer events minus the sum of
recovery events. Shiftwise marts aggregate events and then compute still-owed
amounts. They do not `sum()` a running-balance column.

## Conventions

Engineering rules live in [CLAUDE.md](CLAUDE.md) and [AGENTS.md](AGENTS.md).
Secret-handling rules live in [docs/security.md](docs/security.md).
The first Maryland annual report window is documented in
[ADR 0005](docs/adr/0005-maryland-ewa-reporting-period.md).
The app reads Parquet exports rather than the warehouse; see
[ADR 0006](docs/adr/0006-app-reads-parquet-exports.md).

## Phase 4 measurements

On the seeded small-employer fixture used by the settlement-defect test:

| Check | Result |
| --- | --- |
| Settlement defects planted | 6 |
| Settlement defects detected as reconciliation breaks | 6 |
| Detection rate | 100% |
| Maryland tie-out checks | 13 / 13 passed |

The committed `exports/published/` data is a full seeded pipeline run. It
shows detection **6 / 6 (100%)** and a passing Maryland tie-out so the live
app can run on Streamlit Community Cloud without warehouse credentials. The
app labels that folder as published data, shows its real run and
data-through dates, and does not apply the live stale-data warning. The
published folder contains only the tables the app reads. The committed
`exports/sample/` data is a frozen Phase 4
money-model fixture with detection **2 / 2 (100%)**. The app uses it only
when neither `exports/latest/` nor `exports/published/` is present, and it
labels that folder as sample data.

## Streamlit Community Cloud

The owner deploys the app from a personal Streamlit Community Cloud account.
This repository does not deploy the app anywhere else.

1. Push this branch or `main` to GitHub.
2. Open [share.streamlit.io](https://share.streamlit.io) and create an app from
   `SyedFaquar/shiftwise`.
3. Set the main file path to `app/streamlit_app.py`.
4. Leave secrets empty. The app reads committed Parquet under
   `exports/published/`, then `exports/sample/` if published files are absent.
5. Deploy. The live URL is listed at the top of this README.

Refresh the public app after a full local rebuild:

```bash
make simulate
make extract
make publish-landing SOURCE=landing_v1
make land
make publish-landing SOURCE=landing_clean
make land
make load
make build
make export
make publish-app-data
```

Commit `exports/published/` and merge to `main`. Community Cloud redeploys
from `main`. `make publish-app-data` copies only the app-required tables and
refuses a missing or incomplete latest export, a manifest checksum mismatch,
or a failed Maryland tie-out.

`app/requirements.txt` is the Community Cloud dependency file so the host does
not install dbt or Snowflake drivers. Local runs use `make app`. Rebuild the
sample with `uv run python scripts/build_sample_exports.py` after a fixture
warehouse build. Full deploy notes are in
[docs/streamlit-deploy.md](docs/streamlit-deploy.md).
