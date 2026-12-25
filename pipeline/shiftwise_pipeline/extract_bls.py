"""Thin BLS JOLTS quits-by-industry extractor."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx

from shiftwise_pipeline.config import load_pipeline_config
from shiftwise_pipeline.redact import redact_exception
from shiftwise_pipeline.retry import NETWORK_RETRY
from shiftwise_pipeline.storage import StorageBackend, get_storage, sha256_bytes

BLS_API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BLS_OBJECT_KEY = "raw/public/bls/jolts_quits_by_industry.json"

# Seasonally adjusted monthly quits rates for Shiftwise industries.
JOLTS_QUITS_SERIES = {
    "retail": "JTS440000000000000QUR",
    "restaurants": "JTS720000000000000QUR",
    "auto_services": "JTS810000000000000QUR",
}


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
        raise RuntimeError(f"BLS request failed: {redact_exception(exc, [api_key])}") from None
    finally:
        if owns_client:
            http.close()
    if payload.get("status") != "REQUEST_SUCCEEDED":
        raise RuntimeError(f"BLS request failed: {payload.get('status')}")
    return payload


def normalize_jolts(payload: dict[str, Any], extracted_at: datetime) -> dict[str, Any]:
    series_to_industry = {series_id: industry for industry, series_id in JOLTS_QUITS_SERIES.items()}
    rows: list[dict[str, Any]] = []
    for series in payload.get("Results", {}).get("series", []):
        series_id = series.get("seriesID")
        industry = series_to_industry.get(series_id, "unknown")
        for point in series.get("data", []):
            period = str(point.get("period", ""))
            if not period.startswith("M") or period == "M13":
                continue
            rows.append(
                {
                    "series_id": series_id,
                    "industry": industry,
                    "year": int(point["year"]),
                    "period": period,
                    "month": int(period[1:]),
                    "quits_rate": float(point["value"]),
                }
            )
    rows.sort(key=lambda row: (row["industry"], row["year"], row["month"]))
    return {
        "source": "bls_jolts",
        "extracted_at": extracted_at.isoformat(),
        "series": JOLTS_QUITS_SERIES,
        "rows": rows,
    }


def extract_bls(
    storage: StorageBackend | None = None,
    client: httpx.Client | None = None,
    extracted_at: datetime | None = None,
    start_year: int = 2024,
    end_year: int = 2025,
    api_key: str | None = None,
) -> dict[str, Any]:
    backend = storage or get_storage()
    stamp = extracted_at or datetime.now(UTC)
    key = api_key if api_key is not None else load_pipeline_config().bls_api_key
    payload = fetch_bls_payload(start_year, end_year, api_key=key, client=client)
    normalized = normalize_jolts(payload, stamp)
    encoded = json.dumps(normalized, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    checksum = sha256_bytes(encoded)

    if backend.exists(BLS_OBJECT_KEY):
        existing = backend.read_bytes(BLS_OBJECT_KEY)
        existing_payload = json.loads(existing.decode("utf-8"))
        # Re-runs are idempotent when the series payload is unchanged.
        if existing_payload.get("rows") == normalized["rows"]:
            return {
                "wrote_file": False,
                "object_key": BLS_OBJECT_KEY,
                "row_count": len(normalized["rows"]),
                "checksum": sha256_bytes(existing),
            }
        revised_key = (
            f"raw/public/bls/load_date={stamp.date().isoformat()}/jolts_quits_by_industry.json"
        )
        if not backend.exists(revised_key):
            backend.write_bytes(revised_key, encoded)
        return {
            "wrote_file": True,
            "object_key": revised_key,
            "row_count": len(normalized["rows"]),
            "checksum": checksum,
        }

    backend.write_bytes(BLS_OBJECT_KEY, encoded)
    return {
        "wrote_file": True,
        "object_key": BLS_OBJECT_KEY,
        "row_count": len(normalized["rows"]),
        "checksum": checksum,
    }
