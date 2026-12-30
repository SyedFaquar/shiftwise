{% snapshot workers_snapshot %}
    {{
        config(
            unique_key="worker_id",
            strategy="check",
            check_cols=["role", "location", "hourly_wage_usd", "employment_status"],
            invalidate_hard_deletes=false,
        )
    }}

    select
        current_workers.worker_id,
        current_workers.employer_id,
        current_workers.hired_date,
        current_workers.terminated_date,
        current_workers.hourly_wage_usd,
        current_workers.state,
        current_workers."role",
        current_workers."location",
        current_workers.employment_status,
        current_workers.enrolled_date,
        current_workers.as_of_date
    from {{ ref("int_workers__current") }} as current_workers
{% endsnapshot %}
