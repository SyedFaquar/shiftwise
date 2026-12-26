-- Event-based still-owed must equal transfers paid minus deductions.
-- A summed running-balance shortcut would break this identity.
select
    recon.pay_period_id,
    recon.employer_id,
    recon.logical_file,
    recon.file_version,
    recon.still_owed_usd,
    recon.transfers_paid_usd,
    recon.deducted_usd
from {{ ref("mart_reconciliation") }} as recon
where recon.still_owed_usd <> recon.transfers_paid_usd - recon.deducted_usd
