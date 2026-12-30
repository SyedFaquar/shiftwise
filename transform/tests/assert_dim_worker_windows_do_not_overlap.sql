-- Validity windows for the same worker must not overlap.
select
    left_window.worker_id,
    left_window.valid_from as left_valid_from,
    right_window.valid_from as right_valid_from
from {{ ref("dim_worker") }} as left_window
inner join {{ ref("dim_worker") }} as right_window
    on left_window.worker_id = right_window.worker_id
        and left_window.worker_sk <> right_window.worker_sk
        and left_window.valid_from < coalesce(right_window.valid_to, cast('9999-12-31' as date))
        and right_window.valid_from < coalesce(left_window.valid_to, cast('9999-12-31' as date))
