-- One row = one settled transfer in one settlement file version
with source as (
    select * from {{ source("raw", "settlement_files") }}
),

renamed as (
    select
        transfer_id,
        worker_id,
        employer_id,
        {{ to_utc("transfer_ts") }} as transfer_ts,
        {{ dbt.date_trunc("day", to_utc("transfer_ts")) }} as transfer_date,
        {{ as_number("amount_usd") }} as amount_usd,
        {{ as_number("fee_usd") }} as fee_usd,
        status,
        _file_name as file_name,
        _file_version as file_version,
        _file_checksum as file_checksum,
        {{ to_utc("_loaded_at") }} as loaded_at
    from source
),

versioned as (
    select *
    from renamed
    qualify row_number() over (
            partition by transfer_id, file_name, file_version
            order by loaded_at desc
        ) = 1
)

select * from versioned
