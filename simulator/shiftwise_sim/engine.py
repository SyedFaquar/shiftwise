"""Seeded generator for the Shiftwise operational source."""

from __future__ import annotations

import json
import random
import shutil
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from shiftwise_sim.config import Employer, SimulationConfig
from shiftwise_sim.constants import (
    INDUSTRY_MONTHLY_QUIT_RATE,
    INDUSTRY_WAGE_PREMIUM,
    INDUSTRY_WORK_PROBABILITY,
    state_minimum_wage,
)
from shiftwise_sim.defects import plant_defects
from shiftwise_sim.ids import hashed_id
from shiftwise_sim.landing_files import plant_settlement_defects, write_landing_files
from shiftwise_sim.writer import write_checksums, write_jsonl

OPERATIONAL_TABLES = (
    "employers",
    "workers",
    "shifts",
    "transfers",
    "payroll_runs",
    "payroll_lines",
)


HR_ROLES = ("associate", "lead", "supervisor")
HR_LOCATIONS = ("site_1", "site_2", "site_3")


@dataclass
class WorkerSpell:
    worker_id: str
    employer_id: str
    hired_date: date
    terminated_date: date | None
    hourly_wage_usd: float
    state: str
    engagement_score: float
    sequence: int
    role: str = "associate"
    location: str = "site_1"
    employment_status: str = "active"
    enrolled_date: date | None = None


@dataclass(frozen=True)
class SimulationResult:
    output_dir: Path
    seed: int
    row_counts: dict[str, int]
    checksums: dict[str, str]
    supabase_loaded: bool


def _daterange(start: date, end: date):
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def _month_end(day: date) -> bool:
    return (day + timedelta(days=1)).month != day.month


def _pay_period_days(pay_frequency: str) -> int:
    return 7 if pay_frequency == "weekly" else 14


def _round_money(value: float) -> float:
    return round(value, 2)


def _hire_wage(rng: random.Random, employer: Employer, hired_date: date) -> float:
    floor = state_minimum_wage(employer.state, hired_date)
    low, high = INDUSTRY_WAGE_PREMIUM[employer.industry]
    return _round_money(floor + rng.uniform(low, high))


def _new_worker(
    rng: random.Random,
    employer: Employer,
    seed: int,
    sequence: int,
    hired_date: date,
) -> WorkerSpell:
    worker_id = hashed_id("wrk", seed, employer.employer_id, sequence)
    return WorkerSpell(
        worker_id=worker_id,
        employer_id=employer.employer_id,
        hired_date=hired_date,
        terminated_date=None,
        hourly_wage_usd=_hire_wage(rng, employer, hired_date),
        state=employer.state,
        engagement_score=round(rng.random(), 4),
        sequence=sequence,
        role="associate",
        location=HR_LOCATIONS[(sequence - 1) % len(HR_LOCATIONS)],
        employment_status="active",
        enrolled_date=hired_date,
    )


class WriteClock:
    """Deterministic write-order timestamps, independent of business dates."""

    def __init__(self, seed: int) -> None:
        self._base = datetime(2026, 1, 1, tzinfo=UTC)
        self._tick = seed % 1000

    def stamp(self) -> str:
        self._tick += 1
        return (self._base + timedelta(seconds=self._tick)).isoformat()


def _employer_row(employer: Employer, updated_at: str) -> dict[str, Any]:
    return {
        "employer_id": employer.employer_id,
        "employer_name": employer.name,
        "industry": employer.industry,
        "state": employer.state,
        "headcount": employer.headcount,
        "pay_frequency": employer.pay_frequency,
        "go_live_date": employer.go_live_date.isoformat(),
        "is_largest_client": employer.is_largest_client,
        "updated_at": updated_at,
    }


def _worker_row(worker: WorkerSpell, updated_at: str) -> dict[str, Any]:
    return {
        "worker_id": worker.worker_id,
        "employer_id": worker.employer_id,
        "hired_date": worker.hired_date.isoformat(),
        "terminated_date": worker.terminated_date.isoformat() if worker.terminated_date else None,
        "hourly_wage_usd": worker.hourly_wage_usd,
        "state": worker.state,
        "updated_at": updated_at,
    }


