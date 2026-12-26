"""Load append-only raw objects into DuckDB (dev) or Snowflake (prod)."""

from __future__ import annotations

import io
import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from shiftwise_pipeline.config import PipelineConfig, load_pipeline_config
from shiftwise_pipeline.contracts import read_tabular_bytes
from shiftwise_pipeline.load_manifest import (
    append_load_record,
    load_load_manifest,
    loaded_keys,
)
from shiftwise_pipeline.redact import redact_exception
from shiftwise_pipeline.storage import StorageBackend, get_storage, sha256_bytes

METADATA_COLUMNS = ("_file_name", "_file_version", "_file_checksum", "_loaded_at")

RAW_TABLES = (
    "employers",
    "workers",
    "shifts",
    "transfers",
    "payroll_runs",
    "payroll_lines",
    "client_hr_extract",
    "settlement_files",
    "payroll_deductions",
    "bls_jolts",
)

FILE_TYPE_TABLES = {
    "client_hr_extract": "client_hr_extract",
    "settlement": "settlement_files",
    "payroll_deductions": "payroll_deductions",
}

TABLE_COLUMNS: dict[str, tuple[str, ...]] = {
    "employers": (
        "employer_id",
        "employer_name",
        "industry",
        "state",
        "headcount",
        "pay_frequency",
        "go_live_date",
        "is_largest_client",
        "updated_at",
        "_batch_id",
        "_extracted_at",
    ),
    "workers": (
        "worker_id",
        "employer_id",
        "hired_date",
        "terminated_date",
        "hourly_wage_usd",
        "state",
        "updated_at",
        "_batch_id",
        "_extracted_at",
    ),
    "shifts": (
        "shift_id",
        "worker_id",
        "employer_id",
        "shift_date",
        "hours_worked",
        "hourly_wage_usd",
        "gross_pay_usd",
        "updated_at",
        "_batch_id",
        "_extracted_at",
    ),
    "transfers": (
        "transfer_id",
        "worker_id",
        "employer_id",
        "transfer_ts",
        "amount_usd",
        "fee_usd",
        "status",
        "updated_at",
        "_batch_id",
        "_extracted_at",
    ),
    "payroll_runs": (
        "payroll_run_id",
        "employer_id",
        "period_start",
        "period_end",
        "pay_date",
        "updated_at",
        "_batch_id",
        "_extracted_at",
    ),
    "payroll_lines": (
        "payroll_line_id",
        "payroll_run_id",
        "worker_id",
        "employer_id",
        "gross_pay_usd",
        "transfer_deduction_usd",
        "net_pay_usd",
        "updated_at",
        "_batch_id",
        "_extracted_at",
    ),
    "client_hr_extract": (
        "employer_id",
        "worker_id",
        "hired_date",
        "terminated_date",
        "hourly_wage_usd",
        "state",
    ),
    "settlement_files": (
        "transfer_id",
        "worker_id",
        "employer_id",
        "transfer_ts",
        "amount_usd",
        "fee_usd",
        "status",
    ),
    "payroll_deductions": (
        "payroll_line_id",
        "payroll_run_id",
        "worker_id",
        "employer_id",
        "gross_pay_usd",
        "transfer_deduction_usd",
        "net_pay_usd",
    ),
    "bls_jolts": (
        "series_id",
        "industry",
        "year",
        "period",
        "month",
        "quits_rate",
        "extracted_at",
    ),
}


@dataclass(frozen=True)
class RawObject:
    object_key: str
    table_name: str
    file_name: str
    file_version: str


def classify_raw_key(key: str) -> RawObject | None:
    normalized = key.replace("\\", "/").lstrip("/")
    parts = Path(normalized).parts
    if len(parts) < 2 or parts[0] != "raw":
        return None
    file_name = Path(normalized).name
    if file_name in {".gitkeep", "reason.json"}:
        return None
    if parts[1] == "supabase" and len(parts) >= 3:
        table_name = parts[2]
        if table_name not in RAW_TABLES or not file_name.endswith(".parquet"):
            return None
        version = Path(file_name).stem
        return RawObject(normalized, table_name, file_name, version)
    if parts[1] == "files" and len(parts) >= 4:
        file_type = parts[2]
        table_name = FILE_TYPE_TABLES.get(file_type)
        if table_name is None:
            return None
        version = "v1"
        for part in parts:
            if part.startswith("v") and part[1:].isdigit():
                version = part
        return RawObject(normalized, table_name, file_name, version)
    if parts[1] == "public" and len(parts) >= 3 and parts[2] == "bls":
        if not file_name.endswith(".json"):
            return None
        version = "v1"
        for token in file_name.split("."):
            if token.startswith("v") and token[1:].isdigit():
                version = token
        return RawObject(normalized, "bls_jolts", file_name, version)
    return None


def _stringify(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, datetime):
        stamp = value if value.tzinfo else value.replace(tzinfo=UTC)
        return stamp.astimezone(UTC).isoformat()
    if isinstance(value, bool):
        return value
    return value


