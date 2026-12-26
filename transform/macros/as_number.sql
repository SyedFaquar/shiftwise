{% macro as_number(column_name) %}
    try_cast({{ column_name }} as {{ dbt.type_numeric() }})
{% endmacro %}
