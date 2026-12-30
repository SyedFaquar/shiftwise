-- A worker missing from the latest extract keeps last-known HR attributes
-- in current, snapshot, and dim_worker.
with latest as (
    select max(changes.extract_date) as latest_extract_date
    from {{ ref("int_workers__extract_changes") }} as changes
),

missing_workers as (
    select
        changes.worker_id,
        changes."role",
        changes."location",
        changes.hourly_wage_usd,
        changes.employment_status
    from {{ ref("int_workers__extract_changes") }} as changes
    inner join latest
        on changes.extract_date = latest.latest_extract_date
    where changes.change_type = 'missing'
)

select
    missing_workers.worker_id,
    current_workers."role" as current_role,
    missing_workers."role" as last_role
from missing_workers
inner join {{ ref("int_workers__current") }} as current_workers
    on missing_workers.worker_id = current_workers.worker_id
inner join {{ ref("dim_worker") }} as workers
    on missing_workers.worker_id = workers.worker_id
        and workers.is_current
inner join {{ ref("workers_snapshot") }} as snapshot_rows
    on missing_workers.worker_id = snapshot_rows.worker_id
        and snapshot_rows.dbt_valid_to is null
where current_workers."role" is distinct from missing_workers."role"
    or current_workers."location" is distinct from missing_workers."location"
    or current_workers.hourly_wage_usd is distinct from missing_workers.hourly_wage_usd
    or current_workers.employment_status is distinct from missing_workers.employment_status
    or workers."role" is distinct from missing_workers."role"
    or workers."location" is distinct from missing_workers."location"
    or workers.hourly_wage_usd is distinct from missing_workers.hourly_wage_usd
    or workers.employment_status is distinct from missing_workers.employment_status
    or snapshot_rows."role" is distinct from missing_workers."role"
    or snapshot_rows."location" is distinct from missing_workers."location"
    or snapshot_rows.hourly_wage_usd is distinct from missing_workers.hourly_wage_usd
    or snapshot_rows.employment_status is distinct from missing_workers.employment_status
