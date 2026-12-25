-- Phase 2 incremental extract needs a watermark column on every operational table.
-- Grain is unchanged. Existing rows receive the migration timestamp.

alter table employers
add column if not exists updated_at timestamptz not null default now();

alter table workers
add column if not exists updated_at timestamptz not null default now();

alter table shifts
add column if not exists updated_at timestamptz not null default now();

alter table transfers
add column if not exists updated_at timestamptz not null default now();

alter table payroll_runs
add column if not exists updated_at timestamptz not null default now();

alter table payroll_lines
add column if not exists updated_at timestamptz not null default now();

create index if not exists employers_updated_at_idx on employers (updated_at);
create index if not exists workers_updated_at_idx on workers (updated_at);
create index if not exists shifts_updated_at_idx on shifts (updated_at);
create index if not exists transfers_updated_at_idx on transfers (updated_at);
create index if not exists payroll_runs_updated_at_idx on payroll_runs (updated_at);
create index if not exists payroll_lines_updated_at_idx on payroll_lines (updated_at);
