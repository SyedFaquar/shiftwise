"""Incremental Supabase extract into append-only Parquet files."""

from __future__ import annotations

import io
import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from shiftwise_pipeline.config import PipelineConfig, load_pipeline_config
from shiftwise_pipeline.redact import redact_exception
from shiftwise_pipeline.retry import NETWORK_RETRY
from shiftwise_pipeline.storage import StorageBackend, get_storage, read_json, write_json
from shiftwise_pipeline.watermarks import (
    load_watermarks,
    max_updated_at,
    parse_timestamp,
    query_cutoff,
    save_watermarks,
    watermark_for,
)

OPERATIONAL_TABLES = (
    "employers",
    "workers",
    "shifts",
    "transfers",
    "payroll_runs",
    "payroll_lines",
)

PRIMARY_KEYS = {
    "employers": "employer_id",
    "workers": "worker_id",
    "shifts": "shift_id",
    "transfers": "transfer_id",
    "payroll_runs": "payroll_run_id",
    "payroll_lines": "payroll_line_id",
}

EXTRACTED_KEYS_KEY = "state/extracted_keys.json"
BACKFILL_UPDATED_AT = datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC)

TABLE_SCHEMAS: dict[str, pa.Schema] = {
    "employers": pa.schema(
        [
            ("employer_id", pa.string()),
            ("employer_name", pa.string()),
            ("industry", pa.string()),
            ("state", pa.string()),
            ("headcount", pa.int64()),
            ("pay_frequency", pa.string()),
            ("go_live_date", pa.string()),
            ("is_largest_client", pa.bool_()),
            ("updated_at", pa.string()),
            ("_batch_id", pa.string()),
            ("_extracted_at", pa.string()),
        ]
    ),
    "workers": pa.schema(
        [
            ("worker_id", pa.string()),
            ("employer_id", pa.string()),
            ("hired_date", pa.string()),
            ("terminated_date", pa.string()),
            ("hourly_wage_usd", pa.float64()),
            ("state", pa.string()),
            ("updated_at", pa.string()),
            ("_batch_id", pa.string()),
            ("_extracted_at", pa.string()),
        ]
    ),
    "shifts": pa.schema(
        [
            ("shift_id", pa.string()),
            ("worker_id", pa.string()),
            ("employer_id", pa.string()),
            ("shift_date", pa.string()),
            ("hours_worked", pa.float64()),
            ("hourly_wage_usd", pa.float64()),
            ("gross_pay_usd", pa.float64()),
            ("updated_at", pa.string()),
            ("_batch_id", pa.string()),
            ("_extracted_at", pa.string()),
        ]
    ),
    "transfers": pa.schema(
        [
            ("transfer_id", pa.string()),
            ("worker_id", pa.string()),
            ("employer_id", pa.string()),
            ("transfer_ts", pa.string()),
            ("amount_usd", pa.float64()),
            ("fee_usd", pa.float64()),
            ("status", pa.string()),
            ("updated_at", pa.string()),
            ("_batch_id", pa.string()),
            ("_extracted_at", pa.string()),
        ]
    ),
    "payroll_runs": pa.schema(
        [
            ("payroll_run_id", pa.string()),
            ("employer_id", pa.string()),
            ("period_start", pa.string()),
            ("period_end", pa.string()),
            ("pay_date", pa.string()),
            ("updated_at", pa.string()),
            ("_batch_id", pa.string()),
            ("_extracted_at", pa.string()),
        ]
    ),
    "payroll_lines": pa.schema(
        [
            ("payroll_line_id", pa.string()),
            ("payroll_run_id", pa.string()),
            ("worker_id", pa.string()),
            ("employer_id", pa.string()),
            ("gross_pay_usd", pa.float64()),
            ("transfer_deduction_usd", pa.float64()),
            ("net_pay_usd", pa.float64()),
            ("updated_at", pa.string()),
            ("_batch_id", pa.string()),
            ("_extracted_at", pa.string()),
        ]
    ),
}

