"""Review fixes: real landing commands, filing CLI, and publish sources."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import duckdb
import httpx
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


def _json_payload(text: str) -> dict:
    start = text.find("\n{")
    if start == -1:
        start = text.find("{")
    else:
        start += 1
    end = text.rfind("}")
    assert start != -1 and end != -1, text
    return json.loads(text[start : end + 1])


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


def _readme_make_commands() -> list[str]:
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    block = text.split("```bash", 1)[1].split("```", 1)[0]
    commands = []
    for line in block.splitlines():
        stripped = line.strip()
        if stripped.startswith("make "):
            commands.append(stripped)
    return commands


def test_readme_quickstart_includes_extract_before_landing() -> None:
    commands = _readme_make_commands()
    assert "make extract" in commands
    assert commands.index("make simulate") < commands.index("make extract")
    assert commands.index("make extract") < commands.index("make publish-landing SOURCE=landing_v1")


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
    env["SHIFTWISE_BLS_FIXTURE"] = str(REPO_ROOT / "tests" / "fixtures" / "bls_jolts_payload.json")

    documented = _readme_make_commands()
    assert "make extract" in documented
    extract = subprocess.run(
        ["make", "extract"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert extract.returncode == 0, extract.stdout + extract.stderr
    assert (
        config.storage_root / "raw" / "public" / "bls" / "jolts_quits_by_industry.json"
    ).is_file()
    v1 = subprocess.run(
        ["make", "publish-landing", "SOURCE=landing_v1"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert v1.returncode == 0, v1.stdout + v1.stderr
    land_v1 = subprocess.run(
        ["make", "land"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    assert land_v1.returncode == 0, land_v1.stdout + land_v1.stderr
    clean = subprocess.run(
        ["make", "publish-landing", "SOURCE=landing_clean"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert clean.returncode == 0, clean.stdout + clean.stderr
    land_clean = subprocess.run(
        ["make", "land"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    assert land_clean.returncode == 0, land_clean.stdout + land_clean.stderr
    load = subprocess.run(
        ["make", "load"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    assert load.returncode == 0, load.stdout + load.stderr

    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = subprocess.run(
        ["make", "build"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    assert build.returncode == 0, build.stdout + build.stderr

    export = subprocess.run(
        ["make", "export"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    assert export.returncode == 0, export.stdout + export.stderr
    exported = _json_payload(export.stdout)
    assert exported["export"]["detection_rate"] == 1.0
    assert not (tmp_path / "exports" / "filed").exists()

    missing_id = subprocess.run(
        ["make", "file-report"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert missing_id.returncode != 0
    filed = subprocess.run(
        ["make", "file-report", "RUN_ID=review-fix-1"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert filed.returncode == 0, filed.stdout + filed.stderr
    filed_again = subprocess.run(
        ["make", "file-report", "RUN_ID=review-fix-1"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert filed_again.returncode == 0, filed_again.stdout + filed_again.stderr

    versions_before = duckdb.connect(str(config.duckdb_path), read_only=True)
    settlement_versions = versions_before.execute(
        "select count(distinct _file_version) from raw.settlement_files"
    ).fetchone()
    versions_before.close()
    repeat_v1 = subprocess.run(
        ["make", "publish-landing", "SOURCE=landing_v1"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert repeat_v1.returncode == 0, repeat_v1.stdout + repeat_v1.stderr
    repeat_payload = _json_payload(repeat_v1.stdout + repeat_v1.stderr)
    assert repeat_payload["publish_landing"]["skipped"] >= 1
    subprocess.run(
        ["make", "land"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    subprocess.run(
        ["make", "publish-landing", "SOURCE=landing_clean"],
        cwd=REPO_ROOT,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["make", "land"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    subprocess.run(
        ["make", "load"], cwd=REPO_ROOT, env=env, check=False, capture_output=True, text=True
    )
    versions_after = duckdb.connect(str(config.duckdb_path), read_only=True)
    settlement_versions_after = versions_after.execute(
        "select count(distinct _file_version) from raw.settlement_files"
    ).fetchone()
    versions_after.close()
    assert settlement_versions_after == settlement_versions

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


def test_extract_continues_when_bls_is_unreachable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shiftwise_pipeline import __main__ as pipeline_main

    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    monkeypatch.setattr(pipeline_main, "get_storage", lambda: storage)
    monkeypatch.setattr(
        pipeline_main,
        "extract_supabase",
        lambda storage: {"employers": {"row_count": 0}},
    )
    monkeypatch.setattr(
        pipeline_main,
        "extract_bls",
        lambda storage: (_ for _ in ()).throw(httpx.ConnectError("connection refused")),
    )
    monkeypatch.setattr(pipeline_main, "record_extract_heartbeat", lambda *args, **kwargs: None)
    monkeypatch.setattr(pipeline_main.sys, "argv", ["shiftwise_pipeline", "extract"])
    pipeline_main.main()


def test_extract_fails_when_bls_does_not_process_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shiftwise_pipeline import __main__ as pipeline_main
    from shiftwise_pipeline.extract_bls import is_bls_unreachable

    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    error = RuntimeError("BLS request failed: REQUEST_NOT_PROCESSED")
    assert is_bls_unreachable(error) is False
    monkeypatch.setattr(pipeline_main, "get_storage", lambda: storage)
    monkeypatch.setattr(
        pipeline_main,
        "extract_supabase",
        lambda storage: {"employers": {"row_count": 0}},
    )
    monkeypatch.setattr(
        pipeline_main,
        "extract_bls",
        lambda storage: (_ for _ in ()).throw(error),
    )
    monkeypatch.setattr(pipeline_main, "record_extract_heartbeat", lambda *args, **kwargs: None)
    monkeypatch.setattr(pipeline_main.sys, "argv", ["shiftwise_pipeline", "extract"])
    with pytest.raises(SystemExit):
        pipeline_main.main()


@pytest.mark.parametrize(
    "error",
    [
        httpx.ProxyError("proxy blocked BLS"),
        httpx.RemoteProtocolError("connection dropped"),
    ],
)
def test_extract_continues_when_bls_transport_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    from shiftwise_pipeline import __main__ as pipeline_main
    from shiftwise_pipeline.extract_bls import is_bls_unreachable

    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    assert is_bls_unreachable(error) is True
    monkeypatch.setattr(pipeline_main, "get_storage", lambda: storage)
    monkeypatch.setattr(
        pipeline_main,
        "extract_supabase",
        lambda storage: {"employers": {"row_count": 0}},
    )
    monkeypatch.setattr(
        pipeline_main,
        "extract_bls",
        lambda storage: (_ for _ in ()).throw(error),
    )
    monkeypatch.setattr(pipeline_main, "record_extract_heartbeat", lambda *args, **kwargs: None)
    monkeypatch.setattr(pipeline_main.sys, "argv", ["shiftwise_pipeline", "extract"])
    pipeline_main.main()


def test_bls_http_401_is_not_treated_as_unreachable() -> None:
    from shiftwise_pipeline.extract_bls import is_bls_unreachable

    request = httpx.Request("POST", "https://example.invalid/bls")
    response = httpx.Response(401, request=request)
    error = httpx.HTTPStatusError("unauthorized", request=request, response=response)
    assert is_bls_unreachable(error) is False


def test_extract_fails_on_unexpected_bls_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shiftwise_pipeline import __main__ as pipeline_main

    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    monkeypatch.setattr(pipeline_main, "get_storage", lambda: storage)
    monkeypatch.setattr(
        pipeline_main,
        "extract_supabase",
        lambda storage: {"employers": {"row_count": 0}},
    )
    monkeypatch.setattr(
        pipeline_main,
        "extract_bls",
        lambda storage: (_ for _ in ()).throw(KeyError("series_id")),
    )
    monkeypatch.setattr(pipeline_main, "record_extract_heartbeat", lambda *args, **kwargs: None)
    monkeypatch.setattr(pipeline_main.sys, "argv", ["shiftwise_pipeline", "extract"])
    with pytest.raises(SystemExit):
        pipeline_main.main()
