-- Point-in-time worker joins must not change shift row counts.
with fact as (
    select count(*) as row_count
    from {{ ref("fct_shifts") }}
),

joined as (
    select count(*) as row_count
    from {{ ref("fct_shifts") }} as shifts
    left join {{ ref("dim_worker") }} as workers
        on shifts.worker_id = workers.worker_id
            and shifts.shift_date >= workers.valid_from
            and (workers.valid_to is null or shifts.shift_date < workers.valid_to)
)

select
    fact.row_count as fact_count,
    joined.row_count as joined_count
from fact
cross join joined
where fact.row_count <> joined.row_count
