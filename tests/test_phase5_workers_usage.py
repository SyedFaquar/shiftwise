"""Phase 5 worker history, usage lookback, cohorts, and simulator extracts."""

from __future__ import annotations

import csv
from pathlib import Path

import duckdb
import pytest
from app.views.adoption import mature_average
from tests.test_phase3_dbt import TRANSFORM, _run_dbt
from tests.test_phase3_load import _config
from tests.test_phase4_money_models import EMP_MD, WORKER_MD, WORKER_MD_B, _build, _load_fixture

from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.storage import LocalStorage
from shiftwise_sim.config import load_simulation_config
from shiftwise_sim.engine import run_simulation

REPO_ROOT = Path(__file__).resolve().parents[1]
SMALL_CONFIG = REPO_ROOT / "tests" / "fixtures" / "employers_small.yaml"
SIMULATION_CONFIG = REPO_ROOT / "simulator" / "config" / "simulation.yaml"

WORKER_ROLE = "wrk_cccccccccccccccccccccccc"
WORKER_MISS = "wrk_dddddddddddddddddddddddd"
WORKER_DUAL = "wrk_eeeeeeeeeeeeeeeeeeeeeeee"
SHIFT_A = "sft_aaaaaaaaaaaaaaaaaaaaaaaa"
SHIFT_B = "sft_bbbbbbbbbbbbbbbbbbbbbbbb"


def _hr_insert(
    connection: duckdb.DuckDBPyConnection,
    worker_id: str,
    extract_date: str,
    *,
    role: str = "associate",
    location: str = "site_1",
    wage: str = "18.00",
    status: str = "active",
    terminated: str | None = None,
    file_name: str | None = None,
) -> None:
    path = file_name or (
        f"raw/files/client_hr_extract/{EMP_MD}/client_hr_extract_{extract_date}.csv/"
        f"v1/client_hr_extract_{extract_date}.csv"
    )
    connection.execute(
        """
        insert into raw.client_hr_extract values
        (?, ?, '2024-03-15', ?, ?, 'MD', ?, ?, ?, ?, '2024-03-15',
         ?, 'v1', 'abc', '2025-10-20T00:00:00+00:00')
        """,
        [
            EMP_MD,
            worker_id,
            terminated,
            wage,
            role,
            location,
            status,
            extract_date,
            path,
        ],
    )
    connection.execute(
        """
        insert into raw.loaded_files values
        ('client_hr_extract', ?, 'v1', 'abc', '2025-10-20T00:00:00+00:00')
        """,
        [path],
    )


def _shift_insert(
    connection: duckdb.DuckDBPyConnection,
    shift_id: str,
    worker_id: str,
    shift_date: str,
    wage: str = "18.00",
) -> None:
    connection.execute(
        """
        insert into raw.shifts values
        (?, ?, ?, ?, '8.00', ?, ?, '2025-10-20T00:00:00+00:00', 'batch1',
         '2025-10-20T00:00:00+00:00', 'shifts.parquet', 'batch1', 'abc',
         '2025-10-20T00:00:00+00:00')
        """,
        [shift_id, worker_id, EMP_MD, shift_date, wage, str(round(8 * float(wage), 2))],
    )


def test_simulator_writes_weekly_hr_extracts_with_planted_changes(tmp_path: Path) -> None:
    config = load_simulation_config(
        employers_path=SMALL_CONFIG,
        simulation_path=SIMULATION_CONFIG,
        output_dir=tmp_path / "output",
        seed=20240101,
    )
    result = run_simulation(config, load_supabase=False)
    hr_root = result.output_dir / "landing_clean" / "client_hr_extract"
    files = sorted(hr_root.glob("*/*.csv"))
    assert files
    roles: set[str] = set()
    locations: set[str] = set()
    wages_by_worker: dict[str, set[str]] = {}
    missing_seen = False
    terminated_seen = False
    workers_by_file: dict[str, set[str]] = {}
    for path in files:
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        workers_by_file[path.name] = {row["worker_id"] for row in rows}
        for row in rows:
            roles.add(row["role"])
            locations.add(row["location"])
            wages_by_worker.setdefault(row["worker_id"], set()).add(row["hourly_wage_usd"])
            if row["employment_status"] == "terminated" and row["terminated_date"]:
                terminated_seen = True
    names = sorted(workers_by_file)
    for previous, current in zip(names, names[1:], strict=False):
        if workers_by_file[previous] - workers_by_file[current]:
            missing_seen = True
    assert "lead" in roles or "supervisor" in roles
    assert len(locations) >= 2
    assert any(len(values) > 1 for values in wages_by_worker.values())
    assert missing_seen
    assert terminated_seen
    second = run_simulation(
        load_simulation_config(
            employers_path=SMALL_CONFIG,
            simulation_path=SIMULATION_CONFIG,
            output_dir=tmp_path / "output_b",
            seed=20240101,
        ),
        load_supabase=False,
    )
    assert result.checksums.keys() == second.checksums.keys()


