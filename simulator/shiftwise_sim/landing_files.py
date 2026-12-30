"""Write seeded settlement and payroll-deduction landing files."""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

SETTLEMENT_HEADER = [
    "transfer_id",
    "worker_id",
    "employer_id",
    "transfer_ts",
    "amount_usd",
    "fee_usd",
    "status",
]
PAYROLL_HEADER = [
    "payroll_line_id",
    "payroll_run_id",
    "worker_id",
    "employer_id",
    "gross_pay_usd",
    "transfer_deduction_usd",
    "net_pay_usd",
]
HR_HEADER = [
    "employer_id",
    "worker_id",
    "hired_date",
    "terminated_date",
    "hourly_wage_usd",
    "state",
    "role",
    "location",
    "employment_status",
    "extract_date",
    "enrolled_date",
]


def _write_csv(path: Path, header: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row[column] for column in header})


def _transfer_date(transfer: dict[str, Any]) -> date:
    return date.fromisoformat(str(transfer["transfer_ts"])[:10])


def _settlement_rows_for_run(
    transfers: list[dict[str, Any]],
    period_start: date,
    period_end: date,
) -> list[dict[str, Any]]:
    rows = []
    for transfer in transfers:
        transfer_day = _transfer_date(transfer)
        if period_start <= transfer_day <= period_end:
            rows.append(
                {
                    "transfer_id": transfer["transfer_id"],
                    "worker_id": transfer["worker_id"],
                    "employer_id": transfer["employer_id"],
                    "transfer_ts": transfer["transfer_ts"],
                    "amount_usd": transfer["amount_usd"],
                    "fee_usd": transfer["fee_usd"],
                    "status": "settled",
                }
            )
    rows.sort(key=lambda item: item["transfer_id"])
    return rows


def write_landing_files(
    output_dir: Path,
    tables: dict[str, list[dict[str, Any]]],
    hr_extracts: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Write clean settlement, payroll deduction, and weekly HR extract files."""
    relative_paths: list[str] = []
    runs_by_employer: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run in tables["payroll_runs"]:
        runs_by_employer[run["employer_id"]].append(run)

    transfers_by_employer: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for transfer in tables["transfers"]:
        transfers_by_employer[transfer["employer_id"]].append(transfer)

    for employer_id, runs in sorted(runs_by_employer.items()):
        for run in sorted(runs, key=lambda item: item["period_end"]):
            period_start = date.fromisoformat(run["period_start"])
            period_end = date.fromisoformat(run["period_end"])
            rows = _settlement_rows_for_run(
                transfers_by_employer.get(employer_id, []),
                period_start,
                period_end,
            )
            if not rows:
                continue
            relative = (
                f"landing_clean/settlement/{employer_id}/settlement_{period_end.isoformat()}.csv"
            )
            _write_csv(output_dir / relative, SETTLEMENT_HEADER, rows)
            relative_paths.append(relative)

    lines_by_run: dict[str, list[dict[str, Any]]] = defaultdict(list)
    runs_by_id = {run["payroll_run_id"]: run for run in tables["payroll_runs"]}
    for line in tables["payroll_lines"]:
        lines_by_run[line["payroll_run_id"]].append(line)

    for payroll_run_id, lines in sorted(lines_by_run.items()):
        run = runs_by_id[payroll_run_id]
        relative = (
            f"landing_clean/payroll_deductions/{run['employer_id']}/"
            f"payroll_deductions_{run['period_end']}.csv"
        )
        _write_csv(output_dir / relative, PAYROLL_HEADER, lines)
        relative_paths.append(relative)

    extracts_by_file: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in hr_extracts or []:
        extracts_by_file[(row["employer_id"], row["extract_date"])].append(row)
    for (employer_id, extract_date), rows in sorted(extracts_by_file.items()):
        rows = sorted(rows, key=lambda item: item["worker_id"])
        relative = (
            f"landing_clean/client_hr_extract/{employer_id}/client_hr_extract_{extract_date}.csv"
        )
        _write_csv(output_dir / relative, HR_HEADER, rows)
        relative_paths.append(relative)

    return relative_paths


def plant_settlement_defects(output_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Write defective v1 copies for a few settlement files. Clean files remain v2."""
    clean_root = output_dir / "landing_clean" / "settlement"
    manifest: list[dict[str, Any]] = []
    relative_paths: list[str] = []
    if not clean_root.exists():
        return manifest, relative_paths

    planted = 0
    for clean_path in sorted(clean_root.glob("*/*.csv")):
        employer_id = clean_path.parent.name
        with clean_path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        if len(rows) < 2 or planted >= 3:
            continue

        v1_rows = [dict(row) for row in rows]
        omitted = v1_rows.pop(0)
        short = v1_rows[0]
        original_amount = float(short["amount_usd"])
        short["amount_usd"] = (
            round(original_amount - 5.0, 2)
            if original_amount > 5
            else round(original_amount / 2.0, 2)
        )
        relative = f"landing_v1/settlement/{employer_id}/{clean_path.name}"
        _write_csv(output_dir / relative, SETTLEMENT_HEADER, v1_rows)
        relative_paths.append(relative)
        manifest.append(
            {
                "defect_id": f"def_missing_settlement_{omitted['transfer_id']}",
                "table_name": "settlement",
                "record_key": omitted["transfer_id"],
                "defect_type": "missing_settlement",
                "file_version": "v1",
                "file_name": clean_path.name,
                "detail": "Settlement v1 omitted a settled transfer.",
            }
        )
        manifest.append(
            {
                "defect_id": f"def_short_settlement_{short['transfer_id']}",
                "table_name": "settlement",
                "record_key": short["transfer_id"],
                "defect_type": "short_settlement",
                "file_version": "v1",
                "file_name": clean_path.name,
                "detail": "Settlement v1 recorded a short amount for a transfer.",
            }
        )
        planted += 1

    return manifest, relative_paths
