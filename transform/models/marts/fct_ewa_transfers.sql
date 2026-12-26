-- One row = one transfer
{{
    config(
        materialized="incremental",
        incremental_strategy="merge",
        unique_key="transfer_id",
        on_schema_change="sync_all_columns",
    )
}}

with transfers as (
    select
        staged.transfer_id,
        staged.worker_id,
        staged.employer_id,
        staged.transfer_ts,
        cast(staged.transfer_date as date) as transfer_date,
        staged.amount_usd,
        staged.fee_usd,
        staged.status,
        staged.updated_at,
        staged.loaded_at
    from {{ ref("stg_transfers") }} as staged
    {% if is_incremental() %}
        where staged.updated_at >= (
                select coalesce(max(existing.updated_at), cast('1970-01-01' as timestamp))
                from {{ this }} as existing
            )
            or staged.transfer_id not in (
                select existing.transfer_id
                from {{ this }} as existing
            )
    {% endif %}
),

pay_periods as (
    select
        periods.pay_period_id,
        periods.employer_id,
        periods.period_start,
        periods.period_end,
        periods.pay_date
    from {{ ref("dim_pay_period") }} as periods
)

select
    transfers.transfer_id,
    transfers.worker_id,
    transfers.employer_id,
    pay_periods.pay_period_id,
    transfers.transfer_ts,
    transfers.transfer_date,
    transfers.amount_usd,
    transfers.fee_usd,
    transfers.status,
    transfers.updated_at,
    transfers.loaded_at
from transfers
left join pay_periods
    on transfers.employer_id = pay_periods.employer_id
        and transfers.transfer_date >= pay_periods.period_start
        and transfers.transfer_date <= pay_periods.period_end
