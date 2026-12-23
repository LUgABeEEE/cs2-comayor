#!/usr/bin/env python3
"""Read-only smoke for the CS2MCP optional-mod bridge surface.

Only issues GET requests. Never calls /build/*, /sim/*, /fiscal/* writes or any
other state-changing endpoint. Standard library only (Windows Python 3).

Usage:
    python smoke_mods_host.py [--base http://127.0.0.1:8642] [--token-env CS2MCP_TOKEN]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

READ_ONLY_MOD_ROUTES = [
    "/fiscal/status",
    "/fiscal/summary",
    "/fiscal/tax-rates",
    "/fiscal/district",
    "/fiscal/service-budgets",
    "/fiscal/history",
]

# TTE read-only routes are probed only if they are in the bridge's published
# allow-list returned by /mods/status -> modRoutePolicy.readOnlyRoutes.
TTE_PREFIX = "/tte/"


def get(base: str, path: str, token: str | None, timeout: float = 10.0) -> tuple[int | None, Any, str | None]:
    url = base.rstrip("/") + path
    headers = {"Accept": "application/json"}
    if token:
        headers["X-CS2MCP-Token"] = token
    req = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        status = e.code
    except Exception as e:  # connection refused, timeout, ...
        return None, None, f"{type(e).__name__}: {e}"
    try:
        return status, json.loads(raw.decode("utf-8")), None
    except Exception:
        return status, None, raw.decode("utf-8", "replace")[:300]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("CS2MCP_BASE", "http://127.0.0.1:8642"))
    ap.add_argument("--token-env", default="CS2MCP_TOKEN")
    args = ap.parse_args()
    token = os.environ.get(args.token_env) or None

    problems: list[str] = []

    status, ping, err = get(args.base, "/ping", token)
    print(f"[ping] status={status} err={err} body={json.dumps(ping, ensure_ascii=False) if ping is not None else None}")
    if status != 200 or not isinstance(ping, dict) or ping.get("ok") is not True:
        problems.append("/ping did not return 200 {ok:true}")

    status, st, err = get(args.base, "/mods/status", token)
    print(f"[mods/status] status={status} err={err}")
    if status != 200 or not isinstance(st, dict):
        problems.append(f"/mods/status failed: status={status} err={err}")
        st = {}
    else:
        if st.get("schema") != "cs2mcp/mods-status-v1":
            problems.append("unexpected /mods/status schema")
        if st.get("readOnly") is not True:
            problems.append("/mods/status readOnly != true")
        print(json.dumps({k: st.get(k) for k in ("bridgeVersion", "bridgeAssemblyVersion", "server", "handlers", "modRoutePolicy", "warnings")}, ensure_ascii=False, indent=2))
        for key in ("tte", "fiscal"):
            mod = (st.get("mods") or {}).get(key) or {}
            print(f"[mod:{key}] detected={mod.get('detected')} assemblies={[a.get('name') for a in mod.get('assemblies', [])]}")
        handlers = st.get("handlers") or {}
        for key in ("tte", "fiscal"):
            if not (handlers.get(key) or {}).get("available"):
                print(f"[note] handler {key} not linked in this build (expected 503 on /{key}/*)")

    allow = (st.get("modRoutePolicy") or {}).get("readOnlyRoutes") or []
    routes = list(READ_ONLY_MOD_ROUTES)
    for r in allow:
        if isinstance(r, str) and r.startswith(TTE_PREFIX) and r not in routes:
            routes.append(r)
    for path in routes:
        status, body, err = get(args.base, path, token)
        ok = status in (200, 404, 503) and err is None
        print(f"[read:{path}] status={status} ok={ok} err={err} keys={sorted(body.keys()) if isinstance(body, dict) else None}")
        if not ok:
            problems.append(f"GET {path} unexpected: status={status} err={err}")

    print("RESULT:", "PASS" if not problems else "ATTENTION")
    for p in problems:
        print(" -", p)
    return 0 if not problems else 2


if __name__ == "__main__":
    sys.exit(main())
