"""Source database page: the PostgreSQL the warehouse is refreshed from, read-only.

Tables, row counts and foreign keys come from pg_catalog, so this works for the demo ERP and for a
real source alike (see dashboard/source.py). Nothing here writes: the login is read-only, the
attach is READ_ONLY, and the hosted container forces read-only transactions with a 15 s timeout.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data  # noqa: E402
import source  # noqa: E402

BLUE = "#3987e5"

st.title("Source database")
st.caption(
    f"PostgreSQL **{source.describe()}**, read-only. The refresh reads it every 15 minutes "
    "(scripts/postgres_mapping.sql), so new orders reach the Sales page within 15 minutes."
)

if not source.configured():
    st.info("No source database is configured here. On the hosted copy it is set by deploy/source.env.")
    st.stop()


@st.cache_data(ttl=60, show_spinner="Reading the catalog…")
def load_catalog() -> dict[str, pd.DataFrame]:
    return source.catalog()


@st.cache_data(ttl=30, show_spinner=False)
def run(sql: str) -> pd.DataFrame:
    return source.query(sql)


def to_bangkok(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in out.columns:
        if isinstance(out[col].dtype, pd.DatetimeTZDtype):
            out[col] = out[col].dt.tz_convert(data.BANGKOK).dt.tz_localize(None)
    return out


try:
    cat = load_catalog()
except source.SourceUnavailable as exc:
    st.error(str(exc))
    st.stop()

tables, columns, fkeys = cat["tables"], cat["columns"], cat["foreign_keys"]
if tables.empty:
    st.warning("This login cannot see any tables.")
    st.stop()

names = [f"{r.schema}.{r.table}" for r in tables.itertuples()]
split = {f"{r.schema}.{r.table}": (r.schema, r.table) for r in tables.itertuples()}
real = tables[tables["kind"] != "view"]

# Most recent activity: the newest timestamp in any time column of a not-too-large table.
candidates = [
    (r.schema, r.table, c)
    for r in real.itertuples() if r.rows <= source.EXACT_COUNT_LIMIT
    for c in source.time_columns(columns, r.schema, r.table)
]
newest = pd.DataFrame(columns=["schema", "table", "column", "newest"])
if candidates:
    try:
        newest = run(source.newest_sql(candidates)).dropna(subset=["newest"]).sort_values("newest", ascending=False)
    except source.SourceUnavailable as exc:
        st.warning(str(exc))

m1, m2, m3, m4 = st.columns(4)
m1.metric("Tables", f"{len(real):,}", help=f"plus {len(tables) - len(real)} views" if len(tables) > len(real) else None)
m2.metric("Rows", f"{int(real['rows'].sum()):,}", help="Exact counts (estimates for tables over 5 million rows)")
m3.metric("Foreign keys", f"{len(fkeys):,}")
if not newest.empty:
    last = pd.Timestamp(newest.iloc[0]["newest"])
    last = last.tz_convert(data.BANGKOK) if last.tzinfo else last
    m4.metric("Latest activity", last.strftime("%d %b %H:%M"),
              help=f"Newest {newest.iloc[0]['column']} in {newest.iloc[0]['table']}, Bangkok time")

diagram_tab, tables_tab, browse_tab, activity_tab = st.tabs(["Diagram", "Tables", "Browse rows", "Activity"])

with diagram_tab:
    st.caption("Tables with their columns (🔑 primary key) and foreign keys: an arrow points to the table it references.")
    st.graphviz_chart(source.er_dot(tables, columns, fkeys), width="stretch")

with tables_tab:
    left, right = st.columns([1, 1.3])
    with left:
        st.subheader("Rows per table")
        counts = real.assign(name=[f"{r.table}" if real["schema"].nunique() == 1 else f"{r.schema}.{r.table}" for r in real.itertuples()])
        st.altair_chart(
            alt.Chart(counts)
            .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4, color=BLUE)
            .encode(
                y=alt.Y("name:N", sort="-x", title=None),
                x=alt.X("rows:Q", title="Rows", axis=alt.Axis(format="~s")),
                tooltip=[alt.Tooltip("rows:Q", title="Rows", format=","), alt.Tooltip("name:N", title="Table")],
            )
            .properties(height=alt.Step(26)),
            width="stretch",
        )
    with right:
        st.subheader("Tables")
        st.dataframe(
            tables[["schema", "table", "kind", "rows", "comment"]],
            hide_index=True, width="stretch",
            column_config={"rows": st.column_config.NumberColumn("Rows", format="localized")},
        )
    picked = st.selectbox("Columns of", names, key="cols_of")
    s, t = split[picked]
    st.dataframe(
        columns[(columns["schema"] == s) & (columns["table"] == t)][["column", "type", "primary_key", "not_null", "generated", "comment"]],
        hide_index=True, width="stretch",
        column_config={"primary_key": "Primary key", "not_null": "Required", "generated": "Generated"},
    )

with browse_tab:
    b1, b2, b3, b4, b5 = st.columns([1.4, 1.2, 1.4, 1.2, 0.8])
    busiest = f"{newest.iloc[0]['schema']}.{newest.iloc[0]['table']}" if not newest.empty else names[0]
    picked = b1.selectbox("Table", names, index=names.index(busiest) if busiest in names else 0, key="browse_table")
    s, t = split[picked]
    cols = columns[(columns["schema"] == s) & (columns["table"] == t)]["column"].tolist()
    times = source.time_columns(columns, s, t)
    search_col = b2.selectbox("Search in", cols, key="browse_search_col")
    search_text = b3.text_input("contains", key="browse_search", placeholder="text to find (case-insensitive)")
    default_order = times[0] if times else cols[0]
    order_col = b4.selectbox("Sort by", cols, index=cols.index(default_order), key="browse_order")
    limit = b5.selectbox("Rows", [50, 200, 1000], index=1, key="browse_limit")
    descending = st.toggle("Newest / largest first", value=True, key="browse_desc")
    sql = source.browse_sql(s, t, search_column=search_col, search_text=search_text,
                            order_column=order_col, descending=descending, limit=limit)
    try:
        rows = to_bangkok(run(sql))
        st.caption(f"{len(rows):,} rows shown (times in Bangkok time)")
        st.dataframe(rows, hide_index=True, width="stretch")
        st.download_button("Download CSV", rows.to_csv(index=False).encode("utf-8"), file_name=f"{t}.csv", mime="text/csv")
    except source.SourceUnavailable as exc:
        st.error(str(exc))
    with st.expander("SQL sent to Postgres"):
        st.code(sql, language="sql")

with activity_tab:
    if newest.empty:
        st.info("No table with a timestamp or date column to follow.")
    else:
        options = [f"{r.schema}.{r.table} · {r.column}" for r in newest.itertuples()]
        chosen = st.selectbox("Follow", options, key="activity_on", help="Tables with a time column, most recently active first")
        row = newest.iloc[options.index(chosen)]
        s, t, c = row["schema"], row["table"], row["column"]
        type_name = columns[(columns["schema"] == s) & (columns["table"] == t) & (columns["column"] == c)]["type"].iloc[0]
        try:
            daily = run(source.daily_sql(s, t, c, type_name, days=30))
            latest = to_bangkok(run(source.browse_sql(s, t, order_column=c, descending=True, limit=25)))
        except source.SourceUnavailable as exc:
            st.error(str(exc))
            st.stop()
        today = datetime.now(data.BANGKOK).date()
        days = pd.DataFrame({"day": pd.date_range(today - timedelta(days=29), today, freq="D")})
        daily["day"] = pd.to_datetime(daily["day"])
        days = days.merge(daily, on="day", how="left").fillna({"rows": 0})
        a1, a2, a3 = st.columns(3)
        a1.metric("Today", f"{int(days.iloc[-1]['rows']):,}", help=f"Rows in {t} with {c} today (Bangkok time)")
        a2.metric("Last 7 days", f"{int(days.tail(7)['rows'].sum()):,}")
        a3.metric("Last 30 days", f"{int(days['rows'].sum()):,}")
        st.subheader(f"New rows per day: {t}")
        st.altair_chart(
            alt.Chart(days)
            .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, color=BLUE, width=alt.RelativeBandSize(0.8))
            .encode(
                x=alt.X("yearmonthdate(day):T", title=None, axis=alt.Axis(format="%d %b", labelAngle=0)),
                y=alt.Y("rows:Q", title="Rows"),
                tooltip=[alt.Tooltip("rows:Q", title="Rows", format=","), alt.Tooltip("day:T", title="Day", format="%a %d %b %Y")],
            )
            .properties(height=260),
            width="stretch",
        )
        st.subheader(f"Newest 25 rows: {t}")
        st.dataframe(latest, hide_index=True, width="stretch")