def read_raw_rows(raw: RawObject, data: bytes) -> list[dict[str, Any]]:
    suffix = Path(raw.file_name).suffix.lower()
    if suffix == ".parquet":
        table = pq.read_table(io.BytesIO(data))
        rows = table.to_pylist()
    elif suffix == ".json":
        payload = json.loads(data.decode("utf-8"))
        if raw.table_name == "bls_jolts":
            extracted_at = payload.get("extracted_at") if isinstance(payload, dict) else None
            source_rows = payload.get("rows") if isinstance(payload, dict) else payload
            if not isinstance(source_rows, list):
                raise ValueError(f"BLS payload {raw.file_name} is missing rows")
            rows = []
            for row in source_rows:
                if not isinstance(row, dict):
                    raise ValueError(f"BLS payload {raw.file_name} contains a non-object row")
                item = dict(row)
                item.setdefault("extracted_at", extracted_at)
                rows.append(item)
        elif isinstance(payload, list):
            rows = payload
        else:
            raise ValueError(f"Unsupported JSON payload in {raw.file_name}")
    else:
        _columns, rows = read_tabular_bytes(raw.file_name, data)
    allowed = set(TABLE_COLUMNS[raw.table_name])
    cleaned: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(f"{raw.object_key} contains a non-object row")
        cleaned.append({column: _stringify(row.get(column)) for column in allowed})
    return cleaned


def rows_to_load_table(
    table_name: str,
    rows: list[dict[str, Any]],
    raw: RawObject,
    checksum: str,
    loaded_at: datetime,
) -> pa.Table:
    columns = list(TABLE_COLUMNS[table_name]) + list(METADATA_COLUMNS)
    stamped = []
    for row in rows:
        payload = {column: row.get(column) for column in TABLE_COLUMNS[table_name]}
        payload["_file_name"] = raw.file_name
        payload["_file_version"] = raw.file_version
        payload["_file_checksum"] = checksum
        payload["_loaded_at"] = loaded_at.astimezone(UTC)
        stamped.append(payload)
    arrays = []
    for column in columns:
        if column == "_loaded_at":
            arrays.append(
                pa.array([item.get(column) for item in stamped], type=pa.timestamp("us", tz="UTC"))
            )
            continue
        values = []
        for item in stamped:
            value = item.get(column)
            values.append(None if value is None else str(value))
        arrays.append(pa.array(values, type=pa.string()))
    return pa.Table.from_arrays(arrays, names=columns)


def empty_load_table(table_name: str) -> pa.Table:
    columns = list(TABLE_COLUMNS[table_name]) + list(METADATA_COLUMNS)
    arrays = []
    for column in columns:
        if column == "_loaded_at":
            arrays.append(pa.array([], type=pa.timestamp("us", tz="UTC")))
        else:
            arrays.append(pa.array([], type=pa.string()))
    return pa.Table.from_arrays(arrays, names=columns)


def _column_ddl(column: str, timestamp_type: str) -> str:
    if column == "_loaded_at":
        return f"{column} {timestamp_type}"
    return f"{column} varchar"


class DuckDBWarehouse:
    def __init__(self, path: Path) -> None:
        import duckdb

        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.connection = duckdb.connect(str(path))
        self.connection.execute("create schema if not exists raw")
        for table_name in RAW_TABLES:
            self.ensure_table(table_name)

    def ensure_table(self, table_name: str) -> None:
        columns = list(TABLE_COLUMNS[table_name]) + list(METADATA_COLUMNS)
        column_sql = ", ".join(_column_ddl(column, "timestamptz") for column in columns)
        self.connection.execute(f"create table if not exists raw.{table_name} ({column_sql})")

    def load_table(self, table_name: str, table: pa.Table) -> int:
        self.ensure_table(table_name)
        if table.num_rows == 0:
            return 0
        self.connection.register("incoming_load", table)
        column_list = ", ".join(table.column_names)
        self.connection.execute(
            f"insert into raw.{table_name} ({column_list}) select {column_list} from incoming_load"
        )
        self.connection.unregister("incoming_load")
        return table.num_rows

    def close(self) -> None:
        self.connection.close()


