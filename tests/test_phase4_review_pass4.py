"""Regression tests for open periods, unassigned transfers, and reversals."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import (
    EMP_MD,
    RUN_A,
    TRANSFER_A,
    TRANSFER_B,
    TRANSFER_C,
    WORKER_MD,
    WORKER_MD_B,
    _build,
    _ensure_path,
    _insert_base_raw,
    _insert_settlement,
    _insert_transfer,
    _load_fixture,
)

from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.publish_landing import publish_simulated_landing
from shiftwise_pipeline.storage import LocalStorage

RUN_NEXT = "pay_cccccccccccccccccccccccc"


def test_reversed_transfer_owes_zero(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch, reverse_transfer=True)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute("delete from raw.settlement_files where transfer_id = ?", [TRANSFER_C])
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    still_owed = connection.execute(
        """
        select still_owed_usd, ledger_status
        from intermediate.int_ewa__ledger
        where transfer_id = ?
        """,
        [TRANSFER_C],
    ).fetchone()
    connection.close()
    assert still_owed[1] == "reversed"
    assert float(still_owed[0]) == 0


def test_half_finished_pay_period_stays_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
    _insert_settlement(connection, TRANSFER_A, WORKER_MD, "50.00", "v1")
    connection.close()
    _build(
        config.duckdb_path,
        extra_args=["--vars", "{as_of: 2025-10-20, reconciliation_as_of: 2025-10-20}"],
    )
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    status = connection.execute(
        """
        select reconciliation_status, difference_usd
        from marts.mart_reconciliation
        where pay_period_id = ? and is_latest_file_version
        """,
        [RUN_A],
    ).fetchone()
    tieout_failed = connection.execute(
        "select count(*) from reports.rpt_md_tieout where not passed"
    ).fetchone()[0]
    connection.close()
    assert status[0] == "pending"
    assert float(status[1]) == 30.0
    assert tieout_failed == 0


def test_settled_transfer_without_payroll_run_is_not_outside_period(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
    _insert_base_raw(connection)
    connection.execute("delete from raw.payroll_runs")
    connection.execute("delete from raw.payroll_lines")
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2026-12-24T18:00:00+00:00",
        transfer_ts="2026-12-24T18:00:00+00:00",
    )
    _insert_settlement(connection, TRANSFER_A, WORKER_MD, "50.00", "v1")
    connection.close()
    _build(
        config.duckdb_path,
        extra_args=["--vars", "{as_of: 2026-12-26, reconciliation_as_of: 2026-12-26}"],
    )
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    statuses = {
        row[0]
        for row in connection.execute(
            "select reconciliation_status from marts.mart_reconciliation"
        ).fetchall()
    }
    connection.close()
    assert "outside_pay_period" not in statuses
    assert statuses <= {"balanced", "pending"}


def test_settled_unassigned_transfer_waits_unassigned_grace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
    _insert_base_raw(connection)
    connection.execute("delete from raw.payroll_runs")
    connection.execute("delete from raw.payroll_lines")
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2026-01-01T18:00:00+00:00",
        transfer_ts="2026-01-01T18:00:00+00:00",
    )
    _insert_settlement(connection, TRANSFER_A, WORKER_MD, "50.00", "v1")
    connection.close()

    for as_of, expect_break in (
        ("2026-01-02", False),
        ("2026-01-06", False),
        ("2026-02-10", True),
    ):
        extra = ["--vars", f"{{as_of: {as_of}, reconciliation_as_of: {as_of}}}"]
        if expect_break:
            _ensure_path()
            deps = _run_dbt(["deps"], config.duckdb_path)
            assert deps.returncode == 0, deps.stdout + deps.stderr
            build = _run_dbt(["build", *extra], config.duckdb_path)
            combined = build.stdout + build.stderr
            assert build.returncode != 0, combined
            assert "assert_latest_reconciliation_difference_is_zero" in combined
        else:
            _build(config.duckdb_path, extra_args=extra)
        connection = duckdb.connect(str(config.duckdb_path), read_only=True)
        status = connection.execute(
            """
            select reconciliation_status
            from marts.mart_reconciliation
            where pay_period_id = 'unassigned' and is_latest_file_version
            """
        ).fetchone()
        breaks = connection.execute(
            """
            select break_reason
            from marts.mart_reconciliation_breaks
            where pay_period_id = 'unassigned'
            """
        ).fetchall()
        connection.close()
        if expect_break:
            assert status[0] == "break"
            assert breaks == [("missing_pay_period",)]
        else:
            assert status[0] == "balanced"
            assert breaks == []


def test_old_reversed_unassigned_transfer_does_not_age_new_transfer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
    _insert_base_raw(connection)
    connection.execute("delete from raw.payroll_runs")
    connection.execute("delete from raw.payroll_lines")
    _insert_transfer(
        connection,
        TRANSFER_C,
        WORKER_MD_B,
        "80.00",
        "2.99",
        "reversed",
        "2025-10-11T18:00:00+00:00",
        transfer_ts="2025-10-11T18:00:00+00:00",
    )
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2026-01-01T18:00:00+00:00",
        transfer_ts="2026-01-01T18:00:00+00:00",
    )
    _insert_settlement(connection, TRANSFER_A, WORKER_MD, "50.00", "v1")
    connection.close()
    _build(
        config.duckdb_path,
        extra_args=["--vars", "{as_of: 2026-01-02, reconciliation_as_of: 2026-01-02}"],
    )
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    status = connection.execute(
        """
        select reconciliation_status
        from marts.mart_reconciliation
        where pay_period_id = 'unassigned' and is_latest_file_version
        """
    ).fetchone()
    break_count = connection.execute(
        "select count(*) from marts.mart_reconciliation_breaks"
    ).fetchone()[0]
    connection.close()
    assert status[0] == "balanced"
    assert break_count == 0


def test_unassigned_transfer_breaks_after_grace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
    _insert_base_raw(connection)
    connection.execute("delete from raw.payroll_runs")
    connection.execute("delete from raw.payroll_lines")
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2025-10-10T18:00:00+00:00",
    )
    connection.close()
    _ensure_path()
    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(
        ["build", "--vars", "{as_of: 2026-12-26, reconciliation_as_of: 2026-12-26}"],
        config.duckdb_path,
    )
    combined = build.stdout + build.stderr
    assert build.returncode != 0, combined
    assert "assert_latest_reconciliation_difference_is_zero" in combined
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    recon = connection.execute(
        """
        select pay_period_id, reconciliation_status, difference_usd
        from marts.mart_reconciliation
        """
    ).fetchall()
    breaks = connection.execute(
        "select pay_period_id, break_reason from marts.mart_reconciliation_breaks"
    ).fetchall()
    connection.close()
    assert recon
    assert recon[0][0] == "unassigned"
    assert recon[0][1] == "break"
    assert float(recon[0][2]) == 50.0
    assert ("unassigned", "missing_pay_period") in breaks


def test_corrected_payroll_dates_update_existing_transfer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path))
    before = connection.execute(
        "select pay_period_id from marts.fct_ewa_transfers where transfer_id = ?",
        [TRANSFER_B],
    ).fetchone()[0]
    connection.execute(
        """
        update raw.payroll_runs
        set period_end = '2025-10-11'
        where payroll_run_id = ?
        """,
        [RUN_A],
    )
    connection.execute(
        """
        insert into raw.payroll_runs values
        (?, ?, '2025-10-12', '2025-10-25', '2025-10-27',
         '2025-10-27T00:00:00+00:00', 'batch1', '2025-10-27T00:00:00+00:00',
         'payroll_runs.parquet', 'batch1', 'abc', '2025-10-27T00:00:00+00:00')
        """,
        [RUN_NEXT, EMP_MD],
    )
    connection.close()
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    dims = _run_dbt(["run", "--select", "dim_pay_period"], duckdb_path)
    assert dims.returncode == 0, dims.stdout + dims.stderr
    facts = _run_dbt(["run", "--select", "fct_ewa_transfers"], duckdb_path)
    assert facts.returncode == 0, facts.stdout + facts.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    after = connection.execute(
        "select pay_period_id from marts.fct_ewa_transfers where transfer_id = ?",
        [TRANSFER_B],
    ).fetchone()[0]
    connection.close()
    assert before == RUN_A
    assert after == RUN_NEXT


def test_reversed_break_difference_matches_settled_amount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch, reverse_transfer=True)
    connection = duckdb.connect(str(duckdb_path))
    _insert_settlement(connection, TRANSFER_C, WORKER_MD_B, "80.00", "v2")
    connection.close()
    _ensure_path()
    build = _run_dbt(["build"], duckdb_path)
    assert build.returncode != 0, build.stdout + build.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    difference = connection.execute(
        """
        select difference_usd
        from marts.mart_reconciliation_breaks
        where transfer_id = ? and break_reason = 'reversed_still_settled'
        order by file_version desc
        """,
        [TRANSFER_C],
    ).fetchone()
    connection.close()
    assert difference is not None
    assert float(difference[0]) == -80.0


def test_publish_landing_copies_clean_simulator_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    source = tmp_path / "sim" / "landing_clean" / "settlement" / EMP_MD
    source.mkdir(parents=True)
    (source / "settlement_2025-10-17.csv").write_text(
        "transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status\n",
        encoding="utf-8",
    )
    copied = publish_simulated_landing(storage, tmp_path / "sim")
    assert copied["settlement"] == 1
    landed = storage.read_bytes(f"landing/settlement/{EMP_MD}/settlement_2025-10-17.csv")
    assert landed.startswith(b"transfer_id")
