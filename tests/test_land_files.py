"""Landing, quarantine, versioning, and manifest behavior."""

from __future__ import annotations

import json
from pathlib import Path

from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.manifest import load_manifest
from shiftwise_pipeline.storage import LocalStorage

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "landing"


def _drop(storage: LocalStorage, key: str, fixture_name: str) -> None:
    storage.write_bytes(key, (FIXTURES / fixture_name).read_bytes())


def test_good_file_lands_and_writes_manifest(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    _drop(storage, key, "client_hr_extract_good.csv")

    results = land_files(storage)
    assert len(results) == 1
    assert results[0]["status"] == "landed"
    assert results[0]["version"] == "v1"
    raw_key = (
        "raw/files/client_hr_extract/client_hr_extract/"
        "client_hr_extract_2024-01.csv/v1/client_hr_extract_2024-01.csv"
    )
    assert storage.exists(raw_key)
    assert storage.read_bytes(raw_key) == storage.read_bytes(key)

    manifest = load_manifest(storage)
    assert len(manifest) == 1
    assert manifest[0]["file_name"] == "client_hr_extract_2024-01.csv"
    assert manifest[0]["status"] == "landed"
    assert manifest[0]["checksum"] == results[0]["checksum"]
    assert "received_at" in manifest[0]


def test_duplicate_checksum_is_skipped(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    _drop(storage, key, "client_hr_extract_good.csv")

    first = land_files(storage)
    second = land_files(storage)
    assert first[0]["status"] == "landed"
    assert second[0]["status"] == "skipped_duplicate"
    assert len(load_manifest(storage)) == 1
    raw_keys = storage.list_keys("raw/files/")
    assert raw_keys == [
        "raw/files/client_hr_extract/client_hr_extract/"
        "client_hr_extract_2024-01.csv/v1/client_hr_extract_2024-01.csv"
    ]


def test_corrected_file_lands_as_v2(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    _drop(storage, key, "client_hr_extract_good.csv")
    land_files(storage)

    _drop(storage, key, "client_hr_extract_v2.csv")
    results = land_files(storage)
    assert results[0]["status"] == "landed"
    assert results[0]["version"] == "v2"
    prefix = "raw/files/client_hr_extract/client_hr_extract/client_hr_extract_2024-01.csv"
    assert storage.exists(f"{prefix}/v1/client_hr_extract_2024-01.csv")
    assert storage.exists(f"{prefix}/v2/client_hr_extract_2024-01.csv")
    versions = [record["version"] for record in load_manifest(storage)]
    assert versions == ["v1", "v2"]


def test_contract_failure_quarantines_with_reason(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    _drop(storage, key, "client_hr_extract_missing_column.csv")

    results = land_files(storage)
    assert results[0]["status"] == "quarantined"
    checksum = results[0]["checksum"]
    reason_key = f"quarantine/client_hr_extract/{checksum}/reason.json"
    assert storage.exists(f"quarantine/client_hr_extract/{checksum}/client_hr_extract_2024-01.csv")
    reason = json.loads(storage.read_bytes(reason_key).decode("utf-8"))
    assert reason["failures"]
    assert any("hourly_wage_usd" in failure for failure in reason["failures"])
    assert load_manifest(storage)[0]["status"] == "quarantined"
    assert not storage.list_keys("raw/files/")


def test_retyped_and_pii_files_are_quarantined(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    _drop(
        storage,
        "landing/client_hr_extract/client_hr_extract_retyped.csv",
        "client_hr_extract_retyped.csv",
    )
    _drop(
        storage,
        "landing/client_hr_extract/client_hr_extract_pii.csv",
        "client_hr_extract_pii.csv",
    )
    results = land_files(storage)
    statuses = {record["file_name"]: record["status"] for record in results}
    assert statuses["client_hr_extract_retyped.csv"] == "quarantined"
    assert statuses["client_hr_extract_pii.csv"] == "quarantined"
    assert not storage.list_keys("raw/files/")


def test_new_column_is_rejected_without_copying_payload(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    _drop(storage, key, "client_hr_extract_new_column.csv")
    results = land_files(storage)
    checksum = results[0]["checksum"]
    assert results[0]["status"] == "quarantined"
    assert storage.exists(key)
    assert not storage.list_keys("raw/files/")
    assert not storage.exists(
        f"quarantine/client_hr_extract/{checksum}/client_hr_extract_2024-01.csv"
    )
    reason = json.loads(
        storage.read_bytes(f"quarantine/client_hr_extract/{checksum}/reason.json").decode("utf-8")
    )
    assert reason["payload_retained"] is False
    assert any("count=1" in failure for failure in reason["failures"])
    assert all("home_store" not in failure for failure in reason["failures"])
