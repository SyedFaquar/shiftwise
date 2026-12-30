-- Point-in-time worker joins must not change transfer row counts.
with fact as (
    select count(*) as row_count
    from {{ ref("fct_ewa_transfers") }}
),

joined as (
    select count(*) as row_count
    from {{ ref("fct_ewa_transfers") }} as transfers
    left join {{ ref("dim_worker") }} as workers
        on transfers.worker_id = workers.worker_id
            and transfers.transfer_date >= workers.valid_from
            and (workers.valid_to is null or transfers.transfer_date < workers.valid_to)
)

select
    fact.row_count as fact_count,
    joined.row_count as joined_count
from fact
cross join joined
where fact.row_count <> joined.row_count
