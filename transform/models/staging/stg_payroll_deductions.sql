-- One row = one worker payroll deduction in the latest payroll deduction file
with source as (
    select * from {{ source("raw", "payroll_deductions") }}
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
            partition by payroll_line_id
            order by file_period desc, file_version_num desc, loaded_at desc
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
