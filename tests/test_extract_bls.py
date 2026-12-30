"""BLS JOLTS extractor with mocked HTTP."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from shiftwise_pipeline.extract_bls import BLS_OBJECT_KEY, extract_bls, load_bls_fixture
from shiftwise_pipeline.storage import LocalStorage

REPO_ROOT = Path(__file__).resolve().parents[1]
BLS_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "bls_jolts_payload.json"

BLS_PAYLOAD = {
    "status": "REQUEST_SUCCEEDED",
    "Results": {
        "series": [
            {
                "seriesID": "JTS440000000000000QUR",
                "data": [
                    {"year": "2024", "period": "M01", "value": "2.7"},
                    {"year": "2024", "period": "M13", "value": "2.6"},
                ],
            },
            {
                "seriesID": "JTS720000000000000QUR",
                "data": [{"year": "2024", "period": "M01", "value": "4.1"}],
            },
            {
                "seriesID": "JTS810000000000000QUR",
                "data": [{"year": "2024", "period": "M01", "value": "2.5"}],
            },
        ]
    },
}


def _client(payload: dict | None = None, failures: int = 0) -> httpx.Client:
    state = {"calls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"] += 1
        if state["calls"] <= failures:
            return httpx.Response(503, json={"status": "TEMPORARY_FAILURE"})
        return httpx.Response(200, json=payload or BLS_PAYLOAD)

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    client._shiftwise_calls = state  # type: ignore[attr-defined]
    return client


def test_bls_extract_writes_normalized_rows(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    client = _client()
    result = extract_bls(
        storage=storage,
        client=client,
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
    )
    assert result["wrote_file"] is True
    assert result["row_count"] == 3
    assert storage.exists(BLS_OBJECT_KEY)
    payload = storage.read_bytes(BLS_OBJECT_KEY).decode("utf-8")
    assert "retail" in payload
    assert "M13" not in payload


def test_bls_rerun_is_idempotent(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    first = extract_bls(
        storage=storage,
        client=_client(),
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
    )
    second = extract_bls(
        storage=storage,
        client=_client(),
        extracted_at=datetime(2026, 12, 26, tzinfo=UTC),
        api_key="",
    )
    assert first["wrote_file"] is True
    assert second["wrote_file"] is False
    assert storage.list_keys("raw/public/bls/") == [BLS_OBJECT_KEY]


def test_bls_retries_transient_http_errors(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path)
    client = _client(failures=2)
    result = extract_bls(
        storage=storage,
        client=client,
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
    )
    assert result["wrote_file"] is True
    assert client._shiftwise_calls["calls"] == 3  # type: ignore[attr-defined]


def test_bls_fixture_extract_does_not_need_live_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage = LocalStorage(tmp_path)
    monkeypatch.setenv("SHIFTWISE_BLS_FIXTURE", str(BLS_FIXTURE))
    payload = load_bls_fixture()
    assert payload is not None
    assert payload["status"] == "REQUEST_SUCCEEDED"

    def fail_live_fetch(*_args, **_kwargs):
        raise AssertionError("live BLS fetch should not run when a fixture is set")

    monkeypatch.setattr("shiftwise_pipeline.extract_bls.fetch_bls_payload", fail_live_fetch)
    result = extract_bls(
        storage=storage,
        extracted_at=datetime(2026, 12, 25, tzinfo=UTC),
        api_key="",
    )
    assert result["wrote_file"] is True
    assert storage.exists(BLS_OBJECT_KEY)
