{% macro to_utc(column_name) %}
    {%- set as_text = "cast(" ~ column_name ~ " as " ~ dbt.type_string() ~ ")" -%}
    {%- set offset_pattern = ":[0-9]{2}([.][0-9]+)? ?(Z|[+-][0-9]{2}(:?[0-9]{2})?)$" -%}
    {%- if target.type == "snowflake" -%}
        case
            when {{ as_text }} is null then null
            when regexp_like({{ as_text }}, '.*{{ offset_pattern }}')
                then convert_timezone('UTC', try_to_timestamp_tz({{ as_text }}))::{{ dbt.type_timestamp() }}
            else try_to_timestamp_ntz({{ as_text }})
        end
    {%- else -%}
        case
            when {{ as_text }} is null then null
            when regexp_matches({{ as_text }}, '{{ offset_pattern }}')
                then cast(timezone('UTC', try_cast({{ column_name }} as timestamp with time zone)) as {{ dbt.type_timestamp() }})
            else try_cast({{ column_name }} as {{ dbt.type_timestamp() }})
        end
    {%- endif -%}
{% endmacro %}
