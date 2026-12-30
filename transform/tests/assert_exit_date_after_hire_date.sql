-- Every termination date must fall after the hire date.
select
    workers.worker_id,
    workers.hired_date,
    workers.terminated_date
from {{ ref("stg_workers") }} as workers
where workers.terminated_date is not null
    and workers.terminated_date <= workers.hired_date
