-- One row = one transfer
with transfers as (
    select
        transfer_rows.transfer_id,
        transfer_rows.worker_id,
        transfer_rows.employer_id,
        transfer_rows.pay_period_id,
        transfer_rows.transfer_ts,
        transfer_rows.transfer_date,
        transfer_rows.amount_usd,
        transfer_rows.fee_usd,
        transfer_rows.status,
        transfer_rows.updated_at
    from {{ ref("fct_ewa_transfers") }} as transfer_rows
),

latest_versions as (
    select
        settlements.employer_id,
        settlements.pay_period_id,
        max(settlements.file_version_num) as latest_file_version_num
    from {{ ref("fct_settlements") }} as settlements
    group by
        settlements.employer_id,
        settlements.pay_period_id
),

latest_settlements as (
    select
        settlements.transfer_id,
        sum(settlements.amount_usd) as settled_amount_usd,
        sum(settlements.fee_usd) as settled_fee_usd,
        count(*) as settlement_line_count
    from {{ ref("fct_settlements") }} as settlements
    inner join latest_versions
        on settlements.employer_id = latest_versions.employer_id
            and settlements.pay_period_id = latest_versions.pay_period_id
            and settlements.file_version_num = latest_versions.latest_file_version_num
    group by settlements.transfer_id
),

period_deductions as (
    select
        deductions.worker_id,
        deductions.pay_period_id,
        sum(deductions.deduction_amount_usd) as deduction_amount_usd,
        count(*) as deduction_line_count
    from {{ ref("fct_payroll_deductions") }} as deductions
    group by
        deductions.worker_id,
        deductions.pay_period_id
),

periods_with_deductions as (
    select distinct deductions.pay_period_id
    from {{ ref("fct_payroll_deductions") }} as deductions
),

ordered_transfers as (
    select
        transfers.transfer_id,
        transfers.worker_id,
        transfers.employer_id,
        transfers.pay_period_id,
        transfers.transfer_ts,
        transfers.transfer_date,
        transfers.amount_usd,
        transfers.fee_usd,
        transfers.status,
        transfers.updated_at,
        sum(
            case
                when transfers.status = 'reversed' then 0
                else transfers.amount_usd
            end
        ) over (
            partition by transfers.worker_id, transfers.pay_period_id
            order by transfers.transfer_ts, transfers.transfer_id
            rows between unbounded preceding and current row
        ) as running_transfer_usd
    from transfers
),

matched_transfers as (
    select
        ordered_transfers.transfer_id,
        ordered_transfers.worker_id,
        ordered_transfers.employer_id,
        ordered_transfers.pay_period_id,
        ordered_transfers.transfer_ts,
        ordered_transfers.transfer_date,
        ordered_transfers.amount_usd as transfer_amount_usd,
        ordered_transfers.fee_usd,
        ordered_transfers.status as transfer_status,
        ordered_transfers.updated_at,
        latest_settlements.settled_amount_usd,
        latest_settlements.settled_fee_usd,
        period_deductions.deduction_amount_usd as period_deduction_usd,
        periods_with_deductions.pay_period_id as deducted_pay_period_id,
        coalesce(latest_settlements.settlement_line_count, 0) as settlement_line_count,
        coalesce(period_deductions.deduction_line_count, 0) as deduction_line_count,
        case
            when ordered_transfers.status = 'reversed' then 0
            when period_deductions.deduction_amount_usd is null then 0
            when period_deductions.deduction_amount_usd
                >= ordered_transfers.running_transfer_usd
                then ordered_transfers.amount_usd
            when period_deductions.deduction_amount_usd
                > ordered_transfers.running_transfer_usd - ordered_transfers.amount_usd
                then period_deductions.deduction_amount_usd
                    - (ordered_transfers.running_transfer_usd - ordered_transfers.amount_usd)
            else 0
        end as deducted_amount_usd
    from ordered_transfers
    left join latest_settlements
        on ordered_transfers.transfer_id = latest_settlements.transfer_id
    left join period_deductions
        on ordered_transfers.worker_id = period_deductions.worker_id
            and ordered_transfers.pay_period_id = period_deductions.pay_period_id
    left join periods_with_deductions
        on ordered_transfers.pay_period_id = periods_with_deductions.pay_period_id
)

select
    matched_transfers.transfer_id,
    matched_transfers.worker_id,
    matched_transfers.employer_id,
    matched_transfers.pay_period_id,
    matched_transfers.transfer_ts,
    matched_transfers.transfer_date,
    matched_transfers.transfer_amount_usd,
    matched_transfers.fee_usd,
    matched_transfers.transfer_status,
    matched_transfers.settled_amount_usd,
    matched_transfers.settled_fee_usd,
    matched_transfers.settlement_line_count,
    matched_transfers.period_deduction_usd,
    matched_transfers.deduction_line_count,
    matched_transfers.deducted_amount_usd,
    matched_transfers.updated_at,
    matched_transfers.transfer_amount_usd
    - matched_transfers.deducted_amount_usd as still_owed_usd,
    case
        when matched_transfers.transfer_status = 'reversed' then 'reversed'
        when matched_transfers.settlement_line_count = 0 then 'unmatched'
        when matched_transfers.settled_amount_usd
            < matched_transfers.transfer_amount_usd then 'short'
        when matched_transfers.deducted_pay_period_id is not null
            and matched_transfers.deducted_amount_usd
            < matched_transfers.transfer_amount_usd then 'short'
        else 'settled'
    end as ledger_status
from matched_transfers
