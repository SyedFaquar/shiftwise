"""Append-only landing manifest stored in object storage."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from shiftwise_pipeline.redact import assert_no_credentials
from shiftwise_pipeline.storage import StorageBackend

MANIFEST_KEY = "state/manifest.jsonl"


def load_manifest(storage: StorageBackend) -> list[dict[str, Any]]:
    if not storage.exists(MANIFEST_KEY):
        return []
    records: list[dict[str, Any]] = []
    for line in storage.read_bytes(MANIFEST_KEY).decode("utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def latest_landed_record(
    records: list[dict[str, Any]],
    file_type: str,
    coverage: str,
) -> dict[str, Any] | None:
    latest = None
    for record in records:
        if record.get("file_type") != file_type or record.get("coverage_key") != coverage:
            continue
        if record.get("status") != "landed":
            continue
        latest = record
    return latest


def latest_record(
    records: list[dict[str, Any]],
    file_type: str,
    coverage: str,
) -> dict[str, Any] | None:
    latest = None
    for record in records:
        if record.get("file_type") != file_type or record.get("coverage_key") != coverage:
            continue
        latest = record
    return latest


def next_version(
    records: list[dict[str, Any]],
    file_type: str,
    coverage: str,
) -> str:
    versions = []
    for record in records:
        if record.get("file_type") != file_type or record.get("coverage_key") != coverage:
            continue
        if record.get("status") != "landed":
            continue
        raw = str(record.get("version") or "v0")
        if raw.startswith("v") and raw[1:].isdigit():
            versions.append(int(raw[1:]))
    return f"v{(max(versions) if versions else 0) + 1}"


def append_manifest_record(storage: StorageBackend, record: dict[str, Any]) -> dict[str, Any]:
    payload = dict(record)
    payload.setdefault("received_at", datetime.now(UTC).isoformat())
    assert_no_credentials(payload)
    existing = b""
    if storage.exists(MANIFEST_KEY):
        existing = storage.read_bytes(MANIFEST_KEY)
        if existing and not existing.endswith(b"\n"):
            existing += b"\n"
    line = json.dumps(payload, sort_keys=True, default=str).encode("utf-8") + b"\n"
    storage.write_bytes(MANIFEST_KEY, existing + line)
    return payload
