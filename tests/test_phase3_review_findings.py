"""Regression tests for the 11 Phase 3 pre-merge review findings."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import duckdb
import pytest
from tests.test_phase3_dbt import TRANSFORM, _run_dbt
from tests.test_phase3_load import WORKER_A, _config, _employer_row, _parquet_bytes

from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.load_warehouse import (
    DuckDBWarehouse,
    SnowflakeWarehouse,
    load_warehouse,
    parse_copy_into_result,
    snowflake_copy_sql,
    snowflake_stage_object_name,
)
from shiftwise_pipeline.storage import LocalStorage

WORKER_B = "wrk_89abcdef0123456789abcdef"
LINE_A = "pln_0123456789abcdef01234567"
LINE_B = "pln_89abcdef0123456789abcdef"
RUN_A = "pay_0123456789abcdef01234567"
EMP_A = "emp_northstar_mart"
EMP_B = "emp_harbor_cafe"


def _hr_csv(worker_id: str, wage: str, employer_id: str = EMP_A) -> bytes:
    header = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state\n"
    return (header + f"{employer_id},{worker_id},2024-01-15,,{wage},PA\n").encode("utf-8")


def _payroll_csv(rows: list[tuple[str, str]]) -> bytes:
    header = (
        "payroll_line_id,payroll_run_id,worker_id,employer_id,"
        "gross_pay_usd,transfer_deduction_usd,net_pay_usd\n"
    )
    body = "".join(
        f"{line_id},{RUN_A},{worker_id},{EMP_A},640.00,40.00,600.00\n"
        for line_id, worker_id in rows
    )
    return (header + body).encode("utf-8")


def _build_staging(duckdb_path: Path, extra_env: dict[str, str] | None = None) -> None:
    deps = _run_dbt(["deps"], duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    env_backup = os.environ.copy()
    if extra_env:
        os.environ.update(extra_env)
    try:
        build = _run_dbt(["build", "--select", "staging"], duckdb_path)
    finally:
        os.environ.clear()
        os.environ.update(env_backup)
    assert build.returncode == 0, build.stdout + build.stderr


def test_review_1_target_scoped_manifest_and_warehouse_presence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/supabase/employers/load_date=2024-01-01/batch1.parquet",
        _parquet_bytes([_employer_row("2024-03-01T12:00:00+00:00")]),
    )
    first = load_warehouse(storage=storage, config=config)
    assert first["loaded"] == 1

    second_path = tmp_path / "second.duckdb"
    second = DuckDBWarehouse(second_path)
    reloaded = load_warehouse(storage=storage, config=config, warehouse=second)
    second.close()
    assert reloaded["loaded"] == 1
    warehouse = DuckDBWarehouse(second_path)
    assert warehouse.connection.execute("select count(*) from raw.employers").fetchone()[0] == 1
    warehouse.close()

    Path(config.duckdb_path).unlink()
    restored = load_warehouse(storage=storage, config=config)
    assert restored["loaded"] == 1
    skipped = load_warehouse(storage=storage, config=config)
    assert skipped["loaded"] == 0
    assert skipped["skipped"] == 1


def test_review_2_same_batch_hr_files_keep_later_period_wage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    stamp = datetime(2024, 3, 1, tzinfo=UTC)
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-01.csv/v1/2024-01.csv",
        _hr_csv(WORKER_A, "16.50") + f"{EMP_A},{WORKER_B},2024-02-01,,17.25,PA\n".encode(),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-02.csv/v1/2024-02.csv",
        _hr_csv(WORKER_A, "18.00") + f"{EMP_A},{WORKER_B},2024-02-01,,19.00,PA\n".encode(),
    )
    load_warehouse(storage=storage, config=config, loaded_at=stamp)
    _build_staging(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    wages = dict(
        connection.execute(
            "select worker_id, hourly_wage_usd from staging.stg_client_hr_extract"
        ).fetchall()
    )
    connection.close()
    assert float(wages[WORKER_A]) == 18.00
    assert float(wages[WORKER_B]) == 19.00


def test_review_3_numeric_file_versions_prefer_v10_over_v9(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-01.csv/v9/2024-01.csv",
        _hr_csv(WORKER_A, "16.50"),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-01.csv/v10/2024-01.csv",
        _hr_csv(WORKER_A, "21.00"),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/2024-03.csv/v9/2024-03.csv",
        _payroll_csv([(LINE_A, WORKER_A)]),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/2024-03.csv/v10/2024-03.csv",
        (
            "payroll_line_id,payroll_run_id,worker_id,employer_id,"
            "gross_pay_usd,transfer_deduction_usd,net_pay_usd\n"
            f"{LINE_A},{RUN_A},{WORKER_A},{EMP_A},700.00,40.00,660.00\n"
        ).encode(),
    )
    load_warehouse(storage=storage, config=config)
    _build_staging(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    wage = connection.execute(
        "select hourly_wage_usd, file_version from staging.stg_client_hr_extract"
    ).fetchone()
    gross = connection.execute(
        "select gross_pay_usd, file_version from staging.stg_payroll_deductions"
    ).fetchone()
    connection.close()
    assert wage[1] == "v10"
    assert float(wage[0]) == 21.00
    assert gross[1] == "v10"
    assert float(gross[0]) == 700.00


def test_review_4_removed_rows_do_not_resurrect_from_older_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-01.csv/v1/2024-01.csv",
        _hr_csv(WORKER_A, "16.50") + f"{EMP_A},{WORKER_B},2024-02-01,,17.25,PA\n".encode(),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-01.csv/v2/2024-01.csv",
        _hr_csv(WORKER_A, "16.75"),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/2024-03.csv/v1/2024-03.csv",
        _payroll_csv([(LINE_A, WORKER_A), (LINE_B, WORKER_B)]),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/2024-03.csv/v2/2024-03.csv",
        _payroll_csv([(LINE_A, WORKER_A)]),
    )
    load_warehouse(storage=storage, config=config)
    _build_staging(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    workers = [
        row[0]
        for row in connection.execute(
            "select worker_id from staging.stg_client_hr_extract order by worker_id"
        ).fetchall()
    ]
    lines = [
        row[0]
        for row in connection.execute(
            "select payroll_line_id from staging.stg_payroll_deductions order by payroll_line_id"
        ).fetchall()
    ]
    connection.close()
    assert workers == [WORKER_A]
    assert lines == [LINE_A]


def test_review_5_freshness_uses_heartbeat_and_allows_empty_file_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    old = datetime.now(UTC) - timedelta(hours=72)
    storage.write_bytes(
        "raw/supabase/employers/load_date=2024-01-01/batch1.parquet",
        _parquet_bytes([_employer_row("2024-03-01T12:00:00+00:00")]),
    )
    load_warehouse(storage=storage, config=config, loaded_at=old)
    warehouse = DuckDBWarehouse(config.duckdb_path)
    warehouse.connection.execute(
        "update raw.employers set _loaded_at = ?",
        [old],
    )
    warehouse.connection.execute("delete from raw.pipeline_heartbeat")
    warehouse.record_heartbeat(datetime.now(UTC), job_name="supabase")
    warehouse.record_heartbeat(datetime.now(UTC), job_name="bls")
    warehouse.close()
    _build_staging(config.duckdb_path)
    freshness = _run_dbt(["source", "freshness"], config.duckdb_path)
    assert freshness.returncode == 0, freshness.stdout + freshness.stderr


def test_review_6_landed_json_rows_object_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    payload = {
        "rows": [
            {
                "employer_id": EMP_A,
                "worker_id": WORKER_A,
                "hired_date": "2024-01-15",
                "terminated_date": None,
                "hourly_wage_usd": 16.5,
                "state": "PA",
            }
        ]
    }
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_2024-01.json",
        json.dumps(payload).encode("utf-8"),
    )
    landed = land_files(storage)
    assert landed[0]["status"] == "landed"
    result = load_warehouse(storage=storage, config=config)
    assert result["loaded"] == 1
    warehouse = DuckDBWarehouse(config.duckdb_path)
    count = warehouse.connection.execute("select count(*) from raw.client_hr_extract").fetchone()[0]
    warehouse.close()
    assert count == 1


def test_review_7_naive_timestamps_stay_utc_on_new_york_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    header = "transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status\n"
    storage.write_bytes(
        "raw/files/settlement/settlement/naive.csv/v1/naive.csv",
        (
            header
            + "xfr_0123456789abcdef01234567,"
            + f"{WORKER_A},{EMP_A},2024-01-15T23:30:00,40.00,2.99,settled\n"
        ).encode("utf-8"),
    )
    storage.write_bytes(
        "raw/files/settlement/settlement/offset.csv/v1/offset.csv",
        (
            header
            + "xfr_89abcdef0123456789abcdef,"
            + f"{WORKER_A},{EMP_A},2024-01-15T18:30:00-05:00,41.00,2.99,settled\n"
        ).encode("utf-8"),
    )
    load_warehouse(storage=storage, config=config)
    monkeypatch.setenv("TZ", "America/New_York")
    _build_staging(config.duckdb_path, extra_env={"TZ": "America/New_York"})
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    rows = connection.execute(
        "select file_name, transfer_ts from staging.stg_settlement_files order by file_name"
    ).fetchall()
    connection.close()
    stamps = [str(row[1]) for row in rows]
    assert all("2024-01-15" in stamp and "23:30:00" in stamp for stamp in stamps)


def test_review_8_same_named_files_from_two_employers_stay_distinct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-01.csv/v1/2024-01.csv",
        _hr_csv(WORKER_A, "16.50", EMP_A),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_harbor_cafe/2024-01.csv/v1/2024-01.csv",
        _hr_csv(WORKER_B, "15.00", EMP_B),
    )
    load_warehouse(storage=storage, config=config)
    warehouse = DuckDBWarehouse(config.duckdb_path)
    names = [
        row[0]
        for row in warehouse.connection.execute(
            "select distinct _file_name from raw.client_hr_extract order by _file_name"
        ).fetchall()
    ]
    warehouse.close()
    assert names == [
        "raw/files/client_hr_extract/emp_harbor_cafe/2024-01.csv/v1/2024-01.csv",
        "raw/files/client_hr_extract/emp_northstar_mart/2024-01.csv/v1/2024-01.csv",
    ]
    _build_staging(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    wages = dict(
        connection.execute(
            "select employer_id, hourly_wage_usd from staging.stg_client_hr_extract"
        ).fetchall()
    )
    connection.close()
    assert float(wages[EMP_A]) == 16.50
    assert float(wages[EMP_B]) == 15.00


def test_review_9_snowflake_copy_sql_uses_logical_types() -> None:
    sql = snowflake_copy_sql(
        "SHIFTWISE.RAW.EMPLOYERS",
        "@SHIFTWISE.RAW.SHIFTWISE_LOAD_STAGE/file.parquet",
    )
    assert "USE_LOGICAL_TYPE=TRUE" in sql.replace(" ", "")
    assert "type=parquet" in sql.lower()


def test_review_10_unique_stage_paths_and_copy_row_counts() -> None:
    first = snowflake_stage_object_name("raw/files/a/2024-01.csv", "a" * 64)
    second = snowflake_stage_object_name("raw/files/b/2024-01.csv", "b" * 64)
    assert first != second
    assert first.endswith(".parquet")

    loaded = parse_copy_into_result(
        [("file.parquet", "LOADED", 2, 2, 1, 0)],
        expected_rows=2,
    )
    assert loaded == 2
    with pytest.raises(RuntimeError, match="COPY INTO"):
        parse_copy_into_result([("file.parquet", "LOAD_FAILED", 2, 0, 1, 1)], expected_rows=2)
    with pytest.raises(RuntimeError, match="COPY INTO"):
        parse_copy_into_result([("file.parquet", "LOADED", 2, 1, 1, 0)], expected_rows=2)

    warehouse = SnowflakeWarehouse.__new__(SnowflakeWarehouse)
    warehouse.config = MagicMock(
        snowflake_database="SHIFTWISE",
        snowflake_schema="RAW",
        snowflake_stage="SHIFTWISE_LOAD_STAGE",
    )
    cursor = MagicMock()
    cursor.fetchall.return_value = [("staged.parquet", "LOADED", 1, 1, 1, 0)]
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    connection.cursor.return_value.__exit__.return_value = False
    warehouse.connection = connection
    warehouse.ensure_table = MagicMock()
    import pyarrow as pa

    table = pa.table({"employer_id": ["emp_northstar_mart"]})
    count = warehouse.load_table("employers", table, stage_name=first)
    assert count == 1
    executed = " ".join(str(call.args[0]) for call in cursor.execute.call_args_list)
    assert first in executed
    assert "USE_LOGICAL_TYPE=TRUE" in executed.replace(" ", "")


def test_review_11_dbt_prod_requires_snowflake_account() -> None:
    profiles = (TRANSFORM / "profiles.yml").read_text(encoding="utf-8")
    setup = Path(__file__).resolve().parents[1] / "docs" / "snowflake-setup.md"
    security = Path(__file__).resolve().parents[1] / "docs" / "security.md"
    assert "env_var('SNOWFLAKE_ACCOUNT')" in profiles
    assert "SNOWFLAKE_ACCOUNT', ''" not in profiles
    assert "Required `org-account`" in setup.read_text(encoding="utf-8")
    assert "required for dbt `prod`" in security.read_text(encoding="utf-8")
