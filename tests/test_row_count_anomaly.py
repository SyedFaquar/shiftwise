"""Row-count anomaly calendar spine, sparse history, and boundaries."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest
from tests.test_phase3_dbt import _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import _build

from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.storage import LocalStorage


def _insert_shift_day(connection: duckdb.DuckDBPyConnection, day: date, rows: int) -> None:
    for index in range(rows):
        shift_id = f"sft_{day.strftime('%Y%m%d')}{index:016d}"
        connection.execute(
            """
            insert into marts.fct_shifts values
            (?, 'wrk_aaaaaaaaaaaaaaaaaaaaaaaa', 'emp_harbor_pine_retail',
             'sk_1', ?, 8.0, 18.0, 144.0, 'associate', 'site_1', 'active',
             '2025-10-20T00:00:00+00:00', '2025-10-20T00:00:00+00:00')
            """,
            [shift_id, day],
        )


def _run_anomaly(duckdb_path: Path):
    return _run_dbt(["test", "--select", "row_count_anomaly_fct_shifts_shift_date"], duckdb_path)


def _prepare(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    _build(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path))
    connection.execute("delete from marts.fct_shifts")
    connection.close()
    return config.duckdb_path


def test_anomaly_skips_when_calendar_history_is_under_seven_days(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _prepare(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    start = date(2025, 10, 1)
    for offset in range(6):
        _insert_shift_day(connection, start + timedelta(days=offset), 10)
    _insert_shift_day(connection, start + timedelta(days=6), 100)
    connection.close()
    result = _run_anomaly(duckdb_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_anomaly_fails_sparse_history_spike(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _prepare(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    start = date(2025, 10, 1)
    _insert_shift_day(connection, start, 10)
    _insert_shift_day(connection, start + timedelta(days=8), 100)
    connection.close()
    result = _run_anomaly(duckdb_path)
    assert result.returncode != 0
    assert "row_count_anomaly_fct_shifts_shift_date" in (result.stdout + result.stderr)


def test_anomaly_fails_when_trailing_average_is_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _prepare(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    start = date(2025, 10, 1)
    _insert_shift_day(connection, start, 4)
    _insert_shift_day(connection, start + timedelta(days=8), 3)
    connection.close()
    result = _run_anomaly(duckdb_path)
    assert result.returncode != 0


def test_anomaly_boundaries_fifty_and_two_hundred_percent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _prepare(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    start = date(2025, 10, 1)
    for offset in range(8):
        _insert_shift_day(connection, start + timedelta(days=offset), 10)
    connection.close()
    inside = _run_anomaly(duckdb_path)
    assert inside.returncode == 0, inside.stdout + inside.stderr

    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        "delete from marts.fct_shifts where shift_date = ?",
        [start + timedelta(days=7)],
    )
    _insert_shift_day(connection, start + timedelta(days=7), 5)
    connection.close()
    at_low = _run_anomaly(duckdb_path)
    assert at_low.returncode == 0, at_low.stdout + at_low.stderr

    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        "delete from marts.fct_shifts where shift_date = ?",
        [start + timedelta(days=7)],
    )
    _insert_shift_day(connection, start + timedelta(days=7), 4)
    connection.close()
    below = _run_anomaly(duckdb_path)
    assert below.returncode != 0

    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        "delete from marts.fct_shifts where shift_date = ?",
        [start + timedelta(days=7)],
    )
    _insert_shift_day(connection, start + timedelta(days=7), 20)
    connection.close()
    at_high = _run_anomaly(duckdb_path)
    assert at_high.returncode == 0, at_high.stdout + at_high.stderr

    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        "delete from marts.fct_shifts where shift_date = ?",
        [start + timedelta(days=7)],
    )
    _insert_shift_day(connection, start + timedelta(days=7), 21)
    connection.close()
    above = _run_anomaly(duckdb_path)
    assert above.returncode != 0
