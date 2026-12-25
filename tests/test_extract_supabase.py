"""Incremental Supabase extract watermarks and idempotent re-runs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pyarrow.parquet as pq

from shiftwise_pipeline.extract_supabase import extract_supabase, extract_table
from shiftwise_pipeline.storage import LocalStorage
from shiftwise_pipeline.watermarks import load_watermarks


def _row(updated_at: datetime, employer_id: str = "emp_northstar_mart") -> dict:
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


def test_watermark_advances_only_after_parquet_write(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    stamp = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    rows = [_row(stamp)]

    def fetch_rows(table_name: str, cutoff: datetime) -> list[dict]:
        if table_name != "employers":
            return []
        return [row for row in rows if datetime.fromisoformat(row["updated_at"]) > cutoff]

    watermarks: dict[str, str] = {}
    result = extract_table(
        storage=storage,
        table_name="employers",
        fetch_rows=fetch_rows,
        watermarks=watermarks,
        extracted_at=stamp,
        batch_id="batch_test",
    )
    assert result["wrote_file"]
    object_key = "raw/supabase/employers/load_date=2024-03-01/batch_test.parquet"
    assert storage.exists(object_key)
    table = pq.read_table(tmp_path / object_key)
    payload = table.to_pylist()
    assert payload[0]["_batch_id"] == "batch_test"
    assert payload[0]["_extracted_at"] == stamp.isoformat()
    assert watermarks["employers"] == stamp.isoformat()
    assert load_watermarks(storage)["employers"] == stamp.isoformat()


def test_rerun_with_no_new_rows_writes_nothing(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    first_stamp = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    source_rows = [_row(first_stamp)]

    def fetch_rows(table_name: str, cutoff: datetime) -> list[dict]:
        if table_name != "employers":
            return []
        return [row for row in source_rows if datetime.fromisoformat(row["updated_at"]) > cutoff]

    extract_supabase(
        storage=storage,
        fetch_rows=fetch_rows,
        extracted_at=first_stamp,
        batch_id="batch_one",
    )
    first_keys = storage.list_keys("raw/supabase/")
    watermark = load_watermarks(storage)["employers"]

    rerun = extract_supabase(
        storage=storage,
        fetch_rows=fetch_rows,
        extracted_at=first_stamp + timedelta(hours=2),
        batch_id="batch_two",
    )
    employers = next(item for item in rerun if item["table"] == "employers")
    assert employers["wrote_file"] is False
    assert storage.list_keys("raw/supabase/") == first_keys
    assert load_watermarks(storage)["employers"] == watermark


def test_overlap_extracts_when_new_rows_arrive(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    first_stamp = datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    later_stamp = datetime(2024, 3, 1, 12, 30, tzinfo=UTC)
    source_rows = [_row(first_stamp)]

    def fetch_rows(table_name: str, cutoff: datetime) -> list[dict]:
        if table_name != "employers":
            return []
        return [row for row in source_rows if datetime.fromisoformat(row["updated_at"]) > cutoff]

    extract_supabase(
        storage=storage,
        fetch_rows=fetch_rows,
        extracted_at=first_stamp,
        batch_id="batch_one",
    )
    source_rows.append(_row(later_stamp, employer_id="emp_harbor_pine_retail"))
    second = extract_supabase(
        storage=storage,
        fetch_rows=fetch_rows,
        extracted_at=later_stamp,
        batch_id="batch_two",
    )
    employers = next(item for item in second if item["table"] == "employers")
    assert employers["wrote_file"] is True
    assert employers["row_count"] == 2
    assert load_watermarks(storage)["employers"] == later_stamp.isoformat()
