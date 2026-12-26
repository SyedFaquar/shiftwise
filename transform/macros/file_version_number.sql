{% macro file_version_number(column_name) %}
    try_cast(
        case
            when starts_with(lower(cast({{ column_name }} as varchar)), 'v')
                then substr(cast({{ column_name }} as varchar), 2)
            else cast({{ column_name }} as varchar)
        end as integer
    )
{% endmacro %}
