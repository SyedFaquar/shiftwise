-- Phase 1 operational source schema for Supabase / Postgres.
-- Grain is declared above each table. Re-runs upsert on the primary key.

create table if not exists employers (
    -- one row = one employer
    employer_id text primary key,
    employer_name text not null,
    industry text not null,
    state char(2) not null,
    headcount integer not null,
    pay_frequency text not null,
    go_live_date date not null,
    is_largest_client boolean not null,
    constraint employers_industry_check
    check (industry in ('retail', 'restaurants', 'auto_services')),
    constraint employers_pay_frequency_check
    check (pay_frequency in ('weekly', 'biweekly')),
    constraint employers_headcount_check
    check (headcount > 0)
);

create table if not exists workers (
    -- one row = one worker employment spell
    worker_id text primary key,
    employer_id text not null references employers (employer_id),
    hired_date date not null,
    terminated_date date,
    hourly_wage_usd numeric(8, 2) not null,
    state char(2) not null,
    constraint workers_wage_check
    check (hourly_wage_usd > 0),
    constraint workers_dates_check
    check (terminated_date is null or terminated_date >= hired_date)
);

create table if not exists shifts (
    -- one row = one shift
    shift_id text primary key,
    worker_id text not null references workers (worker_id),
    employer_id text not null references employers (employer_id),
    shift_date date not null,
    hours_worked numeric(5, 2) not null,
    hourly_wage_usd numeric(8, 2) not null,
    gross_pay_usd numeric(10, 2) not null,
    constraint shifts_hours_check
    check (hours_worked > 0),
    constraint shifts_gross_check
    check (gross_pay_usd > 0)
);

create table if not exists transfers (
    -- one row = one earned-wage transfer
    transfer_id text primary key,
    worker_id text not null references workers (worker_id),
    employer_id text not null references employers (employer_id),
    transfer_ts timestamptz not null,
    amount_usd numeric(10, 2) not null,
    fee_usd numeric(6, 2) not null,
    status text not null,
    constraint transfers_amount_check
    check (amount_usd > 0),
    constraint transfers_fee_check
    check (fee_usd >= 0),
    constraint transfers_status_check
    check (status in ('settled'))
);

create table if not exists payroll_runs (
    -- one row = one employer pay period
    payroll_run_id text primary key,
    employer_id text not null references employers (employer_id),
    period_start date not null,
    period_end date not null,
    pay_date date not null,
    constraint payroll_runs_period_check
    check (period_end >= period_start),
    constraint payroll_runs_pay_date_check
    check (pay_date >= period_end)
);

create table if not exists payroll_lines (
    -- one row = one worker in one payroll run
    payroll_line_id text primary key,
    payroll_run_id text not null references payroll_runs (payroll_run_id),
    worker_id text not null references workers (worker_id),
    employer_id text not null references employers (employer_id),
    gross_pay_usd numeric(10, 2) not null,
    transfer_deduction_usd numeric(10, 2) not null,
    net_pay_usd numeric(10, 2) not null,
    constraint payroll_lines_gross_check
    check (gross_pay_usd >= 0),
    constraint payroll_lines_deduction_check
    check (transfer_deduction_usd >= 0),
    constraint payroll_lines_net_check
    check (net_pay_usd = gross_pay_usd - transfer_deduction_usd)
);

create index if not exists workers_employer_id_idx on workers (employer_id);
create index if not exists shifts_employer_date_idx on shifts (employer_id, shift_date);
create index if not exists shifts_worker_id_idx on shifts (worker_id);
create index if not exists transfers_worker_id_idx on transfers (worker_id);
create index if not exists payroll_runs_employer_id_idx on payroll_runs (employer_id);
create index if not exists payroll_lines_run_id_idx on payroll_lines (payroll_run_id);
