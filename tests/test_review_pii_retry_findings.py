"""Regressions for PII value leaks, quarantine retries, and README sniffing."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ConfigDict

from shiftwise_pipeline.contracts import CONTRACTS, ClientHrExtractRow, FileContract
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.manifest import load_manifest
from shiftwise_pipeline.storage import LocalStorage

HR_HEADER = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state"
WORKER_A = "wrk_0123456789abcdef01234567"
LEAKED_NAME = "Jane Example"
LEAKED_SSN = "000-12-3456"


def _assert_no_leaks(storage: LocalStorage, *needles: str) -> None:
    blobs = []
    if storage.exists("state/manifest.jsonl"):
        blobs.append(storage.read_bytes("state/manifest.jsonl").decode("utf-8"))
    for key in storage.list_keys("quarantine/"):
        if key.endswith("reason.json"):
            blobs.append(storage.read_bytes(key).decode("utf-8"))
        blobs.append(key)
    combined = "\n".join(blobs)
    for needle in needles:
        assert needle not in combined


def _payload_copies(storage: LocalStorage, file_name: str) -> list[str]:
    return [key for key in storage.list_keys("quarantine/") if Path(key).name == file_name]


def test_headerless_csv_and_sensitive_values_are_not_persisted(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    headerless = f"emp_a, {LEAKED_NAME}, {LEAKED_SSN}\n".encode()
    bad_id = (
        f"{HR_HEADER}\n"
        f"emp_northstar_mart,{LEAKED_SSN},2024-01-15,,16.50,PA\n"
        f"emp_northstar_mart,{LEAKED_SSN},2024-01-15,,16.50,PA\n"
    ).encode()
    bad_date = (f"{HR_HEADER}\nemp_northstar_mart,{WORKER_A},{LEAKED_NAME},,16.50,PA\n").encode()
    storage.write_bytes("landing/client_hr_extract/headerless.csv", headerless)
    storage.write_bytes("landing/client_hr_extract/bad_worker_id.csv", bad_id)
    storage.write_bytes("landing/client_hr_extract/bad_hired_date.csv", bad_date)

    results = land_files(storage)
    statuses = {record["file_name"]: record["status"] for record in results}
    assert statuses["headerless.csv"] == "quarantined"
    assert statuses["bad_worker_id.csv"] == "quarantined"
    assert statuses["bad_hired_date.csv"] == "quarantined"
    assert _payload_copies(storage, "headerless.csv") == []
    assert _payload_copies(storage, "bad_worker_id.csv") == []
    _assert_no_leaks(storage, LEAKED_NAME, LEAKED_SSN)

    manifest = load_manifest(storage)
    bad_id_record = next(
        record for record in manifest if record["file_name"] == "bad_worker_id.csv"
    )
    reason = json.loads(
        storage.read_bytes(
            f"quarantine/client_hr_extract/{bad_id_record['checksum']}/reason.json"
        ).decode("utf-8")
    )
    assert reason["payload_retained"] is False
    assert any(
        "count=" in failure
        for failure in next(
            record["reason"] for record in manifest if record["file_name"] == "headerless.csv"
        )
    )
    date_failures = next(
        record["reason"] for record in manifest if record["file_name"] == "bad_hired_date.csv"
    )
    assert any("hired_date" in failure and "ISO date" in failure for failure in date_failures)
    id_failures = bad_id_record["reason"]
    assert any("duplicate grain key" in failure.lower() for failure in id_failures)
    assert any("hashed identifier" in failure for failure in id_failures)


def test_quarantined_file_lands_after_contract_update(tmp_path: Path, monkeypatch) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    payload = (
        f"{HR_HEADER},home_store\nemp_northstar_mart,{WORKER_A},2024-01-15,,16.50,PA,store_12\n"
    ).encode()
    storage.write_bytes(key, payload)
    first = land_files(storage)
    assert first[0]["status"] == "quarantined"

    class ExtendedHrRow(ClientHrExtractRow):
        model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
        home_store: str

    original = CONTRACTS["client_hr_extract"]
    monkeypatch.setitem(
        CONTRACTS,
        "client_hr_extract",
        FileContract(
            file_type="client_hr_extract",
            required_columns=original.required_columns + ("home_store",),
            column_types={**original.column_types, "home_store": "string"},
            model=ExtendedHrRow,
        ),
    )
    second = land_files(storage)
    assert second[0]["status"] == "landed"
    assert second[0]["version"] == "v1"
    assert storage.exists(
        "raw/files/client_hr_extract/client_hr_extract/"
        "client_hr_extract_2024-01.csv/v1/client_hr_extract_2024-01.csv"
    )


def test_readme_mentioning_pii_words_is_not_deleted(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/README.md"
    storage.write_bytes(key, b"Do not drop name, address or SSN in landing files.\n")
    results = land_files(storage)
    assert results[0]["status"] == "quarantined"
    assert storage.exists(key)
    assert storage.read_bytes(key).startswith(b"Do not drop name")
    assert _payload_copies(storage, "README.md") == []
    reason = json.loads(
        storage.read_bytes(f"quarantine/unknown/{results[0]['checksum']}/reason.json").decode()
    )
    assert reason["pii_columns"] == []
    assert reason["payload_retained"] is False
