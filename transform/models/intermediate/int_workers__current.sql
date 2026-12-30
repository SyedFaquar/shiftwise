-- One row = one worker current HR attributes
with last_known_extract as (
    select hr_weekly.*
    from {{ ref("stg_client_hr_extract_weekly") }} as hr_weekly
    qualify row_number() over (
            partition by hr_weekly.worker_id
            order by hr_weekly.extract_date desc, hr_weekly.loaded_at desc
        ) = 1
),

from_extract as (
    select
        last_known_extract.worker_id,
        last_known_extract.employer_id,
        last_known_extract.hired_date,
        last_known_extract.terminated_date,
        last_known_extract.hourly_wage_usd,
        last_known_extract.state,
        last_known_extract."role",
        last_known_extract."location",
        last_known_extract.employment_status,
        coalesce(last_known_extract.enrolled_date, last_known_extract.hired_date) as enrolled_date,
        last_known_extract.extract_date as as_of_date
    from last_known_extract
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
