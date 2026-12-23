"""Offline tests for the read-only live-save doctor (helpers/doctor.py, alias diagnose).

Everything runs against :class:`fake_bridge.FakeBridge`; the doctor must send GET requests
only (zero POST) and never write to the game.

    python -m unittest tests.test_doctor -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HELPERS = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(HELPERS) not in sys.path:
    sys.path.insert(0, str(HELPERS))

from fake_bridge import FakeBridge  # noqa: E402

from cs2_helpers import doctor as doc  # noqa: E402
from cs2_helpers.bridge import BridgeClient  # noqa: E402

REQUIRED_CHECK_FIELDS = ("id", "domain", "title", "status", "value", "unit", "thresholds", "summary", "evidence", "coverage", "notes")
CHECK_STATUSES = ("red", "yellow", "green", "gray")
VALID_DOMAINS = ("consistency", "finance", "utilities", "alerts", "services", "economy", "city", "traffic", "industry", "transit")


# --------------------------------------------------------------------------- environment / bodies


def clean_env(extra=None):
    env = os.environ.copy()
    for key in ("CS2MCP_TOKEN", "CS2_BRIDGE_URL", "CS2_HELPER_WORKDIR"):
        env.pop(key, None)
    env["PYTHONPATH"] = str(HELPERS) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for k in list(env):
        if k.startswith("NO_COLOR"):
            env.pop(k)
    if extra:
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = str(value)
    return env


def state_body(paused=True, frame=1000, forced=None, *, city=True, mode="Game", city_name="Testville", speed=None):
    sp = (0.0 if paused else 4.0) if speed is None else speed
    return {
        "gameMode": mode, "isLoading": False, "cityLoaded": city, "cityName": city_name if city else None,
        "simulation": None if not city else {"paused": paused, "selectedSpeed": sp, "effectiveSpeed": sp, "frameIndex": frame, "gameDateTime": "2028-01-05 11:29", "forcedPause": forced},
    }


def healthy_overview(money=3000000, **over):
    body = {"cityName": "Testville", "population": 11321, "populationWithMoveIn": 11350, "averageHappiness": 76.5, "averageHealth": 82.0, "money": money, "xp": 1234, "gameYear": 2029, "gameDateTime": "2029-05-01 12:00", "simulationPaused": True, "simulationSpeed": 0.0}
    body.update(over)
    return body


def healthy_services(fc=100000, fu=50000, sc=100000, su=50000, prod=425117, cons=171920, fulfilled=None, eimp=0, eexp=249557, battery=100, bcap=100):
    return {
        "electricity": {"production": prod, "consumption": cons, "fulfilledConsumption": cons if fulfilled is None else fulfilled, "batteryCharge": battery, "batteryCapacity": bcap, "import": eimp, "export": eexp},
        "water": {"freshCapacity": fc, "freshConsumption": fu, "sewageCapacity": sc, "sewageConsumption": su, "freshImport": 0, "freshExport": 0, "sewageExport": 0},
        "garbage": {"accumulationRate": 1000},
        "note": "aggregate totals only",
    }


def healthy_budget(income=1454009, expenses=-1197437, balance=256572, lines=None):
    exp = {"SubsidyResidential": 0, "LoanInterest": 0, "ImportElectricity": 0, "ImportWater": 0, "ExportSewage": 0, "ServiceUpkeep": 1197437, "ImportPoliceService": 0, "ImportAmbulanceService": 0, "ImportHearseService": 0, "ImportFireEngineService": 0, "ImportGarbageService": 0, "MapTileUpkeep": 0}
    if lines:
        exp.update(lines)
    return {"note": "monthly rates", "totalIncome": income, "totalExpenses": expenses, "totalTaxIncome": 1162117, "balance": balance, "moneyDelta": 10690, "income": {"TaxResidential": 187816}, "expenses": exp}


def healthy_demand(low=100, medium=40, high=0, com=55, ind=12, off=7):
    return {
        "note": "buildingDemand uses the game's internal 0-255 scale; values refresh only while the simulation runs",
        "residential": {"householdDemand": 77, "buildingDemand": {"lowDensity": low, "mediumDensity": medium, "highDensity": high}, "factors": {"lowDensity": {"Unemployment": -8, "Happiness": 36}}},
        "commercial": {"companyDemand": 14, "buildingDemand": com, "factors": {"LocalDemand": -1}},
        "industrial": {"companyDemand": 596, "buildingDemand": ind, "factors": {"UneducatedWorkforce": 270}},
        "office": {"companyDemand": 595, "buildingDemand": off, "factors": {"EducatedWorkforce": 40}},
        "storage": {"companyDemand": 0, "buildingDemand": 0},
    }


def healthy_labor(unemp=3.5, employed=1973):
    return {"employed": employed, "unemploymentRate": unemp, "homelessCitizens": 12, "homelessnessRate": 0.1, "jobs": {"total": 2043, "free": 36, "totalByEducation": {}, "freeByEducation": {}}, "ageStructure": {"children": 2161, "teens": 535, "adults": 8235, "seniors": 390, "totalCitizens": 11321}}


def healthy_loan(amount=0):
    return {"currentLoan": {"amount": amount, "dailyInterestRate": 0.0 if amount == 0 else 0.001, "dailyPayment": 0 if amount == 0 else 10}, "creditworthiness": 100000}


def healthy_service_budgets():
    return {"note": "budgetPercent range 50-150, 100 = default", "services": [
        {"name": "Post Service", "budgetPercent": 100, "efficiencyPercent": 98, "estimatedUpkeep": 50000, "buildings": 0},
        {"name": "Healthcare", "budgetPercent": 100, "efficiencyPercent": 95, "estimatedUpkeep": 80000, "buildings": 0},
        {"name": "Police Service", "budgetPercent": 100, "efficiencyPercent": 97, "estimatedUpkeep": 60000, "buildings": 0},
        {"name": "Electricity Service", "budgetPercent": 100, "efficiencyPercent": 100, "estimatedUpkeep": 90000, "buildings": 0},
    ]}


def healthy_notifications(counts=None, items=None, total=None):
    counts = {"Leveling Building": 4} if counts is None else counts
    if items is None:
        items = []
        for ntype, cnt in counts.items():
            for k in range(min(int(cnt), 5)):
                items.append({"type": ntype, "priority": 10, "location": {"x": 1.0, "y": 2.0, "z": 3.0}, "target": {"index": 1000 + len(items), "version": 1, "prefab": "SomeBuilding01"}})
    return {"total": int(sum(counts.values())) if total is None else int(total), "returned": len(items), "countsByType": dict(counts), "notifications": items}


def healthy_zoning(zoned=1000, empty=100, occupied=900, zonable=28805):
    return {"scope": "whole city", "zonableCells": zonable, "zonedCells": zoned, "byZone": {"EU Residential Medium": {"cells": zoned, "occupied": occupied, "empty": empty}}, "note": "empty zoned cells grow buildings while the simulation runs if demand exists"}


def healthy_buildings(total=10, returned=None):
    returned = total if returned is None else returned
    items = [{"entity": {"index": i + 1, "version": 1}, "prefab": "SmallHouse01" if i % 2 == 0 else "OfficeLow01", "isSubBuilding": False, "position": {"x": 1.0, "y": 2.0, "z": 3.0}} for i in range(int(returned))]
    return {"totalMatches": int(total), "returned": len(items), "note": "use entity index+version with /build/demolish", "buildings": items}


def healthy_traffic(flow=78, lanes=3, worst=None):
    return {
        "cityTrafficFlowPercent": flow, "cityTrafficVolume": 57, "cityRoadsAveraged": 333, "area": None, "roadsInArea": 667, "roadsWithTraffic": 621,
        "congestedRoads": {"below50Percent": 2, "below25Percent": 0}, "bottlenecks": {"count": 2, "lanes": lanes, "items": []},
        "worstRoads": worst if worst is not None else [{"road": {"index": 1, "version": 1}, "prefab": "Highway Oneway - 2 lanes", "flowPercent": 55.0, "worstPeriodFlowPercent": 40.0, "flowByPeriod": [60.0, 55.0, 58.0, 40.0], "volume": 100.0}],
        "note": "city traffic sample",
    }


def healthy_production(deficits=None, surpluses=None, count=2):
    return {"note": "production rates", "stalenessWarning": None, "count": count, "topDeficits": [] if deficits is None else deficits, "topSurpluses": [{"resource": "Timber", "balance": 4391443}] if surpluses is None else surpluses, "resources": [{"resource": "Timber", "production": 4874844, "consumption": 483401, "balance": 4391443, "stored": 637099, "maxProduction": 4874844}]}


def healthy_specialized(areas=None):
    return {"placeholders": [], "existingAreas": [] if areas is None else areas, "note": "area list"}


def healthy_transit_lines(lines=None):
    if lines is None:
        lines = [
            {"entity": {"index": 11, "version": 1}, "name": "1 line", "type": "bus", "stops": 8, "vehicles": 3, "passengersOnBoard": 60, "usage": 0.42, "lengthMeters": 8000.0},
            {"entity": {"index": 12, "version": 1}, "name": "Cargo line", "type": "cargo", "stops": 2, "vehicles": 2, "passengersOnBoard": 340000, "usage": 0.68, "lengthMeters": 5000.0},
        ]
    return {"totalMatches": len(lines), "returned": len(lines), "note": "stats from the game's transportation panel helper", "lines": lines}


FULL_ZONES = [
    {"name": "EU Residential Low", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Residential Medium", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Residential High", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Residential Mixed Old Town", "areaType": "Residential", "office": False, "locked": False},
    {"name": "EU Commercial Low", "areaType": "Commercial", "office": False, "locked": False},
    {"name": "Office Low", "areaType": "Office", "office": True, "locked": False},
    {"name": "Industrial Manufacturing", "areaType": "Industrial", "office": False, "locked": False},
]


class DoctorCase(unittest.TestCase):
    def setUp(self):
        self.bridge = FakeBridge().start()
        self._tmp = tempfile.TemporaryDirectory(prefix="cs2doc_test_")
        self.tmpdir = Path(self._tmp.name)
        self.workdir = self.tmpdir / "wd"

    def tearDown(self):
        self.bridge.stop()
        self._tmp.cleanup()

    def run_tool(self, script_or_module, args, *, module=False, env_extra=None, timeout=90, bridge_url=True):
        cmd = [sys.executable, "-m", script_or_module] if module else [sys.executable, str(HELPERS / script_or_module)]
        args = [str(a) for a in args]
        if bridge_url:
            args = ["--bridge-url", self.bridge.url] + args
        return subprocess.run(cmd + args, cwd=str(HELPERS), env=clean_env(env_extra), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)

    def run_doctor(self, *args, workdir=None, script="doctor.py", module=False, bridge_url=True, timeout=90):
        wd = workdir or self.workdir
        full = ["--workdir", str(wd), "--no-fsync"] + list(args)
        return self.run_tool(script, full, module=module, timeout=timeout, bridge_url=bridge_url)

    def read_json(self, path):
        return json.loads(Path(path).read_text(encoding="utf-8"))

    def check(self, report, cid):
        for c in report["checks"]:
            if c["id"] == cid:
                return c
        self.fail(f"check {cid!r} not found in {[c['id'] for c in report['checks']]}")

    def assert_zero_post(self):
        self.assertEqual(self.bridge.posts(), [], "doctor must never send a POST")
        self.assertTrue(all(r["method"] == "GET" for r in self.bridge.requests), "doctor must only send GET requests")


def install_healthy(bridge: FakeBridge, *, overview=None, services=None, demand=None, labor=None, loan=None, budget=None, service_budgets=None,
                    notifications=None, zoning=None, buildings=None, traffic="default", production="default", specialized="default", transit="default"):
    """Install a fully healthy GET dataset. Pass ``None`` for an optional endpoint to make it 404 (unavailable)."""
    bridge.route("GET", "/city/overview", overview if overview is not None else healthy_overview())
    bridge.route("GET", "/city/services", services if services is not None else healthy_services())
    bridge.route("GET", "/city/demand", demand if demand is not None else healthy_demand())
    bridge.route("GET", "/city/labor", labor if labor is not None else healthy_labor())
    bridge.route("GET", "/city/loan", loan if loan is not None else healthy_loan())
    bridge.route("GET", "/city/budget", budget if budget is not None else healthy_budget())
    bridge.route("GET", "/city/service-budgets", service_budgets if service_budgets is not None else healthy_service_budgets())
    bridge.route("GET", "/city/notifications", notifications if notifications is not None else healthy_notifications())
    bridge.route("GET", "/city/zoning", zoning if zoning is not None else healthy_zoning())
    bridge.route("GET", "/city/buildings", buildings if buildings is not None else healthy_buildings())
    for path, spec, default in (("/city/traffic", traffic, healthy_traffic()), ("/city/production", production, healthy_production()), ("/build/specialized-area/list", specialized, healthy_specialized()), ("/transit/lines", transit, healthy_transit_lines())):
        if spec == "default":
            bridge.route("GET", path, default)
        elif spec is None:
            bridge.route("GET", path, (404, {"error": f"unknown endpoint: {path}"}))
        else:
            bridge.route("GET", path, spec)
    bridge.route("GET", "/zones", {"zones": FULL_ZONES, "note": "use name with /build/zone"})
    bridge.route("GET", "/prefabs", {"category": "building", "totalMatches": 0, "returned": 0, "prefabs": []})
    bridge.route("GET", "/prefabs/info", (404, {"error": "unknown prefab"}))
    return bridge


# =========================================================================== tests


class DoctorHealthyTests(DoctorCase):
    def test_healthy_city_all_green_schema_files_zero_post(self):
        install_healthy(self.bridge)
        cp = self.run_doctor("--json")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        self.assertEqual(report["schema"], "cs2-helpers/diagnose-v1")
        self.assertEqual(report["tool"], "doctor")
        self.assertEqual(report["mode"], "read-only")
        self.assertTrue(report["read_only"])
        self.assertEqual(report["overall"], "green")
        self.assertEqual(len(report["checks"]), 29)
        self.assertEqual(report["summary"], {"red": 0, "yellow": 0, "green": 29, "gray": 0})
        self.assertFalse(report["data_truncated"])
        self.assertEqual(report["truncation"], [])
        self.assertEqual(report["warnings"], [])
        # check schema
        for c in report["checks"]:
            for field in REQUIRED_CHECK_FIELDS:
                self.assertIn(field, c, f"{c.get('id')} missing {field}")
            self.assertIn(c["status"], CHECK_STATUSES)
            self.assertEqual(c["status"], "green", f"{c['id']} should be green: {c['summary']}")
            self.assertIn(c["coverage"], ("complete", "partial", "unavailable"))
            self.assertIsInstance(c["evidence"], dict)
            self.assertTrue(c["evidence"], f"{c['id']} should carry evidence")
            self.assertIn(c["domain"], VALID_DOMAINS)
        ids = [c["id"] for c in report["checks"]]
        self.assertEqual(len(ids), len(set(ids)), "check ids must be unique")
        for expected in ("consistency", "finance.cash", "finance.monthly_balance", "finance.loan_interest", "finance.import_fees", "utilities.water", "utilities.power",
                         "alerts.electricity", "alerts.water", "alerts.sewage", "alerts.healthcare", "alerts.deathcare", "alerts.police", "alerts.fire", "alerts.garbage", "alerts.no_road", "alerts.abandoned", "alerts.industry_inputs", "alerts.traffic",
                         "service_budgets.efficiency", "labor.unemployment", "demand.building", "zoning.vacancy", "city.buildings", "traffic.flow", "traffic.bottlenecks", "industry.city_balance", "industry.extraction_data", "transit.waste"):
            self.assertIn(expected, ids)
        # snapshot
        snap = report["snapshot"]
        self.assertTrue(snap["stable"])
        self.assertEqual(snap["drift"], {"framesElapsed": 0, "speedChanged": False, "cityChanged": False})
        self.assertEqual(snap["start"]["frameIndex"], 1000)
        self.assertEqual(snap["end"]["frameIndex"], 1000)
        self.assertEqual(snap["start"]["cityName"], "Testville")
        self.assertTrue(snap["start"]["takenAt"])
        # representative evidence
        cash = self.check(report, "finance.cash")
        self.assertEqual((cash["value"], cash["unit"]), (3000000, "money"))
        self.assertEqual(cash["thresholds"], {"yellow": 250000.0, "red": 0})
        self.assertEqual(cash["evidence"]["endpoint"], "/city/overview")
        water = self.check(report, "utilities.water")
        self.assertEqual(water["value"], 50.0)
        self.assertEqual(water["thresholds"], {"yellow": 80.0, "red": 95.0})
        power = self.check(report, "utilities.power")
        self.assertEqual(power["value"], 425117)
        self.assertEqual(power["evidence"]["values"]["fulfilledConsumption"], 171920)
        eff = self.check(report, "service_budgets.efficiency")
        self.assertEqual(eff["value"], 95.0)
        self.assertEqual(len(eff["evidence"]["services"]), 4)
        bal = self.check(report, "finance.monthly_balance")
        self.assertEqual(bal["value"], 256572)
        self.assertEqual(self.check(report, "labor.unemployment")["value"], 3.5)
        self.assertEqual(self.check(report, "demand.building")["value"], 100)
        self.assertEqual(self.check(report, "zoning.vacancy")["value"], 10.0)
        bld = self.check(report, "city.buildings")
        self.assertEqual((bld["value"], bld["evidence"]["totalMatches"], bld["evidence"]["returned"], bld["evidence"]["data_truncated"]), (10, 10, 10, False))
        self.assertEqual(self.check(report, "traffic.flow")["value"], 78)
        self.assertEqual(self.check(report, "traffic.bottlenecks")["value"], 3)
        self.assertEqual(self.check(report, "transit.waste")["value"], 0)
        # alerts detail: only the unmapped Leveling Building icons
        alerts = report["domains"]["alerts"]["detail"]
        self.assertEqual(alerts["unmappedIcons"], {"Leveling Building": 4})
        self.assertEqual(alerts["countsByType"], {"Leveling Building": 4})
        self.assertEqual(alerts["total"], 4)
        # optional t11 diagnostics probes: not implemented on the fake bridge -> missing, graceful
        diag = report["diagnostics"]
        self.assertTrue(diag["probed"])
        self.assertEqual(set(diag["endpoints"]), {"utility_topology", "service_diagnostics", "industry_diagnostics", "freight_diagnostics"})
        for key, entry in diag["endpoints"].items():
            self.assertEqual(entry["status"], "missing", key)
            self.assertEqual(entry["method"], "GET")
            self.assertIn("404", entry["detail"])
            self.assertEqual(entry["path"], {"utility_topology": "/city/utility-topology", "service_diagnostics": "/city/service-diagnostics", "industry_diagnostics": "/city/industry-diagnostics", "freight_diagnostics": "/city/freight-diagnostics"}[key])
        self.assertEqual(len(diag["missing"]), 4)
        self.assertEqual(diag["available"], [])
        # missing optional diagnostics never masked the city status
        self.assertEqual(report["overall"], "green")
        # every recorded endpoint is a GET
        self.assertTrue(report["endpointsUsed"])
        self.assertTrue(all(e["method"] == "GET" for e in report["endpointsUsed"]))
        self.assertTrue(all(e["path"].startswith("/") for e in report["endpointsUsed"]))
        for path in ("/ping", "/state", "/city/overview", "/city/services", "/city/budget", "/city/notifications", "/city/service-budgets", "/city/buildings", "/city/zoning", "/city/traffic", "/city/production", "/build/specialized-area/list", "/transit/lines", "/city/utility-topology"):
            self.assertIn(path, [e["path"] for e in report["endpointsUsed"]], path)
        # files
        disk = self.read_json(self.workdir / "diagnose.json")
        self.assertEqual(disk, report)
        status = self.read_json(self.workdir / "status.json")
        self.assertEqual(status["tool"], "doctor")
        self.assertEqual(status["state"], "done")
        self.assertEqual(status["tool_specific"]["overall"], "green")
        self.assertEqual(status["tool_specific"]["schema"], "cs2-helpers/diagnose-v1")
        self.assertEqual(status["tool_specific"]["exit_reason"], None)
        self.assertTrue((self.workdir / "events.jsonl").exists())
        ev = [json.loads(line) for line in (self.workdir / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        names = [e["event"] for e in ev]
        for expected in ("run.start", "preflight", "doctor.snapshot", "doctor.report", "run.end"):
            self.assertIn(expected, names)
        self.assertTrue((self.workdir / "run.log").exists())
        self.assertFalse((self.workdir / ".lock").exists(), "doctor must not take a writer lock")

    def test_human_table_plain_and_colour(self):
        install_healthy(self.bridge)
        cp = self.run_doctor("--checks", "finance,utilities,consistency")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        out = cp.stdout
        self.assertNotIn("\x1b[", out, "auto colour must stay plain when stdout is not a TTY")
        self.assertIn("OVERALL: GREEN", out)
        self.assertIn("finance.cash", out)
        self.assertIn("utilities.water", out)
        self.assertIn("red=0  yellow=0  green=7  gray=0", out, "finance 4 + utilities 2 + consistency 1")
        self.assertIn("3000000 money", out, "large integral values print in full, not as 3e+06")
        self.assertIn("read-only: zero POST requests", out)
        self.assertIn("data_truncated=False", out)
        # forced colour
        cp2 = self.run_doctor("--color", "always", "--checks", "finance", workdir=self.tmpdir / "wd-color")
        self.assertEqual(cp2.returncode, 0, cp2.stderr)
        self.assertIn("\x1b[32m", cp2.stdout, "green checks are painted")
        self.assertIn("\x1b[1m", cp2.stdout)
        cp3 = self.run_doctor("--color", "never", "--checks", "finance", workdir=self.tmpdir / "wd-nocolor")
        self.assertNotIn("\x1b[", cp3.stdout)
        # diagnose alias script and module entry points produce the same schema
        cp4 = self.run_doctor("--json", "--checks", "finance", workdir=self.tmpdir / "wd-alias", script="diagnose.py")
        self.assertEqual(cp4.returncode, 0, cp4.stderr)
        self.assertEqual(json.loads(cp4.stdout)["schema"], "cs2-helpers/diagnose-v1")
        cp5 = self.run_doctor("--json", "--checks", "finance", workdir=self.tmpdir / "wd-mod", script="cs2_helpers.doctor", module=True)
        self.assertEqual(cp5.returncode, 0, cp5.stderr)
        self.assertEqual(json.loads(cp5.stdout)["tool"], "doctor")
        self.assert_zero_post()

    def test_out_file_matches_workdir_report(self):
        install_healthy(self.bridge)
        out = self.tmpdir / "reports" / "my-diagnosis.json"
        cp = self.run_doctor("--json", "--out", str(out))
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertTrue(out.exists())
        self.assertEqual(self.read_json(out), self.read_json(self.workdir / "diagnose.json"))
        self.assertEqual(json.loads(cp.stdout), self.read_json(out))
        # Compare the actual files rather than raw path strings: on Windows CI the
        # temp directory may be reported either as a short 8.3 path (RUNNER~1) or
        # as the long profile path while both point at the same file.
        outputs = json.loads(cp.stdout)["outputs"]
        self.assertTrue(Path(outputs["report"]).samefile(self.workdir / "diagnose.json"), outputs)
        self.assertTrue(Path(outputs["out"]).samefile(out), outputs)


class DoctorDefectTests(DoctorCase):
    def test_missing_core_endpoint_is_gray_not_green(self):
        install_healthy(self.bridge)
        self.bridge.route("GET", "/city/services", (500, {"error": "simulation thread did not respond within 10s"}))
        cp = self.run_doctor("--json")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        for cid in ("utilities.water", "utilities.power"):
            c = self.check(report, cid)
            self.assertEqual(c["status"], "gray", cid)
            self.assertEqual(c["coverage"], "unavailable")
            self.assertIsNone(c["value"])
        self.assertNotEqual(report["overall"], "green", "unknown utility data must never be reported as overall green")
        self.assertEqual(report["overall"], "yellow", "gray checks make overall yellow unless something is red")
        self.assertIn("services_unavailable", [w["code"] for w in report["warnings"]])
        self.assertIn("services", report["errors"])
        # other checks are still evaluated
        self.assertEqual(self.check(report, "finance.cash")["status"], "green")
        self.assertEqual(report["summary"]["gray"], 2)

    def test_missing_optional_existing_endpoints_are_gray(self):
        install_healthy(self.bridge, traffic=None, production=None, specialized=None, transit=None)
        cp = self.run_doctor("--json")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        for cid in ("traffic.flow", "traffic.bottlenecks", "industry.city_balance", "industry.extraction_data", "transit.waste"):
            c = self.check(report, cid)
            self.assertEqual(c["status"], "gray", cid)
            self.assertEqual(c["coverage"], "unavailable")
            self.assertIsNone(c["value"])
        self.assertEqual(report["summary"]["gray"], 5)  # traffic.flow + traffic.bottlenecks + industry.city_balance + industry.extraction_data + transit.waste
        self.assertEqual(report["overall"], "yellow")
        codes = [w["code"] for w in report["warnings"]]
        for expected in ("traffic_unavailable", "production_unavailable", "specialized_areas_unavailable", "transit_lines_unavailable"):
            self.assertIn(expected, codes)

    def test_water_and_power_red_yellow_green_levels(self):
        # --- water yellow: fresh at 85% (>= 80, < 95), sewage 50%
        install_healthy(self.bridge, services=healthy_services(fu=85000))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "w-yellow")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        w = self.check(report, "utilities.water")
        self.assertEqual((w["status"], w["value"]), ("yellow", 85.0))
        self.assertIn("fresh 85000/100000=85.0%", w["summary"])
        self.assertEqual(report["overall"], "yellow")
        self.assert_zero_post()
        # --- water red: fresh at 96%
        install_healthy(self.bridge, services=healthy_services(fu=96000))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "w-red")
        report = json.loads(cp.stdout)
        w = self.check(report, "utilities.water")
        self.assertEqual((w["status"], w["value"]), ("red", 96.0))
        self.assertEqual(report["overall"], "red")
        # --- water red via severe shortage icon even at low utilisation
        install_healthy(self.bridge, notifications=healthy_notifications({"NotEnoughWater": 1, "Water Notification": 1, "Leveling Building": 2}))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "w-severe")
        report = json.loads(cp.stdout)
        w = self.check(report, "utilities.water")
        self.assertEqual(w["status"], "red")
        self.assertIn("NotEnoughWater", w["summary"])
        self.assertEqual(self.check(report, "alerts.water")["status"], "yellow")  # 2 icons -> yellow in the alert category, red in the utility check via severe icon
        # --- water yellow via ordinary water/sewage icons at low utilisation
        install_healthy(self.bridge, notifications=healthy_notifications({"Water Notification": 1, "Sewage Notification": 1, "Pipeline Not Connected": 2, "Leveling Building": 1}))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "w-icons")
        report = json.loads(cp.stdout)
        w = self.check(report, "utilities.water")
        self.assertEqual(w["status"], "yellow")
        self.assertEqual(self.check(report, "alerts.sewage")["status"], "yellow")
        self.assertEqual(self.check(report, "alerts.water")["status"], "yellow")
        self.assert_zero_post()
        # --- power red: production < consumption
        install_healthy(self.bridge, services=healthy_services(prod=100000, cons=200000))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "p-red")
        report = json.loads(cp.stdout)
        p = self.check(report, "utilities.power")
        self.assertEqual(p["status"], "red")
        self.assertIn("production 100000 < consumption 200000", p["summary"])
        self.assertEqual(report["overall"], "red")
        # --- power red: fulfilledConsumption below consumption
        install_healthy(self.bridge, services=healthy_services(prod=425117, cons=171920, fulfilled=150000))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "p-unmet")
        report = json.loads(cp.stdout)
        p = self.check(report, "utilities.power")
        self.assertEqual(p["status"], "red")
        self.assertIn("fulfilledConsumption 150000", p["summary"])
        # --- power yellow via power alert icons with healthy production
        install_healthy(self.bridge, notifications=healthy_notifications({"Powerline Not Connected - Low": 1, "Electricity Notification": 1, "Leveling Building": 1}))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "p-yellow")
        report = json.loads(cp.stdout)
        p = self.check(report, "utilities.power")
        self.assertEqual(p["status"], "yellow")
        self.assertEqual(self.check(report, "alerts.electricity")["status"], "yellow")
        self.assertEqual(self.check(report, "alerts.electricity")["value"], 2)
        self.assertEqual(self.check(report, "utilities.water")["status"], "green")
        # --- power red via severe shortage icon
        install_healthy(self.bridge, notifications=healthy_notifications({"NotEnoughElectricity": 1}))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "p-severe")
        report = json.loads(cp.stdout)
        self.assertEqual(self.check(report, "utilities.power")["status"], "red")
        self.assertEqual(self.check(report, "alerts.electricity")["status"], "yellow")
        # --- power red via more than --power-alerts-red icons
        install_healthy(self.bridge, notifications=healthy_notifications({"Powerline Not Connected - Low": 6}))
        cp = self.run_doctor("--json", "--power-alerts-red", "5", workdir=self.tmpdir / "p-many")
        report = json.loads(cp.stdout)
        self.assertEqual(self.check(report, "utilities.power")["status"], "red")
        self.assertEqual(self.check(report, "alerts.electricity")["status"], "red")
        self.assert_zero_post()

    def test_finance_cash_balance_loan_and_import_fees(self):
        # --- import fees: any positive fee is yellow by default; above --import-red is red
        install_healthy(self.bridge, budget=healthy_budget(lines={"ImportElectricity": 5000, "ImportGarbageService": 300}))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "imp-yellow")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        imp = self.check(report, "finance.import_fees")
        self.assertEqual((imp["status"], imp["value"], imp["unit"]), ("yellow", 5300, "money/month"))
        self.assertEqual(imp["thresholds"], {"yellow": 0.0, "red": 100000.0})
        self.assertEqual(imp["evidence"]["imports"], {"ImportElectricity": 5000, "ImportGarbageService": 300})
        self.assertIn("ImportElectricity=5000", imp["summary"])
        self.assertEqual(report["overall"], "yellow")
        self.assertEqual(self.check(report, "finance.loan_interest")["status"], "green")
        # red: total above --import-red
        install_healthy(self.bridge, budget=healthy_budget(lines={"ImportElectricity": 150000}))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "imp-red")
        report = json.loads(cp.stdout)
        self.assertEqual(self.check(report, "finance.import_fees")["status"], "red")
        self.assertEqual(report["overall"], "red")
        # custom --import-red 1000 makes 5300 red; --import-yellow 6000 makes it green
        install_healthy(self.bridge, budget=healthy_budget(lines={"ImportElectricity": 5000, "ImportGarbageService": 300}))
        cp = self.run_doctor("--json", "--import-red", "1000", workdir=self.tmpdir / "imp-custom-red")
        self.assertEqual(self.check(json.loads(cp.stdout), "finance.import_fees")["status"], "red")
        cp = self.run_doctor("--json", "--import-yellow", "6000", workdir=self.tmpdir / "imp-custom-green")
        self.assertEqual(self.check(json.loads(cp.stdout), "finance.import_fees")["status"], "green")
        # --- cash yellow / red
        install_healthy(self.bridge, overview=healthy_overview(money=200000))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "cash-y").stdout)
        self.assertEqual((self.check(report, "finance.cash")["status"], self.check(report, "finance.cash")["value"]), ("yellow", 200000))
        install_healthy(self.bridge, overview=healthy_overview(money=-5))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "cash-r").stdout)
        self.assertEqual(self.check(report, "finance.cash")["status"], "red")
        install_healthy(self.bridge, overview=healthy_overview(money=250000))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "cash-eq").stdout)
        self.assertEqual(self.check(report, "finance.cash")["status"], "green", "money == reserve is still green")
        # --- monthly balance: negative -> red; thin margin (< 5% of income) -> yellow
        install_healthy(self.bridge, budget=healthy_budget(income=2000000, expenses=-2100000, balance=-100000))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "bal-r").stdout)
        self.assertEqual(self.check(report, "finance.monthly_balance")["status"], "red")
        install_healthy(self.bridge, budget=healthy_budget(income=2000000, expenses=-1950000, balance=50000))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "bal-y").stdout)
        b = self.check(report, "finance.monthly_balance")
        self.assertEqual(b["status"], "yellow")
        self.assertEqual(b["thresholds"]["yellow"], 100000.0)
        # balance missing but income/expenses present -> derived (income + negative expenses)
        bad = healthy_budget(income=2000000, expenses=-1900000, balance=1)
        bad.pop("balance")
        install_healthy(self.bridge, budget=bad)
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "bal-derived").stdout)
        self.assertEqual((self.check(report, "finance.monthly_balance")["value"], self.check(report, "finance.monthly_balance")["status"]), (100000, "green"))
        # --- loan interest: 0 green, small > 0 yellow, above --loan-red red
        install_healthy(self.bridge, budget=healthy_budget(lines={"LoanInterest": 500}), loan=healthy_loan(100000))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "loan-y").stdout)
        li = self.check(report, "finance.loan_interest")
        self.assertEqual((li["status"], li["value"]), ("yellow", 500))
        self.assertEqual(li["evidence"]["loan"]["amount"], 100000)
        install_healthy(self.bridge, budget=healthy_budget(lines={"LoanInterest": 150000}), loan=healthy_loan(300000))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "loan-r").stdout)
        self.assertEqual(self.check(report, "finance.loan_interest")["status"], "red")
        self.assert_zero_post()

    def test_alert_categories_yellow_red_and_threshold_override(self):
        counts = {"Healthcare Not Enough": 2, "Hearse Notification": 9, "Fire Hazard": 5, "Crime Rate High": 1, "Garbage Piling Up": 2, "No Road Access": 1, "Abandoned Building": 1, "No Inputs": 3, "Traffic Bottleneck Notification": 4, "Water Notification": 1, "Sewage Notification": 1, "Electricity Notification": 1, "Leveling Building": 4, "Turned Off": 3, "MissingUneducatedWorkers": 1}
        install_healthy(self.bridge, notifications=healthy_notifications(counts), traffic=healthy_traffic(flow=85, lanes=1), production=healthy_production(deficits=[]))
        cp = self.run_doctor("--json")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        expected = {"alerts.healthcare": ("yellow", 2), "alerts.deathcare": ("yellow", 9), "alerts.fire": ("red", 5), "alerts.police": ("yellow", 1), "alerts.garbage": ("yellow", 2),
                    "alerts.no_road": ("yellow", 1), "alerts.abandoned": ("yellow", 1), "alerts.industry_inputs": ("yellow", 3), "alerts.traffic": ("yellow", 4),
                    "alerts.water": ("yellow", 1), "alerts.sewage": ("yellow", 1), "alerts.electricity": ("yellow", 1)}
        for cid, (status, value) in expected.items():
            c = self.check(report, cid)
            self.assertEqual((c["status"], c["value"]), (status, value), cid)
            self.assertEqual(c["unit"], "icons")
            self.assertEqual(c["thresholds"]["yellow"], 1.0)
        self.assertEqual(self.check(report, "alerts.deathcare")["thresholds"]["red"], 10.0)
        self.assertEqual(self.check(report, "alerts.industry_inputs")["thresholds"]["red"], 21.0)
        self.assertEqual(self.check(report, "alerts.police")["thresholds"]["red"], 5.0)
        self.assertIn("Hearse Notification x9", self.check(report, "alerts.deathcare")["summary"])
        self.assertEqual(self.check(report, "alerts.deathcare")["evidence"]["countsByType"], {"Hearse Notification": 9})
        # targets are attached to the matching category (first few)
        self.assertTrue(self.check(report, "alerts.fire")["evidence"]["targets"])
        self.assertEqual(self.check(report, "alerts.fire")["evidence"]["targets"][0]["type"], "Fire Hazard")
        det = report["domains"]["alerts"]["detail"]
        self.assertEqual(det["unmappedIcons"], {"Leveling Building": 4, "Turned Off": 3, "MissingUneducatedWorkers": 1})
        self.assertEqual(det["categories"]["fire"]["count"], 5)
        self.assertEqual(report["overall"], "red")
        self.assertEqual(self.check(report, "industry.city_balance")["status"], "yellow", "3 deficits and No Inputs 3 -> yellow")
        self.assertEqual(self.check(report, "utilities.power")["status"], "yellow")
        # --- red thresholds: deathcare 10, industry_inputs 21, traffic 5, water 5
        counts2 = {"Hearse Notification": 10, "No Inputs": 21, "Traffic Bottleneck Notification": 5, "Water Notification": 5, "Sewage Notification": 5, "Healthcare Not Enough": 5}
        install_healthy(self.bridge, notifications=healthy_notifications(counts2), traffic=healthy_traffic(flow=90, lanes=1), production=healthy_production(deficits=[]))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "alerts-red").stdout)
        for cid in ("alerts.deathcare", "alerts.industry_inputs", "alerts.traffic", "alerts.water", "alerts.sewage", "alerts.healthcare"):
            self.assertEqual(self.check(report, cid)["status"], "red", cid)
        self.assertEqual(self.check(report, "industry.city_balance")["status"], "red", "No Inputs 21 > 20")
        # --- --alert-red overrides every category's red threshold and shows in thresholds
        counts3 = {"Crime Rate High": 2, "Fire Hazard": 4, "No Road Access": 3}
        install_healthy(self.bridge, notifications=healthy_notifications(counts3), traffic=healthy_traffic(flow=90, lanes=1))
        report = json.loads(self.run_doctor("--json", "--alert-red", "3", workdir=self.tmpdir / "alerts-override").stdout)
        self.assertEqual((self.check(report, "alerts.police")["status"], self.check(report, "alerts.police")["thresholds"]["red"]), ("yellow", 3.0))
        self.assertEqual((self.check(report, "alerts.fire")["status"], self.check(report, "alerts.fire")["thresholds"]["red"]), ("red", 3.0))
        self.assertEqual((self.check(report, "alerts.no_road")["status"], self.check(report, "alerts.no_road")["thresholds"]["red"]), ("red", 3.0))
        # --- notifications missing -> every alert check gray, never green
        install_healthy(self.bridge)
        self.bridge.route("GET", "/city/notifications", (503, {"error": "simulation thread did not respond"}))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "alerts-gray").stdout)
        for cid, _t, _r in doc.ALERT_CATEGORIES:
            c = self.check(report, "alerts." + cid)
            self.assertEqual(c["status"], "gray", cid)
            self.assertEqual(c["coverage"], "unavailable")
            self.assertIsNone(c["value"])
        self.assertEqual(report["summary"]["gray"], 12)
        self.assertNotEqual(report["overall"], "green")

    def test_services_economy_zoning_and_thresholds(self):
        # --- service efficiency: 80 -> yellow, 70 -> red
        sb = healthy_service_budgets()
        sb["services"][1]["efficiencyPercent"] = 80
        install_healthy(self.bridge, service_budgets=sb)
        report = json.loads(self.run_doctor("--json").stdout)
        eff = self.check(report, "service_budgets.efficiency")
        self.assertEqual((eff["status"], eff["value"]), ("yellow", 80))
        self.assertEqual(eff["thresholds"], {"yellow": 90.0, "red": 75.0})
        self.assertTrue(any("buildings" in n for n in eff["notes"]), "notes explain that the bridge's buildings field is not used")
        self.assertEqual(report["overall"], "yellow")
        sb["services"][1]["efficiencyPercent"] = 70
        install_healthy(self.bridge, service_budgets=sb)
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "eff-red").stdout)
        eff = self.check(report, "service_budgets.efficiency")
        self.assertEqual((eff["status"], eff["value"]), ("red", 70))
        self.assertIn("Healthcare", eff["summary"])
        # --- unemployment: 7 -> yellow, 12 -> red
        install_healthy(self.bridge, labor=healthy_labor(unemp=7.0))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "unemp-y").stdout)
        self.assertEqual((self.check(report, "labor.unemployment")["status"], self.check(report, "labor.unemployment")["value"]), ("yellow", 7.0))
        install_healthy(self.bridge, labor=healthy_labor(unemp=12.0))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "unemp-r").stdout)
        self.assertEqual(self.check(report, "labor.unemployment")["status"], "red")
        install_healthy(self.bridge)
        report = json.loads(self.run_doctor("--json", "--unemployment-red", "3.0", "--unemployment-yellow", "2.0", workdir=self.tmpdir / "unemp-custom").stdout)
        self.assertEqual(self.check(report, "labor.unemployment")["status"], "red", "3.5 > custom red 3.0")
        # --- demand: all zero -> red; max 5 -> yellow
        install_healthy(self.bridge, demand=healthy_demand(low=0, medium=0, high=0, com=0, ind=0, off=0))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "demand-r").stdout)
        d = self.check(report, "demand.building")
        self.assertEqual((d["status"], d["value"]), ("red", 0))
        install_healthy(self.bridge, demand=healthy_demand(low=5, medium=0, high=0, com=2, ind=0, off=0))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "demand-y").stdout)
        self.assertEqual((self.check(report, "demand.building")["status"], self.check(report, "demand.building")["value"]), ("yellow", 5))
        # --- zoning vacancy: 40% -> yellow, 60% -> red
        install_healthy(self.bridge, zoning=healthy_zoning(zoned=1000, empty=400, occupied=600))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "vac-y").stdout)
        z = self.check(report, "zoning.vacancy")
        self.assertEqual((z["status"], z["value"]), ("yellow", 40.0))
        self.assertEqual(z["evidence"]["emptyZonedCells"], 400)
        install_healthy(self.bridge, zoning=healthy_zoning(zoned=1000, empty=600, occupied=400))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "vac-r").stdout)
        self.assertEqual((self.check(report, "zoning.vacancy")["status"], self.check(report, "zoning.vacancy")["value"]), ("red", 60.0))
        self.assert_zero_post()

    def test_buildings_and_notifications_truncation_flags(self):
        # healthy: complete inventory
        install_healthy(self.bridge)
        report = json.loads(self.run_doctor("--json").stdout)
        self.assertFalse(report["data_truncated"])
        self.assertEqual(report["truncation"], [])
        # truncated: bridge caps /city/buildings at 500 while totalMatches is 1234
        install_healthy(self.bridge, buildings=healthy_buildings(total=1234, returned=500))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "trunc-b")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertTrue(report["data_truncated"])
        self.assertEqual(len(report["truncation"]), 1)
        tr = report["truncation"][0]
        self.assertEqual((tr["source"], tr["limit"], tr["returned"], tr["total"]), ("/city/buildings", 500, 500, 1234))
        b = self.check(report, "city.buildings")
        self.assertEqual((b["status"], b["value"], b["coverage"]), ("yellow", 500, "partial"))
        self.assertTrue(b["evidence"]["data_truncated"])
        self.assertIn("data_truncated", b["summary"])
        self.assertEqual(b["evidence"]["totalMatches"], 1234)
        self.assertEqual(report["overall"], "yellow")
        self.assertEqual(report["domains"]["city"]["detail"]["buildings_totalMatches"], 1234)
        self.assertEqual(report["domains"]["city"]["detail"]["buildings_limit"], 500)
        # exactly at the cap without more matches is not truncated
        install_healthy(self.bridge, buildings=healthy_buildings(total=500, returned=500))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "trunc-eq").stdout)
        self.assertFalse(report["data_truncated"])
        self.assertEqual(self.check(report, "city.buildings")["status"], "green")
        self.assertEqual(self.check(report, "city.buildings")["coverage"], "complete")
        # notifications item list truncated: total 1200, returned fewer; countsByType still city-wide
        install_healthy(self.bridge, notifications=healthy_notifications({"Leveling Building": 1200, "Fire Hazard": 2}))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "trunc-n").stdout)
        self.assertTrue(report["data_truncated"])
        srcs = {t["source"]: t for t in report["truncation"]}
        self.assertIn("/city/notifications", srcs)
        self.assertEqual(srcs["/city/notifications"]["total"], 1202)
        fire = self.check(report, "alerts.fire")
        self.assertEqual((fire["status"], fire["value"]), ("yellow", 2))
        self.assertTrue(any("truncated" in n for n in fire["notes"]))
        self.assertEqual(report["domains"]["alerts"]["detail"]["total"], 1202)
        self.assert_zero_post()


class DoctorExtendedTests(DoctorCase):
    def test_traffic_flow_bottlenecks_levels(self):
        # red flow 39, 20 bottleneck lanes (yellow range)
        install_healthy(self.bridge, traffic=healthy_traffic(flow=39, lanes=20, worst=[{"prefab": "Medium Road", "flowPercent": 2.0, "worstPeriodFlowPercent": 2.0, "volume": 30.0}]))
        report = json.loads(self.run_doctor("--json").stdout)
        f, b = self.check(report, "traffic.flow"), self.check(report, "traffic.bottlenecks")
        self.assertEqual((f["status"], f["value"], f["unit"]), ("red", 39, "%"))
        self.assertEqual((b["status"], b["value"], b["unit"]), ("yellow", 20, "lanes"))
        self.assertEqual(b["thresholds"], {"yellow": "> 5", "red": "> 20"})
        self.assertEqual(f["evidence"]["worstRoads"][0]["flowPercent"], 2.0)
        self.assertEqual(f["evidence"]["worstPeriodFlowBelow25"], 1)
        self.assertEqual(report["overall"], "red")
        # yellow flow 60 with few lanes
        install_healthy(self.bridge, traffic=healthy_traffic(flow=60, lanes=3))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "tf-y").stdout)
        self.assertEqual(self.check(report, "traffic.flow")["status"], "yellow")
        self.assertEqual(self.check(report, "traffic.bottlenecks")["status"], "green")
        # green flow 78 but lanes 8 -> flow yellow (lane escalation), bottlenecks yellow
        install_healthy(self.bridge, traffic=healthy_traffic(flow=78, lanes=8))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "tf-lanes").stdout)
        self.assertEqual(self.check(report, "traffic.flow")["status"], "yellow")
        self.assertEqual(self.check(report, "traffic.bottlenecks")["status"], "yellow")
        # lanes 21 -> red
        install_healthy(self.bridge, traffic=healthy_traffic(flow=80, lanes=21))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "tf-br").stdout)
        self.assertEqual(self.check(report, "traffic.bottlenecks")["status"], "red")
        # custom thresholds
        install_healthy(self.bridge, traffic=healthy_traffic(flow=60, lanes=3))
        report = json.loads(self.run_doctor("--json", "--flow-yellow-below", "55", "--flow-red-below", "40", workdir=self.tmpdir / "tf-custom").stdout)
        self.assertEqual(self.check(report, "traffic.flow")["status"], "green")
        self.assert_zero_post()

    def test_industry_balance_extraction_gray_and_transit_waste(self):
        # red: 4 top deficits and No Inputs 67
        deficits = [{"resource": r, "balance": -1000} for r in ("Wood", "Grain", "Oil", "Ore")]
        install_healthy(self.bridge, production=healthy_production(deficits=deficits, count=36), notifications=healthy_notifications({"No Inputs": 67, "Leveling Building": 2}))
        report = json.loads(self.run_doctor("--json").stdout)
        ind = self.check(report, "industry.city_balance")
        self.assertEqual((ind["status"], ind["value"]), ("red", 4))
        self.assertEqual(ind["evidence"]["noInputsIcons"], 67)
        self.assertEqual(len(ind["evidence"]["topDeficits"]), 4)
        self.assertEqual(self.check(report, "alerts.industry_inputs")["status"], "red")
        # yellow: 1 deficit and No Inputs 5
        install_healthy(self.bridge, production=healthy_production(deficits=[{"resource": "Wood", "balance": -5}]), notifications=healthy_notifications({"No Inputs": 5}))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "ind-y").stdout)
        self.assertEqual((self.check(report, "industry.city_balance")["status"], self.check(report, "industry.city_balance")["value"]), ("yellow", 1))
        # gray extraction: specialized areas all report totalExtracted 0 -> unknown, never green
        areas = [{"entity": {"index": 644517 + i, "version": 1}, "prefab": "Ore Lot", "totalExtracted": 0.0, "resourceAmount": 0.0 if i < 2 else 100.0, "maxConcentration": 0.0 if i < 2 else 0.5, "renters": 0 if i < 2 else 1} for i in range(4)]
        install_healthy(self.bridge, specialized=healthy_specialized(areas))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "ind-g").stdout)
        ext = self.check(report, "industry.extraction_data")
        self.assertEqual((ext["status"], ext["coverage"], ext["value"]), ("gray", "unavailable", 0))
        self.assertEqual((ext["evidence"]["existingAreas"], ext["evidence"]["zeroExtractedAreas"], ext["evidence"]["zeroResourceAreas"], ext["evidence"]["noRenterAreas"]), (4, 4, 2, 2))
        self.assertFalse(ext["evidence"]["reportedReliable"])
        self.assertEqual(report["overall"], "yellow", "gray extraction makes overall yellow, never green")
        self.assert_zero_post()
        # transit: two low-efficiency passenger lines -> red; cargo lines ignored
        lines = [
            {"entity": {"index": 101, "version": 1}, "name": "Ring line", "type": "bus", "stops": 8, "vehicles": 10, "passengersOnBoard": 0, "usage": 0.0, "lengthMeters": 11604.6},
            {"entity": {"index": 102, "version": 1}, "name": "Second line", "type": "bus", "stops": 6, "vehicles": 6, "passengersOnBoard": 5, "usage": 0.01, "lengthMeters": 7000.0},
            {"entity": {"index": 103, "version": 1}, "name": "Good line", "type": "bus", "stops": 6, "vehicles": 4, "passengersOnBoard": 60, "usage": 0.5, "lengthMeters": 7000.0},
            {"entity": {"index": 104, "version": 1}, "name": "Cargo line", "type": "cargo", "stops": 2, "vehicles": 8, "passengersOnBoard": 0, "usage": 0.0, "lengthMeters": 5000.0},
        ]
        install_healthy(self.bridge, transit=healthy_transit_lines(lines))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "transit-r").stdout)
        tw = self.check(report, "transit.waste")
        self.assertEqual((tw["status"], tw["value"], tw["unit"]), ("red", 2, "lines"))
        self.assertEqual([c["entity"]["index"] for c in tw["evidence"]["candidates"]], [101, 102])
        self.assertEqual(tw["evidence"]["passengerLines"], 3)
        self.assertEqual(tw["evidence"]["totalLines"], 4)
        self.assertEqual(report["overall"], "red")
        # one candidate -> yellow
        install_healthy(self.bridge, transit=healthy_transit_lines([lines[0], lines[2], lines[3]]))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "transit-y").stdout)
        self.assertEqual((self.check(report, "transit.waste")["status"], self.check(report, "transit.waste")["value"]), ("yellow", 1))
        # zero candidates -> green
        install_healthy(self.bridge, transit=healthy_transit_lines([lines[2], lines[3]]))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "transit-g").stdout)
        self.assertEqual(self.check(report, "transit.waste")["status"], "green")

    def test_snapshot_running_drift_strict_paused_and_city_change(self):
        install_healthy(self.bridge)
        # game running during read: allowed by default, consistency yellow + warning, never reported as stable
        self.bridge.route("GET", "/state", state_body(paused=False, frame=1000), state_body(paused=False, frame=1500))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "drift")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        snap = report["snapshot"]
        self.assertFalse(snap["stable"])
        self.assertEqual(snap["drift"], {"framesElapsed": 500, "speedChanged": False, "cityChanged": False})
        self.assertFalse(snap["start"]["paused"])
        cons = self.check(report, "consistency")
        self.assertEqual((cons["status"], cons["value"], cons["coverage"]), ("yellow", 500, "partial"))
        self.assertIn("drifted", cons["summary"])
        self.assertIn("snapshot_drift", [w["code"] for w in report["warnings"]])
        drift_w = next(w for w in report["warnings"] if w["code"] == "snapshot_drift")
        self.assertTrue(drift_w["pausedAtStart"] is False)
        self.assertEqual(report["overall"], "yellow")
        # --strict-paused: same running data -> report still written, exit 4, gate recorded
        self.bridge.route("GET", "/state", state_body(paused=False, frame=1000), state_body(paused=False, frame=1500))
        cp = self.run_doctor("--json", "--strict-paused", workdir=self.tmpdir / "strict")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertEqual(report["schema"], "cs2-helpers/diagnose-v1")
        self.assertTrue(report["gate"]["triggered"])
        self.assertEqual(report["gate"]["reasons"][0]["code"], "strict_paused")
        self.assertEqual(report["gate"]["exit_code"], 4)
        self.assertEqual(report["overall"], "yellow")
        self.assertTrue((self.tmpdir / "strict" / "diagnose.json").exists())
        status = self.read_json(self.tmpdir / "strict" / "status.json")
        self.assertEqual((status["state"], status["tool_specific"]["exit_reason"]), ("done", "strict_paused"))
        # paused stable + --strict-paused -> exit 0, gate not triggered (reset /state explicitly: install_healthy does not route /state)
        install_healthy(self.bridge)
        self.bridge.route("GET", "/state", state_body(paused=True, frame=1000))
        cp = self.run_doctor("--json", "--strict-paused", workdir=self.tmpdir / "strict-ok")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertFalse(report["gate"]["triggered"])
        self.assertTrue(report["gate"]["strict_paused_ok"])
        self.assertTrue(report["snapshot"]["stable"])
        self.assertIs(report["snapshot"]["start"]["paused"], True)
        self.assertIs(report["snapshot"]["end"]["paused"], True)
        # speed changed mid-read (paused -> running): consistency yellow
        self.bridge.route("GET", "/state", state_body(paused=True, frame=1000), state_body(paused=False, frame=1000))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "speedchange").stdout)
        self.assertEqual(report["snapshot"]["drift"]["speedChanged"], True)
        self.assertFalse(report["snapshot"]["stable"])
        self.assertEqual(self.check(report, "consistency")["status"], "yellow")
        # city changed mid-read -> consistency red, overall red
        self.bridge.route("GET", "/state", state_body(paused=True, frame=1000, city_name="Testville"), state_body(paused=True, frame=1000, city_name="Otherville"))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "citychange").stdout)
        self.assertTrue(report["snapshot"]["drift"]["cityChanged"])
        cons = self.check(report, "consistency")
        self.assertEqual((cons["status"], cons["coverage"]), ("red", "partial"))
        self.assertIn("city changed", cons["summary"])
        self.assertEqual(report["overall"], "red")
        # end /state fails -> consistency red, snapshot not stable, warning end_state_unavailable
        self.bridge.route("GET", "/state", state_body(), (500, {"error": "simulation thread did not respond"}))
        report = json.loads(self.run_doctor("--json", workdir=self.tmpdir / "endfail").stdout)
        self.assertFalse(report["snapshot"]["stable"])
        self.assertIsNone(report["snapshot"]["end"])
        self.assertEqual(self.check(report, "consistency")["status"], "red")
        self.assertIn("end_state_unavailable", [w["code"] for w in report["warnings"]])
        self.assertEqual(report["overall"], "red")
        self.assert_zero_post()

    def test_strict_paused_requires_paused_true_in_addition_to_stable(self):
        # regression for D-F1: --strict-paused must require paused==true at BOTH /state samples AND snapshot.stable.
        # snapshot.stable alone is not enough: paused=false at both samples with no frame movement is stable=true.
        def run_case(workdir, start_state, end_state, *extra):
            install_healthy(self.bridge)
            self.bridge.route("GET", "/state", start_state, end_state)
            self.bridge.clear_requests()
            return self.run_doctor("--json", *extra, workdir=workdir)

        # (1) paused=false at BOTH samples, no frame movement -> stable=true; default run is allowed, --strict-paused must gate
        start = state_body(paused=False, frame=1000)
        end = state_body(paused=False, frame=1000)
        self.assertFalse(start["simulation"]["paused"])
        cp = run_case(self.tmpdir / "sp-run-stable-default", start, end)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertTrue(report["snapshot"]["stable"], "stable only means the snapshot did not drift; paused=false without frame movement is still stable=true")
        self.assertEqual(report["snapshot"]["drift"], {"framesElapsed": 0, "speedChanged": False, "cityChanged": False})
        self.assertIs(report["snapshot"]["start"]["paused"], False)
        self.assertIs(report["snapshot"]["end"]["paused"], False)
        self.assertFalse(report["gate"]["triggered"])
        self.assertIsNone(report["gate"]["strict_paused_ok"])
        self.assertEqual(report["gate"]["strict_paused_reasons"], [])
        self.assertEqual(self.check(report, "consistency")["status"], "green")
        self.assert_zero_post()
        cp = run_case(self.tmpdir / "sp-run-stable", start, end, "--strict-paused")
        self.assertEqual(cp.returncode, 4, "paused=false with framesElapsed=0 must fail --strict-paused even though snapshot.stable is true")
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        self.assertEqual(report["overall"], "green", "the city checks themselves are green; only the strict-paused gate fails")
        gate = report["gate"]
        self.assertTrue(gate["triggered"])
        self.assertEqual(gate["exit_code"], 4)
        self.assertFalse(gate["strict_paused_ok"])
        self.assertEqual([r["code"] for r in gate["reasons"]], ["strict_paused"])
        detail = gate["reasons"][0]["detail"]
        self.assertIn("start /state paused=False (must be true)", detail)
        self.assertIn("end /state paused=False (must be true)", detail)
        self.assertNotIn("snapshot not stable", detail)
        self.assertEqual(gate["strict_paused_reasons"], ["start /state paused=False (must be true)", "end /state paused=False (must be true)"])
        self.assertTrue((self.tmpdir / "sp-run-stable" / "diagnose.json").exists(), "report is still written when the gate fires")
        status = self.read_json(self.tmpdir / "sp-run-stable" / "status.json")
        self.assertEqual((status["state"], status["tool_specific"]["exit_reason"]), ("done", "strict_paused"))
        self.assertEqual(status["tool_specific"]["gate"]["reasons"][0]["code"], "strict_paused")
        self.assertIn("strict_paused", status["message"])
        self.assertIn("paused=False", status["message"])
        self.assertEqual((status["tool_specific"]["overall"], status["tool_specific"]["exit_reason"]), ("green", "strict_paused"))
        ev = [json.loads(line) for line in (self.tmpdir / "sp-run-stable" / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        end_ev = [e for e in ev if e["event"] == "run.end"][-1]
        self.assertEqual((end_ev["exit_code"], end_ev["exit_reason"]), (4, "strict_paused"))

        # (2) paused=false at both samples AND frames advancing -> exit 4; detail names paused and instability
        cp = run_case(self.tmpdir / "sp-run-drift", state_body(paused=False, frame=1000), state_body(paused=False, frame=1500), "--strict-paused")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertFalse(report["snapshot"]["stable"])
        self.assertEqual(report["snapshot"]["drift"]["framesElapsed"], 500)
        detail = report["gate"]["reasons"][0]["detail"]
        self.assertIn("start /state paused=False", detail)
        self.assertIn("end /state paused=False", detail)
        self.assertIn("snapshot not stable (framesElapsed=500, speedChanged=False, cityChanged=False)", detail)
        self.assertEqual(report["gate"]["exit_code"], 4)
        status = self.read_json(self.tmpdir / "sp-run-drift" / "status.json")
        self.assertEqual(status["tool_specific"]["exit_reason"], "strict_paused")
        self.assertIn("paused=False", status["message"])
        self.assert_zero_post()

        # (3) paused=true at both samples and stable -> exit 0, gate passes, no reasons
        cp = run_case(self.tmpdir / "sp-paused-stable", state_body(paused=True, frame=1000), state_body(paused=True, frame=1000), "--strict-paused")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertTrue(report["snapshot"]["stable"])
        self.assertIs(report["snapshot"]["start"]["paused"], True)
        self.assertIs(report["snapshot"]["end"]["paused"], True)
        self.assertFalse(report["gate"]["triggered"])
        self.assertTrue(report["gate"]["strict_paused_ok"])
        self.assertEqual(report["gate"]["strict_paused_reasons"], [])
        self.assertEqual(report["gate"]["reasons"], [])
        self.assertEqual(report["gate"]["exit_code"], 0)
        self.assertEqual(self.check(report, "consistency")["status"], "green")
        status = self.read_json(self.tmpdir / "sp-paused-stable" / "status.json")
        self.assertEqual((status["state"], status["tool_specific"]["exit_reason"], status["tool_specific"]["overall"]), ("done", None, "green"))
        self.assert_zero_post()

        # (4) paused=true at both samples but the snapshot drifted (frames advanced) -> exit 4, detail names only instability
        cp = run_case(self.tmpdir / "sp-paused-drift", state_body(paused=True, frame=1000), state_body(paused=True, frame=1500), "--strict-paused")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertFalse(report["snapshot"]["stable"])
        self.assertEqual(report["snapshot"]["drift"]["framesElapsed"], 500)
        detail = report["gate"]["reasons"][0]["detail"]
        self.assertIn("snapshot not stable (framesElapsed=500, speedChanged=False, cityChanged=False)", detail)
        self.assertNotIn("paused=", detail)
        self.assertEqual(report["gate"]["strict_paused_reasons"], ["snapshot not stable (framesElapsed=500, speedChanged=False, cityChanged=False)"])
        self.assertFalse(report["gate"]["strict_paused_ok"])
        self.assertEqual(self.check(report, "consistency")["status"], "yellow")
        self.assertEqual(self.read_json(self.tmpdir / "sp-paused-drift" / "status.json")["tool_specific"]["exit_reason"], "strict_paused")
        self.assert_zero_post()

        # (5) paused differs between samples: start paused=true, end paused=false, same frame -> exit 4 naming the end sample and the speed change
        cp = run_case(self.tmpdir / "sp-half", state_body(paused=True, frame=1000), state_body(paused=False, frame=1000), "--strict-paused")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertFalse(report["snapshot"]["stable"])
        self.assertIs(report["snapshot"]["drift"]["speedChanged"], True)
        self.assertEqual(report["snapshot"]["drift"]["framesElapsed"], 0)
        detail = report["gate"]["reasons"][0]["detail"]
        self.assertIn("end /state paused=False (must be true)", detail)
        self.assertNotIn("start /state paused=", detail)
        self.assertIn("speedChanged=True", detail)
        self.assert_zero_post()

        # (6) pure gate helper: start/end paused must be exactly True; missing/null/False all fail; stable alone never passes a non-paused sample
        reasons = doc.strict_paused_reasons
        self.assertEqual(reasons({"start": {"paused": False}, "end": {"paused": True}, "stable": True, "drift": {}}), ["start /state paused=False (must be true)"])
        self.assertEqual(reasons({"start": {"paused": None}, "end": {"paused": True}, "stable": True, "drift": {}}), ["start /state paused=None (must be true)"])
        self.assertEqual(reasons({"start": {"paused": True}, "end": {}, "stable": True, "drift": {}}), ["end /state paused=None (must be true)"])
        self.assertEqual(reasons({"start": {"paused": True}, "end": {"paused": True}, "stable": True, "drift": {}}), [])
        self.assertEqual(reasons({"start": {"paused": False}, "end": {"paused": False}, "stable": True, "drift": {"framesElapsed": 0, "speedChanged": False, "cityChanged": False}}), ["start /state paused=False (must be true)", "end /state paused=False (must be true)"])
        self.assertEqual(reasons(None), ["snapshot missing"])
        self.assertEqual(len(reasons({"start": {"paused": True}, "end": {"paused": True}, "stable": False, "drift": {"framesElapsed": 3, "speedChanged": False, "cityChanged": False}})), 1)

    def test_fail_on_exit_codes_and_checks_filter(self):
        # healthy: never/yellow fail-on both exit 0
        install_healthy(self.bridge)
        for mode in ("never", "red", "yellow"):
            cp = self.run_doctor("--json", "--fail-on", mode, workdir=self.tmpdir / f"fo-{mode}")
            self.assertEqual(cp.returncode, 0, f"{mode}: {cp.stderr}")
        # water yellow (85%): overall yellow
        install_healthy(self.bridge, services=healthy_services(fu=85000))
        cp = self.run_doctor("--json", "--fail-on", "red", workdir=self.tmpdir / "fo-yellow-red")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertEqual(json.loads(cp.stdout)["overall"], "yellow")
        cp = self.run_doctor("--json", "--fail-on", "yellow", workdir=self.tmpdir / "fo-yellow-yellow")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertEqual(report["gate"]["reasons"][0]["code"], "fail_on_yellow")
        status = self.read_json(self.tmpdir / "fo-yellow-yellow" / "status.json")
        self.assertEqual((status["state"], status["tool_specific"]["exit_reason"], status["tool_specific"]["overall"]), ("done", "fail_on_yellow", "yellow"))
        # water red (96%): --fail-on red -> exit 4
        install_healthy(self.bridge, services=healthy_services(fu=96000))
        cp = self.run_doctor("--json", "--fail-on", "red", workdir=self.tmpdir / "fo-red-red")
        self.assertEqual(cp.returncode, 4, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertEqual(report["gate"]["reasons"][0]["code"], "fail_on_red")
        self.assertEqual(report["overall"], "red")
        # gray-only (optional existing endpoint missing): overall yellow but --fail-on yellow does NOT trigger (no yellow/red check)
        install_healthy(self.bridge, traffic=None)
        cp = self.run_doctor("--json", "--fail-on", "yellow", workdir=self.tmpdir / "fo-gray")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertEqual(report["overall"], "yellow")
        self.assertEqual(report["summary"]["yellow"], 0)
        self.assertEqual(report["summary"]["gray"], 2)
        self.assertFalse(report["gate"]["triggered"])
        # --checks filter
        install_healthy(self.bridge)
        cp = self.run_doctor("--json", "--checks", "finance,consistency", workdir=self.tmpdir / "chk")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        self.assertEqual({c["domain"] for c in report["checks"]}, {"finance", "consistency"})
        self.assertEqual(len(report["checks"]), 5)
        self.assertEqual(report["summary"], {"red": 0, "yellow": 0, "green": 5, "gray": 0})
        self.assertEqual(set(report["domains"]), {"finance", "consistency"})
        cp = self.run_doctor("--json", "--checks", "labor,water,alerts.fire", workdir=self.tmpdir / "chk-alias")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        ids = {c["id"] for c in report["checks"]}
        self.assertIn("labor.unemployment", ids)
        self.assertIn("demand.building", ids)
        self.assertIn("utilities.water", ids)
        self.assertIn("alerts.fire", ids)
        self.assertEqual(len(ids), 16, "economy 2 + utilities 2 + alerts 12 (domain-level selection)")
        cp = self.run_doctor("--checks", "nope", workdir=self.tmpdir / "chk-bad")
        self.assertEqual(cp.returncode, 2)
        self.assertIn("unknown --checks", cp.stderr)
        self.assert_zero_post()

    def test_optional_t11_diagnostics_available_and_skip(self):
        install_healthy(self.bridge)
        self.bridge.route("GET", "/city/utility-topology", {"schema": "cs2-diag/utility-topology-v1", "summary": {"electricity": {"production": 100, "consumption": 50}, "water": {"freshCapacity": 100, "freshConsumption": 50}}, "facilities": [{"prefab": "GasPowerPlant01", "enabled": True}], "carriers": {"truncated": False, "inventoryComplete": True, "explicit": [{"prefab": "High-voltage Line"}]}, "islands": [], "unrecognized": [], "alerts": [], "coverage": {"aggregate": True}, "warnings": []})
        self.bridge.route("GET", "/city/service-diagnostics", {"schema": "cs2-diag/service-diagnostics-v1", "services": {"deathcare": {"label": "Health & Deathcare", "metrics": {"workers": 20, "capacity": None}, "buildings": [{"prefab": "Crematorium01"}], "unmetReasons": [], "coverageFlags": {"capacity": False}}}, "unmappedIcons": [], "budgetCrossCheck": {"byService": []}, "coverage": {"deathcare": {"capacity": False}}, "warnings": []})
        self.bridge.route("GET", "/city/industry-diagnostics", {"schema": "cs2-diag/industry-v1", "summary": {"areas": 20}, "topDeficits": [{"resource": "Wood"}], "topSurpluses": [], "areas": [{"id": 1}], "companies": [{"id": 2}, {"id": 3}], "coverage": {"actualExtraction": False}, "warnings": []})
        self.bridge.route("GET", "/city/freight-diagnostics", {"schema": "cs2-diag/freight-v1", "stops": [{"index": 1}], "cargoStops": [{"index": 1}, {"index": 2}], "existingCargoRoutes": {"trainLines": 0, "shipLines": 2}, "issues": [], "coverage": {"stops": "complete"}, "warnings": []})
        cp = self.run_doctor("--json")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        self.assertEqual(report["overall"], "green", "optional diagnostics availability never changes the city checks")
        diag = report["diagnostics"]
        self.assertTrue(diag["probed"])
        self.assertEqual(diag["missing"], [])
        self.assertEqual(len(diag["available"]), 4)
        ut = diag["endpoints"]["utility_topology"]
        self.assertEqual((ut["status"], ut["schema"], ut["http_status"]), ("available", "cs2-diag/utility-topology-v1", 200))
        self.assertEqual(ut["extract"]["summary"]["electricity"]["production"], 100)
        self.assertEqual(ut["extract"]["facilities_count"], 1)
        self.assertEqual(ut["extract"]["carriers"]["explicit_count"], 1)
        sd = diag["endpoints"]["service_diagnostics"]
        self.assertEqual(sd["status"], "available")
        self.assertEqual(sd["extract"]["services"]["deathcare"]["metrics"]["workers"], 20)
        self.assertEqual(sd["extract"]["services"]["deathcare"]["buildings_count"], 1)
        ind = diag["endpoints"]["industry_diagnostics"]
        self.assertEqual((ind["status"], ind["schema"]), ("available", "cs2-diag/industry-v1"))
        self.assertEqual((ind["extract"]["areas_count"], ind["extract"]["companies_count"]), (1, 2))
        fr = diag["endpoints"]["freight_diagnostics"]
        self.assertEqual((fr["status"], fr["schema"]), ("available", "cs2-diag/freight-v1"))
        self.assertEqual(fr["extract"]["existingCargoRoutes"], {"trainLines": 0, "shipLines": 2})
        self.assertEqual(fr["extract"]["cargoStops_count"], 2)
        paths = [e["path"] for e in report["endpointsUsed"]]
        for p in ("/city/utility-topology", "/city/service-diagnostics", "/city/industry-diagnostics", "/city/freight-diagnostics"):
            self.assertIn(p, paths)
            entry = next(e for e in report["endpointsUsed"] if e["path"] == p)
            self.assertEqual((entry["method"], entry["status"], entry["ok"]), ("GET", 200, True))
        # --skip-diagnostics: none of the four endpoints is requested; report is still green
        self.bridge.clear_requests()
        cp = self.run_doctor("--json", "--skip-diagnostics", workdir=self.tmpdir / "wd-skip")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        self.assertEqual(report["diagnostics"], {"probed": False, "endpoints": {}, "available": [], "missing": []})
        paths = [e["path"] for e in report["endpointsUsed"]]
        for p in ("/city/utility-topology", "/city/service-diagnostics", "/city/industry-diagnostics", "/city/freight-diagnostics"):
            self.assertNotIn(p, paths)
        self.assertEqual(report["overall"], "green")
        # foreign/mismatched schema is still reported as available with a schema_note (no crash)
        self.bridge.route("GET", "/city/utility-topology", {"schema": "something-else-v9", "unexpected": True})
        cp = self.run_doctor("--json", workdir=self.tmpdir / "wd-foreign")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        report = json.loads(cp.stdout)
        ut = report["diagnostics"]["endpoints"]["utility_topology"]
        self.assertEqual(ut["status"], "available")
        self.assertIn("schema_note", ut)
        self.assertEqual(ut["extract"]["facilities_count"], 0)

    def test_profile_resolution_and_usage_errors(self):
        install_healthy(self.bridge)
        example = HELPERS / "profiles" / "example.json"
        cp = self.run_doctor("--json", "--profile", str(example), workdir=self.tmpdir / "wd-prof")
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assert_zero_post()
        report = json.loads(cp.stdout)
        prof = report["profile"]
        self.assertIn("res_med", prof["zones"])
        self.assertEqual(prof["zones"]["res_med"], "EU Residential Medium")
        self.assertNotIn("com_high", prof["zones"])
        self.assertIn(("profile_zone_missing", "com_high", "CHANGE_ME_commercial_high"), [(w["code"], w.get("key"), w.get("name")) for w in prof["warnings"]])
        self.assertEqual(report["overall"], "green", "profile warnings are informational and do not change overall")
        self.assertIn("/zones", [e["path"] for e in report["endpointsUsed"]])
        # usage errors (argparse exit 2) must send zero requests
        self.bridge.clear_requests()
        for args in (["--fail-on", "sometimes"], ["--notifications-limit", "0"], ["--notifications-limit", "501"], ["--water-yellow", "100", "--water-red", "90"], ["--alert-red", "-1"], ["--checks", "bogus"], ["--http-timeout-s", "0"]):
            cp = self.run_doctor(*args, workdir=self.tmpdir / "wd-bad")
            self.assertEqual(cp.returncode, 2, f"{args}: {cp.stderr}")
        cp = self.run_tool("doctor.py", ["--bridge-url", self.bridge.url, "--json"])
        self.assertEqual(cp.returncode, 2, "missing --workdir is a usage error")
        cp = self.run_doctor("--profile", str(self.tmpdir / "missing-profile.json"), workdir=self.tmpdir / "wd-bad")
        self.assertEqual(cp.returncode, 2)
        self.assertEqual(self.bridge.requests, [], "usage errors must not contact the bridge")
        self.assertFalse((self.tmpdir / "wd-bad" / "diagnose.json").exists())

    def test_preflight_failure_exit_3_zero_post_and_no_fake_green(self):
        install_healthy(self.bridge)
        self.bridge.route("GET", "/state", state_body(city=False, mode="MainMenu"))
        cp = self.run_doctor("--json", workdir=self.tmpdir / "pf-nocity")
        self.assertEqual(cp.returncode, 3, cp.stderr)
        self.assert_zero_post()
        self.assertIn("preflight failed", cp.stderr)
        self.assertFalse((self.tmpdir / "pf-nocity" / "diagnose.json").exists(), "no report is written on preflight failure")
        status = self.read_json(self.tmpdir / "pf-nocity" / "status.json")
        self.assertEqual((status["tool"], status["state"]), ("doctor", "failed"))
        self.assertIn("preflight failed", status["message"])
        # wrong mod on /ping
        install_healthy(self.bridge)
        self.bridge.route("GET", "/ping", {"ok": True, "mod": "SomethingElse", "version": "1.0"})
        cp = self.run_doctor("--json", workdir=self.tmpdir / "pf-mod")
        self.assertEqual(cp.returncode, 3, cp.stderr)
        self.assert_zero_post()
        self.assertFalse((self.tmpdir / "pf-mod" / "diagnose.json").exists())

    def test_readonly_client_fences_and_recording(self):
        install_healthy(self.bridge)
        ro = doc.ReadOnlyClient(BridgeClient(self.bridge.url))
        self.assertEqual(ro.ping()["mod"], "CS2MCP")
        self.assertEqual(ro.get("/city/overview")["money"], 3000000)
        before = len(self.bridge.requests)
        for method, args in (("post", ("/game/save", {"name": "x"})), ("post", ("/sim/control", {"speed": 4})), ("post", ("/build/toggle", {"index": 1, "version": 1})), ("post", ("/ui/popups/dismiss", None))):
            with self.assertRaises(AssertionError) as ctx:
                getattr(ro, method)(*args)
            self.assertIn("read-only", str(ctx.exception))
        self.assertEqual(len(self.bridge.requests), before, "no request left the process for rejected writes")
        self.assertFalse(hasattr(ro, "put") or hasattr(ro, "delete") or hasattr(ro, "patch"))
        rec = doc.RecordingClient(ro)
        body = rec.get("/city/services")
        self.assertEqual(body["water"]["freshCapacity"], 100000)
        rec.ping()
        self.assertEqual([c["path"] for c in rec.calls], ["/city/services", "/ping"])
        for c in rec.calls:
            self.assertEqual(c["method"], "GET")
            self.assertTrue(c["ok"])
            self.assertEqual(c["status"], 200)
            self.assertGreater(c["bytes"], 0)
            self.assertGreaterEqual(c["ms"], 0.0)
        with self.assertRaises(doc.BridgeError):
            rec.get("/city/does-not-exist")
        self.assertEqual((rec.calls[-1]["path"], rec.calls[-1]["status"], rec.calls[-1]["ok"]), ("/city/does-not-exist", 404, False))
        self.assertEqual(self.bridge.posts(), [])

    def test_alert_classifier_table(self):
        cases = {
            "Electricity Notification": "electricity", "Powerline Not Connected - Low": "electricity", "NotEnoughElectricity": "electricity", "No Power": "electricity",
            "Water Notification": "water", "Pipeline Not Connected": "water", "Water Pollution": "water", "NotEnoughWater": "water",
            "Sewage Notification": "sewage", "Pipeline Not Connected - Sewage": "sewage", "Sewage Overflow": "sewage",
            "Healthcare Not Enough": "healthcare", "Ambulance Not Enough": "healthcare", "Sickness": "healthcare", "Sick Citizens": "healthcare",
            "Hearse Notification": "deathcare", "Deathcare Not Enough": "deathcare", "Crematorium Issue": "deathcare",
            "Crime Rate High": "police", "Crime Scene": "police", "Police Not Enough": "police",
            "Fire Hazard": "fire", "Fire Engine Not Enough": "fire", "Burning Building": "fire",
            "Garbage Piling Up": "garbage", "Landfill Not Enough": "garbage", "Waste Problem": "garbage",
            "No Road Access": "no_road", "Road Dead End": "no_road",
            "Abandoned Building": "abandoned", "Abandoned": "abandoned",
            "No Inputs": "industry_inputs", "Not Enough Raw Materials": "industry_inputs",
            "Traffic Bottleneck Notification": "traffic", "Traffic Jam": "traffic", "Gridlock": "traffic",
            "Leveling Building": None, "Turned Off": None, "MissingUneducatedWorkers": None, "MissingEducatedWorkers": None, "Ground Pollution": None, "Air Pollution": None, "No Vehicles": None, "Parking Not Enough": None, "": None,
        }
        for name, expected in cases.items():
            self.assertEqual(doc.classify_alert(name), expected, name)


if __name__ == "__main__":
    unittest.main()
