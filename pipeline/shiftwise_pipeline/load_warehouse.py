"""Load append-only raw objects into DuckDB (dev) or Snowflake (prod)."""

from __future__ import annotations

import contextlib
import io
import json
import re
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from shiftwise_pipeline.config import PipelineConfig, load_pipeline_config
from shiftwise_pipeline.contracts import read_tabular_bytes
from shiftwise_pipeline.heartbeat import EXTRACT_JOBS, extract_heartbeat_timestamp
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
        "role",
        "location",
        "employment_status",
        "extract_date",
        "enrolled_date",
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
        else:
            _columns, rows = read_tabular_bytes(raw.file_name, data)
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
        payload["_file_name"] = raw.object_key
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
        self.connection.execute(
            "create table if not exists raw.pipeline_heartbeat ("
            "job_name varchar, status varchar, _loaded_at timestamptz)"
        )
        self.connection.execute(
            "create table if not exists raw.loaded_files ("
            "table_name varchar, file_name varchar, file_version varchar, "
            "file_checksum varchar, _loaded_at timestamptz)"
        )

    def ensure_table(self, table_name: str) -> None:
        columns = list(TABLE_COLUMNS[table_name]) + list(METADATA_COLUMNS)
        column_sql = ", ".join(_column_ddl(column, "timestamptz") for column in columns)
        self.connection.execute(f"create table if not exists raw.{table_name} ({column_sql})")
        existing = {
            row[0]
            for row in self.connection.execute(
                "select column_name from information_schema.columns "
                "where table_schema = 'raw' and table_name = ?",
                [table_name],
            ).fetchall()
        }
        for column in columns:
            if column not in existing:
                self.connection.execute(
                    f"alter table raw.{table_name} add column {_column_ddl(column, 'timestamptz')}"
                )

    def load_table(self, table_name: str, table: pa.Table, stage_name: str = "") -> int:
        _ = stage_name
        self.ensure_table(table_name)
        if table.num_rows == 0:
            return 0
        self.connection.register("incoming_load", table)
        column_list = ", ".join(table.column_names)
        try:
            self.connection.execute(
                "insert into raw."
                f"{table_name} ({column_list}) select {column_list} from incoming_load"
            )
        finally:
            self.connection.unregister("incoming_load")
        return table.num_rows

    def begin_transaction(self) -> None:
        self.connection.execute("begin transaction")

    def commit_transaction(self) -> None:
        self.connection.execute("commit")

    def rollback_transaction(self) -> None:
        self.connection.execute("rollback")

    def load_and_record(
        self,
        table_name: str,
        table: pa.Table,
        object_key: str,
        file_version: str,
        checksum: str,
        stamp: datetime,
        stage_name: str = "",
    ) -> int:
        self.ensure_table(table_name)
        self.begin_transaction()
        try:
            row_count = self.load_table(table_name, table, stage_name=stage_name)
            self.record_loaded_file(table_name, object_key, file_version, checksum, stamp)
            self.commit_transaction()
        except Exception:
            with contextlib.suppress(Exception):
                self.rollback_transaction()
            raise
        return row_count

    def file_present(self, table_name: str, object_key: str, checksum: str) -> bool:
        self.ensure_table(table_name)
        count = self.connection.execute(
            "select count(*) from raw.loaded_files "
            "where table_name = ? and file_name = ? and file_checksum = ?",
            [table_name, object_key, checksum],
        ).fetchone()[0]
        if int(count) > 0:
            return True
        count = self.connection.execute(
            f"select count(*) from raw.{table_name} where _file_name = ? and _file_checksum = ?",
            [object_key, checksum],
        ).fetchone()[0]
        return int(count) > 0

    def record_loaded_file(
        self,
        table_name: str,
        object_key: str,
        file_version: str,
        checksum: str,
        stamp: datetime,
    ) -> None:
        self.connection.execute(
            "insert into raw.loaded_files values (?, ?, ?, ?, ?)",
            [table_name, object_key, file_version, checksum, stamp.astimezone(UTC)],
        )

    def record_heartbeat(self, stamp: datetime, job_name: str = "supabase") -> None:
        self.connection.execute("create schema if not exists raw")
        self.connection.execute(
            "create table if not exists raw.pipeline_heartbeat ("
            "job_name varchar, status varchar, _loaded_at timestamptz)"
        )
        self.connection.execute(
            "insert into raw.pipeline_heartbeat values (?, ?, ?)",
            [job_name, "success", stamp.astimezone(UTC)],
        )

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
            session_parameters={"TIMEZONE": "UTC"},
        )
        for table_name in RAW_TABLES:
            self.ensure_table(table_name)
        with self.connection.cursor() as cursor:
            cursor.execute(
                "create table if not exists "
                f"{self.config.snowflake_database}.{self.config.snowflake_schema}."
                "LOADED_FILES (table_name varchar, file_name varchar, file_version varchar, "
                "file_checksum varchar, _loaded_at timestamp_tz)"
            )
            cursor.execute(
                "create table if not exists "
                f"{self.config.snowflake_database}.{self.config.snowflake_schema}."
                "PIPELINE_HEARTBEAT (job_name varchar, status varchar, _loaded_at timestamp_tz)"
            )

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
            for column in columns:
                cursor.execute(
                    f"alter table {self._table_fqn(table_name)} "
                    f"add column if not exists {_column_ddl(column, 'timestamp_tz')}"
                )

    def _stage_name(self) -> str:
        return (
            f"@{self.config.snowflake_database}.{self.config.snowflake_schema}."
            f"{self.config.snowflake_stage}"
        )

    def _put_parquet(self, table: pa.Table, staged_name: str, tmp: str) -> Path:
        parquet_path = Path(tmp) / staged_name
        pq.write_table(table, parquet_path)
        with self.connection.cursor() as cursor:
            cursor.execute(
                f"put file://{parquet_path} {self._stage_name()} auto_compress=false overwrite=true"
            )
        return parquet_path

    def _copy_staged(self, table_name: str, staged_name: str, expected_rows: int) -> int:
        with self.connection.cursor() as cursor:
            cursor.execute(
                snowflake_copy_sql(
                    self._table_fqn(table_name),
                    f"{self._stage_name()}/{staged_name}",
                )
            )
            result_rows = cursor.fetchall() or []
        return parse_copy_into_result(result_rows, expected_rows=expected_rows)

    def load_table(self, table_name: str, table: pa.Table, stage_name: str = "") -> int:
        self.ensure_table(table_name)
        if table.num_rows == 0:
            return 0
        staged_name = stage_name or f"{table_name}.parquet"
        with tempfile.TemporaryDirectory() as tmp:
            self._put_parquet(table, staged_name, tmp)
            return self._copy_staged(table_name, staged_name, table.num_rows)

    def begin_transaction(self) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute("begin")

    def commit_transaction(self) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute("commit")

    def rollback_transaction(self) -> None:
        with self.connection.cursor() as cursor:
            cursor.execute("rollback")

    def load_and_record(
        self,
        table_name: str,
        table: pa.Table,
        object_key: str,
        file_version: str,
        checksum: str,
        stamp: datetime,
        stage_name: str = "",
    ) -> int:
        self.ensure_table(table_name)
        staged_name = stage_name or f"{table_name}.parquet"
        with tempfile.TemporaryDirectory() as tmp:
            if table.num_rows:
                # PUT is not transactional; stage the file before BEGIN.
                self._put_parquet(table, staged_name, tmp)
            self.begin_transaction()
            try:
                row_count = 0
                if table.num_rows:
                    row_count = self._copy_staged(table_name, staged_name, table.num_rows)
                self.record_loaded_file(table_name, object_key, file_version, checksum, stamp)
                self.commit_transaction()
            except Exception:
                with contextlib.suppress(Exception):
                    self.rollback_transaction()
                raise
        return row_count

    def file_present(self, table_name: str, object_key: str, checksum: str) -> bool:
        self.ensure_table(table_name)
        loaded_files = (
            f"{self.config.snowflake_database}.{self.config.snowflake_schema}.LOADED_FILES"
        )
        with self.connection.cursor() as cursor:
            cursor.execute(
                f"select count(*) from {loaded_files} "
                "where table_name = %s and file_name = %s and file_checksum = %s",
                (table_name, object_key, checksum),
            )
            row = cursor.fetchone()
            if row and int(row[0]) > 0:
                return True
            cursor.execute(
                f"select count(*) from {self._table_fqn(table_name)} "
                "where _file_name = %s and _file_checksum = %s",
                (object_key, checksum),
            )
            row = cursor.fetchone()
        return bool(row and int(row[0]) > 0)

    def record_loaded_file(
        self,
        table_name: str,
        object_key: str,
        file_version: str,
        checksum: str,
        stamp: datetime,
    ) -> None:
        loaded_files = (
            f"{self.config.snowflake_database}.{self.config.snowflake_schema}.LOADED_FILES"
        )
        with self.connection.cursor() as cursor:
            cursor.execute(
                f"insert into {loaded_files} "
                "(table_name, file_name, file_version, file_checksum, _loaded_at) "
                "values (%s, %s, %s, %s, %s)",
                (table_name, object_key, file_version, checksum, stamp.astimezone(UTC).isoformat()),
            )

    def record_heartbeat(self, stamp: datetime, job_name: str = "supabase") -> None:
        heartbeat = (
            f"{self.config.snowflake_database}.{self.config.snowflake_schema}.PIPELINE_HEARTBEAT"
        )
        with self.connection.cursor() as cursor:
            cursor.execute(
                f"create table if not exists {heartbeat} "
                "(job_name varchar, status varchar, _loaded_at timestamp_tz)"
            )
            cursor.execute(
                f"insert into {heartbeat} (job_name, status, _loaded_at) values (%s, %s, %s)",
                (job_name, "success", stamp.astimezone(UTC).isoformat()),
            )

    def close(self) -> None:
        self.connection.close()


