-- One row = one shift
{{
    config(
        materialized="incremental",
        incremental_strategy="merge",
        unique_key="shift_id",
        on_schema_change="append_new_columns",
    )
}}

with staged as (
    select
        shifts.shift_id,
        shifts.worker_id,
        shifts.employer_id,
        shifts.shift_date,
        shifts.hours_worked,
        shifts.hourly_wage_usd,
        shifts.gross_pay_usd,
        shifts.updated_at,
        shifts.loaded_at
    from {{ ref("stg_shifts") }} as shifts
),

with_worker as (
    select
        staged.shift_id,
        staged.worker_id,
        staged.employer_id,
        workers.worker_sk,
        staged.shift_date,
        staged.hours_worked,
        staged.hourly_wage_usd,
        staged.gross_pay_usd,
        workers."role",
        workers."location",
        workers.employment_status,
        staged.updated_at,
        staged.loaded_at
    from staged
    left join {{ ref("dim_worker") }} as workers
        on staged.worker_id = workers.worker_id
            and staged.shift_date >= workers.valid_from
            and (workers.valid_to is null or staged.shift_date < workers.valid_to)
)

select
    with_worker.shift_id,
    with_worker.worker_id,
    with_worker.employer_id,
    with_worker.worker_sk,
    with_worker.shift_date,
    cast(with_worker.hours_worked as decimal(38, 6)) as hours_worked,
    cast(with_worker.hourly_wage_usd as decimal(38, 6)) as hourly_wage_usd,
    cast(with_worker.gross_pay_usd as decimal(38, 6)) as gross_pay_usd,
    with_worker."role",
    with_worker."location",
    with_worker.employment_status,
    with_worker.updated_at,
    with_worker.loaded_at
from with_worker
{% if is_incremental() %}
    where with_worker.shift_date >= (
            select {{ dbt.dateadd("day", -1 * var("usage_lookback_days", 3), "max(existing.shift_date)") }}
            from {{ this }} as existing
        )
        or with_worker.shift_id not in (
            select existing.shift_id
            from {{ this }} as existing
        )
{% endif %}
