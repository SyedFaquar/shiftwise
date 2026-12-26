-- One row = one calendar day
with spine as (
    {{
        dbt_utils.date_spine(
            datepart="day",
            start_date="cast('2024-01-01' as date)",
            end_date="cast('2027-01-01' as date)",
        )
    }}
)

select
    cast(spine.date_day as date) as date_day,
    cast(extract(year from cast(spine.date_day as date)) as integer) as year_number,
    cast(extract(month from cast(spine.date_day as date)) as integer) as month_number,
    cast(extract(day from cast(spine.date_day as date)) as integer) as day_of_month,
    cast(extract(dow from cast(spine.date_day as date)) as integer) as day_of_week
from spine
