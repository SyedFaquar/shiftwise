-- Outstanding balance is transfers minus deductions. A negative balance is
-- allowed only when the worker-period has a reversal.
with transferred as (
    select
        ledger.worker_id,
        ledger.pay_period_id,
        sum(
            case when ledger.transfer_status = 'reversed' then 0 else ledger.transfer_amount_usd end
        ) as transferred_usd,
        max(case when ledger.transfer_status = 'reversed' then 1 else 0 end) as has_reversal
    from {{ ref("int_ewa__ledger") }} as ledger
    group by
        ledger.worker_id,
        ledger.pay_period_id
),

deducted as (
    select
        deductions.worker_id,
        deductions.pay_period_id,
        sum(deductions.deduction_amount_usd) as deducted_usd
    from {{ ref("fct_payroll_deductions") }} as deductions
    group by
        deductions.worker_id,
        deductions.pay_period_id
)

select
    transferred.worker_id,
    transferred.pay_period_id,
    transferred.transferred_usd,
    coalesce(deducted.deducted_usd, 0) as deducted_usd
from transferred
left join deducted
    on transferred.worker_id = deducted.worker_id
        and transferred.pay_period_id = deducted.pay_period_id
where transferred.transferred_usd - coalesce(deducted.deducted_usd, 0) < -0.009
    and transferred.has_reversal = 0
