-- One row = one pay period × employer × settlement file version
with params as (
    select
        {{ as_of_date() }} as as_of_date,
        cast({{ var("settlement_grace_days", 3) }} as integer) as settlement_grace_days
),

transfer_periods as (
    select distinct
        transfers.employer_id,
        transfers.pay_period_id
    from {{ ref("fct_ewa_transfers") }} as transfers
    where transfers.pay_period_id is not null
),

settlement_versions as (
    select
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version,
        max(settlements.file_version_num) as file_version_num,
        min(settlements.logical_file) as logical_file,
        min(settlements.file_name) as file_name
    from {{ ref("fct_settlements") }} as settlements
    where settlements.pay_period_id is not null
    group by
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version
),

latest_versions as (
    select
        settlement_versions.employer_id,
        settlement_versions.pay_period_id,
        max(settlement_versions.file_version_num) as latest_file_version_num
    from settlement_versions
    group by
        settlement_versions.employer_id,
        settlement_versions.pay_period_id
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

version_settlements as (
    select
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version,
        sum(settlements.amount_usd) as settled_usd,
        count(*) as settlement_line_count
    from {{ ref("fct_settlements") }} as settlements
    group by
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version
),

settled_rows as (
    select
        settlement_versions.pay_period_id,
        settlement_versions.employer_id,
        pay_periods.pay_date,
        pay_periods.period_start,
        pay_periods.period_end,
        settlement_versions.logical_file,
        settlement_versions.file_name,
        settlement_versions.file_version,
        settlement_versions.file_version_num,
        coalesce(period_transfers.transfers_paid_usd, 0) as transfers_paid_usd,
        coalesce(period_deductions.deducted_usd, 0) as deducted_usd,
        coalesce(version_settlements.settled_usd, 0) as settled_usd,
        coalesce(period_transfers.transfers_paid_usd, 0)
        - coalesce(period_deductions.deducted_usd, 0) as still_owed_usd,
        coalesce(period_transfers.transfers_paid_usd, 0)
        - coalesce(version_settlements.settled_usd, 0) as difference_usd,
        case
            when coalesce(period_transfers.transfers_paid_usd, 0)
                - coalesce(version_settlements.settled_usd, 0) = 0
                then 'balanced'
            else 'break'
        end as reconciliation_status,
        settlement_versions.file_version_num = latest_versions.latest_file_version_num
            as is_latest_file_version
    from settlement_versions
    left join {{ ref("dim_pay_period") }} as pay_periods
        on settlement_versions.pay_period_id = pay_periods.pay_period_id
    inner join latest_versions
        on settlement_versions.employer_id = latest_versions.employer_id
            and settlement_versions.pay_period_id = latest_versions.pay_period_id
    left join period_transfers
        on settlement_versions.employer_id = period_transfers.employer_id
            and settlement_versions.pay_period_id = period_transfers.pay_period_id
    left join period_deductions
        on settlement_versions.employer_id = period_deductions.employer_id
            and settlement_versions.pay_period_id = period_deductions.pay_period_id
    left join version_settlements
        on settlement_versions.employer_id = version_settlements.employer_id
            and settlement_versions.pay_period_id = version_settlements.pay_period_id
            and settlement_versions.file_version = version_settlements.file_version
),

missing_file_rows as (
    select
        transfer_periods.pay_period_id,
        transfer_periods.employer_id,
        pay_periods.pay_date,
        pay_periods.period_start,
        pay_periods.period_end,
        'missing' as logical_file,
        'missing' as file_name,
        'missing' as file_version,
        cast(null as integer) as file_version_num,
        coalesce(period_transfers.transfers_paid_usd, 0) as transfers_paid_usd,
        coalesce(period_deductions.deducted_usd, 0) as deducted_usd,
        cast(0 as {{ dbt.type_numeric() }}) as settled_usd,
        coalesce(period_transfers.transfers_paid_usd, 0)
        - coalesce(period_deductions.deducted_usd, 0) as still_owed_usd,
        coalesce(period_transfers.transfers_paid_usd, 0) as difference_usd,
        'missing_settlement_file' as reconciliation_status,
        true as is_latest_file_version
    from transfer_periods
    inner join {{ ref("dim_pay_period") }} as pay_periods
        on transfer_periods.pay_period_id = pay_periods.pay_period_id
    cross join params
    left join period_transfers
        on transfer_periods.employer_id = period_transfers.employer_id
            and transfer_periods.pay_period_id = period_transfers.pay_period_id
    left join period_deductions
        on transfer_periods.employer_id = period_deductions.employer_id
            and transfer_periods.pay_period_id = period_deductions.pay_period_id
    left join latest_versions
        on transfer_periods.employer_id = latest_versions.employer_id
            and transfer_periods.pay_period_id = latest_versions.pay_period_id
    where latest_versions.pay_period_id is null
        and coalesce(period_transfers.transfers_paid_usd, 0) <> 0
        and pay_periods.pay_date is not null
        and {{ dbt.dateadd(
            "day",
            "params.settlement_grace_days",
            "pay_periods.pay_date"
        ) }} < params.as_of_date
)

select
    settled_rows.pay_period_id,
    settled_rows.employer_id,
    settled_rows.pay_date,
    settled_rows.period_start,
    settled_rows.period_end,
    settled_rows.logical_file,
    settled_rows.file_name,
    settled_rows.file_version,
    settled_rows.file_version_num,
    settled_rows.transfers_paid_usd,
    settled_rows.deducted_usd,
    settled_rows.settled_usd,
    settled_rows.still_owed_usd,
    settled_rows.difference_usd,
    settled_rows.reconciliation_status,
    settled_rows.is_latest_file_version
from settled_rows
union all
select
    missing_file_rows.pay_period_id,
    missing_file_rows.employer_id,
    missing_file_rows.pay_date,
    missing_file_rows.period_start,
    missing_file_rows.period_end,
    missing_file_rows.logical_file,
    missing_file_rows.file_name,
    missing_file_rows.file_version,
    missing_file_rows.file_version_num,
    missing_file_rows.transfers_paid_usd,
    missing_file_rows.deducted_usd,
    missing_file_rows.settled_usd,
    missing_file_rows.still_owed_usd,
    missing_file_rows.difference_usd,
    missing_file_rows.reconciliation_status,
    missing_file_rows.is_latest_file_version
from missing_file_rows
