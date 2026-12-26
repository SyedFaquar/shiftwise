"""Persist incremental extract watermarks in object storage."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from shiftwise_pipeline.storage import StorageBackend, read_json, write_json

WATERMARK_KEY = "state/watermarks.json"
OVERLAP = timedelta(hours=1)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def parse_timestamp(value: object) -> datetime:
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, str) and value:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ValueError(f"Cannot parse timestamp {value!r}")
    if stamp.tzinfo is None:
        return stamp.replace(tzinfo=UTC)
    return stamp.astimezone(UTC)


def load_watermarks(storage: StorageBackend) -> dict[str, str]:
    payload = read_json(storage, WATERMARK_KEY)
    if not payload:
        return {}
    if not isinstance(payload, dict):
        raise ValueError("state/watermarks.json must be an object")
    tables = payload.get("tables", payload)
    if not isinstance(tables, dict):
        raise ValueError("watermarks tables must be an object")
    return {str(name): str(value) for name, value in tables.items() if value}


def save_watermarks(storage: StorageBackend, watermarks: dict[str, str]) -> None:
    write_json(
        storage,
        WATERMARK_KEY,
        {
            "tables": dict(sorted(watermarks.items())),
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )


def watermark_for(watermarks: dict[str, str], table_name: str) -> datetime | None:
    raw = watermarks.get(table_name)
    if not raw:
        return None
    return parse_timestamp(raw)


def query_cutoff(watermark: datetime | None) -> datetime:
    if watermark is None:
        return EPOCH
    return watermark - OVERLAP


def max_updated_at(rows: list[dict[str, Any]]) -> datetime | None:
    stamps = [parse_timestamp(row["updated_at"]) for row in rows if row.get("updated_at")]
    if not stamps:
        return None
    return max(stamps)
