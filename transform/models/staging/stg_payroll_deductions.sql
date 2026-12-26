-- One row = one worker payroll deduction in the latest payroll deduction file
with source as (
    select * from {{ source("raw", "payroll_deductions") }}
),

loaded_files as (
    select * from {{ source("raw", "loaded_files") }}
    where table_name = 'payroll_deductions'
),

renamed as (
    select
        payroll_line_id,
        payroll_run_id,
        worker_id,
        employer_id,
        {{ as_number("gross_pay_usd") }} as gross_pay_usd,
        {{ as_number("transfer_deduction_usd") }} as transfer_deduction_usd,
        {{ as_number("net_pay_usd") }} as net_pay_usd,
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
            partition by payroll_line_id
            order by file_period desc nulls last, file_version_num desc, loaded_at desc
        ) = 1
)

select
    payroll_line_id,
    payroll_run_id,
    worker_id,
    employer_id,
    gross_pay_usd,
    transfer_deduction_usd,
    net_pay_usd,
    file_name,
    file_version,
    file_checksum,
    loaded_at
from deduped
