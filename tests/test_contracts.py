"""Landing-file contract rules."""

from __future__ import annotations

from pathlib import Path

from shiftwise_pipeline.contracts import validate_file

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "landing"


def _read(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def test_good_client_hr_extract_passes() -> None:
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _read("client_hr_extract_good.csv"),
        "client_hr_extract",
    )
    assert result.ok
    assert result.row_count == 2
    assert result.failures == []


def test_good_settlement_and_payroll_files_pass() -> None:
    settlement = validate_file(
        "landing/settlement/settlement_2024-03-01.csv",
        _read("settlement_good.csv"),
        "settlement",
    )
    payroll = validate_file(
        "landing/payroll_deductions/payroll_deductions_2024-03.csv",
        _read("payroll_deductions_good.csv"),
        "payroll_deductions",
    )
    assert settlement.ok
    assert payroll.ok


def test_missing_column_fails() -> None:
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _read("client_hr_extract_missing_column.csv"),
        "client_hr_extract",
    )
    assert not result.ok
    assert any("Missing required columns" in failure for failure in result.failures)
    assert any("hourly_wage_usd" in failure for failure in result.failures)


def test_retyped_column_fails() -> None:
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _read("client_hr_extract_retyped.csv"),
        "client_hr_extract",
    )
    assert not result.ok
    assert any("retyped" in failure for failure in result.failures)


def test_forbidden_pii_column_fails() -> None:
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _read("client_hr_extract_pii.csv"),
        "client_hr_extract",
    )
    assert not result.ok
    assert any("Forbidden PII columns" in failure for failure in result.failures)
    assert any("ssn" in failure for failure in result.failures)


def test_new_column_is_rejected_by_strict_allowlist() -> None:
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _read("client_hr_extract_new_column.csv"),
        "client_hr_extract",
    )
    assert not result.ok
    assert "home_store" in result.extra_columns
    assert any("strict allowlist" in failure for failure in result.failures)
    assert any("count=1" in failure for failure in result.failures)
    assert all("home_store" not in failure for failure in result.failures)


def test_empty_file_fails() -> None:
    payload = b"employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state\n"
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        payload,
        "client_hr_extract",
    )
    assert not result.ok
    assert any("no data rows" in failure for failure in result.failures)


def test_malformed_hashed_id_fails() -> None:
    payload = (
        b"employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state\n"
        b"emp_northstar_mart,worker-plain,2024-01-15,,16.50,PA\n"
    )
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        payload,
        "client_hr_extract",
    )
    assert not result.ok
    assert result.invalid_hashed_ids
    assert any("hashed identifier" in failure for failure in result.failures)
    assert all("worker-plain" not in failure for failure in result.failures)
