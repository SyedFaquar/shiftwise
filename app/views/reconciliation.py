"""Reconciliation breaks by pay period, with drill-down to break rows."""

from __future__ import annotations

import streamlit as st

from app.lib.data import breaks_by_pay_period, drilldown_breaks
from app.lib.ui import page_setup, render_health_strip, show_table


def render() -> None:
    tables = page_setup("Reconciliation")
    if tables is None:
        st.stop()

    render_health_strip(tables["app_health"])

    reconciliation = tables["mart_reconciliation"]
    breaks = tables["mart_reconciliation_breaks"]
    employers = tables["dim_employer"]

    st.subheader("Breaks by pay period")
    st.caption(
        "Counts include every settlement file version, so a corrected v2 file can "
        "still show the v1 defects that reconciliation caught."
    )
    if breaks.empty:
        st.info("No reconciliation break rows are present in the current export.")
    else:
        summary = breaks_by_pay_period(breaks, employers)
        show_table(summary)

        period_options = summary["pay_period_id"].astype(str).unique().tolist()
        selected_period = st.selectbox("Pay period", period_options)
        employer_options = (
            summary.loc[summary["pay_period_id"].astype(str) == selected_period, "employer_id"]
            .astype(str)
            .tolist()
        )
        selected_employer = st.selectbox("Employer", employer_options) if employer_options else None
        st.subheader("Break rows")
        detail = drilldown_breaks(breaks, selected_period, selected_employer)
        if detail.empty:
            st.info("No break rows for the selected pay period.")
        else:
            show_table(detail)

    st.subheader("Period reconciliation")
    if reconciliation.empty:
        st.info("The reconciliation mart export is empty.")
    else:
        show_latest = st.checkbox("Latest file version only", value=True)
        view = reconciliation
        if show_latest and "is_latest_file_version" in reconciliation.columns:
            view = reconciliation[reconciliation["is_latest_file_version"].astype(bool)]
        show_table(view)
