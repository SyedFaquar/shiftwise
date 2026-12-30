"""Streamlit data helpers: missing Parquet, empty tables, and stale health."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from app.lib.data import (
    InvalidExportError,
    MissingExportError,
    breaks_by_pay_period,
    detection_summary,
    drilldown_breaks,
    format_last_run,
    health_snapshot,
    load_app_tables,
    load_parquet,
    missing_tables,
    require_parquet,
    tieout_summary,
)
from app.lib.paths import REQUIRED_TABLES, export_cache_token, recover_latest_exports, repo_root

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = REPO_ROOT / "app"


def _write_parquet(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pandas(frame, preserve_index=False), path)


def test_missing_parquet_returns_empty_load_result(tmp_path: Path) -> None:
    result = load_parquet("mart_reconciliation", tmp_path)
    assert result.missing is True
    assert result.empty is True
    assert result.frame.empty
    with pytest.raises(MissingExportError):
        require_parquet("mart_reconciliation", tmp_path)


def test_header_only_parquet_loads_as_empty_frame(tmp_path: Path) -> None:
    table = pa.Table.from_arrays(
        [pa.array([], type=pa.string()), pa.array([], type=pa.string())],
        names=["pay_period_id", "employer_id"],
    )
    pq.write_table(table, tmp_path / "mart_reconciliation.parquet")
    result = load_parquet("mart_reconciliation", tmp_path)
    assert result.missing is False
    assert result.empty is True
    assert list(result.frame.columns) == ["pay_period_id", "employer_id"]


def test_load_app_tables_reports_every_missing_required_file(tmp_path: Path) -> None:
    loaded = load_app_tables(tmp_path)
    assert set(missing_tables(loaded)) == set(REQUIRED_TABLES)


def test_health_snapshot_marks_missing_and_stale_data() -> None:
    missing = health_snapshot(pd.DataFrame())
    assert missing["status"] == "missing"
    assert missing["stale"] is True

    health = pd.DataFrame(
        [
            {
                "data_through_date": "2025-12-01",
                "exported_at": "2025-12-31T00:00:00+00:00",
                "status": "healthy",
                "stale": False,
                "tieout_passed": True,
                "detection_rate": 1.0,
                "defects_planted": 6,
                "defects_detected": 6,
                "run_id": "run-001",
                "latest_break_periods": 0,
            }
        ]
    )
    fresh = health_snapshot(health, today=date(2025, 12, 5), stale_after_days=7)
    assert fresh["stale"] is False
    assert fresh["status"] == "healthy"
    stale = health_snapshot(health, today=date(2025, 12, 20), stale_after_days=7)
    assert stale["stale"] is True
    assert stale["status"] == "stale"
    attention = health.copy()
    attention.loc[0, "status"] = "attention"
    kept = health_snapshot(attention, today=date(2025, 12, 20), stale_after_days=7)
    assert kept["stale"] is True
    assert kept["status"] == "attention"
    unknown = health_snapshot(
        pd.DataFrame(
            [
                {
                    "data_through_date": None,
                    "exported_at": "2025-12-31T00:00:00+00:00",
                    "status": "healthy",
                    "stale": False,
                    "tieout_passed": True,
                    "detection_rate": 1.0,
                    "defects_planted": 0,
                    "defects_detected": 0,
                    "run_id": "run-001",
                }
            ]
        )
    )
    assert unknown["stale"] is True


def test_breaks_drilldown_and_empty_inputs() -> None:
    empty = breaks_by_pay_period(pd.DataFrame(), pd.DataFrame())
    assert empty.empty
    breaks = pd.DataFrame(
        [
            {
                "transfer_id": "xfr_a",
                "pay_period_id": "pp_1",
                "employer_id": "emp_1",
                "difference_usd": 5.0,
                "file_version": "v1",
            },
            {
                "transfer_id": "xfr_b",
                "pay_period_id": "pp_1",
                "employer_id": "emp_1",
                "difference_usd": 30.0,
                "file_version": "v1",
            },
            {
                "transfer_id": "xfr_c",
                "pay_period_id": "pp_2",
                "employer_id": "emp_2",
                "difference_usd": 10.0,
                "file_version": "v1",
            },
        ]
    )
    employers = pd.DataFrame(
        [
            {"employer_id": "emp_1", "employer_name": "Harbor"},
            {"employer_id": "emp_2", "employer_name": "Mesa"},
        ]
    )
    summary = breaks_by_pay_period(breaks, employers)
    assert list(summary["break_rows"]) == [2, 1]
    detail = drilldown_breaks(breaks, "pp_1", "emp_1")
    assert set(detail["transfer_id"]) == {"xfr_a", "xfr_b"}
    assert drilldown_breaks(pd.DataFrame(), "pp_1").empty


def test_break_dollars_use_latest_version_and_distinct_transfers() -> None:
    breaks = pd.DataFrame(
        [
            {
                "transfer_id": "xfr_missing",
                "pay_period_id": "pp_1",
                "employer_id": "emp_1",
                "difference_usd": 30.0,
                "file_version": "v1",
                "file_version_num": 1,
            },
            {
                "transfer_id": "xfr_missing",
                "pay_period_id": "pp_1",
                "employer_id": "emp_1",
                "difference_usd": 30.0,
                "file_version": "v2",
                "file_version_num": 2,
            },
        ]
    )
    summary = breaks_by_pay_period(breaks, pd.DataFrame())
    assert int(summary.loc[0, "break_rows"]) == 1
    assert float(summary.loc[0, "difference_usd"]) == 30.0


def test_tieout_and_detection_summaries_handle_empty_frames() -> None:
    assert tieout_summary(pd.DataFrame())["all_passed"] is False
    tieout = pd.DataFrame(
        [
            {"check_name": "a", "passed": True},
            {"check_name": "b", "passed": True},
        ]
    )
    assert tieout_summary(tieout) == {
        "checks": 2,
        "passed": 2,
        "failed": 0,
        "all_passed": True,
    }
    health = {"defects_planted": 0, "defects_detected": 0, "detection_rate": None}
    assert detection_summary(pd.DataFrame(), health)["detection_rate"] is None
    detection = pd.DataFrame(
        [
            {"defect_id": "d1", "detected": True},
            {"defect_id": "d2", "detected": False},
        ]
    )
    summary = detection_summary(detection, health)
    assert summary["planted"] == 2
    assert summary["detected"] == 1
    assert summary["missed"] == ["d2"]


def test_format_last_run_keeps_the_full_timestamp_visible() -> None:
    assert format_last_run("2025-10-18T12:00:00+00:00") == "2025-10-18"
    assert format_last_run(None) == "unknown"


def test_app_pages_use_cache_and_never_query_the_warehouse() -> None:
    files = [
        APP_ROOT / "streamlit_app.py",
        APP_ROOT / "views" / "overview.py",
        APP_ROOT / "views" / "reconciliation.py",
        APP_ROOT / "views" / "state_report.py",
        APP_ROOT / "views" / "adoption.py",
        APP_ROOT / "lib" / "ui.py",
        APP_ROOT / "lib" / "data.py",
    ]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in files)
    assert "st.cache_data" in (APP_ROOT / "lib" / "ui.py").read_text(encoding="utf-8")
    entry = (APP_ROOT / "streamlit_app.py").read_text(encoding="utf-8")
    assert "st.navigation" in entry
    assert 'url_path="overview"' in entry
    assert 'url_path="reconciliation"' in entry
    assert 'url_path="state_report"' in entry
    assert 'url_path="adoption"' in entry
    for banned in ("duckdb", "snowflake", "SHIFTWISE_DUCKDB", "dbt"):
        assert banned not in combined.lower()


def test_app_restores_latest_from_previous_export(tmp_path: Path) -> None:
    latest = tmp_path / "latest"
    previous = tmp_path / ".latest-previous"
    previous.mkdir()
    (previous / "app_health.parquet").write_bytes(b"parquet")
    recovered = recover_latest_exports(tmp_path)
    assert recovered == latest
    assert (latest / "app_health.parquet").is_file()
    assert not previous.exists()


def test_export_cache_token_changes_when_manifest_mtime_changes(tmp_path: Path) -> None:
    manifest = tmp_path / "export_manifest.json"
    manifest.write_text("{}", encoding="utf-8")
    first = export_cache_token(tmp_path)
    manifest.write_text('{"run_id": "next"}', encoding="utf-8")
    os.utime(manifest, ns=(manifest.stat().st_atime_ns, manifest.stat().st_mtime_ns + 1_000_000))
    second = export_cache_token(tmp_path)
    assert first != second


def test_export_cache_token_changes_when_parquet_mtime_changes(tmp_path: Path) -> None:
    parquet_path = tmp_path / "mart_reconciliation.parquet"
    parquet_path.write_bytes(b"parquet")
    first = export_cache_token(tmp_path)
    os.utime(
        parquet_path,
        ns=(parquet_path.stat().st_atime_ns, parquet_path.stat().st_mtime_ns + 1_000_000),
    )
    second = export_cache_token(tmp_path)
    assert first != second


def test_corrupt_parquet_returns_invalid_load_result(tmp_path: Path) -> None:
    (tmp_path / "mart_reconciliation.parquet").write_bytes(b"PARTIAL")
    result = load_parquet("mart_reconciliation", tmp_path)
    assert result.invalid is True
    assert result.missing is False
    assert result.frame.empty
    with pytest.raises(InvalidExportError, match="Invalid export"):
        require_parquet("mart_reconciliation", tmp_path)


def test_app_copy_matches_stale_rule_and_latest_break_counts() -> None:
    ui = (APP_ROOT / "lib" / "ui.py").read_text(encoding="utf-8")
    reconciliation = (APP_ROOT / "views" / "reconciliation.py").read_text(encoding="utf-8")
    assert "more than {STALE_AFTER_DAYS} days before today" in ui
    assert "stale relative to the export run" not in ui
    assert "latest file version" in reconciliation
    assert "every settlement file version" not in reconciliation


def test_committed_sample_exports_load_when_present() -> None:
    sample_dir = repo_root() / "exports" / "sample"
    parquet_files = list(sample_dir.glob("*.parquet"))
    if not parquet_files:
        pytest.skip("sample Parquet has not been generated yet")
    loaded = load_app_tables(sample_dir)
    assert missing_tables(loaded) == []
    health = health_snapshot(loaded["app_health"].frame)
    assert health["data_through_date"]
    assert health["last_run"]
    tieout = tieout_summary(loaded["rpt_md_tieout"].frame)
    assert tieout["checks"] >= 1
