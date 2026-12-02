# Agentic Analytics Open-Source Blueprint (dbt + DuckDB + FastMCP)

**Claude Code Implementation Specification — v1.1 (corrected & verified edition, 2026-11-24)**

> **How to use this document.** Hand this Markdown file (not the v1.0 `.docx`) to Claude Code.
> Every code block below is copied by script from a project that was installed and tested, so
> copy the code exactly. A tested reference copy of every file sits next to this spec in
> `reference/agentic_analytics_demo/`.
>
> **Verification status**
>
> | Part | Status |
> |---|---|
> | Local core (dbt + DuckDB + MCP server, Sections 4–6) | **Tested.** `pytest` 47/47 on DuckDB 2.0.1, 1.4.4 and 1.3.2 with Python 3.12.13, and on Python 3.11.15 (dbt-core 1.12.7, dbt-duckdb 1.11.1, mcp 1.30.0), locally and in GitHub Actions; `dbt build` 66/66; MCP protocol tested over STDIO with a real client. |
> | Execution checklist (Section 10) | **Tested** end to end in a fresh copy. |
> | Enterprise Docker stack (Section 7) | **Tested live** on Docker 29.9.3 (Postgres 16.16, Cube v1.8.32 + Cube Store, Metabase v0.65.6.3), from empty volumes, with `CUBEJS_DEV_MODE` both `true` and `false`: marts published to Postgres; RLS checked over Cube REST (JWT) and the SQL API; Metabase connected to the SQL API with native SQL and GUI questions filtered per user. `scripts/check_enterprise_stack.py` reproduces these checks. |
> | Sales dashboard + hosting (Section 11, optional add-on) | **Tested.** 8 `pytest` tests (Streamlit 1.67, AppTest); checked in Chrome in light and dark mode; image built with `dbt build` 66/66 (runtime image holds only Streamlit + DuckDB) and run on Ubuntu 26.04 (Docker 29) behind a Cloudflare Tunnel and Cloudflare Access; container image build and health check run in GitHub Actions. |

---

## 0. What changed from v1.0

| # | v1.0 problem | v1.1 fix |
|---|---|---|
| 1 | `mcp[cli]>=1.2.0` resolves to MCP SDK 2.x, which removed `mcp.server.fastmcp` → server cannot import. | Pinned `mcp[cli]>=1.2.0,<2.0.0`. |
| 2 | `uv pip install -e ".[dev]"` fails: *Multiple top-level packages discovered in a flat-layout*. | `[tool.uv] package = false`, dev deps in `[dependency-groups]`, install with `uv sync`, commit `uv.lock`. |
| 3 | The `.docx` has invisible U+EC02/U+EC03 characters around every code block → `SyntaxError` when pasted. | Spec delivered as Markdown, generated from source files; checked to contain no private-use characters. |
| 4 | Sandbox failed **open**: `duckdb>=1.1.0` allows versions without `allowed_directories`; the error was logged at DEBUG level and queries ran unsandboxed (a `.env` file was readable). | `duckdb>=1.3.0`; every DuckDB connection goes through `_connect()`, which applies **and verifies** the sandbox, and refuses to run if it can't (fail closed). |
| 5 | Regex SQL checker was bypassable (`read_text('.env')`, `'~/…'`, double-quoted paths, `E'\''` stacked queries) and blocked valid SQL (`FROM tbl`, `AS "set"`). | Regex replaced by DuckDB's own parser (`extract_statements`): exactly one SELECT-family or EXPLAIN statement. The engine sandbox is the file boundary. The parser itself runs sandboxed (DuckDB 1.x reads files while parsing `PRAGMA import_database`). |
| 6 | Failed dbt runs reported the **previous** run's `run_results.json` as current results. | `run_results.json` is deleted before each dbt command and read back inside the same lock. |
| 7 | Re-profiling replaced a model's column list, deleting hand-written tests (`relationships`), `meta`, constraints. | Per-column merge: existing keys and tests are kept, an inferred test is only added if no test of the same kind exists, missing columns are kept and reported as `stale_columns`; writes into the YAML file that already documents the model. |
| 8 | Inferred tests overfit sample data (`unique` on `sale_date`; hard-failing `accepted_values` lists). | `unique` only for key-like names (`id`, `*_id`, `*_key`, `*_code`) and never for date/time/float types; `accepted_values` emitted with `severity: warn`; `dry_run` option; warnings don't fail `run_dbt_tests`. |
| 9 | `threading.Lock` only protects one process; DuckDB file-lock conflicts with other processes surfaced as raw errors; sync tools blocked the MCP event loop; no query timeout. | Tools run in worker threads (`anyio.to_thread`); lock conflicts return `lock_conflict: true` + hint; `query_duckdb` is cancelled after `MCP_QUERY_TIMEOUT_SEC`; per-connection `memory_limit` / `threads`. |
| 10 | Enterprise stack had no data path: nothing loaded Postgres. | `scripts/publish_marts_to_postgres.py` copies every `marts` table from DuckDB to Postgres. |
| 11 | Cube model referenced an undefined `fact_sales` model, undefined `SalesReps` / `Courses` cubes and a non-existent `course_id`; "revenue after discounts" had no discount data. | Starter marts (`fact_sales`, `dim_sales_rep`, `dim_course`, `fact_sales_target`) with relationship tests; all four cubes defined; measure descriptions match the data. |
| 12 | Row-level security was promised (Sections 1–2) but not implemented anywhere. | Cube `queryRewrite` + `checkSqlAuth` RLS by `rep_id`. Docs state plainly that RLS applies only through Cube; the MCP query tool is a trusted-analyst tool with full read access. |
| 13 | Docker: SQL API port without `CUBEJS_PG_SQL_PORT`, hardcoded passwords, `:latest` tags, ports on all interfaces, init SQL that only runs on fresh volumes. | `CUBEJS_PG_SQL_PORT` set; secrets from `docker/.env`; pinned image tags; ports bound to `127.0.0.1`; idempotent `db-init` service. |
| 14 | Tests overwrote the real project (`overwrite=True`); security tests only exercised the regex; dbt and pytest shared `tests/`; `DBT_PROJECT_DIR` silently defaulted to the CWD; unbounded Python version; fiscal-year naming assumed. | Tests run in a temp copy and cover every bypass; dbt uses `data_tests/`; project dir defaults to the server file's location and startup fails if `dbt_project.yml` is missing; Python `>=3.11,<3.13` + `.python-version`; `fiscal_year_naming` parameter (`end`/`start`). |

**Found when the Docker stack was run live** (these affected the first v1.1 draft, which had only been checked statically):

- `cube.js` crashed (`TypeError: m.split is not a function`) on SQL API queries that Cube turns into *member expressions*: `count(*)`, functions such as `upper(rep_id)`, subqueries, WHERE on an expression. Metabase GUI questions produce these. The query failed (no data leaked), but dashboards broke. `queryRewrite` now reads the cubes used from both member strings and member-expression objects, and over-filters rather than skips anything it does not recognise. Covered by `docker/cube_rls_unit_check.js` and `scripts/check_enterprise_stack.py`.
- With `CUBEJS_DEV_MODE=false` every query failed: production mode needs a separate Cube Store, which the compose file lacked. Added a pinned `cubestore` service; it also stops dev mode from writing an embedded Cube Store into `docker/cube_schema/.cubestore` (inside the repo).
- In dev mode Cube does not reject invalid or unsigned (`alg: none`) JWTs; it passes an empty security context. `cube.js` denies any query without `role: admin` or `rep_id`, which is what keeps dev mode safe. Keep that deny-by-default rule if you change `cube.js`.

**Found while implementing from this spec** (Section 10 run end to end in a fresh folder, including step 7):

- `query_duckdb` returned DECIMAL results (for example `SUM(amount)`) as JSON strings (`"414000.0"`) while DOUBLE columns came back as numbers. DECIMALs now become JSON numbers whenever a float holds the value exactly; values that would lose digits (for example a `DECIMAL(38,2)` total) stay exact strings. Covered by `test_decimal_results_are_json_numbers`.
- `publish_marts_to_postgres.py` printed the full Postgres connection string, **password included**, in its traceback when Postgres was unreachable (DuckDB echoes the DSN in the error). Connection and publish errors are now reported in one line with passwords masked (`password=***`, `postgresql://user:***@host`).

**Added after implementation** (optional, Section 11):

- A small Streamlit **sales dashboard** (`dashboard/`) that reads the dbt marts read-only: KPIs, actual vs. target by rep, revenue by fiscal month, breakdowns by course, region and channel, and the order lines. It has no row-level security, so it listens on `127.0.0.1` locally.
- **Hosting** for it: a Docker image whose build runs `dbt build` (a failing dbt test fails the deploy), a Compose project with a dedicated Cloudflare Tunnel (no inbound ports), and a Cloudflare Access login in front of the hostname.

Additional hardening found while fixing: the dbt subprocess no longer inherits the MCP server's stdin (`stdin=DEVNULL`); DuckDB's progress bar is disabled so nothing can reach stdout; a `DATA_LAKE_DIR` equal to (or a parent of) the project directory is refused; lake file names containing `'`, `{` or `}` are rejected.

---

## 1. Executive Overview & Source Context

