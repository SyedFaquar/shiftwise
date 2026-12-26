"""Land inbound files after checksum and contract checks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shiftwise_pipeline.contracts import coverage_key, detect_file_type, validate_file
from shiftwise_pipeline.manifest import (
    append_manifest_record,
    latest_record,
    load_manifest,
    next_version,
)
from shiftwise_pipeline.redact import assert_no_credentials
from shiftwise_pipeline.storage import StorageBackend, get_storage, iter_data_keys, sha256_bytes


def _raw_key(file_type: str, coverage: str, version: str, file_name: str) -> str:
    return f"raw/files/{file_type}/{coverage}/{version}/{file_name}"


def _quarantine_prefix(file_type: str, checksum: str) -> str:
    return f"quarantine/{file_type}/{checksum}"


def _write_reason(backend: StorageBackend, key: str, reason: dict[str, Any]) -> None:
    assert_no_credentials(reason)
    backend.write_bytes(
        key,
        json.dumps(reason, indent=2, sort_keys=True).encode("utf-8") + b"\n",
    )


def _reconcile_or_allocate(
    backend: StorageBackend,
    records: list[dict[str, Any]],
    file_type: str,
    coverage: str,
    file_name: str,
    checksum: str,
    data: bytes,
) -> tuple[str, str, bool]:
    version = next_version(records, file_type, coverage)
    dest = _raw_key(file_type, coverage, version, file_name)
    while backend.exists(dest):
        existing = backend.read_bytes(dest)
        if sha256_bytes(existing) == checksum:
            return version, dest, True
        raw = version[1:]
        version = f"v{int(raw) + 1}" if raw.isdigit() else "v1"
        dest = _raw_key(file_type, coverage, version, file_name)
    backend.write_bytes(dest, data)
    return version, dest, False


def _metadata_only_rejection(
    file_type: str,
    pii_columns: list[str],
    parsed: bool,
    extra_columns: list[str],
    invalid_hashed_ids: bool,
) -> bool:
    return (
        file_type == "unknown"
        or not parsed
        or bool(pii_columns)
        or bool(extra_columns)
        or invalid_hashed_ids
    )


def land_files(
    storage: StorageBackend | None = None,
    received_at: datetime | None = None,
) -> list[dict[str, Any]]:
    backend = storage or get_storage()
    stamp = received_at or datetime.now(UTC)
    records = load_manifest(backend)
    results: list[dict[str, Any]] = []

    for key in iter_data_keys(backend.list_keys("landing/")):
        data = backend.read_bytes(key)
        checksum = sha256_bytes(data)
        file_name = Path(key).name
        file_type = detect_file_type(key) or "unknown"
        coverage = coverage_key(key, file_type)
        contract = validate_file(
            key,
            data,
            None if file_type == "unknown" else file_type,
        )
        metadata_only = _metadata_only_rejection(
            file_type,
            contract.pii_columns,
            contract.parsed,
            contract.extra_columns,
            contract.invalid_hashed_ids,
        )
        latest = latest_record(records, file_type, coverage)

        if (
            not contract.pii_columns
            and latest
            and latest.get("checksum") == checksum
            and (latest.get("status") == "landed" or not contract.ok)
        ):
            results.append(
                {
                    "file_name": file_name,
                    "checksum": checksum,
                    "status": "skipped_duplicate",
                    "source_key": key,
                    "coverage_key": coverage,
                }
            )
            continue

        if contract.ok:
            version, dest, reconciled = _reconcile_or_allocate(
                backend, records, file_type, coverage, file_name, checksum, data
            )
            record = append_manifest_record(
                backend,
                {
                    "file_name": file_name,
                    "checksum": checksum,
                    "version": version,
                    "received_at": stamp.isoformat(),
                    "status": "landed",
                    "file_type": file_type,
                    "coverage_key": coverage,
                    "source_key": key,
                    "raw_key": dest,
                    "warnings": contract.warnings,
                    "reconciled": reconciled,
                },
            )
            records.append(record)
            results.append(record)
            continue

        prefix = _quarantine_prefix(file_type, checksum)
        reason_key = f"{prefix}/reason.json"
        reason = {
            "file_name": file_name,
            "checksum": checksum,
            "file_type": file_type,
            "received_at": stamp.isoformat(),
            "failures": contract.failures,
            "warnings": contract.warnings,
            "pii_columns": contract.pii_columns,
            "payload_retained": not metadata_only,
        }
        quarantined_key = None
        if not metadata_only:
            quarantined_key = f"{prefix}/{file_name}"
            backend.write_bytes(quarantined_key, data)
        _write_reason(backend, reason_key, reason)
        record = append_manifest_record(
            backend,
            {
                "file_name": file_name,
                "checksum": checksum,
                "version": None,
                "received_at": stamp.isoformat(),
                "status": "quarantined",
                "file_type": file_type,
                "coverage_key": coverage,
                "source_key": key,
                "quarantine_key": quarantined_key,
                "reason": contract.failures,
                "warnings": contract.warnings,
                "pii_columns": contract.pii_columns,
            },
        )
        records.append(record)
        if contract.pii_columns:
            backend.delete(key)
        results.append(record)

    return results
