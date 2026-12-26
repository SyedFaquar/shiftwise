-- One row = one transfer × settlement file version behind a reconciliation break
with settlement_files as (
    select
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.logical_file,
        settlements.file_name,
        settlements.file_version,
        settlements.file_version_num
    from {{ ref("fct_settlements") }} as settlements
    group by
        settlements.employer_id,
        settlements.pay_period_id,
        settlements.logical_file,
        settlements.file_name,
        settlements.file_version,
        settlements.file_version_num
),

expected_transfers as (
    select
        transfers.transfer_id,
        transfers.worker_id,
        transfers.employer_id,
        transfers.pay_period_id,
        transfers.amount_usd as transfer_amount_usd,
        transfers.status as transfer_status
    from {{ ref("fct_ewa_transfers") }} as transfers
    where transfers.status <> 'reversed'
),

file_lines as (
    select
        settlements.transfer_id,
        settlements.logical_file,
        settlements.file_version,
        settlements.amount_usd as settled_amount_usd
    from {{ ref("fct_settlements") }} as settlements
),

matched as (
    select
        expected_transfers.transfer_id,
        expected_transfers.worker_id,
        expected_transfers.employer_id,
        expected_transfers.pay_period_id,
        settlement_files.logical_file,
        settlement_files.file_name,
        settlement_files.file_version,
        settlement_files.file_version_num,
        expected_transfers.transfer_amount_usd,
        file_lines.settled_amount_usd,
        expected_transfers.transfer_status
    from settlement_files
    inner join expected_transfers
        on settlement_files.employer_id = expected_transfers.employer_id
            and settlement_files.pay_period_id = expected_transfers.pay_period_id
    left join file_lines
        on expected_transfers.transfer_id = file_lines.transfer_id
            and settlement_files.logical_file = file_lines.logical_file
            and settlement_files.file_version = file_lines.file_version
)

select
    matched.transfer_id,
    matched.worker_id,
    matched.employer_id,
    matched.pay_period_id,
    matched.logical_file,
    matched.file_name,
    matched.file_version,
    matched.file_version_num,
    matched.transfer_amount_usd,
    matched.settled_amount_usd,
    matched.transfer_amount_usd - coalesce(matched.settled_amount_usd, 0) as difference_usd,
    case
        when matched.settled_amount_usd is null then 'missing_settlement'
        when matched.settled_amount_usd < matched.transfer_amount_usd then 'short_settlement'
        when matched.settled_amount_usd > matched.transfer_amount_usd then 'over_settlement'
        else 'amount_mismatch'
    end as break_reason
from matched
where matched.settled_amount_usd is null
    or matched.settled_amount_usd <> matched.transfer_amount_usd
