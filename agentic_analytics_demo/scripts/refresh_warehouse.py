"""Refresh the hosted dashboard's warehouse: extract -> dbt build -> validate -> swap.

Runs in the `refresher` container (deploy/docker-compose.yml). The dashboard reads
<data dir>/warehouse.duckdb from a shared volume, read-only.

    python scripts/refresh_warehouse.py --once          # one refresh, exit 1 on failure
    python scripts/refresh_warehouse.py --loop          # refresh now, then every REFRESH_EVERY_MIN
    python scripts/refresh_warehouse.py --healthcheck   # exit 0 if the data is fresh enough

Each refresh builds into a staging file next to the live one, checks it, and then swaps it in
with an atomic rename. Readers never see a half-built file. If any step fails, the previous
warehouse stays live, and refresh_status.json records the error.

After a successful swap, REFRESH_PUBLISH_CMD (if set) copies the new marts on, e.g. to the
Postgres that Cube and Metabase read. A failed publish is logged and recorded under "publish"
in refresh_status.json, but does not fail the refresh: the dashboard's data is already fresh.

Environment (all optional):
    REFRESH_DATA_DIR     where warehouse.duckdb and refresh_status.json live (default /data)
    REFRESH_EXTRACT_CMD  fills data_lake/ for dbt (default: the mock generator). Swap this for
                         the real source; it runs from the project root.
    REFRESH_DBT_CMD      default "dbt build --profiles-dir ."
    REFRESH_PUBLISH_CMD  run after each successful swap, with DUCKDB_PATH = the live warehouse
                         (hosted: python scripts/publish_marts_to_postgres.py). Default: none.
    REFRESH_SEED         a warehouse file to copy in when the data dir has none yet, so the
                         dashboard has data before the first refresh finishes
    REFRESH_EVERY_MIN    minutes between refreshes, aligned to the clock (default 60 = on the hour;
                         the hosted copy uses 15 = :00, :15, :30, :45)
    REFRESH_STALE_HOURS  --healthcheck fails after this long without a success (default 3)
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

import duckdb

PROJECT_DIR = Path(__file__).resolve().parent.parent
WAREHOUSE = "warehouse.duckdb"
STATUS = "refresh_status.json"
STAGING_DIR = ".staging"
LOCK = ".refresh.lock"
REQUIRED_MARTS = ("fact_sales", "fact_sales_target", "dim_date", "dim_sales_rep", "dim_course")


class RefreshError(RuntimeError):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def log(message: str) -> None:
    # Container TZ is Asia/Bangkok, so local time with offset reads as Bangkok time.
    print(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}", flush=True)


def data_dir() -> Path:
    return Path(os.environ.get("REFRESH_DATA_DIR", "/data"))


def _dbt_cmd() -> list[str]:
    if os.environ.get("REFRESH_DBT_CMD"):
        return shlex.split(os.environ["REFRESH_DBT_CMD"])
    dbt = shutil.which("dbt") or str(Path(sys.executable).parent / "dbt")
    return [dbt, "build", "--profiles-dir", "."]


def _extract_cmd() -> list[str]:
    if os.environ.get("REFRESH_EXTRACT_CMD"):
        return shlex.split(os.environ["REFRESH_EXTRACT_CMD"])
    return [sys.executable, "generate_mock_lake.py"]


def read_status(directory: Path) -> dict:
    try:
        return json.loads((directory / STATUS).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def write_status(directory: Path, **fields) -> dict:
    status = read_status(directory) | fields
    tmp = directory / f".{STATUS}.tmp"
    tmp.write_text(json.dumps(status, indent=2) + "\n")
    os.replace(tmp, directory / STATUS)
    return status


@contextmanager
def refresh_lock(directory: Path):
    with open(directory / LOCK, "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RefreshError("another refresh is already running") from None
        yield


def _run(step: str, cmd: list[str], env: dict) -> None:
    started = time.monotonic()
    proc = subprocess.run(cmd, cwd=PROJECT_DIR, env=env, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + "\n" + proc.stderr).strip().splitlines()[-30:])
        raise RefreshError(f"{step} failed (exit {proc.returncode}):\n{tail}")
    out = proc.stdout.strip().splitlines() or proc.stderr.strip().splitlines()
    last = next((line for line in reversed(out) if "Done. PASS=" in line), out[-1] if out else "").strip()
    log(f"{step}: ok in {time.monotonic() - started:.1f}s  {last}")


def validate(path: Path) -> dict[str, int]:
    """Checkpoint the staging file (so no .wal is left behind) and check the marts."""
    with closing(duckdb.connect(str(path))) as con:
        con.execute("CHECKPOINT")
        tables = {
            r[0] for r in con.execute("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'marts'").fetchall()
        }
        missing = [t for t in REQUIRED_MARTS if t not in tables]
        if missing:
            raise RefreshError(f"validation failed: marts missing {', '.join(missing)}")
        rows = {t: con.execute(f"SELECT count(*) FROM marts.{t}").fetchone()[0] for t in REQUIRED_MARTS}
    if rows["fact_sales"] == 0:
        raise RefreshError("validation failed: marts.fact_sales is empty")
    return rows


def seed(directory: Path) -> bool:
    """Copy REFRESH_SEED in when there is no live warehouse yet. Returns True if it did."""
    source = os.environ.get("REFRESH_SEED")
    live = directory / WAREHOUSE
    if live.exists() or not source or not Path(source).exists():
        return False
    tmp = directory / f".{WAREHOUSE}.seed"
    shutil.copyfile(source, tmp)
    os.replace(tmp, live)
    write_status(directory, seeded_at=_iso(_now()), seeded_from=source)
    log(f"seeded {live} from {source}")
    return True


def refresh(directory: Path) -> dict:
    """One full refresh. Raises RefreshError on failure, after recording it in the status file."""
    directory.mkdir(parents=True, exist_ok=True)
    started = _now()
    with refresh_lock(directory):
        staging_dir = directory / STAGING_DIR
        shutil.rmtree(staging_dir, ignore_errors=True)
        staging_dir.mkdir()
        staging = staging_dir / WAREHOUSE
        env = os.environ | {"DUCKDB_PATH": str(staging), "DBT_USE_COLORS": "false"}
        try:
            # In the image data_lake/ is a symlink into /tmp (read-only root), so create its target.
            (PROJECT_DIR / "data_lake").resolve().mkdir(parents=True, exist_ok=True)
            _run("extract", _extract_cmd(), env)
            _run("dbt build", _dbt_cmd(), env)
            rows = validate(staging)
            os.replace(staging, directory / WAREHOUSE)
        except Exception as exc:  # noqa: BLE001  (any failure keeps the old warehouse live)
            error = str(exc) if isinstance(exc, RefreshError) else f"{type(exc).__name__}: {exc}"
            write_status(directory, last_attempt=_iso(started), ok=False, error=error[-4000:])
            raise RefreshError(error) from exc
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
        duration = round((_now() - started).total_seconds(), 1)
        status = write_status(
            directory, last_attempt=_iso(started), last_success=_iso(_now()), ok=True, error=None,
            duration_s=duration, rows=rows, extract=shlex.join(_extract_cmd()),
        )
        log(f"refreshed {directory / WAREHOUSE} in {duration}s: {rows}")
        publish(directory)  # still under the lock, so two publishes never overlap
    return read_status(directory) if os.environ.get("REFRESH_PUBLISH_CMD") else status


def publish(directory: Path) -> bool | None:
    """Run REFRESH_PUBLISH_CMD on the live warehouse. None if not configured, else success."""
    cmd = os.environ.get("REFRESH_PUBLISH_CMD")
    if not cmd:
        return None
    started = _now()
    env = os.environ | {"DUCKDB_PATH": str(directory / WAREHOUSE)}
    try:
        _run("publish", shlex.split(cmd), env)
    except RefreshError as exc:
        write_status(directory, publish={"ok": False, "at": _iso(started), "error": str(exc)[-2000:]})
        log(f"publish FAILED (the dashboard's data is still fresh): {exc}")
        return False
    write_status(directory, publish={"ok": True, "at": _iso(started), "error": None})
    return True


def seconds_until_next(every_min: int, now: float | None = None) -> float:
    period = every_min * 60
    now = time.time() if now is None else now
    return period - (now % period)


def loop(directory: Path, every_min: int) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    write_status(directory, started_at=_iso(_now()), every_min=every_min)
    seed(directory)
    while True:
        try:
            refresh(directory)
        except RefreshError as exc:
            log(f"refresh FAILED, previous warehouse stays live: {exc}")
        wait = seconds_until_next(every_min)
        log(f"next refresh in {wait / 60:.0f} min")
        time.sleep(wait)


def healthcheck(directory: Path, stale_hours: float, now: datetime | None = None) -> tuple[bool, str]:
    if not (directory / WAREHOUSE).exists():
        return False, "no warehouse yet"
    status = read_status(directory)
    # Before the first success, count from container start so a slow first build is not "stale".
    reference = _parse(status.get("last_success")) or _parse(status.get("started_at"))
    if reference is None:
        return False, "no refresh status"
    age_h = ((now or _now()) - reference).total_seconds() / 3600
    if age_h > stale_hours:
        return False, f"last success {age_h:.1f} h ago (limit {stale_hours} h)"
    return True, f"ok, last success {status.get('last_success') or 'pending'}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true")
    mode.add_argument("--loop", action="store_true")
    mode.add_argument("--healthcheck", action="store_true")
    args = parser.parse_args(argv)
    directory = data_dir()

    if args.healthcheck:
        ok, message = healthcheck(directory, float(os.environ.get("REFRESH_STALE_HOURS", "3")))
        print(message)
        return 0 if ok else 1
    if args.loop:
        loop(directory, int(os.environ.get("REFRESH_EVERY_MIN", "60")))
        return 0
    try:
        refresh(directory)
    except RefreshError as exc:
        log(f"refresh FAILED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