def generate_operational_tables(
    config: SimulationConfig,
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    rng = random.Random(config.seed)
    clock = WriteClock(config.seed)
    tables: dict[str, list[dict[str, Any]]] = {name: [] for name in OPERATIONAL_TABLES}
    truth: list[dict[str, Any]] = []
    hr_extracts: list[dict[str, Any]] = []

    for employer in sorted(config.employers, key=lambda item: item.employer_id):
        tables["employers"].append(_employer_row(employer, clock.stamp()))
        _simulate_employer(rng, config, employer, tables, truth, clock, hr_extracts)

    return tables, truth, hr_extracts


def _simulate_employer(
    rng: random.Random,
    config: SimulationConfig,
    employer: Employer,
    tables: dict[str, list[dict[str, Any]]],
    truth: list[dict[str, Any]],
    clock: WriteClock,
    hr_extracts: list[dict[str, Any]],
) -> None:
    start = max(config.history_start, employer.go_live_date)
    if start > config.history_end:
        return

    next_sequence = 1
    workers: list[WorkerSpell] = []
    for _ in range(employer.headcount):
        worker = _new_worker(rng, employer, config.seed, next_sequence, start)
        next_sequence += 1
        workers.append(worker)
        tables["workers"].append(_worker_row(worker, clock.stamp()))
        truth.append(
            {
                "worker_id": worker.worker_id,
                "employer_id": employer.employer_id,
                "engagement_score": worker.engagement_score,
            }
        )

    period_days = _pay_period_days(employer.pay_frequency)
    period_start = start
    period_gross: dict[str, float] = defaultdict(float)
    period_transfers: dict[str, float] = defaultdict(float)
    work_probs = INDUSTRY_WORK_PROBABILITY[employer.industry]
    quit_rate = INDUSTRY_MONTHLY_QUIT_RATE[employer.industry]

    missing_worker_id: str | None = None
    missing_extract_date: date | None = None
    planted = False

    for day in _daterange(start, config.history_end):
        if not planted and day >= start + timedelta(days=21):
            missing_worker_id, missing_extract_date = _plant_hr_changes(
                employer, workers, tables, day, clock
            )
            planted = True
        active = [worker for worker in workers if worker.terminated_date is None]
        for worker in active:
            if rng.random() > work_probs[day.weekday()]:
                continue
            hours = round(rng.uniform(4.0, 8.0), 2)
            wage = worker.hourly_wage_usd
            # Refresh wage floor if the state minimum rose after hire.
            wage = max(wage, state_minimum_wage(employer.state, day))
            gross = _round_money(hours * wage)
            shift_id = hashed_id("sft", config.seed, worker.worker_id, day.isoformat())
            tables["shifts"].append(
                {
                    "shift_id": shift_id,
                    "worker_id": worker.worker_id,
                    "employer_id": employer.employer_id,
                    "shift_date": day.isoformat(),
                    "hours_worked": hours,
                    "hourly_wage_usd": wage,
                    "gross_pay_usd": gross,
                    "updated_at": clock.stamp(),
                }
            )
            period_gross[worker.worker_id] += gross

            available = (
                period_gross[worker.worker_id] * config.max_advance_ratio
                - period_transfers[worker.worker_id]
            )
            if (
                available >= 20
                and worker.engagement_score >= 0.45
                and rng.random() < worker.engagement_score * 0.12
            ):
                amount = _round_money(min(available, rng.uniform(20, available)))
                if amount >= 20:
                    transfer_id = hashed_id(
                        "xfr", config.seed, worker.worker_id, day.isoformat(), amount
                    )
                    transfer_ts = datetime(day.year, day.month, day.day, 18, 0, tzinfo=UTC)
                    tables["transfers"].append(
                        {
                            "transfer_id": transfer_id,
                            "worker_id": worker.worker_id,
                            "employer_id": employer.employer_id,
                            "transfer_ts": transfer_ts.isoformat(),
                            "amount_usd": amount,
                            "fee_usd": config.transfer_fee_usd,
                            "status": "settled",
                            "updated_at": clock.stamp(),
                        }
                    )
                    period_transfers[worker.worker_id] += amount

        period_end = period_start + timedelta(days=period_days - 1)
        if day == period_end or day == config.history_end:
            _close_pay_period(
                config,
                employer,
                workers,
                period_start,
                day,
                period_gross,
                period_transfers,
                tables,
                clock,
            )
            period_start = day + timedelta(days=1)
            period_gross = defaultdict(float)
            period_transfers = defaultdict(float)

        if day.weekday() == 0 or day == config.history_end:
            _append_weekly_hr_extract(
                employer,
                workers,
                day,
                hr_extracts,
                missing_worker_id=missing_worker_id,
                missing_extract_date=missing_extract_date,
            )

        if _month_end(day) and day < config.history_end:
            next_sequence = _apply_monthly_quits(
                rng,
                config,
                employer,
                workers,
                tables,
                truth,
                day,
                next_sequence,
                quit_rate,
                clock,
            )


def _close_pay_period(
    config: SimulationConfig,
    employer: Employer,
    workers: list[WorkerSpell],
    period_start: date,
    period_end: date,
    period_gross: dict[str, float],
    period_transfers: dict[str, float],
    tables: dict[str, list[dict[str, Any]]],
    clock: WriteClock,
) -> None:
    payroll_run_id = hashed_id(
        "pay", config.seed, employer.employer_id, period_start.isoformat(), period_end.isoformat()
    )
    tables["payroll_runs"].append(
        {
            "payroll_run_id": payroll_run_id,
            "employer_id": employer.employer_id,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "pay_date": (period_end + timedelta(days=2)).isoformat(),
            "updated_at": clock.stamp(),
        }
    )
    worker_ids = sorted(set(period_gross) | set(period_transfers))
    workers_by_id = {worker.worker_id: worker for worker in workers}
    for worker_id in worker_ids:
        if worker_id not in workers_by_id:
            continue
        gross = _round_money(period_gross.get(worker_id, 0.0))
        deduction = _round_money(period_transfers.get(worker_id, 0.0))
        if deduction > gross:
            deduction = gross
        tables["payroll_lines"].append(
            {
                "payroll_line_id": hashed_id("pln", config.seed, payroll_run_id, worker_id),
                "payroll_run_id": payroll_run_id,
                "worker_id": worker_id,
                "employer_id": employer.employer_id,
                "gross_pay_usd": gross,
                "transfer_deduction_usd": deduction,
                "net_pay_usd": _round_money(gross - deduction),
                "updated_at": clock.stamp(),
            }
        )


def _apply_monthly_quits(
    rng: random.Random,
    config: SimulationConfig,
    employer: Employer,
    workers: list[WorkerSpell],
    tables: dict[str, list[dict[str, Any]]],
    truth: list[dict[str, Any]],
    day: date,
    next_sequence: int,
    quit_rate: float,
    clock: WriteClock,
) -> int:
    active = [worker for worker in workers if worker.terminated_date is None]
    quit_count = int(round(len(active) * quit_rate))
    if quit_count <= 0 or not active:
        return next_sequence

    leavers = rng.sample(active, k=min(quit_count, len(active)))
    termination_date = day
    leaver_ids = {worker.worker_id for worker in leavers}
    for worker in leavers:
        worker.terminated_date = termination_date
        worker.employment_status = "terminated"

    for row in tables["workers"]:
        if row["worker_id"] in leaver_ids:
            row["terminated_date"] = termination_date.isoformat()
            row["updated_at"] = clock.stamp()

    hire_date = day + timedelta(days=1)
    if hire_date > config.history_end:
        return next_sequence

    for _ in leavers:
        worker = _new_worker(rng, employer, config.seed, next_sequence, hire_date)
        next_sequence += 1
        workers.append(worker)
        tables["workers"].append(_worker_row(worker, clock.stamp()))
        truth.append(
            {
                "worker_id": worker.worker_id,
                "employer_id": employer.employer_id,
                "engagement_score": worker.engagement_score,
            }
        )
    return next_sequence


def _plant_hr_changes(
    employer: Employer,
    workers: list[WorkerSpell],
    tables: dict[str, list[dict[str, Any]]],
    day: date,
    clock: WriteClock,
) -> tuple[str | None, date | None]:
    """Plant deterministic role, location, pay, missing, and termination events."""
    _ = employer
    active = [worker for worker in workers if worker.terminated_date is None]
    active.sort(key=lambda item: item.sequence)
    if len(active) < 6:
        return None, None

    role_worker = active[0]
    location_worker = active[1]
    pay_worker = active[2]
    missing_worker = active[3]
    terminate_worker = active[4]
    dual_worker = active[5]

    role_worker.role = "lead"
    location_worker.location = "site_2" if location_worker.location != "site_2" else "site_3"
    pay_worker.hourly_wage_usd = _round_money(pay_worker.hourly_wage_usd + 1.25)
    dual_worker.role = "supervisor"
    dual_worker.location = "site_3" if dual_worker.location != "site_3" else "site_2"
    terminate_worker.terminated_date = day
    terminate_worker.employment_status = "terminated"

    changed_ids = {
        role_worker.worker_id,
        pay_worker.worker_id,
        terminate_worker.worker_id,
    }
    for row in tables["workers"]:
        if row["worker_id"] == pay_worker.worker_id:
            row["hourly_wage_usd"] = pay_worker.hourly_wage_usd
            row["updated_at"] = clock.stamp()
        if row["worker_id"] == terminate_worker.worker_id:
            row["terminated_date"] = day.isoformat()
            row["updated_at"] = clock.stamp()
        elif row["worker_id"] in changed_ids:
            row["updated_at"] = clock.stamp()

    missing_extract = day + timedelta(days=(7 - day.weekday()) % 7 or 7)
    return missing_worker.worker_id, missing_extract


def _append_weekly_hr_extract(
    employer: Employer,
    workers: list[WorkerSpell],
    extract_date: date,
    hr_extracts: list[dict[str, Any]],
    *,
    missing_worker_id: str | None,
    missing_extract_date: date | None,
) -> None:
    for worker in sorted(workers, key=lambda item: item.worker_id):
        if worker.hired_date > extract_date:
            continue
        if (
            missing_worker_id
            and missing_extract_date
            and worker.worker_id == missing_worker_id
            and extract_date == missing_extract_date
        ):
            continue
        status = worker.employment_status
        if worker.terminated_date is not None and worker.terminated_date <= extract_date:
            status = "terminated"
        hr_extracts.append(
            {
                "employer_id": employer.employer_id,
                "worker_id": worker.worker_id,
                "hired_date": worker.hired_date.isoformat(),
                "terminated_date": (
                    worker.terminated_date.isoformat() if worker.terminated_date else ""
                ),
                "hourly_wage_usd": worker.hourly_wage_usd,
                "state": worker.state,
                "role": worker.role,
                "location": worker.location,
                "employment_status": status,
                "extract_date": extract_date.isoformat(),
                "enrolled_date": (worker.enrolled_date or worker.hired_date).isoformat(),
            }
        )


def _row_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key != "updated_at"}


