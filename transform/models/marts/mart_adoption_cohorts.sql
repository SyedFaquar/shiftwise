-- One row = one employer x product x first-use month x months since
with usage_days as (
    select
        usage_rows.employer_id,
        usage_rows.worker_id,
        usage_rows.product_id,
        usage_rows.usage_date
    from {{ ref("fct_product_usage_daily") }} as usage_rows
),

first_use as (
    select
        usage_days.employer_id,
        usage_days.worker_id,
        usage_days.product_id,
        min(usage_days.usage_date) as first_use_date,
        cast({{ dbt.date_trunc("month", "min(usage_days.usage_date)") }} as date) as first_use_month
    from usage_days
    group by
        usage_days.employer_id,
        usage_days.worker_id,
        usage_days.product_id
),

data_through as (
    select max(usage_days.usage_date) as data_through_date
    from usage_days
),

month_offsets as (
    select 0 as months_since
    union all
    select 1 as months_since
    union all
    select 2 as months_since
    union all
    select 3 as months_since
    union all
    select 4 as months_since
    union all
    select 5 as months_since
    union all
    select 6 as months_since
    union all
    select 7 as months_since
    union all
    select 8 as months_since
    union all
    select 9 as months_since
    union all
    select 10 as months_since
    union all
    select 11 as months_since
    union all
    select 12 as months_since
),

cohort_workers as (
    select
        first_use.employer_id,
        first_use.product_id,
        first_use.first_use_month,
        first_use.worker_id,
        first_use.first_use_date,
        month_offsets.months_since
    from first_use
    cross join month_offsets
),

repeat_use as (
    select
        cohort_workers.employer_id,
        cohort_workers.product_id,
        cohort_workers.first_use_month,
        cohort_workers.months_since,
        cohort_workers.worker_id,
        max(
            case
                when usage_days.usage_date is not null then 1
                else 0
            end
        ) as used_in_month
    from cohort_workers
    left join usage_days
        on cohort_workers.worker_id = usage_days.worker_id
            and cohort_workers.product_id = usage_days.product_id
            and cohort_workers.employer_id = usage_days.employer_id
            and usage_days.usage_date >= {{ dbt.dateadd(
                "month",
                "cohort_workers.months_since",
                "cohort_workers.first_use_month"
            ) }}
            and usage_days.usage_date < {{ dbt.dateadd(
                "month",
                "cohort_workers.months_since + 1",
                "cohort_workers.first_use_month"
            ) }}
    group by
        cohort_workers.employer_id,
        cohort_workers.product_id,
        cohort_workers.first_use_month,
        cohort_workers.months_since,
        cohort_workers.worker_id
),

cohort_months as (
    select distinct
        first_use.employer_id,
        first_use.first_use_month
    from first_use
),

enrolled as (
    select
        cohort_months.employer_id,
        cohort_months.first_use_month,
        count(distinct workers.worker_id) as enrolled_workers
    from cohort_months
    inner join {{ ref("dim_worker") }} as workers
        on cohort_months.employer_id = workers.employer_id
            and workers.is_current
            and workers.enrolled_date < {{ dbt.dateadd("month", 1, "cohort_months.first_use_month") }}
            and (
                workers.terminated_date is null
                or cohort_months.first_use_month <= workers.terminated_date
            )
    group by
        cohort_months.employer_id,
        cohort_months.first_use_month
)

select
    repeat_use.employer_id,
    repeat_use.product_id,
    repeat_use.first_use_month,
    cast(repeat_use.months_since as bigint) as months_since,
    cast(count(distinct repeat_use.worker_id) as bigint) as cohort_workers,
    cast(sum(repeat_use.used_in_month) as bigint) as active_workers,
    cast(
        cast(sum(repeat_use.used_in_month) as decimal(38, 6))
        / nullif(count(distinct repeat_use.worker_id), 0)
        as decimal(38, 6)
    ) as repeat_use_rate,
    cast(
        cast(count(distinct repeat_use.worker_id) as decimal(38, 6))
        / nullif(max(enrolled.enrolled_workers), 0)
        as decimal(38, 6)
    ) as adoption_rate,
    case
        when data_through.data_through_date is null then false
        when {{ dbt.dateadd(
            "month",
            "repeat_use.months_since + " ~ var("cohort_maturity_months", 1),
            "repeat_use.first_use_month"
        ) }}
            <= cast({{ dbt.date_trunc("month", "data_through.data_through_date") }} as date)
            then true
        else false
    end as is_mature
from repeat_use
cross join data_through
left join enrolled
    on repeat_use.employer_id = enrolled.employer_id
        and repeat_use.first_use_month = enrolled.first_use_month
group by
    repeat_use.employer_id,
    repeat_use.product_id,
    repeat_use.first_use_month,
    repeat_use.months_since,
    data_through.data_through_date
