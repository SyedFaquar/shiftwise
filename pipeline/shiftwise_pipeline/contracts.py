"""Landing-file data contracts for client HR, settlement, and payroll deductions."""

from __future__ import annotations

import csv
import io
import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

PII_TOKENS = {
    "ssn",
    "social_security",
    "social_security_number",
    "email",
    "email_address",
    "first_name",
    "last_name",
    "full_name",
    "employee_name",
    "worker_name",
    "phone",
    "mobile",
    "mobile_phone",
    "dob",
    "date_of_birth",
    "birth_date",
    "birthdate",
    "surname",
    "given_name",
    "family_name",
    "maiden_name",
    "middle_name",
    "legal_name",
    "address",
    "street",
    "street_address",
    "addr",
    "city",
    "zip",
    "zip_code",
    "postal",
    "postal_code",
    "postcode",
    "post_code",
    "apartment",
    "residence",
    "bank_account",
    "routing",
    "routing_number",
    "account_number",
    "iban",
    "tax_id",
    "ein",
    "tin",
    "passport",
    "drivers_license",
    "driver_license",
    "drivers_licence",
}
PII_EXACT = {"name"}
PII_ALLOWLIST = {"email_opt_in", "ip_address"}
PII_COMPACT_ALIASES = {
    "firstname",
    "lastname",
    "fullname",
    "middlename",
    "legalname",
    "phonenumber",
    "emailaddress",
    "socialsecuritynumber",
    "dateofbirth",
    "email",
    "ssn",
    "homeaddress",
    "homecity",
    "mailingaddress",
    "streetaddress",
    "residentialaddress",
    "physicaladdress",
    "fulladdress",
    "addressline1",
    "addressline2",
    "homeaddr",
    "mailingaddr",
    "streetname",
    "telephone",
    "cellphone",
    "ssnnumber",
    "passportnumber",
    "socialsecurityno",
}
# "name" is exact-only so columns such as file_name stay non-PII.
PII_EXACT_ONLY_COMPACT = {"name"}
# These short tokens are uncommon as English suffixes, so suffix matching is safe.
PII_SHORT_SUFFIX_TOKENS = {"ssn", "dob", "zip"}
PII_COMPACT_SUFFIXES = {
    "number",
    "no",
    "num",
    "code",
    "id",
    "nbr",
    "line",
    "line1",
    "line2",
}
_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_ACRONYM = re.compile(r"([A-Z]+)([A-Z][a-z])")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?$"
)
GRAIN_KEYS = {
    "client_hr_extract": ("worker_id",),
    "settlement": ("transfer_id",),
    "payroll_deductions": ("payroll_line_id",),
}
SNIFFABLE_SUFFIXES = {".csv", ".json", ".jsonl", ".ndjson", ".parquet", ".txt"}

WORKER_ID_RE = re.compile(r"^wrk_[0-9a-f]{24}$")
EMPLOYER_ID_RE = re.compile(r"^emp_[a-z0-9_]+$")
SHIFT_ID_RE = re.compile(r"^sft_[0-9a-f]{24}$")
TRANSFER_ID_RE = re.compile(r"^xfr_[0-9a-f]{24}$")
PAYROLL_RUN_ID_RE = re.compile(r"^pay_[0-9a-f]{24}$")
PAYROLL_LINE_ID_RE = re.compile(r"^pln_[0-9a-f]{24}$")
HASHED_ID_COLUMNS = {
    "worker_id": WORKER_ID_RE,
    "transfer_id": TRANSFER_ID_RE,
    "payroll_run_id": PAYROLL_RUN_ID_RE,
    "payroll_line_id": PAYROLL_LINE_ID_RE,
}


def normalize_column_name(name: str) -> str:
    split = _CAMEL_ACRONYM.sub(r"\1_\2", name.strip())
    split = _CAMEL_BOUNDARY.sub(r"\1_\2", split)
    collapsed = re.sub(r"[^a-z0-9]+", "_", split.lower())
    return collapsed.strip("_")


def _compact_name(name: str) -> str:
    return normalize_column_name(name).replace("_", "")


def _compact_pii_tokens() -> set[str]:
    tokens = {_compact_name(token) for token in PII_TOKENS}
    tokens.update(PII_EXACT)
    tokens.update(PII_COMPACT_ALIASES)
    return tokens


def _compact_remainder_is_pii_suffix(remainder: str) -> bool:
    if remainder == "" or remainder.isdigit():
        return True
    stripped = remainder.rstrip("0123456789")
    return remainder in PII_COMPACT_SUFFIXES or stripped in PII_COMPACT_SUFFIXES


