"""Regression tests for the 21 pre-merge Phase 2 review findings."""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from shiftwise_pipeline.config import load_pipeline_config
from shiftwise_pipeline.contracts import validate_file
from shiftwise_pipeline.extract_bls import extract_bls, normalize_jolts
from shiftwise_pipeline.extract_supabase import (
    extract_table,
    fetch_local_rows,
    rows_to_parquet_bytes,
)
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.manifest import load_manifest
from shiftwise_pipeline.redact import redact_text
from shiftwise_pipeline.storage import LocalStorage, sha256_bytes
from shiftwise_pipeline.watermarks import save_watermarks
from shiftwise_sim.config import load_simulation_config
from shiftwise_sim.engine import run_simulation
from shiftwise_sim.writer import read_jsonl

HR_HEADER = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state"
WORKER_A = "wrk_0123456789abcdef01234567"
WORKER_B = "wrk_89abcdef0123456789abcdef"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SMALL_CONFIG = FIXTURES / "employers_small.yaml"
SIMULATION_CONFIG = Path(__file__).resolve().parents[1] / "simulator" / "config" / "simulation.yaml"


def _hr_csv(*rows: str, header: str = HR_HEADER) -> bytes:
    return (header + "\n" + "\n".join(rows) + "\n").encode()


def _hr_row(worker_id: str = WORKER_A, wage: str = "16.50") -> str:
    return f"emp_northstar_mart,{worker_id},2024-01-15,,{wage},PA"


def test_finding_01_normalized_pii_columns_are_hard_rejected() -> None:
    for header_suffix in ("First Name", "  ssn", "email_address"):
        result = validate_file(
            "landing/client_hr_extract/client_hr_extract_2024-01.csv",
            _hr_csv(_hr_row() + ",x", header=f"{HR_HEADER},{header_suffix}"),
            "client_hr_extract",
        )
        assert not result.ok
        assert result.pii_columns
        assert not result.warnings or all("PII" not in warning for warning in result.warnings)
        assert any("Forbidden PII columns" in failure for failure in result.failures)


