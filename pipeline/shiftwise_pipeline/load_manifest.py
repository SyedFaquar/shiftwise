"""Warehouse load manifest stored beside extract watermarks and landing records."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from shiftwise_pipeline.redact import assert_no_credentials
from shiftwise_pipeline.storage import StorageBackend

LOAD_MANIFEST_KEY = "state/load_manifest.jsonl"


def load_load_manifest(storage: StorageBackend) -> list[dict[str, Any]]:
    if not storage.exists(LOAD_MANIFEST_KEY):
        return []
    records: list[dict[str, Any]] = []
    for line in storage.read_bytes(LOAD_MANIFEST_KEY).decode("utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def loaded_keys(records: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    loaded: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        if record.get("status") != "loaded":
            continue
        object_key = str(record.get("object_key") or "")
        checksum = str(record.get("checksum") or "")
        if object_key and checksum:
            loaded[(object_key, checksum)] = record
    return loaded


def append_load_record(storage: StorageBackend, record: dict[str, Any]) -> dict[str, Any]:
    payload = dict(record)
    payload.setdefault("loaded_at", datetime.now(UTC).isoformat())
    assert_no_credentials(payload)
    existing = b""
    if storage.exists(LOAD_MANIFEST_KEY):
        existing = storage.read_bytes(LOAD_MANIFEST_KEY)
        if existing and not existing.endswith(b"\n"):
            existing += b"\n"
    line = json.dumps(payload, sort_keys=True, default=str).encode("utf-8") + b"\n"
    storage.write_bytes(LOAD_MANIFEST_KEY, existing + line)
    return payload
