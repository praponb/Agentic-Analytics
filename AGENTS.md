# Agentic Analytics — project memory

Durable notes for agents working in this repo. Keep this file current; it is the
first thing a new session should read. Last full review: 2026-12-05 (every file read,
counts verified).

## What this project is

Open-source “chat with your data + AI-assisted dbt modelling” blueprint:
dbt + DuckDB + FastMCP, plus an optional governed BI stack (PostgreSQL → Cube → Metabase)
and a hosted Streamlit dashboard. Fiscal years run **October–September, named by the
year they end in** (Oct 2025 = FY2026), Thai-government style. 97 tracked files.

Data flow:
`data_lake/` (Parquet/CSV) → dbt staging (views) → marts (star schema) in `warehouse.duckdb`
→ MCP server (read-only, sandboxed) for AI clients
→ optional: `publish_marts_to_postgres.py` → Postgres → Cube (semantic layer + RLS) → Metabase.
Hosted copy: source Postgres → `refresher` (extract → dbt build → validate → atomic swap,
every 15 min) → `warehouse` volume → dashboard; marts also published to `analytics-postgres`
→ Cube (production mode, RLS) → Metabase.

## Repo map

| Path | What it is |
|---|---|
| `README.md` | Human entry point: links, verification status, quick starts, hosting diagram. |
| `Agentic Analytics Spec v1.1.md` | **Generated** 7062-line spec (23 reference + 28 add-on files embedded). Never hand-edit. |
| `tools/spec/spec_template.md` | Prose + `<<FILE:path:lang>>` / `<<PFILE:path:lang>>` placeholders. |
| `tools/spec/build_spec.py` | Embeds files into the spec; `--check` compares (CI gate). Stdlib only. |
| `reference/agentic_analytics_demo/` | Canonical **core** project (23 files) — what CI's matrix runs and what the spec embeds. |
| `agentic_analytics_demo/` | **Implemented** project: core + dashboard, deploy, Dockerfile, extra scripts/tests, real models, generated lake. |
| `.github/workflows/tests.yml` | 5 CI jobs (see CI below). Only workflow file. |
| `AGENTS.md` | This memory file. |

Annotated `agentic_analytics_demo/`:

- `dbt_project.yml` 1.1.0, `profiles.yml` (duckdb, `env_var('DUCKDB_PATH','warehouse.duckdb')`, 4 threads, 2 GB),
  `macros/generate_schema_name.sql` (custom schema used verbatim → `staging`/`marts`, no `main_` prefix).
- `models/staging/`: `sources.yml` (`external_location` = `read_parquet('data_lake/…')` /
  `read_csv_auto('data_lake/…')`), `stg_data_lake__raw_sales_2026.sql`, `stg_data_lake__sales_targets.sql`
  (views), `schema.yml` (tool-profiled; `accepted_values` severity `warn`).
- `models/marts/`: `fact_sales`, `fact_sales_target`, `dim_sales_rep`, `dim_course`, `dim_date`
  (all tables) + `marts_models.yml`, `schema.yml`.
- `data_tests/` empty (only `.gitkeep`) — pytest owns `tests/`; no singular dbt tests yet.
- `starter_marts/` — the same 4 marts *before* `order_number` (the Section 10 starting point).
- `mcp_server/dbt_mcp_server.py` — 1399 lines, 10 tools, FastMCP STDIO.
- `dashboard/` — `app.py` (navigation only), `sales_page.py`, `source_page.py`, `flow_page.py`,
  `data.py` (warehouse), `source.py` (source Postgres), `bi.py` (Cube JWT + ping).
- `scripts/` — `write_mcp_config.py`, `publish_marts_to_postgres.py`, `check_enterprise_stack.py`,
  `extract_postgres.py`, `postgres_mapping.sql`, `refresh_warehouse.py`, `setup_metabase.py`.
- `deploy/` — `docker-compose.yml`, `deploy.sh`, `cloudflared/config.yml`,
  `demo-postgres/{01_schema,02_functions,03_data}.sql + 04_reader.sh`,
  `analytics-postgres/01_init.sh`.
- `Dockerfile.dashboard` (4 stages: `warehouse` → `refresher`, `deps` → `pgext` → `runtime`),
  `.dockerignore`, `.streamlit/config.toml` (127.0.0.1:8501, no Deploy button).
- `tests/` — `test_mcp_server.py` (20 tests / 47 collected), `test_dashboard.py` (10),
  `test_dashboard_pages.py` (7 → 8 collected with parametrize), `test_extract_postgres.py` (7),
  `test_refresh_warehouse.py` (9).
