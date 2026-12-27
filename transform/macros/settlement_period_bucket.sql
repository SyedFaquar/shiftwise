{% macro settlement_period_bucket(settlement_pay_period_id, transfer_id, transfer_pay_period_id) %}
    case
        when {{ settlement_pay_period_id }} is not null then {{ settlement_pay_period_id }}
        when {{ transfer_id }} is not null and {{ transfer_pay_period_id }} is null then 'unassigned'
        else 'unmapped'
    end
{% endmacro %}
