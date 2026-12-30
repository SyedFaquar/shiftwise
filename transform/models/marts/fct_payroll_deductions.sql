-- One row = one deduction line
-- Negative and short deduction amounts are legitimate recovery events.
-- Planned payroll lines fill in only when no deduction file exists for the run.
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
        'actual_file' as deduction_source
    from {{ ref("stg_payroll_deductions") }} as deductions
),

runs_with_files as (
    select distinct landed.pay_period_id
    from landed
),

planned_fallback as (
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
        'planned_fallback' as deduction_source
    from {{ ref("stg_payroll_lines") }} as lines
    where lines.payroll_run_id not in (
            select runs_with_files.pay_period_id
            from runs_with_files
        )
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
        planned_fallback.deduction_id,
        planned_fallback.payroll_line_id,
        planned_fallback.pay_period_id,
        planned_fallback.worker_id,
        planned_fallback.employer_id,
        planned_fallback.gross_pay_usd,
        planned_fallback.deduction_amount_usd,
        planned_fallback.net_pay_usd,
        planned_fallback.loaded_at,
        planned_fallback.deduction_source
    from planned_fallback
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
    cast(combined.gross_pay_usd as decimal(38, 6)) as gross_pay_usd,
    cast(combined.deduction_amount_usd as decimal(38, 6)) as deduction_amount_usd,
    cast(combined.net_pay_usd as decimal(38, 6)) as net_pay_usd,
    combined.deduction_source,
    combined.loaded_at
from combined
left join {{ ref("dim_pay_period") }} as pay_periods
    on combined.pay_period_id = pay_periods.pay_period_id
