"""Regression tests for the two targeted Phase 3 pre-merge fixes."""

from __future__ import annotations

import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import duckdb
import pyarrow as pa
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from tests.test_phase3_load import _config, _employer_row, _parquet_bytes

from shiftwise_pipeline.config import load_pipeline_config
from shiftwise_pipeline.load_manifest import LOAD_MANIFEST_KEY, load_load_manifest
from shiftwise_pipeline.load_warehouse import (
    DuckDBWarehouse,
    SnowflakeWarehouse,
    load_warehouse,
)
from shiftwise_pipeline.storage import LocalStorage, sha256_bytes

TRANSFORM = Path(__file__).resolve().parents[1] / "transform"
OFFSET_PATTERN_RE = re.compile(
    r'set offset_pattern = "([^"]+)"',
)

SNOWFLAKE_SPACE_OFFSET = "2026-12-25 17:52:47.647 -0800"
MATCHING_TIMESTAMPS = (
    SNOWFLAKE_SPACE_OFFSET,
    "2026-12-25 17:52:47.647 -08:00",
    "2026-12-25 17:52:47 -0800",
    "2026-12-25 17:52:47.647-0800",
    "2024-01-15T18:30:00-05",
    "2024-01-15T18:30:00-05:00",
    "2024-01-15T18:30:00-0500",
    "2024-01-15T23:30:00Z",
    "2024-01-15T23:30:00.123Z",
    "2024-01-15 23:30:00+00:00",
)
NAIVE_TIMESTAMPS = (
    "2026-12-25 17:52:47.647",
    "2026-12-25 17:52:47",
    "2024-01-15T23:30:00",
    "2024-01-15T23:30:00.123",
    "2024-01-15 23:30:00",
)


def _macro_offset_pattern() -> str:
    text = (TRANSFORM / "macros" / "to_utc.sql").read_text(encoding="utf-8")
    match = OFFSET_PATTERN_RE.search(text)
    assert match is not None
    return match.group(1)


def _rsa_private_key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")


def _two_employer_payload() -> bytes:
    return _parquet_bytes(
        [
            _employer_row("2024-03-01T12:00:00+00:00", "Northstar Mart"),
            _employer_row("2024-03-02T12:00:00+00:00", "Northstar Mart West"),
        ]
    )


def test_to_utc_offset_pattern_matches_snowflake_duckdb_and_iso_formats() -> None:
    pattern = _macro_offset_pattern()
    assert pattern == ":[0-9]{2}([.][0-9]+)? ?(Z|[+-][0-9]{2}(:?[0-9]{2})?)$"
    compiled = re.compile(pattern)
    connection = duckdb.connect(":memory:")
    try:
        for stamp in MATCHING_TIMESTAMPS:
            assert compiled.search(stamp), stamp
            duckdb_match = connection.execute(
                "select regexp_matches(?, ?)",
                [stamp, pattern],
            ).fetchone()[0]
            snowflake_style = connection.execute(
                "select regexp_matches(?, ?)",
                [stamp, f".*{pattern}"],
            ).fetchone()[0]
            assert duckdb_match is True, stamp
            assert snowflake_style is True, stamp
        for stamp in NAIVE_TIMESTAMPS:
            assert compiled.search(stamp) is None, stamp
            duckdb_match = connection.execute(
                "select regexp_matches(?, ?)",
                [stamp, pattern],
            ).fetchone()[0]
            snowflake_style = connection.execute(
                "select regexp_matches(?, ?)",
                [stamp, f".*{pattern}"],
            ).fetchone()[0]
            assert duckdb_match is False, stamp
            assert snowflake_style is False, stamp
        assert compiled.search("") is None
        assert compiled.search("2024-01-15") is None
    finally:
        connection.close()


