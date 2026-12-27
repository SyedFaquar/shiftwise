{% macro settlement_is_past_due(pay_date, transfer_date, grace_days, as_of_date) %}
    {{ dbt.dateadd(
        "day",
        grace_days,
        "coalesce(" ~ pay_date ~ ", " ~ transfer_date ~ ")"
    ) }} < {{ as_of_date }}
{% endmacro %}
