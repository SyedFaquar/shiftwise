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
        {{ file_version_number("_file_version") }} as file_version_num,
        {{ file_period("_file_name") }} as file_period,
        _file_checksum as file_checksum,
        {{ to_utc("_loaded_at") }} as loaded_at
    from source
),

latest_versions as (
    select
        *,
        max(file_version_num) over (
            partition by employer_id, file_period
        ) as latest_file_version_num
    from renamed
),

current_files as (
    select *
    from latest_versions
    where file_version_num = latest_file_version_num
),

deduped as (
    select *
    from current_files
    qualify row_number() over (
            partition by worker_id
            order by file_period desc, file_version_num desc, loaded_at desc
        ) = 1
)

select
    employer_id,
    worker_id,
    hired_date,
    terminated_date,
    hourly_wage_usd,
    state,
    file_name,
    file_version,
    file_checksum,
    loaded_at
from deduped
