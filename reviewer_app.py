"""Standalone Streamlit entry point for the reviewer dashboard."""

import streamlit as st

from ui.reviewer_dashboard import render_reviewer_dashboard


st.set_page_config(
    page_title="Impact Application Reviewer",
    page_icon="🧭",
    layout="wide",
)

render_reviewer_dashboard()
