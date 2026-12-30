"""Export warehouse marts and reports to Parquet for the Streamlit app."""

from __future__ import annotations

import ctypes
import ctypes.util
import hashlib
import io
import json
import os
import re
import shutil
import sys
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from shiftwise_pipeline.config import PipelineConfig, load_pipeline_config, repo_root
from shiftwise_pipeline.storage import StorageBackend, get_storage, sha256_bytes

STATE_PATTERN = re.compile(r"^[a-z]{2}$")
PERIOD_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2}$")
RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
SETTLEMENT_DEFECT_TABLE = "settlement"
STALE_AFTER_DAYS = 7

EXPORT_TABLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("marts", "dim_employer", ("employer_id",)),
    ("marts", "dim_pay_period", ("pay_period_id",)),
    ("marts", "dim_date", ("date_day",)),
    ("marts", "fct_ewa_transfers", ("transfer_id",)),
    ("marts", "dim_worker", ("worker_sk",)),
    ("marts", "fct_shifts", ("shift_id",)),
    ("marts", "fct_product_usage_daily", ("worker_id", "product_id", "usage_date")),
    (
        "marts",
        "mart_adoption_cohorts",
        ("employer_id", "product_id", "first_use_month", "months_since"),
    ),
    ("marts", "mart_reconciliation", ("employer_id", "pay_period_id", "file_version")),
    (
        "marts",
        "mart_reconciliation_breaks",
        ("transfer_id", "pay_period_id", "file_version"),
    ),
    ("reports", "rpt_md_ewa_annual", ("period_start", "period_end", "report_field")),
    ("reports", "rpt_md_tieout", ("check_name",)),
    ("reports", "report_fields_md", ("report_field",)),
)

FILED_INPUT_TABLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("marts", "fct_ewa_transfers", ("transfer_id",)),
    ("staging", "stg_workers", ("worker_id",)),
    ("intermediate", "int_ewa__ledger", ("transfer_id",)),
    ("marts", "mart_reconciliation_breaks", ("transfer_id", "pay_period_id", "file_version")),
    ("reports", "rpt_md_ewa_annual", ("period_start", "period_end", "report_field")),
    ("reports", "rpt_md_tieout", ("check_name",)),
)

APP_TABLES = tuple(name for _schema, name, _keys in EXPORT_TABLES) + (
    "app_health",
    "defect_detection",
)


class FiledReportExistsError(RuntimeError):
    """Raised when a filed report path already exists for the requested run_id."""


class ExportError(RuntimeError):
    """Raised when marts cannot be exported."""


class WarehouseReader(Protocol):
    def table_exists(self, schema: str, table: str) -> bool: ...

    def read_table(self, schema: str, table: str) -> pa.Table: ...

    def close(self) -> None: ...


def default_exports_root() -> Path:
    override = os.environ.get("SHIFTWISE_EXPORTS_ROOT", "").strip()
    if override:
        return Path(override)
    return repo_root() / "exports"


def default_defects_manifest() -> Path:
    override = os.environ.get("SHIFTWISE_DEFECTS_MANIFEST", "").strip()
    if override:
        return Path(override)
    return repo_root() / "simulator" / "output" / "extract" / "defects_manifest.jsonl"


def sanitize_state(state: str) -> str:
    cleaned = state.strip().lower()
    if not STATE_PATTERN.fullmatch(cleaned):
        raise ExportError(f"Invalid report state: {state!r}")
    return cleaned


def sanitize_period(period: str) -> str:
    cleaned = period.strip()
    if not PERIOD_PATTERN.fullmatch(cleaned):
        raise ExportError(f"Invalid report period: {period!r}")
    start_text, end_text = cleaned.split("_", 1)
    try:
        start = date.fromisoformat(start_text)
        end = date.fromisoformat(end_text)
    except ValueError as exc:
        raise ExportError(f"Invalid report period: {period!r}") from exc
    if end < start:
        raise ExportError(f"Report period ends before it starts: {period!r}")
    return cleaned


