-- One row = one employer
select
    employers.employer_id,
    employers.employer_name,
    employers.industry,
    employers.state,
    cast(employers.headcount as integer) as headcount,
    employers.pay_frequency,
    employers.go_live_date,
    employers.is_largest_client,
    employers.updated_at
from {{ ref("stg_employers") }} as employers
