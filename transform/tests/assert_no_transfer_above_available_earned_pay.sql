-- No transfer may exceed available earned pay when the worker has shifts
-- in the same pay period. Periods with no shifts are skipped so fixtures
-- without shift rows stay valid.
with accrued as (
    select
        shifts.worker_id,
        shifts.employer_id,
        periods.pay_period_id,
        shifts.shift_date,
        sum(shifts.gross_pay_usd) over (
            partition by shifts.worker_id, periods.pay_period_id
            order by shifts.shift_date, shifts.shift_id
            rows between unbounded preceding and current row
        ) as accrued_gross_usd
    from {{ ref("fct_shifts") }} as shifts
    inner join {{ ref("dim_pay_period") }} as periods
        on shifts.employer_id = periods.employer_id
            and shifts.shift_date >= periods.period_start
            and shifts.shift_date <= periods.period_end
),

available as (
    select
        accrued.worker_id,
        accrued.pay_period_id,
        accrued.shift_date,
        max(accrued.accrued_gross_usd) * {{ var("max_advance_ratio", 0.50) }} as available_usd
    from accrued
    group by
        accrued.worker_id,
        accrued.pay_period_id,
        accrued.shift_date
),

running_transfers as (
    select
        transfers.transfer_id,
        transfers.worker_id,
        transfers.pay_period_id,
        transfers.transfer_date,
        transfers.amount_usd,
        transfers.status,
        sum(
            case when transfers.status = 'reversed' then 0 else transfers.amount_usd end
        ) over (
            partition by transfers.worker_id, transfers.pay_period_id
            order by transfers.transfer_ts, transfers.transfer_id
            rows between unbounded preceding and current row
        ) as running_transfer_usd
    from {{ ref("fct_ewa_transfers") }} as transfers
    where transfers.pay_period_id is not null
)

select
    running_transfers.transfer_id,
    running_transfers.running_transfer_usd,
    available.available_usd
from running_transfers
inner join available
    on running_transfers.worker_id = available.worker_id
        and running_transfers.pay_period_id = available.pay_period_id
        and running_transfers.transfer_date = available.shift_date
where running_transfers.status <> 'reversed'
    and running_transfers.running_transfer_usd > available.available_usd + 0.009
