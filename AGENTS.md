# Agentic Analytics — project memory

Durable notes for agents working in this repo. Keep this file current; it is the
first thing a new session should read.

## What this project is

Open-source “chat with your data + AI-assisted dbt modelling” blueprint:
dbt + DuckDB + FastMCP, plus an optional governed BI stack (PostgreSQL → Cube → Metabase)
and a hosted Streamlit dashboard. Fiscal years run **October–September, named by the
year they end in** (Oct 2025 = FY2026), Thai-government style.

Data flow:
`data_lake/` (Parquet/CSV) → dbt staging (views) → marts (star schema) in `warehouse.duckdb`
→ MCP server (read-only, sandboxed) for AI clients
→ optional: `publish_marts_to_postgres.py` → Postgres → Cube (semantic layer + RLS) → Metabase.
Hosted copy: source Postgres → `refresher` (extract → dbt build → validate → atomic swap,
every 15 min) → `warehouse` volume → dashboard; marts also published to `analytics-postgres`
→ Cube (production mode, RLS) → Metabase.

## Two copies — do not mix them up

- `reference/agentic_analytics_demo/` — the canonical **core** project; the spec is
  generated from these files. Change core behaviour here first.
- `agentic_analytics_demo/` — the **implemented** project (spec §10 done) plus optional
  add-ons: `dashboard/`, `deploy/`, `Dockerfile.dashboard`, extra scripts/tests, generated
  marts. Core files are mostly identical; intentional drift: `order_number` in the lake
  and `fact_sales`, extended `dim_date` FY2020–FY2035, richer Cube `sales.yml`.

Spec generation: `tools/spec/spec_template.md` has `<<FILE:…>>` (from `reference/`) and
`<<PFILE:…>>` (from `agentic_analytics_demo/`) placeholders. After editing either copy or
the template run `python3 tools/spec/build_spec.py`; CI fails on `--check` if
`Agentic Analytics Spec v1.1.md` is stale. Never hand-edit the generated spec.

## Commands

```bash
# core (reference copy — what CI's matrix runs)
cd reference/agentic_analytics_demo && uv sync --frozen && uv run pytest -v   # 47 tests

# implemented copy
cd agentic_analytics_demo
uv sync --group dashboard
uv run pytest tests/test_extract_postgres.py tests/test_refresh_warehouse.py -v   # 19
uv run pytest tests/test_dashboard.py tests/test_dashboard_pages.py -v            # 18

# pipeline by hand
uv run python generate_mock_lake.py
uv run dbt build --profiles-dir .
uv run python scripts/write_mcp_config.py     # then restart the MCP client

# hosted compose, static check (needs throwaway env values; touch optional env files)
docker compose --env-file <ci.env> -f deploy/docker-compose.yml config --quiet

# spec
python3 tools/spec/build_spec.py && python3 tools/spec/build_spec.py --check
```

## Security invariants (do not weaken)

- Every DuckDB connection in the MCP server goes through `_connect()`: `allowed_directories`
  (absolute lake + relative `data_lake/`), `enable_external_access=false`,
  `lock_configuration=true`, verified; **fail closed** if the sandbox cannot be applied.
  `DATA_LAKE_DIR` must be a dedicated subdirectory, never the project dir/parent.
- `query_duckdb` accepts exactly one SELECT-family or EXPLAIN statement, classified by
  DuckDB's parser (not regex), on a sandboxed connection. Warehouse is opened read-only.
- The MCP query tool is a **trusted-analyst** tool: it reads all rows; it has no RLS.
- RLS exists only in Cube (`docker/cube_schema/cube.js`): non-admin contexts get a
  `rep_id` filter per cube; missing role/rep_id is denied. Never remove deny-by-default.
- The Streamlit dashboard has **no RLS**; it binds `127.0.0.1` locally and sits behind
  Cloudflare Access when hosted. Per-user dashboards belong in Metabase via Cube.
- Secrets never go in git: `docker/.env`, `deploy/{analytics,source,demo-postgres}.env`,
  `deploy/cloudflared/*.json`, `.mcp.json`. Redact passwords in error messages.

## Gotchas

- DuckDB allows one writer per file. Conflicts surface as `lock_conflict` + hint; close
  the CLI/DBeaver before dbt runs. The dashboard opens read-only per query.
- dbt staging views use relative `read_parquet('data_lake/…')`; tools must run with the
  project root as CWD (the MCP server pins it).
- dbt selectors are tokenized and any `-flag` token is rejected (no flag injection).
- `run_results.json` is deleted before each dbt command, so failures never show stale results.
- Lake CSVs must be UTF-8 (convert TIS-620/CP874).
- Cube SQL API does not support every SQL shape (subquery joins, `WHERE … OR 1=1` fail).
- The hosted demo source is `demo-postgres` (mock ERP, ~50k order lines since 2022);
  a real source needs `deploy/source.env` + an adapted `scripts/postgres_mapping.sql`.

## Hosted deploy (server `prapon@192.168.1.49`, project `~/agentic-dashboard`)

- Compose services: `refresher`, `demo-postgres`, `demo-feeder`, `dashboard`,
  `analytics-postgres`, `cubestore`, `cube` (prod mode, no public hostname),
  `metabase`, `metabase-setup`, `tunnel`.
- Hostnames: `agentic-dashboard.praponb.com`, `agentic-metabase.praponb.com` (both behind
  Cloudflare Access “Owner only”). Deploy with `agentic_analytics_demo/deploy/deploy.sh`.
- Operate: `docker compose ps`; refresh now with
  `docker compose exec refresher python scripts/refresh_warehouse.py --once`.
- Cube and Metabase are only reachable inside the Compose network; `demo-postgres` is on
  `127.0.0.1:55432` for SSH tunnels.

## CI (`.github/workflows/tests.yml`)

Jobs: `core` (pytest matrix on `reference/`: Py3.12 × DuckDB locked/1.4.4/1.3.2, Py3.11 ×
locked), `enterprise-static` (compose config + `cube.js` RLS unit checks on `reference/`),
`spec-sync`, `dashboard` (dashboard + extract/refresh tests, hosted compose config),
`dashboard-image` (builds image with `dbt build`, health check, one refresher run).

## Known limitations / backlog (spec §12)

By design: MCP has no RLS; dashboard has no RLS; direct Postgres on `127.0.0.1:5432`
bypasses Cube; Cube SQL API coverage limits; `Courses` cube unfiltered; Metabase OSS
permission limits; enterprise tested on one machine; hosted source is a demo DB.
Open work: MCP SDK 2.x migration (`mcp.server.mcpserver.MCPServer`); Python 3.13+
untested; `data_tests/` has no singular dbt tests; live enterprise checks
(`check_enterprise_stack.py`) and `setup_metabase.py` are manual (not in CI).

## Conventions

- Report timestamps in **Bangkok time** (Asia/Bangkok, UTC+7).
- Workflow: commit on `b_pbv_main`, push, `gh pr create --base main`, merge, then update
  local `main` (`git fetch && git branch -f main origin/main`).
- Keep README/spec in sync with reality; regenerate the spec after any embedded-file change.

## Recent state (2026-12-05)

- `main` includes PR #1 (README/CI/spec sync) and PR #2 (removed the v1.0 `.docx`).
- The v1.0 `.docx` is gone from the tree; recoverable at git commit `6ad4e85`.
- Core suite 47 passed; extract/refresh 19 passed; dashboard/pages 18 passed locally.