- Git-ignored local state: `warehouse.duckdb` (5 marts tables, fact_sales 24 rows), `data_lake/`,
  `.mcp.json`, `docker/.env`, `deploy/*.env`, `deploy/cloudflared/*.json`, `.user.yml`.

## Two copies — do not mix them up

`reference/` is the core (canonical: change behaviour there first). `agentic_analytics_demo/`
is the implementation plus add-ons. Intentional drift:

| File | Drift |
|---|---|
| `generate_mock_lake.py` | implemented adds `order_number` (= `Order ID`) |
| `models/*`, `marts_models.yml` | implemented has real models + `order_number` through the DAG |
| `dim_date.sql` | implemented spans FY2020–FY2035 (2019-10-01 → 2035-09-30); reference is the tool default 2020-01-01→2030-12-31 |
| `pyproject.toml` | implemented adds the `dashboard` dependency group (duckdb + streamlit) |
| `pyproject`/`uv.lock` | implemented lock includes dashboard deps |
| `publish_marts_to_postgres.py` | implemented: atomic `marts_staging` swap, `PUBLISH_GRANT_TO`, `DUCKDB_EXTENSION_DIRECTORY` |
| `docker/cube_schema/model/sales.yml` | implemented is richer (order_number, targets, descriptions) |
| `.gitignore` | implemented ignores `deploy/*.env`, `deploy/cloudflared/*.json` |

`starter_marts/` is byte-identical in both copies.

Spec generation: edit template or files → `python3 tools/spec/build_spec.py`; CI
`--check` fails if `Agentic Analytics Spec v1.1.md` is stale. Every reference file must be
embedded (the builder fails otherwise); generated output is rejected if it contains
private-use/zero-width chars (the v1.0 .docx problem).

## Data model

- `fact_sales` grain = one **order line**; `order_id` is the line key, `order_number` groups
  lines into orders. Orders are counted as `count(distinct order_number)` everywhere.
- `date_key` = `YYYYMMDD` int → `dim_date`; `course_id` = `md5(lower(trim(course_name)))`;
  `amount = quantity × unit_price` (discounts are folded into `unit_price` by the extract).
- `fact_sales_target` grain = one row per rep × fiscal year, key `rep_id-fiscal_year`; targets
  exist only per rep/year, so the dashboard's target figures ignore region/channel/course filters.
- `dim_date` has calendar + fiscal columns (`fiscal_year`, `fiscal_quarter`, `fiscal_month_number`,
  labels). Fiscal year = calendar year + 1 for months ≥ 10.
- dbt tests include `relationships` fact→dim for date/rep/course, so sales outside the date range
  fail the refresh instead of being dropped.
- Mock lake (`generate_mock_lake.py`): 24 order lines across FY2025/FY2026/FY2027, 4 reps,
  7 courses, targets for FY2026/FY2027. CSV must be UTF-8.
- Hosted source (demo ERP): ~50k order lines in ~26.6k orders, 2022-01-03 → 2026-12-01,
  500 customers, 8 reps (some left), 10 courses (one retired), deterministic (`setseed`).

## MCP server (`mcp_server/dbt_mcp_server.py`)

10 tools: `create_staging_model_from_lake`, `create_dim_date_model`, `generate_dbt_schema_tests`,
`get_dbt_metadata`, `compile_dbt_model`, `run_dbt_models`, `run_dbt_tests`, `list_duckdb_tables`,
`list_data_lake_files`, `query_duckdb`. Sync functions run via `anyio.to_thread.run_sync`; plain
functions stay importable for tests.

Env (defaults): `DBT_PROJECT_DIR`/`DBT_PROFILES_DIR` (parent of `mcp_server/`, not CWD),
`DBT_BIN` (venv dbt → PATH → `dbt`), `DUCKDB_PATH` (`<project>/warehouse.duckdb`),
`DATA_LAKE_DIR` (`<project>/data_lake`), `DBT_TIMEOUT_SEC` 300, `MCP_QUERY_TIMEOUT_SEC` 60,
`MCP_DUCKDB_MEMORY_LIMIT` 2GB, `MCP_DUCKDB_THREADS` 4; `MAX_ROWS_CAP` 500.

Behaviour worth remembering:
- Never writes stdout (JSON-RPC); logs go to stderr.
- One `threading.Lock` serialises dbt runs + connections *in-process*; cross-process locks are
  reported as `lock_conflict` + hint.
- `run_results.json` is deleted before every dbt command.
- Manifest is reloaded (`dbt parse`) when missing or older than any model/macro/yml.
- YAML merges are additive: manual descriptions/tests/meta survive; stale columns are kept and reported.
- `unique` is only inferred for key-like names (`id`, `*_id`, `*_key`, `*_code`) on non-float types;
  `accepted_values` only for low-cardinality strings, emitted at severity `warn`.
