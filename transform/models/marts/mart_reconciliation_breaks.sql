-- One row = one transfer × settlement file version behind a reconciliation break
with params as (
    select
        {{ as_of_date() }} as as_of_date,
        cast({{ var("settlement_grace_days", 3) }} as integer) as settlement_grace_days
),

settlement_versions as (
    select
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version,
        max(settlements.file_version_num) as file_version_num,
        min(settlements.file_name) as file_name,
        min(settlements.logical_file) as logical_file
    from {{ ref("fct_settlements") }} as settlements
    where settlements.pay_period_id is not null
    group by
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version
),

version_lines as (
    select
        settlements.transfer_id,
        settlements.worker_id,
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version,
        sum(settlements.amount_usd) as settled_amount_usd
    from {{ ref("fct_settlements") }} as settlements
    where settlements.pay_period_id is not null
    group by
        settlements.transfer_id,
        settlements.worker_id,
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.file_version
),

period_transfers as (
    select
        transfers.transfer_id,
        transfers.worker_id,
        transfers.employer_id,
        transfers.pay_period_id,
        transfers.amount_usd as transfer_amount_usd,
        transfers.status as transfer_status
    from {{ ref("fct_ewa_transfers") }} as transfers
    where transfers.pay_period_id is not null
),

transfer_breaks as (
    select
        period_transfers.transfer_id,
        period_transfers.worker_id,
        period_transfers.employer_id,
        period_transfers.pay_period_id,
        settlement_versions.logical_file,
        settlement_versions.file_name,
        settlement_versions.file_version,
        settlement_versions.file_version_num,
        period_transfers.transfer_amount_usd,
        version_lines.settled_amount_usd,
        period_transfers.transfer_amount_usd
        - coalesce(version_lines.settled_amount_usd, 0) as difference_usd,
        case
            when period_transfers.transfer_status = 'reversed'
                and version_lines.settled_amount_usd is not null
                then 'reversed_still_settled'
            when version_lines.settled_amount_usd is null then 'missing_settlement'
            when version_lines.settled_amount_usd
                < period_transfers.transfer_amount_usd then 'short_settlement'
            when version_lines.settled_amount_usd
                > period_transfers.transfer_amount_usd then 'over_settlement'
            else 'amount_mismatch'
        end as break_reason
    from settlement_versions
    inner join period_transfers
        on settlement_versions.employer_id = period_transfers.employer_id
            and settlement_versions.pay_period_id = period_transfers.pay_period_id
    left join version_lines
        on period_transfers.transfer_id = version_lines.transfer_id
            and settlement_versions.pay_period_id = version_lines.pay_period_id
            and settlement_versions.file_version = version_lines.file_version
    where (
        period_transfers.transfer_status <> 'reversed'
        and (
            version_lines.settled_amount_usd is null
            or version_lines.settled_amount_usd <> period_transfers.transfer_amount_usd
        )
    )
    or (
        period_transfers.transfer_status = 'reversed'
        and version_lines.settled_amount_usd is not null
    )
),

unknown_breaks as (
    select
        version_lines.transfer_id,
        version_lines.worker_id,
        version_lines.employer_id,
        version_lines.pay_period_id,
        settlement_versions.logical_file,
        settlement_versions.file_name,
        settlement_versions.file_version,
        settlement_versions.file_version_num,
        cast(null as {{ dbt.type_numeric() }}) as transfer_amount_usd,
        version_lines.settled_amount_usd,
        0 - version_lines.settled_amount_usd as difference_usd,
        'unknown_transfer' as break_reason
    from version_lines
    inner join settlement_versions
        on version_lines.employer_id = settlement_versions.employer_id
            and version_lines.pay_period_id = settlement_versions.pay_period_id
            and version_lines.file_version = settlement_versions.file_version
    left join period_transfers
        on version_lines.transfer_id = period_transfers.transfer_id
    where period_transfers.transfer_id is null
),

missing_file_breaks as (
    select
        period_transfers.transfer_id,
        period_transfers.worker_id,
        period_transfers.employer_id,
        period_transfers.pay_period_id,
        'missing' as logical_file,
        'missing' as file_name,
        'missing' as file_version,
        cast(null as integer) as file_version_num,
        period_transfers.transfer_amount_usd,
        cast(null as {{ dbt.type_numeric() }}) as settled_amount_usd,
        period_transfers.transfer_amount_usd as difference_usd,
        'missing_settlement_file' as break_reason
    from period_transfers
    inner join {{ ref("dim_pay_period") }} as pay_periods
        on period_transfers.pay_period_id = pay_periods.pay_period_id
    cross join params
    left join settlement_versions
        on period_transfers.employer_id = settlement_versions.employer_id
            and period_transfers.pay_period_id = settlement_versions.pay_period_id
    where period_transfers.transfer_status <> 'reversed'
        and settlement_versions.pay_period_id is null
        and pay_periods.pay_date is not null
        and {{ dbt.dateadd(
            "day",
            "params.settlement_grace_days",
            "pay_periods.pay_date"
        ) }} < params.as_of_date
)

select
    transfer_breaks.transfer_id,
    transfer_breaks.worker_id,
    transfer_breaks.employer_id,
    transfer_breaks.pay_period_id,
    transfer_breaks.logical_file,
    transfer_breaks.file_name,
    transfer_breaks.file_version,
    transfer_breaks.file_version_num,
    transfer_breaks.transfer_amount_usd,
    transfer_breaks.settled_amount_usd,
    transfer_breaks.difference_usd,
    transfer_breaks.break_reason
from transfer_breaks
union all
select
    unknown_breaks.transfer_id,
    unknown_breaks.worker_id,
    unknown_breaks.employer_id,
    unknown_breaks.pay_period_id,
    unknown_breaks.logical_file,
    unknown_breaks.file_name,
    unknown_breaks.file_version,
    unknown_breaks.file_version_num,
    unknown_breaks.transfer_amount_usd,
    unknown_breaks.settled_amount_usd,
    unknown_breaks.difference_usd,
    unknown_breaks.break_reason
from unknown_breaks
union all
select
    missing_file_breaks.transfer_id,
    missing_file_breaks.worker_id,
    missing_file_breaks.employer_id,
    missing_file_breaks.pay_period_id,
    missing_file_breaks.logical_file,
    missing_file_breaks.file_name,
    missing_file_breaks.file_version,
    missing_file_breaks.file_version_num,
    missing_file_breaks.transfer_amount_usd,
    missing_file_breaks.settled_amount_usd,
    missing_file_breaks.difference_usd,
    missing_file_breaks.break_reason
from missing_file_breaks
