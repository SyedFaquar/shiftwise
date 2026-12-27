-- Fail if any mart or report model sums a balance, still-owed, outstanding,
-- or running-balance column. The scan walks balanced parentheses so nested
-- forms such as sum(round(still_owed_usd, 2) + still_owed_usd) are caught.
{% set offenders = [] %}
{% if execute %}
    {% for node in graph.nodes.values() %}
        {% if node.resource_type == "model" and node.package_name == project_name %}
            {% set path = node.original_file_path | replace("\\", "/") | lower %}
            {% if "/marts/" in path or "/reports/" in path %}
                {% set sql = node.raw_code %}
                {% set lower_sql = sql | lower %}
                {% set ns = namespace(found=false, cursor=0) %}
                {% for _ in range(0, 500) %}
                    {% if not ns.found %}
                        {% set start = lower_sql.find("sum", ns.cursor) %}
                        {% if start >= 0 %}
                            {% set after = lower_sql[start + 3:] %}
                            {% set trimmed = after.lstrip() %}
                            {% if trimmed.startswith("(") %}
                                {% set open_at = start + 3 + (after | length) - (trimmed | length) %}
                                {% set scan = namespace(depth=0, index=open_at, closed=false, arg="") %}
                                {% for pos in range(open_at, sql | length) %}
                                    {% if not scan.closed %}
                                        {% set char = sql[pos] %}
                                        {% if char == "(" %}
                                            {% set scan.depth = scan.depth + 1 %}
                                        {% elif char == ")" %}
                                            {% set scan.depth = scan.depth - 1 %}
                                            {% if scan.depth == 0 %}
                                                {% set scan.arg = lower_sql[open_at + 1:pos] %}
                                                {% set scan.closed = true %}
                                                {% set ns.cursor = pos + 1 %}
                                            {% endif %}
                                        {% endif %}
                                    {% endif %}
                                {% endfor %}
                                {% if scan.closed and (
                                    "balance" in scan.arg
                                    or "still_owed" in scan.arg
                                    or "outstanding" in scan.arg
                                    or "running" in scan.arg
                                ) %}
                                    {% set ns.found = true %}
                                {% endif %}
                                {% if not scan.closed %}
                                    {% set ns.cursor = sql | length %}
                                {% endif %}
                            {% else %}
                                {% set ns.cursor = start + 3 %}
                            {% endif %}
                        {% else %}
                            {% set ns.cursor = sql | length %}
                        {% endif %}
                    {% endif %}
                {% endfor %}
                {% if ns.found %}
                    {% do offenders.append(node.name) %}
                {% endif %}
            {% endif %}
        {% endif %}
    {% endfor %}
{% endif %}

{% if offenders | length > 0 %}
select
    offender.model_name
from (
    {% for model_name in offenders %}
    select '{{ model_name }}' as model_name
    {% if not loop.last %}
    union all
    {% endif %}
    {% endfor %}
) as offender
{% else %}
select
    cast(null as {{ dbt.type_string() }}) as model_name
where 1 = 0
{% endif %}
