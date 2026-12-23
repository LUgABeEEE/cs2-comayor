#!/usr/bin/env python3
"""Independent end-to-end verification of the read-only live-save doctor (t13).

Like evidence/verify_helpers_e2e.py, this script does NOT import helpers/tests or any
cs2_helpers code. It starts its own scripted loopback fake bridge per case, launches
helpers/doctor.py (or helper/diagnose.py) as a real subprocess with --bridge-url pointing
at that ephemeral fake, and inspects exit codes, HTTP traffic, JSON reports and the files
that appear on disk. Nothing here contacts 127.0.0.1:8642 or any non-loopback address.

Usage: python -B evidence/verify_doctor_e2e.py [--only PREFIX]
Exit 0 = every check passed.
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
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HELPERS = ROOT / "helpers"
RESULTS = []
OBS = []

DIAG_ENDPOINTS = ("/city/utility-topology", "/city/service-diagnostics", "/city/industry-diagnostics", "/city/freight-diagnostics")


def check(cid, detail, cond):
    RESULTS.append((cid, bool(cond), str(detail)))
    print(f"[{'PASS' if cond else 'FAIL'}] {cid}: {detail}", flush=True)
    return bool(cond)


def observe(oid, text):
    OBS.append((oid, text))
    print(f"[OBS ] {oid}: {text}", flush=True)


# =========================================================================== tiny scripted fake bridge


class Seq:
    def __init__(self, *items):
        self.items = list(items)


class FakeBridge:
    def __init__(self):
        self.lock = threading.RLock()
        self.requests = []
        self.routes = {}
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer._handle(self, "GET")

            def do_POST(self):
                outer._handle(self, "POST")

            def do_PUT(self):
                outer._handle(self, "PUT")

            def do_DELETE(self):
                outer._handle(self, "DELETE")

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
                spec = spec.items.pop(0) if len(spec.items) > 1 else spec.items[0]
                continue
            if callable(spec):
                spec = spec(rec)
                continue
            return spec

    def _handle(self, h, method):
        parsed = urlsplit(h.path)
        rec = {"method": method, "path": parsed.path, "params": dict(parse_qsl(parsed.query, keep_blank_values=True)), "raw_query": parsed.query}
        with self.lock:
            self.requests.append(rec)
            spec = self.routes.get((method, parsed.path))
            if spec is None:
                spec = self.routes.get(("*", parsed.path))
            if spec is None:
                spec = (404, {"error": f"unknown endpoint: {parsed.path}"})
            try:
                action = self._resolve(spec, rec)
            except Exception:
                action = (500, {"error": "fake route raised: " + traceback.format_exc()[-200:]})
        status, payload = action
        raw = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        h.send_response(int(status))
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        try:
            h.wfile.write(raw)
            h.wfile.flush()
        except OSError:
            pass

    def methods(self):
        with self.lock:
            return [r["method"] for r in self.requests]

    def paths(self):
        with self.lock:
            return [r["path"] for r in self.requests]


# =========================================================================== healthy fixture bodies (own values)


def state_body(paused=True, frame=1000, city="Verifyville", speed=None):
    sp = (0.0 if paused else 4.0) if speed is None else speed
    return {"gameMode": "Game", "isLoading": False, "cityLoaded": True, "cityName": city,
            "simulation": {"paused": paused, "selectedSpeed": sp, "effectiveSpeed": sp, "frameIndex": frame, "gameDateTime": "2029-05-01 12:00", "forcedPause": None}}


def overview_body(money=3000000):
    return {"cityName": "Verifyville", "population": 11321, "populationWithMoveIn": 11350, "averageHappiness": 76.5, "averageHealth": 82.0,
            "money": money, "xp": 1, "gameYear": 2029, "gameDateTime": "2029-05-01 12:00", "simulationPaused": True, "simulationSpeed": 0.0}


def services_body(fc=100000, fu=50000, sc=100000, su=50000, prod=500000, cons=200000, fulfilled=200000, eimp=0, eexp=100000, battery=50, bcap=100):
    return {"electricity": {"production": prod, "consumption": cons, "fulfilledConsumption": fulfilled, "batteryCharge": battery, "batteryCapacity": bcap, "import": eimp, "export": eexp},
            "water": {"freshCapacity": fc, "freshConsumption": fu, "sewageCapacity": sc, "sewageConsumption": su, "freshImport": 0, "freshExport": 0, "sewageExport": 0},
            "garbage": {"accumulationRate": 1234}}


def demand_body(low=100, medium=40, high=0, com=55, ind=12, off=7):
    return {"residential": {"buildingDemand": {"lowDensity": low, "mediumDensity": medium, "highDensity": high}},
            "commercial": {"buildingDemand": com}, "industrial": {"buildingDemand": ind}, "office": {"buildingDemand": off},
            "storage": {"buildingDemand": 0}}


def labor_body(unemp=3.5):
    return {"employed": 1973, "unemploymentRate": unemp, "homelessCitizens": 0, "jobs": {"total": 2043, "free": 36}}


def budget_body(income=1454009, expenses=-1197437, balance=256572, lines=None):
    exp = {"LoanInterest": 0, "ImportPoliceService": 0, "ImportFireEngineService": 0, "ImportAmbulanceService": 0, "ImportHearseService": 0,
           "ImportGarbageService": 0, "ImportElectricity": 0, "ImportWater": 0, "ServiceUpkeep": 1197437, "MapTileUpkeep": 0}
    if lines:
        exp.update(lines)
    return {"totalIncome": income, "totalExpenses": expenses, "totalTaxIncome": 1162117, "balance": balance, "moneyDelta": 10690, "expenses": exp}


def loan_body(amount=0):
    return {"currentLoan": {"amount": amount, "dailyInterestRate": 0.0 if amount == 0 else 0.001, "dailyPayment": 0 if amount == 0 else 10}, "creditworthiness": 100000}


def service_budgets_body(efficiencies=(98, 95, 97, 100)):
    names = ("Post Service", "Healthcare", "Police Service", "Electricity Service")
    return {"services": [{"name": n, "budgetPercent": 100, "efficiencyPercent": e, "estimatedUpkeep": 50000, "buildings": 0} for n, e in zip(names, efficiencies)]}


def notifications_body(counts=None, total=None, returned=None, items=None):
    counts = {"Leveling Building": 4} if counts is None else counts
    if items is None:
        items = []
        for ntype, cnt in counts.items():
            for _ in range(min(int(cnt), 60)):
                items.append({"type": ntype, "priority": 10, "location": {"x": 1.0, "y": 2.0, "z": 3.0}, "target": {"index": 4242, "version": 1, "prefab": "SomeBuilding01"}})
    return {"total": int(sum(counts.values())) if total is None else int(total), "returned": len(items) if returned is None else int(returned),
            "countsByType": dict(counts), "notifications": items}


def zoning_body(zoned=1000, empty=100, occupied=900, zonable=28805):
    return {"zonableCells": zonable, "zonedCells": zoned, "byZone": {"Mixed Zone": {"cells": zoned, "occupied": occupied, "empty": empty}}}


def buildings_body(total=10, returned=None):
    returned = total if returned is None else returned
    items = [{"entity": {"index": i + 1, "version": 1}, "prefab": "HouseA" if i % 2 == 0 else "ShopB", "position": {"x": 1.0, "y": 2.0, "z": 3.0}} for i in range(int(returned))]
    return {"totalMatches": int(total), "returned": len(items), "buildings": items}


def traffic_body(flow=78, lanes=3):
    return {"cityTrafficFlowPercent": flow, "cityTrafficVolume": 57, "cityRoadsAveraged": 333, "roadsInArea": 667, "roadsWithTraffic": 621,
            "congestedRoads": {"below50Percent": 2, "below25Percent": 0}, "bottlenecks": {"count": 2, "lanes": lanes, "items": []},
            "worstRoads": [{"prefab": "Arterial", "flowPercent": 55.0, "worstPeriodFlowPercent": 40.0, "volume": 100.0}]}


def production_body(deficits=None, surpluses=None):
    return {"count": 2, "topDeficits": deficits or [], "topSurpluses": surpluses or [{"resource": "Timber", "balance": 4391443}],
            "resources": [{"resource": "Timber", "production": 4874844, "consumption": 483401, "balance": 4391443}]}


def specialized_body(areas=None):
    return {"existingAreas": areas or []}


def transit_lines_body(lines=None, total=None, returned=None):
    if lines is None:
        lines = [
            {"entity": {"index": 11, "version": 1}, "name": "Line 1", "type": "bus", "stops": 8, "vehicles": 3, "passengersOnBoard": 60, "usage": 0.42, "lengthMeters": 8000.0},
            {"entity": {"index": 12, "version": 1}, "name": "Cargo 1", "type": "cargo", "stops": 2, "vehicles": 2, "passengersOnBoard": 340000, "usage": 0.68, "lengthMeters": 5000.0},
        ]
    return {"totalMatches": len(lines) if total is None else int(total), "returned": len(lines) if returned is None else int(returned), "lines": lines}


HEALTHY = {
    "/city/overview": "overview", "/city/services": "services", "/city/demand": "demand", "/city/labor": "labor", "/city/budget": "budget",
    "/city/loan": "loan", "/city/service-budgets": "service_budgets", "/city/notifications": "notifications", "/city/zoning": "zoning",
    "/city/buildings": "buildings", "/city/traffic": "traffic", "/city/production": "production", "/build/specialized-area/list": "specialized", "/transit/lines": "transit",
}


def install_fixture(b, **over):
    """Install a fully healthy GET dataset; overrides replace route bodies. A value of None
    registers a 404 unknown-endpoint answer (missing). state_seq overrides /state as a Seq."""
    b.route(("GET", "/ping"), (200, {"ok": True, "mod": "CS2MCP", "version": "0.9.0-verify-fake", "gameMode": "Game", "isLoading": False}))
    state_seq = over.pop("state_seq", None)
    if state_seq:
        b.route(("GET", "/state"), *[(200, x) for x in state_seq])
    else:
        b.route(("GET", "/state"), (200, state_body()))
    defaults = {
        "overview": overview_body(), "services": services_body(), "demand": demand_body(), "labor": labor_body(), "budget": budget_body(), "loan": loan_body(),
        "service_budgets": service_budgets_body(), "notifications": notifications_body(), "zoning": zoning_body(), "buildings": buildings_body(),
        "traffic": traffic_body(), "production": production_body(), "specialized": specialized_body(), "transit": transit_lines_body(),
    }
    defaults.update(over)
    for path, key in HEALTHY.items():
        body = defaults.get(key)
        if body is None:
            b.route(("GET", path), (404, {"error": f"unknown endpoint: {path}"}))
        elif isinstance(body, tuple):
            b.route(("GET", path), body)
        else:
            b.route(("GET", path), (200, body))
    # t11 optional probe endpoints default to 404 (not deployed on the fake)
    diag = over.get("_diag", None)
    for path in DIAG_ENDPOINTS:
        spec = (diag or {}).get(path)
        if spec is None:
            b.route(("GET", path), (404, {"error": f"unknown endpoint: {path}"}))
        elif spec == "500":
            b.route(("GET", path), (500, {"error": "fake diagnostics failure"}))
        else:
            b.route(("GET", path), (200, spec))
    b.route(("GET", "/zones"), (200, {"zones": []}))
    b.route(("GET", "/prefabs"), (200, {"prefabs": []}))
    b.route(("GET", "/prefabs/info"), (404, {"error": "unknown prefab"}))
    return b


def run_doctor(tool_args, *, tool="doctor.py", directory=None, extra_env=None, timeout=90):
    env = os.environ.copy()
    for key in ("CS2MCP_TOKEN", "CS2_BRIDGE_URL", "CS2_HELPER_WORKDIR"):
        env.pop(key, None)
    for key in list(env):
        if key.startswith("NO_COLOR"):
            env.pop(key)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(HELPERS) + os.pathsep + env.get("PYTHONPATH", "")
    if extra_env:
        env.update({k: str(v) for k, v in extra_env.items()})
    if tool == "module":
        cmd = [sys.executable, "-B", "-m", "cs2_helpers.doctor", *map(str, tool_args)]
    else:
        cmd = [sys.executable, "-B", str(HELPERS / tool), *map(str, tool_args)]
    return subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def case(tmp, name, overrides=None, args=(), tool="doctor.py"):
    """Fresh bridge + fixture + fresh workdir; returns dict with result/report/status/requests/files."""
    root = Path(tmp) / name
    wd = root / "wd"
    overrides = dict(overrides or {})
    diag = overrides.pop("_diag", None)
    with FakeBridge() as b:
        over = dict(overrides)
        over["_diag"] = diag
        install_fixture(b, **over)
        cp = run_doctor(["--bridge-url", b.url, "--workdir", wd, "--no-fsync", *args], tool=tool)
        requests = list(b.requests)
    report = None
    if (wd / "diagnose.json").exists():
        report = json.loads((wd / "diagnose.json").read_text(encoding="utf-8"))
    status = json.loads((wd / "status.json").read_text(encoding="utf-8")) if (wd / "status.json").exists() else None
    files = sorted(str(p.relative_to(root)).replace("\\", "/") for p in root.rglob("*") if p.is_file()) if root.exists() else []
    return {"root": root, "wd": wd, "cp": cp, "report": report, "status": status, "requests": requests, "files": files}


def chk(report, cid):
    for c in (report or {}).get("checks", []):
        if c.get("id") == cid:
            return c
    return {}


def assert_zero_post(cid, c):
    reqs = c["requests"]
    bad = [r for r in reqs if r["method"] != "GET"]
    mut = [r for r in reqs if r["path"].startswith(("/sim/", "/game/", "/ui/")) or r["path"] in ("/build/zone", "/build/road", "/build/road/connect", "/build/place", "/build/demolish", "/build/toggle", "/city/tiles/buy", "/build/grid")]
    check(cid, f"zero POST/non-GET requests and no mutating route contacted: {len(reqs)} requests, methods={sorted(set(r['method'] for r in reqs))}, bad={bad[:2]}, mutating={mut[:2]}", not bad and not mut and len(reqs) > 0)


# =========================================================================== cases


def d01_healthy_all_green_schema_files(tmp):
    c = case(tmp, "d01", args=("--json",))
    cp, rep, st = c["cp"], c["report"], c["status"]
    check("D-01a", f"healthy fixture: exit {cp.returncode} (want 0), pure JSON stdout == diagnose.json, schema/tool/mode/read_only correct",
          cp.returncode == 0 and rep is not None and json.loads(cp.stdout) == rep and rep.get("schema") == "cs2-helpers/diagnose-v1" and rep.get("tool") == "doctor" and rep.get("mode") == "read-only" and rep.get("read_only") is True)
    check("D-01b", f"overall green; summary {rep.get('summary')}; 29 unique checks all green with required fields and non-empty evidence",
          rep.get("overall") == "green" and rep.get("summary") == {"red": 0, "yellow": 0, "green": 29, "gray": 0} and len(rep.get("checks", [])) == 29
          and len({x["id"] for x in rep["checks"]}) == 29
          and all(x.get("status") == "green" and all(k in x for k in ("id", "domain", "title", "status", "value", "unit", "thresholds", "summary", "evidence", "coverage", "notes")) and isinstance(x.get("evidence"), dict) and x["evidence"] for x in rep["checks"]))
    ids = {x["id"] for x in rep.get("checks", [])}
    expected_ids = {"consistency", "finance.cash", "finance.monthly_balance", "finance.loan_interest", "finance.import_fees", "utilities.water", "utilities.power",
                    "alerts.electricity", "alerts.water", "alerts.sewage", "alerts.healthcare", "alerts.deathcare", "alerts.police", "alerts.fire", "alerts.garbage",
                    "alerts.no_road", "alerts.abandoned", "alerts.industry_inputs", "alerts.traffic", "service_budgets.efficiency", "labor.unemployment", "demand.building",
                    "zoning.vacancy", "city.buildings", "traffic.flow", "traffic.bottlenecks", "industry.city_balance", "industry.extraction_data", "transit.waste"}
    check("D-01c", "all 29 expected check ids present across domains: " + ", ".join(sorted({x["domain"] for x in rep.get("checks", [])})), ids == expected_ids)
    check("D-01d", "representative values/thresholds: cash 3000000 vs 250000/0; water 50.0 vs 80/95; power 500000; efficiency 95; unemployment 3.5; demand 100; vacancy 10.0; transit waste 0",
          chk(rep, "finance.cash").get("value") == 3000000 and chk(rep, "finance.cash").get("thresholds") == {"yellow": 250000.0, "red": 0}
          and chk(rep, "utilities.water").get("value") == 50.0 and chk(rep, "utilities.water").get("thresholds") == {"yellow": 80.0, "red": 95.0}
          and chk(rep, "utilities.power").get("value") == 500000 and chk(rep, "service_budgets.efficiency").get("value") == 95.0
          and chk(rep, "labor.unemployment").get("value") == 3.5 and chk(rep, "demand.building").get("value") == 100
          and chk(rep, "zoning.vacancy").get("value") == 10.0 and chk(rep, "transit.waste").get("value") == 0)
    snap = rep.get("snapshot", {})
    check("D-01e", "snapshot stable with zero drift and framesElapsed 0; warnings empty; data_truncated false",
          snap.get("stable") is True and snap.get("drift") == {"framesElapsed": 0, "speedChanged": False, "cityChanged": False} and rep.get("warnings") == [] and rep.get("data_truncated") is False and rep.get("truncation") == [])
    diag = rep.get("diagnostics", {})
    det = diag.get("endpoints", {})
    check("D-01f", f"t11 probes default missing degrade gracefully: probed={diag.get('probed')}, statuses={ {k: v.get('status') for k,v in det.items()} }, missing={len(diag.get('missing', []))}; overall stays green",
          diag.get("probed") is True and set(det) == {"utility_topology", "service_diagnostics", "industry_diagnostics", "freight_diagnostics"}
          and all(v.get("status") == "missing" and v.get("method") == "GET" and v.get("http_status") == 404 for v in det.values())
          and diag.get("missing") == list(DIAG_ENDPOINTS) and diag.get("available") == [] and rep.get("overall") == "green")
    used = rep.get("endpointsUsed", [])
    used_paths = {e["path"] for e in used}
    check("D-01g", f"endpointsUsed all GET/ok, includes core + optional + 4 missing probes (404 recorded ok=false); {len(used)} calls",
          bool(used) and all(e["method"] == "GET" and e["path"].startswith("/") for e in used)
          and {"/ping", "/state", "/city/overview", "/city/services", "/city/budget", "/city/notifications", "/city/service-budgets", "/city/buildings", "/city/zoning", "/city/traffic", "/city/production", "/build/specialized-area/list", "/transit/lines", *DIAG_ENDPOINTS} <= used_paths
          and all(e["ok"] is False and e["status"] == 404 for e in used if e["path"] in DIAG_ENDPOINTS))
    assert_zero_post("D-01h", c)
    expected_files = ["wd/diagnose.json", "wd/events.jsonl", "wd/run.log", "wd/status.json"]
    check("D-01i", f"only the 4 documented files appear under the workdir root (and nothing else): {c['files']}", c["files"] == expected_files)
    check("D-01j", "status.json: tool doctor, state done, tool_specific.overall green, exit_reason None, gate not triggered; stdout report has no gate",
          st is not None and st.get("tool") == "doctor" and st.get("state") == "done" and st.get("tool_specific", {}).get("overall") == "green"
          and st.get("tool_specific", {}).get("exit_reason") is None and st.get("tool_specific", {}).get("gate", {}).get("triggered") is False and rep.get("gate", {}).get("triggered") is False)
    evs = [json.loads(l) for l in (c["wd"] / "events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    names = [e.get("event") for e in evs]
    check("D-01k", "events.jsonl all valid JSON; run.start/preflight/doctor.snapshot/doctor.report/run.end present; run.log non-empty",
          all({"ts", "run_id", "tool", "event"} <= set(e) for e in evs) and all(x in names for x in ("run.start", "preflight", "doctor.snapshot", "doctor.report", "run.end")) and (c["wd"] / "run.log").stat().st_size > 0)
    # output file with --out outside the workdir, including automatic parent creation
    out_case_dir = Path(tmp) / "d01_out"
    with FakeBridge() as b:
        install_fixture(b)
        out = out_case_dir / "reports" / "nested" / "diag-out.json"
        cp2 = run_doctor(["--bridge-url", b.url, "--workdir", out_case_dir / "wd", "--no-fsync", "--json", "--out", out])
        reqs2 = list(b.requests)
    rep2 = json.loads((out_case_dir / "wd" / "diagnose.json").read_text(encoding="utf-8"))
    files2 = sorted(str(p.relative_to(out_case_dir)).replace("\\", "/") for p in out_case_dir.rglob("*") if p.is_file())
    check("D-01l", f"--out writes exactly one extra file (workdir 4 files + out): {files2}",
          cp2.returncode == 0 and out.exists() and json.loads(out.read_text(encoding="utf-8")) == rep2 and json.loads(cp2.stdout) == rep2
          and files2 == ["reports/nested/diag-out.json", "wd/diagnose.json", "wd/events.jsonl", "wd/run.log", "wd/status.json"]
          and rep2.get("outputs") == {"report": str(out_case_dir / "wd" / "diagnose.json"), "out": str(out)} and all(r["method"] == "GET" for r in reqs2))


def d02_skip_diagnostics_alias_and_human_output(tmp):
    c = case(tmp, "d02_skip", args=("--json", "--skip-diagnostics"))
    rep = c["report"]
    diag = rep.get("diagnostics", {})
    used_paths = {e["path"] for e in rep.get("endpointsUsed", [])}
    check("D-02a", f"--skip-diagnostics: exit {c['cp'].returncode}, overall green, diagnostics.probed=false/endpoints={{}}, none of the 4 probe paths requested, zero POST",
          c["cp"].returncode == 0 and rep.get("overall") == "green" and diag == {"probed": False, "endpoints": {}, "available": [], "missing": []} and not (set(DIAG_ENDPOINTS) & used_paths) and all(r["method"] == "GET" for r in c["requests"]) and not any(r["path"] in DIAG_ENDPOINTS for r in c["requests"]))
    # human table: plain when piped, colour when forced
    c2 = case(tmp, "d02_human_plain", args=("--color", "never"))
    out = c2["cp"].stdout
    check("D-02b", "human table (--color never): exit 0, OVERALL: GREEN, read-only notice, check ids & counts line, no ANSI escapes",
          c2["cp"].returncode == 0 and "OVERALL: GREEN" in out and "read-only" in out.lower() and "finance.cash" in out and "3000000" in out and "\x1b[" not in out)
    c3 = case(tmp, "d02_color", args=("--color", "always", "--checks", "finance"))
    check("D-02c", "--color always paints ANSI codes; --checks finance selects only finance checks (4 checks) and zero POST",
          c3["cp"].returncode == 0 and "\x1b[" in c3["cp"].stdout and len(c3["report"]["checks"]) == 4 and all(x["domain"] == "finance" for x in c3["report"]["checks"]) and all(r["method"] == "GET" for r in c3["requests"]))
    # alias script and module entry point
    c4 = case(tmp, "d02_alias", args=("--json", "--checks", "finance"), tool="diagnose.py")
    c5 = case(tmp, "d02_module", args=("--json", "--checks", "finance"), tool="module")
    check("D-02d", "alias diagnose.py and python -m cs2_helpers.doctor both exit 0 with the same report schema (finance only), zero POST",
          c4["cp"].returncode == 0 and c5["cp"].returncode == 0 and c4["report"]["schema"] == c5["report"]["schema"] == "cs2-helpers/diagnose-v1"
          and len(c4["report"]["checks"]) == len(c5["report"]["checks"]) == 4 and all(r["method"] == "GET" for r in c4["requests"] + c5["requests"]))


def d03_missing_truncated_degrade(tmp):
    over = {
        "services": None, "traffic": None,
        "buildings": buildings_body(total=3557, returned=500),
        "notifications": notifications_body({"Leveling Building": 260}, total=900, returned=500, items=[{"type": "Leveling Building", "target": {"index": 1, "version": 1}}]),
        "transit": transit_lines_body(total=700, returned=500),
        "_diag": {
            "/city/utility-topology": {"schema": "cs2-diag/utility-topology-v1", "summary": {"electricity": {"production": 1}}, "facilities": [{"entity": {"index": 1}}, {"entity": {"index": 2}}], "alerts": {"icons": []}, "carriers": {"truncated": False, "inventoryComplete": True, "explicit": [{"id": 1}, {"id": 2}], "excluded": {"notUtility": 3}}, "islands": [], "unrecognized": [], "coverage": {"mode": "summary"}, "warnings": []},
            "/city/industry-diagnostics": "500",
        },
    }
    c = case(tmp, "d03", over, args=("--json",))
    rep, cp = c["report"], c["cp"]
    check("D-03a", f"missing core /city/services and optional /city/traffic do not crash: exit {cp.returncode} (want 0), overall {rep.get('overall')} not green; utilities.water/power and traffic.flow/bottlenecks are gray (unavailable), never fake-green",
          cp.returncode == 0 and rep.get("overall") in ("yellow", "red") and chk(rep, "utilities.water").get("status") == "gray" and chk(rep, "utilities.power").get("status") == "gray"
          and chk(rep, "traffic.flow").get("status") == "gray" and chk(rep, "traffic.bottlenecks").get("status") == "gray"
          and chk(rep, "utilities.water").get("coverage") == "unavailable" and rep.get("summary", {}).get("gray", 0) >= 4)
    bld = chk(rep, "city.buildings")
    check("D-03b", f"truncated buildings (3557 total, 500 returned): city.buildings is yellow/partial, value 500, evidence data_truncated true; data_truncated=true and truncation lists /city/buildings",
          bld.get("status") == "yellow" and bld.get("coverage") == "partial" and bld.get("value") == 500 and bld.get("evidence", {}).get("totalMatches") == 3557 and bld.get("evidence", {}).get("returned") == 500 and bld.get("evidence", {}).get("data_truncated") is True
          and rep.get("data_truncated") is True and any(t.get("source") == "/city/buildings" and t.get("returned") == 500 and t.get("total") == 3557 and t.get("limit") == 500 for t in rep.get("truncation", [])))
    srcs = {t.get("source"): t for t in rep.get("truncation", [])}
    check("D-03c", f"notifications truncation recorded (returned 500 / total 900) and transit-lines truncation recorded (returned 500 / total 700): sources={sorted(srcs)}",
          "/city/notifications" in srcs and srcs["/city/notifications"].get("returned") == 500 and srcs["/city/notifications"].get("total") == 900 and srcs["/city/notifications"].get("limit") == 500
          and "/transit/lines" in srcs and srcs["/transit/lines"].get("returned") == 500 and srcs["/transit/lines"].get("total") == 700)
    warn_codes = {w.get("code") for w in rep.get("warnings", [])}
    check("D-03d", f"warnings name unavailable sources: {sorted(c for c in warn_codes if c.endswith('_unavailable'))} includes services_unavailable + traffic_unavailable",
          {"services_unavailable", "traffic_unavailable"} <= warn_codes)
    diag = rep.get("diagnostics", {})
    det = diag.get("endpoints", {})
    ut = det.get("utility_topology", {})
    check("D-03e", f"mixed t11 diagnostics probes: available={diag.get('available')}, missing={diag.get('missing')}, industry status={det.get('industry_diagnostics', {}).get('status')}; utility_topology schema/keys/extract recorded",
          diag.get("probed") is True and diag.get("available") == ["/city/utility-topology"] and diag.get("missing") == ["/city/service-diagnostics", "/city/freight-diagnostics"]
          and ut.get("status") == "available" and ut.get("schema") == "cs2-diag/utility-topology-v1" and "summary" in ut.get("keys", []) and ut.get("extract", {}).get("facilities_count") == 2 and ut.get("extract", {}).get("carriers", {}).get("explicit_count") == 2
          and det.get("industry_diagnostics", {}).get("status") == "unavailable" and det.get("industry_diagnostics", {}).get("http_status") == 500
          and det.get("service_diagnostics", {}).get("status") == "missing" and det.get("freight_diagnostics", {}).get("status") == "missing")
    check("D-03f", "diagnostics missing/unavailable does not change check statuses: alerts.electricity remains green and no check id mentions diagnostics; still zero POST; files confined to workdir",
          chk(rep, "alerts.electricity").get("status") == "green" and len(rep.get("checks", [])) == 29 and all(r["method"] == "GET" for r in c["requests"])
          and c["files"] == ["wd/diagnose.json", "wd/events.jsonl", "wd/run.log", "wd/status.json"])
    # probe never affects overall: a missing core endpoint alone with all other data healthy yields overall yellow (gray counts as not-green)
    c2 = case(tmp, "d03_gray_only", {"services": None, "traffic": None}, args=("--json",))
    rep2 = c2["report"]
    check("D-03g", f"gray is never promoted to green: with only unavailable utilities/traffic the overall is {rep2.get('overall')} (want yellow), summary {rep2.get('summary')}",
          c2["cp"].returncode == 0 and rep2.get("overall") == "yellow" and rep2.get("summary", {}).get("red") == 0 and rep2.get("summary", {}).get("gray") == 4)


def d04_thresholds(tmp):
    # ---- utilities water boundary levels (clean notifications)
    levels = [("79.9", dict(fu=79900), "green"), ("80.0", dict(fu=80000), "yellow"), ("94.9", dict(fu=94900), "yellow"), ("95.0", dict(fu=95000), "red")]
    ok = True
    seen = []
    for tag, kw, want in levels:
        cc = case(tmp, f"d04_water_{tag}", {"services": services_body(**kw)}, args=("--json", "--checks", "utilities"))
        got = chk(cc["report"], "utilities.water")
        seen.append((tag, got.get("status"), got.get("value")))
        ok = ok and cc["cp"].returncode == 0 and got.get("status") == want
    check("D-04a", f"water utilisation thresholds inclusive at 80/95: {seen} (expected green/yellow/yellow/red); only utilities checks (2) evaluated", ok and len(cc["report"]["checks"]) == 2)
    # sewage thresholds too (same check value = max(fresh, sewage)); 96% sewage -> red; 85% sewage -> yellow
    c_s1 = case(tmp, "d04_sewage_y", {"services": services_body(su=85000)}, args=("--json", "--checks", "utilities"))
    c_s2 = case(tmp, "d04_sewage_r", {"services": services_body(su=96000)}, args=("--json", "--checks", "utilities"))
    check("D-04b", "sewage utilisation 85% -> utilities.water yellow; 96% -> red",
          chk(c_s1["report"], "utilities.water").get("status") == "yellow" and chk(c_s1["report"], "utilities.water").get("value") == 85.0 and chk(c_s2["report"], "utilities.water").get("status") == "red")
    # severe water icon escalates red even with a low load; alert category itself only yellow for 2 icons
    c_sw = case(tmp, "d04_severe_water", {"notifications": notifications_body({"Not Enough Water": 2})}, args=("--json", "--checks", "utilities,alerts"))
    check("D-04c", "severe water alert icon (Not Enough Water x2) with 50% load -> utilities.water red, alerts.water yellow (2 icons < red 5)",
          chk(c_sw["report"], "utilities.water").get("status") == "red" and chk(c_sw["report"], "alerts.water").get("status") == "yellow")
    # power: non-severe alert icons between 1..10 -> yellow; >10 -> red; severe icon -> red; production<consumption -> red
    c_p1 = case(tmp, "d04_power_y", {"notifications": notifications_body({"Powerline Not Connected - Low": 6})}, args=("--json", "--checks", "utilities,alerts"))
    c_p2 = case(tmp, "d04_power_r1", {"notifications": notifications_body({"Powerline Not Connected - Low": 11})}, args=("--json", "--checks", "utilities,alerts"))
    c_p3 = case(tmp, "d04_power_r2", {"notifications": notifications_body({"NotEnoughElectricity": 1})}, args=("--json", "--checks", "utilities,alerts"))
    c_p4 = case(tmp, "d04_power_r3", {"services": services_body(prod=150000, cons=200000, fulfilled=200000)}, args=("--json", "--checks", "utilities"))
    check("D-04d", "power: 6 non-severe power icons -> utilities.power yellow/alerts.electricity red(cat>=5); 11 icons -> utilities.power red(>10); severe NotEnoughElectricity x1 -> utilities.power red/alerts.electricity yellow; production<consumption -> utilities.power red",
          chk(c_p1["report"], "utilities.power").get("status") == "yellow" and chk(c_p1["report"], "alerts.electricity").get("status") == "red"
          and chk(c_p2["report"], "utilities.power").get("status") == "red" and chk(c_p3["report"], "utilities.power").get("status") == "red" and chk(c_p3["report"], "alerts.electricity").get("status") == "yellow"
          and chk(c_p4["report"], "utilities.power").get("status") == "red")
    # ---- finance levels
    c_fy = case(tmp, "d04_fin_y", {"overview": overview_body(money=100000),
                                    "budget": budget_body(balance=50000, lines={"LoanInterest": 50000, "ImportPoliceService": 500})}, args=("--json", "--checks", "finance"))
    check("D-04e", "finance yellow: cash 100000<250000, balance 50000<5%*income(72700), LoanInterest 50000>0, import fees 500>0 all yellow",
          [chk(c_fy["report"], x).get("status") for x in ("finance.cash", "finance.monthly_balance", "finance.loan_interest", "finance.import_fees")] == ["yellow", "yellow", "yellow", "yellow"])
    c_fr = case(tmp, "d04_fin_r", {"overview": overview_body(money=-1),
                                    "budget": budget_body(balance=-500, lines={"LoanInterest": 100001, "ImportPoliceService": 100001})}, args=("--json", "--checks", "finance"))
    check("D-04f", "finance red: cash -1<0, balance -500<0, LoanInterest 100001>100000, import fees 100001>100000 all red",
          [chk(c_fr["report"], x).get("status") for x in ("finance.cash", "finance.monthly_balance", "finance.loan_interest", "finance.import_fees")] == ["red", "red", "red", "red"])
    c_fg = case(tmp, "d04_fin_g", {"overview": overview_body(money=250000)}, args=("--json", "--checks", "finance"))
    check("D-04g", "finance green boundary: cash exactly 250000 is green; zero interest/import/loan and positive balance green", all(chk(c_fg["report"], x).get("status") == "green" for x in ("finance.cash", "finance.monthly_balance", "finance.loan_interest", "finance.import_fees")))
    # ---- service efficiency / unemployment / demand / vacancy yellow + red bands
    c_band_y = case(tmp, "d04_band_y", {
        "service_budgets": service_budgets_body((98, 80, 97, 100)), "labor": labor_body(unemp=8.0), "demand": demand_body(low=5, medium=4, high=0, com=3, ind=2, off=1),
        "zoning": zoning_body(zoned=1000, empty=400, occupied=600)}, args=("--json", "--checks", "services,economy,city"))
    got_y = {x: chk(c_band_y["report"], x).get("status") for x in ("service_budgets.efficiency", "labor.unemployment", "demand.building", "zoning.vacancy")}
    check("D-04h", f"yellow band: efficiency 80 (<90,>=75), unemployment 8 (>5,<=10), max demand 5 (<=10,>0), vacancy 40% (>30,<=50) -> {got_y}", got_y == {"service_budgets.efficiency": "yellow", "labor.unemployment": "yellow", "demand.building": "yellow", "zoning.vacancy": "yellow"})
    c_band_r = case(tmp, "d04_band_r", {
        "service_budgets": service_budgets_body((98, 70, 97, 100)), "labor": labor_body(unemp=12.0), "demand": demand_body(low=0, medium=0, high=0, com=0, ind=0, off=0),
        "zoning": zoning_body(zoned=1000, empty=600, occupied=400)}, args=("--json", "--checks", "services,economy,city"))
    got_r = {x: chk(c_band_r["report"], x).get("status") for x in ("service_budgets.efficiency", "labor.unemployment", "demand.building", "zoning.vacancy")}
    check("D-04i", f"red band: efficiency 70 (<75), unemployment 12 (>10), max demand 0, vacancy 60% (>50) -> {got_r}", got_r == {"service_budgets.efficiency": "red", "labor.unemployment": "red", "demand.building": "red", "zoning.vacancy": "red"})
    # ---- traffic / industry / transit
    c_ty = case(tmp, "d04_traffic_y", {"traffic": traffic_body(flow=60, lanes=10)}, args=("--json", "--checks", "traffic"))
    got_ty = {x: chk(c_ty["report"], x).get("status") for x in ("traffic.flow", "traffic.bottlenecks")}
    check("D-04j", f"traffic yellow: flow 60 (<70,>=50) and bottleneck lanes 10 (>5,<=20) -> {got_ty}", got_ty == {"traffic.flow": "yellow", "traffic.bottlenecks": "yellow"})
    c_tr = case(tmp, "d04_traffic_r", {"traffic": traffic_body(flow=40, lanes=25)}, args=("--json", "--checks", "traffic"))
    got_tr = {x: chk(c_tr["report"], x).get("status") for x in ("traffic.flow", "traffic.bottlenecks")}
    check("D-04k", f"traffic red: flow 40 (<50) and bottleneck lanes 25 (>20) -> {got_tr}", got_tr == {"traffic.flow": "red", "traffic.bottlenecks": "red"})
    deficits1 = [{"resource": "Wood", "balance": -10}]
    deficits4 = [{"resource": r, "balance": -1} for r in ("Wood", "Grain", "Oil", "Ore")]
    c_iy = case(tmp, "d04_industry_y", {"production": production_body(deficits=deficits1), "specialized": specialized_body([{"totalExtracted": 0, "resourceAmount": 100, "renters": 2}])}, args=("--json", "--checks", "industry,alerts"))
    c_ir = case(tmp, "d04_industry_r", {"production": production_body(deficits=deficits4), "specialized": specialized_body([{"totalExtracted": 0, "resourceAmount": 0, "renters": 0}])}, args=("--json", "--checks", "industry,alerts"))
    check("D-04l", f"industry: 1 deficit -> industry.city_balance yellow ({chk(c_iy['report'], 'industry.city_balance').get('status')}); 4 deficits -> red ({chk(c_ir['report'], 'industry.city_balance').get('status')}); all-zero extraction data -> industry.extraction_data gray (never green) in both",
          chk(c_iy["report"], "industry.city_balance").get("status") == "yellow" and chk(c_ir["report"], "industry.city_balance").get("status") == "red"
          and chk(c_iy["report"], "industry.extraction_data").get("status") == "gray" and chk(c_ir["report"], "industry.extraction_data").get("status") == "gray")
    c_i_n = case(tmp, "d04_industry_noinput", {"notifications": notifications_body({"No Inputs": 21})}, args=("--json", "--checks", "industry,alerts"))
    check("D-04m", "industry red via No Inputs icons >20 even with zero production deficits; alerts.industry_inputs red at default threshold 21",
          chk(c_i_n["report"], "industry.city_balance").get("status") == "red" and chk(c_i_n["report"], "alerts.industry_inputs").get("status") == "red" and chk(c_i_n["report"], "industry.city_balance").get("value") == 0)
    low_lines = [{"entity": {"index": 1, "version": 1}, "name": "Waste 1", "type": "bus", "vehicles": 10, "usage": 0.001}, {"entity": {"index": 2, "version": 1}, "name": "Waste 2", "type": "tram", "vehicles": 6, "usage": 0.01}]
    cargo_low = {"entity": {"index": 3, "version": 1}, "name": "Cargo", "type": "cargo", "vehicles": 20, "usage": 0.0}
    c_t1 = case(tmp, "d04_transit_y", {"transit": transit_lines_body([low_lines[0], cargo_low])}, args=("--json", "--checks", "transit"))
    c_t2 = case(tmp, "d04_transit_r", {"transit": transit_lines_body([low_lines[0], low_lines[1], cargo_low])}, args=("--json", "--checks", "transit"))
    check("D-04n", f"transit.waste: 1 low-usage passenger line (vehicles>=5, usage<0.02; cargo ignored) -> yellow ({chk(c_t1['report'], 'transit.waste').get('status')}, value {chk(c_t1['report'], 'transit.waste').get('value')}); 2 -> red ({chk(c_t2['report'], 'transit.waste').get('status')}, value {chk(c_t2['report'], 'transit.waste').get('value')})",
          chk(c_t1["report"], "transit.waste").get("status") == "yellow" and chk(c_t1["report"], "transit.waste").get("value") == 1 and chk(c_t2["report"], "transit.waste").get("status") == "red" and chk(c_t2["report"], "transit.waste").get("value") == 2)
    # ---- alert categories yellow/red and --alert-red override
    c_a1 = case(tmp, "d04_alert_y", {"notifications": notifications_body({"Traffic Bottleneck Notification": 1, "Hearse Notification": 9, "Garbage Piling Up": 4})}, args=("--json", "--checks", "alerts"))
    c_a2 = case(tmp, "d04_alert_r", {"notifications": notifications_body({"Traffic Bottleneck Notification": 5, "Hearse Notification": 10, "Garbage Piling Up": 5})}, args=("--json", "--checks", "alerts"))
    check("D-04o", "alert categories: 1 traffic icon -> yellow, 9 hearse icons -> yellow (deathcare red at 10), 4 garbage -> yellow; at 5 traffic/garbage and 10 deathcare -> red",
          chk(c_a1["report"], "alerts.traffic").get("status") == "yellow" and chk(c_a1["report"], "alerts.deathcare").get("status") == "yellow" and chk(c_a1["report"], "alerts.garbage").get("status") == "yellow"
          and chk(c_a2["report"], "alerts.traffic").get("status") == "red" and chk(c_a2["report"], "alerts.deathcare").get("status") == "red" and chk(c_a2["report"], "alerts.garbage").get("status") == "red")
    c_ar = case(tmp, "d04_alert_override", {"notifications": notifications_body({"Traffic Bottleneck Notification": 2})}, args=("--json", "--checks", "alerts", "--alert-red", "2"))
    check("D-04p", "--alert-red 2 override: 2 traffic icons -> alerts.traffic red with thresholds red=2; other alert categories keep override too",
          chk(c_ar["report"], "alerts.traffic").get("status") == "red" and chk(c_ar["report"], "alerts.traffic").get("thresholds") == {"yellow": 1.0, "red": 2.0} and chk(c_ar["report"], "alerts.electricity").get("thresholds") == {"yellow": 1.0, "red": 2.0})
    # every threshold case above must still be read-only / files confined
    all_zero = all(r["method"] == "GET" for cc in (c_s1, c_s2, c_sw, c_p1, c_p2, c_p3, c_p4, c_fy, c_fr, c_fg, c_band_y, c_band_r, c_ty, c_tr, c_iy, c_ir, c_i_n, c_t1, c_t2, c_a1, c_a2, c_ar) for r in cc["requests"])
    all_files = all(cc["files"] == ["wd/diagnose.json", "wd/events.jsonl", "wd/run.log", "wd/status.json"] for cc in (c_s1, c_s2, c_sw, c_p1, c_p2, c_p3, c_p4, c_fy, c_fr, c_fg, c_band_y, c_band_r, c_ty, c_tr, c_iy, c_ir, c_i_n, c_t1, c_t2, c_a1, c_a2, c_ar))
    check("D-04q", "all 22 threshold sub-cases stayed strictly GET-only and wrote only the 4 documented files in each workdir", all_zero and all_files)


def d05_gates_drift_and_usage(tmp):
    # yellow-only data -> default exit 0, --fail-on red exit 0, --fail-on yellow exit 4
    over = {"services": services_body(fu=80000)}
    c0 = case(tmp, "d05_y_default", over, args=("--json",))
    cr = case(tmp, "d05_y_red", over, args=("--json", "--fail-on", "red"))
    cy = case(tmp, "d05_y_yellow", over, args=("--json", "--fail-on", "yellow"))
    check("D-05a", f"yellow-only case: default exit {c0['cp'].returncode} (0), --fail-on red exit {cr['cp'].returncode} (0), --fail-on yellow exit {cy['cp'].returncode} (4)",
          c0["cp"].returncode == 0 and c0["report"]["overall"] == "yellow" and cr["cp"].returncode == 0 and cy["cp"].returncode == 4)
    gate = cy["report"].get("gate", {})
    check("D-05b", "gate recorded in report/status: triggered=true, reason code fail_on_yellow, exit_code 4; status.tool_specific.exit_reason fail_on_yellow; report still written",
          gate.get("triggered") is True and gate.get("exit_code") == 4 and [x.get("code") for x in gate.get("reasons", [])] == ["fail_on_yellow"] and cy["status"].get("tool_specific", {}).get("exit_reason") == "fail_on_yellow" and (cy["wd"] / "diagnose.json").exists())
    # red case: --fail-on red -> 4 ; default -> 0
    red_over = {"overview": overview_body(money=-5)}
    c_rd = case(tmp, "d05_r_default", red_over, args=("--json",))
    c_rr = case(tmp, "d05_r_red", red_over, args=("--json", "--fail-on", "red"))
    check("D-05c", f"red case: default exit {c_rd['cp'].returncode} (0) with overall {c_rd['report'].get('overall')}=red; --fail-on red exit {c_rr['cp'].returncode} (4), gate reason fail_on_red",
          c_rd["cp"].returncode == 0 and c_rd["report"]["overall"] == "red" and c_rr["cp"].returncode == 4 and [x.get("code") for x in c_rr["report"].get("gate", {}).get("reasons", [])] == ["fail_on_red"])
    # running simulation / snapshot drift: default allowed (consistency yellow + snapshot_drift warning, exit 0); --strict-paused exit 4
    drift_over = {"state_seq": [state_body(paused=True, frame=1000), state_body(paused=True, frame=1050)]}
    c_d0 = case(tmp, "d05_drift_default", drift_over, args=("--json",))
    c_ds = case(tmp, "d05_drift_strict", drift_over, args=("--json", "--strict-paused"))
    rep = c_d0["report"]
    check("D-05d", f"snapshot drift (frames 1000->1050, paused both): default exit {c_d0['cp'].returncode} (0), snapshot.stable=false, consistency yellow, snapshot_drift warning; other 28 checks stay green",
          c_d0["cp"].returncode == 0 and rep["snapshot"]["stable"] is False and rep["snapshot"]["drift"]["framesElapsed"] == 50 and chk(rep, "consistency").get("status") == "yellow"
          and any(w.get("code") == "snapshot_drift" for w in rep.get("warnings", [])) and rep["summary"] == {"red": 0, "yellow": 1, "green": 28, "gray": 0})
    check("D-05e", f"--strict-paused on paused=true drifting snapshot -> exit {c_ds['cp'].returncode} (4), gate reason strict_paused, strict_paused_ok={c_ds['report'].get('gate', {}).get('strict_paused_ok')}, detail names snapshot not stable, report overall still {c_ds['report'].get('overall')}",
          c_ds["cp"].returncode == 4 and c_ds["report"]["snapshot"]["stable"] is False and c_ds["report"]["gate"].get("strict_paused_ok") is False
          and [x.get("code") for x in c_ds["report"].get("gate", {}).get("reasons", [])] == ["strict_paused"] and "snapshot not stable" in c_ds["report"]["gate"]["reasons"][0]["detail"])
    # t16 / t15 D-F1: paused=false at BOTH samples with zero frame movement stays snapshot.stable=true (default allowed),
    # but --strict-paused must now exit 4 because paused != true at start and end.
    zero_drift = {"state_seq": [state_body(paused=False, frame=1000), state_body(paused=False, frame=1000)]}
    c_run_default = case(tmp, "d05_running_stable_default", zero_drift, args=("--json",))
    c_run = case(tmp, "d05_running_stable_strict", zero_drift, args=("--json", "--strict-paused"))
    repd, repr_ = c_run_default["report"], c_run["report"]
    gate_r = repr_.get("gate", {})
    check("D-05f", f"t15 D-F1: paused=false + zero frame drift -> snapshot.stable=True; default exit {c_run_default['cp'].returncode} (0), overall {repd.get('overall')}, gate not triggered, strict_paused_ok=None; --strict-paused exit {c_run['cp'].returncode} (4), overall still {repr_.get('overall')}, gate strict_paused/triggered, strict_paused_ok={gate_r.get('strict_paused_ok')}, reasons name start AND end paused=False, report+status written",
          c_run_default["cp"].returncode == 0 and repd["snapshot"]["stable"] is True and repd["overall"] == "green" and repd["gate"]["triggered"] is False and repd["gate"]["strict_paused_ok"] is None and repd["gate"]["strict_paused_reasons"] == []
          and c_run["cp"].returncode == 4 and repr_["snapshot"]["stable"] is True and repr_["overall"] == "green"
          and gate_r.get("triggered") is True and gate_r.get("exit_code") == 4 and gate_r.get("strict_paused_ok") is False
          and [x["code"] for x in gate_r.get("reasons", [])] == ["strict_paused"]
          and "start /state paused=False (must be true)" in gate_r["reasons"][0]["detail"] and "end /state paused=False (must be true)" in gate_r["reasons"][0]["detail"]
          and "snapshot not stable" not in gate_r["reasons"][0]["detail"] and "passed" not in gate_r["reasons"][0]["detail"]
          and json.loads((c_run["wd"] / "status.json").read_text(encoding="utf-8"))["tool_specific"]["exit_reason"] == "strict_paused" and (c_run["wd"] / "diagnose.json").exists())
    # paused=true + stable + --strict-paused -> exit 0, gate passes
    c_ok = case(tmp, "d05_paused_stable_strict", {}, args=("--json", "--strict-paused"))
    ro = c_ok["report"]
    check("D-05j", f"paused=true + stable with --strict-paused -> exit {c_ok['cp'].returncode} (0), overall {ro.get('overall')}, stable={ro['snapshot']['stable']}, start.paused={ro['snapshot']['start'].get('paused')}, end.paused={ro['snapshot']['end'].get('paused')}, gate.triggered={ro.get('gate', {}).get('triggered')}, strict_paused_ok={ro.get('gate', {}).get('strict_paused_ok')}, reasons=[]",
          c_ok["cp"].returncode == 0 and ro["overall"] == "green" and ro["snapshot"]["stable"] is True and ro["snapshot"]["start"].get("paused") is True and ro["snapshot"]["end"].get("paused") is True
          and ro["gate"]["triggered"] is False and ro["gate"]["strict_paused_ok"] is True and ro["gate"]["reasons"] == [] and ro["gate"]["strict_paused_reasons"] == [])
    # mixed: paused at start but not at end (same frame; paused flag flip also changes speed -> not stable) -> exit 4, both end-paused and not-stable reasons
    c_mix = case(tmp, "d05_mixed_paused_strict", {"state_seq": [state_body(paused=True, frame=1000), state_body(paused=False, frame=1000)]}, args=("--json", "--strict-paused"))
    rm = c_mix["report"]
    gd = rm["gate"]["reasons"][0]["detail"] if rm.get("gate", {}).get("reasons") else ""
    check("D-05k", f"start paused=true / end paused=false (same frame) with --strict-paused -> exit {c_mix['cp'].returncode} (4), stable={rm['snapshot']['stable']}, strict_paused_ok={rm['gate'].get('strict_paused_ok')}, detail flags end paused=False and snapshot not stable (not start paused)",
          c_mix["cp"].returncode == 4 and rm["snapshot"]["stable"] is False and rm["gate"].get("strict_paused_ok") is False and "end /state paused=False (must be true)" in gd and "snapshot not stable" in gd and "start /state paused=" not in gd)

    # preflight failure: wrong mod -> exit 3, zero POST, no report
    with FakeBridge() as b:
        b.route(("GET", "/ping"), (200, {"ok": True, "mod": "NotCS2MCP", "version": "x"}))
        wd = Path(tmp) / "d05_badmod" / "wd"
        cp = run_doctor(["--bridge-url", b.url, "--workdir", wd, "--no-fsync", "--json"])
        reqs = list(b.requests)
        files = sorted(str(p.relative_to(Path(tmp) / "d05_badmod")).replace("\\", "/") for p in (Path(tmp) / "d05_badmod").rglob("*") if p.is_file())
        st = json.loads((wd / "status.json").read_text(encoding="utf-8")) if (wd / "status.json").exists() else {}
    check("D-05g", f"preflight wrong mod: exit {cp.returncode} (3), only GET /ping sent, no diagnose.json, status failed phase preflight_failed; files={files}",
          cp.returncode == 3 and [(r["method"], r["path"]) for r in reqs] == [("GET", "/ping")] and not (wd / "diagnose.json").exists() and st.get("state") == "failed" and st.get("tool_specific", {}).get("phase") == "preflight_failed" and files == ["wd/events.jsonl", "wd/run.log", "wd/status.json"])
    # usage errors -> exit 2 and zero requests
    with FakeBridge() as b:
        install_fixture(b)
        wd = Path(tmp) / "d05_usage" / "wd"
        p1 = run_doctor(["--bridge-url", b.url, "--workdir", wd, "--notifications-limit", "0"])
        p2 = run_doctor(["--bridge-url", b.url, "--workdir", wd, "--water-yellow", "96", "--water-red", "95"])
        p3 = run_doctor(["--bridge-url", b.url, "--workdir", wd, "--checks", "nonsense"])
        p4 = run_doctor(["--bridge-url", b.url, "--fail-on", "bogus", "--workdir", wd])
        check("D-05h", f"usage errors rejected with exit 2 and zero requests: limits={p1.returncode}, thresholds={p2.returncode}, checks={p3.returncode}, fail-on={p4.returncode}, requests={len(b.requests)}",
              [p1.returncode, p2.returncode, p3.returncode, p4.returncode] == [2, 2, 2, 2] and len(b.requests) == 0)
    with FakeBridge() as b:
        install_fixture(b)
        p5 = run_doctor(["--bridge-url", b.url])
        check("D-05i", f"missing --workdir without CS2_HELPER_WORKDIR -> exit {p5.returncode} (2), zero requests", p5.returncode == 2 and len(b.requests) == 0)


def d06_help_and_readme_consistency(tmp):
    """t16: doctor --help / diagnose alias help / helpers/README.md must describe the fixed
    strict-paused contract that D-05d/e/f/j/k just observed (paused==true at BOTH samples AND stable)."""
    hd = run_doctor(["--help"], tool="doctor.py")
    ha = run_doctor(["--help"], tool="diagnose.py")
    fh = " ".join(hd.stdout.split())
    fa = " ".join(ha.stdout.split())
    needed = [
        "Exit 4 unless the simulation was paused at BOTH the start and end /state samples (paused==true in both) AND the snapshot is stable (same city, framesElapsed==0, paused/speed unchanged).",
        "Stricter than stable: a running game read with paused=false and no frame movement is stable=true but still fails this gate.",
        "Default off: reading a running game is allowed; a drifting snapshot turns consistency yellow with a snapshot_drift warning",
    ]
    check("D-06a", f"doctor --help exit {hd.returncode} and documents: paused at BOTH start+end samples, stable same city/framesElapsed==0/no paused-speed change, paused=false zero-frame still fails, default off drift yellow",
          hd.returncode == 0 and all(x in fh for x in needed))
    check("D-06b", f"diagnose.py --help exit {ha.returncode} carries the same strict-paused contract text (same parser)", ha.returncode == 0 and all(x in fa for x in needed))
    readme = (HELPERS / "README.md").read_text(encoding="utf-8")
    rn = " ".join(readme.split())
    rneed = [
        "`--strict-paused` is stricter than `stable`: it exits 4 unless the simulation was paused at BOTH the start and end `/state` samples (`snapshot.start.paused==true` AND `snapshot.end.paused==true`) AND the snapshot is stable (same city, `framesElapsed==0`, paused/speed unchanged).",
        "Any of `stable != true`, `start.paused != true`, `end.paused != true` fires the `strict_paused` gate",
        "when the snapshot is not stable OR the simulation was not paused at both the start and end `/state` samples (`paused` must be `true` at both; a missing/null value counts as not paused)",
        "**t15 / D-F1:** the earlier t13 Low edge (where `--strict-paused` only gated on `snapshot.stable`, so `paused:false` with zero frame movement passed) is fixed: the gate now also requires `paused:true` at both the start and end `/state` samples",
        "`report.gate.strict_paused_ok` / `strict_paused_reasons[]`",
        "a snapshot taken while `paused=false` with no drift stays `stable=true` and green",
    ]
    missing = [x for x in rneed if x not in rn]
    check("D-06c", f"helpers/README.md documents identical strict-paused contract + fix note + gate fields + stable-while-paused=false default; missing={ [m[:60] for m in missing] }", not missing)
    # The gate field names documented above must be the ones actually present in a fresh report.
    cg = case(tmp, "d06_gate_fields", {"state_seq": [state_body(paused=False, frame=1000), state_body(paused=False, frame=1000)]}, args=("--json", "--strict-paused"))
    g = (cg["report"] or {}).get("gate", {})
    stg = json.loads((cg["wd"] / "status.json").read_text(encoding="utf-8")) if (cg["wd"] / "status.json").exists() else {}
    check("D-06d", f"fresh paused=false zero-drift --strict-paused report exit {cg['cp'].returncode} (4) contains documented gate fields strict_paused_ok=False, strict_paused_reasons (2 entries), triggered, reasons, exit_code; status.tool_specific.exit_reason=strict_paused; zero POST",
          cg["cp"].returncode == 4 and {"strict_paused_ok", "strict_paused_reasons", "triggered", "reasons", "exit_code"} <= set(g) and g.get("strict_paused_ok") is False
          and isinstance(g.get("strict_paused_reasons"), list) and len(g.get("strict_paused_reasons")) == 2 and g.get("triggered") is True and g.get("exit_code") == 4
          and stg.get("tool_specific", {}).get("exit_reason") == "strict_paused" and all(r["method"] == "GET" for r in cg["requests"]))


CASES = [
    ("D-01", d01_healthy_all_green_schema_files),
    ("D-02", d02_skip_diagnostics_alias_and_human_output),
    ("D-03", d03_missing_truncated_degrade),
    ("D-04", d04_thresholds),
    ("D-05", d05_gates_drift_and_usage),
    ("D-06", d06_help_and_readme_consistency),
]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args(argv)
    tmp = tempfile.mkdtemp(prefix="cs2_doctor_verify_")
    print(f"doctor E2E harness: python {sys.version.split()[0]} on {os.name}; temp root: system temp (ephemeral)")
    print(f"helpers dir: {HELPERS}")
    for cid, fn in CASES:
        if args.only and not cid.startswith(args.only):
            continue
        print(f"\n=== {cid} {fn.__name__} ===", flush=True)
        try:
            fn(tmp)
        except Exception:
            check(f"{cid}-exception", "case raised: " + traceback.format_exc()[-800:], False)
    failed = [r for r in RESULTS if not r[1]]
    print("\n================ SUMMARY ================")
    print(f"checks: {len(RESULTS)} total, {len(RESULTS) - len(failed)} passed, {len(failed)} failed; observations: {len(OBS)}")
    for cid, ok, detail in failed:
        print(f"  FAILED {cid}: {detail}")
    if args.keep:
        print(f"kept: {tmp}")
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
