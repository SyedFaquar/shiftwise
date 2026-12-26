-- One row = one worker employment spell
with source as (
    select * from {{ source("raw", "workers") }}
),

renamed as (
    select
        worker_id,
        employer_id,
        {{ as_date("hired_date") }} as hired_date,
        {{ as_date("terminated_date") }} as terminated_date,
        {{ as_number("hourly_wage_usd") }} as hourly_wage_usd,
        state,
        {{ to_utc("updated_at") }} as updated_at,
        _batch_id as batch_id,
        {{ to_utc("_extracted_at") }} as extracted_at,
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
            order by updated_at desc, loaded_at desc
        ) = 1
)

select * from deduped
