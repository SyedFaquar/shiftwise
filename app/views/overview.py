"""Overview page: health strip, detection rate, and Maryland tie-out."""

from __future__ import annotations

import streamlit as st

from app.lib.data import detection_summary, tieout_summary
from app.lib.ui import page_setup, render_health_strip


def render() -> None:
    tables = page_setup("Overview")
    if tables is None:
        st.stop()

    health = render_health_strip(tables["app_health"])
    detection = detection_summary(tables["defect_detection"], health)
    tieout = tieout_summary(tables["rpt_md_tieout"])

    st.subheader("Phase 4 checks")
    left, right = st.columns(2)
    with left:
        st.markdown("**Settlement defect detection**")
        if detection["planted"] == 0:
            st.info("No settlement defects were listed in the exported answer key.")
        else:
            st.metric(
                "Detected / planted",
                f"{detection['detected']} / {detection['planted']}",
            )
            if detection["detection_rate"] == 1:
                st.success("Every settlement defect in the defects manifest shows up as a break.")
            else:
                st.error("Some settlement defects were not detected.")
                if detection["missed"]:
                    st.write("Missed defect IDs:")
                    st.write(detection["missed"])
    with right:
        st.markdown("**Maryland report tie-out**")
        st.metric("Checks passed", f"{tieout['passed']} / {tieout['checks']}")
        if tieout["all_passed"]:
            st.success("The Maryland report ties out to the ledger and settlements.")
        elif tieout["checks"] == 0:
            st.warning("Tie-out export is empty.")
        else:
            st.error("One or more Maryland tie-out checks failed.")

    st.subheader("Reconciliation snapshot")
    reconciliation = tables["mart_reconciliation"]
    breaks = tables["mart_reconciliation_breaks"]
    metrics = st.columns(3)
    metrics[0].metric("Reconciliation rows", int(len(reconciliation)))
    metrics[1].metric("Break rows", int(len(breaks)))
    latest_breaks = 0
    if not reconciliation.empty and "is_latest_file_version" in reconciliation.columns:
        latest = reconciliation[reconciliation["is_latest_file_version"].astype(bool)]
        if "reconciliation_status" in latest.columns:
            latest_breaks = int(
                latest["reconciliation_status"]
                .isin(["break", "missing_settlement_file", "outside_pay_period"])
                .sum()
            )
    metrics[2].metric("Latest-version break periods", latest_breaks)
    st.caption(
        "Break rows include earlier settlement file versions. A later clean file can "
        "leave latest-version break periods at zero while the earlier defects remain visible."
    )

    st.markdown(
        "Open **Reconciliation** to drill from a pay period into the underlying break rows, "
        "or **State report** for the Maryland annual filing and its tie-out."
    )
