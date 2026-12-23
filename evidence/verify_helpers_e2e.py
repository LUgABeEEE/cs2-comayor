#!/usr/bin/env python3
"""Independent end-to-end verification harness for cs2-comayor/helpers (t5).

Written by the verifier. It does NOT import anything from helpers/tests; it starts its
own scripted loopback HTTP fake bridge, launches every helper CLI as a real subprocess,
and inspects the HTTP traffic, exit codes, stdout/stderr and workdir artifacts.

Nothing here ever contacts 127.0.0.1:8642 or any non-loopback address. Every bridge this
script starts binds 127.0.0.1:0 (ephemeral port).

Usage (from the repo root or anywhere):
    python evidence/verify_helpers_e2e.py [--keep] [--only PREFIX]

Exit code 0 = every check passed. Observations (documented behavioural probes that are
NOT pass/fail acceptance checks) are printed separately.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HELPERS = ROOT / "helpers"

TOKEN = "verify-secret-token-4f9c2a"

RESULTS = []      # (cid, ok, detail)
OBSERVATIONS = []  # (oid, text)
NOTES = []


def check(cid, detail, cond):
    RESULTS.append((cid, bool(cond), str(detail)))
    marker = "PASS" if cond else "FAIL"
    print(f"[{marker}] {cid}: {detail}", flush=True)
    return bool(cond)


def observe(oid, text):
    OBSERVATIONS.append((oid, text))
    print(f"[OBS ] {oid}: {text}", flush=True)


def note(text):
    NOTES.append(text)
    print(f"[note] {text}", flush=True)


def wait_for(predicate, timeout=15.0, interval=0.02):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(interval)
    try:
        return bool(predicate())
    except Exception:
        return False


# =========================================================================== fake bridge


class Seq:
    def __init__(self, *items):
        self.items = list(items)


class FakeBridge:
    """Scripted loopback fake. A route value is (status, body) | callable(rec)->value |
    Seq(...) | ("drop",) | bytes (raw malformed 200 body)."""

    def __init__(self):
        self.lock = threading.RLock()
        self.requests = []
        self.routes = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer._handle(self, "GET")

            def do_POST(self):
                outer._handle(self, "POST")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        try:
            self.httpd.shutdown()
        finally:
            self.httpd.server_close()

    def route(self, key, *actions):
        if not isinstance(key, tuple):
            key = ("*", key)
        with self.lock:
            self.routes[key] = Seq(*actions) if len(actions) > 1 else actions[0]

    def _resolve(self, spec, rec):
        while True:
            if isinstance(spec, Seq):
                if len(spec.items) > 1:
                    spec = spec.items.pop(0)
                else:
                    spec = spec.items[0]
                continue
            if callable(spec):
                spec = spec(rec)
                continue
            return spec

    def _handle(self, h, method):
        parsed = urlsplit(h.path)
        params = dict(parse_qsl(parsed.query, keep_blank_values=True))
        length = int(h.headers.get("Content-Length") or 0)
        body = h.rfile.read(length) if length else b""
        rec = {
            "method": method, "path": parsed.path, "params": params, "raw_query": parsed.query,
            "headers": {k.lower(): v for k, v in h.headers.items()}, "body_len": len(body),
        }
        with self.lock:
            self.requests.append(rec)
            spec = self.routes.get((method, parsed.path))
            if spec is None:
                spec = self.routes.get(("*", parsed.path))
            if spec is None:
                spec = (404, {"error": f"fake: no route for {method} {parsed.path}"})
            try:
                action = self._resolve(spec, rec)
            except Exception:
                action = (500, {"error": "fake route raised: " + traceback.format_exc()[-300:]})
        if isinstance(action, bytes):
            raw, status = action, 200
        else:
            raw, status = None, None
        if not isinstance(action, bytes):
            if action == ("drop",):
                h.close_connection = True
                try:
                    h.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    h.connection.close()
                except OSError:
                    pass
                return
            status, payload = action
            if isinstance(payload, bytes):
                raw = payload
            else:
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        h.send_response(int(status))
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        try:
            h.wfile.write(raw)
            h.wfile.flush()
        except OSError:
            pass

    # -- inspection helpers --
    def posts(self, path=None):
        with self.lock:
            return [r for r in self.requests if r["method"] == "POST" and (path is None or r["path"] == path)]

    def gets(self, path=None):
        with self.lock:
            return [r for r in self.requests if r["method"] == "GET" and (path is None or r["path"] == path)]

    def paths(self, method=None):
        with self.lock:
            return [r["path"] for r in self.requests if method is None or r["method"] == method]


# =========================================================================== sample bodies


PING = {"ok": True, "mod": "CS2MCP", "version": "0.9.0-verify-fake", "gameMode": "Game", "isLoading": False}


def state_body(paused=True, frame=1000, forced=None, city=True, mode="Game"):
    return {
        "gameMode": mode, "isLoading": False, "cityLoaded": city, "cityName": "Verifyville" if city else None,
        "simulation": None if not city else {
            "paused": paused, "selectedSpeed": 0.0 if paused else 4.0, "effectiveSpeed": 0.0 if paused else 4.0,
            "frameIndex": frame, "gameDateTime": "2029-05-01 12:00", "forcedPause": forced,
        },
    }


def overview_body(money=3000000, **over):
    body = {
        "cityName": "Verifyville", "population": 11321, "populationWithMoveIn": 11350, "averageHappiness": 76.5,
        "averageHealth": 82.0, "money": money, "xp": 1, "gameYear": 2029, "gameDateTime": "2029-05-01 12:00",
        "simulationPaused": True, "simulationSpeed": 0.0,
    }
    body.update(over)
    return body


def demand_body(low=100, medium=40, high=0, com=55, ind=12, off=7):
    return {
        "residential": {"householdDemand": 77, "buildingDemand": {"lowDensity": low, "mediumDensity": medium, "highDensity": high}},
        "commercial": {"companyDemand": 14, "buildingDemand": com},
        "industrial": {"companyDemand": 596, "buildingDemand": ind},
        "office": {"companyDemand": 595, "buildingDemand": off},
        "storage": {"companyDemand": 0, "buildingDemand": 0},
    }


def labor_body(unemp=9.5, **over):
    body = {"employed": 1973, "unemploymentRate": unemp, "homelessCitizens": 0, "homelessnessRate": 0.0,
            "jobs": {"total": 2043, "free": 36}, "ageStructure": {"totalCitizens": 11321}}
    body.update(over)
    return body


def services_body(fc=100000, fu=50000, sc=100000, su=50000, prod=425117, cons=171920, eimp=0, eexp=249557):
    return {
        "electricity": {"production": prod, "consumption": cons, "fulfilledConsumption": cons, "batteryCharge": 0, "batteryCapacity": 0, "import": eimp, "export": eexp},
        "water": {"freshCapacity": fc, "freshConsumption": fu, "sewageCapacity": sc, "sewageConsumption": su, "freshImport": 0, "freshExport": 0, "sewageExport": 0},
        "garbage": {"accumulationRate": 237792},
    }


def budget_body(income=1454009, expenses=-1197437, balance=256572, expense_lines=None):
    lines = {"LoanInterest": 0, "ImportElectricity": 0, "ImportWater": 0, "ExportSewage": 0, "ServiceUpkeep": 1197437,
             "ImportPoliceService": 0, "ImportAmbulanceService": 0, "ImportHearseService": 0, "ImportFireEngineService": 0,
             "ImportGarbageService": 0, "MapTileUpkeep": 0}
    if expense_lines:
        lines.update(expense_lines)
    return {"note": "hourly-updated monthly rates", "totalIncome": income, "totalExpenses": expenses,
            "totalTaxIncome": 1162117, "balance": balance, "moneyDelta": 10690, "income": {"TaxResidential": 187816}, "expenses": lines}


def notifications_body(counts=None):
    counts = {"Mail Not Enough": 2, "Healthcare Not Enough": 1} if counts is None else counts
    items = [{"type": k, "priority": 50, "location": {"x": 1.0, "y": 2.0, "z": 3.0}, "target": {"index": 100 + i, "version": 1, "prefab": "X"}} for i, k in enumerate(counts)]
    return {"total": sum(int(v) for v in counts.values()), "returned": len(items), "countsByType": dict(counts), "notifications": items}


def service_budgets_body():
    return {"services": [
        {"name": "Post Service", "budgetPercent": 100, "efficiencyPercent": 95, "estimatedUpkeep": 50000, "buildings": 2},
        {"name": "Healthcare", "budgetPercent": 100, "efficiencyPercent": 92, "estimatedUpkeep": 80000, "buildings": 3},
        {"name": "Police Service", "budgetPercent": 100, "efficiencyPercent": 97, "estimatedUpkeep": 60000, "buildings": 2},
    ]}


def make_tile(idx, x0, z0, x1, z1, owned, version=1):
    return {"entity": {"index": idx, "version": version}, "center": {"x": (x0 + x1) / 2.0, "z": (z0 + z1) / 2.0},
            "bounds": {"minX": x0, "minZ": z0, "maxX": x1, "maxZ": z1}, "owned": owned}


def tiles_list(permits=3, owned_only=False):
    tiles = [make_tile(2, 0, 0, 1000, 1000, True)]
    if not owned_only:
        tiles += [make_tile(1, 0, 1000, 1000, 2000, False), make_tile(3, 1000, 0, 2000, 1000, False),
                  make_tile(4, 1000, 1000, 2000, 2000, False), make_tile(9, 9000, 9000, 10000, 10000, False)]
    return {"totalTiles": len(tiles), "ownedTiles": sum(1 for t in tiles if t["owned"]), "permitsRemaining": permits,
            "moreMilestonesGrantPermits": True, "money": 3000000, "totalMatches": len(tiles), "returned": len(tiles), "tiles": tiles}


ZONES = [
    {"name": "Res Low", "areaType": "Residential", "office": False, "locked": False},
    {"name": "Res Med", "areaType": "Residential", "office": False, "locked": False},
    {"name": "Com Low", "areaType": "Commercial", "office": False, "locked": False},
    {"name": "Mixed", "areaType": "Residential", "office": False, "locked": False},
    {"name": "Office", "areaType": "Office", "office": True, "locked": False},
    {"name": "Industry", "areaType": "Industrial", "office": False, "locked": False},
    {"name": "Locked Future Zone", "areaType": "Residential", "office": False, "locked": True},
]

PRICES = {"Verify Pump": 250000, "Verify Outlet": 300000, "Verify Clinic": 400000, "Verify Post": 200000, "Verify Police": 350000}

PROFILE = {
    "schema": "cs2-helpers/profile-v1",
    "zones": {"res_low": "Res Low", "res_med": "Res Med", "com_low": "Com Low", "com_high": "Com Low", "mixed": "Mixed", "office": "Office", "industry": "Industry"},
    "services": {"pump": "Verify Pump", "outlet": "Verify Outlet", "clinic": "Verify Clinic", "post": "Verify Post", "police": "Verify Police"},
    "water": {"pump_sites": [{"x": -500, "z": 700}], "outlet_sites": [{"x": -600, "z": 720}]},
    "sites": {"clinic": [{"x": 10, "z": 20}, {"x": 30, "z": 40}], "post": [{"x": 50, "z": 60}], "police": [{"x": 70, "z": 80}]},
    "roads": {"grid": "Medium Road"},
}


def zoning_cells():
    cells = [[1000 + 8 * i, 1000 + 8 * j, -1, 0] for i in range(4) for j in range(4)]
    cells += [[-500, -500, 0, 1], [-492, -500, 0, 0], [-500, -508, 0, 0], [-600, -600, -1, 1]]
    return {"cellSize": 8, "zones": ["Res Med"], "count": len(cells), "cells": cells}


# =========================================================================== process helpers


def clean_env(extra=None):
    env = os.environ.copy()
    for key in ("CS2MCP_TOKEN", "CS2_BRIDGE_URL", "CS2_HELPER_WORKDIR"):
        env.pop(key, None)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        env.update({k: str(v) for k, v in extra.items()})
    return env


def run_tool(tool, args, env_extra=None, timeout=120):
    cmd = [sys.executable, str(HELPERS / tool), *[str(a) for a in args]]
    return subprocess.run(cmd, cwd=str(ROOT), env=clean_env(env_extra), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def spawn_tool(tool, args, env_extra=None):
    cmd = [sys.executable, str(HELPERS / tool), *[str(a) for a in args]]
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
    return subprocess.Popen(cmd, cwd=str(ROOT), env=clean_env(env_extra), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", creationflags=flags)


def write_json(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return Path(path)


def read_status(wd):
    return json.loads((Path(wd) / "status.json").read_text(encoding="utf-8"))


def read_events(wd):
    p = Path(wd) / "events.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def tmpdir(root, name):
    p = Path(root) / name
    p.mkdir(parents=True, exist_ok=True)
    return p


# =========================================================================== runsteps scenarios


def rs01_schema_rejects_before_any_request(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        q = write_json(Path(root) / "q_bad.json", [{"action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0, "bogus": 1}}])
        wd = tmpdir(root, "rs01")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q])
        check("RS-01a", f"invalid params key -> exit {p.returncode} (want 2)", p.returncode == 2)
        check("RS-01b", f"zero HTTP requests reached the bridge (saw {len(b.requests)})", len(b.requests) == 0)
        check("RS-01c", "no status.json / no lock / no events written for a rejected queue", not (wd / "status.json").exists() and not (wd / "events.jsonl").exists() and not (wd / ".lock").exists())
        check("RS-01d", "stderr names the offending key", "bogus" in p.stderr)


def rs02_dry_run_plan_only_ping_state(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        q = write_json(Path(root) / "q_plan.json", [
            {"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}},
            {"id": "z1", "action": "zone.rect", "params": {"zone": "Res Low", "x1": 0, "z1": 10, "x2": 90, "z2": 90}},
        ])
        wd = Path(root) / "rs02_wd_should_not_exist"
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--dry-run", "--json"])
        check("RS-02a", f"dry-run exit {p.returncode} with JSON plan", p.returncode == 0 and p.stdout.strip().startswith("{"))
        plan = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {}
        check("RS-02b", "plan schema cs2-helpers/plan-v1, dry_run true, 2 steps mapped to POST paths",
              plan.get("schema") == "cs2-helpers/plan-v1" and plan.get("dry_run") is True and [s.get("path") for s in plan.get("steps", [])] == ["/build/road/connect", "/build/zone"])
        check("RS-02c", f"only GET /ping + GET /state were read (saw {[(r['method'], r['path']) for r in b.requests]})",
              [(r["method"], r["path"]) for r in b.requests] == [("GET", "/ping"), ("GET", "/state")])
        check("RS-02d", "dry-run created no workdir / no status / no lock", not wd.exists())


def install_runsteps_happy(b):
    shared = {"money": 3000000}
    b.route(("GET", "/ping"), (200, PING))
    b.route(("GET", "/state"), (200, state_body(paused=True, frame=1000)), (200, state_body(paused=False, frame=1040)), (200, state_body(paused=True, frame=1100)))
    b.route(("GET", "/city/overview"), lambda rec: (200, overview_body(shared["money"])))
    b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "prefab": rec["params"].get("prefab"), "segments": [{"length": 100.0}]}))
    b.route(("POST", "/build/zone"), lambda rec: (200, {"zoned": True, "zone": rec["params"].get("zone"), "blocks": 1}))
    b.route(("POST", "/build/toggle"), lambda rec: (200, {"enabled": False, "index": int(rec["params"].get("index", 0)), "note": "toggled"}))
    b.route(("POST", "/build/place"), lambda rec: (200, {"placed": True, "prefab": rec["params"].get("prefab"), "position": {"x": 10.0, "y": 5.0, "z": 20.0}}))
    b.route(("POST", "/build/demolish"), lambda rec: (200, {"demolished": True, "entity": {"index": 55, "version": 1}, "prefab": "Old Building"}))
    b.route(("POST", "/build/place/roadside"), lambda rec: (200, {"placed": True, "prefab": rec["params"].get("prefab")}))
    b.route(("POST", "/build/grid"), lambda rec: (200, {"jobId": 9, "state": "queued"}))
    b.route(("GET", "/build/grid/status"), (200, {"state": "running", "counts": {}}), (200, {"state": "done", "counts": {"built": 5}, "summary": {"ok": True}}))
    b.route(("POST", "/sim/run"), lambda rec: (200, {"running": True, "startFrame": 1000, "targetFrame": 1100, "forcedPause": None, "hours": 0.1, "speed": 4}))
    b.route(("POST", "/game/save"), lambda rec: (200, {"saving": True, "name": rec["params"].get("name")}))
    b.route(("GET", "/game/saves"), lambda rec: (200, {"count": 1, "saves": [{"name": "verify-save-1", "cityName": "Verifyville"}]}))

    def tile_buy(rec):
        tiles = [t for t in rec["params"].get("tiles", "").split(";") if t]
        cost = 7500 * len(tiles)
        shared["money"] -= cost
        return (200, {"purchased": len(tiles), "tiles": tiles, "cost": cost, "moneyAfter": shared["money"], "permitsRemaining": 1})

    b.route(("POST", "/city/tiles/buy"), tile_buy)
    return shared


def rs03_full_happy_path(root):
    queue = [
        {"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}},
        {"id": "z1", "action": "zone.rect", "params": {"zone": "EU Residential Low", "x1": 0, "z1": 10, "x2": 90, "z2": 90}},
        {"id": "t1", "action": "tile.buy", "params": {"tiles": ["3:1", "4:1"]}},
        {"id": "tg1", "action": "toggle", "params": {"index": 77, "version": 2, "enabled": False}},
        {"id": "p1", "action": "place.building", "params": {"prefab": "Small Clinic", "x": 10, "z": 20, "rotation": 90}},
        {"id": "d1", "action": "demolish", "params": {"index": 55, "version": 1}},
        {"id": "pr1", "action": "place.roadside", "params": {"prefab": "Small Park", "road": "12:1", "side": "left", "t": 0.5}},
        {"id": "g1", "action": "grid.build", "params": {"x0": 0, "z0": 0, "x1": 100, "z1": 100, "dx": 50, "dz": 50, "minor": "Local Road", "poll_s": 0.05, "timeout_s": 10}},
        {"id": "s1", "action": "sim.run", "params": {"hours": 0.1, "speed": 4, "poll_s": 0.05, "timeout_s": 15}},
        {"id": "sv1", "action": "save", "params": {"name": "verify-save-1"}},
    ]
    want_paths = ["/build/road/connect", "/build/zone", "/city/tiles/buy", "/build/toggle", "/build/place", "/build/demolish",
                  "/build/place/roadside", "/build/grid", "/sim/run", "/game/save"]
    with FakeBridge() as b:
        install_runsteps_happy(b)
        q = write_json(Path(root) / "q_happy.json", queue)
        wd = tmpdir(root, "rs03")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--reserve", "250000", "--json",
                                     "--busy-poll-s", "0.05", "--save-confirm-wait-s", "0.05", "--save-confirm-timeout-s", "0.5", "--save-confirm-interval-s", "0.05"],
                     env_extra={"CS2MCP_TOKEN": TOKEN})
        check("RS-03a", f"exit {p.returncode} (want 0); stderr tail: {p.stderr.strip().splitlines()[-1] if p.stderr.strip() else ''}", p.returncode == 0)
        try:
            stdout_status = json.loads(p.stdout)
        except Exception as exc:
            stdout_status = {}
            check("RS-03a2", f"--json stdout is pure JSON ({exc}); stdout starts {p.stdout[:80]!r}", False)
        status = read_status(wd)
        check("RS-03b", "stdout JSON equals status.json; schema/state/counts complete=10 failed=0 unverified=0",
              stdout_status == status and status.get("schema") == "cs2-helpers/status-v1" and status.get("state") == "done" and status.get("counts") == {"complete": 10, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0})
        posts = b.posts()
        check("RS-03c", f"POST sequence matches the 10 steps exactly (got {[r['path'] for r in posts]})", [r["path"] for r in posts] == want_paths)
        check("RS-03d", "every POST has an empty body and the expected query parameters",
              all(r["body_len"] == 0 for r in posts)
              and posts[0]["params"] == {"prefab": "Medium Road", "x1": "0", "z1": "0", "x2": "100", "z2": "0"}
              and posts[1]["params"] == {"zone": "EU Residential Low", "overwrite": "false", "x1": "0", "z1": "10", "x2": "90", "z2": "90"}
              and posts[2]["params"] == {"tiles": "3:1;4:1"}
              and posts[3]["params"] == {"enabled": "false", "index": "77", "version": "2"}
              and posts[4]["params"] == {"prefab": "Small Clinic", "x": "10", "z": "20", "rotation": "90"}
              and posts[5]["params"] == {"index": "55", "version": "1"}
              and posts[6]["params"] == {"prefab": "Small Park", "road": "12:1", "side": "left", "t": "0.5"}
              and posts[7]["params"] == {"minor": "Local Road", "x0": "0", "z0": "0", "x1": "100", "z1": "100", "dx": "50", "dz": "50"}
              and posts[8]["params"] == {"speed": "4", "hours": "0.1"}
              and posts[9]["params"] == {"name": "verify-save-1"})
        check("RS-03e", "grid/sim success recorded (job_final grid done, sim paused_at_target, save_confirmed)",
              status["last_result"]["detail"] == "save_confirmed"
              and any(ev.get("event") == "step.end" and ev.get("step_id") == "g1" and ev.get("outcome") == "complete" for ev in read_events(wd))
              and any(ev.get("event") == "step.end" and ev.get("step_id") == "s1" and ev.get("outcome") == "complete" for ev in read_events(wd)))
        evs = read_events(wd)
        check("RS-03f", "events.jsonl: every line valid JSON with ts/run_id/tool/event; run.start/preflight/step.start/step.end/run.end present",
              len(evs) >= 25 and all({"ts", "run_id", "tool", "event"} <= set(e) for e in evs)
              and {"lock.acquired", "run.start", "preflight", "step.start", "step.end", "run.end", "job.submitted"} <= {e["event"] for e in evs})
        log_lines = (wd / "run.log").read_text(encoding="utf-8").splitlines()
        check("RS-03g", f"run.log has {len(log_lines)} timestamped lines", len(log_lines) > 15 and all(len(x) >= 9 and x[2] == ":" and x[5] == ":" for x in log_lines))
        check("RS-03h", f"queue.pos == '10' (got {(wd / 'queue.pos').read_text(encoding='utf-8').strip()!r})", (wd / "queue.pos").read_text(encoding="utf-8").strip() == "10")
        check("RS-03i", "GET /city/overview was read at least once per step (>=10)", len(b.gets("/city/overview")) >= 10)
        check("RS-03j", "no *.tmp files left; .lock released; no STOP file", not list(wd.glob("*.tmp")) and not (wd / ".lock").exists() and not (wd / "STOP").exists())
        # token handling
        reqs = list(b.requests)
        check("RS-03k", "CS2MCP_TOKEN sent as X-CS2MCP-Token on every non-/ping request and never on /ping",
              all("x-cs2mcp-token" not in r["headers"] for r in reqs if r["path"] == "/ping")
              and all(r["headers"].get("x-cs2mcp-token") == TOKEN for r in reqs if r["path"] != "/ping"))
        blob = p.stdout + p.stderr + "".join(f.read_text(encoding="utf-8", errors="replace") for f in wd.iterdir() if f.is_file())
        check("RS-03l", "token value never appears in stdout/stderr/status/events/log", TOKEN not in blob)
        check("RS-03m", "no Origin/Referer header was sent", all("origin" not in r["headers"] and "referer" not in r["headers"] for r in reqs))
        posted = sorted({r["path"] for r in reqs if r["method"] == "POST"})
        check("RS-03n", f"write routes touched are exactly the 10 expected ones (also no /game/load /sim/control /ui/popups/dismiss) (got {posted})",
              set(posted) == set(want_paths))


def rs04_reserve_precheck_and_resume(root):
    with FakeBridge() as b:
        shared = {"money": 200000}
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), lambda rec: (200, overview_body(shared["money"])))
        b.route(("POST", "/city/tiles/buy"), lambda rec: (200, {"purchased": 1, "cost": 5000, "moneyAfter": shared["money"] - 5000, "permitsRemaining": 0}))
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs04.json", [
            {"id": "t1", "action": "tile.buy", "params": {"tiles": ["3:1"]}},
            {"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}},
        ])
        wd = tmpdir(root, "rs04")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--reserve", "250000", "--json"])
        st = read_status(wd)
        check("RS-04a", f"money 200000 < reserve 250000 -> exit {p.returncode} (want 5), state paused_for_reserve, zero POSTs",
              p.returncode == 5 and st["state"] == "paused_for_reserve" and len(b.posts()) == 0)
        check("RS-04b", "status.cash money=200000 reserve=250000 floor_ok=false; cursor.next_index=0; counts all zero",
              st["cash"]["money"] == 200000 and st["cash"]["reserve"] == 250000 and st["cash"]["floor_ok"] is False and st["cursor"]["next_index"] == 0 and all(v == 0 for v in st["counts"].values()))
        check("RS-04c", "queue.pos stays '0'; events include cash.pause + run.end; only GETs were ping/state/overview",
              (wd / "queue.pos").read_text(encoding="utf-8").strip() == "0" and any(e["event"] == "cash.pause" for e in read_events(wd)) and {r["path"] for r in b.requests} <= {"/ping", "/state", "/city/overview"})
        # resume after topping up
        shared["money"] = 400000
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--reserve", "250000", "--json"])
        st2 = read_status(wd)
        check("RS-04d", f"after money rises to 400000, plain rerun resumes from index 0 -> exit {p2.returncode}, complete=2, POSTs tile.buy+road.connect",
              p2.returncode == 0 and st2["state"] == "done" and st2["counts"]["complete"] == 2 and [r["path"] for r in b.posts()] == ["/city/tiles/buy", "/build/road/connect"])
        # alias --cash-reserve
        shared["money"] = 400000
        before = len(b.requests)
        p3 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", tmpdir(root, "rs04_alias"), "--queue", q, "--cash-reserve", "500000", "--json"])
        check("RS-04e", f"--cash-reserve alias honoured: exit {p3.returncode} (want 5) with no POST after the alias run",
              p3.returncode == 5 and [r for r in b.requests[before:] if r["method"] == "POST"] == [])


def rs05_tile_money_after_below_reserve(root):
    with FakeBridge() as b:
        shared = {"money": 300000}
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), lambda rec: (200, overview_body(shared["money"])))
        b.route(("POST", "/city/tiles/buy"), lambda rec: (200, {"purchased": 1, "cost": 60000, "moneyAfter": 240000, "permitsRemaining": 0}))
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs05.json", [
            {"id": "t1", "action": "tile.buy", "params": {"tiles": ["3:1"]}},
            {"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}},
        ])
        wd = tmpdir(root, "rs05")
        orig_buy = b.routes[("POST", "/city/tiles/buy")]

        def buy(rec):
            shared["money"] = 240000
            return orig_buy(rec)

        b.route(("POST", "/city/tiles/buy"), buy)
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--reserve", "250000", "--json"])
        st = read_status(wd)
        check("RS-05a", f"tile.buy accepted with moneyAfter 240000 < reserve -> completes that step then pauses before next: exit {p.returncode} (want 5), state {st.get('state')}",
              p.returncode == 5 and st["state"] == "paused_for_reserve" and st["counts"]["complete"] == 1 and st["counts"]["failed"] == 0)
        check("RS-05b", "only POST is /city/tiles/buy; the following road step was never sent; cursor.next_index=1; queue.pos='1'",
              [r["path"] for r in b.posts()] == ["/city/tiles/buy"] and st["cursor"]["next_index"] == 1 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "1")
        check("RS-05c", "status.cash records moneyAfter 240000 with floor_ok=false", st["cash"]["money"] == 240000 and st["cash"]["floor_ok"] is False and st["last_result"]["money_after"] == 240000)


def rs06_busy_wait_retries_same_request(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("GET", "/build/tools/status"),
                 (200, {"activeTool": "BridgeRoadTool", "tools": [{"tool": "BridgeRoadTool", "stage": "Busy", "active": True, "stuckSeconds": 1.5}]}),
                 (200, {"activeTool": None, "tools": [{"tool": "BridgeRoadTool", "stage": "Idle", "active": False, "stuckSeconds": 0}]}))
        b.route(("POST", "/build/road/connect"),
                 (409, {"error": "another build operation is in progress, retry shortly"}),
                 (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs06.json", [{"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        wd = tmpdir(root, "rs06")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--busy-poll-s", "0.05", "--busy-timeout-s", "5", "--json"])
        st = read_status(wd)
        posts = b.posts("/build/road/connect")
        evs = read_events(wd)
        check("RS-06a", f"busy 409 -> poll tools -> retry -> success: exit {p.returncode} (want 0), state done, complete=1", p.returncode == 0 and st["state"] == "done" and st["counts"]["complete"] == 1)
        check("RS-06b", f"same write sent twice with identical query; tools status polled twice (saw {len(posts)} POSTs, {len(b.gets('/build/tools/status'))} status GETs)",
              len(posts) == 2 and posts[0]["raw_query"] == posts[1]["raw_query"] and len(b.gets("/build/tools/status")) == 2)
        names = [e["event"] for e in evs]
        check("RS-06c", "events record busy.wait, waiting_busy, step.retry_busy, then step.end complete",
              all(n in names for n in ("busy.wait", "waiting_busy", "step.retry_busy", "step.end")) and names.index("step.retry_busy") < len(names) - names[::-1].index("step.end") - 1)
        check("RS-06d", "status.blocked cleared at end, no 'Busy' leftover in status.json", st.get("blocked") is None and "Busy" not in json.dumps(st.get("job") or {}))


def rs07_busy_timeout_then_plain_resume(root):
    with FakeBridge() as b:
        mode = {"busy": True}
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("GET", "/build/tools/status"), lambda rec: (200, {"activeTool": "BridgeRoadTool", "tools": [{"tool": "BridgeRoadTool", "stage": "Busy" if mode["busy"] else "Idle", "active": mode["busy"], "stuckSeconds": 3.0}]}))
        b.route(("POST", "/build/road/connect"), lambda rec: (409, {"error": "another build operation is in progress, retry shortly"}) if mode["busy"] else (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs07.json", [{"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        wd = tmpdir(root, "rs07")
        t0 = time.monotonic()
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--busy-poll-s", "0.05", "--busy-timeout-s", "0.5", "--json"])
        dt = time.monotonic() - t0
        st = read_status(wd)
        first_posts = len(b.posts())
        check("RS-07a", f"busy beyond timeout -> exit {p.returncode} (want 4), state blocked, blocked.kind tool_busy, complete=0, cursor 0, queue.pos '0'",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "tool_busy" and st["counts"]["complete"] == 0 and st["cursor"]["next_index"] == 0 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "0")
        check("RS-07b", f"bounded wait: {dt:.2f}s wall for 0.5s busy timeout; POST not hammered ({first_posts} POSTs, {len(b.gets('/build/tools/status'))} polls)", dt < 8 and 1 <= first_posts <= 3 and len(b.gets("/build/tools/status")) >= 2)
        # plain rerun after tools go idle resumes at the same index
        mode["busy"] = False
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--busy-poll-s", "0.05", "--busy-timeout-s", "2", "--json"])
        st2 = read_status(wd)
        check("RS-07c", f"plain rerun after tool_busy resumes from cursor 0 and completes: exit {p2.returncode}, complete=1, total POSTs now {len(b.posts())}",
              p2.returncode == 0 and st2["state"] == "done" and st2["counts"]["complete"] == 1 and len(b.posts()) == first_posts + 1)
        # zero timeout: must not wait at all
        wd0 = tmpdir(root, "rs07_zt")
        mode["busy"] = True
        before = len(b.requests)
        p3 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd0, "--queue", q, "--busy-poll-s", "0.05", "--busy-timeout-s", "0", "--json"])
        st3 = read_status(wd0)
        new = b.requests[before:]
        check("RS-07d", f"--busy-timeout-s 0 -> exit {p3.returncode} (want 4) tool_busy with a single POST and zero /build/tools/status polls",
              p3.returncode == 4 and st3["blocked"]["kind"] == "tool_busy" and len([r for r in new if r["method"] == "POST"]) == 1 and not [r for r in new if r["path"] == "/build/tools/status"])


def rs08_long_road_split_success(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))

        def road(rec):
            p = rec["params"]
            length = ((float(p["x2"]) - float(p["x1"])) ** 2 + (float(p["z2"]) - float(p["z1"])) ** 2) ** 0.5
            if length > 150.0:
                return (409, {"error": "building the connection blocked by game validation (too long for this geometry)"})
            return (200, {"built": True, "segments": [{"length": length}]})

        b.route(("POST", "/build/road/connect"), road)
        q = write_json(Path(root) / "q_rs08.json", [{"id": "long1", "action": "road.connect", "params": {
            "prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 400, "z2": 0, "snap": 8, "e1": 3, "e2": 4, "force": True, "cx": 1, "cz": 2}}])
        wd = tmpdir(root, "rs08")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st = read_status(wd)
        posts = b.posts("/build/road/connect")
        check("RS-08a", f"400 m road rejected -> split into 3 sub-segments -> exit {p.returncode}, state done, complete=1 failed=0, detail split:3",
              p.returncode == 0 and st["state"] == "done" and st["counts"]["complete"] == 1 and st["counts"]["failed"] == 0 and st["last_result"]["detail"] == "split:3")
        subs = posts[1:]
        check("RS-08b", f"POSTs: 1 rejected parent + 3 sub-segments = 4 (got {len(posts)})", len(posts) == 4)
        lens = [((float(r["params"]["x2"]) - float(r["params"]["x1"])) ** 2 + (float(r["params"]["z2"]) - float(r["params"]["z1"])) ** 2) ** 0.5 for r in subs]
        check("RS-08c", f"sub-segment lengths {[round(x, 3) for x in lens]} m are all <= 150 m and cover 0 -> 400 contiguously",
              all(x <= 150.0 + 1e-6 for x in lens) and abs(sum(lens) - 400.0) < 0.01 and subs[0]["params"]["x1"] == "0" and subs[-1]["params"]["x2"] == "400"
              and all(float(subs[i]["params"]["x2"]) == float(subs[i + 1]["params"]["x1"]) for i in range(len(subs) - 1)))
        base_ok = all(all(r["params"].get(k) == v for k, v in (("prefab", "Medium Road"), ("snap", "8"), ("e1", "3"), ("e2", "4"), ("force", "true"))) for r in subs)
        check("RS-08d", "sub-segments keep prefab/snap/e1/e2/force and drop cx/cz", base_ok and all("cx" not in r["params"] and "cz" not in r["params"] for r in subs))
        substeps = st["last_result"].get("substeps") or []
        check("RS-08e", "last_result.substeps lists 3 complete records; events have step.split(parts=3) and step ids long1.s1..s3",
              len(substeps) == 3 and all(s.get("outcome") == "complete" for s in substeps)
              and any(e["event"] == "step.split" and e.get("parts") == 3 for e in read_events(wd))
              and {"long1.s1", "long1.s2", "long1.s3"} <= {e.get("step_id") for e in read_events(wd) if e.get("substep")})
        check("RS-08f", "parent is counted once and cursor advances to 1", st["cursor"]["next_index"] == 1 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "1")


def install_road_with_limits(b, *, max_len=150.0, reject_from_x=None, path="/build/road/connect"):
    def road(rec):
        p = rec["params"]
        length = ((float(p["x2"]) - float(p["x1"])) ** 2 + (float(p["z2"]) - float(p["z1"])) ** 2) ** 0.5
        if length > max_len + 1e-9:
            return (409, {"error": "building the connection blocked by game validation (too long)"})
        if reject_from_x is not None and float(p["x1"]) >= reject_from_x:
            return (409, {"error": "building the connection blocked by game validation (steep terrain)"})
        return (200, {"placed": True, "segments": []})

    b.route(("POST", path), road)


def rs09_partial_split_and_short_cases(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        install_road_with_limits(b, reject_from_x=220.0, path="/build/road")
        # road.build 500 m -> 4 parts of 125 m; parts at x1>=220 are rejected -> parts 1,2 ok; part 3 rejected; part 4 never sent
        q = write_json(Path(root) / "q_rs09.json", [
            {"id": "long2", "action": "road.build", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 500, "z2": 0}},
            {"id": "never", "action": "road.build", "params": {"prefab": "Medium Road", "x1": 0, "z1": 50, "x2": 100, "z2": 50}} if False else {"id": "short1", "action": "road.build", "params": {"prefab": "Medium Road", "x1": 0, "z1": 50, "x2": 100, "z2": 50}},
        ])
        wd = tmpdir(root, "rs09")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st = read_status(wd)
        posts = b.posts("/build/road")
        evs = read_events(wd)
        parent_end = [e for e in evs if e["event"] == "step.end" and e.get("step_id") == "long2"]
        sub_ends = [e for e in evs if e["event"] == "step.end" and str(e.get("step_id", "")).startswith("long2.s")]
        check("RS-09a", f"partial split: exit {p.returncode} (want 6), counts at end complete=1 (the short step later) failed=1, event step.end for long2 is outcome=split detail=2/4",
              p.returncode == 6 and st["state"] == "failed" and st["counts"] == {"complete": 1, "exists": 0, "skipped": 0, "failed": 1, "unverified": 0}
              and len(parent_end) == 1 and parent_end[0]["outcome"] == "split" and parent_end[0]["detail"] == "2/4")
        # posts: parent(500 rejected) + s1 ok + s2 ok + s3 rejected = 4 for long2; the short step is 100 m and accepted -> placed
        long_posts = posts[:4]
        outcomes = [e["outcome"] for e in sub_ends]
        check("RS-09b", f"stop at first rejected sub-segment: 4 posts for the long road (parent+3, no s4), sub-step outcomes {outcomes}",
              len(long_posts) == 4 and outcomes == ["complete", "complete", "failed"] and [e["step_id"] for e in sub_ends] == ["long2.s1", "long2.s2", "long2.s3"]
              and any(e["event"] == "step.split" and e.get("step_id") == "long2" and e.get("parts") == 4 for e in evs))
        # Non-critical partial failure advances the cursor to the next step; second short step then runs and succeeds -> final counts complete 1 failed 1, exit 6
        short_posts = [r for r in posts[4:]]
        check("RS-09c", f"non-critical partial split advances cursor; following short step executed once and succeeded (queue.pos={ (wd/'queue.pos').read_text(encoding='utf-8').strip()!r}, counts={st['counts']})",
              (wd / "queue.pos").read_text(encoding="utf-8").strip() == "2" and len(short_posts) == 1 and short_posts[0]["params"]["x2"] == "100" and st["counts"] == {"complete": 1, "exists": 0, "skipped": 0, "failed": 1, "unverified": 0})

    with FakeBridge() as b2:
        b2.route(("GET", "/ping"), (200, PING))
        b2.route(("GET", "/state"), (200, state_body()))
        b2.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        install_road_with_limits(b2, max_len=100.0)  # every 150 m sub-segment rejected, even 300 m / 2 = 150
        q = write_json(Path(root) / "q_rs09b.json", [
            {"id": "crit", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 300, "z2": 0}, "critical": True},
            {"id": "after", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 900, "x2": 50, "z2": 900}},
        ])
        wd = tmpdir(root, "rs09b")
        p = run_tool("runsteps.py", ["--bridge-url", b2.url, "--workdir", wd, "--queue", q, "--json"])
        st = read_status(wd)
        posts = b2.posts("/build/road/connect")
        check("RS-09d", f"critical road partial split aborts at once: exit {p.returncode} (want 6), cursor.next_index=1, second step never sent; POST count {len(posts)} (parent + 1 rejected sub-segment)",
              p.returncode == 6 and st["state"] == "failed" and st["cursor"]["next_index"] == 1 and len(posts) == 2)

    with FakeBridge() as b3:
        b3.route(("GET", "/ping"), (200, PING))
        b3.route(("GET", "/state"), (200, state_body()))
        b3.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        install_road_with_limits(b3, max_len=149.0)  # 160 m and 150 m both rejected; only 150 m exactly is at the split boundary
        q = write_json(Path(root) / "q_rs09c.json", [
            {"id": "short", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 160, "z2": 0}, "split_on_fail": False},
            {"id": "exact", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 300, "x2": 150, "z2": 300}},
        ])
        wd = tmpdir(root, "rs09c")
        p = run_tool("runsteps.py", ["--bridge-url", b3.url, "--workdir", wd, "--queue", q, "--json"])
        st = read_status(wd)
        posts = b3.posts("/build/road/connect")
        check("RS-09e", f"no split when split_on_fail=false or when length == 150: each step sent once, both rejected as validation -> exit {p.returncode} (want 6), failed=2, complete=0, POSTs={len(posts)}",
              p.returncode == 6 and st["counts"]["failed"] == 2 and st["counts"]["complete"] == 0 and len(posts) == 2 and all(x["outcome"] == "failed" for x in [st["last_result"]]) )


def rs10_uncertain_variants(root):
    # (a) 503 on zone, then no plain replay, --from 1 skip, --from 0 replay
    with FakeBridge() as b:
        zone_mode = {"fail": True}
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("POST", "/build/zone"), lambda rec: (503, {"error": "simulation thread did not respond within 10s; the operation may still be applied"}) if zone_mode["fail"] else (200, {"zoned": True, "zone": rec["params"]["zone"], "blocks": 1}))
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs10.json", [
            {"id": "z1", "action": "zone.rect", "params": {"zone": "Res Low", "x1": 0, "z1": 0, "x2": 90, "z2": 90}},
            {"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}},
        ])
        wd = tmpdir(root, "rs10")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st = read_status(wd)
        check("RS-10a", f"503 on POST /build/zone -> exit {p.returncode} (want 4), state blocked, blocked.kind outcome_uncertain, last_result.outcome unverified, unverified=1, POST /build/zone sent once, road never sent",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "outcome_uncertain" and st["last_result"]["outcome"] == "unverified" and st["counts"]["unverified"] == 1 and len(b.posts("/build/zone")) == 1 and not b.posts("/build/road/connect"))
        check("RS-10b", "cursor.next_index=0, queue.pos '0', last_result.http_status=503", st["cursor"]["next_index"] == 0 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "0" and st["last_result"]["http_status"] == 503)
        n_req, n_post = len(b.requests), len(b.posts())
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st_after_refusal = read_status(wd)
        check("RS-10c", f"plain rerun is refused: exit {p2.returncode} (want 4), zero new HTTP requests ({len(b.requests) - n_req}), status.json unchanged",
              p2.returncode == 4 and len(b.requests) == n_req and len(b.posts()) == n_post and st_after_refusal == st and "refusing to resume automatically" in p2.stderr)
        p3 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--from", "1", "--json"])
        st3 = read_status(wd)
        check("RS-10d", f"--from 1 skips the uncertain step: exit {p3.returncode}, complete=1, only road.connect added (total POSTs {len(b.posts())})",
              p3.returncode == 0 and st3["state"] == "done" and st3["counts"]["complete"] == 1 and len(b.posts()) == 2 and b.posts()[1]["path"] == "/build/road/connect")
        # replay explicitly with --from 0 after the human verified nothing was applied
        zone_mode["fail"] = False
        p4 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--from", "0", "--json"])
        st4 = read_status(wd)
        check("RS-10e", f"explicit --from 0 replays the uncertain step and completes both: exit {p4.returncode}, complete=2, POSTs total 4",
              p4.returncode == 0 and st4["counts"]["complete"] == 2 and len(b.posts()) == 4)

    # (b) dropped connection on tile.buy, (c) malformed 200 on toggle -> both uncertain, single POST each
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("POST", "/city/tiles/buy"), ("drop",))
        b.route(("POST", "/build/toggle"), (200, b"<html>not json</html>"))
        for name, step, path in (("drop", {"id": "t1", "action": "tile.buy", "params": {"tiles": ["3:1"]}}, "/city/tiles/buy"),
                                 ("malformed", {"id": "tg1", "action": "toggle", "params": {"index": 5, "version": 1, "enabled": True}}, "/build/toggle")):
            q = write_json(Path(root) / f"q_rs10_{name}.json", [step])
            wd = tmpdir(root, f"rs10_{name}")
            before = len(b.posts(path))
            p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
            st = read_status(wd)
            check(f"RS-10f-{name}", f"{name} on POST {path} -> exit {p.returncode} (want 4), blocked outcome_uncertain, last_result.outcome unverified, detail {st['last_result'].get('detail')}, POST sent once",
                  p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "outcome_uncertain" and st["last_result"]["outcome"] == "unverified" and len(b.posts(path)) - before == 1 and st["counts"]["unverified"] == 1)
            p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
            check(f"RS-10g-{name}", f"plain rerun after {name} refused with exit 4 and zero additional POSTs", p2.returncode == 4 and len(b.posts(path)) - before == 1)


def rs11_queue_changed_and_crash_resume(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs11.json", [{"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        wd = tmpdir(root, "rs11")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        check("RS-11a", f"baseline run completes: exit {p.returncode}", p.returncode == 0)
        status_before = (wd / "status.json").read_bytes()
        n_req = len(b.requests)
        q.write_text(json.dumps([{"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}, {"id": "r2", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 300, "x2": 100, "z2": 300}}]), encoding="utf-8")
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st_after = read_status(wd)
        check("RS-11b", f"changed queue without --from -> exit {p2.returncode} (want 2), zero new requests ({len(b.requests) - n_req}), previous status.json untouched",
              p2.returncode == 2 and len(b.requests) == n_req and (wd / "status.json").read_bytes() == status_before and "sha256 mismatch" in p2.stderr)
        p3 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--from", "1", "--json"])
        st3 = read_status(wd)
        check("RS-11c", f"changed queue with explicit --from 1 runs only the new step: exit {p3.returncode}, complete=1, POSTs +{len(b.posts()) - 1}, queue.changed warn event emitted",
              p3.returncode == 0 and st3["counts"]["complete"] == 1 and len(b.posts()) == 2 and any(e["event"] == "queue.changed" and e.get("level") == "warn" for e in read_events(wd)))

        # crafted 'interrupted while in flight' status (tool=runsteps, state running, in_flight set)
        import hashlib
        raw = q.read_bytes()
        wd2 = tmpdir(root, "rs11_crash")
        write_json(wd2 / "status.json", {
            "schema": "cs2-helpers/status-v1", "tool": "runsteps", "run_id": "20261221T000000-dead", "state": "running",
            "queue": {"file": str(q), "sha256": hashlib.sha256(raw).hexdigest(), "total": 2},
            "cursor": {"next_index": 1, "in_flight_index": 1, "in_flight_step_id": "r2", "parent_split_of": None},
            "blocked": None, "counts": {"complete": 1, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0},
        })
        (wd2 / "queue.pos").write_text("1\n", encoding="utf-8")
        before = len(b.requests)
        p4 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd2, "--queue", q, "--json"])
        check("RS-11d", f"crafted crash-in-flight (state=running, in_flight_index=1) -> plain rerun refused exit {p4.returncode} (want 4) with zero requests, message names the in-flight step",
              p4.returncode == 4 and len(b.requests) == before and "in flight" in p4.stderr and "r2" in p4.stderr)
        p5 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd2, "--queue", q, "--from", "1", "--json"])
        check("RS-11e", f"explicit --from 1 then executes r2: exit {p5.returncode}, one POST (total now {len(b.posts())})", p5.returncode == 0 and len(b.posts()) == 3)


def rs12_stop_and_locks(root):
    # (a) STOP before the first step
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs12.json", [{"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        wd = tmpdir(root, "rs12a")
        (wd / "STOP").write_text("stop", encoding="utf-8")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st = read_status(wd)
        evs = read_events(wd)
        check("RS-12a", f"pre-existing STOP file -> exit {p.returncode} (want 7), state cancelled, zero POSTs, cursor.next_index=0, queue.pos '0'",
              p.returncode == 7 and st["state"] == "cancelled" and len(b.posts()) == 0 and st["cursor"]["next_index"] == 0 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "0")
        check("RS-12b", "events stop.requested -> run.cancel -> run.end(cancelled); no step/request was started (last_result null, no POST)",
              [e["event"] for e in evs if e["event"] in ("stop.requested", "run.cancel", "run.end")] == ["stop.requested", "run.cancel", "run.end"]
              and st.get("last_result") is None and len(b.posts()) == 0 and not any(e["event"] == "step.start" for e in evs))
        (wd / "STOP").unlink()
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        check("RS-12c", f"after removing STOP, plain rerun resumes from 0 and completes: exit {p2.returncode}, one POST", p2.returncode == 0 and len(b.posts()) == 1)

        # (b) STOP while waiting on a busy tool
        b2 = FakeBridge().__enter__()
        try:
            b2.route(("GET", "/ping"), (200, PING))
            b2.route(("GET", "/state"), (200, state_body()))
            b2.route(("GET", "/city/overview"), (200, overview_body(3000000)))
            b2.route(("POST", "/build/road/connect"), (409, {"error": "another build operation is in progress, retry shortly"}))
            b2.route(("GET", "/build/tools/status"), (200, {"activeTool": "BridgeRoadTool", "tools": [{"tool": "BridgeRoadTool", "stage": "Busy", "stuckSeconds": 5.0}]}))
            wd2 = tmpdir(root, "rs12b")
            proc = spawn_tool("runsteps.py", ["--bridge-url", b2.url, "--workdir", wd2, "--queue", q, "--busy-poll-s", "0.05", "--busy-timeout-s", "30", "--json"])
            waiting = wait_for(lambda: any(e["event"] == "busy.wait" for e in read_events(wd2)) and len(b2.gets("/build/tools/status")) >= 1, timeout=15)
            (wd2 / "STOP").write_text("stop", encoding="utf-8")
            out, err = proc.communicate(timeout=20)
            st2 = read_status(wd2)
            check("RS-12d", f"STOP during busy wait: observed waiting_busy={waiting}; process exit {proc.returncode} (want 7), state cancelled, last_result.detail stop_during_busy_wait, only the initial POST was sent ({len(b2.posts())})",
                  waiting and proc.returncode == 7 and st2["state"] == "cancelled" and st2["last_result"]["detail"] == "stop_during_busy_wait" and len(b2.posts()) == 1)
            check("RS-12e", "no stray helper process remains (poll returned), .lock released", proc.poll() == 7 and not (wd2 / ".lock").exists())
        finally:
            b2.__exit__(None, None, None)

        # (c) STOP during sim.run poll -> sends cancel
        b3 = FakeBridge().__enter__()
        try:
            b3.route(("GET", "/ping"), (200, PING))
            b3.route(("GET", "/state"), (200, state_body(paused=True, frame=1000)), lambda rec: (200, state_body(paused=False, frame=1040)))
            b3.route(("GET", "/city/overview"), (200, overview_body(3000000)))

            def sim(rec):
                if rec["params"].get("cancel") == "true":
                    return (200, {"cancelled": True, "paused": True})
                return (200, {"running": True, "startFrame": 1000, "targetFrame": 999999, "forcedPause": None})

            b3.route(("POST", "/sim/run"), sim)
            qs = write_json(Path(root) / "q_rs12_sim.json", [{"id": "s1", "action": "sim.run", "params": {"hours": 1, "speed": 4, "poll_s": 0.05, "timeout_s": 60}}])
            wd3 = tmpdir(root, "rs12c")
            proc = spawn_tool("runsteps.py", ["--bridge-url", b3.url, "--workdir", wd3, "--queue", qs, "--json"])
            polling = wait_for(lambda: len(b3.gets("/state")) >= 3, timeout=15)
            (wd3 / "STOP").write_text("stop", encoding="utf-8")
            out, err = proc.communicate(timeout=25)
            st3 = read_status(wd3)
            cancels = [r for r in b3.posts("/sim/run") if r["params"].get("cancel") == "true"]
            check("RS-12f", f"STOP during sim.run poll: polling observed={polling}; exit {proc.returncode} (want 7), state cancelled, detail sim_cancelled, cancel POST sent once, last_result.sim.end_frame recorded",
                  polling and proc.returncode == 7 and st3["state"] == "cancelled" and st3["last_result"]["detail"] == "sim_cancelled" and len(cancels) == 1 and st3["last_result"].get("sim", {}).get("end_frame") == 1040)

            # (d) SIGBREAK (CTRL_BREAK_EVENT on Windows) during busy wait
            if os.name == "nt":
                b4 = FakeBridge().__enter__()
                try:
                    import signal as _signal
                    b4.route(("GET", "/ping"), (200, PING))
                    b4.route(("GET", "/state"), (200, state_body()))
                    b4.route(("GET", "/city/overview"), (200, overview_body(3000000)))
                    b4.route(("POST", "/build/road/connect"), (409, {"error": "another build operation is in progress, retry shortly"}))
                    b4.route(("GET", "/build/tools/status"), (200, {"activeTool": "BridgeRoadTool", "tools": [{"tool": "BridgeRoadTool", "stage": "Busy", "stuckSeconds": 5.0}]}))
                    wd4 = tmpdir(root, "rs12d")
                    proc = spawn_tool("runsteps.py", ["--bridge-url", b4.url, "--workdir", wd4, "--queue", q, "--busy-poll-s", "0.05", "--busy-timeout-s", "30", "--json"])
                    waiting = wait_for(lambda: any(e["event"] == "busy.wait" for e in read_events(wd4)), timeout=15)
                    proc.send_signal(_signal.CTRL_BREAK_EVENT)
                    try:
                        out, err = proc.communicate(timeout=20)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        out, err = proc.communicate()
                        check("RS-12g", "CTRL_BREAK_EVENT during busy wait -> exit 7 cancelled", False)
                    else:
                        st4 = read_status(wd4)
                        check("RS-12g", f"CTRL_BREAK_EVENT during busy wait: observed={waiting}; exit {proc.returncode} (want 7), state cancelled, detail stop_during_busy_wait",
                              waiting and proc.returncode == 7 and st4["state"] == "cancelled" and st4["last_result"]["detail"] == "stop_during_busy_wait")
                finally:
                    b4.__exit__(None, None, None)
        finally:
            b3.__exit__(None, None, None)


def rs13_lock_held_and_stale_takeover(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": []}))
        q = write_json(Path(root) / "q_rs13.json", [{"id": "r1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        wd = tmpdir(root, "rs13")
        # live lock owned by this harness process
        write_json(wd / ".lock", {"pid": os.getpid(), "tool": "grow", "run_id": "other-owner", "started_at": "2026-12-21T00:00:00+08:00"})
        (wd / "status.json").write_text('{"owner":"other-tool-stays-untouched"}\n', encoding="utf-8")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        ephemeral = json.loads(p.stdout)
        check("RS-13a", f"live lock held -> exit {p.returncode} (want 4), zero HTTP requests, blocked.kind lock_held in JSON, owner's status.json and .lock untouched",
              p.returncode == 4 and len(b.requests) == 0 and ephemeral.get("blocked", {}).get("kind") == "lock_held"
              and (wd / "status.json").read_text(encoding="utf-8") == '{"owner":"other-tool-stays-untouched"}\n' and json.loads((wd / ".lock").read_text(encoding="utf-8"))["pid"] == os.getpid())
        # stale lock: dead PID
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        dead_pid = child.pid
        write_json(wd / ".lock", {"pid": dead_pid, "tool": "runsteps", "run_id": "dead-owner", "started_at": "2026-12-21T00:00:00+08:00"})
        (wd / "status.json").unlink()
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        evs = read_events(wd)
        check("RS-13b", f"stale lock (dead pid {dead_pid}) taken over: exit {p2.returncode}, complete=1, lock.stale_taken emitted, .lock released afterwards",
              p2.returncode == 0 and read_status(wd)["counts"]["complete"] == 1 and any(e["event"] == "lock.stale_taken" and e.get("stale_pid") == dead_pid for e in evs) and not (wd / ".lock").exists())
        # two real writers: start one that waits on busy tool, then second must be refused
        b.route(("POST", "/build/road/connect"), (409, {"error": "another build operation is in progress, retry shortly"}))
        b.route(("GET", "/build/tools/status"), (200, {"activeTool": "BridgeRoadTool", "tools": [{"tool": "BridgeRoadTool", "stage": "Busy", "stuckSeconds": 5.0}]}))
        wd3 = tmpdir(root, "rs13c")
        proc = spawn_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd3, "--queue", q, "--busy-poll-s", "0.05", "--busy-timeout-s", "30"])
        waiting = wait_for(lambda: (wd3 / ".lock").exists() and any(e["event"] == "busy.wait" for e in read_events(wd3)), timeout=15)
        n_post = len(b.posts())
        p3 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd3, "--queue", q])
        locked = p3.returncode == 4 and len(b.posts()) == n_post
        (wd3 / "STOP").write_text("stop", encoding="utf-8")
        proc.communicate(timeout=20)
        check("RS-13c", f"second real writer while first is running -> exit {p3.returncode} (want 4) lock-held, no extra POST ({len(b.posts()) - n_post} new), first stopped cleanly (exit {proc.returncode})",
              waiting and locked and proc.returncode == 7)


# =========================================================================== main


SCENARIOS = [
    ("RS-01", rs01_schema_rejects_before_any_request),
    ("RS-02", rs02_dry_run_plan_only_ping_state),
    ("RS-03", rs03_full_happy_path),
    ("RS-04", rs04_reserve_precheck_and_resume),
    ("RS-05", rs05_tile_money_after_below_reserve),
    ("RS-06", rs06_busy_wait_retries_same_request),
    ("RS-07", rs07_busy_timeout_then_plain_resume),
    ("RS-08", rs08_long_road_split_success),
    ("RS-09", rs09_partial_split_and_short_cases),
    ("RS-10", rs10_uncertain_variants),
    ("RS-11", rs11_queue_changed_and_crash_resume),
    ("RS-12", rs12_stop_and_locks),
    ("RS-13", rs13_lock_held_and_stale_takeover),
]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="keep the temporary root directory")
    ap.add_argument("--only", default=None, help="only run scenarios whose id starts with this prefix")
    args = ap.parse_args(argv)
    root = tempfile.mkdtemp(prefix="cs2_verify_")
    print(f"helpers E2E harness: python {sys.version.split()[0]} on {os.name}; temp root: system temp (ephemeral, removed on exit)")
    print(f"helpers dir: {HELPERS}")
    rc = 0
    try:
        for sid, fn in SCENARIOS:
            if args.only and not sid.startswith(args.only):
                continue
            print(f"\n=== {sid} {fn.__name__} ===", flush=True)
            sub = tmpdir(root, sid)
            try:
                fn(sub)
            except Exception:
                check(f"{sid}-exception", "scenario raised: " + traceback.format_exc()[-700:], False)
        # optional modules are appended by importing the second half (kept in the same file below)
        run_extra_scenarios(root, args)
    finally:
        failed = [r for r in RESULTS if not r[1]]
        print("\n================ SUMMARY ================")
        print(f"checks: {len(RESULTS)} total, {len(RESULTS) - len(failed)} passed, {len(failed)} failed")
        for cid, ok, detail in failed:
            print(f"  FAILED {cid}: {detail}")
        print(f"observations: {len(OBSERVATIONS)}")
        for oid, text in OBSERVATIONS:
            print(f"  {oid}: {text}")
        rc = 0 if not failed else 1
        if args.keep:
            print(f"kept temp root: {root}")
        else:
            shutil.rmtree(root, ignore_errors=True)
    return rc


# =========================================================================== simstep scenarios


def sim_common_routes(b, *, money=3000000):
    b.route(("GET", "/ping"), (200, PING))
    b.route(("GET", "/city/overview"), lambda rec: (200, overview_body(money() if callable(money) else money)))
    b.route(("GET", "/city/labor"), (200, labor_body(unemp=7.5)))
    b.route(("GET", "/city/demand"), (200, demand_body()))
    b.route(("GET", "/city/services"), (200, services_body()))
    b.route(("GET", "/city/budget"), (200, budget_body()))
    b.route(("GET", "/city/notifications"), (200, {"total": 3, "returned": 3, "countsByType": {"Mail Not Enough": 2, "Traffic Jam": 1}, "notifications": []}))


def ss01_sim_success_and_summary(root):
    with FakeBridge() as b:
        sim_common_routes(b)
        sim = {"started": False, "cancelled": False, "polls": 0}

        def st_route(rec):
            if sim["started"] and not sim["cancelled"]:
                sim["polls"] += 1
                frame = 1000 + 25 * sim["polls"]
                return (200, state_body(paused=frame >= 1100, frame=frame))
            frame = 1000 + (25 * sim["polls"] if sim["started"] else 0)
            return (200, state_body(paused=True, frame=frame))

        def sim_run(rec):
            if rec["params"].get("cancel") == "true":
                sim["cancelled"] = True
                return (200, {"cancelled": True, "paused": True})
            sim["started"] = True
            return (200, {"running": True, "startFrame": 1000, "targetFrame": 1100, "forcedPause": None})

        b.route(("GET", "/state"), st_route)
        b.route(("POST", "/sim/run"), sim_run)
        wd = tmpdir(root, "ss01")
        p = run_tool("sim.py", ["--bridge-url", b.url, "--workdir", wd, "--hours", "0.1", "--speed", "4", "--reserve", "300000", "--poll-s", "0.05", "--timeout-s", "10"])
        st = read_status(wd)
        out = p.stdout
        check("SS-01a", f"sim.py success: exit {p.returncode} (want 0), state done, reason paused_at_target, complete=1, POSTs={[(r['path'], r['params']) for r in b.posts()]}",
              p.returncode == 0 and st["tool"] == "simstep" and st["state"] == "done" and st["tool_specific"]["reason"] == "paused_at_target" and st["counts"]["complete"] == 1
              and [(r["path"], r["params"]) for r in b.posts()] == [("/sim/run", {"hours": "0.1", "speed": "4.0"})])
        check("SS-01b", "summary in status.json: end_frame 1100, POP/MONEY/HAPPY/UNEMP/DEMAND/WATER/POWER/BUDGET/ALERTS",
              st["last_result"]["sim"]["end_frame"] == 1100 and st["tool_specific"]["summary"]["population"] == 11321
              and st["tool_specific"]["summary"]["water"]["freshConsumption"] == 50000 and st["tool_specific"]["summary"]["budget"]["balance"] == 256572
              and st["tool_specific"]["summary"]["alerts"]["total"] == 3 and st["tool_specific"]["summary"]["electricity"]["consumption"] == 171920)
        check("SS-01c", "human stdout contains POP/MONEY/HAPPY/UNEMP, DEMAND, WATER/POWER, BUDGET, ALERTS lines",
              "POP 11321  MONEY 3000000  HAPPY 76.5  UNEMP 7.5%" in out
              and "DEMAND res(l/m/h)=100/40/0  com=55  ind=12  off=7" in out
              and "WATER fresh 50000/100000  sewage 50000/100000  POWER 171920/425117" in out
              and "BUDGET balance 256572 (income 1454009, expenses -1197437)" in out
              and "ALERTS total=3: Mail Not Enough=2, Traffic Jam=1" in out)
        gets = {r["path"] for r in b.requests if r["method"] == "GET"}
        check("SS-01d", f"only GETs used besides the single POST (GET paths {sorted(gets)})",
              gets <= {"/ping", "/state", "/city/overview", "/city/labor", "/city/demand", "/city/services", "/city/budget", "/city/notifications"} and len(b.posts()) == 1)
        evs = [e["event"] for e in read_events(wd)]
        check("SS-01e", "events run.start/preflight/sim.start/sim.end/run.end present", all(n in evs for n in ("run.start", "preflight", "sim.start", "sim.end", "run.end")))


def ss02_cash_floor_cancels_exit5(root):
    with FakeBridge() as b:
        sim_common_routes(b, money=100000)
        sim = {"started": False, "cancelled": False}

        def st_route(rec):
            return (200, state_body(paused=(not sim["started"]) or sim["cancelled"], frame=1010))

        def sim_run(rec):
            if rec["params"].get("cancel") == "true":
                sim["cancelled"] = True
                return (200, {"cancelled": True, "paused": True})
            sim["started"] = True
            return (200, {"running": True, "startFrame": 1000, "targetFrame": 1100, "forcedPause": None})

        b.route(("GET", "/state"), st_route)
        b.route(("POST", "/sim/run"), sim_run)
        wd = tmpdir(root, "ss02")
        p = run_tool("sim.py", ["--bridge-url", b.url, "--workdir", wd, "--hours", "0.5", "--speed", "4", "--reserve", "250000", "--poll-s", "0.05", "--timeout-s", "10", "--json"])
        st = read_status(wd)
        check("SS-02a", f"cash 100000 < floor 250000 -> exit {p.returncode} (want 5), state paused_for_reserve, reason cash_floor, complete=0, summary skipped",
              p.returncode == 5 and st["state"] == "paused_for_reserve" and st["tool_specific"]["reason"] == "cash_floor" and st["counts"]["complete"] == 0 and st["last_result"]["detail"] == "cash_floor" and st["tool_specific"]["summary"] is None)
        posts = b.posts("/sim/run")
        check("SS-02b", f"POST sequence start then cancel=true (got {[r['params'] for r in posts]}); status.cash floor_ok=false; events cash.pause + blocked-free run.end",
              len(posts) == 2 and posts[0]["params"] == {"hours": "0.5", "speed": "4.0"} and posts[1]["params"] == {"cancel": "true"}
              and st["cash"]["floor_ok"] is False and st["cash"]["money"] == 100000
              and any(e["event"] == "cash.pause" for e in read_events(wd)) and any(e["event"] == "sim.end" and e.get("reason") == "cash_floor" for e in read_events(wd)))
        check("SS-02c", "stdout JSON equals status.json; last_result money_before 100000", json.loads(p.stdout) == st and st["last_result"]["money_before"] == 100000)

    with FakeBridge() as b:
        sim_common_routes(b, money=100000)
        sim = {"started": False, "cancelled": False, "polls": 0}

        def st_route2(rec):
            if sim["started"] and not sim["cancelled"]:
                sim["polls"] += 1
                return (200, state_body(paused=sim["polls"] >= 2, frame=1000 + 50 * sim["polls"]))
            return (200, state_body(paused=True, frame=1000 + (50 * sim["polls"] if sim["started"] else 0)))

        def sim_run2(rec):
            if rec["params"].get("cancel") == "true":
                sim["cancelled"] = True
                return (200, {"cancelled": True, "paused": True})
            sim["started"] = True
            return (200, {"running": True, "startFrame": 1000, "targetFrame": 1100, "forcedPause": None})

        b.route(("GET", "/state"), st_route2)
        b.route(("POST", "/sim/run"), sim_run2)
        wd = tmpdir(root, "ss02b")
        p = run_tool("sim.py", ["--bridge-url", b.url, "--workdir", wd, "--hours", "0.5", "--speed", "4", "--reserve", "250000", "--cash-floor", "0", "--poll-s", "0.05", "--timeout-s", "10", "--json"])
        st = read_status(wd)
        check("SS-02d", f"--cash-floor 0 disables the floor: low money run completes: exit {p.returncode}, state done, one POST only",
              p.returncode == 0 and st["state"] == "done" and len(b.posts()) == 1 and st["tool_specific"]["summary"] is not None)


def ss03_popup_blocks_and_cancels(root):
    with FakeBridge() as b:
        sim_common_routes(b)
        sim = {"started": False, "cancelled": False}

        def st_route(rec):
            if sim["started"] and not sim["cancelled"]:
                return (200, state_body(paused=False, frame=1020, forced="popup"))
            return (200, state_body(paused=True, frame=1020))

        def sim_run(rec):
            if rec["params"].get("cancel") == "true":
                sim["cancelled"] = True
                return (200, {"cancelled": True, "paused": True})
            sim["started"] = True
            return (200, {"running": True, "startFrame": 1000, "targetFrame": 1100, "forcedPause": None})

        b.route(("GET", "/state"), st_route)
        b.route(("POST", "/sim/run"), sim_run)
        wd = tmpdir(root, "ss03")
        p = run_tool("sim.py", ["--bridge-url", b.url, "--workdir", wd, "--hours", "0.1", "--speed", "4", "--reserve", "300000", "--poll-s", "0.05", "--timeout-s", "10", "--json"])
        st = read_status(wd)
        posts = b.posts("/sim/run")
        check("SS-03a", f"forcedPause=popup during poll -> exit {p.returncode} (want 4), state blocked, blocked.kind popup, reason popup; cancel POST sent once",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "popup" and st["tool_specific"]["reason"] == "popup"
              and [r["params"] for r in posts] == [{"hours": "0.1", "speed": "4.0"}, {"cancel": "true"}])
        check("SS-03b", "dismissPopups is NOT silently forwarded (absent from start POST); popup event emitted",
              "dismissPopups" not in posts[0]["params"] and any(e["event"] == "blocked" and e.get("kind") == "popup" for e in read_events(wd)))


def ss04_timeout_cancels(root):
    with FakeBridge() as b:
        sim_common_routes(b)
        sim = {"started": False, "cancelled": False}

        def st_route(rec):
            return (200, state_body(paused=(not sim["started"]) or sim["cancelled"], frame=1005))

        def sim_run(rec):
            if rec["params"].get("cancel") == "true":
                sim["cancelled"] = True
                return (200, {"cancelled": True, "paused": True})
            sim["started"] = True
            return (200, {"running": True, "startFrame": 1000, "targetFrame": 999999, "forcedPause": None})

        b.route(("GET", "/state"), st_route)
        b.route(("POST", "/sim/run"), sim_run)
        wd = tmpdir(root, "ss04")
        t0 = time.monotonic()
        p = run_tool("sim.py", ["--bridge-url", b.url, "--workdir", wd, "--hours", "1", "--speed", "4", "--reserve", "0", "--poll-s", "0.05", "--timeout-s", "0.4", "--json"])
        dt = time.monotonic() - t0
        st = read_status(wd)
        check("SS-04a", f"timeout -> cancel -> exit {p.returncode} (want 4), state blocked, blocked.kind sim_timeout, two POSTs (start, cancel), wall {dt:.2f}s < 8s",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "sim_timeout" and st["tool_specific"]["reason"] == "sim_timeout"
              and [r["params"].get("cancel") for r in b.posts("/sim/run")] == [None, "true"] and dt < 8.0)


def ss05_stop_file_during_poll(root):
    with FakeBridge() as b:
        sim_common_routes(b)
        sim = {"started": False, "cancelled": False}

        def st_route(rec):
            if sim["started"] and not sim["cancelled"]:
                return (200, state_body(paused=False, frame=2000))
            return (200, state_body(paused=True, frame=2000))

        def sim_run(rec):
            if rec["params"].get("cancel") == "true":
                sim["cancelled"] = True
                return (200, {"cancelled": True, "paused": True})
            sim["started"] = True
            return (200, {"running": True, "startFrame": 1000, "targetFrame": 999999, "forcedPause": None})

        b.route(("GET", "/state"), st_route)
        b.route(("POST", "/sim/run"), sim_run)
        wd = tmpdir(root, "ss05")
        proc = spawn_tool("sim.py", ["--bridge-url", b.url, "--workdir", wd, "--hours", "2", "--speed", "4", "--reserve", "0", "--poll-s", "0.05", "--timeout-s", "60", "--json"])
        polling = wait_for(lambda: len(b.gets("/state")) >= 3, timeout=15)
        (wd / "STOP").write_text("stop", encoding="utf-8")
        out, err = proc.communicate(timeout=20)
        st = read_status(wd)
        check("SS-05a", f"STOP file during sim poll: polling observed={polling}; exit {proc.returncode} (want 7), state cancelled, reason stop_requested, cancel POST sent once",
              polling and proc.returncode == 7 and st["state"] == "cancelled" and st["tool_specific"]["reason"] == "stop_requested"
              and [r["params"].get("cancel") for r in b.posts("/sim/run")] == [None, "true"] and st["last_result"]["outcome"] == "cancelled")


def ss06_uncertain_start(root):
    with FakeBridge() as b:
        sim_common_routes(b)
        b.route(("GET", "/state"), (200, state_body(paused=True, frame=1000)))
        b.route(("POST", "/sim/run"), (503, {"error": "simulation thread did not respond within 10s; the operation may still be applied"}))
        wd = tmpdir(root, "ss06")
        p = run_tool("sim.py", ["--bridge-url", b.url, "--workdir", wd, "--hours", "1", "--speed", "4", "--poll-s", "0.05", "--timeout-s", "5", "--json"])
        st = read_status(wd)
        check("SS-06a", f"503 on POST /sim/run -> exit {p.returncode} (want 4), state blocked, kind outcome_uncertain, unverified=1, exactly one POST (no retry, no cancel)",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "outcome_uncertain" and st["counts"]["unverified"] == 1 and len(b.posts()) == 1 and len([r for r in b.requests if r["method"] == "POST"]) == 1)
        check("SS-06b", "reason outcome_uncertain; message tells operator the simulation may be running", st["tool_specific"]["reason"] == "outcome_uncertain" and "may be running" in st["message"])


def ss07_usage_errors_zero_requests(root):
    with FakeBridge() as b:
        sim_common_routes(b)
        b.route(("GET", "/state"), (200, state_body()))
        bad = [("hours", "0"), ("hours", "97"), ("speed", "0.4"), ("speed", "9")]
        ok = True
        seen = []
        for key, val in bad:
            args = ["--bridge-url", b.url, "--workdir", tmpdir(root, "ss07"), "--hours", "1", "--speed", "4", "--reserve", "0"]
            args[args.index("--" + key) + 1] = val
            p = run_tool("sim.py", args)
            seen.append((key, val, p.returncode))
            ok = ok and p.returncode == 2
        check("SS-07a", f"out-of-range --hours/--speed rejected with exit 2 and zero HTTP requests ({seen})", ok and len(b.requests) == 0)


# =========================================================================== mapscan / district scenarios


def terrain_body():
    res = 16
    depths = [0.0] * (res * res)
    depths[14 * res + 14] = 2.0
    return {"resolution": res, "worldMin": 0, "worldMax": 800, "cellSize": 50.0, "heights": [10.0] * (res * res), "waterDepths": depths}


def ms01_mapscan_readonly_outputs(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(1454009)))
        b.route(("GET", "/city/demand"), (200, demand_body()))
        b.route(("GET", "/city/services"), (200, services_body()))
        b.route(("GET", "/city/labor"), (200, labor_body()))
        b.route(("GET", "/city/tiles/list"), (200, {"totalTiles": 2, "ownedTiles": 1, "totalMatches": 2, "returned": 2, "tiles": [make_tile(1, 200, 200, 600, 600, True), make_tile(2, 1000, 1000, 1400, 1400, False, version=2)]}))
        b.route(("GET", "/city/tiles"), (200, {"totalTiles": 2, "ownedTiles": 1, "availableToPurchase": 0, "upkeepEnabled": True, "upkeepCostMultiplier": 1.0}))
        b.route(("GET", "/city/terrain"), (200, terrain_body()))
        b.route(("GET", "/city/zoning"), (200, {"scope": "whole city", "zonableCells": 4, "zonedCells": 2, "byZone": {"Res Med": {"cells": 1, "occupied": 1, "empty": 0}}}))
        b.route(("GET", "/city/zoning/cells"), (200, {"cellSize": 8, "zones": ["Res Med"], "count": 3, "cells": [[100, 500, -1, 0], [300, 500, 0, 1], [500, 100, 0, 0]]}))
        b.route(("GET", "/city/buildings"), (200, {"totalMatches": 1, "returned": 1, "buildings": [{"entity": {"index": 7, "version": 1}, "prefab": "Small House", "position": {"x": 100.0, "y": 5.0, "z": 500.0}}]}))
        roads = [
            {"road": {"index": 11, "version": 1}, "prefab": "Highway 2L", "startNode": 1, "endNode": 2, "start": {"x": 250.0, "y": 0, "z": 100.0}, "end": {"x": 350.0, "y": 0, "z": 100.0}, "length": 100, "flowPercent": 80.0, "volume": 12.0},
            {"road": {"index": 12, "version": 1}, "prefab": "Medium Road", "startNode": 2, "endNode": 3, "start": {"x": 450.0, "y": 0, "z": 300.0}, "end": {"x": 550.0, "y": 0, "z": 300.0}, "length": 100, "flowPercent": 60.0, "volume": 4.0},
        ]
        b.route(("GET", "/city/road-graph"), (200, {"rambles": True, "roadsMatched": 2, "roads": roads, "junctions": [{"node": {"index": 1, "version": 1}, "position": {"x": 250.0, "y": 0.0, "z": 100.0}, "roadsConnected": 1}]}))

        def resources(rec):
            layer = rec["params"].get("resource")
            if layer == "fertility":
                return (200, {"resource": "fertility", "resolution": 32, "clusters": [{"cells": 4, "amount": 100.0, "shareOfTotal": 1.0, "peak": 50.0, "center": {"x": 700.0, "z": 100.0}, "bounds": {}}], "values": []})
            if layer == "fish":
                return (200, {"resource": "fish", "clusters": [{"cells": 2, "amount": 20.0, "center": {"x": 700.0, "z": 700.0}}], "values": []})
            return (200, {"resource": layer, "clusters": [], "values": []})

        b.route(("GET", "/city/resources"), resources)
        wd = tmpdir(root, "ms01")
        p = run_tool("mapscan.py", ["--bridge-url", b.url, "--workdir", wd, "--terrain-res", "16", "--json"])
        posts = b.posts()
        check("MS-01a", f"mapscan exit {p.returncode} (want 0) and ZERO POST requests (POSTs={len(posts)})", p.returncode == 0 and len(posts) == 0)
        out = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {}
        check("MS-01b", "stdout JSON ok=true schema cs2-helpers/map-v1; grid 4x4; ascii rows exactly the independently expected map",
              out.get("ok") is True and out.get("schema") == "cs2-helpers/map-v1" and out.get("ascii") == [".H.*", "..+.", "##..", "...~"] and out.get("glyph_counts", {}).get("~") == 1)
        mdir = wd / "map"
        raw_dir = mdir / "raw"
        check("MS-01c", f"outputs written under <workdir>/map only: map.json, ascii.txt, raw/*.json ({len(list(raw_dir.glob('*.json'))) if raw_dir.exists() else 0} raw files)",
              (mdir / "map.json").exists() and (mdir / "ascii.txt").exists() and (raw_dir / "terrain.json").exists() and (raw_dir / "overview.json").exists() and (raw_dir / "tiles_list.json").exists())
        map_obj = json.loads((mdir / "map.json").read_text(encoding="utf-8"))
        ascii_lines = (mdir / "ascii.txt").read_text(encoding="utf-8").splitlines()
        check("MS-01d", "ascii.txt is the bare grid identical to map.json ascii rows; map.json extent cols=rows=4 cell 200",
              ascii_lines == map_obj["ascii"]["rows"] == [".H.*", "..+.", "##..", "...~"] and map_obj["extent"]["cols"] == 4 and map_obj["extent"]["rows"] == 4 and map_obj["cell_m"] == 200)
        check("MS-01e", "no lock file / status.json / events.jsonl created in workdir (mapscan takes no writer lock)",
              not (wd / ".lock").exists() and not (wd / "status.json").exists() and not (wd / "events.jsonl").exists())
        check("MS-01f", "terrain read used resolution=16, road graph sampled, all requests are GET",
              any(r["params"].get("resolution") == "16" for r in b.gets("/city/terrain")) and len(b.gets("/city/road-graph")) >= 1 and all(r["method"] == "GET" for r in b.requests))
        check("MS-01g", "water-flow caveat printed in map.json/README-level warning? summary records type only; warning-free run", map_obj.get("warnings") == [])
        # MS-02 usage
        n = len(b.requests)
        p2 = run_tool("mapscan.py", ["--bridge-url", b.url, "--json"])
        check("MS-02a", f"mapscan without --workdir or --out -> exit {p2.returncode} (want 2) and zero requests", p2.returncode == 2 and len(b.requests) == n)
        p3 = run_tool("mapscan.py", ["--bridge-url", b.url, "--workdir", wd, "--terrain-res", "8"])
        check("MS-02b", f"mapscan --terrain-res 8 rejected with exit {p3.returncode} (want 2)", p3.returncode == 2)


def ds01_district_offline_then_runsteps_dry_and_apply(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        b.route(("GET", "/city/overview"), (200, overview_body(3000000)))
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": [{"length": 150.0}]}))
        wd = tmpdir(root, "ds01")
        p = run_tool("district.py", ["--bridge-url", b.url, "--workdir", wd, "--x0", "100", "--z0", "-50", "--cols", "2", "--rows", "2", "--block", "150", "--road", "Medium Road", "--json"])
        check("DS-01a", f"district offline plan exit {p.returncode} (want 0) with zero HTTP requests (saw {len(b.requests)})", p.returncode == 0 and len(b.requests) == 0)
        plan = json.loads(p.stdout) if p.stdout.strip().startswith("{") else {}
        steps_path = wd / "plan" / "steps.json"
        steps = json.loads(steps_path.read_text(encoding="utf-8")) if steps_path.exists() else []
        check("DS-01b", f"outputs <workdir>/plan/steps.json + district.json written; 6 road.connect steps for a 2x2 grid (3 E-W + 3 N-S lines of 300 m), plan road_length_m 1800",
              (wd / "plan" / "district.json").exists() and len(steps) == 6 and plan.get("step_count") == 6 and plan.get("road_length_m") == 1800 and all(s["action"] == "road.connect" and s["params"]["snap"] == 8 and s["params"]["prefab"] == "Medium Road" for s in steps))
        check("DS-01c", "steps schema keys are only id/action/params/note; plan schema cs2-helpers/district-v1 dry_run true", plan.get("schema") == "cs2-helpers/district-v1" and plan.get("dry_run") is True and all(set(s) <= {"id", "action", "params", "note"} for s in steps))
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--queue", steps_path, "--dry-run", "--json"])
        plan2 = json.loads(p2.stdout) if p2.stdout.strip().startswith("{") else {}
        check("DS-01d", f"generated steps accepted by runsteps --dry-run: exit {p2.returncode}, plan-v1 with 6 POST /build/road/connect entries, only ping+state read",
              p2.returncode == 0 and plan2.get("schema") == "cs2-helpers/plan-v1" and len(plan2.get("steps", [])) == 6 and all(s.get("path") == "/build/road/connect" for s in plan2.get("steps", []))
              and [(r["method"], r["path"]) for r in b.requests] == [("GET", "/ping"), ("GET", "/state")])
        n_post = len(b.posts())
        wd2 = tmpdir(root, "ds01_exec")
        p3 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd2, "--queue", steps_path, "--reserve", "250000", "--json"])
        st3 = read_status(wd2)
        check("DS-01e", f"the same generated queue executes end-to-end against the fake bridge: exit {p3.returncode}, complete=6, exactly 6 POST /build/road/connect (new posts {len(b.posts()) - n_post})",
              p3.returncode == 0 and st3["counts"]["complete"] == 6 and len(b.posts()) - n_post == 6 and all(r["path"] == "/build/road/connect" for r in b.posts()[n_post:]))
        # DS-02 early usage error: --zone-ratios without --zone-types must not contact the bridge
        n_all = len(b.requests)
        p4 = run_tool("district.py", ["--bridge-url", b.url, "--workdir", tmpdir(root, "ds02"), "--x0", "0", "--z0", "0", "--zone-ratios", "70:30", "--json"])
        check("DS-02a", f"--zone-ratios without --zone-types -> exit {p4.returncode} (want 2) and zero requests ({len(b.requests) - n_all})", p4.returncode == 2 and len(b.requests) == n_all)
        p5 = run_tool("gridplan.py", ["--help"])
        check("DS-02b", f"gridplan.py --help exit {p5.returncode}, shows prog gridplan and key flags", p5.returncode == 0 and "gridplan" in p5.stdout and "--x0" in p5.stdout and "--zone-types" in p5.stdout and "--validate" in p5.stdout)


# =========================================================================== grow scenarios


def install_grow(b, money=3000000, *, fc=100000, fu=50000, sc=100000, su=50000, prod=425117, cons=171920, eimp=0,
                 notif_counts="default", budget_expense_lines=None, budget_balance=256572, permits=0, popup=False):
    b.route(("GET", "/ping"), (200, PING))
    b.route(("GET", "/state"), lambda rec: (200, state_body(paused=True, frame=1000, forced="popup" if popup else None)))
    b.route(("GET", "/city/overview"), lambda rec: (200, overview_body(money)))
    b.route(("GET", "/city/demand"), (200, demand_body()))
    b.route(("GET", "/city/labor"), (200, labor_body()))
    b.route(("GET", "/city/services"), (200, services_body(fc=fc, fu=fu, sc=sc, su=su, prod=prod, cons=cons, eimp=eimp)))
    b.route(("GET", "/city/budget"), (200, budget_body(balance=budget_balance, expense_lines=budget_expense_lines)))
    b.route(("GET", "/city/notifications"), (200, notifications_body() if notif_counts == "default" else notifications_body(notif_counts)))
    b.route(("GET", "/city/service-budgets"), (200, service_budgets_body()))
    b.route(("GET", "/ui/popups"), (200, {"forcedPause": "popup" if popup else None, "popups": []}))
    b.route(("GET", "/city/loan"), (200, {"currentLoan": {"amount": 0, "dailyInterestRate": 0.0, "dailyPayment": 0}, "creditworthiness": 100000}))
    b.route(("GET", "/city/tiles/list"), lambda rec: (200, tiles_list(permits)))
    b.route(("GET", "/zones"), (200, {"zones": ZONES}))
    b.route(("GET", "/city/zoning/cells"), (200, zoning_cells()))

    def prefabs(rec):
        q = rec["params"].get("query", "")
        if rec["params"].get("category") == "building" and q in PRICES:
            return (200, {"category": "building", "totalMatches": 1, "returned": 1, "prefabs": [{"name": q, "type": "Building", "locked": False}]})
        return (200, {"category": rec["params"].get("category"), "totalMatches": 0, "returned": 0, "prefabs": []})

    def info(rec):
        name = rec["params"].get("name", "")
        if name in PRICES:
            return (200, {"name": name, "type": "Building", "locked": False, "placement": {"constructionCost": PRICES[name]}, "network": {}})
        return (404, {"error": f"unknown prefab {name!r}"})

    b.route(("GET", "/prefabs"), prefabs)
    b.route(("GET", "/prefabs/info"), info)


def grow_profile(root):
    return write_json(Path(root) / "profile_verify.json", PROFILE)


def gr01_dry_run_default_zero_posts(root):
    with FakeBridge() as b:
        install_grow(b, permits=3, fu=85000, notif_counts="default")
        prof = grow_profile(root)
        wd = tmpdir(root, "gr01")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--json"])
        st = read_status(wd)
        posts = b.posts()
        check("GR-01a", f"grow with no --apply is DRY-RUN: exit {p.returncode} (want 0), state done, JSON dry_run=true / apply=false; POST requests = {len(posts)}",
              p.returncode == 0 and st["tool"] == "grow" and st["state"] == "done" and st["params"]["dry_run"] is True and st["params"]["apply"] is False and len(posts) == 0 and any(e["event"] == "grow.round.start" and e.get("dry_run") is True for e in read_events(wd)))
        rnd_path = wd / "rounds" / "round-0001.json"
        rnd = json.loads(rnd_path.read_text(encoding="utf-8")) if rnd_path.exists() else {}
        check("GR-01b", "round file rounds/round-0001.json written: schema grow-round-v1, dry_run true, state done, gates present",
              rnd.get("schema") == "cs2-helpers/grow-round-v1" and rnd.get("dry_run") is True and rnd.get("apply") is False and rnd.get("state") == "done" and set(rnd.get("gates", {})) >= {"cash", "budget", "alerts", "imports"})
        acts = rnd.get("actions", [])
        phases_planned = {a.get("phase") for a in acts if a.get("planned") and not a.get("ok")}
        check("GR-01c", f"dry-run plan enumerates planned services/zones/tiles actions without sending anything (planned phases={sorted(phases_planned)}; actions={len(acts)})",
              {"services", "zones", "tiles"} <= phases_planned and all(not a.get("ok") for a in acts))
        recs = rnd.get("recommendations", [])
        check("GR-01d", "recommendations include utilities(add_pump)/services(clinic,post)/imports? at least pump + mail/healthcare mapped",
              any(r.get("logical") == "pump" and r.get("kind") == "utilities" for r in recs) and {"clinic", "post"} <= {r.get("logical") for r in recs if r.get("action") == "add_service"})
        gets = {r["path"] for r in b.requests}
        allowed = {"/ping", "/state", "/city/overview", "/city/demand", "/city/labor", "/city/services", "/city/budget", "/city/notifications", "/city/service-budgets", "/ui/popups", "/city/loan", "/city/tiles/list", "/zones", "/city/zoning/cells", "/prefabs", "/prefabs/info"}
        check("GR-01e", f"all {len(b.requests)} requests were GETs from the read-only snapshot/profile set", all(r["method"] == "GET" for r in b.requests) and gets <= allowed)
        check("GR-01f", "stdout JSON equals final status.json; tool_specific.phase finished", json.loads(p.stdout) == st and st["tool_specific"].get("phase") == "finished")


def gr02_dry_run_gate_reports_would_pause(root):
    with FakeBridge() as b:
        install_grow(b, money=100000, permits=0, notif_counts={})
        wd = tmpdir(root, "gr02")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        check("GR-02a", f"dry-run with money 100000 < reserve 250000: exit {p.returncode} (want 0), state done, zero POSTs", p.returncode == 0 and st["state"] == "done" and len(b.posts()) == 0)
        check("GR-02b", "round records would_pause_reserve=true, would_stop='reserve', gate cash.ok=false, a planned gate stop action; status.cash floor_ok=false",
              rnd.get("would_pause_reserve") is True and rnd.get("would_stop") == "reserve" and rnd["gates"]["cash"]["ok"] is False
              and any(a.get("phase") == "gate" and a.get("planned") for a in rnd.get("actions", [])) and st["cash"]["floor_ok"] is False)


def gr03_apply_reserve_gate_blocks_all_writes(root):
    with FakeBridge() as b:
        install_grow(b, money=100000, permits=3, notif_counts="default")
        prof = grow_profile(root)
        wd = tmpdir(root, "gr03")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--apply", "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        check("GR-03a", f"--apply with money below reserve -> exit {p.returncode} (want 5), state paused_for_reserve, zero POSTs (saw {len(b.posts())})",
              p.returncode == 5 and st["state"] == "paused_for_reserve" and rnd.get("state") == "paused_for_reserve" and len(b.posts()) == 0)
        check("GR-03b", "round dry_run=false / apply=true, gates.cash.ok=false, actions empty, detail cash_below_reserve",
              rnd.get("dry_run") is False and rnd.get("apply") is True and rnd["gates"]["cash"]["ok"] is False and rnd.get("actions") == [] and rnd.get("detail") == "cash_below_reserve")


def gr04_apply_popup_dismiss_once_then_blocked(root):
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, popup=True)
        b.route(("POST", "/ui/popups/dismiss"), (200, {"dismissed": 1, "note": "popups closed"}))
        wd = tmpdir(root, "gr04")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--apply", "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        check("GR-04a", f"--apply popup forced: exactly one POST /ui/popups/dismiss (POSTs={[r['path'] for r in b.posts()]}); re-check still blocked -> exit {p.returncode} (want 4), state blocked, blocked.kind popup",
              [r["path"] for r in b.posts()] == ["/ui/popups/dismiss"] and p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "popup")
        check("GR-04b", "round.popup blocking/dismissed/still_blocking recorded; dismiss action ok; no other write attempted",
              rnd["popup"].get("blocking") is True and rnd["popup"].get("dismissed") == 1 and rnd["popup"].get("still_blocking") is True
              and any(a.get("action") == "ui.popups.dismiss" and a.get("ok") for a in rnd.get("actions", [])) and len(b.posts()) == 1)


def gr05_apply_import_gate_blocks_discretionary_growth(root):
    with FakeBridge() as b:
        install_grow(b, money=3000000, permits=0, notif_counts={}, budget_expense_lines={"ImportPoliceService": 50000})
        prof = grow_profile(root)
        wd = tmpdir(root, "gr05")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--apply", "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        check("GR-05a", f"import fees 50000 > default --max-import-fees 0 -> exit {p.returncode} (want 4), state blocked, blocked.kind import_fees, zero POSTs (saw {len(b.posts())})",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "import_fees" and len(b.posts()) == 0)
        check("GR-05b", "gate imports ok=false import_total=50000; reduce_imports recommendation present; no zoning/tiles executed",
              rnd["gates"]["imports"]["ok"] is False and rnd["gates"]["imports"]["import_total"] == 50000
              and any(r.get("action") == "reduce_imports" for r in rnd.get("recommendations", [])) and not rnd.get("zones") and (rnd.get("tiles") or {}).get("planned") is not True)


def gr06_apply_only_zones_free_cells(root):
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        prof = grow_profile(root)
        b.route(("POST", "/build/zone"), lambda rec: (200, {"zoned": True, "zone": rec["params"].get("zone"), "walk": "ok"}))
        wd = tmpdir(root, "gr06")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--apply", "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        posts = b.posts()
        check("GR-06a", f"--apply healthy snapshot, no utility needs, profile zones resolved: exit {p.returncode} (want 0), state done, POSTs={[r['path'] for r in posts]}",
              p.returncode == 0 and st["state"] == "done" and [r["path"] for r in posts] == ["/build/zone"])
        check("GR-06b", f"single zone op uses only the 16 free cells [1000..1024]+pad 4 (rect 996,996..1028,1028 -> 'Res Med', overwrite=false): params={posts[0]['params'] if posts else None}",
              len(posts) == 1 and posts[0]["params"] == {"zone": "Res Med", "overwrite": "false", "x1": "996", "z1": "996", "x2": "1028", "z2": "1028"})
        check("GR-06b2", "the planned zone rectangle covers exactly the 16 free cells and none of the zoned/occupied cells (1000..1024 box; occupied cells at -500/-492/-508/-600 excluded)",
              len(posts) == 1 and float(posts[0]["params"]["x1"]) <= 1000 and float(posts[0]["params"]["x2"]) >= 1024 and float(posts[0]["params"]["z1"]) <= 1000 and float(posts[0]["params"]["z2"]) >= 1024
              and float(posts[0]["params"]["x1"]) > -500 and rnd["zones"].get("cells_read") == 20 and rnd["zones"].get("free_cells_total") == 16
              and rnd["zones"]["rects"][0].get("free_cells_in_rect") == 16)
        check("GR-06c", "round.zones executed ok=1 failed=0 ops=1 rects_planned=1; tiles skipped; counts.complete=1; no save/tile POST",
              rnd["zones"].get("executed") is True and rnd["zones"].get("ok") == 1 and rnd["zones"].get("failed") == 0 and rnd["zones"].get("ops") == 1
              and rnd["tiles"].get("planned") is False and st["counts"]["complete"] == 1 and len(posts) == 1)


def gr07_apply_light_mode_tiles(root):
    with FakeBridge() as b:
        install_grow(b, permits=2, notif_counts={}, fu=50000)

        def buy(rec):
            tiles = [t for t in rec["params"].get("tiles", "").split(";") if t]
            cost = 15000 * len(tiles)
            return (200, {"purchased": len(tiles), "tiles": tiles, "cost": cost, "moneyAfter": 3000000 - cost, "permitsRemaining": 0})

        b.route(("POST", "/city/tiles/buy"), buy)
        prof = grow_profile(root)
        wd = tmpdir(root, "gr07")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--mode", "light", "--apply", "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        posts = b.posts()
        check("GR-07a", f"--mode light --apply: only tile purchase written: exit {p.returncode}, state done, POSTs={[(r['path'], r['params']) for r in posts]}",
              p.returncode == 0 and st["state"] == "done" and [(r["path"], r["params"]) for r in posts] == [("/city/tiles/buy", {"tiles": "1:1;3:1"})])
        check("GR-07b", "tiles nearest adjacent to owned centroid bought in one batch; moneyAfter checked against reserve; round tiles bought=2 cost=30000 moneyAfter=2970000",
              rnd["tiles"].get("done") is True and rnd["tiles"].get("bought") == 2 and rnd["tiles"].get("cost") == 30000 and rnd["tiles"].get("moneyAfter") == 2970000 and rnd["zones"] is None)
        check("GR-07c", "action record tile.buy ok=true; no zoning/service action phases in light mode", any(a.get("action") == "tile.buy" and a.get("ok") for a in rnd.get("actions", [])) and not any(a.get("phase") in ("services", "utilities", "zones") for a in rnd.get("actions", [])))


def gr08_apply_uncertain_zone_blocks_without_retry(root):
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        prof = grow_profile(root)
        b.route(("POST", "/build/zone"), (503, {"error": "simulation thread did not respond within 10s; the operation may still be applied"}))
        wd = tmpdir(root, "gr08")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--apply", "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        check("GR-08a", f"503 on POST /build/zone -> exit {p.returncode} (want 4), state blocked, blocked.kind outcome_uncertain, POST sent exactly once (no retry)",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "outcome_uncertain" and len(b.posts()) == 1 and len(b.posts("/build/zone")) == 1)
        check("GR-08b", "round state blocked kind outcome_uncertain, started but not marked executed; blocked event emitted",
              rnd.get("state") == "blocked" and (rnd.get("blocked") or {}).get("kind") == "outcome_uncertain" and rnd.get("zones", {}).get("executed") is not True
              and any(e["event"] == "blocked" and e.get("kind") == "outcome_uncertain" for e in read_events(wd)))


def gr09_cli_validation_probes(root):
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        wd = tmpdir(root, "gr09")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--apply", "--dry-run"])
        check("GR-09a", f"--apply --dry-run are mutually exclusive -> exit {p.returncode} (want 2), zero requests", p.returncode == 2 and len(b.requests) == 0)
        # documented-probe: help advertises "--zone-max-fields ... 0 = unlimited" but validation rejects 0
        h = run_tool("grow.py", ["--help"])
        help_line = next((ln.strip() for ln in h.stdout.splitlines() if "--zone-max-fields" in ln), "")
        p2 = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", tmpdir(root, "gr09_b"), "--zone-max-fields", "0", "--json"])
        if p2.returncode == 0:
            note("grow --zone-max-fields 0 accepted")
        else:
            observe("OBS-GROW-01", f"grow --help advertises '0 = unlimited' for --zone-max-fields ({help_line[:160]}...), plan_zone_rects treats max_fields<=0 as unlimited (grow.py:717), but CLI validation rejects 0: exit {p2.returncode}, stderr last line: {p2.stderr.strip().splitlines()[-1] if p2.stderr.strip() else ''!r}. Low severity doc/CLI mismatch (grow.py:1630 help vs grow.py:1678 validation).")


# =========================================================================== autopilot scenarios


def queue_three_roads(root, name="queue.json"):
    q = write_json(Path(root) / name, [
        {"id": "q1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}},
        {"id": "q2", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 200, "x2": 100, "z2": 200}},
        {"id": "q3", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 400, "x2": 100, "z2": 400}},
    ])
    return q


def ap01_dry_run_default_no_side_effects(root):
    with FakeBridge() as b:
        install_grow(b, permits=3, fu=85000, notif_counts="default")
        prof = grow_profile(root)
        wd = tmpdir(root, "ap01")
        q = queue_three_roads(wd)
        original = q.read_bytes()
        p = run_tool("autopilot.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--profile", prof, "--max-rounds", "2", "--grow-every", "1", "--tiles-every", "0", "--checkpoint-every", "0", "--pause", "0", "--json"])
        st = read_status(wd)
        posts = b.posts()
        check("AP-01a", f"autopilot with no --apply is DRY-RUN: exit {p.returncode} (want 0), state done, dry_run/apply flags true/false, POST requests = {len(posts)}",
              p.returncode == 0 and st["tool"] == "autopilot" and st["state"] == "done" and st["tool_specific"]["dry_run"] is True and st["tool_specific"]["apply"] is False and len(posts) == 0 and all(r["method"] == "GET" for r in b.requests))
        ts = st["tool_specific"]
        check("AP-01b", f"two grow rounds ran as dry-runs and two build chunks were only planned: grow_rounds_done={ts.get('grow_rounds_done')}, planned_chunks={ts.get('planned_chunks')}",
              ts.get("grow_rounds_done") == 2 and len(ts.get("planned_chunks", [])) == 2 and all(c.get("pos") == 0 and c.get("size") == 3 for c in ts.get("planned_chunks", [])) and ts.get("last_chunk") is None)
        r1 = wd / "rounds" / "auto-r1.json"
        r2 = wd / "rounds" / "auto-r2.json"
        r1j = json.loads(r1.read_text(encoding="utf-8")) if r1.exists() else {}
        check("AP-01c", "grow round evidence written as rounds/auto-r1.json & auto-r2.json with dry_run true, apply false; no checkpoint save",
              r1.exists() and r2.exists() and r1j.get("dry_run") is True and r1j.get("apply") is False and ts.get("last_checkpoint") is None)
        check("AP-01d", "dry-run leaves queue.json byte-identical and creates no queue.pos / tiles_done.json / build/ / checkpoint/",
              q.read_bytes() == original and not (wd / "queue.pos").exists() and not (wd / "tiles_done.json").exists() and not (wd / "build").exists() and not (wd / "checkpoint").exists())
        check("AP-01e", "stdout JSON equals status.json; no POST path touched", json.loads(p.stdout) == st and not any(r["path"] in ("/build/road/connect", "/build/zone", "/city/tiles/buy", "/game/save", "/sim/control") for r in b.requests))


def ap02_apply_runs_chunks_and_advances_cursor(root):
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": [{"length": 100.0}]}))
        wd = tmpdir(root, "ap02")
        q = queue_three_roads(wd)
        args = ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--apply", "--max-rounds", "1", "--grow-every", "2", "--tiles-every", "0", "--checkpoint-every", "0", "--chunk", "2", "--json"]
        p = run_tool("autopilot.py", args)
        st = read_status(wd)
        posts = b.posts()
        bst = json.loads((wd / "build" / "status.json").read_text(encoding="utf-8")) if (wd / "build" / "status.json").exists() else {}
        check("AP-02a", f"--apply round 1: exit {p.returncode} (want 0), state done; exactly the first chunk (2 steps) executed: POSTs={[(r['path'], r['params'].get('z1')) for r in posts]}",
              p.returncode == 0 and st["state"] == "done" and [(r["path"], r["params"].get("z1")) for r in posts] == [("/build/road/connect", "0"), ("/build/road/connect", "200")])
        check("AP-02b", f"queue.pos advanced from structured cursor to '2'; no round-1 grow/save/tiles writes; build/status.json state done complete=2",
              (wd / "queue.pos").read_text(encoding="utf-8").strip() == "2" and (not (wd / "rounds").exists() or not list((wd / "rounds").glob("*.json"))) and not (wd / "tiles_done.json").exists()
              and bst.get("tool") == "runsteps" and bst.get("state") == "done" and bst.get("counts", {}).get("complete") == 2)
        ts = st["tool_specific"]
        check("AP-02c", "autopilot status: build_steps_done=2 chunks_done=1 counts.complete=2 last_chunk pos=0 consumed=2 exit 0; queue_pos/queue_total reported",
              ts.get("build_steps_done") == 2 and ts.get("chunks_done") == 1 and st["counts"]["complete"] == 2
              and ts["last_chunk"]["pos"] == 0 and ts["last_chunk"]["consumed"] == 2 and ts["last_chunk"]["exit_code"] == 0 and ts.get("queue_pos") == 2 and ts.get("queue_total") == 3)
        p2 = run_tool("autopilot.py", args)
        st2 = read_status(wd)
        posts2 = b.posts()
        check("AP-02d", f"second invocation resumes at queue.pos=2 and executes only q3: exit {p2.returncode}, new POSTs={[(r['path'], r['params'].get('z1')) for r in posts2[len(posts):]]}, queue.pos='{(wd/'queue.pos').read_text(encoding='utf-8').strip()}'",
              p2.returncode == 0 and len(posts2) == 3 and posts2[2]["params"].get("z1") == "400" and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "3" and st2["tool_specific"]["queue_pos"] == 3 and st2["counts"]["complete"] == 1)


def ap03_validation_and_add_subcommand(root):
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        wd = tmpdir(root, "ap03")
        p = run_tool("autopilot.py", ["--bridge-url", b.url, "--workdir", wd, "--max-rounds", "0", "--json"])
        check("AP-03a", f"--max-rounds 0 without --apply rejected: exit {p.returncode} (want 2), zero requests ({len(b.requests)})", p.returncode == 2 and len(b.requests) == 0)
        # add subcommand: pure local queue append, queue.pos untouched, invalid append rejects and leaves queue intact
        q = write_json(wd / "queue.json", [{"id": "a1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        extra = write_json(root / "extra_steps.json", [{"id": "a2", "action": "zone.rect", "params": {"zone": "Res Low", "x1": 0, "z1": 10, "x2": 90, "z2": 90}}])
        dup = write_json(root / "extra_dup.json", [{"id": "a1", "action": "zone.rect", "params": {"zone": "Res Low", "x1": 0, "z1": 10, "x2": 90, "z2": 90}}])
        (wd / "queue.pos").unlink(missing_ok=True)
        pa = run_tool("autopilot.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "add", extra])
        steps = json.loads(q.read_text(encoding="utf-8"))
        check("AP-03b", f"autopilot add appends validated params-only steps (2 normalized steps in queue.json), no queue.pos created, zero bridge requests ({len(b.requests)})",
              pa.returncode == 0 and [s["action"] for s in steps] == ["road.connect", "zone.rect"] and not (wd / "queue.pos").exists() and len(b.requests) == 0)
        before = q.read_bytes()
        pd = run_tool("autopilot.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "add", dup])
        check("AP-03c", f"autopilot add with duplicate id rejected: exit {pd.returncode} (want 2), queue.json unchanged",
              pd.returncode == 2 and q.read_bytes() == before)


def _legacy_ap04_probe_uncertain_chunk_plain_rerun(root):
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        b.route(("POST", "/build/road/connect"), (503, {"error": "simulation thread did not respond within 10s; the operation may still be applied"}), (200, {"built": True, "segments": []}))
        wd = tmpdir(root, "ap04")
        q = write_json(wd / "queue.json", [{"id": "q1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        args = ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--apply", "--max-rounds", "1", "--grow-every", "2", "--tiles-every", "0", "--checkpoint-every", "0", "--chunk", "5", "--json"]
        p = run_tool("autopilot.py", args)
        st = read_status(wd)
        posts1 = [(r["method"], r["path"]) for r in b.posts()]
        pos1 = (wd / "queue.pos").read_text(encoding="utf-8").strip() if (wd / "queue.pos").exists() else None
        check("AP-04a", f"first run: 503 on the only build step -> exit {p.returncode} (want 4), state blocked, blocked.kind outcome_uncertain, 1 POST, queue.pos stays '{pos1}'",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "outcome_uncertain" and posts1 == [("POST", "/build/road/connect")] and pos1 == "0")
        # Now simply rerun the identical command with no --from/override: what happens to the uncertain write?
        p2 = run_tool("autopilot.py", args)
        st2 = read_status(wd)
        posts2 = [(r["method"], r["path"]) for r in b.posts()]
        pos2 = (wd / "queue.pos").read_text(encoding="utf-8").strip() if (wd / "queue.pos").exists() else None
        if p2.returncode == 4 and len(posts2) == 1:
            note("autopilot refused to replay the uncertain write on plain rerun")
        else:
            observe("OBS-AP-01", f"autopilot: after outcome_uncertain exit 4 on a build chunk (POST /build/road/connect #1 returned 503), an identical plain rerun WITHOUT --from sent the same POST a second time and finished exit {p2.returncode}, state={st2['state']}, queue.pos '{pos1}'->'{pos2}', total POST {len(posts2)}. Cause: autopilot.run_chunk constructs QueueRunner with from_index=0 (autopilot.py:177-181) and never consults build/status.json blocked state (autopilot.py:165-166, 746-755); runsteps' plain-rerun refusal only applies when from_index is None (runsteps.py:761-797, 819-820). Impact: medium-low safety gap vs README 'outcome_uncertain ... never replayed; a plain rerun is refused'; rerunning autopilot --apply after an uncertain chunk replays it. Suggest: before running a chunk, detect a previous build/status.json with state=blocked & blocked.kind=outcome_uncertain whose queue sha matches, and exit 4 without sending unless an explicit --from/--allow-replay is given; alternatively pass from_index=None and rely on a per-chunk sha.")


# =========================================================================== t9 regression scenarios (fix re-verification)


def rs14_split_cash_precheck_read_failure_resume(root):
    """t7 / F-4: a GET /city/overview failure before sub-segment 2/2 must stop as a clean
    blocked(read_failure), record the built prefix, and a plain rerun must continue at
    sub-segment 2 only (no parent re-POST, no re-POST of sub-segment 1)."""
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, PING))
        b.route(("GET", "/state"), (200, state_body()))
        calls = {"overview": 0}

        def overview(rec):
            calls["overview"] += 1
            if calls["overview"] == 3:
                return (500, {"error": "temporary overview read failure (test injection)"})
            return (200, overview_body(3000000))

        def road(rec):
            p = rec["params"]
            length = ((float(p["x2"]) - float(p["x1"])) ** 2 + (float(p["z2"]) - float(p["z1"])) ** 2) ** 0.5
            if length > 150.0:
                return (409, {"error": "building the connection blocked by game validation (too long)"})
            return (200, {"built": True, "segments": [{"length": length}]})

        b.route(("GET", "/city/overview"), overview)
        b.route(("POST", "/build/road/connect"), road)
        q = write_json(Path(root) / "q_rs14.json", [{"id": "long3", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 300, "z2": 0}}])
        wd = tmpdir(root, "rs14")
        p = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st = read_status(wd)
        posts = b.posts("/build/road/connect")
        evs = read_events(wd)
        names = [e["event"] for e in evs]
        check("RS-14a", f"GET /city/overview 500 before sub-segment 2/2 -> exit {p.returncode} (want 4 BLOCKED, not 1 INTERNAL), state {st.get('state')}, blocked.kind {(st.get('blocked') or {}).get('kind')}, no internal.error event",
              p.returncode == 4 and st["state"] == "blocked" and (st.get("blocked") or {}).get("kind") == "read_failure" and "internal.error" not in names and "Traceback" not in p.stderr)
        check("RS-14b", f"only parent (rejected) + sub-segment 1 were POSTed ({len(posts)} POSTs, sub-segment 2 never sent); counts unverified=0 failed=0 complete=0; last_result outcome=pending detail=split_cash_precheck_failed substeps=[long3.s1 complete] split_progress 1/2",
              len(posts) == 2 and [r["params"].get("x2") for r in posts] == ["300", "150"]
              and st["counts"] == {"complete": 0, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0}
              and st["last_result"].get("outcome") == "pending" and st["last_result"].get("detail") == "split_cash_precheck_failed"
              and st["last_result"].get("split_progress") == {"completed": 1, "total": 2}
              and [s.get("step_id") for s in st["last_result"].get("substeps", [])] == ["long3.s1"])
        ps = st.get("tool_specific", {}).get("partial_split") or {}
        check("RS-14c", f"cursor.next_index=0, queue.pos='0', partial_split persisted (ok={ps.get('ok')}, total={ps.get('total')}); events step.precheck_failed + step.end(pending) + blocked(read_failure) + run.end(exit 4)",
              st["cursor"]["next_index"] == 0 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "0"
              and ps.get("ok") == 1 and ps.get("total") == 2 and ps.get("step_id") == "long3" and ps.get("index") == 0
              and "step.precheck_failed" in names and any(e["event"] == "step.end" and e.get("outcome") == "pending" for e in evs)
              and any(e["event"] == "blocked" and e.get("kind") == "read_failure" for e in evs)
              and any(e["event"] == "run.end" and e.get("exit_code") == 4 for e in evs))
        # overview readable again: plain rerun must resume at sub-segment 2 only
        calls["overview"] = 100
        n_ev = len(evs)
        p2 = run_tool("runsteps.py", ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--json"])
        st2 = read_status(wd)
        posts2 = b.posts("/build/road/connect")
        new_posts = posts2[len(posts):]
        new_evs = read_events(wd)[n_ev:]
        check("RS-14d", f"plain rerun resumes at sub-segment 2 only: exit {p2.returncode} (want 0), state done, complete=1 failed=0; exactly {len(new_posts)} new POST with x1=150 -> x2=300 (parent 0->300 and s1 0->150 NOT re-sent)",
              p2.returncode == 0 and st2["state"] == "done" and st2["counts"]["complete"] == 1 and st2["counts"]["failed"] == 0 and len(new_posts) == 1
              and new_posts[0]["params"].get("x1") == "150" and new_posts[0]["params"].get("x2") == "300")
        check("RS-14e", "resume evidence: split.resume_available(already_complete=1,total=2) + step.split(resumed_from=2, already_complete=1) + sub-step long3.s2 complete; final detail split:2 with 2 substeps; partial_split cleared",
              any(e["event"] == "split.resume_available" and e.get("already_complete") == 1 and e.get("total") == 2 and e.get("step_id") == "long3" for e in new_evs)
              and any(e["event"] == "step.split" and e.get("resumed_from") == 2 and e.get("already_complete") == 1 and e.get("step_id") == "long3" for e in new_evs)
              and any(e["event"] == "step.end" and e.get("step_id") == "long3.s2" and e.get("outcome") == "complete" for e in new_evs)
              and st2["last_result"].get("detail") == "split:2" and len(st2["last_result"].get("substeps", [])) == 2 and "partial_split" not in (st2.get("tool_specific") or {}))
        check("RS-14f", f"total POSTs across both runs = 3 (rejected parent + s1 + s2), each done sub-segment sent exactly once (x2 list {[r['params'].get('x2') for r in b.posts('/build/road/connect')]})",
              [r["params"].get("x2") for r in b.posts("/build/road/connect")] == ["300", "150", "300"] and len(b.posts("/city/tiles/buy")) == 0)


def _multi_bin_cells_body(n_bins=12):
    cells = []
    for k in range(n_bins):
        bx = 3000 + (k % 4) * 300
        bz = 3000 + (k // 4) * 300
        for i in range(4):
            for j in range(4):
                cells.append([bx + 8 * i, bz + 8 * j, -1, 0])
    return {"cellSize": 8, "zones": ["Res Med"], "count": len(cells), "cells": cells}


def gr10_zone_max_fields_zero_unlimited(root):
    """t6 / F-2: --zone-max-fields 0 must be accepted exactly as the help says (0 = unlimited)."""
    prof = grow_profile(root)
    h = run_tool("grow.py", ["--help"])
    flat_help = " ".join(h.stdout.split())
    check("GR-10a", "grow --help documents --zone-max-fields range 0-10000 and 0 = unlimited", "0-10000" in flat_help and "0 = unlimited" in flat_help and "--zone-max-fields" in flat_help)
    res = {}
    for label, extra in (("zero", ["--zone-max-fields", "0"]), ("default", [])):
        with FakeBridge() as b:
            install_grow(b, permits=0, notif_counts={}, fu=50000)
            b.route(("GET", "/city/zoning/cells"), (200, _multi_bin_cells_body(12)))
            wd = tmpdir(root, f"gr10_{label}")
            p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--json"] + extra)
            st = read_status(wd) if (wd / "status.json").exists() else {}
            rp = wd / "rounds" / "round-0001.json"
            rnd = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
            res[label] = {"rc": p.returncode, "st": st, "rnd": rnd, "posts": len(b.posts()), "err": p.stderr[-300:]}
    z0 = res["zero"]["rnd"].get("zones") or {}
    zd = res["default"]["rnd"].get("zones") or {}
    check("GR-10b", f"--zone-max-fields 0 accepted (exit {res['zero']['rc']}), recorded in status.params.zone_max_fields={res['zero']['st'].get('params', {}).get('zone_max_fields')}; dry-run zero POST ({res['zero']['posts']}); on a 12-bin fixture fields_considered={z0.get('fields_considered')} rects_planned={z0.get('rects_planned')}",
          res["zero"]["rc"] == 0 and res["zero"]["st"].get("state") == "done" and res["zero"]["st"].get("params", {}).get("zone_max_fields") == 0 and res["zero"]["posts"] == 0
          and z0.get("fields_considered") == 12 and z0.get("rects_planned") == 12)
    check("GR-10c", f"default 10 still caps the plan on the same fixture: fields_considered={zd.get('fields_considered')} rects_planned={zd.get('rects_planned')} (exit {res['default']['rc']})",
          res["default"]["rc"] == 0 and zd.get("fields_considered") == 10 and zd.get("rects_planned") == 10 and z0.get("rects_planned") > zd.get("rects_planned"))
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        pbad = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", tmpdir(root, "gr10_bad"), "--zone-max-fields", "10001", "--json"])
        pneg = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", tmpdir(root, "gr10_neg"), "--zone-max-fields", "-1", "--json"])
        check("GR-10d", f"out-of-range --zone-max-fields 10001 / -1 rejected with exit 2 and zero requests (got {pbad.returncode}/{pneg.returncode}, requests {len(b.requests)})",
              pbad.returncode == 2 and pneg.returncode == 2 and len(b.requests) == 0)


def gr11_zone_max_ops_hard_cap_in_recursion(root):
    """t6 / F-5: --zone-max-ops is a hard cap on POST /build/zone attempts including
    quadrant retries. Fixture: one 32 m rectangle; the fake rejects every POST with a
    validation 409, so the old code would have sent 1 (parent) + 4 (quadrants) = 5 POSTs."""
    prof = grow_profile(root)
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        b.route(("POST", "/build/zone"), (409, {"error": "operation blocked by game validation (overlap, water, steep terrain)"}))
        wd = tmpdir(root, "gr11")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--apply", "--zone-max-ops", "3", "--json"])
        st = read_status(wd)
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        posts = b.posts("/build/zone")
        z = rnd.get("zones") or {}
        warn_codes = [w.get("code") for w in rnd.get("warnings", [])]
        check("GR-11a", f"--apply --zone-max-ops 3 with recursive validation rejections: exactly 3 POST /build/zone (got {len(posts)}; old code sent 5), ops recorded {z.get('ops')}, split_parents={z.get('split_parents')}",
              len(posts) == 3 and z.get("ops") == 3 and z.get("executed") is True)
        check("GR-11b", f"cap outcome recorded honestly: truncated={z.get('truncated')}, partial={z.get('partial')}, ok={z.get('ok')}, failed={z.get('failed')}, warning zone_max_ops_reached present, exit {p.returncode}, state {st.get('state')}",
              z.get("truncated") is True and z.get("partial") == 1 and z.get("ok") == 0 and z.get("failed") == 0 and "zone_max_ops_reached" in warn_codes and p.returncode == 0 and st.get("state") == "done")
        acts = [a for a in rnd.get("actions", []) if a.get("phase") == "zones"]
        check("GR-11c", f"zones action counts record partial=1 ops=3; grow.zones event says stopped at --zone-max-ops 3; help text says enforced inside quadrant recursion",
              bool(acts) and acts[0].get("counts", {}).get("partial") == 1 and acts[0].get("counts", {}).get("ops") == 3 and acts[0].get("counts", {}).get("split_parents", 0) >= 1
              and any(e.get("event") == "grow.zones" and "stopped at --zone-max-ops 3" in (e.get("message") or "") for e in read_events(wd))
              and "enforced inside quadrant recursion" in " ".join(run_tool("grow.py", ["--help"]).stdout.split()))

    # cap 5: the full recursion (1 parent + 4 leaves) fits exactly; all leaves rejected -> failed rectangle -> exit 6 after exactly 5 POSTs
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        b.route(("POST", "/build/zone"), (409, {"error": "operation blocked by game validation (overlap, water, steep terrain)"}))
        wd = tmpdir(root, "gr11_b")
        p = run_tool("grow.py", ["--bridge-url", b.url, "--workdir", wd, "--profile", prof, "--apply", "--zone-max-ops", "5", "--json"])
        rnd = json.loads((wd / "rounds" / "round-0001.json").read_text(encoding="utf-8"))
        z = rnd.get("zones") or {}
        check("GR-11d", f"cap 5 exactly fits parent + 4 quadrants: {len(b.posts('/build/zone'))} POSTs, ops={z.get('ops')}, failed={z.get('failed')}, truncated={z.get('truncated')}, exit {p.returncode} (want 6: rectangle failed)",
              len(b.posts("/build/zone")) == 5 and z.get("ops") == 5 and z.get("failed") == 1 and z.get("truncated") is False and p.returncode == 6)


def ap04_uncertain_chunk_plain_rerun_refused_and_explicit_replay(root):
    """t6 / F-1: after a build chunk ended outcome_uncertain, a plain rerun of autopilot
    --apply must be refused with exit 4 and ZERO new HTTP requests; only the explicit
    --allow-uncertain-replay escape hatch may replay (and flags it in status/events)."""
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        b.route(("POST", "/build/road/connect"), (503, {"error": "simulation thread did not respond within 10s; the operation may still be applied"}), (200, {"built": True, "segments": []}))
        wd = tmpdir(root, "ap04")
        q = write_json(wd / "queue.json", [{"id": "q1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        args = ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--apply", "--max-rounds", "1", "--grow-every", "2", "--tiles-every", "0", "--checkpoint-every", "0", "--chunk", "5", "--json"]
        p = run_tool("autopilot.py", args)
        st = read_status(wd)
        posts1 = [(r["method"], r["path"]) for r in b.posts()]
        pos1 = (wd / "queue.pos").read_text(encoding="utf-8").strip() if (wd / "queue.pos").exists() else None
        check("AP-04a", f"first run: 503 on the only build step -> exit {p.returncode} (want 4), state blocked, blocked.kind outcome_uncertain, 1 POST, queue.pos stays '{pos1}'",
              p.returncode == 4 and st["state"] == "blocked" and st["blocked"]["kind"] == "outcome_uncertain" and posts1 == [("POST", "/build/road/connect")] and pos1 == "0")
        evs1 = read_events(wd)
        n_req = len(b.requests)
        p2 = run_tool("autopilot.py", args)
        st2 = read_status(wd)
        posts2 = [(r["method"], r["path"]) for r in b.posts()]
        new_reqs = b.requests[n_req:]
        pos2 = (wd / "queue.pos").read_text(encoding="utf-8").strip() if (wd / "queue.pos").exists() else None
        gate2 = (st2.get("tool_specific") or {}).get("uncertain_gate") or {}
        new_evs = read_events(wd)[len(evs1):]
        check("AP-04b", f"plain rerun after outcome_uncertain is refused: exit {p2.returncode} (want 4), state {st2.get('state')}, blocked.kind {(st2.get('blocked') or {}).get('kind')}, ZERO new HTTP requests (saw {len(new_reqs)}), total POST still {len(posts2)}, queue.pos '{pos2}'",
              p2.returncode == 4 and st2["state"] == "blocked" and (st2.get("blocked") or {}).get("kind") == "outcome_uncertain" and len(new_reqs) == 0 and len(posts2) == 1 and pos2 == "0")
        check("AP-04c", f"refusal recorded: uncertain_gate.refused={gate2.get('refused')} replay_allowed={gate2.get('replay_allowed')} pending.kind={(gate2.get('pending') or {}).get('kind')}; no chunk ran (last_chunk={st2['tool_specific'].get('last_chunk')}, chunks_done={st2['tool_specific'].get('chunks_done')}); message names --allow-uncertain-replay; events autopilot.uncertain_refused + run.end",
              gate2.get("refused") is True and gate2.get("replay_allowed") is False and (gate2.get("pending") or {}).get("kind") == "outcome_uncertain"
              and st2["tool_specific"].get("last_chunk") is None and st2["tool_specific"].get("chunks_done") == 0
              and "--allow-uncertain-replay" in st2.get("message", "") and "No request was sent" in st2.get("message", "")
              and any(e["event"] == "autopilot.uncertain_refused" for e in new_evs) and not any(e["event"] == "autopilot.build.result" for e in new_evs))
        # explicit escape hatch
        evs_before3 = read_events(wd)
        p3 = run_tool("autopilot.py", args + ["--allow-uncertain-replay"])
        st3 = read_status(wd)
        posts3 = b.posts()
        pos3 = (wd / "queue.pos").read_text(encoding="utf-8").strip() if (wd / "queue.pos").exists() else None
        gate3 = (st3.get("tool_specific") or {}).get("uncertain_gate") or {}
        new_evs3 = read_events(wd)[len(evs_before3):]
        check("AP-04d", f"explicit --allow-uncertain-replay replays deliberately: exit {p3.returncode} (want 0), POST total {len(posts3)} (was 1), queue.pos '{pos3}', state {st3.get('state')}; last_chunk.replayed_uncertain={(st3['tool_specific'].get('last_chunk') or {}).get('replayed_uncertain')}",
              p3.returncode == 0 and len(posts3) == 2 and posts3[1]["params"].get("x1") == "0" and posts3[1]["params"].get("x2") == "100" and pos3 == "1" and st3["state"] == "done"
              and (st3["tool_specific"].get("last_chunk") or {}).get("replayed_uncertain") is True)
        check("AP-04e", f"replay is flagged: gate replay_allowed={gate3.get('replay_allowed')} replayed={gate3.get('replayed')} refused={gate3.get('refused')}; events uncertain_replay_allowed + uncertain_replay + build.result(replayed_uncertain=true, message [REPLAY ...])",
              gate3.get("replay_allowed") is True and gate3.get("replayed") is True and gate3.get("refused") is False
              and any(e["event"] == "autopilot.uncertain_replay_allowed" for e in new_evs3)
              and any(e["event"] == "autopilot.uncertain_replay" and e.get("start_pos") == 0 for e in new_evs3)
              and any(e["event"] == "autopilot.build.result" and e.get("replayed_uncertain") is True and "[REPLAY --allow-uncertain-replay]" in (e.get("message") or "") for e in new_evs3))
        # after the successful replay the uncertain state is resolved: a plain rerun is no longer refused (and sends nothing new)
        p4 = run_tool("autopilot.py", args)
        st4 = read_status(wd)
        check("AP-04f", f"after successful replay the pending state is cleared: plain rerun exit {p4.returncode}, state {st4.get('state')}, no new POST ({len(b.posts())}), queue.pos '{(wd/'queue.pos').read_text(encoding='utf-8').strip()}', uncertain_gate absent",
              p4.returncode == 0 and st4["state"] == "done" and len(b.posts()) == 2 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "1" and (st4.get("tool_specific") or {}).get("uncertain_gate") is None)


def ap05_unreadable_and_inflight_build_status_fail_closed(root):
    """t6 / F-1 fail-closed companions: an unreadable build/status.json or one that shows a
    write was interrupted in flight must also refuse plain --apply with zero requests, and
    only --allow-uncertain-replay may proceed."""
    with FakeBridge() as b:
        install_grow(b, permits=0, notif_counts={}, fu=50000)
        b.route(("POST", "/build/road/connect"), lambda rec: (200, {"built": True, "segments": []}))
        wd = tmpdir(root, "ap05")
        q = write_json(wd / "queue.json", [{"id": "q1", "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 100, "z2": 0}}])
        (wd / "build").mkdir(parents=True, exist_ok=True)
        args = ["--bridge-url", b.url, "--workdir", wd, "--queue", q, "--apply", "--max-rounds", "1", "--grow-every", "2", "--tiles-every", "0", "--checkpoint-every", "0", "--chunk", "5", "--json"]
        (wd / "build" / "status.json").write_text("{not json", encoding="utf-8")
        p = run_tool("autopilot.py", args)
        st = read_status(wd)
        gate = (st.get("tool_specific") or {}).get("uncertain_gate") or {}
        check("AP-05a", f"unreadable build/status.json fails closed: exit {p.returncode} (want 4), zero requests, blocked.kind {(st.get('blocked') or {}).get('kind')}, gate.pending.kind={(gate.get('pending') or {}).get('kind')}",
              p.returncode == 4 and len(b.requests) == 0 and (st.get("blocked") or {}).get("kind") == "outcome_uncertain" and gate.get("refused") is True and (gate.get("pending") or {}).get("kind") == "unreadable_build_status" and not (wd / "queue.pos").exists())
        write_json(wd / "build" / "status.json", {
            "schema": "cs2-helpers/status-v1", "tool": "runsteps", "run_id": "dead-run", "state": "running",
            "cursor": {"next_index": 0, "in_flight_index": 0, "in_flight_step_id": "q1", "parent_split_of": None},
            "blocked": None, "queue": {"file": "chunk@round-1", "sha256": "0" * 64, "total": 1, "start_pos": 0},
            "last_result": {"outcome": "running", "index": 0, "step_id": "q1"}, "counts": {"complete": 0, "exists": 0, "skipped": 0, "failed": 0, "unverified": 0},
        })
        p2 = run_tool("autopilot.py", args)
        st2 = read_status(wd)
        gate2 = (st2.get("tool_specific") or {}).get("uncertain_gate") or {}
        check("AP-05b", f"crafted build/status.json state=running in_flight_index=0 fails closed: exit {p2.returncode} (want 4), zero requests, gate.pending.kind={(gate2.get('pending') or {}).get('kind')}",
              p2.returncode == 4 and len(b.requests) == 0 and (st2.get("blocked") or {}).get("kind") == "outcome_uncertain" and gate2.get("refused") is True and (gate2.get("pending") or {}).get("kind") == "interrupted_in_flight")
        # documented dry-run behaviour with a pending uncertain build state: never refuses, never replays, warns only
        crafted = (wd / "build" / "status.json").read_bytes()
        args_dry = [a for a in args if a != "--apply"]
        pd = run_tool("autopilot.py", args_dry)
        std = read_status(wd)
        gated = (std.get("tool_specific") or {}).get("uncertain_gate") or {}
        warn_codes = [w.get("code") for w in (std.get("tool_specific") or {}).get("warnings", [])]
        check("AP-05d", f"dry-run with pending uncertain build state: exit {pd.returncode} (want 0), state {std.get('state')}, gate refused={gated.get('refused')} replay_allowed={gated.get('replay_allowed')} replayed={gated.get('replayed')} pending.kind={(gated.get('pending') or {}).get('kind')}, warning uncertain_build_pending + event autopilot.uncertain_pending, zero POST, build/status.json untouched",
              pd.returncode == 0 and std.get("state") == "done" and gated.get("refused") is False and gated.get("replay_allowed") is False and gated.get("replayed") is False
              and (gated.get("pending") or {}).get("kind") == "interrupted_in_flight" and "uncertain_build_pending" in warn_codes and len(b.posts()) == 0
              and any(e["event"] == "autopilot.uncertain_pending" for e in read_events(wd)) and (wd / "build" / "status.json").read_bytes() == crafted and not (wd / "queue.pos").exists())
        p3 = run_tool("autopilot.py", args + ["--allow-uncertain-replay"])
        st3 = read_status(wd)
        gate3 = (st3.get("tool_specific") or {}).get("uncertain_gate") or {}
        check("AP-05c", f"explicit --allow-uncertain-replay proceeds after interrupted-in-flight state: exit {p3.returncode}, one POST, queue.pos '{(wd/'queue.pos').read_text(encoding='utf-8').strip()}', gate replayed={gate3.get('replayed')}, event autopilot.uncertain_replay present",
              p3.returncode == 0 and len(b.posts()) == 1 and (wd / "queue.pos").read_text(encoding="utf-8").strip() == "1" and gate3.get("replayed") is True
              and any(e["event"] == "autopilot.uncertain_replay" and e.get("kind") == "interrupted_in_flight" for e in read_events(wd)))


EXTRA_SCENARIOS = [
    ("RS-14", rs14_split_cash_precheck_read_failure_resume),
    ("SS-01", ss01_sim_success_and_summary),
    ("SS-02", ss02_cash_floor_cancels_exit5),
    ("SS-03", ss03_popup_blocks_and_cancels),
    ("SS-04", ss04_timeout_cancels),
    ("SS-05", ss05_stop_file_during_poll),
    ("SS-06", ss06_uncertain_start),
    ("SS-07", ss07_usage_errors_zero_requests),
    ("MS-01", ms01_mapscan_readonly_outputs),
    ("DS-01", ds01_district_offline_then_runsteps_dry_and_apply),
    ("GR-01", gr01_dry_run_default_zero_posts),
    ("GR-02", gr02_dry_run_gate_reports_would_pause),
    ("GR-03", gr03_apply_reserve_gate_blocks_all_writes),
    ("GR-04", gr04_apply_popup_dismiss_once_then_blocked),
    ("GR-05", gr05_apply_import_gate_blocks_discretionary_growth),
    ("GR-06", gr06_apply_only_zones_free_cells),
    ("GR-07", gr07_apply_light_mode_tiles),
    ("GR-08", gr08_apply_uncertain_zone_blocks_without_retry),
    ("GR-09", gr09_cli_validation_probes),
    ("GR-10", gr10_zone_max_fields_zero_unlimited),
    ("GR-11", gr11_zone_max_ops_hard_cap_in_recursion),
    ("AP-01", ap01_dry_run_default_no_side_effects),
    ("AP-02", ap02_apply_runs_chunks_and_advances_cursor),
    ("AP-03", ap03_validation_and_add_subcommand),
    ("AP-04", ap04_uncertain_chunk_plain_rerun_refused_and_explicit_replay),
    ("AP-05", ap05_unreadable_and_inflight_build_status_fail_closed),
]


def run_extra_scenarios(root, args):
    for sid, fn in EXTRA_SCENARIOS:
        if args.only and not sid.startswith(args.only):
            continue
        print(f"\n=== {sid} {fn.__name__} ===", flush=True)
        try:
            fn(tmpdir(root, sid))
        except Exception:
            check(f"{sid}-exception", "scenario raised: " + traceback.format_exc()[-900:], False)


if __name__ == "__main__":
    sys.exit(main())