FetchRows = Callable[[str, datetime], list[dict[str, Any]]]


def _json_ready(value: object) -> object:
    if isinstance(value, datetime):
        stamp = value if value.tzinfo else value.replace(tzinfo=UTC)
        return stamp.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: _json_ready(value) for key, value in row.items()}


def _derive_updated_at(table_name: str, row: dict[str, Any]) -> str:
    if row.get("updated_at"):
        return parse_timestamp(row["updated_at"]).isoformat()
    if table_name == "transfers" and row.get("transfer_ts"):
        return parse_timestamp(row["transfer_ts"]).isoformat()
    for field in ("pay_date", "shift_date", "terminated_date", "hired_date", "go_live_date"):
        if row.get(field):
            return parse_timestamp(f"{row[field]}T00:00:00+00:00").isoformat()
    return BACKFILL_UPDATED_AT.isoformat()


def load_extracted_keys(storage: StorageBackend) -> dict[str, dict[str, str]]:
    payload = read_json(storage, EXTRACTED_KEYS_KEY)
    if not payload or not isinstance(payload, dict):
        return {}
    tables = payload.get("tables", payload)
    result: dict[str, dict[str, str]] = {}
    if not isinstance(tables, dict):
        return result
    for table_name, mapping in tables.items():
        if isinstance(mapping, dict):
            result[str(table_name)] = {str(key): str(value) for key, value in mapping.items()}
    return result


def save_extracted_keys(storage: StorageBackend, extracted: dict[str, dict[str, str]]) -> None:
    write_json(storage, EXTRACTED_KEYS_KEY, {"tables": extracted})


@NETWORK_RETRY
def fetch_postgres_rows(db_url: str, table_name: str, cutoff: datetime) -> list[dict[str, Any]]:
    import psycopg
    from psycopg.rows import dict_row

    sql = (
        f"select * from {table_name} "
        "where updated_at > %s "
        f"order by updated_at, {PRIMARY_KEYS[table_name]}"
    )
    try:
        with (
            psycopg.connect(db_url, row_factory=dict_row) as connection,
            connection.cursor() as cursor,
        ):
            cursor.execute(sql, (cutoff,))
            rows = cursor.fetchall()
    except Exception as exc:
        raise RuntimeError(f"database extract failed: {redact_exception(exc, [db_url])}") from None
    return [_normalize_row(dict(row)) for row in rows]


def fetch_local_rows(
    operational_dir: Path, table_name: str, cutoff: datetime, include_all: bool = False
) -> list[dict[str, Any]]:
    path = operational_dir / f"{table_name}.jsonl"
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            row["updated_at"] = _derive_updated_at(table_name, row)
            if include_all or parse_timestamp(row["updated_at"]) > cutoff:
                rows.append(_normalize_row(row))
    rows.sort(key=lambda item: (item["updated_at"], str(item.get(PRIMARY_KEYS[table_name], ""))))
    return rows


def _row_fingerprint(row: dict[str, Any]) -> str:
    payload = {
        key: value
        for key, value in row.items()
        if key not in {"updated_at", "_batch_id", "_extracted_at"}
    }
    encoded = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    from shiftwise_pipeline.storage import sha256_bytes

    return sha256_bytes(encoded)


def rows_to_parquet_bytes(table_name: str, rows: list[dict[str, Any]]) -> bytes:
    schema = TABLE_SCHEMAS[table_name]
    allowed = {field.name for field in schema}
    aligned = []
    for row in rows:
        extra = sorted(key for key in row if key not in allowed)
        if extra:
            raise RuntimeError(f"{table_name} schema drift: unexpected columns {', '.join(extra)}")
        aligned.append({field.name: row.get(field.name) for field in schema})
    table = pa.Table.from_pylist(aligned, schema=schema)
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    return buffer.getvalue()


