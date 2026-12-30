-- adoption_rate must be present when the enrolled denominator is positive.
select
    cohorts.employer_id,
    cohorts.product_id,
    cohorts.first_use_month,
    cohorts.months_since,
    cohorts.adoption_rate
from {{ ref("mart_adoption_cohorts") }} as cohorts
where cohorts.adoption_rate is null
