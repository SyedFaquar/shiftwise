# Tie out a mart

Write a reconciliation query that compares a Shiftwise mart to its upstream
source or staging layer.

## Inputs

Ask for any missing values:

- Mart or report model name
- Upstream `stg_`, source, or `int_` model
- Shared grain or business key
- Measures that must match (counts, amounts, distinct workers, and so on)
- Optional date window or employer filter

## Required query shape

Produce one SQL query that:

1. Aggregates the upstream layer to the mart grain.
2. Aggregates the mart to the same grain.
3. Full-outer-joins the two sides on the grain keys.
4. Returns rows where counts or measures differ, plus rows present on only one side.
5. Includes a summary CTE with matched rows, left-only rows, right-only rows, and
   measure deltas.

Example skeleton:

```sql
with upstream as (
    select
        <grain_keys>,
        count(*) as upstream_row_count,
        sum(<measure>) as upstream_measure
    from {{ ref('<upstream_model>') }}
    group by <grain_keys>
),

mart as (
    select
        <grain_keys>,
        count(*) as mart_row_count,
        sum(<measure>) as mart_measure
    from {{ ref('<mart_model>') }}
    group by <grain_keys>
)

select
    coalesce(upstream.<key>, mart.<key>) as <key>,
    upstream.upstream_row_count,
    mart.mart_row_count,
    upstream.upstream_measure,
    mart.mart_measure
from upstream
full outer join mart
    on upstream.<key> = mart.<key>
where upstream.<key> is null
   or mart.<key> is null
   or upstream.upstream_row_count <> mart.mart_row_count
   or upstream.upstream_measure <> mart.mart_measure
```

## Checks to call out

- Grain mismatch between the two sides
- Filter drift (status, date window, employer scope)
- Double counting from join fan-out
- Running-balance sums used as if they were event totals
- Late-arriving or quarantined source rows

Return the query, the expected match condition, and any assumptions.
