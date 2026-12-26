-- One row = one tie-out check
-- Independent recomputation uses facts and current worker state.
-- Reversed settlement lines are excluded from settlement totals and surfaced
-- separately so genuine amount mismatches still fail.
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

report_metrics as (
    select
        report.report_field,
        report.metric_value
    from {{ ref("rpt_md_ewa_annual") }} as report
),

fact_activity as (
    select
        transfers.transfer_id,
        transfers.worker_id,
        transfers.pay_period_id,
        transfers.amount_usd as transfer_amount_usd,
        transfers.fee_usd,
        transfers.status,
        transfers.updated_at
    from {{ ref("fct_ewa_transfers") }} as transfers
    inner join maryland_workers
        on transfers.worker_id = maryland_workers.worker_id
    cross join params
    where (
        transfers.status <> 'reversed'
        or cast(transfers.updated_at as date) > params.as_of_date
    )
    and transfers.transfer_date >= params.period_start
    and transfers.transfer_date <= params.period_end
    and transfers.transfer_date <= params.as_of_date
),

consumer_counts as (
    select
        fact_activity.worker_id,
        count(*) as transfer_count
    from fact_activity
    group by fact_activity.worker_id
),

multi_advance as (
    select
        fact_activity.worker_id,
        fact_activity.pay_period_id,
        count(*) as period_transfer_count
    from fact_activity
    where fact_activity.pay_period_id is not null
    group by
        fact_activity.worker_id,
        fact_activity.pay_period_id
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
        settlements.amount_usd,
        settlements.fee_usd,
        transfers.status as transfer_status,
        transfers.updated_at as transfer_updated_at
    from {{ ref("fct_settlements") }} as settlements
    inner join latest_versions
        on settlements.employer_id = latest_versions.employer_id
            and settlements.pay_period_id is not distinct from latest_versions.pay_period_id
            and settlements.file_version_num = latest_versions.latest_file_version_num
    inner join maryland_workers
        on settlements.worker_id = maryland_workers.worker_id
    left join {{ ref("fct_ewa_transfers") }} as transfers
        on settlements.transfer_id = transfers.transfer_id
    cross join params
    where settlements.transfer_date >= params.period_start
        and settlements.transfer_date <= params.period_end
        and settlements.transfer_date <= params.as_of_date
),

completed_settlements as (
    select
        latest_settlements.transfer_id,
        latest_settlements.amount_usd,
        latest_settlements.fee_usd
    from latest_settlements
    cross join params
    where latest_settlements.transfer_status is null
        or latest_settlements.transfer_status <> 'reversed'
        or cast(latest_settlements.transfer_updated_at as date) > params.as_of_date
),

reversed_settlement_lines as (
    select count(*) as reversed_line_count
    from latest_settlements
    cross join params
    where latest_settlements.transfer_status = 'reversed'
        and cast(latest_settlements.transfer_updated_at as date) <= params.as_of_date
),

flagged_reversed_breaks as (
    select count(distinct breaks.transfer_id) as flagged_count
    from {{ ref("mart_reconciliation_breaks") }} as breaks
    inner join latest_settlements
        on breaks.transfer_id = latest_settlements.transfer_id
    inner join latest_versions
        on breaks.pay_period_id = latest_versions.pay_period_id
            and breaks.file_version_num = latest_versions.latest_file_version_num
    cross join params
    where breaks.break_reason = 'reversed_still_settled'
        and latest_settlements.transfer_status = 'reversed'
        and cast(latest_settlements.transfer_updated_at as date) <= params.as_of_date
),

