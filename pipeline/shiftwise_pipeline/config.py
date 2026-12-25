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

    @property
    def use_r2(self) -> bool:
        return bool(
            self.r2_bucket
            and self.r2_access_key_id
            and self.r2_secret_access_key
            and (self.r2_account_id or self.r2_endpoint_url)
        )

    def __repr__(self) -> str:
        return (
            "PipelineConfig("
            f"storage_root={self.storage_root!r}, "
            f"db_url={'[SET]' if self.db_url else '[UNSET]'}, "
            f"r2_bucket={self.r2_bucket!r}, "
            f"r2_access_key_id={'[SET]' if self.r2_access_key_id else '[UNSET]'}, "
            f"r2_secret_access_key={'[SET]' if self.r2_secret_access_key else '[UNSET]'}, "
            f"bls_api_key={'[SET]' if self.bls_api_key else '[UNSET]'})"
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


def load_pipeline_config() -> PipelineConfig:
    _validate_r2_env()
    root = repo_root()
    storage_root = Path(_env("SHIFTWISE_STORAGE_ROOT") or (root / "pipeline" / "output"))
    db_url = _env("SUPABASE_RO_DB_URL") or _env("SUPABASE_DB_URL")
    if "your-project" in db_url:
        db_url = ""
    start_year = int(_env("BLS_START_YEAR") or "2024")
    end_year_raw = _env("BLS_END_YEAR")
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
    )
