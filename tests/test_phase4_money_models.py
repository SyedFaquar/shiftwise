"""Phase 4a money models, reconciliation, incremental reversals, and grain trap."""

from __future__ import annotations

import os
from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import TRANSFORM, _run_dbt
from tests.test_phase3_load import _config

from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.storage import LocalStorage

EMP_MD = "emp_harbor_pine_retail"
WORKER_MD = "wrk_aaaaaaaaaaaaaaaaaaaaaaaa"
WORKER_MD_B = "wrk_bbbbbbbbbbbbbbbbbbbbbbbb"
TRANSFER_A = "xfr_aaaaaaaaaaaaaaaaaaaaaaaa"
TRANSFER_B = "xfr_bbbbbbbbbbbbbbbbbbbbbbbb"
TRANSFER_C = "xfr_cccccccccccccccccccccccc"
RUN_A = "pay_aaaaaaaaaaaaaaaaaaaaaaaa"
LINE_A = "pln_aaaaaaaaaaaaaaaaaaaaaaaa"
LINE_B = "pln_bbbbbbbbbbbbbbbbbbbbbbbb"
SETTLEMENT_FILE = (
    "raw/files/settlement/harbor/settlement_2025-10-17.csv/{version}/settlement_2025-10-17.csv"
)


def _ensure_path() -> None:
    local_bin = str(Path.home() / ".local" / "bin")
    os.environ["PATH"] = local_bin + os.pathsep + os.environ.get("PATH", "")


