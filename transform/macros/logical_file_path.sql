{% macro logical_file_path(column_name) %}
    regexp_replace(cast({{ column_name }} as varchar), '/v[0-9]+/[^/]+$', '')
{% endmacro %}
