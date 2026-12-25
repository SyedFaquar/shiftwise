"""Plant deterministic data-quality defects into extract copies."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from shiftwise_sim.writer import read_jsonl, write_jsonl


def plant_defects(extract_dir: Path, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed + 17)
    manifest: list[dict[str, Any]] = []

    shifts = read_jsonl(extract_dir / "shifts.jsonl")
    transfers = read_jsonl(extract_dir / "transfers.jsonl")
    payroll_lines = read_jsonl(extract_dir / "payroll_lines.jsonl")

    if shifts:
        duplicate = dict(shifts[0])
        shifts.append(duplicate)
        manifest.append(
            {
                "defect_id": "def_duplicate_shift",
                "table_name": "shifts",
                "record_key": duplicate["shift_id"],
                "defect_type": "duplicate_primary_key",
                "detail": "Extract contains a duplicated shift_id.",
            }
        )

        target = shifts[min(1, len(shifts) - 1)]
        target["hours_worked"] = -abs(float(target["hours_worked"]))
        manifest.append(
            {
                "defect_id": "def_negative_hours",
                "table_name": "shifts",
                "record_key": target["shift_id"],
                "defect_type": "negative_hours",
                "detail": "Shift hours_worked is negative.",
            }
        )

        if len(shifts) > 3:
            null_row = shifts[3]
            null_row["worker_id"] = None
            manifest.append(
                {
                    "defect_id": "def_null_worker",
                    "table_name": "shifts",
                    "record_key": null_row["shift_id"],
                    "defect_type": "null_worker_id",
                    "detail": "Shift worker_id is null.",
                }
            )

    if transfers:
        orphan = dict(transfers[0])
        orphan["transfer_id"] = f"{orphan['transfer_id']}_orphan"
        orphan["worker_id"] = "wrk_missing_orphan"
        transfers.append(orphan)
        manifest.append(
            {
                "defect_id": "def_orphan_transfer",
                "table_name": "transfers",
                "record_key": orphan["transfer_id"],
                "defect_type": "orphan_worker",
                "detail": "Transfer references a worker_id that is not on workers.",
            }
        )

    if payroll_lines:
        line = payroll_lines[rng.randrange(len(payroll_lines))]
        line["net_pay_usd"] = round(float(line["net_pay_usd"]) + 5.00, 2)
        manifest.append(
            {
                "defect_id": "def_payroll_net_mismatch",
                "table_name": "payroll_lines",
                "record_key": line["payroll_line_id"],
                "defect_type": "net_pay_mismatch",
                "detail": "net_pay_usd does not equal gross_pay_usd - transfer_deduction_usd.",
            }
        )

    write_jsonl(extract_dir / "shifts.jsonl", shifts)
    write_jsonl(extract_dir / "transfers.jsonl", transfers)
    write_jsonl(extract_dir / "payroll_lines.jsonl", payroll_lines)
    return manifest
