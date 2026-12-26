-- One row = one industry JOLTS quits rate for one month
with source as (
    select * from {{ source("raw", "bls_jolts") }}
),

renamed as (
    select
        series_id,
        industry,
        try_cast(year as integer) as year,
        period,
        try_cast(month as integer) as month,
        {{ as_number("quits_rate") }} as quits_rate,
        {{ to_utc("extracted_at") }} as extracted_at,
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
            partition by series_id, year, month
            order by extracted_at desc, loaded_at desc
        ) = 1
)

select * from deduped