- Selectors are split and any `-flag` token is rejected. `resolve_lake_file` rejects `..`, URLs,
  and paths outside the lake.

## Dashboard

Three pages via `st.navigation`: Sales (default), Source database (`/source`), Data flow & BI tools
(`/flow`). `data.py` opens `warehouse.duckdb` **read-only, `enable_external_access=False`, one
connection per query** (never holds the lock); `WarehouseUnavailable` covers missing/locked/incomplete.
`refresh_status.json` (written next to the warehouse by the refresher) feeds the header note and the
flow page: fields `started_at`, `every_min`, `last_attempt`, `last_success`, `ok`, `error`,
`duration_s`, `rows{…}`, `extract`, `seed*`, `publish{ok,at,error}`.

`source.py` attaches the source Postgres READ_ONLY (libpq `PG*` vars or `SOURCE_ATTACH`), builds every
query from `pg_catalog` names (quoted) + escaped literals, redacts `PGPASSWORD`, limits to
`SOURCE_SCHEMAS` if set, counts exactly up to 5M estimated rows. `bi.py` signs HS256 JWTs with
`CUBEJS_API_SECRET` (5-min expiry) to query Cube REST with `{"role":"admin"}` vs `{"rep_id":"REP01"}`.

## Hosted stack (server `prapon@192.168.1.49`, project `~/agentic-dashboard`)

Compose project `agentic-dashboard`, services → image / port / notes:

| Service | Image | Notes |
|---|---|---|
| `refresher` | built `Dockerfile.dashboard` target `refresher` | `/data` volume, read-only rootfs, `--loop`, healthcheck `--healthcheck` (3 h stale) |
| `demo-postgres` | `postgres:17.12-alpine` | `127.0.0.1:55432`, init scripts, healthcheck waits for `dashboard_reader` |
| `demo-feeder` | `postgres:17.12-alpine` | adds 1–2 orders at :10/:25/:40/:55 |
| `dashboard` | built target `runtime` | 8501 in-network, `127.0.0.1:8502` on host |
| `analytics-postgres` | `postgres:17.12-alpine` | dbs `warehouse` (marts, `marts_writer`/`cube_reader`) + `metabase_app`; no host port |
| `cubestore` | `cubejs/cubestore:v1.8.32` | cache/queue volume |
| `cube` | `cubejs/cube:v1.8.32` | prod mode, no public host, `cube:4000` REST + `cube:15432` SQL API |
| `metabase` | `metabase/metabase:v0.65.6.3` | settings in `metabase_app`, `MB_ENCRYPTION_SECRET_KEY` |
| `metabase-setup` | refresher image | one-shot, idempotent, verifies Boonsom sees only REP01 |
| `tunnel` | `cloudflare/cloudflared:2026.11.2` | runs as `HOST_UID:GID` to read 600-mode creds |

Volumes: `warehouse`, `demo-pgdata`, `analytics-pgdata`, `cube-store`. Hostnames
`agentic-dashboard.praponb.com` and `agentic-metabase.praponb.com`, both behind Cloudflare Access
“Owner only” (one application, two hostnames). Tunnel ID `f0316847-fd31-462f-9306-4f0dfb354175`
(not a secret; the `<id>.json` credentials file is). `agentic-cube.praponb.com` was removed
2026-12-03 — Cube is internal only.

Secrets live only on the server (`deploy/{source,demo-postgres,analytics}.env`, `deploy/.env`
= HOST_UID/GID + analytics.env, all mode 600). `deploy.sh` creates missing files/keys with random
values, never overwrites or prints them, rsyncs the project excluding data/venv/secrets, sends the
tunnel credentials with mode 600, then `docker compose up -d --build` and waits for dashboard healthy.

## Refresh & publish pipeline (`scripts/refresh_warehouse.py`)

`--once` / `--loop` / `--healthcheck`. Each run: flock `.refresh.lock` → build into `.staging/warehouse.duckdb`
→ `REFRESH_EXTRACT_CMD` → `REFRESH_DBT_CMD` (`dbt build --profiles-dir .`) → validate (all 5 marts,
`fact_sales` non-empty, `CHECKPOINT` so no `.wal`) → `os.replace` atomic swap → optional
`REFRESH_PUBLISH_CMD` → status file. Failures keep the previous warehouse live and record `error`.
Publish failure does **not** fail the refresh (dashboard data is already fresh). Loop is clock-aligned
(`REFRESH_EVERY_MIN`, default 60; hosted 15). `REFRESH_SEED` copies the image's warehouse in when the
volume is empty. Env: `REFRESH_DATA_DIR=/data`, `REFRESH_STALE_HOURS=3`, plus the three `_CMD` vars.

