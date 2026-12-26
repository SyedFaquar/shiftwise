-- One row = one earned-wage transfer
with source as (
    select * from {{ source("raw", "transfers") }}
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
            partition by transfer_id
            order by updated_at desc, loaded_at desc
        ) = 1
)

select * from deduped