def sanitize_run_id(run_id: str) -> str:
    cleaned = run_id.strip()
    if not RUN_ID_PATTERN.fullmatch(cleaned):
        raise ExportError(f"Invalid run_id: {run_id!r}")
    if ".." in cleaned or "/" in cleaned or "\\" in cleaned:
        raise ExportError(f"Invalid run_id: {run_id!r}")
    return cleaned


def make_run_id(now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).astimezone(UTC)
    entropy = hashlib.sha256(stamp.isoformat().encode("utf-8")).hexdigest()[:8]
    return f"export-{stamp.strftime('%Y%m%dT%H%M%SZ')}-{entropy}"


def period_from_report(table: pa.Table) -> str:
    if table.num_rows == 0:
        return "2025-10-01_2026-04-30"
    starts = table.column("period_start").to_pylist()
    ends = table.column("period_end").to_pylist()
    start = _as_date(starts[0])
    end = _as_date(ends[0])
    if start is None or end is None:
        raise ExportError("Maryland report is missing period_start or period_end")
    return sanitize_period(f"{start.isoformat()}_{end.isoformat()}")


def _as_date(value: object) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value)[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def normalize_table(table: pa.Table) -> pa.Table:
    names = [name.lower() for name in table.column_names]
    if names != table.column_names:
        table = table.rename_columns(names)
    return table


def sort_table(table: pa.Table, keys: tuple[str, ...]) -> pa.Table:
    present = [key for key in keys if key in table.column_names]
    if table.num_rows == 0 or not present:
        return table
    indices = pc.sort_indices(table, sort_keys=[(key, "ascending") for key in present])
    return table.take(indices)


def table_to_parquet_bytes(table: pa.Table) -> bytes:
    buffer = io.BytesIO()
    pq.write_table(
        table,
        buffer,
        compression="snappy",
        use_dictionary=False,
        write_statistics=False,
        store_schema=True,
    )
    return buffer.getvalue()


def parquet_bytes_to_table(data: bytes) -> pa.Table:
    # BytesIO is a Python file object. Keep the reader single-threaded so
    # Arrow scanner workers cannot outlive the interpreter and abort on exit.
    return pq.read_table(io.BytesIO(data), use_threads=False)


def parquet_file_to_table(path: Path) -> pa.Table:
    return pq.read_table(path, memory_map=False, use_threads=False)


def checksum_table(table: pa.Table, keys: tuple[str, ...]) -> str:
    return sha256_bytes(table_to_parquet_bytes(sort_table(normalize_table(table), keys)))


class DuckDBReader:
    def __init__(self, path: Path) -> None:
        import duckdb

        if not path.is_file():
            raise ExportError(f"DuckDB warehouse is missing: {path}")
        self.connection = duckdb.connect(str(path), read_only=True)

    def table_exists(self, schema: str, table: str) -> bool:
        cursor = self.connection.cursor()
        try:
            row = cursor.execute(
                """
                select 1
                from information_schema.tables
                where table_schema = ? and table_name = ?
                """,
                [schema, table],
            ).fetchone()
        finally:
            cursor.close()
        return row is not None

    def read_table(self, schema: str, table: str) -> pa.Table:
        if not self.table_exists(schema, table):
            raise ExportError(f"Warehouse table is missing: {schema}.{table}")
        fetched = self.connection.sql(f'select * from "{schema}"."{table}"').to_arrow_table()
        return normalize_table(fetched)

    def close(self) -> None:
        self.connection.close()


class SnowflakeReader:
    def __init__(self, config: PipelineConfig) -> None:
        import snowflake.connector
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives import serialization

        private_key_pem = config.snowflake_private_key
        if not private_key_pem and config.snowflake_private_key_path:
            private_key_pem = Path(config.snowflake_private_key_path).read_text(encoding="utf-8")
        if not private_key_pem:
            raise ExportError("Snowflake private key is not configured")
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

    def _fqn(self, schema: str, table: str) -> str:
        return f"{self.config.snowflake_database}.{schema.upper()}.{table.upper()}"

    def table_exists(self, schema: str, table: str) -> bool:
        with self.connection.cursor() as cursor:
            cursor.execute(
                """
                select 1
                from information_schema.tables
                where table_catalog = %s
                  and table_schema = %s
                  and table_name = %s
                """,
                [
                    self.config.snowflake_database.upper(),
                    schema.upper(),
                    table.upper(),
                ],
            )
            return cursor.fetchone() is not None

    def read_table(self, schema: str, table: str) -> pa.Table:
        if not self.table_exists(schema, table):
            raise ExportError(f"Warehouse table is missing: {schema}.{table}")
        with self.connection.cursor() as cursor:
            cursor.execute(f"select * from {self._fqn(schema, table)}")
            fetched = cursor.fetch_arrow_all(force_return_table=True)
        if fetched is None:
            return pa.table({})
        return normalize_table(fetched)

    def close(self) -> None:
        self.connection.close()


def open_warehouse_reader(config: PipelineConfig) -> WarehouseReader:
    if config.use_snowflake:
        return SnowflakeReader(config)
    return DuckDBReader(config.duckdb_path)


def load_defects_manifest(path: Path | None) -> list[dict[str, Any]]:
    if path is None or not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        payload = json.loads(line)
        if isinstance(payload, dict):
            rows.append(payload)
    return rows


def settlement_defects(manifest: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row for row in manifest if str(row.get("table_name", "")).lower() == SETTLEMENT_DEFECT_TABLE
    ]


def measure_detection(
    manifest: list[dict[str, Any]],
    breaks: pa.Table,
) -> dict[str, Any]:
    planted = settlement_defects(manifest)
    break_keys: set[tuple[str, str]] = set()
    break_ids: set[str] = set()
    if breaks.num_rows and "transfer_id" in breaks.column_names:
        transfer_ids = [str(value) for value in breaks.column("transfer_id").to_pylist()]
        versions = (
            [str(value) for value in breaks.column("file_version").to_pylist()]
            if "file_version" in breaks.column_names
            else [""] * len(transfer_ids)
        )
        for transfer_id, version in zip(transfer_ids, versions, strict=True):
            break_keys.add((transfer_id, version))
            break_ids.add(transfer_id)

    detected_rows: list[dict[str, Any]] = []
    missed_rows: list[dict[str, Any]] = []
    detail_rows: list[dict[str, Any]] = []
    for row in planted:
        record_key = str(row.get("record_key", ""))
        file_version = str(row.get("file_version", "") or "")
        matched = (record_key, file_version) in break_keys or (
            not file_version and record_key in break_ids
        )
        detail = {
            "defect_id": row.get("defect_id"),
            "record_key": record_key,
            "file_version": file_version,
            "defect_type": row.get("defect_type"),
            "detected": matched,
        }
        detail_rows.append(detail)
        if matched:
            detected_rows.append(detail)
        else:
            missed_rows.append(detail)

    planted_count = len(planted)
    detected_count = len(detected_rows)
    rate = (detected_count / planted_count) if planted_count else None
    return {
        "planted": planted_count,
        "detected": detected_count,
        "detection_rate": rate,
        "missed": [row["defect_id"] for row in missed_rows],
        "rows": detail_rows,
    }


def _max_date(table: pa.Table, column: str) -> date | None:
    if table.num_rows == 0 or column not in table.column_names:
        return None
    values = [_as_date(value) for value in table.column(column).to_pylist()]
    present = [value for value in values if value is not None]
    return max(present) if present else None


def _tieout_passed(tieout: pa.Table) -> bool | None:
    if tieout.num_rows == 0 or "passed" not in tieout.column_names:
        return None
    values = tieout.column("passed").to_pylist()
    return all(bool(value) for value in values)


def build_health_row(
    *,
    tables: dict[str, pa.Table],
    detection: dict[str, Any],
    exported_at: datetime,
    run_id: str,
    stale_after_days: int = STALE_AFTER_DAYS,
) -> dict[str, Any]:
    transfers = tables.get("fct_ewa_transfers", pa.table({}))
    reconciliation = tables.get("mart_reconciliation", pa.table({}))
    report = tables.get("rpt_md_ewa_annual", pa.table({}))
    tieout = tables.get("rpt_md_tieout", pa.table({}))

    data_through = _max_date(transfers, "transfer_date") or _max_date(reconciliation, "period_end")
    as_of = _max_date(report, "as_of_date")
    tieout_passed = _tieout_passed(tieout)
    latest_breaks = 0
    if reconciliation.num_rows and "is_latest_file_version" in reconciliation.column_names:
        latest_mask = [
            bool(is_latest)
            and str(status) in {"break", "missing_settlement_file", "outside_pay_period"}
            for is_latest, status in zip(
                reconciliation.column("is_latest_file_version").to_pylist(),
                reconciliation.column("reconciliation_status").to_pylist(),
                strict=True,
            )
        ]
        latest_breaks = sum(1 for flag in latest_mask if flag)

    stale = False
    if data_through is None:
        stale = True
    else:
        stale = data_through < (exported_at.date() - timedelta(days=stale_after_days))

    if tieout_passed is False:
        status = "error"
    elif detection["planted"] and detection["detection_rate"] != 1.0:
        status = "degraded"
    elif stale:
        status = "stale"
    elif latest_breaks:
        status = "attention"
    else:
        status = "healthy"

    return {
        "run_id": run_id,
        "exported_at": exported_at.isoformat(),
        "data_through_date": data_through.isoformat() if data_through else None,
        "as_of_date": as_of.isoformat() if as_of else None,
        "status": status,
        "stale": stale,
        "tieout_passed": tieout_passed,
        "detection_rate": detection["detection_rate"],
        "defects_planted": detection["planted"],
        "defects_detected": detection["detected"],
        "latest_break_periods": latest_breaks,
        "reconciliation_rows": reconciliation.num_rows,
        "break_rows": tables.get("mart_reconciliation_breaks", pa.table({})).num_rows,
        "report_rows": report.num_rows,
        "tieout_rows": tieout.num_rows,
    }


def _write_local(path: Path, data: bytes) -> None:
    _atomic_write_bytes(path, data)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp_path.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def _lock_file(handle: Any, exclusive: bool) -> None:
    try:
        import fcntl
    except ImportError:
        fcntl = None
    if fcntl is not None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX if exclusive else fcntl.LOCK_UN)
        return
    try:
        import msvcrt
    except ImportError as exc:
        raise ExportError("File locking requires fcntl or msvcrt") from exc
    handle.seek(0)
    if handle.read(1) == "":
        handle.write("0")
        handle.flush()
    handle.seek(0)
    msvcrt.locking(
        handle.fileno(),
        msvcrt.LK_LOCK if exclusive else msvcrt.LK_UNLCK,
        1,
    )


