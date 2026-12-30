-- Cohorts without a full follow-up month must be marked immature.
select
    cohorts.employer_id,
    cohorts.product_id,
    cohorts.first_use_month,
    cohorts.months_since,
    cohorts.is_mature
from {{ ref("mart_adoption_cohorts") }} as cohorts
cross join (
    select max(usage.usage_date) as data_through_date
    from {{ ref("fct_product_usage_daily") }} as usage
) as bounds
where bounds.data_through_date is not null
    and cohorts.is_mature = true
    and {{ dbt.dateadd("month", "cohorts.months_since + " ~ var("cohort_maturity_months", 1), "cohorts.first_use_month") }}
        > cast({{ dbt.date_trunc("month", "bounds.data_through_date") }} as date)
