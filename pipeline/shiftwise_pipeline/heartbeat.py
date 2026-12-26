"""Record successful extract and load heartbeats for source freshness."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from shiftwise_pipeline.storage import StorageBackend, read_json, write_json

HEARTBEAT_KEY = "state/pipeline_heartbeat.json"


def record_extract_heartbeat(
    storage: StorageBackend,
    extracted_at: datetime | None = None,
) -> dict[str, Any]:
    stamp = (extracted_at or datetime.now(UTC)).astimezone(UTC).isoformat()
    payload = read_json(storage, HEARTBEAT_KEY)
    current = payload if isinstance(payload, dict) else {}
    current["extract_at"] = stamp
    current["updated_at"] = stamp
    write_json(storage, HEARTBEAT_KEY, current)
    return current


def load_heartbeat(storage: StorageBackend) -> dict[str, Any]:
    payload = read_json(storage, HEARTBEAT_KEY)
    return payload if isinstance(payload, dict) else {}


def heartbeat_timestamp(storage: StorageBackend, fallback: datetime) -> datetime:
    payload = load_heartbeat(storage)
    for key in ("loaded_at", "extract_at", "updated_at"):
        raw = payload.get(key)
        if isinstance(raw, str) and raw:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
    return fallback.astimezone(UTC)


def record_load_heartbeat(
    storage: StorageBackend,
    loaded_at: datetime | None = None,
) -> dict[str, Any]:
    stamp = (loaded_at or datetime.now(UTC)).astimezone(UTC).isoformat()
    payload = load_heartbeat(storage)
    payload["loaded_at"] = stamp
    payload["updated_at"] = stamp
    write_json(storage, HEARTBEAT_KEY, payload)
    return payload
