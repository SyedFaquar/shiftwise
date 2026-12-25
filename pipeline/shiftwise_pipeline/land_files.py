"""Land inbound files after checksum and contract checks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shiftwise_pipeline.contracts import coverage_key, detect_file_type, validate_file
from shiftwise_pipeline.manifest import (
    append_manifest_record,
    checksums_in_manifest,
    load_manifest,
    next_version,
)
from shiftwise_pipeline.redact import assert_no_credentials
from shiftwise_pipeline.storage import StorageBackend, get_storage, iter_data_keys, sha256_bytes


def _raw_key(file_type: str, coverage: str, version: str, file_name: str) -> str:
    return f"raw/files/{file_type}/{coverage}/{version}/{file_name}"


def _quarantine_prefix(file_type: str, checksum: str) -> str:
    return f"quarantine/{file_type}/{checksum}"


def land_files(
    storage: StorageBackend | None = None,
    received_at: datetime | None = None,
) -> list[dict[str, Any]]:
    backend = storage or get_storage()
    stamp = received_at or datetime.now(UTC)
    records = load_manifest(backend)
    seen = checksums_in_manifest(records)
    results: list[dict[str, Any]] = []

    for key in iter_data_keys(backend.list_keys("landing/")):
        data = backend.read_bytes(key)
        checksum = sha256_bytes(data)
        file_name = Path(key).name
        if checksum in seen:
            results.append(
                {
                    "file_name": file_name,
                    "checksum": checksum,
                    "status": "skipped_duplicate",
                    "source_key": key,
                }
            )
            continue

        file_type = detect_file_type(key) or "unknown"
        contract = validate_file(
            key,
            data,
            None if file_type == "unknown" else file_type,
        )
        coverage = coverage_key(key, file_type)

        if contract.ok:
            version = next_version(records, file_type, coverage)
            dest = _raw_key(file_type, coverage, version, file_name)
            if backend.exists(dest):
                raise RuntimeError(f"Refusing to overwrite append-only object {dest}")
            backend.write_bytes(dest, data)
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
                },
            )
            records.append(record)
            seen.add(checksum)
            results.append(record)
            continue

        prefix = _quarantine_prefix(file_type, checksum)
        quarantined_key = f"{prefix}/{file_name}"
        reason_key = f"{prefix}/reason.json"
        backend.write_bytes(quarantined_key, data)
        reason = {
            "file_name": file_name,
            "checksum": checksum,
            "file_type": file_type,
            "failures": contract.failures,
            "warnings": contract.warnings,
        }
        assert_no_credentials(reason)
        backend.write_bytes(
            reason_key,
            json.dumps(reason, indent=2, sort_keys=True).encode("utf-8") + b"\n",
        )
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
            },
        )
        records.append(record)
        seen.add(checksum)
        results.append(record)

    return results