@contextmanager
def _exclusive_file_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as handle:
        _lock_file(handle, exclusive=True)
        try:
            yield
        finally:
            _lock_file(handle, exclusive=False)


def _export_dir_is_complete(directory: Path) -> bool:
    manifest_path = directory / "export_manifest.json"
    if not directory.is_dir() or not manifest_path.is_file():
        return False
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    tables = manifest.get("tables") if isinstance(manifest, dict) else None
    if not isinstance(tables, dict) or not tables:
        return False
    return all((directory / f"{name}.parquet").is_file() for name in tables)


def recover_latest_export(exports_root: Path) -> Path:
    latest_dir = exports_root / "latest"
    previous_dir = exports_root / ".latest-previous"
    if not latest_dir.exists() and previous_dir.is_dir():
        previous_dir.rename(latest_dir)
    elif previous_dir.exists() and _export_dir_is_complete(latest_dir):
        shutil.rmtree(previous_dir)
    return latest_dir


def _rename_exchange(left: Path, right: Path) -> None:
    libc_name = ctypes.util.find_library("c")
    if libc_name is None:
        raise ExportError("Atomic export publish requires a C library")
    libc = ctypes.CDLL(libc_name, use_errno=True)
    left_b = os.fsencode(left)
    right_b = os.fsencode(right)
    if sys.platform.startswith("linux"):
        renameat2 = libc.renameat2
        renameat2.argtypes = [
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_uint,
        ]
        renameat2.restype = ctypes.c_int
        result = renameat2(-100, left_b, -100, right_b, 2)
    elif sys.platform == "darwin":
        renamex_np = libc.renamex_np
        renamex_np.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        renamex_np.restype = ctypes.c_int
        result = renamex_np(left_b, right_b, 0x00000002)
    else:
        raise ExportError(f"Atomic export publish is not supported on {sys.platform}")
    if result != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(left), None, str(right))