This specification consolidates an Agentic Analytics architecture inspired by the walkthrough *"Agentic Analytics: Power BI and Data Work in the Era of Autonomous AI"* (9Expert, https://www.youtube.com/watch?v=0-q6pbosRko), re-engineered to run on free and open-source software on macOS, Linux or Docker, without Microsoft 365, Power BI or Microsoft Fabric licences.

**Core concept from the reference walkthrough**

- **Formula:** Agentic Analytics = Data × AI + Automation.
- **Protocol bridge:** the Model Context Protocol (MCP) lets an AI client (Claude Code, Claude Desktop, VS Code + Cline/Continue) work with both the data layer and the modelling layer.
- **Workflow 1 — Data agent / chat with data** (replaces Microsoft Fabric data agents): discover lake files, query the warehouse and lake together, answer business questions.
- **Workflow 2 — AI-assisted data modelling** (replaces the Power BI modelling MCP): scaffold staging models, generate a date dimension with fiscal-year logic, build a star schema, propose data-quality tests and validate with dbt.

**Governance principle (corrected).** AI works on top of a governed dbt pipeline. Two boundaries exist and must not be confused:

1. **MCP server (`query_duckdb`)** — a *trusted-analyst* tool. Read-only, single statement, file access sandboxed to `data_lake/`, but it can read **all** rows of the warehouse and lake. It has no row-level security.
2. **Cube semantic layer (optional enterprise track)** — the place where row-level security is enforced, for dashboards and less-trusted consumers. RLS applies only to queries that go through Cube.

---

## 2. Architecture

| Capability | Microsoft stack (paid) | Open-source replacement | Role |
|---|---|---|---|
| Lakehouse / storage | Fabric OneLake | DuckDB + Parquet/CSV (local); PostgreSQL (Docker, for BI) | Local OLAP storage and lake querying |
| Transformation & star schema | Fabric notebooks / dataflows | dbt Core + dbt-duckdb | Staging → marts, lineage, data tests |
| Semantic layer & ontology | Fabric IQ ontology + Power BI semantic model | dbt YAML docs + Cube Core | Glossary, governed metrics, joins, **RLS (Cube only)** |
| Data agent & modelling MCP | Fabric IQ MCP + Power BI modelling MCP | Python FastMCP server `mcp_server/dbt_mcp_server.py` | Discovery, scaffolding, dim_date, test inference, dbt run/test/compile, read-only SQL |
| AI client | M365 Copilot / Teams | Claude Code, Claude Desktop, VS Code (Cline/Continue) | Natural-language orchestration |
| BI & access control | Power BI Service | Metabase OSS (via Cube SQL API) | Dashboards |
| Quick report (optional) | Power BI report | Streamlit app `dashboard/` (Section 11) | One trusted viewer; no RLS, so local or behind a login |

```text
[data_lake/*.parquet, *.csv]
          │  read_parquet / read_csv_auto (relative paths: data_lake/...)
          ▼
┌───────────────────────────────────────────────────────────────┐
│ 1. DuckDB (warehouse.duckdb) + dbt-duckdb                     │
│    staging (views) ─► marts (tables): dim_date, dim_sales_rep,│
│    dim_course, fact_sales, fact_sales_target                  │
└──────────────┬───────────────────────────────┬────────────────┘
               │ read-only, sandboxed          │ scripts/publish_marts_to_postgres.py
               ▼                               ▼ (optional enterprise track)
┌──────────────────────────────────┐   ┌──────────────────────────────────────┐
│ 2. MCP server (STDIO JSON-RPC)   │   │ 4. PostgreSQL `warehouse.marts`      │
│  discovery: list_data_lake_files,│   │        ▼                             │
│   list_duckdb_tables, query_duckdb│  │    Cube Core (metrics + RLS)         │
│  modelling: create_staging_…,    │   │        ▼  SQL API :15432 / REST :4000│
│   create_dim_date_model,         │   │    Metabase OSS (dashboards)         │
│   generate_dbt_schema_tests,     │   └──────────────────────────────────────┘
│   get_dbt_metadata, compile_…,   │
│   run_dbt_models, run_dbt_tests  │
└──────────────┬───────────────────┘
               ▼
┌──────────────────────────────────┐
│ 3. AI client: Claude Code /      │
│    Claude Desktop / VS Code      │
└──────────────────────────────────┘
```

---

## 3. Security & concurrency model (Claude Code MUST preserve these safeguards)

| Safeguard | Where | Why |
|---|---|---|
| Every DuckDB connection is opened via `_connect()`: `allowed_directories = [<abs lake>/, data_lake/]`, `enable_external_access = false`, `lock_configuration = true`, then verified. Failure → refuse. | `_connect` | The engine is the only reliable file boundary. Both the absolute and project-relative lake paths are needed because dbt views use `read_parquet('data_lake/…')`. Verified on DuckDB 1.3.2–2.0.1: `.env`, `~`, `data_lake/../`, sibling `data_lake_x/` and absolute outside paths are blocked. DuckDB 1.2.x blocks legitimate relative reads, and 1.1 lacks the setting, hence `duckdb>=1.3.0`. |
| One statement, type SELECT or EXPLAIN, classified by DuckDB's parser on a sandboxed connection. | `_validate_readonly_sql` | Regex parsing of SQL is bypassable. SHOW / DESCRIBE / SUMMARIZE / VALUES / FROM-first all parse as SELECT. |
| Warehouse opened `read_only=True`. | `_connect(DUCKDB_PATH)` | No writes through the query tool. |
| Query cancelled after `MCP_QUERY_TIMEOUT_SEC` (default 60); `memory_limit` / `threads` per connection. | `query_duckdb` | A runaway query would otherwise hold the lock indefinitely. |
| `_DB_LOCK` serialises dbt runs and DuckDB connections in-process; tools run in worker threads. | `_execute_dbt_cli`, `_register_tool` | Parallel tool calls; MCP event loop stays responsive during long dbt runs. |
| Cross-process DuckDB lock conflicts → `lock_conflict: true` + hint. | `_error_payload`, `_execute_dbt_cli` | DuckDB allows one writer *or* many readers across processes (DuckDB CLI, DBeaver, a second MCP server). |
| `run_results.json` deleted before each dbt command, read inside the lock. | `_execute_dbt_cli` | No stale results after a failed run. |
| dbt selectors split into tokens; tokens starting with `-` rejected; no shell. | `_parse_dbt_selectors` | CLI flag injection. |
| Nothing writes to stdout: logging → stderr, subprocess `capture_output=True` + `stdin=DEVNULL`, DuckDB progress bar off. | module-wide | STDIO JSON-RPC transport integrity. |
| `DBT_PROJECT_DIR` defaults to the server file's parent directory; startup exits if `dbt_project.yml` is missing; CWD pinned to the project. | `main`, `_ensure_project_cwd` | MCP clients may launch servers from `/` or `$HOME`. |

---

## 4. Project structure & dependencies

```text
agentic_analytics_demo/
├── pyproject.toml
├── uv.lock                      # generated by `uv sync`; commit it
├── .python-version
├── .gitignore
├── dbt_project.yml
├── profiles.yml
├── generate_mock_lake.py
├── macros/
│   └── generate_schema_name.sql
├── models/
│   ├── staging/                 # created by create_staging_model_from_lake
│   └── marts/                   # dim_date (tool) + starter marts (copied in step 6 of Section 10)
├── starter_marts/               # star-schema models; copied into models/marts AFTER staging exists
│   ├── dim_sales_rep.sql
│   ├── dim_course.sql
│   ├── fact_sales.sql
│   ├── fact_sales_target.sql
│   └── marts_models.yml
├── data_tests/                  # dbt singular tests (empty; pytest owns tests/)
├── data_lake/                   # generated by generate_mock_lake.py (git-ignored)
├── mcp_server/
│   └── dbt_mcp_server.py
├── scripts/
│   ├── write_mcp_config.py
│   ├── publish_marts_to_postgres.py
│   └── check_enterprise_stack.py  # live smoke test of the Docker stack (Section 7)
├── tests/
│   └── test_mcp_server.py
├── docker/                      # optional enterprise stack
│   ├── docker-compose.yml
│   ├── .env.example
│   ├── cube_rls_unit_check.js   # offline unit checks of cube.js (Node, no Cube needed)
│   └── cube_schema/
│       ├── cube.js
│       └── model/
│           └── sales.yml
└── .mcp.json.example            # .mcp.json itself is generated per machine (git-ignored)
```

> **Why `starter_marts/` is outside `models/`:** the marts `ref()` the staging models that the MCP tools generate. If they sat in `models/marts` from the start, the very first `dbt parse` (run by the first scaffolding call) would fail on missing refs.

### pyproject.toml

**`pyproject.toml`**

```toml
[project]
name = "agentic-analytics-demo"
version = "1.1.0"
description = "Open-source Agentic Analytics pipeline with dbt, DuckDB, and FastMCP"
# Verified on Python 3.12. Widen only after running the test suite on the new version.
requires-python = ">=3.11,<3.13"
dependencies = [
    "dbt-core>=1.8.0,<2.0.0",
    "dbt-duckdb>=1.8.0,<2.0.0",
    # >=1.3: allowed_directories sandbox works with relative data_lake/ paths (1.1 lacks it, 1.2 blocks valid reads)
    "duckdb>=1.3.0,<3.0.0",
    # mcp 2.x removed mcp.server.fastmcp (renamed to MCPServer); this server targets the 1.x API
    "mcp[cli]>=1.2.0,<2.0.0",
    "pyyaml>=6.0",
]

[dependency-groups]
dev = [
    "pytest>=8.0.0",
]

[tool.uv]
# This is an application, not an installable package (avoids setuptools flat-layout errors).
package = false

[tool.pytest.ini_options]
testpaths = ["tests"]
```

### .python-version

**`.python-version`**

```text
3.12
```

### .gitignore

**`.gitignore`**

```text
.venv/
__pycache__/
.pytest_cache/
target/
dbt_packages/
logs/
warehouse.duckdb
warehouse.duckdb.wal
data_lake/
.env
docker/.env
.mcp.json
docker/cube_schema/.cubestore/
.user.yml
```

---

## 5. dbt project files

### dbt_project.yml

**`dbt_project.yml`**

```yaml
name: 'agentic_analytics_demo'
version: '1.1.0'
config-version: 2

profile: 'agentic_analytics_demo'

model-paths: ["models"]
analysis-paths: ["analyses"]
# dbt singular tests live in data_tests/; pytest owns tests/
test-paths: ["data_tests"]
seed-paths: ["seeds"]
macro-paths: ["macros"]
snapshot-paths: ["snapshots"]

clean-targets:
  - "target"
  - "dbt_packages"

models:
  agentic_analytics_demo:
    staging:
      +schema: staging
      +materialized: view
    marts:
      +schema: marts
      +materialized: table
```

### profiles.yml

**`profiles.yml`**

```yaml
agentic_analytics_demo:
  target: dev
  outputs:
    dev:
      type: duckdb
      # The MCP server always injects an absolute DUCKDB_PATH. The relative default only
      # applies when you run dbt by hand, so run it from the project root.
      path: "{{ env_var('DUCKDB_PATH', 'warehouse.duckdb') }}"
      threads: 4
      settings:
        memory_limit: '2GB'
```

### macros/generate_schema_name.sql

Produces clean schema names (`staging`, `marts`) instead of dbt's default `main_staging` / `main_marts`.

**`macros/generate_schema_name.sql`**

```sql
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- set default_schema = target.schema -%}
    {%- if custom_schema_name is none -%}
        {{ default_schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
```

### generate_mock_lake.py

Generates `data_lake/raw_sales_2026.parquet` (with a spaced column name, `"Order ID"`, to exercise snake_case normalisation; 24 rows spanning FY2025–FY2027 for an October fiscal start) and `data_lake/sales_targets.csv` (FY2026 and FY2027 targets). DuckDB only — no pandas/pyarrow. Works from any CWD.

**`generate_mock_lake.py`**

```python
from pathlib import Path
import duckdb


def _sql_path(path: Path) -> str:
    """Single-quoted SQL literal for a file path (handles quotes in directory names)."""
    return "'" + path.resolve().as_posix().replace("'", "''") + "'"


def main() -> None:
    lake_dir = Path(__file__).resolve().parent / "data_lake"
    lake_dir.mkdir(parents=True, exist_ok=True)

    parquet_path = lake_dir / "raw_sales_2026.parquet"
    csv_path = lake_dir / "sales_targets.csv"

    con = duckdb.connect(":memory:")
    try:
        # 1. Mock sales transactions (24 rows spanning FY2025, FY2026, and FY2027)
        con.execute(
            f"""
            COPY (
                SELECT * FROM (VALUES
                    -- Late FY2025 (Sep 2025)
                    ('ORD-2025-001', DATE '2025-09-15', 'REP01', 'Boonsom', 'Bangkok',   'Power BI Essentials', 'Public',   5,  6500.0,  32500.0),
                    ('ORD-2025-002', DATE '2025-09-28', 'REP02', 'Wipa',    'Central',   'Python for Data',     'In-house', 1, 45000.0,  45000.0),

                    -- FY2026 Q1 (Oct - Dec 2025)
                    ('ORD-2026-001', DATE '2025-10-02', 'REP01', 'Boonsom', 'Bangkok',   'Microsoft Fabric',    'In-house', 1, 65000.0,  65000.0),
                    ('ORD-2026-002', DATE '2025-10-18', 'REP03', 'Somchai', 'North',     'Excel Advanced',      'Public',   8,  4500.0,  36000.0),
                    ('ORD-2026-003', DATE '2025-11-05', 'REP02', 'Wipa',    'Bangkok',   'AI & Copilot',        'Hybrid',   4,  8900.0,  35600.0),
                    ('ORD-2026-004', DATE '2025-11-22', 'REP01', 'Boonsom', 'East',      'Power BI Essentials', 'In-house', 1, 55000.0,  55000.0),
                    ('ORD-2026-005', DATE '2025-12-10', 'REP04', 'Napa',    'South',     'Digital Marketing',   'Public',   6,  5900.0,  35400.0),
                    ('ORD-2026-006', DATE '2025-12-19', 'REP01', 'Boonsom', 'Bangkok',   'AI & Copilot',        'In-house', 1, 75000.0,  75000.0),

                    -- FY2026 Q2 - Q4 (Jan - Sep 2026)
                    ('ORD-2026-007', DATE '2026-01-14', 'REP02', 'Wipa',    'Central',   'Microsoft Fabric',    'Public',   4,  9500.0,  38000.0),
                    ('ORD-2026-008', DATE '2026-02-20', 'REP03', 'Somchai', 'North',     'Power BI Essentials', 'Hybrid',   5,  6500.0,  32500.0),
                    ('ORD-2026-009', DATE '2026-03-11', 'REP01', 'Boonsom', 'Bangkok',   'Python for Data',     'In-house', 1, 60000.0,  60000.0),
                    ('ORD-2026-010', DATE '2026-04-24', 'REP04', 'Napa',    'South',     'Excel Advanced',      'Public',   7,  4500.0,  31500.0),
                    ('ORD-2026-011', DATE '2026-05-15', 'REP01', 'Boonsom', 'East',      'Microsoft Fabric',    'In-house', 1, 70000.0,  70000.0),
                    ('ORD-2026-012', DATE '2026-06-09', 'REP02', 'Wipa',    'Bangkok',   'Digital Marketing',   'Hybrid',   6,  5900.0,  35400.0),
                    ('ORD-2026-013', DATE '2026-07-17', 'REP03', 'Somchai', 'Northeast', 'Power BI Essentials', 'In-house', 1, 52000.0,  52000.0),
                    ('ORD-2026-014', DATE '2026-08-21', 'REP01', 'Boonsom', 'Bangkok',   'AI & Copilot',        'Public',  10,  8900.0,  89000.0),
                    ('ORD-2026-015', DATE '2026-09-29', 'REP02', 'Wipa',    'Central',   'Python for Data',     'In-house', 1, 58000.0,  58000.0),

                    -- FY2027 Q1 (Oct - Nov 2026)
                    ('ORD-2027-001', DATE '2026-10-05', 'REP01', 'Boonsom', 'Bangkok',   'Microsoft Fabric',    'In-house', 1, 80000.0,  80000.0),
                    ('ORD-2027-002', DATE '2026-10-14', 'REP03', 'Somchai', 'North',     'AI & Copilot',        'Hybrid',   5,  8900.0,  44500.0),
                    ('ORD-2027-003', DATE '2026-10-27', 'REP04', 'Napa',    'South',     'Power BI Essentials', 'Public',   6,  6500.0,  39000.0),
                    ('ORD-2027-004', DATE '2026-11-03', 'REP02', 'Wipa',    'Bangkok',   'Microsoft Fabric',    'In-house', 1, 72000.0,  72000.0),
                    ('ORD-2027-005', DATE '2026-11-12', 'REP01', 'Boonsom', 'East',      'AI & Copilot',        'In-house', 1, 85000.0,  85000.0),
                    ('ORD-2027-006', DATE '2026-11-18', 'REP03', 'Somchai', 'Northeast', 'Digital Marketing',   'Public',   8,  5900.0,  47200.0),
                    ('ORD-2027-007', DATE '2026-11-23', 'REP04', 'Napa',    'Bangkok',   'Python for Data',     'Hybrid',   4,  7500.0,  30000.0)
                ) AS t(
                    "Order ID", sale_date, rep_id, rep_name, region,
                    course_name, channel_type, quantity, unit_price, amount
                )
            ) TO {_sql_path(parquet_path)} (FORMAT PARQUET)
            """
        )

        # 2. Mock annual sales targets by fiscal year
        con.execute(
            f"""
            COPY (
                SELECT * FROM (VALUES
                    ('REP01', 'Boonsom', 2026, 350000.0),
                    ('REP02', 'Wipa',    2026, 200000.0),
                    ('REP03', 'Somchai', 2026, 150000.0),
                    ('REP04', 'Napa',    2026, 120000.0),
                    ('REP01', 'Boonsom', 2027, 400000.0),
                    ('REP02', 'Wipa',    2027, 220000.0),
                    ('REP03', 'Somchai', 2027, 180000.0),
                    ('REP04', 'Napa',    2027, 150000.0)
                ) AS t(rep_id, rep_name, fiscal_year, annual_target)
            ) TO {_sql_path(csv_path)} (FORMAT CSV, HEADER, DELIMITER ',')
            """
        )
    finally:
        con.close()

    print(f"Generated mock lake files:\n - {parquet_path}\n - {csv_path}")


if __name__ == "__main__":
    main()
```

### Starter marts (`starter_marts/`)

Star schema at order-line grain. `course_id` is a stable surrogate key (`md5` of the normalised course name).

**`starter_marts/dim_sales_rep.sql`**

```sql
{{ config(materialized='table') }}

-- One row per sales rep, from both transactions and targets
with reps as (

    select rep_id, rep_name from {{ ref('stg_data_lake__raw_sales_2026') }}
    union
    select rep_id, rep_name from {{ ref('stg_data_lake__sales_targets') }}

)

select
    rep_id,
    max(rep_name) as rep_name
from reps
group by rep_id
```

**`starter_marts/dim_course.sql`**

```sql
{{ config(materialized='table') }}

-- Stable surrogate key derived from the normalized course name
select
    md5(lower(trim(course_name))) as course_id,
    min(course_name) as course_name
from {{ ref('stg_data_lake__raw_sales_2026') }}
group by 1
```

**`starter_marts/fact_sales.sql`**

```sql
{{ config(materialized='table') }}

-- Grain: one row per order line
select
    order_id,
    sale_date,
    cast(strftime(sale_date, '%Y%m%d') as integer) as date_key,
    rep_id,
    md5(lower(trim(course_name))) as course_id,
    region,
    channel_type,
    quantity,
    unit_price,
    amount
from {{ ref('stg_data_lake__raw_sales_2026') }}
```

**`starter_marts/fact_sales_target.sql`**

```sql
{{ config(materialized='table') }}

-- Grain: one row per sales rep per fiscal year
select
    rep_id || '-' || fiscal_year::varchar as target_id,
    rep_id,
    fiscal_year::integer as fiscal_year,
    annual_target
from {{ ref('stg_data_lake__sales_targets') }}
```

**`starter_marts/marts_models.yml`**

```yaml
version: 2

models:
  - name: dim_sales_rep
    description: "Sales rep dimension (one row per rep)"
    columns:
      - name: rep_id
        description: "Sales rep business key"
        data_tests: [unique, not_null]
      - name: rep_name
        description: "Sales rep display name"
        data_tests: [not_null]

  - name: dim_course
    description: "Course dimension (one row per course)"
    columns:
      - name: course_id
        description: "md5 of the lower-cased, trimmed course name"
        data_tests: [unique, not_null]
      - name: course_name
        description: "Course display name"
        data_tests: [not_null]

  - name: fact_sales
    description: "Sales transactions (grain: one row per order line). Amounts in THB, no discounts modelled."
    columns:
      - name: order_id
        description: "Order identifier"
        data_tests: [unique, not_null]
      - name: date_key
        description: "FK to dim_date (YYYYMMDD)"
        data_tests:
          - not_null
          - relationships:
              to: ref('dim_date')
              field: date_key
      - name: rep_id
        description: "FK to dim_sales_rep"
        data_tests:
          - not_null
          - relationships:
              to: ref('dim_sales_rep')
              field: rep_id
      - name: course_id
        description: "FK to dim_course"
        data_tests:
          - not_null
          - relationships:
              to: ref('dim_course')
              field: course_id
      - name: amount
        description: "Order line revenue in THB (quantity x unit_price)"
        data_tests: [not_null]

  - name: fact_sales_target
    description: "Annual sales target per rep and fiscal year (THB)"
    columns:
      - name: target_id
        description: "rep_id-fiscal_year"
        data_tests: [unique, not_null]
      - name: rep_id
        description: "FK to dim_sales_rep"
        data_tests:
          - not_null
          - relationships:
              to: ref('dim_sales_rep')
              field: rep_id
      - name: fiscal_year
        description: "Fiscal year (same naming convention as dim_date.fiscal_year)"
        data_tests: [not_null]
```

---

## 6. MCP server — `mcp_server/dbt_mcp_server.py`

**Strict rule:** never write to `sys.stdout` in this module (no `print()`); FastMCP uses STDIO for JSON-RPC.

**Tools**

| Tool | Purpose |
|---|---|
| `list_data_lake_files(filter_keyword, include_schema)` | Lake files with the exact `data_lake/...` path to use in SQL, sizes, inferred columns. |
| `list_duckdb_tables(schema_name)` | Schemas, tables, views, columns in `warehouse.duckdb`. |
| `query_duckdb(sql, max_rows)` | One read-only statement across warehouse + lake; ≤ 500 rows; timeout. |
| `create_staging_model_from_lake(lake_file_path, table_name, source_name, materialized, overwrite)` | Registers the file in `sources.yml` (`meta.external_location`), writes `stg_<source>__<table>.sql` with snake_case aliases, runs `dbt parse`. CSV must be UTF-8. |
| `create_dim_date_model(start_date, end_date, fiscal_year_start_month, fiscal_year_naming, materialized, overwrite)` | `dim_date` with fiscal year/quarter/month; `fiscal_year_naming='end'` (default: Oct 2025 → FY2026, Thai government style) or `'start'`. |
| `generate_dbt_schema_tests(model_name, max_categorical_values, dry_run)` | Profiles a built model and merges proposed tests (see Section 0, items 7–8). |
| `get_dbt_metadata(model_name, force_refresh)` | Model metadata, lineage, properties file; auto-`dbt parse` when the manifest is stale. |
| `compile_dbt_model(select)` | Compiled SQL for any selector (`+fact_sales`, `tag:x`, `staging.*`). |
| `run_dbt_models(select, full_refresh)` / `run_dbt_tests(select)` | dbt run / test with structured per-node results; warnings reported separately. |

**Environment variables:** `DBT_PROJECT_DIR`, `DBT_PROFILES_DIR`, `DBT_BIN`, `DUCKDB_PATH`, `DATA_LAKE_DIR` (all default relative to the server file), `DBT_TIMEOUT_SEC` (300), `MCP_QUERY_TIMEOUT_SEC` (60), `MCP_DUCKDB_MEMORY_LIMIT` (`2GB`), `MCP_DUCKDB_THREADS` (4).

**`mcp_server/dbt_mcp_server.py`**

```python
"""Unified dbt + DuckDB MCP server (STDIO transport).

Strict rule: never write to sys.stdout in this module (no print()). FastMCP speaks
JSON-RPC over STDIO, so every diagnostic goes to sys.stderr via `logging`.

Security model
--------------
* `query_duckdb` is a trusted-analyst tool: it can read every table/view in
  warehouse.duckdb and every file under DATA_LAKE_DIR. It is NOT row-level secured;
  RLS lives in the Cube semantic layer (docker/cube_schema/cube.js).
* The file-system boundary is enforced by the DuckDB engine on every connection
  (`allowed_directories` + `enable_external_access = false` + `lock_configuration`).
  If that sandbox cannot be applied, the connection is refused (fail closed).
* SQL is classified by DuckDB's own parser (`extract_statements`), not by regex:
  exactly one SELECT-family or EXPLAIN statement is accepted.
"""

import functools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

import anyio
import duckdb
import yaml
from mcp.server.fastmcp import FastMCP

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("dbt-duckdb-lakehouse")

mcp = FastMCP("dbt-duckdb-lakehouse")

# ------------------------------------------------------------------------------
# Configuration (environment variables override the defaults)
# ------------------------------------------------------------------------------
# Default to the directory that contains this file's parent, NOT the CWD: MCP clients
# may launch the server from "/" or $HOME.
_DEFAULT_PROJECT_DIR = Path(__file__).resolve().parent.parent
DBT_PROJECT_DIR = Path(os.environ.get("DBT_PROJECT_DIR") or _DEFAULT_PROJECT_DIR).resolve()
DBT_PROFILES_DIR = Path(os.environ.get("DBT_PROFILES_DIR") or DBT_PROJECT_DIR).resolve()
_VENV_DBT = Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt")
DBT_BIN = (
    os.environ.get("DBT_BIN")
    or (str(_VENV_DBT) if _VENV_DBT.exists() else None)
    or shutil.which("dbt")
    or "dbt"
)
DUCKDB_PATH = Path(
    os.environ.get("DUCKDB_PATH") or (DBT_PROJECT_DIR / "warehouse.duckdb")
).resolve()
DATA_LAKE_DIR = Path(
    os.environ.get("DATA_LAKE_DIR") or (DBT_PROJECT_DIR / "data_lake")
).resolve()

DBT_TIMEOUT_SEC = int(os.environ.get("DBT_TIMEOUT_SEC", "300"))
QUERY_TIMEOUT_SEC = float(os.environ.get("MCP_QUERY_TIMEOUT_SEC", "60"))
DUCKDB_MEMORY_LIMIT = os.environ.get("MCP_DUCKDB_MEMORY_LIMIT", "2GB")
DUCKDB_THREADS = int(os.environ.get("MCP_DUCKDB_THREADS", "4"))
MAX_ROWS_CAP = 500

# Serializes dbt CLI runs and DuckDB connections *inside this process*. DuckDB file locks
# across processes (DuckDB CLI, DBeaver, a second MCP server) are reported as
# `lock_conflict` instead of being prevented.
_DB_LOCK = threading.Lock()
LOCK_ERROR_MARKER = "Could not set lock on file"
LOCK_HINT = (
    "warehouse.duckdb is locked by another process (DuckDB CLI, DBeaver, Metabase, "
    "a second MCP server, or a dbt command started outside this server). Close it and retry."
)

# DuckDB parses SHOW / DESCRIBE / SUMMARIZE / VALUES / FROM-first queries as SELECT.
# DuckDB 1.x also rewrites read-only info pragmas (PRAGMA version, table_info, show_tables)
# to SELECT; state-changing pragmas stay PRAGMA and are rejected.
ALLOWED_STATEMENT_TYPES = {"SELECT", "EXPLAIN"}

NON_UNIQUE_TYPES = {
    "DOUBLE", "FLOAT", "REAL", "DECIMAL", "NUMERIC", "BOOLEAN", "BLOB",
    "DATE", "TIME", "TIMESTAMP", "TIMESTAMPTZ", "TIMESTAMP WITH TIME ZONE",
    "TIMESTAMP_S", "TIMESTAMP_MS", "TIMESTAMP_NS", "INTERVAL",
}
CATEGORICAL_STRING_TYPES = {"VARCHAR", "TEXT", "STRING", "CHAR", "BPCHAR"}
# `unique` is only proposed for key-like column names; uniqueness of e.g. a date column in a
# small sample is coincidence, not a rule.
KEY_COLUMN_PATTERN = re.compile(r"^(id|.+_(id|key|code))$", re.IGNORECASE)
UNSAFE_LAKE_PATH_CHARS = set("'{}")


# ------------------------------------------------------------------------------
# Generic helpers
# ------------------------------------------------------------------------------
def _json_default(value: Any) -> Any:
    """JSON fallback for values json can't encode (DECIMAL, DATE, TIMESTAMP, UUID, ...).

    DuckDB returns DECIMAL (e.g. SUM of a DECIMAL column) as Decimal. It becomes a JSON number
    when a float holds it exactly, so clients get numbers like they do for DOUBLE columns; a
    value that would lose digits as a float (e.g. DECIMAL(38,2) totals) stays an exact string.
    Everything else is rendered with str().
    """
    if isinstance(value, Decimal):
        if value.is_finite():
            as_float = float(value)
            if Decimal(repr(as_float)) == value:
                return as_float
        return str(value)
    return str(value)


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default)


def _sql_str(value: str) -> str:
    """Render a Python string as a single-quoted SQL literal."""
    return "'" + value.replace("'", "''") + "'"


def _quote_sql_ident(identifier: str) -> str:
    """Safely double-quote a SQL identifier."""
    return '"' + identifier.replace('"', '""') + '"'


def _error_payload(exc: BaseException | str, **extra: Any) -> dict[str, Any]:
    message = str(exc)
    payload: dict[str, Any] = {"success": False, "error": message, **extra}
    if LOCK_ERROR_MARKER in message:
        payload["lock_conflict"] = True
        payload["hint"] = LOCK_HINT
    return payload


def _ensure_project_cwd() -> None:
    """Keep CWD at DBT_PROJECT_DIR: dbt-duckdb views use paths relative to the project."""
    if DBT_PROJECT_DIR.is_dir() and Path.cwd().resolve() != DBT_PROJECT_DIR:
        os.chdir(DBT_PROJECT_DIR)


def _parse_dbt_selectors(select: str) -> tuple[bool, list[str] | str]:
    """Split a dbt selector string into argv tokens and block CLI flag injection."""
    tokens = select.strip().split()
    for tok in tokens:
        if tok.startswith("-"):
            return (
                False,
                f"Invalid selector token '{tok}': CLI flags starting with '-' are not allowed.",
            )
    return True, tokens


def _sanitize_identifier(name: str, prefix: str = "col") -> str:
    """Convert raw file or column names to safe SQL/YAML snake_case identifiers."""
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", name.strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        return f"{prefix}_unnamed"
    if cleaned[0].isdigit():
        cleaned = f"{prefix}_{cleaned}"
    return cleaned


def _test_kind(test: Any) -> str | None:
    """Return the generic test name of a dbt test entry ('unique', 'accepted_values', ...)."""
    if isinstance(test, str):
        return test
    if isinstance(test, dict) and test:
        return next(iter(test))
    return None


# ------------------------------------------------------------------------------
# DuckDB: sandboxed connections and SQL validation
# ------------------------------------------------------------------------------
def _allowed_directories() -> list[str]:
    """Absolute lake dir plus its project-relative form (dbt views use relative paths)."""
    dirs = [DATA_LAKE_DIR.as_posix().rstrip("/") + "/"]
    if DATA_LAKE_DIR.is_relative_to(DBT_PROJECT_DIR):
        rel = DATA_LAKE_DIR.relative_to(DBT_PROJECT_DIR).as_posix()
        if rel not in ("", "."):
            dirs.append(rel.rstrip("/") + "/")
    return dirs


def _connect(db_path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """Open DuckDB (read-only file or in-memory) with the file-system sandbox enforced.

    Fails closed: raises if the sandbox cannot be applied and verified.
    """
    _ensure_project_cwd()
    if DATA_LAKE_DIR == DBT_PROJECT_DIR or DBT_PROJECT_DIR.is_relative_to(DATA_LAKE_DIR):
        raise RuntimeError(
            "DATA_LAKE_DIR must be a dedicated sub-directory, not the project directory "
            "or one of its parents (the sandbox would expose project files)."
        )

    config = {
        "threads": DUCKDB_THREADS,
        "memory_limit": DUCKDB_MEMORY_LIMIT,
    }
    if db_path is not None:
        con = duckdb.connect(str(db_path), read_only=True, config=config)
    else:
        con = duckdb.connect(":memory:", config=config)

    try:
        con.execute("SET enable_progress_bar = false")  # progress output must never reach stdout
        dirs = ", ".join(_sql_str(d) for d in _allowed_directories())
        con.execute(f"SET allowed_directories = [{dirs}]")
        con.execute("SET enable_external_access = false")
        con.execute("SET lock_configuration = true")
        external = con.execute("SELECT current_setting('enable_external_access')").fetchone()
        if not external or str(external[0]).lower() != "false":
            raise RuntimeError("DuckDB sandbox verification failed (external access still enabled).")
    except Exception as exc:
        con.close()
        raise RuntimeError(
            f"Refusing to run: DuckDB file-system sandbox could not be applied "
            f"(duckdb {duckdb.__version__}; >= 1.3.0 required): {exc}"
        ) from exc
    return con


def _validate_readonly_sql(sql: str) -> tuple[bool, str]:
    """Accept exactly one SELECT-family or EXPLAIN statement, using DuckDB's own parser."""
    cleaned = sql.strip()
    if not cleaned:
        return False, "SQL query is empty."
    try:
        # Sandboxed: on DuckDB 1.x some statements (e.g. PRAGMA import_database) read files
        # while being parsed.
        parser = _connect(None)
        try:
            statements = parser.extract_statements(cleaned)
        finally:
            parser.close()
    except duckdb.Error as exc:
        return False, f"SQL parse error: {exc}"
    except RuntimeError as exc:
        return False, str(exc)

    if len(statements) != 1:
        return False, f"Exactly one SQL statement is allowed (found {len(statements)})."

    stmt_type = statements[0].type.name
    if stmt_type not in ALLOWED_STATEMENT_TYPES:
        return (
            False,
            f"Statement type '{stmt_type}' is not allowed in read-only mode. Allowed: SELECT "
            "(including FROM-first, SHOW, DESCRIBE, SUMMARIZE, VALUES) and EXPLAIN.",
        )
    return True, cleaned


def _resolve_lake_file(raw_path: str) -> Path | None:
    """Resolve an existing file strictly inside DATA_LAKE_DIR (symlinks resolved)."""
    cleaned = raw_path.strip()
    if not cleaned or "://" in cleaned or ".." in Path(cleaned).parts:
        return None

    candidate = Path(cleaned)
    search_candidates = (
        [candidate.resolve()]
        if candidate.is_absolute()
        else [(DATA_LAKE_DIR / candidate).resolve(), (DBT_PROJECT_DIR / candidate).resolve()]
    )
    for resolved in search_candidates:
        if resolved.is_relative_to(DATA_LAKE_DIR) and resolved.is_file():
            return resolved
    return None


# ------------------------------------------------------------------------------
# dbt CLI, manifest, run_results
# ------------------------------------------------------------------------------
def _parse_run_results(results_path: Path, include_code: bool = False) -> list[dict[str, Any]]:
    if not results_path.exists():
        return []
    data = json.loads(results_path.read_text(encoding="utf-8"))
    summary = []
    for res in data.get("results", []):
        item = {
            "unique_id": res.get("unique_id"),
            "status": res.get("status"),
            "execution_time_sec": round(res.get("execution_time") or 0, 2),
            "rows_affected": (res.get("adapter_response") or {}).get("rows_affected"),
            "failures": res.get("failures"),
            "message": res.get("message"),
        }
        if include_code:
            item["compiled_code"] = res.get("compiled_code")
        summary.append(item)
    return summary


def _execute_dbt_cli(
    args: list[str],
    timeout: int | None = None,
    collect_results: bool = False,
    include_code: bool = False,
) -> dict[str, Any]:
    """Run dbt without a shell, holding _DB_LOCK.

    run_results.json is deleted first and read back inside the lock, so a failed
    invocation can never report a previous run's results.
    """
    cmd = [
        DBT_BIN,
        *args,
        "--project-dir",
        str(DBT_PROJECT_DIR),
        "--profiles-dir",
        str(DBT_PROFILES_DIR),
    ]
    sub_env = {**os.environ, "DUCKDB_PATH": str(DUCKDB_PATH)}
    results_path = DBT_PROJECT_DIR / "target" / "run_results.json"
    effective_timeout = timeout or DBT_TIMEOUT_SEC

    with _DB_LOCK:
        results_path.unlink(missing_ok=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(DBT_PROJECT_DIR),
                env=sub_env,
                stdin=subprocess.DEVNULL,  # never inherit the MCP JSON-RPC stdin stream
                capture_output=True,       # never leak output onto the MCP stdout stream
                text=True,
                timeout=effective_timeout,
                check=False,
            )
        except FileNotFoundError:
            return {
                "returncode": -1,
                "success": False,
                "error": f"dbt executable not found at '{DBT_BIN}'. Set DBT_BIN in the MCP env config.",
                "node_results": [],
            }
        except subprocess.TimeoutExpired:
            return {
                "returncode": -1,
                "success": False,
                "error": f"dbt command timed out after {effective_timeout} seconds (DBT_TIMEOUT_SEC).",
                "node_results": [],
            }

        out: dict[str, Any] = {
            "returncode": proc.returncode,
            "success": proc.returncode == 0,
            "command": " ".join(cmd),
            "stdout": proc.stdout[-4000:],
            "stderr": proc.stderr[-2000:],
        }
        if LOCK_ERROR_MARKER in proc.stdout or LOCK_ERROR_MARKER in proc.stderr:
            out["lock_conflict"] = True
            out["hint"] = LOCK_HINT
        if collect_results:
            out["node_results"] = _parse_run_results(results_path, include_code=include_code)
        return out


def _is_manifest_stale(manifest_path: Path) -> bool:
    """True if manifest.json is missing or older than any project SQL/YAML file."""
    if not manifest_path.exists():
        return True

    manifest_mtime = manifest_path.stat().st_mtime
    for wp in (DBT_PROJECT_DIR / "dbt_project.yml", DBT_PROFILES_DIR / "profiles.yml"):
        if wp.exists() and wp.stat().st_mtime > manifest_mtime:
            return True

    for subdir in ("models", "macros", "data_tests", "seeds", "snapshots", "analyses"):
        sub_path = DBT_PROJECT_DIR / subdir
        if not sub_path.is_dir():
            continue
        for file_p in sub_path.rglob("*"):
            if (
                file_p.is_file()
                and file_p.suffix.lower() in {".sql", ".yml", ".yaml", ".csv", ".py"}
                and file_p.stat().st_mtime > manifest_mtime
            ):
                return True
    return False


def _load_fresh_manifest(
    force_refresh: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Load target/manifest.json, running 'dbt parse' first if it is missing or stale."""
    manifest_path = DBT_PROJECT_DIR / "target" / "manifest.json"
    if force_refresh or _is_manifest_stale(manifest_path):
        parse_res = _execute_dbt_cli(["parse"])
        if not parse_res["success"]:
            return None, parse_res
    if not manifest_path.exists():
        return None, {"error": f"manifest.json not found at {manifest_path}"}
    return json.loads(manifest_path.read_text(encoding="utf-8")), None


# ------------------------------------------------------------------------------
# YAML property-file helpers
# ------------------------------------------------------------------------------
def _load_yaml_doc(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    return loaded if isinstance(loaded, dict) else {}


def _write_yaml_doc(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, default_flow_style=False),
        encoding="utf-8",
    )


def _find_properties_file(model_name: str, fallback: Path) -> Path:
    """Return the YAML file under models/ that already documents `model_name`.

    Writing a second definition of the same model into another file is a dbt parse error.
    """
    models_dir = DBT_PROJECT_DIR / "models"
    if models_dir.is_dir():
        for yml in sorted([*models_dir.rglob("*.yml"), *models_dir.rglob("*.yaml")]):
            try:
                doc = _load_yaml_doc(yml)
            except yaml.YAMLError:
                continue
            for mdl in doc.get("models") or []:
                if isinstance(mdl, dict) and mdl.get("name") == model_name:
                    return yml
    return fallback


def _upsert_sources_yml(
    sources_path: Path,
    source_name: str,
    table_name: str,
    external_location: str,
    description: str,
    columns: list[dict[str, str]],
) -> None:
    """Merge a table entry into models/staging/sources.yml without touching other entries."""
    doc = _load_yaml_doc(sources_path)
    doc["version"] = 2
    if not isinstance(doc.get("sources"), list):
        doc["sources"] = []

    target_source = next(
        (s for s in doc["sources"] if isinstance(s, dict) and s.get("name") == source_name),
        None,
    )
    if target_source is None:
        target_source = {
            "name": source_name,
            "description": "Raw Parquet and CSV files from data_lake/",
            "tables": [],
        }
        doc["sources"].append(target_source)
    if not isinstance(target_source.get("tables"), list):
        target_source["tables"] = []

    new_table_entry: dict[str, Any] = {
        "name": table_name,
        "description": description,
        "meta": {"external_location": external_location},
        "columns": [
            {"name": col["raw_name"], "description": f"Source type: {col['data_type']}"}
            for col in columns
        ],
    }
    for idx, tbl in enumerate(target_source["tables"]):
        if isinstance(tbl, dict) and tbl.get("name") == table_name:
            target_source["tables"][idx] = new_table_entry
            break
    else:
        target_source["tables"].append(new_table_entry)

    _write_yaml_doc(sources_path, doc)


def _upsert_model_schema_yml(
    schema_yml_path: Path,
    model_name: str,
    default_model_desc: str,
    profiled_columns: list[dict[str, Any]],
    overwrite_descriptions: bool = False,
) -> dict[str, Any]:
    """Merge columns and inferred tests into a model's YAML without losing manual edits.

    * Existing column keys (meta, constraints, description, ...) are kept.
    * Existing tests are kept; an inferred test is added only if no test of the same kind
      (unique / not_null / accepted_values / ...) is already present.
    * Columns that no longer exist in the relation are kept and reported as stale.
    """
    doc = _load_yaml_doc(schema_yml_path)
    doc["version"] = 2
    if not isinstance(doc.get("models"), list):
        doc["models"] = []

    target_model = next(
        (m for m in doc["models"] if isinstance(m, dict) and m.get("name") == model_name),
        None,
    )
    if target_model is None:
        target_model = {"name": model_name, "description": default_model_desc, "columns": []}
        doc["models"].append(target_model)
    elif not target_model.get("description") or overwrite_descriptions:
        target_model["description"] = default_model_desc

    existing_cols: dict[str, dict[str, Any]] = {
        c["name"]: c
        for c in (target_model.get("columns") or [])
        if isinstance(c, dict) and c.get("name")
    }

    merged: list[dict[str, Any]] = []
    added_tests: dict[str, list[Any]] = {}
    profiled_names: set[str] = set()
    for col_info in profiled_columns:
        name = col_info["name"]
        profiled_names.add(name)
        entry = existing_cols.get(name) or {"name": name}

        generated_desc = col_info.get("description") or f"Column ({col_info.get('data_type', 'UNKNOWN')})"
        if overwrite_descriptions or not entry.get("description"):
            entry["description"] = generated_desc

        tests_key = "tests" if ("tests" in entry and "data_tests" not in entry) else "data_tests"
        tests = list(entry.get(tests_key) or [])
        present = {_test_kind(t) for t in tests}
        new_tests = [t for t in col_info.get("inferred_tests", []) if _test_kind(t) not in present]
        if new_tests:
            tests.extend(new_tests)
            added_tests[name] = new_tests
        if tests:
            entry[tests_key] = tests
        merged.append(entry)

    stale = [col for name, col in existing_cols.items() if name not in profiled_names]
    target_model["columns"] = merged + stale
    _write_yaml_doc(schema_yml_path, doc)
    return {"added_tests": added_tests, "stale_columns": [c["name"] for c in stale]}


# ==============================================================================
# 1. dbt modeling, scaffolding, testing & pipeline tools
# ==============================================================================
def create_staging_model_from_lake(
    lake_file_path: str,
    table_name: str = "",
    source_name: str = "data_lake",
    materialized: str = "view",
    overwrite: bool = False,
) -> str:
    """
    Inspect a Parquet or CSV file in data_lake/, register it in models/staging/sources.yml
    with external_location, generate models/staging/stg_<source>__<table>.sql with snake_case
    column aliases, and run 'dbt parse' to validate. CSV files must be UTF-8 encoded.
    """
    resolved_file = _resolve_lake_file(lake_file_path)
    if resolved_file is None:
        return _json({"success": False, "error": f"File '{lake_file_path}' not found inside {DATA_LAKE_DIR}."})

    ext = resolved_file.suffix.lower()
    if ext not in {".parquet", ".csv"}:
        return _json({"success": False, "error": f"Only .parquet and .csv files are supported (received '{ext}')."})

    if resolved_file.is_relative_to(DBT_PROJECT_DIR):
        rel_path_posix = resolved_file.relative_to(DBT_PROJECT_DIR).as_posix()
    else:
        rel_path_posix = resolved_file.as_posix()

    if UNSAFE_LAKE_PATH_CHARS & set(rel_path_posix):
        return _json({
            "success": False,
            "error": "Lake file paths must not contain quotes or curly braces "
                     f"({sorted(UNSAFE_LAKE_PATH_CHARS)}); rename the file.",
        })

    clean_source = _sanitize_identifier(source_name, prefix="src")
    clean_table = _sanitize_identifier(
        table_name if table_name.strip() else resolved_file.stem, prefix="tbl"
    )
    clean_mat = materialized.strip().lower()
    if clean_mat not in {"view", "table", "ephemeral"}:
        clean_mat = "view"

    reader_fn = "read_parquet" if ext == ".parquet" else "read_csv_auto"
    external_location = f"{reader_fn}('{rel_path_posix}')"

    try:
        con = _connect(None)
        try:
            desc_rows = con.execute(
                f"DESCRIBE SELECT * FROM {reader_fn}(?)", [str(resolved_file)]
            ).fetchall()
        finally:
            con.close()
    except Exception as exc:
        return _json({"success": False, "error": f"Failed to inspect schema: {exc}"})

    if not desc_rows:
        return _json({"success": False, "error": "No columns detected in the specified file."})

    columns_meta: list[dict[str, str]] = []
    select_expressions: list[str] = []
    seen_aliases: set[str] = set()
    for raw_col_name, col_type, *_ in desc_rows:
        safe_alias = _sanitize_identifier(str(raw_col_name), prefix="col")
        if safe_alias in seen_aliases:
            suffix = 2
            while f"{safe_alias}_{suffix}" in seen_aliases:
                suffix += 1
            safe_alias = f"{safe_alias}_{suffix}"
        seen_aliases.add(safe_alias)

        columns_meta.append(
            {"raw_name": str(raw_col_name), "alias": safe_alias, "data_type": str(col_type)}
        )
        if str(raw_col_name) == safe_alias:
            select_expressions.append(f"        {safe_alias}")
        else:
            select_expressions.append(f"        {_quote_sql_ident(str(raw_col_name))} as {safe_alias}")

    staging_dir = DBT_PROJECT_DIR / "models" / "staging"
    sources_path = staging_dir / "sources.yml"
    model_path = staging_dir / f"stg_{clean_source}__{clean_table}.sql"

    if model_path.exists() and not overwrite:
        return _json({
            "success": False,
            "error": f"File '{model_path.relative_to(DBT_PROJECT_DIR)}' already exists (set overwrite=True to replace).",
        })

    _upsert_sources_yml(
        sources_path=sources_path,
        source_name=clean_source,
        table_name=clean_table,
        external_location=external_location,
        description=f"Auto-registered from {rel_path_posix}",
        columns=columns_meta,
    )

    select_block = ",\n".join(select_expressions)
    sql_content = (
        f"{{{{\n"
        f"    config(\n"
        f"        materialized='{clean_mat}'\n"
        f"    )\n"
        f"}}}}\n\n"
        f"with source as (\n\n"
        f"    select * from {{{{ source('{clean_source}', '{clean_table}') }}}}\n\n"
        f"),\n\n"
        f"renamed as (\n\n"
        f"    select\n"
        f"{select_block}\n"
        f"    from source\n\n"
        f")\n\n"
        f"select * from renamed\n"
    )
    staging_dir.mkdir(parents=True, exist_ok=True)
    model_path.write_text(sql_content, encoding="utf-8")

    parse_res = _execute_dbt_cli(["parse"])
    return _json({
        "success": True,
        "model_file": str(model_path.relative_to(DBT_PROJECT_DIR)),
        "sources_file": str(sources_path.relative_to(DBT_PROJECT_DIR)),
        "source_reference": f"{{{{ source('{clean_source}', '{clean_table}') }}}}",
        "external_location": external_location,
        "column_count": len(columns_meta),
        "generated_sql": sql_content,
        "dbt_parse_valid": parse_res["success"],
        "dbt_parse_details": None if parse_res["success"] else parse_res,
    })


def create_dim_date_model(
    start_date: str = "2020-01-01",
    end_date: str = "2030-12-31",
    fiscal_year_start_month: int = 10,
    fiscal_year_naming: str = "end",
    materialized: str = "table",
    overwrite: bool = False,
) -> str:
    """
    Generate models/marts/dim_date.sql for Time Intelligence with a configurable Fiscal Year
    and register column docs + data_tests in the marts property YAML.
    - fiscal_year_start_month: 1-12 (default 10 = October)
    - fiscal_year_naming: 'end' (default; FY named after the calendar year it ends in, e.g.
      Oct 2025 -> FY2026, Thai government / US federal style) or 'start' (Oct 2025 -> FY2025).
    """
    try:
        parsed_start = date.fromisoformat(start_date.strip())
        parsed_end = date.fromisoformat(end_date.strip())
    except ValueError as exc:
        return _json({"success": False, "error": f"Invalid ISO date (expected YYYY-MM-DD): {exc}"})

    if parsed_start > parsed_end:
        return _json({
            "success": False,
            "error": f"start_date ({parsed_start}) cannot be later than end_date ({parsed_end}).",
        })

    fy_month = int(fiscal_year_start_month)
    if not 1 <= fy_month <= 12:
        return _json({"success": False, "error": "fiscal_year_start_month must be between 1 and 12."})

    naming = fiscal_year_naming.strip().lower()
    if naming not in {"end", "start"}:
        return _json({"success": False, "error": "fiscal_year_naming must be 'end' or 'start'."})

    clean_mat = materialized.strip().lower()
    if clean_mat not in {"table", "view"}:
        clean_mat = "table"

    marts_dir = DBT_PROJECT_DIR / "models" / "marts"
    model_path = marts_dir / "dim_date.sql"
    schema_yml_path = _find_properties_file("dim_date", marts_dir / "schema.yml")

    if model_path.exists() and not overwrite:
        return _json({
            "success": False,
            "error": f"File '{model_path.relative_to(DBT_PROJECT_DIR)}' already exists (set overwrite=True to replace).",
        })

    start_iso = parsed_start.isoformat()
    end_iso = parsed_end.isoformat()

    # Year offsets for months on/after vs. before the fiscal start month.
    on_or_after_offset = 1 if naming == "end" else 0
    before_offset = 0 if naming == "end" else -1
    if fy_month == 1:
        fiscal_year_expr = "extract(year from date_day)::integer"
    else:
        fiscal_year_expr = (
            f"case\n"
            f"            when extract(month from date_day) >= {fy_month}\n"
            f"                then extract(year from date_day)::integer + ({on_or_after_offset})\n"
            f"            else extract(year from date_day)::integer + ({before_offset})\n"
            f"        end"
        )

    sql_content = (
        f"{{{{\n"
        f"    config(\n"
        f"        materialized='{clean_mat}'\n"
        f"    )\n"
        f"}}}}\n\n"
        f"with date_spine as (\n\n"
        f"    select\n"
        f"        unnest(\n"
        f"            generate_series(\n"
        f"                cast('{start_iso}' as date),\n"
        f"                cast('{end_iso}' as date),\n"
        f"                interval '1 day'\n"
        f"            )\n"
        f"        )::date as date_day\n\n"
        f"),\n\n"
        f"base_dates as (\n\n"
        f"    select\n"
        f"        cast(strftime(date_day, '%Y%m%d') as integer) as date_key,\n"
        f"        date_day,\n"
        f"        extract(year from date_day)::integer as calendar_year,\n"
        f"        extract(quarter from date_day)::integer as calendar_quarter,\n"
        f"        extract(month from date_day)::integer as month_number,\n"
        f"        strftime(date_day, '%B') as month_name,\n"
        f"        strftime(date_day, '%b') as month_short_name,\n"
        f"        strftime(date_day, '%Y-%m') as year_month,\n"
        f"        extract(day from date_day)::integer as day_of_month,\n"
        f"        extract(isodow from date_day)::integer as day_of_week,\n"
        f"        strftime(date_day, '%A') as day_name,\n"
        f"        strftime(date_day, '%a') as day_short_name,\n"
        f"        extract(isodow from date_day) in (6, 7) as is_weekend,\n"
        f"        {fiscal_year_expr} as fiscal_year,\n"
        f"        (((extract(month from date_day)::integer - {fy_month} + 12) % 12) + 1)::integer as fiscal_month_number,\n"
        f"        (floor(((extract(month from date_day)::integer - {fy_month} + 12) % 12) / 3.0) + 1)::integer as fiscal_quarter\n"
        f"    from date_spine\n\n"
        f"),\n\n"
        f"final as (\n\n"
        f"    select\n"
        f"        date_key,\n"
        f"        date_day,\n"
        f"        calendar_year,\n"
        f"        calendar_quarter,\n"
        f"        'Q' || calendar_quarter::varchar as calendar_quarter_name,\n"
        f"        month_number,\n"
        f"        month_name,\n"
        f"        month_short_name,\n"
        f"        year_month,\n"
        f"        day_of_month,\n"
        f"        day_of_week,\n"
        f"        day_name,\n"
        f"        day_short_name,\n"
        f"        is_weekend,\n"
        f"        fiscal_year,\n"
        f"        'FY' || fiscal_year::varchar as fiscal_year_label,\n"
        f"        fiscal_quarter,\n"
        f"        'FY' || fiscal_year::varchar || '-Q' || fiscal_quarter::varchar as fiscal_quarter_label,\n"
        f"        fiscal_month_number,\n"
        f"        'FY' || fiscal_year::varchar || '-M' || lpad(fiscal_month_number::varchar, 2, '0') as fiscal_year_month\n"
        f"    from base_dates\n\n"
        f")\n\n"
        f"select * from final\n"
    )
    marts_dir.mkdir(parents=True, exist_ok=True)
    model_path.write_text(sql_content, encoding="utf-8")

    if fy_month == 1:
        fy_desc = "Fiscal year integer (identical to calendar year; fiscal year starts in January)"
    elif naming == "end":
        fy_desc = (
            f"Fiscal year integer, named after the year it ends in (starts in month {fy_month}; "
            f"months >= {fy_month} map to calendar_year + 1)"
        )
    else:
        fy_desc = (
            f"Fiscal year integer, named after the year it starts in (starts in month {fy_month}; "
            f"months < {fy_month} map to calendar_year - 1)"
        )
    quarter_test = {"accepted_values": {"values": [1, 2, 3, 4], "quote": False}}

    def col(name: str, dtype: str, desc: str, tests: list[Any] | None = None) -> dict[str, Any]:
        return {"name": name, "data_type": dtype, "description": desc,
                "inferred_tests": tests if tests is not None else ["not_null"]}

    dim_date_columns = [
        col("date_key", "INTEGER", "Surrogate key in YYYYMMDD integer format", ["unique", "not_null"]),
        col("date_day", "DATE", "Calendar date (grain: 1 row per day)", ["unique", "not_null"]),
        col("calendar_year", "INTEGER", "Calendar year (e.g., 2026)"),
        col("calendar_quarter", "INTEGER", "Calendar quarter (1 to 4)", ["not_null", quarter_test]),
        col("calendar_quarter_name", "VARCHAR", "Calendar quarter label (Q1 to Q4)"),
        col("month_number", "INTEGER", "Calendar month number (1 to 12)"),
        col("month_name", "VARCHAR", "Full English month name"),
        col("month_short_name", "VARCHAR", "Abbreviated month name (Jan, Feb, ...)"),
        col("year_month", "VARCHAR", "Year-Month string (YYYY-MM)"),
        col("day_of_month", "INTEGER", "Day of month (1 to 31)"),
        col("day_of_week", "INTEGER", "ISO day of week (1=Monday to 7=Sunday)"),
        col("day_name", "VARCHAR", "Full day name (Monday to Sunday)"),
        col("day_short_name", "VARCHAR", "Abbreviated day name (Mon to Sun)"),
        col("is_weekend", "BOOLEAN", "True if Saturday or Sunday"),
        col("fiscal_year", "INTEGER", fy_desc),
        col("fiscal_year_label", "VARCHAR", "Fiscal year label (e.g., FY2026)"),
        col("fiscal_quarter", "INTEGER", f"Fiscal quarter number (1 to 4, Q1 starts in month {fy_month})",
            ["not_null", quarter_test]),
        col("fiscal_quarter_label", "VARCHAR", "Fiscal year and quarter label (e.g., FY2026-Q1)"),
        col("fiscal_month_number", "INTEGER", f"Fiscal month sequence (1 to 12, where 1 = month {fy_month})"),
        col("fiscal_year_month", "VARCHAR", "Fiscal year and month label (e.g., FY2026-M01)"),
    ]

    merge_info = _upsert_model_schema_yml(
        schema_yml_path=schema_yml_path,
        model_name="dim_date",
        default_model_desc=(
            f"Date dimension ({start_iso} to {end_iso}); fiscal year starts in month {fy_month}, "
            f"named by its {naming} year."
        ),
        profiled_columns=dim_date_columns,
        overwrite_descriptions=True,  # the tool owns dim_date's generated docs
    )

    parse_res = _execute_dbt_cli(["parse"])
    return _json({
        "success": True,
        "model_file": str(model_path.relative_to(DBT_PROJECT_DIR)),
        "schema_yml_file": str(schema_yml_path.relative_to(DBT_PROJECT_DIR)),
        "date_range": {
            "start_date": start_iso,
            "end_date": end_iso,
            "total_days": (parsed_end - parsed_start).days + 1,
        },
        "fiscal_year_start_month": fy_month,
        "fiscal_year_naming": naming,
        "stale_columns": merge_info["stale_columns"],
        "dbt_parse_valid": parse_res["success"],
        "generated_sql": sql_content,
        "dbt_parse_details": None if parse_res["success"] else parse_res,
    })


def generate_dbt_schema_tests(
    model_name: str,
    max_categorical_values: int = 15,
    dry_run: bool = False,
) -> str:
    """
    Profile a built dbt model in DuckDB and propose data_tests:
    - unique: only key-like columns (id, *_id, *_key, *_code) with no nulls/duplicates
    - not_null: columns with no nulls
    - accepted_values: low-cardinality text columns, emitted with severity 'warn'
    Merges into the YAML file that already documents the model (manual tests/meta kept).
    dry_run=True returns the proposal without writing. The model must be built first.
    """
    manifest, parse_err = _load_fresh_manifest()
    if manifest is None:
        return _json({"success": False, "error": "Failed to parse dbt manifest.", "details": parse_err})

    target_node = next(
        (
            n for n in manifest.get("nodes", {}).values()
            if n.get("resource_type") == "model" and n.get("name") == model_name.strip()
        ),
        None,
    )
    if target_node is None:
        return _json({
            "success": False,
            "error": f"Model '{model_name}' not found in dbt manifest. Check names via get_dbt_metadata.",
        })

    if not DUCKDB_PATH.exists():
        return _json({"success": False, "error": f"DuckDB file not found at '{DUCKDB_PATH}'. Run run_dbt_models first."})

    db_schema = target_node.get("schema", "main")
    db_relation = target_node.get("alias") or target_node.get("name")
    model_file_path = (DBT_PROJECT_DIR / target_node.get("original_file_path", "")).resolve()
    schema_yml_path = _find_properties_file(model_name.strip(), model_file_path.parent / "schema.yml")
    safe_cat_limit = max(2, min(int(max_categorical_values), 50))
    qualified_table = f"{_quote_sql_ident(db_schema)}.{_quote_sql_ident(db_relation)}"

    try:
        with _DB_LOCK:
            con = _connect(DUCKDB_PATH)
            try:
                col_rows = con.execute(
                    """
                    SELECT column_name, data_type
                    FROM information_schema.columns
                    WHERE LOWER(table_schema) = LOWER(?)
                      AND LOWER(table_name) = LOWER(?)
                    ORDER BY ordinal_position
                    """,
                    [db_schema, db_relation],
                ).fetchall()
                if not col_rows:
                    return _json({
                        "success": False,
                        "error": f"Relation '{db_schema}.{db_relation}' not found in DuckDB. "
                                 f"Run run_dbt_models(select='{model_name}') first.",
                    })

                agg_exprs = ["COUNT(*) AS __total_rows"]
                for idx, (col_name, _) in enumerate(col_rows):
                    q_col = _quote_sql_ident(col_name)
                    agg_exprs.append(f"COUNT({q_col}) AS __non_null_{idx}")
                    agg_exprs.append(f"COUNT(DISTINCT {q_col}) AS __distinct_{idx}")
                stats_row = con.execute(f"SELECT {', '.join(agg_exprs)} FROM {qualified_table}").fetchone()

                total_rows = int(stats_row[0]) if stats_row else 0
                profiled_columns: list[dict[str, Any]] = []
                for idx, (col_name, data_type) in enumerate(col_rows):
                    non_null_count = int(stats_row[1 + idx * 2])
                    distinct_count = int(stats_row[2 + idx * 2])
                    null_count = total_rows - non_null_count
                    base_type = data_type.split("(")[0].strip().upper()
                    inferred: list[Any] = []

                    if (
                        total_rows > 1
                        and null_count == 0
                        and distinct_count == total_rows
                        and base_type not in NON_UNIQUE_TYPES
                        and KEY_COLUMN_PATTERN.match(col_name)
                    ):
                        inferred.append("unique")

                    if total_rows > 0 and null_count == 0:
                        inferred.append("not_null")

                    if (
                        base_type in CATEGORICAL_STRING_TYPES
                        and 1 <= distinct_count <= safe_cat_limit
                        and total_rows > distinct_count
                        and not KEY_COLUMN_PATTERN.match(col_name)
                    ):
                        q_col = _quote_sql_ident(col_name)
                        values = [
                            str(r[0])
                            for r in con.execute(
                                f"SELECT DISTINCT {q_col} FROM {qualified_table} "
                                f"WHERE {q_col} IS NOT NULL ORDER BY 1 LIMIT {safe_cat_limit}"
                            ).fetchall()
                        ]
                        # dbt does not escape quotes inside accepted_values
                        if values and not any("'" in v for v in values):
                            inferred.append({
                                "accepted_values": {
                                    "values": values,
                                    "config": {"severity": "warn"},
                                }
                            })

                    profiled_columns.append({
                        "name": col_name,
                        "data_type": data_type,
                        "total_rows": total_rows,
                        "null_count": null_count,
                        "distinct_count": distinct_count,
                        "inferred_tests": inferred,
                    })
            finally:
                con.close()
    except Exception as exc:
        return _json(_error_payload(f"DuckDB profiling error: {exc}"))

    if dry_run:
        return _json({
            "success": True,
            "dry_run": True,
            "model_name": model_name,
            "target_yaml_file": str(schema_yml_path.relative_to(DBT_PROJECT_DIR)),
            "total_rows_profiled": total_rows,
            "column_profiling_stats": profiled_columns,
        })

    merge_info = _upsert_model_schema_yml(
        schema_yml_path=schema_yml_path,
        model_name=model_name.strip(),
        default_model_desc=target_node.get("description") or f"Auto-profiled dbt model: {model_name}",
        profiled_columns=profiled_columns,
    )
    parse_res = _execute_dbt_cli(["parse"])

    return _json({
        "success": parse_res["success"],
        "model_name": model_name,
        "relation_profiled": f"{db_schema}.{db_relation}",
        "total_rows_profiled": total_rows,
        "schema_yml_file": str(schema_yml_path.relative_to(DBT_PROJECT_DIR)),
        "added_tests": merge_info["added_tests"],
        "stale_columns": merge_info["stale_columns"],
        "dbt_parse_valid": parse_res["success"],
        "dbt_parse_details": None if parse_res["success"] else parse_res,
        "column_profiling_stats": profiled_columns,
    })


def get_dbt_metadata(model_name: str = "", force_refresh: bool = False) -> str:
    """
    Read dbt model metadata (schema, materialization, descriptions, columns, lineage)
    from target/manifest.json. Automatically runs 'dbt parse' if the manifest is missing or stale.
    """
    manifest, parse_err = _load_fresh_manifest(force_refresh=force_refresh)
    if manifest is None:
        return _json({"success": False, "error": "Failed to parse dbt manifest.", "details": parse_err})

    models_info = []
    for unique_id, node in manifest.get("nodes", {}).items():
        if node.get("resource_type") != "model":
            continue
        name = node.get("name", "")
        if model_name and model_name.lower() not in name.lower():
            continue
        models_info.append({
            "name": name,
            "unique_id": unique_id,
            "schema": node.get("schema"),
            "materialized": node.get("config", {}).get("materialized"),
            "description": node.get("description", ""),
            "file_path": node.get("original_file_path"),
            "properties_file": node.get("patch_path"),
            "depends_on": node.get("depends_on", {}).get("nodes", []),
            "columns": {
                col_name: {
                    "description": col_meta.get("description", ""),
                    "data_type": col_meta.get("data_type", ""),
                }
                for col_name, col_meta in node.get("columns", {}).items()
            },
        })
    return _json({"success": True, "total_models": len(models_info), "models": models_info})


def compile_dbt_model(select: str) -> str:
    """
    Run 'dbt compile' for any valid dbt selector (e.g., 'dim_date', '+fact_sales', 'staging.*')
    and return the exact compiled SQL per node (from run_results.json / target/compiled/).
    """
    ok, parsed = _parse_dbt_selectors(select)
    if not ok or not parsed:
        return _json({"success": False, "error": parsed if not ok else "select cannot be empty."})

    cli_res = _execute_dbt_cli(
        ["compile", "--select", *parsed], collect_results=True, include_code=True
    )
    if not cli_res["success"]:
        return _json(cli_res)

    manifest_path = DBT_PROJECT_DIR / "target" / "manifest.json"
    manifest_nodes = (
        json.loads(manifest_path.read_text(encoding="utf-8")).get("nodes", {})
        if manifest_path.exists()
        else {}
    )
    compiled_sql: dict[str, str] = {}
    for res in cli_res["node_results"]:
        uid = res.get("unique_id") or ""
        if res.get("compiled_code"):
            compiled_sql[uid] = res["compiled_code"]
            continue
        c_path = manifest_nodes.get(uid, {}).get("compiled_path")
        if c_path and (DBT_PROJECT_DIR / c_path).exists():
            compiled_sql[uid] = (DBT_PROJECT_DIR / c_path).read_text(encoding="utf-8")

    return _json({"success": True, "compiled_count": len(compiled_sql), "compiled_sql": compiled_sql})


def run_dbt_models(select: str = "", full_refresh: bool = False) -> str:
    """
    Execute 'dbt run' to build or update models in DuckDB.
    - select: optional dbt selector(s), e.g., 'dim_date', '+fact_sales', 'staging.*'
    - full_refresh: pass --full-refresh for incremental models
    """
    args = ["run"]
    if select.strip():
        ok, parsed = _parse_dbt_selectors(select)
        if not ok:
            return _json({"success": False, "error": parsed})
        args.extend(["--select", *parsed])
    if full_refresh:
        args.append("--full-refresh")

    cli_res = _execute_dbt_cli(args, collect_results=True)
    output: dict[str, Any] = {
        "success": cli_res["success"],
        "command": cli_res.get("command"),
        "node_results": cli_res.get("node_results", []),
    }
    for key in ("lock_conflict", "hint"):
        if key in cli_res:
            output[key] = cli_res[key]
    if not cli_res["success"]:
        output["logs"] = cli_res.get("stdout") or cli_res.get("stderr") or cli_res.get("error")
    return _json(output)


def run_dbt_tests(select: str = "") -> str:
    """
    Execute 'dbt test'. 'fail'/'error' results count as failures; 'warn' results
    (e.g. auto-generated accepted_values) are reported separately and do not fail the run.
    """
    args = ["test"]
    if select.strip():
        ok, parsed = _parse_dbt_selectors(select)
        if not ok:
            return _json({"success": False, "error": parsed})
        args.extend(["--select", *parsed])

    cli_res = _execute_dbt_cli(args, collect_results=True)
    results = cli_res.get("node_results", [])
    failed = [r for r in results if r["status"] in {"fail", "error"}]
    warned = [r for r in results if r["status"] == "warn"]

    output: dict[str, Any] = {
        "success": cli_res["success"] and not failed,
        "total_tests": len(results),
        "failed_count": len(failed),
        "warn_count": len(warned),
        "failed_details": failed,
        "warn_details": warned,
        "all_results": results,
    }
    for key in ("lock_conflict", "hint"):
        if key in cli_res:
            output[key] = cli_res[key]
    if not cli_res["success"] and not failed:
        output["logs"] = cli_res.get("stdout") or cli_res.get("stderr") or cli_res.get("error")
    return _json(output)


# ==============================================================================
# 2. DuckDB & data lake discovery / read-only analytics tools
# ==============================================================================
def list_duckdb_tables(schema_name: str = "") -> str:
    """List all schemas, tables, views, and columns inside warehouse.duckdb."""
    if not DUCKDB_PATH.exists():
        return _json({
            "success": True,
            "warning": f"DuckDB file not yet created at '{DUCKDB_PATH}'. "
                       "Use list_data_lake_files to inspect data_lake/ or run_dbt_models first.",
            "tables": [],
        })

    sql = """
        SELECT t.table_schema, t.table_name, t.table_type,
               c.column_name, c.data_type, c.ordinal_position
        FROM information_schema.tables t
        LEFT JOIN information_schema.columns c
          ON t.table_schema = c.table_schema AND t.table_name = c.table_name
        WHERE t.table_schema NOT IN ('information_schema', 'pg_catalog')
    """
    params: list[Any] = []
    if schema_name.strip():
        sql += " AND LOWER(t.table_schema) = LOWER(?)"
        params.append(schema_name.strip())
    sql += " ORDER BY t.table_schema, t.table_name, c.ordinal_position"

    try:
        with _DB_LOCK:
            con = _connect(DUCKDB_PATH)
            try:
                rows = con.execute(sql, params).fetchall()
            finally:
                con.close()
    except Exception as exc:
        return _json(_error_payload(f"Failed to inspect DuckDB catalog: {exc}"))

    tables_map: dict[str, dict[str, Any]] = {}
    for t_schema, t_name, t_type, col_name, data_type, _ in rows:
        entry = tables_map.setdefault(
            f"{t_schema}.{t_name}",
            {"schema": t_schema, "table": t_name, "type": t_type, "columns": []},
        )
        if col_name:
            entry["columns"].append({"name": col_name, "type": data_type})

    return _json({
        "success": True,
        "duckdb_path": str(DUCKDB_PATH),
        "total_tables": len(tables_map),
        "tables": list(tables_map.values()),
    })


def list_data_lake_files(filter_keyword: str = "", include_schema: bool = True) -> str:
    """
    Scan Parquet and CSV files under data_lake/, returning project-relative query paths
    (use these exact 'data_lake/...' paths in SQL), file sizes, and inferred column schemas.
    """
    if not DATA_LAKE_DIR.exists():
        return _json({
            "success": True,
            "data_lake_dir": str(DATA_LAKE_DIR),
            "total_files": 0,
            "message": "data_lake/ directory does not exist yet.",
        })

    matched_files = sorted(
        p for p in DATA_LAKE_DIR.rglob("*")
        if p.is_file()
        and p.suffix.lower() in {".parquet", ".csv"}
        and (not filter_keyword or filter_keyword.lower() in p.name.lower())
    )

    files_info = []
    con = _connect(None) if include_schema else None
    try:
        for file_path in matched_files:
            ext = file_path.suffix.lower()
            if file_path.is_relative_to(DBT_PROJECT_DIR):
                query_path = file_path.relative_to(DBT_PROJECT_DIR).as_posix()
            else:
                query_path = file_path.as_posix()
            entry: dict[str, Any] = {
                "file_name": file_path.name,
                "format": ext.lstrip("."),
                "query_path": query_path,
                "size_kb": round(file_path.stat().st_size / 1024, 2),
            }
            if con is not None:
                try:
                    reader_fn = "read_parquet" if ext == ".parquet" else "read_csv_auto"
                    desc_rows = con.execute(
                        f"DESCRIBE SELECT * FROM {reader_fn}(?)", [str(file_path)]
                    ).fetchall()
                    entry["columns"] = [{"name": r[0], "type": r[1]} for r in desc_rows]
                except Exception as schema_err:
                    entry["schema_error"] = str(schema_err)
            files_info.append(entry)
    finally:
        if con is not None:
            con.close()

    return _json({
        "success": True,
        "data_lake_dir": str(DATA_LAKE_DIR),
        "total_files": len(files_info),
        "files": files_info,
    })


def query_duckdb(sql: str, max_rows: int = 100) -> str:
    """
    Execute ONE read-only SQL statement across warehouse.duckdb tables/views and
    Parquet/CSV files in data_lake/ (reference files as 'data_lake/<file>').
    Allowed: SELECT (incl. WITH, FROM-first, SHOW, DESCRIBE, SUMMARIZE, VALUES) and EXPLAIN.
    - max_rows: rows returned (default 100, capped at 500). Queries are cancelled after
      MCP_QUERY_TIMEOUT_SEC seconds.
    """
    is_valid, result_or_err = _validate_readonly_sql(sql)
    if not is_valid:
        return _json({"success": False, "error": result_or_err})

    cleaned_sql = result_or_err
    safe_limit = max(1, min(int(max_rows), MAX_ROWS_CAP))
    timed_out = threading.Event()

    try:
        with _DB_LOCK:
            use_file = DUCKDB_PATH.exists()
            con = _connect(DUCKDB_PATH if use_file else None)
            connection_mode = (
                f"file:{DUCKDB_PATH} (read-only)" if use_file
                else "in-memory (warehouse.duckdb not yet created)"
            )

            def _cancel() -> None:
                timed_out.set()
                con.interrupt()

            timer = threading.Timer(QUERY_TIMEOUT_SEC, _cancel)
            timer.daemon = True
            timer.start()
            try:
                rel = con.execute(cleaned_sql)
                columns = [d[0] for d in rel.description] if rel.description else []
                fetched = rel.fetchmany(safe_limit + 1)
            finally:
                timer.cancel()
                con.close()
    except Exception as exc:
        if timed_out.is_set():
            return _json({
                "success": False,
                "timed_out": True,
                "error": f"Query cancelled after {QUERY_TIMEOUT_SEC:g}s (MCP_QUERY_TIMEOUT_SEC).",
                "sql_executed": cleaned_sql,
            })
        return _json(_error_payload(exc, sql_executed=cleaned_sql))

    records = [dict(zip(columns, row)) for row in fetched[:safe_limit]]
    return _json({
        "success": True,
        "connection_mode": connection_mode,
        "row_count": len(records),
        "truncated": len(fetched) > safe_limit,
        "max_rows_applied": safe_limit,
        "columns": columns,
        "rows": records,
    })


# ==============================================================================
# Tool registration: sync implementations run in worker threads so a long dbt run
# never blocks the MCP event loop (pings, cancellations, other clients' requests).
# The plain functions above stay importable for tests.
# ==============================================================================
def _register_tool(fn: Callable[..., str]) -> None:
    @functools.wraps(fn)
    async def _async_tool(*args: Any, **kwargs: Any) -> str:
        return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))

    mcp.tool()(_async_tool)


for _tool_fn in (
    create_staging_model_from_lake,
    create_dim_date_model,
    generate_dbt_schema_tests,
    get_dbt_metadata,
    compile_dbt_model,
    run_dbt_models,
    run_dbt_tests,
    list_duckdb_tables,
    list_data_lake_files,
    query_duckdb,
):
    _register_tool(_tool_fn)


def main() -> None:
    if not (DBT_PROJECT_DIR / "dbt_project.yml").is_file():
        logger.error(
            "dbt_project.yml not found in DBT_PROJECT_DIR=%s. Set DBT_PROJECT_DIR in the MCP config.",
            DBT_PROJECT_DIR,
        )
        sys.exit(2)
    _ensure_project_cwd()
    logger.info(
        "Starting MCP server: project=%s duckdb=%s lake=%s dbt=%s duckdb-lib=%s",
        DBT_PROJECT_DIR, DUCKDB_PATH, DATA_LAKE_DIR, DBT_BIN, duckdb.__version__,
    )
    mcp.run()


if __name__ == "__main__":
    main()
```

---

## 7. Optional enterprise stack (PostgreSQL + Cube Core + Metabase)

> **Status: tested live** on 2026-11-24 (Docker 29.9.3, macOS) from empty volumes, in both dev mode and production mode (`CUBEJS_DEV_MODE=false`). Image tags were the newest available that day. After any change to `cube.js`, the Cube model or the image tags, re-run `node docker/cube_rls_unit_check.js` and `scripts/check_enterprise_stack.py`.

**Data and access flow**

1. `dbt build` creates the marts in DuckDB.
2. `scripts/publish_marts_to_postgres.py` copies every `marts` table to Postgres `warehouse.marts` (needs network access once to install DuckDB's `postgres` extension; close other writers of `warehouse.duckdb` first).
3. Cube reads `warehouse.marts` and enforces RLS in `cube.js`. A single-node Cube Store container (`cubestore`, not published to the host) provides its cache and query queue.
4. Metabase connects to **Cube's SQL API** (Add database → PostgreSQL; host `cube`, port `15432`, database `db`, a user and password from `CUBE_SQL_USERS`, SSL off) so that dashboards inherit RLS. Add one Metabase database connection per security context you need (e.g. `admin`, `rep01`). Connecting Metabase directly to Postgres bypasses RLS; if you do that, limit access with Metabase's own permissions.

**Row-level security.** `role: admin` sees everything. Any other security context must carry `rep_id`; queries touching `Sales`, `SalesTargets` or `SalesReps` are filtered to that rep. REST/GraphQL take the context from the JWT signed with `CUBEJS_API_SECRET`; the SQL API maps each SQL user to a context via `CUBE_SQL_USERS`. A query without a valid context is refused (403 for a missing or invalid token when dev mode is off; `Access denied` from `cube.js` otherwise). In the Developer Playground, add the security context `{"role": "admin"}` (or a `rep_id`) before running queries.

`queryRewrite` adds the filter whenever a query touches one of the protected cubes, whether the member arrives as a string (`Sales.rep_id`) or, from the SQL API, as a member-expression object (`count(*)`, `upper(...)`, subqueries). Any member-expression object or subquery join that mentions a protected cube gets the filter, so an unfamiliar query shape is over-filtered or fails; it never skips the filter.

**Setup**

```bash
cp docker/.env.example docker/.env      # then change every secret
docker compose -f docker/docker-compose.yml up -d
uv run python scripts/publish_marts_to_postgres.py
node docker/cube_rls_unit_check.js                  # optional: offline RLS unit checks (needs Node)
uv run python scripts/check_enterprise_stack.py     # expect "ALL CHECKS PASSED"
```

Re-run `publish_marts_to_postgres.py` after every `dbt build` you want dashboards to see (it drops and recreates each table). The first `up` downloads about 4.3 GB of images.

`CUBEJS_DEV_MODE=true` (the `.env.example` default) is for the local demo: Developer Playground on `127.0.0.1:4000` and stack traces in API errors. Set it to `false` for anything shared; the bundled Cube Store works in both modes. Stop the stack with `docker compose -f docker/docker-compose.yml down` (add `-v` to delete the data volumes).

### docker/docker-compose.yml

**`docker/docker-compose.yml`**

```yaml
name: agentic-analytics

# Secrets come from docker/.env (copy .env.example). Ports bind to 127.0.0.1 only.
# Data path: dbt builds marts in DuckDB -> scripts/publish_marts_to_postgres.py -> Postgres
# -> Cube (semantic layer + RLS) -> Metabase (connect it to Cube's SQL API to inherit RLS).

services:
  postgres:
    image: postgres:16.16-alpine
    environment:
      POSTGRES_USER: ${POSTGRES_USER:?set POSTGRES_USER in docker/.env}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD in docker/.env}
      POSTGRES_DB: warehouse
    ports:
      - "127.0.0.1:5432:5432"
    volumes:
      - pg_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U \"$${POSTGRES_USER}\" -d warehouse"]
      interval: 5s
      timeout: 5s
      retries: 10

  # Idempotent: creates Metabase's application database on every `up` if it is missing
  # (an /docker-entrypoint-initdb.d script would only run on a brand-new volume).
  db-init:
    image: postgres:16.16-alpine
    depends_on:
      postgres:
        condition: service_healthy
    environment:
      PGHOST: postgres
      PGUSER: ${POSTGRES_USER}
      PGPASSWORD: ${POSTGRES_PASSWORD}
      PGDATABASE: warehouse
    entrypoint: ["sh", "-c"]
    command:
      - >-
        psql -v ON_ERROR_STOP=1 -tAc "SELECT 1 FROM pg_database WHERE datname = 'metabase_app'" | grep -q 1
        || psql -v ON_ERROR_STOP=1 -c "CREATE DATABASE metabase_app"
    restart: "no"

  cube:
    image: cubejs/cube:v1.8.32
    ports:
      - "127.0.0.1:4000:4000"     # REST / GraphQL / Playground (dev mode)
      - "127.0.0.1:15432:15432"   # Postgres-compatible SQL API
    environment:
      CUBEJS_DEV_MODE: ${CUBEJS_DEV_MODE:-true}
      CUBEJS_DB_TYPE: postgres
      CUBEJS_DB_HOST: postgres
      CUBEJS_DB_PORT: "5432"
      CUBEJS_DB_NAME: warehouse
      CUBEJS_DB_USER: ${POSTGRES_USER}
      CUBEJS_DB_PASS: ${POSTGRES_PASSWORD}
      CUBEJS_API_SECRET: ${CUBEJS_API_SECRET:?set CUBEJS_API_SECRET in docker/.env}
      CUBEJS_PG_SQL_PORT: "15432"  # the SQL API is only enabled when this is set
      CUBE_SQL_USERS: ${CUBE_SQL_USERS:?set CUBE_SQL_USERS in docker/.env}
      # Cache and query queue. Required when CUBEJS_DEV_MODE=false; also keeps dev mode from
      # starting an embedded Cube Store that writes into ./cube_schema/.cubestore.
      CUBEJS_CUBESTORE_HOST: cubestore
    volumes:
      - ./cube_schema:/cube/conf
    depends_on:
      postgres:
        condition: service_healthy
      cubestore:
        condition: service_started

  # Single-node Cube Store (cache + queue). Internal only: no ports published to the host.
  cubestore:
    image: cubejs/cubestore:v1.8.32
    environment:
      CUBESTORE_REMOTE_DIR: /cube/data
    volumes:
      - cube_store:/cube/data

  metabase:
    image: metabase/metabase:v0.65.6.3
    ports:
      - "127.0.0.1:3000:3000"
    environment:
      MB_DB_TYPE: postgres
      MB_DB_DBNAME: metabase_app
      MB_DB_PORT: "5432"
      MB_DB_USER: ${POSTGRES_USER}
      MB_DB_PASS: ${POSTGRES_PASSWORD}
      MB_DB_HOST: postgres
    depends_on:
      db-init:
        condition: service_completed_successfully

volumes:
  pg_data:
  cube_store:
```

### docker/.env.example

**`docker/.env.example`**

```bash
# Copy to docker/.env and change every value. docker/.env is git-ignored.
POSTGRES_USER=analytics_admin
POSTGRES_PASSWORD=change-me-postgres

# Signs Cube REST/GraphQL JWTs. Use a long random string (e.g. `openssl rand -hex 32`).
CUBEJS_API_SECRET=change-me-long-random-secret

# true = local demo: Developer Playground on :4000 and error stack traces in API responses.
# false = production behaviour (every REST request needs a valid JWT). Both modes use the
# bundled cubestore service, so switching needs no other change.
CUBEJS_DEV_MODE=true

# Cube SQL API users (Postgres protocol on 127.0.0.1:15432) and their row-level security context.
# role=admin sees all rows; any other user sees only rows for its rep_id.
CUBE_SQL_USERS='{"admin":{"password":"change-me-admin","securityContext":{"role":"admin"}},"rep01":{"password":"change-me-rep01","securityContext":{"rep_id":"REP01"}}}'
```

### docker/cube_schema/model/sales.yml

**`docker/cube_schema/model/sales.yml`**

```yaml
cubes:
  - name: Sales
    sql_table: marts.fact_sales
    description: "Sales transactions (grain: one row per order line)"

    joins:
      - name: SalesReps
        sql: "{CUBE}.rep_id = {SalesReps}.rep_id"
        relationship: many_to_one

      - name: Courses
        sql: "{CUBE}.course_id = {Courses}.course_id"
        relationship: many_to_one

    measures:
      - name: total_revenue
        sql: amount
        type: sum
        title: "Total Revenue (THB)"
        description: "Order line revenue in Thai Baht (quantity x unit price; discounts are not modelled)"

      - name: order_count
        sql: order_id
        type: count_distinct
        title: "Order Count"

      - name: total_quantity
        sql: quantity
        type: sum
        title: "Seats / Units Sold"

    dimensions:
      - name: order_id
        sql: order_id
        type: string
        primary_key: true
        public: true

      - name: sale_date
        sql: sale_date
        type: time
        title: "Sale Date"

      - name: rep_id
        sql: rep_id
        type: string
        description: "Sales rep key (row-level security filter)"

      - name: region
        sql: region
        type: string

      - name: channel_type
        sql: channel_type
        type: string
        description: "Training delivery channel: Public (individual seats), In-house (corporate), or Hybrid"

  - name: SalesReps
    sql_table: marts.dim_sales_rep
    description: "Sales rep dimension"

    dimensions:
      - name: rep_id
        sql: rep_id
        type: string
        primary_key: true
        public: true

      - name: rep_name
        sql: rep_name
        type: string

  - name: Courses
    sql_table: marts.dim_course
    description: "Course dimension"

    dimensions:
      - name: course_id
        sql: course_id
        type: string
        primary_key: true

      - name: course_name
        sql: course_name
        type: string

  - name: SalesTargets
    sql_table: marts.fact_sales_target
    description: "Annual sales target per rep and fiscal year (THB)"

    joins:
      - name: SalesReps
        sql: "{CUBE}.rep_id = {SalesReps}.rep_id"
        relationship: many_to_one

    measures:
      - name: annual_target
        sql: annual_target
        type: sum
        title: "Annual Target (THB)"

    dimensions:
      - name: target_id
        sql: target_id
        type: string
        primary_key: true

      - name: rep_id
        sql: rep_id
        type: string

      - name: fiscal_year
        sql: fiscal_year
        type: number
```

### docker/cube_schema/cube.js

**`docker/cube_schema/cube.js`**

```javascript
// Row-level security (RLS) for the Cube semantic layer.
//
// Security context:
//   REST / GraphQL: claims of the JWT signed with CUBEJS_API_SECRET, e.g. {"rep_id": "REP01"}
//   SQL API (port 15432): looked up per SQL user in CUBE_SQL_USERS (see docker/.env.example)
// role "admin" sees everything; every other context must carry rep_id and is filtered to it.
// RLS only applies to queries that go THROUGH Cube. Direct Postgres or DuckDB access bypasses it.

const RLS_MEMBERS = {
  Sales: 'Sales.rep_id',
  SalesTargets: 'SalesTargets.rep_id',
  SalesReps: 'SalesReps.rep_id',
};

const RLS_CUBES = Object.keys(RLS_MEMBERS);

// Which cubes a query touches. A member is either a "Cube.member" string (REST/GraphQL and simple
// SQL API queries) or, when the SQL API turns SQL into member expressions (functions, count(*),
// subqueries, WHERE on an expression), an object with cubeName plus the cubes its SQL references.
// Objects and subqueryJoins are also scanned for RLS cube names, so an unfamiliar shape adds the
// filter (fail closed) instead of skipping it.
function cubesInQuery(query) {
  const cubes = new Set();
  const addRlsCubesNamedIn = (value) => {
    const text = JSON.stringify(value);
    for (const cube of RLS_CUBES) {
      if (new RegExp(`(^|[^A-Za-z0-9_])${cube}([^A-Za-z0-9_]|$)`).test(text)) cubes.add(cube);
    }
  };
  const addMember = (m) => {
    if (typeof m === 'string') {
      cubes.add(m.split('.')[0]);
    } else if (m && typeof m === 'object') {
      if (typeof m.cubeName === 'string') cubes.add(m.cubeName);
      addRlsCubesNamedIn(m);
    }
  };
  const addFilters = (filters) => {
    for (const f of filters || []) {
      addMember(f.member);
      addMember(f.dimension);
      addFilters(f.and);
      addFilters(f.or);
    }
  };
  for (const m of [...(query.measures || []), ...(query.dimensions || []), ...(query.segments || [])]) {
    addMember(m);
  }
  for (const td of query.timeDimensions || []) addMember(td.dimension);
  addFilters(query.filters);
  if (query.subqueryJoins && query.subqueryJoins.length) addRlsCubesNamedIn(query.subqueryJoins);
  return cubes;
}

module.exports = {
  queryRewrite: (query, { securityContext }) => {
    const ctx = securityContext || {};
    if (ctx.role === 'admin') {
      return query;
    }
    if (!ctx.rep_id) {
      throw new Error('Access denied: security context needs role=admin or rep_id');
    }
    const used = cubesInQuery(query);
    query.filters = query.filters || [];
    for (const [cube, member] of Object.entries(RLS_MEMBERS)) {
      if (used.has(cube)) {
        query.filters.push({ member, operator: 'equals', values: [String(ctx.rep_id)] });
      }
    }
    return query;
  },

  checkSqlAuth: async (req, username) => {
    let users;
    try {
      users = JSON.parse(process.env.CUBE_SQL_USERS || '{}');
    } catch (e) {
      throw new Error('CUBE_SQL_USERS is not valid JSON');
    }
    const user = users[username];
    if (!user || !user.password) {
      throw new Error('Incorrect user name or password');
    }
    return { password: user.password, securityContext: user.securityContext || {} };
  },
};
```

### scripts/publish_marts_to_postgres.py

**`scripts/publish_marts_to_postgres.py`**

```python
"""Copy every table in the DuckDB `marts` schema into Postgres `warehouse.marts`.

This is the data path for the optional enterprise stack: dbt builds the star schema in
DuckDB, this script publishes it to Postgres, and Cube / Metabase read it from there.

Usage (after `dbt build` and `docker compose up -d`):
    uv run python scripts/publish_marts_to_postgres.py            # publish
    uv run python scripts/publish_marts_to_postgres.py --dry-run  # list tables only

Connection: PG_DSN, or POSTGRES_USER / POSTGRES_PASSWORD (+ optional PGHOST, PGPORT,
PGDATABASE). The values in docker/.env are read automatically if present.
Needs network access once to install DuckDB's postgres extension.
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

    con = duckdb.connect(":memory:")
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
            con.execute("CREATE SCHEMA IF NOT EXISTS pg.marts")
            for table in tables:
                con.execute(f"DROP TABLE IF EXISTS pg.marts.{_ident(table)}")
                con.execute(f"CREATE TABLE pg.marts.{_ident(table)} AS SELECT * FROM wh.marts.{_ident(table)}")
                count = con.execute(f"SELECT count(*) FROM pg.marts.{_ident(table)}").fetchone()[0]
                print(f"  published marts.{table}: {count} rows")
        except duckdb.Error as exc:
            raise SystemExit(f"Publishing failed: {_redact(str(exc))}") from None
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
```

### scripts/check_enterprise_stack.py

**`scripts/check_enterprise_stack.py`**

```python
"""Smoke-test the running enterprise stack: published marts, Cube REST RLS and Cube SQL API RLS.

Usage (after `docker compose up -d` and `scripts/publish_marts_to_postgres.py`):
    uv run python scripts/check_enterprise_stack.py

Reads docker/.env. Needs only the Python standard library and the `docker` CLI: SQL queries run
with psql inside the postgres container, so nothing else has to be installed on the host.
Checks:
  * Postgres has the marts tables.
  * REST: an admin JWT sees several reps; a rep JWT sees only its own rep; no token is refused.
  * SQL API (the path Metabase uses): every user in CUBE_SQL_USERS gets the rows its security
    context allows, including queries Cube turns into member expressions (count(*), functions).
Exit code 0 = all checks passed, 1 = a check failed.
"""

import base64
import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ["docker", "compose", "-f", str(ROOT / "docker" / "docker-compose.yml")]
CUBE_REST = os.environ.get("CUBE_REST_URL", "http://127.0.0.1:4000/cubejs-api/v1")
FAILURES: list[str] = []


def check(ok: bool, label: str, detail: object = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f": {detail}" if detail != "" else ""))
    if not ok:
        FAILURES.append(label)


def load_env() -> dict[str, str]:
    env_file = ROOT / "docker" / ".env"
    if not env_file.exists():
        raise SystemExit("docker/.env not found (copy docker/.env.example and set the secrets).")
    env = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip("'\"")
    return env


def psql(user: str, password: str, sql: str, host: str = "cube", port: str = "15432", db: str = "db") -> tuple[bool, list[list[str]]]:
    """Run one query with psql inside the postgres container. Returns (ok, rows or [[error]])."""
    proc = subprocess.run(
        COMPOSE + ["exec", "-T", "-e", "PGPASSWORD", "postgres",
                   "psql", "-h", host, "-p", port, "-U", user, "-d", db,
                   "-v", "ON_ERROR_STOP=1", "-tA", "-F", "\t", "-c", sql],
        env={**os.environ, "PGPASSWORD": password}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=120,
    )
    if proc.returncode != 0:
        return False, [[(proc.stderr or proc.stdout).strip().splitlines()[0] if (proc.stderr or proc.stdout).strip() else "psql failed"]]
    return True, [line.split("\t") for line in proc.stdout.splitlines() if line]


def jwt(secret: str, claims: dict) -> str:
    b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    payload = b64(json.dumps({**claims, "exp": int(time.time()) + 300}).encode())
    signature = b64(hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


def rest_load(query: dict, token: str | None) -> tuple[bool, object]:
    url = f"{CUBE_REST}/load?query={urllib.parse.quote(json.dumps(query))}"
    for _ in range(60):
        request = urllib.request.Request(url, headers={"Authorization": token} if token else {})
        try:
            body = json.load(urllib.request.urlopen(request, timeout=60))
        except urllib.error.HTTPError as exc:
            return False, f"HTTP {exc.code}"
        except urllib.error.URLError as exc:
            return False, f"Cube not reachable at {CUBE_REST} ({exc.reason})"
        if body.get("error") == "Continue wait":
            time.sleep(1)
            continue
        return True, body.get("data", [])
    return False, "timed out waiting for Cube"


def main() -> int:
    env = load_env()
    users = json.loads(env.get("CUBE_SQL_USERS") or "{}")
    # admins first, so their row count is known before the filtered users are compared with it
    rep_contexts = {u: v.get("securityContext", {}) for u, v in
                    sorted(users.items(), key=lambda item: item[1].get("securityContext", {}).get("role") != "admin")}
    sample_rep = next((c["rep_id"] for c in rep_contexts.values() if c.get("rep_id")), "REP01")

    print("Postgres (published marts)")
    ok, rows = psql(env["POSTGRES_USER"], env["POSTGRES_PASSWORD"],
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'marts' ORDER BY 1",
                    host="localhost", port="5432", db="warehouse")
    tables = [r[0] for r in rows] if ok else []
    needed = {"fact_sales", "dim_sales_rep", "dim_course", "fact_sales_target"}
    check(ok and needed <= set(tables), "marts tables published", tables if ok else rows[0][0])

    print("Cube REST API (JWT security context)")
    by_rep = {"measures": ["Sales.total_revenue"], "dimensions": ["Sales.rep_id"]}
    targets = {"measures": ["SalesTargets.annual_target"], "dimensions": ["SalesTargets.rep_id"]}
    secret = env["CUBEJS_API_SECRET"]
    ok, data = rest_load(by_rep, jwt(secret, {"role": "admin"}))
    admin_reps = sorted({row["Sales.rep_id"] for row in data}) if ok else []
    check(ok and len(admin_reps) > 1, "admin sees all reps", admin_reps if ok else data)
    for query, member in [(by_rep, "Sales.rep_id"), (targets, "SalesTargets.rep_id")]:
        ok, data = rest_load(query, jwt(secret, {"rep_id": sample_rep}))
        reps = sorted({row[member] for row in data}) if ok else data
        check(ok and reps == [sample_rep], f"rep_id={sample_rep} sees only own rows ({member.split('.')[0]})", reps)
    ok, data = rest_load(by_rep, None)
    check(not ok, "request without token is refused", data if not ok else "returned data")
    ok, data = rest_load(by_rep, jwt(secret, {}))
    check(not ok, "token without role/rep_id is refused", data if not ok else "returned data")

    print("Cube SQL API (CUBE_SQL_USERS; Metabase connects here)")
    queries = {
        "revenue by rep": "SELECT rep_id, MEASURE(total_revenue) FROM Sales GROUP BY 1 ORDER BY 1",
        "function on dimension": "SELECT upper(rep_id), MEASURE(total_revenue) FROM Sales GROUP BY 1 ORDER BY 1",
        "targets by rep": "SELECT rep_id FROM SalesTargets GROUP BY 1 ORDER BY 1",
    }
    admin_count = None
    for user, ctx in rep_contexts.items():
        password = users[user].get("password", "")
        for label, sql in queries.items():
            ok, rows = psql(user, password, sql)
            reps = sorted({r[0].upper() for r in rows}) if ok else rows[0][0]
            if ctx.get("role") == "admin":
                check(ok and len(reps) > 1, f"{user}: {label} shows all reps", reps)
            else:
                check(ok and reps == [str(ctx.get("rep_id", "")).upper()], f"{user}: {label} filtered", reps)
        ok, rows = psql(user, password, "SELECT count(*) FROM Sales")
        count = int(rows[0][0]) if ok else rows[0][0]
        if ctx.get("role") == "admin":
            admin_count = count
            check(ok, f"{user}: count(*) works", count)
        else:
            check(ok and isinstance(admin_count, int) and count < admin_count, f"{user}: count(*) filtered", f"{count} of {admin_count}")
    ok, rows = psql(next(iter(users), "nobody"), "wrong-password", "SELECT 1")
    check(not ok, "wrong SQL API password is refused", rows[0][0] if not ok else "accepted")

    print(f"\n{'ALL CHECKS PASSED' if not FAILURES else f'{len(FAILURES)} CHECK(S) FAILED'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
```

### docker/cube_rls_unit_check.js

**`docker/cube_rls_unit_check.js`**

```javascript
// Offline unit checks of cube.js RLS logic (no Cube needed): node docker/cube_rls_unit_check.js
const path = process.argv[2] || require('path').join(__dirname, 'cube_schema', 'cube.js');
process.env.CUBE_SQL_USERS = JSON.stringify({ admin: { password: 'a', securityContext: { role: 'admin' } }, rep01: { password: 'r', securityContext: { rep_id: 'REP01' } } });
const cfg = require(path);
const assert = require('assert');
const q = () => ({ measures: ['Sales.total_revenue'], dimensions: ['Courses.course_name'], filters: [] });
assert.deepStrictEqual(cfg.queryRewrite(q(), { securityContext: { role: 'admin' } }).filters, []);
const r = cfg.queryRewrite(q(), { securityContext: { rep_id: 'REP01' } });
assert.deepStrictEqual(r.filters, [{ member: 'Sales.rep_id', operator: 'equals', values: ['REP01'] }]);
const t = cfg.queryRewrite({ measures: ['SalesTargets.annual_target'], dimensions: ['SalesReps.rep_name'] }, { securityContext: { rep_id: 'REP02' } });
assert.strictEqual(t.filters.length, 2);
const c = cfg.queryRewrite({ dimensions: ['Courses.course_name'] }, { securityContext: { rep_id: 'REP02' } });
assert.deepStrictEqual(c.filters, []);
// SQL API member expressions (shapes captured from Cube v1.8.32)
const expr = (cube, name, sql, params) => ({ cubeName: cube, name, expressionName: name, expression: [...params, `return \`${sql}\``],
  definition: JSON.stringify({ cubeName: cube, alias: name, expr: { type: 'SqlFunction', cubeParams: params, sql } }) });