def test_snowflake_connect_receives_utc_session_parameters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    class FakeCursor:
        def execute(self, *_args: object, **_kwargs: object) -> None:
            return None

        def fetchone(self) -> tuple[int]:
            return (0,)

        def __enter__(self) -> FakeCursor:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    class FakeConnection:
        def cursor(self) -> FakeCursor:
            return FakeCursor()

        def close(self) -> None:
            return None

    def fake_connect(**kwargs: object) -> FakeConnection:
        captured.update(kwargs)
        return FakeConnection()

    fake_connector = ModuleType("snowflake.connector")
    fake_connector.connect = fake_connect  # type: ignore[attr-defined]
    fake_snowflake = ModuleType("snowflake")
    fake_snowflake.connector = fake_connector  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "snowflake", fake_snowflake)
    monkeypatch.setitem(sys.modules, "snowflake.connector", fake_connector)

    monkeypatch.setenv("SHIFTWISE_STORAGE_ROOT", str(tmp_path / "storage"))
    monkeypatch.setenv("SHIFTWISE_WAREHOUSE_TARGET", "prod")
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "shiftwise-trial")
    monkeypatch.setenv("SNOWFLAKE_USER", "SHIFTWISE_LOADER")
    monkeypatch.setenv("SNOWFLAKE_PRIVATE_KEY", _rsa_private_key_pem())
    monkeypatch.delenv("SNOWFLAKE_PRIVATE_KEY_PATH", raising=False)
    monkeypatch.delenv("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE", raising=False)

    warehouse = SnowflakeWarehouse(load_pipeline_config())
    warehouse.close()
    assert captured["session_parameters"] == {"TIMEZONE": "UTC"}
    assert captured["account"] == "shiftwise-trial"
    assert captured["user"] == "SHIFTWISE_LOADER"


def test_interrupted_duckdb_transaction_rolls_back_orphan_raw_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    key = "raw/supabase/employers/load_date=2024-01-01/batch1.parquet"
    storage.write_bytes(key, _two_employer_payload())

    original = DuckDBWarehouse.record_loaded_file

    def fail_after_raw_insert(self: DuckDBWarehouse, *args: object, **kwargs: object) -> None:
        raise RuntimeError("interrupted before loaded_files record")

    monkeypatch.setattr(DuckDBWarehouse, "record_loaded_file", fail_after_raw_insert)
    with pytest.raises(RuntimeError, match="Warehouse load failed"):
        load_warehouse(storage=storage, config=config)

    warehouse = DuckDBWarehouse(config.duckdb_path)
    raw_count = warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0]
    loaded_count = warehouse.connection.execute("select count(*) from raw.loaded_files").fetchone()[
        0
    ]
    warehouse.close()
    assert raw_count == 0
    assert loaded_count == 0
    manifest = load_load_manifest(storage)
    assert manifest[-1]["status"] == "failed"

    monkeypatch.setattr(DuckDBWarehouse, "record_loaded_file", original)
    retry = load_warehouse(storage=storage, config=config)
    assert retry["loaded"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    retry_count = warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0]
    warehouse.close()
    assert retry_count == 2


def test_file_present_without_manifest_skips_duplicate_raw_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    key = "raw/supabase/employers/load_date=2024-01-01/batch1.parquet"
    payload = _two_employer_payload()
    storage.write_bytes(key, payload)

    first = load_warehouse(storage=storage, config=config)
    assert first["loaded"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    assert warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0] == 2
    warehouse.close()

    storage.write_bytes(LOAD_MANIFEST_KEY, b"")
    retry = load_warehouse(storage=storage, config=config)
    assert retry["loaded"] == 0
    assert retry["skipped"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    count = warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0]
    loaded_files = warehouse.connection.execute("select count(*) from raw.loaded_files").fetchone()[
        0
    ]
    warehouse.close()
    assert count == 2
    assert loaded_files == 1
    manifest = load_load_manifest(storage)
    assert manifest[-1]["status"] == "loaded"
    assert manifest[-1]["checksum"] == sha256_bytes(payload)
    assert manifest[-1]["row_count"] == 2


def test_raw_rows_without_loaded_files_or_manifest_do_not_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    key = "raw/supabase/employers/load_date=2024-01-01/batch1.parquet"
    payload = _two_employer_payload()
    storage.write_bytes(key, payload)
    load_warehouse(storage=storage, config=config)

    warehouse = DuckDBWarehouse(config.duckdb_path)
    warehouse.connection.execute("delete from raw.loaded_files")
    warehouse.close()
    storage.write_bytes(LOAD_MANIFEST_KEY, b"")

    retry = load_warehouse(storage=storage, config=config)
    assert retry["skipped"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    count = warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0]
    warehouse.close()
    assert count == 2


