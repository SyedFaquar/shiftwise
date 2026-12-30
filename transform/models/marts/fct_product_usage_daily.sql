-- One row = one worker x product x day
{{
    config(
        materialized="incremental",
        incremental_strategy="merge",
        unique_key=["worker_id", "product_id", "usage_date"],
        on_schema_change="append_new_columns",
    )
}}

select
    usage_days.worker_id,
    usage_days.employer_id,
    usage_days.product_id,
    usage_days.usage_date,
    cast(usage_days.event_count as bigint) as event_count,
    cast(usage_days.amount_usd as decimal(38, 6)) as amount_usd,
    usage_days.updated_at
from {{ ref("int_usage__worker_product_days") }} as usage_days
{% if is_incremental() %}
    where usage_days.usage_date >= (
            select {{ dbt.dateadd("day", -1 * var("usage_lookback_days", 3), "max(existing.usage_date)") }}
            from {{ this }} as existing
        )
{% endif %}
