-- One row = one deduction line
-- Negative and short deduction amounts are legitimate recovery events.
with landed as (
    select
        deductions.payroll_line_id as deduction_id,
        deductions.payroll_line_id,
        deductions.payroll_run_id as pay_period_id,
        deductions.worker_id,
        deductions.employer_id,
        deductions.gross_pay_usd,
        deductions.transfer_deduction_usd as deduction_amount_usd,
        deductions.net_pay_usd,
        deductions.loaded_at,
        'payroll_deduction_file' as deduction_source
    from {{ ref("stg_payroll_deductions") }} as deductions
),

operational as (
    select
        lines.payroll_line_id as deduction_id,
        lines.payroll_line_id,
        lines.payroll_run_id as pay_period_id,
        lines.worker_id,
        lines.employer_id,
        lines.gross_pay_usd,
        lines.transfer_deduction_usd as deduction_amount_usd,
        lines.net_pay_usd,
        lines.loaded_at,
        'payroll_line' as deduction_source
    from {{ ref("stg_payroll_lines") }} as lines
),

combined as (
    select
        landed.deduction_id,
        landed.payroll_line_id,
        landed.pay_period_id,
        landed.worker_id,
        landed.employer_id,
        landed.gross_pay_usd,
        landed.deduction_amount_usd,
        landed.net_pay_usd,
        landed.loaded_at,
        landed.deduction_source
    from landed
    union all
    select
        operational.deduction_id,
        operational.payroll_line_id,
        operational.pay_period_id,
        operational.worker_id,
        operational.employer_id,
        operational.gross_pay_usd,
        operational.deduction_amount_usd,
        operational.net_pay_usd,
        operational.loaded_at,
        operational.deduction_source
    from operational
    where operational.payroll_line_id not in (
            select landed.payroll_line_id
            from landed
        )
)

select
    combined.deduction_id,
    combined.payroll_line_id,
    combined.pay_period_id,
    combined.worker_id,
    combined.employer_id,
    pay_periods.period_start,
    pay_periods.period_end,
    pay_periods.pay_date,
    combined.gross_pay_usd,
    combined.deduction_amount_usd,
    combined.net_pay_usd,
    combined.deduction_source,
    combined.loaded_at
from combined
left join {{ ref("dim_pay_period") }} as pay_periods
    on combined.pay_period_id = pay_periods.pay_period_id
