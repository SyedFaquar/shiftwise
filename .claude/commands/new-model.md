# New dbt model

Scaffold a new Shiftwise dbt model. Do not write SQL until the grain is declared.

## Inputs

Ask for any missing values:

- Layer prefix: `stg_`, `int_`, `fct_`, `dim_`, `mart_`, `rpt_`, or `ops_`
- Model name without the prefix
- Grain statement in the form `one row = one ___`
- Grain columns that uniquely identify that row
- Upstream sources or `ref()` models

## Required output

Create both files:

1. `transform/models/<layer>/<prefix>_<name>.sql`
2. `transform/models/<layer>/<prefix>_<name>.yml`

The YAML must include:

```yaml
models:
  - name: <prefix>_<name>
    description: >
      one row = one <entity or event>
    columns:
      - name: <grain_column>
        tests:
          - not_null
          - unique   # use this only when the grain is a single column
    tests:
      - dbt_utils.unique_combination_of_columns:
          combination_of_columns:
            - <grain_column_1>
            - <grain_column_2>
```

Use a column-level `unique` test when the grain is one column. Use
`unique_combination_of_columns` when the grain is composite.

## SQL stub rules

- Start from the declared grain. Select grain columns first.
- Do not sum running balances.
- Prefer keyed merges for incremental models.
- Keep identifiers lowercase.
- Add a short comment that restates `one row = one ___`.

## After scaffolding

Stop and show the grain statement and uniqueness test. Wait for confirmation
before filling in transformation SQL.
