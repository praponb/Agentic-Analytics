"""Agentic Analytics dashboard (hosted at https://agentic-dashboard.praponb.com behind Cloudflare Access).

Run locally from the project root:
    uv sync --group dashboard
    uv run --group dashboard streamlit run dashboard/app.py

Locally it listens on http://127.0.0.1:8501 only (see .streamlit/config.toml); the hosted copy
(Dockerfile.dashboard, deploy/) is reachable only through a Cloudflare Access login.

Pages:
    Sales                 sales_page.py   the dbt marts in warehouse.duckdb (default page)
    Source database       source_page.py  the source PostgreSQL, read-only: tables, diagram, rows, activity
    Data flow & BI tools  flow_page.py    pipeline status, Cube row-level security, links to Metabase and Cube
"""

import streamlit as st

st.set_page_config(page_title="Agentic Analytics Dashboard", page_icon="📊", layout="wide")

st.navigation([
    st.Page("sales_page.py", title="Sales", icon=":material/bar_chart:", default=True),
    st.Page("source_page.py", title="Source database", icon=":material/database:", url_path="source"),
    st.Page("flow_page.py", title="Data flow & BI tools", icon=":material/account_tree:", url_path="flow"),
]).run()