def _pending_rows(
    rows: list[dict[str, Any]],
    table_name: str,
    watermark: datetime | None,
    extracted: dict[str, str],
) -> list[dict[str, Any]]:
    pending: list[dict[str, Any]] = []
    primary_key = PRIMARY_KEYS[table_name]
    for row in rows:
        key = str(row.get(primary_key, ""))
        fingerprint = _row_fingerprint(row)
        previous = extracted.get(key)
        if key not in extracted or previous != fingerprint:
            pending.append(row)
    return pending


def extract_table(
    storage: StorageBackend,
    table_name: str,
    fetch_rows: FetchRows,
    watermarks: dict[str, str],
    extracted_at: datetime,
    batch_id: str,
    extracted_keys: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    watermark = watermark_for(watermarks, table_name)
    cutoff = query_cutoff(watermark)
    rows = fetch_rows(table_name, cutoff)
    result: dict[str, Any] = {
        "table": table_name,
        "row_count": 0,
        "wrote_file": False,
        "object_key": None,
        "watermark": watermarks.get(table_name),
    }
    key_state = extracted_keys if extracted_keys is not None else load_extracted_keys(storage)
    table_keys = key_state.setdefault(table_name, {})
    pending = _pending_rows(rows, table_name, watermark, table_keys)
    if not pending:
        return result

    stamped = []
    for row in pending:
        payload = dict(row)
        if not payload.get("updated_at"):
            payload["updated_at"] = BACKFILL_UPDATED_AT.isoformat()
        payload["_batch_id"] = batch_id
        payload["_extracted_at"] = extracted_at.isoformat()
        stamped.append(payload)

    load_date = extracted_at.date().isoformat()
    object_key = f"raw/supabase/{table_name}/load_date={load_date}/{batch_id}.parquet"
    storage.write_bytes(object_key, rows_to_parquet_bytes(table_name, stamped))

    latest = max_updated_at(stamped)
    if latest is None:
        raise RuntimeError(f"{table_name} extract wrote rows without updated_at")
    if watermark is None or latest > watermark:
        watermarks[table_name] = latest.isoformat()
    save_watermarks(storage, watermarks)
    for row in stamped:
        table_keys[str(row.get(PRIMARY_KEYS[table_name], ""))] = _row_fingerprint(row)
    save_extracted_keys(storage, key_state)

    result.update(
        {
            "row_count": len(stamped),
            "wrote_file": True,
            "object_key": object_key,
            "watermark": watermarks[table_name],
        }
    )
    return result


def build_fetcher(config: PipelineConfig) -> FetchRows:
    if config.db_url:
        return lambda table_name, cutoff: fetch_postgres_rows(config.db_url, table_name, cutoff)
    if config.local_operational_dir.exists():

        def fetch_local(table_name: str, cutoff: datetime) -> list[dict[str, Any]]:
            return fetch_local_rows(
                config.local_operational_dir, table_name, cutoff, include_all=True
            )

        return fetch_local
    raise RuntimeError(
        "No extract source available. Set SUPABASE_RO_DB_URL or SUPABASE_DB_URL, "
        "or run make simulate to write local operational JSONL."
    )


def extract_supabase(
    storage: StorageBackend | None = None,
    fetch_rows: FetchRows | None = None,
    extracted_at: datetime | None = None,
    batch_id: str | None = None,
    config: PipelineConfig | None = None,
) -> list[dict[str, Any]]:
    resolved = config or load_pipeline_config()
    backend = storage or get_storage(resolved)
    fetcher = fetch_rows or build_fetcher(resolved)
    stamp = extracted_at or datetime.now(UTC)
    batch = batch_id or stamp.strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8]
    watermarks = load_watermarks(backend)
    extracted_keys = load_extracted_keys(backend)
    results = []
    for table_name in OPERATIONAL_TABLES:
        results.append(
            extract_table(
                storage=backend,
                table_name=table_name,
                fetch_rows=fetcher,
                watermarks=watermarks,
                extracted_at=stamp,
                extracted_keys=extracted_keys,
                batch_id=batch,
            )
        )
    return results