def publish_staged_export(exports_root: Path, staging_dir: Path) -> Path:
    recover_latest_export(exports_root)
    latest_dir = exports_root / "latest"
    if latest_dir.exists():
        _rename_exchange(staging_dir, latest_dir)
        shutil.rmtree(staging_dir)
    else:
        staging_dir.rename(latest_dir)
    return latest_dir


def _cleanup_staging_dirs(exports_root: Path, keep: Path | None = None) -> None:
    for path in exports_root.glob(".latest-staging*"):
        if path.is_dir() and path != keep:
            shutil.rmtree(path)


def _filed_paths(exports_root: Path, state: str, period: str, run_id: str) -> tuple[Path, Path]:
    folder = exports_root / "filed" / state / period
    return folder / f"{run_id}.parquet", folder / f"{run_id}.checksums.json"


def filed_report_exists(
    exports_root: Path,
    state: str,
    period: str,
    run_id: str,
    storage: StorageBackend | None = None,
) -> bool:
    parquet_path, checksum_path = _filed_paths(exports_root, state, period, run_id)
    if parquet_path.exists() or checksum_path.exists():
        return True
    if storage is None:
        return False
    parquet_key = f"exports/filed/{state}/{period}/{run_id}.parquet"
    checksum_key = f"exports/filed/{state}/{period}/{run_id}.checksums.json"
    return storage.exists(parquet_key) or storage.exists(checksum_key)