def _compact_pii_match(compact: str, compact_tokens: set[str]) -> str | None:
    stem = compact.rstrip("0123456789") or compact
    if compact in compact_tokens:
        return compact
    if stem in compact_tokens:
        return stem
    for token in sorted(compact_tokens):
        if not token or token in PII_EXACT_ONLY_COMPACT:
            continue
        for candidate in (compact, stem):
            if candidate.startswith(token) and _compact_remainder_is_pii_suffix(
                candidate[len(token) :]
            ):
                return token
            if len(token) >= 7 and candidate.endswith(token):
                return token
            if token in PII_SHORT_SUFFIX_TOKENS and candidate.endswith(token):
                return token
    return None


def _matched_pii_rule(
    column: str,
    single_tokens: set[str],
    compact_tokens: set[str],
    compact_allowlist: set[str],
) -> str | None:
    normalized = normalize_column_name(column)
    compact = normalized.replace("_", "")
    if normalized in PII_ALLOWLIST or compact in compact_allowlist:
        return None
    if normalized in PII_EXACT or normalized in PII_TOKENS:
        return normalized
    parts = set(normalized.split("_"))
    hit = parts & single_tokens
    if hit:
        return sorted(hit)[0]
    underscore_hits = sorted(token for token in PII_TOKENS if "_" in token and token in normalized)
    if underscore_hits:
        return underscore_hits[0]
    return _compact_pii_match(compact, compact_tokens)


def pii_columns(columns: list[str]) -> list[str]:
    matched: list[str] = []
    seen: set[str] = set()
    single_tokens = {token for token in PII_TOKENS if "_" not in token}
    compact_tokens = _compact_pii_tokens()
    compact_allowlist = {_compact_name(token) for token in PII_ALLOWLIST}
    for column in columns:
        rule = _matched_pii_rule(column, single_tokens, compact_tokens, compact_allowlist)
        if rule and rule not in seen:
            seen.add(rule)
            matched.append(rule)
    return sorted(matched)


def collect_keys(columns: list[str], rows: list[dict[str, Any]]) -> list[str]:
    keys = list(columns)
    seen = set(columns)

    def walk(value: object) -> None:
        if isinstance(value, dict):
            for nested_key, nested_value in value.items():
                name = str(nested_key)
                if name not in seen:
                    seen.add(name)
                    keys.append(name)
                walk(nested_value)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    for row in rows:
        walk(row)
    return keys


def _parse_date(value: object) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str) and DATE_RE.fullmatch(value):
        return date.fromisoformat(value)
    raise ValueError("Expected ISO date")


def _parse_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and TIMESTAMP_RE.fullmatch(value):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    raise ValueError("Expected ISO timestamp")


def _finite_number(value: object) -> float:
    if isinstance(value, bool) or value in (None, ""):
        raise ValueError("Expected a finite number")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Expected a finite number")
        return float(value)
    if isinstance(value, (list, dict, tuple, set)):
        raise ValueError("Expected a finite number")
    try:
        number = float(value)
    except OverflowError:
        raise
    if not math.isfinite(number):
        raise ValueError("Expected a finite number")
    return number


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


HR_ROLES = {"associate", "lead", "supervisor"}
HR_STATUSES = {"active", "leave", "terminated"}
LOCATION_RE = re.compile(r"^site_[a-z0-9_]+$")


