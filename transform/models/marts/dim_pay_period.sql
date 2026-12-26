-- One row = one employer pay date / pay period
select
    payroll_runs.payroll_run_id as pay_period_id,
    payroll_runs.employer_id,
    payroll_runs.period_start,
    payroll_runs.period_end,
    payroll_runs.pay_date
from {{ ref("stg_payroll_runs") }} as payroll_runs
