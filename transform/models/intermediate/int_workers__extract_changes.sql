-- One row = one worker x extract date x change
with extracts as (
    select
        hr_weekly.employer_id,
        hr_weekly.worker_id,
        hr_weekly.extract_date,
        hr_weekly.hired_date,
        hr_weekly.terminated_date,
        hr_weekly.hourly_wage_usd,
        hr_weekly."role",
        hr_weekly."location",
        hr_weekly.employment_status,
        hr_weekly.enrolled_date
    from {{ ref("stg_client_hr_extract_weekly") }} as hr_weekly
),

extract_dates as (
    select distinct
        extracts.employer_id,
        extracts.extract_date
    from extracts
),

dated as (
    select
        extract_dates.employer_id,
        extract_dates.extract_date,
        lag(extract_dates.extract_date) over (
            partition by extract_dates.employer_id
            order by extract_dates.extract_date
        ) as previous_extract_date
    from extract_dates
),

current_rows as (
    select
        extracts.*,
        dated.previous_extract_date
    from extracts
    inner join dated
        on extracts.employer_id = dated.employer_id
            and extracts.extract_date = dated.extract_date
),

previous_rows as (
    select
        extracts.employer_id,
        extracts.worker_id,
        extracts.extract_date,
        extracts.hourly_wage_usd,
        extracts."role",
        extracts."location",
        extracts.employment_status,
        extracts.terminated_date
    from extracts
),

appeared as (
    select
        current_rows.employer_id,
        current_rows.worker_id,
        current_rows.extract_date,
        current_rows.previous_extract_date,
        current_rows.hired_date,
        current_rows.terminated_date,
        current_rows.hourly_wage_usd,
        current_rows."role",
        current_rows."location",
        current_rows.employment_status,
        previous_rows.hourly_wage_usd as previous_hourly_wage_usd,
        previous_rows."role" as previous_role,
        previous_rows."location" as previous_location,
        previous_rows.employment_status as previous_employment_status,
        case
            when previous_rows.worker_id is null then 'new'
            when current_rows."role" is distinct from previous_rows."role"
                or current_rows."location" is distinct from previous_rows."location"
                or current_rows.hourly_wage_usd is distinct from previous_rows.hourly_wage_usd
                or current_rows.employment_status is distinct from previous_rows.employment_status
                then 'changed'
            else 'unchanged'
        end as change_type
    from current_rows
    left join previous_rows
        on current_rows.employer_id = previous_rows.employer_id
            and current_rows.worker_id = previous_rows.worker_id
            and current_rows.previous_extract_date = previous_rows.extract_date
),

missing as (
    select
        previous_rows.employer_id,
        previous_rows.worker_id,
        dated.extract_date,
        dated.previous_extract_date,
        cast(null as date) as hired_date,
        previous_rows.terminated_date,
        previous_rows.hourly_wage_usd,
        previous_rows."role",
        previous_rows."location",
        previous_rows.employment_status,
        previous_rows.hourly_wage_usd as previous_hourly_wage_usd,
        previous_rows."role" as previous_role,
        previous_rows."location" as previous_location,
        previous_rows.employment_status as previous_employment_status,
        'missing' as change_type
    from dated
    inner join previous_rows
        on dated.employer_id = previous_rows.employer_id
            and dated.previous_extract_date = previous_rows.extract_date
    left join extracts as current_extract
        on previous_rows.employer_id = current_extract.employer_id
            and previous_rows.worker_id = current_extract.worker_id
            and dated.extract_date = current_extract.extract_date
    where dated.previous_extract_date is not null
        and current_extract.worker_id is null
)

select
    appeared.employer_id,
    appeared.worker_id,
    appeared.extract_date,
    appeared.previous_extract_date,
    appeared.change_type,
    appeared.hired_date,
    appeared.terminated_date,
    appeared.hourly_wage_usd,
    appeared."role",
    appeared."location",
    appeared.employment_status,
    appeared.previous_hourly_wage_usd,
    appeared.previous_role,
    appeared.previous_location,
    appeared.previous_employment_status,
    (
        appeared.change_type = 'changed'
        and appeared."role" is distinct from appeared.previous_role
    ) as role_changed,
    (
        appeared.change_type = 'changed'
        and appeared."location" is distinct from appeared.previous_location
    ) as location_changed,
    (
        appeared.change_type = 'changed'
        and appeared.hourly_wage_usd is distinct from appeared.previous_hourly_wage_usd
    ) as pay_rate_changed,
    (
        appeared.change_type = 'changed'
        and appeared.employment_status is distinct from appeared.previous_employment_status
    ) as status_changed,
    appeared.change_type = 'missing' as needs_review,
    appeared.terminated_date is not null as is_terminated_exit
from appeared
where appeared.change_type <> 'unchanged'
    or appeared.previous_extract_date is null

union all

select
    missing.employer_id,
    missing.worker_id,
    missing.extract_date,
    missing.previous_extract_date,
    missing.change_type,
    missing.hired_date,
    missing.terminated_date,
    missing.hourly_wage_usd,
    missing."role",
    missing."location",
    missing.employment_status,
    missing.previous_hourly_wage_usd,
    missing.previous_role,
    missing.previous_location,
    missing.previous_employment_status,
    false as role_changed,
    false as location_changed,
    false as pay_rate_changed,
    false as status_changed,
    true as needs_review,
    missing.terminated_date is not null as is_terminated_exit
from missing
