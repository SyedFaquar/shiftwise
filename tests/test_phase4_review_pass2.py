"""Regression tests for the second Phase 4 pre-merge review pass."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import (
    EMP_MD,
    LINE_A,
    LINE_B,
    TRANSFER_A,
    TRANSFER_B,
    TRANSFER_C,
    WORKER_MD,
    WORKER_MD_B,
    _build,
    _ensure_path,
    _insert_base_raw,
    _insert_transfer,
    _load_fixture,
)

from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.storage import LocalStorage

TRANSFER_PHANTOM = "xfr_eeeeeeeeeeeeeeeeeeeeeeee"
RUN_NEXT = "pay_cccccccccccccccccccccccc"
RUN_AUGUST = "pay_dddddddddddddddddddddddd"


def _insert_settlement_file(
    connection: duckdb.DuckDBPyConnection,
    transfer_id: str,
    worker_id: str,
    amount: str,
    version: str,
    logical_name: str,
    transfer_ts: str,
    fee: str = "2.99",
) -> None:
    file_name = f"raw/files/settlement/harbor/{logical_name}/{version}/{logical_name}"
    connection.execute(
        """
        insert into raw.settlement_files values
        (?, ?, ?, ?, ?, ?, 'settled', ?, ?, 'abc', '2025-10-18T00:00:00+00:00')
        """,
        [transfer_id, worker_id, EMP_MD, transfer_ts, amount, fee, file_name, version],
    )


def test_corrected_main_file_keeps_supplemental_v1_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute("delete from raw.settlement_files")
    _insert_settlement_file(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "45.00",
        "v1",
        "main.csv",
        "2025-10-10T18:00:00+00:00",
    )
    _insert_settlement_file(
        connection,
        TRANSFER_C,
        WORKER_MD_B,
        "80.00",
        "v1",
        "main.csv",
        "2025-10-11T18:00:00+00:00",
    )
    _insert_settlement_file(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "v2",
        "main.csv",
        "2025-10-10T18:00:00+00:00",
    )
    _insert_settlement_file(
        connection,
        TRANSFER_C,
        WORKER_MD_B,
        "80.00",
        "v2",
        "main.csv",
        "2025-10-11T18:00:00+00:00",
    )
    _insert_settlement_file(
        connection,
        TRANSFER_B,
        WORKER_MD,
        "30.00",
        "v1",
        "supplemental.csv",
        "2025-10-12T18:00:00+00:00",
        fee="0.00",
    )
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    latest = connection.execute(
        """
        select difference_usd, reconciliation_status, is_latest_file_version
        from marts.mart_reconciliation
        where is_latest_file_version
        """
    ).fetchall()
    latest_breaks = connection.execute(
        """
        select count(*)
        from marts.mart_reconciliation_breaks as breaks
        inner join marts.mart_reconciliation as recon
            on breaks.pay_period_id = recon.pay_period_id
            and breaks.file_version = recon.file_version
        where recon.is_latest_file_version
        """
    ).fetchone()[0]
    statuses = {
        row[0]: row[1]
        for row in connection.execute(
            "select transfer_id, ledger_status from intermediate.int_ewa__ledger"
        ).fetchall()
    }
    connection.close()
    assert latest
    assert all(float(row[0]) == 0 and row[1] == "balanced" for row in latest)
    assert latest_breaks == 0
    assert statuses[TRANSFER_B] != "unmatched"


def test_missing_settlement_after_june_2026_fails_even_with_old_report_as_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
    _insert_base_raw(connection)
    connection.execute("delete from raw.payroll_runs")
    connection.execute("delete from raw.payroll_lines")
    connection.execute(
        """
        insert into raw.payroll_runs values
        (?, ?, '2026-08-03', '2026-08-14', '2026-08-16',
         '2026-08-16T00:00:00+00:00', 'batch1', '2026-08-16T00:00:00+00:00',
         'payroll_runs.parquet', 'batch1', 'abc', '2026-08-16T00:00:00+00:00')
        """,
        [RUN_AUGUST, EMP_MD],
    )
    connection.execute(
        """
        insert into raw.payroll_lines values
        (?, ?, ?, ?, '640.00', '50.00', '590.00',
         '2026-08-16T00:00:00+00:00', 'batch1', '2026-08-16T00:00:00+00:00',
         'payroll_lines.parquet', 'batch1', 'abc', '2026-08-16T00:00:00+00:00')
        """,
        [LINE_A, RUN_AUGUST, WORKER_MD, EMP_MD],
    )
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2026-08-10T18:00:00+00:00",
        transfer_ts="2026-08-10T18:00:00+00:00",
    )
    connection.close()
    _ensure_path()
    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(
        ["build", "--vars", "{as_of: 2026-07-01, reconciliation_as_of: 2026-09-01}"],
        config.duckdb_path,
    )
    combined = build.stdout + build.stderr
    assert build.returncode != 0, combined
    assert "assert_latest_reconciliation_difference_is_zero" in combined
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    status = connection.execute(
        "select reconciliation_status from marts.mart_reconciliation"
    ).fetchone()
    connection.close()
    assert status[0] == "missing_settlement_file"


def test_phantom_settlement_outside_pay_period_fails_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    _insert_settlement_file(
        connection,
        TRANSFER_PHANTOM,
        WORKER_MD,
        "999.00",
        "v2",
        "settlement_2025-10-17.csv",
        "2026-03-01T18:00:00+00:00",
    )
    connection.close()
    _ensure_path()
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    built = _run_dbt(["run", "--select", "marts intermediate"], duckdb_path)
    assert built.returncode == 0, built.stdout + built.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    reasons = {
        row[0]
        for row in connection.execute(
            "select break_reason from marts.mart_reconciliation_breaks where transfer_id = ?",
            [TRANSFER_PHANTOM],
        ).fetchall()
    }
    status = connection.execute(
        """
        select reconciliation_status
        from marts.mart_reconciliation
        where pay_period_id = 'unmapped' and is_latest_file_version
        """
    ).fetchone()
    connection.close()
    assert "outside_pay_period" in reasons
    assert status[0] == "outside_pay_period"
    latest = _run_dbt(
        ["test", "--select", "assert_latest_reconciliation_difference_is_zero"],
        duckdb_path,
    )
    assert latest.returncode != 0, latest.stdout + latest.stderr


def test_known_transfer_settled_in_wrong_pay_period_emits_break(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        """
        insert into raw.payroll_runs values
        (?, ?, '2025-10-18', '2025-10-31', '2025-11-02',
         '2025-11-02T00:00:00+00:00', 'batch1', '2025-11-02T00:00:00+00:00',
         'payroll_runs.parquet', 'batch1', 'abc', '2025-11-02T00:00:00+00:00')
        """,
        [RUN_NEXT, EMP_MD],
    )
    connection.execute(
        """
        insert into raw.payroll_lines values
        (?, ?, ?, ?, '640.00', '0.00', '640.00',
         '2025-11-02T00:00:00+00:00', 'batch1', '2025-11-02T00:00:00+00:00',
         'payroll_lines.parquet', 'batch1', 'abc', '2025-11-02T00:00:00+00:00')
        """,
        [LINE_B, RUN_NEXT, WORKER_MD, EMP_MD],
    )
    connection.execute(
        "delete from raw.settlement_files where transfer_id = ? and _file_version = 'v2'",
        [TRANSFER_B],
    )
    _insert_settlement_file(
        connection,
        TRANSFER_B,
        WORKER_MD,
        "30.00",
        "v1",
        "next_period.csv",
        "2025-10-20T18:00:00+00:00",
        fee="0.00",
    )
    connection.close()
    _ensure_path()
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    built = _run_dbt(["run", "--select", "marts intermediate"], duckdb_path)
    assert built.returncode == 0, built.stdout + built.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    reasons = {
        (row[0], row[1])
        for row in connection.execute(
            "select transfer_id, break_reason from marts.mart_reconciliation_breaks"
        ).fetchall()
    }
    nonzero = connection.execute(
        """
        select count(*)
        from marts.mart_reconciliation
        where is_latest_file_version and difference_usd <> 0
        """
    ).fetchone()[0]
    connection.close()
    assert (TRANSFER_B, "wrong_pay_period") in reasons
    assert nonzero >= 1
    latest = _run_dbt(
        ["test", "--select", "assert_latest_reconciliation_difference_is_zero"],
        duckdb_path,
    )
    assert latest.returncode != 0, latest.stdout + latest.stderr
