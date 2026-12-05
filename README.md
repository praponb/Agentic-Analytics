# Agentic Analytics (dbt + DuckDB + FastMCP)

[![Tests](https://github.com/praponb/Agentic-Analytics/actions/workflows/tests.yml/badge.svg)](https://github.com/praponb/Agentic-Analytics/actions/workflows/tests.yml)

An open-source blueprint for "chat with your data" and AI-assisted data modelling, without Power BI or Microsoft Fabric. An AI client such as Claude Code or Claude Desktop talks to an MCP server that can explore a local data lake, query a DuckDB warehouse, scaffold dbt models and run dbt tests. An optional Docker stack (Postgres, Cube, Metabase) adds a semantic layer with row-level security for dashboards.

## What's in this repo

| Path | What it is |
|---|---|
| [`Agentic Analytics Spec v1.1.md`](Agentic%20Analytics%20Spec%20v1.1.md) | **The spec to use.** Corrected and tested implementation spec. Hand this file to Claude Code. Section 0 lists every fix made to v1.0. |
| [`reference/agentic_analytics_demo/`](reference/agentic_analytics_demo/) | A working copy of every file in the spec. The spec's code blocks are generated from these files, so the two always match. |
| [`agentic_analytics_demo/`](agentic_analytics_demo/) | The project implemented from the spec (Section 10 checklist), including the dbt models the MCP tools generated, plus the sales dashboard and its hosting (see below; spec Section 11). |
| `Agentic Analytics (dbt + DuckDB + FastMCP) Spec.docx` | The original v1.0 spec, kept for reference only. It has known blocking problems (see Section 0 of v1.1); do not implement from it. |
| [`tools/spec/`](tools/spec/) | Generator for the v1.1 spec: `spec_template.md` (the prose) and `build_spec.py`, which embeds the project files. Edit the template or a project file, then run `python3 tools/spec/build_spec.py`; CI fails if the committed spec is out of date (`--check`). |

## Project links

The project has two public hostnames: `agentic-dashboard.praponb.com` (the dashboard and its `/source` and `/flow` pages) and `agentic-metabase.praponb.com`. `agentic-cube.praponb.com` was removed on 2026-12-03; Cube is internal only.

The hosted sites sit behind Cloudflare Access (policy "Owner only"), which emails a one-time code. Passwords are never kept in this repo: the Metabase ones are in `~/agentic-dashboard/deploy/analytics.env` on the server.

| What | Link |
|---|---|
| Sales dashboard | https://agentic-dashboard.praponb.com |
| Dashboard: Source database page | https://agentic-dashboard.praponb.com/source |
| Dashboard: Data flow & BI tools page | https://agentic-dashboard.praponb.com/flow |
| Metabase (BI, reads through Cube) | https://agentic-metabase.praponb.com — admin login = `MB_ADMIN_EMAIL` in `analytics.env`; `boonsom@praponb.com` sees only REP01 rows |
| Cube (semantic layer) | No public hostname: production mode, reachable only inside the Compose network (`cube:4000` REST, `cube:15432` SQL API) |
| GitHub repository (private) | https://github.com/praponb/Agentic-Analytics |
| CI runs | https://github.com/praponb/Agentic-Analytics/actions |
| Cloudflare DNS (`praponb.com` zone) | https://dash.cloudflare.com/55b3a52db32f37d330d8430e04cfa258/praponb.com/dns/records |
| Cloudflare Access applications (app `agentic-dashboard`) | https://one.dash.cloudflare.com/55b3a52db32f37d330d8430e04cfa258/access/apps |
| Cloudflare Access login page | https://praponb.cloudflareaccess.com |
| Server (SSH) | `ssh prapon@192.168.1.49`, Compose project in `~/agentic-dashboard` |
| Dashboard health check, on the server | http://127.0.0.1:8502/_stcore/health |
| Demo Postgres (no web UI) | `ssh -L 55432:127.0.0.1:55432 prapon@192.168.1.49`, then `localhost:55432`, database `sales_demo` |
| Local dashboard (development) | http://localhost:8501 |
| Local enterprise stack (development, `docker/docker-compose.yml`) | Metabase http://localhost:3000, Cube http://localhost:4000 (REST, and Playground in dev mode), Cube SQL API `localhost:15432` |

## Verification status

| Part | Status |
|---|---|
| Local core: dbt + DuckDB + MCP server | Tested. `pytest` 47/47 on DuckDB 2.0.1, 1.4.4 and 1.3.2 with Python 3.12, and on Python 3.11; `dbt build` 66/66; MCP protocol tested over STDIO. GitHub Actions re-runs this on every push (see below). |
| Enterprise stack: Postgres + Cube + Metabase | Tested live on Docker (macOS, arm64) in both dev and production mode. Row-level security checked through the Cube REST API, the Cube SQL API and Metabase. |

## Quick start (local core)

Needs [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 itself if needed.

```bash
cd reference/agentic_analytics_demo
uv sync                                    # install dependencies from uv.lock
uv run python generate_mock_lake.py        # create sample data in data_lake/
uv run dbt debug --profiles-dir .          # check the dbt setup
uv run pytest -v                           # expect 47 passed
uv run python scripts/write_mcp_config.py  # register the MCP server, then restart Claude Code
```

Then try the live prompt in Section 10 of the spec. It should report FY2026 sales against target for 4 sales reps.

## Optional: enterprise stack

Needs Docker. Follow Section 7 of the spec. In short:

```bash
cd reference/agentic_analytics_demo
cp docker/.env.example docker/.env                  # then change every secret
docker compose -f docker/docker-compose.yml up -d
uv run python scripts/publish_marts_to_postgres.py  # copy marts to Postgres
uv run python scripts/check_enterprise_stack.py     # expect "ALL CHECKS PASSED"
```

Services listen on `127.0.0.1` only: Metabase on port 3000, Cube on 4000 (REST and Playground) and 15432 (SQL API).

## Sales dashboard (https://agentic-dashboard.praponb.com)

A small Streamlit app in [`agentic_analytics_demo/dashboard/`](agentic_analytics_demo/dashboard/) that reads the dbt marts in `warehouse.duckdb` directly. No Docker needed.

```bash
cd agentic_analytics_demo
uv sync --group dashboard                                  # adds Streamlit (optional group)
uv run --group dashboard streamlit run dashboard/app.py    # then open http://localhost:8501
```

- **Shows:** revenue, orders, seats, target and % of target; actual vs. target by rep; revenue by month across the fiscal year (October to September); revenue by course, region and channel; the order lines, with a CSV download.
- **Filters:** fiscal year (defaults to the latest finished one), sales rep, region, channel and course. Targets exist per rep and fiscal year, so the target figures ignore the region, channel and course filters.
- **Data:** each query opens `warehouse.duckdb` read-only for a moment, so it doesn't block `dbt` runs or the refresher. If a writer holds the file, the page says so; refresh once it's done. Set `DASHBOARD_DUCKDB_PATH` to read another warehouse file.
- **Security:** no row-level security. Everyone who can open the page sees every row, so locally it listens on `127.0.0.1` only (`.streamlit/config.toml`), and the hosted copy sits behind a Cloudflare Access login. Use Metabase via Cube for per-user dashboards.

### Hosting

The hosted copy runs on the Ubuntu server `192.168.1.49` as the Docker Compose project `agentic-dashboard` (in `~/agentic-dashboard`). Nothing listens on a public port: a dedicated Cloudflare Tunnel carries the traffic.

```
browser ─► Cloudflare Access ─► Tunnel "agentic-dashboard" ─┬─► dashboard:8501   agentic-dashboard
                                                            └─► metabase:3000    agentic-metabase
source Postgres ─► refresher (every 15 min: extract → dbt build → validate → atomic swap) → volume "warehouse" → dashboard
                                  └─► publish marts → analytics-postgres → cube (RLS) → metabase (SQL API: admin / rep01)
```

- **Image:** [`Dockerfile.dashboard`](agentic_analytics_demo/Dockerfile.dashboard). Its build stage generates the mock lake and runs `dbt build`, so **a failing dbt test fails the deploy**. dbt stays in the build stage: the runtime image holds only the `dashboard` dependency group (Streamlit + DuckDB) and `warehouse.duckdb`, and runs as a non-root user on a read-only filesystem.
- **Refresher:** the same image's `refresher` target rebuilds the warehouse every 15 minutes (:00, :15, :30 and :45 Bangkok time): extract → `dbt build` → validate → atomic swap into the `warehouse` volume. A failed run keeps the previous data live. On first start it seeds the volume with the warehouse built into the image. After each successful swap it publishes the marts to `analytics-postgres`.
- **Compose:** [`deploy/docker-compose.yml`](agentic_analytics_demo/deploy/docker-compose.yml). Services: `refresher`, `demo-postgres` + `demo-feeder` (the mock source ERP, see below), `dashboard`, `analytics-postgres`, `cubestore`, `cube`, `metabase`, one-shot `metabase-setup`, and `tunnel`. The dashboard is also on `127.0.0.1:8502` on the server for checks, because 8501 is taken there; `demo-postgres` is on `127.0.0.1:55432` for psql/DBeaver over SSH.
- **Source:** until a real database is connected, the refresher extracts from `demo-postgres`, a mock training-company ERP loaded once when its volume is created (about 50,000 order lines since 2022, with reps joining/leaving and courses launching/retiring). The `demo-feeder` adds 1–2 orders five minutes before each refresh. To use a real database, put its read-only login in `deploy/source.env`, adapt `scripts/postgres_mapping.sql`, and remove the demo services (Section 11.3 of the spec).
- **Cube and Metabase:** `analytics-postgres` holds the published marts (read by Cube's `cube_reader`) and Metabase's settings. Cube runs in production mode with no public hostname: its REST (`cube:4000`) and SQL (`cube:15432`) APIs are reachable only inside the Compose network. `metabase-setup` creates the admin and Boonsom accounts, both Cube connections, permissions, collections and starter dashboards, then verifies Boonsom sees only REP01 rows.
- **Tunnel:** [`deploy/cloudflared/config.yml`](agentic_analytics_demo/deploy/cloudflared/config.yml). The credentials file `deploy/cloudflared/<tunnel-id>.json` is git-ignored. `deploy.sh` copies it to the server with mode 600.
- **DNS:** a proxied CNAME `agentic-dashboard` → `<tunnel-id>.cfargotunnel.com` in the `praponb.com` zone.
- **Login:** Cloudflare Zero Trust → Access → Applications → `agentic-dashboard`, using the reusable "Owner only" policy.

Deploy or update from the Mac (copies the project, rebuilds the image, restarts, waits for healthy):

```bash
agentic_analytics_demo/deploy/deploy.sh                 # DEPLOY_HOST=user@host to override
```

Operate on the server:

```bash
cd ~/agentic-dashboard/deploy
docker compose ps                              # all services up, dashboard (healthy)
docker compose logs -f tunnel                  # "Registered tunnel connection" x4
docker compose logs -f refresher               # one "refreshed /data/warehouse.duckdb ..." per 15 min
docker compose exec refresher python scripts/refresh_warehouse.py --once   # refresh now
curl -s 127.0.0.1:8502/_stcore/health          # ok
docker compose down                            # take the sites offline (Access still blocks the hostnames)
```

Remove completely: `docker compose down --volumes --rmi local` on the server (this also drops `warehouse`, `demo-pgdata`, `analytics-pgdata` and `cube-store`), delete `deploy/analytics.env`, `deploy/source.env` and `deploy/demo-postgres.env` on the server, then delete the DNS record and the Access application in Cloudflare, and run `cloudflared tunnel delete agentic-dashboard` on the Mac.

> **Gotcha:** if `~/.cloudflared/config.yml` names another tunnel, `cloudflared tunnel route dns <name> <host>` routes to **that** tunnel. Pass the config explicitly: `cloudflared tunnel --config agentic_analytics_demo/deploy/cloudflared/config.yml route dns --overwrite-dns <tunnel-id> agentic-dashboard.praponb.com`.

## Continuous integration

[`.github/workflows/tests.yml`](.github/workflows/tests.yml) runs on every push to `main` or `b_pbv_main`, on pull requests and on demand:
- **pytest:** the full suite on Ubuntu with Python 3.12 + DuckDB 2.0.1, 1.4.4 and 1.3.2, and Python 3.11 + DuckDB 2.0.1.
- **Docker stack (static):** `docker compose config` and the `cube.js` row-level security unit checks. CI does not start the containers; run `scripts/check_enterprise_stack.py` locally for the live check.
- **Dashboard:** `agentic_analytics_demo/tests/test_dashboard.py` (10 tests: figures, filters, fiscal months, missing or locked warehouse, the app rendering headless) and `test_dashboard_pages.py` (7 tests: source-page SQL builders, JWT, page rendering without configuration).
- **Extract and refresh:** `test_extract_postgres.py` (source mapping, Bangkok dates, discount folding, redaction) and `test_refresh_warehouse.py` (atomic swap, failed build keeps old data, lock, seed, healthcheck, publish).
- **Dashboard image:** builds `Dockerfile.dashboard` (including `dbt build`) and checks that the container starts healthy, without the tunnel. It also builds the `refresher` image, runs one real refresh into a volume, and checks `--healthcheck`.
- **Deploy config:** validates `deploy/docker-compose.yml` with `docker compose config` using throwaway env values, so a broken hosted stack fails before `deploy.sh` runs on the server.
- **Spec in sync:** `tools/spec/build_spec.py --check` fails if the spec was not rebuilt after a template or embedded-file change.

## Security in one paragraph

The MCP query tool is for trusted analysts. It is read-only and its file access is limited to `data_lake/`, but it can read every row in the warehouse. Row-level security exists only in Cube: dashboards must connect through Cube (Metabase connects to Cube's SQL API), not directly to Postgres. Section 3 of the spec has the details.

## Fiscal years

Fiscal years start on 1 October and are named by the year they end in (October 2025 is FY2026), as in the Thai government. To name them by the start year instead, pass `fiscal_year_naming='start'` to `create_dim_date_model`.

## Known limitations

See Section 12 of the spec. The main ones:
- The MCP server targets MCP Python SDK 1.x.
- DuckDB allows only one writing process at a time.
- Lake CSV files must be UTF-8.
- Cube's SQL API cannot run every SQL shape.

## License

[MIT](LICENSE)
