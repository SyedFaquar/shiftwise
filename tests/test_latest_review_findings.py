"""Regressions for the latest PR #3 pre-merge review."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pyarrow.parquet as pq
import pytest

from shiftwise_pipeline.contracts import coverage_key, pii_columns, validate_file
from shiftwise_pipeline.extract_bls import BLS_STATE_KEY, extract_bls
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.manifest import load_manifest
from shiftwise_pipeline.storage import LocalStorage

HR_HEADER = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state"
WORKER_A = "wrk_0123456789abcdef01234567"
WORKER_B = "wrk_89abcdef0123456789abcdef"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "landing"
PII_ALIASES = (
    "firstname",
    "lastname",
    "fullname",
    "phonenumber",
    "emailaddress",
    "socialsecuritynumber",
    "dateofbirth",
    "middle_name",
    "legal_name",
    "e_mail",
    "ssn1",
)


def _hr_csv(worker_id: str = WORKER_A, wage: str = "16.50") -> bytes:
    row = f"emp_northstar_mart,{worker_id},2024-01-15,,{wage},PA"
    return f"{HR_HEADER}\n{row}\n".encode()


def _payload_copies(storage: LocalStorage, file_name: str) -> list[str]:
    return [key for key in storage.list_keys("quarantine/") if Path(key).name == file_name]


def _bls_client(value: str) -> httpx.Client:
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [
                {
                    "seriesID": "JTS440000000000000QUR",
                    "data": [{"year": "2026", "period": "M01", "value": value}],
                },
                {
                    "seriesID": "JTS720000000000000QUR",
                    "data": [{"year": "2026", "period": "M01", "value": "4.0"}],
                },
                {
                    "seriesID": "JTS810000000000000QUR",
                    "data": [{"year": "2026", "period": "M01", "value": "2.4"}],
                },
            ]
        },
    }
    return httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=payload))
    )


def test_review_latest_01_unknown_folder_and_readme_stay_in_landing(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    hr_key = "landing/client_hr/2024-01.csv"
    readme_key = "landing/README.md"
    storage.write_bytes(hr_key, (FIXTURES / "client_hr_extract_good.csv").read_bytes())
    storage.write_bytes(readme_key, b"Drop client files under landing/client_hr_extract/.\n")

    results = land_files(storage)
    statuses = {record["source_key"]: record["status"] for record in results}
    assert statuses[hr_key] == "quarantined"
    assert statuses[readme_key] == "quarantined"
    assert storage.exists(hr_key)
    assert storage.exists(readme_key)
    assert not storage.list_keys("raw/files/")
    assert _payload_copies(storage, "2024-01.csv") == []
    assert _payload_copies(storage, "README.md") == []

    manifest = load_manifest(storage)
    assert {record["source_key"] for record in manifest} == {hr_key, readme_key}
    for record in results:
        reason_key = f"quarantine/{record['file_type']}/{record['checksum']}/reason.json"
        assert storage.exists(reason_key)
        reason = json.loads(storage.read_bytes(reason_key).decode("utf-8"))
        assert reason["payload_retained"] is False
        assert reason["failures"]


@pytest.mark.parametrize("column", PII_ALIASES)
def test_review_latest_02_compact_pii_aliases_are_rejected(column: str) -> None:
    matched = pii_columns([column])
    assert matched
    assert column not in matched or column == column.lower()
    payload = (
        f"{HR_HEADER},{column}\nemp_northstar_mart,{WORKER_A},2024-01-15,,16.50,PA,secret\n"
    ).encode()
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        payload,
        "client_hr_extract",
    )
    assert not result.ok
    assert result.pii_columns
    assert column not in result.pii_columns or column == column.lower()


def test_review_latest_02_nested_json_extra_columns_and_unparseable_ssn(
    tmp_path: Path,
) -> None:
    storage = LocalStorage(tmp_path)
    nested_key = "landing/client_hr_extract/client_hr_extract_nested.json"
    extra_key = "landing/client_hr_extract/client_hr_extract_extra.csv"
    bad_csv_key = "landing/client_hr_extract/client_hr_extract_latin1.csv"
    txt_key = "landing/client_hr_extract/client_hr_extract_pii.txt"
    good_key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"

    nested_payload = json.dumps(
        [
            {
                "employer_id": "emp_northstar_mart",
                "worker_id": WORKER_A,
                "hired_date": "2024-01-15",
                "terminated_date": None,
                "hourly_wage_usd": 16.5,
                "state": "PA",
                "contact": {"email": "a@b.com"},
            }
        ]
    ).encode()
    extra_payload = (
        f"{HR_HEADER},home_store\nemp_northstar_mart,{WORKER_A},2024-01-15,,16.50,PA,store_12\n"
    ).encode()
    latin1_payload = "employer_id,ssn\n".encode("latin-1") + b"\xff\xfeemp,000-00-0000\n"
    txt_payload = b"employer_id,ssn\nemp_northstar_mart,000-00-0000\n"

    storage.write_bytes(nested_key, nested_payload)
    storage.write_bytes(extra_key, extra_payload)
    storage.write_bytes(bad_csv_key, latin1_payload)
    storage.write_bytes(txt_key, txt_payload)
    storage.write_bytes(good_key, _hr_csv())

    nested = validate_file(nested_key, nested_payload, "client_hr_extract")
    extra = validate_file(extra_key, extra_payload, "client_hr_extract")
    assert not nested.ok
    assert "email" in nested.pii_columns or "contact" in nested.extra_columns
    assert not extra.ok
    assert "home_store" in extra.extra_columns

    results = land_files(storage)
    by_name = {record["file_name"]: record for record in results}
    assert by_name["client_hr_extract_2024-01.csv"]["status"] == "landed"
    for file_name in (
        "client_hr_extract_nested.json",
        "client_hr_extract_extra.csv",
        "client_hr_extract_latin1.csv",
        "client_hr_extract_pii.txt",
    ):
        assert by_name[file_name]["status"] == "quarantined"
        assert _payload_copies(storage, file_name) == []
        assert not any(file_name in key for key in storage.list_keys("raw/"))

    assert storage.exists(extra_key)
    assert not storage.exists(nested_key)
    assert not storage.exists(bad_csv_key)
    assert not storage.exists(txt_key)
    assert storage.exists(
        "raw/files/client_hr_extract/client_hr_extract/"
        "client_hr_extract_2024-01.csv/v1/client_hr_extract_2024-01.csv"
    )


def test_review_latest_03_filename_type_does_not_collide_across_employers(
    tmp_path: Path,
) -> None:
    storage = LocalStorage(tmp_path)
    key_a = "landing/emp_a/client_hr_extract_2024-01.csv"
    key_b = "landing/emp_b/client_hr_extract_2024-01.csv"
    storage.write_bytes(key_a, _hr_csv())
    storage.write_bytes(key_b, _hr_csv(WORKER_B, "17.00"))

    assert coverage_key(key_a, "client_hr_extract") == "emp_a/client_hr_extract_2024-01.csv"
    assert coverage_key(key_b, "client_hr_extract") == "emp_b/client_hr_extract_2024-01.csv"

    first = land_files(storage)
    versions = {(record["coverage_key"], record["version"]) for record in first}
    assert versions == {
        ("emp_a/client_hr_extract_2024-01.csv", "v1"),
        ("emp_b/client_hr_extract_2024-01.csv", "v1"),
    }
    assert storage.exists(
        "raw/files/client_hr_extract/emp_a/client_hr_extract_2024-01.csv/"
        "v1/client_hr_extract_2024-01.csv"
    )
    assert storage.exists(
        "raw/files/client_hr_extract/emp_b/client_hr_extract_2024-01.csv/"
        "v1/client_hr_extract_2024-01.csv"
    )

    second = land_files(storage)
    assert {record["status"] for record in second} == {"skipped_duplicate"}
    landed = [record for record in load_manifest(storage) if record["status"] == "landed"]
    assert [record["version"] for record in landed] == ["v1", "v1"]
    raw_keys = storage.list_keys("raw/files/")
    assert len(raw_keys) == 2


def test_review_latest_04_corrupt_parquet_and_huge_json_do_not_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalStorage(tmp_path)
    parquet_key = "landing/client_hr_extract/client_hr_extract_corrupt.parquet"
    json_key = "landing/client_hr_extract/client_hr_extract_huge.json"
    good_key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    storage.write_bytes(parquet_key, b"PAR1not-a-real-parquet-file")
    huge = "1" + ("0" * 400)
    storage.write_bytes(
        json_key,
        (
            '[{"employer_id":"emp_northstar_mart","worker_id":"'
            + WORKER_A
            + '","hired_date":"2024-01-15","terminated_date":null,'
            + f'"hourly_wage_usd":{huge},"state":"PA"}}]'
        ).encode(),
    )
    storage.write_bytes(good_key, _hr_csv())

    def boom(_source):
        raise OSError("corrupt parquet footer")

    monkeypatch.setattr(pq, "read_table", boom)
    parquet_result = validate_file(
        parquet_key,
        storage.read_bytes(parquet_key),
        "client_hr_extract",
    )
    assert not parquet_result.ok
    assert parquet_result.parsed is False
    monkeypatch.undo()

    huge_result = validate_file(json_key, storage.read_bytes(json_key), "client_hr_extract")
    assert not huge_result.ok

    monkeypatch.setattr(pq, "read_table", boom)
    results = land_files(storage)
    statuses = {record["file_name"]: record["status"] for record in results}
    assert statuses["client_hr_extract_corrupt.parquet"] == "quarantined"
    assert statuses["client_hr_extract_huge.json"] == "quarantined"
    assert statuses["client_hr_extract_2024-01.csv"] == "landed"
    assert storage.exists(parquet_key)
    assert storage.exists(json_key)
    assert _payload_copies(storage, "client_hr_extract_corrupt.parquet") == []
    assert _payload_copies(storage, "client_hr_extract_huge.json") == []
    assert storage.exists(
        "raw/files/client_hr_extract/client_hr_extract/"
        "client_hr_extract_2024-01.csv/v1/client_hr_extract_2024-01.csv"
    )


def test_review_latest_05_bls_revert_writes_new_version_and_crash_recovery_holds(
    tmp_path: Path,
) -> None:
    storage = LocalStorage(tmp_path)
    first = extract_bls(
        storage=storage,
        client=_bls_client("2.6"),
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    second = extract_bls(
        storage=storage,
        client=_bls_client("2.8"),
        extracted_at=datetime(2026, 12, 26, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    third = extract_bls(
        storage=storage,
        client=_bls_client("2.6"),
        extracted_at=datetime(2026, 12, 27, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    assert first["wrote_file"] is True
    assert second["wrote_file"] is True
    assert third["wrote_file"] is True
    assert third["object_key"] != first["object_key"]
    latest = json.loads(storage.read_bytes(third["object_key"]).decode("utf-8"))
    retail = next(row for row in latest["rows"] if row["industry"] == "retail")
    assert retail["quits_rate"] == 2.6
    state = json.loads(storage.read_bytes(BLS_STATE_KEY).decode("utf-8"))
    assert state["object_key"] == third["object_key"]
    assert state["content_hash"]
    newest = max(
        storage.list_keys("raw/public/bls/"),
        key=lambda key: json.loads(storage.read_bytes(key).decode("utf-8"))["extracted_at"],
    )
    newest_payload = json.loads(storage.read_bytes(newest).decode("utf-8"))
    newest_retail = next(row for row in newest_payload["rows"] if row["industry"] == "retail")
    assert newest_retail["quits_rate"] == 2.6

    storage.delete(BLS_STATE_KEY)
    recovered = extract_bls(
        storage=storage,
        client=_bls_client("2.6"),
        extracted_at=datetime(2026, 12, 28, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    assert recovered["wrote_file"] is False
    assert recovered["object_key"] == third["object_key"]
