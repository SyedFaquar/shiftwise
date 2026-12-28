"""Thin BLS JOLTS quits-by-industry extractor."""

from __future__ import annotations

import json
import os
import socket
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from shiftwise_pipeline.config import load_pipeline_config
from shiftwise_pipeline.redact import redact_exception
from shiftwise_pipeline.retry import NETWORK_RETRY
from shiftwise_pipeline.storage import (
    StorageBackend,
    get_storage,
    read_json,
    sha256_bytes,
    write_json,
)

BLS_API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BLS_OBJECT_KEY = "raw/public/bls/jolts_quits_by_industry.json"
BLS_STATE_KEY = "state/bls_latest.json"
MISSING_SENTINELS = {"", "-", "null", "none", "na", "n/a", "(na)"}

# Seasonally adjusted monthly quits rates for Shiftwise industries.
JOLTS_QUITS_SERIES = {
    "retail": "JTS440000000000000QUR",
    "restaurants": "JTS720000000000000QUR",
    "auto_services": "JTS810000000000000QUR",
}


def is_bls_unreachable(exc: BaseException) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(
            current,
            (
                httpx.ConnectError,
                httpx.TimeoutException,
                httpx.NetworkError,
                ConnectionError,
                TimeoutError,
                socket.gaierror,
            ),
        ):
            return True
        if isinstance(current, httpx.HTTPStatusError) and current.response.status_code >= 500:
            return True
        current = current.__cause__ or current.__context__
    return False


def load_bls_fixture(path: str | None = None) -> dict[str, Any] | None:
    fixture = (path if path is not None else os.environ.get("SHIFTWISE_BLS_FIXTURE", "")).strip()
    if not fixture:
        return None
    fixture_path = Path(fixture)
    if not fixture_path.is_file():
        raise RuntimeError(f"BLS fixture is missing: {fixture_path}")
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("BLS fixture is not a JSON object")
    return payload


def _parse_rate(value: object) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in MISSING_SENTINELS:
        return None
    return float(text)


@NETWORK_RETRY
def fetch_bls_payload(
    start_year: int,
    end_year: int,
    api_key: str = "",
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "seriesid": list(JOLTS_QUITS_SERIES.values()),
        "startyear": str(start_year),
        "endyear": str(end_year),
    }
    if api_key:
        body["registrationkey"] = api_key
    owns_client = client is None
    http = client or httpx.Client(timeout=30.0)
    try:
        response = http.post(BLS_API_URL, json=body)
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        if is_bls_unreachable(exc):
            raise RuntimeError(f"BLS request failed: {redact_exception(exc, [api_key])}") from exc
        raise
    finally:
        if owns_client:
            http.close()
    if not isinstance(payload, dict) or payload.get("status") != "REQUEST_SUCCEEDED":
        status = payload.get("status") if isinstance(payload, dict) else "invalid_payload"
        raise RuntimeError(f"BLS request failed: {status}")
    series = payload.get("Results", {}).get("series", [])
    by_id = {item.get("seriesID"): item for item in series}
    missing = [
        series_id
        for series_id in JOLTS_QUITS_SERIES.values()
        if not by_id.get(series_id, {}).get("data")
    ]
    if missing:
        raise RuntimeError("BLS request failed: empty series response for " + ", ".join(missing))
    return payload


def normalize_jolts(payload: dict[str, Any], extracted_at: datetime) -> dict[str, Any]:
    series_to_industry = {series_id: industry for industry, series_id in JOLTS_QUITS_SERIES.items()}
    rows: list[dict[str, Any]] = []
    skipped = 0
    for series in payload.get("Results", {}).get("series", []):
        series_id = series.get("seriesID")
        industry = series_to_industry.get(series_id, "unknown")
        for point in series.get("data", []):
            period = str(point.get("period", ""))
            if not period.startswith("M") or period == "M13":
                continue
            rate = _parse_rate(point.get("value"))
            if rate is None:
                skipped += 1
            rows.append(
                {
                    "series_id": series_id,
                    "industry": industry,
                    "year": int(point["year"]),
                    "period": period,
                    "month": int(period[1:]),
                    "quits_rate": rate,
                }
            )
    rows.sort(key=lambda row: (row["industry"], row["year"], row["month"]))
    if not rows:
        raise RuntimeError("BLS request failed: empty series response")
    return {
        "source": "bls_jolts",
        "extracted_at": extracted_at.isoformat(),
        "series": JOLTS_QUITS_SERIES,
        "skipped_missing": skipped,
        "rows": rows,
    }


