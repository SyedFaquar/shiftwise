-- Latest settlement file versions must reconcile exactly.
select
    recon.pay_period_id,
    recon.employer_id,
    recon.logical_file,
    recon.file_version,
    recon.difference_usd,
    recon.reconciliation_status
from {{ ref("mart_reconciliation") }} as recon
where recon.is_latest_file_version
    and recon.reconciliation_status <> 'pending'
    and (
        recon.difference_usd <> 0
        or recon.reconciliation_status <> 'balanced'
    )
