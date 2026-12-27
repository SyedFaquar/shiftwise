-- One row = one settlement line in one period snapshot version
-- Logical-file versions are global. Snapshot N uses each file's highest
-- global version <= N, even when that version has no lines in the period.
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
        {{ settlement_period_bucket(
            "settlements.pay_period_id",
            "transfers.transfer_id",
            "transfers.pay_period_id"
        ) }} as pay_period_id
    from {{ ref("fct_settlements") }} as settlements
    left join {{ ref("fct_ewa_transfers") }} as transfers
        on settlements.transfer_id = transfers.transfer_id
),

file_employers as (
    select distinct
        settlement_lines.logical_file,
        settlement_lines.employer_id
    from settlement_lines
),

loaded_versions as (
    select
        {{ logical_file_path("loaded_files.file_name") }} as logical_file,
        loaded_files.file_name,
        loaded_files.file_version,
        {{ file_version_number("loaded_files.file_version") }} as file_version_num
    from {{ source("raw", "loaded_files") }} as loaded_files
    where loaded_files.table_name = 'settlement_files'
),

global_file_versions as (
    select distinct
        file_employers.employer_id,
        settlement_lines.logical_file,
        settlement_lines.file_name,
        settlement_lines.file_version,
        settlement_lines.file_version_num
    from settlement_lines
    inner join file_employers
        on settlement_lines.logical_file = file_employers.logical_file
    union distinct
    select distinct
        file_employers.employer_id,
        loaded_versions.logical_file,
        loaded_versions.file_name,
        loaded_versions.file_version,
        loaded_versions.file_version_num
    from loaded_versions
    inner join file_employers
        on loaded_versions.logical_file = file_employers.logical_file
),

period_files as (
    select distinct
        settlement_lines.employer_id,
        settlement_lines.pay_period_id,
        settlement_lines.logical_file
    from settlement_lines
),

snapshot_versions as (
    select distinct
        period_files.employer_id,
        period_files.pay_period_id,
        global_file_versions.file_version_num as snapshot_version_num
    from period_files
    inner join global_file_versions
        on period_files.employer_id = global_file_versions.employer_id
            and period_files.logical_file = global_file_versions.logical_file
),

resolved_file_versions as (
    select
        snapshot_versions.employer_id,
        snapshot_versions.pay_period_id,
        snapshot_versions.snapshot_version_num,
        period_files.logical_file,
        max(global_file_versions.file_version_num) as resolved_version_num
    from snapshot_versions
    inner join period_files
        on snapshot_versions.employer_id = period_files.employer_id
            and snapshot_versions.pay_period_id = period_files.pay_period_id
    inner join global_file_versions
        on period_files.employer_id = global_file_versions.employer_id
            and period_files.logical_file = global_file_versions.logical_file
            and snapshot_versions.snapshot_version_num
            >= global_file_versions.file_version_num
    group by
        snapshot_versions.employer_id,
        snapshot_versions.pay_period_id,
        snapshot_versions.snapshot_version_num,
        period_files.logical_file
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
    latest_snapshots.latest_snapshot_version_num,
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
