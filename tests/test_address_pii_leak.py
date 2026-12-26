"""Regressions for address PII detection and metadata-only quarantine."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from shiftwise_pipeline.contracts import pii_columns, validate_file
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.storage import LocalStorage

HR_HEADER = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state"
SETTLEMENT_HEADER = "transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status"
PAYROLL_HEADER = (
    "payroll_line_id,payroll_run_id,worker_id,employer_id,"
    "gross_pay_usd,transfer_deduction_usd,net_pay_usd"
)
WORKER_A = "wrk_0123456789abcdef01234567"
TRANSFER_A = "xfr_0123456789abcdef01234567"
PAYROLL_LINE_A = "pln_0123456789abcdef01234567"
PAYROLL_RUN_A = "pay_0123456789abcdef01234567"
LEAKED_ADDRESS = "123 Secret Lane"
ADDRESS_COLUMNS = (
    "address",
    "Address",
    " street_address",
    "street_address",
    "home_address",
    "homeaddress",
    "mailing_address",
    "mailingaddress",
    "residential_address",
    "physical_address",
    "address_line_1",
    "address_line_2",
    "Address Line 1",
    "Address Line 2",
    "addressline1",
    "addr",
    "home_addr",
    "homeAddr",
    "city",
    "zip",
    "zip_code",
    "postal_code",
    "postcode",
)
OTHER_PII_ALIASES = (
    "telephone",
    "cellphone",
    "ssnnumber",
    "passportnumber",
    "socialsecurityno",
)
LEGITIMATE_COLUMNS = (
    "employer_id",
    "worker_id",
    "hired_date",
    "terminated_date",
    "hourly_wage_usd",
    "state",
    "home_store",
    "email_opt_in",
    "ip_address",
    "file_name",
)


def _hr_row(extra: str | None = None) -> str:
    row = f"emp_northstar_mart,{WORKER_A},2024-01-15,,16.50,PA"
    if extra is None:
        return row
    return f"{row},{extra}"


def _settlement_row(extra: str | None = None) -> str:
    row = f"{TRANSFER_A},{WORKER_A},emp_northstar_mart,2024-03-01T18:00:00+00:00,40.00,2.99,settled"
    if extra is None:
        return row
    return f"{row},{extra}"


def _payroll_row(extra: str | None = None) -> str:
    row = f"{PAYROLL_LINE_A},{PAYROLL_RUN_A},{WORKER_A},emp_northstar_mart,640.00,40.00,600.00"
    if extra is None:
        return row
    return f"{row},{extra}"


def _payload_copies(storage: LocalStorage, file_name: str) -> list[str]:
    return [key for key in storage.list_keys("quarantine/") if Path(key).name == file_name]


def _assert_metadata_only_pii_rejection(
    storage: LocalStorage,
    key: str,
    file_name: str,
    checksum: str,
    file_type: str,
) -> None:
    assert not storage.exists(key)
    assert _payload_copies(storage, file_name) == []
    assert not storage.list_keys("raw/")
    reason_key = f"quarantine/{file_type}/{checksum}/reason.json"
    assert storage.exists(reason_key)
    reason_text = storage.read_bytes(reason_key).decode("utf-8")
    reason = json.loads(reason_text)
    assert reason["payload_retained"] is False
    assert reason["pii_columns"]
    assert LEAKED_ADDRESS not in reason_text
    quarantine_blob = b"".join(
        storage.read_bytes(item) for item in storage.list_keys("quarantine/")
    )
    assert LEAKED_ADDRESS.encode() not in quarantine_blob
    if storage.exists("state/manifest.jsonl"):
        assert LEAKED_ADDRESS not in storage.read_bytes("state/manifest.jsonl").decode("utf-8")


def _assert_pii_rule_tokens(column: str) -> list[str]:
    matched = pii_columns([column])
    assert matched
    assert all(" " not in token and token == token.lower() for token in matched)
    return matched


@pytest.mark.parametrize("column", ADDRESS_COLUMNS)
def test_address_and_variant_columns_are_detected(column: str) -> None:
    _assert_pii_rule_tokens(column)


@pytest.mark.parametrize("column", OTHER_PII_ALIASES)
def test_other_compact_pii_aliases_are_detected(column: str) -> None:
    _assert_pii_rule_tokens(column)


def test_legitimate_non_pii_columns_are_not_flagged() -> None:
    assert pii_columns(list(LEGITIMATE_COLUMNS)) == []
    assert pii_columns(["email_opt_in", "ip_address", "state", "home_store"]) == []


@pytest.mark.parametrize(
    ("file_type", "folder", "header", "row"),
    [
        ("client_hr_extract", "client_hr_extract", HR_HEADER, _hr_row(LEAKED_ADDRESS)),
        ("settlement", "settlement", SETTLEMENT_HEADER, _settlement_row(LEAKED_ADDRESS)),
        (
            "payroll_deductions",
            "payroll_deductions",
            PAYROLL_HEADER,
            _payroll_row(LEAKED_ADDRESS),
        ),
    ],
)
@pytest.mark.parametrize("column", ADDRESS_COLUMNS)
def test_address_columns_are_pii_rejections_for_each_file_type(
    tmp_path: Path,
    file_type: str,
    folder: str,
    header: str,
    row: str,
    column: str,
) -> None:
    storage = LocalStorage(tmp_path)
    file_name = f"{file_type}_2024-01.csv"
    key = f"landing/{folder}/{file_name}"
    payload = f"{header},{column}\n{row}\n".encode()
    storage.write_bytes(key, payload)

    result = validate_file(key, payload, file_type)
    assert not result.ok
    assert result.pii_columns
    assert all(" " not in token and token == token.lower() for token in result.pii_columns)
    assert any("Forbidden PII columns" in failure for failure in result.failures)
    assert all(LEAKED_ADDRESS not in failure for failure in result.failures)

    landed = land_files(storage)
    assert landed[0]["status"] == "quarantined"
    _assert_metadata_only_pii_rejection(storage, key, file_name, landed[0]["checksum"], file_type)


@pytest.mark.parametrize(
    ("file_type", "folder", "payload"),
    [
        (
            "client_hr_extract",
            "client_hr_extract",
            (
                "employer_id,worker_id,hired_date,terminated_date,state,address\n"
                f"emp_northstar_mart,{WORKER_A},2024-01-15,,PA,{LEAKED_ADDRESS}\n"
            ).encode(),
        ),
        (
            "settlement",
            "settlement",
            (
                "transfer_id,worker_id,employer_id,amount_usd,fee_usd,status,homeaddress\n"
                f"{TRANSFER_A},{WORKER_A},emp_northstar_mart,40.00,2.99,settled,{LEAKED_ADDRESS}\n"
            ).encode(),
        ),
        (
            "payroll_deductions",
            "payroll_deductions",
            (
                "payroll_line_id,payroll_run_id,worker_id,employer_id,"
                "gross_pay_usd,transfer_deduction_usd,Address Line 1\n"
                f"{PAYROLL_LINE_A},{PAYROLL_RUN_A},{WORKER_A},"
                f"emp_northstar_mart,640.00,40.00,{LEAKED_ADDRESS}\n"
            ).encode(),
        ),
    ],
)
def test_address_plus_other_contract_error_is_still_pii_rejection(
    tmp_path: Path,
    file_type: str,
    folder: str,
    payload: bytes,
) -> None:
    storage = LocalStorage(tmp_path)
    file_name = f"{file_type}_broken.csv"
    key = f"landing/{folder}/{file_name}"
    storage.write_bytes(key, payload)

    result = validate_file(key, payload, file_type)
    assert not result.ok
    assert result.pii_columns
    assert any("Forbidden PII columns" in failure for failure in result.failures)
    assert any("Missing required columns" in failure for failure in result.failures)

    landed = land_files(storage)
    assert landed[0]["status"] == "quarantined"
    _assert_metadata_only_pii_rejection(storage, key, file_name, landed[0]["checksum"], file_type)


def test_retyped_wage_with_address_is_pii_rejection(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    file_name = "client_hr_extract_retyped_address.csv"
    key = f"landing/client_hr_extract/{file_name}"
    payload = (
        f"{HR_HEADER},homeaddress\n"
        f"emp_northstar_mart,{WORKER_A},2024-01-15,,not-a-wage,PA,{LEAKED_ADDRESS}\n"
    ).encode()
    storage.write_bytes(key, payload)

    result = validate_file(key, payload, "client_hr_extract")
    assert not result.ok
    assert result.pii_columns
    assert all(LEAKED_ADDRESS not in failure for failure in result.failures)
    assert any("retyped" in failure for failure in result.failures)

    landed = land_files(storage)
    _assert_metadata_only_pii_rejection(
        storage, key, file_name, landed[0]["checksum"], "client_hr_extract"
    )


def test_nested_json_and_rows_wrapper_address_are_rejected(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    nested_name = "client_hr_extract_nested.json"
    rows_name = "client_hr_extract_rows.json"
    nested_key = f"landing/client_hr_extract/{nested_name}"
    rows_key = f"landing/client_hr_extract/{rows_name}"
    nested_payload = json.dumps(
        [
            {
                "employer_id": "emp_northstar_mart",
                "worker_id": WORKER_A,
                "hired_date": "2024-01-15",
                "terminated_date": None,
                "hourly_wage_usd": 16.5,
                "state": "PA",
                "contact": {"homeaddress": LEAKED_ADDRESS},
            }
        ]
    ).encode()
    rows_payload = json.dumps(
        {
            "rows": [
                {
                    "employer_id": "emp_northstar_mart",
                    "worker_id": WORKER_A,
                    "hired_date": "2024-01-15",
                    "terminated_date": None,
                    "hourly_wage_usd": 16.5,
                    "state": "PA",
                    "Address Line 1": LEAKED_ADDRESS,
                }
            ]
        }
    ).encode()
    storage.write_bytes(nested_key, nested_payload)
    storage.write_bytes(rows_key, rows_payload)

    results = {record["file_name"]: record for record in land_files(storage)}
    _assert_metadata_only_pii_rejection(
        storage,
        nested_key,
        nested_name,
        results[nested_name]["checksum"],
        "client_hr_extract",
    )
    _assert_metadata_only_pii_rejection(
        storage,
        rows_key,
        rows_name,
        results[rows_name]["checksum"],
        "client_hr_extract",
    )


def test_parquet_address_column_is_rejected(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    file_name = "client_hr_extract_address.parquet"
    key = f"landing/client_hr_extract/{file_name}"
    table = pa.table(
        {
            "employer_id": ["emp_northstar_mart"],
            "worker_id": [WORKER_A],
            "hired_date": ["2024-01-15"],
            "terminated_date": [None],
            "hourly_wage_usd": [16.5],
            "state": ["PA"],
            "mailing_address": [LEAKED_ADDRESS],
        }
    )
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    storage.write_bytes(key, buffer.getvalue())

    landed = land_files(storage)
    _assert_metadata_only_pii_rejection(
        storage, key, file_name, landed[0]["checksum"], "client_hr_extract"
    )


def test_headerless_csv_does_not_persist_address_values(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    file_name = "headerless_addresses.csv"
    key = f"landing/client_hr_extract/{file_name}"
    leaked_street = "12 Oak Street"
    leaked_city = "Kansas City"
    payload = (
        f"{leaked_street},{leaked_city},emp_northstar_mart\n"
        f"{leaked_street},{leaked_city},{WORKER_A}\n"
    ).encode()
    storage.write_bytes(key, payload)

    result = validate_file(key, payload, "client_hr_extract")
    assert not result.ok
    assert result.pii_columns
    assert leaked_street not in result.pii_columns
    assert leaked_city not in result.pii_columns
    assert "street" in result.pii_columns
    assert "city" in result.pii_columns

    landed = land_files(storage)
    assert landed[0]["status"] == "quarantined"
    assert not storage.exists(key)
    assert _payload_copies(storage, file_name) == []
    persisted = []
    for prefix in ("quarantine/", "raw/", "state/"):
        for item in storage.list_keys(prefix):
            persisted.append(item)
            persisted.append(storage.read_bytes(item).decode("utf-8", errors="replace"))
    blob = "\n".join(persisted)
    assert leaked_street not in blob
    assert leaked_city not in blob
    assert "12 Oak Street" not in blob
    assert "Kansas City" not in blob


def test_good_contract_files_without_pii_still_land(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    fixtures = Path(__file__).resolve().parent / "fixtures" / "landing"
    drops = {
        "landing/client_hr_extract/client_hr_extract_2024-01.csv": "client_hr_extract_good.csv",
        "landing/settlement/settlement_2024-03-01.csv": "settlement_good.csv",
        "landing/payroll_deductions/payroll_deductions_2024-03.csv": (
            "payroll_deductions_good.csv"
        ),
    }
    for key, fixture_name in drops.items():
        storage.write_bytes(key, (fixtures / fixture_name).read_bytes())

    results = land_files(storage)
    assert {record["status"] for record in results} == {"landed"}
    assert storage.list_keys("raw/files/")
    assert not storage.list_keys("quarantine/")