`extract_postgres.py` attaches the source READ_ONLY and runs `EXTRACT_MAPPING`
(`scripts/postgres_mapping.sql`), which must create views `sales` and `targets` with the exact
column contract; `--inspect` lists tables/columns/estimates without row values.

`publish_marts_to_postgres.py` copies every `marts` table into `marts_staging` then swaps schemas in
one DO block (`DROP SCHEMA marts; ALTER SCHEMA marts_staging RENAME TO marts;` + grants to
`PUBLISH_GRANT_TO`). Uses DuckDB's postgres extension (+ `postgres_execute`/`postgres_clear_cache`).

## Local enterprise stack (`docker/docker-compose.yml`)

Project `agentic-analytics`: `postgres:16.16-alpine` (127.0.0.1:5432), `db-init` (creates
`metabase_app`), `cube` (127.0.0.1:4000 dev Playground + 15432 SQL API), `cubestore`,
`metabase` (127.0.0.1:3000). Secrets from `docker/.env` (copy `.env.example`); `CUBE_SQL_USERS` JSON
maps SQL users to security contexts. `check_enterprise_stack.py` is the live smoke test (marts
published, REST admin vs rep, SQL API per user, wrong password refused).

## CI (`.github/workflows/tests.yml`)

Jobs: `core` (pytest on `reference/`; Py3.12 × DuckDB locked/1.4.4/1.3.2 + Py3.11 × locked),
`enterprise-static` (`docker compose config` + `node --check cube.js` + `cube_rls_unit_check.js` on
`reference/`), `spec-sync`, `dashboard` (dashboard/pages + extract/refresh tests, then validates
`deploy/docker-compose.yml` with throwaway env values and touched empty `source.env`/`demo-postgres.env`),
`dashboard-image` (builds image incl. `dbt build`, health check, one refresher run + `--healthcheck`).
Pinned: uv 0.11.16, Node 24, actions by SHA.

## Security invariants (do not weaken)

- Every DuckDB connection in the MCP server goes through `_connect()`: `allowed_directories`
  (absolute lake + relative `data_lake/`), `enable_external_access=false`,
  `lock_configuration=true`, verified; **fail closed** if the sandbox cannot be applied.
  `DATA_LAKE_DIR` must be a dedicated subdirectory, never the project dir/parent.
- `query_duckdb` accepts exactly one SELECT-family or EXPLAIN statement, classified by
  DuckDB's parser (not regex), on a sandboxed connection. Warehouse is opened read-only.
- The MCP query tool is a **trusted-analyst** tool: it reads all rows; it has no RLS.
- RLS exists only in Cube (`docker/cube_schema/cube.js`): `role=admin` sees all; any other context
  must carry `rep_id` (else denied) and gets an equality filter on every RLS cube the query touches,
  including member-expression/subquery shapes (fail closed). Never remove deny-by-default.
- The Streamlit dashboard has **no RLS**; it binds `127.0.0.1` locally and sits behind
  Cloudflare Access when hosted. Per-user dashboards belong in Metabase via Cube.
- Metabase reads **through** Cube's SQL API only (`admin` / `rep01`), never the marts directly.
- `setup_metabase.py` re-verifies Boonsom's restrictions on every deploy (exit 1 if broken).
- Source Postgres is attached READ_ONLY with a read-only login; hosted also forces read-only
  transactions + 15 s statement timeout (`PGOPTIONS`). Passwords are redacted in every error path.
- Secrets never go in git: `docker/.env`, `deploy/{analytics,source,demo-postgres}.env`,
  `deploy/.env`, `deploy/cloudflared/*.json`, `.mcp.json`, `.user.yml`.
- Containers run read-only rootfs, `cap_drop: ALL`, `no-new-privileges`, non-root user (10001).

## Gotchas

- DuckDB allows one writer per file. Conflicts surface as `lock_conflict` + hint; close the CLI/DBeaver
  before dbt runs. The dashboard and publish script open read-only.
- dbt staging views use relative `read_parquet('data_lake/…')`; commands must run with the project
  root as CWD (the MCP server pins it, `profiles.yml` notes it).
- In the hosted image `data_lake/` is a symlink to `/tmp/data_lake` (read-only rootfs); the refresher
  creates the target each run and dbt writes to `/tmp/dbt/{target,logs}`.
- `demo-postgres` is "healthy" only after its init creates `dashboard_reader`; a half-finished init
  needs the `demo-pgdata` volume dropped and a redeploy.
