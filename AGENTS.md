# Agent instructions for Shiftwise Analytics

These rules mirror `CLAUDE.md`. Follow them on every change.

Shiftwise is a phased analytics engineering project for a fictional earned-wage
access product. Product data is simulated. Public labor-market benchmarks are real.
Implement only the phase requested in the current task.

## Model naming prefixes

| Prefix | Layer | Role |
| --- | --- | --- |
| `stg_` | Staging | One source table, renamed and typed, grain unchanged |
| `int_` | Intermediate | Business logic reused by more than one downstream model |
| `fct_` | Fact | Event or transaction grain used for measurement |
| `dim_` | Dimension | Descriptive entity grain used for slicing |
| `mart_` | Mart | Consumer-ready metric table for the app or a stakeholder |
| `rpt_` | Report | Regulatory or scheduled report extract |
| `ops_` | Operations | Pipeline health, freshness, and reconciliation outputs |

## Core engineering rules

1. **Grain first.** Finish `one row = one ___` in model YAML and add a uniqueness
   test on that grain before writing SQL.
2. **Never sum running balances.** Running balances are snapshots. Summing them
   double-counts. Aggregate the underlying events, then compute the balance.
3. **Re-runs are idempotent.** The simulator is seeded. Inserts are keyed. Landed
   files are checksum-tracked. Incremental models merge on the declared grain.
4. **Raw in R2 is append-only.** Never edit a landed object. Fixes happen in dbt.
5. **Zero PII anywhere.** Use hashed IDs only. Do not store names, SSNs, or bank
   details, including fake values.
6. **Secrets stay out of git.** Use GitHub Secrets and environment variables.
   Never put credentials in the repo, notebooks, logs, manifests, or quarantine
   files. CI and pre-commit scan for leaked secrets. See `docs/security.md`.
7. **Every app number traces back.** A displayed metric must resolve to a mart, a
   test, and a source.
8. **Small PRs that pass CI.** Record real decisions in `docs/adr/` and incidents
   in `docs/build-log.md`.
9. **Expand tests with every change.** Every phase and change must continuously
   expand the test suite to cover edge cases: boundary values, empty inputs,
   malformed data, watermark overlap and boundary conditions, missing files,
   and network or failure retry modes. Do not leave those paths untested.

## Local commands

```bash
make setup     # uv sync
make lint      # ruff check, ruff format --check, sqlfluff when .sql files exist
make test      # pytest
make simulate  # seeded product-data generation
make extract   # incremental Supabase pull and thin BLS JOLTS extract
make publish-landing # copy landing_v1 or landing_clean into landing/
make land      # contract-check landing files into raw or quarantine
make load      # load raw objects into DuckDB or Snowflake
make build     # dbt models, seeds, tests, and source freshness
make export    # mart and report Parquet in exports/latest
make file-report # file the Maryland report once for RUN_ID
make publish-app-data # copy verified latest exports into exports/published
make app       # Streamlit v1 reading Parquet exports
```

## AI commands

Command prompts live in `.claude/commands/`:

- `new-model.md` scaffolds dbt SQL and YAML with a required grain statement.
- `tie-out.md` writes a reconciliation query from a mart to staging or source.
- `check-grain.md` audits grain, uniqueness tests, join fan-out, and running balances.