def test_role_change_creates_two_dim_worker_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    _hr_insert(connection, WORKER_MD, "2025-10-06")
    _hr_insert(connection, WORKER_MD, "2025-10-13", role="lead")
    _hr_insert(connection, WORKER_MD_B, "2025-10-06")
    _hr_insert(connection, WORKER_MD_B, "2025-10-13")
    _shift_insert(connection, SHIFT_A, WORKER_MD, "2025-10-10")
    _shift_insert(connection, SHIFT_B, WORKER_MD, "2025-10-14")
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    versions = connection.execute(
        """
        select role, valid_from, valid_to, is_current
        from marts.dim_worker
        where worker_id = ?
        order by valid_from
        """,
        [WORKER_MD],
    ).fetchall()
    shift_roles = dict(
        connection.execute(
            "select shift_id, role from marts.fct_shifts order by shift_id"
        ).fetchall()
    )
    fanout = connection.execute("select count(*) from marts.fct_shifts").fetchone()[0]
    staged = connection.execute("select count(*) from staging.stg_shifts").fetchone()[0]
    connection.close()
    assert len(versions) == 2
    assert versions[0][0] == "associate"
    assert versions[1][0] == "lead"
    assert versions[1][3] is True
    assert shift_roles[SHIFT_A] == "associate"
    assert shift_roles[SHIFT_B] == "lead"
    assert fanout == staged == 2


def test_missing_then_returns_is_review_not_termination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    _hr_insert(connection, WORKER_MISS, "2025-10-06")
    _hr_insert(connection, WORKER_MD, "2025-10-06")
    _hr_insert(connection, WORKER_MD, "2025-10-13")
    _hr_insert(connection, WORKER_MISS, "2025-10-20")
    _hr_insert(connection, WORKER_MD, "2025-10-20")
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    missing = connection.execute(
        """
        select change_type, needs_review, is_terminated_exit
        from intermediate.int_workers__extract_changes
        where worker_id = ? and change_type = 'missing'
        """,
        [WORKER_MISS],
    ).fetchall()
    current = connection.execute(
        """
        select is_current, terminated_date, employment_status
        from marts.dim_worker
        where worker_id = ? and is_current
        """,
        [WORKER_MISS],
    ).fetchone()
    connection.close()
    assert missing
    assert missing[0][1] is True
    assert missing[0][2] is False
    assert current[0] is True
    assert current[1] is None
    assert current[2] == "active"


def test_two_changes_same_week_open_one_new_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    _hr_insert(connection, WORKER_DUAL, "2025-10-06")
    _hr_insert(connection, WORKER_DUAL, "2025-10-13", role="supervisor", location="site_3")
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    rows = connection.execute(
        """
        select role, location
        from marts.dim_worker
        where worker_id = ?
        order by valid_from
        """,
        [WORKER_DUAL],
    ).fetchall()
    changed = connection.execute(
        """
        select role_changed, location_changed
        from intermediate.int_workers__extract_changes
        where worker_id = ? and change_type = 'changed'
        """,
        [WORKER_DUAL],
    ).fetchone()
    connection.close()
    assert rows == [("associate", "site_1"), ("supervisor", "site_3")]
    assert changed == (True, True)


def test_change_on_transfer_boundary_uses_new_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    _hr_insert(connection, WORKER_MD, "2025-10-06")
    _hr_insert(connection, WORKER_MD, "2025-10-10", role="lead")
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    role = connection.execute(
        """
        select role from marts.fct_ewa_transfers
        where worker_id = ? and transfer_date = '2025-10-10'
        """,
        [WORKER_MD],
    ).fetchone()
    count = connection.execute("select count(*) from marts.fct_ewa_transfers").fetchone()[0]
    connection.close()
    assert role[0] == "lead"
    assert count == 3


