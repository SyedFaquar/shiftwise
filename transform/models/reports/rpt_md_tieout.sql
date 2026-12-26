-- One row = one tie-out check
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

ledger_activity as (
    select
        ledger.transfer_id,
        ledger.worker_id,
        ledger.transfer_amount_usd,
        ledger.fee_usd
    from {{ ref("int_ewa__ledger") }} as ledger
    inner join maryland_workers
        on ledger.worker_id = maryland_workers.worker_id
    cross join params
    where ledger.ledger_status <> 'reversed'
        and ledger.transfer_date >= params.period_start
        and ledger.transfer_date <= params.period_end
        and ledger.transfer_date <= params.as_of_date
),

latest_file_versions as (
    select
        settlements.logical_file,
        max(settlements.file_version_num) as latest_file_version_num
    from {{ ref("fct_settlements") }} as settlements
    group by settlements.logical_file
),

latest_settlements as (
    select
        settlements.transfer_id,
        settlements.amount_usd,
        settlements.fee_usd
    from {{ ref("fct_settlements") }} as settlements
    inner join latest_file_versions
        on settlements.logical_file = latest_file_versions.logical_file
            and settlements.file_version_num = latest_file_versions.latest_file_version_num
    inner join maryland_workers
        on settlements.worker_id = maryland_workers.worker_id
    cross join params
    where settlements.transfer_date >= params.period_start
        and settlements.transfer_date <= params.period_end
        and settlements.transfer_date <= params.as_of_date
),

checks as (
    select
        'report_transactions_vs_ledger' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'transactions'
        ) as left_value,
        cast((select count(*) from ledger_activity) as {{ dbt.type_numeric() }}) as right_value
    union all
    select
        'report_fees_vs_ledger' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'total_fees'
        ) as left_value,
        cast(
            (select coalesce(sum(ledger_activity.fee_usd), 0) from ledger_activity)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'report_consumers_vs_ledger' as check_name,
        (
            select report_metrics.metric_value
            from report_metrics
            where report_metrics.report_field = 'consumers_served'
        ) as left_value,
        cast(
            (select count(distinct ledger_activity.worker_id) from ledger_activity)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'ledger_transactions_vs_settlements' as check_name,
        cast((select count(*) from ledger_activity) as {{ dbt.type_numeric() }}) as left_value,
        cast((select count(*) from latest_settlements) as {{ dbt.type_numeric() }}) as right_value
    union all
    select
        'ledger_amount_vs_settlements' as check_name,
        cast(
            (select coalesce(sum(ledger_activity.transfer_amount_usd), 0) from ledger_activity)
            as {{ dbt.type_numeric() }}
        ) as left_value,
        cast(
            (select coalesce(sum(latest_settlements.amount_usd), 0) from latest_settlements)
            as {{ dbt.type_numeric() }}
        ) as right_value
    union all
    select
        'ledger_fees_vs_settlements' as check_name,
        cast(
            (select coalesce(sum(ledger_activity.fee_usd), 0) from ledger_activity)
            as {{ dbt.type_numeric() }}
        ) as left_value,
        cast(
            (select coalesce(sum(latest_settlements.fee_usd), 0) from latest_settlements)
            as {{ dbt.type_numeric() }}
        ) as right_value
)

select
    checks.check_name,
    checks.left_value,
    checks.right_value,
    checks.left_value - checks.right_value as difference_value,
    checks.left_value = checks.right_value as passed
from checks
