{{ config(severity="warn") }}

-- Earlier settlement file versions may still show a difference that a later
-- corrected file resolved. Warn instead of failing the build.
select
    recon.pay_period_id,
    recon.employer_id,
    recon.logical_file,
    recon.file_version,
    recon.difference_usd
from {{ ref("mart_reconciliation") }} as recon
where not recon.is_latest_file_version
    and recon.difference_usd <> 0