const e1 = cfg.queryRewrite({ measures: [expr('Sales', 'count_uint8_1__', 'COUNT(*)', ['Sales'])], dimensions: [], segments: [], filters: [], timeDimensions: [], subqueryJoins: [] }, { securityContext: { rep_id: 'REP01' } });
assert.deepStrictEqual(e1.filters, [{ member: 'Sales.rep_id', operator: 'equals', values: ['REP01'] }]);
const e2 = cfg.queryRewrite({ measures: [], dimensions: [expr('Courses', 'x', '${Courses.course_name} || ${SalesTargets.rep_id}', ['Courses', 'SalesTargets'])], filters: [] }, { securityContext: { rep_id: 'REP01' } });
assert.deepStrictEqual(e2.filters.map((f) => f.member), ['SalesTargets.rep_id']);
const e3 = cfg.queryRewrite({ dimensions: ['Courses.course_name'], segments: [expr('Courses', 'seg', '(UPPER(${Courses.course_name}) = $0$)', ['Courses'])], filters: [] }, { securityContext: { rep_id: 'REP01' } });
assert.deepStrictEqual(e3.filters, []);
const e4 = cfg.queryRewrite({ dimensions: ['Courses.course_name'], filters: [], subqueryJoins: [{ sql: 'SELECT "SalesReps".rep_id FROM ...', on: '', joinType: 'LEFT', alias: 'sq' }] }, { securityContext: { rep_id: 'REP01' } });
assert.deepStrictEqual(e4.filters.map((f) => f.member), ['SalesReps.rep_id']);
assert.throws(() => cfg.queryRewrite(q(), { securityContext: {} }), /Access denied/);
(async () => {
  assert.deepStrictEqual(await cfg.checkSqlAuth({}, 'rep01'), { password: 'r', securityContext: { rep_id: 'REP01' } });
  await assert.rejects(cfg.checkSqlAuth({}, 'nobody'), /Incorrect/);
  console.log('cube.js RLS unit checks: OK');
})();
```

---

## 8. MCP client configuration

`.mcp.json` must contain absolute paths for the current machine, so it is **generated** (and git-ignored) instead of committed:

```bash
uv run python scripts/write_mcp_config.py
```

The script writes `.mcp.json` for Claude Code (project scope) and prints the same block for Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS, `%APPDATA%\Claude\claude_desktop_config.json` on Windows). If a long `dbt run` exceeds your MCP client's tool-call timeout, raise the client timeout or lower `DBT_TIMEOUT_SEC` and run large builds from the terminal.

### scripts/write_mcp_config.py

**`scripts/write_mcp_config.py`**

```python
"""Write .mcp.json (Claude Code, project scope) for THIS checkout and print the
Claude Desktop snippet. .mcp.json contains machine-specific absolute paths, so it is
generated per machine and git-ignored; .mcp.json.example shows the shape.

Usage:  uv run python scripts/write_mcp_config.py
"""

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_BIN = ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin")
EXE = ".exe" if os.name == "nt" else ""


