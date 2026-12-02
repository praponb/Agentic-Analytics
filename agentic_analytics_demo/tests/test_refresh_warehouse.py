"""Tests for scripts/refresh_warehouse.py (the hosted dashboard's scheduled refresh).

The extract and dbt steps are replaced by tiny fake commands, so these tests need no dbt build.
"""

import json
import shlex
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pytest

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "scripts"))
import refresh_warehouse as rw  # noqa: E402

FAKE_DBT = """
import os, sys, duckdb
rows = int(sys.argv[1])
con = duckdb.connect(os.environ["DUCKDB_PATH"])
con.execute("CREATE SCHEMA marts")
for t in ("fact_sales_target", "dim_date", "dim_sales_rep", "dim_course"):
    con.execute(f"CREATE TABLE marts.{t} AS SELECT 1 AS x")
con.execute(f"CREATE TABLE marts.fact_sales AS SELECT range AS x FROM range({rows})")
con.close()
print("Done. PASS=1 WARN=0 ERROR=0 SKIP=0 TOTAL=1")
"""


@pytest.fixture()
def env(tmp_path, monkeypatch):
    script = tmp_path / "fake_dbt.py"
    script.write_text(FAKE_DBT)
    data_dir = tmp_path / "data"
    monkeypatch.setenv("REFRESH_DATA_DIR", str(data_dir))
    monkeypatch.setenv("REFRESH_EXTRACT_CMD", shlex.join([sys.executable, "-c", "print('extracted')"]))

    def set_dbt(rows=3, fail=False):
        cmd = [sys.executable, "-c", "import sys; print('boom', file=sys.stderr); sys.exit(2)"] if fail \
            else [sys.executable, str(script), str(rows)]
        monkeypatch.setenv("REFRESH_DBT_CMD", shlex.join(cmd))

    set_dbt()
    return data_dir, set_dbt


def fact_rows(path: Path) -> int:
    with duckdb.connect(str(path), read_only=True) as con:
        return con.execute("SELECT count(*) FROM marts.fact_sales").fetchone()[0]


def test_refresh_swaps_in_new_warehouse_and_records_status(env):
    data_dir, set_dbt = env
    assert rw.main(["--once"]) == 0
    assert fact_rows(data_dir / "warehouse.duckdb") == 3
    status = json.loads((data_dir / "refresh_status.json").read_text())
    assert status["ok"] is True and status["error"] is None and status["rows"]["fact_sales"] == 3
    assert status["last_success"].endswith("Z")
    # No staging leftovers and no WAL beside the live file
    assert sorted(p.name for p in data_dir.iterdir()) == [".refresh.lock", "refresh_status.json", "warehouse.duckdb"]

    set_dbt(rows=5)
    assert rw.main(["--once"]) == 0
    assert fact_rows(data_dir / "warehouse.duckdb") == 5


def test_failed_build_keeps_previous_warehouse(env):
    data_dir, set_dbt = env
    assert rw.main(["--once"]) == 0
    first_success = json.loads((data_dir / "refresh_status.json").read_text())["last_success"]

    set_dbt(fail=True)
    assert rw.main(["--once"]) == 1
    assert fact_rows(data_dir / "warehouse.duckdb") == 3
    status = json.loads((data_dir / "refresh_status.json").read_text())
    assert status["ok"] is False and "dbt build failed (exit 2)" in status["error"] and "boom" in status["error"]
    assert status["last_success"] == first_success
    assert not (data_dir / ".staging").exists()


def test_empty_fact_table_is_rejected(env):
    data_dir, set_dbt = env
    set_dbt(rows=0)
    assert rw.main(["--once"]) == 1
    assert not (data_dir / "warehouse.duckdb").exists()
    assert "fact_sales is empty" in json.loads((data_dir / "refresh_status.json").read_text())["error"]


def test_concurrent_refresh_is_refused(env):
    data_dir, _ = env
    data_dir.mkdir()
    with rw.refresh_lock(data_dir):
        with pytest.raises(rw.RefreshError, match="already running"):
            rw.refresh(data_dir)


def test_seed_only_when_no_live_warehouse(env, tmp_path, monkeypatch):
    data_dir, _ = env
    data_dir.mkdir()
    seed_file = tmp_path / "seed.duckdb"
    seed_file.write_bytes(b"seed")
    monkeypatch.setenv("REFRESH_SEED", str(seed_file))
    assert rw.seed(data_dir) is True
    assert (data_dir / "warehouse.duckdb").read_bytes() == b"seed"
    assert rw.seed(data_dir) is False  # never overwrites live data


def test_healthcheck(env):
    data_dir, _ = env
    data_dir.mkdir()
    now = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc)
    assert rw.healthcheck(data_dir, 3, now) == (False, "no warehouse yet")

    (data_dir / "warehouse.duckdb").write_bytes(b"x")
    rw.write_status(data_dir, started_at=rw._iso(now - timedelta(minutes=5)))
    assert rw.healthcheck(data_dir, 3, now)[0] is True  # first build still running: not stale

    rw.write_status(data_dir, last_success=rw._iso(now - timedelta(hours=2)))
    assert rw.healthcheck(data_dir, 3, now)[0] is True
    rw.write_status(data_dir, last_success=rw._iso(now - timedelta(hours=4)))
    ok, message = rw.healthcheck(data_dir, 3, now)
    assert not ok and "4.0 h ago" in message


def test_next_run_is_aligned_to_the_clock():
    top_of_hour = datetime(2026, 12, 2, 1, 0, tzinfo=timezone.utc).timestamp()
    assert rw.seconds_until_next(60, top_of_hour + 15 * 60) == 45 * 60
    assert rw.seconds_until_next(60, top_of_hour) == 60 * 60


def test_publish_runs_on_the_live_warehouse_and_failure_keeps_refresh_ok(env, tmp_path, monkeypatch):
    data_dir, _ = env
    seen = tmp_path / "published_from.txt"
    ok_cmd = [sys.executable, "-c", f"import os; open({str(seen)!r}, 'w').write(os.environ['DUCKDB_PATH']); print('published 5 tables')"]
    monkeypatch.setenv("REFRESH_PUBLISH_CMD", shlex.join(ok_cmd))
    assert rw.main(["--once"]) == 0
    assert seen.read_text() == str(data_dir / "warehouse.duckdb")
    status = json.loads((data_dir / "refresh_status.json").read_text())
    assert status["ok"] is True and status["publish"]["ok"] is True and status["publish"]["error"] is None

    monkeypatch.setenv("REFRESH_PUBLISH_CMD", shlex.join([sys.executable, "-c", "import sys; print('pg down', file=sys.stderr); sys.exit(1)"]))
    assert rw.main(["--once"]) == 0  # the warehouse itself refreshed fine
    status = json.loads((data_dir / "refresh_status.json").read_text())
    assert status["ok"] is True and status["publish"]["ok"] is False and "pg down" in status["publish"]["error"]
    assert rw.healthcheck(data_dir, 3)[0] is True


def test_no_publish_without_command(env):
    data_dir, _ = env
    assert rw.main(["--once"]) == 0
    assert "publish" not in json.loads((data_dir / "refresh_status.json").read_text())
