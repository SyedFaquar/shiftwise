-- A worker missing from a weekly extract is flagged for review and is not
-- treated as an exit unless a termination date is present.
select
    changes.worker_id,
    changes.extract_date,
    changes.change_type,
    changes.needs_review,
    changes.is_terminated_exit
from {{ ref("int_workers__extract_changes") }} as changes
where changes.change_type = 'missing'
    and (
        changes.needs_review = false
        or (
            changes.is_terminated_exit = true
            and changes.terminated_date is null
        )
    )
