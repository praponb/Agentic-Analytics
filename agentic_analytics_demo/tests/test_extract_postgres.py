"""Tests for scripts/extract_postgres.py. A DuckDB file stands in for Postgres (EXTRACT_SOURCE_ATTACH),
so no database server is needed. The real mapping (scripts/postgres_mapping.sql) gets its own test
once it exists."""

import sys
from pathlib import Path

import duckdb
import pytest

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "scripts"))
import extract_postgres as ep  # noqa: E402

MAPPING = """
CREATE VIEW sales AS
SELECT order_no AS "Order ID", CAST(ordered_at AS DATE) AS sale_date, rep AS rep_id, rep_full AS rep_name,
       area AS region, product AS course_name, channel AS channel_type, qty AS quantity,
       price AS unit_price, qty * price AS amount
FROM src.erp.order_lines;
CREATE VIEW targets AS
SELECT rep AS rep_id, rep_full AS rep_name, fy AS fiscal_year, goal AS annual_target FROM src.erp.rep_goals;
"""


@pytest.fixture()
def source(tmp_path, monkeypatch):
    db = tmp_path / "source.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE SCHEMA erp")
        con.execute("""CREATE TABLE erp.order_lines AS SELECT * FROM (VALUES
            ('A-1', TIMESTAMP '2026-10-05 09:00', 'R1', 'Alice', 'Bangkok', 'Course A', 'Public', 2, 1000.0),
            ('A-2', TIMESTAMP '2026-11-12 14:30', 'R2', 'Bob', 'North', 'Course B', 'In-house', 1, 5000.0)
        ) t(order_no, ordered_at, rep, rep_full, area, product, channel, qty, price)""")
        con.execute("""CREATE TABLE erp.rep_goals AS SELECT * FROM (VALUES
            ('R1', 'Alice', 2027, 100000.0), ('R2', 'Bob', 2027, 80000.0)) t(rep, rep_full, fy, goal)""")
    monkeypatch.setenv("EXTRACT_SOURCE_ATTACH", f"ATTACH '{db}' AS src (READ_ONLY)")
    mapping = tmp_path / "mapping.sql"
    mapping.write_text(MAPPING)
    monkeypatch.setenv("EXTRACT_MAPPING", str(mapping))
    return mapping


def test_extract_writes_the_mock_lake_contract(source, tmp_path):
    lake = tmp_path / "lake"
    with ep.connect() as con:
        assert ep.extract(con, source, lake) == {"sales": 2, "targets": 2}
    with duckdb.connect() as con:
        sales = con.execute(f"SELECT * FROM read_parquet('{lake}/raw_sales_2026.parquet') ORDER BY 1").fetchall()
        columns = [d[0] for d in con.description]
        targets = con.execute(f"SELECT * FROM read_csv_auto('{lake}/sales_targets.csv') ORDER BY 1").fetchall()
    assert columns == ep.SALES_COLUMNS
    assert sales[0][0] == "A-1" and str(sales[0][1]) == "2026-10-05" and sales[0][-1] == 2000.0
    assert [t[0] for t in targets] == ["R1", "R2"]


def test_inspect_lists_tables_and_columns_only(source):
    with ep.connect() as con:
        text = ep.inspect(con)
    assert "erp.order_lines" in text and "erp.rep_goals" in text and "order_no VARCHAR" in text
    assert "Alice" not in text  # metadata only, no row values


@pytest.mark.parametrize(
    "mapping, message",
    [
        (None, "postgres_mapping.sql not found"),
        ("CREATE VIEW sales AS SELECT 1 AS x;", "missing columns"),
        (MAPPING.replace("FROM src.erp.order_lines", "FROM src.erp.order_lines WHERE false"), "`sales` returned no rows"),
        (MAPPING.split("CREATE VIEW targets")[0], "did not create the view `targets`"),
    ],
)
def test_bad_mapping_fails_clearly(source, tmp_path, mapping, message):
    path = tmp_path / "postgres_mapping.sql"
    if mapping is not None:
        path.write_text(mapping)
    with ep.connect() as con, pytest.raises(ep.ExtractError, match=message):
        ep.extract(con, path, tmp_path / "lake")
    assert not (tmp_path / "lake" / "raw_sales_2026.parquet").exists()


def test_main_exit_codes(source, monkeypatch, capsys):
    monkeypatch.setattr(ep, "PROJECT_DIR", source.parent)
    assert ep.main([]) == 0
    assert "2 sales lines, 2 targets" in capsys.readouterr().out
    monkeypatch.setenv("EXTRACT_MAPPING", str(source.parent / "nope.sql"))
    assert ep.main([]) == 1


def test_passwords_are_redacted(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "s3cret-pw")
    text = ep.redact("connection to server failed: password=s3cret-pw host=10.0.0.5; also s3cret-pw")
    assert "s3cret-pw" not in text and "10.0.0.5" in text


def test_unreachable_source_reports_without_password(monkeypatch):
    monkeypatch.setenv("PGPASSWORD", "s3cret-pw")
    monkeypatch.setenv("EXTRACT_SOURCE_ATTACH", "ATTACH '/nonexistent/dir/x.duckdb' AS src (READ_ONLY)")
    with pytest.raises(ep.ExtractError, match="could not attach the source") as info:
        ep.connect()
    assert "s3cret-pw" not in str(info.value)
