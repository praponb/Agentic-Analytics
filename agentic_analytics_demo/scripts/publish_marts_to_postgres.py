"""Copy every table in the DuckDB `marts` schema into Postgres `warehouse.marts`.

This is the data path for Cube and Metabase: dbt builds the star schema in DuckDB, this script
publishes it to Postgres, and Cube / Metabase read it from there. Used by the local stack
(docker/) and, after every refresh, by the hosted copy (REFRESH_PUBLISH_CMD in deploy/).

The tables are built in the schema `marts_staging` and then swapped in with one transaction
(drop `marts`, rename `marts_staging` to `marts`), so readers never see a half-published schema.
PUBLISH_GRANT_TO (optional) names a role that gets read access to the new schema, e.g. Cube's.

Usage (after `dbt build` and `docker compose up -d`):
    uv run python scripts/publish_marts_to_postgres.py            # publish
    uv run python scripts/publish_marts_to_postgres.py --dry-run  # list tables only

Connection: PG_DSN, or POSTGRES_USER / POSTGRES_PASSWORD (+ optional PGHOST, PGPORT,
PGDATABASE). The values in docker/.env are read automatically if present.
Needs network access once to install DuckDB's postgres extension (unless it is already in
DUCKDB_EXTENSION_DIRECTORY, as in the hosted image).
Close other writers of warehouse.duckdb first (it is attached read-only).
"""

import argparse
import os
import re
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent


def _sql_str(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _ident(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _load_docker_env() -> None:
    env_file = ROOT / "docker" / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _pg_dsn() -> str:
    if os.environ.get("PG_DSN"):
        return os.environ["PG_DSN"]
    user = os.environ.get("POSTGRES_USER")
    password = os.environ.get("POSTGRES_PASSWORD")
    if not user or not password:
        raise SystemExit("Set PG_DSN or POSTGRES_USER/POSTGRES_PASSWORD (see docker/.env.example).")
    host = os.environ.get("PGHOST", "127.0.0.1")
    port = os.environ.get("PGPORT", "5432")
    dbname = os.environ.get("PGDATABASE", "warehouse")
    return f"host={host} port={port} dbname={dbname} user={user} password={password}"


def _redact(text: str) -> str:
    """Hide passwords in error text (DuckDB echoes the whole connection string on failure)."""
    text = re.sub(r"(password\s*=\s*)('[^']*'|[^\s'\"]+)", r"\1***", text, flags=re.IGNORECASE)
    text = re.sub(r"(postgres(?:ql)?://[^:/@\s]+:)[^@\s]+@", r"\1***@", text)
    password = os.environ.get("POSTGRES_PASSWORD")
    return text.replace(password, "***") if password else text


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="List marts tables without connecting to Postgres")
    args = parser.parse_args()

    duckdb_path = Path(os.environ.get("DUCKDB_PATH") or ROOT / "warehouse.duckdb").resolve()
    if not duckdb_path.exists():
        raise SystemExit(f"{duckdb_path} not found. Run dbt (or run_dbt_models) first.")

    ext_dir = os.environ.get("DUCKDB_EXTENSION_DIRECTORY")  # hosted image: preinstalled, read-only fs
    con = duckdb.connect(":memory:", config={"extension_directory": ext_dir} if ext_dir else {})
    try:
        con.execute(f"ATTACH {_sql_str(str(duckdb_path))} AS wh (READ_ONLY)")
        tables = [
            r[0]
            for r in con.execute(
                "SELECT table_name FROM duckdb_tables() "
                "WHERE database_name = 'wh' AND schema_name = 'marts' ORDER BY table_name"
            ).fetchall()
        ]
        if not tables:
            raise SystemExit("No tables found in schema 'marts'. Build the marts first.")
        print(f"marts tables in {duckdb_path.name}: {', '.join(tables)}")
        if args.dry_run:
            return

        _load_docker_env()
        try:
            con.execute("LOAD postgres")
        except duckdb.Error:
            con.execute("INSTALL postgres")
            con.execute("LOAD postgres")
        try:
            con.execute(f"ATTACH {_sql_str(_pg_dsn())} AS pg (TYPE postgres)")
        except duckdb.Error as exc:
            # `from None`: the chained traceback would print the DSN, password included
            raise SystemExit(
                f"Could not connect to Postgres: {_redact(str(exc))}\n"
                "Is the stack running? docker compose -f docker/docker-compose.yml up -d"
            ) from None
        try:
            counts = {}
            con.execute("CALL postgres_execute('pg', 'DROP SCHEMA IF EXISTS marts_staging CASCADE')")
            con.execute("CALL postgres_clear_cache()")
            con.execute("CREATE SCHEMA pg.marts_staging")
            for table in tables:
                con.execute(f"CREATE TABLE pg.marts_staging.{_ident(table)} AS SELECT * FROM wh.marts.{_ident(table)}")
                counts[table] = con.execute(f"SELECT count(*) FROM pg.marts_staging.{_ident(table)}").fetchone()[0]
            # One DO block = one statement = one transaction in Postgres: readers see the old marts
            # or the new ones, never neither.
            swap = "DROP SCHEMA IF EXISTS marts CASCADE; ALTER SCHEMA marts_staging RENAME TO marts;"
            grant_to = os.environ.get("PUBLISH_GRANT_TO")
            if grant_to:
                role = _ident(grant_to)
                swap += f" GRANT USAGE ON SCHEMA marts TO {role}; GRANT SELECT ON ALL TABLES IN SCHEMA marts TO {role};"
            con.execute(f"CALL postgres_execute('pg', {_sql_str(f'DO $swap$ BEGIN {swap} END $swap$')})")
            for table, count in counts.items():
                print(f"  published marts.{table}: {count} rows")
            print(f"published {len(counts)} tables to Postgres schema marts (fact_sales: {counts.get('fact_sales', 0)} rows)")
        except duckdb.Error as exc:
            raise SystemExit(f"Publishing failed: {_redact(str(exc))}") from None
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
