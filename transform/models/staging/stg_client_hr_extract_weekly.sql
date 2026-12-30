-- One row = one worker in one weekly client HR extract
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
        coalesce(nullif(trim(cast("role" as {{ dbt.type_string() }})), ''), 'associate') as "role",
        coalesce(nullif(trim(cast("location" as {{ dbt.type_string() }})), ''), 'site_1') as "location",
        coalesce(
            nullif(trim(cast(employment_status as {{ dbt.type_string() }})), ''),
            case
                when terminated_date is null
                    or trim(cast(terminated_date as {{ dbt.type_string() }})) = ''
                    then 'active'
                else 'terminated'
            end
        ) as employment_status,
        {{ as_date("enrolled_date") }} as enrolled_date,
        _file_name as file_name,
        _file_version as file_version,
        {{ file_version_number("_file_version") }} as file_version_num,
        {{ file_period("_file_name") }} as file_period,
        {{ logical_file_path("_file_name") }} as logical_file,
        _file_checksum as file_checksum,
        {{ to_utc("_loaded_at") }} as loaded_at,
        coalesce(
            {{ as_date("extract_date") }},
            case
                when length({{ file_period("_file_name") }}) = 10
                    then cast({{ file_period("_file_name") }} as date)
                when length({{ file_period("_file_name") }}) = 7
                    then cast({{ file_period("_file_name") }} || '-01' as date)
            end
        ) as extract_date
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
            partition by worker_id, extract_date
            order by file_version_num desc, loaded_at desc
        ) = 1
)

select
    employer_id,
    worker_id,
    hired_date,
    terminated_date,
    hourly_wage_usd,
    state,
    "role",
    "location",
    employment_status,
    enrolled_date,
    extract_date,
    file_name,
    file_version,
    file_checksum,
    loaded_at
from deduped
where extract_date is not null