def main() -> None:
    python_bin = VENV_BIN / f"python{EXE}"
    dbt_bin = VENV_BIN / f"dbt{EXE}"
    if not python_bin.exists():
        raise SystemExit(f"{python_bin} not found. Run 'uv sync' first.")

    server = {
        "command": str(python_bin),
        "args": [str(ROOT / "mcp_server" / "dbt_mcp_server.py")],
        "env": {
            "DBT_PROJECT_DIR": str(ROOT),
            "DBT_PROFILES_DIR": str(ROOT),
            "DBT_BIN": str(dbt_bin),
            "DUCKDB_PATH": str(ROOT / "warehouse.duckdb"),
            "DATA_LAKE_DIR": str(ROOT / "data_lake"),
            "MCP_QUERY_TIMEOUT_SEC": "60",
            "DBT_TIMEOUT_SEC": "300",
        },
    }
    config = {"mcpServers": {"dbt-duckdb": server}}
    target = ROOT / ".mcp.json"
    target.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {target}")
    print(
        "\nClaude Desktop: merge this into claude_desktop_config.json\n"
        "  macOS:   ~/Library/Application Support/Claude/claude_desktop_config.json\n"
        "  Windows: %APPDATA%\\Claude\\claude_desktop_config.json\n"
    )
    print(json.dumps(config, indent=2))


if __name__ == "__main__":
    main()
