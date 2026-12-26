"""Regression tests for the four final Phase 3 pre-merge review findings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import _run_dbt
from tests.test_phase3_load import WORKER_A, _config, _employer_row, _parquet_bytes
from tests.test_phase3_review_findings import (
    EMP_A,
    EMP_B,
    LINE_A,
    LINE_B,
    RUN_A,
    WORKER_B,
    _build_staging,
    _hr_csv,
    _payroll_csv,
)

from shiftwise_pipeline.heartbeat import record_extract_heartbeat
from shiftwise_pipeline.load_warehouse import DuckDBWarehouse, load_warehouse
from shiftwise_pipeline.storage import LocalStorage

WORKER_C = "wrk_aaaaaaaaaaaaaaaaaaaaaaaa"
LINE_C = "pln_aaaaaaaaaaaaaaaaaaaaaaaa"


def _hr_rows(*rows: tuple[str, str, str]) -> bytes:
    header = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state\n"
    body = "".join(
        f"{employer_id},{worker_id},2024-01-15,,{wage},PA\n"
        for employer_id, worker_id, wage in rows
    )
    return (header + body).encode("utf-8")


def test_final_1_logical_file_versions_do_not_drop_sibling_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/week1.csv/v1/week1.csv",
        _hr_csv(WORKER_A, "16.50"),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/week1.csv/v2/week1.csv",
        _hr_csv(WORKER_A, "18.00"),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/week2.csv/v1/week2.csv",
        _hr_csv(WORKER_B, "17.25"),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/week1.csv/v1/week1.csv",
        _payroll_csv([(LINE_A, WORKER_A)]),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/week1.csv/v2/week1.csv",
        _payroll_csv([(LINE_A, WORKER_A)]),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/week2.csv/v1/week2.csv",
        _payroll_csv([(LINE_B, WORKER_B)]),
    )
    load_warehouse(storage=storage, config=config)
    _build_staging(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    wages = dict(
        connection.execute(
            "select worker_id, hourly_wage_usd from staging.stg_client_hr_extract"
        ).fetchall()
    )
    lines = {
        row[0]
        for row in connection.execute(
            "select payroll_line_id from staging.stg_payroll_deductions"
        ).fetchall()
    }
    connection.close()
    assert float(wages[WORKER_A]) == 18.00
    assert float(wages[WORKER_B]) == 17.25
    assert lines == {LINE_A, LINE_B}


def test_final_1_empty_v2_does_not_resurrect_removed_employer_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/files/client_hr_extract/shared/week1.csv/v1/week1.csv",
        _hr_rows((EMP_A, WORKER_A, "16.50"), (EMP_B, WORKER_B, "15.00")),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/shared/week1.csv/v2/week1.csv",
        _hr_rows((EMP_B, WORKER_B, "15.50")),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/shared/week1.csv/v1/week1.csv",
        (
            "payroll_line_id,payroll_run_id,worker_id,employer_id,"
            "gross_pay_usd,transfer_deduction_usd,net_pay_usd\n"
            f"{LINE_A},{RUN_A},{WORKER_A},{EMP_A},640.00,40.00,600.00\n"
            f"{LINE_B},{RUN_A},{WORKER_B},{EMP_B},640.00,40.00,600.00\n"
        ).encode(),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/shared/week1.csv/v2/week1.csv",
        (
            "payroll_line_id,payroll_run_id,worker_id,employer_id,"
            "gross_pay_usd,transfer_deduction_usd,net_pay_usd\n"
            f"{LINE_B},{RUN_A},{WORKER_B},{EMP_B},640.00,40.00,600.00\n"
        ).encode(),
    )
    load_warehouse(storage=storage, config=config)
    _build_staging(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    employers = {
        row[0]
        for row in connection.execute(
            "select employer_id from staging.stg_client_hr_extract"
        ).fetchall()
    }
    payroll_employers = {
        row[0]
        for row in connection.execute(
            "select employer_id from staging.stg_payroll_deductions"
        ).fetchall()
    }
    connection.close()
    assert employers == {EMP_B}
    assert payroll_employers == {EMP_B}


def test_final_1_march_v1_and_april_v2_do_not_interfere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/march.csv/v1/march.csv",
        _hr_csv(WORKER_A, "16.50"),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/april.csv/v1/april.csv",
        _hr_csv(WORKER_B, "17.00"),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/april.csv/v2/april.csv",
        _hr_csv(WORKER_B, "19.00"),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/march.csv/v1/march.csv",
        _payroll_csv([(LINE_A, WORKER_A)]),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/april.csv/v1/april.csv",
        _payroll_csv([(LINE_B, WORKER_B)]),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/april.csv/v2/april.csv",
        (
            "payroll_line_id,payroll_run_id,worker_id,employer_id,"
            "gross_pay_usd,transfer_deduction_usd,net_pay_usd\n"
            f"{LINE_C},{RUN_A},{WORKER_C},{EMP_A},640.00,40.00,600.00\n"
        ).encode(),
    )
    load_warehouse(storage=storage, config=config)
    _build_staging(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    wages = dict(
        connection.execute(
            "select worker_id, hourly_wage_usd from staging.stg_client_hr_extract"
        ).fetchall()
    )
    lines = {
        row[0]
        for row in connection.execute(
            "select payroll_line_id from staging.stg_payroll_deductions"
        ).fetchall()
    }
    connection.close()
    assert float(wages[WORKER_A]) == 16.50
    assert float(wages[WORKER_B]) == 19.00
    assert lines == {LINE_A, LINE_C}


def test_final_2_stale_extract_fails_freshness_after_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    stale = datetime.now(UTC) - timedelta(days=10)
    storage.write_bytes(
        "raw/supabase/employers/load_date=2024-01-01/batch1.parquet",
        _parquet_bytes([_employer_row("2024-03-01T12:00:00+00:00")]),
    )
    record_extract_heartbeat(storage, "supabase", extracted_at=stale)
    record_extract_heartbeat(storage, "bls", extracted_at=stale)
    load_warehouse(storage=storage, config=config, loaded_at=datetime.now(UTC))
    _build_staging(config.duckdb_path)
    freshness = _run_dbt(
        ["source", "freshness", "--select", "source:raw.employers"], config.duckdb_path
    )
    assert freshness.returncode != 0
    combined = freshness.stdout + freshness.stderr
    assert "ERROR" in combined or "FAIL" in combined or "error" in combined.lower()


def test_final_2_bls_extract_does_not_refresh_supabase_freshness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    stale = datetime.now(UTC) - timedelta(days=10)
    storage.write_bytes(
        "raw/supabase/employers/load_date=2024-01-01/batch1.parquet",
        _parquet_bytes([_employer_row("2024-03-01T12:00:00+00:00")]),
    )
    record_extract_heartbeat(storage, "supabase", extracted_at=stale)
    record_extract_heartbeat(storage, "bls", extracted_at=datetime.now(UTC))
    load_warehouse(storage=storage, config=config)
    warehouse = DuckDBWarehouse(config.duckdb_path)
    jobs = {
        row[0]: row[1]
        for row in warehouse.connection.execute(
            "select job_name, max(_loaded_at) from raw.pipeline_heartbeat group by job_name"
        ).fetchall()
    }
    warehouse.close()
    assert "supabase" in jobs and "bls" in jobs
    _build_staging(config.duckdb_path)
    supabase = _run_dbt(
        ["source", "freshness", "--select", "source:raw.employers"],
        config.duckdb_path,
    )
    bls = _run_dbt(["source", "freshness", "--select", "source:raw.bls_jolts"], config.duckdb_path)
    assert supabase.returncode != 0
    assert bls.returncode == 0, bls.stdout + bls.stderr


def test_final_3_duckdb_offsets_convert_to_utc_on_new_york_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    header = "transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status\n"
    samples = {
        "minus_short": "2024-01-15T18:30:00-05",
        "minus_colon": "2024-01-15T18:30:00-05:00",
        "minus_compact": "2024-01-15T18:30:00-0500",
        "zulu": "2024-01-15T23:30:00Z",
        "naive": "2024-01-15T23:30:00",
    }
    for index, (name, stamp) in enumerate(samples.items(), start=1):
        transfer_id = f"xfr_{index:024x}"
        storage.write_bytes(
            f"raw/files/settlement/settlement/{name}.csv/v1/{name}.csv",
            (header + f"{transfer_id},{WORKER_A},{EMP_A},{stamp},40.00,2.99,settled\n").encode(
                "utf-8"
            ),
        )
    load_warehouse(storage=storage, config=config)
    monkeypatch.setenv("TZ", "America/New_York")
    _build_staging(config.duckdb_path, extra_env={"TZ": "America/New_York"})
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    rows = connection.execute(
        "select file_name, transfer_ts from staging.stg_settlement_files"
    ).fetchall()
    connection.close()
    assert len(rows) == 5
    for _file_name, stamp in rows:
        rendered = str(stamp)
        assert "2024-01-15" in rendered
        assert "23:30:00" in rendered


def test_final_4_dated_file_beats_undated_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/undated.csv/v1/undated.csv",
        _hr_csv(WORKER_A, "12.00"),
    )
    storage.write_bytes(
        "raw/files/client_hr_extract/emp_northstar_mart/2024-02.csv/v1/2024-02.csv",
        _hr_csv(WORKER_A, "18.00"),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/undated.csv/v1/undated.csv",
        _payroll_csv([(LINE_A, WORKER_A)]),
    )
    storage.write_bytes(
        "raw/files/payroll_deductions/emp_northstar_mart/2024-03.csv/v1/2024-03.csv",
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
        "select hourly_wage_usd from staging.stg_client_hr_extract"
    ).fetchone()[0]
    gross = connection.execute(
        "select gross_pay_usd from staging.stg_payroll_deductions"
    ).fetchone()[0]
    connection.close()
    assert float(wage) == 18.00
    assert float(gross) == 700.00
