-- One row = one settlement line in one period snapshot version
-- Each logical file keeps its own version history. Snapshot N uses each
-- logical file's highest version that is less than or equal to N.
with settlement_lines as (
    select
        settlements.transfer_id,
        settlements.worker_id,
        settlements.employer_id,
        settlements.pay_period_id as settlement_pay_period_id,
        settlements.transfer_date,
        settlements.amount_usd,
        settlements.fee_usd,
        settlements.logical_file,
        settlements.file_name,
        settlements.file_version,
        settlements.file_version_num,
        coalesce(settlements.pay_period_id, 'unmapped') as pay_period_id
    from {{ ref("fct_settlements") }} as settlements
),

logical_file_versions as (
    select distinct
        settlement_lines.employer_id,
        settlement_lines.pay_period_id,
        settlement_lines.logical_file,
        settlement_lines.file_name,
        settlement_lines.file_version,
        settlement_lines.file_version_num
    from settlement_lines
),

snapshot_versions as (
    select distinct
        logical_file_versions.employer_id,
        logical_file_versions.pay_period_id,
        logical_file_versions.file_version_num as snapshot_version_num
    from logical_file_versions
),

resolved_file_versions as (
    select
        snapshot_versions.employer_id,
        snapshot_versions.pay_period_id,
        snapshot_versions.snapshot_version_num,
        logical_file_versions.logical_file,
        max(logical_file_versions.file_version_num) as resolved_version_num
    from snapshot_versions
    inner join logical_file_versions
        on snapshot_versions.employer_id = logical_file_versions.employer_id
            and snapshot_versions.pay_period_id = logical_file_versions.pay_period_id
            and snapshot_versions.snapshot_version_num
            >= logical_file_versions.file_version_num
    group by
        snapshot_versions.employer_id,
        snapshot_versions.pay_period_id,
        snapshot_versions.snapshot_version_num,
        logical_file_versions.logical_file
),

latest_snapshots as (
    select
        snapshot_versions.employer_id,
        snapshot_versions.pay_period_id,
        max(snapshot_versions.snapshot_version_num) as latest_snapshot_version_num
    from snapshot_versions
    group by
        snapshot_versions.employer_id,
        snapshot_versions.pay_period_id
)

select
    settlement_lines.transfer_id,
    settlement_lines.worker_id,
    settlement_lines.employer_id,
    settlement_lines.pay_period_id,
    settlement_lines.settlement_pay_period_id,
    settlement_lines.transfer_date,
    settlement_lines.amount_usd,
    settlement_lines.fee_usd,
    settlement_lines.logical_file,
    settlement_lines.file_name,
    settlement_lines.file_version,
    settlement_lines.file_version_num,
    resolved_file_versions.snapshot_version_num,
    'v' || cast(resolved_file_versions.snapshot_version_num as {{ dbt.type_string() }})
        as snapshot_file_version,
    resolved_file_versions.snapshot_version_num
    = latest_snapshots.latest_snapshot_version_num as is_latest_snapshot
from resolved_file_versions
inner join settlement_lines
    on resolved_file_versions.employer_id = settlement_lines.employer_id
        and resolved_file_versions.pay_period_id = settlement_lines.pay_period_id
        and resolved_file_versions.logical_file = settlement_lines.logical_file
        and resolved_file_versions.resolved_version_num = settlement_lines.file_version_num
inner join latest_snapshots
    on resolved_file_versions.employer_id = latest_snapshots.employer_id
        and resolved_file_versions.pay_period_id = latest_snapshots.pay_period_id
