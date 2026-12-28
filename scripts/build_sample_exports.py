# ruff: noqa: E402
"""Build committed Community Cloud sample Parquet from the Phase 4 fixture."""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
for extra in (REPO_ROOT, REPO_ROOT / "pipeline", REPO_ROOT / "simulator", REPO_ROOT / "tests"):
    path = str(extra)
    if path not in sys.path:
        sys.path.insert(0, path)

from tests.test_phase4_money_models import TRANSFER_A, TRANSFER_B, _build, _load_fixture

from shiftwise_pipeline.export_marts import export_marts


def main() -> None:
    work = REPO_ROOT / "pipeline" / "output" / "sample_exports"
    work.mkdir(parents=True, exist_ok=True)
    monkeypatch_env = {
        "SHIFTWISE_STORAGE_ROOT": str(work / "storage"),
        "SHIFTWISE_DUCKDB_PATH": str(work / "dev.duckdb"),
        "SHIFTWISE_WAREHOUSE_TARGET": "dev",
    }
    os.environ.update(monkeypatch_env)

    class _Patch:
        def setenv(self, name: str, value: str) -> None:
            os.environ[name] = value

        def delenv(self, name: str, raising: bool = True) -> None:
            os.environ.pop(name, None)

    duckdb_path = _load_fixture(work, _Patch())  # type: ignore[arg-type]
    _build(duckdb_path)
    manifest = work / "defects_manifest.jsonl"
    manifest.write_text(
        json.dumps(
            {
                "defect_id": f"def_short_settlement_{TRANSFER_A}",
                "table_name": "settlement",
                "record_key": TRANSFER_A,
                "defect_type": "short_settlement",
                "file_version": "v1",
            }
        )
        + "\n"
        + json.dumps(
            {
                "defect_id": f"def_missing_settlement_{TRANSFER_B}",
                "table_name": "settlement",
                "record_key": TRANSFER_B,
                "defect_type": "missing_settlement",
                "file_version": "v1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    result = export_marts(
        exports_root=work / "exports",
        run_id="sample-fixture-20251018",
        defects_manifest=manifest,
        exported_at=datetime(2025, 10, 18, 12, 0, tzinfo=UTC),
        publish_remote=False,
        file_report=False,
    )
    sample_dir = REPO_ROOT / "exports" / "sample"
    sample_dir.mkdir(parents=True, exist_ok=True)
    for path in result.latest_dir.iterdir():
        if path.is_file():
            (sample_dir / path.name).write_bytes(path.read_bytes())
    print(json.dumps({"run_id": result.run_id, "health": result.health}, indent=2, default=str))


if __name__ == "__main__":
    main()