```

### .mcp.json.example

**`.mcp.json.example`**

```json
{
  "mcpServers": {
    "dbt-duckdb": {
      "command": "<ABS_PROJECT_DIR>/.venv/bin/python",
      "args": ["<ABS_PROJECT_DIR>/mcp_server/dbt_mcp_server.py"],
      "env": {
        "DBT_PROJECT_DIR": "<ABS_PROJECT_DIR>",
        "DBT_PROFILES_DIR": "<ABS_PROJECT_DIR>",
        "DBT_BIN": "<ABS_PROJECT_DIR>/.venv/bin/dbt",
        "DUCKDB_PATH": "<ABS_PROJECT_DIR>/warehouse.duckdb",
        "DATA_LAKE_DIR": "<ABS_PROJECT_DIR>/data_lake",
        "MCP_QUERY_TIMEOUT_SEC": "60",
        "DBT_TIMEOUT_SEC": "300"
      }
    }
  }
}
```

---

## 9. Automated verification suite — `tests/test_mcp_server.py`

Claude Code MUST create and run this suite. It copies the project into a temp directory, so it never touches the real models or warehouse. It covers the end-to-end pipeline, fiscal-year boundaries, every sandbox bypass found in the v1.0 review, statement classification, query timeout, stale run results, YAML merge, cross-process lock reporting, and the MCP protocol over STDIO with the server launched from `/`.

**`tests/test_mcp_server.py`**

```python
"""Verification suite for the dbt + DuckDB MCP server.

Runs against a throw-away copy of the project in a temp directory, so it never
overwrites models, YAML, or warehouse.duckdb in the real checkout.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
PROJECT_ITEMS = [
    "dbt_project.yml",
    "profiles.yml",
    "generate_mock_lake.py",
    "macros",
    "mcp_server",
    "starter_marts",
]
QUERY_TIMEOUT_SEC = 3


def _j(raw: str) -> dict:
    return json.loads(raw)


# ------------------------------------------------------------------------------
# Fixtures
# ------------------------------------------------------------------------------
@pytest.fixture(scope="session")
def project(tmp_path_factory) -> Path:
    root = (tmp_path_factory.mktemp("aa") / "agentic_analytics_demo").resolve()
    root.mkdir()
    for item in PROJECT_ITEMS:
        src = REPO_ROOT / item
        if src.is_dir():
            shutil.copytree(src, root / item, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(src, root / item)
    (root / "models" / "staging").mkdir(parents=True)
    (root / "models" / "marts").mkdir(parents=True)

    # Bait files the SQL sandbox must never expose
    (root / ".env").write_text("API_KEY=sk-test-secret\n", encoding="utf-8")
    (root.parent / "outside_secret.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (root.parent / "outside_db").mkdir()
    (root.parent / "outside_db" / "schema.sql").write_text("SELECT 'leaked-secret';", encoding="utf-8")
    (root / "data_lake_secret").mkdir()
    (root / "data_lake_secret" / "x.csv").write_text("a\n1\n", encoding="utf-8")

    # Generator must work from any CWD
    subprocess.run([sys.executable, str(root / "generate_mock_lake.py")], check=True, cwd="/")
    return root


@pytest.fixture(scope="session")
def m(project):
    os.environ.update({
        "DBT_PROJECT_DIR": str(project),
        "DBT_PROFILES_DIR": str(project),
        "DUCKDB_PATH": str(project / "warehouse.duckdb"),
        "DATA_LAKE_DIR": str(project / "data_lake"),
        "MCP_QUERY_TIMEOUT_SEC": str(QUERY_TIMEOUT_SEC),
    })
    dbt_bin = Path(sys.executable).parent / "dbt"
    if dbt_bin.exists():
        os.environ["DBT_BIN"] = str(dbt_bin)
    sys.path.insert(0, str(project / "mcp_server"))
    import dbt_mcp_server

    return dbt_mcp_server


@pytest.fixture(scope="session")
def built(m, project):
    """Run the documented workflow once: discover -> scaffold -> dim_date -> marts -> run -> profile."""
    lake = _j(m.list_data_lake_files())
    assert lake["total_files"] == 2, lake
    assert {f["query_path"] for f in lake["files"]} == {
        "data_lake/raw_sales_2026.parquet",
        "data_lake/sales_targets.csv",
    }

    s1 = _j(m.create_staging_model_from_lake("raw_sales_2026.parquet"))
    assert s1["success"] and s1["dbt_parse_valid"], s1
    s2 = _j(m.create_staging_model_from_lake("data_lake/sales_targets.csv"))
    assert s2["success"] and s2["dbt_parse_valid"], s2

    dd = _j(m.create_dim_date_model("2025-01-01", "2027-12-31", 10))
    assert dd["success"] and dd["dbt_parse_valid"], dd

    for f in (project / "starter_marts").iterdir():
        shutil.copy2(f, project / "models" / "marts" / f.name)

    run_res = _j(m.run_dbt_models())
    assert run_res["success"], run_res
    assert all(r["status"] == "success" for r in run_res["node_results"]), run_res

    profile = _j(m.generate_dbt_schema_tests("stg_data_lake__raw_sales_2026"))
    assert profile["success"] and profile["dbt_parse_valid"], profile
    return {"profile": profile}


# ------------------------------------------------------------------------------
# Pipeline
# ------------------------------------------------------------------------------
def test_dbt_tests_pass(m, built):
    res = _j(m.run_dbt_tests())
    assert res["success"] and res["failed_count"] == 0, res
    assert res["total_tests"] >= 40


def test_fy2026_actual_vs_target(m, built):
    q = _j(m.query_duckdb(
        """
        SELECT
            REPLACE(r.rep_name, ' ', '_') AS rep_clean,
            d.fiscal_year_label,
            SUM(f.amount) AS actual_sales,
            t.annual_target
        FROM marts.fact_sales f
        JOIN marts.dim_date d ON f.date_key = d.date_key
        JOIN marts.dim_sales_rep r ON f.rep_id = r.rep_id
        JOIN 'data_lake/sales_targets.csv' t
          ON f.rep_id = t.rep_id AND d.fiscal_year = t.fiscal_year
        WHERE d.fiscal_year = 2026
        GROUP BY 1, 2, 4
        ORDER BY actual_sales DESC
        """
    ))
    assert q["success"] and q["row_count"] == 4, q


def test_decimal_results_are_json_numbers(m, built):
    q = _j(m.query_duckdb(
        "SELECT SUM(amount) AS total, CAST(1.10 AS DECIMAL(10, 2)) AS small, "
        "CAST('12345678901234567890.12' AS DECIMAL(38, 2)) AS big, DATE '2026-01-31' AS day "
        "FROM marts.fact_sales"
    ))
    assert q["success"], q
    row = q["rows"][0]
    assert isinstance(row["total"], float) and row["total"] > 0, row
    assert row["small"] == 1.1
    assert row["big"] == "12345678901234567890.12"  # a float would lose digits: stays exact text
    assert row["day"] == "2026-01-31"


def test_fiscal_year_boundaries(m, built):
    q = _j(m.query_duckdb(
        "SELECT date_day::varchar AS d, fiscal_year, fiscal_quarter, fiscal_month_number "
        "FROM marts.dim_date WHERE date_day IN ('2025-09-30', '2025-10-01', '2026-01-01') ORDER BY 1"
    ))
    assert [(r["fiscal_year"], r["fiscal_quarter"], r["fiscal_month_number"]) for r in q["rows"]] == [
        (2025, 4, 12), (2026, 1, 1), (2026, 2, 4)
    ], q


def test_staging_view_resolves_relative_lake_path(m, built):
    q = _j(m.query_duckdb("SELECT count(*) AS n FROM staging.stg_data_lake__raw_sales_2026"))
    assert q["success"] and q["rows"][0]["n"] == 24, q


def test_compile_graph_selector(m, built):
    res = _j(m.compile_dbt_model("+fact_sales"))
    assert res["success"], res
    assert any(uid.endswith(".fact_sales") for uid in res["compiled_sql"]), res
    assert res["compiled_count"] >= 2


def test_metadata_lists_marts(m, built):
    meta = _j(m.get_dbt_metadata("fact_sales"))
    assert meta["success"] and meta["total_models"] >= 1
    assert meta["models"][0]["properties_file"].endswith("marts_models.yml")


# ------------------------------------------------------------------------------
# Test inference & YAML merge
# ------------------------------------------------------------------------------
def _col_tests(project: Path, rel_yml: str, model: str, column: str) -> dict:
    doc = yaml.safe_load((project / rel_yml).read_text(encoding="utf-8"))
    mdl = next(x for x in doc["models"] if x["name"] == model)
    return next(c for c in mdl["columns"] if c["name"] == column)


def test_inferred_tests_not_overfitted(project, built):
    yml = "models/staging/schema.yml"
    sale_date = _col_tests(project, yml, "stg_data_lake__raw_sales_2026", "sale_date")
    order_id = _col_tests(project, yml, "stg_data_lake__raw_sales_2026", "order_id")
    region = _col_tests(project, yml, "stg_data_lake__raw_sales_2026", "region")
    rep_id = _col_tests(project, yml, "stg_data_lake__raw_sales_2026", "rep_id")

    assert "unique" not in sale_date["data_tests"]          # dates are distinct only by coincidence
    assert "unique" in order_id["data_tests"]                # key-like name
    av = next(t for t in region["data_tests"] if isinstance(t, dict))
    assert av["accepted_values"]["config"]["severity"] == "warn"
    assert not any(isinstance(t, dict) for t in rep_id["data_tests"])  # keys get no accepted_values


def test_reprofile_preserves_manual_edits(m, project, built):
    yml_path = project / "models/staging/schema.yml"
    doc = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
    mdl = next(x for x in doc["models"] if x["name"] == "stg_data_lake__raw_sales_2026")
    col = next(c for c in mdl["columns"] if c["name"] == "sale_date")
    col["description"] = "Hand-written: order booking date"
    col["meta"] = {"owner": "finance"}
    col["data_tests"] = ["not_null", {"relationships": {"to": "ref('dim_date')", "field": "date_day"}}]
    yml_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")

    res = _j(m.generate_dbt_schema_tests("stg_data_lake__raw_sales_2026"))
    assert res["success"], res

    col = _col_tests(project, "models/staging/schema.yml", "stg_data_lake__raw_sales_2026", "sale_date")
    assert col["description"] == "Hand-written: order booking date"
    assert col["meta"] == {"owner": "finance"}
    assert {"relationships": {"to": "ref('dim_date')", "field": "date_day"}} in col["data_tests"]
    assert _j(m.run_dbt_tests("stg_data_lake__raw_sales_2026"))["failed_count"] == 0


def test_profiling_marts_model_writes_to_existing_yaml(m, project, built):
    res = _j(m.generate_dbt_schema_tests("fact_sales", dry_run=True))
    assert res["success"] and res["dry_run"], res
    assert res["target_yaml_file"].endswith("marts_models.yml")


# ------------------------------------------------------------------------------
# Read-only SQL & sandbox
# ------------------------------------------------------------------------------
def test_sandbox_is_active(m, built):
    q = _j(m.query_duckdb("SELECT current_setting('enable_external_access') AS ext"))
    assert q["success"] and q["rows"][0]["ext"] is False, q


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_text('.env')",
        "SELECT * FROM read_text('profiles.yml')",
        "SELECT * FROM read_text('~/.zshrc')",
        "SELECT * FROM read_text('data_lake/../.env')",
        "SELECT * FROM 'data_lake_secret/x.csv'",
        'SELECT * FROM "{parent}/outside_secret.csv"',
        "SELECT * FROM '{parent}/outside_secret.csv'",
        "SELECT * FROM read_parquet(['data_lake/raw_sales_2026.parquet', '/etc/passwd'])",
    ],
)
def test_file_reads_outside_lake_blocked(m, project, built, sql):
    res = _j(m.query_duckdb(sql.format(parent=project.parent)))
    assert not res["success"], res
    assert "Permission" in res["error"] or "disabled by configuration" in res["error"], res


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE marts.dim_date",
        "COPY (SELECT 1) TO 'data_lake/x.csv'",
        "ATTACH 'other.duckdb'",
        "SET threads = 1",
        "INSTALL httpfs",
        "LOAD httpfs",
        "PRAGMA enable_profiling",
        "PRAGMA force_checkpoint",
        "CALL pragma_version()",
        "SELECT 1; SELECT 2",
        "SELECT E'\\'' AS a, 1 ; SELECT 'x' AS b",
        "CREATE TABLE t AS SELECT 1",
    ],
)
def test_non_readonly_statements_rejected(m, built, sql):
    res = _j(m.query_duckdb(sql))
    assert not res["success"], res


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 'drop; update' AS safe_text",
        "FROM marts.dim_date LIMIT 1",
        "SELECT 1 AS reset_flag, 2 AS \"set\"",
        "SHOW TABLES",
        "DESCRIBE marts.fact_sales",
        "SUMMARIZE marts.fact_sales",
        "SELECT * FROM 'data_lake/sales_targets.csv'",
        "SELECT count(*) AS n FROM glob('data_lake/*')",
        "EXPLAIN SELECT 1",
        "SELECT 1;",
    ],
)
def test_readonly_statements_allowed(m, built, sql):
    res = _j(m.query_duckdb(sql))
    assert res["success"], res


def test_parse_time_file_reads_blocked(m, project, built):
    res = _j(m.query_duckdb(f"PRAGMA import_database('{project.parent}/outside_db')"))
    assert not res["success"], res
    assert "leaked-secret" not in json.dumps(res), res


def test_query_timeout(m, built):
    res = _j(m.query_duckdb("SELECT sum(hash(i)) AS h FROM range(1000000000000) t(i)"))
    assert not res["success"] and res.get("timed_out") is True, res


# ------------------------------------------------------------------------------
# dbt CLI safety
# ------------------------------------------------------------------------------
def test_selector_flag_injection_blocked(m):
    assert not _j(m.run_dbt_models(select="--help"))["success"]
    assert not _j(m.run_dbt_tests(select="model --target prod"))["success"]


def test_failed_dbt_run_reports_no_stale_results(m, project, built):
    assert _j(m.run_dbt_tests())["success"]
    broken = project / "models" / "marts" / "broken.sql"
    broken.write_text("select * from {{ ref('does_not_exist') }}", encoding="utf-8")
    try:
        res = _j(m.run_dbt_tests())
        assert not res["success"] and res["total_tests"] == 0 and "logs" in res, res
        run = _j(m.run_dbt_models())
        assert not run["success"] and run["node_results"] == [], run
    finally:
        broken.unlink()
        _j(m.get_dbt_metadata(force_refresh=True))


def test_cross_process_lock_reported(m, project, built):
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import duckdb, sys, time; "
            f"c = duckdb.connect({str(project / 'warehouse.duckdb')!r}, read_only=True); "
            "print('ready', flush=True); time.sleep(60)",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "ready"
        res = _j(m.run_dbt_models(select="dim_date"))
        assert not res["success"] and res.get("lock_conflict") is True, res
    finally:
        holder.kill()
        holder.wait()


# ------------------------------------------------------------------------------
# MCP protocol over STDIO (real client, server launched from CWD "/")
# ------------------------------------------------------------------------------
def test_stdio_protocol_from_foreign_cwd(project, built):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def scenario():
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(project / "mcp_server" / "dbt_mcp_server.py")],
            cwd="/",
            # Only PATH/HOME: the server must find its project from its own file location.
            env={"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "/")},
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {t.name for t in (await session.list_tools()).tools}
                result = await session.call_tool(
                    "query_duckdb",
                    {"sql": "SELECT count(*) AS n FROM staging.stg_data_lake__raw_sales_2026"},
                )
                return tools, json.loads(result.content[0].text)

    tools, payload = asyncio.run(scenario())
    assert {
        "create_staging_model_from_lake", "create_dim_date_model", "generate_dbt_schema_tests",
        "get_dbt_metadata", "compile_dbt_model", "run_dbt_models", "run_dbt_tests",
        "list_duckdb_tables", "list_data_lake_files", "query_duckdb",
    } <= tools
    assert payload["success"] and payload["rows"][0]["n"] == 24, payload
```

---

## 10. Claude Code execution checklist

Run these steps in order from the project root.

1. **Scaffold files** from Sections 4–9 exactly as written. Create empty `models/staging/`, `models/marts/` and `data_tests/` directories (with `.gitkeep`).
2. **Install** (uv picks Python 3.12 from `.python-version`; 3.11 also works):
   ```bash
   uv sync
   ```
3. **Generate data & check dbt:**
   ```bash
   uv run python generate_mock_lake.py
   uv run dbt debug --profiles-dir .
   ```
4. **Run the test suite** (expect 47 passed):
   ```bash
   uv run pytest -v
   ```
5. **Register the MCP server**, then restart Claude Code / Claude Desktop:
   ```bash
   uv run python scripts/write_mcp_config.py
   ```
6. **Live prompt test** in Claude Code:
   > Run list_data_lake_files. Scaffold staging models for both lake files with create_staging_model_from_lake. Generate dim_date for 2025-01-01 to 2027-12-31 with an October fiscal start via create_dim_date_model. Copy every file from starter_marts/ into models/marts/. Execute run_dbt_models, profile stg_data_lake__raw_sales_2026 with generate_dbt_schema_tests, confirm zero failures with run_dbt_tests, then use query_duckdb to summarise FY2026 actual sales vs. target per sales rep from marts.fact_sales, marts.dim_date, marts.dim_sales_rep and marts.fact_sales_target.

   Expected: 4 reps for FY2026; `run_dbt_tests` succeeds with 0 failures.
7. *(Optional)* **Enterprise stack:** follow Section 7 (needs Docker). Expected: `publish_marts_to_postgres.py` lists 5 tables and `check_enterprise_stack.py` prints `ALL CHECKS PASSED`.
8. *(Optional)* **Sales dashboard:** after step 6, add the Section 11 files and the `dashboard` dependency group, then:
   ```bash
   uv run --group dashboard pytest tests/test_dashboard.py -v      # expect 8 passed
   uv run --group dashboard streamlit run dashboard/app.py          # http://localhost:8501
   ```
   Expected for FY2026: revenue ฿768,400, 15 orders, 57 seats, target ฿820,000, 93.7% of target. To host it, follow Section 11.3.

---

## 11. Sales dashboard & hosting (optional add-on)

A small web page for one trusted viewer, built on the marts from step 6 of Section 10. Unlike Sections 4–9, these files are not part of `reference/agentic_analytics_demo/`; they are copied from the implemented project `agentic_analytics_demo/`, which has the same layout.

### 11.1 Rules (keep these if you change the dashboard)

| Rule | Why |
|---|---|
| Open `warehouse.duckdb` with `read_only=True` and `enable_external_access=false`, in a short-lived connection per refresh (`dashboard/data.py`, `_query`). | DuckDB allows one writer *or* many readers. A long-lived connection would block `run_dbt_models`; a busy file is reported on the page instead of crashing it. |
| No row-level security: everyone who can open the page sees every row. Locally bind to `127.0.0.1` (`.streamlit/config.toml`); hosted, put a login in front (Cloudflare Access). | Per-user dashboards belong in Metabase via Cube (Section 7). |
| Targets exist per rep and fiscal year, so target figures ignore the region, channel and course filters, and the page says so. | Otherwise % of target would compare filtered actuals with an unfiltered target. |
| Fiscal year runs October–September, named by its end year (`dim_date`); the month chart always shows all 12 fiscal months, zero-filled. | Matches the `fiscal_year_naming = end` setting. |
| Charts use one colour pair that passes contrast and colour-blind checks in both light and dark themes (`#3987e5` actual, `#d95926` target), with a legend, tooltips and a table view. | Streamlit's theme detection lags, so per-theme colours flicker. |
| The **Source database** page reads the source PostgreSQL with the refresher's read-only login, attached `READ_ONLY`; the hosted container also forces read-only transactions and a 15 s statement timeout (`PGOPTIONS`). Table and column names come from `pg_catalog` and are quoted; search text is escaped (`dashboard/source.py`). | Browsing the source must never change it or stall it, and works for any Postgres, not only the demo. |
| Metabase reads **through Cube**, never the marts directly. Two Cube SQL users: `admin` (all rows) and `rep01` (Cube adds `rep_id = 'REP01'`). Metabase permissions keep Boonsom's account to the `rep01` connection and its own collection; `scripts/setup_metabase.py` checks this by logging in as Boonsom on every deploy. | Row-level security lives in one place (cube.js), so every tool on top gets it. |
| Hosted, the warehouse is rebuilt every 15 minutes into a **staging file**, checked (all marts present, `fact_sales` not empty), then swapped in with an atomic rename (`scripts/refresh_warehouse.py`). A failed refresh leaves the previous file live, and the page says when the last refresh failed. | Readers never see a half-built file, and bad source data never replaces good data. |

### 11.2 Files

**Order number (differs from the reference project):** real orders can have several lines, so the dashboard counts **orders** as distinct `order_number` values and treats `order_id` as the order-line ID. Section 11 adds this column all the way through:
- `generate_mock_lake.py` writes `order_number` (equal to `Order ID`, since the mock data has one line per order).
- `models/staging/sources.yml`, `stg_data_lake__raw_sales_2026.sql` and `schema.yml` pass it through, with a `not_null` test.
- `models/marts/fact_sales.sql` and `marts_models.yml` carry it into the mart, also with a `not_null` test.

Nothing is removed or renamed, so Sections 4–9 work unchanged.

Add the optional dependency group to `pyproject.toml` and refresh the lock file (`uv lock`):

```toml
[dependency-groups]
dashboard = [
    # Hosted image installs only this group (uv sync --only-group dashboard), so list duckdb too.
    "duckdb>=1.3.0,<3.0.0",
    "streamlit>=1.66,<2",
]
```

**`.streamlit/config.toml`**

```toml
# Streamlit settings for dashboard/app.py (read when you run streamlit from the project root).
[server]
address = "127.0.0.1"   # local only: the dashboard has no row-level security
port = 8501
headless = true

[browser]
gatherUsageStats = false
serverAddress = "localhost"

[client]
toolbarMode = "viewer"   # hide Streamlit's Deploy button and developer menu items
```

**`dashboard/data.py`**

```python
"""Read-only data access and aggregations for the local sales dashboard.