class SnowflakeWarehouse:
    def __init__(self, config: PipelineConfig) -> None:
        import snowflake.connector
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives import serialization

        private_key_pem = config.snowflake_private_key
        if not private_key_pem and config.snowflake_private_key_path:
            private_key_pem = Path(config.snowflake_private_key_path).read_text(encoding="utf-8")
        if not private_key_pem:
            raise RuntimeError("Snowflake private key is not configured")
        password = (
            config.snowflake_private_key_passphrase.encode("utf-8")
            if config.snowflake_private_key_passphrase
            else None
        )
        private_key = serialization.load_pem_private_key(
            private_key_pem.encode("utf-8"),
            password=password,
            backend=default_backend(),
        )
        private_key_der = private_key.private_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.config = config
        self.connection = snowflake.connector.connect(
            account=config.snowflake_account,
            user=config.snowflake_user,
            private_key=private_key_der,
            warehouse=config.snowflake_warehouse,
            database=config.snowflake_database,
            schema=config.snowflake_schema,
            role=config.snowflake_role,
        )
        for table_name in RAW_TABLES:
            self.ensure_table(table_name)

    def _table_fqn(self, table_name: str) -> str:
        return (
            f"{self.config.snowflake_database}.{self.config.snowflake_schema}.{table_name.upper()}"
        )

    def ensure_table(self, table_name: str) -> None:
        columns = list(TABLE_COLUMNS[table_name]) + list(METADATA_COLUMNS)
        column_sql = ", ".join(_column_ddl(column, "timestamp_tz") for column in columns)
        with self.connection.cursor() as cursor:
            cursor.execute(
                f"create table if not exists {self._table_fqn(table_name)} ({column_sql})"
            )

    def load_table(self, table_name: str, table: pa.Table) -> int:
        self.ensure_table(table_name)
        if table.num_rows == 0:
            return 0
        stage = (
            f"@{self.config.snowflake_database}.{self.config.snowflake_schema}."
            f"{self.config.snowflake_stage}"
        )
        with tempfile.TemporaryDirectory() as tmp:
            parquet_path = Path(tmp) / f"{table_name}.parquet"
            pq.write_table(table, parquet_path)
            with self.connection.cursor() as cursor:
                cursor.execute(
                    f"put file://{parquet_path} {stage} auto_compress=false overwrite=true"
                )
                cursor.execute(
                    "copy into "
                    f"{self._table_fqn(table_name)} from {stage}/{parquet_path.name} "
                    "file_format=(type=parquet) match_by_column_name=case_insensitive "
                    "purge=true"
                )
        return table.num_rows

    def close(self) -> None:
        self.connection.close()


def open_warehouse(config: PipelineConfig) -> DuckDBWarehouse | SnowflakeWarehouse:
    if config.use_snowflake:
        return SnowflakeWarehouse(config)
    return DuckDBWarehouse(config.duckdb_path)


def load_warehouse(
    storage: StorageBackend | None = None,
    config: PipelineConfig | None = None,
    loaded_at: datetime | None = None,
    warehouse: DuckDBWarehouse | SnowflakeWarehouse | None = None,
) -> dict[str, Any]:
    resolved = config or load_pipeline_config()
    backend = storage or get_storage(resolved)
    stamp = loaded_at or datetime.now(UTC)
    records = load_load_manifest(backend)
    already_loaded = loaded_keys(records)
    owns_warehouse = warehouse is None
    target = warehouse or open_warehouse(resolved)
    results: list[dict[str, Any]] = []
    loaded_count = 0
    skipped_count = 0
    failed: list[str] = []
    try:
        for table_name in RAW_TABLES:
            target.ensure_table(table_name)
        for key in backend.list_keys("raw/"):
            raw = classify_raw_key(key)
            if raw is None:
                continue
            data = backend.read_bytes(key)
            checksum = sha256_bytes(data)
            if (raw.object_key, checksum) in already_loaded:
                skipped_count += 1
                results.append(
                    {
                        "object_key": raw.object_key,
                        "table_name": raw.table_name,
                        "checksum": checksum,
                        "status": "skipped_already_loaded",
                    }
                )
                continue
            try:
                rows = read_raw_rows(raw, data)
                table = rows_to_load_table(raw.table_name, rows, raw, checksum, stamp)
                row_count = target.load_table(raw.table_name, table)
            except Exception as exc:
                failed.append(raw.object_key)
                record = append_load_record(
                    backend,
                    {
                        "object_key": raw.object_key,
                        "file_name": raw.file_name,
                        "file_version": raw.file_version,
                        "checksum": checksum,
                        "table_name": raw.table_name,
                        "row_count": 0,
                        "status": "failed",
                        "error": redact_exception(exc),
                        "loaded_at": stamp.isoformat(),
                        "target": resolved.warehouse_target,
                    },
                )
                results.append(record)
                continue
            record = append_load_record(
                backend,
                {
                    "object_key": raw.object_key,
                    "file_name": raw.file_name,
                    "file_version": raw.file_version,
                    "checksum": checksum,
                    "table_name": raw.table_name,
                    "row_count": row_count,
                    "status": "loaded",
                    "loaded_at": stamp.isoformat(),
                    "target": resolved.warehouse_target,
                },
            )
            already_loaded[(raw.object_key, checksum)] = record
            loaded_count += 1
            results.append(record)
    finally:
        if owns_warehouse:
            target.close()
    if failed:
        raise RuntimeError("Warehouse load failed for: " + ", ".join(failed))
    return {
        "target": resolved.warehouse_target,
        "loaded": loaded_count,
        "skipped": skipped_count,
        "results": results,
    }
