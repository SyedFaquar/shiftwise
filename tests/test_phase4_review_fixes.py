"""Regression tests for the Phase 4 pre-merge review findings."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import TRANSFORM, _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import (
    EMP_MD,
    LINE_A,
    LINE_B,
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
from shiftwise_pipeline.storage import LocalStorage

TRANSFER_UNKNOWN = "xfr_dddddddddddddddddddddddd"
RUN_OPEN = "pay_bbbbbbbbbbbbbbbbbbbbbbbb"


def _rebuild_after_raw_change(duckdb_path: Path) -> None:
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    dims = _run_dbt(["run", "--select", "dim_employer dim_pay_period dim_date"], duckdb_path)
    assert dims.returncode == 0, dims.stdout + dims.stderr
    facts = _run_dbt(
        ["run", "--select", "fct_ewa_transfers fct_payroll_deductions fct_settlements"],
        duckdb_path,
    )
    assert facts.returncode == 0, facts.stdout + facts.stderr


def test_late_reversal_older_than_watermark_updates_fact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path))
    max_updated = connection.execute(
        "select max(updated_at) from marts.fct_ewa_transfers"
    ).fetchone()[0]
    connection.execute("delete from raw.transfers where transfer_id = ?", [TRANSFER_C])
    # TRANSFER_B holds the watermark at 2025-10-12. Stamp the reversal earlier.
    _insert_transfer(
        connection,
        TRANSFER_C,
        WORKER_MD_B,
        "80.00",
        "2.99",
        "reversed",
        "2025-10-11T19:00:00+00:00",
        transfer_ts="2025-10-11T18:00:00+00:00",
    )
    connection.close()
    _rebuild_after_raw_change(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    status = connection.execute(
        "select status from marts.fct_ewa_transfers where transfer_id = ?",
        [TRANSFER_C],
    ).fetchone()[0]
    connection.close()
    assert str(max_updated) > "2025-10-11"
    assert status == "reversed"


def test_late_payroll_run_populates_pay_period_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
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
    connection.execute(
        """
        insert into raw.workers values
        (?, ?, '2024-03-15', null, '18.00', 'MD',
         '2025-10-01T00:00:00+00:00', 'batch1', '2025-10-01T00:00:00+00:00',
         'workers.parquet', 'batch1', 'abc', '2025-10-01T00:00:00+00:00')
        """,
        [WORKER_MD, EMP_MD],
    )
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
    # No settlement file yet, so Maryland settlement tie-out is out of scope
    # for this incremental pay-period assignment check.
    first = _run_dbt(
        [
            "build",
            "--exclude",
            "rpt_md_tieout",
            "--vars",
            "{as_of: 2025-10-12, reconciliation_as_of: 2025-10-12}",
        ],
        config.duckdb_path,
    )
    assert first.returncode == 0, first.stdout + first.stderr
    connection = duckdb.connect(str(config.duckdb_path))
    before = connection.execute(
        "select pay_period_id from marts.fct_ewa_transfers where transfer_id = ?",
        [TRANSFER_A],
    ).fetchone()[0]
    connection.execute(
        """
        insert into raw.payroll_runs values
        (?, ?, '2025-10-04', '2025-10-17', '2025-10-19',
         '2025-10-19T00:00:00+00:00', 'batch1', '2025-10-19T00:00:00+00:00',
         'payroll_runs.parquet', 'batch1', 'abc', '2025-10-19T00:00:00+00:00')
        """,
        [RUN_A, EMP_MD],
    )
    connection.close()
    _rebuild_after_raw_change(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    after = connection.execute(
        "select pay_period_id from marts.fct_ewa_transfers where transfer_id = ?",
        [TRANSFER_A],
    ).fetchone()[0]
    connection.close()
    assert before is None
    assert after == RUN_A


def test_past_due_missing_settlement_file_fails_latest_recon(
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
    connection.close()
    _ensure_path()
    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(["build"], config.duckdb_path)
    combined = build.stdout + build.stderr
    assert build.returncode != 0, combined
    assert "assert_latest_reconciliation_difference_is_zero" in combined
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    status = connection.execute(
        "select reconciliation_status, difference_usd from marts.mart_reconciliation"
    ).fetchone()
    breaks = connection.execute(
        "select break_reason from marts.mart_reconciliation_breaks"
    ).fetchall()
    connection.close()
    assert status[0] == "missing_settlement_file"
    assert float(status[1]) == 50.0
    assert ("missing_settlement_file",) in breaks


def test_open_pay_period_without_settlement_does_not_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
    _insert_base_raw(connection)
    connection.execute("delete from raw.payroll_runs")
    connection.execute(
        """
        insert into raw.payroll_runs values
        (?, ?, '2026-06-20', '2026-07-03', '2026-07-05',
         '2026-07-05T00:00:00+00:00', 'batch1', '2026-07-05T00:00:00+00:00',
         'payroll_runs.parquet', 'batch1', 'abc', '2026-07-05T00:00:00+00:00')
        """,
        [RUN_OPEN, EMP_MD],
    )
    connection.execute("delete from raw.payroll_lines")
    connection.execute(
        """
        insert into raw.payroll_lines values
        (?, ?, ?, ?, '640.00', '50.00', '590.00',
         '2026-07-05T00:00:00+00:00', 'batch1', '2026-07-05T00:00:00+00:00',
         'payroll_lines.parquet', 'batch1', 'abc', '2026-07-05T00:00:00+00:00')
        """,
        [LINE_A, RUN_OPEN, WORKER_MD, EMP_MD],
    )
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2026-06-25T18:00:00+00:00",
        transfer_ts="2026-06-25T18:00:00+00:00",
    )
    connection.close()
    _build(
        config.duckdb_path,
        extra_args=["--vars", "{as_of: 2026-07-01, reconciliation_as_of: 2026-07-01}"],
    )
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    recon_rows = connection.execute("select count(*) from marts.mart_reconciliation").fetchone()[0]
    connection.close()
    assert recon_rows == 0


def test_unknown_and_reversed_settlement_lines_create_breaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path))
    _insert_settlement(connection, TRANSFER_UNKNOWN, WORKER_MD, "10.00", "v2")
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
    rebuilt = _run_dbt(
        ["run", "--select", "marts intermediate reports"],
        duckdb_path,
    )
    assert rebuilt.returncode == 0, rebuilt.stdout + rebuilt.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    reasons = {
        (row[0], row[1])
        for row in connection.execute(
            "select transfer_id, break_reason from marts.mart_reconciliation_breaks "
            "where file_version = 'v2'"
        ).fetchall()
    }
    tieout = connection.execute(
        "select check_name, passed from reports.rpt_md_tieout order by check_name"
    ).fetchall()
    connection.close()
    assert (TRANSFER_UNKNOWN, "unknown_transfer") in reasons
    assert (TRANSFER_C, "reversed_still_settled") in reasons
    tieout_map = {row[0]: row[1] for row in tieout}
    assert tieout_map["report_transactions_vs_facts"]
    assert tieout_map["reversed_settlement_lines_are_flagged"]
    latest = _run_dbt(
        ["test", "--select", "assert_latest_reconciliation_difference_is_zero"],
        duckdb_path,
    )
    assert latest.returncode != 0, latest.stdout + latest.stderr


def test_as_of_keeps_transfer_reversed_after_as_of(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path))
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
    _rebuild_after_raw_change(duckdb_path)
    earlier = _run_dbt(
        [
            "run",
            "--select",
            "int_ewa__ledger rpt_md_ewa_annual rpt_md_tieout",
            "--vars",
            "{as_of: 2025-10-15}",
        ],
        duckdb_path,
    )
    assert earlier.returncode == 0, earlier.stdout + earlier.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    before_reversal = float(
        connection.execute(
            "select metric_value from reports.rpt_md_ewa_annual where report_field = 'transactions'"
        ).fetchone()[0]
    )
    connection.close()
    later = _run_dbt(
        [
            "run",
            "--select",
            "rpt_md_ewa_annual rpt_md_tieout",
            "--vars",
            "{as_of: 2025-10-20}",
        ],
        duckdb_path,
    )
    assert later.returncode == 0, later.stdout + later.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    on_reversal = float(
        connection.execute(
            "select metric_value from reports.rpt_md_ewa_annual where report_field = 'transactions'"
        ).fetchone()[0]
    )
    connection.close()
    assert before_reversal == 3
    assert on_reversal == 2


def test_balance_sum_guard_catches_aliased_and_running_sums() -> None:
    from tests.balance_sum_guard import find_balance_sums

    assert find_balance_sums("select sum(recon.still_owed_usd) from marts.mart_reconciliation")
    assert find_balance_sums("select sum(running_balance) from somewhere")
    assert find_balance_sums("select sum(distinct outstanding_balance_usd) from t")
    wrapped = "select sum(coalesce(still_owed_usd, 0)) from marts.mart_reconciliation"
    assert find_balance_sums(wrapped)
    nested = "select sum(round(still_owed_usd, 2) + still_owed_usd) from marts.mart_reconciliation"
    assert find_balance_sums(nested)
    models = list((TRANSFORM / "models" / "marts").glob("*.sql"))
    models.extend((TRANSFORM / "models" / "reports").glob("*.sql"))
    offenders = [
        path.name for path in models if find_balance_sums(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_two_settlement_files_for_same_period_do_not_false_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute("delete from raw.settlement_files")
    connection.execute(
        """
        insert into raw.settlement_files values
        (?, ?, ?, '2025-10-10T18:00:00+00:00', '50.00', '2.99', 'settled',
         'raw/files/settlement/harbor/week_a.csv/v1/week_a.csv', 'v1', 'abc',
         '2025-10-18T00:00:00+00:00')
        """,
        [TRANSFER_A, WORKER_MD, EMP_MD],
    )
    connection.execute(
        """
        insert into raw.settlement_files values
        (?, ?, ?, '2025-10-12T18:00:00+00:00', '30.00', '0.00', 'settled',
         'raw/files/settlement/harbor/week_b.csv/v1/week_b.csv', 'v1', 'abc',
         '2025-10-18T00:00:00+00:00')
        """,
        [TRANSFER_B, WORKER_MD, EMP_MD],
    )
    connection.execute(
        """
        insert into raw.settlement_files values
        (?, ?, ?, '2025-10-11T18:00:00+00:00', '80.00', '2.99', 'settled',
         'raw/files/settlement/harbor/week_b.csv/v1/week_b.csv', 'v1', 'abc',
         '2025-10-18T00:00:00+00:00')
        """,
        [TRANSFER_C, WORKER_MD_B, EMP_MD],
    )
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    rows = connection.execute(
        """
        select file_version, difference_usd, reconciliation_status, is_latest_file_version
        from marts.mart_reconciliation
        """
    ).fetchall()
    connection.close()
    assert len(rows) == 1
    assert float(rows[0][1]) == 0
    assert rows[0][2] == "balanced"
    assert rows[0][3] is True


def _insert_deduction_file(
    connection: duckdb.DuckDBPyConnection,
    payroll_line_id: str,
    worker_id: str,
    amount: str,
    version: str,
) -> None:
    connection.execute(
        """
        insert into raw.payroll_deductions values
        (?, ?, ?, ?, '640.00', ?, '600.00',
         ?, ?, 'abc', '2025-10-19T00:00:00+00:00')
        """,
        [
            payroll_line_id,
            RUN_A,
            worker_id,
            EMP_MD,
            amount,
            f"raw/files/payroll_deductions/harbor/2025-10.csv/{version}/2025-10.csv",
            version,
        ],
    )


def test_deduction_line_removed_in_v2_is_not_backfilled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    _insert_deduction_file(connection, LINE_A, WORKER_MD, "40.00", "v1")
    _insert_deduction_file(connection, LINE_B, WORKER_MD_B, "-5.00", "v1")
    _insert_deduction_file(connection, LINE_A, WORKER_MD, "40.00", "v2")
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    rows = connection.execute(
        """
        select payroll_line_id, deduction_source
        from marts.fct_payroll_deductions
        order by payroll_line_id
        """
    ).fetchall()
    connection.close()
    assert rows == [(LINE_A, "actual_file")]


def test_ledger_unmatched_short_and_pre_payroll_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    statuses = {
        row[0]: row[1]
        for row in connection.execute(
            "select transfer_id, ledger_status from intermediate.int_ewa__ledger"
        ).fetchall()
    }
    connection.close()
    # Settlement matches, but WORKER_MD deductions are short of 80 paid.
    assert statuses[TRANSFER_A] == "short"
    assert statuses[TRANSFER_B] == "short"

    unmatched_path = tmp_path / "unmatched"
    unmatched_path.mkdir()
    config = _config(unmatched_path, monkeypatch)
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
    _insert_settlement(connection, TRANSFER_A, WORKER_MD, "40.00", "v1")
    connection.close()
    _ensure_path()
    deps = _run_dbt(["deps"], config.duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    _run_dbt(["build", "--select", "staging"], config.duckdb_path)
    _run_dbt(["seed"], config.duckdb_path)
    built = _run_dbt(
        ["run", "--select", "marts intermediate"],
        config.duckdb_path,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    short_status = connection.execute(
        "select ledger_status from intermediate.int_ewa__ledger where transfer_id = ?",
        [TRANSFER_A],
    ).fetchone()[0]
    connection.close()
    assert short_status == "short"

    pre_payroll = tmp_path / "pre_payroll"
    pre_payroll.mkdir()
    config = _config(pre_payroll, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    connection = duckdb.connect(str(config.duckdb_path))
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
    connection.execute(
        """
        insert into raw.workers values
        (?, ?, '2024-03-15', null, '18.00', 'MD',
         '2025-10-01T00:00:00+00:00', 'batch1', '2025-10-01T00:00:00+00:00',
         'workers.parquet', 'batch1', 'abc', '2025-10-01T00:00:00+00:00')
        """,
        [WORKER_MD, EMP_MD],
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
    _insert_transfer(
        connection,
        TRANSFER_A,
        WORKER_MD,
        "50.00",
        "2.99",
        "settled",
        "2025-10-10T18:00:00+00:00",
    )
    _insert_settlement(connection, TRANSFER_A, WORKER_MD, "50.00", "v1")
    connection.close()
    _run_dbt(["build", "--select", "staging"], config.duckdb_path)
    built = _run_dbt(["run", "--select", "marts intermediate"], config.duckdb_path)
    assert built.returncode == 0, built.stdout + built.stderr
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    pre_status = connection.execute(
        "select ledger_status from intermediate.int_ewa__ledger where transfer_id = ?",
        [TRANSFER_A],
    ).fetchone()[0]
    connection.close()
    assert pre_status == "settled"

    unmatched = tmp_path / "no_settlement_open"
    unmatched.mkdir()
    config = _config(unmatched, monkeypatch)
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
    connection.close()
    _run_dbt(["build", "--select", "staging"], config.duckdb_path)
    built = _run_dbt(["run", "--select", "marts intermediate"], config.duckdb_path)
    assert built.returncode == 0, built.stdout + built.stderr
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    unmatched_status = connection.execute(
        "select ledger_status from intermediate.int_ewa__ledger where transfer_id = ?",
        [TRANSFER_A],
    ).fetchone()[0]
    connection.close()
    assert unmatched_status == "unmatched"