def _publish_bytes(
    local_path: Path,
    data: bytes,
    storage: StorageBackend | None,
    storage_key: str,
) -> None:
    _write_local(local_path, data)
    if storage is not None:
        storage.write_bytes(storage_key, data)


@dataclass
class ExportResult:
    run_id: str
    exports_root: Path
    latest_dir: Path
    filed_report: Path | None
    health: dict[str, Any]
    detection: dict[str, Any]
    checksums: dict[str, str]


def _local_checksum(path: Path) -> str | None:
    if not path.is_file():
        return None
    return sha256_bytes(path.read_bytes())


def _remote_checksum(storage: StorageBackend | None, key: str) -> str | None:
    if storage is None or not storage.exists(key):
        return None
    return sha256_bytes(storage.read_bytes(key))


def _sync_filed_bytes(
    local_path: Path,
    data: bytes,
    storage: StorageBackend | None,
    storage_key: str,
    *,
    replace_incomplete_local: bool = False,
) -> None:
    expected = sha256_bytes(data)
    local_sum = _local_checksum(local_path)
    remote_sum = _remote_checksum(storage, storage_key)
    if local_sum is not None and local_sum != expected and not replace_incomplete_local:
        raise FiledReportExistsError(
            f"Filed report already exists at {local_path} with a different checksum"
        )
    if remote_sum is not None and remote_sum != expected:
        raise FiledReportExistsError(
            f"Filed report already exists at {storage_key} with a different checksum"
        )
    if local_sum != expected:
        _write_local(local_path, data)
    if storage is not None and remote_sum is None:
        storage.write_bytes(storage_key, data)


