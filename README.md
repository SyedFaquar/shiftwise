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
| 2 | Landing zones | Terraform and append-only R2 raw / quarantine buckets |
| 3 | Public data pipeline | Extract, land, and load BLS, DOL, Indeed, and Open States |
| 4 | Warehouse and staging | Snowflake then MotherDuck loads and dbt `stg_` models |
| 5 | Core models | `int_`, `fct_`, and `dim_` models with declared grain |
| 6 | Marts and analysis | `mart_` / `rpt_` tables, MD and NV reports, largest-client waterfall |
| 7 | Application | Streamlit app and published dbt docs |
| 8 | Production hardening | Exports, Healthchecks.io, and operational runbooks |

## Quickstart

```bash
make setup
make lint
make test
make simulate
```

`make setup` runs `uv sync`. `make simulate` writes seeded operational JSONL to
`simulator/output/`. If `SUPABASE_DB_URL` is set, it also upserts the clean
tables. Copy `.env.example` to `.env` when later phases need credentials. Never
commit secrets.

## Repository layout

```text
.claude/commands/     AI command prompts for grain, models, and tie-out
docs/                 ADRs, data contracts, analysis briefs, build log
simulator/            Product-data simulator and employer config
pipeline/             Extract, land, and load jobs
transform/            dbt project (later phases)
app/                  Streamlit app (later phases)
supabase/migrations/  Operational schema
infra/terraform/      Cloud landing infrastructure (later phases)
tests/                Pytest suite
```

## Conventions

Engineering rules live in [CLAUDE.md](CLAUDE.md) and [AGENTS.md](AGENTS.md).