independent_metrics as (
    select
        (select count(*) from consumer_counts) as consumers_served,
        (select count(*) from fact_activity) as transaction_count,
        (
            select count(*)
            from consumer_counts
            where consumer_counts.transfer_count >= 2
        ) as repeat_consumers,
        case
            when (select count(*) from consumer_counts) = 0 then 0
            else cast((select count(*) from fact_activity) as {{ dbt.type_numeric() }})
                / cast((select count(*) from consumer_counts) as {{ dbt.type_numeric() }})
        end as avg_transactions_per_consumer,
        (select coalesce(sum(fact_activity.fee_usd), 0) from fact_activity) as total_fees,
        case
            when (select count(*) from fact_activity) = 0 then 0
            else cast(
                    (
                        select count(*)
                        from fact_activity
                        where fact_activity.fee_usd = 0
                    ) as {{ dbt.type_numeric() }}
                )
                / cast((select count(*) from fact_activity) as {{ dbt.type_numeric() }})
        end as no_cost_option_share,
        (
            select count(*)
            from fact_activity
            where fact_activity.transfer_amount_usd <= 75
        ) as advances_at_or_under_75_count,
        (
            select coalesce(sum(fact_activity.transfer_amount_usd), 0)
            from fact_activity
            where fact_activity.transfer_amount_usd <= 75
        ) as advances_at_or_under_75_amount,
        (
            select count(*)
            from fact_activity
            where fact_activity.transfer_amount_usd > 75
        ) as advances_over_75_count,
        (
            select coalesce(sum(fact_activity.transfer_amount_usd), 0)
            from fact_activity
            where fact_activity.transfer_amount_usd > 75
        ) as advances_over_75_amount,
        (
            select coalesce(sum(fact_activity.transfer_amount_usd), 0)
            from fact_activity
        ) as principal_amount,
        (
            select count(distinct multi_advance.worker_id)
            from multi_advance
            where multi_advance.period_transfer_count > 1
        ) as consumers_multi_advance_pay_period
),

checks as (
    select
        'report_transactions_vs_facts' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'transactions'
        ) as left_value,
        cast(
            (select independent_metrics.transaction_count from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'report_fees_vs_facts' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'total_fees'
        ) as left_value,
        cast(
            (select independent_metrics.total_fees from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'report_consumers_vs_facts' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'consumers_served'
        ) as left_value,
        cast(
            (select independent_metrics.consumers_served from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'report_repeat_consumers_vs_facts' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'repeat_consumers'
        ) as left_value,
        cast(
            (select independent_metrics.repeat_consumers from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'report_avg_transactions_vs_facts' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'avg_transactions_per_consumer'
        ) as left_value,
        cast(
            (select independent_metrics.avg_transactions_per_consumer from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'report_no_cost_share_vs_facts' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'no_cost_option_share'
        ) as left_value,
        cast(
            (select independent_metrics.no_cost_option_share from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'report_multi_advance_vs_facts' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'consumers_multi_advance_pay_period'
        ) as left_value,
        cast(
            (
                select independent_metrics.consumers_multi_advance_pay_period
                from independent_metrics
            ) as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'bucket_count_sums_to_transactions' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'advances_at_or_under_75_count'
        )
        + (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'advances_over_75_count'
        ) as left_value,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'transactions'
        ) as right_value
    union all
    select
        'bucket_amount_sums_to_principal' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'advances_at_or_under_75_amount'
        )
        + (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'advances_over_75_amount'
        ) as left_value,
        cast(
            (select independent_metrics.principal_amount from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'facts_transactions_vs_settlements' as check_name,
        cast(
            (select independent_metrics.transaction_count from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as left_value,
        cast((select count(*) from completed_settlements) as {{ dbt.type_numeric() }}) as right_value
    union all
    select
        'facts_amount_vs_settlements' as check_name,
        cast(
            (select independent_metrics.principal_amount from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as left_value,
        cast(
            (select coalesce(sum(completed_settlements.amount_usd), 0) from completed_settlements)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'facts_fees_vs_settlements' as check_name,
        cast(
            (select independent_metrics.total_fees from independent_metrics)
            as {{ dbt.type_numeric() }}
        ) as left_value,
        cast(
            (select coalesce(sum(completed_settlements.fee_usd), 0) from completed_settlements)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'reversed_settlement_lines_are_flagged' as check_name,
        cast(
            (select reversed_settlement_lines.reversed_line_count from reversed_settlement_lines)
            as {{ dbt.type_numeric() }}
        ) as left_value,
        cast(
            (select flagged_reversed_breaks.flagged_count from flagged_reversed_breaks)
            as {{ dbt.type_numeric() }}
        ) as right_value
)

select
    checks.check_name,
    checks.left_value,
    checks.right_value,
    checks.left_value - checks.right_value as difference_value,
    round(checks.left_value, 6) = round(checks.right_value, 6) as passed
from checks
