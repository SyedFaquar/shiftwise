"""Review fixes: real landing commands, filing CLI, and publish sources."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import _ensure_path

from shiftwise_pipeline.publish_landing import publish_simulated_landing
from shiftwise_pipeline.storage import LocalStorage
from shiftwise_sim.config import load_simulation_config
from shiftwise_sim.engine import run_simulation
from shiftwise_sim.writer import read_jsonl

REPO_ROOT = Path(__file__).resolve().parents[1]
SMALL_CONFIG = REPO_ROOT / "tests" / "fixtures" / "employers_small.yaml"
SIMULATION_CONFIG = REPO_ROOT / "simulator" / "config" / "simulation.yaml"


def _pipeline(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["uv", "run", "python", "-m", "shiftwise_pipeline", *args],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def test_publish_landing_rejects_unknown_source(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "storage")
    with pytest.raises(ValueError, match="source_folder"):
        publish_simulated_landing(storage, tmp_path / "sim", source_folder="landing_dirty")


def test_readme_landing_commands_detect_all_settlement_defects(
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
    assert len(manifest) == 6

    config = _config(tmp_path, monkeypatch)
    env = os.environ.copy()
    env["PATH"] = str(Path.home() / ".local" / "bin") + os.pathsep + env.get("PATH", "")
    env["PYTHONPATH"] = "simulator:pipeline:."
    env["SHIFTWISE_STORAGE_ROOT"] = str(config.storage_root)
    env["SHIFTWISE_DUCKDB_PATH"] = str(config.duckdb_path)
    env["SHIFTWISE_WAREHOUSE_TARGET"] = "dev"
    env["SHIFTWISE_OPERATIONAL_DIR"] = str(sim.output_dir / "operational")
    env["SHIFTWISE_SIMULATOR_OUTPUT"] = str(sim.output_dir)
    env["SHIFTWISE_EXPORTS_ROOT"] = str(tmp_path / "exports")
    env["SHIFTWISE_DEFECTS_MANIFEST"] = str(sim.output_dir / "extract" / "defects_manifest.jsonl")

    extract = _pipeline(["extract-supabase"], env)
    assert extract.returncode == 0, extract.stdout + extract.stderr
    v1 = _pipeline(["publish-landing", "--source", "landing_v1"], env)
    assert v1.returncode == 0, v1.stdout + v1.stderr
    land_v1 = _pipeline(["land"], env)
    assert land_v1.returncode == 0, land_v1.stdout + land_v1.stderr
    clean = _pipeline(["publish-landing", "--source", "landing_clean"], env)
    assert clean.returncode == 0, clean.stdout + clean.stderr
    land_clean = _pipeline(["land"], env)
    assert land_clean.returncode == 0, land_clean.stdout + land_clean.stderr
    load = _pipeline(["load"], env)
    assert load.returncode == 0, load.stdout + load.stderr

    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(["build"], config.duckdb_path)
    assert build.returncode == 0, build.stdout + build.stderr

    export = _pipeline(["export"], env)
    assert export.returncode == 0, export.stdout + export.stderr
    exported = json.loads(export.stdout)
    assert exported["export"]["detection_rate"] == 1.0
    assert not (tmp_path / "exports" / "filed").exists()

    missing_id = _pipeline(["file-report"], env)
    assert missing_id.returncode != 0
    filed = _pipeline(["file-report", "--run-id", "review-fix-1"], env)
    assert filed.returncode == 0, filed.stdout + filed.stderr
    filed_again = _pipeline(["file-report", "--run-id", "review-fix-1"], env)
    assert filed_again.returncode == 0, filed_again.stdout + filed_again.stderr

    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    breaks = {
        (row[0], row[1])
        for row in connection.execute(
            "select transfer_id, file_version from marts.mart_reconciliation_breaks"
        ).fetchall()
    }
    connection.close()
    detected = [row for row in manifest if (row["record_key"], row["file_version"]) in breaks]
    assert len(detected) == 6