def _checksum_payload_without_filed_at(payload: dict[str, Any]) -> dict[str, Any]:
    comparable = dict(payload)
    comparable.pop("filed_at", None)
    return comparable


def _load_checksum_payload(raw: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError("Filed checksums file is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ExportError("Filed checksums file is not a JSON object")
    return payload


def _validate_latest_manifest(latest_dir: Path, manifest: dict[str, Any]) -> None:
    tables_meta = manifest.get("tables")
    if not isinstance(tables_meta, dict) or not tables_meta:
        raise ExportError("Refusing to file: the export is incomplete. Run make export again")
    for name, meta in tables_meta.items():
        path = latest_dir / f"{name}.parquet"
        expected = meta.get("sha256") if isinstance(meta, dict) else None
        if not path.is_file() or expected != sha256_bytes(path.read_bytes()):
            raise ExportError("Refusing to file: the export is incomplete. Run make export again")


def file_maryland_report(
    *,
    run_id: str,
    config: PipelineConfig | None = None,
    exports_root: Path | None = None,
    storage: StorageBackend | None = None,
    filed_at: datetime | None = None,
    publish_remote: bool = True,
) -> Path:
    resolved = config or load_pipeline_config()
    root = Path(exports_root) if exports_root is not None else default_exports_root()
    stamp = (filed_at or datetime.now(UTC)).astimezone(UTC)
    resolved_run_id = sanitize_run_id(run_id)
    remote = storage
    if remote is None and publish_remote and resolved.use_r2:
        remote = get_storage(resolved)

    with _exclusive_file_lock(root / ".export.lock"):
        recover_latest_export(root)
    latest_dir = root / "latest"
    report_path = latest_dir / "rpt_md_ewa_annual.parquet"
    tieout_path = latest_dir / "rpt_md_tieout.parquet"
    health_path = latest_dir / "app_health.parquet"
    manifest_path = latest_dir / "export_manifest.json"
    if (
        not report_path.is_file()
        or not tieout_path.is_file()
        or not health_path.is_file()
        or not manifest_path.is_file()
    ):
        raise ExportError("Refusing to file: latest report exports are missing")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExportError("Refusing to file: export manifest is not valid JSON") from exc
    if not isinstance(manifest, dict):
        raise ExportError("Refusing to file: export manifest is not a JSON object")
    input_checksums = manifest.get("input_checksums")
    if not isinstance(input_checksums, dict) or not input_checksums:
        raise ExportError("Refusing to file: export manifest is missing input checksums")
    _validate_latest_manifest(latest_dir, manifest)
    report_bytes = report_path.read_bytes()
    report = parquet_file_to_table(report_path)
    tieout = parquet_file_to_table(tieout_path)
    report_sha = sha256_bytes(report_bytes)
    tieout_passed = _tieout_passed(tieout)
    if report.num_rows == 0 or tieout_passed is not True:
        raise ExportError("Refusing to file: the report is empty or its tie-out did not pass")

    state = sanitize_state("md")
    period = period_from_report(report)
    parquet_path, checksum_path = _filed_paths(root, state, period, resolved_run_id)
    parquet_key = f"exports/filed/{state}/{period}/{resolved_run_id}.parquet"
    checksum_key = f"exports/filed/{state}/{period}/{resolved_run_id}.checksums.json"
    lock_path = parquet_path.with_suffix(".lock")
    with _exclusive_file_lock(lock_path):
        local_report_sum = _local_checksum(parquet_path)
        remote_report_sum = _remote_checksum(remote, parquet_key)
        local_sidecar_exists = checksum_path.is_file()
        remote_sidecar_exists = remote is not None and remote.exists(checksum_key)
        sidecar_exists = local_sidecar_exists or remote_sidecar_exists
        if local_report_sum is not None and local_report_sum != report_sha and sidecar_exists:
            raise FiledReportExistsError(
                "Filed report already exists for "
                f"{state}/{period}/{resolved_run_id} with a different checksum"
            )
        if remote_report_sum is not None and remote_report_sum != report_sha:
            raise FiledReportExistsError(
                "Filed report already exists for "
                f"{state}/{period}/{resolved_run_id} with a different checksum"
            )

        expected_payload = {
            "run_id": resolved_run_id,
            "state": state,
            "period": period,
            "report_sha256": report_sha,
            "input_checksums": input_checksums,
            "tieout_passed": tieout_passed,
        }
        existing_checksum_bytes: bytes | None = None
        if local_sidecar_exists:
            existing_checksum_bytes = checksum_path.read_bytes()
        elif remote_sidecar_exists and remote is not None:
            existing_checksum_bytes = remote.read_bytes(checksum_key)
        if existing_checksum_bytes is not None:
            existing_payload = _load_checksum_payload(existing_checksum_bytes)
            if existing_payload.get("report_sha256") != report_sha:
                raise FiledReportExistsError(
                    "Filed checksums already exist for "
                    f"{state}/{period}/{resolved_run_id} with a different report checksum"
                )
            if _checksum_payload_without_filed_at(existing_payload) != expected_payload:
                raise FiledReportExistsError(
                    "Filed checksums already exist for "
                    f"{state}/{period}/{resolved_run_id} with different content"
                )
            checksum_bytes = existing_checksum_bytes
        else:
            checksum_payload = {**expected_payload, "filed_at": stamp.isoformat()}
            checksum_bytes = (
                json.dumps(checksum_payload, indent=2, sort_keys=True, default=str).encode("utf-8")
                + b"\n"
            )
        _sync_filed_bytes(
            parquet_path,
            report_bytes,
            remote,
            parquet_key,
            replace_incomplete_local=not sidecar_exists,
        )
        _sync_filed_bytes(checksum_path, checksum_bytes, remote, checksum_key)
        filed_sha = _local_checksum(parquet_path)
        sidecar_payload = _load_checksum_payload(checksum_path.read_bytes())
        if filed_sha != sidecar_payload.get("report_sha256"):
            raise ExportError("Filed report checksum does not match its sidecar")
    return parquet_path


def export_marts(
    *,
    config: PipelineConfig | None = None,
    reader: WarehouseReader | None = None,
    exports_root: Path | None = None,
    run_id: str | None = None,
    defects_manifest: Path | None = None,
    file_report: bool = False,
    storage: StorageBackend | None = None,
    exported_at: datetime | None = None,
    publish_remote: bool = True,
) -> ExportResult:
    resolved = config or load_pipeline_config()
    owns_reader = reader is None
    warehouse = reader or open_warehouse_reader(resolved)
    root = Path(exports_root) if exports_root is not None else default_exports_root()
    stamp = (exported_at or datetime.now(UTC)).astimezone(UTC)
    resolved_run_id = sanitize_run_id(run_id) if run_id else make_run_id(stamp)
    manifest_path = defects_manifest if defects_manifest is not None else default_defects_manifest()
    remote = storage
    if remote is None and publish_remote and resolved.use_r2:
        remote = get_storage(resolved)

    try:
        tables: dict[str, pa.Table] = {}
        checksums: dict[str, str] = {}
        for schema, name, keys in EXPORT_TABLES:
            table = sort_table(warehouse.read_table(schema, name), keys)
            tables[name] = table
            checksums[name] = checksum_table(table, keys)
        input_checksums: dict[str, str] = {}
        for schema, name, keys in FILED_INPUT_TABLES:
            if name in tables:
                input_checksums[name] = checksums[name]
            else:
                input_checksums[name] = checksum_table(warehouse.read_table(schema, name), keys)

        detection = measure_detection(
            load_defects_manifest(manifest_path),
            tables["mart_reconciliation_breaks"],
        )
        health = build_health_row(
            tables=tables,
            detection=detection,
            exported_at=stamp,
            run_id=resolved_run_id,
        )
        health_table = pa.Table.from_pylist([health])
        detection_table = pa.Table.from_pylist(
            detection["rows"]
            or [
                {
                    "defect_id": None,
                    "record_key": None,
                    "file_version": None,
                    "defect_type": None,
                    "detected": None,
                }
            ]
        )
        if not detection["rows"]:
            detection_table = detection_table.slice(0, 0)

        latest_dir = root / "latest"
        staging_dir = root / f".latest-staging-{resolved_run_id}-{os.getpid()}-{uuid.uuid4().hex}"
        written = {
            **tables,
            "app_health": health_table,
            "defect_detection": detection_table,
        }
        staged_payloads: dict[str, bytes] = {}
        with _exclusive_file_lock(root / ".export.lock"):
            recover_latest_export(root)
            _cleanup_staging_dirs(root)
            staging_dir.mkdir(parents=True, exist_ok=True)
            try:
                for name, table in written.items():
                    payload = table_to_parquet_bytes(table)
                    checksums[name] = sha256_bytes(payload)
                    staged_payloads[name] = payload
                    _write_local(staging_dir / f"{name}.parquet", payload)

                manifest = {
                    "run_id": resolved_run_id,
                    "exported_at": stamp.isoformat(),
                    "tables": {
                        name: {"rows": table.num_rows, "sha256": checksums[name]}
                        for name, table in written.items()
                    },
                    "health": health,
                    "detection": {
                        "planted": detection["planted"],
                        "detected": detection["detected"],
                        "detection_rate": detection["detection_rate"],
                        "missed": detection["missed"],
                    },
                    "input_checksums": input_checksums,
                }
                manifest_bytes = (
                    json.dumps(manifest, indent=2, sort_keys=True, default=str).encode("utf-8")
                    + b"\n"
                )
                _write_local(staging_dir / "export_manifest.json", manifest_bytes)
                latest_dir = publish_staged_export(root, staging_dir)
            except Exception:
                if staging_dir.exists():
                    shutil.rmtree(staging_dir)
                raise
        if remote is not None:
            for name, payload in staged_payloads.items():
                remote.write_bytes(f"exports/latest/{name}.parquet", payload)
            remote.write_bytes("exports/latest/export_manifest.json", manifest_bytes)

        filed_path: Path | None = None
        if file_report:
            filed_path = file_maryland_report(
                run_id=resolved_run_id,
                config=resolved,
                exports_root=root,
                storage=remote,
                filed_at=stamp,
                publish_remote=publish_remote,
            )

        return ExportResult(
            run_id=resolved_run_id,
            exports_root=root,
            latest_dir=latest_dir,
            filed_report=filed_path,
            health=health,
            detection=detection,
            checksums=checksums,
        )
    finally:
        if owns_reader:
            warehouse.close()


def main(argv: list[str] | None = None) -> ExportResult:
    import argparse

    parser = argparse.ArgumentParser(description="Export Shiftwise marts and reports to Parquet.")
    parser.add_argument("--run-id", default=os.environ.get("SHIFTWISE_EXPORT_RUN_ID") or None)
    parser.add_argument("--exports-root", type=Path, default=None)
    parser.add_argument("--defects-manifest", type=Path, default=None)
    args = parser.parse_args(argv)
    result = export_marts(
        run_id=args.run_id,
        exports_root=args.exports_root,
        defects_manifest=args.defects_manifest,
        file_report=False,
    )
    print(
        json.dumps(
            {
                "run_id": result.run_id,
                "latest_dir": str(result.latest_dir),
                "filed_report": str(result.filed_report) if result.filed_report else None,
                "health": result.health,
                "detection": {
                    "planted": result.detection["planted"],
                    "detected": result.detection["detected"],
                    "detection_rate": result.detection["detection_rate"],
                    "missed": result.detection["missed"],
                },
            },
            indent=2,
            default=str,
        )
    )
    return result
