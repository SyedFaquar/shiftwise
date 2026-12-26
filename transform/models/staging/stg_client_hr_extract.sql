-- One row = one worker employment spell in the latest client HR extract
with source as (
    select * from {{ source("raw", "client_hr_extract") }}
),

renamed as (
    select
        employer_id,
        worker_id,
        {{ as_date("hired_date") }} as hired_date,
        {{ as_date("terminated_date") }} as terminated_date,
        {{ as_number("hourly_wage_usd") }} as hourly_wage_usd,
        state,
        _file_name as file_name,
        _file_version as file_version,
        _file_checksum as file_checksum,
        {{ to_utc("_loaded_at") }} as loaded_at
    from source
),

deduped as (
    select *
    from renamed
    qualify row_number() over (
            partition by worker_id
            order by loaded_at desc, file_version desc
        ) = 1
)

select * from deduped
