"""Extract the hosted dashboard's source data from PostgreSQL into data_lake/.

The refresher runs this as its extract step (REFRESH_EXTRACT_CMD), then runs dbt on the files it
writes. They have the same names and columns as the mock lake, so dbt and the dashboard don't change:
    data_lake/raw_sales_2026.parquet   one row per order line
    data_lake/sales_targets.csv        annual target per rep and fiscal year

    python scripts/extract_postgres.py --inspect   # read-only: schemas, tables, columns, row estimates
    python scripts/extract_postgres.py             # run the mapping, check it, write data_lake/

Connection: libpq's own variables PGHOST, PGPORT, PGDATABASE, PGUSER and PGPASSWORD (hosted: from
deploy/source.env, mode 600, never in git), so no password is ever put in a connection string.
The source is attached READ_ONLY. Use a read-only database user as well.

The mapping (EXTRACT_MAPPING, default scripts/postgres_mapping.sql) is SQL run in DuckDB with the
source attached as `src`. It must create the views `sales` and `targets` with the columns below.
"""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import closing
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from publish_marts_to_postgres import _redact as _redact_dsn, _sql_str  # noqa: E402

PROJECT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MAPPING = Path(__file__).resolve().parent / "postgres_mapping.sql"
# The empty connection string makes libpq read the PG* variables.
DEFAULT_ATTACH = "ATTACH '' AS src (TYPE postgres, READ_ONLY)"

SALES_COLUMNS = [
    "Order ID", "sale_date", "rep_id", "rep_name", "region",
    "course_name", "channel_type", "quantity", "unit_price", "amount", "order_number",
]
TARGET_COLUMNS = ["rep_id", "rep_name", "fiscal_year", "annual_target"]


class ExtractError(RuntimeError):
    pass


def redact(text: str) -> str:
    text = _redact_dsn(text)
    password = os.environ.get("PGPASSWORD")
    return text.replace(password, "***") if password else text


def connect() -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB with the source attached as `src`."""
    ext_dir = os.environ.get("DUCKDB_EXTENSION_DIRECTORY")
    con = duckdb.connect(":memory:", config={"extension_directory": ext_dir} if ext_dir else {})
    attach = os.environ.get("EXTRACT_SOURCE_ATTACH", DEFAULT_ATTACH)
    try:
        if "TYPE postgres" in attach:
            try:
                con.execute("LOAD postgres")
            except duckdb.Error:
                con.execute("INSTALL postgres")  # local runs; the image has it built in
                con.execute("LOAD postgres")
        con.execute(attach)
    except duckdb.Error as exc:
        con.close()
        # `from None`: a chained traceback could print connection details
        raise ExtractError(f"could not attach the source: {redact(str(exc))}") from None
    return con


def inspect(con: duckdb.DuckDBPyConnection) -> str:
    """Schema metadata only (no row values): every table and view with its columns."""
    rows = con.execute(
        """
        SELECT schema_name, table_name, list(column_name || ' ' || data_type ORDER BY column_index)
        FROM duckdb_columns()
        WHERE database_name = 'src' AND schema_name NOT IN ('pg_catalog', 'information_schema')
        GROUP BY ALL ORDER BY ALL
        """
    ).fetchall()
    estimates = {}
    try:  # Postgres planner estimates, so huge tables are not scanned
        estimates = {
            (s, t): n for s, t, n in con.execute(
                """SELECT * FROM postgres_query('src', 'SELECT n.nspname::text, c.relname::text, c.reltuples::bigint
                   FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN (''r'', ''p'')')"""
            ).fetchall()
        }
    except duckdb.Error:
        pass
    if not rows:
        return "No tables visible to this user."
    out = []
    for schema, table, columns in rows:
        n = estimates.get((schema, table))
        size = f"~{n:,} rows" if n is not None and n >= 0 else "view or not analysed"
        out.append(f"{schema}.{table}  ({size})\n    " + ", ".join(columns))
    return "\n".join(out)


def _check(con: duckdb.DuckDBPyConnection, view: str, expected: list[str]) -> int:
    try:
        columns = [r[0] for r in con.execute(f"DESCRIBE {view}").fetchall()]
    except duckdb.CatalogException:
        raise ExtractError(f"the mapping did not create the view `{view}`") from None
    missing = [c for c in expected if c not in columns]
    if missing:
        raise ExtractError(f"view `{view}` is missing columns: {', '.join(missing)}")
    count = con.execute(f"SELECT count(*) FROM {view}").fetchone()[0]
    if count == 0:
        raise ExtractError(f"view `{view}` returned no rows")
    return count


def extract(con: duckdb.DuckDBPyConnection, mapping: Path, lake_dir: Path) -> dict[str, int]:
    if not mapping.exists():
        raise ExtractError(f"{mapping.name} not found: write the mapping first (see --inspect)")
    try:
        con.execute(mapping.read_text())
        counts = {"sales": _check(con, "sales", SALES_COLUMNS), "targets": _check(con, "targets", TARGET_COLUMNS)}
        lake_dir.mkdir(parents=True, exist_ok=True)
        sales_cols = ", ".join(f'"{c}"' for c in SALES_COLUMNS)
        con.execute(
            f"COPY (SELECT {sales_cols} FROM sales) TO {_sql_str(str(lake_dir / 'raw_sales_2026.parquet'))} (FORMAT PARQUET)"
        )
        con.execute(
            f"COPY (SELECT {', '.join(TARGET_COLUMNS)} FROM targets) TO {_sql_str(str(lake_dir / 'sales_targets.csv'))} (HEADER)"
        )
    except duckdb.Error as exc:
        raise ExtractError(f"mapping failed: {redact(str(exc))}") from None
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--inspect", action="store_true", help="list the source's tables and columns, read-only")
    args = parser.parse_args(argv)
    try:
        with closing(connect()) as con:
            if args.inspect:
                print(inspect(con))
                return 0
            mapping = Path(os.environ.get("EXTRACT_MAPPING", DEFAULT_MAPPING))
            counts = extract(con, mapping, (PROJECT_DIR / "data_lake").resolve())
    except ExtractError as exc:
        print(f"extract_postgres: {exc}", file=sys.stderr)
        return 1
    print(f"extracted from Postgres: {counts['sales']} sales lines, {counts['targets']} targets")
    return 0


if __name__ == "__main__":
    sys.exit(main())
