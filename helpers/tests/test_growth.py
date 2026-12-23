"""Offline tests for the planner / growth layer: mapscan, district (gridplan), grow, autopilot.

Everything runs against :class:`fake_bridge.FakeBridge` on 127.0.0.1 with an ephemeral
port; no real bridge is contacted and ``--apply`` is only ever pointed at the fake.
Run from the repository root::

    python -m unittest discover -s helpers\\tests -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HELPERS = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(HELPERS) not in sys.path:
    sys.path.insert(0, str(HELPERS))

from fake_bridge import FakeBridge  # noqa: E402

from cs2_helpers import autopilot as ap  # noqa: E402
from cs2_helpers import district as dist  # noqa: E402
from cs2_helpers import grow  # noqa: E402
from cs2_helpers import mapscan as ms  # noqa: E402
from cs2_helpers.runsteps import SchemaError, normalize_steps  # noqa: E402

BUSY = "another build operation is in progress, retry shortly"
VALIDATION_ZONE = "operation blocked by game validation (overlap, water, steep terrain, protected entity...); try a different position or target"
UNCERTAIN_503 = "simulation thread did not respond within 10s (game still loading, or bridge system disabled)"


# --------------------------------------------------------------------------- env / process helpers


def clean_env(extra=None):
    env = os.environ.copy()
    for key in ("CS2MCP_TOKEN", "CS2_BRIDGE_URL", "CS2_HELPER_WORKDIR"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(HELPERS) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = str(value)
    return env


def wait_for(predicate, timeout=10.0, interval=0.02):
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


# --------------------------------------------------------------------------- fixture builders


def state_body(paused=True, frame=1000, forced=None, *, city=True, mode="Game"):
    return {
        "gameMode": mode, "isLoading": False, "cityLoaded": city, "cityName": "Testville" if city else None,
        "simulation": None if not city else {"paused": paused, "selectedSpeed": 0.0 if paused else 4.0, "effectiveSpeed": 0.0 if paused else 4.0, "frameIndex": frame, "gameDateTime": "2026-01-01 00:00", "forcedPause": forced},
    }


def overview_body(money=3000000, **over):
    body = {"cityName": "Testville", "population": 11321, "populationWithMoveIn": 11350, "averageHappiness": 76.5, "averageHealth": 82.0, "money": money, "xp": 1234, "gameYear": 2029, "gameDateTime": "2029-05-01 12:00", "simulationPaused": True, "simulationSpeed": 0.0}
    body.update(over)
    return body


def demand_body(low=100, medium=40, high=0, com=55, ind=12, off=7):
    return {
        "note": "buildingDemand uses the game's internal 0-255 scale",
        "residential": {"householdDemand": 77, "buildingDemand": {"lowDensity": low, "mediumDensity": medium, "highDensity": high}, "factors": {}},
        "commercial": {"companyDemand": 14, "buildingDemand": com, "factors": {}},
        "industrial": {"companyDemand": 596, "buildingDemand": ind, "factors": {}},
        "office": {"companyDemand": 595, "buildingDemand": off, "factors": {}},
        "storage": {"companyDemand": 0, "buildingDemand": 0},
    }


def labor_body(unemp=9.5, **over):
    body = {"employed": 1973, "unemploymentRate": unemp, "homelessCitizens": 0, "homelessnessRate": 0.0, "jobs": {"total": 2043, "free": 36, "totalByEducation": {}, "freeByEducation": {}}, "ageStructure": {"children": 2161, "teens": 535, "adults": 8235, "seniors": 390, "totalCitizens": 11321}}
    body.update(over)
    return body


def services_body(fc=100000, fu=85000, sc=100000, su=50000, prod=425117, cons=171920, eimp=0, eexp=249557, battery=0, bcap=0):
    return {
        "electricity": {"production": prod, "consumption": cons, "fulfilledConsumption": cons, "batteryCharge": battery, "batteryCapacity": bcap, "import": eimp, "export": eexp},
        "water": {"freshCapacity": fc, "freshConsumption": fu, "sewageCapacity": sc, "sewageConsumption": su, "freshImport": 0, "freshExport": 0, "sewageExport": 0},
        "garbage": {"accumulationRate": 237792},
        "note": "healthcare/education coverage: query /city/statistics until dedicated endpoints land",
    }


def budget_body(income=1454009, expenses=-1197437, balance=256572, expense_lines=None):
    lines = {"SubsidyResidential": 0, "LoanInterest": 0, "ImportElectricity": 0, "ImportWater": 0, "ExportSewage": 0, "ServiceUpkeep": 1197437, "SubsidyCommercial": 0, "SubsidyIndustrial": 0, "SubsidyOffice": 0, "ImportPoliceService": 0, "ImportAmbulanceService": 0, "ImportHearseService": 0, "ImportFireEngineService": 0, "ImportGarbageService": 0, "MapTileUpkeep": 0, "LeisureDistrictUpkeep": 0}
    if expense_lines:
        lines.update(expense_lines)
    return {"note": "hourly-updated monthly rates; expense values are positive costs", "totalIncome": income, "totalExpenses": expenses, "totalTaxIncome": 1162117, "balance": balance, "moneyDelta": 10690, "income": {"TaxResidential": 187816}, "expenses": lines}


def notifications_body(counts=None, items=None):
    counts = {"Mail Not Enough": 2, "Healthcare Not Enough": 1, "Crime Rate High": 1} if counts is None else counts
    if items is None:
        items = [
            {"type": "Mail Not Enough", "priority": 50, "location": {"x": 1.0, "y": 2.0, "z": 3.0}, "target": {"index": 101, "version": 1, "prefab": "Post Office"}},
            {"type": "Mail Not Enough", "priority": 50, "location": {"x": 2.0, "y": 2.0, "z": 3.0}, "target": {"index": 102, "version": 1, "prefab": "Post Office"}},
            {"type": "Healthcare Not Enough", "priority": 50, "location": {"x": 3.0, "y": 2.0, "z": 3.0}, "target": {"index": 201, "version": 1, "prefab": "Clinic"}},
            {"type": "Crime Rate High", "priority": 50, "location": {"x": 4.0, "y": 2.0, "z": 3.0}, "target": {"index": 301, "version": 1, "prefab": "Police Station"}},
        ]
    total = sum(int(v) for v in counts.values())
    return {"total": total, "returned": len(items), "countsByType": dict(counts), "notifications": items}


def service_budgets_body():
    return {"note": "budgetPercent range 50-150, 100 = default", "services": [
        {"name": "Post Service", "budgetPercent": 100, "efficiencyPercent": 95, "estimatedUpkeep": 50000, "buildings": 2},
        {"name": "Healthcare", "budgetPercent": 100, "efficiencyPercent": 92, "estimatedUpkeep": 80000, "buildings": 3},
        {"name": "Police Service", "budgetPercent": 100, "efficiencyPercent": 97, "estimatedUpkeep": 60000, "buildings": 2},
        {"name": "Electricity Service", "budgetPercent": 100, "efficiencyPercent": 100, "estimatedUpkeep": 90000, "buildings": 4},
    ]}


FULL_ZONES = [
    {"name": "EU Residential Low", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Residential Medium", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Residential High", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Residential Mixed Old Town", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Commercial Low", "areaType": "Commercial", "office": False, "locked": False},
    {"name": "CCP6 Commercial Low", "areaType": "Commercial", "office": False, "locked": False},
    {"name": "Office Low", "areaType": "Office", "office": True, "locked": False},
    {"name": "Industrial Manufacturing", "areaType": "Industrial", "office": False, "locked": False},
    {"name": "Locked Future Zone", "areaType": "Residential", "office": False, "locked": True},
]
GROW_PRICES = {"Water Pump": 250000, "Sewage Outlet": 300000, "Small Clinic": 400000, "Police Station": 350000, "Post Office": 200000, "Fire Station": 300000, "Elementary School": 600000, "High School": 900000, "Small Park": 100000, "Garbage Depot": 150000, "Coal Power Plant": 800000}
PROFILE_ZONES = {"res_low": "EU Residential Low", "res_med": "EU Residential Medium", "res_high": "EU Residential High", "mixed": "EU Residential Mixed Old Town", "com_low": "EU Commercial Low", "com_high": "CCP6 Commercial Low", "office": "Office Low", "industry": "Industrial Manufacturing"}


def make_tile(idx, x0, z0, x1, z1, owned, version=1):
    return {"entity": {"index": idx, "version": version}, "center": {"x": (x0 + x1) / 2.0, "z": (z0 + z1) / 2.0}, "bounds": {"minX": x0, "minZ": z0, "maxX": x1, "maxZ": z1}, "owned": owned}


def grow_tiles_body(permits=3, *, owned_only=False):
    tiles = [make_tile(2, 0, 0, 1000, 1000, True)]
    if not owned_only:
        tiles += [make_tile(1, 0, 1000, 1000, 2000, False), make_tile(3, 1000, 0, 2000, 1000, False), make_tile(4, 1000, 1000, 2000, 2000, False), make_tile(9, 9000, 9000, 10000, 10000, False)]
    owned = sum(1 for t in tiles if t["owned"])
    return {"totalTiles": len(tiles), "ownedTiles": owned, "permitsRemaining": permits, "moreMilestonesGrantPermits": True, "money": 3000000, "totalMatches": len(tiles), "returned": len(tiles), "tiles": tiles}


def zoning_cells_body(extra_cells=None):
    cells = []
    for i in range(4):
        for j in range(4):
            cells.append([1000 + 8 * i, 1000 + 8 * j, -1, 0])
    cells += [[-500, -500, 0, 1], [-492, -500, 0, 0], [-500, -508, 0, 0], [-600, -600, -1, 1]]
    if extra_cells:
        cells += extra_cells
    return {"cellSize": 8, "zones": ["EU Residential Medium"], "count": len(cells), "cells": cells}


def write_profile(tmpdir: Path, *, zones=None, services=None, sites=None, water=None, roads=None, name="profile.json") -> Path:
    profile = {
        "schema": "cs2-helpers/profile-v1",
        "zones": PROFILE_ZONES if zones is None else zones,
        "services": {"pump": "Water Pump", "outlet": "Sewage Outlet", "clinic": "Small Clinic", "police": "Police Station", "post": "Post Office"} if services is None else services,
        "water": {"pump_sites": [{"x": -500, "z": 700}], "outlet_sites": [{"x": -600, "z": 720}]} if water is None else water,
        "sites": {"clinic": [{"x": 10, "z": 20}], "police": [{"x": 30, "z": 40}], "post": [{"x": 50, "z": 60}]} if sites is None else sites,
        "roads": {"grid": "Medium Road"} if roads is None else roads,
    }
    path = tmpdir / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile), encoding="utf-8")
    return path


def install_grow_routes(bridge: FakeBridge, *, money=3000000, overview=None, budget=None, demand=None, labor=None, services=None,
                        notifications=None, service_budgets=None, tiles=None, zones=None, cells=None, prices=None, popups=None):
    prices = GROW_PRICES if prices is None else prices
    bridge.route("GET", "/city/overview", overview if overview is not None else overview_body(money))
    bridge.route("GET", "/city/demand", demand if demand is not None else demand_body())
    bridge.route("GET", "/city/labor", labor if labor is not None else labor_body())
    bridge.route("GET", "/city/services", services if services is not None else services_body())
    bridge.route("GET", "/city/budget", budget if budget is not None else budget_body())
    bridge.route("GET", "/city/notifications", notifications if notifications is not None else notifications_body())
    bridge.route("GET", "/city/service-budgets", service_budgets if service_budgets is not None else service_budgets_body())
    bridge.route("GET", "/city/loan", {"currentLoan": {"amount": 0, "dailyInterestRate": 0.0, "dailyPayment": 0}, "creditworthiness": 100000})
    bridge.route("GET", "/city/tiles/list", tiles if tiles is not None else grow_tiles_body())
    bridge.route("GET", "/zones", {"zones": zones if zones is not None else FULL_ZONES, "note": "use name with /build/zone"})
    bridge.route("GET", "/city/zoning/cells", cells if cells is not None else zoning_cells_body())

    def prefabs_route(ctx):
        query = str(ctx.params.get("query") or "")
        category = str(ctx.params.get("category") or "building")
        if category == "building" and query in prices:
            return {"category": "building", "totalMatches": 1, "returned": 1, "prefabs": [{"name": query, "type": "Building", "locked": False}]}
        return {"category": category, "totalMatches": 0, "returned": 0, "prefabs": []}

    def info_route(ctx):
        name = str(ctx.params.get("name") or "")
        if name in prices:
            return {"name": name, "type": "Building", "locked": False, "building": {}, "geometry": {}, "placement": {"constructionCost": prices[name]}, "network": {}}
        return (404, {"error": f"unknown prefab '{name}'"})

    bridge.route("GET", "/prefabs", prefabs_route)
    bridge.route("GET", "/prefabs/info", info_route)
    if popups is not None:
        bridge.route("GET", "/ui/popups", popups)
    return bridge


def grow_ok_response(path):
    """Standard success bodies for write routes used by grow/autopilot apply tests."""

    def zone_ok(ctx):
        p = ctx.params
        return {"zoned": True, "zone": p.get("zone"), "dezone": False, "corners": [{"x": p.get("x1"), "z": p.get("z1")}, {"x": p.get("x2"), "z": p.get("z2")}], "note": "ok"}

    def place_ok(ctx):
        p = ctx.params
        return {"placed": True, "prefab": p.get("prefab"), "position": {"x": float(p.get("x", 0)), "y": 10.0, "z": float(p.get("z", 0))}, "note": "ok"}

    def shoreline(ctx):
        p = ctx.params
        if str(p.get("dryRun", "")).lower() == "true":
            return {"dryRun": True, "prefab": p.get("prefab"), "computed": {"position": {"x": float(p.get("x", 0)), "y": 1.0, "z": float(p.get("z", 0))}, "rotationDegrees": 0.0, "facesLandToward": True, "waterSurfaceHeight": 1.0, "snapRadius": 5.0, "shorelinePlacement": True, "roadAccess": True}, "note": "snapshot preview only"}
        return {"placed": True, "prefab": p.get("prefab"), "position": {"x": float(p.get("x", 0)), "y": 1.0, "z": float(p.get("z", 0))}, "note": "ok"}

    table = {
        "/build/zone": zone_ok, "/build/place": place_ok, "/build/place/shoreline": shoreline,
        "/sim/control": {"paused": False, "selectedSpeed": 4.0},
        "/ui/popups/dismiss": {"dismissed": 1, "note": "popups closed"},
        "/game/save": lambda ctx: {"saving": True, "name": ctx.params.get("name"), "note": "save runs asynchronously"},
    }
    return table[path]


# =========================================================================== mapscan tests


def mapscan_tiles_body():
    return {"totalTiles": 2, "ownedTiles": 1, "permitsRemaining": 0, "totalMatches": 2, "returned": 2, "tiles": [
        make_tile(1, 200, 200, 600, 600, True), make_tile(2, 1000, 1000, 1400, 1400, False, version=2),
    ]}


def mapscan_terrain():
    # 16x16 samples of 50 m over world 0..800 m (inside the bridge's 16..256 resolution range).
    # Row = z, column = x. Water at row 14, col 14 -> terrain sample centre (725, 725), nearest to grid cell (i=3, j=3) centre (700, 700).
    res = 16
    depths = [0.0] * (res * res)
    depths[14 * res + 14] = 2.0
    return {"resolution": res, "worldMin": 0, "worldMax": 800, "cellSize": 50.0, "heights": [10.0] * (res * res), "waterDepths": depths}


def install_mapscan_routes(bridge: FakeBridge, *, graph_mode="ok", resources_mode="ok", buildings_mode="ok", tiles=None, terrain=None, cells=None):
    bridge.route("GET", "/city/tiles/list", {"totalTiles": 2, "ownedTiles": 1, "totalMatches": 2, "returned": 2, "tiles": tiles if tiles is not None else mapscan_tiles_body()["tiles"]})
    bridge.route("GET", "/city/tiles", {"totalTiles": 2, "ownedTiles": 1, "availableToPurchase": 0, "upkeepEnabled": True, "upkeepCostMultiplier": 1.0})
    bridge.route("GET", "/city/terrain", terrain if terrain is not None else mapscan_terrain())
    bridge.route("GET", "/city/zoning", {"scope": "whole city", "zonableCells": 4, "zonedCells": 2, "byZone": {"EU Residential Medium": {"cells": 1, "occupied": 1, "empty": 0}}})
    bridge.route("GET", "/city/zoning/cells", cells if cells is not None else {"cellSize": 8, "zones": ["EU Residential Medium"], "count": 3, "cells": [[100, 500, -1, 0], [300, 500, 0, 1], [500, 100, 0, 0]]})
    bridge.route("GET", "/city/labor", labor_body())
    bridge.route("GET", "/city/overview", overview_body(1454009))
    bridge.route("GET", "/city/demand", demand_body())
    bridge.route("GET", "/city/services", services_body())
    if buildings_mode == "ok":
        bridge.route("GET", "/city/buildings", {"totalMatches": 1, "returned": 1, "buildings": [{"entity": {"index": 7, "version": 1}, "prefab": "Small House", "isSubBuilding": False, "position": {"x": 100.0, "y": 5.0, "z": 500.0}}]})
    else:
        bridge.route("GET", "/city/buildings", (404, {"error": "unknown endpoint: /city/buildings"}))
    roads = [
        {"road": {"index": 11, "version": 1}, "prefab": "Highway 2L", "startNode": 1, "endNode": 2, "start": {"x": 250.0, "y": 0, "z": 100.0}, "end": {"x": 350.0, "y": 0, "z": 100.0}, "length": 100, "flowPercent": 80.0, "volume": 12.0},
        {"road": {"index": 12, "version": 1}, "prefab": "Medium Road", "startNode": 2, "endNode": 3, "start": {"x": 450.0, "y": 0, "z": 300.0}, "end": {"x": 550.0, "y": 0, "z": 300.0}, "length": 100, "flowPercent": 60.0, "volume": 4.0},
    ]
    junction = [{"node": {"index": 1, "version": 1}, "position": {"x": 250.0, "y": 0.0, "z": 100.0}, "roadsConnected": 1, "segmentsConnected": 1}]
    if graph_mode == "ok":
        bridge.route("GET", "/city/road-graph", {"area": {"x": 0, "z": 0, "radius": 1460}, "roadsMatched": 2, "roads": roads, "junctions": junction})
    elif graph_mode == "truncated":
        bridge.route("GET", "/city/road-graph", {"area": {"x": 0, "z": 0, "radius": 1460}, "roadsMatched": 5000, "roads": roads, "junctions": junction})
    elif graph_mode == "fail":
        bridge.route("GET", "/city/road-graph", (404, {"error": "unknown endpoint: /city/road-graph"}))
        bridge.route("GET", "/city/roads", {"totalMatches": 5, "returned": 2, "roads": [
            {"entity": {"index": 11, "version": 1}, "prefab": "Highway 2L", "start": {"x": 250.0, "z": 100.0}, "end": {"x": 350.0, "z": 100.0}, "length": 100},
            {"entity": {"index": 12, "version": 1}, "prefab": "Medium Road", "start": {"x": 450.0, "z": 300.0}, "end": {"x": 550.0, "z": 300.0}, "length": 100},
        ]})
    if resources_mode == "ok":
        def resources_route(ctx):
            layer = ctx.params.get("resource")
            if layer == "fertility":
                return {"resource": "fertility", "resolution": 32, "worldMin": 0, "worldMax": 1000, "cellSize": 31.25, "clusters": [{"cells": 4, "amount": 100.0, "shareOfTotal": 1.0, "peak": 50.0, "center": {"x": 700.0, "z": 100.0}, "bounds": {}}], "values": []}
            if layer == "fish":
                return {"resource": "fish", "clusters": [{"cells": 2, "amount": 20.0, "center": {"x": 700.0, "z": 700.0}}], "values": []}
            return {"resource": layer, "clusters": [], "values": []}
        bridge.route("GET", "/city/resources", resources_route)
    else:
        bridge.route("GET", "/city/resources", (404, {"error": "unknown endpoint: /city/resources"}))


EXPECTED_ASCII_4X4 = [".H.*", "..+.", "##..", "...~"]


class GrowthCase(unittest.TestCase):
    def setUp(self):
        self.bridge = FakeBridge().start()
        self._tmp = tempfile.TemporaryDirectory(prefix="cs2g_test_")
        self.tmpdir = Path(self._tmp.name)
        self.workdir = self.tmpdir / "wd"
        self._n = 0

    def tearDown(self):
        self.bridge.stop()
        self._tmp.cleanup()

    # -- processes ---------------------------------------------------------------------------

    def run_tool(self, script_or_module, args, *, module=False, env_extra=None, timeout=90, bridge_url=True):
        cmd = [sys.executable, "-m", script_or_module] if module else [sys.executable, str(HELPERS / script_or_module)]
        args = [str(a) for a in args]
        if bridge_url:
            args = ["--bridge-url", self.bridge.url] + args
        return subprocess.run(cmd + args, cwd=str(HELPERS), env=clean_env(env_extra), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)

    def popen_tool(self, script, args, *, env_extra=None):
        cmd = [sys.executable, str(HELPERS / script)] + [str(a) for a in args] + ["--bridge-url", self.bridge.url]
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
        return subprocess.Popen(cmd, cwd=str(HELPERS), env=clean_env(env_extra), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=creationflags)

    def write_json(self, name, obj):
        self._n += 1
        path = self.tmpdir / (name or f"doc-{self._n}.json")
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return path

    def read_json(self, path):
        return json.loads(Path(path).read_text(encoding="utf-8"))

    def read_events(self, workdir=None):
        path = Path(workdir or self.workdir) / "events.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def post_paths(self):
        return [r["path"] for r in self.bridge.posts()]

    def get_paths(self):
        return [r["path"] for r in self.bridge.requests if r["method"] == "GET"]


# --------------------------------------------------------------------------- mapscan


class MapscanTests(GrowthCase):
    def test_mapscan_ascii_exact_readonly_and_json_output(self):
        install_mapscan_routes(self.bridge)
        out = self.tmpdir / "mapout"
        cp = self.run_tool("mapscan.py", ["--out", str(out), "--cell-m", "200", "--terrain-res", "16", "--graph-step", "1000", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        self.assertEqual(payload["schema"], "cs2-helpers/map-v1")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["ascii"], EXPECTED_ASCII_4X4)
        for g in "~H+#*.":
            self.assertGreaterEqual(payload["glyph_counts"][g], 1, f"glyph {g} missing")
        self.assertEqual(self.bridge.posts(), [], "mapscan must never send a POST")
        self.assertTrue(self.bridge.requests, "mapscan should have read the bridge")
        self.assertTrue(all(r["method"] == "GET" for r in self.bridge.requests))
        # files
        ascii_text = (out / "ascii.txt").read_text(encoding="utf-8")
        self.assertEqual(ascii_text, "\n".join(EXPECTED_ASCII_4X4) + "\n")
        m = self.read_json(out / "map.json")
        self.assertEqual(m["schema"], "cs2-helpers/map-v1")
        self.assertEqual(m["extent"]["cols"], 4)
        self.assertEqual(m["extent"]["rows"], 4)
        self.assertEqual((m["extent"]["x0"], m["extent"]["z0"], m["extent"]["x1"], m["extent"]["z1"]), (0, 0, 800, 800))
        self.assertEqual(m["extent_source"]["source"], "owned")
        self.assertEqual(m["warnings"], [])
        self.assertEqual(m["roads_source"], "road-graph")
        self.assertEqual(len(m["roads"]), 2)
        self.assertEqual(m["junctions_count"], 1)
        self.assertEqual(m["ascii"]["glyph_counts"], {"~": 1, "H": 1, "+": 1, "#": 2, "*": 1, ".": 10})
        self.assertEqual(m["summary"]["population"], 11321)
        self.assertEqual(m["summary"]["unemploymentRate"], 9.5)
        self.assertEqual(m["summary"]["demand"]["residential"], {"low": 100, "medium": 40, "high": 0})
        self.assertEqual(m["summary"]["water"]["freshCapacity"], 100000)
        self.assertEqual(m["zoning"]["occupied"], 1)
        self.assertEqual(m["resources"]["fertility"]["clusters"][0]["center"], {"x": 700.0, "z": 100.0})
        for raw in ("ping.json", "state.json", "overview.json", "terrain.json", "tiles_list.json", "zoning_cells.json", "roads.json", "buildings.json", "resources_fertility.json"):
            self.assertTrue((out / "raw" / raw).exists(), raw)
        # terrain sampling and road sampling params
        terrain_calls = self.bridge.requests_for("/city/terrain")
        self.assertEqual(terrain_calls[0]["params"]["resolution"], "16")
        graph = self.bridge.requests_for("/city/road-graph")
        self.assertEqual(len(graph), 1)
        self.assertEqual(graph[0]["params"]["radius"], "1460")
        self.assertEqual(graph[0]["params"]["limit"], "3000")

    def test_mapscan_json_payload_strips_terrain_arrays_and_human_mode_prints_grid(self):
        install_mapscan_routes(self.bridge)
        out = self.tmpdir / "map-human"
        cp = self.run_tool("mapscan.py", ["--out", str(out), "--cell-m", "200", "--terrain-res", "16", "--graph-step", "1000"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        for row in EXPECTED_ASCII_4X4:
            self.assertIn(row, cp.stdout.splitlines())
        self.assertIn("legend:", cp.stdout)
        self.assertIn("NOT DETERMINABLE", cp.stdout, "human output must state that water flow direction cannot be derived from depth alone")
        self.assertEqual(self.bridge.posts(), [])
        m = self.read_json(out / "map.json")
        self.assertEqual(len(m["terrain"]["water_depths"]), 256)

    def test_mapscan_all_uses_every_tile_for_extent(self):
        install_mapscan_routes(self.bridge)
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-own"), "--cell-m", "200", "--terrain-res", "16", "--graph-step", "1000", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        own = json.loads(cp.stdout)
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-all"), "--all", "--cell-m", "200", "--terrain-res", "16", "--graph-step", "1000", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        allp = json.loads(cp.stdout)
        self.assertEqual(own["extent"]["cols"], 4)
        self.assertEqual(allp["extent"]["cols"], 8)
        self.assertEqual(allp["extent"]["rows"], 8)
        self.assertEqual(allp["extent"]["x1"], 1600)
        self.assertEqual(len(allp["ascii"]), 8)
        self.assertTrue(all(len(row) == 8 for row in allp["ascii"]))
        self.assertEqual(allp["tiles_count"], 2)
        self.assertEqual(own["tiles_count"], 2)
        self.assertEqual(self.bridge.posts(), [])
        m = self.read_json(self.tmpdir / "m-all" / "map.json")
        self.assertEqual(m["extent_source"]["source"], "all")
        self.assertEqual(m["extent_source"]["tile_count"], 2)
        # the two glyphs still land in the right top-left cells (roads are returned for every sample and deduped)
        self.assertEqual(m["ascii"]["rows"][0][:4], ".H.*")

    def test_mapscan_warns_on_road_graph_truncation(self):
        install_mapscan_routes(self.bridge, graph_mode="truncated")
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-trunc"), "--cell-m", "200", "--terrain-res", "16", "--graph-step", "1000", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        codes = [w["code"] for w in payload["warnings"]]
        self.assertIn("road_graph_truncated", codes)
        w = next(w for w in payload["warnings"] if w["code"] == "road_graph_truncated")
        self.assertEqual(w["roadsMatched"], 5000)
        self.assertEqual(w["limit"], 3000)
        self.assertEqual(self.bridge.posts(), [])

    def test_mapscan_falls_back_to_city_roads_and_tolerates_missing_optional_reads(self):
        install_mapscan_routes(self.bridge, graph_mode="fail", resources_mode="fail", buildings_mode="fail")
        out = self.tmpdir / "m-fallback"
        cp = self.run_tool("mapscan.py", ["--out", str(out), "--cell-m", "200", "--terrain-res", "16", "--graph-step", "1000", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        payload = json.loads(cp.stdout)
        codes = [w["code"] for w in payload["warnings"]]
        self.assertIn("road_graph_fallback", codes)
        self.assertIn("roads_truncated", codes)
        self.assertTrue(any(c.startswith("resources_") and c.endswith("_unavailable") for c in codes), codes)
        self.assertIn("buildings_unavailable", codes)
        self.assertEqual(payload["roads_source"], "roads-fallback")
        self.assertEqual(payload["roads_count"], 2)
        self.assertEqual(payload["junctions_count"], 0)
        # buildings were unavailable, so only the occupied zoning cell renders '#'
        self.assertEqual(payload["ascii"][0], ".H..")
        self.assertEqual(payload["ascii"][1], "..+.")
        self.assertEqual(payload["ascii"][2], ".#..")
        self.assertEqual(payload["ascii"][3], "...~")
        self.assertEqual(payload["ascii"][0][3], ".")
        fb_calls = self.bridge.requests_for("/city/roads")
        self.assertEqual(len(fb_calls), 4, "/city/roads fallback samples the 800 m extent every 400 m -> 2x2 centres")
        self.assertTrue(all(c["params"]["radius"] == "300" and c["params"]["limit"] == "500" for c in fb_calls))
        self.assertEqual(self.bridge.posts(), [])
        m = self.read_json(out / "map.json")
        self.assertFalse(m["junctions_available"])

    def test_mapscan_preflight_failures_and_usage(self):
        self.bridge.route("GET", "/state", state_body(city=False, mode="MainMenu", paused=True))
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-nocity"), "--json"])
        self.assertEqual(cp.returncode, 3)
        self.assertIn("preflight failed", cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        self.assertFalse((self.tmpdir / "m-nocity" / "map.json").exists())
        # /ping that is not CS2MCP
        self.bridge.route("GET", "/ping", {"ok": True, "mod": "SomethingElse", "version": "1"})
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-badping"), "--json"])
        self.assertEqual(cp.returncode, 3)
        self.assertEqual(self.bridge.posts(), [])
        # usage errors (argparse exit 2)
        cp = self.run_tool("mapscan.py", ["--bridge-url", self.bridge.url, "--json"], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-x"), "--cell-m", "5"], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-x"), "--terrain-res", "8"], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        cp = self.run_tool("mapscan.py", ["--out", str(self.tmpdir / "m-x"), "--graph-step", "5000"], bridge_url=False)
        self.assertEqual(cp.returncode, 2)

    def test_mapscan_unreachable_bridge_exits_3(self):
        # bind-then-close trick: use a port with nothing listening
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        cp = subprocess.run([sys.executable, str(HELPERS / "mapscan.py"), "--bridge-url", f"http://127.0.0.1:{port}", "--out", str(self.tmpdir / "m-dead"), "--json"], cwd=str(HELPERS), env=clean_env({"CS2_BRIDGE_URL": None}), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(cp.returncode, 3)
        self.assertEqual(cp.stdout.strip(), "")

    def test_mapscan_pure_extent_alignment(self):
        tiles = [make_tile(1, 210, 330, 610, 730, True)]
        ext, info = ms.compute_extent(tiles, include_all=False, cell_m=200.0)
        self.assertEqual((ext["x0"], ext["z0"], ext["x1"], ext["z1"]), (0.0, 0.0, 1000.0, 1000.0))
        self.assertEqual((ext["i0"], ext["j0"], ext["i1"], ext["j1"]), (0, 0, 5, 5))
        self.assertEqual(info["source"], "owned")
        ext2, info2 = ms.compute_extent(tiles, include_all=True, cell_m=200.0, margin_m=0.0)
        # min 210 -> floor 1, max 610 -> ceil 4 ; z: 330 -> 2? floor(330/200)=1, ceil(730/200)=4
        self.assertEqual((ext2["x0"], ext2["x1"], ext2["z0"], ext2["z1"]), (200.0, 800.0, 200.0, 800.0))
        self.assertEqual(info2["source"], "all")
        # owned-only falls back to all tiles when nothing is owned
        unowned_only = [dict(make_tile(2, 0, 0, 200, 200, False))]
        ext3, info3 = ms.compute_extent(unowned_only, include_all=False, cell_m=200.0)
        self.assertEqual(info3["source"], "all_fallback")
        self.assertTrue(info3["fallback"])
        with self.assertRaises(ms.MapscanError):
            ms.compute_extent([], include_all=True, cell_m=200.0)
        with self.assertRaises(ms.MapscanError) as ctx:
            ms.compute_extent([make_tile(1, 0, 0, 100000, 100000, True)], include_all=False, cell_m=20.0)
        self.assertEqual(ctx.exception.code, 2)


# --------------------------------------------------------------------------- district (pure)


class DistrictPureTests(unittest.TestCase):
    def test_3x3_and_6x6_grid_geometry(self):
        g = dist.build_grid_roads(x0=0, z0=0, cols=3, rows=3, block=150.0, max_segment=600.0)
        steps = g["steps"]
        self.assertEqual(len(steps), 8)
        self.assertEqual(g["road_length_m"], 3600.0)
        self.assertEqual(g["x_lines"], [0, 150, 300, 450])
        self.assertEqual(g["z_lines"], [0, -150, -300, -450])
        self.assertEqual(len({s["id"] for s in steps}), 8)
        for s in steps:
            self.assertEqual(s["action"], "road.connect")
            p = s["params"]
            self.assertEqual(p["prefab"], "Medium Road")
            self.assertEqual(p["snap"], 8)
            self.assertLessEqual(((p["x2"] - p["x1"]) ** 2 + (p["z2"] - p["z1"]) ** 2) ** 0.5, 600.0)
        ew = [s for s in steps if "-ew" in s["id"]]
        ns = [s for s in steps if "-ns" in s["id"]]
        self.assertEqual(len(ew), 4)
        self.assertEqual(len(ns), 4)
        self.assertEqual([s["id"] for s in steps[:4]], ["r-ew00", "r-ew01", "r-ew02", "r-ew03"], "E-W lines come first")
        self.assertEqual((ew[0]["params"]["x1"], ew[0]["params"]["x2"], ew[0]["params"]["z1"]), (0, 450, 0))
        self.assertEqual((ew[3]["params"]["x1"], ew[3]["params"]["x2"], ew[3]["params"]["z1"]), (0, 450, -450))
        # N-S runs from Z[0] down to Z[rows] (-z direction) at x = X[i]
        self.assertEqual((ns[0]["params"]["x1"], ns[0]["params"]["x2"], ns[0]["params"]["z1"], ns[0]["params"]["z2"]), (0, 0, 0, -450))
        self.assertEqual(ns[3]["params"]["x1"], 450)
        normalize_steps(steps)

        g6 = dist.build_grid_roads(x0=0, z0=0, cols=6, rows=6, block=150.0, max_segment=600.0)
        self.assertEqual(len(g6["steps"]), 28)
        ids = [s["id"] for s in g6["steps"]]
        self.assertEqual(len(set(ids)), 28)
        self.assertEqual(ids[:2], ["r-ew00-s1", "r-ew00-s2"])
        first = g6["steps"][0]["params"]
        second = g6["steps"][1]["params"]
        self.assertEqual((first["x1"], first["x2"]), (0, 600))
        self.assertEqual((second["x1"], second["x2"]), (600, 900))
        ns0 = [s for s in g6["steps"] if s["id"].startswith("r-ns00")]
        self.assertEqual([(s["params"]["z1"], s["params"]["z2"]) for s in ns0], [(0, -600), (-600, -900)])

    def test_grid_options_build_mode_large_road_and_segment_limits(self):
        g = dist.build_grid_roads(x0=100, z0=50, cols=3, rows=2, block=150.0, road="Large Road", axis_mode="build", max_segment=300.0)
        for s in g["steps"]:
            self.assertEqual(s["action"], "road.build")
            self.assertEqual(s["params"]["prefab"], "Large Road")
            self.assertNotIn("snap", s["params"])
            L = ((s["params"]["x2"] - s["params"]["x1"]) ** 2 + (s["params"]["z2"] - s["params"]["z1"]) ** 2) ** 0.5
            self.assertLessEqual(L, 300.0 + 1e-6)
        # E-W: 3 lines of 450 m -> 2 segments each (300 + 150) = 6 ; N-S: 4 lines of 300 m -> 1 each = 4
        self.assertEqual(len(g["steps"]), 10)
        normalize_steps(g["steps"])
        # fractional equal split when max_segment < block
        g2 = dist.build_grid_roads(x0=0, z0=0, cols=3, rows=1, block=150.0, max_segment=100.0)
        ew = [s for s in g2["steps"] if s["id"].startswith("r-ew00")]
        self.assertEqual(len(ew), 5)
        lens = [s["params"]["x2"] - s["params"]["x1"] for s in ew]
        self.assertEqual(lens, [90, 90, 90, 90, 90])
        self.assertEqual(sum(lens), 450)
        normalize_steps(g2["steps"])
        # errors
        with self.assertRaises(ValueError):
            dist.build_grid_roads(x0=0, z0=0, cols=0, rows=1)
        with self.assertRaises(ValueError):
            dist.build_grid_roads(x0=0, z0=0, cols=1, rows=1, axis_mode="teleport")
        with self.assertRaises(ValueError):
            dist.build_grid_roads(x0=0, z0=0, cols=1, rows=1, road="  ")

    def test_split_span_table(self):
        self.assertEqual(dist.split_span(3, 150, 600), [(0.0, 450.0)])
        self.assertEqual(dist.split_span(6, 150, 600), [(0.0, 600.0), (600.0, 900.0)])
        self.assertEqual(dist.split_span(6, 150, 450), [(0.0, 450.0), (450.0, 900.0)])
        self.assertEqual(dist.split_span(4, 150, 450), [(0.0, 450.0), (450.0, 600.0)])
        self.assertEqual(dist.split_span(4, 150, 100), [(0.0, 100.0), (100.0, 200.0), (200.0, 300.0), (300.0, 400.0), (400.0, 500.0), (500.0, 600.0)])
        self.assertEqual(dist.split_span(0, 150, 600), [])

    def test_zone_assignment_ratios(self):
        grid = dist.assign_zone_types(4, 2, ["A", "B"], [70, 30])
        self.assertEqual(len(grid), 2)
        for row in grid:
            self.assertEqual(row, ["A", "A", "A", "B"], "largest remainder: 4 columns at 70:30 -> 3 A, 1 B; bands run along columns")
        grid = dist.assign_zone_types(1, 4, ["A", "B"], [1, 1])
        self.assertEqual([row[0] for row in grid], ["A", "A", "B", "B"], "fewer columns than types -> row bands")
        grid = dist.assign_zone_types(1, 1, ["A", "B"], [1, 1])
        self.assertEqual(grid, [["A"]], "single block -> flat fallback, ties go to the first type")
        grid = dist.assign_zone_types(5, 2, ["A", "B", "C"], [1, 1, 1])
        self.assertEqual([grid[0][i] for i in range(5)], ["A", "A", "B", "B", "C"], "5 columns, 3 equal types -> 2,2,1 columns (ties to the earlier type)")
        self.assertEqual([grid[1][i] for i in range(5)], ["A", "A", "B", "B", "C"])
        self.assertTrue(all(all(c is None for c in row) for row in dist.assign_zone_types(2, 2, [])))
        with self.assertRaises(ValueError):
            dist.assign_zone_types(2, 2, ["A", "B"], [1, 2, 3])
        with self.assertRaises(ValueError):
            dist.assign_zone_types(2, 2, ["A"], [0])
        self.assertEqual(dist.apportion(10, [1, 1, 1]), [4, 3, 3])
        self.assertEqual(dist.apportion(2, [1, 1, 1]), [1, 1, 0])

    def test_zone_steps_geometry_and_schema(self):
        steps, grid = dist.build_zone_steps(x0=0, z0=450, cols=3, rows=3, block=150.0, types=["Res Medium", "Com Low"], ratios=[2, 1], inset=8.0)
        self.assertEqual(len(steps), 9)
        self.assertEqual(len({s["id"] for s in steps}), 9)
        by_id = {s["id"]: s for s in steps}
        p = by_id["z-00-00"]["params"]
        self.assertEqual(p["zone"], "Res Medium")
        self.assertEqual((p["x1"], p["x2"], p["z1"], p["z2"]), (8, 142, 308, 442))
        self.assertIs(p["overwrite"], False)
        self.assertEqual(by_id["z-02-00"]["params"]["zone"], "Com Low", "2:1 across 3 columns -> Res, Res, Com")
        # Z = [450, 300, 150, 0]: row j=2 spans z 0..150, inset 8 -> z1=8, z2=142
        self.assertEqual(by_id["z-00-02"]["params"]["z1"], 8)
        self.assertEqual(by_id["z-00-02"]["params"]["z2"], 142)
        for s in steps:
            self.assertEqual(s["action"], "zone.rect")
            self.assertIs(s["params"]["overwrite"], False)
            self.assertEqual(s["params"]["zone"] in ("Res Medium", "Com Low"), True)
        normalize_steps(steps)
        self.assertEqual([row[0] for row in grid], ["Res Medium"] * 3)
        with self.assertRaises(ValueError):
            dist.build_zone_steps(x0=0, z0=0, cols=1, rows=1, block=150.0, types=["A"], inset=75.0)
        self.assertEqual(dist.build_zone_steps(x0=0, z0=0, cols=1, rows=1, block=150.0, types=[], inset=8.0), ([], [[None]]))

    def test_road_coverage_parallel_perpendicular_and_thresholds(self):
        parallel = [{"prefab": "Medium Road", "start": {"x": 0.0, "z": 10.0}, "end": {"x": 300.0, "z": 10.0}}]
        res = dist.road_coverage(0, 0, 300, 0, parallel, tolerance=15.0)
        self.assertTrue(res["covered"])
        self.assertEqual(res["samples"], 2)
        self.assertEqual(res["ratio"], 1.0)
        far = [{"prefab": "Medium Road", "start": {"x": 0.0, "z": 20.0}, "end": {"x": 300.0, "z": 20.0}}]
        self.assertFalse(dist.road_coverage(0, 0, 300, 0, far, tolerance=15.0)["covered"])
        crossing = [{"prefab": "Medium Road", "start": {"x": 50.0, "z": -100.0}, "end": {"x": 50.0, "z": 100.0}}]
        self.assertFalse(dist.road_coverage(0, 0, 100, 0, crossing, max_angle_deg=25.0)["covered"], "a perpendicular road crossing the midpoint is not a substitute for the planned road")
        self.assertTrue(dist.road_coverage(0, 0, 100, 0, crossing, max_angle_deg=90.0)["covered"], "90 degrees disables the direction check")
        # reversed direction still parallel
        rev = [{"prefab": "Medium Road", "start": {"x": 300.0, "z": 0.0}, "end": {"x": 0.0, "z": 0.0}}]
        self.assertTrue(dist.road_coverage(0, 0, 300, 0, rev)["covered"])
        # partial coverage: only the first half is there
        half = [{"prefab": "Medium Road", "start": {"x": 0.0, "z": 0.0}, "end": {"x": 150.0, "z": 0.0}}]
        r = dist.road_coverage(0, 0, 300, 0, half, coverage_threshold=0.8)
        self.assertFalse(r["covered"])
        self.assertEqual(r["ratio"], 0.5)
        self.assertTrue(dist.road_coverage(0, 0, 300, 0, half, coverage_threshold=0.5)["covered"], "covered = ratio >= threshold")
        self.assertEqual(dist.point_segment_distance(5, 5, 0, 0, 10, 0), 5.0)
        self.assertEqual(dist.point_segment_distance(-3, 4, 0, 0, 10, 0), 5.0)
        self.assertEqual(dist.point_segment_distance(13, 4, 0, 0, 10, 0), 5.0)

    def test_filter_existing_road_and_zone_steps(self):
        steps = dist.build_grid_roads(x0=0, z0=300, cols=2, rows=2, block=150.0)["steps"]
        # cover the z=300 E-W line and the x=150 N-S line
        existing = [
            {"prefab": "Medium Road", "start": {"x": 0.0, "z": 294.0}, "end": {"x": 300.0, "z": 294.0}},
            {"prefab": "Medium Road", "start": {"x": 145.0, "z": 300.0}, "end": {"x": 145.0, "z": 0.0}},
        ]
        kept, skipped = dist.filter_existing_road_steps(steps, existing)
        skipped_ids = {s["id"] for s in skipped}
        self.assertEqual(skipped_ids, {"r-ew00", "r-ns01"})
        self.assertEqual(len(kept), len(steps) - 2)
        for s in skipped:
            self.assertEqual(s["reason"], "existing_road")
            self.assertEqual(s["coverage"], 1.0)
        # non-road steps pass through untouched
        mixed = steps + [{"id": "zone-1", "action": "zone.rect", "params": {"zone": "A", "x1": 0, "z1": 0, "x2": 20, "z2": 20, "overwrite": False}}]
        kept2, skipped2 = dist.filter_existing_road_steps(mixed, existing)
        self.assertIn("zone-1", [s["id"] for s in kept2])
        self.assertEqual(len(skipped2), 2)

        zsteps, _grid = dist.build_zone_steps(x0=0, z0=300, cols=2, rows=2, block=150.0, types=["A"], inset=8.0)
        cells = [
            [50, 250, 0, 0],      # zoned (empty) cell inside block i=0,j=0 (rect 8..142 x 158..292) -> skip that block
            [200, 50, -1, 0],     # free cell inside block i=1,j=1 -> does not block
            [-900, -900, 0, 1],   # outside everything
        ]
        keptz, skippedz = dist.filter_existing_zone_steps(zsteps, cells, existing_roads=[])
        self.assertEqual([s["id"] for s in skippedz], ["z-00-00"])
        self.assertEqual(skippedz[0]["reason"], "already_zoned")
        self.assertEqual(skippedz[0]["existing_cells"], 1)
        self.assertEqual(sorted(s["id"] for s in keptz), ["z-00-01", "z-01-00", "z-01-01"])
        # occupied cell inside a block also skips it
        keptz2, skippedz2 = dist.filter_existing_zone_steps(zsteps, [[200, 50, -1, 1]], existing_roads=[])
        self.assertEqual([s["id"] for s in skippedz2], ["z-01-01"])
        self.assertEqual(skippedz2[0]["reason"], "already_zoned")
        # an existing road crossing a block skips it
        keptz3, skippedz3 = dist.filter_existing_zone_steps(zsteps, [], existing_roads=existing + [{"prefab": "Medium Road", "start": {"x": 60.0, "z": 30.0}, "end": {"x": 60.0, "z": 90.0}}])
        self.assertEqual([(s["id"], s["reason"]) for s in skippedz3], [("z-00-01", "existing_road_in_block")])
        self.assertEqual(len(keptz3), 3)


# --------------------------------------------------------------------------- district CLI


class DistrictCliTests(GrowthCase):
    def test_district_cli_offline_generates_runsteps_compatible_steps(self):
        # no bridge routes installed at all: offline planning must not touch the network
        wd = self.tmpdir / "d-offline"
        cp = self.run_tool("district.py", ["--workdir", str(wd), "--x0", "0", "--z0", "0", "--cols", "2", "--rows", "2", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        steps = plan["steps"]
        self.assertEqual(plan["step_count"], 6)
        self.assertEqual(len(steps), 6)
        self.assertEqual(self.bridge.requests, [], "offline district planning must send zero requests")
        on_disk = self.read_json(wd / "plan" / "steps.json")
        self.assertEqual(on_disk, steps)
        self.assertEqual(normalize_steps(on_disk)[0]["action"], "road.connect")
        plan_disk = self.read_json(wd / "plan" / "district.json")
        self.assertEqual(plan_disk["schema"], "cs2-helpers/district-v1")
        self.assertTrue(plan_disk["validated_by_runsteps"])
        self.assertEqual(plan_disk["x_lines"], [0, 150, 300])
        self.assertEqual(plan_disk["z_lines"], [0, -150, -300])
        self.assertEqual(plan_disk["zone_steps"], 0)
        self.assertEqual(plan_disk["road_length_m"], 1800.0)
        for s in on_disk:
            self.assertTrue(s["params"]["prefab"] == "Medium Road")
            self.assertNotIn("prefabId", s["params"])
        # human output
        cp2 = self.run_tool("district.py", ["--workdir", str(wd), "--x0", "10", "--z0", "20", "--cols", "1", "--rows", "1", "--road", "Large Road", "--axis-mode", "build"])
        self.assertEqual(cp2.returncode, 0, cp2.stderr)
        self.assertIn("Large Road", cp2.stdout)
        disk2 = self.read_json(wd / "plan" / "steps.json")
        self.assertEqual(len(disk2), 4)
        self.assertTrue(all(s["action"] == "road.build" for s in disk2))
        # gridplan alias / module entry points
        cp3 = self.run_tool("gridplan.py", ["--workdir", str(self.tmpdir / "d-alias"), "--x0", "0", "--z0", "0", "--cols", "3", "--rows", "3", "--json"])
        self.assertEqual(cp3.returncode, 0, cp3.stderr)
        self.assertEqual(json.loads(cp3.stdout)["step_count"], 8)
        cp4 = self.run_tool("cs2_helpers.gridplan", ["--workdir", str(self.tmpdir / "d-mod"), "--x0", "0", "--z0", "0", "--cols", "6", "--rows", "6", "--json"], module=True, bridge_url=False)
        self.assertEqual(cp4.returncode, 0, cp4.stderr)
        self.assertEqual(json.loads(cp4.stdout)["step_count"], 28)

    def test_district_generated_steps_accepted_by_runsteps_dry_run(self):
        wd = self.tmpdir / "d-run"
        cp = self.run_tool("district.py", ["--workdir", str(wd), "--x0", "-300", "--z0", "450", "--cols", "3", "--rows", "3", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        steps_path = wd / "plan" / "steps.json"
        self.bridge.clear_requests()
        cp2 = self.run_tool("runsteps.py", ["--workdir", str(wd / "run"), "--queue", str(steps_path), "--dry-run", "--json"])
        self.assertEqual(cp2.returncode, 0, cp2.stderr)
        plan = json.loads(cp2.stdout)
        self.assertEqual(plan["schema"], "cs2-helpers/plan-v1")
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["total"], 8)
        self.assertEqual(plan["steps"][0]["path"], "/build/road/connect")
        self.assertEqual(self.bridge.posts(), [], "runsteps --dry-run must not POST")
        self.assertEqual(sorted(r["path"] for r in self.bridge.requests), ["/ping", "/state"])
        self.assertFalse((wd / "run").exists(), "dry-run writes nothing")

    def test_district_usage_errors(self):
        for args in (["--workdir", str(self.tmpdir / "bad"), "--x0", "0"], ["--workdir", str(self.tmpdir / "bad"), "--cols", "0"], ["--workdir", str(self.tmpdir / "bad"), "--zone-ratios", "1:1"], ["--workdir", str(self.tmpdir / "bad"), "--zone-types", "A", "--zone-ratios", "1:2:3"], ["--json"]):
            cp = self.run_tool("district.py", args, bridge_url=False)
            self.assertEqual(cp.returncode, 2, f"{args}: {cp.stderr}")
        self.assertEqual(self.bridge.requests, [])

    def test_district_anchor_validate_skip_existing_and_zones(self):
        bridge = self.bridge
        anchor_road = {"entity": {"index": 1, "version": 1}, "prefab": "Medium Road", "start": {"x": 210.0, "z": -100.0}, "end": {"x": 390.0, "z": -100.0}, "length": 180.0}
        bridge.route("GET", "/city/roads", {"totalMatches": 1, "returned": 1, "roads": [anchor_road]})

        def prefabs_route(ctx):
            query = ctx.params.get("query", "")
            allp = [{"name": "Medium Road", "type": "Road", "locked": False}, {"name": "Large Road", "type": "Road", "locked": False}, {"name": "Medium Road Locked", "type": "Road", "locked": True}]
            return {"category": "road", "totalMatches": len(allp), "returned": len(allp), "prefabs": [p for p in allp if query.lower() in p["name"].lower()]}

        bridge.route("GET", "/prefabs", prefabs_route)
        bridge.route("GET", "/prefabs/info", {"name": "Medium Road", "type": "Road", "locked": False, "network": {"segmentLength": 450.0}})
        bridge.route("GET", "/zones", {"zones": FULL_ZONES})
        existing = [
            {"road": {"index": 21, "version": 1}, "prefab": "Medium Road", "start": {"x": 0.0, "y": 0, "z": 144.0}, "end": {"x": 450.0, "y": 0, "z": 144.0}, "length": 450},
            {"road": {"index": 22, "version": 1}, "prefab": "Medium Road", "start": {"x": 0.0, "y": 0, "z": -144.0}, "end": {"x": 450.0, "y": 0, "z": -144.0}, "length": 450},
            {"road": {"index": 23, "version": 1}, "prefab": "Medium Road", "start": {"x": 155.0, "y": 0, "z": 150.0}, "end": {"x": 155.0, "y": 0, "z": -300.0}, "length": 450},
            {"road": {"index": 24, "version": 1}, "prefab": "Medium Road", "start": {"x": 170.0, "y": 0, "z": -75.0}, "end": {"x": 280.0, "y": 0, "z": -75.0}, "length": 110},
        ]
        bridge.route("GET", "/city/road-graph", {"area": {"x": 225, "z": -75, "radius": 1460}, "roadsMatched": len(existing), "roads": existing, "junctions": []})
        # zoned cell in block (0,0), occupied cell in block (2,2); free cells elsewhere
        cells = {"cellSize": 8, "zones": ["EU Residential Medium"], "count": 4, "cells": [[50, 50, 0, 0], [350, -200, -1, 1], [225, 75, -1, 0], [370, 75, -1, 0]]}
        bridge.route("GET", "/city/zoning/cells", cells)
        wd = self.tmpdir / "d-anchor"
        cp = self.run_tool("district.py", ["--workdir", str(wd), "--cols", "3", "--rows", "3", "--block", "150", "--max-segment", "600", "--road", "Medium Road", "--validate", "--skip-existing", "--zone-types", "res_med,com_low", "--zone-ratios", "70:30", "--profile", str(write_profile(self.tmpdir / "d-prof")), "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        steps = plan["steps"]
        # anchor: midpoint (300, -100) -> x0=0, z0=150
        self.assertEqual(plan["params"]["x0"], 0)
        self.assertEqual(plan["params"]["z0"], 150)
        self.assertEqual(plan["anchor"]["mode"], "longest_road")
        self.assertEqual(plan["x_lines"], [0, 150, 300, 450])
        self.assertEqual(plan["z_lines"], [150, 0, -150, -300])
        # validate tightened max segment to 450 and canonicalized the name
        self.assertEqual(plan["params"]["max_segment"], 450.0)
        self.assertEqual(plan["road"], "Medium Road")
        self.assertIn("max_segment_tightened", [w["code"] for w in plan["warnings"]])
        # existing-road filtering
        skipped_ids = {s["id"] for s in plan["skipped_existing"]}
        self.assertEqual(skipped_ids, {"r-ew00", "r-ew02", "r-ns01"})
        self.assertEqual(len(plan["skipped_existing"]), 3)
        road_steps = [s for s in steps if s["action"] == "road.connect"]
        self.assertEqual(len(road_steps), 5)
        self.assertEqual(sorted(s["id"] for s in road_steps), ["r-ew01", "r-ew03", "r-ns00", "r-ns02", "r-ns03"])
        # zoning: 9 blocks -> 6 left after existing zoning/roads removed
        zone_steps = [s for s in steps if s["action"] == "zone.rect"]
        self.assertEqual(len(zone_steps), 6)
        self.assertEqual(plan["zone_steps"], 6)
        zone_skipped = {s["id"]: s["reason"] for s in plan["zone_skipped"]}
        self.assertEqual(zone_skipped, {"z-00-00": "already_zoned", "z-02-02": "already_zoned", "z-01-01": "existing_road_in_block"})
        self.assertEqual(plan["step_count"], 11)
        # 3 columns at 70:30 -> 2 columns EU Residential Medium, 1 column EU Commercial Low (resolved through profile logical keys)
        self.assertEqual(plan["zones"]["types"], ["EU Residential Medium", "EU Commercial Low"])
        by_id = {s["id"]: s for s in zone_steps}
        self.assertEqual(by_id["z-00-01"]["params"]["zone"], "EU Residential Medium")
        self.assertEqual(by_id["z-02-01"]["params"]["zone"], "EU Commercial Low")
        for s in zone_steps:
            self.assertIs(s["params"]["overwrite"], False)
            self.assertGreaterEqual(s["params"]["x2"] - s["params"]["x1"], 8)
            self.assertGreaterEqual(s["params"]["z2"] - s["params"]["z1"], 8)
        for s in road_steps:
            self.assertEqual(s["params"]["prefab"], "Medium Road")
            self.assertEqual(s["params"]["snap"], 8)
        normalize_steps(steps)
        self.assertEqual(self.read_json(wd / "plan" / "steps.json"), steps)
        # every request was a GET; no geometry mutating call was made
        self.assertEqual(bridge.posts(), [])
        self.assertTrue(all(r["method"] == "GET" for r in bridge.requests))
        self.assertTrue(any(r["path"] == "/prefabs" for r in bridge.requests))
        self.assertTrue(any(r["path"] == "/city/road-graph" for r in bridge.requests))
        # the generated steps (roads + zone.rect) are accepted by runsteps --dry-run
        bridge.clear_requests()
        cp2 = self.run_tool("runsteps.py", ["--workdir", str(wd / "run"), "--queue", str(wd / "plan" / "steps.json"), "--dry-run", "--json"])
        self.assertEqual(cp2.returncode, 0, cp2.stderr)
        rplan = json.loads(cp2.stdout)
        self.assertEqual(rplan["total"], 11)
        self.assertEqual(rplan["steps"][0]["path"], "/build/road/connect")
        self.assertEqual(rplan["steps"][-1]["path"], "/build/zone")
        self.assertIs(rplan["steps"][-1]["params"]["overwrite"], False)
        self.assertEqual(bridge.posts(), [])
        self.assertEqual(sorted(r["path"] for r in bridge.requests), ["/ping", "/state"])

    def test_district_anchor_near_and_unknown_or_locked_prefabs_exit_3(self):
        bridge = self.bridge
        roads = [
            {"entity": {"index": 1, "version": 1}, "prefab": "Medium Road", "start": {"x": 0.0, "z": 0.0}, "end": {"x": 600.0, "z": 0.0}, "length": 600.0},
            {"entity": {"index": 2, "version": 1}, "prefab": "Medium Road", "start": {"x": 3000.0, "z": 3000.0}, "end": {"x": 3100.0, "z": 3000.0}, "length": 100.0},
        ]
        bridge.route("GET", "/city/roads", {"totalMatches": 2, "returned": 2, "roads": roads})
        cp = self.run_tool("district.py", ["--workdir", str(self.tmpdir / "d-near"), "--cols", "2", "--rows", "2", "--near", "3050,3000", "--json"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        plan = json.loads(cp.stdout)
        self.assertEqual(plan["anchor"]["mode"], "nearest_midpoint")
        self.assertEqual(plan["anchor"]["road_prefab"], "Medium Road")
        self.assertEqual((plan["params"]["x0"], plan["params"]["z0"]), (2850, 3150), "grid centred on the anchor midpoint (3050, 3000) and snapped to the 150 m lattice")
        self.assertEqual(bridge.posts(), [])
        # unknown road with --validate -> exit 3 and candidate names on stderr
        bridge.route("GET", "/prefabs", {"category": "road", "totalMatches": 2, "returned": 2, "prefabs": [{"name": "Large Road", "type": "Road", "locked": False}, {"name": "Locked Road", "type": "Road", "locked": True}]})
        cp = self.run_tool("district.py", ["--workdir", str(self.tmpdir / "d-bad"), "--x0", "0", "--z0", "0", "--road", "No Such Road", "--validate", "--json"])
        self.assertEqual(cp.returncode, 3)
        self.assertIn("Large Road", cp.stderr)
        self.assertFalse((self.tmpdir / "d-bad" / "plan" / "steps.json").exists())
        # locked road
        bridge.route("GET", "/prefabs", {"category": "road", "totalMatches": 1, "returned": 1, "prefabs": [{"name": "Locked Road", "type": "Road", "locked": True}]})
        bridge.route("GET", "/prefabs/info", {"name": "Locked Road", "type": "Road", "locked": True, "network": {}})
        cp = self.run_tool("district.py", ["--workdir", str(self.tmpdir / "d-bad"), "--x0", "0", "--z0", "0", "--road", "Locked Road", "--validate", "--json"])
        self.assertEqual(cp.returncode, 3)
        self.assertIn("locked", cp.stderr)
        # unknown / locked zone
        bridge.route("GET", "/zones", {"zones": FULL_ZONES})
        cp = self.run_tool("district.py", ["--workdir", str(self.tmpdir / "d-bad"), "--x0", "0", "--z0", "0", "--zone-types", "No Such Zone", "--json"])
        self.assertEqual(cp.returncode, 3)
        self.assertIn("EU Residential Medium", cp.stderr)
        cp = self.run_tool("district.py", ["--workdir", str(self.tmpdir / "d-bad"), "--x0", "0", "--z0", "0", "--zone-types", "Locked Future Zone", "--json"])
        self.assertEqual(cp.returncode, 3)
        self.assertIn("locked", cp.stderr)
        self.assertEqual(bridge.posts(), [])
        self.assertFalse((self.tmpdir / "d-bad" / "plan" / "steps.json").exists())

    def test_district_anchor_without_roads_exits_3(self):
        self.bridge.route("GET", "/city/roads", {"totalMatches": 0, "returned": 0, "roads": []})
        cp = self.run_tool("district.py", ["--workdir", str(self.tmpdir / "d-noroads"), "--cols", "2", "--rows", "2", "--json"])
        self.assertEqual(cp.returncode, 3)
        self.assertIn("anchor", cp.stderr)


# --------------------------------------------------------------------------- grow pure functions


class GrowPureTests(unittest.TestCase):
    ALL = {k: {"name": k} for k in ("res_low", "res_med", "res_high", "mixed", "com_low", "com_high", "office", "industry")}

    def ds(self, low=0, med=0, high=0, com=0, ind=0, off=0):
        return {"residential": {"low": low, "medium": med, "high": high}, "commercial": com, "industrial": ind, "office": off}

    def test_choose_zone_types_table(self):
        cases = [
            # (demand, unemployment, resolved, expected, label)
            (self.ds(low=100, med=0, high=0, com=10, ind=5, off=40), 9.5, self.ALL, ["office", "mixed", "res_low"], "normal mode"),
            (self.ds(low=100, med=0, high=0, com=40, ind=50, off=60), 10.1, self.ALL, ["industry", "office", "com_high", "com_low", "mixed"], "jobs mode (>10)"),
            (self.ds(low=100, med=50, high=70, com=40, ind=50, off=60), 15.0, self.ALL, ["industry", "office", "com_high", "com_low", "res_high", "res_med", "mixed"], "jobs mode full order"),
            (self.ds(low=100, med=0, high=0, com=40, ind=50, off=60), 10.0, self.ALL, ["office", "com_high", "com_low", "industry", "mixed", "res_low"], "unemployment exactly 10.0 is NOT jobs mode"),
            (self.ds(low=30, med=30, high=30, com=30, ind=30, off=30), 5.0, self.ALL, ["res_med", "com_low"], "values equal to threshold do not trigger; normal fallback"),
            (self.ds(), 5.0, self.ALL, ["res_med", "com_low"], "no demand -> normal fallback filtered by resolved"),
            (self.ds(), 11.0, self.ALL, ["com_low", "res_med"], "no demand -> jobs fallback order"),
            (self.ds(), 5.0, {"res_med": {}}, ["res_med"], "fallback drops missing keys"),
            (self.ds(), 5.0, {"mixed": {}}, [], "fallback keys missing -> empty"),
            (self.ds(high=90, low=90), 5.0, {}, [], "no resolved zones -> empty"),
            (self.ds(com=40, ind=50, off=60), 12.0, {"com_low": {}, "industry": {}}, ["industry", "com_low"], "jobs mode skips unresolved keys"),
            ({}, None, self.ALL, ["res_med", "com_low"], "missing unemployment and demand -> normal fallback"),
            (self.ds(med=31, com=31, low=31), 9.9, self.ALL, ["res_med", "com_high", "com_low", "mixed", "res_low"], "dedupe and order"),
        ]
        for demand, unemp, resolved, expected, label in cases:
            with self.subTest(label):
                self.assertEqual(grow.choose_zone_types(demand, unemp, resolved), expected)
        self.assertEqual(grow.choose_zone_types(self.ds(ind=40), 12.0, self.ALL, threshold=45.0), ["com_low", "res_med"], "threshold is configurable")

    def test_water_advice_thresholds_and_warnings(self):
        cases = [
            # fc, fu, sc, su -> (rec actions, warning codes)
            (100, 79, 100, 79, [], []),
            (100, 80, 100, 79, ["add_pump"], []),
            (100, 79, 100, 80, ["add_outlet"], []),
            (100, 80, 100, 80, ["add_pump", "add_outlet"], []),
            (100, 120, 100, 50, ["add_pump"], ["shortage_suspected"]),
            (100, 50, 100, 130, ["add_outlet"], ["shortage_suspected"]),
            (0, 50, 100, 50, [], ["water_capacity_zero", "shortage_suspected"]),
            (100, 50, 0, 0, [], ["sewage_capacity_zero"]),
            (0, 0, 0, 0, [], ["water_capacity_zero", "sewage_capacity_zero"]),
        ]
        for fc, fu, sc, su, actions, warns in cases:
            with self.subTest(fc=fc, fu=fu, sc=sc, su=su):
                adv = grow.water_advice(services_body(fc=fc, fu=fu, sc=sc, su=su))
                self.assertEqual([r["action"] for r in adv["recommendations"]], actions)
                self.assertEqual([w["code"] for w in adv["warnings"]], warns)
        adv = grow.water_advice(services_body(fc=100000, fu=85000, sc=100000, su=50000))
        self.assertAlmostEqual(adv["fresh_util"], 0.85)
        self.assertAlmostEqual(adv["sew_util"], 0.5)
        self.assertEqual(adv["recommendations"][0]["logical"], "pump")
        self.assertEqual(grow.water_advice({})["fresh_util"], None)
        self.assertEqual([w["code"] for w in grow.water_advice({})["warnings"]], ["water_capacity_zero", "sewage_capacity_zero"])

    def test_budget_breakdown_balance_and_imports(self):
        bb = grow.budget_breakdown(budget_body())
        self.assertEqual(bb["balance"], 256572)
        self.assertEqual(bb["imports"], {})
        self.assertEqual(bb["import_total"], 0)
        # balance missing -> income + negative expenses
        b = budget_body()
        del b["balance"]
        self.assertEqual(grow.budget_breakdown(b)["balance"], 1454009 - 1197437)
        # positive-expense convention -> subtracted
        self.assertEqual(grow.budget_breakdown({"totalIncome": 1000, "totalExpenses": 400})["balance"], 600)
        self.assertEqual(grow.budget_breakdown({"totalIncome": 1000, "totalExpenses": -400})["balance"], 600)
        self.assertIsNone(grow.budget_breakdown({"totalIncome": 1000})["balance"])
        self.assertIsNone(grow.budget_breakdown(None)["balance"])
        b = budget_body(expense_lines={"ImportElectricity": 1200, "ImportGarbageService": 300, "ImportWater": -50})
        bb = grow.budget_breakdown(b)
        self.assertEqual(bb["imports"], {"ImportElectricity": 1200, "ImportGarbageService": 300, "ImportWater": 50})
        self.assertEqual(bb["import_total"], 1550)
        # explicit balance field wins over recomputation
        self.assertEqual(grow.budget_breakdown({"totalIncome": 1, "totalExpenses": -1, "balance": 77})["balance"], 77)

    def test_critical_alerts_and_notification_categories(self):
        baseline = {"Water Notification": 1, "Sewage Notification": 1, "Electricity Notification": 1, "Powerline Not Connected - Low": 1, "Pipeline Not Connected": 2, "Pipeline Not Connected - Sewage": 1, "Air Pollution": 1, "Traffic Bottleneck Notification": 3, "No Road Access": 1, "Leveling Building": 4, "Turned Off": 3, "MissingUneducatedWorkers": 1}
        self.assertEqual(grow.critical_alert_types(baseline), {}, "ordinary service icons are not critical alerts")
        critical = {"NotEnoughWater": 2, "Polluted Water": 1, "Water Shortage": 1, "Sewage Overflow": 1, "No Electricity": 1, "Not Enough Electricity": 1, "Groundwater Pollution": 1, "Sick Citizens": 1, "Bankrupt": 1, "Mail Not Enough": 3, "Not Enough Workers": 2}
        self.assertEqual(grow.critical_alert_types(critical), {"NotEnoughWater": 2, "Polluted Water": 1, "Water Shortage": 1, "Sewage Overflow": 1, "No Electricity": 1, "Not Enough Electricity": 1, "Groundwater Pollution": 1, "Sick Citizens": 1, "Bankrupt": 1})
        self.assertEqual(grow.classify_notification_type("Water Notification"), "water")
        self.assertEqual(grow.classify_notification_type("Sewage Notification"), "water")
        self.assertEqual(grow.classify_notification_type("Pipeline Not Connected - Sewage"), "water")
        self.assertEqual(grow.classify_notification_type("Powerline Not Connected - Low"), "electricity")
        self.assertEqual(grow.classify_notification_type("Mail Not Enough"), "mail")
        self.assertEqual(grow.classify_notification_type("Post Service Not Enough"), "mail")
        self.assertEqual(grow.classify_notification_type("Healthcare Not Enough"), "healthcare")
        self.assertEqual(grow.classify_notification_type("Crime Rate High"), "police")
        self.assertEqual(grow.classify_notification_type("Fire Hazard"), "fire")
        self.assertEqual(grow.classify_notification_type("Garbage Piling Up"), "garbage")
        self.assertEqual(grow.classify_notification_type("Not Enough Park Space"), "leisure")
        self.assertEqual(grow.classify_notification_type("Parking Not Enough"), None, "'parking' must not be classified as a park")
        self.assertEqual(grow.classify_notification_type("MissingUneducatedWorkers"), None, "workforce notices are not education-service shortages")
        self.assertEqual(grow.classify_notification_type("MissingEducatedWorkers"), None)
        self.assertEqual(grow.classify_notification_type("Traffic Bottleneck Notification"), "traffic")
        self.assertEqual(grow.classify_notification_type("No Road Access"), "traffic")
        self.assertEqual(grow.classify_notification_type("Leveling Building"), None)
        cats = grow.notification_categories({"Mail Not Enough": 2, "Crime Rate High": 3, "Leveling Building": 9, "Turned Off": 1})
        self.assertEqual(set(cats), {"mail", "police"})
        self.assertEqual(cats["mail"]["count"], 2)
        self.assertEqual(cats["police"]["types"], {"Crime Rate High": 3})
        self.assertEqual(grow.notification_categories({"Mail Not Enough": 0}), {})

    def test_evaluate_gates_matrix(self):
        ok = grow.evaluate_gates(overview=overview_body(3000000), budget=budget_body(), notifications=notifications_body(), reserve=250000)
        self.assertIsNone(ok["hard_block"])
        self.assertTrue(ok["discretionary_ok"])
        self.assertTrue(all(ok[k]["ok"] for k in ("cash", "budget", "alerts", "imports")))
        low = grow.evaluate_gates(overview=overview_body(200000), budget=budget_body(), notifications=notifications_body(), reserve=250000)
        self.assertEqual(low["hard_block"], "reserve")
        self.assertTrue(low["would_pause_reserve"])
        self.assertFalse(low["discretionary_ok"])
        self.assertFalse(grow.evaluate_gates(overview=overview_body(250000), budget=budget_body(), notifications=notifications_body(), reserve=250000)["cash"]["ok"] is False, "money == reserve is allowed")
        self.assertEqual(grow.evaluate_gates(overview=overview_body(None), budget=budget_body(), notifications=notifications_body(), reserve=250000)["hard_block"], "reserve")
        deficit = grow.evaluate_gates(overview=overview_body(3000000), budget=budget_body(balance=-5000), notifications=notifications_body(), reserve=250000)
        self.assertEqual(deficit["hard_block"], "budget_deficit")
        self.assertTrue(deficit["budget"]["ok"] is False)
        self.assertEqual(grow.evaluate_gates(overview=overview_body(3000000), budget=budget_body(balance=-1), notifications=notifications_body(), reserve=250000, min_balance=-10)["hard_block"], None)
        self.assertEqual(grow.evaluate_gates(overview=overview_body(3000000), budget={"totalIncome": 100}, notifications=notifications_body(), reserve=250000)["hard_block"], "budget_unknown")
        alerts = grow.evaluate_gates(overview=overview_body(3000000), budget=budget_body(), notifications=notifications_body({"NotEnoughWater": 2}), reserve=250000)
        self.assertEqual(alerts["hard_block"], "critical_alerts")
        self.assertEqual(alerts["alerts"]["critical_total"], 2)
        self.assertEqual(grow.evaluate_gates(overview=overview_body(3000000), budget=budget_body(), notifications=notifications_body({"NotEnoughWater": 2}), reserve=250000, max_critical_alerts=2)["hard_block"], None)
        imports = grow.evaluate_gates(overview=overview_body(3000000), budget=budget_body(expense_lines={"ImportElectricity": 5000}), notifications=notifications_body(), reserve=250000)
        self.assertIsNone(imports["hard_block"])
        self.assertFalse(imports["imports"]["ok"])
        self.assertFalse(imports["discretionary_ok"])
        self.assertEqual(imports["imports"]["import_total"], 5000)
        self.assertTrue(grow.evaluate_gates(overview=overview_body(3000000), budget=budget_body(expense_lines={"ImportElectricity": 5000}), notifications=notifications_body(), reserve=250000, max_import_fees=5000)["imports"]["ok"], "equal to threshold is allowed")

    def test_build_recommendations_priority_and_evidence(self):
        snap = {
            "overview": overview_body(), "services": services_body(eimp=500, eexp=0), "budget": budget_body(expense_lines={"ImportElectricity": 5000, "ImportGarbageService": 300}),
            "notifications": notifications_body({"Mail Not Enough": 2, "Healthcare Not Enough": 1, "Crime Rate High": 1, "NotEnoughWater": 1, "MissingUneducatedWorkers": 3, "Leveling Building": 1}),
            "service_budgets": service_budgets_body(),
        }
        resolved = {"zones": {}, "services": {"pump": {"name": "Water Pump", "constructionCost": 250000}, "post": {"name": "Post Office", "constructionCost": 200000}, "clinic": {"name": "Small Clinic", "constructionCost": 400000}, "police": {"name": "Police Station", "constructionCost": 350000}}, "sites": {"pump": [{"x": -500, "z": 700}], "post": [{"x": 50, "z": 60}], "clinic": [{"x": 10, "z": 20}]}}
        info = grow.build_recommendations(snap, resolved)
        recs = info["recommendations"]
        priorities = [r["priority"] for r in recs]
        self.assertEqual(priorities, sorted(priorities))
        actions = [(r["kind"], r["action"], r["logical"]) for r in recs]
        self.assertEqual(actions[0], ("utilities", "add_pump", "pump"))
        self.assertEqual(actions[1], ("utilities", "add_power", "power"))
        self.assertEqual(actions[2], ("imports", "reduce_imports", None))
        service_actions = actions[3:]
        self.assertEqual(service_actions, [("service", "add_service", "clinic"), ("service", "add_service", "police"), ("service", "add_service", "post"), ("service", "add_service", "pump"), ("service", "add_service", "outlet")], "healthcare -> police -> mail -> water-service (pump, outlet); workforce and leveling notices ignored")
        by_logical = {r["logical"]: r for r in recs if r["logical"]}
        self.assertTrue(by_logical["pump"]["auto"]["capable"])
        self.assertEqual(by_logical["pump"]["auto"]["prefab"], "Water Pump")
        self.assertTrue(by_logical["pump"]["auto"]["needs_flag"])
        self.assertFalse(by_logical["outlet"]["auto"]["capable"], "no outlet sites in this resolved profile")
        self.assertFalse(by_logical["power"]["auto"]["capable"])
        self.assertTrue(by_logical["post"]["auto"]["capable"])
        self.assertFalse(by_logical["police"]["auto"]["capable"], "no police sites in this resolved profile")
        self.assertEqual(by_logical["post"]["auto"]["constructionCost"], 200000)
        post_evidence = by_logical["post"]["evidence"]
        self.assertEqual(post_evidence["notifications"]["count"], 2)
        self.assertEqual(len(post_evidence["targets"]), 2)
        self.assertEqual(post_evidence["targets"][0]["target"]["prefab"], "Post Office")
        self.assertEqual([b["name"] for b in post_evidence["service_budgets"]], ["Post Service"])
        clinic_ev = by_logical["clinic"]["evidence"]
        self.assertEqual(clinic_ev["service_budgets"][0]["name"], "Healthcare")
        imports_rec = next(r for r in recs if r["action"] == "reduce_imports")
        self.assertEqual(imports_rec["evidence"]["import_total"], 5300)
        self.assertFalse(imports_rec["auto"]["capable"])
        trim = imports_rec["evidence"]["budget_trim_suggestions"]
        self.assertIsInstance(trim, list)
        # without any profile nothing is auto-capable
        bare = grow.build_recommendations(snap, None)
        self.assertTrue(all(r["auto"]["capable"] is False for r in bare["recommendations"]))
        # water ratio below 80% and no imports -> no utility/imports recs
        calm_snap = {"overview": overview_body(), "services": services_body(fu=50000, su=50000, eimp=0), "budget": budget_body(), "notifications": notifications_body({"Leveling Building": 1}, []), "service_budgets": service_budgets_body()}
        calm = grow.build_recommendations(calm_snap, resolved)
        self.assertEqual(calm["recommendations"], [])
        # budget trim suggestions only for budgetPercent > 100
        sb = service_budgets_body()
        sb["services"][0]["budgetPercent"] = 120
        snap2 = dict(snap, service_budgets=sb)
        trim2 = next(r for r in grow.build_recommendations(snap2, resolved)["recommendations"] if r["action"] == "reduce_imports")["evidence"]["budget_trim_suggestions"]
        self.assertEqual(len(trim2), 1)
        self.assertEqual(trim2[0]["service"], "Post Service")
        self.assertAlmostEqual(trim2[0]["savings_if_100_estimate"], round(50000 * 20 / 120, 1))

    def test_tile_centroid_and_candidates(self):
        tiles = [
            make_tile(1, 0, 0, 1000, 1000, True), make_tile(2, 1000, 0, 2000, 1000, True),
            make_tile(3, 0, 1000, 1000, 2000, False), make_tile(4, 2000, 0, 3000, 1000, False),
            make_tile(5, 2000, 1000, 3000, 2000, False), make_tile(6, 5000, 5000, 6000, 6000, False),
            make_tile(7, 0, 1001.5, 1000, 2001.5, False), make_tile(8, 990, 1000, 1010, 2000, False),
        ]
        centroid = grow.tile_centroid(tiles)
        self.assertEqual(centroid, (1000.0, 500.0))
        cands = grow.tile_candidates(tiles, centroid)
        ids = [c["entity"]["index"] for c in cands]
        self.assertEqual(ids, [3, 4], "north tile (dist sqrt(500^2+1000^2)) then east tile (dist 1500); corner, far, gap>1 and overlap<=10 tiles excluded")
        self.assertEqual(cands[0]["distance"], 1118.0)
        self.assertEqual(cands[1]["distance"], 1500.0)
        self.assertEqual(cands[0]["entity"], {"index": 3, "version": 1})
        # a small gap (<=1 m) still counts as adjacent
        loose = [make_tile(1, 0, 0, 1000, 1000, True), make_tile(2, 0, 1000.5, 1000, 2000.5, False)]
        self.assertEqual([c["entity"]["index"] for c in grow.tile_candidates(loose)], [2])
        # overlap exactly 10 m does not count as adjacency; 10.6 m does
        base = [make_tile(1, 0, 0, 1000, 1000, True)]
        overlap10 = base + [make_tile(2, 990, 1000, 1010, 2000, False)]
        overlap106 = base + [make_tile(2, 989.4, 1000, 1010, 2000, False)]
        grown = [make_tile(1, 0, 0, 1000, 1000, True), make_tile(4, 0, 1000, 1000, 2000, True), make_tile(2, 0, 2000, 1010, 3000, False), make_tile(3, 1000, 1000, 2000, 2000, False)]
        self.assertEqual([c["entity"]["index"] for c in grow.tile_candidates(grown)], [3, 2], "owned centroid (500,1000): tile 3 at dist sqrt(1000^2+500^2) is nearer than tile 2 at 1500")
        self.assertEqual(grow.tile_candidates([], None), [])
        self.assertIsNone(grow.tile_centroid([make_tile(9, 0, 0, 100, 100, False)]))
        self.assertEqual(grow.tile_candidates(overlap10, (500, 500)), [])
        self.assertEqual([c["entity"]["index"] for c in grow.tile_candidates(overlap106, (500, 500))], [2])
        # duplicate distances tie-break on entity index
        tie = [make_tile(1, 0, 0, 1000, 1000, True), make_tile(9, 0, 1000, 1000, 2000, False), make_tile(3, 1000, 0, 2000, 1000, False)]
        self.assertEqual([c["entity"]["index"] for c in grow.tile_candidates(tie)], [3, 9])

    def _cells_grid(self, xs, zs, zone=-1, occ=0):
        return [[x, z, zone, occ] for z in zs for x in xs]

    def test_plan_zone_rects_only_free_cells_merge_and_types(self):
        # 7 free cells: the 3x3 grid minus (0,0) and (8,8) which are re-zoned below; other entries are non-free
        cells = [[x, z, -1, 0] for z in (0, 8, 16) for x in (0, 8, 16) if not ((x, z) == (0, 0) or (x, z) == (8, 8))]
        cells += [[8, -8, 0, 1], [24, 0, 1, 0], [-100, -100, -1, 1], [0, 0, 0, 0], [8, 8, 2, 0]]
        plan = grow.plan_zone_rects(cells, cell_size=8.0, types=["TypeA"], bins_m=150.0, min_free_cells=5, max_fields=10, max_ops=400)
        self.assertEqual(plan["free_cells_total"], 7, "only zone==-1 and occupied==0 count as free")
        rects = plan["rects"]
        # z=0: x = 8, 16 -> run 8..16 ; z=8: x=0,16 -> two runs (0..0) and (16..16) ; z=16: 0,8,16 -> 0..16
        # merged only when x-range identical on adjacent rows: z=0 run 8..16 does not match z=8 runs; z=8 16..16 does not match z=16 0..16
        self.assertEqual(len(rects), 4)
        self.assertEqual(plan["fields_considered"], 1)
        for r in rects:
            self.assertIs(r["overwrite"], False)
            self.assertEqual(r["zone"], "TypeA")
            self.assertGreaterEqual(r["x2"] - r["x1"], 8.0)
            self.assertGreaterEqual(r["z2"] - r["z1"], 8.0)
            # every rectangle stays on whole cell boundaries (x-4 .. x+4 around cell centres)
            self.assertEqual((r["x1"] + 4) % 8, 0)
            self.assertEqual((r["x2"] - 4) % 8, 0)
        normalized = {(r["x1"], r["z1"], r["x2"], r["z2"]): r for r in rects}
        self.assertIn((4, -4, 20, 4), normalized, "z=0 row with x=8,16 -> [-4..20] x [-4..4]")
        self.assertEqual(normalized[(4, -4, 20, 4)]["free_cells_in_rect"], 2)
        self.assertIn((-4, 12, 20, 20), normalized, "z=16 row with x=0,8,16")
        self.assertEqual(normalized[(-4, 12, 20, 20)]["free_cells_in_rect"], 3)
        # no rectangle covers a non-free cell centre
        forbidden = [(8, -8), (24, 0), (-100, -100), (0, 0), (8, 8), (24, 16)]  # lattice-aligned non-free cells around the runs
        for r in rects:
            for fx, fz in forbidden:
                self.assertFalse(r["x1"] <= fx <= r["x2"] and r["z1"] <= fz <= r["z2"], f"rect {r} covers non-free cell ({fx},{fz})")

        # complete 4x4 block merges into one 32x32 rectangle; smaller bins and max_fields / type rotation
        b1 = self._cells_grid([1000 + 8 * i for i in range(4)], [1000 + 8 * j for j in range(4)])       # 16 cells, bin (6,6)
        b2 = self._cells_grid([1300 + 8 * i for i in range(4)], [1000 + 8 * j for j in range(3)])       # 12 cells, bin (8,6)
        b3 = self._cells_grid([1600 + 8 * i for i in range(2)], [1000 + 8 * j for j in range(2)])       # 4 cells, too small
        plan2 = grow.plan_zone_rects(b1 + b2 + b3, cell_size=8.0, types=["Res", "Com"], bins_m=150.0, min_free_cells=12, max_fields=10, max_ops=400)
        self.assertEqual(plan2["free_cells_total"], 32)
        self.assertEqual(plan2["buckets_total"], 3)
        self.assertEqual(plan2["fields_considered"], 2)
        self.assertEqual([r["zone"] for r in plan2["rects"]], ["Res", "Com"], "ordered by free-cell count desc; types rotate per kept bucket")
        r0 = plan2["rects"][0]
        self.assertEqual((r0["x1"], r0["z1"], r0["x2"], r0["z2"], r0["free_cells_in_rect"]), (996, 996, 1028, 1028, 16))
        r1 = plan2["rects"][1]
        self.assertEqual((r1["x1"], r1["z1"], r1["x2"], r1["z2"], r1["free_cells_in_rect"]), (1296, 996, 1328, 1020, 12))
        plan3 = grow.plan_zone_rects(b1 + b2 + b3, cell_size=8.0, types=["Res", "Com"], bins_m=150.0, min_free_cells=12, max_fields=1, max_ops=400)
        self.assertEqual(len(plan3["rects"]), 1)
        plan4 = grow.plan_zone_rects(b1 + b2 + b3, cell_size=8.0, types=["Res", "Com"], bins_m=150.0, min_free_cells=12, max_fields=10, max_ops=1)
        self.assertTrue(plan4["truncated"])
        self.assertEqual(len(plan4["rects"]), 1)
        self.assertEqual([w["code"] for w in plan4["warnings"]], ["max_ops_reached"])
        # no types -> no rectangles; malformed cells skipped
        self.assertEqual(grow.plan_zone_rects(b1, types=[])["rects"], [])
        bad = grow.plan_zone_rects([[1, 2], ["x", 3, -1, 0], [1, 2, -1, 0], b1[0]], cell_size=8.0, types=["A"], min_free_cells=1)
        self.assertEqual(bad["skipped_cells"], 2)
        self.assertEqual(bad["free_cells_total"], 2)
        # steps are runsteps-compatible
        steps = grow.zone_rects_to_steps(plan2["rects"])
        normalize_steps(steps)
        self.assertEqual(steps[0]["action"], "zone.rect")
        self.assertIs(steps[0]["params"]["overwrite"], False)
        self.assertEqual(steps[0]["params"]["zone"], "Res")

    def test_profile_loader_and_resolution_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            with self.assertRaises(ValueError):
                grow.load_profile(p / "missing.json")
            (p / "bad.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                grow.load_profile(p / "bad.json")
            (p / "bad2.json").write_text(json.dumps({"zones": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                grow.load_profile(p / "bad2.json")
            (p / "bad3.json").write_text(json.dumps({"water": {"pump_sites": [{"x": "a", "z": 1}]}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                grow.load_profile(p / "bad3.json")
            (p / "ok.json").write_text(json.dumps({"zones": {"res_med": "EU Residential Medium", "empty": ""}, "services": {"post": "Post Office", "clinic": "", "weird": 5}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                grow.load_profile(p / "ok.json")  # service value must be a string
            (p / "ok2.json").write_text(json.dumps({"zones": {"res_med": "EU Residential Medium", "empty": "", "n": None}, "services": {"post": "Post Office", "clinic": ""}, "sites": {"post": [[1, 2], {"x": 3, "z": 4}]}, "water": {"pump_sites": [{"x": 5, "z": 6}]}}), encoding="utf-8")
            prof = grow.load_profile(p / "ok2.json")
            self.assertEqual(prof["zones"], {"res_med": "EU Residential Medium"})
            self.assertEqual(prof["services"], {"post": "Post Office"})
            self.assertEqual(prof["sites"]["post"], [{"x": 1, "z": 2}, {"x": 3, "z": 4}])
            self.assertEqual(prof["sites"]["pump"], [{"x": 5, "z": 6}])
            self.assertEqual(GROW_PRICES["Post Office"] > 0, True)
        self.assertFalse(grow.GrowOptions().apply)
        self.assertEqual(grow.GrowOptions().rounds, 1)
        self.assertEqual(grow.DEFAULT_SLEEP_S, 60.0)
        self.assertEqual(grow.DEFAULT_CHECKPOINT_EVERY, 3)


# --------------------------------------------------------------------------- grow CLI: dry-run


class GrowDryRunTests(GrowthCase):
    def run_grow(self, *args, workdir=None, profile=True, timeout=90):
        args = list(args)
        wd = workdir or self.workdir
        full = ["--workdir", str(wd)]
        if profile:
            full += ["--profile", str(self.profile)]
        full += args
        return self.run_tool("grow.py", full, timeout=timeout)

    def setUp(self):
        super().setUp()
        self.profile = write_profile(self.tmpdir)
        install_grow_routes(self.bridge)

    def test_grow_default_is_dry_run_zero_posts_and_full_evidence(self):
        cp = self.run_grow("--json", "--no-fsync")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [], "grow without --apply must never POST")
        self.assertTrue(self.bridge.requests)
        self.assertTrue(all(r["method"] == "GET" for r in self.bridge.requests))
        status = json.loads(cp.stdout)
        self.assertEqual(status["schema"], "cs2-helpers/status-v1")
        self.assertEqual(status["tool"], "grow")
        self.assertEqual(status["state"], "done")
        ts = status["tool_specific"]
        self.assertTrue(ts["dry_run"])
        self.assertFalse(ts["apply"])
        self.assertEqual(ts["grow_rounds_done"], 1)
        self.assertEqual(ts["tiles_bought"], 0)
        self.assertIsNone(status["blocked"])
        on_disk = self.read_json(self.workdir / "status.json")
        self.assertEqual(on_disk["run_id"], status["run_id"])
        self.assertEqual(on_disk["state"], "done")
        # round evidence file
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertEqual(rec["schema"], "cs2-helpers/grow-round-v1")
        self.assertTrue(rec["dry_run"])
        self.assertFalse(rec["apply"])
        self.assertEqual(rec["state"], "done")
        self.assertEqual(rec["exit_code"], 0)
        self.assertEqual(rec["mode"], "full")
        for key in ("cash", "budget", "alerts", "imports"):
            self.assertTrue(rec["gates"][key]["ok"], key)
        self.assertTrue(rec["gates"]["discretionary_ok"])
        self.assertIsNone(rec["would_stop"])
        self.assertFalse(rec["would_pause_reserve"])
        self.assertTrue(rec["line"].startswith("R1 POP 11321 MONEY 3000000 HAPPY 76.5 UNEMP 9.5% DEMAND res(l/m/h)=(100,40,0) com=55 ind=12 off=7 WATER 85000/100000 SEWAGE 50000/100000"), rec["line"])
        self.assertEqual(rec["snapshot"]["budget_breakdown"]["import_total"], 0)
        self.assertEqual(rec["popup"]["blocking"], False)
        # profile resolution
        self.assertEqual(rec["profile_resolved"]["zones"]["res_med"], {"name": "EU Residential Medium", "areaType": "Residential", "office": False})
        self.assertEqual(rec["profile_resolved"]["services"]["pump"]["constructionCost"], 250000)
        self.assertEqual(rec["profile_resolved"]["services"]["post"]["name"], "Post Office")
        self.assertEqual(rec["warnings"], [])
        # recommendations in priority order with provenance
        recs = rec["recommendations"]
        self.assertEqual([(r["kind"], r["action"], r["logical"]) for r in recs], [("utilities", "add_pump", "pump"), ("service", "add_service", "clinic"), ("service", "add_service", "police"), ("service", "add_service", "post")])
        self.assertTrue(recs[0]["auto"]["capable"])
        self.assertTrue(recs[3]["auto"]["capable"])
        self.assertEqual(recs[0]["evidence"]["freshCapacity"], 100000)
        # actions: all planned / skipped, none executed
        self.assertTrue(all(not a.get("ok") for a in rec["actions"]), "dry-run actions must never be marked ok/executed")
        by_phase = {}
        for a in rec["actions"]:
            by_phase.setdefault(a["phase"], []).append(a)
        self.assertEqual(len(by_phase["utilities"]), 1)
        self.assertTrue(by_phase["utilities"][0]["skipped"])
        self.assertEqual(by_phase["utilities"][0]["skip_reason"], "requires --allow-water-actions")
        self.assertEqual([a["logical"] for a in by_phase["services"]], ["clinic", "police", "post"])
        self.assertTrue(all(a["planned"] and a["logical"] in ("clinic", "police", "post") for a in by_phase["services"]))
        self.assertEqual(by_phase["services"][0]["prefab"], "Small Clinic")
        # zoning plan
        zones = rec["zones"]
        self.assertTrue(zones["planned"])
        self.assertFalse(zones["executed"])
        self.assertEqual(zones["types"], ["EU Residential Medium", "CCP6 Commercial Low", "EU Commercial Low", "EU Residential Mixed Old Town", "EU Residential Low"])
        self.assertEqual(zones["logical_types"], ["res_med", "com_high", "com_low", "mixed", "res_low"])
        self.assertEqual(zones["rects_planned"], 1)
        r0 = zones["rects"][0]
        self.assertEqual((r0["x1"], r0["z1"], r0["x2"], r0["z2"], r0["zone"], r0["free_cells_in_rect"], r0["overwrite"]), (996, 996, 1028, 1028, "EU Residential Medium", 16, False))
        self.assertEqual(zones["steps"][0]["action"], "zone.rect")
        self.assertIs(zones["steps"][0]["params"]["overwrite"], False)
        normalize_steps(zones["steps"])
        zp = next(a for a in rec["actions"] if a["phase"] == "zones")
        self.assertTrue(zp["planned"])
        self.assertEqual(zp["rects"], 1)
        # tiles plan
        tiles = rec["tiles"]
        self.assertTrue(tiles["planned"])
        self.assertEqual(tiles["batch_size"], 2)
        self.assertEqual(tiles["would_buy"], ["1:1", "3:1"])
        self.assertEqual(tiles["candidates"], 2, "north and east only: the diagonal-corner tile is not orthogonally adjacent")
        tp = next(a for a in rec["actions"] if a["phase"] == "tiles")
        self.assertEqual(tp["tiles"], ["1:1", "3:1"])
        self.assertTrue(tp["planned"])
        self.assertIn("tiles=1:1;3:1", tp["detail"])
        # checkpoint not due on round 1
        self.assertIsNone(rec["checkpoint"])
        # events
        names = [e["event"] for e in self.read_events()]
        for expected in ("lock.acquired", "run.start", "preflight", "grow.snapshot", "grow.round.start", "grow.round.end", "run.end"):
            self.assertIn(expected, names)
        self.assertNotIn("grow.placed", names)
        self.assertTrue((self.workdir / "run.log").exists())

    def test_grow_dry_run_explicit_flag_and_speed_plan(self):
        cp = self.run_grow("--json", "--no-fsync", "--dry-run", "--speed", "4", "--cycles" if False else "--rounds", "1")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        speed_action = next(a for a in rec["actions"] if a["phase"] == "speed")
        self.assertTrue(speed_action["planned"])
        self.assertIn("/sim/control?speed=4", speed_action["detail"])
        self.assertEqual(rec["gates"]["cash"]["money"], 3000000)

    def test_grow_dry_run_reserve_and_budget_gates(self):
        # money below reserve: dry-run exits 0, records would_pause_reserve, zero POST
        self.bridge.route("GET", "/city/overview", overview_body(200000))
        cp = self.run_grow("--json", "--no-fsync")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertTrue(rec["would_pause_reserve"])
        self.assertEqual(rec["would_stop"], "reserve")
        self.assertFalse(rec["gates"]["cash"]["ok"])
        self.assertTrue(all(a.get("planned") for a in rec["actions"]), "only the 'would pause' gate note may be planned")
        self.assertEqual(rec["actions"][-1]["phase"], "gate")
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "done")
        self.assertTrue(status["tool_specific"]["would_pause_reserve"])

    def test_grow_dry_run_budget_deficit_and_critical_alerts(self):
        install_grow_routes(self.bridge, budget=budget_body(balance=-5000))
        cp = self.run_grow("--json", "--no-fsync")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertEqual(rec["would_stop"], "budget_deficit")
        self.assertEqual(rec["gates"]["hard_block"], "budget_deficit")
        self.assertIsNone(rec["tiles"])
        self.assertIsNone(rec["zones"])
        # critical alerts
        wd2 = self.tmpdir / "wd-alerts"
        install_grow_routes(self.bridge, notifications=notifications_body({"NotEnoughWater": 2, "Mail Not Enough": 1}))
        cp = self.run_grow("--json", "--no-fsync", workdir=wd2)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        rec = self.read_json(wd2 / "rounds" / "round-0001.json")
        self.assertEqual(rec["would_stop"], "critical_alerts")
        self.assertEqual(rec["gates"]["alerts"]["critical_types"], {"NotEnoughWater": 2})
        # raising --max-critical-alerts lets the dry-run continue to the planning stages
        wd3 = self.tmpdir / "wd-alerts-ok"
        cp = self.run_grow("--json", "--no-fsync", "--max-critical-alerts", "2", workdir=wd3)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rec = self.read_json(wd3 / "rounds" / "round-0001.json")
        self.assertIsNone(rec["would_stop"])
        self.assertTrue(rec["tiles"]["planned"])

    def test_grow_dry_run_import_fee_gate_blocks_discretionary_growth(self):
        install_grow_routes(self.bridge, budget=budget_body(expense_lines={"ImportElectricity": 5000, "ImportGarbageService": 300}), services=services_body(fu=50000, su=50000, eimp=500, eexp=0))
        cp = self.run_grow("--json", "--no-fsync")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertEqual(rec["gates"]["imports"]["import_total"], 5300)
        self.assertFalse(rec["gates"]["imports"]["ok"])
        self.assertFalse(rec["gates"]["discretionary_ok"])
        self.assertEqual(rec["would_stop"], "import_fees")
        self.assertIsNone(rec["tiles"], "no tile plan while imports exceed the threshold")
        self.assertIsNone(rec["zones"], "no zoning plan while imports exceed the threshold")
        self.assertFalse(any(a["phase"] == "services" for a in rec["actions"]), "no service actions while imports exceed the threshold")
        acts = [(a.get("phase"), a.get("action"), a.get("skipped"), a.get("detail", "")[:60]) for a in rec["actions"]]
        self.assertTrue(any(p == "utilities" and act == "add_power" for p, act, _s, _d in acts), acts)
        self.assertEqual(rec["actions"][-1]["phase"], "gate")
        # a threshold above the import total lets the plan continue
        wd2 = self.tmpdir / "wd-imp-ok"
        cp = self.run_grow("--json", "--no-fsync", "--max-import-fees", "6000", workdir=wd2)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rec = self.read_json(wd2 / "rounds" / "round-0001.json")
        self.assertIsNone(rec["would_stop"])
        self.assertTrue(rec["gates"]["discretionary_ok"])

    def test_grow_dry_run_popup_and_allow_water_plan(self):
        self.bridge.route("GET", "/state", state_body(paused=True, forced="popup"))
        self.bridge.route("GET", "/ui/popups", {"blockingPopupsEnabled": True, "autoDismissDuringRuns": False, "pendingMilestonePopup": None, "pendingSignaturePopups": [], "forcedPause": "popup"})
        cp = self.run_grow("--json", "--no-fsync", "--allow-water-actions")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [], "dry-run never dismisses popups")
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertTrue(rec["popup"]["blocking"])
        self.assertTrue(rec["popup"]["would_dismiss"])
        pump_action = next(a for a in rec["actions"] if a.get("logical") == "pump")
        self.assertTrue(pump_action["planned"])
        self.assertIn("shoreline dryRun", pump_action["detail"])
        self.assertIn("/build/place/shoreline", pump_action["detail"])
        self.assertEqual(pump_action["site"], {"x": -500, "z": 700})

    def test_grow_dry_run_profile_warnings_and_no_zone_types(self):
        prof = write_profile(self.tmpdir, name="bad-profile.json", zones={"res_med": "No Such Zone", "com_low": "Locked Future Zone", "res_high": "EU Residential High"}, services={"clinic": "Locked Clinic", "post": "Nonexistent Post"})
        # make a locked clinic prefab visible
        def prefabs_route(ctx):
            q = str(ctx.params.get("query") or "")
            if q == "Locked Clinic":
                return {"category": "building", "totalMatches": 1, "returned": 1, "prefabs": [{"name": "Locked Clinic", "type": "Building", "locked": True}]}
            return {"category": "building", "totalMatches": 0, "returned": 0, "prefabs": []}
        self.bridge.route("GET", "/prefabs", prefabs_route)
        cp = self.run_grow("--json", "--no-fsync", "--profile", str(prof), profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        codes = [w["code"] for w in rec["warnings"]]
        self.assertIn("profile_zone_missing", codes)
        self.assertIn("profile_zone_locked", codes)
        self.assertIn("profile_service_locked", codes)
        self.assertIn("profile_service_missing", codes)
        self.assertIn("no_zone_types", codes)
        self.assertEqual(rec["zones"]["planned"], False)
        self.assertEqual(rec["zones"]["reason"], "no_zone_types")
        self.assertEqual(list(rec["profile_resolved"]["zones"]), ["res_high"], "res_high resolved but demand.high is 0, so nothing is selected -> no_zone_types")
        self.assertEqual(rec["profile_resolved"]["services"], {})
        # without any profile the dry run works too and never zones
        wd2 = self.tmpdir / "wd-noprofile"
        cp = self.run_grow("--json", "--no-fsync", profile=False, workdir=wd2)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rec2 = self.read_json(wd2 / "rounds" / "round-0001.json")
        self.assertEqual(rec2["zones"]["reason"], "no_zone_types")
        self.assertTrue(rec2["tiles"]["planned"])
        self.assertEqual(self.bridge.posts(), [])

    def test_grow_dry_run_multiple_rounds_no_sleep(self):
        cp = self.run_grow("--json", "--no-fsync", "--rounds", "2", "--sleep", "30", "--checkpoint-every", "2")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        self.assertTrue((self.workdir / "rounds" / "round-0001.json").exists())
        rec2 = self.read_json(self.workdir / "rounds" / "round-0002.json")
        self.assertTrue(rec2["checkpoint"]["planned"])
        self.assertEqual(rec2["checkpoint"]["name"].split("-r")[-1], "2")
        status = json.loads(cp.stdout)
        self.assertEqual(status["tool_specific"]["grow_rounds_done"], 2)
        self.assertEqual(status["state"], "done")

    def test_zone_max_fields_zero_is_unlimited_cli_boundary(self):
        # two bins qualify for zoning: 16 free cells at bin (6,6) and 12 free cells at bin (8,6)
        cells = []
        for i in range(4):
            for j in range(4):
                cells.append([1000 + 8 * i, 1000 + 8 * j, -1, 0])
        for i in range(4):
            for j in range(3):
                cells.append([1300 + 8 * i, 1000 + 8 * j, -1, 0])
        install_grow_routes(self.bridge, cells={"cellSize": 8, "zones": ["EU Residential Medium"], "count": len(cells), "cells": cells})
        wd = self.tmpdir / "wd-unlimited"
        cp = self.run_grow("--json", "--no-fsync", "--zone-max-fields", "0", workdir=wd)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [], "dry-run with --zone-max-fields 0 still sends zero POSTs")
        rec = self.read_json(wd / "rounds" / "round-0001.json")
        zones = rec["zones"]
        self.assertTrue(zones["planned"])
        self.assertEqual((zones["fields_considered"], zones["rects_planned"]), (2, 2), "0 = unlimited: both qualifying bins are planned")
        self.assertEqual([r["zone"] for r in zones["rects"]], ["EU Residential Medium", "CCP6 Commercial Low"], "types rotate per kept bucket, ordered by free-cell count")
        self.assertEqual([r["free_cells_in_rect"] for r in zones["rects"]], [16, 12])
        status = json.loads(cp.stdout)
        self.assertEqual(status["tool_specific"]["zones"]["rects_planned"], 2)
        self.assertNotIn("max_ops_reached", [w["code"] for w in rec["warnings"]], "0 is not treated as a zero rectangle cap")
        # the same fixture with --zone-max-fields 1 caps the plan at one bin
        wd1 = self.tmpdir / "wd-one"
        cp = self.run_grow("--json", "--no-fsync", "--zone-max-fields", "1", workdir=wd1)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rec1 = self.read_json(wd1 / "rounds" / "round-0001.json")
        self.assertEqual((rec1["zones"]["fields_considered"], rec1["zones"]["rects_planned"]), (1, 1))
        self.assertEqual(rec1["zones"]["rects"][0]["zone"], "EU Residential Medium")
        self.assertEqual(self.bridge.posts(), [])
        # boundaries: negative and > 10000 are usage errors with zero requests
        self.bridge.clear_requests()
        for bad in ("-1", "10001"):
            cp = self.run_grow("--zone-max-fields", bad, workdir=self.tmpdir / f"wd-bad-{bad}")
            self.assertEqual(cp.returncode, 2, cp.stderr)
            self.assertIn("--zone-max-fields must be between 0 and 10000", cp.stderr)
        self.assertEqual(self.bridge.requests, [])
        # help text agrees with the accepted range
        help_cp = self.run_tool("grow.py", ["--help"], bridge_url=False)
        help_text = " ".join(help_cp.stdout.split())
        self.assertIn("Max 150 m bins zoned per round, 0-10000; 0 = unlimited (default 10)", help_text)

    def test_example_profile_template_flags_com_high_placeholder(self):
        example = HELPERS / "profiles" / "example.json"
        wd = self.tmpdir / "wd-example"
        cp = self.run_grow("--json", "--no-fsync", "--profile", str(example), workdir=wd, profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [], "dry-run with the example template sends zero POSTs")
        rec = self.read_json(wd / "rounds" / "round-0001.json")
        missing = [w for w in rec["warnings"] if w["code"] == "profile_zone_missing"]
        self.assertEqual([(w["key"], w["name"]) for w in missing], [("com_high", "CHANGE_ME_commercial_high")], "a copied template visibly fails resolution for com_high until the real zone name is filled in")
        self.assertNotIn("com_high", rec["profile_resolved"]["zones"])
        self.assertIn("com_low", rec["profile_resolved"]["zones"])
        self.assertEqual(rec["profile_resolved"]["zones"]["com_low"]["name"], "EU Commercial Low")
        self.assertTrue(rec["zones"]["planned"])
        self.assertNotIn("CCP6 Commercial Low", [r["zone"] for r in rec["zones"]["rects"]] if rec["zones"].get("rects") else [])
        self.assertEqual(rec["profile_resolved"]["services"], {}, "empty service strings are ignored")

    def test_grow_usage_errors_send_zero_requests(self):
        for args in (["--rounds", "0"], ["--rounds", "51"], ["--apply", "--dry-run"], ["--speed", "warp"], ["--speed", "9"], ["--tiles-batch", "0"], ["--mode", "turbo"], ["--max-import-fees", "-1"], ["--apply", "--reserve", "-5"]):
            cp = self.run_grow(*args)
            self.assertEqual(cp.returncode, 2, f"{args}: {cp.stderr}")
        cp = self.run_tool("grow.py", ["--json"])  # no workdir at all
        self.assertEqual(cp.returncode, 2)
        cp = self.run_grow("--profile", str(self.tmpdir / "does-not-exist.json"), profile=False)
        self.assertEqual(cp.returncode, 2)
        bad = self.tmpdir / "badprof.json"
        bad.write_text("{oops", encoding="utf-8")
        cp = self.run_grow("--profile", str(bad), profile=False)
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(self.bridge.requests, [], "usage errors must not contact the bridge")

    def test_grow_lock_held_exits_4_without_requests(self):
        self.workdir.mkdir(parents=True)
        (self.workdir / ".lock").write_text(json.dumps({"pid": os.getpid(), "tool": "autopilot", "run_id": "other", "started_at": "2026-01-01T00:00:00+00:00"}), encoding="utf-8")
        (self.workdir / "status.json").write_text('{"owner":"other"}', encoding="utf-8")
        cp = self.run_grow("--json", "--no-fsync")
        self.assertEqual(cp.returncode, 4)
        self.assertEqual(self.bridge.requests, [])
        sentinel = json.loads(cp.stdout)
        self.assertEqual(sentinel["blocked"]["kind"], "lock_held")
        self.assertFalse(sentinel["persisted"])
        self.assertEqual(json.loads((self.workdir / "status.json").read_text(encoding="utf-8")), {"owner": "other"}, "owner's status.json untouched")
        self.assertTrue((self.workdir / ".lock").exists())

    def test_grow_preflight_no_city_exits_3(self):
        self.bridge.route("GET", "/state", state_body(city=False, mode="MainMenu"))
        cp = self.run_grow("--json", "--no-fsync", "--apply")
        self.assertEqual(cp.returncode, 3)
        self.assertEqual(self.bridge.posts(), [])
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "failed")
        self.assertIn("preflight failed", status["message"])


# --------------------------------------------------------------------------- grow CLI: apply (fake bridge only!)


class GrowApplyTests(GrowthCase):
    def setUp(self):
        super().setUp()
        self.profile = write_profile(self.tmpdir)

    def run_grow(self, *args, workdir=None, profile=True, timeout=90):
        wd = workdir or self.workdir
        full = ["--workdir", str(wd)]
        if profile:
            full += ["--profile", str(self.profile)]
        full += list(args)
        return self.run_tool("grow.py", full, timeout=timeout)

    def test_apply_happy_path_priority_guarded_actions_and_halving(self):
        bridge = self.bridge
        install_grow_routes(bridge)
        holder = {}

        def tiles_buy(ctx):
            p = ctx.params["tiles"]
            count = len([x for x in p.split(";") if x])
            if count >= 2:
                return (409, {"error": "tile purchase refused by the game: not enough money (need more for this batch)"})
            return {"purchased": 1, "tiles": [{"index": 1, "version": 1}], "cost": 1000, "moneyAfter": 3999000, "permitsRemaining": 2}

        def save_route(ctx):
            holder["name"] = ctx.params.get("name")
            return {"saving": True, "name": holder["name"], "note": "async"}

        def saves_route(ctx):
            saves = [{"name": holder["name"], "cityName": "Testville"}] if holder.get("name") else []
            return {"count": len(saves), "saves": saves}

        bridge.route("POST", "/sim/control", grow_ok_response("/sim/control"))
        bridge.route("POST", "/build/place/shoreline", grow_ok_response("/build/place/shoreline"))
        bridge.route("POST", "/build/place", grow_ok_response("/build/place"))
        bridge.route("POST", "/build/zone", grow_ok_response("/build/zone"))
        bridge.route("POST", "/city/tiles/buy", tiles_buy)
        bridge.route("POST", "/game/save", save_route)
        bridge.route("GET", "/game/saves", saves_route)
        # grow's checkpoint save runs runsteps.QueueRunner -> it preflights /ping and /state (fake defaults are fine)
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--speed", "4", "--checkpoint-every", "1", "--allow-water-actions", "--tiles-batch", "4", "--save-confirm-wait-s", "0.05", "--save-confirm-timeout-s", "0.4", "--save-confirm-interval-s", "0.02")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["tool"], "grow")
        ts = status["tool_specific"]
        self.assertTrue(ts["apply"])
        self.assertFalse(ts["dry_run"])
        self.assertEqual(ts["tiles_bought"], 1)
        self.assertEqual(ts["zones"]["ok"], 1)
        self.assertEqual(ts["zones"]["failed"], 0)
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertFalse(rec["dry_run"])
        self.assertTrue(rec["apply"])
        self.assertEqual(rec["state"], "done")
        self.assertEqual(rec["exit_code"], 0)
        self.assertTrue(all(rec["gates"][k]["ok"] for k in ("cash", "budget", "alerts", "imports")))
        # ---- POST sequence: speed -> pump preview/placement -> services -> zones -> tiles (halving) -> save
        posts = bridge.posts()
        self.assertEqual([p["path"] for p in posts], ["/sim/control", "/build/place/shoreline", "/build/place/shoreline", "/build/place", "/build/place", "/build/place", "/build/zone", "/city/tiles/buy", "/city/tiles/buy", "/game/save"])
        self.assertEqual(posts[0]["params"], {"speed": "4"})
        preview, place_pump = posts[1], posts[2]
        self.assertEqual(preview["params"].get("dryRun"), "true")
        self.assertEqual(preview["params"].get("prefab"), "Water Pump")
        self.assertEqual((preview["params"].get("x"), preview["params"].get("z")), ("-500", "700"))
        self.assertNotIn("dryRun", place_pump["params"])
        self.assertEqual(place_pump["params"], {"prefab": "Water Pump", "x": "-500", "z": "700"})
        placed = [(p["params"]["prefab"], p["params"]["x"], p["params"]["z"]) for p in posts[3:6]]
        self.assertEqual(placed, [("Small Clinic", "10", "20"), ("Police Station", "30", "40"), ("Post Office", "50", "60")])
        zone_posts = [p for p in posts if p["path"] == "/build/zone"]
        self.assertEqual(len(zone_posts), 1)
        self.assertEqual(zone_posts[0]["params"], {"zone": "EU Residential Medium", "x1": "996", "z1": "996", "x2": "1028", "z2": "1028", "overwrite": "false"})
        buys = [p for p in posts if p["path"] == "/city/tiles/buy"]
        self.assertEqual([b["params"]["tiles"] for b in buys], ["1:1;3:1", "1:1"], "409 insufficient funds -> batch halved from 2 to 1")
        self.assertEqual(posts[-1]["params"]["name"], f"grow-{status['run_id']}-r1")
        # ---- no unexpected write endpoint was touched
        allowed = {"/sim/control", "/build/place/shoreline", "/build/place", "/build/zone", "/city/tiles/buy", "/game/save"}
        self.assertEqual(set(self.post_paths()), allowed)
        # ---- evidence inside the round file
        phases = [(a["phase"], a["action"]) for a in rec["actions"]]
        self.assertEqual(phases[0], ("speed", "sim.control"))
        pump = next(a for a in rec["actions"] if a.get("logical") == "pump")
        self.assertTrue(pump["placed"])
        self.assertEqual(len(pump["attempts"]), 1, "one candidate attempt carrying its dry-run preview and its placement")
        self.assertTrue(pump["attempts"][0]["dry_run"]["roadAccess"])
        self.assertTrue(pump["attempts"][0]["ok"])
        self.assertEqual(pump["attempts"][0]["response"]["placed"], True)
        services = [a for a in rec["actions"] if a["phase"] == "services"]
        self.assertEqual([(a["logical"], a["placed"], a["prefab"]) for a in services], [("clinic", True, "Small Clinic"), ("police", True, "Police Station"), ("post", True, "Post Office")])
        self.assertEqual(services[0]["attempts"][0]["response"]["placed"], True)
        zones = rec["zones"]
        self.assertTrue(zones["executed"])
        self.assertEqual((zones["ok"], zones["failed"], zones["ops"], zones["rects_planned"]), (1, 0, 1, 1))
        tiles = rec["tiles"]
        self.assertEqual((tiles["bought"], tiles["cost"], tiles["moneyAfter"]), (1, 1000, 3999000))
        self.assertEqual(len(tiles["halving_retries"]), 1)
        self.assertEqual(tiles["halving_retries"][0]["batch_size"], 2)
        tile_actions = [a for a in rec["actions"] if a["phase"] == "tiles"]
        self.assertEqual([(a["tiles"], a["ok"], a.get("http_status")) for a in tile_actions], [("1:1;3:1", False, 409), ("1:1", True, 200)])
        cp_rec = rec["checkpoint"]
        self.assertTrue(cp_rec["done"])
        self.assertEqual(cp_rec["detail"], "save_confirmed")
        self.assertEqual(cp_rec["name"], f"grow-{status['run_id']}-r1")
        self.assertTrue((self.workdir / "checkpoint").exists())
        # events
        names = [e["event"] for e in self.read_events()]
        for expected in ("preflight", "grow.snapshot", "grow.placed", "grow.zones", "grow.round.end"):
            self.assertIn(expected, names)
        self.assertEqual(names.count("grow.placed"), 4)
        self.assertEqual(self.read_json(self.workdir / "status.json")["state"], "done")

    def test_apply_reserve_budget_alert_gates_block_before_any_write(self):
        # reserve: money below reserve -> exit 5, no POST
        install_grow_routes(self.bridge, money=200000)
        cp = self.run_grow("--apply", "--json", "--no-fsync")
        self.assertEqual(cp.returncode, 5, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertEqual(status["blocked"], None)
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertEqual(rec["state"], "paused_for_reserve")
        self.assertEqual(rec["detail"], "cash_below_reserve")
        self.assertIsNone(rec["tiles"])
        # budget deficit -> exit 4 blocked budget_deficit, no POST
        wd2 = self.tmpdir / "wd-def"
        install_grow_routes(self.bridge, budget=budget_body(balance=-5000))
        cp = self.run_grow("--apply", "--json", "--no-fsync", workdir=wd2)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        status = json.loads(cp.stdout)
        self.assertEqual((status["state"], status["blocked"]["kind"]), ("blocked", "budget_deficit"))
        self.assertIsNone(self.read_json(wd2 / "rounds" / "round-0001.json")["tiles"])
        # critical alerts -> exit 4 blocked critical_alerts, no POST
        wd3 = self.tmpdir / "wd-alert"
        install_grow_routes(self.bridge, notifications=notifications_body({"NotEnoughWater": 2}))
        cp = self.run_grow("--apply", "--json", "--no-fsync", workdir=wd3)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])
        status = json.loads(cp.stdout)
        self.assertEqual((status["state"], status["blocked"]["kind"]), ("blocked", "critical_alerts"))
        # budget unknown -> blocked budget_deficit
        wd4 = self.tmpdir / "wd-bud-unknown"
        install_grow_routes(self.bridge, budget={"totalIncome": 10})
        cp = self.run_grow("--apply", "--json", "--no-fsync", workdir=wd4)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(self.bridge.posts(), [])

    def test_apply_popup_one_dismiss_then_block_or_continue(self):
        install_grow_routes(self.bridge)
        bridge = self.bridge
        bridge.route("GET", "/state", state_body(paused=True, forced="popup"))
        bridge.route("GET", "/ui/popups", {"blockingPopupsEnabled": True, "autoDismissDuringRuns": False, "pendingMilestonePopup": {"index": 1, "version": 1}, "pendingSignaturePopups": [], "forcedPause": "popup"})
        bridge.route("POST", "/ui/popups/dismiss", {"dismissed": 1, "note": "popups closed"})
        cp = self.run_grow("--apply", "--json", "--no-fsync")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(self.post_paths(), ["/ui/popups/dismiss"], "exactly one dismiss attempt, then stop")
        status = json.loads(cp.stdout)
        self.assertEqual((status["state"], status["blocked"]["kind"]), ("blocked", "popup"))
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertTrue(rec["popup"]["still_blocking"])
        self.assertEqual(rec["popup"]["dismissed"], 1)
        # now the popup goes away after the dismiss; no other action is planned that would POST (light mode + no tiles permits)
        wd2 = self.tmpdir / "wd-popup-ok"
        install_grow_routes(bridge, tiles=grow_tiles_body(permits=0, owned_only=True))
        state_calls = {"n": 0}

        def state_route(ctx):
            state_calls["n"] += 1
            return state_body(paused=True, forced="popup" if state_calls["n"] == 1 else None)

        popup_calls = {"n": 0}

        def popups_route(ctx):
            popup_calls["n"] += 1
            forced = "popup" if popup_calls["n"] == 1 else None
            return {"blockingPopupsEnabled": True, "autoDismissDuringRuns": False, "pendingMilestonePopup": None, "pendingSignaturePopups": [], "forcedPause": forced}

        bridge.route("GET", "/state", state_route)
        bridge.route("GET", "/ui/popups", popups_route)
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--mode", "light", "--checkpoint-every", "0", workdir=wd2)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.post_paths(), ["/ui/popups/dismiss", "/ui/popups/dismiss"])
        rec = self.read_json(wd2 / "rounds" / "round-0001.json")
        self.assertFalse(rec["popup"]["still_blocking"])
        self.assertEqual(rec["popup"]["dismissed"], 1)
        self.assertEqual(rec["state"], "done")

    def test_apply_import_gate_blocks_discretionary_after_utilities(self):
        # imports exist and the profile only allows water actions: no placement (pump util 50%), so the gate blocks before services/zones/tiles
        install_grow_routes(self.bridge, budget=budget_body(expense_lines={"ImportElectricity": 5000}), services=services_body(fu=50000, su=50000, eimp=500, eexp=0))
        prof = write_profile(self.tmpdir, name="prof-zones-only.json", services={"pump": "Water Pump"})
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--mode", "full", "--checkpoint-every", "0", profile=False)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(self.bridge.posts(), [], "nothing may be written while imports exceed the threshold and no utility action is possible")
        status = json.loads(cp.stdout)
        self.assertEqual((status["state"], status["blocked"]["kind"]), ("blocked", "import_fees"))
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertIsNone(rec["zones"])
        self.assertIsNone(rec["tiles"])
        self.assertEqual(rec["gates"]["imports"]["import_total"], 5000)

    def test_apply_zone_validation_splits_into_quadrants(self):
        bridge = self.bridge
        prof = write_profile(self.tmpdir, name="prof-zone.json", zones={"res_med": "EU Residential Medium"}, services={}, water={"pump_sites": [], "outlet_sites": []}, sites={})
        install_grow_routes(bridge, notifications=notifications_body({}, []), services=services_body(fu=50000, su=50000, eimp=0), tiles=grow_tiles_body(permits=0, owned_only=True))

        def zone_route(ctx):
            p = ctx.params
            width = float(p["x2"]) - float(p["x1"])
            if width > 16.0:
                return (409, {"error": VALIDATION_ZONE})
            return {"zoned": True, "zone": p["zone"], "dezone": False, "corners": [], "note": "ok"}

        bridge.route("POST", "/build/zone", zone_route)
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--mode", "full", profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        zposts = [p for p in bridge.posts() if p["path"] == "/build/zone"]
        self.assertEqual(len(zposts), 5, "parent rejected once, then four 16x16 quadrants")
        self.assertEqual(len(self.bridge.posts()), 5, "no other write endpoint used")
        for p in zposts:
            self.assertEqual(p["params"]["overwrite"], "false")
            self.assertEqual(p["params"]["zone"], "EU Residential Medium")
        parent = zposts[0]["params"]
        self.assertEqual((parent["x1"], parent["z1"], parent["x2"], parent["z2"]), ("996", "996", "1028", "1028"))
        quads = [(p["params"]["x1"], p["params"]["z1"], p["params"]["x2"], p["params"]["z2"]) for p in zposts[1:]]
        self.assertEqual(quads, [("996", "996", "1012", "1012"), ("1012", "996", "1028", "1012"), ("996", "1012", "1012", "1028"), ("1012", "1012", "1028", "1028")])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        zones = rec["zones"]
        self.assertEqual((zones["ok"], zones["failed"], zones["ops"], zones["split_parents"], zones["leaves_ok"], zones["leaves_failed"]), (1, 0, 5, 1, 4, 0))
        self.assertEqual(rec["state"], "done")

    def test_apply_zone_circuit_breaker_and_uncertain_and_busy(self):
        bridge = self.bridge
        prof = write_profile(self.tmpdir, name="prof-zone.json", zones={"res_med": "EU Residential Medium"}, services={}, water={"pump_sites": [], "outlet_sites": []}, sites={})
        # 5 bins of 12 free cells each (4 x 3 cells), each bin 240 m apart in x
        cells = []
        for b in range(5):
            for i in range(4):
                for j in range(3):
                    cells.append([2000 + 240 * b + 8 * i, 2000 + 8 * j, -1, 0])
        cells_body = {"cellSize": 8, "zones": ["EU Residential Medium"], "count": len(cells), "cells": cells}
        install_grow_routes(bridge, notifications=notifications_body({}, []), services=services_body(fu=50000, su=50000, eimp=0), tiles=grow_tiles_body(permits=0, owned_only=True), cells=cells_body)
        bridge.route("POST", "/build/zone", (409, {"error": VALIDATION_ZONE}))
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", profile=False)
        self.assertEqual(cp.returncode, 6, cp.stderr)
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "failed")
        zposts = bridge.requests_for("/build/zone", "POST")
        self.assertEqual(len(zposts), 20, "4 rectangles x (1 parent + 4 rejected leaves) = 20 rejected ops, then the breaker opens")
        self.assertEqual(set(self.post_paths()), {"/build/zone"})
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        zones = rec["zones"]
        self.assertIn("consecutive zone failures reached 20", zones["aborted"])
        self.assertEqual((zones["ok"], zones["failed"], zones["ops"]), (0, 4, 20))
        self.assertEqual(rec["state"], "failed")
        self.assertIn("circuit breaker", rec["message"])

        # uncertain outcome -> blocked outcome_uncertain exit 4, single POST, never replayed
        wd2 = self.tmpdir / "wd-uncertain"
        install_grow_routes(bridge, notifications=notifications_body({}, []), services=services_body(fu=50000, su=50000, eimp=0), tiles=grow_tiles_body(permits=0, owned_only=True))
        bridge.route("POST", "/build/zone", (503, {"error": "simulation thread did not respond within 10s (game still loading, or bridge system disabled)"}))
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", workdir=wd2, profile=False)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/build/zone", "POST")), 1, "an uncertain write is never replayed")
        status = json.loads(cp.stdout)
        self.assertEqual((status["state"], status["blocked"]["kind"]), ("blocked", "outcome_uncertain"))
        rec = self.read_json(wd2 / "rounds" / "round-0001.json")
        self.assertEqual(rec["state"], "blocked")
        self.assertEqual(rec["blocked"]["kind"], "outcome_uncertain")

        # busy -> bounded wait on /build/tools/status, then the same request succeeds
        wd3 = self.tmpdir / "wd-busy"
        install_grow_routes(bridge, notifications=notifications_body({}, []), services=services_body(fu=50000, su=50000, eimp=0), tiles=grow_tiles_body(permits=0, owned_only=True))
        busy_tools = {"activeTool": "BridgeToolSystem", "tools": [{"tool": "BridgeToolSystem", "stage": "CreateDefinitions", "active": True, "stuckSeconds": 1.0}], "watchdogReactivations": 0}
        idle_tools = {"activeTool": "DefaultToolSystem", "tools": [{"tool": "BridgeToolSystem", "stage": "Idle", "active": False, "stuckSeconds": 0.0}], "watchdogReactivations": 0}

        def zone_busy_then_ok(ctx):
            if ctx.call_index == 1:
                return (409, {"error": BUSY})
            return {"zoned": True, "zone": ctx.params["zone"], "dezone": False, "corners": [], "note": "ok"}

        bridge.route("POST", "/build/zone", zone_busy_then_ok)
        bridge.route("GET", "/build/tools/status", busy_tools, idle_tools)
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--busy-poll-s", "0.02", "--busy-timeout-s", "5", workdir=wd3, profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/build/zone", "POST")), 2)
        self.assertEqual(len(bridge.requests_for("/build/tools/status", "GET")), 2)
        rec = self.read_json(wd3 / "rounds" / "round-0001.json")
        self.assertEqual((rec["zones"]["ok"], rec["zones"]["failed"], rec["zones"]["ops"]), (1, 0, 1), "ops counts rectangle attempts; the busy retry is internal to the same attempt (2 HTTP POSTs)")
        self.assertIn("busy.wait", [e["event"] for e in self.read_events(wd3)])
        # busy forever -> blocked tool_busy exit 4 after the timeout; one POST only
        wd4 = self.tmpdir / "wd-busy-forever"
        install_grow_routes(bridge, notifications=notifications_body({}, []), services=services_body(fu=50000, su=50000, eimp=0), tiles=grow_tiles_body(permits=0, owned_only=True))
        bridge.route("POST", "/build/zone", (409, {"error": BUSY}))
        bridge.route("GET", "/build/tools/status", busy_tools)
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--busy-poll-s", "0.05", "--busy-timeout-s", "0.2", workdir=wd4, profile=False)
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/build/zone", "POST")), 1)
        status = json.loads(cp.stdout)
        self.assertEqual((status["state"], status["blocked"]["kind"]), ("blocked", "tool_busy"))

    def test_apply_tile_money_after_below_reserve_pauses_and_other_tile_errors_fail(self):
        bridge = self.bridge
        prof = write_profile(self.tmpdir, name="prof-light.json", zones={}, services={}, water={"pump_sites": [], "outlet_sites": []}, sites={})
        install_grow_routes(bridge, notifications=notifications_body({}, []), services=services_body(fu=50000, su=50000, eimp=0))
        bridge.route("POST", "/city/tiles/buy", {"purchased": 2, "tiles": [{"index": 1}, {"index": 3}], "cost": 400000, "moneyAfter": 240000, "permitsRemaining": 1})
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--mode", "light", "--checkpoint-every", "0", "--reserve", "250000", profile=False)
        self.assertEqual(cp.returncode, 5, cp.stderr)
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "paused_for_reserve")
        self.assertEqual(self.post_paths(), ["/city/tiles/buy"])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        self.assertTrue(rec["tiles"]["reserve_after_purchase"])
        self.assertEqual(rec["tiles"]["moneyAfter"], 240000)
        self.assertEqual(rec["detail"], "cash_below_reserve_after_tile_buy")
        self.assertEqual(rec["state"], "paused_for_reserve")
        # a non-funds error on tile.buy is a failure (exit 6), not retried and not halved
        wd2 = self.tmpdir / "wd-tile-fail"
        bridge.route("POST", "/city/tiles/buy", (409, {"error": "tile #1 (1:1) is already owned"}))
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--mode", "light", "--checkpoint-every", "0", workdir=wd2, profile=False)
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/city/tiles/buy", "POST")), 1)
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "failed")
        rec = self.read_json(wd2 / "rounds" / "round-0001.json")
        self.assertEqual(rec["state"], "failed")
        self.assertIn("tile purchase rejected", rec["message"])
        # purchased mismatch is a failure too
        wd3 = self.tmpdir / "wd-tile-mismatch"
        bridge.route("POST", "/city/tiles/buy", {"purchased": 1, "tiles": [{"index": 1}], "cost": 1000, "moneyAfter": 2999000})
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--mode", "light", "--checkpoint-every", "0", workdir=wd3, profile=False)
        self.assertEqual(cp.returncode, 6, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/city/tiles/buy", "POST")), 1)
        self.assertIn("purchased=1", self.read_json(wd3 / "rounds" / "round-0001.json")["message"])

    def test_apply_service_validation_retries_next_site_and_budget_skip(self):
        bridge = self.bridge
        prof = write_profile(self.tmpdir, name="prof-clinic.json", zones={}, services={"clinic": "Small Clinic"}, water={"pump_sites": [], "outlet_sites": []}, sites={"clinic": [{"x": 1, "z": 2}, {"x": 3, "z": 4}, {"x": 5, "z": 6}]})
        install_grow_routes(bridge, notifications=notifications_body({"Healthcare Not Enough": 1}), services=services_body(fu=50000, su=50000, eimp=0), tiles=grow_tiles_body(permits=0, owned_only=True))
        seen = []

        def place_route(ctx):
            seen.append((ctx.params["x"], ctx.params["z"]))
            if len(seen) == 1:
                return (409, {"error": "operation blocked by game validation (overlap); try a different position or target"})
            return {"placed": True, "prefab": ctx.params["prefab"], "position": {"x": float(ctx.params["x"]), "y": 5.0, "z": float(ctx.params["z"])}, "note": "ok"}

        bridge.route("POST", "/build/place", place_route)
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--mode", "full", profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(seen, [("1", "2"), ("3", "4")], "first candidate rejected by validation, second accepted")
        self.assertEqual(self.post_paths(), ["/build/place", "/build/place"])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        clinic = next(a for a in rec["actions"] if a.get("logical") == "clinic")
        self.assertTrue(clinic["placed"])
        self.assertEqual([(a["ok"], a.get("http_status"), a.get("reason")) for a in clinic["attempts"]], [(False, 409, None), (True, None, None)])
        # budget headroom below min-build-budget -> nothing is placed, the skip is recorded
        wd2 = self.tmpdir / "wd-nosite-budget"
        bridge.route("GET", "/city/overview", overview_body(1700000))  # headroom 1.45M < 1.5M default
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--mode", "full", workdir=wd2, profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(bridge.posts(), [], "no placement when free cash after reserve is below --min-build-budget")
        rec = self.read_json(wd2 / "rounds" / "round-0001.json")
        clinic = next(a for a in rec["actions"] if a.get("logical") == "clinic")
        self.assertTrue(clinic["skipped"])
        self.assertEqual(clinic["skip_reason"], "below_min_build_budget")

    def test_apply_water_action_requires_flag_and_usable_road_access(self):
        bridge = self.bridge
        prof = write_profile(self.tmpdir, name="prof-water.json", zones={}, services={"pump": "Water Pump"}, water={"pump_sites": [{"x": -500, "z": 700}, {"x": -480, "z": 690}], "outlet_sites": []}, sites={})
        install_grow_routes(bridge, notifications=notifications_body({}, []), tiles=grow_tiles_body(permits=0, owned_only=True))
        bridge.route("POST", "/build/place/shoreline", grow_ok_response("/build/place/shoreline"))
        # without --allow-water-actions: recommendation only, no POST
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(bridge.posts(), [])
        rec = self.read_json(self.workdir / "rounds" / "round-0001.json")
        pump = next(a for a in rec["actions"] if a.get("logical") == "pump")
        self.assertTrue(pump["skipped"])
        self.assertEqual(pump["skip_reason"], "requires --allow-water-actions")
        # with the flag but computed.roadAccess false on the first site: preview only for site 1, then placed at site 2
        wd2 = self.tmpdir / "wd-water2"
        calls = {"n": 0}

        def shoreline_route(ctx):
            calls["n"] += 1
            p = ctx.params
            if str(p.get("dryRun", "")).lower() == "true":
                ok_access = p["x"] != "-500"
                return {"dryRun": True, "prefab": p["prefab"], "computed": {"position": {"x": float(p["x"]), "y": 1.0, "z": float(p["z"])}, "roadAccess": ok_access, "shorelinePlacement": True}}
            return {"placed": True, "prefab": p["prefab"], "position": {"x": float(p["x"]), "y": 1.0, "z": float(p["z"])}, "note": "ok"}

        bridge.route("POST", "/build/place/shoreline", shoreline_route)
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--allow-water-actions", workdir=wd2, profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        shore = bridge.requests_for("/build/place/shoreline", "POST")
        self.assertEqual([(p["params"]["x"], p["params"].get("dryRun")) for p in shore], [("-500", "true"), ("-480", "true"), ("-480", None)])
        rec = self.read_json(wd2 / "rounds" / "round-0001.json")
        pump = next(a for a in rec["actions"] if a.get("logical") == "pump")
        self.assertTrue(pump["placed"])
        self.assertEqual(pump["site"], {"x": -480, "z": 690})
        self.assertEqual(pump["attempts"][0]["ok"], False)
        self.assertIn("roadAccess", pump["attempts"][0]["reason"])
        self.assertTrue(pump["attempts"][1]["dry_run"]["roadAccess"])

    def test_apply_zone_max_ops_is_a_hard_cap_inside_quadrant_recursion(self):
        bridge = self.bridge
        prof = write_profile(self.tmpdir, name="prof-zone-cap.json", zones={"res_med": "EU Residential Medium"}, services={}, water={"pump_sites": [], "outlet_sites": []}, sites={})
        install_grow_routes(bridge, notifications=notifications_body({}, []), services=services_body(fu=50000, su=50000, eimp=0), tiles=grow_tiles_body(permits=0, owned_only=True))

        def zone_route(ctx):
            p = ctx.params
            width = float(p["x2"]) - float(p["x1"])
            if width > 16.0:
                return (409, {"error": VALIDATION_ZONE})
            return {"zoned": True, "zone": p["zone"], "dezone": False, "corners": [], "note": "ok"}

        bridge.route("POST", "/build/zone", zone_route)
        wd = self.tmpdir / "wd-zone-cap-3"
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--zone-max-ops", "3", workdir=wd, profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        zposts = bridge.posts()
        self.assertEqual([p["path"] for p in zposts], ["/build/zone"] * 3, "hard cap: parent rejection + two quadrants = 3 POSTs, never a fourth")
        self.assertEqual((zposts[0]["params"]["x1"], zposts[0]["params"]["x2"]), ("996", "1028"))
        self.assertTrue(all(p["params"]["overwrite"] == "false" for p in zposts))
        rec = self.read_json(wd / "rounds" / "round-0001.json")
        zones = rec["zones"]
        self.assertEqual((zones["rects_planned"], zones["attempted"], zones["ok"], zones["failed"], zones["partial"], zones["ops"]), (1, 1, 0, 0, 1, 3))
        self.assertTrue(zones["truncated"])
        self.assertIsNone(zones["aborted"])
        self.assertEqual((zones["leaves_ok"], zones["leaves_failed"], zones["split_parents"]), (2, 0, 1))
        self.assertEqual(zones["results"], [{"index": 0, "id": "zone-0000", "zone": "EU Residential Medium", "ok": False, "leaves_ok": 2, "leaves_failed": 0, "partial": True}])
        cap_warn = next(w for w in rec["warnings"] if w["code"] == "zone_max_ops_reached")
        self.assertEqual((cap_warn["ops"], cap_warn["zone_max_ops"], cap_warn["ok"], cap_warn["failed"], cap_warn["partial"]), (3, 3, 0, 0, 1))
        self.assertEqual(rec["state"], "done", "hitting the op cap is a paused continuation, not a failure")
        zact = next(a for a in rec["actions"] if a["phase"] == "zones")
        self.assertTrue(zact["ok"])
        self.assertIn("partial=1", zact["detail"])
        self.assertEqual((zact["counts"]["partial"], zact["counts"]["ops"]), (1, 3))
        status = json.loads(cp.stdout)
        zsum = status["tool_specific"]["zones"]
        self.assertEqual((zsum["ok"], zsum["failed"], zsum["partial"], zsum["ops"], zsum["truncated"]), (0, 0, 1, 3, True))
        self.assertIn("zone_max_ops_reached", [w["code"] for w in status["tool_specific"]["warnings"]])
        # cap = 1: only the parent rejection is sent; the recursion stops before any quadrant
        wd1 = self.tmpdir / "wd-zone-cap-1"
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--zone-max-ops", "1", workdir=wd1, profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/build/zone", "POST")), 1, "cap=1: not a single quadrant retry is sent")
        rec1 = self.read_json(wd1 / "rounds" / "round-0001.json")
        self.assertEqual((rec1["zones"]["ok"], rec1["zones"]["failed"], rec1["zones"]["partial"], rec1["zones"]["ops"], rec1["zones"]["leaves_ok"]), (0, 0, 1, 1, 0))
        self.assertTrue(rec1["zones"]["truncated"])
        self.assertEqual(rec1["state"], "done")
        self.assertEqual(rec1["zones"]["results"][0]["partial"], True)
        # cap above the needed ops: the same rectangle completes (1 parent + 4 quadrants = 5 <= 20)
        wd2 = self.tmpdir / "wd-zone-cap-20"
        bridge.clear_requests()
        cp = self.run_grow("--apply", "--json", "--no-fsync", "--profile", str(prof), "--checkpoint-every", "0", "--zone-max-ops", "20", workdir=wd2, profile=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        rec2 = self.read_json(wd2 / "rounds" / "round-0001.json")
        self.assertEqual((rec2["zones"]["ok"], rec2["zones"]["failed"], rec2["zones"]["partial"], rec2["zones"]["ops"], rec2["zones"]["truncated"]), (1, 0, 0, 5, False))
        self.assertEqual(len(bridge.requests_for("/build/zone", "POST")), 5)
        self.assertNotIn("zone_max_ops_reached", [w["code"] for w in rec2["warnings"]])
        # help text now states the hard cap accurately
        help_cp = self.run_tool("grow.py", ["--help"], bridge_url=False)
        help_text = " ".join(help_cp.stdout.split())
        self.assertIn("Hard cap on POST /build/zone operations per round, 1-100000, enforced inside quadrant recursion (default 400)", help_text)
        self.assertIn("a busy retry of the same request is not counted again", help_text)

    def test_apply_stop_file_cancels_before_any_round(self):
        install_grow_routes(self.bridge)
        self.workdir.mkdir(parents=True)
        (self.workdir / "STOP").write_text("stop", encoding="utf-8")
        cp = self.run_grow("--apply", "--json", "--no-fsync")
        self.assertEqual(cp.returncode, 7, cp.stderr)
        self.assertEqual(self.bridge.requests, [], "STOP before round 1: not even a read is sent")
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "cancelled")
        self.assertIn("run.cancel", [e["event"] for e in self.read_events()])


# --------------------------------------------------------------------------- autopilot


class AutopilotTests(GrowthCase):
    def setUp(self):
        super().setUp()
        self.profile = write_profile(self.tmpdir)

    def queue_steps(self, n=4):
        steps = []
        labels = ["A", "B", "C", "D"]
        for i in range(n):
            steps.append({"id": labels[i % 4] + str(i), "action": "road.connect", "params": {"prefab": "Medium Road", "x1": 100 * i, "z1": 0, "x2": 100 * i, "z2": 100, "snap": 8}, "note": f"step {i}"})
        return steps

    def write_queue_file(self, steps, workdir=None):
        wd = Path(workdir or self.workdir)
        wd.mkdir(parents=True, exist_ok=True)
        path = wd / "queue.json"
        path.write_text(json.dumps(steps, ensure_ascii=False), encoding="utf-8")
        return path

    def phases(self, workdir=None):
        return [(e.get("round"), e.get("phase")) for e in self.read_events(workdir) if e["event"] == "autopilot.phase" and e.get("phase") in ("grow", "build")]

    def test_dry_run_zero_posts_and_plan(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        wd = self.workdir
        qpath = self.write_queue_file(self.queue_steps(4), wd)
        before = qpath.read_bytes()
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "--chunk", "2", "--pause", "0", "--grow-every", "2", "--tiles-every", "0", "--max-rounds", "4", "--build-threshold", "0", "--json", "--no-fsync"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.bridge.posts(), [], "autopilot without --apply must never POST")
        status = json.loads(cp.stdout)
        self.assertEqual(status["tool"], "autopilot")
        self.assertEqual(status["state"], "done")
        ts = status["tool_specific"]
        self.assertTrue(ts["dry_run"])
        self.assertEqual(ts["autopilot_round"], 4)
        self.assertEqual(ts["grow_rounds_done"], 2)
        self.assertEqual(ts["build_steps_done"], 0)
        self.assertEqual(ts["queue_pos"], 0)
        self.assertEqual(ts["max_rounds"], 4)
        self.assertEqual([c["round"] for c in ts["planned_chunks"]], [1, 2, 3, 4])
        self.assertTrue(all(c["size"] == 2 and c["pos"] == 0 for c in ts["planned_chunks"]))
        self.assertEqual([p[1] for p in self.phases()], ["build", "grow", "build", "build", "grow", "build"], "every round: grow when round%grow_every==0, then build phase")
        self.assertEqual([p[0] for p in self.phases()], [1, 2, 2, 3, 4, 4])
        self.assertEqual(qpath.read_bytes(), before, "queue.json untouched in dry-run")
        self.assertFalse((wd / "queue.pos").exists(), "queue.pos untouched in dry-run")
        self.assertFalse((wd / "build").exists(), "no build chunk was executed")
        self.assertTrue((wd / "rounds" / "auto-r2.json").exists())
        self.assertTrue((wd / "rounds" / "auto-r4.json").exists())
        g2 = self.read_json(wd / "rounds" / "auto-r2.json")
        self.assertTrue(g2["dry_run"])
        self.assertEqual(g2["round"], 2)
        self.assertEqual(g2["state"], "done")
        self.assertEqual(self.read_json(wd / "status.json")["state"], "done")

    def test_apply_alternates_grow_and_build_chunks_with_structured_cursor(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        bridge = self.bridge
        bridge.route("POST", "/build/road/connect", {"built": True, "prefab": "Medium Road", "segments": [], "start": {"x": 0, "z": 0}, "end": {"x": 0, "z": 100}, "note": "ok"})
        wd = self.workdir
        qpath = self.write_queue_file(self.queue_steps(4), wd)
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "--chunk", "2", "--pause", "0", "--grow-every", "2", "--tiles-every", "0", "--max-rounds", "4", "--build-threshold", "0", "--apply", "--json", "--no-fsync", "--checkpoint-every", "8"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "done")
        ts = status["tool_specific"]
        self.assertFalse(ts["dry_run"])
        self.assertTrue(ts["apply"])
        self.assertEqual(ts["autopilot_round"], 4)
        self.assertEqual(ts["grow_rounds_done"], 2)
        self.assertEqual(ts["build_steps_done"], 4)
        self.assertEqual(ts["chunks_done"], 2)
        self.assertEqual(ts["queue_pos"], 4)
        self.assertEqual(status["cursor"]["next_index"], 4)
        self.assertEqual((status["counts"]["complete"], status["counts"]["failed"]), (4, 0))
        # phases: round 1 build(2), round 2 grow + build(2), round 3 build (nothing left), round 4 grow
        phases = self.phases()
        self.assertEqual([p[1] for p in phases], ["build", "grow", "build", "build", "grow", "build"], phases)
        self.assertEqual([p[0] for p in phases], [1, 2, 2, 3, 4, 4])
        # POSTs: exactly the four road steps, in queue order, nothing else (grow rounds had no configured actions)
        posts = bridge.posts()
        self.assertEqual([p["path"] for p in posts], ["/build/road/connect"] * 4)
        self.assertEqual([p["params"]["x1"] for p in posts], ["0", "100", "200", "300"])
        self.assertEqual((wd / "queue.pos").read_text(encoding="utf-8").strip(), "4")
        # structured chunk results in status
        chunks = [e for e in self.read_events() if e["event"] == "autopilot.build.result"]
        self.assertEqual([(c["round"], c["consumed"], c["next_pos"], c["exit_code"]) for c in chunks], [(1, 2, 2, 0), (2, 2, 4, 0)])
        # per-chunk runsteps evidence lives in build/
        build_status = self.read_json(wd / "build" / "status.json")
        self.assertEqual(build_status["tool"], "runsteps")
        self.assertEqual(build_status["state"], "done")
        self.assertTrue((wd / "build" / "events.jsonl").exists())
        self.assertTrue((wd / "build" / "run.log").exists())
        self.assertTrue((wd / "build" / "status.json").exists())
        # grow round files in the shared workdir
        g2 = self.read_json(wd / "rounds" / "auto-r2.json")
        self.assertTrue(g2["apply"])
        self.assertEqual(g2["state"], "done")
        self.assertEqual(g2["run_id"], status["run_id"])
        # root events contain both grow phases and autopilot phases
        names = [e["event"] for e in self.read_events()]
        self.assertIn("grow.round.start", names)
        self.assertIn("grow.round.end", names)
        self.assertIn("autopilot.build.result", names)
        self.assertEqual(sum(1 for e in self.read_events() if e["event"] == "grow.round.end"), 2)

    def test_add_subcommand_and_validation(self):
        wd = self.tmpdir / "ap-add"
        wd.mkdir()
        qpath = wd / "queue.json"
        f1 = self.write_json("add1.json", self.queue_steps(1))
        f2 = self.write_json("add2.json", self.queue_steps(4)[1:3])
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "add", str(f1)], bridge_url=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(len(self.read_json(qpath)), 1)
        (wd / "queue.pos").write_text("1\n", encoding="utf-8")
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "add", str(f2), "--json"], bridge_url=False)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        summary = json.loads(cp.stdout)
        self.assertEqual((summary["added"], summary["total"], summary["ok"]), (2, 3, True))
        q = self.read_json(qpath)
        self.assertEqual([s["id"] for s in q], ["A0", "B1", "C2"])
        self.assertEqual((wd / "queue.pos").read_text(encoding="utf-8").strip(), "1", "add never touches queue.pos")
        self.assertEqual(self.bridge.requests, [])
        normalize_steps(q)
        before = qpath.read_bytes()
        # invalid queue file (unknown action) -> exit 2, queue unchanged
        bad = self.write_json("bad.json", [{"action": "teleport.city", "params": {}}])
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "add", str(bad)], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(qpath.read_bytes(), before)
        # duplicate explicit id across existing + new -> exit 2, queue unchanged
        dup = self.write_json("dup.json", [{"id": "A0", "action": "save", "params": {"name": "x"}}])
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "add", str(dup)], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        self.assertIn("duplicate", cp.stderr.lower())
        self.assertEqual(qpath.read_bytes(), before)
        # missing file argument / unreadable file / malformed JSON -> exit 2
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "add"], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "add", str(wd / "nope.json")], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        mal = wd / "mal.json"
        mal.write_text("{nope", encoding="utf-8")
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "add", str(mal)], bridge_url=False)
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(qpath.read_bytes(), before)
        # the appended queue is accepted by the autopilot schema loader
        self.assertEqual(len(ap.load_queue_file(qpath)), 3)
        self.assertEqual(ap.load_queue_file(wd / "absent.json"), [])

    def test_checkpoint_runs_before_grow_and_reapplies_speed(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        bridge = self.bridge
        holder = {}

        def save_route(ctx):
            holder["name"] = ctx.params.get("name")
            return {"saving": True, "name": holder["name"], "note": "async"}

        def saves_route(ctx):
            saves = [{"name": holder["name"]}] if holder.get("name") else []
            return {"count": len(saves), "saves": saves}

        bridge.route("POST", "/game/save", save_route)
        bridge.route("GET", "/game/saves", saves_route)
        bridge.route("POST", "/sim/control", grow_ok_response("/sim/control"))
        wd = self.workdir
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--chunk", "2", "--pause", "0", "--grow-every", "5", "--tiles-every", "0", "--checkpoint-every", "1", "--max-rounds", "1", "--speed", "4", "--apply", "--json", "--no-fsync", "--save-confirm-wait-s", "0.05", "--save-confirm-timeout-s", "0.4", "--save-confirm-interval-s", "0.02", "--build-threshold", "400000"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(self.post_paths(), ["/game/save", "/sim/control"], "checkpoint save first, then the explicit speed")
        self.assertEqual(bridge.requests_for("/game/save", "POST")[0]["params"]["name"], "auto-r1")
        self.assertEqual(bridge.requests_for("/sim/control", "POST")[0]["params"]["speed"], "4")
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["tool_specific"]["last_checkpoint"]["detail"], "save_confirmed")
        self.assertEqual(status["tool_specific"]["grow_rounds_done"], 0, "grow_every=5 does not run on round 1")
        events = self.read_events()
        phase_idx = next(i for i, e in enumerate(events) if e["event"] == "autopilot.phase" and e.get("phase") == "checkpoint")
        self.assertLess(phase_idx, next(i for i, e in enumerate(events) if e["event"] == "autopilot.phase" and e.get("phase") == "build"))

    def test_build_chunk_failure_exits_6_and_advances_cursor_past_failed_step(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        bridge = self.bridge
        bridge.route("POST", "/build/road/connect", (409, {"error": "building the connection blocked by game validation (overlap); nothing was changed"}))
        wd = self.workdir
        qpath = self.write_queue_file(self.queue_steps(2), wd)
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--queue", str(qpath), "--chunk", "2", "--pause", "0", "--grow-every", "5", "--tiles-every", "0", "--max-rounds", "1", "--build-threshold", "0", "--apply", "--json", "--no-fsync"])
        self.assertEqual(cp.returncode, 6, cp.stderr)
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["tool_specific"]["last_chunk"]["exit_code"], 6)
        self.assertEqual(status["tool_specific"]["last_chunk"]["consumed"], 2, "both short failing steps were consumed (non-critical failures advance runsteps' cursor)")
        self.assertEqual(status["tool_specific"]["queue_pos"], 2)
        self.assertEqual((wd / "queue.pos").read_text(encoding="utf-8").strip(), "2")
        self.assertEqual(len(bridge.requests_for("/build/road/connect", "POST")), 2)
        self.assertIn("failed", status["message"])
        self.assertEqual(status["tool_specific"]["build_steps_done"], 2)

    def test_second_writer_is_blocked_and_invalid_args(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        wd = self.workdir
        wd.mkdir(parents=True)
        (wd / ".lock").write_text(json.dumps({"pid": os.getpid(), "tool": "grow", "run_id": "other", "started_at": "2026-01-01T00:00:00+00:00"}), encoding="utf-8")
        (wd / "status.json").write_text('{"owner":"grow"}', encoding="utf-8")
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--max-rounds", "1", "--apply", "--json", "--no-fsync"])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(self.bridge.requests, [], "a blocked second writer sends no request at all")
        sentinel = json.loads(cp.stdout)
        self.assertEqual(sentinel["blocked"]["kind"], "lock_held")
        self.assertEqual(json.loads((wd / "status.json").read_text(encoding="utf-8")), {"owner": "grow"})
        (wd / ".lock").unlink()
        # invalid arguments: exit 2, no request
        for args in (["--apply", "--dry-run"], ["--max-rounds", "0"], ["--chunk", "0"], ["--grow-every", "0"], ["--pause", "-1"], ["--speed", "fast"], ["--tiles-every", "-1"], ["--build-threshold", "-5"]):
            cp = self.run_tool("autopilot.py", ["--workdir", str(self.tmpdir / "ap-bad")] + args)
            self.assertEqual(cp.returncode, 2, f"{args}: {cp.stderr}")
        self.assertEqual(self.bridge.requests, [])
        # invalid queue file -> exit 2 before any bridge request
        badq = self.write_json("badq.json", [{"action": "warp", "params": {}}])
        cp = self.run_tool("autopilot.py", ["--workdir", str(self.tmpdir / "ap-bad2"), "--queue", str(badq), "--max-rounds", "1"])
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(self.bridge.requests, [])

    def test_stop_during_pause_exits_7_and_keeps_progress(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        bridge = self.bridge
        bridge.route("POST", "/build/road/connect", {"built": True, "prefab": "Medium Road", "segments": [], "start": {"x": 0, "z": 0}, "end": {"x": 0, "z": 100}, "note": "ok"})
        wd = self.workdir
        qpath = self.write_queue_file(self.queue_steps(2), wd)
        env = clean_env()
        proc = subprocess.Popen([sys.executable, str(HELPERS / "autopilot.py"), "--bridge-url", bridge.url, "--workdir", str(wd), "--queue", str(qpath), "--chunk", "1", "--pause", "30", "--grow-every", "1", "--tiles-every", "0", "--checkpoint-every", "0", "--max-rounds", "5", "--build-threshold", "0", "--apply", "--json", "--no-fsync"], cwd=str(HELPERS), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        try:
            self.assertTrue(wait_for(lambda: any(e["event"] == "autopilot.phase" and e.get("phase") == "pause" for e in self.read_events(wd)), timeout=25.0), "autopilot never reached the pause phase")
            self.assertEqual((wd / "queue.pos").read_text(encoding="utf-8").strip(), "1", "one build step consumed before the pause")
            self.assertEqual(len(bridge.requests_for("/build/road/connect", "POST")), 1)
            (wd / "STOP").write_text("stop", encoding="utf-8")
            out, err = proc.communicate(timeout=25)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        self.assertEqual(proc.returncode, 7, err)
        status = json.loads(out)
        self.assertEqual(status["state"], "cancelled")
        self.assertEqual(status["tool_specific"]["queue_pos"], 1)
        self.assertEqual(len(bridge.requests_for("/build/road/connect", "POST")), 1, "nothing is sent after STOP during pause")
        self.assertEqual(status["tool_specific"]["chunks_done"], 1)
        self.assertIn("stop_during_pause", [e.get("detail") for e in self.read_events(wd) if e["event"] == "run.cancel"])

    def test_uncertain_chunk_refused_on_plain_rerun_and_only_replayed_with_flag(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        bridge = self.bridge
        ok_body = {"built": True, "prefab": "Medium Road", "segments": [], "start": {"x": 0, "z": 0}, "end": {"x": 0, "z": 100}, "note": "ok"}
        bridge.route("POST", "/build/road/connect", (503, {"error": UNCERTAIN_503}), ok_body)
        wd = self.workdir
        qpath = self.write_queue_file(self.queue_steps(1), wd)
        base = ["--workdir", str(wd), "--queue", str(qpath), "--chunk", "1", "--pause", "0", "--grow-every", "5", "--tiles-every", "0", "--checkpoint-every", "0", "--max-rounds", "1", "--build-threshold", "0", "--json", "--no-fsync"]
        # 1) first --apply: the write's outcome is unknown -> exit 4, one POST, nothing consumed
        cp = self.run_tool("autopilot.py", base + ["--apply"])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        status1 = json.loads(cp.stdout)
        self.assertEqual((status1["state"], status1["blocked"]["kind"]), ("blocked", "outcome_uncertain"))
        self.assertEqual(self.post_paths(), ["/build/road/connect"])
        self.assertEqual((wd / "queue.pos").read_text(encoding="utf-8").strip(), "0", "an uncertain chunk never advances queue.pos (it stays at 0)")
        build_status_path = wd / "build" / "status.json"
        bs1 = self.read_json(build_status_path)
        self.assertEqual((bs1["tool"], bs1["state"], bs1["blocked"]["kind"], bs1["last_result"]["outcome"], bs1["cursor"]["next_index"]), ("runsteps", "blocked", "outcome_uncertain", "unverified", 0))
        self.assertEqual(bs1["queue"]["start_pos"], 0)
        build_bytes = build_status_path.read_bytes()
        requests_after_first = len(bridge.requests)
        # 2) plain rerun of the exact same command: refused at startup, zero new requests of any kind, one POST total
        cp = self.run_tool("autopilot.py", base + ["--apply"])
        self.assertEqual(cp.returncode, 4, cp.stderr)
        status2 = json.loads(cp.stdout)
        self.assertEqual((status2["state"], status2["blocked"]["kind"]), ("blocked", "outcome_uncertain"))
        self.assertIn("refusing to run", status2["message"])
        self.assertIn("--allow-uncertain-replay", status2["message"])
        self.assertEqual(self.post_paths(), ["/build/road/connect"], "plain rerun must send NO new POST")
        self.assertEqual(len(bridge.requests), requests_after_first, "refused at startup: not even a read is sent")
        gate = status2["tool_specific"]["uncertain_gate"]
        self.assertEqual((gate["refused"], gate["replay_allowed"], gate["replayed"]), (True, False, False))
        self.assertEqual(gate["pending"]["kind"], "outcome_uncertain")
        self.assertEqual(gate["pending"]["state"], "blocked")
        self.assertEqual(gate["pending"]["blocked"]["kind"], "outcome_uncertain")
        self.assertEqual(gate["pending"]["last_result"]["outcome"], "unverified")
        self.assertEqual(gate["pending"]["chunk"]["start_pos"], 0)
        self.assertEqual(build_status_path.read_bytes(), build_bytes, "build evidence untouched by the refused run")
        ev2 = self.read_events(wd)
        refused = [e for e in ev2 if e["event"] == "autopilot.uncertain_refused"]
        self.assertEqual(len(refused), 1)
        self.assertEqual(refused[0]["run_id"], status2["run_id"])
        self.assertEqual(self.read_json(wd / "status.json")["blocked"]["kind"], "outcome_uncertain")
        # 3) dry-run stays read-only: exit 0, plans, warns about the pending uncertain state, no POST, no refusal
        n_events_before = len(self.read_events(wd))
        cp = self.run_tool("autopilot.py", base)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status3 = json.loads(cp.stdout)
        self.assertEqual(status3["state"], "done")
        self.assertIsNone(status3["blocked"])
        gate3 = status3["tool_specific"]["uncertain_gate"]
        self.assertEqual((gate3["refused"], gate3["replayed"]), (False, False))
        self.assertEqual(gate3["pending"]["kind"], "outcome_uncertain")
        self.assertIn("uncertain_build_pending", [w["code"] for w in status3["tool_specific"]["warnings"]])
        self.assertEqual(self.post_paths(), ["/build/road/connect"])
        ev3 = self.read_events(wd)[n_events_before:]
        self.assertIn("autopilot.uncertain_pending", [e["event"] for e in ev3])
        self.assertNotIn("autopilot.uncertain_refused", [e["event"] for e in ev3])
        self.assertNotIn("autopilot.build.result", [e["event"] for e in ev3])
        self.assertEqual(build_status_path.read_bytes(), build_bytes)
        # 4) explicit escape hatch: --apply --allow-uncertain-replay replays the write, and the replay is flagged
        n_events_before = len(self.read_events(wd))
        cp = self.run_tool("autopilot.py", base + ["--apply", "--allow-uncertain-replay"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status4 = json.loads(cp.stdout)
        self.assertEqual(status4["state"], "done")
        self.assertEqual(self.post_paths(), ["/build/road/connect", "/build/road/connect"], "explicit flag is the only way the uncertain write is replayed")
        self.assertEqual(len(bridge.requests_for("/build/road/connect", "POST")), 2)
        gate4 = status4["tool_specific"]["uncertain_gate"]
        self.assertEqual((gate4["refused"], gate4["replay_allowed"], gate4["replayed"]), (False, True, True))
        self.assertEqual(gate4["pending"]["kind"], "outcome_uncertain")
        self.assertTrue(status4["tool_specific"]["last_chunk"]["replayed_uncertain"])
        self.assertTrue(status4["last_result"]["replayed_uncertain"])
        self.assertEqual(status4["tool_specific"]["queue_pos"], 1)
        self.assertEqual((wd / "queue.pos").read_text(encoding="utf-8").strip(), "1")
        ev4 = self.read_events(wd)[n_events_before:]
        names4 = [e["event"] for e in ev4]
        self.assertIn("autopilot.uncertain_replay_allowed", names4)
        self.assertIn("autopilot.uncertain_replay", names4)
        replay_ev = [e for e in ev4 if e["event"] == "autopilot.uncertain_replay"][0]
        self.assertEqual(replay_ev["level"], "warn")
        self.assertEqual(replay_ev["kind"], "outcome_uncertain")
        self.assertEqual(replay_ev["start_pos"], 0)
        self.assertEqual(len(replay_ev["chunk_sha256"]), 64)
        self.assertIn("REPLAY", replay_ev["message"])
        result_ev = [e for e in ev4 if e["event"] == "autopilot.build.result"][0]
        self.assertTrue(result_ev["replayed_uncertain"])
        self.assertIn("REPLAY", result_ev["message"])
        log_text = (wd / "run.log").read_text(encoding="utf-8")
        self.assertIn("uncertain_replay", log_text)
        self.assertIn("REPLAY", log_text)
        bs4 = self.read_json(build_status_path)
        self.assertEqual((bs4["state"], bs4["queue"]["start_pos"]), ("done", 0))
        # 5) once resolved, a plain rerun is allowed again (queue exhausted -> nothing to do, no new POST)
        cp = self.run_tool("autopilot.py", base + ["--apply"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status5 = json.loads(cp.stdout)
        self.assertEqual(status5["state"], "done")
        self.assertNotIn("uncertain_gate", status5["tool_specific"])
        self.assertEqual(len(bridge.requests_for("/build/road/connect", "POST")), 2)

    def test_uncertain_gate_covers_interrupted_in_flight_and_malformed_build_status(self):
        install_grow_routes(self.bridge, tiles=grow_tiles_body(owned_only=True))
        bridge = self.bridge
        bridge.route("POST", "/build/road/connect", {"built": True, "prefab": "Medium Road", "segments": [], "start": {"x": 0, "z": 0}, "end": {"x": 0, "z": 100}, "note": "ok"})

        def write_build_status(wd, obj):
            (wd / "build").mkdir(parents=True, exist_ok=True)
            (wd / "build" / "status.json").write_text(json.dumps(obj), encoding="utf-8")

        def base(wd, q):
            return ["--workdir", str(wd), "--queue", str(q), "--chunk", "1", "--pause", "0", "--grow-every", "5", "--tiles-every", "0", "--checkpoint-every", "0", "--max-rounds", "1", "--build-threshold", "0", "--json", "--no-fsync", "--apply"]

        # (a) crashed while a write was in flight: state running + in_flight_index set
        wd = self.tmpdir / "ap-crash"
        q = self.write_queue_file(self.queue_steps(1), wd)
        write_build_status(wd, {"schema": "cs2-helpers/status-v1", "tool": "runsteps", "run_id": "crashed-run", "state": "running", "blocked": None, "cursor": {"next_index": 0, "in_flight_index": 0, "in_flight_step_id": "A0", "parent_split_of": None}, "last_result": {"outcome": "running", "step_id": "A0"}, "queue": {"file": "chunk@round-1", "sha256": "deadbeef", "total": 1, "start_pos": 0}})
        crash_bytes = (wd / "build" / "status.json").read_bytes()
        cp = self.run_tool("autopilot.py", base(wd, q))
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(bridge.posts(), [], "an interrupted in-flight chunk is treated as uncertain: no replay on plain rerun")
        status = json.loads(cp.stdout)
        self.assertEqual((status["state"], status["blocked"]["kind"]), ("blocked", "outcome_uncertain"))
        self.assertEqual(status["tool_specific"]["uncertain_gate"]["pending"]["kind"], "interrupted_in_flight")
        self.assertEqual(status["tool_specific"]["uncertain_gate"]["pending"]["in_flight_index"], 0)
        self.assertEqual((wd / "build" / "status.json").read_bytes(), crash_bytes, "evidence untouched")
        # (b) malformed build/status.json: fail closed -> refused, zero POST
        wd = self.tmpdir / "ap-malformed"
        q = self.write_queue_file(self.queue_steps(1), wd)
        (wd / "build").mkdir(parents=True)
        (wd / "build" / "status.json").write_text("{not json", encoding="utf-8")
        cp = self.run_tool("autopilot.py", base(wd, q))
        self.assertEqual(cp.returncode, 4, cp.stderr)
        self.assertEqual(bridge.posts(), [])
        status = json.loads(cp.stdout)
        self.assertEqual(status["tool_specific"]["uncertain_gate"]["pending"]["kind"], "unreadable_build_status")
        # (c) a resolved non-uncertain block (tool_busy) is NOT gated: plain rerun proceeds
        wd = self.tmpdir / "ap-toolbusy"
        q = self.write_queue_file(self.queue_steps(1), wd)
        write_build_status(wd, {"tool": "runsteps", "run_id": "busy-run", "state": "blocked", "blocked": {"kind": "tool_busy", "since": "2026-01-01T00:00:00+00:00", "detail": "busy"}, "cursor": {"next_index": 0, "in_flight_index": None, "in_flight_step_id": None}, "last_result": {"outcome": "pending"}, "queue": {"sha256": "abc", "total": 1, "start_pos": 0}})
        cp = self.run_tool("autopilot.py", base(wd, q))
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/build/road/connect", "POST")), 1)
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "done")
        self.assertNotIn("uncertain_gate", status["tool_specific"])
        # (d) interrupted in-flight + explicit replay flag: allowed, marked as replay
        wd = self.tmpdir / "ap-crash-replay"
        q = self.write_queue_file(self.queue_steps(1), wd)
        bridge.clear_requests()
        write_build_status(wd, {"tool": "runsteps", "run_id": "crashed-run", "state": "running", "blocked": None, "cursor": {"next_index": 0, "in_flight_index": 0, "in_flight_step_id": "A0"}, "last_result": {"outcome": "running"}, "queue": {"sha256": "deadbeef", "total": 1, "start_pos": 0}})
        cp = self.run_tool("autopilot.py", base(wd, q) + ["--allow-uncertain-replay"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(len(bridge.requests_for("/build/road/connect", "POST")), 1)
        status = json.loads(cp.stdout)
        self.assertTrue(status["tool_specific"]["uncertain_gate"]["replayed"])
        self.assertEqual(status["tool_specific"]["uncertain_gate"]["pending"]["kind"], "interrupted_in_flight")
        self.assertTrue(status["tool_specific"]["last_chunk"]["replayed_uncertain"])
        self.assertIn("autopilot.uncertain_replay", [e["event"] for e in self.read_events(wd)])

    def test_tiles_phase_plans_queue_inserts_and_records_done(self):
        bridge = self.bridge
        # owned tile 0..1000 ; no roads exist yet; money below the build threshold so nothing is executed this round
        tiles_body = {"totalTiles": 1, "ownedTiles": 1, "permitsRemaining": 0, "moreMilestonesGrantPermits": False, "money": 3000000, "totalMatches": 1, "returned": 1, "tiles": [make_tile(1, 0, 0, 1000, 1000, True)]}
        install_grow_routes(bridge, tiles=tiles_body, cells=zoning_cells_body())
        bridge.route("GET", "/city/tiles/list", lambda ctx: tiles_body if ctx.params.get("owned") == "owned" else grow_tiles_body(owned_only=True))
        bridge.route("GET", "/city/road-graph", {"area": {"x": 0, "z": 0, "radius": 1460}, "roadsMatched": 0, "roads": [], "junctions": []})
        wd = self.tmpdir / "ap-tiles"
        qpath = wd / "queue.json"
        common = ["--workdir", str(wd), "--queue", str(qpath), "--chunk", "20", "--pause", "0", "--grow-every", "5", "--tiles-every", "1", "--checkpoint-every", "0", "--max-rounds", "1", "--build-threshold", "999999999", "--json", "--no-fsync"]
        # 1) dry-run: plans the grid but writes nothing and POSTs nothing
        cp = self.run_tool("autopilot.py", common)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(bridge.posts(), [])
        self.assertFalse(qpath.exists(), "dry-run must not create queue.json")
        self.assertFalse((wd / "tiles_done.json").exists())
        status = json.loads(cp.stdout)
        lt = status["tool_specific"]["last_tiles"]
        self.assertEqual((lt["checked"], lt["with_roads"], lt["new_steps"]), (1, 0, 28))
        self.assertEqual(lt["queued"], ["0,0"])
        self.assertEqual(len(lt["would_queue"]), 1)
        self.assertEqual((lt["would_queue"][0]["cols"], lt["would_queue"][0]["rows"]), (6, 6))
        # 2) apply: queue.json gets the 28 steps at pos 0, tiles_done.json records the tile; still zero POST because money <= build threshold
        cp = self.run_tool("autopilot.py", common + ["--apply"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(bridge.posts(), [], "build phase is skipped: money is below --build-threshold")
        status = json.loads(cp.stdout)
        self.assertEqual(status["state"], "done")
        q = self.read_json(qpath)
        self.assertEqual(len(q), 28)
        normalized = normalize_steps(q)
        self.assertTrue(all(s["action"] == "road.connect" for s in q))
        self.assertTrue(all(s["params"]["prefab"] == "Medium Road" and s["params"]["snap"] == 8 for s in q))
        self.assertTrue(all(s["id"].startswith("tile-0-0-") for s in q))
        for s in q:
            p = s["params"]
            self.assertGreaterEqual(min(p["x1"], p["x2"]), 15 - 1e-6)
            self.assertLessEqual(max(p["x1"], p["x2"]), 985 + 1e-6)
            self.assertGreaterEqual(min(p["z1"], p["z2"]), 15 - 1e-6)
            self.assertLessEqual(max(p["z1"], p["z2"]), 985 + 1e-6)
            L = ((p["x2"] - p["x1"]) ** 2 + (p["z2"] - p["z1"]) ** 2) ** 0.5
            self.assertLessEqual(L, 600.0 + 1e-6)
        self.assertEqual(len({s["id"] for s in q}), 28)
        self.assertEqual([s["id"] for s in q[:2]], sorted([s["id"] for s in q[:2]]))
        done = self.read_json(wd / "tiles_done.json")
        self.assertEqual(done["schema"], "cs2-helpers/autopilot-tiles-v1")
        self.assertEqual(done["tiles"]["0,0"]["status"], "queued")
        self.assertEqual((done["tiles"]["0,0"]["cols"], done["tiles"]["0,0"]["rows"], done["tiles"]["0,0"]["steps"]), (6, 6, 28))
        self.assertEqual((done["tiles"]["0,0"]["grid_origin"]), {"x0": 15, "z0": 985})
        self.assertEqual(status["tool_specific"]["last_tiles"]["queued"], ["0,0"])
        self.assertEqual(status["tool_specific"]["queue_total"], 28)
        self.assertEqual(status["tool_specific"]["queue_pos"], 0)
        self.assertFalse((wd / "queue.pos").exists(), "no build chunk ran, so queue.pos was not rewritten yet (absent = 0)")
        # 3) a second apply run must not duplicate the queued tile grid
        cp = self.run_tool("autopilot.py", common + ["--apply"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status = json.loads(cp.stdout)
        lt = status["tool_specific"]["last_tiles"]
        self.assertEqual((lt["queued"], lt["new_steps"], lt["already_queued"]), ([], 0, ["0,0"]))
        self.assertEqual(len(self.read_json(qpath)), 28)
        self.assertEqual(bridge.posts(), [])

    def test_tiles_phase_marks_tiles_with_roads_done_and_skips_existing_on_requeue(self):
        bridge = self.bridge
        tiles_body = {"totalTiles": 1, "ownedTiles": 1, "permitsRemaining": 0, "totalMatches": 1, "returned": 1, "tiles": [make_tile(1, 0, 0, 1000, 1000, True)]}
        install_grow_routes(bridge, tiles=tiles_body)
        bridge.route("GET", "/city/tiles/list", lambda ctx: tiles_body if ctx.params.get("owned") == "owned" else grow_tiles_body(owned_only=True))
        # 4 parallel existing roads with midpoints spread inside the inset tile
        existing = [{"road": {"index": 30 + i, "version": 1}, "prefab": "Medium Road", "start": {"x": 100.0, "y": 0, "z": 100.0 + 200 * i}, "end": {"x": 400.0, "y": 0, "z": 100.0 + 200 * i}, "length": 300} for i in range(4)]
        bridge.route("GET", "/city/road-graph", {"area": {"x": 0, "z": 0, "radius": 1460}, "roadsMatched": 4, "roads": existing, "junctions": []})
        wd = self.tmpdir / "ap-tiles-done"
        cp = self.run_tool("autopilot.py", ["--workdir", str(wd), "--chunk", "20", "--pause", "0", "--grow-every", "5", "--tiles-every", "1", "--checkpoint-every", "0", "--max-rounds", "1", "--build-threshold", "999999999", "--apply", "--json", "--no-fsync"])
        self.assertEqual(cp.returncode, 0, cp.stderr)
        status = json.loads(cp.stdout)
        lt = status["tool_specific"]["last_tiles"]
        self.assertEqual((lt["with_roads"], lt["new_steps"], lt["queued"]), (1, 0, []))
        self.assertFalse((wd / "queue.json").exists())
        done = self.read_json(wd / "tiles_done.json")
        self.assertEqual(done["tiles"]["0,0"]["status"], "done")
        self.assertEqual(done["tiles"]["0,0"]["roads_inside"], 4)
        self.assertEqual(bridge.posts(), [])


# --------------------------------------------------------------------------- CLI surface


class PlannerSurfaceTests(unittest.TestCase):
    def test_help_and_module_entry_points(self):
        targets = [("mapscan.py", False), ("district.py", False), ("gridplan.py", False), ("grow.py", False), ("autopilot.py", False), ("cs2_helpers.mapscan", True), ("cs2_helpers.district", True), ("cs2_helpers.gridplan", True), ("cs2_helpers.grow", True), ("cs2_helpers.autopilot", True)]
        for target, is_module in targets:
            with self.subTest(target=target):
                cmd = [sys.executable, "-m", target, "--help"] if is_module else [sys.executable, str(HELPERS / target), "--help"]
                cp = subprocess.run(cmd, cwd=str(HELPERS), env=clean_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                self.assertEqual(cp.returncode, 0, cp.stderr)
                self.assertIn("usage:", cp.stdout)
                self.assertNotIn("Traceback", cp.stderr)
        # grow help advertises the dry-run default and --apply
        cp = subprocess.run([sys.executable, str(HELPERS / "grow.py"), "--help"], cwd=str(HELPERS), env=clean_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertIn("--apply", cp.stdout)
        self.assertIn("DRY-RUN BY DEFAULT", cp.stdout)
        self.assertIn("--allow-water-actions", cp.stdout)
        self.assertIn("--max-import-fees", cp.stdout)
        grow_help = " ".join(cp.stdout.split())
        self.assertIn("Max 150 m bins zoned per round, 0-10000; 0 = unlimited (default 10)", grow_help)
        self.assertIn("Hard cap on POST /build/zone operations per round, 1-100000, enforced inside quadrant recursion (default 400)", grow_help)
        # autopilot help advertises add and the explicit uncertain-replay escape hatch (default off)
        cp = subprocess.run([sys.executable, str(HELPERS / "autopilot.py"), "--help"], cwd=str(HELPERS), env=clean_env(), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertIn("add", cp.stdout)
        self.assertIn("DRY-RUN BY DEFAULT", cp.stdout)
        auto_help = " ".join(cp.stdout.split())
        self.assertIn("--allow-uncertain-replay", auto_help)
        self.assertIn("ESCAPE HATCH, default off", auto_help)

    def test_example_profile_is_loadable_and_has_no_numeric_prefab_ids(self):
        prof = grow.load_profile(HELPERS / "profiles" / "example.json")
        self.assertEqual(prof["schema"], "cs2-helpers/profile-v1")
        self.assertEqual(prof["roads"]["grid"], "Medium Road")
        self.assertEqual(prof["sites"]["pump"], [])
        self.assertEqual(prof["water"]["pump_sites"], [])
        for k, v in prof["zones"].items():
            self.assertIsInstance(v, str)
            self.assertFalse(v.strip().isdigit(), "profile values must be names, never numeric prefab ids")
        for k, v in prof["services"].items():
            self.assertIsInstance(v, str)
        self.assertEqual(prof["zones"]["com_high"], "CHANGE_ME_commercial_high", "com_high must be an obvious placeholder, not a real-looking prefab name")
        raw_example = (HELPERS / "profiles" / "example.json").read_text(encoding="utf-8")
        self.assertNotIn("CCP6 Commercial Low", raw_example)
        self.assertIn("CHANGE_ME_commercial_high", raw_example)


if __name__ == "__main__":
    unittest.main()
