-- One row = one transfer
{{
    config(
        materialized="incremental",
        incremental_strategy="merge",
        unique_key="transfer_id",
        on_schema_change="append_new_columns",
    )
}}

with staged as (
    select
        transfers.transfer_id,
        transfers.worker_id,
        transfers.employer_id,
        transfers.transfer_ts,
        cast(transfers.transfer_date as date) as transfer_date,
        transfers.amount_usd,
        transfers.fee_usd,
        transfers.status,
        transfers.updated_at,
        transfers.loaded_at
    from {{ ref("stg_transfers") }} as transfers
),

pay_periods as (
    select
        periods.pay_period_id,
        periods.employer_id,
        periods.period_start,
        periods.period_end,
        periods.pay_date
    from {{ ref("dim_pay_period") }} as periods
),

matched as (
    select
        staged.transfer_id,
        staged.worker_id,
        staged.employer_id,
        pay_periods.pay_period_id,
        staged.transfer_ts,
        staged.transfer_date,
        staged.amount_usd,
        staged.fee_usd,
        staged.status,
        staged.updated_at,
        staged.loaded_at
    from staged
    left join pay_periods
        on staged.employer_id = pay_periods.employer_id
            and staged.transfer_date >= pay_periods.period_start
            and staged.transfer_date <= pay_periods.period_end
),

with_worker as (
    select
        matched.transfer_id,
        matched.worker_id,
        matched.employer_id,
        matched.pay_period_id,
        workers.worker_sk,
        matched.transfer_ts,
        matched.transfer_date,
        matched.amount_usd,
        matched.fee_usd,
        matched.status,
        workers."role",
        workers."location",
        workers.employment_status,
        matched.updated_at,
        matched.loaded_at
    from matched
    left join {{ ref("dim_worker") }} as workers
        on matched.worker_id = workers.worker_id
            and matched.transfer_date >= workers.valid_from
            and (workers.valid_to is null or matched.transfer_date < workers.valid_to)
)

select
    with_worker.transfer_id,
    with_worker.worker_id,
    with_worker.employer_id,
    with_worker.pay_period_id,
    with_worker.worker_sk,
    with_worker.transfer_ts,
    with_worker.transfer_date,
    cast(with_worker.amount_usd as decimal(38, 6)) as amount_usd,
    cast(with_worker.fee_usd as decimal(38, 6)) as fee_usd,
    with_worker.status,
    with_worker."role",
    with_worker."location",
    with_worker.employment_status,
    with_worker.updated_at,
    with_worker.loaded_at
from with_worker
{% if is_incremental() %}
    left join {{ this }} as existing
        on with_worker.transfer_id = existing.transfer_id
    where existing.transfer_id is null
        or with_worker.updated_at is distinct from existing.updated_at
        or with_worker.status is distinct from existing.status
        or with_worker.pay_period_id is distinct from existing.pay_period_id
        or with_worker.worker_sk is distinct from existing.worker_sk
{% endif %}
