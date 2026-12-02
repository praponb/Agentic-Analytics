"""Read-only access to the source PostgreSQL, for the dashboard's "Source database" page.

Connection: libpq's PG* variables (hosted: deploy/source.env, the refresher's read-only login),
attached READ_ONLY through DuckDB's postgres extension. The hosted container also sets
PGOPTIONS to a 15 s statement timeout and read-only transactions. Every query sent to Postgres
is built here from catalog names (quoted) and escaped literals, never from raw user input.

Works with any Postgres source: tables, columns and foreign keys come from pg_catalog, limited
to what the login may SELECT (and to SOURCE_SCHEMAS, a comma list, if set).
"""

from __future__ import annotations

import os
from contextlib import closing

import duckdb
import pandas as pd

DEFAULT_ATTACH = "ATTACH '' AS src (TYPE postgres, READ_ONLY)"
EXACT_COUNT_LIMIT = 5_000_000  # above this planner estimate, show the estimate instead of count(*)
TIME_TYPES = ("timestamp with time zone", "timestamp without time zone", "date")


class SourceUnavailable(RuntimeError):
    """No source configured, or it could not be reached."""


def configured() -> bool:
    return bool(os.environ.get("PGHOST") or os.environ.get("SOURCE_ATTACH"))


def describe() -> str:
    """Where the source is, without the login: host/database or 'not configured'."""
    if not configured():
        return "not configured"
    return f"{os.environ.get('PGDATABASE', '?')} on {os.environ.get('PGHOST', '?')}"


def redact(text: str) -> str:
    password = os.environ.get("PGPASSWORD")
    return text.replace(password, "***") if password else text


def ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def literal(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _connect() -> duckdb.DuckDBPyConnection:
    if not configured():
        raise SourceUnavailable("No source database is configured (PGHOST is not set).")
    ext_dir = os.environ.get("DUCKDB_EXTENSION_DIRECTORY")
    con = duckdb.connect(":memory:", config={"extension_directory": ext_dir} if ext_dir else {})
    attach = os.environ.get("SOURCE_ATTACH", DEFAULT_ATTACH)
    try:
        try:
            con.execute("LOAD postgres")
        except duckdb.Error:
            con.execute("INSTALL postgres")  # local runs; the image has it built in
            con.execute("LOAD postgres")
        con.execute(attach)
    except duckdb.Error as exc:
        con.close()
        raise SourceUnavailable(f"Could not connect to the source: {redact(str(exc))}") from None
    return con


def query(sql: str) -> pd.DataFrame:
    """Run one Postgres query (passed through unchanged) and return the rows."""
    try:
        with closing(_connect()) as con:
            return con.execute(f"SELECT * FROM postgres_query('src', {literal(sql)})").df()
    except duckdb.Error as exc:
        raise SourceUnavailable(f"Source query failed: {redact(str(exc))}") from None


def _schema_filter(alias: str = "n") -> str:
    base = f"{alias}.nspname NOT IN ('pg_catalog', 'information_schema') AND {alias}.nspname NOT LIKE 'pg\\_%'"
    wanted = [s.strip() for s in os.environ.get("SOURCE_SCHEMAS", "").split(",") if s.strip()]
    if wanted:
        base += f" AND {alias}.nspname IN ({', '.join(literal(s) for s in wanted)})"
    return base


def tables_sql() -> str:
    return f"""
        SELECT n.nspname::text AS schema, c.relname::text AS "table",
               CASE c.relkind WHEN 'v' THEN 'view' WHEN 'm' THEN 'materialized view' ELSE 'table' END AS kind,
               greatest(c.reltuples, 0)::bigint AS est_rows,
               obj_description(c.oid, 'pg_class') AS comment
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p', 'v', 'm') AND {_schema_filter()} AND has_table_privilege(c.oid, 'SELECT')
        ORDER BY 1, 2"""


def columns_sql() -> str:
    return f"""
        SELECT n.nspname::text AS schema, c.relname::text AS "table", a.attnum::int AS position,
               a.attname::text AS "column", format_type(a.atttypid, a.atttypmod) AS type,
               a.attnotnull AS not_null, a.attgenerated::text <> '' AS generated,
               EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conrelid = c.oid AND k.contype = 'p'
                       AND a.attnum = ANY (k.conkey)) AS primary_key,
               col_description(c.oid, a.attnum) AS comment
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p', 'v', 'm')
          AND {_schema_filter()} AND has_table_privilege(c.oid, 'SELECT')
        ORDER BY 1, 2, 3"""


def foreign_keys_sql() -> str:
    def cols(rel: str, keys: str) -> str:
        return (f"(SELECT string_agg(a.attname::text, ', ' ORDER BY u.ord) FROM unnest(k.{keys}) WITH ORDINALITY u(attnum, ord) "
                f"JOIN pg_attribute a ON a.attrelid = k.{rel} AND a.attnum = u.attnum)")
    return f"""
        SELECT n.nspname::text AS schema, c.relname::text AS "table", {cols('conrelid', 'conkey')} AS columns,
               rn.nspname::text AS ref_schema, rc.relname::text AS ref_table, {cols('confrelid', 'confkey')} AS ref_columns
        FROM pg_constraint k
        JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_class rc ON rc.oid = k.confrelid JOIN pg_namespace rn ON rn.oid = rc.relnamespace
        WHERE k.contype = 'f' AND {_schema_filter()}
        ORDER BY 1, 2, 3"""


def counts_sql(tables: pd.DataFrame) -> str | None:
    """Exact row counts for the tables small enough to count; None if there are none."""
    parts = [
        f"SELECT {literal(r.schema)} AS schema, {literal(r.table)} AS \"table\", count(*)::bigint AS rows "
        f"FROM {ident(r.schema)}.{ident(r.table)}"
        for r in tables.itertuples()
        if r.kind != "view" and r.est_rows <= EXACT_COUNT_LIMIT
    ]
    return " UNION ALL ".join(parts) or None


def catalog() -> dict[str, pd.DataFrame]:
    """tables (with `rows`: exact count, or the planner estimate for very large tables),
    columns and foreign_keys."""
    tables = query(tables_sql())
    columns = query(columns_sql())
    fkeys = query(foreign_keys_sql())
    tables["rows"] = tables["est_rows"]
    tables["exact"] = False
    sql = counts_sql(tables)
    if sql:
        counts = query(sql).set_index(["schema", "table"])["rows"]
        for i, r in tables.iterrows():
            if (r["schema"], r["table"]) in counts.index:
                tables.at[i, "rows"] = int(counts[(r["schema"], r["table"])])
                tables.at[i, "exact"] = True
    return {"tables": tables, "columns": columns, "foreign_keys": fkeys}


def browse_sql(schema: str, table: str, *, search_column: str | None = None, search_text: str = "",
               order_column: str | None = None, descending: bool = True, limit: int = 200) -> str:
    sql = f"SELECT * FROM {ident(schema)}.{ident(table)}"
    if search_column and search_text:
        pattern = "%" + search_text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql += f" WHERE {ident(search_column)}::text ILIKE {literal(pattern)}"
    if order_column:
        sql += f" ORDER BY {ident(order_column)} {'DESC' if descending else 'ASC'} NULLS LAST"
    return sql + f" LIMIT {max(1, min(int(limit), 1000))}"


def time_columns(columns: pd.DataFrame, schema: str, table: str) -> list[str]:
    cols = columns[(columns["schema"] == schema) & (columns["table"] == table)]
    return cols[cols["type"].isin(TIME_TYPES)]["column"].tolist()


def _bangkok_day(column: str, type_name: str) -> str:
    if type_name == "timestamp with time zone":
        return f"({ident(column)} AT TIME ZONE 'Asia/Bangkok')::date"
    return f"{ident(column)}::date"


def daily_sql(schema: str, table: str, column: str, type_name: str, days: int = 30) -> str:
    day = _bangkok_day(column, type_name)
    return (f"SELECT {day} AS day, count(*)::bigint AS rows FROM {ident(schema)}.{ident(table)} "
            f"WHERE {day} > (now() AT TIME ZONE 'Asia/Bangkok')::date - {int(days)} GROUP BY 1 ORDER BY 1")


def newest_sql(candidates: list[tuple[str, str, str]]) -> str:
    """The newest value of each (schema, table, column), to pick the most active table."""
    return " UNION ALL ".join(
        f"SELECT {literal(s)} AS schema, {literal(t)} AS \"table\", {literal(c)} AS \"column\", "
        f"max({ident(c)})::timestamptz AS newest FROM {ident(s)}.{ident(t)}"
        for s, t, c in candidates
    )


def er_dot(tables: pd.DataFrame, columns: pd.DataFrame, fkeys: pd.DataFrame, max_columns: int = 12) -> str:
    """Graphviz DOT for the tables and their foreign keys. Light boxes with dark text read on both
    the light and the dark theme."""
    def esc(text: object) -> str:
        return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

    multi_schema = tables["schema"].nunique() > 1
    lines = [
        "digraph er {",
        '  graph [rankdir=LR, bgcolor="transparent", nodesep=0.35, ranksep=0.9];',
        '  node [shape=plain, fontname="Helvetica", fontsize=11, fontcolor="#1f2328"];',
        '  edge [color="#8c959f", arrowsize=0.7, fontname="Helvetica", fontsize=9, fontcolor="#8c959f"];',
    ]
    for r in tables.itertuples():
        node = f"{r.schema}.{r.table}"
        title = node if multi_schema else r.table
        rows = f"{int(r.rows):,} rows" if r.kind != "view" else "view"
        cols = columns[(columns["schema"] == r.schema) & (columns["table"] == r.table)]
        body = []
        for c in cols.head(max_columns).itertuples():
            key = "🔑 " if c.primary_key else ""
            body.append(f'<tr><td align="left" port="{esc(c.column)}">{key}{esc(c.column)}</td>'
                        f'<td align="left"><font color="#57606a">{esc(c.type)}</font></td></tr>')
        if len(cols) > max_columns:
            body.append(f'<tr><td colspan="2" align="left"><font color="#57606a">… {len(cols) - max_columns} more</font></td></tr>')
        label = (f'<<table border="1" cellborder="0" cellspacing="0" cellpadding="3" bgcolor="#f6f8fa" color="#8c959f">'
                 f'<tr><td colspan="2" bgcolor="#dbe9fb" align="left"><b>{esc(title)}</b>  '
                 f'<font color="#57606a">{esc(rows)}</font></td></tr>{"".join(body)}</table>>')
        lines.append(f'  "{esc(node)}" [label={label}];')
    known = {f"{r.schema}.{r.table}" for r in tables.itertuples()}
    for f in fkeys.itertuples():
        src, dst = f"{f.schema}.{f.table}", f"{f.ref_schema}.{f.ref_table}"
        if src in known and dst in known:
            lines.append(f'  "{esc(src)}" -> "{esc(dst)}" [label="{esc(f.columns)}"];')
    lines.append("}")
    return "\n".join(lines)
