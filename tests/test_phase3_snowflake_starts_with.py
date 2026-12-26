"""Snowflake prod build failed because STARTS_WITH is DuckDB-only."""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
import yaml
from tests.test_phase3_dbt import TRANSFORM, _run_dbt
from tests.test_phase3_load import WORKER_A, _config
from tests.test_phase3_review_findings import (
    EMP_A,
    LINE_A,
    RUN_A,
    _build_staging,
    _hr_csv,
    _payroll_csv,
)

from shiftwise_pipeline.load_warehouse import load_warehouse
from shiftwise_pipeline.storage import LocalStorage

VERSION_SQL = """
try_cast(
    case
        when left(lower(cast(file_version as varchar)), 1) = 'v'
            then substr(cast(file_version as varchar), 2)
        else cast(file_version as varchar)
    end as integer
)
"""


def _transform_sql_files() -> list[Path]:
    files = sorted((TRANSFORM / "models").rglob("*.sql"))
    files.extend(sorted((TRANSFORM / "macros").rglob("*.sql")))
    return files


def test_transform_sql_does_not_call_duckdb_starts_with() -> None:
    offenders: list[str] = []
    for path in _transform_sql_files():
        text = path.read_text(encoding="utf-8")
        if "starts_with(" in text.lower():
            offenders.append(str(path.relative_to(TRANSFORM.parent)))
    assert offenders == []
    macro = (TRANSFORM / "macros" / "file_version_number.sql").read_text(encoding="utf-8")
    assert "left(lower(cast({{ column_name }} as varchar)), 1) = 'v'" in macro.lower()


@pytest.mark.parametrize(
    ("file_version", "expected"),
    [
        ("v1", 1),
        ("v9", 9),
        ("v10", 10),
        ("V2", 2),
        ("10", 10),
        ("v", None),
        ("vx", None),
        ("", None),
        (None, None),
        ("v01", 1),
    ],
)
def test_portable_file_version_number_parses_edge_cases(
    file_version: str | None, expected: int | None
) -> None:
    connection = duckdb.connect(":memory:")
    value = connection.execute(
        f"select {VERSION_SQL} from (select ? as file_version)",
        [file_version],
    ).fetchone()[0]
    connection.close()
    assert value == expected


def test_hr_and_payroll_staging_still_prefer_v10_after_portable_version_parse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    storage.write_bytes(
        f"raw/files/client_hr_extract/{EMP_A}/2024-01.csv/v9/2024-01.csv",
        _hr_csv(WORKER_A, "16.50"),
    )
    storage.write_bytes(
        f"raw/files/client_hr_extract/{EMP_A}/2024-01.csv/v10/2024-01.csv",
        _hr_csv(WORKER_A, "21.00"),
    )
    storage.write_bytes(
        f"raw/files/payroll_deductions/{EMP_A}/2024-03.csv/v9/2024-03.csv",
        _payroll_csv([(LINE_A, WORKER_A)]),
    )
    storage.write_bytes(
        f"raw/files/payroll_deductions/{EMP_A}/2024-03.csv/v10/2024-03.csv",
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


def test_source_freshness_lives_under_config() -> None:
    payload = yaml.safe_load(
        (TRANSFORM / "models" / "staging" / "sources.yml").read_text(encoding="utf-8")
    )
    tables = payload["sources"][0]["tables"]
    freshness_tables = []
    for table in tables:
        assert "freshness" not in table
        assert "loaded_at_field" not in table
        assert "loaded_at_query" not in table
        config = table.get("config") or {}
        if "freshness" in config:
            freshness_tables.append(table["name"])
            assert "warn_after" in config["freshness"]
    assert freshness_tables == [
        "pipeline_heartbeat",
        "employers",
        "workers",
        "shifts",
        "transfers",
        "payroll_runs",
        "payroll_lines",
        "client_hr_extract",
        "settlement_files",
        "payroll_deductions",
        "bls_jolts",
    ]


def test_dbt_parse_emits_no_freshness_deprecation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, monkeypatch)
    storage = LocalStorage(config.storage_root)
    load_warehouse(storage=storage, config=config)
    parsed = _run_dbt(["parse", "--no-partial-parse"], config.duckdb_path)
    combined = parsed.stdout + parsed.stderr
    assert parsed.returncode == 0, combined
    assert "PropertyMovedToConfigDeprecation" not in combined
    assert "DeprecationsSummary" not in combined