def snowflake_stage_object_name(object_key: str, checksum: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9._-]+", "_", object_key).strip("_")
    return f"{sanitized}_{checksum[:16]}.parquet"


def snowflake_copy_sql(table_fqn: str, stage_path: str) -> str:
    return (
        f"copy into {table_fqn} from {stage_path} "
        "file_format=(type=parquet USE_LOGICAL_TYPE=TRUE) "
        "match_by_column_name=case_insensitive purge=true"
    )


def parse_copy_into_result(rows: list[Any], expected_rows: int) -> int:
    if not rows:
        raise RuntimeError("COPY INTO returned no result")
    loaded = 0
    for row in rows:
        values = list(row) if not isinstance(row, dict) else list(row.values())
        mapping = (
            {str(key).lower(): value for key, value in row.items()} if isinstance(row, dict) else {}
        )
        status = str(mapping.get("status") or (values[1] if len(values) > 1 else "")).upper()
        rows_loaded = mapping.get("rows_loaded")
        if rows_loaded is None and len(values) > 3:
            rows_loaded = values[3]
        errors_seen = mapping.get("errors_seen")
        if errors_seen is None and len(values) > 5:
            errors_seen = values[5]
        if status not in {"LOADED", "SUCCESS"}:
            raise RuntimeError(f"COPY INTO failed with status {status or 'UNKNOWN'}")
        if int(errors_seen or 0) > 0:
            raise RuntimeError("COPY INTO reported load errors")
        loaded += int(rows_loaded or 0)
    if loaded != expected_rows:
        raise RuntimeError(
            f"COPY INTO loaded {loaded} rows but the staged file contained {expected_rows}"
        )
    return loaded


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
    already_loaded = loaded_keys(records, target=resolved.warehouse_target)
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
            manifest_key = (resolved.warehouse_target, raw.object_key, checksum)
            if target.file_present(raw.table_name, raw.object_key, checksum):
                if manifest_key not in already_loaded:
                    try:
                        reconciled_rows = len(read_raw_rows(raw, data))
                    except Exception:
                        reconciled_rows = 0
                    record = append_load_record(
                        backend,
                        {
                            "object_key": raw.object_key,
                            "file_name": raw.object_key,
                            "file_version": raw.file_version,
                            "checksum": checksum,
                            "table_name": raw.table_name,
                            "row_count": reconciled_rows,
                            "status": "loaded",
                            "loaded_at": stamp.isoformat(),
                            "target": resolved.warehouse_target,
                        },
                    )
                    already_loaded[manifest_key] = record
                skipped_count += 1
                results.append(
                    {
                        "object_key": raw.object_key,
                        "table_name": raw.table_name,
                        "checksum": checksum,
                        "status": "skipped_already_loaded",
                        "target": resolved.warehouse_target,
                    }
                )
                continue
            try:
                rows = read_raw_rows(raw, data)
                table = rows_to_load_table(raw.table_name, rows, raw, checksum, stamp)
                row_count = target.load_and_record(
                    raw.table_name,
                    table,
                    raw.object_key,
                    raw.file_version,
                    checksum,
                    stamp,
                    stage_name=snowflake_stage_object_name(raw.object_key, checksum),
                )
            except Exception as exc:
                failed.append(raw.object_key)
                record = append_load_record(
                    backend,
                    {
                        "object_key": raw.object_key,
                        "file_name": raw.object_key,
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
                    "file_name": raw.object_key,
                    "file_version": raw.file_version,
                    "checksum": checksum,
                    "table_name": raw.table_name,
                    "row_count": row_count,
                    "status": "loaded",
                    "loaded_at": stamp.isoformat(),
                    "target": resolved.warehouse_target,
                },
            )
            already_loaded[manifest_key] = record
            loaded_count += 1
            results.append(record)
        if not failed:
            for job_name in EXTRACT_JOBS:
                extract_at = extract_heartbeat_timestamp(backend, job_name)
                if extract_at is not None:
                    target.record_heartbeat(extract_at, job_name=job_name)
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
