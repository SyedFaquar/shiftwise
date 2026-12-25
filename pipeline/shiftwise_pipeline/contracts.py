"""Landing-file data contracts for client HR, settlement, and payroll deductions."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

FORBIDDEN_PII_COLUMNS = {
    "name",
    "first_name",
    "last_name",
    "full_name",
    "employee_name",
    "worker_name",
    "ssn",
    "social_security_number",
    "email",
    "phone",
    "bank_account",
    "routing_number",
    "account_number",
    "iban",
}

WORKER_ID_RE = re.compile(r"^wrk_[0-9a-f]{24}$")
EMPLOYER_ID_RE = re.compile(r"^emp_[a-z0-9_]+$")
SHIFT_ID_RE = re.compile(r"^sft_[0-9a-f]{24}$")
TRANSFER_ID_RE = re.compile(r"^xfr_[0-9a-f]{24}$")
PAYROLL_RUN_ID_RE = re.compile(r"^pay_[0-9a-f]{24}$")
PAYROLL_LINE_ID_RE = re.compile(r"^pln_[0-9a-f]{24}$")


def _parse_date(value: object) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return date.fromisoformat(value[:10])
    raise ValueError(f"Expected ISO date, got {value!r}")


def _parse_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    raise ValueError(f"Expected ISO timestamp, got {value!r}")


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="allow", str_strip_whitespace=True)


class ClientHrExtractRow(ContractModel):
    employer_id: str
    worker_id: str
    hired_date: date
    terminated_date: date | None = None
    hourly_wage_usd: float = Field(gt=0)
    state: str = Field(min_length=2, max_length=2)

    @field_validator("employer_id")
    @classmethod
    def _employer_id(cls, value: str) -> str:
        if not EMPLOYER_ID_RE.match(value):
            raise ValueError("employer_id must match emp_<slug>")
        return value

    @field_validator("worker_id")
    @classmethod
    def _worker_id(cls, value: str) -> str:
        if not WORKER_ID_RE.match(value):
            raise ValueError("worker_id must be a hashed wrk_ identifier")
        return value

    @field_validator("hired_date", "terminated_date", mode="before")
    @classmethod
    def _dates(cls, value: object) -> object:
        if value in (None, ""):
            return None
        return _parse_date(value)


class SettlementRow(ContractModel):
    transfer_id: str
    worker_id: str
    employer_id: str
    transfer_ts: datetime
    amount_usd: float = Field(gt=0)
    fee_usd: float = Field(ge=0)
    status: str

    @field_validator("transfer_id")
    @classmethod
    def _transfer_id(cls, value: str) -> str:
        if not TRANSFER_ID_RE.match(value):
            raise ValueError("transfer_id must be a hashed xfr_ identifier")
        return value

    @field_validator("worker_id")
    @classmethod
    def _worker_id(cls, value: str) -> str:
        if not WORKER_ID_RE.match(value):
            raise ValueError("worker_id must be a hashed wrk_ identifier")
        return value

    @field_validator("employer_id")
    @classmethod
    def _employer_id(cls, value: str) -> str:
        if not EMPLOYER_ID_RE.match(value):
            raise ValueError("employer_id must match emp_<slug>")
        return value

    @field_validator("transfer_ts", mode="before")
    @classmethod
    def _transfer_ts(cls, value: object) -> datetime:
        return _parse_datetime(value)

    @field_validator("status")
    @classmethod
    def _status(cls, value: str) -> str:
        if value != "settled":
            raise ValueError("status must be settled")
        return value


class PayrollDeductionRow(ContractModel):
    payroll_line_id: str
    payroll_run_id: str
    worker_id: str
    employer_id: str
    gross_pay_usd: float = Field(ge=0)
    transfer_deduction_usd: float = Field(ge=0)
    net_pay_usd: float

    @field_validator("payroll_line_id")
    @classmethod
    def _payroll_line_id(cls, value: str) -> str:
        if not PAYROLL_LINE_ID_RE.match(value):
            raise ValueError("payroll_line_id must be a hashed pln_ identifier")
        return value

    @field_validator("payroll_run_id")
    @classmethod
    def _payroll_run_id(cls, value: str) -> str:
        if not PAYROLL_RUN_ID_RE.match(value):
            raise ValueError("payroll_run_id must be a hashed pay_ identifier")
        return value

    @field_validator("worker_id")
    @classmethod
    def _worker_id(cls, value: str) -> str:
        if not WORKER_ID_RE.match(value):
            raise ValueError("worker_id must be a hashed wrk_ identifier")
        return value

    @field_validator("employer_id")
    @classmethod
    def _employer_id(cls, value: str) -> str:
        if not EMPLOYER_ID_RE.match(value):
            raise ValueError("employer_id must match emp_<slug>")
        return value


@dataclass(frozen=True)
class FileContract:
    file_type: str
    required_columns: tuple[str, ...]
    column_types: dict[str, str]
    model: type[BaseModel]
    id_checks: dict[str, Callable[[str], bool]] = field(default_factory=dict)


CONTRACTS: dict[str, FileContract] = {
    "client_hr_extract": FileContract(
        file_type="client_hr_extract",
        required_columns=(
            "employer_id",
            "worker_id",
            "hired_date",
            "terminated_date",
            "hourly_wage_usd",
            "state",
        ),
        column_types={
            "employer_id": "string",
            "worker_id": "string",
            "hired_date": "date",
            "terminated_date": "date",
            "hourly_wage_usd": "number",
            "state": "string",
        },
        model=ClientHrExtractRow,
    ),
    "settlement": FileContract(
        file_type="settlement",
        required_columns=(
            "transfer_id",
            "worker_id",
            "employer_id",
            "transfer_ts",
            "amount_usd",
            "fee_usd",
            "status",
        ),
        column_types={
            "transfer_id": "string",
            "worker_id": "string",
            "employer_id": "string",
            "transfer_ts": "timestamp",
            "amount_usd": "number",
            "fee_usd": "number",
            "status": "string",
        },
        model=SettlementRow,
    ),
    "payroll_deductions": FileContract(
        file_type="payroll_deductions",
        required_columns=(
            "payroll_line_id",
            "payroll_run_id",
            "worker_id",
            "employer_id",
            "gross_pay_usd",
            "transfer_deduction_usd",
            "net_pay_usd",
        ),
        column_types={
            "payroll_line_id": "string",
            "payroll_run_id": "string",
            "worker_id": "string",
            "employer_id": "string",
            "gross_pay_usd": "number",
            "transfer_deduction_usd": "number",
            "net_pay_usd": "number",
        },
        model=PayrollDeductionRow,
    ),
}


@dataclass
class ContractResult:
    ok: bool
    file_type: str
    row_count: int
    warnings: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


def detect_file_type(key: str) -> str | None:
    parts = Path(key).parts
    for part in parts:
        if part in CONTRACTS:
            return part
    name = Path(key).name.lower()
    for file_type in CONTRACTS:
        if name.startswith(file_type):
            return file_type
    return None


def coverage_key(key: str, file_type: str) -> str:
    stem = Path(key).stem
    prefix = f"{file_type}_"
    if stem.startswith(prefix):
        return stem[len(prefix) :]
    return stem


def _looks_numeric(value: object) -> bool:
    if isinstance(value, bool) or value in (None, ""):
        return False
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        try:
            float(value)
        except ValueError:
            return False
        return True
    return False


def _looks_date(value: object) -> bool:
    if value in (None, ""):
        return True
    try:
        _parse_date(value)
    except (TypeError, ValueError):
        return False
    return True


def _looks_timestamp(value: object) -> bool:
    if value in (None, ""):
        return False
    try:
        _parse_datetime(value)
    except (TypeError, ValueError):
        return False
    return True


def _column_matches_type(expected: str, values: list[object]) -> bool:
    present = [value for value in values if value not in (None, "")]
    if not present:
        return True
    if expected == "number":
        return all(_looks_numeric(value) for value in present)
    if expected == "date":
        return all(_looks_date(value) for value in present)
    if expected == "timestamp":
        return all(_looks_timestamp(value) for value in present)
    return all(isinstance(value, str) or value is None for value in present) or all(
        not isinstance(value, (dict, list)) for value in present
    )


def read_tabular_bytes(file_name: str, data: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    suffix = Path(file_name).suffix.lower()
    if suffix == ".csv":
        text = data.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        columns = list(reader.fieldnames or [])
        rows = [
            {key: (value if value != "" else None) for key, value in row.items()} for row in reader
        ]
        return columns, rows
    if suffix in {".jsonl", ".ndjson"}:
        rows = []
        columns: list[str] = []
        seen: set[str] = set()
        for line in data.decode("utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            rows.append(row)
            for key in row:
                if key not in seen:
                    seen.add(key)
                    columns.append(key)
        return columns, rows
    if suffix == ".json":
        payload = json.loads(data.decode("utf-8"))
        if isinstance(payload, dict) and "rows" in payload:
            payload = payload["rows"]
        if not isinstance(payload, list):
            raise ValueError("JSON landing files must be a list of objects")
        columns = []
        seen = set()
        for row in payload:
            for key in row:
                if key not in seen:
                    seen.add(key)
                    columns.append(key)
        return columns, payload
    if suffix == ".parquet":
        import pyarrow.parquet as pq

        table = pq.read_table(io.BytesIO(data))
        rows = table.to_pylist()
        return list(table.column_names), rows
    raise ValueError(f"Unsupported landing file type: {file_name}")


def validate_rows(file_type: str, columns: list[str], rows: list[dict[str, Any]]) -> ContractResult:
    contract = CONTRACTS[file_type]
    result = ContractResult(ok=True, file_type=file_type, row_count=len(rows))
    lowered = {column.lower(): column for column in columns}

    forbidden = sorted(column for column in columns if column.lower() in FORBIDDEN_PII_COLUMNS)
    if forbidden:
        result.failures.append(f"Forbidden PII columns present: {', '.join(forbidden)}")

    missing = [column for column in contract.required_columns if column not in columns]
    if missing:
        result.failures.append(f"Missing required columns: {', '.join(missing)}")

    extra = [
        column
        for column in columns
        if column not in contract.required_columns and column.lower() not in FORBIDDEN_PII_COLUMNS
    ]
    if extra:
        result.warnings.append(f"Unexpected new columns accepted: {', '.join(extra)}")

    if not rows:
        result.failures.append("File contains no data rows")

    if not missing:
        for column, expected in contract.column_types.items():
            values = [row.get(column) for row in rows]
            if not _column_matches_type(expected, values):
                result.failures.append(f"Column {column} was retyped; expected {expected}")

    for index, row in enumerate(rows, start=1):
        try:
            contract.model.model_validate(row)
        except ValidationError as exc:
            result.failures.append(f"Row {index} is malformed: {exc.errors()[0]['msg']}")

        if file_type == "payroll_deductions":
            try:
                gross = float(row["gross_pay_usd"])
                deduction = float(row["transfer_deduction_usd"])
                net = float(row["net_pay_usd"])
            except (TypeError, ValueError, KeyError):
                continue
            if round(gross - deduction, 2) != round(net, 2):
                result.failures.append(
                    f"Row {index} net_pay_usd does not equal gross_pay_usd - transfer_deduction_usd"
                )

    _ = lowered
    result.ok = not result.failures
    return result


def validate_file(file_name: str, data: bytes, file_type: str | None = None) -> ContractResult:
    resolved_type = file_type or detect_file_type(file_name)
    if resolved_type is None or resolved_type not in CONTRACTS:
        return ContractResult(
            ok=False,
            file_type=resolved_type or "unknown",
            row_count=0,
            failures=[f"Unknown landing file type for {file_name}"],
        )
    try:
        columns, rows = read_tabular_bytes(file_name, data)
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return ContractResult(
            ok=False,
            file_type=resolved_type,
            row_count=0,
            failures=[f"Unable to parse {file_name}: {exc}"],
        )
    return validate_rows(resolved_type, columns, rows)
