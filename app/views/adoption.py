"""Adoption cohorts by employer, product, and first-use month."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app.lib.paths import export_cache_token
from app.lib.ui import (
    cached_load_status,
    current_exports_dir,
    page_setup,
    render_health_strip,
    show_table,
)


def mature_average(frame: pd.DataFrame, column: str) -> float | None:
    if frame.empty or column not in frame.columns or "is_mature" not in frame.columns:
        return None
    mature = frame[frame["is_mature"].astype(bool)]
    if mature.empty or mature[column].dropna().empty:
        return None
    return float(mature[column].mean())


def render() -> None:
    tables = page_setup("Adoption")
    if tables is None:
        st.stop()

    render_health_strip(tables["app_health"])
    root = current_exports_dir()
    adoption_status = cached_load_status(str(root), export_cache_token(root)).get(
        "mart_adoption_cohorts", {}
    )
    if adoption_status.get("missing"):
        st.info(
            "Adoption cohorts are not in this export yet; run a full export and "
            "make publish-app-data."
        )
        return
    if adoption_status.get("invalid"):
        st.error("The adoption cohort export is invalid or unreadable.")
        return
    cohorts = tables["mart_adoption_cohorts"]
    employers = tables["dim_employer"]

    st.subheader("Adoption cohorts")
    st.caption(
        "Each row is one employer, product, first-use month, and months since first use. "
        "Immature cohorts are greyed out and excluded from averages."
    )
    if cohorts.empty:
        st.info("No adoption cohort rows are present in the current export.")
        return

    view = cohorts.copy()
    if not employers.empty and "employer_id" in employers.columns:
        names = employers[["employer_id", "employer_name"]].drop_duplicates()
        view = view.merge(names, on="employer_id", how="left")

    mature_repeat = mature_average(view, "repeat_use_rate")
    mature_adoption = mature_average(view, "adoption_rate")
    has_mature = (
        bool(view["is_mature"].astype(bool).any()) if "is_mature" in view.columns else False
    )
    metrics = st.columns(3)
    metrics[0].metric("Cohort rows", int(len(view)))
    metrics[1].metric(
        "Mature repeat-use average",
        f"{mature_repeat:.0%}" if mature_repeat is not None else "No mature cohorts yet",
    )
    metrics[2].metric(
        "Mature adoption average",
        f"{mature_adoption:.0%}" if mature_adoption is not None else "No mature cohorts yet",
    )
    if not has_mature:
        st.info(
            "No mature cohorts yet. Immature rows stay greyed out and are left out of averages."
        )

    display = view.copy()
    if "is_mature" in display.columns:
        display["maturity"] = display["is_mature"].map(
            lambda value: "mature" if bool(value) else "immature"
        )

    def _grey_immature(row: pd.Series) -> list[str]:
        if "is_mature" in row and not bool(row["is_mature"]):
            return ["color: #8a8a8a"] * len(row)
        return [""] * len(row)

    styled = display.style.apply(_grey_immature, axis=1)
    st.dataframe(styled, width="stretch", hide_index=True)
    immature = int((~view["is_mature"].astype(bool)).sum()) if "is_mature" in view.columns else 0
    st.caption(
        f"{immature} immature cohort rows are shown greyed out and left out of the averages."
    )
    show_table(view[view["is_mature"].astype(bool)] if "is_mature" in view.columns else view)