- Cube SQL API does not support every SQL shape (two hand-written subqueries joined → "Use
  __cubeJoinField"; `WHERE x='a' OR 1=1` fails). Use `CROSS JOIN` between cubes instead.
- `Courses` is intentionally unfiltered by RLS (not sensitive); add to `RLS_MEMBERS` to filter it.
- Metabase OSS cannot hide a connection's data from a group, only block querying/collection access —
  Cube's login is the real boundary.
- The hosted source is `demo-postgres` (mock ERP); a real database needs `deploy/source.env` + an
  adapted `scripts/postgres_mapping.sql`, then drop the demo services and the refresher's `depends_on`.
- `cloudflared tunnel route dns` follows `~/.cloudflared/config.yml` if it names another tunnel —
  always pass `--config` and the tunnel ID.
- `docker compose` `env_file: required: false` is ignored by older Compose; CI touches empty files.

## Commands

```bash
# core (reference copy — what CI's matrix runs)
cd reference/agentic_analytics_demo && uv sync --frozen && uv run pytest -v   # 47 passed

# implemented copy
cd agentic_analytics_demo
uv sync --group dashboard
uv run pytest tests/test_dashboard.py tests/test_dashboard_pages.py -v            # 18
uv run pytest tests/test_extract_postgres.py tests/test_refresh_warehouse.py -v   # 19
uv run pytest tests/test_mcp_server.py -v                                         # 47

# pipeline by hand
uv run python generate_mock_lake.py
uv run dbt build --profiles-dir .
uv run python scripts/write_mcp_config.py     # then restart the MCP client
uv run --group dashboard streamlit run dashboard/app.py   # http://127.0.0.1:8501

# hosted compose, static check (needs throwaway env values; touch optional env files)
docker compose --env-file <ci.env> -f deploy/docker-compose.yml config --quiet

# spec
python3 tools/spec/build_spec.py && python3 tools/spec/build_spec.py --check
# → "up to date (23 reference files + 28 add-on files, 7062 lines)"

# deploy / operate (server)
agentic_analytics_demo/deploy/deploy.sh
cd ~/agentic-dashboard/deploy && docker compose ps
docker compose exec refresher python scripts/refresh_warehouse.py --once
curl -s 127.0.0.1:8502/_stcore/health
```

## Known limitations / backlog (spec §12)

By design: MCP has no RLS; dashboard has no RLS; direct Postgres on `127.0.0.1:5432` bypasses Cube;
Cube SQL API coverage limits; `Courses` cube unfiltered; Metabase OSS permission limits; enterprise
tested on one machine (Docker 29.9.3, macOS arm64); hosted source is a demo DB; DuckDB 1.x accepts
read-only info pragmas (`PRAGMA version`, `table_info`) that 2.x rejects.
Open work: MCP SDK 2.x migration (`mcp.server.mcpserver.MCPServer`); Python 3.13+ untested
(`requires-python <3.13`); `data_tests/` has no singular dbt tests; live enterprise checks
(`check_enterprise_stack.py`) and `setup_metabase.py` are manual-only on hosted (not in CI).

## Conventions

- Report timestamps in **Bangkok time** (Asia/Bangkok, UTC+7).
- Workflow: commit on `b_pbv_main`, push, `gh pr create --base main`, merge, then update
  local `main` (`git fetch && git branch -f main origin/main`).
- Keep README/spec in sync with reality; regenerate the spec after any embedded-file change.
- Target the `reference/` copy first for core changes; add-ons (dashboard/deploy) only exist in
  `agentic_analytics_demo/`.

## Current state (2026-12-05)

- Every change lands on `b_pbv_main` → PR → merge into `main`; the two branches are kept in sync
  (`git fetch && git branch -f main origin/main`). PRs #1–#5 done; tree clean, no stashes.
- CI on `main` is green (8/8 jobs). Last verified run: `47515573027` — 4× `core`,
  `enterprise-static`, `spec-sync`, `dashboard`, `dashboard-image`.
- Spec `--check` passes; local `warehouse.duckdb` has the 5 marts tables and 24 `fact_sales` rows.
- Verified locally 2026-12-05: `reference/` core suite **47 passed** (52.7 s); implemented copy
  dashboard + pages + extract + refresh **37 passed** (3.5 s, i.e. 18 + 19).
- The v1.0 `.docx` is gone from the tree; recoverable at git commit `6ad4e85`.
- This file was last reviewed by reading every tracked file and re-running the suites and
  `build_spec.py --check`; treat its counts as measured, not assumed. Update this section only
  with durable facts (avoid per-PR SHAs, which go stale on every merge).