def reconcile_updated_at(
    tables: dict[str, list[dict[str, Any]]],
    previous_dir: Path,
) -> None:
    """Keep updated_at stable for unchanged rows and advance it when values change."""
    if not previous_dir.exists():
        return
    stamp = datetime.now(UTC).isoformat()
    primary_keys = {
        "employers": "employer_id",
        "workers": "worker_id",
        "shifts": "shift_id",
        "transfers": "transfer_id",
        "payroll_runs": "payroll_run_id",
        "payroll_lines": "payroll_line_id",
    }
    for table_name, rows in tables.items():
        previous_path = previous_dir / f"{table_name}.jsonl"
        if not previous_path.exists():
            continue
        previous_rows = {}
        with previous_path.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    previous = json.loads(line)
                    previous_rows[previous[primary_keys[table_name]]] = previous
        for row in rows:
            previous = previous_rows.get(row[primary_keys[table_name]])
            if previous is None:
                row["updated_at"] = stamp
                continue
            if _row_payload(previous) == _row_payload(row):
                row["updated_at"] = previous.get("updated_at", row["updated_at"])
            else:
                row["updated_at"] = stamp


def _reset_output_dir(output_dir: Path) -> None:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)


def run_simulation(
    config: SimulationConfig,
    load_supabase: bool = True,
) -> SimulationResult:
    tables, truth, hr_extracts = generate_operational_tables(config)
    reconcile_updated_at(tables, config.output_dir / "operational")
    _reset_output_dir(config.output_dir)

    row_counts: dict[str, int] = {}
    relative_paths: list[str] = []
    for table_name, rows in tables.items():
        relative = f"operational/{table_name}.jsonl"
        row_counts[table_name] = write_jsonl(config.output_dir / relative, rows)
        relative_paths.append(relative)

    truth_relative = "simulator_truth/hidden_engagement.jsonl"
    row_counts["hidden_engagement"] = write_jsonl(config.output_dir / truth_relative, truth)
    relative_paths.append(truth_relative)

    extract_dir = config.output_dir / "extract"
    extract_dir.mkdir(parents=True, exist_ok=True)
    for table_name in OPERATIONAL_TABLES:
        shutil.copyfile(
            config.output_dir / "operational" / f"{table_name}.jsonl",
            extract_dir / f"{table_name}.jsonl",
        )

    defects = plant_defects(extract_dir, seed=config.seed)
    landing_paths = write_landing_files(config.output_dir, tables, hr_extracts)
    settlement_defects, defect_paths = plant_settlement_defects(config.output_dir)
    defects.extend(settlement_defects)
    relative_paths.extend(landing_paths)
    relative_paths.extend(defect_paths)
    defect_relative = "extract/defects_manifest.jsonl"
    row_counts["defects_manifest"] = write_jsonl(config.output_dir / defect_relative, defects)
    row_counts["settlement_defects"] = len(settlement_defects)
    relative_paths.append(defect_relative)
    for table_name in OPERATIONAL_TABLES:
        relative_paths.append(f"extract/{table_name}.jsonl")

    checksums = write_checksums(config.output_dir, relative_paths)

    supabase_loaded = False
    if load_supabase:
        from shiftwise_sim.supabase_loader import load_operational_tables

        supabase_loaded = load_operational_tables(config.output_dir / "operational")

    return SimulationResult(
        output_dir=config.output_dir,
        seed=config.seed,
        row_counts=row_counts,
        checksums=checksums,
        supabase_loaded=supabase_loaded,
    )
