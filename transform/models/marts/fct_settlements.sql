-- One row = one settlement line per file version
with settlements as (
    select
        staged.transfer_id,
        staged.worker_id,
        staged.employer_id,
        staged.transfer_ts,
        cast(staged.transfer_date as date) as transfer_date,
        staged.amount_usd,
        staged.fee_usd,
        staged.status,
        staged.file_name,
        staged.file_version,
        {{ file_version_number("staged.file_version") }} as file_version_num,
        {{ logical_file_path("staged.file_name") }} as logical_file,
        {{ file_period("staged.file_name") }} as file_period,
        staged.file_checksum,
        staged.loaded_at
    from {{ ref("stg_settlement_files") }} as staged
),

pay_periods as (
    select
        periods.pay_period_id,
        periods.employer_id,
        periods.period_start,
        periods.period_end
    from {{ ref("dim_pay_period") }} as periods
)

select
    settlements.transfer_id,
    settlements.worker_id,
    settlements.employer_id,
    pay_periods.pay_period_id,
    settlements.transfer_ts,
    settlements.transfer_date,
    cast(settlements.amount_usd as decimal(38, 6)) as amount_usd,
    cast(settlements.fee_usd as decimal(38, 6)) as fee_usd,
    settlements.status,
    settlements.file_name,
    settlements.file_version,
    settlements.file_version_num,
    settlements.logical_file,
    settlements.file_period,
    settlements.file_checksum,
    settlements.loaded_at
from settlements
left join pay_periods
    on settlements.employer_id = pay_periods.employer_id
        and settlements.transfer_date >= pay_periods.period_start
        and settlements.transfer_date <= pay_periods.period_end
