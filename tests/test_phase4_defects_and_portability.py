"""Settlement defect detection rate, grain-trap scan, and SQL portability."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import TRANSFORM, _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import _build, _ensure_path, _load_fixture

from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.storage import LocalStorage
from shiftwise_sim.config import load_simulation_config
from shiftwise_sim.engine import run_simulation
from shiftwise_sim.writer import read_jsonl

REPO_ROOT = Path(__file__).resolve().parents[1]
SMALL_CONFIG = REPO_ROOT / "tests" / "fixtures" / "employers_small.yaml"
SIMULATION_CONFIG = REPO_ROOT / "simulator" / "config" / "simulation.yaml"
DUCKDB_ONLY_PATTERNS = (
    "starts_with(",
    "strftime(",
    "generate_series(",
    "list_value(",
    "string_split(",
    "filter (where",
    "datediff(",
    "date_diff(",
    "regexp_matches(",
)
BALANCE_SUM_RE = re.compile(
    r"sum\(\s*(?:distinct\s+)?(?:[a-zA-Z0-9_]+\.)?[a-zA-Z0-9_]*"
    r"(?:balance|still_owed|outstanding|running)[a-zA-Z0-9_]*\s*\)",
    re.IGNORECASE,
)


def _transform_sql_files() -> list[Path]:
    files = sorted((TRANSFORM / "models").rglob("*.sql"))
    files.extend(sorted((TRANSFORM / "macros").rglob("*.sql")))
    files.extend(sorted((TRANSFORM / "tests").rglob("*.sql")))
    return files


def _portable_sql_text(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path.parent.name == "macros" and "target.type" in text:
        return ""
    return text


def test_new_sql_avoids_duckdb_only_functions() -> None:
    offenders: list[str] = []
    for path in _transform_sql_files():
        text = _portable_sql_text(path).lower()
        if not text:
            continue
        for pattern in DUCKDB_ONLY_PATTERNS:
            if pattern in text:
                offenders.append(f"{path.name}:{pattern}")
        if "::" in text:
            offenders.append(f"{path.name}::cast")
        if re.search(r"\bexclude\b", text):
            offenders.append(f"{path.name}:exclude")
    assert offenders == []


def test_mart_sql_does_not_sum_balance_columns() -> None:
    offenders: list[str] = []
    for folder in ("marts", "reports"):
        for path in sorted((TRANSFORM / "models" / folder).glob("*.sql")):
            if BALANCE_SUM_RE.search(path.read_text(encoding="utf-8")):
                offenders.append(path.name)
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "$50" in readme and "$80" in readme and "$60" in readme and "$190" in readme
    assert offenders == []


def test_yaml_uses_dbt_112_config_nesting() -> None:
    for path in sorted((TRANSFORM / "models").rglob("*.yml")):
        text = path.read_text(encoding="utf-8")
        assert "\nfreshness:" not in text
        assert "loaded_at_field:" not in text or "config:" in text


def _copy_csv_dir(storage: LocalStorage, source: Path, prefix: str) -> None:
    if not source.exists():
        return
    for path in source.rglob("*.csv"):
        relative = path.relative_to(source).as_posix()
        storage.write_bytes(f"{prefix}/{relative}", path.read_bytes())


def test_simulator_settlement_defects_are_detected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ensure_path()
    sim = run_simulation(
        load_simulation_config(
            employers_path=SMALL_CONFIG,
            simulation_path=SIMULATION_CONFIG,
            output_dir=tmp_path / "sim",
        ),
        load_supabase=False,
    )
    manifest = [
        row
        for row in read_jsonl(sim.output_dir / "extract" / "defects_manifest.jsonl")
        if row["table_name"] == "settlement"
    ]
    assert manifest, "simulator should plant settlement defects"

    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    operational = sim.output_dir / "operational"
    monkeypatch.setenv("SHIFTWISE_OPERATIONAL_DIR", str(operational))

    # Load operational tables through the local extract path used by Phase 2/3.
    from shiftwise_pipeline.extract_supabase import extract_supabase

    extract_supabase(storage=storage)
    _copy_csv_dir(storage, sim.output_dir / "landing_v1", "landing")
    land_files(storage=storage)
    _copy_csv_dir(storage, sim.output_dir / "landing_clean" / "settlement", "landing/settlement")
    # landing_clean settlement files sit under employer folders; copy with prefix.
    for path in (sim.output_dir / "landing_clean" / "settlement").rglob("*.csv"):
        relative = path.relative_to(sim.output_dir / "landing_clean").as_posix()
        storage.write_bytes(f"landing/{relative}", path.read_bytes())
    land_files(storage=storage)
    for path in (sim.output_dir / "landing_clean" / "payroll_deductions").rglob("*.csv"):
        relative = path.relative_to(sim.output_dir / "landing_clean").as_posix()
        storage.write_bytes(f"landing/{relative}", path.read_bytes())
    land_files(storage=storage)
    load_warehouse(storage=storage, config=config)

    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(["build"], config.duckdb_path)
    # Latest files are clean, so the error test should pass. Earlier defects warn.
    assert build.returncode == 0, build.stdout + build.stderr

    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    breaks = {
        (row[0], row[1])
        for row in connection.execute(
            "select transfer_id, file_version from marts.mart_reconciliation_breaks"
        ).fetchall()
    }
    connection.close()
    detected = [row for row in manifest if (row["record_key"], row["file_version"]) in breaks]
    rate = len(detected) / len(manifest)
    report = {
        "planted": len(manifest),
        "detected": len(detected),
        "detection_rate": rate,
        "missed": [
            row["defect_id"]
            for row in manifest
            if (row["record_key"], row["file_version"]) not in breaks
        ],
    }
    (tmp_path / "defect_detection.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    assert rate == 1.0, report


def test_grain_trap_singular_test_passes_on_event_aggregates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    result = _run_dbt(
        ["test", "--select", "assert_marts_do_not_sum_balance_columns"],
        duckdb_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_clean_settlement_csv_keeps_every_transfer(tmp_path: Path) -> None:
    sim = run_simulation(
        load_simulation_config(
            employers_path=SMALL_CONFIG,
            simulation_path=SIMULATION_CONFIG,
            output_dir=tmp_path / "sim",
        ),
        load_supabase=False,
    )
    transfers = {
        row["transfer_id"] for row in read_jsonl(sim.output_dir / "operational" / "transfers.jsonl")
    }
    settled: set[str] = set()
    clean_root = sim.output_dir / "landing_clean" / "settlement"
    for path in clean_root.rglob("*.csv"):
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                settled.add(row["transfer_id"])
    assert transfers
    assert settled == transfers
