{% macro settlement_is_past_due(pay_date, transfer_date, grace_days, as_of_date) %}
    {{ dbt.dateadd(
        "day",
        "case when " ~ pay_date ~ " is null then " ~ var("unassigned_grace_days", 35)
            ~ " else " ~ grace_days ~ " end",
        "coalesce(" ~ pay_date ~ ", " ~ transfer_date ~ ")"
    ) }} < {{ as_of_date }}
{% endmacro %}
