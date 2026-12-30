-- dim_worker exit dates must fall after hire dates.
select
    dim_worker.worker_id,
    dim_worker.hired_date,
    dim_worker.terminated_date
from {{ ref("dim_worker") }} as dim_worker
where dim_worker.terminated_date is not null
    and dim_worker.terminated_date <= dim_worker.hired_date
