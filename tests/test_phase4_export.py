"""Phase 4c mart exports, filed-report immutability, and checksums."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pytest

from shiftwise_pipeline.export_marts import (
    EXPORT_TABLES,
    DuckDBReader,
    ExportError,
    FiledReportExistsError,
    checksum_table,
    export_marts,
    file_maryland_report,
    filed_report_exists,
    make_run_id,
    measure_detection,
    parquet_bytes_to_table,
    recover_latest_export,
    sanitize_period,
    sanitize_run_id,
    sanitize_state,
    table_to_parquet_bytes,
)
from shiftwise_pipeline.storage import LocalStorage, sha256_bytes


class MemoryReader:
    def __init__(self, tables: dict[tuple[str, str], pa.Table]) -> None:
        self.tables = tables

    def table_exists(self, schema: str, table: str) -> bool:
        return (schema, table) in self.tables

    def read_table(self, schema: str, table: str) -> pa.Table:
        if (schema, table) not in self.tables:
            raise ExportError(f"Warehouse table is missing: {schema}.{table}")
        return self.tables[(schema, table)]

    def close(self) -> None:
        return None


def _table(columns: dict[str, list[object]]) -> pa.Table:
    return pa.table(columns)


def _empty(columns: dict[str, pa.DataType]) -> pa.Table:
    return pa.Table.from_arrays(
        [pa.array([], type=dtype) for dtype in columns.values()],
        names=list(columns),
    )


def _warehouse(
    *,
    empty: bool = False,
    missing: str | None = None,
) -> MemoryReader:
    if empty:
        tables = {
            ("marts", "dim_employer"): _empty(
                {"employer_id": pa.string(), "employer_name": pa.string()}
            ),
            ("marts", "dim_pay_period"): _empty(
                {"pay_period_id": pa.string(), "employer_id": pa.string()}
            ),
            ("marts", "dim_date"): _empty({"date_day": pa.date32()}),
            ("marts", "fct_ewa_transfers"): _empty(
                {"transfer_id": pa.string(), "transfer_date": pa.date32()}
            ),
            ("marts", "dim_worker"): _empty({"worker_sk": pa.string(), "worker_id": pa.string()}),
            ("marts", "fct_shifts"): _empty({"shift_id": pa.string()}),
            ("marts", "fct_product_usage_daily"): _empty(
                {
                    "worker_id": pa.string(),
                    "product_id": pa.string(),
                    "usage_date": pa.date32(),
                }
            ),
            ("marts", "mart_adoption_cohorts"): _empty(
                {
                    "employer_id": pa.string(),
                    "product_id": pa.string(),
                    "first_use_month": pa.date32(),
                    "months_since": pa.int64(),
                    "is_mature": pa.bool_(),
                }
            ),
            ("marts", "mart_reconciliation"): _empty(
                {
                    "employer_id": pa.string(),
                    "pay_period_id": pa.string(),
                    "file_version": pa.string(),
                    "period_end": pa.date32(),
                    "is_latest_file_version": pa.bool_(),
                    "reconciliation_status": pa.string(),
                }
            ),
            ("marts", "mart_reconciliation_breaks"): _empty(
                {
                    "transfer_id": pa.string(),
                    "pay_period_id": pa.string(),
                    "file_version": pa.string(),
                    "difference_usd": pa.float64(),
                }
            ),
            ("reports", "rpt_md_ewa_annual"): _empty(
                {
                    "period_start": pa.date32(),
                    "period_end": pa.date32(),
                    "as_of_date": pa.date32(),
                    "report_field": pa.string(),
                    "metric_value": pa.float64(),
                }
            ),
            ("reports", "rpt_md_tieout"): _empty(
                {
                    "check_name": pa.string(),
                    "left_value": pa.float64(),
                    "right_value": pa.float64(),
                    "passed": pa.bool_(),
                }
            ),
            ("reports", "report_fields_md"): _empty(
                {"report_field": pa.string(), "definition": pa.string()}
            ),
            ("staging", "stg_workers"): _empty({"worker_id": pa.string(), "state": pa.string()}),
            ("intermediate", "int_ewa__ledger"): _empty({"transfer_id": pa.string()}),
        }
    else:
        tables = {
            ("marts", "dim_employer"): _table(
                {
                    "employer_id": ["emp_harbor_pine_retail"],
                    "employer_name": ["Harbor and Pine Retail"],
                }
            ),
            ("marts", "dim_pay_period"): _table(
                {
                    "pay_period_id": ["pp_1"],
                    "employer_id": ["emp_harbor_pine_retail"],
                }
            ),
            ("marts", "dim_date"): _table({"date_day": [datetime(2025, 10, 10).date()]}),
            ("marts", "fct_ewa_transfers"): _table(
                {
                    "transfer_id": ["xfr_aaaaaaaaaaaaaaaaaaaaaaaa"],
                    "transfer_date": [datetime(2025, 10, 10).date()],
                }
            ),
            ("marts", "dim_worker"): _table(
                {
                    "worker_sk": ["sk_1"],
                    "worker_id": ["wrk_aaaaaaaaaaaaaaaaaaaaaaaa"],
                }
            ),
            ("marts", "fct_shifts"): _table({"shift_id": ["sft_aaaaaaaaaaaaaaaaaaaaaaaa"]}),
            ("marts", "fct_product_usage_daily"): _table(
                {
                    "worker_id": ["wrk_aaaaaaaaaaaaaaaaaaaaaaaa"],
                    "product_id": ["ewa"],
                    "usage_date": [datetime(2025, 10, 10).date()],
                }
            ),
            ("marts", "mart_adoption_cohorts"): _table(
                {
                    "employer_id": ["emp_harbor_pine_retail"],
                    "product_id": ["ewa"],
                    "first_use_month": [datetime(2025, 10, 1).date()],
                    "months_since": [0],
                    "is_mature": [True],
                }
            ),
            ("marts", "mart_reconciliation"): _table(
                {
                    "employer_id": ["emp_harbor_pine_retail"],
                    "pay_period_id": ["pp_1"],
                    "file_version": ["v2"],
                    "period_end": [datetime(2025, 10, 17).date()],
                    "is_latest_file_version": [True],
                    "reconciliation_status": ["balanced"],
                }
            ),
            ("marts", "mart_reconciliation_breaks"): _table(
                {
                    "transfer_id": [
                        "xfr_aaaaaaaaaaaaaaaaaaaaaaaa",
                        "xfr_bbbbbbbbbbbbbbbbbbbbbbbb",
                    ],
                    "pay_period_id": ["pp_1", "pp_1"],
                    "file_version": ["v1", "v1"],
                    "difference_usd": [5.0, 30.0],
                }
            ),
            ("reports", "rpt_md_ewa_annual"): _table(
                {
                    "period_start": [datetime(2025, 10, 1).date()],
                    "period_end": [datetime(2026, 4, 30).date()],
                    "as_of_date": [datetime(2026, 7, 1).date()],
                    "report_field": ["transactions"],
                    "metric_value": [3.0],
                }
            ),
            ("reports", "rpt_md_tieout"): _table(
                {
                    "check_name": ["report_transactions_vs_facts"],
                    "left_value": [3.0],
                    "right_value": [3.0],
                    "passed": [True],
                }
            ),
            ("reports", "report_fields_md"): _table(
                {
                    "report_field": ["transactions"],
                    "definition": ["Count of completed transfers"],
                }
            ),
            ("staging", "stg_workers"): _table(
                {"worker_id": ["wrk_aaaaaaaaaaaaaaaaaaaaaaaa"], "state": ["MD"]}
            ),
            ("intermediate", "int_ewa__ledger"): _table(
                {"transfer_id": ["xfr_aaaaaaaaaaaaaaaaaaaaaaaa"]}
            ),
        }
    if missing:
        schema, name = missing.split(".", 1)
        tables.pop((schema, name), None)
    return MemoryReader(tables)


def _manifest(path: Path) -> Path:
    rows = [
        {
            "defect_id": "def_short_settlement_xfr_aaaaaaaaaaaaaaaaaaaaaaaa",
            "table_name": "settlement",
            "record_key": "xfr_aaaaaaaaaaaaaaaaaaaaaaaa",
            "defect_type": "short_settlement",
            "file_version": "v1",
        },
        {
            "defect_id": "def_missing_settlement_xfr_bbbbbbbbbbbbbbbbbbbbbbbb",
            "table_name": "settlement",
            "record_key": "xfr_bbbbbbbbbbbbbbbbbbbbbbbb",
            "defect_type": "missing_settlement",
            "file_version": "v1",
        },
        {
            "defect_id": "def_duplicate_shift",
            "table_name": "shifts",
            "record_key": "sft_1",
            "defect_type": "duplicate_primary_key",
        },
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


STAMP = datetime(2025, 12, 31, 12, 0, tzinfo=UTC)


def _export_latest(tmp_path: Path, **kwargs):
    defaults = {
        "reader": _warehouse(),
        "exports_root": tmp_path / "exports",
        "run_id": "run-001",
        "defects_manifest": _manifest(tmp_path / "defects.jsonl"),
        "exported_at": STAMP,
        "publish_remote": False,
        "file_report": False,
    }
    defaults.update(kwargs)
    return export_marts(**defaults)


def test_export_writes_latest_parquet_without_filing(tmp_path: Path) -> None:
    result = _export_latest(tmp_path)
    latest = tmp_path / "exports" / "latest"
    for _schema, name, _keys in EXPORT_TABLES:
        assert (latest / f"{name}.parquet").is_file()
    assert (latest / "app_health.parquet").is_file()
    assert (latest / "defect_detection.parquet").is_file()
    assert result.filed_report is None
    assert not (tmp_path / "exports" / "filed").exists()
    assert result.detection["detection_rate"] == 1.0
    assert result.health["tieout_passed"] is True


def test_file_report_writes_once_and_refuses_a_different_checksum(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    filed = file_maryland_report(
        run_id="run-001",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        publish_remote=False,
    )
    checksums = filed.with_suffix(".checksums.json")
    assert filed.is_file()
    assert checksums.is_file()
    payload = json.loads(checksums.read_text(encoding="utf-8"))
    assert payload["run_id"] == "run-001"
    assert payload["input_checksums"]["rpt_md_ewa_annual"]
    assert payload["input_checksums"]["stg_workers"]
    assert payload["input_checksums"]["int_ewa__ledger"]
    manifest = json.loads(
        (tmp_path / "exports" / "latest" / "export_manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["input_checksums"] == payload["input_checksums"]
    original = filed.read_bytes()
    filed.write_bytes(original + b"changed")
    with pytest.raises(FiledReportExistsError, match="different checksum"):
        file_maryland_report(
            run_id="run-001",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )


def test_repeat_export_does_not_file_another_report(tmp_path: Path) -> None:
    first = _export_latest(tmp_path, run_id="run-a")
    second = _export_latest(
        tmp_path,
        run_id="run-b",
        exported_at=datetime(2025, 12, 31, 12, 0, 1, tzinfo=UTC),
    )
    assert first.run_id != second.run_id
    assert not (tmp_path / "exports" / "filed").exists()


def test_file_report_refuses_empty_or_failed_tieout(tmp_path: Path) -> None:
    _export_latest(
        tmp_path,
        reader=_warehouse(empty=True),
        defects_manifest=tmp_path / "missing.jsonl",
    )
    with pytest.raises(ExportError, match="empty or its tie-out did not pass"):
        file_maryland_report(
            run_id="empty-run",
            exports_root=tmp_path / "exports",
            publish_remote=False,
        )

    failed = _warehouse()
    failed.tables[("reports", "rpt_md_tieout")] = _table(
        {
            "check_name": ["report_transactions_vs_facts"],
            "left_value": [3.0],
            "right_value": [2.0],
            "passed": [False],
        }
    )
    _export_latest(tmp_path, reader=failed)
    with pytest.raises(ExportError, match="empty or its tie-out did not pass"):
        file_maryland_report(
            run_id="failed-tieout",
            exports_root=tmp_path / "exports",
            publish_remote=False,
        )
    assert not (tmp_path / "exports" / "filed").exists()


def test_retry_uploads_missing_remote_copy_when_checksum_matches(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    storage = LocalStorage(tmp_path / "r2")
    filed = file_maryland_report(
        run_id="run-001",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        storage=storage,
        publish_remote=True,
    )
    remote_key = "exports/filed/md/2025-10-01_2026-04-30/run-001.parquet"
    storage.delete(remote_key)
    retried = file_maryland_report(
        run_id="run-001",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        storage=storage,
        publish_remote=True,
    )
    assert retried == filed
    assert storage.read_bytes(remote_key) == filed.read_bytes()


def test_checksums_are_stable_for_the_same_warehouse_tables(tmp_path: Path) -> None:
    first = export_marts(
        reader=_warehouse(),
        exports_root=tmp_path / "one",
        run_id="run-a",
        defects_manifest=_manifest(tmp_path / "defects.jsonl"),
        exported_at=STAMP,
        publish_remote=False,
    )
    second = export_marts(
        reader=_warehouse(),
        exports_root=tmp_path / "two",
        run_id="run-b",
        defects_manifest=_manifest(tmp_path / "defects.jsonl"),
        exported_at=STAMP,
        publish_remote=False,
    )
    for name in (
        "mart_reconciliation",
        "mart_reconciliation_breaks",
        "rpt_md_ewa_annual",
        "rpt_md_tieout",
    ):
        left = (tmp_path / "one" / "latest" / f"{name}.parquet").read_bytes()
        right = (tmp_path / "two" / "latest" / f"{name}.parquet").read_bytes()
        assert left == right
        assert first.checksums[name] == second.checksums[name]


def test_empty_tables_write_header_only_parquet(tmp_path: Path) -> None:
    export_marts(
        reader=_warehouse(empty=True),
        exports_root=tmp_path / "exports",
        run_id="empty-run",
        defects_manifest=tmp_path / "missing.jsonl",
        exported_at=STAMP,
        publish_remote=False,
    )
    table = parquet_bytes_to_table(
        (tmp_path / "exports" / "latest" / "mart_reconciliation.parquet").read_bytes()
    )
    assert table.num_rows == 0
    assert "pay_period_id" in table.column_names
    health = parquet_bytes_to_table(
        (tmp_path / "exports" / "latest" / "app_health.parquet").read_bytes()
    )
    assert health.num_rows == 1
    assert health.column("stale")[0].as_py() is True


def test_missing_mart_fails_export(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="mart_reconciliation"):
        export_marts(
            reader=_warehouse(missing="marts.mart_reconciliation"),
            exports_root=tmp_path / "exports",
            run_id="missing-run",
            exported_at=STAMP,
            publish_remote=False,
        )


def test_missing_duckdb_file_fails_export(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="DuckDB warehouse is missing"):
        DuckDBReader(tmp_path / "missing.duckdb")


@pytest.mark.parametrize(
    ("value", "fn"),
    [
        ("MD", sanitize_state),
        ("md", sanitize_state),
    ],
)
def test_state_path_normalizes_to_lowercase(value: str, fn) -> None:
    assert fn(value) == "md"


@pytest.mark.parametrize("value", ["maryland", "m", "m1", "../md", "md/extra", ""])
def test_invalid_state_path_is_rejected(value: str) -> None:
    with pytest.raises(ExportError):
        sanitize_state(value)


def test_period_and_run_id_path_handling() -> None:
    assert sanitize_period("2025-10-01_2026-04-30") == "2025-10-01_2026-04-30"
    with pytest.raises(ExportError):
        sanitize_period("2025-10-01")
    with pytest.raises(ExportError):
        sanitize_period("2026-04-30_2025-10-01")
    with pytest.raises(ExportError):
        sanitize_period("../2025-10-01_2026-04-30")
    with pytest.raises(ExportError, match="Invalid report period"):
        sanitize_period("2025-13-01_2026-04-30")
    assert sanitize_run_id("export-20251231T120000Z-abcd1234")
    with pytest.raises(ExportError):
        sanitize_run_id("../escape")
    with pytest.raises(ExportError):
        sanitize_run_id("run/id")


def test_filed_report_detects_existing_checksum_sidecar(tmp_path: Path) -> None:
    folder = tmp_path / "exports" / "filed" / "md" / "2025-10-01_2026-04-30"
    folder.mkdir(parents=True)
    (folder / "run-001.checksums.json").write_text("{}", encoding="utf-8")
    assert filed_report_exists(tmp_path / "exports", "md", "2025-10-01_2026-04-30", "run-001")


def test_remote_filed_report_is_not_overwritten(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    storage = LocalStorage(tmp_path / "r2")
    storage.write_bytes(
        "exports/filed/md/2025-10-01_2026-04-30/run-001.parquet",
        b"existing",
    )
    with pytest.raises(FiledReportExistsError):
        file_maryland_report(
            run_id="run-001",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            storage=storage,
            publish_remote=True,
        )
    assert (
        storage.read_bytes("exports/filed/md/2025-10-01_2026-04-30/run-001.parquet") == b"existing"
    )


def test_file_report_uses_manifest_checksums_not_later_warehouse_changes(tmp_path: Path) -> None:
    warehouse = _warehouse()
    _export_latest(tmp_path, reader=warehouse)
    manifest = json.loads(
        (tmp_path / "exports" / "latest" / "export_manifest.json").read_text(encoding="utf-8")
    )
    original_ledger = manifest["input_checksums"]["int_ewa__ledger"]
    warehouse.tables[("intermediate", "int_ewa__ledger")] = _table(
        {"transfer_id": ["xfr_changed_after_export"]}
    )
    filed = file_maryland_report(
        run_id="run-001",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        publish_remote=False,
    )
    payload = json.loads(filed.with_suffix(".checksums.json").read_text(encoding="utf-8"))
    assert payload["input_checksums"]["int_ewa__ledger"] == original_ledger


def test_remote_checksums_reuse_ignores_filed_at(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    storage = LocalStorage(tmp_path / "r2")
    filed = file_maryland_report(
        run_id="run-001",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        storage=storage,
        publish_remote=True,
    )
    checksum_key = "exports/filed/md/2025-10-01_2026-04-30/run-001.checksums.json"
    remote_checksums = storage.read_bytes(checksum_key)
    report_bytes = filed.read_bytes()
    filed.unlink()
    filed.with_suffix(".checksums.json").unlink()
    later = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    retried = file_maryland_report(
        run_id="run-001",
        exports_root=tmp_path / "exports",
        filed_at=later,
        storage=storage,
        publish_remote=True,
    )
    assert retried.read_bytes() == report_bytes
    assert storage.read_bytes(checksum_key) == remote_checksums
    assert retried.with_suffix(".checksums.json").read_bytes() == remote_checksums


def test_stale_checksums_file_must_match_report_sha(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    filed = file_maryland_report(
        run_id="run-001",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        publish_remote=False,
    )
    checksum_path = filed.with_suffix(".checksums.json")
    payload = json.loads(checksum_path.read_text(encoding="utf-8"))
    payload["report_sha256"] = "0" * 64
    checksum_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(FiledReportExistsError, match="different report checksum"):
        file_maryland_report(
            run_id="run-001",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )


def test_interrupted_export_cannot_be_filed(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    latest = tmp_path / "exports" / "latest"
    old_manifest = (latest / "export_manifest.json").read_bytes()
    changed = _warehouse()
    changed.tables[("reports", "rpt_md_ewa_annual")] = _table(
        {
            "period_start": [datetime(2025, 10, 1).date()],
            "period_end": [datetime(2026, 4, 30).date()],
            "as_of_date": [datetime(2026, 7, 1).date()],
            "report_field": ["transactions"],
            "metric_value": [9.0],
        }
    )
    _export_latest(tmp_path, reader=changed, run_id="run-002")
    (latest / "export_manifest.json").write_bytes(old_manifest)
    with pytest.raises(ExportError, match="export is incomplete"):
        file_maryland_report(
            run_id="run-001",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )
    assert not (tmp_path / "exports" / "filed").exists()


def test_detection_ignores_non_settlement_defects() -> None:
    breaks = _table(
        {
            "transfer_id": ["xfr_aaaaaaaaaaaaaaaaaaaaaaaa"],
            "file_version": ["v1"],
        }
    )
    report = measure_detection(
        [
            {
                "defect_id": "def_short",
                "table_name": "settlement",
                "record_key": "xfr_aaaaaaaaaaaaaaaaaaaaaaaa",
                "file_version": "v1",
            },
            {
                "defect_id": "def_shift",
                "table_name": "shifts",
                "record_key": "sft_1",
            },
        ],
        breaks,
    )
    assert report["planted"] == 1
    assert report["detected"] == 1
    assert report["detection_rate"] == 1.0


def test_detection_rate_is_none_when_no_settlement_defects() -> None:
    report = measure_detection([], _table({"transfer_id": [], "file_version": []}))
    assert report["planted"] == 0
    assert report["detection_rate"] is None


def test_checksum_table_is_order_independent() -> None:
    left = _table({"transfer_id": ["b", "a"], "file_version": ["v1", "v1"]})
    right = _table({"transfer_id": ["a", "b"], "file_version": ["v1", "v1"]})
    keys = ("transfer_id", "file_version")
    assert checksum_table(left, keys) == checksum_table(right, keys)
    assert table_to_parquet_bytes(left) != table_to_parquet_bytes(right)


def test_make_run_id_is_stable_for_a_fixed_timestamp() -> None:
    assert make_run_id(STAMP) == make_run_id(STAMP)
    assert make_run_id(STAMP).startswith("export-20251231T120000Z-")


def _rewrite_latest_report(tmp_path: Path, metric_value: float) -> None:
    latest = tmp_path / "exports" / "latest"
    table = _table(
        {
            "period_start": [datetime(2025, 10, 1).date()],
            "period_end": [datetime(2026, 4, 30).date()],
            "as_of_date": [datetime(2026, 7, 1).date()],
            "report_field": ["transactions"],
            "metric_value": [metric_value],
        }
    )
    payload = table_to_parquet_bytes(table)
    (latest / "rpt_md_ewa_annual.parquet").write_bytes(payload)
    manifest_path = latest / "export_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["tables"]["rpt_md_ewa_annual"]["sha256"] = sha256_bytes(payload)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def test_filing_uses_tieout_rows_not_health_flag(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    latest = tmp_path / "exports" / "latest"
    failed = _table(
        {
            "check_name": ["report_transactions_vs_facts"],
            "left_value": [3.0],
            "right_value": [2.0],
            "passed": [False],
        }
    )
    payload = table_to_parquet_bytes(failed)
    (latest / "rpt_md_tieout.parquet").write_bytes(payload)
    manifest_path = latest / "export_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["tables"]["rpt_md_tieout"]["sha256"] = sha256_bytes(payload)
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    health = parquet_bytes_to_table((latest / "app_health.parquet").read_bytes())
    assert health.column("tieout_passed")[0].as_py() is True
    with pytest.raises(ExportError, match="empty or its tie-out did not pass"):
        file_maryland_report(
            run_id="health-lie",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )
    assert not (tmp_path / "exports" / "filed").exists()


def test_partial_filed_parquet_without_sidecar_can_be_recovered(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    folder = tmp_path / "exports" / "filed" / "md" / "2025-10-01_2026-04-30"
    folder.mkdir(parents=True)
    partial = folder / "partial-run.parquet"
    partial.write_bytes(b"PARTIAL")
    filed = file_maryland_report(
        run_id="partial-run",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        publish_remote=False,
    )
    sidecar = filed.with_suffix(".checksums.json")
    assert filed.read_bytes() != b"PARTIAL"
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["report_sha256"] == sha256_bytes(filed.read_bytes())


def test_concurrent_filing_keeps_sidecar_in_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shiftwise_pipeline import export_marts as export_mod

    _export_latest(tmp_path)
    original_write = export_mod._write_local
    first_started = threading.Event()
    release_first = threading.Event()
    parquet_writes = {"count": 0}

    def delayed_write(path: Path, data: bytes) -> None:
        if path.name == "race-ow.parquet":
            parquet_writes["count"] += 1
            if parquet_writes["count"] == 1:
                first_started.set()
                assert release_first.wait(timeout=10)
        original_write(path, data)

    monkeypatch.setattr(export_mod, "_write_local", delayed_write)
    outcomes: dict[str, object] = {}

    def run_filing(label: str) -> None:
        try:
            outcomes[label] = file_maryland_report(
                run_id="race-ow",
                exports_root=tmp_path / "exports",
                filed_at=STAMP,
                publish_remote=False,
            )
        except (ExportError, FiledReportExistsError) as exc:
            outcomes[f"{label}_error"] = exc

    first = threading.Thread(target=run_filing, args=("first",))
    first.start()
    assert first_started.wait(timeout=10)
    _rewrite_latest_report(tmp_path, 99.0)
    second = threading.Thread(target=run_filing, args=("second",))
    second.start()
    time.sleep(0.2)
    release_first.set()
    first.join(timeout=10)
    second.join(timeout=10)

    filed = tmp_path / "exports" / "filed" / "md" / "2025-10-01_2026-04-30" / "race-ow.parquet"
    sidecar = filed.with_suffix(".checksums.json")
    assert filed.is_file()
    assert sidecar.is_file()
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["report_sha256"] == sha256_bytes(filed.read_bytes())
    successes = [key for key in ("first", "second") if key in outcomes]
    failures = [key for key in ("first_error", "second_error") if key in outcomes]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(outcomes[failures[0]], FiledReportExistsError)


def test_file_lock_falls_back_when_fcntl_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import builtins
    import sys
    import types

    from shiftwise_pipeline.export_marts import _exclusive_file_lock

    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "fcntl":
            raise ImportError("simulated missing fcntl")
        return real_import(name, *args, **kwargs)

    fake_msvcrt = types.SimpleNamespace(
        LK_LOCK=1,
        LK_UNLCK=0,
        locking=lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.delitem(sys.modules, "fcntl", raising=False)
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    with _exclusive_file_lock(tmp_path / "export.lock"):
        assert (tmp_path / "export.lock").is_file()


def test_missing_latest_is_restored_from_previous_export(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    root = tmp_path / "exports"
    latest = root / "latest"
    previous = root / ".latest-previous"
    latest.rename(previous)
    assert not latest.exists()
    recovered = recover_latest_export(root)
    assert recovered == latest
    assert (latest / "export_manifest.json").is_file()
    assert (latest / "rpt_md_ewa_annual.parquet").is_file()
    assert not previous.exists()


def test_retry_does_not_delete_previous_when_latest_is_missing(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    root = tmp_path / "exports"
    latest = root / "latest"
    previous = root / ".latest-previous"
    latest.rename(previous)
    _export_latest(tmp_path, run_id="run-002")
    assert (root / "latest" / "export_manifest.json").is_file()
    manifest = json.loads((root / "latest" / "export_manifest.json").read_text(encoding="utf-8"))
    assert manifest["run_id"] == "run-002"
    for name, meta in manifest["tables"].items():
        path = root / "latest" / f"{name}.parquet"
        assert path.is_file()
        assert sha256_bytes(path.read_bytes()) == meta["sha256"]


def test_parallel_exports_publish_a_complete_latest(tmp_path: Path) -> None:
    errors: list[BaseException] = []

    def run_export(index: int) -> None:
        try:
            _export_latest(tmp_path, run_id=f"parallel-{index}")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run_export, args=(index,)) for index in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    latest = tmp_path / "exports" / "latest"
    manifest = json.loads((latest / "export_manifest.json").read_text(encoding="utf-8"))
    for name, meta in manifest["tables"].items():
        path = latest / f"{name}.parquet"
        assert path.is_file(), name
        assert sha256_bytes(path.read_bytes()) == meta["sha256"]
    filed = file_maryland_report(
        run_id="parallel-file",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        publish_remote=False,
    )
    assert filed.is_file()


def test_recover_keeps_previous_when_latest_is_incomplete(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    root = tmp_path / "exports"
    latest = root / "latest"
    previous = root / ".latest-previous"
    latest.rename(previous)
    latest.mkdir()
    (latest / "export_manifest.json").write_text(
        (previous / "export_manifest.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    recover_latest_export(root)
    assert previous.is_dir()
    assert not (latest / "rpt_md_ewa_annual.parquet").is_file()


def test_filing_refuses_truncated_report_before_parquet_parse(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    report = tmp_path / "exports" / "latest" / "rpt_md_ewa_annual.parquet"
    report.write_bytes(b"PAR1truncated")
    with pytest.raises(ExportError, match="export is incomplete"):
        file_maryland_report(
            run_id="truncated-report",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )


def test_filing_refuses_corrupt_export_manifest(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    (tmp_path / "exports" / "latest" / "export_manifest.json").write_text(
        "{not-json", encoding="utf-8"
    )
    with pytest.raises(ExportError, match="not valid JSON"):
        file_maryland_report(
            run_id="corrupt-manifest",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )


def test_filing_refuses_when_a_manifest_table_is_missing(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    (tmp_path / "exports" / "latest" / "dim_date.parquet").unlink()
    with pytest.raises(ExportError, match="export is incomplete"):
        file_maryland_report(
            run_id="missing-dim",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )


def test_corrupt_filed_sidecar_raises_export_error(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    filed = file_maryland_report(
        run_id="corrupt-sidecar",
        exports_root=tmp_path / "exports",
        filed_at=STAMP,
        publish_remote=False,
    )
    filed.with_suffix(".checksums.json").write_text("{not-json", encoding="utf-8")
    with pytest.raises(ExportError, match="not valid JSON"):
        file_maryland_report(
            run_id="corrupt-sidecar",
            exports_root=tmp_path / "exports",
            filed_at=STAMP,
            publish_remote=False,
        )


def test_file_report_cli_exits_cleanly_after_success(tmp_path: Path) -> None:
    _export_latest(tmp_path)
    repo_root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(
        [
            str(repo_root),
            str(repo_root / "simulator"),
            str(repo_root / "pipeline"),
            str(repo_root / "app"),
        ]
    )
    env["SHIFTWISE_EXPORTS_ROOT"] = str(tmp_path / "exports")
    for index in range(8):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "shiftwise_pipeline",
                "file-report",
                "--run-id",
                f"abort-burst-{index}",
            ],
            cwd=repo_root,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "terminate called" not in result.stderr
        assert "file_report" in result.stdout
