{% macro as_date(column_name) %}
    try_cast({{ column_name }} as date)
{% endmacro %}
