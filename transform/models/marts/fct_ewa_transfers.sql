-- One row = one transfer
{{
    config(
        materialized="incremental",
        incremental_strategy="merge",
        unique_key="transfer_id",
        on_schema_change="sync_all_columns",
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
)

select
    matched.transfer_id,
    matched.worker_id,
    matched.employer_id,
    matched.pay_period_id,
    matched.transfer_ts,
    matched.transfer_date,
    matched.amount_usd,
    matched.fee_usd,
    matched.status,
    matched.updated_at,
    matched.loaded_at
from matched
{% if is_incremental() %}
    left join {{ this }} as existing
        on matched.transfer_id = existing.transfer_id
    where existing.transfer_id is null
        or matched.updated_at is distinct from existing.updated_at
        or matched.status is distinct from existing.status
        or (
            existing.pay_period_id is null
            and matched.pay_period_id is not null
        )
{% endif %}