def _build(duckdb_path: Path, extra_args: list[str] | None = None) -> None:
    _ensure_path()
    deps = _run_dbt(["deps"], duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    args = ["build"]
    if extra_args:
        args.extend(extra_args)
    build = _run_dbt(args, duckdb_path)
    combined = build.stdout + build.stderr
    assert build.returncode == 0, combined
    assert "DeprecationsSummary" not in combined
    assert "PropertyMovedToConfigDeprecation" not in combined


def _insert_base_raw(connection: duckdb.DuckDBPyConnection) -> None:
    connection.execute(
        """
        insert into raw.employers values
        (?, 'Harbor and Pine Retail', 'retail', 'MD', '420', 'biweekly',
         '2024-03-15', 'false', '2025-10-01T00:00:00+00:00', 'batch1',
         '2025-10-01T00:00:00+00:00', 'employers.parquet', 'batch1', 'abc',
         '2025-10-01T00:00:00+00:00')
        """,
        [EMP_MD],
    )
    for worker_id in (WORKER_MD, WORKER_MD_B):
        connection.execute(
            """
            insert into raw.workers values
            (?, ?, '2024-03-15', null, '18.00', 'MD',
             '2025-10-01T00:00:00+00:00', 'batch1', '2025-10-01T00:00:00+00:00',
             'workers.parquet', 'batch1', 'abc', '2025-10-01T00:00:00+00:00')
            """,
            [worker_id, EMP_MD],
        )
    connection.execute(
        """
        insert into raw.payroll_runs values
        (?, ?, '2025-10-04', '2025-10-17', '2025-10-19',
         '2025-10-19T00:00:00+00:00', 'batch1', '2025-10-19T00:00:00+00:00',
         'payroll_runs.parquet', 'batch1', 'abc', '2025-10-19T00:00:00+00:00')
        """,
        [RUN_A, EMP_MD],
    )
    connection.execute(
        """
        insert into raw.payroll_lines values
        (?, ?, ?, ?, '640.00', '40.00', '600.00',
         '2025-10-19T00:00:00+00:00', 'batch1', '2025-10-19T00:00:00+00:00',
         'payroll_lines.parquet', 'batch1', 'abc', '2025-10-19T00:00:00+00:00')
        """,
        [LINE_A, RUN_A, WORKER_MD, EMP_MD],
    )
    connection.execute(
        """
        insert into raw.payroll_lines values
        (?, ?, ?, ?, '500.00', '-5.00', '505.00',
         '2025-10-19T00:00:00+00:00', 'batch1', '2025-10-19T00:00:00+00:00',
         'payroll_lines.parquet', 'batch1', 'abc', '2025-10-19T00:00:00+00:00')
        """,
        [LINE_B, RUN_A, WORKER_MD_B, EMP_MD],
    )


def _insert_transfer(
    connection: duckdb.DuckDBPyConnection,
    transfer_id: str,
    worker_id: str,
    amount: str,
    fee: str,
    status: str,
    updated_at: str,
    transfer_ts: str = "2025-10-10T18:00:00+00:00",
) -> None:
    connection.execute(
        """
        insert into raw.transfers values
        (?, ?, ?, ?, ?, ?, ?, ?, 'batch1', ?, 'transfers.parquet', 'batch1',
         'abc', ?)
        """,
        [
            transfer_id,
            worker_id,
            EMP_MD,
            transfer_ts,
            amount,
            fee,
            status,
            updated_at,
            updated_at,
            updated_at,
        ],
    )


def _insert_settlement(
    connection: duckdb.DuckDBPyConnection,
    transfer_id: str,
    worker_id: str,
    amount: str,
    version: str,
    fee: str = "2.99",
) -> None:
    file_name = SETTLEMENT_FILE.format(version=version)
    connection.execute(
        """
        insert into raw.settlement_files values
        (?, ?, ?, '2025-10-10T18:00:00+00:00', ?, ?, 'settled',
         ?, ?, 'abc', '2025-10-18T00:00:00+00:00')
        """,
        [transfer_id, worker_id, EMP_MD, amount, fee, file_name, version],
    )


def _load_fixture(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    include_v2: bool = True,
    reverse_transfer: bool = False,
) -> Path:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
    _insert_base_raw(connection)
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2025-10-10T18:00:00+00:00",
    )
    _insert_transfer(
        connection,
        TRANSFER_B,
        WORKER_MD,
        "30.00",
        "0.00",
        "settled",
        "2025-10-12T18:00:00+00:00",
        transfer_ts="2025-10-12T18:00:00+00:00",
    )
    _insert_transfer(
        connection,
        TRANSFER_C,
        WORKER_MD_B,
        "80.00",
        "2.99",
        "settled",
        "2025-10-11T18:00:00+00:00",
        transfer_ts="2025-10-11T18:00:00+00:00",
    )
    # v1 omits TRANSFER_B and shorts TRANSFER_A.
    _insert_settlement(connection, TRANSFER_A, WORKER_MD, "45.00", "v1")
    _insert_settlement(connection, TRANSFER_C, WORKER_MD_B, "80.00", "v1")
    if include_v2:
        _insert_settlement(connection, TRANSFER_A, WORKER_MD, "50.00", "v2")
        _insert_settlement(connection, TRANSFER_B, WORKER_MD, "30.00", "v2", fee="0.00")
        _insert_settlement(connection, TRANSFER_C, WORKER_MD_B, "80.00", "v2")
    if reverse_transfer:
        connection.execute("delete from raw.transfers where transfer_id = ?", [TRANSFER_C])
        _insert_transfer(
            connection,
            TRANSFER_C,
            WORKER_MD_B,
            "80.00",
            "2.99",
            "reversed",
            "2025-10-20T00:00:00+00:00",
            transfer_ts="2025-10-11T18:00:00+00:00",
        )
    connection.close()
    return config.duckdb_path


