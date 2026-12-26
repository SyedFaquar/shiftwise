"""Record successful extract heartbeats for source freshness."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from shiftwise_pipeline.storage import StorageBackend, read_json, write_json

HEARTBEAT_KEY = "state/pipeline_heartbeat.json"
EXTRACT_JOBS = ("supabase", "bls")


def _parse_stamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def record_extract_heartbeat(
    storage: StorageBackend,
    job_name: str,
    extracted_at: datetime | None = None,
) -> dict[str, Any]:
    if job_name not in EXTRACT_JOBS:
        raise ValueError(f"Unknown extract heartbeat job: {job_name}")
    stamp = (extracted_at or datetime.now(UTC)).astimezone(UTC).isoformat()
    payload = load_heartbeat(storage)
    payload[f"{job_name}_extract_at"] = stamp
    payload["updated_at"] = stamp
    write_json(storage, HEARTBEAT_KEY, payload)
    return payload


def load_heartbeat(storage: StorageBackend) -> dict[str, Any]:
    payload = read_json(storage, HEARTBEAT_KEY)
    return payload if isinstance(payload, dict) else {}


def extract_heartbeat_timestamp(storage: StorageBackend, job_name: str) -> datetime | None:
    if job_name not in EXTRACT_JOBS:
        raise ValueError(f"Unknown extract heartbeat job: {job_name}")
    return _parse_stamp(load_heartbeat(storage).get(f"{job_name}_extract_at"))