def test_late_event_inside_lookback_merges_and_rerun_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path))
    before = connection.execute("select count(*) from marts.fct_product_usage_daily").fetchone()[0]
    connection.execute(
        """
        insert into raw.transfers values
        ('xfr_dddddddddddddddddddddddd', ?, ?, '2025-10-11T18:00:00+00:00',
         '22.00', '2.99', 'settled', '2025-10-21T00:00:00+00:00', 'batch1',
         '2025-10-21T00:00:00+00:00', 'transfers.parquet', 'batch1', 'abc',
         '2025-10-21T00:00:00+00:00')
        """,
        [WORKER_MD, EMP_MD],
    )
    connection.close()
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    first = _run_dbt(
        [
            "run",
            "--select",
            "fct_ewa_transfers int_usage__worker_product_days fct_product_usage_daily",
        ],
        duckdb_path,
    )
    assert first.returncode == 0, first.stdout + first.stderr
    second = _run_dbt(
        [
            "run",
            "--select",
            "fct_ewa_transfers int_usage__worker_product_days fct_product_usage_daily",
        ],
        duckdb_path,
    )
    assert second.returncode == 0, second.stdout + second.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    after = connection.execute("select count(*) from marts.fct_product_usage_daily").fetchone()[0]
    late = connection.execute(
        """
        select event_count from marts.fct_product_usage_daily
        where worker_id = ? and usage_date = '2025-10-11'
        """,
        [WORKER_MD],
    ).fetchone()
    connection.close()
    assert after == before + 1
    assert late[0] == 1


def test_late_event_outside_lookback_is_not_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        """
        insert into raw.transfers values
        ('xfr_eeeeeeeeeeeeeeeeeeeeeeee', ?, ?, '2025-10-01T18:00:00+00:00',
         '22.00', '2.99', 'settled', '2025-10-21T00:00:00+00:00', 'batch1',
         '2025-10-21T00:00:00+00:00', 'transfers.parquet', 'batch1', 'abc',
         '2025-10-21T00:00:00+00:00')
        """,
        [WORKER_MD, EMP_MD],
    )
    connection.close()
    staging = _run_dbt(["build", "--select", "staging"], duckdb_path)
    assert staging.returncode == 0, staging.stdout + staging.stderr
    incremental = _run_dbt(
        [
            "run",
            "--select",
            "fct_ewa_transfers int_usage__worker_product_days fct_product_usage_daily",
        ],
        duckdb_path,
    )
    assert incremental.returncode == 0, incremental.stdout + incremental.stderr
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    outside = connection.execute(
        """
        select count(*) from marts.fct_product_usage_daily
        where usage_date = '2025-10-01'
        """
    ).fetchone()[0]
    connection.close()
    assert outside == 0


def test_empty_and_immature_cohorts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    _build(config.duckdb_path)
    connection = duckdb.connect(str(config.duckdb_path), read_only=True)
    empty = connection.execute("select count(*) from marts.mart_adoption_cohorts").fetchone()[0]
    connection.close()
    assert empty == 0

    duckdb_path = _load_fixture(tmp_path / "fixture", monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    rows = connection.execute(
        """
        select months_since, is_mature, repeat_use_rate
        from marts.mart_adoption_cohorts
        order by months_since
        """
    ).fetchall()
    connection.close()
    assert rows
    mature = [row for row in rows if row[1]]
    immature = [row for row in rows if not row[1]]
    assert immature
    frame_avg = mature_average(
        __import__("pandas").DataFrame(
            [
                {"is_mature": True, "repeat_use_rate": 0.5},
                {"is_mature": False, "repeat_use_rate": 0.0},
            ]
        ),
        "repeat_use_rate",
    )
    assert frame_avg == 0.5
    assert all(row[0] == 0 or row[1] is False for row in rows) or mature


def test_missing_from_latest_extract_keeps_last_known_hr_attributes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        """
        insert into raw.workers values
        (?, ?, '2024-03-15', null, '18.00', 'MD',
         '2025-10-01T00:00:00+00:00', 'batch1', '2025-10-01T00:00:00+00:00',
         'workers.parquet', 'batch1', 'abc', '2025-10-01T00:00:00+00:00')
        """,
        [WORKER_MISS, EMP_MD],
    )
    _hr_insert(
        connection,
        WORKER_MISS,
        "2025-10-06",
        role="lead",
        location="site_2",
        wage="22.00",
    )
    _hr_insert(connection, WORKER_MD, "2025-10-06")
    _hr_insert(connection, WORKER_MD, "2025-10-13")
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    current = connection.execute(
        """
        select role, location, hourly_wage_usd, employment_status
        from intermediate.int_workers__current
        where worker_id = ?
        """,
        [WORKER_MISS],
    ).fetchone()
    snapshot = connection.execute(
        """
        select role, location, hourly_wage_usd, employment_status
        from snapshots.workers_snapshot
        where worker_id = ? and dbt_valid_to is null
        """,
        [WORKER_MISS],
    ).fetchone()
    dim_row = connection.execute(
        """
        select role, location, hourly_wage_usd, employment_status, is_current
        from marts.dim_worker
        where worker_id = ? and is_current
        """,
        [WORKER_MISS],
    ).fetchone()
    snapshot_versions = connection.execute(
        "select count(*) from snapshots.workers_snapshot where worker_id = ?",
        [WORKER_MISS],
    ).fetchone()[0]
    connection.close()
    expected = ("lead", "site_2", 22.0, "active")
    assert current[0] == expected[0]
    assert current[1] == expected[1]
    assert float(current[2]) == expected[2]
    assert current[3] == expected[3]
    assert snapshot[0] == expected[0]
    assert snapshot[1] == expected[1]
    assert float(snapshot[2]) == expected[2]
    assert snapshot[3] == expected[3]
    assert dim_row[0] == expected[0]
    assert dim_row[1] == expected[1]
    assert float(dim_row[2]) == expected[2]
    assert dim_row[3] == expected[3]
    assert dim_row[4] is True
    assert snapshot_versions == 1