Reads the dbt `marts` schema of warehouse.duckdb. Every query opens its own read-only
connection and closes it straight away, so the dashboard never holds DuckDB's file lock
while dbt (or the MCP server) needs to write. No row-level security: every row in the
warehouse is visible, which is why the app only listens on 127.0.0.1.
"""

from __future__ import annotations

import json
import os
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import duckdb
import pandas as pd

PROJECT_DIR = Path(__file__).resolve().parent.parent
BANGKOK = timezone(timedelta(hours=7), "Asia/Bangkok")


class WarehouseUnavailable(RuntimeError):
    """The warehouse file is missing, locked by a writer, or has no marts yet."""


def warehouse_path() -> Path:
    raw = os.environ.get("DASHBOARD_DUCKDB_PATH") or os.environ.get("DUCKDB_PATH") or PROJECT_DIR / "warehouse.duckdb"
    return Path(raw).resolve()


def refresh_status() -> dict | None:
    """refresh_status.json written next to the warehouse by scripts/refresh_warehouse.py
    (hosted copy only). None when there is no such file, e.g. a local dbt build."""
    path = warehouse_path().with_name("refresh_status.json")
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def refresh_note(status: dict | None, now: datetime, stale_hours: float = 2.0) -> tuple[str, str] | None:
    """(level, text) for the dashboard header: level is "ok" or "warn". Times in Bangkok time."""
    if not status:
        return None

    def bkk(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(BANGKOK)

    success = status.get("last_success")
    if not success:
        return "warn", "Data has not been refreshed since deploy yet (showing the data built into the image)."
    when = bkk(success)
    shown = when.strftime("%H:%M Bangkok time") if when.date() == now.astimezone(BANGKOK).date() else when.strftime("%d %b %H:%M Bangkok time")
    if status.get("ok") is False and status.get("last_attempt"):
        failed = bkk(status["last_attempt"]).strftime("%H:%M")
        return "warn", f"The last refresh at {failed} failed; showing data from {shown}."
    if (now - when).total_seconds() > stale_hours * 3600:
        return "warn", f"Data last refreshed {shown}, which is over {stale_hours:g} h ago."
    every = status.get("every_min") or 60
    cadence = "hourly" if every == 60 else f"every {every:g} min"
    return "ok", f"Data refreshed {shown} ({cadence})."


def _query(sql: str, params: list | None = None) -> pd.DataFrame:
    path = warehouse_path()
    if not path.exists():
        raise WarehouseUnavailable(f"{path} not found. Build the marts first (run_dbt_models or `dbt build`).")
    try:
        # read_only + closed after each query; external access off: the app reads only this file
        with closing(duckdb.connect(str(path), read_only=True, config={"enable_external_access": False})) as con:
            return con.execute(sql, params or []).df()
    except duckdb.IOException as exc:
        if "lock" in str(exc).lower():
            raise WarehouseUnavailable(
                "warehouse.duckdb is locked by a writer (a dbt run, the DuckDB CLI or DBeaver). "
                "Refresh when it has finished."
            ) from exc
        raise
    except duckdb.CatalogException as exc:
        raise WarehouseUnavailable(f"The marts are missing or incomplete: {exc}") from exc


def load_sales_lines() -> pd.DataFrame:
    """One row per order line, with fiscal calendar, rep and course names."""
    df = _query(
        """
        SELECT
            f.order_id,
            f.order_number,
            f.sale_date,
            CAST(date_trunc('month', f.sale_date) AS DATE) AS month_start,
            d.fiscal_year,
            d.fiscal_year_label,
            d.fiscal_month_number,
            f.rep_id,
            r.rep_name,
            c.course_name,
            f.region,
            f.channel_type,
            f.quantity,
            CAST(f.unit_price AS DOUBLE) AS unit_price,
            CAST(f.amount AS DOUBLE) AS amount
        FROM marts.fact_sales f
        JOIN marts.dim_date d ON f.date_key = d.date_key
        JOIN marts.dim_sales_rep r ON f.rep_id = r.rep_id
        JOIN marts.dim_course c ON f.course_id = c.course_id
        ORDER BY f.sale_date, f.order_id
        """
    )
    df["sale_date"] = pd.to_datetime(df["sale_date"])
    df["month_start"] = pd.to_datetime(df["month_start"])
    return df


def load_targets() -> pd.DataFrame:
    return _query(
        """
        SELECT t.fiscal_year, t.rep_id, r.rep_name, CAST(t.annual_target AS DOUBLE) AS annual_target
        FROM marts.fact_sales_target t
        JOIN marts.dim_sales_rep r ON t.rep_id = r.rep_id
        ORDER BY t.fiscal_year, t.rep_id
        """
    )


def load_fiscal_years() -> pd.DataFrame:
    """Fiscal years in dim_date with their first/last day and month starts (Oct..Sep)."""
    df = _query(
        """
        SELECT fiscal_year, any_value(fiscal_year_label) AS fiscal_year_label,
               min(date_day) AS first_day, max(date_day) AS last_day
        FROM marts.dim_date GROUP BY fiscal_year ORDER BY fiscal_year
        """
    )
    df["first_day"] = pd.to_datetime(df["first_day"])
    df["last_day"] = pd.to_datetime(df["last_day"])
    return df


def default_fiscal_year(fiscal_years: pd.DataFrame, lines: pd.DataFrame, today: date) -> int:
    """The latest fiscal year that has ended and has sales; else the latest year with sales."""
    with_sales = set(lines["fiscal_year"].unique())
    candidates = fiscal_years[fiscal_years["fiscal_year"].isin(with_sales)]
    if candidates.empty:
        return int(fiscal_years["fiscal_year"].max())
    finished = candidates[candidates["last_day"].dt.date < today]
    pool = finished if not finished.empty else candidates
    return int(pool["fiscal_year"].max())


def filter_lines(lines: pd.DataFrame, fiscal_year: int, reps=None, regions=None, channels=None, courses=None) -> pd.DataFrame:
    out = lines[lines["fiscal_year"] == fiscal_year]
    for column, chosen in (("rep_name", reps), ("region", regions), ("channel_type", channels), ("course_name", courses)):
        if chosen:
            out = out[out[column].isin(chosen)]
    return out


def rep_vs_target(lines: pd.DataFrame, targets: pd.DataFrame, fiscal_year: int, reps=None) -> pd.DataFrame:
    """Actual vs. target per rep for one fiscal year. Targets exist per rep and year only,
    so this ignores the region/channel/course filters on purpose."""
    year_targets = targets[targets["fiscal_year"] == fiscal_year][["rep_id", "rep_name", "annual_target"]]
    actual = (
        lines[lines["fiscal_year"] == fiscal_year]
        .groupby(["rep_id", "rep_name"], as_index=False)["amount"].sum()
        .rename(columns={"amount": "actual"})
    )
    out = year_targets.merge(actual, on=["rep_id", "rep_name"], how="outer")
    out["actual"] = out["actual"].fillna(0.0)
    out = out.rename(columns={"annual_target": "target"})
    out["pct_of_target"] = (out["actual"] / out["target"] * 100).where(out["target"] > 0).round(1)
    if reps:
        out = out[out["rep_name"].isin(reps)]
    return out.sort_values("rep_id").reset_index(drop=True)


def monthly_revenue(lines: pd.DataFrame, fiscal_years: pd.DataFrame, fiscal_year: int) -> pd.DataFrame:
    """Revenue per month of the fiscal year, with empty months shown as 0."""
    fy = fiscal_years[fiscal_years["fiscal_year"] == fiscal_year].iloc[0]
    months = pd.date_range(fy["first_day"], fy["last_day"], freq="MS")
    by_month = lines.groupby("month_start")["amount"].sum()
    out = pd.DataFrame({"month_start": months})
    out["revenue"] = out["month_start"].map(by_month).fillna(0.0)
    out["orders"] = out["month_start"].map(lines.groupby("month_start")["order_number"].nunique()).fillna(0).astype(int)
    return out


def revenue_by(lines: pd.DataFrame, column: str) -> pd.DataFrame:
    return (
        lines.groupby(column, as_index=False)
        .agg(revenue=("amount", "sum"), orders=("order_number", "nunique"), seats=("quantity", "sum"))
        .sort_values("revenue", ascending=False)
        .reset_index(drop=True)
    )


def kpis(lines: pd.DataFrame, rep_targets: pd.DataFrame) -> dict:
    target = float(rep_targets["target"].fillna(0).sum())
    actual_for_target = float(rep_targets["actual"].sum())
    return {
        "revenue": float(lines["amount"].sum()),
        "orders": int(lines["order_number"].nunique()),  # one order can have several lines
        "seats": int(lines["quantity"].sum()),
        "target": target,
        "pct_of_target": round(actual_for_target / target * 100, 1) if target else None,
    }
```

The app has three pages. `dashboard/app.py` is the entry point and navigation; the Sales page is the original dashboard.

**`dashboard/app.py`**

```python
"""Agentic Analytics dashboard (hosted at https://agentic-dashboard.praponb.com behind Cloudflare Access).

Run locally from the project root:
    uv sync --group dashboard
    uv run --group dashboard streamlit run dashboard/app.py

Locally it listens on http://127.0.0.1:8501 only (see .streamlit/config.toml); the hosted copy
(Dockerfile.dashboard, deploy/) is reachable only through a Cloudflare Access login.

Pages:
    Sales                 sales_page.py   the dbt marts in warehouse.duckdb (default page)
    Source database       source_page.py  the source PostgreSQL, read-only: tables, diagram, rows, activity
    Data flow & BI tools  flow_page.py    pipeline status, Cube row-level security, links to Metabase and Cube
"""

import streamlit as st

st.set_page_config(page_title="Agentic Analytics Dashboard", page_icon="📊", layout="wide")

st.navigation([
    st.Page("sales_page.py", title="Sales", icon=":material/bar_chart:", default=True),
    st.Page("source_page.py", title="Source database", icon=":material/database:", url_path="source"),
    st.Page("flow_page.py", title="Data flow & BI tools", icon=":material/account_tree:", url_path="flow"),
]).run()
```

**`dashboard/sales_page.py`**

```python
"""Sales page of the dashboard (the default page; dashboard/app.py is the entry point).

Shows every row in the warehouse, with no row-level security. For per-user dashboards use
Metabase via Cube (see the "Data flow & BI tools" page).
"""

from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))
import data  # noqa: E402  (local module next to this file)

# Categorical slots 1-2 (blue, orange), dark-surface steps. This pair passes the palette
# checks (lightness, chroma, colour-blind separation, 3:1 contrast) on BOTH the light and the
# dark theme, so it needs no theme detection. Single-series charts use blue alone.
BLUE, ORANGE = "#3987e5", "#d95926"
THB = ",.0f"


@st.cache_data(ttl=60, show_spinner=False)
def load(mtime: float):
    """Cached for 60 s and per file version (mtime), so a new dbt build shows up on refresh."""
    return data.load_sales_lines(), data.load_targets(), data.load_fiscal_years()


def fmt_thb(value: float) -> str:
    return f"฿{value:,.0f}"


st.title("Agentic Analytics Dashboard")
st.caption("agentic-dashboard.praponb.com · sales from the dbt marts in warehouse.duckdb")

note = data.refresh_note(data.refresh_status(), datetime.now(data.BANGKOK))
if note:
    level, text = note
    (st.caption if level == "ok" else st.warning)(text)

path = data.warehouse_path()
try:
    lines, targets, fiscal_years = load(path.stat().st_mtime if path.exists() else 0.0)
except data.WarehouseUnavailable as exc:
    st.error(str(exc))
    st.stop()

if lines.empty:
    st.warning("marts.fact_sales has no rows yet.")
    st.stop()

# ---- Filters: one row above the charts -------------------------------------------------
years = sorted(lines["fiscal_year"].unique().tolist())
labels = dict(zip(fiscal_years["fiscal_year"], fiscal_years["fiscal_year_label"]))
today = date.today()
default_year = data.default_fiscal_year(fiscal_years, lines, today)


def year_label(fy: int) -> str:
    row = fiscal_years[fiscal_years["fiscal_year"] == fy]
    in_progress = not row.empty and row.iloc[0]["first_day"].date() <= today <= row.iloc[0]["last_day"].date()
    return labels.get(fy, f"FY{fy}") + (" (in progress)" if in_progress else "")


f1, f2, f3, f4, f5 = st.columns([1.1, 1.6, 1.6, 1.3, 1.8])
fiscal_year = f1.selectbox("Fiscal year", years, index=years.index(default_year), format_func=year_label, key="fy")
reps = f2.multiselect("Sales rep", sorted(lines["rep_name"].unique()), placeholder="All reps", key="reps")
regions = f3.multiselect("Region", sorted(lines["region"].unique()), placeholder="All regions", key="regions")
channels = f4.multiselect("Channel", sorted(lines["channel_type"].unique()), placeholder="All channels", key="channels")
courses = f5.multiselect("Course", sorted(lines["course_name"].unique()), placeholder="All courses", key="courses")

selected = data.filter_lines(lines, fiscal_year, reps, regions, channels, courses)
rep_targets = data.rep_vs_target(lines, targets, fiscal_year, reps)
k = data.kpis(selected, rep_targets)

# ---- KPI tiles -------------------------------------------------------------------------
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Revenue", fmt_thb(k["revenue"]))
m2.metric("Orders", f"{k['orders']:,}")
m3.metric("Seats sold", f"{k['seats']:,}")
m4.metric("Target", fmt_thb(k["target"]) if k["target"] else "No target")
m5.metric("% of target", f"{k['pct_of_target']:.1f}%" if k["pct_of_target"] is not None else "–")
if regions or channels or courses:
    st.caption("Target and % of target are set per rep and fiscal year, so they ignore the region, channel and course filters.")

# ---- Actual vs target | monthly trend -----------------------------------------------------
left, right = st.columns(2)

with left:
    st.subheader("Actual vs. target by rep")
    if rep_targets.empty:
        st.info("No reps or targets for this selection.")
    else:
        long = rep_targets.melt(
            id_vars=["rep_name", "pct_of_target"], value_vars=["actual", "target"], var_name="measure", value_name="thb"
        )
        long["measure"] = long["measure"].map({"actual": "Actual", "target": "Target"})
        bars = (
            alt.Chart(long)
            .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
            .encode(
                x=alt.X("rep_name:N", title=None, axis=alt.Axis(labelAngle=0)),
                xOffset=alt.XOffset("measure:N", scale=alt.Scale(paddingInner=0.08)),
                y=alt.Y("thb:Q", title="THB", axis=alt.Axis(format="~s")),
                color=alt.Color(
                    "measure:N",
                    scale=alt.Scale(domain=["Actual", "Target"], range=[BLUE, ORANGE]),
                    legend=alt.Legend(title=None, orient="top"),
                ),
                tooltip=[
                    alt.Tooltip("thb:Q", title="THB", format=THB),
                    alt.Tooltip("measure:N", title="Measure"),
                    alt.Tooltip("rep_name:N", title="Rep"),
                    alt.Tooltip("pct_of_target:Q", title="% of target", format=".1f"),
                ],
            )
            .properties(height=320)
        )
        st.altair_chart(bars, width="stretch")

with right:
    st.subheader("Revenue by month")
    monthly = data.monthly_revenue(selected, fiscal_years, fiscal_year)
    hover = alt.selection_point(fields=["month_start"], nearest=True, on="pointerover", empty=False, clear="pointerout")
    base = alt.Chart(monthly).encode(x=alt.X("month_start:T", title=None, axis=alt.Axis(format="%b %Y", labelAngle=0, tickCount="month")))
    line = base.mark_line(strokeWidth=2, color=BLUE).encode(y=alt.Y("revenue:Q", title="THB", axis=alt.Axis(format="~s")))
    points = base.mark_point(filled=True, size=70, color=BLUE).encode(
        y="revenue:Q", opacity=alt.condition(hover, alt.value(1), alt.value(0))
    )
    rule = (
        base.mark_rule(strokeWidth=1, color="gray")
        .encode(
            opacity=alt.condition(hover, alt.value(0.6), alt.value(0)),
            tooltip=[
                alt.Tooltip("revenue:Q", title="Revenue (THB)", format=THB),
                alt.Tooltip("orders:Q", title="Orders"),
                alt.Tooltip("month_start:T", title="Month", format="%B %Y"),
            ],
        )
        .add_params(hover)
    )
    st.altair_chart((line + points + rule).properties(height=320), width="stretch")


# ---- Breakdowns --------------------------------------------------------------------------
def breakdown(df: pd.DataFrame, column: str, title: str) -> alt.Chart:
    return (
        alt.Chart(df)
        .mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4, color=BLUE)
        .encode(
            y=alt.Y(f"{column}:N", sort="-x", title=None),
            x=alt.X("revenue:Q", title="THB", axis=alt.Axis(format="~s")),
            tooltip=[
                alt.Tooltip("revenue:Q", title="Revenue (THB)", format=THB),
                alt.Tooltip(f"{column}:N", title=title),
                alt.Tooltip("orders:Q", title="Orders"),
                alt.Tooltip("seats:Q", title="Seats"),
            ],
        )
        .properties(height=alt.Step(28))  # fixed px per bar: every label fits, however few bars
    )


c1, c2, c3 = st.columns([1.4, 1, 1])
for col, column, title in ((c1, "course_name", "Course"), (c2, "region", "Region"), (c3, "channel_type", "Channel")):
    with col:
        st.subheader(f"Revenue by {title.lower()}")
        table = data.revenue_by(selected, column)
        if table.empty:
            st.info("No sales for this selection.")
        else:
            st.altair_chart(breakdown(table, column, title), width="stretch")

# ---- Table view ------------------------------------------------------------------------------
st.subheader(f"Order lines ({len(selected):,})")
detail = selected[["sale_date", "order_number", "rep_name", "course_name", "region", "channel_type", "quantity", "unit_price", "amount"]]
st.dataframe(
    detail,
    hide_index=True,
    width="stretch",
    column_config={
        "sale_date": st.column_config.DateColumn("Date", format="YYYY-MM-DD"),
        "order_number": "Order",
        "rep_name": "Rep",
        "course_name": "Course",
        "region": "Region",
        "channel_type": "Channel",
        "quantity": st.column_config.NumberColumn("Seats"),
        "unit_price": st.column_config.NumberColumn("Unit price (THB)", format="%,.0f"),
        "amount": st.column_config.NumberColumn("Amount (THB)", format="%,.0f"),
    },
)
st.download_button(
    "Download CSV",
    detail.to_csv(index=False).encode("utf-8"),
    file_name=f"sales_{labels.get(fiscal_year, fiscal_year)}.csv",
    mime="text/csv",
)

updated = datetime.fromtimestamp(path.stat().st_mtime).astimezone()
st.caption(
    f"Data: {path.name}, last built {updated:%Y-%m-%d %H:%M %Z}. "
    "No row-level security: this page shows every row, so keep it on 127.0.0.1 or behind a login."
)
```

**`tests/test_dashboard.py`**

```python
"""Tests for the local Streamlit dashboard (dashboard/). Skipped unless the dashboard
dependency group is installed:  uv sync --group dashboard && uv run pytest tests/test_dashboard.py

Uses a small synthetic warehouse (same marts columns as the dbt project), so it does not
need a dbt build.
"""

import json
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import duckdb
import pytest

pytest.importorskip("pandas")
pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
APP = PROJECT / "dashboard" / "app.py"
sys.path.insert(0, str(PROJECT / "dashboard"))
import data  # noqa: E402

# FY2026 = Oct 2025 - Sep 2026 (fiscal year named by the year it ends in)
SALES = [
    # order line id, sale_date, rep_id, course, region, channel, qty, unit_price. Order = the part
    # before "-": O1 has two lines, so FY2026 has 4 lines in 3 orders.
    ("O1-1", "2025-10-05", "R1", "Course A", "Bangkok", "Public", 2, 1000.0),
    ("O1-2", "2025-10-05", "R1", "Course B", "Bangkok", "Public", 1, 500.0),
    ("O2-1", "2025-12-10", "R1", "Course B", "North", "In-house", 1, 5000.0),
    ("O3-1", "2026-03-15", "R2", "Course A", "Bangkok", "Hybrid", 3, 1000.0),
    ("O4-1", "2026-10-01", "R2", "Course B", "North", "Public", 1, 7000.0),  # FY2027
    ("O5-1", "2025-09-30", "R1", "Course A", "Bangkok", "Public", 1, 900.0),  # FY2025
]
TARGETS = [("R1", 2026, 10000.0), ("R2", 2026, 6000.0), ("R1", 2027, 12000.0), ("R2", 2027, 8000.0)]


@pytest.fixture()
def warehouse(tmp_path, monkeypatch):
    path = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA marts")
    con.execute(
        """
        CREATE TABLE marts.dim_date AS
        SELECT CAST(strftime(d, '%Y%m%d') AS INTEGER) AS date_key, CAST(d AS DATE) AS date_day,
               year(d) + CASE WHEN month(d) >= 10 THEN 1 ELSE 0 END AS fiscal_year,
               'FY' || (year(d) + CASE WHEN month(d) >= 10 THEN 1 ELSE 0 END) AS fiscal_year_label,
               ((month(d) + 2) % 12) + 1 AS fiscal_month_number
        FROM range(DATE '2024-10-01', DATE '2027-10-01', INTERVAL 1 DAY) t(d)
        """
    )
    con.execute("CREATE TABLE marts.dim_sales_rep (rep_id VARCHAR, rep_name VARCHAR)")
    con.execute("INSERT INTO marts.dim_sales_rep VALUES ('R1', 'Alice'), ('R2', 'Bob')")
    con.execute("CREATE TABLE marts.dim_course AS SELECT md5(n) AS course_id, n AS course_name FROM (VALUES ('Course A'), ('Course B')) v(n)")
    con.execute(
        """CREATE TABLE marts.fact_sales (order_id VARCHAR, sale_date DATE, date_key INTEGER, rep_id VARCHAR,
           course_id VARCHAR, region VARCHAR, channel_type VARCHAR, quantity INTEGER,
           unit_price DECIMAL(6,1), amount DECIMAL(6,1), order_number VARCHAR)"""
    )
    for order_id, day, rep, course, region, channel, qty, price in SALES:
        con.execute(
            "INSERT INTO marts.fact_sales VALUES (?, CAST(? AS DATE), CAST(strftime(CAST(? AS DATE), '%Y%m%d') AS INTEGER), ?, md5(?), ?, ?, ?, ?, ?, ?)",
            [order_id, day, day, rep, course, region, channel, qty, price, qty * price, order_id.split("-")[0]],
        )
    con.execute("CREATE TABLE marts.fact_sales_target (target_id VARCHAR, rep_id VARCHAR, fiscal_year INTEGER, annual_target DOUBLE)")
    for rep, fy, target in TARGETS:
        con.execute("INSERT INTO marts.fact_sales_target VALUES (?, ?, ?, ?)", [f"{rep}-{fy}", rep, fy, target])
    con.close()
    monkeypatch.setenv("DASHBOARD_DUCKDB_PATH", str(path))
    return path


def test_rep_vs_target_and_kpis(warehouse):
    lines, targets = data.load_sales_lines(), data.load_targets()
    reps = data.rep_vs_target(lines, targets, 2026)
    assert reps[["rep_name", "actual", "target", "pct_of_target"]].values.tolist() == [
        ["Alice", 7500.0, 10000.0, 75.0],
        ["Bob", 3000.0, 6000.0, 50.0],
    ]
    k = data.kpis(data.filter_lines(lines, 2026), reps)
    assert k == {"revenue": 10500.0, "orders": 3, "seats": 7, "target": 16000.0, "pct_of_target": 65.6}  # 4 lines, 3 orders


def test_filters_and_breakdowns(warehouse):
    lines = data.load_sales_lines()
    bangkok = data.filter_lines(lines, 2026, regions=["Bangkok"])
    assert sorted(bangkok["order_id"]) == ["O1-1", "O1-2", "O3-1"]
    assert data.revenue_by(bangkok, "region")["orders"].tolist() == [2]
    by_course = data.revenue_by(data.filter_lines(lines, 2026), "course_name")
    assert sorted(by_course[["course_name", "revenue"]].values.tolist()) == [["Course A", 5000.0], ["Course B", 5500.0]]


def test_monthly_revenue_has_all_twelve_fiscal_months(warehouse):
    lines, years = data.load_sales_lines(), data.load_fiscal_years()
    monthly = data.monthly_revenue(data.filter_lines(lines, 2026), years, 2026)
    assert len(monthly) == 12
    assert monthly["month_start"].iloc[0].strftime("%Y-%m") == "2025-10"  # fiscal year starts in October
    assert monthly["month_start"].iloc[-1].strftime("%Y-%m") == "2026-09"
    assert monthly["revenue"].sum() == 10500.0 and (monthly["revenue"] == 0).sum() == 9
    assert monthly.loc[0, "orders"] == 1  # October: one order with two lines


def test_default_fiscal_year_is_latest_finished_year(warehouse):
    lines, years = data.load_sales_lines(), data.load_fiscal_years()
    assert data.default_fiscal_year(years, lines, date(2026, 11, 24)) == 2026  # FY2027 still running
    assert data.default_fiscal_year(years, lines, date(2027, 12, 1)) == 2027


def test_connection_is_released_after_each_query(warehouse):
    data.load_sales_lines()
    con = duckdb.connect(str(warehouse))  # a writer (like dbt) can open the file right away
    con.close()


def test_app_renders_and_filters(warehouse):
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception and not at.error
    assert at.selectbox(key="fy").value in (2026, 2027)
    at.selectbox(key="fy").set_value(2026).run()
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Revenue"] == "฿10,500" and metrics["Orders"] == "3" and metrics["% of target"] == "65.6%"
    at.multiselect(key="regions").set_value(["North"]).run()
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Revenue"] == "฿5,000" and metrics["Target"] == "฿16,000"  # target ignores region
    assert not at.exception


def test_refresh_note():
    now = datetime(2026, 12, 2, 7, 30, tzinfo=timezone.utc)  # 14:30 Bangkok time
    assert data.refresh_note(None, now) is None
    ok = {"ok": True, "last_attempt": "2026-12-02T07:00:00Z", "last_success": "2026-12-02T07:00:05Z"}
    assert data.refresh_note(ok, now) == ("ok", "Data refreshed 14:00 Bangkok time (hourly).")
    assert data.refresh_note(ok | {"every_min": 15}, now) == ("ok", "Data refreshed 14:00 Bangkok time (every 15 min).")
    failed = ok | {"ok": False, "last_attempt": "2026-12-02T07:00:00Z", "last_success": "2026-12-02T06:00:05Z"}
    assert data.refresh_note(failed, now) == ("warn", "The last refresh at 14:00 failed; showing data from 13:00 Bangkok time.")
    stale = ok | {"last_success": "2026-12-01T03:00:00Z"}
    assert data.refresh_note(stale, now) == ("warn", "Data last refreshed 01 Dec 10:00 Bangkok time, which is over 2 h ago.")
    assert data.refresh_note({"started_at": "2026-12-02T07:29:00Z"}, now)[0] == "warn"


def test_app_shows_refresh_time(warehouse):
    stamp = datetime.now(timezone.utc).replace(microsecond=0)
    (warehouse.parent / "refresh_status.json").write_text(
        json.dumps({"ok": True, "last_success": stamp.isoformat().replace("+00:00", "Z")})
    )
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception and not at.warning
    assert any("Bangkok time (hourly)" in c.value for c in at.caption)


def test_app_reports_missing_warehouse(tmp_path, monkeypatch):
    monkeypatch.setenv("DASHBOARD_DUCKDB_PATH", str(tmp_path / "missing.duckdb"))
    at = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not at.exception
    assert at.error and "not found" in at.error[0].value


def test_app_reports_locked_warehouse(warehouse):
    # Another process holds a read-write connection, like a running dbt build or DBeaver.
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import duckdb, sys, time; c = duckdb.connect(sys.argv[1]); print('ready', flush=True); time.sleep(60)",
         str(warehouse)],
        stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "ready"
        at = AppTest.from_file(str(APP), default_timeout=60).run()
        assert not at.exception
        assert at.error and "locked" in at.error[0].value
    finally:
        holder.kill()
        holder.wait()
```

The tests build their own small warehouse, so they need no dbt run. Without Streamlit installed they skip themselves.

**Source database** page (read-only catalog, table diagram, row browser, daily activity) and **Data flow & BI tools** page (live pipeline status, Cube row-level security side by side, links to Metabase and Cube). Locally, with no source or Cube configured, both pages say so instead of failing:

**`dashboard/source.py`**

```python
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
```

**`dashboard/source_page.py`**

```python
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
```

**`dashboard/bi.py`**

```python
"""Cube and Metabase helpers for the dashboard's "Data flow & BI tools" page (hosted copy).

Cube: REST queries signed with CUBEJS_API_SECRET (HS256 JWT, 5-minute expiry). The token's claims
are Cube's security context, so {"role": "admin"} sees every row and {"rep_id": "REP01"} only
Boonsom's: the same row-level security Metabase goes through (docker/cube_schema/cube.js).
Standard library only. Nothing here is configured when running locally; the page says so.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request


class BiUnavailable(RuntimeError):
    pass


def cube_configured() -> bool:
    return bool(os.environ.get("CUBE_API_URL") and os.environ.get("CUBEJS_API_SECRET"))


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def jwt(claims: dict, secret: str, ttl_s: int = 300, now: float | None = None) -> str:
    payload = dict(claims, iat=int(now or time.time()), exp=int(now or time.time()) + ttl_s)
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


def cube_load(query: dict, security_context: dict, wait_s: float = 20) -> list[dict]:
    """Rows of a Cube REST query, run with the given security context."""
    if not cube_configured():
        raise BiUnavailable("Cube is not configured (CUBE_API_URL / CUBEJS_API_SECRET).")
    url = os.environ["CUBE_API_URL"].rstrip("/") + "/load?" + urllib.parse.urlencode({"query": json.dumps(query)})
    token = jwt(security_context, os.environ["CUBEJS_API_SECRET"])
    deadline = time.monotonic() + wait_s
    while True:
        request = urllib.request.Request(url, headers={"Authorization": token})
        try:
            with urllib.request.urlopen(request, timeout=wait_s) as response:
                body = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise BiUnavailable(f"Cube refused the query (HTTP {exc.code}): {detail}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise BiUnavailable(f"Cube is not reachable: {exc}") from None
        if body.get("error") == "Continue wait" and time.monotonic() < deadline:
            time.sleep(0.5)
            continue
        if "error" in body:
            raise BiUnavailable(f"Cube error: {body['error']}")
        return body.get("data", [])


def ping(url: str, timeout: float = 4) -> tuple[bool, str]:
    """(ok, detail) for a health URL: HTTP 200 counts as up."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status == 200, f"HTTP {response.status}"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, str(getattr(exc, "reason", exc))


def current_fiscal_year(today) -> int:
    """October-September, named by the year it ends in: Dec 2026 -> FY2027."""
    return today.year + (1 if today.month >= 10 else 0)
```

**`dashboard/flow_page.py`**

```python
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
ADMIN_EMAIL = os.environ.get("MB_ADMIN_EMAIL", "admin@praponb.com")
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
        f"- `{ADMIN_EMAIL}`: every rep (collection *Sales: all reps*)\n"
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
        "(cube.js). It runs in **production mode**: there is no Playground, and every query must carry "
        "a signed security context. Metabase and the comparison below go through it."
    )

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
```

**`tests/test_dashboard_pages.py`**

```python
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
```

The scheduled refresh job (hosted copy, Section 11.3) and its tests. The tests replace the extract and dbt steps with tiny fake commands:

**`scripts/refresh_warehouse.py`**

```python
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
```

**`tests/test_refresh_warehouse.py`**

```python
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
```

The PostgreSQL extract (for real data). It attaches the source **read-only** through libpq's `PG*` variables, so no password is ever put in a connection string. It runs a mapping file (`scripts/postgres_mapping.sql`, specific to each deployment) that must create the views `sales` and `targets`. It then writes the same two files as the mock generator, so dbt and the dashboard don't change. `--inspect` lists the source's tables and columns, never row values. The tests use a DuckDB file in place of Postgres:

**`scripts/extract_postgres.py`**

```python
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
```

**`scripts/postgres_mapping.sql`**

```sql
-- Maps the PostgreSQL source (attached read-only as `src`) onto the dashboard's two inputs.
-- Run in DuckDB by scripts/extract_postgres.py; it must create the views `sales` and `targets`.
-- Written for the demo ERP in deploy/demo-postgres/. Adjust this file for a different source.

-- One row per order line; cancelled orders are left out.
-- Discounts are folded into unit_price, because the marts model amount = quantity x unit_price.
CREATE VIEW sales AS
SELECT
    o.order_number || '-' || l.line_no                                        AS "Order ID",
    CAST(timezone('Asia/Bangkok', o.ordered_at) AS DATE)                       AS sale_date,
    r.rep_code                                                                 AS rep_id,
    r.first_name                                                               AS rep_name,
    g.region_name                                                              AS region,      -- the customer's region
    c.title                                                                    AS course_name,
    CASE o.channel WHEN 'PUBLIC' THEN 'Public' WHEN 'INHOUSE' THEN 'In-house' WHEN 'HYBRID' THEN 'Hybrid' END
                                                                               AS channel_type,
    l.seats                                                                    AS quantity,
    CAST(round(l.unit_price * (1 - l.discount_pct / 100), 2) AS DECIMAL(12, 2)) AS unit_price,
    CAST(l.seats * round(l.unit_price * (1 - l.discount_pct / 100), 2) AS DECIMAL(14, 2)) AS amount,
    o.order_number                                                             AS order_number
FROM src.sales.order_lines l
JOIN src.sales.orders      o USING (order_id)
JOIN src.sales.sales_reps  r ON r.rep_code = o.rep_code
JOIN src.sales.customers   k ON k.customer_id = o.customer_id
JOIN src.sales.regions     g ON g.region_id = k.region_id
JOIN src.sales.courses     c ON c.course_code = l.course_code
WHERE o.status <> 'cancelled';

CREATE VIEW targets AS
SELECT t.rep_code AS rep_id, r.first_name AS rep_name, CAST(t.fiscal_year AS INTEGER) AS fiscal_year,
       CAST(t.target_thb AS DOUBLE) AS annual_target
FROM src.sales.rep_targets t
JOIN src.sales.sales_reps r USING (rep_code);
```

**`tests/test_extract_postgres.py`**

```python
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
```

**Cube and the marts publish (differ from the reference project):** the Cube model counts orders as distinct `order_number` (with `line_count` for lines) and adds `fiscal_year`; the publish script builds the tables in `marts_staging` and swaps them in with one `DO` block (one transaction), then grants read access to `PUBLISH_GRANT_TO`. The hosted refresher runs it after every refresh (`REFRESH_PUBLISH_CMD`); a failed publish is recorded but does not fail the refresh.

**`docker/cube_schema/model/sales.yml`**

```yaml
cubes:
  - name: Sales
    sql_table: marts.fact_sales
    description: "Sales transactions (grain: one row per order line)"

    joins:
      - name: SalesReps
        sql: "{CUBE}.rep_id = {SalesReps}.rep_id"
        relationship: many_to_one

      - name: Courses
        sql: "{CUBE}.course_id = {Courses}.course_id"
        relationship: many_to_one

    measures:
      - name: total_revenue
        sql: amount
        type: sum
        title: "Total Revenue (THB)"
        description: "Order line revenue in Thai Baht (quantity x unit price; the hosted source folds discounts into the unit price)"

      - name: order_count
        sql: order_number
        type: count_distinct
        title: "Order Count"
        description: "Distinct orders (one order can have several lines)"

      - name: line_count
        sql: order_id
        type: count_distinct
        title: "Order Lines"

      - name: total_quantity
        sql: quantity
        type: sum
        title: "Seats / Units Sold"

    dimensions:
      - name: order_id
        sql: order_id
        type: string
        primary_key: true
        public: true

      - name: order_number
        sql: order_number
        type: string
        title: "Order"

      - name: sale_date
        sql: sale_date
        type: time
        title: "Sale Date"

      - name: fiscal_year
        sql: "EXTRACT(YEAR FROM {CUBE}.sale_date) + CASE WHEN EXTRACT(MONTH FROM {CUBE}.sale_date) >= 10 THEN 1 ELSE 0 END"
        type: number
        title: "Fiscal Year"
        description: "October-September, named by the year it ends in (FY2026 = Oct 2025 - Sep 2026)"

      - name: course_id
        sql: course_id
        type: string

      - name: rep_id
        sql: rep_id
        type: string
        description: "Sales rep key (row-level security filter)"

      - name: region
        sql: region
        type: string

      - name: channel_type
        sql: channel_type
        type: string
        description: "Training delivery channel: Public (individual seats), In-house (corporate), or Hybrid"

  - name: SalesReps
    sql_table: marts.dim_sales_rep
    description: "Sales rep dimension"

    dimensions:
      - name: rep_id
        sql: rep_id
        type: string
        primary_key: true
        public: true

      - name: rep_name
        sql: rep_name
        type: string

  - name: Courses
    sql_table: marts.dim_course
    description: "Course dimension"

    dimensions:
      - name: course_id
        sql: course_id
        type: string
        primary_key: true

      - name: course_name
        sql: course_name
        type: string

  - name: SalesTargets
    sql_table: marts.fact_sales_target
    description: "Annual sales target per rep and fiscal year (THB)"

    joins:
      - name: SalesReps
        sql: "{CUBE}.rep_id = {SalesReps}.rep_id"
        relationship: many_to_one

    measures:
      - name: annual_target
        sql: annual_target
        type: sum
        title: "Annual Target (THB)"

    dimensions:
      - name: target_id
        sql: target_id
        type: string
        primary_key: true

      - name: rep_id
        sql: rep_id
        type: string

      - name: fiscal_year
        sql: fiscal_year
        type: number
```

**`scripts/publish_marts_to_postgres.py`**

```python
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
```

Metabase setup (idempotent, standard library only; run by the `metabase-setup` service on every deploy):

**`scripts/setup_metabase.py`**

```python
"""Set up the hosted Metabase (agentic-metabase.praponb.com) for the demo. Idempotent.

Run by the one-shot `metabase-setup` service in deploy/docker-compose.yml on every deploy:
    python scripts/setup_metabase.py

What it makes sure exists (looked up by name, created if missing, updated if present):
  * the admin account (first run only: Metabase's setup wizard, done through the API)
  * two connections to Cube's SQL API (Postgres protocol, cube:15432 inside the Compose network):
      "Sales via Cube (all reps)"     Cube user `admin`: every row
      "Sales via Cube (Boonsom only)" Cube user `rep01`: Cube's row-level security keeps REP01 rows
  * the group "Rep: Boonsom (REP01)" and the user Boonsom in it
  * two collections with the same starter questions and dashboard, one per connection
  * permissions: Boonsom's group may query only the Boonsom connection and see only its collection;
    "All Users" may not query either connection or see either collection. Admins see everything.
Then it logs in as Boonsom and checks that the restriction holds (exit 1 if it doesn't).

Environment: MB_URL (default http://metabase:3000), MB_ADMIN_PASSWORD, MB_REP01_PASSWORD,
CUBE_SQL_ADMIN_PASSWORD, CUBE_SQL_REP01_PASSWORD; optional MB_ADMIN_EMAIL, MB_REP01_EMAIL,
CUBE_SQL_HOST, CUBE_SQL_PORT. Passwords are never printed. Standard library only.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

MB_URL = os.environ.get("MB_URL", "http://metabase:3000").rstrip("/")
ADMIN_EMAIL = os.environ.get("MB_ADMIN_EMAIL", "admin@praponb.com")
REP_EMAIL = os.environ.get("MB_REP01_EMAIL", "boonsom@praponb.com")
CUBE_HOST = os.environ.get("CUBE_SQL_HOST", "cube")
CUBE_PORT = int(os.environ.get("CUBE_SQL_PORT", "15432"))

ADMIN_DB = "Sales via Cube (all reps)"
REP_DB = "Sales via Cube (Boonsom only)"
REP_GROUP = "Rep: Boonsom (REP01)"
ADMIN_COLLECTION = "Sales: all reps (via Cube)"
REP_COLLECTION = "Boonsom (REP01): own sales only (via Cube)"
ADMIN_DASHBOARD = "Sales overview: all reps"
REP_DASHBOARD = "Sales overview: Boonsom only"

# Current fiscal year (October-September, named by its end year): Oct 2026 + 3 months = Jan 2027.
CURRENT_FY = "EXTRACT(YEAR FROM NOW() + INTERVAL '3 months')"

# Starter questions: native SQL for Cube's SQL API (MEASURE() = a Cube measure). The same SQL runs on
# both connections; Cube's row-level security decides which rows each one sees.
# (name, sql, display, visualization_settings, (col, row, width, height) on the 24-column grid)
QUESTIONS = [
    ("Revenue, current fiscal year",
     f"SELECT MEASURE(total_revenue) AS \"Revenue (THB)\" FROM Sales WHERE fiscal_year = {CURRENT_FY}",
     "scalar", {"scalar.prefix": "฿ ", "scalar.compact_primary_number": False}, (0, 0, 6, 3)),
    ("Orders, current fiscal year",
     f"SELECT MEASURE(order_count) AS \"Orders\" FROM Sales WHERE fiscal_year = {CURRENT_FY}",
     "scalar", {}, (6, 0, 6, 3)),
    ("Seats sold, current fiscal year",
     f"SELECT MEASURE(total_quantity) AS \"Seats\" FROM Sales WHERE fiscal_year = {CURRENT_FY}",
     "scalar", {}, (12, 0, 6, 3)),
    ("Target, current fiscal year",
     f"SELECT MEASURE(annual_target) AS \"Target (THB)\" FROM SalesTargets WHERE fiscal_year = {CURRENT_FY}",
     "scalar", {"scalar.prefix": "฿ ", "scalar.compact_primary_number": False}, (18, 0, 6, 3)),
    ("Revenue by month",
     "SELECT DATE_TRUNC('month', sale_date) AS \"Month\", MEASURE(total_revenue) AS \"Revenue (THB)\" "
     "FROM Sales GROUP BY 1 ORDER BY 1",
     "line", {"graph.dimensions": ["Month"], "graph.metrics": ["Revenue (THB)"]}, (0, 3, 12, 7)),
    ("Revenue and orders by fiscal year",
     "SELECT CAST(fiscal_year AS INTEGER) AS \"Fiscal year\", MEASURE(total_revenue) AS \"Revenue (THB)\", "
     "MEASURE(order_count) AS \"Orders\" FROM Sales GROUP BY 1 ORDER BY 1",
     "bar", {"graph.dimensions": ["Fiscal year"], "graph.metrics": ["Revenue (THB)"], "graph.x_axis.scale": "ordinal"},
     (12, 3, 12, 7)),
    ("Revenue by rep, current fiscal year",
     "SELECT SalesReps.rep_name AS \"Rep\", MEASURE(Sales.total_revenue) AS \"Revenue (THB)\" "
     f"FROM Sales CROSS JOIN SalesReps WHERE Sales.fiscal_year = {CURRENT_FY} GROUP BY 1 ORDER BY 2 DESC",
     "row", {"graph.dimensions": ["Rep"], "graph.metrics": ["Revenue (THB)"]}, (0, 10, 8, 7)),
    ("Revenue by course, current fiscal year",
     "SELECT Courses.course_name AS \"Course\", MEASURE(Sales.total_revenue) AS \"Revenue (THB)\" "
     f"FROM Sales CROSS JOIN Courses WHERE Sales.fiscal_year = {CURRENT_FY} GROUP BY 1 ORDER BY 2 DESC",
     "row", {"graph.dimensions": ["Course"], "graph.metrics": ["Revenue (THB)"]}, (8, 10, 8, 7)),
    ("Revenue by channel, current fiscal year",
     "SELECT channel_type AS \"Channel\", MEASURE(total_revenue) AS \"Revenue (THB)\" "
     f"FROM Sales WHERE fiscal_year = {CURRENT_FY} GROUP BY 1 ORDER BY 2 DESC",
     "pie", {"pie.dimension": "Channel", "pie.metric": "Revenue (THB)"}, (16, 10, 8, 7)),
]


class SetupError(RuntimeError):
    pass


def _secrets() -> list[str]:
    names = ("MB_ADMIN_PASSWORD", "MB_REP01_PASSWORD", "CUBE_SQL_ADMIN_PASSWORD", "CUBE_SQL_REP01_PASSWORD")
    return [os.environ[n] for n in names if os.environ.get(n)]


def redact(text: str) -> str:
    for secret in _secrets():
        text = text.replace(secret, "***")
    return text


def need(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise SetupError(f"{name} is not set")
    return value


def log(message: str) -> None:
    print(f"metabase-setup: {message}", flush=True)


class Api:
    def __init__(self, base: str):
        self.base = base
        self.session: str | None = None

    def call(self, method: str, path: str, body: object | None = None, ok_codes: tuple[int, ...] = ()):
        """JSON request. Raises SetupError on HTTP errors, except codes in ok_codes, which are
        returned as ("http-error", code) so callers can check for an expected refusal."""
        headers = {"Content-Type": "application/json"}
        if self.session:
            headers["X-Metabase-Session"] = self.session
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in ok_codes:
                return ("http-error", exc.code)
            detail = exc.read().decode("utf-8", "replace")[:600]
            raise SetupError(f"{method} {path}: HTTP {exc.code}: {redact(detail)}") from None
        except (urllib.error.URLError, TimeoutError) as exc:
            raise SetupError(f"{method} {path}: {exc}") from None
        return json.loads(raw) if raw else None

    def login(self, email: str, password: str) -> None:
        self.session = None
        self.session = self.call("POST", "/api/session", {"username": email, "password": password})["id"]


def wait_until_ready(api: Api, minutes: float = 10) -> None:
    deadline = time.monotonic() + minutes * 60
    while True:
        try:
            if (api.call("GET", "/api/health") or {}).get("status") == "ok":
                return
        except SetupError:
            pass
        if time.monotonic() > deadline:
            raise SetupError(f"Metabase at {api.base} not ready after {minutes:g} min")
        time.sleep(5)


def ensure_admin(api: Api, password: str) -> None:
    props = api.call("GET", "/api/session/properties")
    if not props.get("has-user-setup"):
        api.call("POST", "/api/setup", {
            "token": props["setup-token"],
            "user": {"first_name": "Admin", "last_name": "(demo)", "email": ADMIN_EMAIL,
                     "password": password, "site_name": "Agentic Analytics"},
            "prefs": {"site_name": "Agentic Analytics", "site_locale": "en", "allow_tracking": False},
        })
        log(f"created the admin account {ADMIN_EMAIL}")
    api.login(ADMIN_EMAIL, password)
    for key, value in (("report-timezone", "Asia/Bangkok"), ("enable-public-sharing", False), ("site-name", "Agentic Analytics")):
        api.call("PUT", f"/api/setting/{key}", {"value": value})


def ensure_database(api: Api, name: str, user: str, password: str) -> int:
    details = {"host": CUBE_HOST, "port": CUBE_PORT, "dbname": "db", "user": user, "password": password,
               "ssl": False, "tunnel-enabled": False, "advanced-options": False}
    existing = {d["name"]: d for d in api.call("GET", "/api/database")["data"]}
    if name in existing:
        db_id = existing[name]["id"]
        api.call("PUT", f"/api/database/{db_id}", {"details": details})  # keeps the password current
    else:
        db_id = api.call("POST", "/api/database", {"engine": "postgres", "name": name, "details": details,
                                                   "is_full_sync": True})["id"]
        log(f"connected '{name}' (Cube SQL user {user})")
    api.call("POST", f"/api/database/{db_id}/sync_schema")
    return db_id


def ensure_group(api: Api, name: str) -> int:
    groups = {g["name"]: g["id"] for g in api.call("GET", "/api/permissions/group")}
    if name in groups:
        return groups[name]
    log(f"created group '{name}'")
    return api.call("POST", "/api/permissions/group", {"name": name})["id"]


def ensure_user(api: Api, email: str, first: str, last: str, password: str, group_id: int) -> int:
    users = {u["email"].lower(): u for u in api.call("GET", "/api/user?status=all")["data"]}
    user = users.get(email.lower())
    if user is None:
        user = api.call("POST", "/api/user", {"first_name": first, "last_name": last, "email": email})
        log(f"created user {email}")
    elif not user.get("is_active", True):
        api.call("PUT", f"/api/user/{user['id']}/reactivate")
    user_id = user["id"]
    api.call("PUT", f"/api/user/{user_id}/password", {"password": password})
    memberships = api.call("GET", "/api/permissions/membership").get(str(user_id), [])
    if group_id not in {m["group_id"] for m in memberships}:
        api.call("POST", "/api/permissions/membership", {"group_id": group_id, "user_id": user_id})
    return user_id


def ensure_collection(api: Api, name: str, description: str) -> int:
    for c in api.call("GET", "/api/collection"):
        if c.get("name") == name and not c.get("personal_owner_id") and not c.get("archived") and c.get("id") != "root":
            return c["id"]
    log(f"created collection '{name}'")
    return api.call("POST", "/api/collection", {"name": name, "description": description, "parent_id": None})["id"]


def _items(api: Api, collection_id: int, model: str) -> dict[str, int]:
    data = api.call("GET", f"/api/collection/{collection_id}/items?models={model}")
    rows = data["data"] if isinstance(data, dict) else data
    return {r["name"]: r["id"] for r in rows}


def ensure_dashboard(api: Api, collection_id: int, db_id: int, name: str, description: str) -> tuple[int, list[int]]:
    cards = _items(api, collection_id, "card")
    card_ids, dashcards = [], []
    for i, (title, sql, display, viz, (col, row, width, height)) in enumerate(QUESTIONS):
        body = {
            "name": title, "display": display, "visualization_settings": viz, "collection_id": collection_id,
            "dataset_query": {"type": "native", "native": {"query": sql, "template-tags": {}}, "database": db_id},
        }
        if title in cards:
            card_id = cards[title]
            api.call("PUT", f"/api/card/{card_id}", body)
        else:
            card_id = api.call("POST", "/api/card", body)["id"]
        card_ids.append(card_id)
        dashcards.append({"id": -(i + 1), "card_id": card_id, "col": col, "row": row, "size_x": width,
                          "size_y": height, "series": [], "parameter_mappings": [], "visualization_settings": {}})
    dashboards = _items(api, collection_id, "dashboard")
    if name in dashboards:
        dash_id = dashboards[name]
    else:
        dash_id = api.call("POST", "/api/dashboard", {"name": name, "description": description,
                                                      "collection_id": collection_id})["id"]
        log(f"created dashboard '{name}'")
    api.call("PUT", f"/api/dashboard/{dash_id}", {"dashcards": dashcards, "tabs": [], "description": description})
    return dash_id, card_ids


def set_permissions(api: Api, all_users: int, rep_group: int, admin_db: int, rep_db: int,
                    admin_coll: int, rep_coll: int) -> None:
    graph = api.call("GET", "/api/permissions/graph")
    no_queries = {"view-data": "unrestricted", "create-queries": "no"}
    full = {"view-data": "unrestricted", "create-queries": "query-builder-and-native"}
    groups = {
        str(all_users): {str(admin_db): no_queries, str(rep_db): no_queries},
        str(rep_group): {str(admin_db): no_queries, str(rep_db): full},
    }
    api.call("PUT", "/api/permissions/graph", {"revision": graph["revision"], "groups": groups})

    cgraph = api.call("GET", "/api/collection/graph")
    cgroups = {
        str(all_users): {"root": "none", str(admin_coll): "none", str(rep_coll): "none"},
        str(rep_group): {"root": "none", str(admin_coll): "none", str(rep_coll): "read"},
    }
    api.call("PUT", "/api/collection/graph", {"revision": cgraph["revision"], "groups": cgroups})


def verify_rep(rep_password: str, admin_db: int, admin_coll: int, rep_coll: int, rep_card: int) -> list[str]:
    """Log in as Boonsom and check what that account can and cannot reach."""
    api = Api(MB_URL)
    api.login(REP_EMAIL, rep_password)
    problems = []
    if api.call("GET", f"/api/collection/{admin_coll}", ok_codes=(403,)) != ("http-error", 403):
        problems.append("Boonsom can open the all-reps collection")
    if api.call("GET", f"/api/collection/{rep_coll}", ok_codes=(403,)) == ("http-error", 403):
        problems.append("Boonsom cannot open their own collection")
    probe = {"database": admin_db, "type": "native", "native": {"query": "SELECT MEASURE(total_revenue) FROM Sales"}}
    result = api.call("POST", "/api/dataset", probe, ok_codes=(202, 403))
    if not (result == ("http-error", 403) or (isinstance(result, dict) and result.get("status") == "failed")):
        problems.append("Boonsom can query the all-reps connection")
    rows = api.call("POST", f"/api/card/{rep_card}/query", {}, ok_codes=(202,))
    reps = {r[0] for r in rows.get("data", {}).get("rows", [])} if isinstance(rows, dict) else set()
    if reps != {"Boonsom"}:
        problems.append(f"Boonsom's 'Revenue by rep' shows {sorted(reps) or 'nothing'} instead of only Boonsom")
    return problems


def main() -> int:
    try:
        admin_pw, rep_pw = need("MB_ADMIN_PASSWORD"), need("MB_REP01_PASSWORD")
        cube_admin_pw, cube_rep_pw = need("CUBE_SQL_ADMIN_PASSWORD"), need("CUBE_SQL_REP01_PASSWORD")
        api = Api(MB_URL)
        wait_until_ready(api)
        ensure_admin(api, admin_pw)
        admin_db = ensure_database(api, ADMIN_DB, "admin", cube_admin_pw)
        rep_db = ensure_database(api, REP_DB, "rep01", cube_rep_pw)

        groups = {g["name"]: g["id"] for g in api.call("GET", "/api/permissions/group")}
        all_users = groups["All Users"]
        rep_group = ensure_group(api, REP_GROUP)
        ensure_user(api, REP_EMAIL, "Boonsom", "(REP01)", rep_pw, rep_group)

        admin_coll = ensure_collection(api, ADMIN_COLLECTION, "Every rep's sales, through Cube as the admin user.")
        rep_coll = ensure_collection(api, REP_COLLECTION,
                                     "The same questions through Cube as rep01: row-level security keeps only REP01 rows.")
        ensure_dashboard(api, admin_coll, admin_db, ADMIN_DASHBOARD,
                         "All reps. Same questions as the Boonsom dashboard; Cube decides which rows each sees.")
        _, rep_cards = ensure_dashboard(api, rep_coll, rep_db, REP_DASHBOARD,
                                        "Cube SQL user rep01: only Boonsom's (REP01) rows, enforced by Cube.")
        set_permissions(api, all_users, rep_group, admin_db, rep_db, admin_coll, rep_coll)

        by_rep = [i for i, q in enumerate(QUESTIONS) if q[0].startswith("Revenue by rep")][0]
        problems = verify_rep(rep_pw, admin_db, admin_coll, rep_coll, rep_cards[by_rep])
    except SetupError as exc:
        log(f"FAILED: {exc}")
        return 1
    if problems:
        for p in problems:
            log(f"CHECK FAILED: {p}")
        return 1
    log(f"ok: admin {ADMIN_EMAIL}, rep {REP_EMAIL}; Boonsom sees only REP01 rows and only their own collection")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

### 11.3 Hosting (Docker + Cloudflare Tunnel + Cloudflare Access)

```text
browser ─► Cloudflare Access (login) ─► Cloudflare Tunnel ─► tunnel ─┬─► dashboard:8501   agentic-dashboard
                                                                     ├─► metabase:3000    agentic-metabase
                                                                     └─► cube:4000        agentic-cube (API only)
source Postgres ─► refresher (every 15 min: extract ─► dbt build ─► validate ─► atomic swap) ─► volume `warehouse` ─► dashboard
                                   └─► publish marts ─► analytics-postgres ─► cube (RLS) ─► metabase (SQL API: admin / rep01)
```

The data lives in the `warehouse` volume, so it survives redeploys. On first start the refresher seeds the volume with the warehouse built into its image, then refreshes every 15 minutes, at :00, :15, :30 and :45 Bangkok time (`REFRESH_EVERY_MIN`). The extract step reads PostgreSQL (`REFRESH_EXTRACT_CMD: python scripts/extract_postgres.py`). Until a real database is connected, that is **`demo-postgres`**: a mock training-company ERP, loaded once when its volume is created. It holds about 50,000 order lines in 26,652 orders, from 3 January 2022 to 30 November 2026, with 500 customers, 8 reps and 10 courses. Reps join and leave and courses launch and retire over time; the generator only uses reps employed and courses on sale on each order's date. The **`demo-feeder`** service calls `sales.add_demo_orders()` 5 minutes before each refresh (:10, :25, :40 and :55), adding 1–2 orders, so every refresh shows new data. Its `FEED_*` settings control the timing and the number of orders. The database is reachable only on the server's `127.0.0.1:55432`, for psql or DBeaver over an SSH tunnel.

- **Secrets:** on first deploy, `deploy.sh` creates `deploy/demo-postgres.env` (superuser and reader passwords) and `deploy/source.env` (the refresher's read-only login), both mode 600. They are never copied, overwritten or committed, and never printed.
- **Healthy:** the database counts as healthy only once its init finished (the reader login is created last). If init fails, delete the `demo-pgdata` volume and deploy again.
- **Real database:**
  1. Put its read-only login into `deploy/source.env` on the server.
  2. Run `docker compose exec refresher python scripts/extract_postgres.py --inspect`.
  3. Adapt `scripts/postgres_mapping.sql`.
  4. Remove the `demo-postgres` and `demo-feeder` services and the refresher's `depends_on`, then deploy.
- **Metabase and Cube:** `analytics-postgres` holds the published marts (database `warehouse`, owner `marts_writer`, read by `cube_reader`) and Metabase's settings (`metabase_app`, owner `metabase`); it has no host port. Cube runs in production mode (`CUBEJS_DEV_MODE=false`, no Playground; `agentic-cube` reaches only its API, which needs a signed JWT, behind Cloudflare Access); its SQL API (`cube:15432`) is reachable only inside the Compose network. `metabase-setup` creates the admin (`MB_ADMIN_EMAIL` in `analytics.env`, default `admin@praponb.com`) and Boonsom (`boonsom@praponb.com`) accounts, both Cube connections, the group, permissions, two collections and two starter dashboards with the same nine questions, then checks Boonsom's restrictions. Their secrets live in `deploy/analytics.env` on the server (mode 600; `deploy.sh` adds any missing key with a random value and never changes an existing one). Read a Metabase password on the server with `grep MB_ADMIN_PASSWORD ~/agentic-dashboard/deploy/analytics.env`.
- **Date range:** `dim_date` covers fiscal years FY2020–FY2035 (1 October 2019 to 30 September 2035). Sales outside that range fail the `fact_sales` → `dim_date` relationships test, so the refresh stops instead of silently dropping rows.

**`deploy/demo-postgres/01_schema.sql`**

```sql
-- Demo source database for the hosted dashboard: a small training-company ERP.
-- Runs once, when the demo-postgres volume is first created (docker-entrypoint-initdb.d).
-- Shaped differently from the dashboard's input on purpose; scripts/postgres_mapping.sql maps it.

CREATE SCHEMA sales;

CREATE TABLE sales.regions (
    region_id   smallint PRIMARY KEY,
    region_name text NOT NULL UNIQUE
);

CREATE TABLE sales.sales_reps (
    rep_code       text PRIMARY KEY,
    first_name     text NOT NULL,
    last_name      text NOT NULL,
    email          text NOT NULL UNIQUE,
    home_region_id smallint NOT NULL REFERENCES sales.regions,
    hired_on       date NOT NULL,
    left_on        date,                          -- NULL while still employed
    is_active      boolean GENERATED ALWAYS AS (left_on IS NULL) STORED
);

CREATE TABLE sales.courses (
    course_code         text PRIMARY KEY,
    title               text NOT NULL UNIQUE,
    category            text NOT NULL,
    list_price_per_seat numeric(10,2) NOT NULL,  -- public / hybrid classes, per seat
    inhouse_price       numeric(10,2) NOT NULL,  -- private class at the customer, per session
    launched_on         date NOT NULL,
    retired_on          date                     -- NULL while still on sale
);

CREATE TABLE sales.customers (
    customer_id  integer PRIMARY KEY,
    company_name text NOT NULL UNIQUE,
    segment      text NOT NULL CHECK (segment IN ('Enterprise', 'SME', 'Government', 'Education')),
    region_id    smallint NOT NULL REFERENCES sales.regions,
    created_at   timestamptz NOT NULL
);

CREATE TABLE sales.orders (
    order_id     integer PRIMARY KEY,
    order_number text NOT NULL UNIQUE,
    customer_id  integer NOT NULL REFERENCES sales.customers,
    rep_code     text NOT NULL REFERENCES sales.sales_reps,
    channel      text NOT NULL CHECK (channel IN ('PUBLIC', 'INHOUSE', 'HYBRID')),
    status       text NOT NULL CHECK (status IN ('confirmed', 'invoiced', 'cancelled')),
    ordered_at   timestamptz NOT NULL
);

CREATE TABLE sales.order_lines (
    order_id     integer NOT NULL REFERENCES sales.orders ON UPDATE CASCADE,
    line_no      smallint NOT NULL,
    course_code  text NOT NULL REFERENCES sales.courses,
    seats        integer NOT NULL CHECK (seats > 0),
    unit_price   numeric(10,2) NOT NULL,          -- before discount
    discount_pct numeric(4,1) NOT NULL DEFAULT 0,
    PRIMARY KEY (order_id, line_no)
);

-- Fiscal year runs October-September and is named by its END year (FY2026 = Oct 2025 - Sep 2026).
CREATE TABLE sales.rep_targets (
    rep_code    text NOT NULL REFERENCES sales.sales_reps,
    fiscal_year smallint NOT NULL,
    target_thb  numeric(14,2) NOT NULL,
    PRIMARY KEY (rep_code, fiscal_year)
);

CREATE INDEX ON sales.orders (ordered_at);
CREATE INDEX ON sales.orders (rep_code);
```

**`deploy/demo-postgres/02_functions.sql`**

```sql
-- Order generator shared by the initial load (03_data.sql) and the demo feeder
-- (service `demo-feeder`, which calls sales.add_demo_orders() 5 minutes before each refresh).
-- CREATE OR REPLACE, so it can also be re-applied to an existing database:
--   docker compose exec -T demo-postgres psql -U postgres -d sales_demo < demo-postgres/02_functions.sql

-- Price list by year (2024 = 1.00).
CREATE OR REPLACE FUNCTION sales.price_factor(d date) RETURNS numeric LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN d < date '2023-01-01' THEN 0.90
                WHEN d < date '2024-01-01' THEN 0.95
                WHEN d < date '2026-01-01' THEN 1.00
                ELSE 1.05 END
$$;

-- Adds one random order at p_at with up to p_max_lines lines; returns the number of lines added.
-- Uses only customers that existed, reps employed and courses on sale at that date.
CREATE OR REPLACE FUNCTION sales.add_random_order(p_at timestamptz, p_max_lines int, p_status text)
RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    d       date := (p_at AT TIME ZONE 'Asia/Bangkok')::date;
    n       int;
    cust    record;
    rep     text;
    chan    text;
    n_lines int;
    added   int := 0;
    course  record;
    seats   int;
    price   numeric;
    disc    numeric;
    used    text[] := '{}';
BEGIN
    SELECT * INTO cust FROM sales.customers WHERE created_at <= p_at ORDER BY random() LIMIT 1;
    IF NOT FOUND THEN
        SELECT * INTO STRICT cust FROM sales.customers ORDER BY created_at LIMIT 1;
    END IF;
    -- 70% of deals go to a rep based in the customer's region; otherwise any rep (Boonsom, the senior
    -- rep, twice as likely). Only reps employed on that day.
    IF random() < 0.7 THEN
        SELECT rep_code INTO rep FROM sales.sales_reps
        WHERE home_region_id = cust.region_id AND hired_on <= d AND (left_on IS NULL OR left_on > d)
        ORDER BY random() LIMIT 1;
    END IF;
    IF rep IS NULL THEN
        SELECT rep_code INTO rep FROM sales.sales_reps
        WHERE hired_on <= d AND (left_on IS NULL OR left_on > d)
        ORDER BY random() * CASE WHEN rep_code = 'REP01' THEN 0.5 ELSE 1 END LIMIT 1;
    END IF;
    IF rep IS NULL THEN
        RETURN 0;  -- nobody employed that day
    END IF;
    chan := (ARRAY['PUBLIC', 'PUBLIC', 'HYBRID', 'INHOUSE'])[1 + floor(random() * 4)::int];

    SELECT coalesce(max(order_id), 0) + 1 INTO n FROM sales.orders;
    INSERT INTO sales.orders VALUES (
        n, 'SO-' || to_char(d, 'YYMM') || '-' || lpad(n::text, greatest(5, length(n::text)), '0'),
        cust.customer_id, rep, chan, p_status, p_at
    );

    n_lines := least(p_max_lines, CASE WHEN chan = 'INHOUSE' THEN 1 + floor(random() * 2)::int ELSE 1 + floor(random() * 3)::int END);
    FOR i IN 1..n_lines LOOP
        SELECT * INTO course FROM sales.courses
        WHERE launched_on <= d AND (retired_on IS NULL OR retired_on > d) AND NOT (course_code = ANY (used))
        ORDER BY random() LIMIT 1;
        EXIT WHEN NOT FOUND;
        used := used || course.course_code;
        IF chan = 'INHOUSE' THEN
            seats := 1;  -- one private session for a group
            price := round(course.inhouse_price * (0.85 + random() * 0.3)::numeric, -3);
        ELSE
            seats := CASE WHEN chan = 'HYBRID' THEN 2 + floor(random() * 9)::int ELSE 1 + floor(power(random(), 1.6) * 12)::int END;
            price := course.list_price_per_seat;
        END IF;
        price := round(price * sales.price_factor(d), -1);
        disc := (ARRAY[0, 0, 0, 0, 0, 0, 0, 5, 5, 10])[1 + floor(random() * 10)::int];
        INSERT INTO sales.order_lines VALUES (n, i, course.course_code, seats, price, disc);
        added := added + 1;
    END LOOP;
    IF added = 0 THEN  -- no course on sale that day
        DELETE FROM sales.orders WHERE order_id = n;
    END IF;
    RETURN added;
END $$;

-- Initial load: exactly p_lines order lines between p_first and p_last (Bangkok business hours).
-- Business grows over time (p_growth < 1 favours later days); Songkran week and New Year are quiet;
-- no weekends. Orders older than 30 days are invoiced; 3% are cancelled.
CREATE OR REPLACE FUNCTION sales.generate_orders(p_first date, p_last date, p_lines int, p_growth float8 DEFAULT 0.7)
RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    span  int := p_last - p_first;
    lines int := 0;
    d     date;
BEGIN
    WHILE lines < p_lines LOOP
        d := p_first + floor(span * power(random(), p_growth))::int;
        CONTINUE WHEN extract(isodow FROM d) >= 6;
        CONTINUE WHEN (to_char(d, 'MM-DD') BETWEEN '04-10' AND '04-17' OR to_char(d, 'MM-DD') >= '12-24') AND random() < 0.7;
        lines := lines + sales.add_random_order(
            (d + time '09:00' + random() * interval '8 hours') AT TIME ZONE 'Asia/Bangkok',
            p_lines - lines,
            CASE WHEN random() < 0.03 THEN 'cancelled' WHEN d < p_last - 30 THEN 'invoiced' ELSE 'confirmed' END
        );
    END LOOP;
    RETURN lines;
END $$;

-- Renumbers all orders in date order (order_id 1 = oldest) and rebuilds the order numbers.
-- order_lines follows through ON UPDATE CASCADE. Used once after the initial load.
CREATE OR REPLACE FUNCTION sales.renumber_orders() RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    UPDATE sales.orders SET order_id = -order_id, order_number = 'tmp-' || order_id;
    WITH m AS (SELECT order_id, row_number() OVER (ORDER BY ordered_at, order_id DESC)::int AS n FROM sales.orders)
    UPDATE sales.orders o
    SET order_id = m.n,
        order_number = 'SO-' || to_char(o.ordered_at AT TIME ZONE 'Asia/Bangkok', 'YYMM') || '-'
                       || lpad(m.n::text, greatest(5, length(m.n::text)), '0')
    FROM m WHERE o.order_id = m.order_id;
END $$;

-- Targets per rep and fiscal year (October-September, named by its end year).
-- Past years: 90-115% of what the rep actually sold, so % of target varies.
-- Current year (in progress): last year's actual + 10%, for reps still employed.
CREATE OR REPLACE FUNCTION sales.recompute_targets(p_today date) RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    cur_fy int := extract(year FROM p_today)::int + CASE WHEN extract(month FROM p_today) >= 10 THEN 1 ELSE 0 END;
BEGIN
    DELETE FROM sales.rep_targets;
    WITH actual AS (
        SELECT o.rep_code,
               extract(year FROM o.ordered_at AT TIME ZONE 'Asia/Bangkok')::int
                 + CASE WHEN extract(month FROM o.ordered_at AT TIME ZONE 'Asia/Bangkok') >= 10 THEN 1 ELSE 0 END AS fiscal_year,
               sum(l.seats * l.unit_price * (1 - l.discount_pct / 100)) AS net
        FROM sales.orders o JOIN sales.order_lines l USING (order_id)
        WHERE o.status <> 'cancelled'
        GROUP BY 1, 2
    )
    INSERT INTO sales.rep_targets
    SELECT rep_code, fiscal_year, round(net * (0.9 + random() * 0.25)::numeric, -4)
    FROM actual WHERE fiscal_year < cur_fy
    UNION ALL
    SELECT r.rep_code, cur_fy, round(coalesce(a.net * 1.1, 3000000), -4)
    FROM sales.sales_reps r
    LEFT JOIN actual a ON a.rep_code = r.rep_code AND a.fiscal_year = cur_fy - 1
    WHERE r.left_on IS NULL OR r.left_on > p_today;
    RETURN (SELECT count(*) FROM sales.rep_targets);
END $$;

-- Demo feeder: p_orders new orders (default 2-5; 3% cancelled) timed within the last p_window.
-- Returns a log line.
DROP FUNCTION IF EXISTS sales.add_demo_orders(int);  -- older one-argument version
CREATE OR REPLACE FUNCTION sales.add_demo_orders(p_orders int DEFAULT NULL, p_window interval DEFAULT interval '50 minutes')
RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    k     int := coalesce(p_orders, 2 + floor(random() * 4)::int);
    added int := 0;
BEGIN
    FOR j IN 1..k LOOP
        added := added + sales.add_random_order(now() - random() * p_window, 3,
                                                CASE WHEN random() < 0.03 THEN 'cancelled' ELSE 'confirmed' END);
    END LOOP;
    RETURN format('added %s orders (%s lines); total %s lines', k, added, (SELECT count(*) FROM sales.order_lines));
END $$;

-- Only the superuser (the feeder) may run these; new functions are executable by PUBLIC by default.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA sales FROM PUBLIC;
```

**`deploy/demo-postgres/03_data.sql`**

```sql
-- Mock data, about 50,000 order lines from 2022-01-01 to 2026-12-01 (Bangkok time), generated by
-- the functions in 02_functions.sql. Deterministic (setseed), so every fresh volume gets the same data.
-- Rep first names, regions, course titles and channels match the dashboard's dbt accepted_values.

SELECT setseed(0.20261202);

INSERT INTO sales.regions VALUES
    (1, 'Bangkok'), (2, 'Central'), (3, 'East'), (4, 'North'), (5, 'Northeast'), (6, 'South');

-- 8 reps over the years: Chaiwat (North) left end-2022 and Somchai took over; Arthit (East) left mid-2024.
INSERT INTO sales.sales_reps (rep_code, first_name, last_name, email, home_region_id, hired_on, left_on) VALUES
    ('REP01', 'Boonsom', 'Rattanakul', 'boonsom@example.com', 1, '2021-03-01', NULL),
    ('REP02', 'Wipa',    'Srisuk',     'wipa@example.com',    2, '2022-06-15', NULL),
    ('REP03', 'Somchai', 'Jaidee',     'somchai@example.com', 4, '2023-01-09', NULL),
    ('REP04', 'Napa',    'Thongdee',   'napa@example.com',    6, '2024-08-01', NULL),
    ('REP05', 'Kanya',   'Wongsa',     'kanya@example.com',   5, '2021-11-01', NULL),
    ('REP06', 'Arthit',  'Chaiyo',     'arthit@example.com',  3, '2021-08-16', '2024-06-01'),
    ('REP07', 'Pim',     'Saelim',     'pim@example.com',     2, '2025-02-03', NULL),
    ('REP08', 'Chaiwat', 'Boonmee',    'chaiwat@example.com', 4, '2021-06-01', '2023-01-01');

-- 10 courses: Fabric, AI & Copilot, Data Storytelling and Power Automate launched over time;
-- Tableau Fundamentals was retired at the end of 2024.
INSERT INTO sales.courses VALUES
    ('PBI-101', 'Power BI Essentials',  'Analytics',   6500, 55000, '2019-01-01', NULL),
    ('PY-201',  'Python for Data',      'Programming', 7500, 60000, '2020-01-01', NULL),
    ('FAB-301', 'Microsoft Fabric',     'Analytics',   9500, 72000, '2023-11-15', NULL),
    ('XLS-110', 'Excel Advanced',       'Office',      4500, 45000, '2018-01-01', NULL),
    ('AI-150',  'AI & Copilot',         'AI',          8900, 75000, '2023-06-01', NULL),
    ('DM-120',  'Digital Marketing',    'Marketing',   5900, 50000, '2019-06-01', NULL),
    ('SQL-110', 'SQL for Analysts',     'Programming', 5500, 48000, '2021-01-01', NULL),
    ('TAB-101', 'Tableau Fundamentals', 'Analytics',   6900, 56000, '2020-06-01', '2025-01-01'),
    ('DS-130',  'Data Storytelling',    'Analytics',   5200, 46000, '2022-09-01', NULL),
    ('PA-140',  'Power Automate',       'Office',      6200, 52000, '2024-03-01', NULL);

-- 500 customers (10 prefixes x 10 industries x 5 legal forms), Bangkok-heavy like the real market,
-- joining from 2021 to mid-2026 (more of them early).
INSERT INTO sales.customers
SELECT row_number() OVER () AS customer_id,
       p || ' ' || i || ' ' || f AS company_name,
       (ARRAY['Enterprise', 'SME', 'SME', 'Government', 'Education'])[1 + floor(random() * 5)::int],
       (ARRAY[1, 1, 1, 1, 2, 2, 3, 4, 5, 6])[1 + floor(random() * 10)::int],
       timestamptz '2021-01-01 00:00+07' + power(random(), 1.5) * interval '1990 days'
FROM unnest(ARRAY['Siam', 'Chao Phraya', 'Lanna', 'Isan', 'Andaman', 'Rattanakosin', 'Krungthep', 'Mekong', 'Ayutthaya', 'Sukhothai']) p,
     unnest(ARRAY['Logistics', 'Foods', 'Bank', 'Hospital', 'University', 'Retail', 'Energy', 'Telecom', 'Insurance', 'Motors']) i,
     unnest(ARRAY['Co., Ltd.', 'PCL', 'Group', 'Holdings', 'International']) f;

SELECT sales.generate_orders(date '2022-01-01', date '2026-12-01', 50000);
SELECT sales.renumber_orders();
SELECT sales.recompute_targets(date '2026-12-01');

ANALYZE;
```

**`deploy/demo-postgres/04_reader.sh`**

```bash
#!/bin/sh
# Read-only login for the dashboard's refresher. READER_PASSWORD comes from deploy/demo-postgres.env
# (server only, mode 600, created by deploy.sh); it is passed as a psql variable, never echoed.
set -eu
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v pw="$READER_PASSWORD" <<'SQL'
CREATE ROLE dashboard_reader LOGIN PASSWORD :'pw';
ALTER ROLE dashboard_reader SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE sales_demo TO dashboard_reader;
GRANT USAGE ON SCHEMA sales TO dashboard_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA sales TO dashboard_reader;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA sales FROM PUBLIC;  -- only the feeder (superuser) adds orders
SQL
```

**`deploy/analytics-postgres/01_init.sh`**

```bash
#!/bin/sh
# analytics-postgres: holds the published marts (database `warehouse`, read by Cube) and Metabase's
# own settings (database `metabase_app`). Runs once, when the volume is created.
#   marts_writer  owns `warehouse`; the refresher publishes the marts with it after each refresh
#   cube_reader   read-only on the marts (grants are renewed by every publish)
#   metabase      owns `metabase_app` only
# Passwords come from deploy/analytics.env through docker-compose.yml and are never printed.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
  -v marts_pw="$MARTS_WRITER_PASSWORD" -v cube_pw="$CUBE_READER_PASSWORD" -v mb_pw="$METABASE_DB_PASSWORD" <<'SQL'
CREATE ROLE marts_writer LOGIN PASSWORD :'marts_pw';
CREATE ROLE cube_reader LOGIN PASSWORD :'cube_pw';
CREATE ROLE metabase LOGIN PASSWORD :'mb_pw';

CREATE DATABASE warehouse OWNER marts_writer;
REVOKE ALL ON DATABASE warehouse FROM PUBLIC;
GRANT CONNECT ON DATABASE warehouse TO cube_reader;

-- Created last: the healthcheck waits for it, so a half-finished init never reports healthy.
CREATE DATABASE metabase_app OWNER metabase;
REVOKE ALL ON DATABASE metabase_app FROM PUBLIC;
SQL

echo "analytics-postgres: roles and databases created"
```

The hostname, server and tunnel ID below are this deployment's values (`agentic-dashboard.praponb.com`, `prapon@192.168.1.49`); replace them for your own. Order matters: **create the Access application before the DNS record**, so the hostname is never reachable without a login.

1. **Access:** Cloudflare Zero Trust → Access → Applications → Self-hosted, destinations `<hostname>`, `agentic-metabase.<domain>` and `agentic-cube.<domain>` (one application, three public hostnames), policy *Allow* with *Include → Emails = <you>*.
2. **Tunnel and DNS** (from a machine where `cloudflared tunnel login` was run):
   ```bash
   cloudflared tunnel create --credentials-file deploy/cloudflared/<id>.json agentic-dashboard
   cloudflared tunnel --config deploy/cloudflared/config.yml route dns <id> <hostname>   # once per hostname
   ```
   Put the ID into `deploy/cloudflared/config.yml`. Keep the credentials file out of git. Always pass `--config` and the ID: if `~/.cloudflared/config.yml` names another tunnel, `route dns <name> <host>` routes to *that* tunnel.
3. **Deploy:** `deploy/deploy.sh` copies the project to the server (no venv, data or secrets), sends the credentials file with mode 600, builds the images and starts the services: `demo-postgres`, `demo-feeder`, `refresher`, `dashboard`, `analytics-postgres`, `cubestore`, `cube`, `metabase`, the one-shot `metabase-setup`, and `tunnel`. After changing the tunnel's `config.yml`, run `docker compose restart tunnel`. Re-run it to update. To refresh outside the schedule: `docker compose exec refresher python scripts/refresh_warehouse.py --once`.

**`Dockerfile.dashboard`**

```dockerfile
# Sales dashboard image (agentic-dashboard.praponb.com).
#
# Stage "warehouse" builds the data: it generates the mock data lake and runs `dbt build` on
# the committed models, so the image build FAILS if any dbt test fails. dbt stays in this stage.
# Stage "deps" installs only the `dashboard` dependency group (Streamlit + DuckDB, no dbt/MCP).
# Stage "refresher" rebuilds the warehouse on a schedule (hosted: every 15 min) into a shared volume.
# Stage "runtime" (the default target) runs Streamlit as a non-root user. On its own it reads the
# warehouse.duckdb built into the image; deploy/docker-compose.yml points it at the volume instead.
#
#   docker build -f Dockerfile.dashboard -t agentic-dashboard .
#   docker build -f Dockerfile.dashboard --target refresher -t agentic-dashboard-refresher .
#   (normally via deploy/docker-compose.yml)

FROM ghcr.io/astral-sh/uv:0.11.16 AS uv

FROM python:3.12.13-slim AS base
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    DO_NOT_TRACK=1 \
    DBT_SEND_ANONYMOUS_USAGE_STATS=false
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./


FROM base AS warehouse
# Full project environment (dbt), cached until pyproject.toml / uv.lock change.
RUN UV_PROJECT_ENVIRONMENT=/opt/dbt-venv uv sync --frozen --no-dev
COPY dbt_project.yml profiles.yml generate_mock_lake.py ./
COPY macros/ macros/
COPY models/ models/
COPY data_tests/ data_tests/
RUN /opt/dbt-venv/bin/python generate_mock_lake.py \
 && DUCKDB_PATH=/app/warehouse.duckdb /opt/dbt-venv/bin/dbt build --profiles-dir . \
 && /opt/dbt-venv/bin/python -c "import duckdb; c = duckdb.connect('/app/warehouse.duckdb', read_only=True); \
print('marts tables:', [r[0] for r in c.execute(\"select table_name from duckdb_tables() where schema_name = 'marts' order by 1\").fetchall()])"


FROM warehouse AS refresher
# Scheduled refresh job (deploy/docker-compose.yml, service "refresher"): extract -> dbt build ->
# validate -> atomic swap into the shared volume at /data. The warehouse built above is the seed
# copied in when the volume is empty, so the dashboard has data from the first start.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin refresher \
 && mkdir /data && chown 10001:10001 /data \
 && rm -rf /app/data_lake /app/target /app/logs \
 && ln -s /tmp/data_lake /app/data_lake \
 && /opt/dbt-venv/bin/python -c "import duckdb; duckdb.connect(config={'extension_directory': '/opt/duckdb_extensions'}).install_extension('postgres')" \
 && chmod -R a+rX /opt/duckdb_extensions
# ^ the root filesystem is read-only at run time, so the extract writes data_lake/ into /tmp,
#   and DuckDB's postgres extension (scripts/extract_postgres.py) is installed here at build time
COPY scripts/refresh_warehouse.py scripts/extract_postgres.py scripts/publish_marts_to_postgres.py scripts/setup_metabase.py \
     scripts/postgres_mapping.sql scripts/
ENV PATH=/opt/dbt-venv/bin:$PATH \
    HOME=/tmp \
    TZ=Asia/Bangkok \
    PYTHONDONTWRITEBYTECODE=1 \
    DBT_TARGET_PATH=/tmp/dbt/target \
    DBT_LOG_PATH=/tmp/dbt/logs \
    REFRESH_DATA_DIR=/data \
    DUCKDB_EXTENSION_DIRECTORY=/opt/duckdb_extensions \
    REFRESH_SEED=/app/warehouse.duckdb
USER 10001
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --start-interval=2s --retries=2 \
  CMD ["python", "scripts/refresh_warehouse.py", "--healthcheck"]
CMD ["python", "scripts/refresh_warehouse.py", "--loop"]


FROM base AS deps
# Dashboard-only environment: same locked versions, without dbt or the MCP server packages.
RUN UV_PROJECT_ENVIRONMENT=/app/.venv uv sync --frozen --no-dev --only-group dashboard


FROM deps AS pgext
# DuckDB's postgres extension for the "Source database" page (read-only filesystem at run time).
RUN /app/.venv/bin/python -c "import duckdb; duckdb.connect(config={'extension_directory': '/opt/duckdb_extensions'}).install_extension('postgres')" \
 && chmod -R a+rX /opt/duckdb_extensions


FROM python:3.12.13-slim AS runtime
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin dashboard
WORKDIR /app
COPY --from=deps /app/.venv /app/.venv
COPY --from=pgext /opt/duckdb_extensions /opt/duckdb_extensions
COPY --from=warehouse --chmod=444 /app/warehouse.duckdb /app/warehouse.duckdb
COPY dashboard/ dashboard/
COPY .streamlit/ .streamlit/

ENV PATH=/app/.venv/bin:$PATH \
    HOME=/tmp \
    TZ=Asia/Bangkok \
    PYTHONDONTWRITEBYTECODE=1 \
    DASHBOARD_DUCKDB_PATH=/app/warehouse.duckdb \
    DUCKDB_EXTENSION_DIRECTORY=/opt/duckdb_extensions \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_BROWSER_SERVER_ADDRESS=agentic-dashboard.praponb.com \
    STREAMLIT_BROWSER_SERVER_PORT=443 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false

USER 10001
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request, sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4).read() == b'ok' else 1)"]
CMD ["streamlit", "run", "dashboard/app.py"]
```

**`.dockerignore`**

```text
# Keep the build context small and free of local data and secrets.
.venv/
**/__pycache__/
.pytest_cache/
target/
logs/
dbt_packages/
data_lake/
warehouse.duckdb
warehouse.duckdb.wal
.env
docker/
deploy/
.mcp.json
.user.yml
tests/
```

**`deploy/docker-compose.yml`**

```yaml
name: agentic-dashboard

# Sales dashboard at https://agentic-dashboard.praponb.com, plus Metabase and Cube:
#   refresher: rebuilds the warehouse every 15 min (extract -> dbt build -> validate -> atomic swap)
#              into the `warehouse` volume; a failed run keeps the previous data live. Then it
#              publishes the marts to analytics-postgres for Cube.
#   dashboard: Streamlit, reads /data/warehouse.duckdb from that volume (read-only); its "Source
#              database" page reads the source read-only with the refresher's login (source.env)
#   analytics-postgres: published marts (db `warehouse`) + Metabase's settings (db `metabase_app`)
#   cube:      semantic layer + row-level security (docker/cube_schema); production mode, no Playground
#   metabase:  BI tool at agentic-metabase, reading through Cube's SQL API; metabase-setup creates
#              the accounts, connections, permissions and starter dashboards (idempotent)
#   tunnel:    dedicated Cloudflare Tunnel for the three hostnames (no inbound ports needed)
# Cloudflare Access ("Owner only") protects all three hostnames.
# Deploy from the Mac with deploy/deploy.sh. It writes deploy/.env = HOST_UID/HOST_GID + the
# secrets in deploy/analytics.env (created once on the server, mode 600, never in git).
# Refresh now:  docker compose exec refresher python scripts/refresh_warehouse.py --once
# Data source: PostgreSQL (demo-postgres for now), mapped by scripts/postgres_mapping.sql. Inspect it read-only:
#   docker compose exec refresher python scripts/extract_postgres.py --inspect

services:
  refresher:
    build:
      context: ..
      dockerfile: Dockerfile.dashboard
      target: refresher
    image: agentic-dashboard-refresher:latest
    env_file:
      - path: source.env          # Postgres login (PGHOST, PGUSER, PGPASSWORD…); server only, mode 600
        required: false
    environment:
      REFRESH_EXTRACT_CMD: python scripts/extract_postgres.py   # maps via scripts/postgres_mapping.sql
      REFRESH_EVERY_MIN: "15"     # at :00, :15, :30 and :45 (Bangkok time)
      REFRESH_STALE_HOURS: "3"    # healthcheck turns unhealthy after 3 h without a success
      # After each refresh: copy the marts to analytics-postgres for Cube (atomic schema swap)
      REFRESH_PUBLISH_CMD: python scripts/publish_marts_to_postgres.py
      PG_DSN: "host=analytics-postgres port=5432 dbname=warehouse user=marts_writer password=${MARTS_WRITER_PASSWORD:?run deploy/deploy.sh}"
      PUBLISH_GRANT_TO: cube_reader
    volumes:
      - warehouse:/data
    read_only: true
    tmpfs:
      - /tmp                      # dbt target/logs and data_lake/ (extract output, rebuilt every run)
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    depends_on:
      demo-postgres:
        condition: service_healthy
      analytics-postgres:
        condition: service_healthy
    restart: unless-stopped

  demo-postgres:
    # Demo source database: a mock training-company ERP with 10,000 order lines (deploy/demo-postgres/,
    # loaded once when the volume is created). For a real database, point deploy/source.env at it,
    # then remove this service and the refresher's depends_on.
    image: postgres:17.12-alpine
    env_file:
      - path: demo-postgres.env   # POSTGRES_PASSWORD, READER_PASSWORD; created by deploy.sh, mode 600
    environment:
      POSTGRES_DB: sales_demo
    volumes:
      - demo-pgdata:/var/lib/postgresql/data
      - ./demo-postgres:/docker-entrypoint-initdb.d:ro
    ports:
      - "127.0.0.1:55432:5432"    # psql/DBeaver through an SSH tunnel only; not reachable from the LAN
    healthcheck:
      # Healthy only once init has finished: the reader login is created last (04_reader.sh). If init
      # fails half-way, Postgres still starts on restart, so pg_isready alone would hide that.
      test: ["CMD-SHELL", "psql -h 127.0.0.1 -U postgres -d sales_demo -tAc \"SELECT 1 FROM pg_roles WHERE rolname = 'dashboard_reader'\" | grep -q 1"]
      interval: 30s
      timeout: 5s
      retries: 5
      start_period: 120s
      start_interval: 2s
    security_opt:
      - no-new-privileges:true
    restart: unless-stopped

  demo-feeder:
    # Demo only: adds 1-2 new orders 5 minutes before each refresh (:10, :25, :40, :55) via
    # sales.add_demo_orders, so every refresh shows fresh data. Remove together with demo-postgres.
    image: postgres:17.12-alpine
    entrypoint: ["/bin/sh", "-c"]
    command:
      - |
        export PGPASSWORD="$$POSTGRES_PASSWORD"
        period=$$((FEED_EVERY_MIN * 60)); offset=$$((FEED_OFFSET_MIN * 60))
        echo "$$(date -Iseconds) demo feeder started: $$FEED_MIN_ORDERS-$$FEED_MAX_ORDERS orders every $$FEED_EVERY_MIN min, $$FEED_OFFSET_MIN min into each period"
        while true; do
          wait=$$(( (offset - $$(date +%s) % period + period) % period )); [ "$$wait" -eq 0 ] && wait=$$period
          sleep "$$wait"
          sql="SELECT sales.add_demo_orders($$FEED_MIN_ORDERS + floor(random() * ($$FEED_MAX_ORDERS - $$FEED_MIN_ORDERS + 1))::int, interval '$$FEED_EVERY_MIN minutes')"
          echo "$$(date -Iseconds) $$(psql -v ON_ERROR_STOP=1 -tAc "$$sql" 2>&1)"
        done
    env_file:
      - path: demo-postgres.env   # uses POSTGRES_PASSWORD; never printed
    environment:
      PGHOST: demo-postgres
      PGUSER: postgres
      PGDATABASE: sales_demo
      TZ: Asia/Bangkok
      FEED_EVERY_MIN: "15"        # same as the refresher's REFRESH_EVERY_MIN
      FEED_OFFSET_MIN: "10"       # :10, :25, :40, :55 = 5 minutes before each refresh
      FEED_MIN_ORDERS: "1"
      FEED_MAX_ORDERS: "2"
    user: "70:70"                 # the image's unprivileged postgres user
    read_only: true
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    depends_on:
      demo-postgres:
        condition: service_healthy
    restart: unless-stopped

  dashboard:
    build:
      context: ..
      dockerfile: Dockerfile.dashboard
      target: runtime
    image: agentic-dashboard:latest
    env_file:
      - path: source.env          # read-only source login for the "Source database" page
        required: false
    environment:
      DASHBOARD_DUCKDB_PATH: /data/warehouse.duckdb
      PGOPTIONS: "-c statement_timeout=15000 -c default_transaction_read_only=on"
      CUBE_API_URL: http://cube:4000/cubejs-api/v1
      CUBEJS_API_SECRET: ${CUBEJS_API_SECRET:?run deploy/deploy.sh}   # signs the RLS comparison queries
      METABASE_URL: https://agentic-metabase.praponb.com
      METABASE_INTERNAL_URL: http://metabase:3000   # health check only
      MB_ADMIN_EMAIL: ${MB_ADMIN_EMAIL:-admin@praponb.com}   # shown on the Data flow page
    volumes:
      - warehouse:/data:ro
    ports:
      - "127.0.0.1:8502:8501"   # on-server checks only (8501 is used by another app)
    read_only: true
    tmpfs:
      - /tmp
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    depends_on:
      refresher:
        condition: service_healthy
    restart: unless-stopped

  analytics-postgres:
    # Published marts (database `warehouse`, read by Cube) and Metabase's own settings
    # (`metabase_app`). Roles: deploy/analytics-postgres/01_init.sh. No host port.
    image: postgres:17.12-alpine
    environment:
      POSTGRES_PASSWORD: ${ANALYTICS_PG_PASSWORD:?run deploy/deploy.sh}
      MARTS_WRITER_PASSWORD: ${MARTS_WRITER_PASSWORD:?run deploy/deploy.sh}
      CUBE_READER_PASSWORD: ${CUBE_READER_PASSWORD:?run deploy/deploy.sh}
      METABASE_DB_PASSWORD: ${METABASE_DB_PASSWORD:?run deploy/deploy.sh}
    volumes:
      - analytics-pgdata:/var/lib/postgresql/data
      - ./analytics-postgres:/docker-entrypoint-initdb.d:ro
    healthcheck:
      # Healthy only once init has finished (metabase_app is created last).
      test: ["CMD-SHELL", "psql -h 127.0.0.1 -U postgres -d postgres -tAc \"SELECT 1 FROM pg_database WHERE datname = 'metabase_app'\" | grep -q 1"]
      interval: 30s
      timeout: 5s
      retries: 5
      start_period: 60s
      start_interval: 2s
    security_opt:
      - no-new-privileges:true
    restart: unless-stopped

  cubestore:
    image: cubejs/cubestore:v1.8.32
    environment:
      CUBESTORE_REMOTE_DIR: /cube/data
    volumes:
      - cube-store:/cube/data
    security_opt:
      - no-new-privileges:true
    restart: unless-stopped

  cube:
    # Semantic layer over the published marts, with row-level security (docker/cube_schema/cube.js).
    # Production mode: no Developer Playground, and every REST request needs a JWT signed with
    # CUBEJS_API_SECRET. https://agentic-cube.praponb.com reaches only that API (behind Cloudflare Access).
    # SQL API on cube:15432 inside this network only: Metabase connects as `admin` (all rows)
    # and as `rep01` (Boonsom's rows only).
    image: cubejs/cube:v1.8.32
    environment:
      CUBEJS_DEV_MODE: "false"
      CUBEJS_DB_TYPE: postgres
      CUBEJS_DB_HOST: analytics-postgres
      CUBEJS_DB_PORT: "5432"
      CUBEJS_DB_NAME: warehouse
      CUBEJS_DB_USER: cube_reader
      CUBEJS_DB_PASS: ${CUBE_READER_PASSWORD:?run deploy/deploy.sh}
      CUBEJS_API_SECRET: ${CUBEJS_API_SECRET:?run deploy/deploy.sh}
      CUBEJS_PG_SQL_PORT: "15432"
      CUBE_SQL_USERS: '{"admin":{"password":"${CUBE_SQL_ADMIN_PASSWORD:?run deploy/deploy.sh}","securityContext":{"role":"admin"}},"rep01":{"password":"${CUBE_SQL_REP01_PASSWORD:?run deploy/deploy.sh}","securityContext":{"rep_id":"REP01"}}}'
      CUBEJS_CUBESTORE_HOST: cubestore
      CUBEJS_TELEMETRY: "false"
      TZ: Asia/Bangkok
    volumes:
      - ../docker/cube_schema:/cube/conf:ro
    healthcheck:
      test: ["CMD", "node", "-e", "fetch('http://127.0.0.1:4000/readyz').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"]
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 60s
      start_interval: 2s
    depends_on:
      analytics-postgres:
        condition: service_healthy
      cubestore:
        condition: service_started
    security_opt:
      - no-new-privileges:true
    restart: unless-stopped

  metabase:
    # BI tool at https://agentic-metabase.praponb.com (Cloudflare Access + Metabase's own login).
    image: metabase/metabase:v0.65.6.3
    environment:
      MB_DB_TYPE: postgres
      MB_DB_HOST: analytics-postgres
      MB_DB_PORT: "5432"
      MB_DB_DBNAME: metabase_app
      MB_DB_USER: metabase
      MB_DB_PASS: ${METABASE_DB_PASSWORD:?run deploy/deploy.sh}
      MB_ENCRYPTION_SECRET_KEY: ${MB_ENCRYPTION_SECRET_KEY:?run deploy/deploy.sh}  # encrypts the saved Cube logins
      MB_SITE_URL: https://agentic-metabase.praponb.com
      MB_LOAD_SAMPLE_CONTENT: "false"
      MB_ANON_TRACKING_ENABLED: "false"
      MB_CHECK_FOR_UPDATES: "false"
      MB_REPORT_TIMEZONE: Asia/Bangkok
      JAVA_TIMEZONE: Asia/Bangkok
      JAVA_OPTS: "-Xmx1g"
    healthcheck:
      test: ["CMD-SHELL", "curl -fs http://127.0.0.1:3000/api/health | grep -q ok"]
      interval: 30s
      timeout: 5s
      retries: 5
      start_period: 300s
      start_interval: 5s
    depends_on:
      analytics-postgres:
        condition: service_healthy
    security_opt:
      - no-new-privileges:true
    restart: unless-stopped

  metabase-setup:
    # One-shot, idempotent: admin + Boonsom accounts, the two Cube connections, permissions,
    # collections and starter dashboards (scripts/setup_metabase.py). Re-runs on every deploy.
    image: agentic-dashboard-refresher:latest   # built by the refresher service (Python, stdlib only)
    pull_policy: never
    command: ["python", "scripts/setup_metabase.py"]
    environment:
      MB_URL: http://metabase:3000
      MB_ADMIN_EMAIL: ${MB_ADMIN_EMAIL:-admin@praponb.com}   # set in deploy/analytics.env to change it
      MB_ADMIN_PASSWORD: ${MB_ADMIN_PASSWORD:?run deploy/deploy.sh}
      MB_REP01_PASSWORD: ${MB_REP01_PASSWORD:?run deploy/deploy.sh}
      CUBE_SQL_ADMIN_PASSWORD: ${CUBE_SQL_ADMIN_PASSWORD:?run deploy/deploy.sh}
      CUBE_SQL_REP01_PASSWORD: ${CUBE_SQL_REP01_PASSWORD:?run deploy/deploy.sh}
    healthcheck:
      disable: true
    read_only: true
    tmpfs:
      - /tmp
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    depends_on:
      metabase:
        condition: service_healthy
      cube:
        condition: service_healthy
      refresher:
        condition: service_healthy
    restart: "no"

  tunnel:
    image: cloudflare/cloudflared:2026.11.2
    command: ["tunnel", "--no-autoupdate", "--config", "/etc/cloudflared/config.yml", "run"]
    user: "${HOST_UID:?run deploy/deploy.sh}:${HOST_GID:?run deploy/deploy.sh}"  # reads the 600-mode credentials file
    volumes:
      - ./cloudflared:/etc/cloudflared:ro
    read_only: true
    cap_drop: [ALL]
    security_opt:
      - no-new-privileges:true
    depends_on:
      dashboard:
        condition: service_healthy
    restart: unless-stopped

volumes:
  warehouse:         # warehouse.duckdb + refresh_status.json; survives redeploys
  demo-pgdata:       # demo source database
  analytics-pgdata:  # published marts + Metabase settings
  cube-store:        # Cube Store cache
```

**`deploy/cloudflared/config.yml`**

```yaml
# Cloudflare Tunnel "agentic-dashboard" (runs in the `tunnel` service of deploy/docker-compose.yml).
# The tunnel ID is not a secret. The credentials file <ID>.json is git-ignored and copied to
# the server by deploy/deploy.sh with mode 600.
# Cloudflare Access app "agentic-dashboard" (policy "Owner only") protects all three hostnames.
tunnel: f0316847-fd31-462f-9306-4f0dfb354175
credentials-file: /etc/cloudflared/f0316847-fd31-462f-9306-4f0dfb354175.json
no-autoupdate: true

ingress:
  - hostname: agentic-dashboard.praponb.com
    service: http://dashboard:8501
  - hostname: agentic-metabase.praponb.com
    service: http://metabase:3000
  - hostname: agentic-cube.praponb.com
    service: http://cube:4000
  - service: http_status:404
```

**`deploy/deploy.sh`**

```bash
#!/usr/bin/env bash
# Deploy the sales dashboard to the Ubuntu server and (re)start it.
#
#   agentic_analytics_demo/deploy/deploy.sh            # default host prapon@192.168.1.49
#   DEPLOY_HOST=user@host deploy/deploy.sh
#
# Copies the project (no local data, venv or secrets) to ~/agentic-dashboard on the server,
# sends the tunnel credentials file with mode 600, then builds and starts the containers.
# deploy/source.env (Postgres login for the refresher), deploy/demo-postgres.env and
# deploy/analytics.env (Metabase, Cube and analytics-postgres secrets) exist only on the server and
# are never copied or deleted. Missing ones (or missing keys) are created with random values.
# The image build runs `dbt build`, so a failing dbt test stops the deploy. The data lives in the
# `warehouse` volume and survives deploys; the refresher container rebuilds it every 15 minutes.
set -euo pipefail

HOST="${DEPLOY_HOST:-prapon@192.168.1.49}"
REMOTE_DIR="${DEPLOY_DIR:-agentic-dashboard}"
PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
CONFIG="$PROJECT/deploy/cloudflared/config.yml"

TUNNEL_ID="$(awk '/^tunnel:/ {print $2}' "$CONFIG")"
CREDS="$PROJECT/deploy/cloudflared/$TUNNEL_ID.json"
[ -f "$CREDS" ] || CREDS="$HOME/.cloudflared/$TUNNEL_ID.json"
[ -f "$CREDS" ] || { echo "Tunnel credentials $TUNNEL_ID.json not found (deploy/cloudflared/ or ~/.cloudflared/)." >&2; exit 1; }

echo "==> Copying project to $HOST:~/$REMOTE_DIR"
rsync -az --delete \
  --exclude .venv/ --exclude '__pycache__/' --exclude .pytest_cache/ --exclude target/ \
  --exclude logs/ --exclude dbt_packages/ --exclude data_lake/ --exclude 'warehouse.duckdb*' \
  --exclude .env --exclude docker/.env --exclude .mcp.json --exclude .user.yml \
  --exclude 'deploy/.env' --exclude 'deploy/source.env' --exclude 'deploy/demo-postgres.env' --exclude 'deploy/analytics.env' \
  --exclude 'deploy/cloudflared/*.json' \
  "$PROJECT/" "$HOST:$REMOTE_DIR/"

echo "==> Sending tunnel credentials (mode 600)"
ssh "$HOST" "umask 077 && cat > $REMOTE_DIR/deploy/cloudflared/$TUNNEL_ID.json && chmod 600 $REMOTE_DIR/deploy/cloudflared/$TUNNEL_ID.json" < "$CREDS"

echo "==> Secrets (created once on the server, mode 600, never printed)"
ssh "$HOST" "REMOTE_DIR=$REMOTE_DIR sh -s" <<'EOS'
set -eu
cd "$REMOTE_DIR/deploy"
umask 077
if [ ! -f demo-postgres.env ]; then
  printf 'POSTGRES_PASSWORD=%s\nREADER_PASSWORD=%s\n' "$(openssl rand -hex 24)" "$(openssl rand -hex 24)" > demo-postgres.env
  echo "created deploy/demo-postgres.env"
fi
if [ ! -f source.env ]; then  # never overwrites a source.env pointing at a real database
  reader=$(sed -n 's/^READER_PASSWORD=//p' demo-postgres.env)
  printf 'PGHOST=demo-postgres\nPGPORT=5432\nPGDATABASE=sales_demo\nPGUSER=dashboard_reader\nPGPASSWORD=%s\n' "$reader" > source.env
  echo "created deploy/source.env (demo database)"
fi
# Metabase / Cube / analytics-postgres: add any key that is missing, never change an existing one.
touch analytics.env && chmod 600 analytics.env
for key in ANALYTICS_PG_PASSWORD MARTS_WRITER_PASSWORD CUBE_READER_PASSWORD METABASE_DB_PASSWORD \
           MB_ENCRYPTION_SECRET_KEY CUBEJS_API_SECRET CUBE_SQL_ADMIN_PASSWORD CUBE_SQL_REP01_PASSWORD \
           MB_ADMIN_PASSWORD MB_REP01_PASSWORD; do
  if ! grep -q "^$key=" analytics.env; then
    printf '%s=%s\n' "$key" "$(openssl rand -hex 24)" >> analytics.env
    echo "added $key to deploy/analytics.env"
  fi
done
EOS

echo "==> Building and starting containers (runs dbt build; first run takes a few minutes)"
ssh "$HOST" "cd $REMOTE_DIR/deploy \
  && (umask 077 && { printf 'HOST_UID=%s\nHOST_GID=%s\n' \"\$(id -u)\" \"\$(id -g)\"; cat analytics.env; } > .env && chmod 600 .env) \
  && docker compose up -d --build --remove-orphans \
  && for i in \$(seq 1 60); do \
       [ \"\$(docker inspect -f '{{.State.Health.Status}}' agentic-dashboard-dashboard-1 2>/dev/null)\" = healthy ] && break; sleep 2; \
     done \
  && docker compose logs --no-log-prefix --tail 5 refresher \
  && docker compose ps --format '{{.Service}}: {{.State}} {{.Status}}' \
  && echo -n 'health: ' && curl -s http://127.0.0.1:8502/_stcore/health && echo"
```

**Checks after deploy:**
- On the server: `docker compose ps` shows the refresher and the dashboard as `healthy`; `docker compose logs refresher` shows `refreshed /data/warehouse.duckdb`; `curl -s 127.0.0.1:8502/_stcore/health` prints `ok`; `docker compose logs tunnel` shows 4 *Registered tunnel connection* lines.
- Without a login, `curl -sI https://<hostname>/_stcore/health` returns `302` to `<team>.cloudflareaccess.com`, never `ok`.
- After logging in, the page shows the Section 10 step 8 figures and, under the title, *Data refreshed HH:MM Bangkok time (every 15 min).*
- `docker compose logs refresher` shows `publish: ok … published 5 tables`; `docker compose logs metabase-setup` ends with `ok: … Boonsom sees only REP01 rows and only their own collection`.
- The *Data flow & BI tools* page lists Refresh, Publish, Metabase and Cube as OK, and its row-level security panels show every rep as admin and only Boonsom as `rep01`.

---

## 12. Known limitations

- **MCP SDK 2.x:** this server targets the 1.x API (`mcp.server.fastmcp`). Moving to 2.x means migrating to `mcp.server.mcpserver.MCPServer`.
- **Python:** verified on 3.12 and 3.11; `requires-python` is capped at `<3.13` until the suite is run on newer versions.
- **No RLS in the MCP query tool:** anyone with access to the MCP server can read all warehouse and lake data.
- **Single writer:** DuckDB allows one writing process. Close the DuckDB CLI/DBeaver (or a second MCP server) before `run_dbt_models`; conflicts are reported as `lock_conflict`.
- **Relative lake paths:** staging views store `read_parquet('data_lake/…')`. Tools other than this server must open `warehouse.duckdb` with the project root as working directory (or use `materialized='table'` for those models).
- **CSV encoding:** lake CSVs must be UTF-8. Convert legacy Thai encodings (TIS-620 / CP874) before landing files.
- **DuckDB 1.x info pragmas:** read-only pragmas such as `PRAGMA version` or `PRAGMA table_info(...)` are accepted on DuckDB 1.x (the parser rewrites them to SELECT) and rejected on 2.x. State-changing pragmas are rejected on both.
- **Metabase permissions (open-source edition):** it cannot hide a connection's data from a group, only stop the group from querying it and from opening collections. Boonsom's account is limited that way (no queries on the all-reps connection, only its own collection); the rows themselves are limited by Cube on the `rep01` connection. An admin who edits the group's permissions can widen them, so the Cube login is the boundary that matters.
- **Cube SQL API coverage:** Cube's SQL layer does not support every SQL shape. Joining two hand-written subqueries (`… JOIN (SELECT … FROM SalesReps) r ON …`) fails with `Use __cubeJoinField to join Cubes`, and `WHERE x = 'a' OR 1=1` fails with a rewrite error, for admins too. Query across cubes by selecting members of joined cubes instead (`SELECT SalesReps.rep_name, MEASURE(Sales.total_revenue) FROM Sales CROSS JOIN SalesReps GROUP BY 1`).
- **Unprotected cubes:** `Courses` is not filtered by RLS (the course list is not sensitive). Add a cube to `RLS_MEMBERS` in `cube.js` if it must be filtered.
- **Direct Postgres access bypasses RLS:** Postgres is published on `127.0.0.1:5432` for the publish script. Anyone using that port reads all rows.
- **Enterprise stack tested on one machine:** Docker 29.9.3 on macOS (arm64). Re-run `check_enterprise_stack.py` after upgrading image tags.
- **Dashboard has no RLS:** the Section 11 page shows every row to whoever can open it. Its only protection when hosted is the Cloudflare Access login.
- **Hosted dashboard reads a demo database:** the PostgreSQL source is `demo-postgres` (mock ERP data). A real database needs its login in `deploy/source.env` and an adapted `scripts/postgres_mapping.sql` (Section 11.3).
