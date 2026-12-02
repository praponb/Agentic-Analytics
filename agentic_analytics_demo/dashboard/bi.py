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
