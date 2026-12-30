# ruff: noqa: E402
"""Shiftwise Streamlit v1 entry point."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st

from app.views.adoption import render as render_adoption
from app.views.overview import render as render_overview
from app.views.reconciliation import render as render_reconciliation
from app.views.state_report import render as render_state_report

st.set_page_config(page_title="Shiftwise Analytics", layout="wide")
navigation = st.navigation(
    [
        st.Page(render_overview, title="Overview", url_path="overview", default=True),
        st.Page(render_reconciliation, title="Reconciliation", url_path="reconciliation"),
        st.Page(render_state_report, title="State report", url_path="state_report"),
        st.Page(render_adoption, title="Adoption", url_path="adoption"),
    ]
)
navigation.run()
