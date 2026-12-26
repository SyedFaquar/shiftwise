-- One row = one worker in one payroll run
with source as (
    select * from {{ source("raw", "payroll_lines") }}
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
            partition by payroll_line_id
            order by updated_at desc, loaded_at desc
        ) = 1
)

select * from deduped
