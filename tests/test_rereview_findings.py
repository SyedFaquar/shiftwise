"""End-to-end regressions for the PR #3 re-review findings."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pyarrow.parquet as pq
import pytest

from shiftwise_pipeline.contracts import pii_columns, validate_file
from shiftwise_pipeline.extract_bls import BLS_STATE_KEY, extract_bls
from shiftwise_pipeline.extract_supabase import extract_supabase
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.storage import LocalStorage
from shiftwise_sim.supabase_loader import build_upsert_sql, load_operational_tables

HR_HEADER = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state"
WORKER_A = "wrk_0123456789abcdef01234567"
TRANSFER_ID = "xfr_0123456789abcdef01234567"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows),
        encoding="utf-8",
    )


def _read_raw_rows(storage: LocalStorage, prefix: str) -> list[dict]:
    rows: list[dict] = []
    for key in storage.list_keys(prefix):
        if key.endswith(".parquet"):
            rows.extend(pq.read_table(storage.root / key).to_pylist())
    return rows


def test_rereview_01_changed_and_new_rows_reach_raw(tmp_path: Path) -> None:
    operational = tmp_path / "operational"
    storage = LocalStorage(tmp_path / "store")
    employer = {
        "employer_id": "emp_northstar_mart",
        "employer_name": "Northstar Mart",
        "industry": "retail",
        "state": "PA",
        "headcount": 10,
        "pay_frequency": "biweekly",
        "go_live_date": "2024-01-15",
        "is_largest_client": False,
        "updated_at": "2026-01-01T00:00:01+00:00",
    }
    transfer = {
        "transfer_id": TRANSFER_ID,
        "worker_id": WORKER_A,
        "employer_id": "emp_northstar_mart",
        "transfer_ts": "2024-03-01T18:00:00+00:00",
        "amount_usd": 40.0,
        "fee_usd": 2.99,
        "status": "settled",
        "updated_at": "2026-01-01T00:00:02+00:00",
    }
    for table in ("workers", "shifts", "payroll_runs", "payroll_lines"):
        _write_jsonl(operational / f"{table}.jsonl", [])
    _write_jsonl(operational / "employers.jsonl", [employer])
    _write_jsonl(operational / "transfers.jsonl", [transfer])

    def fetch_rows(table_name: str, _cutoff: datetime) -> list[dict]:
        path = operational / f"{table_name}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

    extract_supabase(
        storage=storage,
        fetch_rows=fetch_rows,
        extracted_at=datetime(2026, 2, 1, tzinfo=UTC),
        batch_id="batch_one",
    )

    transfer["fee_usd"] = 3.99
    transfer["updated_at"] = "2026-01-01T00:00:00+00:00"
    new_employer = dict(employer)
    new_employer["employer_id"] = "emp_harbor_pine_retail"
    new_employer["employer_name"] = "Harbor Pine"
    new_employer["updated_at"] = "2026-03-01T00:00:00+00:00"
    _write_jsonl(operational / "transfers.jsonl", [transfer])
    _write_jsonl(operational / "employers.jsonl", [employer, new_employer])

    extract_supabase(
        storage=storage,
        fetch_rows=fetch_rows,
        extracted_at=datetime(2026, 3, 1, tzinfo=UTC),
        batch_id="batch_two",
    )

    transfers = _read_raw_rows(storage, "raw/supabase/transfers/")
    employers = _read_raw_rows(storage, "raw/supabase/employers/")
    assert any(row["transfer_id"] == TRANSFER_ID and row["fee_usd"] == 3.99 for row in transfers)
    assert any(row["employer_id"] == "emp_harbor_pine_retail" for row in employers)

    sql = build_upsert_sql("transfers", ["transfer_id", "fee_usd", "amount_usd"])
    assert "NOW()" in sql
    assert "IS DISTINCT FROM" in sql


@pytest.mark.parametrize(
    "column",
    ["FirstName", "PhoneNumber", "SocialSecurityNumber", "surname", "birthdate"],
)
def test_rereview_02_camelcase_and_alias_pii_are_rejected(column: str) -> None:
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


def test_rereview_02_unknown_folder_does_not_copy_payload(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/misc/workers.csv"
    payload = b"worker_id,ssn\nwrk_0123456789abcdef01234567,000-00-0000\n"
    storage.write_bytes(key, payload)
    results = land_files(storage)
    checksum = results[0]["checksum"]
    assert results[0]["status"] == "quarantined"
    assert not storage.exists(key)
    assert not storage.exists(f"quarantine/unknown/{checksum}/workers.csv")
    reason = json.loads(storage.read_bytes(f"quarantine/unknown/{checksum}/reason.json").decode())
    assert "000-00-0000" not in json.dumps(reason)
    assert reason["payload_retained"] is False


def test_rereview_03_loader_redacts_password_fragments(monkeypatch: pytest.MonkeyPatch) -> None:
    password = "s3creter2pw"
    db_url = f"postgresql://shiftwise:s3cre@{password}@localhost:5432/shiftwise"
    monkeypatch.setenv("SUPABASE_DB_URL", db_url)

    def boom(_url: str):
        raise RuntimeError("failed to resolve host 'ter2pw@localhost'")

    monkeypatch.setattr("psycopg.connect", boom)
    with pytest.raises(RuntimeError, match="Supabase load failed") as exc:
        load_operational_tables(Path("."))
    message = str(exc.value)
    assert "ter2pw" not in message
    assert password not in message
    assert db_url not in message


@pytest.mark.parametrize(
    ("file_name", "payload"),
    [
        (
            "client_hr_extract_bad.json",
            b'[{"employer_id":"emp_northstar_mart","worker_id":[1],'
            b'"hired_date":"2024-01-15","terminated_date":null,'
            b'"hourly_wage_usd":16.5,"state":"PA"}]',
        ),
        (
            "client_hr_extract_wage_list.json",
            b'[{"employer_id":"emp_northstar_mart","worker_id":"'
            + WORKER_A.encode()
            + b'","hired_date":"2024-01-15","terminated_date":null,'
            b'"hourly_wage_usd":[1],"state":"PA"}]',
        ),
        (
            "client_hr_extract_wage_obj.json",
            b'[{"employer_id":"emp_northstar_mart","worker_id":"'
            + WORKER_A.encode()
            + b'","hired_date":"2024-01-15","terminated_date":null,'
            b'"hourly_wage_usd":{},"state":"PA"}]',
        ),
    ],
)
def test_rereview_04_malformed_values_quarantine(
    tmp_path: Path, file_name: str, payload: bytes
) -> None:
    storage = LocalStorage(tmp_path)
    storage.write_bytes(f"landing/client_hr_extract/{file_name}", payload)
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        (f"{HR_HEADER}\nemp_northstar_mart,{WORKER_A},2024-01-15,,16.50,PA\n").encode(),
    )
    results = land_files(storage)
    statuses = {record["file_name"]: record["status"] for record in results}
    assert statuses[file_name] == "quarantined"
    assert statuses["client_hr_extract_2024-01.csv"] == "landed"


def test_rereview_04_oversized_csv_field_quarantines(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    huge = "x" * 131073
    payload = (f"{HR_HEADER}\nemp_northstar_mart,{WORKER_A},2024-01-15,,16.50,{huge}\n").encode()
    storage.write_bytes("landing/client_hr_extract/client_hr_extract_huge.csv", payload)
    results = land_files(storage)
    assert results[0]["status"] == "quarantined"


def test_rereview_05_partial_bls_series_are_rejected(tmp_path: Path) -> None:
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [
                {
                    "seriesID": "JTS440000000000000QUR",
                    "data": [{"year": "2026", "period": "M01", "value": "2.6"}],
                },
                {"seriesID": "JTS720000000000000QUR", "data": []},
                {"seriesID": "JTS810000000000000QUR", "data": []},
            ]
        },
    }
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=payload))
    )
    with pytest.raises(RuntimeError, match="empty series"):
        extract_bls(
            storage=LocalStorage(tmp_path),
            client=client,
            extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
            api_key="",
            end_year=2026,
        )
    assert not LocalStorage(tmp_path).list_keys("raw/public/bls/")


def test_rereview_06_redropped_pii_file_is_removed(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_pii.csv"
    payload = (
        Path(__file__).resolve().parent / "fixtures" / "landing" / "client_hr_extract_pii.csv"
    ).read_bytes()
    storage.write_bytes(key, payload)
    land_files(storage)
    assert not storage.exists(key)
    storage.write_bytes(key, payload)
    land_files(storage)
    assert storage.list_keys("landing/") == []


def test_rereview_07_failed_audit_write_keeps_landing_file(tmp_path: Path) -> None:
    class FailingStorage(LocalStorage):
        def write_bytes(self, key: str, data: bytes) -> None:
            if key.endswith("reason.json") or key == "state/manifest.jsonl":
                raise OSError("audit write failed")
            super().write_bytes(key, data)

    storage = FailingStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_pii.csv"
    payload = (
        Path(__file__).resolve().parent / "fixtures" / "landing" / "client_hr_extract_pii.csv"
    ).read_bytes()
    storage.write_bytes(key, payload)
    with pytest.raises(OSError, match="audit write failed"):
        land_files(storage)
    assert storage.exists(key)


def test_rereview_07_benign_columns_are_not_pii() -> None:
    assert pii_columns(["email_opt_in", "ip_address"]) == []
    payload = (
        f"{HR_HEADER},email_opt_in,ip_address\n"
        f"emp_northstar_mart,{WORKER_A},2024-01-15,,16.50,PA,true,203.0.113.10\n"
    ).encode()
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        payload,
        "client_hr_extract",
    )
    assert not result.ok
    assert result.pii_columns == []
    assert "email_opt_in" in result.extra_columns
    assert "ip_address" in result.extra_columns


def test_rereview_08_csv_and_json_do_not_create_endless_versions(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    csv_payload = (f"{HR_HEADER}\nemp_northstar_mart,{WORKER_A},2024-01-15,,16.50,PA\n").encode()
    json_payload = json.dumps(
        [
            {
                "employer_id": "emp_northstar_mart",
                "worker_id": WORKER_A,
                "hired_date": "2024-01-15",
                "terminated_date": None,
                "hourly_wage_usd": 16.5,
                "state": "PA",
            }
        ]
    ).encode()
    storage.write_bytes("landing/client_hr_extract/2024-01.csv", csv_payload)
    storage.write_bytes("landing/client_hr_extract/2024-01.json", json_payload)
    for _ in range(3):
        land_files(storage)
    versions = [
        (record["coverage_key"], record["version"])
        for record in __import__(
            "shiftwise_pipeline.manifest", fromlist=["load_manifest"]
        ).load_manifest(storage)
        if record["status"] == "landed"
    ]
    assert versions == [
        ("client_hr_extract/2024-01.csv", "v1"),
        ("client_hr_extract/2024-01.json", "v1"),
    ]


def test_rereview_09_schema_drift_raises(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)

    def fetch_rows(table_name: str, _cutoff: datetime) -> list[dict]:
        if table_name != "employers":
            return []
        return [
            {
                "employer_id": "emp_northstar_mart",
                "employer_name": "Northstar Mart",
                "industry": "retail",
                "state": "PA",
                "headcount": 10,
                "pay_frequency": "biweekly",
                "go_live_date": "2024-01-15",
                "is_largest_client": False,
                "updated_at": "2026-01-01T00:00:01+00:00",
                "new_source_column": "surprise",
            }
        ]

    with pytest.raises(RuntimeError, match="schema drift"):
        extract_supabase(
            storage=storage,
            fetch_rows=fetch_rows,
            extracted_at=datetime(2026, 2, 1, tzinfo=UTC),
            batch_id="batch_drift",
        )


def test_rereview_10_bls_reconciles_orphaned_raw_file(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [
                {
                    "seriesID": "JTS440000000000000QUR",
                    "data": [{"year": "2026", "period": "M01", "value": "2.6"}],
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
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=payload))
    )
    first = extract_bls(
        storage=storage,
        client=client,
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    storage.delete(BLS_STATE_KEY)
    second = extract_bls(
        storage=storage,
        client=httpx.Client(
            transport=httpx.MockTransport(lambda _request: httpx.Response(200, json=payload))
        ),
        extracted_at=datetime(2026, 12, 26, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    assert first["wrote_file"] is True
    assert second["wrote_file"] is False
    assert second["object_key"] == first["object_key"]
    assert len([key for key in storage.list_keys("raw/public/bls/") if key.endswith(".json")]) == 1


def test_rereview_11_terraform_docs_require_local_execution() -> None:
    readme = (
        Path(__file__).resolve().parents[1] / "infra" / "terraform" / "r2" / "README.md"
    ).read_text(encoding="utf-8")
    assert "local execution mode" in readme
    assert "CLOUDFLARE_API_TOKEN" in readme
