{% test row_count_anomaly(model, date_column) %}

with daily as (
    select
        cast({{ date_column }} as date) as event_date,
        count(*) as row_count
    from {{ model }}
    group by cast({{ date_column }} as date)
),

bounds as (
    select max(daily.event_date) as as_of_date
    from daily
),

today_rows as (
    select daily.row_count as today_count
    from daily
    inner join bounds
        on daily.event_date = bounds.as_of_date
),

lookback as (
    select
        avg(daily.row_count) as lookback_avg,
        count(*) as lookback_days
    from daily
    inner join bounds
        on daily.event_date < bounds.as_of_date
            and daily.event_date >= {{ dbt.dateadd("day", -7, "bounds.as_of_date") }}
)

select
    today_rows.today_count,
    lookback.lookback_avg,
    lookback.lookback_days
from today_rows
cross join lookback
where lookback.lookback_days >= 7
    and (
        today_rows.today_count < lookback.lookback_avg * {{ var("row_count_anomaly_low", 0.50) }}
        or today_rows.today_count > lookback.lookback_avg * {{ var("row_count_anomaly_high", 2.00) }}
    )

{% endtest %}
