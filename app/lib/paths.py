"""Resolve export directories without touching the warehouse."""

from __future__ import annotations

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


def exports_dir() -> Path:
    override = os.environ.get("SHIFTWISE_EXPORTS_DIR", "").strip()
    if override:
        return Path(override)
    return repo_root() / "exports" / "latest"


def table_path(name: str, directory: Path | None = None) -> Path:
    return (directory or exports_dir()) / f"{name}.parquet"
