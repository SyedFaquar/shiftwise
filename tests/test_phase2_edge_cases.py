"""Phase 2 edge cases: boundaries, empty inputs, malformed data, and retries."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from shiftwise_pipeline.contracts import validate_file
from shiftwise_pipeline.extract_bls import BLS_OBJECT_KEY, extract_bls, fetch_bls_payload
from shiftwise_pipeline.extract_supabase import (
    _row_fingerprint,
    extract_supabase,
    extract_table,
    fetch_local_rows,
    fetch_postgres_rows,
    save_extracted_keys,
)
from shiftwise_pipeline.land_files import land_files
from shiftwise_pipeline.manifest import load_manifest
from shiftwise_pipeline.storage import LocalStorage
from shiftwise_pipeline.watermarks import (
    OVERLAP,
    load_watermarks,
    query_cutoff,
    save_watermarks,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "landing"
HR_HEADER = "employer_id,worker_id,hired_date,terminated_date,hourly_wage_usd,state"
WORKER_A = "wrk_0123456789abcdef01234567"
WORKER_B = "wrk_89abcdef0123456789abcdef"


def _hr_row(
    worker_id: str = WORKER_A,
    wage: str = "16.50",
    hired: str = "2024-01-15",
    terminated: str = "",
) -> str:
    return f"emp_northstar_mart,{worker_id},{hired},{terminated},{wage},PA"


def _employer_row(updated_at: datetime, employer_id: str = "emp_northstar_mart") -> dict[str, Any]:
    return {
        "employer_id": employer_id,
        "employer_name": "Northstar Mart",
        "industry": "retail",
        "state": "PA",
        "headcount": 10,
        "pay_frequency": "biweekly",
        "go_live_date": "2024-01-15",
        "is_largest_client": False,
        "updated_at": updated_at.isoformat(),
    }


def _filtered_fetcher(source_rows: list[dict[str, Any]], table_name: str = "employers"):
    def fetch_rows(name: str, cutoff: datetime) -> list[dict[str, Any]]:
        if name != table_name:
            return []
        return [
            row for row in source_rows if datetime.fromisoformat(str(row["updated_at"])) > cutoff
        ]

    return fetch_rows


def test_query_cutoff_is_exactly_one_hour_before_watermark() -> None:
    watermark = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    assert query_cutoff(watermark) == watermark - OVERLAP
    assert query_cutoff(None).year == 1970


def test_row_at_exact_watermark_is_overlap_only_and_writes_nothing(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    watermark = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    save_watermarks(storage, {"employers": watermark.isoformat()})
    source_rows = [_employer_row(watermark)]
    save_extracted_keys(
        storage, {"employers": {"emp_northstar_mart": _row_fingerprint(source_rows[0])}}
    )
    seen_cutoffs: list[datetime] = []

    def fetch_rows(table_name: str, cutoff: datetime) -> list[dict[str, Any]]:
        seen_cutoffs.append(cutoff)
        return _filtered_fetcher(source_rows)(table_name, cutoff)

    result = extract_table(
        storage=storage,
        table_name="employers",
        fetch_rows=fetch_rows,
        watermarks=load_watermarks(storage),
        extracted_at=watermark + timedelta(hours=2),
        batch_id="batch_boundary",
    )
    assert seen_cutoffs[0] == watermark - OVERLAP
    assert result["wrote_file"] is False
    assert not storage.list_keys("raw/supabase/")
    assert load_watermarks(storage)["employers"] == watermark.isoformat()


def test_row_at_exact_overlap_cutoff_is_excluded(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    watermark = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    cutoff = watermark - OVERLAP
    save_watermarks(storage, {"employers": watermark.isoformat()})
    source_rows = [_employer_row(cutoff)]

    result = extract_table(
        storage=storage,
        table_name="employers",
        fetch_rows=_filtered_fetcher(source_rows),
        watermarks=load_watermarks(storage),
        extracted_at=watermark + timedelta(hours=2),
        batch_id="batch_cutoff",
    )
    assert result["wrote_file"] is False
    assert result["row_count"] == 0


def test_row_just_after_overlap_cutoff_is_fetched_but_not_new(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    watermark = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    just_after_cutoff = watermark - OVERLAP + timedelta(seconds=1)
    save_watermarks(storage, {"employers": watermark.isoformat()})
    source_rows = [_employer_row(just_after_cutoff)]
    fetched: list[dict[str, Any]] = []

    def fetch_rows(table_name: str, cutoff: datetime) -> list[dict[str, Any]]:
        rows = _filtered_fetcher(source_rows)(table_name, cutoff)
        fetched.extend(rows)
        return rows

    result = extract_table(
        storage=storage,
        table_name="employers",
        fetch_rows=fetch_rows,
        watermarks=load_watermarks(storage),
        extracted_at=watermark + timedelta(hours=2),
        batch_id="batch_overlap_only",
    )
    assert fetched
    assert result["wrote_file"] is True


def test_row_one_second_after_watermark_is_new(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    watermark = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    newer = watermark + timedelta(seconds=1)
    save_watermarks(storage, {"employers": watermark.isoformat()})
    source_rows = [_employer_row(watermark), _employer_row(newer, "emp_harbor_pine_retail")]

    result = extract_table(
        storage=storage,
        table_name="employers",
        fetch_rows=_filtered_fetcher(source_rows),
        watermarks=load_watermarks(storage),
        extracted_at=newer,
        batch_id="batch_new",
    )
    assert result["wrote_file"] is True
    assert result["row_count"] == 2
    assert load_watermarks(storage)["employers"] == newer.isoformat()


def test_missing_watermarks_file_starts_from_epoch(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    assert load_watermarks(storage) == {}
    stamp = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    result = extract_table(
        storage=storage,
        table_name="employers",
        fetch_rows=_filtered_fetcher([_employer_row(stamp)]),
        watermarks={},
        extracted_at=stamp,
        batch_id="batch_first",
    )
    assert result["wrote_file"] is True
    assert storage.exists("state/watermarks.json")


def test_empty_supabase_result_writes_nothing(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    results = extract_supabase(
        storage=storage,
        fetch_rows=lambda _table, _cutoff: [],
        extracted_at=datetime(2024, 3, 1, tzinfo=UTC),
        batch_id="batch_empty",
    )
    assert all(item["wrote_file"] is False for item in results)
    assert not storage.list_keys("raw/supabase/")
    assert not storage.exists("state/watermarks.json")


def test_missing_local_jsonl_returns_no_rows(tmp_path: Path) -> None:
    rows = fetch_local_rows(tmp_path / "missing", "employers", datetime(1970, 1, 1, tzinfo=UTC))
    assert rows == []


def test_header_only_and_single_row_csvs() -> None:
    header_only = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER}\n".encode(),
        "client_hr_extract",
    )
    single = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER}\n{_hr_row()}\n".encode(),
        "client_hr_extract",
    )
    assert not header_only.ok
    assert any("no data rows" in failure for failure in header_only.failures)
    assert single.ok
    assert single.row_count == 1


def test_wage_and_payroll_rounding_boundaries() -> None:
    tiny_wage = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER}\n{_hr_row(wage='0.01')}\n".encode(),
        "client_hr_extract",
    )
    zero_wage = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER}\n{_hr_row(wage='0')}\n".encode(),
        "client_hr_extract",
    )
    matching_net = validate_file(
        "landing/payroll_deductions/payroll_deductions_2024-03.csv",
        (
            b"payroll_line_id,payroll_run_id,worker_id,employer_id,"
            b"gross_pay_usd,transfer_deduction_usd,net_pay_usd\n"
            b"pln_0123456789abcdef01234567,pay_0123456789abcdef01234567,"
            b"wrk_0123456789abcdef01234567,emp_northstar_mart,10.10,0.10,10.00\n"
        ),
        "payroll_deductions",
    )
    mismatched_net = validate_file(
        "landing/payroll_deductions/payroll_deductions_2024-03.csv",
        (
            b"payroll_line_id,payroll_run_id,worker_id,employer_id,"
            b"gross_pay_usd,transfer_deduction_usd,net_pay_usd\n"
            b"pln_0123456789abcdef01234567,pay_0123456789abcdef01234567,"
            b"wrk_0123456789abcdef01234567,emp_northstar_mart,10.10,0.10,10.01\n"
        ),
        "payroll_deductions",
    )
    large_amount = validate_file(
        "landing/settlement/settlement_2024-03-01.csv",
        (
            b"transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status\n"
            b"xfr_0123456789abcdef01234567,wrk_0123456789abcdef01234567,"
            b"emp_northstar_mart,2024-03-01T18:00:00+00:00,99999999.99,0.00,settled\n"
        ),
        "settlement",
    )
    zero_amount = validate_file(
        "landing/settlement/settlement_2024-03-01.csv",
        (
            b"transfer_id,worker_id,employer_id,transfer_ts,amount_usd,fee_usd,status\n"
            b"xfr_0123456789abcdef01234567,wrk_0123456789abcdef01234567,"
            b"emp_northstar_mart,2024-03-01T18:00:00+00:00,0.00,2.99,settled\n"
        ),
        "settlement",
    )
    assert tiny_wage.ok
    assert not zero_wage.ok
    assert matching_net.ok
    assert not mismatched_net.ok
    assert large_amount.ok
    assert not zero_amount.ok


def test_empty_landing_and_missing_manifest_are_noops(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    assert load_manifest(storage) == []
    assert land_files(storage) == []
    assert load_manifest(storage) == []
    assert not storage.exists("state/manifest.jsonl")


def test_truncated_csv_row_and_null_required_values_fail() -> None:
    truncated = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER}\nemp_northstar_mart,{WORKER_A}\n".encode(),
        "client_hr_extract",
    )
    null_wage = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.json",
        (
            b'[{"employer_id":"emp_northstar_mart","worker_id":"'
            + WORKER_A.encode()
            + b'","hired_date":"2024-01-15","terminated_date":null,'
            b'"hourly_wage_usd":null,"state":"PA"}]'
        ),
        "client_hr_extract",
    )
    assert not truncated.ok
    assert not null_wage.ok


def test_case_variant_pii_columns_and_invalid_hashed_ids_fail() -> None:
    mixed_case = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER},SSN\n{_hr_row()},000-00-0000\n".encode(),
        "client_hr_extract",
    )
    upper_hash = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER}\n{_hr_row(worker_id='wrk_0123456789ABCDEF01234567')}\n".encode(),
        "client_hr_extract",
    )
    short_hash = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        f"{HR_HEADER}\n{_hr_row(worker_id='wrk_abc')}\n".encode(),
        "client_hr_extract",
    )
    assert not mixed_case.ok
    assert any("Forbidden PII columns" in failure for failure in mixed_case.failures)
    assert not upper_hash.ok
    assert not short_hash.ok


def test_non_utf8_and_truncated_jsonl_fail_to_parse() -> None:
    non_utf8 = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.csv",
        b"\xff\xfe\x00\x00not-utf8",
        "client_hr_extract",
    )
    truncated_jsonl = validate_file(
        "landing/client_hr_extract/client_hr_extract_2024-01.jsonl",
        b'{"employer_id":"emp_northstar_mart","worker_id":"' + WORKER_A.encode() + b'"',
        "client_hr_extract",
    )
    assert not non_utf8.ok
    assert any("Unable to parse" in failure for failure in non_utf8.failures)
    assert not truncated_jsonl.ok
    assert any("Unable to parse" in failure for failure in truncated_jsonl.failures)


def test_corrupt_json_object_fails() -> None:
    result = validate_file(
        "landing/settlement/settlement_2024-03-01.json",
        b'{"rows": "not-a-list"}',
        "settlement",
    )
    assert not result.ok


def test_duplicate_checksum_across_filenames_is_skipped(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    payload = (FIXTURES / "client_hr_extract_good.csv").read_bytes()
    storage.write_bytes("landing/client_hr_extract/client_hr_extract_2024-01.csv", payload)
    land_files(storage)
    storage.write_bytes("landing/client_hr_extract/client_hr_extract_2024-01.csv", payload)
    results = land_files(storage)
    skipped = [record for record in results if record["status"] == "skipped_duplicate"]
    assert skipped
    assert len(load_manifest(storage)) == 1


def test_corrected_files_land_as_v2_then_v3(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    storage.write_bytes(key, (FIXTURES / "client_hr_extract_good.csv").read_bytes())
    land_files(storage)
    storage.write_bytes(key, (FIXTURES / "client_hr_extract_v2.csv").read_bytes())
    land_files(storage)
    v3 = (
        f"{HR_HEADER}\n"
        f"{_hr_row(wage='16.90')}\n"
        f"{_hr_row(worker_id=WORKER_B, wage='17.25', hired='2024-02-01', terminated='2024-06-30')}"
        "\n"
    )
    storage.write_bytes(key, v3.encode())
    results = land_files(storage)
    assert results[0]["version"] == "v3"
    versions = [record["version"] for record in load_manifest(storage)]
    assert versions == ["v1", "v2", "v3"]
    assert storage.exists(
        "raw/files/client_hr_extract/client_hr_extract/"
        "client_hr_extract_2024-01.csv/v3/client_hr_extract_2024-01.csv"
    )


def test_new_columns_are_rejected_and_quarantine_does_not_block_siblings(
    tmp_path: Path,
) -> None:
    storage = LocalStorage(tmp_path)
    extra_key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    storage.write_bytes(
        extra_key,
        (FIXTURES / "client_hr_extract_new_column.csv").read_bytes(),
    )
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_ok.csv",
        (FIXTURES / "client_hr_extract_good.csv").read_bytes(),
    )
    storage.write_bytes(
        "landing/client_hr_extract/client_hr_extract_bad.csv",
        (FIXTURES / "client_hr_extract_pii.csv").read_bytes(),
    )
    results = land_files(storage)
    statuses = {record["file_name"]: record["status"] for record in results}
    assert statuses["client_hr_extract_2024-01.csv"] == "quarantined"
    assert statuses["client_hr_extract_ok.csv"] == "landed"
    assert statuses["client_hr_extract_bad.csv"] == "quarantined"
    assert storage.exists(extra_key)
    extra = next(
        record for record in results if record["file_name"] == "client_hr_extract_2024-01.csv"
    )
    assert not storage.exists(
        f"quarantine/client_hr_extract/{extra['checksum']}/client_hr_extract_2024-01.csv"
    )
    assert len(load_manifest(storage)) == 3


def test_quarantined_duplicate_checksum_does_not_rewrite_manifest(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    storage.write_bytes(key, (FIXTURES / "client_hr_extract_missing_column.csv").read_bytes())
    land_files(storage)
    first_manifest = storage.read_bytes("state/manifest.jsonl")
    second = land_files(storage)
    assert second[0]["status"] == "skipped_duplicate"
    assert storage.read_bytes("state/manifest.jsonl") == first_manifest


def _bls_client(failures: int, error: Exception | None = None) -> httpx.Client:
    state = {"calls": 0}
    payload = {
        "status": "REQUEST_SUCCEEDED",
        "Results": {
            "series": [
                {
                    "seriesID": "JTS440000000000000QUR",
                    "data": [{"year": "2024", "period": "M01", "value": "2.7"}],
                },
                {
                    "seriesID": "JTS720000000000000QUR",
                    "data": [{"year": "2024", "period": "M01", "value": "4.1"}],
                },
                {
                    "seriesID": "JTS810000000000000QUR",
                    "data": [{"year": "2024", "period": "M01", "value": "2.5"}],
                },
            ]
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"] += 1
        if state["calls"] <= failures:
            if error is not None:
                raise error
            return httpx.Response(503, json={"status": "TEMPORARY_FAILURE"})
        return httpx.Response(200, json=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client._shiftwise_calls = state  # type: ignore[attr-defined]
    return client


def test_bls_retry_exhaustion_writes_nothing(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    client = _bls_client(failures=3)
    with pytest.raises(RuntimeError, match="BLS request failed"):
        extract_bls(
            storage=storage,
            client=client,
            extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
            api_key="",
        )
    assert client._shiftwise_calls["calls"] == 3  # type: ignore[attr-defined]
    assert not storage.exists(BLS_OBJECT_KEY)


def test_bls_retries_connection_errors_then_succeeds() -> None:
    client = _bls_client(failures=2, error=httpx.ConnectError("temporary"))
    payload = fetch_bls_payload(2024, 2025, client=client)
    assert payload["status"] == "REQUEST_SUCCEEDED"
    assert client._shiftwise_calls["calls"] == 3  # type: ignore[attr-defined]


def test_postgres_fetch_retries_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}
    stamp = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)

    class FakeCursor:
        def execute(self, _sql: str, _params: tuple) -> None:
            return None

        def fetchall(self) -> list[dict[str, Any]]:
            return [_employer_row(stamp)]

        def __enter__(self) -> FakeCursor:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    class FakeConnection:
        def cursor(self) -> FakeCursor:
            return FakeCursor()

        def __enter__(self) -> FakeConnection:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def fake_connect(*_args: object, **_kwargs: object) -> FakeConnection:
        calls["count"] += 1
        if calls["count"] < 3:
            raise ConnectionError("db unavailable")
        return FakeConnection()

    monkeypatch.setattr("psycopg.connect", fake_connect)
    rows = fetch_postgres_rows("postgresql://example", "employers", stamp - OVERLAP)
    assert calls["count"] == 3
    assert rows[0]["employer_id"] == "emp_northstar_mart"


def test_postgres_retry_exhaustion_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"count": 0}

    def fake_connect(*_args: object, **_kwargs: object) -> None:
        calls["count"] += 1
        raise ConnectionError("db unavailable")

    monkeypatch.setattr("psycopg.connect", fake_connect)
    with pytest.raises(RuntimeError, match="database extract failed"):
        fetch_postgres_rows(
            "postgresql://example",
            "employers",
            datetime(2024, 3, 1, tzinfo=UTC),
        )
    assert calls["count"] == 3


def test_extract_write_failure_does_not_advance_watermark(tmp_path: Path) -> None:
    class FailingStorage(LocalStorage):
        def write_bytes(self, key: str, data: bytes) -> None:
            if key.endswith(".parquet"):
                raise OSError("disk full")
            super().write_bytes(key, data)

    storage = FailingStorage(tmp_path)
    stamp = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    with pytest.raises(OSError, match="disk full"):
        extract_table(
            storage=storage,
            table_name="employers",
            fetch_rows=_filtered_fetcher([_employer_row(stamp)]),
            watermarks={},
            extracted_at=stamp,
            batch_id="batch_fail",
        )
    assert not storage.exists("state/watermarks.json")
    assert not storage.list_keys("raw/supabase/")


def test_partial_extract_failure_keeps_prior_table_state(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    stamp = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)

    def fetch_rows(table_name: str, cutoff: datetime) -> list[dict[str, Any]]:
        if table_name == "employers":
            return [_employer_row(stamp)]
        if table_name == "workers":
            raise ConnectionError("workers extract failed")
        return []

    with pytest.raises(ConnectionError, match="workers extract failed"):
        extract_supabase(
            storage=storage,
            fetch_rows=fetch_rows,
            extracted_at=stamp,
            batch_id="batch_partial",
        )

    watermarks = load_watermarks(storage)
    assert watermarks["employers"] == stamp.isoformat()
    assert "workers" not in watermarks
    assert storage.list_keys("raw/supabase/employers/")
    assert not storage.list_keys("raw/supabase/workers/")


def test_land_manifest_write_failure_leaves_prior_manifest_intact(tmp_path: Path) -> None:
    class FailingManifestStorage(LocalStorage):
        def __init__(self, root: Path) -> None:
            super().__init__(root)
            self.fail_manifest = False

        def write_bytes(self, key: str, data: bytes) -> None:
            if self.fail_manifest and key == "state/manifest.jsonl":
                raise OSError("manifest write failed")
            super().write_bytes(key, data)

    storage = FailingManifestStorage(tmp_path)
    key = "landing/client_hr_extract/client_hr_extract_2024-01.csv"
    storage.write_bytes(key, (FIXTURES / "client_hr_extract_good.csv").read_bytes())
    land_files(storage)
    prior = storage.read_bytes("state/manifest.jsonl")

    storage.fail_manifest = True
    storage.write_bytes(key, (FIXTURES / "client_hr_extract_v2.csv").read_bytes())
    with pytest.raises(OSError, match="manifest write failed"):
        land_files(storage)
    assert storage.read_bytes("state/manifest.jsonl") == prior
    assert json.loads(prior.decode("utf-8").splitlines()[0])["version"] == "v1"
