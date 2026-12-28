"""Load exported Parquet tables. The app never queries the warehouse."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from app.lib.paths import REQUIRED_TABLES, exports_dir, table_path

STALE_AFTER_DAYS = 7


class MissingExportError(FileNotFoundError):
    """Raised when a required Parquet export is missing."""


class InvalidExportError(ValueError):
    """Raised when a Parquet export cannot be read."""


@dataclass(frozen=True)
class LoadResult:
    name: str
    frame: pd.DataFrame
    path: Path
    missing: bool
    empty: bool
    invalid: bool = False


def _empty_frame() -> pd.DataFrame:
    return pd.DataFrame()


def load_parquet(name: str, directory: Path | None = None) -> LoadResult:
    path = table_path(name, directory)
    if not path.is_file():
        return LoadResult(
            name=name,
            frame=_empty_frame(),
            path=path,
            missing=True,
            empty=True,
        )
    try:
        table = pq.read_table(path)
        frame = table.to_pandas()
    except (OSError, pa.ArrowInvalid, pa.ArrowException):
        return LoadResult(
            name=name,
            frame=_empty_frame(),
            path=path,
            missing=False,
            empty=True,
            invalid=True,
        )
    frame.columns = [str(column).lower() for column in frame.columns]
    return LoadResult(
        name=name,
        frame=frame,
        path=path,
        missing=False,
        empty=frame.empty,
    )


def require_parquet(name: str, directory: Path | None = None) -> pd.DataFrame:
    result = load_parquet(name, directory)
    if result.missing:
        raise MissingExportError(f"Missing export: {result.path}")
    if result.invalid:
        raise InvalidExportError(f"Invalid export: {result.path}")
    return result.frame


def load_app_tables(directory: Path | None = None) -> dict[str, LoadResult]:
    root = directory or exports_dir()
    return {name: load_parquet(name, root) for name in REQUIRED_TABLES}


def missing_tables(loaded: dict[str, LoadResult]) -> list[str]:
    return [name for name, result in loaded.items() if result.missing]


def _as_date(value: object) -> date | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if pd.isna(value):
        return None
    text = str(value)[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def format_last_run(value: object) -> str:
    if value is None:
        return "unknown"
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    return parsed.strftime("%Y-%m-%d")


def health_snapshot(
    health: pd.DataFrame,
    *,
    today: date | None = None,
    stale_after_days: int = STALE_AFTER_DAYS,
) -> dict[str, Any]:
    if health.empty:
        return {
            "data_through_date": None,
            "last_run": None,
            "status": "missing",
            "stale": True,
            "tieout_passed": None,
            "detection_rate": None,
            "defects_planted": 0,
            "defects_detected": 0,
            "run_id": None,
        }
    row = health.iloc[0].to_dict()
    data_through = _as_date(row.get("data_through_date"))
    last_run = row.get("exported_at")
    stale = bool(row.get("stale"))
    if data_through is None:
        stale = True
    elif today is not None:
        stale = data_through < date.fromordinal(today.toordinal() - stale_after_days)
    status = str(row.get("status") or "unknown")
    if stale and status in {"healthy", "unknown"}:
        status = "stale"
    detection_rate = row.get("detection_rate")
    if detection_rate is not None and pd.isna(detection_rate):
        detection_rate = None
    return {
        "data_through_date": data_through.isoformat() if data_through else None,
        "last_run": None if last_run is None or pd.isna(last_run) else str(last_run),
        "status": status,
        "stale": stale,
        "tieout_passed": None
        if row.get("tieout_passed") is None or pd.isna(row.get("tieout_passed"))
        else bool(row.get("tieout_passed")),
        "detection_rate": None if detection_rate is None else float(detection_rate),
        "defects_planted": int(row.get("defects_planted") or 0),
        "defects_detected": int(row.get("defects_detected") or 0),
        "run_id": None if row.get("run_id") is None else str(row.get("run_id")),
        "latest_break_periods": int(row.get("latest_break_periods") or 0),
    }


def breaks_by_pay_period(breaks: pd.DataFrame, employers: pd.DataFrame) -> pd.DataFrame:
    if breaks.empty:
        return pd.DataFrame(
            columns=[
                "pay_period_id",
                "employer_id",
                "employer_name",
                "break_rows",
                "difference_usd",
            ]
        )
    latest = breaks.copy()
    if "file_version_num" in latest.columns:
        latest["_version_num"] = pd.to_numeric(latest["file_version_num"], errors="coerce").fillna(
            0
        )
    elif "file_version" in latest.columns:
        latest["_version_num"] = (
            latest["file_version"].astype(str).str.extract(r"(\d+)", expand=False).fillna(0)
        )
        latest["_version_num"] = pd.to_numeric(latest["_version_num"], errors="coerce").fillna(0)
    else:
        latest["_version_num"] = 0
    latest = latest.sort_values("_version_num").drop_duplicates(
        ["pay_period_id", "employer_id", "transfer_id"],
        keep="last",
    )
    grouped = (
        latest.groupby(["pay_period_id", "employer_id"], dropna=False)
        .agg(
            break_rows=("transfer_id", "nunique"),
            difference_usd=("difference_usd", "sum"),
        )
        .reset_index()
    )
    if not employers.empty and "employer_id" in employers.columns:
        names = employers[["employer_id", "employer_name"]].drop_duplicates()
        grouped = grouped.merge(names, on="employer_id", how="left")
    else:
        grouped["employer_name"] = grouped["employer_id"]
    return grouped.sort_values(["pay_period_id", "employer_id"]).reset_index(drop=True)


def drilldown_breaks(
    breaks: pd.DataFrame,
    pay_period_id: str,
    employer_id: str | None = None,
) -> pd.DataFrame:
    if breaks.empty:
        return breaks
    filtered = breaks[breaks["pay_period_id"].astype(str) == str(pay_period_id)]
    if employer_id:
        filtered = filtered[filtered["employer_id"].astype(str) == str(employer_id)]
    return filtered.reset_index(drop=True)


def tieout_summary(tieout: pd.DataFrame) -> dict[str, Any]:
    if tieout.empty:
        return {"checks": 0, "passed": 0, "failed": 0, "all_passed": False}
    passed_flags = (
        tieout["passed"].astype(bool) if "passed" in tieout.columns else pd.Series(dtype=bool)
    )
    passed = int(passed_flags.sum()) if not passed_flags.empty else 0
    checks = int(len(tieout))
    failed = checks - passed
    return {
        "checks": checks,
        "passed": passed,
        "failed": failed,
        "all_passed": checks > 0 and failed == 0,
    }


def detection_summary(detection: pd.DataFrame, health: dict[str, Any]) -> dict[str, Any]:
    planted = int(health.get("defects_planted") or 0)
    detected = int(health.get("defects_detected") or 0)
    rate = health.get("detection_rate")
    if not detection.empty and "detected" in detection.columns:
        planted = int(len(detection))
        detected = int(detection["detected"].fillna(False).astype(bool).sum())
        rate = (detected / planted) if planted else None
    return {
        "planted": planted,
        "detected": detected,
        "detection_rate": rate,
        "missed": []
        if detection.empty or "detected" not in detection.columns
        else detection.loc[~detection["detected"].fillna(False).astype(bool), "defect_id"]
        .dropna()
        .astype(str)
        .tolist(),
    }
