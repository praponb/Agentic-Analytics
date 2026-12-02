"""Data flow & BI tools page: how data moves from the source to the dashboard, Cube and Metabase,
with live status, a side-by-side demo of Cube's row-level security, and links to both tools."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bi  # noqa: E402
import data  # noqa: E402
import source  # noqa: E402

BLUE = "#3987e5"
METABASE_URL = os.environ.get("METABASE_URL")
CUBE_PLAYGROUND_URL = os.environ.get("CUBE_PLAYGROUND_URL")
METABASE_INTERNAL = os.environ.get("METABASE_INTERNAL_URL")

st.title("Data flow & BI tools")
st.caption("Where the numbers come from, whether each step is healthy, and the two BI tools that sit on top.")


def bkk(value: str | None) -> str:
    if not value:
        return "–"
    when = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(data.BANGKOK)
    today = datetime.now(data.BANGKOK).date()
    return when.strftime("%H:%M") if when.date() == today else when.strftime("%d %b %H:%M")


status = data.refresh_status() or {}
every = status.get("every_min") or 60
fact_rows = (status.get("rows") or {}).get("fact_sales")
publish = status.get("publish") or {}
demo_source = os.environ.get("PGHOST") == "demo-postgres"


@st.cache_data(ttl=30, show_spinner=False)
def health() -> dict[str, tuple[bool, str]]:
    out = {}
    if METABASE_INTERNAL:
        out["Metabase"] = bi.ping(METABASE_INTERNAL.rstrip("/") + "/api/health")
    if bi.cube_configured():
        base = os.environ["CUBE_API_URL"].split("/cubejs-api")[0]
        out["Cube"] = bi.ping(base + "/readyz")
    return out


checks = health()

# ---- Pipeline diagram --------------------------------------------------------------------
def node(name: str, title: str, *details: str) -> str:
    rows = "".join(f'<tr><td align="left"><font color="#57606a">{d}</font></td></tr>' for d in details if d)
    return (f'  {name} [label=<<table border="1" cellborder="0" cellpadding="4" bgcolor="#f6f8fa" color="#8c959f">'
            f'<tr><td align="left" bgcolor="#dbe9fb"><b>{title}</b></td></tr>{rows}</table>>];')


def mark(ok: bool | None) -> str:
    return "" if ok is None else ("✅ " if ok else "⚠️ ")


refresh_ok = status.get("ok") if status else None
cadence = "hourly" if every == 60 else f"every {every:g} min"
dot = "\n".join([
    "digraph flow {",
    '  graph [rankdir=LR, bgcolor="transparent", nodesep=0.3, ranksep=0.45];',
    '  node [shape=plain, fontname="Helvetica", fontsize=11, fontcolor="#1f2328"];',
    '  edge [color="#8c959f", fontname="Helvetica", fontsize=9, fontcolor="#8c959f", arrowsize=0.7];',
    node("feeder", "demo-feeder", "adds 1–2 orders", ":10 :25 :40 :55") if demo_source else "",
    node("src", "Source PostgreSQL", source.describe(), "read-only login"),
    node("refresh", "refresher", cadence, f"{mark(refresh_ok)}last run {bkk(status.get('last_attempt'))}"),
    node("wh", "warehouse.duckdb", "dbt marts (star schema)", f"{fact_rows:,} sales lines" if fact_rows else ""),
    node("dash", "This dashboard", "Sales page: every row", "Source page: read-only"),
    node("apg", "analytics-postgres", "marts schema", f"{mark(publish.get('ok') if publish else None)}published {bkk(publish.get('at'))}"),
    node("cube", "Cube", "semantic layer", "row-level security", f"{mark(checks['Cube'][0])}{checks['Cube'][1]}" if "Cube" in checks else ""),
    node("mb", "Metabase", "dashboards and questions", f"{mark(checks['Metabase'][0])}{checks['Metabase'][1]}" if "Metabase" in checks else ""),
    # the feeder sits above the source (same rank), so the main chain stays six boxes wide
    '  { rank=same; feeder; src; }  feeder -> src [label="insert"];' if demo_source else "",
    '  src -> refresh [label="extract"];',
    '  refresh -> wh [label="dbt build"];',
    '  wh -> dash;',
    '  src -> dash [style=dashed, label="browse"];',
    '  wh -> apg [label="publish"];',
    '  apg -> cube;',
    '  cube -> mb [label="SQL API"];',
    "}",
])
st.graphviz_chart(dot, width="stretch")

# ---- Status table ------------------------------------------------------------------------
rows = []
if status:
    rows.append(("Refresh", refresh_ok, f"last success {bkk(status.get('last_success'))}, {cadence}"
                 + (f"; last error: {status.get('error')[:160]}" if status.get("ok") is False and status.get("error") else "")))
if publish:
    rows.append(("Publish to analytics-postgres", publish.get("ok"), f"at {bkk(publish.get('at'))}"
                 + (f"; error: {publish.get('error')[:160]}" if publish.get("error") else "")))
for name, (ok, detail) in checks.items():
    rows.append((name, ok, detail))
if rows:
    table = pd.DataFrame(rows, columns=["Step", "ok", "Detail"])
    table.insert(1, "Status", table.pop("ok").map({True: "✅ OK", False: "⚠️ Problem", None: "–"}))
    st.dataframe(table, hide_index=True, width="stretch")
else:
    st.info("No refresh status here: this copy reads a warehouse built by hand (the hosted copy refreshes on a schedule).")

# ---- BI tools ------------------------------------------------------------------------------
st.header("BI tools")
t1, t2 = st.columns(2)
with t1:
    st.subheader("Metabase")
    st.markdown(
        "Dashboards and point-and-click questions, reading **through Cube**. Two logins show row-level security:\n"
        "- `admin@praponb.com`: every rep (collection *Sales: all reps*)\n"
        "- `boonsom@praponb.com`: Boonsom's rows only (collection *Boonsom (REP01)*), enforced by Cube\n\n"
        "The passwords are kept on the server in `deploy/analytics.env` (`MB_ADMIN_PASSWORD`, `MB_REP01_PASSWORD`)."
    )
    if METABASE_URL:
        st.link_button("Open Metabase", METABASE_URL, icon=":material/open_in_new:")
with t2:
    st.subheader("Cube")
    st.markdown(
        "The semantic layer: measures such as *total revenue* and *order count* are defined once "
        "(docker/cube_schema/model/sales.yml) and row-level security is applied to every query "
        "(cube.js). The **Playground** lets you build a query, see the SQL Cube generates, and try a "
        "security context such as `{\"rep_id\": \"REP01\"}`."
    )
    if CUBE_PLAYGROUND_URL:
        st.link_button("Open Cube Playground", CUBE_PLAYGROUND_URL, icon=":material/open_in_new:")

# ---- Row-level security, live ------------------------------------------------------------------
st.header("Row-level security, live")
if not bi.cube_configured():
    st.info("Cube is not configured here (hosted copy only).")
    st.stop()

current = bi.current_fiscal_year(date.today())
fy = st.selectbox("Fiscal year", list(range(current, 2021, -1)), format_func=lambda y: f"FY{y}" + (" (in progress)" if y == current else ""), key="rls_fy")
st.caption("The same Cube query, *revenue and orders by rep*, sent twice: once as the admin, once with Boonsom's security context. "
           "Cube adds the filter `rep_id = REP01` itself; the query doesn't ask for it.")
query = {
    "measures": ["Sales.total_revenue", "Sales.order_count"],
    "dimensions": ["SalesReps.rep_name"],
    "filters": [{"member": "Sales.fiscal_year", "operator": "equals", "values": [str(fy)]}],
    "order": {"Sales.total_revenue": "desc"},
}


@st.cache_data(ttl=60, show_spinner="Asking Cube…")
def as_context(context: tuple) -> pd.DataFrame:
    rows = bi.cube_load(query, dict(context))
    df = pd.DataFrame(rows, columns=["SalesReps.rep_name", "Sales.total_revenue", "Sales.order_count"])
    df.columns = ["Rep", "Revenue", "Orders"]
    return df.astype({"Revenue": float, "Orders": int}) if not df.empty else df


contexts = [("As admin: `{\"role\": \"admin\"}`", (("role", "admin"),)),
            ("As Boonsom: `{\"rep_id\": \"REP01\"}`", (("rep_id", "REP01"),))]
results = {}
for label, context in contexts:
    try:
        results[label] = as_context(context)
    except bi.BiUnavailable as exc:
        results[label] = exc
top = max((r["Revenue"].max() for r in results.values() if isinstance(r, pd.DataFrame) and not r.empty), default=1.0)

for panel, (label, _) in zip(st.columns(2), contexts):
    with panel:
        st.subheader(label)
        df = results[label]
        if isinstance(df, Exception):
            st.error(str(df))
            continue
        if df.empty:
            st.info("No sales in this fiscal year.")
            continue
        k1, k2 = st.columns(2)
        k1.metric("Revenue", f"฿{df['Revenue'].sum():,.0f}")
        k2.metric("Orders", f"{df['Orders'].sum():,}")
        st.altair_chart(
            alt.Chart(df)
            .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4, color=BLUE)
            .encode(
                y=alt.Y("Rep:N", sort="-x", title=None),
                # same scale on both sides, so Boonsom's bar is comparable with the admin view
                x=alt.X("Revenue:Q", title="THB", axis=alt.Axis(format="~s"), scale=alt.Scale(domain=[0, top])),
                tooltip=[alt.Tooltip("Revenue:Q", format=",.0f", title="Revenue (THB)"), alt.Tooltip("Rep:N"), alt.Tooltip("Orders:Q")],
            )
            .properties(height=alt.Step(28)),
            width="stretch",
        )
