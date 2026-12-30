"""Shared Streamlit widgets. Pages load Parquet through cached helpers."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from app.lib.data import STALE_AFTER_DAYS, format_last_run, health_snapshot, load_app_tables
from app.lib.paths import (
    export_cache_token,
    exports_dir,
    is_published_exports,
    is_sample_exports,
)


@st.cache_data(show_spinner=False)
def cached_tables(directory: str, cache_token: str) -> dict[str, pd.DataFrame]:
    _ = cache_token
    loaded = load_app_tables(Path(directory))
    return {name: result.frame for name, result in loaded.items()}


@st.cache_data(show_spinner=False)
def cached_load_status(directory: str, cache_token: str) -> dict[str, dict[str, object]]:
    _ = cache_token
    loaded = load_app_tables(Path(directory))
    return {
        name: {
            "missing": result.missing,
            "empty": result.empty,
            "invalid": result.invalid,
            "path": str(result.path),
        }
        for name, result in loaded.items()
    }


def current_exports_dir() -> Path:
    return exports_dir()


def render_missing_exports(directory: Path | None = None) -> bool:
    root = directory or current_exports_dir()
    status = cached_load_status(str(root), export_cache_token(root))
    invalid = [name for name, item in status.items() if item.get("invalid")]
    if invalid:
        st.error(
            "The current export is invalid or unreadable. Run `make export` again, "
            "or use the committed sample files in `exports/sample/`."
        )
        st.write("Invalid tables:")
        for name in invalid:
            st.write(f"- `{name}.parquet`")
        return True
    missing = [name for name, item in status.items() if item["missing"]]
    if not missing:
        return False
    st.error(
        "Required Parquet exports are missing. Run `make export` after `make build`, "
        "or use the committed sample files in `exports/sample/`."
    )
    st.write("Missing tables:")
    for name in missing:
        st.write(f"- `{name}.parquet`")
    return True


def published_snapshot_status(snapshot: dict[str, object]) -> str:
    if snapshot.get("tieout_passed") is False:
        return "error"
    planted = int(snapshot.get("defects_planted") or 0)
    detected = int(snapshot.get("defects_detected") or 0)
    rate = snapshot.get("detection_rate")
    missed = planted > 0 and (detected < planted or (rate is not None and float(rate) < 1.0))
    if missed:
        return "attention"
    return "published"


def published_snapshot_caption(snapshot: dict[str, object]) -> str:
    data_through = snapshot.get("data_through_date") or "unknown"
    exported = format_last_run(snapshot.get("last_run"))
    return (
        "Published snapshot of a full simulated run; "
        f"data through {data_through}, exported {exported}"
    )


def render_health_strip(health_frame: pd.DataFrame) -> dict[str, object]:
    sample = is_sample_exports()
    published = is_published_exports()
    snapshot = health_snapshot(
        health_frame,
        today=None if sample or published else datetime.now(UTC).date(),
    )
    if sample:
        snapshot["status"] = "sample"
        snapshot["stale"] = False
        st.info("Sample data")
    elif published:
        snapshot["stale"] = False
        snapshot["status"] = published_snapshot_status(snapshot)
        st.info("Published data")
        st.caption(published_snapshot_caption(snapshot))
    columns = st.columns(4)
    columns[0].metric("Data through", snapshot["data_through_date"] or "unknown")
    columns[1].metric("Last run", format_last_run(snapshot["last_run"]))
    if snapshot["last_run"]:
        stamp = str(snapshot["last_run"]).replace("T", " ").replace("+00:00", " UTC")
        st.caption(f"Last export timestamp: {stamp}")
    columns[2].metric("Status", snapshot["status"])
    rate = snapshot["detection_rate"]
    columns[3].metric(
        "Defect detection",
        "n/a" if rate is None else f"{rate:.0%}",
    )
    if snapshot["stale"]:
        st.warning(f"Data-through date is more than {STALE_AFTER_DAYS} days before today.")
    if snapshot["tieout_passed"] is False:
        st.error("Maryland tie-out failed. Open the State report page for the checks.")
    elif snapshot["tieout_passed"] is True:
        st.success("Maryland report tie-out passed.")
    return snapshot


def page_setup(title: str) -> dict[str, pd.DataFrame] | None:
    st.title(title)
    st.caption(
        "Simulated product data. The app reads Parquet exports only "
        "and never queries the warehouse."
    )
    if render_missing_exports():
        return None
    root = current_exports_dir()
    return cached_tables(str(root), export_cache_token(root))


def show_table(frame: pd.DataFrame) -> None:
    row_count = max(len(frame), 1)
    st.dataframe(
        frame,
        width="stretch",
        hide_index=True,
        height=min(560, 42 + (row_count * 35)),
    )