def test_finding_02_pii_payload_is_not_persisted(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_pii.csv"
    payload = (
        Path(__file__).resolve().parent / "fixtures" / "landing" / "client_hr_extract_pii.csv"
    ).read_bytes()
    storage.write_bytes(key, payload)
    results = land_files(storage)
    checksum = results[0]["checksum"]
    assert results[0]["status"] == "quarantined"
    assert not storage.exists(key)
    assert not storage.exists(f"quarantine/client_hr_extract/{checksum}/client_hr_extract_pii.csv")
    reason = json.loads(
        storage.read_bytes(f"quarantine/client_hr_extract/{checksum}/reason.json").decode()
    )
    assert reason["pii_columns"]
    assert reason["payload_retained"] is False
    assert "000-00-0000" not in json.dumps(reason)
    assert not storage.list_keys("raw/")


@pytest.mark.parametrize(
    "password",
    ["p@ss", "p:ss", "p/ss", "p#ss", "p?ss", "p%ss"],
)
def test_finding_03_redacts_passwords_with_reserved_characters(password: str) -> None:
    url = f"postgresql://shiftwise:{password}@localhost:5432/shiftwise"
    leaked = f"failed to resolve host '{password.split('@')[-1]}@localhost'"
    redacted = redact_text(f"could not connect to {url}; {leaked}", extra_credentials=[url])
    assert password not in redacted
    assert "localhost" in redacted or "[REDACTED]" in redacted
    assert url not in redacted


def test_finding_04_updated_at_is_write_time_not_business_date(tmp_path: Path) -> None:
    config = load_simulation_config(
        employers_path=SMALL_CONFIG,
        simulation_path=SIMULATION_CONFIG,
        output_dir=tmp_path / "output",
        seed=20240101,
    )
    result = run_simulation(config, load_supabase=False)
    shifts = read_jsonl(result.output_dir / "operational" / "shifts.jsonl")
    workers = read_jsonl(result.output_dir / "operational" / "workers.jsonl")
    assert shifts
    assert all(row["updated_at"] != f"{row['shift_date']}T00:00:00+00:00" for row in shifts)
    terminated = [row for row in workers if row["terminated_date"]]
    if terminated:
        assert all(
            row["updated_at"] != f"{row['terminated_date']}T00:00:00+00:00" for row in terminated
        )
    stamps = [row["updated_at"] for row in shifts]
    assert stamps == sorted(stamps)


def test_finding_05_late_overlap_rows_are_written(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    watermark = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    late = watermark - timedelta(minutes=20)
    save_watermarks(storage, {"employers": watermark.isoformat()})

    def fetch_rows(table_name: str, cutoff: datetime) -> list[dict]:
        if table_name != "employers":
            return []
        return [
            {
                "employer_id": "emp_late_arrival",
                "employer_name": "Late Arrival",
                "industry": "retail",
                "state": "PA",
                "headcount": 3,
                "pay_frequency": "weekly",
                "go_live_date": "2024-01-15",
                "is_largest_client": False,
                "updated_at": late.isoformat(),
            }
        ]

    result = extract_table(
        storage=storage,
        table_name="employers",
        fetch_rows=fetch_rows,
        watermarks={"employers": watermark.isoformat()},
        extracted_at=watermark + timedelta(hours=2),
        batch_id="batch_late",
    )
    assert result["wrote_file"] is True
    assert result["row_count"] == 1
    assert result["watermark"] == watermark.isoformat()


def test_finding_06_employer_subpaths_do_not_collide(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    payload_a = _hr_csv(_hr_row())
    payload_b = _hr_csv(_hr_row(WORKER_B, "17.00"))
    storage.write_bytes("landing/client_hr_extract/emp_a/2024-01.csv", payload_a)
    storage.write_bytes("landing/client_hr_extract/emp_b/2024-01.csv", payload_b)
    results = land_files(storage)
    versions = {(record["coverage_key"], record["version"]) for record in results}
    assert ("client_hr_extract/emp_a/2024-01.csv", "v1") in versions
    assert ("client_hr_extract/emp_b/2024-01.csv", "v1") in versions
    assert storage.exists(
        "raw/files/client_hr_extract/client_hr_extract/emp_a/2024-01.csv/v1/2024-01.csv"
    )
    assert storage.exists(
        "raw/files/client_hr_extract/client_hr_extract/emp_b/2024-01.csv/v1/2024-01.csv"
    )


def test_finding_07_revert_lands_as_new_version(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    payload_a = _hr_csv(_hr_row(wage="16.50"))
    payload_b = _hr_csv(_hr_row(wage="18.00"))
    storage.write_bytes(key, payload_a)
    land_files(storage)
    storage.write_bytes(key, payload_b)
    land_files(storage)
    storage.write_bytes(key, payload_a)
    results = land_files(storage)
    assert results[0]["status"] == "landed"
    assert results[0]["version"] == "v3"
    versions = [record["version"] for record in load_manifest(storage)]
    assert versions == ["v1", "v2", "v3"]


def test_finding_08_orphaned_raw_write_is_reconciled(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    payload = _hr_csv(_hr_row())
    storage.write_bytes(key, payload)
    raw_key = (
        "raw/files/client_hr_extract/client_hr_extract/"
        "client_hr_extract_2024-01.csv/v1/client_hr_extract_2024-01.csv"
    )
    storage.write_bytes(raw_key, payload)
    results = land_files(storage)
    assert results[0]["status"] == "landed"
    assert results[0]["version"] == "v1"
    assert results[0]["reconciled"] is True
    assert load_manifest(storage)[0]["checksum"] == sha256_bytes(payload)


def test_finding_09_malformed_json_is_quarantined_without_crashing(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_bad.json",
        b"[1, 2]",
    )
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _hr_csv(_hr_row()),
    )
    results = land_files(storage)
    statuses = {record["file_name"]: record["status"] for record in results}
    assert statuses["client_hr_extract_bad.json"] == "quarantined"
    assert statuses["client_hr_extract_2024-01.csv"] == "landed"


def test_finding_10_bls_missing_sentinels_do_not_crash() -> None:
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [
                {
                    "seriesID": "JTS440000000000000QUR",
                    "data": [
                        {"year": "2024", "period": "M01", "value": "-"},
                        {"year": "2024", "period": "M02", "value": "2.7"},
                    ],
                }
            ]
        },
    }
    normalized = normalize_jolts(payload, datetime(2026, 12, 25, tzinfo=UTC))
    rates = [row["quits_rate"] for row in normalized["rows"]]
    assert None in rates
    assert 2.7 in rates
    assert normalized["skipped_missing"] == 1


def test_finding_11_bls_end_year_defaults_to_current_utc_year(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, str] = {}

    def handler(request):
        body = json.loads(request.content.decode())
        captured["endyear"] = body["endyear"]
        return __import__("httpx").Response(
            200,
            json={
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
            },
        )

    import httpx

    client = httpx.Client(transport=httpx.MockTransport(handler))
    extract_bls(
        storage=LocalStorage(tmp_path),
        client=client,
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
    )
    assert captured["endyear"] == "2026"


def test_finding_12_bls_hash_idempotent_and_same_day_revision(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)

    def client_for(value: str):
        import httpx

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

    first = extract_bls(
        storage=storage,
        client=client_for("2.6"),
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    later_same = extract_bls(
        storage=storage,
        client=client_for("2.6"),
        extracted_at=datetime(2026, 12, 26, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    changed = extract_bls(
        storage=storage,
        client=client_for("2.8"),
        extracted_at=datetime(2026, 12, 26, 1, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    changed_again = extract_bls(
        storage=storage,
        client=client_for("2.9"),
        extracted_at=datetime(2026, 12, 26, 2, tzinfo=UTC),
        api_key="",
        end_year=2026,
    )
    assert first["wrote_file"] is True
    assert later_same["wrote_file"] is False
    assert changed["wrote_file"] is True
    assert changed_again["wrote_file"] is True
    assert changed["object_key"] != changed_again["object_key"]
    assert storage.exists(changed["object_key"])
    assert storage.exists(changed_again["object_key"])


def test_finding_13_empty_bls_response_is_rejected(tmp_path: Path) -> None:
    import httpx

    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(
                200, json={"status": "REQUEST_SUCCEEDED", "Results": {"series": []}}
            )
        )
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


def test_finding_14_terraform_workflow_exports_hcp_token() -> None:
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "terraform.yml"
    ).read_text(encoding="utf-8")
    assert "TF_TOKEN_app_terraform_io: ${{ secrets.TF_API_TOKEN }}" in workflow


def test_finding_15_partial_r2_config_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("R2_BUCKET", "shiftwise-analytics")
    monkeypatch.delenv("R2_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("R2_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("R2_ENDPOINT_URL", raising=False)
    monkeypatch.delenv("R2_BUCKET_NAME", raising=False)
    with pytest.raises(RuntimeError, match="Partial R2 configuration"):
        load_pipeline_config()


def test_finding_16_duplicate_grain_keys_are_rejected() -> None:
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _hr_csv(_hr_row(), _hr_row()),
        "client_hr_extract",
    )
    assert not result.ok
    assert any("Duplicate grain key" in failure for failure in result.failures)


def test_finding_17_non_finite_numbers_are_rejected() -> None:
    for wage in ("inf", "-inf", "nan"):
        result = validate_file(
            "landing/client_hr_extract/client_hr_extract_2024-01.csv",
            _hr_csv(_hr_row(wage=wage)),
            "client_hr_extract",
        )
        assert not result.ok


def test_finding_18_dates_with_trailing_garbage_are_rejected() -> None:
    result = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        _hr_csv("emp_northstar_mart,wrk_0123456789abcdef01234567,2024-01-15junk,,16.50,PA"),
        "client_hr_extract",
    )
    assert not result.ok


def test_finding_19_parquet_decimal_amounts_are_accepted() -> None:
    table = pa.table(
        {
            "transfer_id": ["xfr_0123456789abcdef01234567"],
            "worker_id": [WORKER_A],
            "employer_id": ["emp_northstar_mart"],
            "transfer_ts": ["2024-03-01T18:00:00+00:00"],
            "amount_usd": pa.array([Decimal("40.00")], type=pa.decimal128(10, 2)),
            "fee_usd": pa.array([Decimal("2.99")], type=pa.decimal128(10, 2)),
            "status": ["settled"],
        }
    )
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    result = validate_file(
        "landing/settlement/settlement_2024-03-01.parquet",
        buffer.getvalue(),
        "settlement",
    )
    assert result.ok


def test_finding_20_all_null_columns_keep_declared_parquet_types() -> None:
    rows = [
        {
            "worker_id": WORKER_A,
            "employer_id": "emp_northstar_mart",
            "hired_date": "2024-01-15",
            "terminated_date": None,
            "hourly_wage_usd": 16.5,
            "state": "PA",
            "updated_at": "2026-01-01T00:00:01+00:00",
            "_batch_id": "batch",
            "_extracted_at": "2026-01-01T00:00:01+00:00",
        }
    ]
    first = pq.read_table(io.BytesIO(rows_to_parquet_bytes("workers", rows)))
    second = pq.read_table(io.BytesIO(rows_to_parquet_bytes("workers", rows)))
    assert first.schema.field("terminated_date").type == pa.string()
    assert first.schema.field("terminated_date").type == second.schema.field("terminated_date").type


def test_finding_21_first_local_extract_keeps_rows_without_dates(tmp_path: Path) -> None:
    operational = tmp_path / "operational"
    operational.mkdir()
    (operational / "employers.jsonl").write_text(
        json.dumps(
            {
                "employer_id": "emp_northstar_mart",
                "employer_name": "Northstar Mart",
                "industry": "retail",
                "state": "PA",
                "headcount": 10,
                "pay_frequency": "biweekly",
                "is_largest_client": False,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rows = fetch_local_rows(
        operational,
        "employers",
        datetime(1970, 1, 1, tzinfo=UTC),
        include_all=True,
    )
    assert len(rows) == 1
    assert rows[0]["updated_at"]
