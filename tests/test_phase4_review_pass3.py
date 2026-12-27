"""Regression tests for settlement corrections that remove or move lines."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import _run_dbt
from tests.test_phase4_money_models import (
    EMP_MD,
    LINE_B,
    TRANSFER_A,
    TRANSFER_B,
    TRANSFER_C,
    WORKER_MD,
    WORKER_MD_B,
    _build,
    _ensure_path,
    _load_fixture,
)
from tests.test_phase4_review_pass2 import RUN_NEXT, TRANSFER_PHANTOM, _insert_settlement_file

RUN_A = "pay_aaaaaaaaaaaaaaaaaaaaaaaa"


def _insert_loaded_file(
    connection: duckdb.DuckDBPyConnection,
    logical_name: str,
    version: str,
) -> None:
    file_name = f"raw/files/settlement/harbor/{logical_name}/{version}/{logical_name}"
    connection.execute(
        """
        insert into raw.loaded_files values
        ('settlement_files', ?, ?, 'abc', '2025-10-18T00:00:00+00:00')
        """,
        [file_name, version],
    )


def test_removed_stray_out_of_period_line_clears_on_v2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    _insert_settlement_file(
        connection,
        TRANSFER_PHANTOM,
        WORKER_MD,
        "999.00",
        "v1",
        "settlement_2025-10-17.csv",
        "2026-03-01T18:00:00+00:00",
    )
    _insert_loaded_file(connection, "settlement_2025-10-17.csv", "v1")
    _insert_loaded_file(connection, "settlement_2025-10-17.csv", "v2")
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    latest_unmapped = connection.execute(
        """
        select reconciliation_status, difference_usd, settled_usd
        from marts.mart_reconciliation
        where pay_period_id = 'unmapped' and is_latest_file_version
        """
    ).fetchone()
    earlier_unmapped = connection.execute(
        """
        select reconciliation_status, difference_usd
        from marts.mart_reconciliation
        where pay_period_id = 'unmapped' and not is_latest_file_version
        """
    ).fetchone()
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
    connection.close()
    assert latest_unmapped is not None
    assert latest_unmapped[0] == "balanced"
    assert float(latest_unmapped[1]) == 0
    assert float(latest_unmapped[2]) == 0
    assert earlier_unmapped[0] == "outside_pay_period"
    assert float(earlier_unmapped[1]) != 0
    assert latest_breaks == 0
    warn = _run_dbt(
        ["test", "--select", "assert_earlier_reconciliation_difference_warns"],
        duckdb_path,
    )
    assert warn.returncode == 0, warn.stdout + warn.stderr


def test_moved_misdated_line_is_counted_once(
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
    connection.execute("delete from raw.settlement_files")
    for version, transfer_b_ts in (
        ("v1", "2025-10-20T18:00:00+00:00"),
        ("v2", "2025-10-12T18:00:00+00:00"),
    ):
        _insert_settlement_file(
            connection,
            TRANSFER_A,
            WORKER_MD,
            "50.00",
            version,
            "settlement_2025-10-17.csv",
            "2025-10-10T18:00:00+00:00",
        )
        _insert_settlement_file(
            connection,
            TRANSFER_B,
            WORKER_MD,
            "30.00",
            version,
            "settlement_2025-10-17.csv",
            transfer_b_ts,
            fee="0.00",
        )
        _insert_settlement_file(
            connection,
            TRANSFER_C,
            WORKER_MD_B,
            "80.00",
            version,
            "settlement_2025-10-17.csv",
            "2025-10-11T18:00:00+00:00",
        )
        _insert_loaded_file(connection, "settlement_2025-10-17.csv", version)
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    settled = connection.execute(
        """
        select settled_amount_usd
        from intermediate.int_ewa__ledger
        where transfer_id = ?
        """,
        [TRANSFER_B],
    ).fetchone()[0]
    latest = connection.execute(
        """
        select pay_period_id, difference_usd, reconciliation_status
        from marts.mart_reconciliation
        where is_latest_file_version
        order by pay_period_id
        """
    ).fetchall()
    tieout_failed = connection.execute(
        "select count(*) from reports.rpt_md_tieout where not passed"
    ).fetchone()[0]
    connection.close()
    assert float(settled) == 30.0
    assert latest
    assert all(float(row[1]) == 0 and row[2] == "balanced" for row in latest)
    assert tieout_failed == 0


def test_period_emptied_in_v2_still_breaks_latest_recon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute("delete from raw.settlement_files where _file_version = 'v2'")
    _insert_loaded_file(connection, "settlement_2025-10-17.csv", "v1")
    _insert_loaded_file(connection, "settlement_2025-10-17.csv", "v2")
    connection.close()
    _ensure_path()
    deps = _run_dbt(["deps"], duckdb_path)
    assert deps.returncode == 0, deps.stdout + deps.stderr
    build = _run_dbt(["build"], duckdb_path)
    combined = build.stdout + build.stderr
    assert build.returncode != 0, combined
    assert "assert_latest_reconciliation_difference_is_zero" in combined
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    latest = connection.execute(
        """
        select reconciliation_status, difference_usd, settled_usd, transfers_paid_usd
        from marts.mart_reconciliation
        where pay_period_id = ? and is_latest_file_version
        """,
        [RUN_A],
    ).fetchone()
    connection.close()
    assert latest is not None
    assert latest[0] == "break"
    assert float(latest[2]) == 0
    assert float(latest[1]) == float(latest[3])
    assert float(latest[3]) != 0
