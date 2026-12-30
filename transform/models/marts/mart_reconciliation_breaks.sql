-- One row = one transfer × settlement file version behind a reconciliation break
with params as (
    select
        {{ reconciliation_as_of_date() }} as reconciliation_as_of,
        cast({{ var("settlement_grace_days", 3) }} as integer) as settlement_grace_days
),

snapshot_versions as (
    select
        snapshot_spine.employer_id,
        snapshot_spine.pay_period_id,
        snapshot_spine.snapshot_file_version as file_version,
        snapshot_spine.snapshot_version_num as file_version_num,
        snapshot_spine.file_name,
        snapshot_spine.logical_file
    from {{ ref("int_settlement__snapshot_spine") }} as snapshot_spine
),

version_lines as (
    select
        snapshot_lines.transfer_id,
        snapshot_lines.worker_id,
        snapshot_lines.employer_id,
        snapshot_lines.pay_period_id,
        snapshot_lines.settlement_pay_period_id,
        snapshot_lines.snapshot_file_version as file_version,
        sum(snapshot_lines.amount_usd) as settled_amount_usd
    from {{ ref("int_settlement__snapshot_lines") }} as snapshot_lines
    group by
        snapshot_lines.transfer_id,
        snapshot_lines.worker_id,
        snapshot_lines.employer_id,
        snapshot_lines.pay_period_id,
        snapshot_lines.settlement_pay_period_id,
        snapshot_lines.snapshot_file_version
),

period_transfers as (
    select
        transfers.transfer_id,
        transfers.worker_id,
        transfers.employer_id,
        transfers.pay_period_id as matched_pay_period_id,
        transfers.transfer_date,
        transfers.amount_usd as transfer_amount_usd,
        transfers.status as transfer_status,
        coalesce(transfers.pay_period_id, 'unassigned') as pay_period_id
    from {{ ref("fct_ewa_transfers") }} as transfers
),

period_due as (
    select
        period_transfers.employer_id,
        period_transfers.pay_period_id,
        min(
            case
                when period_transfers.transfer_status <> 'reversed'
                    then period_transfers.transfer_date
            end
        ) as earliest_transfer_date,
        max(pay_periods.pay_date) as pay_date
    from period_transfers
    left join {{ ref("dim_pay_period") }} as pay_periods
        on period_transfers.matched_pay_period_id = pay_periods.pay_period_id
    group by
        period_transfers.employer_id,
        period_transfers.pay_period_id
),

transfer_breaks as (
    select
        period_transfers.transfer_id,
        period_transfers.worker_id,
        period_transfers.employer_id,
        period_transfers.pay_period_id,
        snapshot_versions.logical_file,
        snapshot_versions.file_name,
        snapshot_versions.file_version,
        snapshot_versions.file_version_num,
        period_transfers.transfer_amount_usd,
        version_lines.settled_amount_usd,
        case
            when period_transfers.transfer_status = 'reversed'
                then 0 - coalesce(version_lines.settled_amount_usd, 0)
            else period_transfers.transfer_amount_usd
                - coalesce(version_lines.settled_amount_usd, 0)
        end as difference_usd,
        case
            when period_transfers.transfer_status = 'reversed'
                and version_lines.settled_amount_usd is not null
                then 'reversed_still_settled'
            when version_lines.settled_amount_usd is null then 'missing_settlement'
            when version_lines.settled_amount_usd
                < period_transfers.transfer_amount_usd then 'short_settlement'
            when version_lines.settled_amount_usd
                > period_transfers.transfer_amount_usd then 'over_settlement'
            when snapshot_versions.pay_period_id = 'unassigned' then 'missing_pay_period'
            else 'amount_mismatch'
        end as break_reason
    from snapshot_versions
    inner join period_transfers
        on snapshot_versions.employer_id = period_transfers.employer_id
            and snapshot_versions.pay_period_id = period_transfers.pay_period_id
    left join version_lines
        on period_transfers.transfer_id = version_lines.transfer_id
            and snapshot_versions.pay_period_id = version_lines.pay_period_id
            and snapshot_versions.file_version = version_lines.file_version
    left join period_due
        on snapshot_versions.employer_id = period_due.employer_id
            and snapshot_versions.pay_period_id = period_due.pay_period_id
    cross join params
    where snapshot_versions.pay_period_id <> 'unmapped'
        and (
            (
                period_transfers.transfer_status <> 'reversed'
                and (
                    version_lines.settled_amount_usd is null
                    or version_lines.settled_amount_usd <> period_transfers.transfer_amount_usd
                )
                and {{ settlement_is_past_due(
                    "period_due.pay_date",
                    "period_due.earliest_transfer_date",
                    "params.settlement_grace_days",
                    "params.reconciliation_as_of"
                ) }}
            )
            or (
                period_transfers.transfer_status = 'reversed'
                and version_lines.settled_amount_usd is not null
            )
            or (
                snapshot_versions.pay_period_id = 'unassigned'
                and period_transfers.transfer_status <> 'reversed'
                and {{ settlement_is_past_due(
                    "period_due.pay_date",
                    "period_due.earliest_transfer_date",
                    "params.settlement_grace_days",
                    "params.reconciliation_as_of"
                ) }}
            )
        )
),

