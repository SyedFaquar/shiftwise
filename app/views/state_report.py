"""Maryland annual EWA report and tie-out checks."""

from __future__ import annotations

import streamlit as st

from app.lib.data import tieout_summary
from app.lib.ui import page_setup, render_health_strip, show_table


def render() -> None:
    tables = page_setup("State report")
    if tables is None:
        st.stop()

    render_health_strip(tables["app_health"])

    report = tables["rpt_md_ewa_annual"]
    tieout = tables["rpt_md_tieout"]
    summary = tieout_summary(tieout)

    st.subheader("Maryland earned-wage annual report")
    if report.empty:
        st.info("The Maryland report export is empty for the current window.")
    else:
        period_start = report.iloc[0].get("period_start")
        period_end = report.iloc[0].get("period_end")
        as_of = report.iloc[0].get("as_of_date")
        st.write(f"Period: `{period_start}` to `{period_end}` · as of `{as_of}`")
        display_columns = [
            column
            for column in (
                "report_field",
                "metric_value",
                "definition",
                "maryland_reference",
            )
            if column in report.columns
        ]
        show_table(report[display_columns])

    st.subheader("Tie-out")
    st.metric("Checks passed", f"{summary['passed']} / {summary['checks']}")
    if tieout.empty:
        st.warning("The tie-out export is empty.")
    else:
        show_table(tieout)
        if summary["all_passed"]:
            st.success("Every Maryland tie-out check passed.")
        else:
            st.error("One or more tie-out checks failed.")
            if "passed" in tieout.columns:
                failed = tieout[~tieout["passed"].astype(bool)]
                show_table(failed)
