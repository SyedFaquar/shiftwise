-- One row = one worker current HR attributes
with latest_extract_dates as (
    select
        hr_weekly.employer_id,
        max(hr_weekly.extract_date) as latest_extract_date
    from {{ ref("stg_client_hr_extract_weekly") }} as hr_weekly
    group by hr_weekly.employer_id
),

latest_extract as (
    select hr_weekly.*
    from {{ ref("stg_client_hr_extract_weekly") }} as hr_weekly
    inner join latest_extract_dates
        on hr_weekly.employer_id = latest_extract_dates.employer_id
            and hr_weekly.extract_date = latest_extract_dates.latest_extract_date
),

from_extract as (
    select
        latest_extract.worker_id,
        latest_extract.employer_id,
        latest_extract.hired_date,
        latest_extract.terminated_date,
        latest_extract.hourly_wage_usd,
        latest_extract.state,
        latest_extract."role",
        latest_extract."location",
        latest_extract.employment_status,
        coalesce(latest_extract.enrolled_date, latest_extract.hired_date) as enrolled_date,
        latest_extract.extract_date as as_of_date
    from latest_extract
),

from_operational as (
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
        workers.hired_date as as_of_date
    from {{ ref("stg_workers") }} as workers
    where workers.worker_id not in (
            select from_extract.worker_id
            from from_extract
        )
)

select * from from_extract
union all
select * from from_operational
