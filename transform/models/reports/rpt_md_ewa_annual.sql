-- One row = one report line for one period
-- as_of uses transfer_date and treats a later reversal as still completed.
-- Worker state and settlement file versions remain current-state attributes.
with params as (
    select
        cast('{{ var("md_report_period_start", "2025-10-01") }}' as date) as period_start,
        cast('{{ var("md_report_period_end", "2026-04-30") }}' as date) as period_end,
        {{ as_of_date() }} as as_of_date
),

maryland_workers as (
    select workers.worker_id
    from {{ ref("stg_workers") }} as workers
    where workers.state = 'MD'
),

eligible_transfers as (
    select
        ledger.transfer_id,
        ledger.worker_id,
        ledger.employer_id,
        ledger.pay_period_id,
        ledger.transfer_date,
        ledger.transfer_amount_usd,
        ledger.fee_usd
    from {{ ref("int_ewa__ledger") }} as ledger
    inner join maryland_workers
        on ledger.worker_id = maryland_workers.worker_id
    cross join params
    where (
        ledger.ledger_status <> 'reversed'
        or cast(ledger.updated_at as date) > params.as_of_date
    )
    and ledger.transfer_date >= params.period_start
    and ledger.transfer_date <= params.period_end
    and ledger.transfer_date <= params.as_of_date
),

consumer_counts as (
    select
        eligible_transfers.worker_id,
        count(*) as transfer_count
    from eligible_transfers
    group by eligible_transfers.worker_id
),

multi_advance as (
    select
        eligible_transfers.worker_id,
        eligible_transfers.pay_period_id,
        count(*) as period_transfer_count
    from eligible_transfers
    where eligible_transfers.pay_period_id is not null
    group by
        eligible_transfers.worker_id,
        eligible_transfers.pay_period_id
),

metrics as (
    select
        (select count(*) from consumer_counts) as consumers_served,
        (select count(*) from eligible_transfers) as transaction_count,
        (
            select count(*)
            from consumer_counts
            where consumer_counts.transfer_count >= 2
        ) as repeat_consumers,
        case
            when (select count(*) from consumer_counts) = 0 then 0
            else cast((select count(*) from eligible_transfers) as {{ dbt.type_numeric() }})
                / cast((select count(*) from consumer_counts) as {{ dbt.type_numeric() }})
        end as avg_transactions_per_consumer,
        (select coalesce(sum(eligible_transfers.fee_usd), 0) from eligible_transfers) as total_fees,
        case
            when (select count(*) from eligible_transfers) = 0 then 0
            else cast(
                    (
                        select count(*)
                        from eligible_transfers
                        where eligible_transfers.fee_usd = 0
                    ) as {{ dbt.type_numeric() }}
                )
                / cast((select count(*) from eligible_transfers) as {{ dbt.type_numeric() }})
        end as no_cost_option_share,
        (
            select count(*)
            from eligible_transfers
            where eligible_transfers.transfer_amount_usd <= 75
        ) as advances_at_or_under_75_count,
        (
            select coalesce(sum(eligible_transfers.transfer_amount_usd), 0)
            from eligible_transfers
            where eligible_transfers.transfer_amount_usd <= 75
        ) as advances_at_or_under_75_amount,
        (
            select count(*)
            from eligible_transfers
            where eligible_transfers.transfer_amount_usd > 75
        ) as advances_over_75_count,
        (
            select coalesce(sum(eligible_transfers.transfer_amount_usd), 0)
            from eligible_transfers
            where eligible_transfers.transfer_amount_usd > 75
        ) as advances_over_75_amount,
        (
            select count(distinct multi_advance.worker_id)
            from multi_advance
            where multi_advance.period_transfer_count > 1
        ) as consumers_multi_advance_pay_period
),

unpivoted as (
    select
        'consumers_served' as report_field,
        cast(metrics.consumers_served as {{ dbt.type_numeric() }}) as metric_value
    from metrics
    union all
    select
        'transactions' as report_field,
        cast(metrics.transaction_count as {{ dbt.type_numeric() }}) as metric_value
    from metrics
    union all
    select
        'repeat_consumers' as report_field,
        cast(metrics.repeat_consumers as {{ dbt.type_numeric() }}) as metric_value
    from metrics
    union all
    select
        'avg_transactions_per_consumer' as report_field,
        metrics.avg_transactions_per_consumer as metric_value
    from metrics
    union all
    select
        'total_fees' as report_field,
        metrics.total_fees as metric_value
    from metrics
    union all
    select
        'no_cost_option_share' as report_field,
        metrics.no_cost_option_share as metric_value
    from metrics
    union all
    select
        'advances_at_or_under_75_count' as report_field,
        cast(metrics.advances_at_or_under_75_count as {{ dbt.type_numeric() }}) as metric_value
    from metrics
    union all
    select
        'advances_at_or_under_75_amount' as report_field,
        metrics.advances_at_or_under_75_amount as metric_value
    from metrics
    union all
    select
        'advances_over_75_count' as report_field,
        cast(metrics.advances_over_75_count as {{ dbt.type_numeric() }}) as metric_value
    from metrics
    union all
    select
        'advances_over_75_amount' as report_field,
        metrics.advances_over_75_amount as metric_value
    from metrics
    union all
    select
        'consumers_multi_advance_pay_period' as report_field,
        cast(metrics.consumers_multi_advance_pay_period as {{ dbt.type_numeric() }}) as metric_value
    from metrics
)

select
    params.period_start,
    params.period_end,
    params.as_of_date,
    unpivoted.report_field,
    unpivoted.metric_value,
    fields.definition,
    fields.maryland_reference,
    fields.advisory_url
from unpivoted
cross join params
inner join {{ ref("report_fields_md") }} as fields
    on unpivoted.report_field = fields.report_field
