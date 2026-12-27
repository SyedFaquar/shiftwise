"""dbt staging grain, settlement versions, and portable macros."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_load import _config, _employer_row, _parquet_bytes

from shiftwise_pipeline.load_warehouse import DuckDBWarehouse, load_warehouse
from shiftwise_pipeline.storage import LocalStorage

REPO_ROOT = Path(__file__).resolve().parents[1]
TRANSFORM = REPO_ROOT / "transform"
WORKER_A = "wrk_0123456789abcdef01234567"
TRANSFER_A = "xfr_0123456789abcdef01234567"


def _run_dbt(args: list[str], duckdb_path: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    local_bin = str(Path.home() / ".local" / "bin")
    env["PATH"] = local_bin + os.pathsep + env.get("PATH", "")
    env["SHIFTWISE_DUCKDB_PATH"] = str(duckdb_path)
    env["DBT_TARGET"] = "dev"
    return subprocess.run(
        [
            "uv",
            "run",
            "dbt",
            *args,
            "--project-dir",
            str(TRANSFORM),
            "--profiles-dir",
            str(TRANSFORM),
        ],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def test_staging_yaml_starts_with_grain_statement() -> None:
    for path in sorted((TRANSFORM / "models" / "staging").glob("stg_*.yml")):
        text = path.read_text(encoding="utf-8")
        assert 'description: "One row = one ' in text
        assert "unique_combination_of_columns" in text


def test_sources_declare_freshness_thresholds() -> None:
    text = (TRANSFORM / "models" / "staging" / "sources.yml").read_text(encoding="utf-8")
    assert "loaded_at_field: _loaded_at" in text
    assert "config:" in text
    assert "pipeline_heartbeat" in text
    assert "count: 26, period: hour" in text
    assert "count: 50, period: hour" in text
    assert "count: 8, period: day" in text
    assert "count: 10, period: day" in text
    assert "count: 40, period: day" in text


def test_dbt_staging_dedupes_and_keeps_settlement_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/supabase/employers/load_date=2024-03-01/old.parquet",
        _parquet_bytes([_employer_row("2024-03-01T00:00:00+00:00", "Old Name")]),
    )
    storage.write_bytes(
        "raw/supabase/employers/load_date=2024-03-02/new.parquet",
        _parquet_bytes([_employer_row("2024-03-02T00:00:00+00:00", "New Name")]),
    )
    storage.write_bytes(
        "raw/supabase/workers/load_date=2024-03-02/workers.parquet",
        _parquet_bytes(
            [
                {
                    "worker_id": WORKER_A,
                    "employer_id": "emp_northstar_mart",
                    "hired_date": "2024-01-15",
                    "terminated_date": None,
                    "hourly_wage_usd": 16.5,
                    "state": "PA",
                    "updated_at": "2024-03-02T00:00:00+00:00",
                    "_batch_id": "batch1",
                    "_extracted_at": "2024-03-02T00:00:00+00:00",
                }
            ]
        ),
    )
    header = "transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status\n"
    storage.write_bytes(
        "raw/files/settlement/settlement/day.csv/v1/day.csv",
        (
            header
            + (
                f"{TRANSFER_A},{WORKER_A},emp_northstar_mart,"
                "2024-03-01T13:00:00-05:00,40,2.99,settled\n"
            )
        ).encode("utf-8"),
    )
    storage.write_bytes(
        "raw/files/settlement/settlement/day.csv/v2/day.csv",
        (
            header
            + (
                f"{TRANSFER_A},{WORKER_A},emp_northstar_mart,"
                "2024-03-01T18:00:00+00:00,41,2.99,settled\n"
            )
        ).encode("utf-8"),
    )
    load_warehouse(storage=storage, config=config)

    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(["build", "--select", "staging"], config.duckdb_path)
    assert build.returncode == 0, build.stdout + build.stderr

    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    employer = connection.execute("select employer_name from staging.stg_employers").fetchone()
    settlements = connection.execute(
        "select file_version, transfer_ts from staging.stg_settlement_files order by file_version"
    ).fetchall()
    connection.close()
    assert employer[0] == "New Name"
    assert [row[0] for row in settlements] == ["v1", "v2"]
    # 13:00-05:00 standardizes to 18:00 UTC.
    assert "18:00:00" in str(settlements[0][1])


def test_raw_tables_exist_for_empty_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    warehouse = DuckDBWarehouse(config.duckdb_path)
    count = warehouse.connection.execute("select count(*) from raw.payroll_lines").fetchone()[0]
    warehouse.close()
    assert count == 0
