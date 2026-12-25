# Check model grain

Audit a Shiftwise dbt model and its YAML for grain safety.

## Inputs

Ask for any missing values:

- Model SQL path
- Model YAML path
- Optional compiled SQL if joins are complex

## Audit checklist

Report pass or fail for each item:

1. **Declared grain.** YAML description contains `one row = one ___`.
2. **Uniqueness test.** The declared grain columns have a `unique` test or
   `unique_combination_of_columns`.
3. **Not-null grain keys.** Every grain column is tested `not_null`.
4. **SQL matches YAML.** The final select is unique on the declared grain, or the
   model documents a deliberate aggregate to that grain.
5. **Join fan-out risk.** Flag joins to non-unique upstream keys, many-to-many
   bridges without a pre-aggregate, and unnested arrays that change grain.
6. **Running-balance anti-pattern.** Flag `sum()` or `avg()` over a running
   balance, cumulative outstanding amount, or end-of-day snapshot balance.
7. **Prefix fit.** The model prefix matches the layer (`stg_`, `int_`, `fct_`,
   `dim_`, `mart_`, `rpt_`, `ops_`).

## Output format

```text
Model: <name>
Declared grain: one row = one <...>
Uniqueness test: present | missing
Fan-out risks: none | <list>
Running-balance sums: none | <list>
Verdict: ready | needs grain fix before SQL changes
```

If the grain statement or uniqueness test is missing, stop and request those
before reviewing transformation logic.
