"""Maryland annual report, as_of reproducibility, and tie-out checks."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import _run_dbt
from tests.test_phase4_money_models import _build, _load_fixture


def _metric(connection: duckdb.DuckDBPyConnection, field: str) -> float:
    value = connection.execute(
        "select metric_value from reports.rpt_md_ewa_annual where report_field = ?",
        [field],
    ).fetchone()
    assert value is not None
    return float(value[0])


def test_md_report_computes_required_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    fields = {
        row[0]
        for row in connection.execute(
            "select report_field from reports.rpt_md_ewa_annual"
        ).fetchall()
    }
    consumers = _metric(connection, "consumers_served")
    transactions = _metric(connection, "transactions")
    repeat_consumers = _metric(connection, "repeat_consumers")
    average = _metric(connection, "avg_transactions_per_consumer")
    fees = _metric(connection, "total_fees")
    no_cost = _metric(connection, "no_cost_option_share")
    under_count = _metric(connection, "advances_at_or_under_75_count")
    over_count = _metric(connection, "advances_over_75_count")
    multi = _metric(connection, "consumers_multi_advance_pay_period")
    failed = connection.execute(
        "select check_name from reports.rpt_md_tieout where not passed"
    ).fetchall()
    connection.close()
    assert fields == {
        "consumers_served",
        "transactions",
        "repeat_consumers",
        "avg_transactions_per_consumer",
        "total_fees",
        "no_cost_option_share",
        "advances_at_or_under_75_count",
        "advances_at_or_under_75_amount",
        "advances_over_75_count",
        "advances_over_75_amount",
        "consumers_multi_advance_pay_period",
    }
    assert consumers == 2
    assert transactions == 3
    assert repeat_consumers == 1
    assert average == 1.5
    assert fees == 5.98
    assert no_cost == pytest.approx(1 / 3)
    assert under_count == 2
    assert over_count == 1
    assert multi == 1
    assert failed == []


def test_as_of_rebuilds_point_in_time_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    later = _run_dbt(
        ["run", "--select", "rpt_md_ewa_annual rpt_md_tieout", "--vars", "{as_of: 2025-10-11}"],
        duckdb_path,
    )
    assert later.returncode == 0, later.stdout + later.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    transactions = _metric(connection, "transactions")
    as_of = connection.execute(
        "select distinct as_of_date from reports.rpt_md_ewa_annual"
    ).fetchone()[0]
    connection.close()
    # TRANSFER_B occurred on 2025-10-12 and must drop out of the earlier as_of.
    assert str(as_of)[:10] == "2025-10-11"
    assert transactions == 2

    boundary = _run_dbt(
        ["run", "--select", "rpt_md_ewa_annual", "--vars", "{as_of: 2025-10-10}"],
        duckdb_path,
    )
    assert boundary.returncode == 0, boundary.stdout + boundary.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    only_first_day = _metric(connection, "transactions")
    connection.close()
    assert only_first_day == 1


def test_report_excludes_activity_after_period_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    rebuilt = _run_dbt(
        [
            "run",
            "--select",
            "rpt_md_ewa_annual",
            "--vars",
            "{md_report_period_start: 2025-10-01, md_report_period_end: 2025-10-10}",
        ],
        duckdb_path,
    )
    assert rebuilt.returncode == 0, rebuilt.stdout + rebuilt.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    transactions = _metric(connection, "transactions")
    connection.close()
    assert transactions == 1
