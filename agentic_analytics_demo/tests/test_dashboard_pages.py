"""Tests for the dashboard's "Source database" and "Data flow & BI tools" pages (dashboard/source.py,
dashboard/bi.py, source_page.py, flow_page.py). No Postgres, Cube or Metabase needed: the SQL
builders are checked as text, and the pages are rendered with nothing configured, as locally."""

import base64
import hashlib
import hmac
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
APP = PROJECT / "dashboard" / "app.py"
sys.path.insert(0, str(PROJECT / "dashboard"))
import bi  # noqa: E402
import source  # noqa: E402


def test_browse_sql_quotes_names_and_escapes_search_text():
    sql = source.browse_sql('we"ird', "orders", search_column="order_number", search_text="SO-25'; DROP TABLE x; --%_",
                            order_column="ordered_at", descending=True, limit=5000)
    assert sql.startswith('SELECT * FROM "we""ird"."orders" WHERE "order_number"::text ILIKE ')
    assert "'%SO-25''; DROP TABLE x; --\\%\\_%'" in sql  # quote doubled, LIKE wildcards escaped
    assert sql.endswith('ORDER BY "ordered_at" DESC NULLS LAST LIMIT 1000')  # limit capped
    assert source.browse_sql("s", "t") == 'SELECT * FROM "s"."t" LIMIT 200'


def test_counts_skip_views_and_huge_tables():
    tables = pd.DataFrame({"schema": ["s", "s", "s"], "table": ["a", "v", "big"], "kind": ["table", "view", "table"],
                           "est_rows": [10, 0, source.EXACT_COUNT_LIMIT + 1]})
    sql = source.counts_sql(tables)
    assert sql == "SELECT 's' AS schema, 'a' AS \"table\", count(*)::bigint AS rows FROM \"s\".\"a\""
    assert source.counts_sql(tables.iloc[1:]) is None


def test_schema_filter_and_daily_sql(monkeypatch):
    monkeypatch.setenv("SOURCE_SCHEMAS", "sales, it's")
    assert "n.nspname IN ('sales', 'it''s')" in source.tables_sql()
    day = source.daily_sql("sales", "orders", "ordered_at", "timestamp with time zone", days=30)
    assert "(\"ordered_at\" AT TIME ZONE 'Asia/Bangkok')::date" in day and "- 30 GROUP BY 1" in day
    assert '"d"::date' in source.daily_sql("s", "t", "d", "date")


def test_er_diagram_has_tables_keys_and_links():
    tables = pd.DataFrame({"schema": ["sales", "sales"], "table": ["orders", "customers"], "kind": ["table", "table"], "rows": [1200, 50]})
    columns = pd.DataFrame({
        "schema": ["sales"] * 3, "table": ["orders", "orders", "customers"],
        "column": ["order_id", "customer_id", "customer_id"], "type": ["integer", "integer", "integer"],
        "primary_key": [True, False, True],
    })
    fkeys = pd.DataFrame({"schema": ["sales"], "table": ["orders"], "columns": ["customer_id"],
                          "ref_schema": ["sales"], "ref_table": ["customers"], "ref_columns": ["customer_id"]})
    dot = source.er_dot(tables, columns, fkeys)
    assert '"sales.orders" -> "sales.customers" [label="customer_id"]' in dot
    assert "<b>orders</b>" in dot and "1,200 rows" in dot and "🔑 order_id" in dot


def test_jwt_is_hs256_signed_with_the_secret():
    token = bi.jwt({"rep_id": "REP01"}, "s3cret", ttl_s=300, now=1_000_000)
    head, body, sig = token.split(".")
    pad = lambda x: x + "=" * (-len(x) % 4)  # noqa: E731
    assert json.loads(base64.urlsafe_b64decode(pad(head))) == {"alg": "HS256", "typ": "JWT"}
    assert json.loads(base64.urlsafe_b64decode(pad(body))) == {"rep_id": "REP01", "iat": 1_000_000, "exp": 1_000_300}
    expected = hmac.new(b"s3cret", f"{head}.{body}".encode(), hashlib.sha256).digest()
    assert base64.urlsafe_b64decode(pad(sig)) == expected


def test_current_fiscal_year_starts_in_october():
    assert bi.current_fiscal_year(date(2026, 9, 30)) == 2026
    assert bi.current_fiscal_year(date(2026, 10, 1)) == 2027


@pytest.fixture()
def unconfigured(monkeypatch, tmp_path):
    for var in ("PGHOST", "SOURCE_ATTACH", "CUBE_API_URL", "CUBEJS_API_SECRET", "METABASE_URL", "METABASE_INTERNAL_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("DASHBOARD_DUCKDB_PATH", str(tmp_path / "missing.duckdb"))


@pytest.mark.parametrize("page, expected", [
    ("source_page.py", "No source database is configured"),
    ("flow_page.py", "Cube is not configured"),
])
def test_pages_render_without_configuration(unconfigured, page, expected):
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    at.switch_page(page).run()
    assert not at.exception
    assert any(expected in i.value for i in at.info)
