# Shiftwise Analytics

> **Simulated Data Notice**
>
> Employer, worker, shift, transfer, and payroll data in this project are
> **synthetically generated** for a fictional earned-wage access app. Public
> labor-market benchmarks (BLS JOLTS, DOL, Indeed, and Open States) are **real**.
> See [ADR 0001](docs/adr/0001-simulated-product-data.md).

Shiftwise Analytics is a phased warehouse and reporting project. A seeded
simulator produces operational product events. A pipeline lands those events and
public benchmarks, dbt models them, and a Streamlit app reads consumer marts.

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
  warehouse --> streamlit[Streamlit app]
  warehouse --> dbtDocs[dbt docs]
```

## Roadmap

| Phase | Focus | Outcome |
| --- | --- | --- |
| 0 | Setup and conventions | Repo scaffold, CI, ADRs, employer roster |
| 1 | Simulated product source | Seeded simulator and Supabase operational schema |
| 2 | Extract and landing | Terraform R2 prefixes, incremental Supabase pulls, file contracts, and a thin BLS JOLTS extract |
| 3 | Warehouse foundation | Snowflake Terraform, raw loader, dbt project, and staging models |
| 4 | Core models | `int_`, `fct_`, and `dim_` models with declared grain |
| 5 | Marts and analysis | `mart_` / `rpt_` tables, MD and NV reports, largest-client waterfall |
| 6 | Public data pipeline | Remaining DOL, Indeed, and Open States extracts |
| 7 | Application | Streamlit app, published dbt docs, and MotherDuck as a config switch |
| 8 | Production hardening | Exports, Healthchecks.io, and operational runbooks |

## Quickstart

```bash
make setup
make lint
make test
make simulate
make publish-landing
make land
```

`make setup` runs `uv sync`. `make simulate` writes seeded operational JSONL to
`simulator/output/` and clean settlement and payroll-deduction files under
`simulator/output/landing_clean/`. `make publish-landing` copies those clean
files into `landing/` so `make land` can contract-check them. `make extract`
pulls operational tables and BLS JOLTS quits into local storage or Cloudflare
R2. `make land` validates files in `landing/` against a strict column allowlist
and writes accepted objects to `raw/`. Parseable contract failures can copy to `quarantine/`. PII,
unparseable, unknown-folder, and extra-column rejections keep only metadata
`reason.json`. `make load` copies new `raw/` objects into DuckDB by default,
or into Snowflake when key-pair variables are set. `make build` runs
`dbt build` for staging, money models, reconciliation marts, and the
Maryland annual report, then source freshness. Supabase loads use the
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
app/                  Streamlit app (later phases)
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