unknown_breaks as (
    select
        version_lines.transfer_id,
        version_lines.worker_id,
        version_lines.employer_id,
        version_lines.pay_period_id,
        snapshot_versions.logical_file,
        snapshot_versions.file_name,
        snapshot_versions.file_version,
        snapshot_versions.file_version_num,
        cast(null as {{ dbt.type_numeric() }}) as transfer_amount_usd,
        version_lines.settled_amount_usd,
        0 - version_lines.settled_amount_usd as difference_usd,
        'unknown_transfer' as break_reason
    from version_lines
    inner join snapshot_versions
        on version_lines.employer_id = snapshot_versions.employer_id
            and version_lines.pay_period_id = snapshot_versions.pay_period_id
            and version_lines.file_version = snapshot_versions.file_version
    left join period_transfers
        on version_lines.transfer_id = period_transfers.transfer_id
    where period_transfers.transfer_id is null
        and version_lines.pay_period_id <> 'unmapped'
),

wrong_period_breaks as (
    select
        version_lines.transfer_id,
        version_lines.worker_id,
        version_lines.employer_id,
        version_lines.pay_period_id,
        snapshot_versions.logical_file,
        snapshot_versions.file_name,
        snapshot_versions.file_version,
        snapshot_versions.file_version_num,
        period_transfers.transfer_amount_usd,
        version_lines.settled_amount_usd,
        'wrong_pay_period' as break_reason,
        0 - version_lines.settled_amount_usd as difference_usd
    from version_lines
    inner join snapshot_versions
        on version_lines.employer_id = snapshot_versions.employer_id
            and version_lines.pay_period_id = snapshot_versions.pay_period_id
            and version_lines.file_version = snapshot_versions.file_version
    inner join period_transfers
        on version_lines.transfer_id = period_transfers.transfer_id
    where version_lines.pay_period_id <> 'unmapped'
        and period_transfers.matched_pay_period_id is not null
        and period_transfers.matched_pay_period_id <> version_lines.pay_period_id
),

outside_period_breaks as (
    select
        version_lines.transfer_id,
        version_lines.worker_id,
        version_lines.employer_id,
        version_lines.pay_period_id,
        snapshot_versions.logical_file,
        snapshot_versions.file_name,
        snapshot_versions.file_version,
        snapshot_versions.file_version_num,
        cast(null as {{ dbt.type_numeric() }}) as transfer_amount_usd,
        version_lines.settled_amount_usd,
        0 - version_lines.settled_amount_usd as difference_usd,
        'outside_pay_period' as break_reason
    from version_lines
    inner join snapshot_versions
        on version_lines.employer_id = snapshot_versions.employer_id
            and version_lines.pay_period_id = snapshot_versions.pay_period_id
            and version_lines.file_version = snapshot_versions.file_version
    where version_lines.pay_period_id = 'unmapped'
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
        case
            when period_transfers.pay_period_id = 'unassigned' then 'missing_pay_period'
            else 'missing_settlement_file'
        end as break_reason
    from period_transfers
    left join {{ ref("dim_pay_period") }} as pay_periods
        on period_transfers.matched_pay_period_id = pay_periods.pay_period_id
    cross join params
    left join snapshot_versions
        on period_transfers.employer_id = snapshot_versions.employer_id
            and period_transfers.pay_period_id = snapshot_versions.pay_period_id
    where period_transfers.transfer_status <> 'reversed'
        and snapshot_versions.pay_period_id is null
        and (
            period_transfers.pay_period_id = 'unassigned'
            or pay_periods.pay_date is not null
        )
        and {{ settlement_is_past_due(
            "pay_periods.pay_date",
            "period_transfers.transfer_date",
            "params.settlement_grace_days",
            "params.reconciliation_as_of"
        ) }}
),

combined as (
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
        wrong_period_breaks.transfer_id,
        wrong_period_breaks.worker_id,
        wrong_period_breaks.employer_id,
        wrong_period_breaks.pay_period_id,
        wrong_period_breaks.logical_file,
        wrong_period_breaks.file_name,
        wrong_period_breaks.file_version,
        wrong_period_breaks.file_version_num,
        wrong_period_breaks.transfer_amount_usd,
        wrong_period_breaks.settled_amount_usd,
        wrong_period_breaks.difference_usd,
        wrong_period_breaks.break_reason
    from wrong_period_breaks
    union all
    select
        outside_period_breaks.transfer_id,
        outside_period_breaks.worker_id,
        outside_period_breaks.employer_id,
        outside_period_breaks.pay_period_id,
        outside_period_breaks.logical_file,
        outside_period_breaks.file_name,
        outside_period_breaks.file_version,
        outside_period_breaks.file_version_num,
        outside_period_breaks.transfer_amount_usd,
        outside_period_breaks.settled_amount_usd,
        outside_period_breaks.difference_usd,
        outside_period_breaks.break_reason
    from outside_period_breaks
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
)

select
    combined.transfer_id,
    combined.worker_id,
    combined.employer_id,
    combined.pay_period_id,
    combined.logical_file,
    combined.file_name,
    combined.file_version,
    combined.file_version_num,
    cast(combined.transfer_amount_usd as decimal(38, 6)) as transfer_amount_usd,
    cast(combined.settled_amount_usd as decimal(38, 6)) as settled_amount_usd,
    cast(combined.difference_usd as decimal(38, 6)) as difference_usd,
    combined.break_reason
from combined