def _content_hash(rows: list[dict[str, Any]]) -> str:
    encoded = json.dumps(rows, sort_keys=True, default=str).encode("utf-8")
    return sha256_bytes(encoded)


def _next_bls_key(storage: StorageBackend, stamp: datetime, content_hash: str) -> str:
    version = 1
    while True:
        key = (
            f"raw/public/bls/load_date={stamp.date().isoformat()}/"
            f"jolts_quits_by_industry.v{version}.{content_hash[:12]}.json"
        )
        if not storage.exists(key):
            return key
        version += 1


def _parse_extracted_at(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def _reconcile_bls_object(
    storage: StorageBackend,
    stamp: datetime,
    content_hash: str,
    encoded: bytes,
    latest: object,
) -> str | None:
    latest_at = None
    latest_key = None
    if isinstance(latest, dict):
        latest_at = _parse_extracted_at(latest.get("extracted_at"))
        latest_key = latest.get("object_key")
    candidates = []
    if storage.exists(BLS_OBJECT_KEY):
        candidates.append(BLS_OBJECT_KEY)
    prefix = f"raw/public/bls/load_date={stamp.date().isoformat()}/"
    candidates.extend(storage.list_keys(prefix))
    candidates.extend(storage.list_keys("raw/public/bls/"))
    seen: set[str] = set()
    historical_matches: list[tuple[datetime, str]] = []
    for key in candidates:
        if key in seen or not storage.exists(key):
            continue
        seen.add(key)
        try:
            payload = json.loads(storage.read_bytes(key).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue
        rows = payload.get("rows") if isinstance(payload, dict) else None
        if not (isinstance(rows, list) and _content_hash(rows) == content_hash):
            continue
        candidate_at = _parse_extracted_at(
            payload.get("extracted_at") if isinstance(payload, dict) else None
        )
        if latest_at is None:
            historical_matches.append((candidate_at or datetime.min.replace(tzinfo=UTC), key))
            continue
        if candidate_at is not None and candidate_at > latest_at:
            return key
        if latest_key and key == latest_key:
            return key
    if historical_matches:
        historical_matches.sort()
        return historical_matches[-1][1]
    _ = encoded
    return None


def extract_bls(
    storage: StorageBackend | None = None,
    client: httpx.Client | None = None,
    extracted_at: datetime | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    api_key: str | None = None,
) -> dict[str, Any]:
    backend = storage or get_storage()
    stamp = extracted_at or datetime.now(UTC)
    config = load_pipeline_config()
    key = api_key if api_key is not None else config.bls_api_key
    resolved_start = start_year if start_year is not None else config.bls_start_year
    resolved_end = end_year if end_year is not None else (config.bls_end_year or stamp.year)
    payload = load_bls_fixture()
    if payload is None:
        payload = fetch_bls_payload(resolved_start, resolved_end, api_key=key, client=client)
    elif payload.get("status") != "REQUEST_SUCCEEDED":
        status = payload.get("status") or "invalid_payload"
        raise RuntimeError(f"BLS request failed: {status}")
    normalized = normalize_jolts(payload, stamp)
    encoded = json.dumps(normalized, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    content_hash = _content_hash(normalized["rows"])

    latest = read_json(backend, BLS_STATE_KEY)
    if isinstance(latest, dict) and latest.get("content_hash") == content_hash:
        return {
            "wrote_file": False,
            "object_key": latest.get("object_key", BLS_OBJECT_KEY),
            "row_count": len(normalized["rows"]),
            "checksum": latest.get("checksum"),
        }

    reconciled_key = _reconcile_bls_object(backend, stamp, content_hash, encoded, latest)
    wrote_file = reconciled_key is None
    if reconciled_key is None:
        if not backend.exists(BLS_OBJECT_KEY) and not latest:
            object_key = BLS_OBJECT_KEY
        else:
            object_key = _next_bls_key(backend, stamp, content_hash)
        backend.write_bytes(object_key, encoded)
    else:
        object_key = reconciled_key
    checksum = sha256_bytes(backend.read_bytes(object_key))
    write_json(
        backend,
        BLS_STATE_KEY,
        {
            "content_hash": content_hash,
            "checksum": checksum,
            "object_key": object_key,
            "extracted_at": stamp.isoformat(),
        },
    )
    return {
        "wrote_file": wrote_file,
        "object_key": object_key,
        "row_count": len(normalized["rows"]),
        "checksum": checksum,
    }
