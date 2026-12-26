{% macro file_period(column_name) %}
    {%- if target.type == "snowflake" -%}
        coalesce(
            nullif(regexp_substr(cast({{ column_name }} as varchar), '[0-9]{4}-[0-9]{2}-[0-9]{2}'), ''),
            nullif(regexp_substr(cast({{ column_name }} as varchar), '[0-9]{4}-[0-9]{2}'), '')
        )
    {%- else -%}
        coalesce(
            nullif(regexp_extract(cast({{ column_name }} as varchar), '[0-9]{4}-[0-9]{2}-[0-9]{2}'), ''),
            nullif(regexp_extract(cast({{ column_name }} as varchar), '[0-9]{4}-[0-9]{2}'), '')
        )
    {%- endif -%}
{% endmacro %}
