{% test row_count_anomaly(model, date_column) %}

{#
  Compare today's row count with the trailing 7 calendar days.
  Days with no rows count as zero. Skip when fewer than 7 calendar days of
  history exist between the first observed date and today. A zero trailing
  average fails when today has any rows.
#}

with daily as (
    select
        cast({{ date_column }} as date) as event_date,
        count(*) as row_count
    from {{ model }}
    group by cast({{ date_column }} as date)
),

bounds as (
    select
        min(daily.event_date) as first_date,
        max(daily.event_date) as as_of_date
    from daily
),

today_rows as (
    select coalesce(daily.row_count, 0) as today_count
    from bounds
    left join daily
        on daily.event_date = bounds.as_of_date
),

trailing_spine as (
    select calendar.date_day as event_date
    from {{ ref("dim_date") }} as calendar
    inner join bounds
        on calendar.date_day < bounds.as_of_date
            and calendar.date_day >= {{ dbt.dateadd("day", -7, "bounds.as_of_date") }}
),

lookback as (
    select
        avg(coalesce(daily.row_count, 0)) as lookback_avg,
        count(*) as lookback_days
    from trailing_spine
    left join daily
        on trailing_spine.event_date = daily.event_date
)

select
    today_rows.today_count,
    lookback.lookback_avg,
    lookback.lookback_days,
    bounds.first_date,
    bounds.as_of_date
from today_rows
cross join lookback
cross join bounds
where bounds.as_of_date is not null
    and bounds.first_date <= {{ dbt.dateadd("day", -7, "bounds.as_of_date") }}
    and lookback.lookback_days = 7
    and (
        (
            lookback.lookback_avg = 0
            and today_rows.today_count > {{ var("row_count_anomaly_zero_floor", 0) }}
        )
        or (
            lookback.lookback_avg > 0
            and (
                today_rows.today_count < lookback.lookback_avg * {{ var("row_count_anomaly_low", 0.50) }}
                or today_rows.today_count > lookback.lookback_avg * {{ var("row_count_anomaly_high", 2.00) }}
            )
        )
    )

{% endtest %}