class ClientHrExtractRow(ContractModel):
    employer_id: str
    worker_id: str
    hired_date: date
    terminated_date: date | None = None
    hourly_wage_usd: float = Field(gt=0)

    @field_validator("hourly_wage_usd", mode="before")
    @classmethod
    def _wage(cls, value: object) -> float:
        return _finite_number(value)

    state: str = Field(min_length=2, max_length=2)
    role: str | None = None
    location: str | None = None
    employment_status: str | None = None
    extract_date: date | None = None
    enrolled_date: date | None = None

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

    @field_validator(
        "hired_date",
        "terminated_date",
        "extract_date",
        "enrolled_date",
        mode="before",
    )
    @classmethod
    def _dates(cls, value: object) -> object:
        if value in (None, ""):
            return None
        return _parse_date(value)

    @field_validator("role")
    @classmethod
    def _role(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        if value not in HR_ROLES:
            raise ValueError("role must be associate, lead, or supervisor")
        return value

    @field_validator("location")
    @classmethod
    def _location(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        if not LOCATION_RE.match(value):
            raise ValueError("location must be a site_ code")
        return value

    @field_validator("employment_status")
    @classmethod
    def _employment_status(cls, value: str | None) -> str | None:
        if value in (None, ""):
            return None
        if value not in HR_STATUSES:
            raise ValueError("employment_status must be active, leave, or terminated")
        return value


class SettlementRow(ContractModel):
    transfer_id: str
    worker_id: str
    employer_id: str
    transfer_ts: datetime
    amount_usd: float = Field(gt=0)
    fee_usd: float = Field(ge=0)

    @field_validator("amount_usd", "fee_usd", mode="before")
    @classmethod
    def _money(cls, value: object) -> float:
        return _finite_number(value)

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

    @field_validator("gross_pay_usd", "transfer_deduction_usd", "net_pay_usd", mode="before")
    @classmethod
    def _money(cls, value: object) -> float:
        return _finite_number(value)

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
            "role": "string",
            "location": "string",
            "employment_status": "string",
            "extract_date": "date",
            "enrolled_date": "date",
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
    pii_columns: list[str] = field(default_factory=list)
    extra_columns: list[str] = field(default_factory=list)
    parsed: bool = True
    invalid_hashed_ids: bool = False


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
    _ = file_type
    normalized = key.replace("\\", "/").lstrip("/")
    prefix = "landing/"
    if normalized.startswith(prefix):
        relative = normalized[len(prefix) :]
        return relative or Path(normalized).name
    return normalized


def _looks_numeric(value: object) -> bool:
    if isinstance(value, bool) or value in (None, ""):
        return False
    if isinstance(value, Decimal):
        return value.is_finite()
    if isinstance(value, int):
        try:
            return math.isfinite(float(value))
        except OverflowError:
            return False
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, str):
        try:
            number = Decimal(value)
        except (InvalidOperation, ValueError):
            return False
        return number.is_finite()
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
        try:
            reader = csv.DictReader(io.StringIO(text))
            columns = list(reader.fieldnames or [])
            rows = [
                {key: (value if value != "" else None) for key, value in row.items()}
                for row in reader
            ]
        except csv.Error as exc:
            raise ValueError(f"CSV parse failed: {exc}") from exc
        return columns, rows
    if suffix in {".jsonl", ".ndjson"}:
        rows = []
        columns: list[str] = []
        seen: set[str] = set()
        for line in data.decode("utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("JSONL landing files must contain objects")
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
            if not isinstance(row, dict):
                raise ValueError("JSON landing files must be a list of objects")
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


PARSE_ERRORS = (
    ValueError,
    TypeError,
    AttributeError,
    csv.Error,
    json.JSONDecodeError,
    UnicodeDecodeError,
    OSError,
    OverflowError,
)


def sniff_header_columns(file_name: str, data: bytes) -> list[str]:
    suffix = Path(file_name).suffix.lower()
    if suffix not in SNIFFABLE_SUFFIXES:
        return []
    if suffix == ".parquet":
        try:
            import pyarrow.parquet as pq

            return list(pq.read_schema(io.BytesIO(data)).names)
        except Exception:
            return []
    text = None
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        return []
    first = next((line for line in text.splitlines() if line.strip()), "")
    if not first:
        return []
    if suffix in {".csv", ".txt"}:
        try:
            return [column for column in next(csv.reader([first])) if column]
        except csv.Error:
            return [part.strip() for part in first.split(",") if part.strip()]
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, OverflowError, ValueError):
        return re.findall(r'"([^"]+)"\s*:', text[:4000])
    if isinstance(payload, dict) and "rows" in payload:
        payload = payload["rows"]
    if isinstance(payload, dict):
        return collect_keys(list(payload), [payload])
    if isinstance(payload, list):
        columns: list[str] = []
        rows = [row for row in payload if isinstance(row, dict)]
        return collect_keys(columns, rows)
    return []


def validate_rows(file_type: str, columns: list[str], rows: list[dict[str, Any]]) -> ContractResult:
    contract = CONTRACTS[file_type]
    result = ContractResult(ok=True, file_type=file_type, row_count=len(rows), parsed=True)
    all_keys = collect_keys(columns, rows)
    forbidden = pii_columns(all_keys)
    result.pii_columns = forbidden
    if forbidden:
        result.failures.append(f"Forbidden PII columns present: {', '.join(forbidden)}")

    missing = [column for column in contract.required_columns if column not in columns]
    if missing:
        result.failures.append(f"Missing required columns: {', '.join(missing)}")

    extra = [column for column in all_keys if column not in contract.column_types]
    result.extra_columns = extra
    if extra:
        result.failures.append(
            f"Unexpected columns rejected by strict allowlist (count={len(extra)})"
        )

    if not rows:
        result.failures.append("File contains no data rows")

    grain = GRAIN_KEYS[file_type]
    seen_keys: set[tuple[object, ...]] = set()
    for row in rows:
        raw_key = tuple(row.get(column) for column in grain)
        try:
            hash(raw_key)
            key = raw_key
        except TypeError:
            result.failures.append(f"Grain key {grain} is not a scalar value")
            continue
        if key in seen_keys:
            result.failures.append(f"Row {len(seen_keys) + 1}: duplicate grain key on {grain}")
            break
        seen_keys.add(key)

    if not missing:
        for column, expected in contract.column_types.items():
            values = [row.get(column) for row in rows]
            if not _column_matches_type(expected, values):
                result.failures.append(f"Column {column} was retyped; expected {expected}")

    for index, row in enumerate(rows, start=1):
        for column, pattern in HASHED_ID_COLUMNS.items():
            if column not in row or row.get(column) in (None, ""):
                continue
            value = row.get(column)
            if not isinstance(value, str) or not pattern.match(value):
                result.invalid_hashed_ids = True
                result.failures.append(
                    f"Row {index}: column '{column}' is not a valid hashed identifier"
                )
        try:
            contract.model.model_validate(row)
        except OverflowError:
            result.parsed = False
            result.failures.append(f"Row {index}: column value is not a finite number")
        except (ValidationError, TypeError, ValueError) as exc:
            message = _row_failure_message(index, exc, contract.required_columns)
            if message:
                result.failures.append(message)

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

    result.ok = not result.failures
    return result


def validate_file(file_name: str, data: bytes, file_type: str | None = None) -> ContractResult:
    resolved_type = file_type or detect_file_type(file_name)
    if resolved_type is None or resolved_type not in CONTRACTS:
        pii: list[str] = []
        parsed = True
        extra: list[str] = []
        try:
            columns, rows = read_tabular_bytes(file_name, data)
            keys = collect_keys(columns, rows)
            pii = pii_columns(keys)
            extra = keys
        except PARSE_ERRORS:
            parsed = False
            pii = pii_columns(sniff_header_columns(file_name, data))
        failures = [f"Unknown landing file type for {file_name}"]
        if pii:
            failures.append(f"Forbidden PII columns present: {', '.join(pii)}")
        return ContractResult(
            ok=False,
            file_type=resolved_type or "unknown",
            row_count=0,
            failures=failures,
            pii_columns=pii,
            extra_columns=extra,
            parsed=parsed,
        )
    try:
        columns, rows = read_tabular_bytes(file_name, data)
    except PARSE_ERRORS:
        pii = pii_columns(sniff_header_columns(file_name, data))
        failures = [f"Unable to parse {file_name}"]
        if pii:
            failures.append(f"Forbidden PII columns present: {', '.join(pii)}")
        return ContractResult(
            ok=False,
            file_type=resolved_type,
            row_count=0,
            failures=failures,
            pii_columns=pii,
            parsed=False,
        )
    return validate_rows(resolved_type, columns, rows)


def _row_failure_message(
    index: int,
    exc: Exception,
    allowed_columns: tuple[str, ...],
) -> str:
    column = "unknown"
    detail = "is malformed"
    if isinstance(exc, ValidationError) and exc.errors():
        error = exc.errors()[0]
        loc = error.get("loc") or ()
        if loc:
            column = str(loc[-1])
        if column not in allowed_columns:
            return ""
        message = str(error.get("msg", "")).lower()
        if "date" in message or column.endswith("_date"):
            detail = "is not a valid ISO date"
        elif "timestamp" in message or column.endswith("_ts"):
            detail = "is not a valid ISO timestamp"
        elif "hashed" in message:
            detail = "is not a valid hashed identifier"
        elif "finite" in message or "number" in message:
            detail = "is not a valid number"
    elif isinstance(exc, ValueError):
        text = str(exc).lower()
        if "iso date" in text:
            detail = "is not a valid ISO date"
        elif "iso timestamp" in text:
            detail = "is not a valid ISO timestamp"
        elif "finite" in text:
            detail = "is not a valid number"
    if column == "unknown":
        return f"Row {index}: {detail}"
    return f"Row {index}: column '{column}' {detail}"
