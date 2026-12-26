-- One row = one pay period × employer × settlement file version
with settlement_files as (
    select
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.logical_file,
        settlements.file_name,
        settlements.file_version,
        settlements.file_version_num,
        min(settlements.transfer_date) as min_transfer_date,
        max(settlements.transfer_date) as max_transfer_date
    from {{ ref("fct_settlements") }} as settlements
    group by
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.logical_file,
        settlements.file_name,
        settlements.file_version,
        settlements.file_version_num
),

latest_versions as (
    select
        settlement_files.logical_file,
        max(settlement_files.file_version_num) as latest_file_version_num
    from settlement_files
    group by settlement_files.logical_file
),

file_periods as (
    select
        settlement_files.employer_id,
        settlement_files.pay_period_id,
        settlement_files.logical_file,
        settlement_files.file_name,
        settlement_files.file_version,
        settlement_files.file_version_num,
        pay_periods.period_start,
        pay_periods.period_end,
        pay_periods.pay_date,
        latest_versions.latest_file_version_num
    from settlement_files
    left join {{ ref("dim_pay_period") }} as pay_periods
        on settlement_files.pay_period_id = pay_periods.pay_period_id
    inner join latest_versions
        on settlement_files.logical_file = latest_versions.logical_file
),

period_transfers as (
    select
        transfers.employer_id,
        transfers.pay_period_id,
        sum(
            case
                when transfers.status = 'reversed' then 0
                else transfers.amount_usd
            end
        ) as transfers_paid_usd,
        count(*) as transfer_count
    from {{ ref("fct_ewa_transfers") }} as transfers
    group by
        transfers.employer_id,
        transfers.pay_period_id
),

period_deductions as (
    select
        deductions.employer_id,
        deductions.pay_period_id,
        sum(deductions.deduction_amount_usd) as deducted_usd
    from {{ ref("fct_payroll_deductions") }} as deductions
    group by
        deductions.employer_id,
        deductions.pay_period_id
),

file_settlements as (
    select
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.logical_file,
        settlements.file_version,
        sum(settlements.amount_usd) as settled_usd,
        count(*) as settlement_line_count
    from {{ ref("fct_settlements") }} as settlements
    group by
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.logical_file,
        settlements.file_version
)

select
    file_periods.pay_period_id,
    file_periods.employer_id,
    file_periods.pay_date,
    file_periods.period_start,
    file_periods.period_end,
    file_periods.logical_file,
    file_periods.file_name,
    file_periods.file_version,
    file_periods.file_version_num,
    coalesce(period_transfers.transfers_paid_usd, 0) as transfers_paid_usd,
    coalesce(period_deductions.deducted_usd, 0) as deducted_usd,
    coalesce(file_settlements.settled_usd, 0) as settled_usd,
    coalesce(period_transfers.transfers_paid_usd, 0)
    - coalesce(period_deductions.deducted_usd, 0) as still_owed_usd,
    coalesce(period_transfers.transfers_paid_usd, 0)
    - coalesce(file_settlements.settled_usd, 0) as difference_usd,
    case
        when coalesce(period_transfers.transfers_paid_usd, 0)
            - coalesce(file_settlements.settled_usd, 0) = 0
            then 'balanced'
        else 'break'
    end as reconciliation_status,
    file_periods.file_version_num = file_periods.latest_file_version_num
        as is_latest_file_version
from file_periods
left join period_transfers
    on file_periods.employer_id = period_transfers.employer_id
        and file_periods.pay_period_id = period_transfers.pay_period_id
left join period_deductions
    on file_periods.employer_id = period_deductions.employer_id
        and file_periods.pay_period_id = period_deductions.pay_period_id
left join file_settlements
    on file_periods.employer_id = file_settlements.employer_id
        and file_periods.pay_period_id = file_settlements.pay_period_id
        and file_periods.logical_file = file_settlements.logical_file
        and file_periods.file_version = file_settlements.file_version
