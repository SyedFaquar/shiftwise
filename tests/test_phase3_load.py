"""Phase 3 warehouse loader: idempotency, metadata, and edge cases."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from shiftwise_pipeline.config import load_pipeline_config
from shiftwise_pipeline.load_manifest import LOAD_MANIFEST_KEY, load_load_manifest
from shiftwise_pipeline.load_warehouse import (
    DuckDBWarehouse,
    classify_raw_key,
    load_warehouse,
)
from shiftwise_pipeline.storage import LocalStorage, sha256_bytes

WORKER_A = "wrk_0123456789abcdef01234567"
TRANSFER_A = "xfr_0123456789abcdef01234567"


def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SHIFTWISE_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("SHIFTWISE_DUCKDB_PATH", str(tmp_path / "dev.duckdb"))
    monkeypatch.setenv("SHIFTWISE_WAREHOUSE_TARGET", "dev")
    for name in (
        "SNOWFLAKE_ACCOUNT",
        "SNOWFLAKE_USER",
        "SNOWFLAKE_PRIVATE_KEY",
        "SNOWFLAKE_PRIVATE_KEY_PATH",
        "SNOWFLAKE_ORGANIZATION_NAME",
        "SNOWFLAKE_ACCOUNT_NAME",
        "SNOWFLAKE_WAREHOUSE",
    ):
        monkeypatch.delenv(name, raising=False)
    return load_pipeline_config()


def _parquet_bytes(rows: list[dict[str, object]]) -> bytes:
    table = pa.Table.from_pylist(rows)
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    return buffer.getvalue()


def _employer_row(updated_at: str, name: str = "Northstar Mart") -> dict[str, object]:
    return {
        "employer_id": "emp_northstar_mart",
        "employer_name": name,
        "industry": "retail",
        "state": "PA",
        "headcount": 40,
        "pay_frequency": "biweekly",
        "go_live_date": "2024-01-01",
        "is_largest_client": False,
        "updated_at": updated_at,
        "_batch_id": "batch1",
        "_extracted_at": updated_at,
    }


def test_classify_raw_keys_for_each_source() -> None:
    supabase = classify_raw_key("raw/supabase/employers/load_date=2024-01-01/batch.parquet")
    settlement = classify_raw_key("raw/files/settlement/settlement/day.csv/v2/day.csv")
    bls = classify_raw_key("raw/public/bls/jolts_quits_by_industry.json")
    assert supabase is not None and supabase.table_name == "employers"
    assert settlement is not None and settlement.file_version == "v2"
    assert settlement.table_name == "settlement_files"
    assert bls is not None and bls.table_name == "bls_jolts"
    assert classify_raw_key("raw/files/unknown/file.csv") is None
    assert classify_raw_key("landing/client_hr_extract/file.csv") is None


def test_load_writes_metadata_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    key = "raw/supabase/employers/load_date=2024-01-01/batch1.parquet"
    payload = _parquet_bytes([_employer_row("2024-03-01T12:00:00+00:00")])
    storage.write_bytes(key, payload)

    first = load_warehouse(storage=storage, config=config)
    second = load_warehouse(storage=storage, config=config)
    assert first["loaded"] == 1
    assert second["loaded"] == 0
    assert second["skipped"] == 1

    warehouse = DuckDBWarehouse(config.duckdb_path)
    rows = warehouse.connection.execute(
        "select _file_name, _file_version, _file_checksum, _loaded_at from raw.employers"
    ).fetchall()
    warehouse.close()
    assert len(rows) == 1
    assert rows[0][0] == "batch1.parquet"
    assert rows[0][2] == sha256_bytes(payload)
    assert rows[0][3] is not None
    manifest = load_load_manifest(storage)
    assert manifest[0]["status"] == "loaded"
    assert manifest[0]["row_count"] == 1
    assert "checksum" in manifest[0]


def test_manifest_skip_does_not_depend_on_copy_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    key = "raw/supabase/workers/load_date=2024-01-01/batch1.parquet"
    storage.write_bytes(
        key,
        _parquet_bytes(
            [
                {
                    "worker_id": WORKER_A,
                    "employer_id": "emp_northstar_mart",
                    "hired_date": "2024-01-15",
                    "terminated_date": None,
                    "hourly_wage_usd": 16.5,
                    "state": "PA",
                    "updated_at": "2024-03-01T00:00:00+00:00",
                    "_batch_id": "batch1",
                    "_extracted_at": "2024-03-01T00:00:00+00:00",
                }
            ]
        ),
    )
    load_warehouse(storage=storage, config=config)
    # Simulate a warehouse with no COPY history by loading into a fresh DuckDB
    # file while keeping the same load manifest.
    config_again = load_pipeline_config()
    Path(config_again.duckdb_path).unlink()
    result = load_warehouse(storage=storage, config=config_again)
    assert result["loaded"] == 0
    assert result["skipped"] == 1
    warehouse = DuckDBWarehouse(config_again.duckdb_path)
    count = warehouse.connection.execute("select count(*) from raw.workers").fetchone()[0]
    warehouse.close()
    assert count == 0


def test_empty_raw_creates_tables_and_is_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    result = load_warehouse(storage=storage, config=config)
    assert result["loaded"] == 0
    warehouse = DuckDBWarehouse(config.duckdb_path)
    tables = {
        row[0]
        for row in warehouse.connection.execute(
            "select table_name from information_schema.tables where table_schema = 'raw'"
        ).fetchall()
    }
    warehouse.close()
    assert "employers" in tables
    assert "settlement_files" in tables
    assert "bls_jolts" in tables


def test_late_and_out_of_order_extracts_both_land_in_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    newer = "raw/supabase/employers/load_date=2024-03-02/newer.parquet"
    older = "raw/supabase/employers/load_date=2024-03-03/older.parquet"
    storage.write_bytes(newer, _parquet_bytes([_employer_row("2024-03-02T00:00:00+00:00", "New")]))
    load_warehouse(
        storage=storage,
        config=config,
        loaded_at=datetime(2024, 3, 2, tzinfo=UTC),
    )
    storage.write_bytes(older, _parquet_bytes([_employer_row("2024-03-01T00:00:00+00:00", "Old")]))
    load_warehouse(
        storage=storage,
        config=config,
        loaded_at=datetime(2024, 3, 3, tzinfo=UTC),
    )
    warehouse = DuckDBWarehouse(config.duckdb_path)
    names = [
        row[0]
        for row in warehouse.connection.execute(
            "select employer_name from raw.employers order by updated_at"
        ).fetchall()
    ]
    warehouse.close()
    assert names == ["Old", "New"]


def test_settlement_versions_are_both_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    header = "transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status\n"
    row = (
        f"{TRANSFER_A},{WORKER_A},emp_northstar_mart,2024-03-01T18:00:00+00:00,40.00,2.99,settled\n"
    )
    storage.write_bytes(
        "raw/files/settlement/settlement/day.csv/v1/day.csv",
        (header + row).encode("utf-8"),
    )
    storage.write_bytes(
        "raw/files/settlement/settlement/day.csv/v2/day.csv",
        (header + row.replace("40.00", "41.00")).encode("utf-8"),
    )
    result = load_warehouse(storage=storage, config=config)
    assert result["loaded"] == 2
    warehouse = DuckDBWarehouse(config.duckdb_path)
    versions = [
        row[0]
        for row in warehouse.connection.execute(
            "select _file_version from raw.settlement_files order by _file_version"
        ).fetchall()
    ]
    warehouse.close()
    assert versions == ["v1", "v2"]


def test_bls_json_is_flattened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    payload = {
        "extracted_at": "2024-04-01T00:00:00+00:00",
        "rows": [
            {
                "series_id": "JTS440000000000000QUR",
                "industry": "retail",
                "year": 2024,
                "period": "M01",
                "month": 1,
                "quits_rate": 2.4,
            }
        ],
    }
    storage.write_bytes(
        "raw/public/bls/jolts_quits_by_industry.json",
        json.dumps(payload).encode("utf-8"),
    )
    result = load_warehouse(storage=storage, config=config)
    assert result["loaded"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    row = warehouse.connection.execute(
        "select industry, month, quits_rate, extracted_at from raw.bls_jolts"
    ).fetchone()
    warehouse.close()
    assert row[0] == "retail"
    assert row[1] == "1"
    assert row[2] == "2.4"


def test_malformed_parquet_is_recorded_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/supabase/shifts/load_date=2024-01-01/bad.parquet",
        b"not-a-parquet-file",
    )
    with pytest.raises(RuntimeError, match="Warehouse load failed"):
        load_warehouse(storage=storage, config=config)
    manifest = load_load_manifest(storage)
    assert manifest[0]["status"] == "failed"
    assert storage.exists(LOAD_MANIFEST_KEY)


def test_null_fields_are_preserved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/supabase/workers/load_date=2024-01-01/batch1.parquet",
        _parquet_bytes(
            [
                {
                    "worker_id": WORKER_A,
                    "employer_id": "emp_northstar_mart",
                    "hired_date": "2024-01-15",
                    "terminated_date": None,
                    "hourly_wage_usd": 16.5,
                    "state": "PA",
                    "updated_at": "2024-03-01T00:00:00+00:00",
                    "_batch_id": "batch1",
                    "_extracted_at": "2024-03-01T00:00:00+00:00",
                }
            ]
        ),
    )
    load_warehouse(storage=storage, config=config)
    warehouse = DuckDBWarehouse(config.duckdb_path)
    terminated = warehouse.connection.execute("select terminated_date from raw.workers").fetchone()[
        0
    ]
    warehouse.close()
    assert terminated is None


def test_duplicate_reload_after_manifest_gap_does_not_use_copy_history_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    key = "raw/supabase/employers/load_date=2024-01-01/batch1.parquet"
    storage.write_bytes(key, _parquet_bytes([_employer_row("2024-03-01T12:00:00+00:00")]))
    loaded_at = datetime(2024, 1, 1, tzinfo=UTC)
    load_warehouse(storage=storage, config=config, loaded_at=loaded_at)
    later = loaded_at + timedelta(days=90)
    result = load_warehouse(storage=storage, config=config, loaded_at=later)
    assert result["skipped"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    count = warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0]
    warehouse.close()
    assert count == 1


def test_load_manifest_does_not_store_snowflake_private_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY", "super-secret-private-key-value")
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/supabase/employers/load_date=2024-01-01/batch1.parquet",
        _parquet_bytes([_employer_row("2024-03-01T12:00:00+00:00")]),
    )
    load_warehouse(storage=storage, config=config)
    text = storage.read_bytes(LOAD_MANIFEST_KEY).decode("utf-8")
    assert "super-secret-private-key-value" not in text
