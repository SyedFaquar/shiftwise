-- One row = one pay period × employer × settlement file version
with params as (
    select
        {{ reconciliation_as_of_date() }} as reconciliation_as_of,
        cast({{ var("settlement_grace_days", 3) }} as integer) as settlement_grace_days
),

transfer_periods as (
    select distinct
        transfers.employer_id,
        coalesce(transfers.pay_period_id, 'unassigned') as pay_period_id
    from {{ ref("fct_ewa_transfers") }} as transfers
),

snapshot_versions as (
    select
        snapshot_spine.employer_id,
        snapshot_spine.pay_period_id,
        snapshot_spine.snapshot_file_version as file_version,
        snapshot_spine.snapshot_version_num as file_version_num,
        snapshot_spine.logical_file,
        snapshot_spine.file_name,
        case when snapshot_spine.is_latest_snapshot then 1 else 0 end as is_latest_flag
    from {{ ref("int_settlement__snapshot_spine") }} as snapshot_spine
),

period_transfers as (
    select
        transfers.employer_id,
        coalesce(transfers.pay_period_id, 'unassigned') as pay_period_id,
        min(
            case
                when transfers.status <> 'reversed' then transfers.transfer_date
            end
        ) as earliest_transfer_date,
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
        coalesce(transfers.pay_period_id, 'unassigned')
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
        snapshot_lines.employer_id,
        snapshot_lines.pay_period_id,
        snapshot_lines.snapshot_file_version as file_version,
        min(snapshot_lines.transfer_date) as earliest_settlement_date,
        sum(snapshot_lines.amount_usd) as settled_usd,
        count(*) as settlement_line_count
    from {{ ref("int_settlement__snapshot_lines") }} as snapshot_lines
    group by
        snapshot_lines.employer_id,
        snapshot_lines.pay_period_id,
        snapshot_lines.snapshot_file_version
),

settled_rows as (
    select
        snapshot_versions.pay_period_id,
        snapshot_versions.employer_id,
        pay_periods.pay_date,
        pay_periods.period_start,
        pay_periods.period_end,
        snapshot_versions.logical_file,
        snapshot_versions.file_name,
        snapshot_versions.file_version,
        snapshot_versions.file_version_num,
        coalesce(period_transfers.transfers_paid_usd, 0) as transfers_paid_usd,
        coalesce(period_deductions.deducted_usd, 0) as deducted_usd,
        coalesce(version_settlements.settled_usd, 0) as settled_usd,
        coalesce(period_transfers.transfers_paid_usd, 0)
        - coalesce(period_deductions.deducted_usd, 0) as still_owed_usd,
        coalesce(period_transfers.transfers_paid_usd, 0)
        - coalesce(version_settlements.settled_usd, 0) as difference_usd,
        case
            when snapshot_versions.pay_period_id = 'unmapped'
                and coalesce(version_settlements.settled_usd, 0) <> 0
                then 'outside_pay_period'
            when snapshot_versions.pay_period_id = 'unassigned'
                and {{ settlement_is_past_due(
                    "pay_periods.pay_date",
                    "coalesce(period_transfers.earliest_transfer_date, version_settlements.earliest_settlement_date)",
                    "params.settlement_grace_days",
                    "params.reconciliation_as_of"
                ) }}
                then 'break'
            when coalesce(period_transfers.transfers_paid_usd, 0)
                - coalesce(version_settlements.settled_usd, 0) = 0
                then 'balanced'
            when not (
                {{ settlement_is_past_due(
                    "pay_periods.pay_date",
                    "coalesce(period_transfers.earliest_transfer_date, version_settlements.earliest_settlement_date)",
                    "params.settlement_grace_days",
                    "params.reconciliation_as_of"
                ) }}
                )
                then 'pending'
            else 'break'
        end as reconciliation_status,
        snapshot_versions.is_latest_flag = 1 as is_latest_file_version
    from snapshot_versions
    cross join params
    left join {{ ref("dim_pay_period") }} as pay_periods
        on snapshot_versions.pay_period_id = pay_periods.pay_period_id
    left join period_transfers
        on snapshot_versions.employer_id = period_transfers.employer_id
            and snapshot_versions.pay_period_id = period_transfers.pay_period_id
    left join period_deductions
        on snapshot_versions.employer_id = period_deductions.employer_id
            and snapshot_versions.pay_period_id = period_deductions.pay_period_id
    left join version_settlements
        on snapshot_versions.employer_id = version_settlements.employer_id
            and snapshot_versions.pay_period_id = version_settlements.pay_period_id
            and snapshot_versions.file_version = version_settlements.file_version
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
        case
            when transfer_periods.pay_period_id = 'unassigned' then 'break'
            else 'missing_settlement_file'
        end as reconciliation_status,
        true as is_latest_file_version
    from transfer_periods
    cross join params
    left join {{ ref("dim_pay_period") }} as pay_periods
        on transfer_periods.pay_period_id = pay_periods.pay_period_id
    left join period_transfers
        on transfer_periods.employer_id = period_transfers.employer_id
            and transfer_periods.pay_period_id = period_transfers.pay_period_id
    left join period_deductions
        on transfer_periods.employer_id = period_deductions.employer_id
            and transfer_periods.pay_period_id = period_deductions.pay_period_id
    left join snapshot_versions
        on transfer_periods.employer_id = snapshot_versions.employer_id
            and transfer_periods.pay_period_id = snapshot_versions.pay_period_id
    where snapshot_versions.pay_period_id is null
        and coalesce(period_transfers.transfers_paid_usd, 0) <> 0
        and (
            transfer_periods.pay_period_id = 'unassigned'
            or pay_periods.pay_date is not null
        )
        and {{ settlement_is_past_due(
            "pay_periods.pay_date",
            "period_transfers.earliest_transfer_date",
            "params.settlement_grace_days",
            "params.reconciliation_as_of"
        ) }}
),

combined as (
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
)

select
    combined.pay_period_id,
    combined.employer_id,
    combined.pay_date,
    combined.period_start,
    combined.period_end,
    combined.logical_file,
    combined.file_name,
    combined.file_version,
    combined.file_version_num,
    cast(combined.transfers_paid_usd as decimal(38, 6)) as transfers_paid_usd,
    cast(combined.deducted_usd as decimal(38, 6)) as deducted_usd,
    cast(combined.settled_usd as decimal(38, 6)) as settled_usd,
    cast(combined.still_owed_usd as decimal(38, 6)) as still_owed_usd,
    cast(combined.difference_usd as decimal(38, 6)) as difference_usd,
    combined.reconciliation_status,
    combined.is_latest_file_version
from combined