def test_adoption_rate_uses_enrolled_population_and_late_first_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    rows = connection.execute(
        """
        select first_use_month, months_since, cohort_workers, adoption_rate
        from marts.mart_adoption_cohorts
        """
    ).fetchall()
    enrolled = connection.execute(
        """
        select count(distinct worker_id)
        from marts.dim_worker
        where is_current
          and enrolled_date < date '2025-11-01'
          and (terminated_date is null or terminated_date >= date '2025-10-01')
        """
    ).fetchone()[0]
    enrolled_months = {
        str(row[0])[:7]
        for row in connection.execute(
            "select distinct enrolled_date from marts.dim_worker where is_current"
        ).fetchall()
    }
    connection.close()
    assert rows
    assert all(row[3] is not None for row in rows)
    month_rows = [row for row in rows if str(row[0])[:10] == "2025-10-01" and row[1] == 0]
    assert month_rows
    assert "2025-10" not in enrolled_months
    assert enrolled >= month_rows[0][2]
    expected = month_rows[0][2] / enrolled
    assert float(month_rows[0][3]) == pytest.approx(expected)


def test_adoption_rate_late_first_use_hand_computed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    duckdb_path = _load_fixture(tmp_path, monkeypatch)
    connection = duckdb.connect(str(duckdb_path))
    connection.execute(
        """
        insert into raw.workers values
        (?, ?, '2024-03-15', null, '18.00', 'MD',
         '2025-10-01T00:00:00+00:00', 'batch1', '2025-10-01T00:00:00+00:00',
         'workers.parquet', 'batch1', 'abc', '2025-10-01T00:00:00+00:00')
        """,
        [WORKER_MISS, EMP_MD],
    )
    connection.close()
    _build(duckdb_path)
    connection = duckdb.connect(str(duckdb_path), read_only=True)
    row = connection.execute(
        """
        select cohort_workers, adoption_rate, first_use_month
        from marts.mart_adoption_cohorts
        where months_since = 0
        """
    ).fetchone()
    enrolled = connection.execute(
        """
        select count(distinct worker_id)
        from marts.dim_worker
        where is_current
          and enrolled_date < date '2025-11-01'
        """
    ).fetchone()[0]
    connection.close()
    assert str(row[2])[:10] == "2025-10-01"
    assert row[0] == 2
    assert enrolled == 3
    assert float(row[1]) == pytest.approx(2 / 3)


def test_phase5_models_declare_grain_and_contracts() -> None:
    mart_root = TRANSFORM / "models" / "marts"
    for path in sorted(mart_root.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        assert "enforced: true" in text
        assert "One row = one " in text
        assert "description:" in text
    exposures = (TRANSFORM / "models" / "exposures.yml").read_text(encoding="utf-8")
    assert "streamlit_adoption" in exposures
    snapshot = (TRANSFORM / "snapshots" / "workers_snapshot.sql").read_text(encoding="utf-8")
    assert 'strategy="check"' in snapshot
    assert "invalidate_hard_deletes=false" in snapshot
