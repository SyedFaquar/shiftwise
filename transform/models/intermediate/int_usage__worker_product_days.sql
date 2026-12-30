-- One row = one worker x product x day
{{
    config(
        materialized="incremental",
        incremental_strategy="merge",
        unique_key=["worker_id", "product_id", "usage_date"],
        on_schema_change="sync_all_columns",
    )
}}

with products as (
    select 'ewa' as product_id
),

workers as (
    select
        dim_worker.worker_id,
        dim_worker.employer_id,
        dim_worker.hired_date,
        dim_worker.terminated_date,
        dim_worker.enrolled_date,
        dim_worker.valid_from,
        dim_worker.valid_to
    from {{ ref("dim_worker") }} as dim_worker
),

transfers as (
    select
        transfers.worker_id,
        transfers.employer_id,
        transfers.transfer_date as usage_date,
        transfers.amount_usd,
        transfers.status,
        transfers.updated_at
    from {{ ref("fct_ewa_transfers") }} as transfers
),

usage_events as (
    select
        transfers.worker_id,
        transfers.employer_id,
        products.product_id,
        transfers.usage_date,
        count(*) as event_count,
        sum(case when transfers.status = 'reversed' then 0 else transfers.amount_usd end) as amount_usd,
        max(transfers.updated_at) as updated_at
    from transfers
    cross join products
    group by
        transfers.worker_id,
        transfers.employer_id,
        products.product_id,
        transfers.usage_date
),

eligible as (
    select
        usage_events.worker_id,
        usage_events.employer_id,
        usage_events.product_id,
        usage_events.usage_date,
        usage_events.event_count,
        usage_events.amount_usd,
        usage_events.updated_at
    from usage_events
    inner join workers
        on usage_events.worker_id = workers.worker_id
            and usage_events.usage_date >= workers.valid_from
            and (workers.valid_to is null or usage_events.usage_date < workers.valid_to)
            and usage_events.usage_date >= workers.hired_date
            and usage_events.usage_date >= workers.enrolled_date
            and (
                workers.terminated_date is null
                or usage_events.usage_date <= workers.terminated_date
            )
)

select
    eligible.worker_id,
    eligible.employer_id,
    eligible.product_id,
    eligible.usage_date,
    eligible.event_count,
    eligible.amount_usd,
    eligible.updated_at
from eligible
{% if is_incremental() %}
    where eligible.usage_date >= (
            select {{ dbt.dateadd("day", -1 * var("usage_lookback_days", 3), "max(existing.usage_date)") }}
            from {{ this }} as existing
        )
{% endif %}
