"""Phase 1 simulator invariants."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from shiftwise_sim.config import load_simulation_config
from shiftwise_sim.constants import PII_FIELD_NAMES
from shiftwise_sim.engine import OPERATIONAL_TABLES, run_simulation
from shiftwise_sim.writer import read_jsonl

REPO_ROOT = Path(__file__).resolve().parents[1]
SMALL_CONFIG = REPO_ROOT / "tests" / "fixtures" / "employers_small.yaml"
SIMULATION_CONFIG = REPO_ROOT / "simulator" / "config" / "simulation.yaml"
MIGRATION_PATH = REPO_ROOT / "supabase" / "migrations" / "202612250001_operational_source.sql"
PRIMARY_KEYS = {
    "employers": "employer_id",
    "workers": "worker_id",
    "shifts": "shift_id",
    "transfers": "transfer_id",
    "payroll_runs": "payroll_run_id",
    "payroll_lines": "payroll_line_id",
}


def _run(tmp_path: Path, seed: int = 20240101):
    config = load_simulation_config(
        employers_path=SMALL_CONFIG,
        simulation_path=SIMULATION_CONFIG,
        output_dir=tmp_path / "output",
        seed=seed,
    )
    return run_simulation(config, load_supabase=False)


def test_operational_schema_declares_grain() -> None:
    sql = MIGRATION_PATH.read_text(encoding="utf-8")
    expected = {
        "employers": "one row = one employer",
        "workers": "one row = one worker employment spell",
        "shifts": "one row = one shift",
        "transfers": "one row = one earned-wage transfer",
        "payroll_runs": "one row = one employer pay period",
        "payroll_lines": "one row = one worker in one payroll run",
    }
    for table_name, grain in expected.items():
        assert f"create table if not exists {table_name}" in sql
        assert grain in sql


def test_simulator_is_deterministic(tmp_path: Path) -> None:
    first = _run(tmp_path / "a")
    second = _run(tmp_path / "b")
    assert first.checksums == second.checksums
    assert first.row_counts == second.row_counts


def test_clean_operational_grain_and_privacy(tmp_path: Path) -> None:
    result = _run(tmp_path)
    operational = result.output_dir / "operational"

    for table_name in OPERATIONAL_TABLES:
        rows = read_jsonl(operational / f"{table_name}.jsonl")
        assert rows, table_name
        key = PRIMARY_KEYS[table_name]
        values = [row[key] for row in rows]
        assert len(values) == len(set(values))
        for row in rows:
            pii_hits = PII_FIELD_NAMES.intersection(row)
            if table_name == "employers":
                pii_hits -= {"name"}
            assert not pii_hits
            if "worker_id" in row:
                assert str(row["worker_id"]).startswith("wrk_")

    workers = read_jsonl(operational / "workers.jsonl")
    assert all("engagement_score" not in row for row in workers)

    truth = read_jsonl(result.output_dir / "simulator_truth" / "hidden_engagement.jsonl")
    assert {row["worker_id"] for row in truth} == {row["worker_id"] for row in workers}


def test_go_live_and_payroll_math(tmp_path: Path) -> None:
    result = _run(tmp_path)
    operational = result.output_dir / "operational"
    employers = {row["employer_id"]: row for row in read_jsonl(operational / "employers.jsonl")}
    shifts = read_jsonl(operational / "shifts.jsonl")
    payroll_lines = read_jsonl(operational / "payroll_lines.jsonl")

    for shift in shifts:
        go_live = date.fromisoformat(employers[shift["employer_id"]]["go_live_date"])
        assert date.fromisoformat(shift["shift_date"]) >= go_live
        expected_gross = round(float(shift["hours_worked"]) * float(shift["hourly_wage_usd"]), 2)
        assert shift["gross_pay_usd"] == expected_gross
        floor_ok = float(shift["hourly_wage_usd"]) > 0
        assert floor_ok

    for line in payroll_lines:
        expected_net = round(
            float(line["gross_pay_usd"]) - float(line["transfer_deduction_usd"]), 2
        )
        assert line["net_pay_usd"] == expected_net

    largest = next(row for row in employers.values() if row["is_largest_client"])
    largest_shifts = [row for row in shifts if row["employer_id"] == largest["employer_id"]]
    assert largest_shifts
    assert min(row["shift_date"] for row in largest_shifts) >= largest["go_live_date"]


def test_planted_defects_are_manifested(tmp_path: Path) -> None:
    result = _run(tmp_path)
    manifest = read_jsonl(result.output_dir / "extract" / "defects_manifest.jsonl")
    defect_types = {row["defect_type"] for row in manifest}
    assert defect_types >= {
        "duplicate_primary_key",
        "negative_hours",
        "null_worker_id",
        "orphan_worker",
        "net_pay_mismatch",
        "missing_settlement",
        "short_settlement",
    }

    extract_shifts = read_jsonl(result.output_dir / "extract" / "shifts.jsonl")
    shift_ids = [row["shift_id"] for row in extract_shifts]
    assert len(shift_ids) != len(set(shift_ids))
    assert any(row["hours_worked"] < 0 for row in extract_shifts)
    assert any(row["worker_id"] is None for row in extract_shifts)

    clean_shifts = read_jsonl(result.output_dir / "operational" / "shifts.jsonl")
    clean_ids = [row["shift_id"] for row in clean_shifts]
    assert len(clean_ids) == len(set(clean_ids))
    assert all(row["hours_worked"] > 0 for row in clean_shifts)
