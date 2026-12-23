"""Read-only live-save health check (``doctor`` / alias ``diagnose``): red / yellow / green.

**Strictly read-only.** Every request goes through ``client.get()`` (plus one ``/ping``)
wrapped in :class:`ReadOnlyClient` + :class:`RecordingClient`; any POST attempt raises
``AssertionError``.  The tool never takes a writer lock, never calls ``/sim/*``,
``/game/save`` or any other mutating route, and never pauses or changes simulation speed.
Reading a running simulation is allowed by default: when the snapshot drifts the
``consistency`` check turns yellow, ``snapshot.stable`` becomes false and a
``snapshot_drift`` warning is recorded (a stable snapshot taken while ``paused=false``
stays ``stable=true``).  ``--strict-paused`` is stricter than ``stable``: it exits 4
unless the simulation was paused at BOTH the start and end ``/state`` samples
(``snapshot.start.paused is True`` AND ``snapshot.end.paused is True``) AND the snapshot
is stable (same city, ``framesElapsed == 0``, paused/speed unchanged).  Any of the three
failing (``stable != true``, ``start.paused != true``, ``end.paused != true``) triggers the
``strict_paused`` gate (exit 4, report still written, ``report.gate.reasons[0].detail``
lists every failed condition).

Report schema ``cs2-helpers/diagnose-v1`` (written to ``<workdir>/diagnose.json`` and,
with ``--out FILE``, to that file as well):

* ``mode:"read-only"``, ``run_id``, ``generated_at``, ``tool:"doctor"``;
* ``snapshot``: start/end ``/state`` samples, ``stable`` and ``drift`` (framesElapsed,
  speedChanged, cityChanged);
* ``overall``: ``red`` if any red; else ``yellow`` if any yellow OR gray; else ``green``.
  Gray/partial results are never promoted to green;
* ``summary``: counts of red/yellow/green/gray checks;
* ``checks[]``: ``id, domain, title, status(red|yellow|green|gray), value, unit,
  thresholds, summary, evidence, coverage(complete|partial|unavailable), notes``;
* ``domains``: per-domain grouping plus raw derived details (alerts categories, finance
  lines, industry extraction counts, ...);
* ``diagnostics``: optional probes of the t11 read-only endpoints
  (``/city/utility-topology``, ``/city/service-diagnostics``, ``/city/industry-diagnostics``,
  ``/city/freight-diagnostics``); missing routes (404) are reported as ``missing`` and never
  affect ``overall``;
* ``data_truncated`` / ``truncation[]``: e.g. ``/city/buildings`` is capped at 500 by the
  bridge - when ``totalMatches > returned`` the source is listed here and the
  ``city.buildings`` check is yellow with ``coverage:"partial"``;
* ``endpointsUsed[]``: every GET with method/path/query/status/bytes/ms;
* ``warnings[]``, ``profile`` (optional profile resolution report), ``outputs``.

Exit codes: 0 diagnosis completed (even if red/yellow) unless ``--fail-on`` or
``--strict-paused`` triggers; 1 internal; 2 usage; 3 preflight failure; 4 diagnostic gate
(``--fail-on red|yellow``, or ``--strict-paused`` when the snapshot is not stable or the
simulation was not paused at both the start and the end of the read).  The tool performs
no writes to the game.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
import traceback
from pathlib import Path

from . import EXIT_BLOCKED, EXIT_INTERNAL, EXIT_OK, EXIT_PREFLIGHT, EXIT_USAGE
from . import grow as grow_mod
from .bridge import BridgeClient, BridgeError, BridgeUnreachable
from .cli import add_bridge_args, print_error, print_json, resolve_bridge_url, setup_stdio
from .mapscan import _num, demand_summary
from .store import EventLog, atomic_write_json, new_run_id, new_status, now_iso

TOOL = "doctor"
REPORT_SCHEMA = "cs2-helpers/diagnose-v1"
DEFAULT_NOTIFICATIONS_LIMIT = 500
BUILDINGS_LIMIT = 500  # hard cap of GET /city/buildings on the bridge
DIAGNOSTICS_TIMEOUT_S = 30.0

VALID_DOMAINS = ("consistency", "finance", "utilities", "alerts", "services", "economy", "city", "traffic", "industry", "transit")
CHECK_ALIASES = {
    "all": None, "consistency": "consistency", "finance": "finance", "utilities": "utilities", "alerts": "alerts",
    "services": "services", "service-budgets": "services", "economy": "economy", "labor": "economy", "demand": "economy",
    "city": "city", "zoning": "city", "buildings": "city", "traffic": "traffic", "industry": "industry", "production": "industry",
    "transit": "transit", "power": "utilities", "water": "utilities",
    # t10 name aliases: service-specific checks live in the alerts domain of doctor
    "deathcare": "alerts", "healthcare": "alerts", "garbage": "alerts", "education": "alerts", "fire": "alerts", "police": "alerts", "parks": "alerts",
}

# Alert categories: (category, title, red threshold). Yellow threshold is --alert-yellow (default 1).
ALERT_CATEGORIES = [
    ("electricity", "Electricity / power icons", 5),
    ("water", "Fresh water / pipeline icons", 5),
    ("sewage", "Sewage icons", 5),
    ("healthcare", "Healthcare icons", 5),
    ("deathcare", "Deathcare / hearse icons", 10),
    ("police", "Police / crime icons", 5),
    ("fire", "Fire icons", 5),
    ("garbage", "Garbage / waste icons", 5),
    ("no_road", "No road access / dead-end icons", 5),
    ("abandoned", "Abandoned building icons", 5),
    ("industry_inputs", "Industry missing inputs icons", 21),
    ("traffic", "Traffic bottleneck icons", 5),
]
ALERT_TITLES = {c: t for c, t, _r in ALERT_CATEGORIES}
ALERT_RED_DEFAULT = {c: r for c, _t, r in ALERT_CATEGORIES}

SEVERE_WATER_RE = re.compile(r"notenoughwater|not enough water|\bno water\b|water shortage|dirty water|polluted water|water pollution|groundwater pollution|sewage overflow|not enough sewage|\bno sewage\b|sewage shortage|sewer overflow|contaminated", re.I)
SEVERE_POWER_RE = re.compile(r"notenoughelectric|notenoughelectricity|not enough electricity|not enough electric|\bno electricity\b|\bno power\b|power shortage|electricity shortage|blackout|power outage|brownout", re.I)


class PreflightError(Exception):
    def __init__(self, message, *, ping=None):
        super().__init__(message)
        self.message = str(message)
        self.ping = ping


# --------------------------------------------------------------------------- read-only client plumbing


class ReadOnlyClient:
    """Exposes only GET-style methods of a :class:`BridgeClient`; any write raises AssertionError."""

    def __init__(self, inner: BridgeClient):
        self._inner = inner
        self.base_url = inner.base_url

    def get(self, path, params=None, *, timeout_s=None):
        return self._inner.get(path, params, timeout_s=timeout_s)

    def ping(self, *, timeout_s=None):
        return self._inner.ping(timeout_s=timeout_s)

    def poll_timeout(self, timeout_s=None):
        return self._inner.poll_timeout(timeout_s)

    def post(self, *args, **kwargs):  # noqa: ARG002
        raise AssertionError("doctor is read-only: POST is forbidden")

    def __repr__(self):
        return f"ReadOnlyClient({self.base_url!r})"


class RecordingClient:
    """Wraps the read-only client and records every GET in ``endpointsUsed`` format."""

    def __init__(self, inner: ReadOnlyClient):
        self.inner = inner
        self.calls: list[dict] = []

    def _record(self, path, params, status, ok, size, t0):
        entry = {"method": "GET", "path": path, "status": status, "ok": bool(ok), "bytes": size, "ms": round((time.monotonic() - t0) * 1000.0, 1)}
        if params:
            entry["query"] = dict(params)
        self.calls.append(entry)

    def get(self, path, params=None, *, timeout_s=None):
        t0 = time.monotonic()
        status, size = None, 0
        try:
            body = self.inner.get(path, params, timeout_s=timeout_s)
            status = 200
            try:
                size = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
            except Exception:
                size = 0
            self._record(path, params, status, True, size, t0)
            return body
        except BridgeError as err:
            self._record(path, params, err.status, False, 0, t0)
            raise
        except BridgeUnreachable:
            self._record(path, params, "unreachable", False, 0, t0)
            raise

    def ping(self, *, timeout_s=None):
        t0 = time.monotonic()
        try:
            body = self.inner.ping(timeout_s=timeout_s)
            self._record("/ping", None, 200, True, len(json.dumps(body, ensure_ascii=False)), t0)
            return body
        except BridgeError as err:
            self._record("/ping", None, err.status, False, 0, t0)
            raise
        except BridgeUnreachable:
            self._record("/ping", None, "unreachable", False, 0, t0)
            raise


# --------------------------------------------------------------------------- options


class DoctorOptions:
    def __init__(self, **kw):
        self.checks = kw.get("checks")  # set of domains or None (= all)
        self.notifications_limit = int(kw.get("notifications_limit", DEFAULT_NOTIFICATIONS_LIMIT))
        self.http_timeout_s = float(kw.get("http_timeout_s", 30.0))
        self.profile = kw.get("profile")  # loaded profile dict or None
        self.skip_diagnostics = bool(kw.get("skip_diagnostics", False))
        # thresholds
        self.cash_reserve = float(kw.get("cash_reserve", 250000.0))
        self.balance_yellow_ratio = float(kw.get("balance_yellow_ratio", 0.05))
        self.loan_red = float(kw.get("loan_red", 100000.0))
        self.import_yellow = float(kw.get("import_yellow", 0.0))
        self.import_red = float(kw.get("import_red", 100000.0))
        self.water_yellow = float(kw.get("water_yellow", 80.0))
        self.water_red = float(kw.get("water_red", 95.0))
        self.power_alerts_red = float(kw.get("power_alerts_red", 10.0))
        self.efficiency_yellow = float(kw.get("efficiency_yellow", 90.0))
        self.efficiency_red = float(kw.get("efficiency_red", 75.0))
        self.unemployment_yellow = float(kw.get("unemployment_yellow", 5.0))
        self.unemployment_red = float(kw.get("unemployment_red", 10.0))
        self.demand_yellow = float(kw.get("demand_yellow", 10.0))
        self.vacancy_yellow = float(kw.get("vacancy_yellow", 30.0))
        self.vacancy_red = float(kw.get("vacancy_red", 50.0))
        self.flow_yellow = float(kw.get("flow_yellow", 70.0))
        self.flow_red = float(kw.get("flow_red", 50.0))
        self.bottleneck_yellow = float(kw.get("bottleneck_yellow", 5.0))
        self.bottleneck_red = float(kw.get("bottleneck_red", 20.0))
        self.alert_yellow = float(kw.get("alert_yellow", 1.0))
        self.alert_red = float(kw.get("alert_red", 0.0))  # 0 = per-category defaults
        self.fail_on = kw.get("fail_on", "never")
        self.strict_paused = bool(kw.get("strict_paused", False))

    def summary(self) -> dict:
        out = {k: v for k, v in self.__dict__.items() if k not in ("profile", "checks")}
        out["checks"] = sorted(self.checks) if self.checks is not None else "all"
        out["profile"] = self.profile is not None
        return out


# --------------------------------------------------------------------------- small helpers


def _check(check_id, domain, title, status, value, unit, thresholds, summary, evidence, coverage="complete", notes=None):
    status = status if status in ("red", "yellow", "green", "gray") else "gray"
    coverage = coverage if coverage in ("complete", "partial", "unavailable") else "partial"
    return {
        "id": check_id, "domain": domain, "title": title, "status": status, "value": value, "unit": unit,
        "thresholds": thresholds if thresholds is not None else {}, "summary": str(summary),
        "evidence": evidence if isinstance(evidence, dict) else {"value": evidence}, "coverage": coverage, "notes": list(notes or []),
    }


def _gray(check_id, domain, title, summary, evidence, notes=None):
    return _check(check_id, domain, title, "gray", None, "", {}, summary, evidence, "unavailable", notes)


def _worst(statuses) -> str:
    order = {"red": 0, "yellow": 1, "gray": 2, "green": 3}
    items = [s for s in statuses if s in order]
    return min(items, key=lambda s: order[s]) if items else "gray"


def _round(v, nd=2):
    return round(float(v), nd) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) else v


def classify_alert(ntype: str) -> str | None:
    """Heuristic mapping of a bridge notification type to one doctor alert category."""
    t = str(ntype or "").lower()
    if not t:
        return None
    if any(k in t for k in ("hearse", "deathcare", "crematorium", "corpse", "dead body", "funeral")):
        return "deathcare"
    if "sewage" in t or "sewer" in t:
        return "sewage"
    if any(k in t for k in ("water", "pipeline", "groundwater")):
        return "water"
    if any(k in t for k in ("electric", "powerline", "power line", "high-voltage", "high voltage", "power plant")) or re.search(r"\bpower\b", t):
        return "electricity"
    if any(k in t for k in ("ambulance", "sickness", "healthcare", "hospital", "clinic", "disease")) or re.search(r"\bsick\b", t):
        return "healthcare"
    if "fire" in t or "burning" in t:
        return "fire"
    if any(k in t for k in ("crime", "police", "patrol")):
        return "police"
    if any(k in t for k in ("garbage", "waste", "landfill", "litter", "trash")):
        return "garbage"
    if any(k in t for k in ("no road", "road access", "road dead end", "dead end", "road not connected", "unconnected road")):
        return "no_road"
    if any(k in t for k in ("abandoned", "derelict")):
        return "abandoned"
    if any(k in t for k in ("no inputs", "no input", "missing raw materials", "not enough raw materials", "missing materials", "no raw materials", "missing resources")) or re.search(r"\bno inputs?\b", t):
        return "industry_inputs"
    if any(k in t for k in ("traffic", "bottleneck", "congestion", "gridlock")):
        return "traffic"
    return None


def _state_snapshot(state: dict | None, taken_at: str) -> dict:
    state = state if isinstance(state, dict) else {}
    sim = state.get("simulation") if isinstance(state.get("simulation"), dict) else {}
    return {
        "takenAt": taken_at, "cityName": state.get("cityName"), "gameMode": state.get("gameMode"), "cityLoaded": state.get("cityLoaded"),
        "frameIndex": _num(sim.get("frameIndex")), "gameDateTime": sim.get("gameDateTime"), "paused": sim.get("paused"),
        "selectedSpeed": _num(sim.get("selectedSpeed")), "forcedPause": sim.get("forcedPause"),
    }


def _get_quiet(rec: RecordingClient, path: str, params, errors: dict, warnings: list, key: str):
    try:
        body = rec.get(path, params)
    except BridgeError as err:
        errors[key] = f"{err.status}: {err.error}"
        warnings.append({"code": f"{key}_unavailable", "path": path, "detail": errors[key]})
        return None
    except BridgeUnreachable as exc:
        errors[key] = str(exc)
        warnings.append({"code": f"{key}_unavailable", "path": path, "detail": errors[key]})
        return None
    if not isinstance(body, dict):
        errors[key] = "response was not a JSON object"
        warnings.append({"code": f"{key}_unavailable", "path": path, "detail": errors[key]})
        return None
    return body


# --------------------------------------------------------------------------- optional t11 diagnostics probes


def _extract_utility_topology(body: dict) -> dict:
    carriers = body.get("carriers") if isinstance(body.get("carriers"), dict) else {}
    facilities = body.get("facilities") if isinstance(body.get("facilities"), list) else []
    islands = body.get("islands") if isinstance(body.get("islands"), list) else []
    return {"summary": body.get("summary"), "alerts": body.get("alerts"), "facilities_count": len(facilities), "islands_count": len(islands), "carriers": {"truncated": carriers.get("truncated"), "inventoryComplete": carriers.get("inventoryComplete"), "explicit_count": len(carriers.get("explicit") or []) if isinstance(carriers.get("explicit"), list) else None, "excluded": carriers.get("excluded")}, "unrecognized_count": len(body.get("unrecognized") or []) if isinstance(body.get("unrecognized"), list) else None}


def _extract_service_diagnostics(body: dict) -> dict:
    services = body.get("services") if isinstance(body.get("services"), dict) else {}
    compact = {}
    for name, svc in services.items():
        if not isinstance(svc, dict):
            continue
        compact[str(name)] = {"label": svc.get("label"), "metrics": svc.get("metrics"), "buildings_count": len(svc.get("buildings") or []) if isinstance(svc.get("buildings"), list) else None, "unmetReasons": svc.get("unmetReasons"), "coverageFlags": svc.get("coverageFlags")}
    return {"services": compact, "unmappedIcons": body.get("unmappedIcons"), "budgetCrossCheck": body.get("budgetCrossCheck"), "coverage": body.get("coverage")}


def _extract_industry_diagnostics(body: dict) -> dict:
    return {"summary": body.get("summary"), "topDeficits": body.get("topDeficits"), "topSurpluses": body.get("topSurpluses"), "areas_count": len(body.get("areas") or []) if isinstance(body.get("areas"), list) else None, "companies_count": len(body.get("companies") or []) if isinstance(body.get("companies"), list) else None, "coverage": body.get("coverage"), "pagination": body.get("pagination")}


def _extract_freight_diagnostics(body: dict) -> dict:
    return {"existingCargoRoutes": body.get("existingCargoRoutes"), "issues": body.get("issues"), "coverage": body.get("coverage"), "stops_count": len(body.get("stops") or []) if isinstance(body.get("stops"), list) else None, "cargoStops_count": len(body.get("cargoStops") or []) if isinstance(body.get("cargoStops"), list) else None, "statistics": body.get("statistics")}


DIAG_PROBES = [
    ("utility_topology", "/city/utility-topology", "cs2-diag/utility-topology-v1", _extract_utility_topology, "summary"),
    ("service_diagnostics", "/city/service-diagnostics", "cs2-diag/service-diagnostics-v1", _extract_service_diagnostics, None),
    ("industry_diagnostics", "/city/industry-diagnostics", "cs2-diag/industry-v1", _extract_industry_diagnostics, "summary"),
    ("freight_diagnostics", "/city/freight-diagnostics", "cs2-diag/freight-v1", _extract_freight_diagnostics, "existingCargoRoutes"),
]


def probe_diagnostics(rec: RecordingClient, options: DoctorOptions) -> dict:
    """Optional t11 GET probes. Missing routes (404) -> status "missing"; never raises."""
    result = {"probed": False, "endpoints": {}, "available": [], "missing": []}
    if options.skip_diagnostics:
        return result
    result["probed"] = True
    for key, path, expected_schema, extractor, _summary_key in DIAG_PROBES:
        entry: dict = {"path": path, "method": "GET", "expected_schema": expected_schema}
        try:
            body = rec.get(path)
        except BridgeError as err:
            if err.status in (404, 405, 501) or "unknown endpoint" in err.error.lower():
                entry.update({"status": "missing", "http_status": err.status, "detail": f"{err.status}: {err.error}"})
                result["missing"].append(path)
            else:
                entry.update({"status": "unavailable", "http_status": err.status, "detail": f"{err.status}: {err.error}"})
            result["endpoints"][key] = entry
            continue
        except BridgeUnreachable as exc:
            entry.update({"status": "unavailable", "detail": str(exc)})
            result["endpoints"][key] = entry
            continue
        if not isinstance(body, dict):
            entry.update({"status": "unavailable", "detail": "response was not a JSON object"})
            result["endpoints"][key] = entry
            continue
        schema = body.get("schema")
        entry.update({"status": "available", "http_status": 200, "schema": schema, "keys": sorted(str(k) for k in body.keys())})
        if schema != expected_schema:
            entry["schema_note"] = f"expected {expected_schema}, got {schema!r}; data still reported as-is"
        try:
            entry["extract"] = extractor(body)
        except Exception as exc:  # noqa: BLE001 - never let an unexpected shape break the doctor
            entry["extract_error"] = f"{type(exc).__name__}: {exc}"
        entry["coverage"] = body.get("coverage")
        entry["warnings"] = body.get("warnings")
        result["endpoints"][key] = entry
        result["available"].append(path)
    return result


# --------------------------------------------------------------------------- check builders


def _alerts_info(notifications: dict | None, options: DoctorOptions) -> dict:
    """Derive alert category counts from /city/notifications.countsByType."""
    if not isinstance(notifications, dict) or not isinstance(notifications.get("countsByType"), dict):
        return {"available": False, "categories": {}, "unmappedIcons": {}, "countsByType": None}
    counts = notifications.get("countsByType") or {}
    cats = {c: {"count": 0, "types": {}} for c, _t, _r in ALERT_CATEGORIES}
    unmapped: dict = {}
    for ntype, raw_count in counts.items():
        cnt = _num(raw_count)
        if cnt is None or cnt <= 0:
            continue
        cat = classify_alert(str(ntype))
        if cat is None:
            unmapped[str(ntype)] = int(cnt)
            continue
        cats[cat]["count"] += int(cnt)
        cats[cat]["types"][str(ntype)] = int(cnt)
    items = notifications.get("notifications") if isinstance(notifications.get("notifications"), list) else []
    targets = []
    for n in items:
        if not isinstance(n, dict):
            continue
        t = n.get("target")
        if isinstance(t, dict):
            targets.append({"type": n.get("type"), "category": classify_alert(str(n.get("type") or "")), "target": t})
    total = _num(notifications.get("total"))
    returned = _num(notifications.get("returned"), len(items))
    return {"available": True, "categories": cats, "unmappedIcons": unmapped, "countsByType": counts, "total": total, "returned": returned, "limit": options.notifications_limit, "targets": targets}


def _alert_checks(al: dict, options: DoctorOptions, errors: dict) -> list[dict]:
    checks = []
    for cat, title, default_red in ALERT_CATEGORIES:
        red = float(options.alert_red) if options.alert_red and options.alert_red > 0 else float(default_red)
        yellow = float(options.alert_yellow)
        thresholds = {"yellow": _round(yellow, 2), "red": _round(red, 2)}
        if not al.get("available"):
            checks.append(_gray(f"alerts.{cat}", "alerts", title, f"notifications unavailable ({errors.get('notifications', 'no countsByType')}); icon count unknown", {"endpoint": f"/city/notifications?limit={options.notifications_limit}"}, ["gray because data is missing; never reported as green"]))
            continue
        info = al["categories"][cat]
        count = info["count"]
        if count >= red:
            status = "red"
        elif count >= yellow:
            status = "yellow"
        elif count <= 0:
            status = "green"
        else:
            status = "green" if count < yellow else "yellow"
        type_text = ", ".join(f"{k} x{v}" for k, v in sorted(info["types"].items())) or "none"
        matched_targets = [t for t in al.get("targets", []) if t.get("category") == cat][:5]
        notes = ["counts come from /city/notifications.countsByType (icon counts); classification by type-name heuristic"]
        if al.get("total") is not None and al.get("returned") is not None and al["total"] > al["returned"]:
            notes.append("icon item list is truncated at the requested limit; countsByType is city-wide")
        checks.append(_check(
            f"alerts.{cat}", "alerts", title, status, count, "icons", thresholds,
            f"{type_text} (total {count}; yellow at >= {yellow:g}, red at >= {red:g})",
            {"endpoint": f"/city/notifications?limit={options.notifications_limit}", "category": cat, "count": count, "countsByType": info["types"], "targets": matched_targets},
            "complete", notes,
        ))
    return checks


def _finance_checks(data: dict, options: DoctorOptions) -> list[dict]:
    checks = []
    ov = data.get("overview") if isinstance(data.get("overview"), dict) else None
    # cash
    if ov is None or _num(ov.get("money")) is None:
        checks.append(_gray("finance.cash", "finance", "Cash on hand", "overview.money unavailable", {"endpoint": "/city/overview"}))
    else:
        money = _num(ov.get("money"))
        reserve = options.cash_reserve
        status = "red" if money < 0 else ("yellow" if money < reserve else "green")
        checks.append(_check("finance.cash", "finance", "Cash on hand", status, money, "money", {"yellow": _round(reserve, 2), "red": 0}, f"money {money:g} vs reserve {reserve:g} (red if < 0, yellow if < reserve)", {"endpoint": "/city/overview", "money": money, "reserve": reserve}, "complete"))
    # monthly balance
    budget = data.get("budget") if isinstance(data.get("budget"), dict) else None
    bb = grow_mod.budget_breakdown(budget) if budget is not None else None
    if bb is None or bb.get("balance") is None:
        checks.append(_gray("finance.monthly_balance", "finance", "Monthly budget balance", "balance unavailable (income/expenses missing)", {"endpoint": "/city/budget"}))
    else:
        balance = bb["balance"]
        income = bb.get("totalIncome")
        yellow_below = max(0.0, float(income) * options.balance_yellow_ratio) if isinstance(income, (int, float)) and income > 0 else 0.0
        status = "red" if balance < 0 else ("yellow" if yellow_below > 0 and balance < yellow_below else "green")
        checks.append(_check(
            "finance.monthly_balance", "finance", "Monthly budget balance", status, balance, "money/month",
            {"red": 0, "yellow": _round(yellow_below, 1), "yellow_ratio": options.balance_yellow_ratio},
            f"balance {balance:g} (income {bb.get('totalIncome')} + expenses {bb.get('totalExpenses')}); thin-margin yellow below {yellow_below:.0f}",
            {"endpoint": "/city/budget", "balance": balance, "totalIncome": bb.get("totalIncome"), "totalExpenses": bb.get("totalExpenses"), "totalTaxIncome": bb.get("totalTaxIncome"), "moneyDelta": bb.get("moneyDelta")}, "complete",
        ))
    # loan interest
    loan = data.get("loan") if isinstance(data.get("loan"), dict) else None
    loan_cur = loan.get("currentLoan") if isinstance(loan, dict) and isinstance(loan.get("currentLoan"), dict) else {}
    expenses = bb.get("expenses") if isinstance(bb, dict) and isinstance(bb.get("expenses"), dict) else None
    if expenses is None:
        checks.append(_gray("finance.loan_interest", "finance", "Monthly loan interest", "budget.expenses unavailable", {"endpoint": "/city/budget"}))
    else:
        li = _num(expenses.get("LoanInterest"))
        interest = abs(li) if li is not None else 0.0
        red = options.loan_red
        status = "red" if interest > red else ("yellow" if interest > 0 else "green")
        notes = [] if loan is not None else ["GET /city/loan unavailable; only the budget expense line was evaluated"]
        checks.append(_check(
            "finance.loan_interest", "finance", "Monthly loan interest", status, interest, "money/month", {"yellow": 0, "red": _round(red, 2)},
            f"LoanInterest expense {interest:g} (loan amount {loan_cur.get('amount') if loan_cur else 'unknown'})",
            {"endpoint": "/city/budget", "LoanInterest": interest, "loan": loan_cur or None, "creditworthiness": loan.get("creditworthiness") if isinstance(loan, dict) else None}, "complete" if loan is not None else "partial", notes,
        ))
    # import service fees
    if bb is None:
        checks.append(_gray("finance.import_fees", "finance", "Import service fees", "budget expenses unavailable", {"endpoint": "/city/budget"}))
    else:
        total = bb.get("import_total", 0)
        yellow, red = options.import_yellow, options.import_red
        status = "red" if total > red else ("yellow" if total > yellow else "green")
        lines = ", ".join(f"{k}={v:g}" for k, v in sorted((bb.get("imports") or {}).items())) or "none"
        checks.append(_check(
            "finance.import_fees", "finance", "Import service fees", status, total, "money/month", {"yellow": _round(yellow, 2), "red": _round(red, 2)},
            f"monthly Import* expenses total {total:g}: {lines} (yellow above {yellow:g}, red above {red:g})",
            {"endpoint": "/city/budget", "imports": bb.get("imports") or {}, "import_total": total}, "complete",
            ["imports mean the city pays outside connections for a service; capacity is the structural fix - this check never changes budgets"],
        ))
    return checks


def _utility_checks(data: dict, options: DoctorOptions, al: dict) -> list[dict]:
    checks = []
    services = data.get("services") if isinstance(data.get("services"), dict) else None
    w = services.get("water") if isinstance(services, dict) and isinstance(services.get("water"), dict) else None
    wy, wr = options.water_yellow, options.water_red
    if not w or any(_num(w.get(k)) is None for k in ("freshCapacity", "freshConsumption", "sewageCapacity", "sewageConsumption")):
        checks.append(_gray("utilities.water", "utilities", "Fresh water & sewage load", "water fields unavailable in /city/services", {"endpoint": "/city/services"}))
    else:
        fc, fu, sc, su = (_num(w.get("freshCapacity")), _num(w.get("freshConsumption")), _num(w.get("sewageCapacity")), _num(w.get("sewageConsumption")))
        fp = (fu / fc * 100.0) if fc > 0 else None
        sp = (su / sc * 100.0) if sc > 0 else None
        status = "green"
        notes = ["utilisation = consumption / capacity from aggregate /city/services only (no flow direction, pressure or coverage)"]
        if (fc <= 0 and fu > 0) or (sc <= 0 and su > 0):
            status = "red"
        elif (fp is not None and fp >= wr) or (sp is not None and sp >= wr):
            status = "red"
        elif (fp is not None and fp >= wy) or (sp is not None and sp >= wy):
            status = "yellow"
        elif fc <= 0 or sc <= 0:
            status = "yellow"
            notes.append("a capacity is zero (with zero consumption)")
        alerts_note = ""
        if al.get("available"):
            wc = al["categories"].get("water", {}).get("count", 0)
            scnt = al["categories"].get("sewage", {}).get("count", 0)
            icon_total = wc + scnt
            severe = [t for t in list(al["categories"].get("water", {}).get("types", {})) + list(al["categories"].get("sewage", {}).get("types", {})) if SEVERE_WATER_RE.search(str(t))]
            if icon_total > 0 or severe:
                alerts_note = f"; water/sewage alert icons {icon_total}" + (f" (severe: {', '.join(severe)})" if severe else "")
                notes.append("water/sewage alert icons present (escalation: severe shortage/pollution icons -> red, any icon -> at least yellow)")
                if severe:
                    status = "red"
                elif status == "green":
                    status = "yellow"
        util = max([v for v in (fp, sp) if v is not None], default=None)
        checks.append(_check(
            "utilities.water", "utilities", "Fresh water & sewage load", status, _round(util, 1) if util is not None else None, "%", {"yellow": wy, "red": wr},
            f"fresh {fu:g}/{fc:g}={_round(fp, 1) if fp is not None else 'n/a'}%, sewage {su:g}/{sc:g}={_round(sp, 1) if sp is not None else 'n/a'}%{alerts_note}",
            {"endpoint": "/city/services", "values": {"freshCapacity": fc, "freshConsumption": fu, "sewageCapacity": sc, "sewageConsumption": su, "freshPercent": _round(fp, 1) if fp is not None else None, "sewagePercent": _round(sp, 1) if sp is not None else None}, "alerts": {k: al["categories"][k] for k in ("water", "sewage")} if al.get("available") else None},
            "complete", notes,
        ))
    elec = services.get("electricity") if isinstance(services, dict) and isinstance(services.get("electricity"), dict) else None
    if not elec or _num(elec.get("production")) is None or _num(elec.get("consumption")) is None:
        checks.append(_gray("utilities.power", "utilities", "Electricity balance & alerts", "electricity fields unavailable in /city/services", {"endpoint": "/city/services"}))
    else:
        prod, cons, fulfilled = _num(elec.get("production")), _num(elec.get("consumption")), _num(elec.get("fulfilledConsumption"))
        reasons = []
        notes = []
        status = "green"
        if prod < cons:
            status = "red"
            reasons.append(f"production {prod:g} < consumption {cons:g}")
        if fulfilled is not None and fulfilled + 1e-6 < cons:
            status = "red"
            reasons.append(f"fulfilledConsumption {fulfilled:g} < consumption {cons:g}")
        alert_total = 0
        if al.get("available"):
            pe = al["categories"].get("electricity", {})
            alert_total = pe.get("count", 0)
            severe = [t for t in pe.get("types", {}) if SEVERE_POWER_RE.search(str(t))]
            if severe:
                status = "red"
                reasons.append(f"severe power alert icon(s): {', '.join(severe)}")
            elif alert_total > 0:
                notes.append(f"power icon alerts present ({alert_total}); icons are not volumes")
                if alert_total > options.power_alerts_red:
                    status = "red"
                    reasons.append(f"power alert icons {alert_total} > {options.power_alerts_red:g}")
                elif status == "green":
                    status = "yellow"
                    reasons.append(f"power alert icons {alert_total}")
        checks.append(_check(
            "utilities.power", "utilities", "Electricity balance & alerts", status, prod, "production", {"red": "production < consumption or fulfilled < consumption or severe power alerts", "yellow": f"power alert icons 1..{options.power_alerts_red:g}"},
            f"production {prod:g}, consumption {cons:g}, fulfilled {fulfilled}, import {elec.get('import')}, export {elec.get('export')}, battery {elec.get('batteryCharge')}/{elec.get('batteryCapacity')}" + ("; " + "; ".join(reasons) if reasons else ""),
            {"endpoint": "/city/services", "values": {"production": prod, "consumption": cons, "fulfilledConsumption": fulfilled, "import": _num(elec.get("import")), "export": _num(elec.get("export")), "batteryCharge": _num(elec.get("batteryCharge")), "batteryCapacity": _num(elec.get("batteryCapacity"))}, "alerts": al["categories"].get("electricity") if al.get("available") else None},
            "complete", notes,
        ))
    return checks


def _service_economy_city_checks(data: dict, options: DoctorOptions) -> list[dict]:
    checks = []
    # service budgets / efficiency
    sb = data.get("service_budgets")
    services = sb.get("services") if isinstance(sb, dict) and isinstance(sb.get("services"), list) else None
    if not services:
        checks.append(_gray("service_budgets.efficiency", "services", "Service budget efficiency", "service-budgets list unavailable", {"endpoint": "/city/service-budgets"}))
    else:
        view, effs = [], []
        for s in services:
            if not isinstance(s, dict):
                continue
            eff = _num(s.get("efficiencyPercent"))
            view.append({"name": s.get("name"), "budgetPercent": _num(s.get("budgetPercent")), "efficiencyPercent": eff, "estimatedUpkeep": _num(s.get("estimatedUpkeep")), "buildings": _num(s.get("buildings"))})
            if eff is not None:
                effs.append(eff)
        if not effs:
            checks.append(_gray("service_budgets.efficiency", "services", "Service budget efficiency", "efficiencyPercent missing for every service", {"endpoint": "/city/service-budgets", "services": view}))
        else:
            worst = min(effs)
            wy, wr = options.efficiency_yellow, options.efficiency_red
            status = "red" if worst < wr else ("yellow" if worst < wy else "green")
            low = [v for v in view if v["efficiencyPercent"] is not None and v["efficiencyPercent"] == worst]
            checks.append(_check(
                "service_budgets.efficiency", "services", "Service budget efficiency", status, _round(worst, 1), "%", {"yellow": wy, "red": wr},
                f"lowest efficiency {worst:g}% ({', '.join(str(v['name']) for v in low)}); {len(view)} service budget line(s)",
                {"endpoint": "/city/service-budgets", "services": view}, "complete",
                ["efficiency below 100% can come from budget below 100%, understaffing or low demand; advisory only, doctor never changes budgets", "the bridge's service-budgets.buildings field is not used (reported as 0 for every service in live sampling)"],
            ))
    # unemployment
    labor = data.get("labor") if isinstance(data.get("labor"), dict) else None
    unemp = _num(labor.get("unemploymentRate")) if labor else None
    if unemp is None:
        checks.append(_gray("labor.unemployment", "economy", "Unemployment rate", "labor.unemploymentRate unavailable", {"endpoint": "/city/labor"}))
    else:
        wy, wr = options.unemployment_yellow, options.unemployment_red
        status = "red" if unemp > wr else ("yellow" if unemp > wy else "green")
        jobs = labor.get("jobs") if isinstance(labor.get("jobs"), dict) else {}
        checks.append(_check(
            "labor.unemployment", "economy", "Unemployment rate", status, _round(unemp, 2), "%", {"yellow": wy, "red": wr},
            f"unemployment {unemp:.2f}% (employed {labor.get('employed')}, jobs {jobs.get('total')}, free {jobs.get('free')}, homeless {labor.get('homelessCitizens')})",
            {"endpoint": "/city/labor", "unemploymentRate": unemp, "employed": _num(labor.get("employed")), "jobs": jobs or None, "homelessCitizens": _num(labor.get("homelessCitizens"))}, "complete",
        ))
    # demand
    demand = data.get("demand") if isinstance(data.get("demand"), dict) else None
    ds = demand_summary(demand) if demand is not None else None
    if ds is None:
        checks.append(_gray("demand.building", "economy", "Building demand", "demand unavailable", {"endpoint": "/city/demand"}))
    else:
        res = ds.get("residential") or {}
        vals = {"res_low": _num(res.get("low")), "res_medium": _num(res.get("medium")), "res_high": _num(res.get("high")), "commercial": _num(ds.get("commercial")), "industrial": _num(ds.get("industrial")), "office": _num(ds.get("office"))}
        known = [v for v in vals.values() if v is not None]
        if not known:
            checks.append(_gray("demand.building", "economy", "Building demand", "buildingDemand fields missing", {"endpoint": "/city/demand"}))
        else:
            mx = max(known)
            wy = options.demand_yellow
            status = "red" if mx <= 0 else ("yellow" if mx <= wy else "green")
            checks.append(_check(
                "demand.building", "economy", "Building demand", status, _round(mx, 1), "demand (0-255)", {"yellow": wy, "red": 0},
                f"max buildingDemand {mx:g} (zero demand = red, <= {wy:g} = yellow); res(l/m/h)=({vals['res_low']},{vals['res_medium']},{vals['res_high']}) com={vals['commercial']} ind={vals['industrial']} off={vals['office']}",
                {"endpoint": "/city/demand", "buildingDemand": vals, "factor_notes": "buildingDemand uses the game's 0-255 scale and refreshes only while the simulation runs; companyDemand counters are not used"}, "complete",
            ))
    # zoning vacancy
    zoning = data.get("zoning") if isinstance(data.get("zoning"), dict) else None
    if not zoning or _num(zoning.get("zonedCells")) is None:
        checks.append(_gray("zoning.vacancy", "city", "Zoned-cell vacancy", "zoning summary unavailable", {"endpoint": "/city/zoning"}))
    else:
        zoned = _num(zoning.get("zonedCells")) or 0
        by_zone = zoning.get("byZone") if isinstance(zoning.get("byZone"), dict) else {}
        empty = occupied = None
        if by_zone and all(isinstance(v, dict) and _num(v.get("empty")) is not None and _num(v.get("occupied")) is not None for v in by_zone.values()):
            empty = sum(_num(v.get("empty")) for v in by_zone.values())
            occupied = sum(_num(v.get("occupied")) for v in by_zone.values())
        elif zoned:
            occupied = None
        if not zoned or empty is None:
            checks.append(_check("zoning.vacancy", "city", "Zoned-cell vacancy", "gray", None, "%", {"yellow": options.vacancy_yellow, "red": options.vacancy_red}, f"no zoned cells with empty/occupied breakdown (zonedCells={zoned:g}, zonableCells={zoning.get('zonableCells')})", {"endpoint": "/city/zoning", "zonedCells": zoned, "byZone": by_zone}, "unavailable"))
        else:
            vac = empty / zoned * 100.0
            wy, wr = options.vacancy_yellow, options.vacancy_red
            status = "red" if vac > wr else ("yellow" if vac > wy else "green")
            checks.append(_check(
                "zoning.vacancy", "city", "Zoned-cell vacancy", status, _round(vac, 1), "%", {"yellow": wy, "red": wr},
                f"{int(empty)} of {int(zoned)} zoned cells are empty ({vac:.1f}%); occupied {occupied if occupied is not None else 'n/a'}, zonable {zoning.get('zonableCells')}",
                {"endpoint": "/city/zoning", "zonedCells": zoned, "zonableCells": _num(zoning.get("zonableCells")), "emptyZonedCells": empty, "occupiedCells": occupied, "byZone": by_zone}, "complete",
                ["empty zoned cells only grow when demand exists and the simulation runs; high vacancy can also mean over-zoning"],
            ))
    # buildings total & truncation
    buildings = data.get("buildings") if isinstance(data.get("buildings"), dict) else None
    if buildings is None:
        checks.append(_gray("city.buildings", "city", "Buildings inventory", "GET /city/buildings unavailable", {"endpoint": f"/city/buildings?limit={BUILDINGS_LIMIT}"}))
    else:
        total = _num(buildings.get("totalMatches"))
        items = buildings.get("buildings") if isinstance(buildings.get("buildings"), list) else []
        returned = len(items)
        if total is None:
            checks.append(_gray("city.buildings", "city", "Buildings inventory", "totalMatches missing", {"endpoint": f"/city/buildings?limit={BUILDINGS_LIMIT}", "returned": returned}))
        else:
            truncated = total > returned
            prefab_counts: dict = {}
            for b in items:
                if isinstance(b, dict):
                    p = str(b.get("prefab") or "?")
                    prefab_counts[p] = prefab_counts.get(p, 0) + 1
            top = sorted(prefab_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
            status = "yellow" if truncated else "green"
            checks.append(_check(
                "city.buildings", "city", "Buildings inventory", status, returned, "buildings", {"truncated": "totalMatches > returned", "limit": BUILDINGS_LIMIT},
                f"{returned} of {int(total)} buildings returned" + (f" - data_truncated (bridge caps /city/buildings at {BUILDINGS_LIMIT}); totals by prefab are partial" if truncated else ""),
                {"endpoint": f"/city/buildings?limit={BUILDINGS_LIMIT}", "totalMatches": total, "returned": returned, "limit": BUILDINGS_LIMIT, "data_truncated": bool(truncated), "top_prefabs_in_returned": [{"prefab": k, "count": v} for k, v in top]},
                "partial" if truncated else "complete",
                ["bridge list caps are fixed (buildings 500); truncated data is flagged, never silently treated as complete"] + (["status is yellow because the inventory is incomplete, not because the city is unhealthy"] if truncated else []),
            ))
    return checks


def _traffic_industry_transit_checks(data: dict, options: DoctorOptions, al: dict, errors: dict) -> list[dict]:
    checks = []
    # ---- traffic
    traffic = data.get("traffic") if isinstance(data.get("traffic"), dict) else None
    flow = _num(traffic.get("cityTrafficFlowPercent")) if traffic else None
    bottleneck = traffic.get("bottlenecks") if isinstance(traffic, dict) and isinstance(traffic.get("bottlenecks"), dict) else {}
    lanes = _num(bottleneck.get("lanes")) if bottleneck else None
    worst = traffic.get("worstRoads") if isinstance(traffic, dict) and isinstance(traffic.get("worstRoads"), list) else []
    worst_view = [{"prefab": w.get("prefab"), "flowPercent": _num(w.get("flowPercent")), "worstPeriodFlowPercent": _num(w.get("worstPeriodFlowPercent")), "volume": _num(w.get("volume"))} for w in worst[:3] if isinstance(w, dict)]
    if traffic is None or flow is None:
        checks.append(_gray("traffic.flow", "traffic", "City traffic flow", "GET /city/traffic unavailable or cityTrafficFlowPercent missing", {"endpoint": "/city/traffic"}, ["gray because data is missing; never reported as green"]))
        checks.append(_gray("traffic.bottlenecks", "traffic", "Traffic bottlenecks", "GET /city/traffic unavailable or bottlenecks missing", {"endpoint": "/city/traffic"}))
    else:
        wy, wr = options.flow_yellow, options.flow_red
        status = "red" if flow < wr else ("yellow" if (flow < wy or (lanes is not None and lanes > options.bottleneck_yellow)) else "green")
        checks.append(_check(
            "traffic.flow", "traffic", "City traffic flow", status, _round(flow, 1), "%", {"red": f"< {wr:g}", "yellow": f"< {wy:g} or bottleneck lanes > {options.bottleneck_yellow:g}"},
            f"cityTrafficFlowPercent {flow:g}, volume {traffic.get('cityTrafficVolume')}, averaged over {traffic.get('cityRoadsAveraged')} roads, congested {traffic.get('congestedRoads')}, bottleneck lanes {lanes}",
            {"endpoint": "/city/traffic", "cityTrafficFlowPercent": flow, "cityTrafficVolume": _num(traffic.get("cityTrafficVolume")), "cityRoadsAveraged": _num(traffic.get("cityRoadsAveraged")), "roadsInArea": _num(traffic.get("roadsInArea")), "roadsWithTraffic": _num(traffic.get("roadsWithTraffic")), "congestedRoads": traffic.get("congestedRoads"), "bottlenecks": {"count": _num(bottleneck.get("count")), "lanes": lanes}, "worstRoads": worst_view, "worstPeriodFlowBelow25": sum(1 for w in worst_view if w["worstPeriodFlowPercent"] is not None and w["worstPeriodFlowPercent"] < 25)}, "complete",
        ))
        if lanes is None:
            checks.append(_gray("traffic.bottlenecks", "traffic", "Traffic bottlenecks", "bottlenecks.lanes missing", {"endpoint": "/city/traffic"}))
        else:
            by, br = options.bottleneck_yellow, options.bottleneck_red
            status = "red" if lanes > br else ("yellow" if lanes > by else "green")
            checks.append(_check(
                "traffic.bottlenecks", "traffic", "Traffic bottlenecks", status, lanes, "lanes", {"yellow": f"> {by:g}", "red": f"> {br:g}"},
                f"bottleneck owners {bottleneck.get('count')}, lanes {lanes}" + (f"; worst sampled road flow {worst_view[0]['flowPercent']}% (worst period {worst_view[0]['worstPeriodFlowPercent']}%)" if worst_view else ""),
                {"endpoint": "/city/traffic", "count": _num(bottleneck.get("count")), "lanes": lanes, "worstRoads": worst_view}, "complete",
            ))
    # ---- industry
    prod = data.get("production") if isinstance(data.get("production"), dict) else None
    no_inputs = None
    if al.get("available"):
        no_inputs = al["categories"].get("industry_inputs", {}).get("count", 0)
    if prod is None or not isinstance(prod.get("topDeficits"), list):
        checks.append(_gray("industry.city_balance", "industry", "Industry resource balance", "GET /city/production unavailable or topDeficits missing", {"endpoint": "/city/production"}))
    else:
        deficits = [d for d in (prod.get("topDeficits") or []) if isinstance(d, dict)]
        surpluses = [s for s in (prod.get("topSurpluses") or []) if isinstance(s, dict)]
        n_def = len(deficits)
        n_in = no_inputs if no_inputs is not None else 0
        status = "red" if (n_def >= 4 or n_in > 20) else ("yellow" if (n_def >= 1 or n_in >= 1) else "green")
        notes = [] if no_inputs is not None else ["notifications unavailable: No Inputs icon count unknown; only deficits were evaluated"]
        checks.append(_check(
            "industry.city_balance", "industry", "Industry resource balance", status, n_def, "top deficits", {"yellow": ">=1 deficit or No Inputs 1-20", "red": ">=4 deficits or No Inputs > 20"},
            f"{n_def} top deficit resource(s), {len(surpluses)} top surplus(es), No Inputs icons {no_inputs if no_inputs is not None else 'unknown'}",
            {"endpoint": "/city/production", "topDeficits": deficits, "topSurpluses": surpluses[:10], "resourcesCount": _num(prod.get("count")), "noInputsIcons": no_inputs}, "complete" if no_inputs is not None else "partial", notes,
        ))
    areas_body = data.get("specialized_areas") if isinstance(data.get("specialized_areas"), dict) else None
    if areas_body is None or not isinstance(areas_body.get("existingAreas"), list):
        checks.append(_gray("industry.extraction_data", "industry", "Specialized-area extraction data", "GET /build/specialized-area/list unavailable", {"endpoint": "/build/specialized-area/list"}))
    else:
        areas = [a for a in areas_body["existingAreas"] if isinstance(a, dict)]
        if not areas:
            checks.append(_check("industry.extraction_data", "industry", "Specialized-area extraction data", "green", 0, "areas with actual extraction", {"gray": "native actuals unavailable"}, "no specialized extractor areas registered; nothing to distrust", {"endpoint": "/build/specialized-area/list", "existingAreas": 0}, "complete", ["green means 'no specialized areas exist', not 'extraction was verified'"]))
        else:
            zero_ext = sum(1 for a in areas if (_num(a.get("totalExtracted")) or 0) <= 0)
            zero_res = sum(1 for a in areas if (_num(a.get("resourceAmount")) or 0) <= 0 and (_num(a.get("maxConcentration")) or 0) <= 0)
            zero_rent = sum(1 for a in areas if _num(a.get("renters")) == 0)
            positive = len(areas) - zero_ext
            if positive <= 0:
                checks.append(_check("industry.extraction_data", "industry", "Specialized-area extraction data", "gray", 0, "areas with actual extraction", {"gray": "native actuals unavailable"}, f"{len(areas)} specialized area(s) all report totalExtracted=0.0; reported extraction is not trustworthy; needs verified /city/industry-diagnostics actuals (not assumed)", {"endpoint": "/build/specialized-area/list", "existingAreas": len(areas), "zeroExtractedAreas": zero_ext, "zeroResourceAreas": zero_res, "noRenterAreas": zero_rent, "reportedReliable": False}, "unavailable", ["gray/unknown is never promoted to green; values are reported as-is, nothing fabricated"]))
            else:
                checks.append(_check("industry.extraction_data", "industry", "Specialized-area extraction data", "yellow", positive, "areas with actual extraction", {"gray": "native actuals unavailable"}, f"{positive} of {len(areas)} specialized area(s) report totalExtracted>0; reliability not independently verified (partial)", {"endpoint": "/build/specialized-area/list", "existingAreas": len(areas), "zeroExtractedAreas": zero_ext, "zeroResourceAreas": zero_res, "noRenterAreas": zero_rent, "reportedReliable": None}, "partial", ["do not treat reported extraction as verified without native diagnostics"]))
    # ---- transit
    transit = data.get("transit_lines") if isinstance(data.get("transit_lines"), dict) else None
    lines = transit.get("lines") if isinstance(transit, dict) and isinstance(transit.get("lines"), list) else None
    if lines is None:
        checks.append(_gray("transit.waste", "transit", "Low-efficiency transit lines", "GET /transit/lines unavailable", {"endpoint": "/transit/lines"}))
    else:
        lines = [ln for ln in lines if isinstance(ln, dict)]
        passenger = [ln for ln in lines if str(ln.get("type") or "").lower() != "cargo"]
        candidates = []
        for ln in passenger:
            veh, usage = _num(ln.get("vehicles")), _num(ln.get("usage"))
            if veh is not None and usage is not None and veh >= 5 and usage < 0.02:
                candidates.append({"entity": ln.get("entity"), "name": ln.get("name"), "type": ln.get("type"), "vehicles": veh, "passengersOnBoard": _num(ln.get("passengersOnBoard")), "usage": usage, "lengthMeters": _num(ln.get("lengthMeters")), "stops": _num(ln.get("stops"))})
        status = "red" if len(candidates) >= 2 else ("yellow" if len(candidates) == 1 else "green")
        checks.append(_check(
            "transit.waste", "transit", "Low-efficiency transit lines", status, len(candidates), "lines", {"yellow": ">= 1 line with vehicles >= 5 and usage < 0.02", "red": ">= 2 such lines"},
            f"{len(candidates)} low-efficiency candidate(s) among {len(passenger)} passenger line(s) (cargo lines excluded): vehicles >= 5 and usage < 0.02",
            {"endpoint": "/transit/lines", "candidates": candidates, "passengerLines": len(passenger), "totalLines": len(lines), "totalMatches": _num(transit.get("totalMatches"))}, "complete",
            ["usage comes from the game's transport panel (passengers on board / capacity); a low value is a hint to inspect, not proof of waste; doctor never changes vehicles or lines"],
        ))
    return checks


def _consistency_check(s0: dict, s1: dict | None, drift: dict, stable: bool, start_ok: bool = True) -> dict:
    if s1 is None:
        return _check("consistency", "consistency", "Snapshot consistency", "red", None, "", {"stable": "same city, same frame, same paused/speed at start and end"}, "end /state could not be read; the snapshot may have changed while reading", {"endpoint": "/state", "start": s0, "end": None, "drift": drift}, "partial")
    if drift.get("cityChanged"):
        return _check("consistency", "consistency", "Snapshot consistency", "red", None, "", {"stable": "same city, same frame, same paused/speed at start and end"}, f"city changed during the read ({s0.get('cityName')!r} -> {s1.get('cityName')!r}); the report mixes two cities", {"endpoint": "/state", "start": s0, "end": s1, "drift": drift}, "partial")
    if not stable:
        return _check("consistency", "consistency", "Snapshot consistency", "yellow", drift.get("framesElapsed"), "frames", {"stable": "same city, same frame, same paused/speed at start and end"}, f"snapshot drifted: framesElapsed={drift.get('framesElapsed')}, speedChanged={drift.get('speedChanged')}; read-only diagnosis is allowed while the simulation runs, but values may span moments", {"endpoint": "/state", "start": s0, "end": s1, "drift": drift}, "partial", ["values from a drifting snapshot are less comparable; pause the game for a strictly stable snapshot"])
    return _check("consistency", "consistency", "Snapshot consistency", "green", 0, "frames", {"stable": "same city, same frame, same paused/speed at start and end"}, f"stable snapshot: city {s1.get('cityName')!r}, frame {s1.get('frameIndex')}, paused={s1.get('paused')}, speed={s1.get('selectedSpeed')}", {"endpoint": "/state", "start": s0, "end": s1, "drift": drift}, "complete")


def strict_paused_reasons(snapshot: dict | None) -> list[str]:
    """Reasons why the ``--strict-paused`` gate must fire (exit 4). Empty list == allowed.

    ``snapshot.stable`` alone is NOT sufficient: ``stable`` only says the snapshot did not
    drift between the two ``/state`` samples, so a simulation that ran without the frame
    counter moving (paused=false at both samples, framesElapsed=0) is ``stable=true``.
    The gate therefore additionally requires ``paused is True`` in BOTH the start and the
    end snapshot (a missing/null paused value counts as not paused)."""
    if not isinstance(snapshot, dict):
        return ["snapshot missing"]
    start = snapshot.get("start") if isinstance(snapshot.get("start"), dict) else {}
    end = snapshot.get("end") if isinstance(snapshot.get("end"), dict) else {}
    reasons: list[str] = []
    if start.get("paused") is not True:
        reasons.append(f"start /state paused={start.get('paused')!r} (must be true)")
    if end.get("paused") is not True:
        reasons.append(f"end /state paused={end.get('paused')!r} (must be true)")
    if snapshot.get("stable") is not True:
        drift = snapshot.get("drift") if isinstance(snapshot.get("drift"), dict) else {}
        reasons.append(f"snapshot not stable (framesElapsed={drift.get('framesElapsed')}, speedChanged={drift.get('speedChanged')}, cityChanged={drift.get('cityChanged')})")
    return reasons


# --------------------------------------------------------------------------- diagnosis driver


def diagnose(client: BridgeClient, options: DoctorOptions, *, run_id: str, emit=None) -> dict:
    """Perform the read-only diagnosis and return the report (no files written here)."""
    warnings: list[dict] = []
    errors: dict = {}
    rec = RecordingClient(ReadOnlyClient(client))

    def log(event, **fields):
        if emit is not None:
            emit(event, **fields)

    # ---- preflight -----------------------------------------------------------------------------
    try:
        ping = rec.ping()
    except (BridgeError, BridgeUnreachable) as exc:
        raise PreflightError(f"preflight failed: cannot reach bridge /ping: {exc}")
    if not isinstance(ping, dict) or ping.get("ok") is not True or ping.get("mod") != "CS2MCP":
        raise PreflightError(f"preflight failed: /ping did not identify a CS2MCP bridge (got {ping!r})", ping=ping)
    try:
        start_state = rec.get("/state", timeout_s=client.poll_timeout())
    except (BridgeError, BridgeUnreachable) as exc:
        raise PreflightError(f"preflight failed: GET /state: {exc}", ping=ping)
    if not isinstance(start_state, dict) or start_state.get("cityLoaded") is not True or start_state.get("gameMode") != "Game":
        gm = start_state.get("gameMode") if isinstance(start_state, dict) else None
        cl = start_state.get("cityLoaded") if isinstance(start_state, dict) else None
        raise PreflightError(f"preflight failed: no city loaded in play mode (gameMode={gm!r}, cityLoaded={cl!r}); load a save first", ping=ping)
    log("preflight", bridge_url=client.base_url, mod=ping.get("mod"), version=ping.get("version"), city=start_state.get("cityName"), game_mode=start_state.get("gameMode"), message=f"preflight ok: {ping.get('mod')} {ping.get('version')} city={start_state.get('cityName')}")
    s0 = _state_snapshot(start_state, now_iso())
    timeout = options.http_timeout_s

    # ---- reads: existing GET endpoints only ----------------------------------------------------
    reads = [
        ("overview", "/city/overview", None, True), ("services", "/city/services", None, True), ("demand", "/city/demand", None, True),
        ("labor", "/city/labor", None, True), ("budget", "/city/budget", None, True), ("loan", "/city/loan", None, False),
        ("service_budgets", "/city/service-budgets", None, True), ("notifications", "/city/notifications", {"limit": options.notifications_limit}, True),
        ("zoning", "/city/zoning", None, True), ("buildings", "/city/buildings", {"limit": BUILDINGS_LIMIT}, True),
        # optional existing endpoints: unavailable -> gray checks, never fake green
        ("traffic", "/city/traffic", {"limit": 25}, False), ("production", "/city/production", None, False),
        ("specialized_areas", "/build/specialized-area/list", None, False), ("transit_lines", "/transit/lines", {"limit": 500}, False),
    ]
    data: dict = {}
    for key, path, params, _required in reads:
        try:
            body = rec.get(path, params, timeout_s=timeout)
        except BridgeError as err:
            errors[key] = f"{err.status}: {err.error}"
            warnings.append({"code": f"{key}_unavailable", "path": path, "detail": errors[key], "message": f"GET {path} failed; dependent checks degrade to gray/unavailable"})
            data[key] = None
            continue
        except BridgeUnreachable as exc:
            errors[key] = str(exc)
            warnings.append({"code": f"{key}_unavailable", "path": path, "detail": errors[key], "message": f"GET {path} failed; dependent checks degrade to gray/unavailable"})
            data[key] = None
            continue
        if not isinstance(body, dict):
            errors[key] = "response was not a JSON object"
            warnings.append({"code": f"{key}_unavailable", "path": path, "detail": errors[key]})
            data[key] = None
            continue
        data[key] = body

    # ---- optional t11 diagnostics probes (GET only) ----------------------------------------------
    diag_report = probe_diagnostics(rec, options)

    # ---- optional profile resolution -------------------------------------------------------------
    profile_report = None
    if options.profile is not None:
        try:
            resolved = grow_mod.resolve_profile(rec, options.profile, timeout_s=timeout)
            profile_report = {
                "zones": {k: v.get("name") for k, v in (resolved.get("zones") or {}).items()},
                "services": {k: {"name": v.get("name"), "constructionCost": v.get("constructionCost")} for k, v in (resolved.get("services") or {}).items()},
                "sites": {k: len(v) for k, v in (resolved.get("sites") or {}).items()},
                "warnings": resolved.get("warnings") or [],
            }
        except Exception as exc:  # noqa: BLE001
            profile_report = {"error": f"{type(exc).__name__}: {exc}", "zones": {}, "services": {}, "sites": {}, "warnings": []}
            warnings.append({"code": "profile_unresolved", "detail": profile_report["error"]})

    # ---- end state ------------------------------------------------------------------------------
    end_state = None
    try:
        end_state = rec.get("/state", timeout_s=client.poll_timeout())
    except (BridgeError, BridgeUnreachable) as exc:
        warnings.append({"code": "end_state_unavailable", "detail": str(exc), "message": "final GET /state failed; snapshot stability cannot be confirmed"})
    s1 = _state_snapshot(end_state, now_iso()) if isinstance(end_state, dict) else None
    frames_elapsed = None
    if s0.get("frameIndex") is not None and s1 is not None and s1.get("frameIndex") is not None:
        frames_elapsed = s1["frameIndex"] - s0["frameIndex"]
    speed_changed = True if s1 is None else (s0.get("paused") != s1.get("paused") or s0.get("selectedSpeed") != s1.get("selectedSpeed"))
    city_changed = True if s1 is None else (s0.get("cityName") != s1.get("cityName") or s1.get("cityLoaded") is not True)
    drift = {"framesElapsed": frames_elapsed, "speedChanged": bool(speed_changed), "cityChanged": bool(city_changed)}
    stable = bool(s1 is not None and not speed_changed and not city_changed and frames_elapsed == 0)
    if not stable:
        running = s0.get("paused") is False or (s1 is not None and s1.get("paused") is False)
        warnings.append({"code": "snapshot_drift", "detail": drift, "pausedAtStart": s0.get("paused"), "message": ("simulation was running during the read; read-only diagnosis is allowed but values may span moments (snapshot.stable=false)" if running and not city_changed and s1 is not None and frames_elapsed is not None and frames_elapsed >= 0 and not speed_changed else "snapshot changed while reading; treat values as approximate")})
    log("doctor.snapshot", city=s0.get("cityName"), stable=stable, drift=drift, message=f"snapshot {'stable' if stable else 'DRIFTED'} (framesElapsed={frames_elapsed}, speedChanged={speed_changed}, cityChanged={city_changed})")

    # ---- derived data ---------------------------------------------------------------------------
    al = _alerts_info(data.get("notifications"), options)
    checks: list[dict] = []
    checks.append(_consistency_check(s0, s1, drift, stable))
    checks += _finance_checks(data, options)
    checks += _utility_checks(data, options, al)
    checks += _alert_checks(al, options, errors)
    checks += _service_economy_city_checks(data, options)
    checks += _traffic_industry_transit_checks(data, options, al, errors)

    if options.checks is not None:
        checks = [c for c in checks if c["domain"] in options.checks]

    summary = {"red": 0, "yellow": 0, "green": 0, "gray": 0}
    for c in checks:
        summary[c["status"]] += 1
    overall = "red" if summary["red"] > 0 else ("yellow" if (summary["yellow"] > 0 or summary["gray"] > 0) else "green")

    domains: dict = {}
    for c in checks:
        d = domains.setdefault(c["domain"], {"checks": [], "summary": {"red": 0, "yellow": 0, "green": 0, "gray": 0}})
        d["checks"].append(c["id"])
        d["summary"][c["status"]] += 1
    for d in domains.values():
        d["status"] = _worst([s for s in ("red", "yellow", "gray", "green") if d["summary"][s] > 0])
    if "alerts" in domains:
        domains["alerts"]["detail"] = {"total": al.get("total"), "returned": al.get("returned"), "limit": options.notifications_limit, "categories": al.get("categories"), "unmappedIcons": al.get("unmappedIcons"), "countsByType": al.get("countsByType")}
    if "finance" in domains:
        bb = grow_mod.budget_breakdown(data.get("budget")) if isinstance(data.get("budget"), dict) else None
        domains["finance"]["detail"] = {"imports": bb.get("imports") if bb else None, "import_total": bb.get("import_total") if bb else None, "balance": bb.get("balance") if bb else None}
    if "industry" in domains:
        domains["industry"]["detail"] = {"topDeficits": (data.get("production") or {}).get("topDeficits") if isinstance(data.get("production"), dict) else None, "noInputsIcons": al["categories"].get("industry_inputs", {}).get("count") if al.get("available") else None}
    if "traffic" in domains:
        traffic = data.get("traffic") if isinstance(data.get("traffic"), dict) else None
        domains["traffic"]["detail"] = {"cityTrafficFlowPercent": _num(traffic.get("cityTrafficFlowPercent")) if traffic else None, "bottlenecks": traffic.get("bottlenecks") if traffic else None}
    if "transit" in domains and isinstance(data.get("transit_lines"), dict):
        domains["transit"]["detail"] = {"totalMatches": data["transit_lines"].get("totalMatches"), "returned": data["transit_lines"].get("returned"), "cargo_lines_are_excluded_from_waste": True}
    if "city" in domains and isinstance(data.get("buildings"), dict):
        domains["city"]["detail"] = {"buildings_totalMatches": _num(data["buildings"].get("totalMatches")), "buildings_returned": len(data["buildings"].get("buildings") or []), "buildings_limit": BUILDINGS_LIMIT}

    # ---- truncation flags -----------------------------------------------------------------------
    truncation: list[dict] = []
    if isinstance(data.get("buildings"), dict):
        total_b = _num(data["buildings"].get("totalMatches"))
        returned_b = len(data["buildings"].get("buildings") or [])
        if total_b is not None and total_b > returned_b:
            truncation.append({"source": "/city/buildings", "limit": BUILDINGS_LIMIT, "returned": returned_b, "total": int(total_b), "message": "buildings list is capped at 500 by the bridge; prefab totals and building counts are partial"})
    if isinstance(data.get("notifications"), dict):
        total_n = _num(data["notifications"].get("total"))
        returned_n = _num(data["notifications"].get("returned"), len(data["notifications"].get("notifications") or []))
        if total_n is not None and returned_n is not None and total_n > returned_n:
            truncation.append({"source": "/city/notifications", "limit": options.notifications_limit, "returned": int(returned_n), "total": int(total_n), "message": "notification item list (and target samples) is limited; countsByType covers the whole city"})
    if isinstance(data.get("transit_lines"), dict):
        tm, ret = _num(data["transit_lines"].get("totalMatches")), _num(data["transit_lines"].get("returned"), len(data["transit_lines"].get("lines") or []))
        if tm is not None and ret is not None and tm > ret:
            truncation.append({"source": "/transit/lines", "limit": 500, "returned": int(ret), "total": int(tm), "message": "transit line list truncated by the bridge limit"})

    report = {
        "schema": REPORT_SCHEMA, "tool": TOOL, "aliases": ["diagnose"], "run_id": run_id, "generated_at": now_iso(), "mode": "read-only",
        "bridge": {"url": client.base_url, "mod": ping.get("mod"), "version": ping.get("version")},
        "snapshot": {"start": s0, "end": s1, "stable": stable, "drift": drift},
        "overall": overall, "summary": summary, "checks": checks, "domains": domains,
        "diagnostics": diag_report,
        "data_truncated": bool(truncation), "truncation": truncation,
        "profile": profile_report,
        "warnings": warnings, "errors": errors,
        "endpointsUsed": rec.calls,
        "read_only": True,
    }
    log("doctor.report", overall=overall, summary=summary, checks=len(checks), data_truncated=bool(truncation), message=f"diagnosis complete: overall={overall} red={summary['red']} yellow={summary['yellow']} green={summary['green']} gray={summary['gray']} data_truncated={bool(truncation)}")
    return report


# --------------------------------------------------------------------------- rendering


_ANSI = {"red": "\x1b[31m", "yellow": "\x1b[33m", "green": "\x1b[32m", "gray": "\x1b[90m", "bold": "\x1b[1m", "reset": "\x1b[0m"}


def render_text(report: dict, *, color: bool = False) -> str:
    """Plain (or ANSI-coloured) red/yellow/green table for the terminal."""
    def paint(text, key):
        if not color:
            return text
        return f"{_ANSI.get(key, '')}{text}{_ANSI['reset']}"

    overall = report.get("overall", "gray")
    snap = report.get("snapshot") or {}
    s0 = snap.get("start") or {}
    lines = [
        paint(f"doctor {report.get('run_id')} - read-only live-save health check", "bold"),
        f"city: {s0.get('cityName')}  frame: {s0.get('frameIndex')}  paused: {s0.get('paused')}  snapshot stable: {snap.get('stable')}  " + paint(f"OVERALL: {overall.upper()}", overall),
        "",
    ]
    id_w = max([len("ID")] + [len(str(c.get("id"))) for c in report.get("checks", [])])
    show_value = any(c.get("value") is not None for c in report.get("checks", []))
    header = f"{'STATUS':<7}  {'ID':<{id_w}}  " + (f"{'VALUE':>12}  " if show_value else "") + "SUMMARY"
    lines.append(paint(header, "bold"))
    for c in report.get("checks", []):
        status = c.get("status", "gray")
        st = f"{status.upper():<7}"
        val = ""
        if show_value:
            v = c.get("value")
            if v is None:
                vt = "-"
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                vt = f"{int(v):d}" if float(v).is_integer() else f"{v:g}"
            else:
                vt = str(v)
            if c.get("unit") and v is not None and c.get("unit") not in ("%" ,):
                vt_full = f"{vt} {c.get('unit')}"
            elif c.get("unit") == "%" and v is not None:
                vt_full = f"{vt}%"
            else:
                vt_full = vt
            val = f"{vt_full:>12}  "
        pad = f"{status.upper():<7}"
        lines.append(f"{paint(pad, status)}  {c.get('id'):<{id_w}}  {val}{c.get('summary')}")
    s = report.get("summary") or {}
    lines += [
        "",
        f"checks: {len(report.get('checks', []))}  red={s.get('red', 0)}  yellow={s.get('yellow', 0)}  green={s.get('green', 0)}  gray={s.get('gray', 0)}  data_truncated={report.get('data_truncated')}",
    ]
    diag = report.get("diagnostics") or {}
    if diag.get("probed"):
        states = ", ".join(f"{k}={v.get('status')}" for k, v in (diag.get("endpoints") or {}).items())
        lines.append(f"optional diagnostics (GET only): {states}")
    else:
        lines.append("optional diagnostics: skipped")
    for w in report.get("warnings") or []:
        lines.append(f"warning [{w.get('code')}] {w.get('message') or w.get('detail')}")
    prof = report.get("profile")
    if prof:
        pw = prof.get("warnings") or []
        lines.append(f"profile: zones resolved={len(prof.get('zones') or {})} services resolved={len(prof.get('services') or {})} warnings={len(pw)}")
        for w in pw[:8]:
            lines.append(f"  profile warning [{w.get('code')}] {w.get('key')}: {w.get('message')}")
    outs = report.get("outputs") or {}
    if outs.get("report"):
        lines.append(f"report: {outs.get('report')}" + (f"  (+ {outs.get('out')})" if outs.get("out") else ""))
    lines.append("read-only: zero POST requests; nothing was written to the game")
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI


def build_parser(prog: str = "doctor") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Read-only live-save health check (red/yellow/green table). Sends GET requests only, takes no writer lock, never pauses/changes speed and never writes to the game. Writes diagnose.json (+ status.json/events/run.log) in the workdir; exit 0 even when red/yellow unless --fail-on or --strict-paused is given.",
    )
    add_bridge_args(parser)
    parser.add_argument("--out", default=None, metavar="FILE", help="Also write the machine-readable JSON report to this file (diagnose.json in the workdir is always written)")
    parser.add_argument("--profile", default=None, metavar="FILE", help="Optional grow profile to resolve (read-only GETs /zones, /prefabs, /prefabs/info); reported under 'profile', never changes overall")
    parser.add_argument("--checks", default="all", metavar="LIST", help="Comma list of check domains or 'all': " + ",".join(VALID_DOMAINS) + " (aliases: labor, demand, zoning, buildings, power, water, service-budgets, deathcare, healthcare, garbage, education, fire, police, parks)")
    parser.add_argument("--notifications-limit", type=int, default=DEFAULT_NOTIFICATIONS_LIMIT, metavar="N", help=f"limit for GET /city/notifications, 1-500 (default {DEFAULT_NOTIFICATIONS_LIMIT}; countsByType is city-wide)")
    parser.add_argument("--fail-on", choices=("never", "red", "yellow"), default="never", help="never (default): exit 0 whatever the colours; red: exit 4 if any red check; yellow: exit 4 if any yellow or red check")
    parser.add_argument("--strict-paused", action="store_true", help="Exit 4 unless the simulation was paused at BOTH the start and end /state samples (paused==true in both) AND the snapshot is stable (same city, framesElapsed==0, paused/speed unchanged). Stricter than stable: a running game read with paused=false and no frame movement is stable=true but still fails this gate. Default off: reading a running game is allowed; a drifting snapshot turns consistency yellow with a snapshot_drift warning")
    parser.add_argument("--skip-diagnostics", action="store_true", help="Do not probe the optional t11 GET endpoints (/city/utility-topology, /city/service-diagnostics, /city/industry-diagnostics, /city/freight-diagnostics)")
    parser.add_argument("--color", choices=("auto", "always", "never"), default="auto", help="ANSI colour for the terminal table (default auto: only when stdout is a TTY and NO_COLOR is unset)")
    parser.add_argument("--no-fsync", action="store_true", help="Skip fsync for status/report/events writes")
    parser.add_argument("--http-timeout-s", type=float, default=30.0, metavar="S", help="Socket timeout for reads (default 30)")
    # thresholds
    parser.add_argument("--cash-reserve", type=float, default=250000.0, metavar="N", help="finance.cash: yellow below this, red below 0 (default 250000)")
    parser.add_argument("--balance-yellow-ratio", type=float, default=0.05, metavar="R", help="finance.monthly_balance: yellow when balance < income * R; red below 0 (default 0.05)")
    parser.add_argument("--loan-red", type=float, default=100000.0, metavar="N", help="finance.loan_interest: red above this monthly LoanInterest; yellow when > 0 (default 100000)")
    parser.add_argument("--import-yellow", type=float, default=0.0, metavar="N", help="finance.import_fees: yellow above this monthly Import* total (default 0: any import fee is yellow)")
    parser.add_argument("--import-red", type=float, default=100000.0, metavar="N", help="finance.import_fees: red above this monthly Import* total (default 100000)")
    parser.add_argument("--water-yellow", type=float, default=80.0, metavar="PCT", help="utilities.water yellow at/above this utilisation (default 80)")
    parser.add_argument("--water-red", type=float, default=95.0, metavar="PCT", help="utilities.water red at/above this utilisation (default 95)")
    parser.add_argument("--power-alerts-red", type=float, default=10.0, metavar="N", help="utilities.power red above this many power alert icons (default 10; severe shortage icons are always red)")
    parser.add_argument("--efficiency-yellow", type=float, default=90.0, metavar="PCT", help="service_budgets.efficiency yellow below this (default 90)")
    parser.add_argument("--efficiency-red", type=float, default=75.0, metavar="PCT", help="service_budgets.efficiency red below this (default 75)")
    parser.add_argument("--unemployment-yellow", type=float, default=5.0, metavar="PCT", help="labor.unemployment yellow above this (default 5)")
    parser.add_argument("--unemployment-red", type=float, default=10.0, metavar="PCT", help="labor.unemployment red above this (default 10)")
    parser.add_argument("--demand-yellow", type=float, default=10.0, metavar="N", help="demand.building yellow at/below this max buildingDemand; red at 0 (default 10)")
    parser.add_argument("--vacancy-yellow", type=float, default=30.0, metavar="PCT", help="zoning.vacancy yellow above this empty share of zoned cells (default 30)")
    parser.add_argument("--vacancy-red", type=float, default=50.0, metavar="PCT", help="zoning.vacancy red above this (default 50)")
    parser.add_argument("--flow-yellow-below", dest="flow_yellow", type=float, default=70.0, metavar="PCT", help="traffic.flow yellow below this (default 70)")
    parser.add_argument("--flow-red-below", dest="flow_red", type=float, default=50.0, metavar="PCT", help="traffic.flow red below this (default 50)")
    parser.add_argument("--bottleneck-yellow", type=float, default=5.0, metavar="N", help="traffic.bottlenecks yellow above this many lanes (default 5)")
    parser.add_argument("--bottleneck-red", type=float, default=20.0, metavar="N", help="traffic.bottlenecks red above this many lanes (default 20)")
    parser.add_argument("--alert-yellow", type=float, default=1.0, metavar="N", help="alert categories yellow at/above this icon count (default 1)")
    parser.add_argument("--alert-red", type=float, default=0.0, metavar="N", help="override the red threshold of every alert category (0 = per-category defaults: electricity/water/sewage/healthcare/police/fire/garbage/no_road/abandoned/traffic 5, deathcare 10, industry_inputs 21)")
    return parser


def _parse_checks(parser, text: str) -> set | None:
    tokens = [t.strip().lower() for t in str(text or "").split(",") if t.strip()]
    if not tokens:
        parser.error("--checks must list at least one check domain or 'all'")
    if "all" in tokens:
        return None
    out: set = set()
    for tok in tokens:
        prefix = tok.split(".", 1)[0]
        if "." in tok and prefix in VALID_DOMAINS:
            out.add(prefix)  # e.g. alerts.fire selects the alerts domain
            continue
        if tok not in CHECK_ALIASES:
            parser.error(f"unknown --checks value {tok!r}; valid: all, {', '.join(VALID_DOMAINS)} (plus aliases labor, demand, zoning, buildings, power, water, service-budgets, deathcare, healthcare, garbage, education, fire, police, parks; a domain.check id such as alerts.fire selects its domain)")
        dom = CHECK_ALIASES[tok]
        if dom is not None:
            out.add(dom)
    return out or None


def _validate_args(parser, args):
    if not (1 <= args.notifications_limit <= 500):
        parser.error("--notifications-limit must be between 1 and 500")
    if not (math.isfinite(args.http_timeout_s) and args.http_timeout_s > 0):
        parser.error("--http-timeout-s must be > 0")
    for name in ("cash_reserve", "balance_yellow_ratio", "loan_red", "import_yellow", "import_red", "water_yellow", "water_red", "power_alerts_red", "efficiency_yellow", "efficiency_red", "unemployment_yellow", "unemployment_red", "demand_yellow", "vacancy_yellow", "vacancy_red", "flow_yellow", "flow_red", "bottleneck_yellow", "bottleneck_red", "alert_yellow", "alert_red"):
        val = getattr(args, name)
        if not (isinstance(val, (int, float)) and math.isfinite(float(val)) and val >= 0):
            parser.error(f"--{name.replace('_', '-')} must be a finite number >= 0")
    if args.water_yellow > args.water_red:
        parser.error("--water-yellow must not exceed --water-red")
    if args.efficiency_red > args.efficiency_yellow:
        parser.error("--efficiency-red must not exceed --efficiency-yellow")
    if args.unemployment_yellow > args.unemployment_red:
        parser.error("--unemployment-yellow must not exceed --unemployment-red")
    if args.vacancy_yellow > args.vacancy_red:
        parser.error("--vacancy-yellow must not exceed --vacancy-red")
    if args.flow_red > args.flow_yellow:
        parser.error("--flow-red-below must not exceed --flow-yellow-below")
    if args.bottleneck_yellow > args.bottleneck_red:
        parser.error("--bottleneck-yellow must not exceed --bottleneck-red")
    if args.import_yellow > args.import_red:
        parser.error("--import-yellow must not exceed --import-red")


def run_cli(argv=None, *, prog: str = "doctor") -> int:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    _validate_args(parser, args)
    domains = _parse_checks(parser, args.checks)
    try:
        bridge_url = resolve_bridge_url(args.bridge_url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        workdir = Path(args.workdir).expanduser().resolve() if args.workdir else None
        if workdir is None:
            parser.error("--workdir DIR is required (or set CS2_HELPER_WORKDIR); it receives diagnose.json, status.json, events.jsonl and run.log")
    except OSError as exc:
        parser.error(str(exc))
    profile = None
    if args.profile:
        try:
            profile = grow_mod.load_profile(args.profile)
        except ValueError as exc:
            parser.error(f"invalid --profile: {exc}")
    try:
        client = BridgeClient(bridge_url, timeout_s=args.http_timeout_s)
    except ValueError as exc:
        parser.error(str(exc))
    options = DoctorOptions(
        checks=domains, notifications_limit=args.notifications_limit, http_timeout_s=args.http_timeout_s, profile=profile, skip_diagnostics=args.skip_diagnostics,
        cash_reserve=args.cash_reserve, balance_yellow_ratio=args.balance_yellow_ratio, loan_red=args.loan_red, import_yellow=args.import_yellow, import_red=args.import_red,
        water_yellow=args.water_yellow, water_red=args.water_red, power_alerts_red=args.power_alerts_red, efficiency_yellow=args.efficiency_yellow, efficiency_red=args.efficiency_red,
        unemployment_yellow=args.unemployment_yellow, unemployment_red=args.unemployment_red, demand_yellow=args.demand_yellow, vacancy_yellow=args.vacancy_yellow, vacancy_red=args.vacancy_red,
        flow_yellow=args.flow_yellow, flow_red=args.flow_red, bottleneck_yellow=args.bottleneck_yellow, bottleneck_red=args.bottleneck_red, alert_yellow=args.alert_yellow, alert_red=args.alert_red,
        fail_on=args.fail_on, strict_paused=bool(args.strict_paused),
    )
    run_id = new_run_id()
    fsync = not args.no_fsync
    try:
        workdir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        parser.error(f"cannot create --workdir {workdir}: {exc}")
    status = new_status(TOOL, run_id, params=options.summary(), bridge={"url": bridge_url, "mod": None, "mod_version": None})
    status["tool_specific"] = {"phase": "starting", "mode": "read-only", "schema": REPORT_SCHEMA}
    status_path = workdir / "status.json"
    report_path = workdir / "diagnose.json"
    out_path = Path(args.out).expanduser().resolve() if args.out else None
    events = EventLog(workdir, run_id=run_id, tool=TOOL, fsync=fsync, echo=True)
    emit = events.emit
    final_code = EXIT_OK
    exit_reason = None
    try:
        status["state"] = "running"
        status["message"] = "read-only diagnosis running"
        status["updated_at"] = now_iso()
        atomic_write_json(status_path, status, fsync=fsync)
        emit("run.start", bridge_url=bridge_url, checks=args.checks or "all", read_only=True, message=f"run {run_id}: read-only live-save doctor ({prog})")
        try:
            report = diagnose(client, options, run_id=run_id, emit=emit)
        except PreflightError as exc:
            final_code = EXIT_PREFLIGHT
            status["state"] = "failed"
            status["message"] = exc.message
            status["finished_at"] = now_iso()
            status["updated_at"] = status["finished_at"]
            status["tool_specific"]["phase"] = "preflight_failed"
            atomic_write_json(status_path, status, fsync=fsync)
            emit("run.end", state="failed", exit_code=EXIT_PREFLIGHT, message=exc.message)
            print_error(prog, exc.message)
            if args.json:
                print_json(status)
            return EXIT_PREFLIGHT
        # ---- gate decisions ------------------------------------------------------------------
        summary = report["summary"]
        gates = []
        if options.fail_on == "red" and summary["red"] > 0:
            gates.append(("fail_on_red", f"--fail-on red: {summary['red']} red check(s)"))
        if options.fail_on == "yellow" and (summary["red"] > 0 or summary["yellow"] > 0):
            gates.append(("fail_on_yellow", f"--fail-on yellow: {summary['red']} red and {summary['yellow']} yellow check(s)"))
        strict_reasons = strict_paused_reasons(report["snapshot"])
        if options.strict_paused and strict_reasons:
            gates.append(("strict_paused", "--strict-paused: " + "; ".join(strict_reasons)))
        exit_reason = gates[0][0] if gates else None
        report["gate"] = {"fail_on": options.fail_on, "strict_paused": options.strict_paused, "strict_paused_ok": (not strict_reasons) if options.strict_paused else None, "strict_paused_reasons": strict_reasons if options.strict_paused else [], "triggered": bool(gates), "reasons": [{"code": c, "detail": d} for c, d in gates], "exit_code": EXIT_BLOCKED if gates else EXIT_OK}
        report["outputs"] = {"report": str(report_path), "out": str(out_path) if out_path else None}
        report["status_file"] = str(status_path)
        if gates:
            final_code = EXIT_BLOCKED
        status["state"] = "done"
        status["bridge"] = {"url": bridge_url, "mod": report["bridge"].get("mod"), "mod_version": report["bridge"].get("version")}
        status["message"] = f"diagnosis complete: overall={report['overall']} red={summary['red']} yellow={summary['yellow']} green={summary['green']} gray={summary['gray']}" + (f"; diagnostic gate {exit_reason} -> exit {final_code} ({gates[0][1]})" if gates else "")
        status["tool_specific"].update({"phase": "finished", "overall": report["overall"], "summary": summary, "data_truncated": report["data_truncated"], "report": str(report_path), "out": str(out_path) if out_path else None, "exit_reason": exit_reason, "gate": report["gate"], "diagnostics": {k: v.get("status") for k, v in (report.get("diagnostics", {}).get("endpoints") or {}).items()}})
        status["last_result"] = {"overall": report["overall"], "summary": summary, "exit_code": final_code, "exit_reason": exit_reason}
        try:
            atomic_write_json(report_path, report, fsync=fsync)
            if out_path is not None and out_path != report_path:
                atomic_write_json(out_path, report, fsync=fsync)
        except OSError as exc:
            final_code = EXIT_INTERNAL
            status["state"] = "failed"
            status["message"] = f"could not write report: {exc}"
            status["finished_at"] = now_iso()
            status["updated_at"] = status["finished_at"]
            atomic_write_json(status_path, status, fsync=fsync)
            emit("run.end", state="failed", exit_code=EXIT_INTERNAL, message=status["message"])
            print_error(prog, status["message"])
            return EXIT_INTERNAL
        status["finished_at"] = now_iso()
        status["updated_at"] = status["finished_at"]
        atomic_write_json(status_path, status, fsync=fsync)
        emit("run.end", state="done", exit_code=final_code, overall=report["overall"], exit_reason=exit_reason, message=status["message"])
        if args.json:
            print_json(report)
        else:
            color = args.color == "always" or (args.color == "auto" and sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
            print(render_text(report, color=color))
        return final_code
    except KeyboardInterrupt:
        status["state"] = "failed"
        status["message"] = "interrupted (read-only doctor; no game write was in flight)"
        status["finished_at"] = now_iso()
        status["updated_at"] = status["finished_at"]
        try:
            atomic_write_json(status_path, status, fsync=fsync)
        except Exception:
            pass
        return EXIT_INTERNAL
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        detail = f"{type(exc).__name__}: {exc}"
        try:
            emit("internal.error", level="error", error=detail, traceback=traceback.format_exc()[-3000:])
            status["state"] = "failed"
            status["message"] = f"internal error: {detail}"
            status["finished_at"] = now_iso()
            status["updated_at"] = status["finished_at"]
            atomic_write_json(status_path, status, fsync=fsync)
            emit("run.end", state="failed", exit_code=EXIT_INTERNAL, message=status["message"])
        except Exception:
            pass
        print_error(prog, f"internal error: {detail}")
        return EXIT_INTERNAL
    finally:
        events.close()


def main(argv=None) -> int:
    setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
