"""Environment-backed pipeline settings. Secrets stay out of git."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

R2_ENV_NAMES = (
    "R2_ACCOUNT_ID",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_BUCKET",
    "R2_BUCKET_NAME",
    "R2_ENDPOINT_URL",
)

SNOWFLAKE_ENV_NAMES = (
    "SNOWFLAKE_ACCOUNT",
    "SNOWFLAKE_ORGANIZATION_NAME",
    "SNOWFLAKE_ACCOUNT_NAME",
    "SNOWFLAKE_USER",
    "SNOWFLAKE_PRIVATE_KEY",
    "SNOWFLAKE_PRIVATE_KEY_PATH",
    "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE",
    "SNOWFLAKE_WAREHOUSE",
    "SNOWFLAKE_DATABASE",
    "SNOWFLAKE_SCHEMA",
    "SNOWFLAKE_ROLE",
    "SNOWFLAKE_STAGE",
)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


@dataclass(frozen=True)
class PipelineConfig:
    storage_root: Path
    db_url: str
    r2_account_id: str
    r2_access_key_id: str
    r2_secret_access_key: str
    r2_bucket: str
    r2_endpoint_url: str
    local_operational_dir: Path
    bls_api_key: str
    bls_start_year: int
    bls_end_year: int | None
    warehouse_target: str
    duckdb_path: Path
    snowflake_account: str
    snowflake_user: str
    snowflake_private_key: str
    snowflake_private_key_path: str
    snowflake_private_key_passphrase: str
    snowflake_warehouse: str
    snowflake_database: str
    snowflake_schema: str
    snowflake_role: str
    snowflake_stage: str

    @property
    def use_r2(self) -> bool:
        return bool(
            self.r2_bucket
            and self.r2_access_key_id
            and self.r2_secret_access_key
            and (self.r2_account_id or self.r2_endpoint_url)
        )

    @property
    def use_snowflake(self) -> bool:
        return self.warehouse_target == "snowflake"

    def __repr__(self) -> str:
        return (
            "PipelineConfig("
            f"storage_root={self.storage_root!r}, "
            f"db_url={'[SET]' if self.db_url else '[UNSET]'}, "
            f"r2_bucket={self.r2_bucket!r}, "
            f"r2_access_key_id={'[SET]' if self.r2_access_key_id else '[UNSET]'}, "
            f"r2_secret_access_key={'[SET]' if self.r2_secret_access_key else '[UNSET]'}, "
            f"bls_api_key={'[SET]' if self.bls_api_key else '[UNSET]'}, "
            f"warehouse_target={self.warehouse_target!r}, "
            f"duckdb_path={self.duckdb_path!r}, "
            f"snowflake_account={self.snowflake_account!r}, "
            f"snowflake_user={self.snowflake_user!r}, "
            f"snowflake_private_key={'[SET]' if self.snowflake_private_key else '[UNSET]'}, "
            "snowflake_private_key_path="
            f"{'[SET]' if self.snowflake_private_key_path else '[UNSET]'})"
        )


def _validate_r2_env() -> None:
    present = {name: _env(name) for name in R2_ENV_NAMES if _env(name)}
    if not present:
        return
    missing: list[str] = []
    if not (_env("R2_BUCKET") or _env("R2_BUCKET_NAME")):
        missing.append("R2_BUCKET")
    if not _env("R2_ACCESS_KEY_ID"):
        missing.append("R2_ACCESS_KEY_ID")
    if not _env("R2_SECRET_ACCESS_KEY"):
        missing.append("R2_SECRET_ACCESS_KEY")
    if not (_env("R2_ACCOUNT_ID") or _env("R2_ENDPOINT_URL")):
        missing.append("R2_ACCOUNT_ID or R2_ENDPOINT_URL")
    if missing:
        raise RuntimeError(
            "Partial R2 configuration is not allowed. Missing: " + ", ".join(missing)
        )


def snowflake_account_identifier() -> str:
    account = _env("SNOWFLAKE_ACCOUNT")
    if account:
        return account
    organization = _env("SNOWFLAKE_ORGANIZATION_NAME")
    account_name = _env("SNOWFLAKE_ACCOUNT_NAME")
    if organization and account_name:
        return f"{organization}-{account_name}"
    return ""


def snowflake_configured() -> bool:
    return bool(
        snowflake_account_identifier()
        and _env("SNOWFLAKE_USER")
        and (_env("SNOWFLAKE_PRIVATE_KEY") or _env("SNOWFLAKE_PRIVATE_KEY_PATH"))
    )


def _validate_snowflake_env() -> None:
    present = {name: _env(name) for name in SNOWFLAKE_ENV_NAMES if _env(name)}
    target = _env("SHIFTWISE_WAREHOUSE_TARGET").lower()
    if not present and target not in {"prod", "snowflake"}:
        return
    missing: list[str] = []
    if not snowflake_account_identifier():
        missing.append("SNOWFLAKE_ACCOUNT or SNOWFLAKE_ORGANIZATION_NAME+SNOWFLAKE_ACCOUNT_NAME")
    if not _env("SNOWFLAKE_USER"):
        missing.append("SNOWFLAKE_USER")
    if not (_env("SNOWFLAKE_PRIVATE_KEY") or _env("SNOWFLAKE_PRIVATE_KEY_PATH")):
        missing.append("SNOWFLAKE_PRIVATE_KEY or SNOWFLAKE_PRIVATE_KEY_PATH")
    if missing and (present or target in {"prod", "snowflake"}):
        raise RuntimeError(
            "Partial Snowflake configuration is not allowed. Missing: " + ", ".join(missing)
        )


def resolve_warehouse_target() -> str:
    requested = _env("SHIFTWISE_WAREHOUSE_TARGET").lower()
    if requested in {"prod", "snowflake"}:
        return "snowflake"
    if requested in {"dev", "duckdb", "local"}:
        return "duckdb"
    if requested:
        raise RuntimeError(
            "SHIFTWISE_WAREHOUSE_TARGET must be one of: dev, duckdb, local, prod, snowflake"
        )
    if snowflake_configured():
        return "snowflake"
    return "duckdb"


def load_pipeline_config() -> PipelineConfig:
    _validate_r2_env()
    _validate_snowflake_env()
    root = repo_root()
    storage_root = Path(_env("SHIFTWISE_STORAGE_ROOT") or (root / "pipeline" / "output"))
    db_url = _env("SUPABASE_RO_DB_URL") or _env("SUPABASE_DB_URL")
    if "your-project" in db_url:
        db_url = ""
    start_year = int(_env("BLS_START_YEAR") or "2024")
    end_year_raw = _env("BLS_END_YEAR")
    duckdb_path = Path(_env("SHIFTWISE_DUCKDB_PATH") or (root / "transform" / "dev.duckdb"))
    return PipelineConfig(
        storage_root=storage_root,
        db_url=db_url,
        r2_account_id=_env("R2_ACCOUNT_ID"),
        r2_access_key_id=_env("R2_ACCESS_KEY_ID"),
        r2_secret_access_key=_env("R2_SECRET_ACCESS_KEY"),
        r2_bucket=_env("R2_BUCKET") or _env("R2_BUCKET_NAME"),
        r2_endpoint_url=_env("R2_ENDPOINT_URL"),
        local_operational_dir=Path(
            _env("SHIFTWISE_OPERATIONAL_DIR") or (root / "simulator" / "output" / "operational")
        ),
        bls_api_key=_env("BLS_API_KEY"),
        bls_start_year=start_year,
        bls_end_year=int(end_year_raw) if end_year_raw else None,
        warehouse_target=resolve_warehouse_target(),
        duckdb_path=duckdb_path,
        snowflake_account=snowflake_account_identifier(),
        snowflake_user=_env("SNOWFLAKE_USER"),
        snowflake_private_key=_env("SNOWFLAKE_PRIVATE_KEY"),
        snowflake_private_key_path=_env("SNOWFLAKE_PRIVATE_KEY_PATH"),
        snowflake_private_key_passphrase=_env("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"),
        snowflake_warehouse=_env("SNOWFLAKE_WAREHOUSE") or "SHIFTWISE_WH",
        snowflake_database=_env("SNOWFLAKE_DATABASE") or "SHIFTWISE",
        snowflake_schema=_env("SNOWFLAKE_SCHEMA") or "RAW",
        snowflake_role=_env("SNOWFLAKE_ROLE") or "LOADER",
        snowflake_stage=_env("SNOWFLAKE_STAGE") or "SHIFTWISE_LOAD_STAGE",
    )
