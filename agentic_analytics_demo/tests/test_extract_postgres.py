"""Tests for scripts/extract_postgres.py. A DuckDB file stands in for Postgres (EXTRACT_SOURCE_ATTACH),
so no database server is needed. The last test runs the real mapping (scripts/postgres_mapping.sql)
on a DuckDB copy of the demo ERP tables (deploy/demo-postgres/)."""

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
       price AS unit_price, qty * price AS amount, order_no AS order_number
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
    assert sales[0][0] == "A-1" and str(sales[0][1]) == "2026-10-05" and sales[0][-2] == 2000.0 and sales[0][-1] == "A-1"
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


def test_real_mapping_on_demo_erp_shape(tmp_path, monkeypatch):
    """scripts/postgres_mapping.sql against the deploy/demo-postgres tables (same columns, in DuckDB):
    cancelled orders dropped, discount folded into unit_price, Bangkok date, customer's region."""
    db = tmp_path / "erp.duckdb"
    with duckdb.connect(str(db)) as con:
        con.execute("SET TimeZone = 'UTC'")
        con.execute("CREATE SCHEMA sales")
        con.execute("CREATE TABLE sales.regions AS SELECT * FROM (VALUES (1, 'Bangkok'), (4, 'North')) t(region_id, region_name)")
        con.execute("""CREATE TABLE sales.sales_reps AS SELECT * FROM (VALUES
            ('REP01', 'Boonsom', 'Rattanakul', 1), ('REP03', 'Somchai', 'Jaidee', 4)) t(rep_code, first_name, last_name, home_region_id)""")
        con.execute("CREATE TABLE sales.courses AS SELECT * FROM (VALUES ('PBI-101', 'Power BI Essentials')) t(course_code, title)")
        con.execute("CREATE TABLE sales.customers AS SELECT * FROM (VALUES (7, 'Lanna Foods PCL', 4)) t(customer_id, company_name, region_id)")
        con.execute("""CREATE TABLE sales.orders AS SELECT * FROM (VALUES
            (1, 'SO-2610-00001', 7, 'REP01', 'PUBLIC', 'invoiced', TIMESTAMPTZ '2026-09-30 18:00:00+00'),
            (2, 'SO-2610-00002', 7, 'REP03', 'INHOUSE', 'cancelled', TIMESTAMPTZ '2026-10-02 03:00:00+00')
        ) t(order_id, order_number, customer_id, rep_code, channel, status, ordered_at)""")
        con.execute("""CREATE TABLE sales.order_lines AS SELECT * FROM (VALUES
            (1, 1, 'PBI-101', 3, 6830.00::DECIMAL(10,2), 10.0::DECIMAL(4,1)),
            (2, 1, 'PBI-101', 1, 55000.00::DECIMAL(10,2), 0.0::DECIMAL(4,1))
        ) t(order_id, line_no, course_code, seats, unit_price, discount_pct)""")
        con.execute("""CREATE TABLE sales.rep_targets AS SELECT * FROM (VALUES
            ('REP01', 2027, 1500000.00::DECIMAL(14,2))) t(rep_code, fiscal_year, target_thb)""")
    monkeypatch.setenv("EXTRACT_SOURCE_ATTACH", f"ATTACH '{db}' AS src (READ_ONLY)")
    lake = tmp_path / "lake"
    with ep.connect() as con:
        assert ep.extract(con, ep.DEFAULT_MAPPING, lake) == {"sales": 1, "targets": 1}
    with duckdb.connect() as con:
        row = con.execute(f"SELECT * FROM read_parquet('{lake}/raw_sales_2026.parquet')").fetchone()
        target = con.execute(f"SELECT * FROM read_csv_auto('{lake}/sales_targets.csv')").fetchone()
    order_id, sale_date, rep_id, rep_name, region, course, channel, qty, unit_price, amount, _ = row
    assert row[-1] == "SO-2610-00001"  # order_number
    assert (order_id, rep_id, rep_name, region, course, channel, qty) == (
        "SO-2610-00001-1", "REP01", "Boonsom", "North", "Power BI Essentials", "Public", 3)
    assert str(sale_date) == "2026-10-01"  # 18:00 UTC on 30 Sep = 01:00 on 1 Oct in Bangkok (FY2027)
    assert float(unit_price) == 6147.0 and float(amount) == 18441.0  # 6,830 less 10%
    assert target == ("REP01", "Boonsom", 2027, 1500000.0)
