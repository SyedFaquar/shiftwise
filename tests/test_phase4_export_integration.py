"""End-to-end export from the Phase 4 money fixture warehouse."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest
from app.lib.data import health_snapshot, load_app_tables, missing_tables, tieout_summary
from tests.test_phase4_money_models import TRANSFER_A, TRANSFER_B, _build, _load_fixture

from shiftwise_pipeline.export_marts import (
    FiledReportExistsError,
    export_marts,
    file_maryland_report,
)


def test_export_from_built_warehouse_detects_v1_breaks_and_ties_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    manifest = tmp_path / "defects_manifest.jsonl"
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
    monkeypatch.setenv("SHIFTWISE_DUCKDB_PATH", str(duckdb_path))
    monkeypatch.setenv("SHIFTWISE_WAREHOUSE_TARGET", "dev")
    result = export_marts(
        exports_root=tmp_path / "exports",
        run_id="fixture-run",
        defects_manifest=manifest,
        publish_remote=False,
        file_report=False,
    )
    loaded = load_app_tables(tmp_path / "exports" / "latest")
    assert missing_tables(loaded) == []
    health = health_snapshot(loaded["app_health"].frame)
    tieout = tieout_summary(loaded["rpt_md_tieout"].frame)
    assert result.detection["detection_rate"] == 1.0
    assert health["tieout_passed"] is True
    assert tieout["all_passed"] is True
    assert not loaded["rpt_md_ewa_annual"].empty
    breaks = loaded["mart_reconciliation_breaks"].frame
    detected = set(zip(breaks["transfer_id"], breaks["file_version"], strict=False))
    assert (TRANSFER_A, "v1") in detected
    assert (TRANSFER_B, "v1") in detected

    file_maryland_report(
        run_id="fixture-run",
        exports_root=tmp_path / "exports",
        publish_remote=False,
    )
    filed = tmp_path / "exports" / "filed" / "md" / "2025-10-01_2026-04-30" / "fixture-run.parquet"
    filed.write_bytes(filed.read_bytes() + b"changed")
    with pytest.raises(FiledReportExistsError):
        file_maryland_report(
            run_id="fixture-run",
            exports_root=tmp_path / "exports",
            publish_remote=False,
        )

    connection = duckdb.connect(str(duckdb_path), read_only=True)
    failed = connection.execute(
        "select check_name from reports.rpt_md_tieout where not passed"
    ).fetchall()
    connection.close()
    assert failed == []