def test_empty_file_load_records_loaded_files_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    key = "raw/supabase/employers/load_date=2024-01-01/empty.parquet"
    storage.write_bytes(key, _parquet_bytes([]))
    result = load_warehouse(storage=storage, config=config)
    assert result["loaded"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    raw_count = warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0]
    loaded_files = warehouse.connection.execute(
        "select table_name, file_name, file_checksum from raw.loaded_files"
    ).fetchall()
    warehouse.close()
    assert raw_count == 0
    assert loaded_files == [("employers", key, sha256_bytes(_parquet_bytes([])))]


def test_snowflake_load_and_record_rolls_back_when_loaded_files_insert_fails() -> None:
    warehouse = SnowflakeWarehouse.__new__(SnowflakeWarehouse)
    warehouse.config = MagicMock(
        snowflake_database="SHIFTWISE",
        snowflake_schema="RAW",
        snowflake_stage="SHIFTWISE_LOAD_STAGE",
    )
    statements: list[str] = []

    class FakeCursor:
        def execute(self, sql: str, *_args: object, **_kwargs: object) -> None:
            statements.append(sql)
            if "insert into" in sql.lower() and "loaded_files" in sql.lower():
                raise RuntimeError("interrupted before loaded_files record")

        def fetchall(self) -> list[tuple[object, ...]]:
            return [("staged.parquet", "LOADED", 2, 2, 1, 0)]

        def __enter__(self) -> FakeCursor:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    connection = MagicMock()
    connection.cursor.return_value = FakeCursor()
    warehouse.connection = connection
    warehouse.ensure_table = MagicMock()

    table = pa.table({"employer_id": ["emp_a", "emp_b"]})
    with pytest.raises(RuntimeError, match="interrupted before loaded_files record"):
        warehouse.load_and_record(
            "employers",
            table,
            "raw/supabase/employers/load_date=2024-01-01/batch1.parquet",
            "batch1",
            "a" * 64,
            datetime(2024, 3, 1, tzinfo=UTC),
            stage_name="batch1.parquet",
        )

    lowered = [sql.lower() for sql in statements]
    assert any(sql.strip() == "begin" for sql in lowered)
    assert any(sql.strip() == "rollback" for sql in lowered)
    assert not any(sql.strip() == "commit" for sql in lowered)
    begin_at = next(index for index, sql in enumerate(lowered) if sql.strip() == "begin")
    put_at = next(index for index, sql in enumerate(lowered) if sql.startswith("put "))
    assert put_at < begin_at


def test_snowflake_load_and_record_commits_copy_and_loaded_files_together() -> None:
    warehouse = SnowflakeWarehouse.__new__(SnowflakeWarehouse)
    warehouse.config = MagicMock(
        snowflake_database="SHIFTWISE",
        snowflake_schema="RAW",
        snowflake_stage="SHIFTWISE_LOAD_STAGE",
    )
    statements: list[str] = []

    class FakeCursor:
        def execute(self, sql: str, *_args: object, **_kwargs: object) -> None:
            statements.append(sql)

        def fetchall(self) -> list[tuple[object, ...]]:
            return [("staged.parquet", "LOADED", 1, 1, 1, 0)]

        def __enter__(self) -> FakeCursor:
            return self

        def __exit__(self, *_args: object) -> bool:
            return False

    connection = MagicMock()
    connection.cursor.return_value = FakeCursor()
    warehouse.connection = connection
    warehouse.ensure_table = MagicMock()

    table = pa.table({"employer_id": ["emp_a"]})
    count = warehouse.load_and_record(
        "employers",
        table,
        "raw/supabase/employers/load_date=2024-01-01/batch1.parquet",
        "batch1",
        "b" * 64,
        datetime(2024, 3, 1, tzinfo=UTC),
        stage_name="batch1.parquet",
    )
    assert count == 1
    lowered = [sql.lower() for sql in statements]
    assert any(sql.strip() == "begin" for sql in lowered)
    assert any("copy into" in sql for sql in lowered)
    assert any("insert into" in sql and "loaded_files" in sql for sql in lowered)
    assert any(sql.strip() == "commit" for sql in lowered)
    assert not any(sql.strip() == "rollback" for sql in lowered)
