-- One row = one employer
with source as (
    select * from {{ source("raw", "employers") }}
),

renamed as (
    select
        employer_id,
        employer_name,
        industry,
        state,
        {{ as_number("headcount") }} as headcount,
        pay_frequency,
        {{ as_date("go_live_date") }} as go_live_date,
        try_cast(is_largest_client as boolean) as is_largest_client,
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
            partition by employer_id
            order by updated_at desc, loaded_at desc
        ) = 1
)

select * from deduped
