{% macro reconciliation_as_of_date() %}
    {%- if var("reconciliation_as_of", none) is none -%}
        cast({{ dbt.current_timestamp() }} as date)
    {%- else -%}
        cast('{{ var("reconciliation_as_of") }}' as date)
    {%- endif -%}
{% endmacro %}
