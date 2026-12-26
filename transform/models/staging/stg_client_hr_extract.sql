-- One row = one worker employment spell in the latest client HR extract
with source as (
    select * from {{ source("raw", "client_hr_extract") }}
),

loaded_files as (
    select * from {{ source("raw", "loaded_files") }}
    where table_name = 'client_hr_extract'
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
        {{ logical_file_path("_file_name") }} as logical_file,
        _file_checksum as file_checksum,
        {{ to_utc("_loaded_at") }} as loaded_at
    from source
),

file_versions as (
    select
        {{ logical_file_path("file_name") }} as logical_file,
        {{ file_version_number("file_version") }} as file_version_num
    from loaded_files
    union distinct
    select
        logical_file,
        file_version_num
    from renamed
),

latest_versions as (
    select
        logical_file,
        max(file_version_num) as latest_file_version_num
    from file_versions
    group by logical_file
),

current_files as (
    select renamed.*
    from renamed
    inner join latest_versions
        on renamed.logical_file = latest_versions.logical_file
            and renamed.file_version_num = latest_versions.latest_file_version_num
),

deduped as (
    select *
    from current_files
    qualify row_number() over (
            partition by worker_id
            order by file_period desc nulls last, file_version_num desc, loaded_at desc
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