def test_phase4_models_declare_grain() -> None:
    roots = [
        TRANSFORM / "models" / "marts",
        TRANSFORM / "models" / "intermediate",
        TRANSFORM / "models" / "reports",
    ]
    for root in roots:
        for path in sorted(root.glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            assert 'description: "One row = one ' in text or "One row = one " in text
            assert "unique_combination_of_columns" in text or "unique" in text


def test_negative_and_short_deductions_are_retained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    amounts = [
        float(row[0])
        for row in connection.execute(
            "select deduction_amount_usd from marts.fct_payroll_deductions "
            "order by deduction_amount_usd"
        ).fetchall()
    ]
    sources = {
        row[0]
        for row in connection.execute(
            "select deduction_source from marts.fct_payroll_deductions"
        ).fetchall()
    }
    connection.close()
    assert amounts[0] == -5.00
    assert 40.00 in amounts
    assert sources == {"planned_fallback"}


def test_reconciliation_warns_on_earlier_version_and_balances_latest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    rows = connection.execute(
        """
        select file_version, difference_usd, is_latest_file_version, reconciliation_status
        from marts.mart_reconciliation
        order by file_version
        """
    ).fetchall()
    breaks = connection.execute(
        """
        select transfer_id, file_version, break_reason
        from marts.mart_reconciliation_breaks
        order by file_version, transfer_id
        """
    ).fetchall()
    connection.close()
    by_version = {row[0]: row for row in rows}
    assert float(by_version["v1"][1]) != 0
    assert by_version["v1"][2] is False
    assert float(by_version["v2"][1]) == 0
    assert by_version["v2"][2] is True
    assert by_version["v2"][3] == "balanced"
    reasons = {(row[0], row[1], row[2]) for row in breaks}
    assert (TRANSFER_A, "v1", "short_settlement") in reasons
    assert (TRANSFER_B, "v1", "missing_settlement") in reasons
    assert not any(row[1] == "v2" for row in breaks)

    warn = _run_dbt(
        ["test", "--select", "assert_earlier_reconciliation_difference_warns"],
        duckdb_path,
    )
    assert warn.returncode == 0, warn.stdout + warn.stderr
    error = _run_dbt(
        ["test", "--select", "assert_latest_reconciliation_difference_is_zero"],
        duckdb_path,
    )
    assert error.returncode == 0, error.stdout + error.stderr


def test_latest_only_defective_settlement_fails_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch, include_v2=False)
    _ensure_path()
    deps = _run_dbt(["deps"], duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    _run_dbt(["seed"], duckdb_path)
    build = _run_dbt(["build", "--select", "intermediate marts reports"], duckdb_path)
    combined = build.stdout + build.stderr
    assert build.returncode != 0, combined
    assert "assert_latest_reconciliation_difference_is_zero" in combined


def test_incremental_reversal_merges_existing_transfer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path))
    before = connection.execute(
        "select count(*) from marts.fct_ewa_transfers where transfer_id = ?",
        [TRANSFER_C],
    ).fetchone()[0]
    connection.execute("delete from raw.transfers where transfer_id = ?", [TRANSFER_C])
    _insert_transfer(
        connection,
        TRANSFER_C,
        WORKER_MD_B,
        "80.00",
        "2.99",
        "reversed",
        "2025-10-20T00:00:00+00:00",
        transfer_ts="2025-10-11T18:00:00+00:00",
    )
    connection.close()
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    incremental = _run_dbt(["run", "--select", "fct_ewa_transfers"], duckdb_path)
    assert incremental.returncode == 0, incremental.stdout + incremental.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    rows = connection.execute(
        "select status, count(*) from marts.fct_ewa_transfers "
        "where transfer_id = ? group by status",
        [TRANSFER_C],
    ).fetchall()
    ledger = connection.execute(
        "select ledger_status from intermediate.int_ewa__ledger where transfer_id = ?",
        [TRANSFER_C],
    ).fetchone()
    connection.close()
    assert before == 1
    assert rows == [("reversed", 1)]
    # Ledger is a table; rebuild it to observe the merged reversal.
    rebuilt = _run_dbt(["run", "--select", "int_ewa__ledger"], duckdb_path)
    assert rebuilt.returncode == 0, rebuilt.stdout + rebuilt.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    ledger = connection.execute(
        "select ledger_status from intermediate.int_ewa__ledger where transfer_id = ?",
        [TRANSFER_C],
    ).fetchone()
    connection.close()
    assert ledger[0] == "reversed"


def test_empty_warehouse_builds_money_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    _ensure_path()
    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(["build"], config.duckdb_path)
    combined = build.stdout + build.stderr
    assert build.returncode == 0, combined
    assert "DeprecationsSummary" not in combined
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    report_rows = connection.execute("select count(*) from reports.rpt_md_ewa_annual").fetchone()[0]
    tieout_failed = connection.execute(
        "select count(*) from reports.rpt_md_tieout where not passed"
    ).fetchone()[0]
    connection.close()
    assert report_rows == 11
    assert tieout_failed == 0
