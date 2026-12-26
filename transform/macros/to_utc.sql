{% macro to_utc(column_name) %}
    {%- if target.type == "snowflake" -%}
        convert_timezone(
            'UTC',
            try_to_timestamp_tz(cast({{ column_name }} as {{ dbt.type_string() }}))
        )::{{ dbt.type_timestamp() }}
    {%- else -%}
        cast(
            timezone(
                'UTC',
                try_cast({{ column_name }} as timestamp with time zone)
            ) as {{ dbt.type_timestamp() }}
        )
    {%- endif -%}
{% endmacro %}
