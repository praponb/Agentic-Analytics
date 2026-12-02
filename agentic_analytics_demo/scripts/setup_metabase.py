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
