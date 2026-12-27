{% macro as_of_date() %}
    cast('{{ var("as_of", "2026-07-01") }}' as date)
{% endmacro %}
