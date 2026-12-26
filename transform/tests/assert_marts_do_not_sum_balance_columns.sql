-- Fail if any mart or report model sums a balance, still-owed, outstanding,
-- or running-balance column. The scan reads graph.nodes so aliased expressions
-- such as sum(recon.still_owed_usd) are caught.
{% set pattern = "sum\\s*\\(\\s*(?:distinct\\s+)?(?:[a-zA-Z0-9_]+\\.)?[a-zA-Z0-9_]*(?:balance|still_owed|outstanding|running)[a-zA-Z0-9_]*\\s*\\)" %}
{% set offenders = [] %}
{% if execute %}
    {% for node in graph.nodes.values() %}
        {% if node.resource_type == "model" and node.package_name == project_name %}
            {% set path = node.original_file_path | replace("\\", "/") | lower %}
            {% if "/marts/" in path or "/reports/" in path %}
                {% set matches = modules.re.findall(pattern, node.raw_code, flags=modules.re.IGNORECASE) %}
                {% if matches %}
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
