"""Resolve export directories without touching the warehouse."""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

REQUIRED_TABLES = (
    "mart_reconciliation",
    "mart_reconciliation_breaks",
    "rpt_md_ewa_annual",
    "rpt_md_tieout",
    "dim_employer",
    "app_health",
    "defect_detection",
)


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def sample_exports_dir() -> Path:
    return repo_root() / "exports" / "sample"


def published_exports_dir() -> Path:
    return repo_root() / "exports" / "published"


def latest_exports_dir() -> Path:
    return repo_root() / "exports" / "latest"


def _dir_has_parquet(directory: Path) -> bool:
    return directory.is_dir() and any(directory.glob("*.parquet"))


def recover_latest_exports(exports_root: Path | None = None) -> Path:
    root = exports_root or (repo_root() / "exports")
    latest = root / "latest"
    previous = root / ".latest-previous"
    if not latest.exists() and previous.is_dir():
        with contextlib.suppress(OSError):
            previous.rename(latest)
    return latest


def exports_dir() -> Path:
    override = os.environ.get("SHIFTWISE_EXPORTS_DIR", "").strip()
    if override:
        return Path(override)
    latest = recover_latest_exports()
    if _dir_has_parquet(latest):
        return latest
    published = published_exports_dir()
    if _dir_has_parquet(published):
        return published
    return sample_exports_dir()


def is_sample_exports(directory: Path | None = None) -> bool:
    root = directory or exports_dir()
    try:
        return root.resolve() == sample_exports_dir().resolve()
    except OSError:
        return False


def is_published_exports(directory: Path | None = None) -> bool:
    root = directory or exports_dir()
    try:
        return root.resolve() == published_exports_dir().resolve()
    except OSError:
        return False


def export_cache_token(directory: Path | None = None) -> str:
    root = directory or exports_dir()
    parts = [str(root)]
    manifest = root / "export_manifest.json"
    parts.append(str(manifest.stat().st_mtime_ns if manifest.is_file() else 0))
    for name in REQUIRED_TABLES:
        path = root / f"{name}.parquet"
        mtime = path.stat().st_mtime_ns if path.is_file() else 0
        parts.append(f"{name}:{mtime}")
    return "|".join(parts)


def table_path(name: str, directory: Path | None = None) -> Path:
    return (directory or exports_dir()) / f"{name}.parquet"
