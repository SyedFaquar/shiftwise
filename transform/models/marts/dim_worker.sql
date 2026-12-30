-- One row = one worker x validity window
-- depends_on: {{ ref("workers_snapshot") }}
with hr_weekly as (
    select
        hr_weekly.worker_id,
        hr_weekly.employer_id,
        hr_weekly.hired_date,
        hr_weekly.terminated_date,
        hr_weekly.hourly_wage_usd,
        hr_weekly.state,
        hr_weekly."role",
        hr_weekly."location",
        hr_weekly.employment_status,
        hr_weekly.extract_date,
        coalesce(hr_weekly.enrolled_date, hr_weekly.hired_date) as enrolled_date
    from {{ ref("stg_client_hr_extract_weekly") }} as hr_weekly
),

ordered as (
    select
        hr_weekly.*,
        lag(hr_weekly."role") over (
            partition by hr_weekly.worker_id
            order by hr_weekly.extract_date
        ) as previous_role,
        lag(hr_weekly."location") over (
            partition by hr_weekly.worker_id
            order by hr_weekly.extract_date
        ) as previous_location,
        lag(hr_weekly.hourly_wage_usd) over (
            partition by hr_weekly.worker_id
            order by hr_weekly.extract_date
        ) as previous_hourly_wage_usd,
        lag(hr_weekly.employment_status) over (
            partition by hr_weekly.worker_id
            order by hr_weekly.extract_date
        ) as previous_employment_status
    from hr_weekly
),

version_starts as (
    select
        ordered.worker_id,
        ordered.employer_id,
        ordered.hired_date,
        ordered.terminated_date,
        ordered.hourly_wage_usd,
        ordered.state,
        ordered."role",
        ordered."location",
        ordered.employment_status,
        ordered.enrolled_date,
        case
            when ordered.previous_role is null then ordered.hired_date
            else ordered.extract_date
        end as valid_from
    from ordered
    where ordered.previous_role is null
        or ordered."role" is distinct from ordered.previous_role
        or ordered."location" is distinct from ordered.previous_location
        or ordered.hourly_wage_usd is distinct from ordered.previous_hourly_wage_usd
        or ordered.employment_status is distinct from ordered.previous_employment_status
),

extract_windows as (
    select
        version_starts.worker_id,
        version_starts.employer_id,
        version_starts.hired_date,
        version_starts.terminated_date,
        version_starts.hourly_wage_usd,
        version_starts.state,
        version_starts."role",
        version_starts."location",
        version_starts.employment_status,
        version_starts.enrolled_date,
        version_starts.valid_from,
        lead(version_starts.valid_from) over (
            partition by version_starts.worker_id
            order by version_starts.valid_from
        ) as valid_to
    from version_starts
),

operational_fallback as (
    select
        workers.worker_id,
        workers.employer_id,
        workers.hired_date,
        workers.terminated_date,
        workers.hourly_wage_usd,
        workers.state,
        'associate' as "role",
        'site_1' as "location",
        case
            when workers.terminated_date is null then 'active'
            else 'terminated'
        end as employment_status,
        workers.hired_date as enrolled_date,
        workers.hired_date as valid_from,
        case
            when workers.terminated_date is null then cast(null as date)
            else cast({{ dbt.dateadd("day", 1, "workers.terminated_date") }} as date)
        end as valid_to
    from {{ ref("stg_workers") }} as workers
    where workers.worker_id not in (
            select extract_windows.worker_id
            from extract_windows
        )
),

combined as (
    select * from extract_windows
    union all
    select * from operational_fallback
),

snapshot_current as (
    {% set snapshot_relation = none %}
    {% if execute %}
        {% set snapshot_relation = adapter.get_relation(
            database=this.database,
            schema="snapshots",
            identifier="workers_snapshot"
        ) %}
    {% endif %}
    {% if snapshot_relation %}
        select
            snapshot_rows.worker_id,
            snapshot_rows.dbt_scd_id
        from {{ snapshot_relation }} as snapshot_rows
        where snapshot_rows.dbt_valid_to is null
    {% else %}
        select
            cast(null as {{ dbt.type_string() }}) as worker_id,
            cast(null as {{ dbt.type_string() }}) as dbt_scd_id
        where false
    {% endif %}
)

select
    {{ dbt_utils.generate_surrogate_key(["combined.worker_id", "combined.valid_from"]) }} as worker_sk,
    combined.worker_id,
    combined.employer_id,
    combined.hired_date,
    combined.terminated_date,
    cast(combined.hourly_wage_usd as decimal(38, 6)) as hourly_wage_usd,
    combined.state,
    combined."role",
    combined."location",
    combined.employment_status,
    combined.enrolled_date,
    combined.valid_from,
    combined.valid_to,
    combined.valid_to is null as is_current,
    snapshot_current.dbt_scd_id
from combined
left join snapshot_current
    on combined.worker_id = snapshot_current.worker_id
        and combined.valid_to is null
