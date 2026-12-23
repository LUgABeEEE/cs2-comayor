"""Diagnostic-driven growth and health loop for the CS2MCP bridge (``grow``).

**Default is DRY-RUN: nothing is written to the game unless ``--apply`` is given.**
Dry-run still reads the full snapshot, evaluates every safety gate, resolves the profile
and prints/writes the recommendations and the actions it *would* take (``rounds/*.json``,
``status.json``); it never sends a POST.

One round, in order:

1. preflight (``/ping``, ``/state``); optional ``POST /sim/control?speed=N`` only when
   ``--speed`` is an explicit number and ``--apply`` is set (default ``keep`` never touches
   the simulation speed);
2. snapshot (all GET): state, overview, demand, labor, services, budget, notifications,
   service-budgets, popups, loan, tiles list;
3. blocking popup: with ``--apply`` one ``POST /ui/popups/dismiss`` then re-read; still
   blocked -> ``blocked(kind="popup")`` exit 4;
4. safety gates: cash >= reserve (hard), monthly balance >= ``--min-monthly-balance``
   (hard), critical shortage/pollution/disaster alerts <= ``--max-critical-alerts`` (hard),
   monthly import service fees <= ``--max-import-fees`` (soft: utility capacity actions
   may still run, discretionary growth is refused afterwards);
5. recommendations in priority order (utilities -> imports -> services -> zoning ->
   tiles -> checkpoint). Actions actually executed with ``--apply``:
   * utilities / services (``--mode full``): only for logical names a profile resolved to
     an unlocked prefab AND that have candidate sites in the profile; each candidate is
     budget-checked (``money - reserve >= max(--min-build-budget, constructionCost)``);
     pumps/outlets additionally need ``--allow-water-actions`` and a
     ``POST /build/place/shoreline?dryRun=true`` preview whose ``computed.roadAccess`` is
     usable. At most ``--max-placements-per-key`` placement per logical key per round;
   * zoning (``--mode full``): demand / unemployment driven type selection, then only
     *free* cells (``zone == -1 and occupied == 0``) are merged into rectangles that are
     sent with ``overwrite=false``; rejected rectangles are split into quadrants down to
     <= 16 m; consecutive failures trip a circuit breaker;
   * tiles: only unowned tiles orthogonally adjacent to owned ones, nearest to the
     area-weighted owned centroid first, up to ``--tiles-batch``; on insufficient funds or
     permits the batch is halved down to 1; ``moneyAfter < reserve`` pauses at once;
   * checkpoint: every ``--checkpoint-every`` rounds a canonical runsteps ``save`` action
     runs in ``<workdir>/checkpoint/save-<run>/`` (8 s wait + 12 s confirmation polling).
6. between rounds: STOP check, then ``--sleep`` seconds (default 60; irrelevant with the
   default ``--rounds 1``). ``--rounds 8`` is never a default.

Any write whose outcome is unknown (5xx / timeout / reset / malformed 200) stops the run
as ``blocked(kind="outcome_uncertain")`` exit 4 and is never replayed. Every spend is
followed by a fresh ``GET /city/overview``; the budget is re-read after utilities.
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

from . import (
    EXIT_BLOCKED,
    EXIT_CANCELLED,
    EXIT_FAILED,
    EXIT_INTERNAL,
    EXIT_OK,
    EXIT_PREFLIGHT,
    EXIT_RESERVE,
    EXIT_USAGE,
)
from .bridge import (
    BridgeClient,
    BridgeError,
    BridgeUncertain,
    BridgeUnreachable,
    is_insufficient_funds,
    is_insufficient_permits,
    is_no_city,
    is_selection_busy,
    is_tool_busy,
    is_validation_rejected,
)
from .cli import add_bridge_args, lock_held_status, print_error, print_json, resolve_bridge_url, setup_stdio
from .mapscan import _clean, _num, demand_summary
from .runsteps import QueueRunner, RunnerOptions, SchemaError, normalize_steps
from .store import (
    EventLog,
    LockHeld,
    RunLock,
    StopController,
    atomic_write_json,
    new_run_id,
    new_status,
    now_iso,
    read_json,
    resolve_workdir,
    sha256_bytes,
)

TOOL = "grow"
ROUND_SCHEMA = "cs2-helpers/grow-round-v1"
PROFILE_SCHEMA = "cs2-helpers/profile-v1"
DEFAULT_RESERVE = 250000
DEFAULT_ROUNDS = 1
MAX_ROUNDS = 50
DEFAULT_SLEEP_S = 60.0
DEFAULT_CHECKPOINT_EVERY = 3
DEFAULT_DEMAND_THRESHOLD = 30.0
DEFAULT_JOBS_UNEMPLOYMENT = 10.0
DEFAULT_WATER_PEAK_RATIO = 0.80
DEFAULT_TILES_BATCH = 4
DEFAULT_MIN_BUILD_BUDGET = 1500000.0
DEFAULT_BINS_M = 150.0
DEFAULT_MIN_FREE_CELLS = 12
DEFAULT_ZONE_MAX_FIELDS = 10
DEFAULT_ZONE_MAX_OPS = 400
DEFAULT_ZONE_MAX_CONSECUTIVE_FAILS = 20
DEFAULT_MAX_SITE_ATTEMPTS = 3
DEFAULT_MAX_PLACEMENTS_PER_KEY = 1
DEFAULT_BUSY_TIMEOUT_S = 120.0
DEFAULT_BUSY_POLL_S = 2.0
DEFAULT_HTTP_TIMEOUT_S = 30.0
SAVE_CONFIRM_WAIT_S = 8.0
SAVE_CONFIRM_TIMEOUT_S = 12.0
SAVE_CONFIRM_INTERVAL_S = 2.0
CELL_MIN_SIDE_M = 8.0
ZONE_SPLIT_MAX_SIDE_M = 16.0
ZONE_MAX_SPLIT_DEPTH = 4

ZONE_LOGICAL_KEYS = ("res_low", "res_med", "res_high", "mixed", "com_low", "com_high", "office", "office_low", "industry")
SERVICE_LOGICAL_KEYS = ("pump", "outlet", "power", "post", "clinic", "elem", "high", "park", "police", "fire", "garbage")
WATER_LOGICAL = ("pump", "outlet")
JOBS_FALLBACK = ("com_low", "res_med")
NORMAL_FALLBACK = ("res_med", "com_low")

# "Critical" = water / electricity / sewage/power shortages, pollution or contamination,
# epidemics/deathcare failure, bankruptcy. Ordinary service notices such as
# "Mail Not Enough" or "Air Pollution" are NOT critical (they only feed recommendations).
CRITICAL_ALERT_RE = re.compile(
    r"notenough(water|electric|sewage|power)|not enough (water|electric|electricity|sewage|power)|(water|electric|electricity|power|sewage) (shortage|not enough)"
    r"|shortage of (water|electric|electricity|power)|no water|no electricity|no sewage|no power|sewage overflow|overflow|polluted|water pollution|groundwater pollution"
    r"|contaminat|\bsick\b|\bsickness\b|deathcare|hearse|bankrupt|out of (water|electricity|resources)",
    re.I,
)
SKIP_NOTIFICATION_RE = re.compile(r"worker|employee|workforce", re.I)

# (category, regex on notification type, logical service keys) - heuristic, see README limitations.
SERVICE_CATEGORY_RULES = [
    ("water", re.compile(r"water|sewage|pipeline", re.I), ["pump", "outlet"]),
    ("electricity", re.compile(r"electric|power", re.I), ["power"]),
    ("healthcare", re.compile(r"health|hospital|clinic|sickness|deathcare|hearse|ambulance|\bsick\b", re.I), ["clinic"]),
    ("fire", re.compile(r"\bfire", re.I), ["fire"]),
    ("police", re.compile(r"crime|police", re.I), ["police"]),
    ("education", re.compile(r"educat|school|student", re.I), ["elem", "high"]),
    ("garbage", re.compile(r"garbage|waste|landfill", re.I), ["garbage"]),
    ("mail", re.compile(r"\bmail|post(al)?\b|post office|postoffice", re.I), ["post"]),
    ("leisure", re.compile(r"leisure|entertainment|recreation|\bpark(?!ing)", re.I), ["park"]),
    ("traffic", re.compile(r"traffic|road access|dead end|congestion", re.I), []),
]
SERVICE_CATEGORY_KEYS = {cat: keys for cat, _rx, keys in SERVICE_CATEGORY_RULES}
BUDGET_HINTS = {
    "water": ("water", "sewage"),
    "electricity": ("electricity", "power"),
    "healthcare": ("healthcare", "health", "medical", "deathcare", "ambulance"),
    "fire": ("fire",),
    "police": ("police",),
    "education": ("education", "school", "library"),
    "garbage": ("garbage", "waste"),
    "mail": ("post", "mail"),
    "leisure": ("leisure", "park", "recreation", "tourism"),
    "traffic": (),
}
SERVICE_ORDER = ["healthcare", "fire", "police", "education", "garbage", "mail", "leisure", "water", "electricity", "traffic"]


# =========================================================================== exceptions


class GrowStop(Exception):
    """Ends a grow round with a terminal state / exit code."""

    def __init__(self, state: str, exit_code: int, message: str, *, blocked_kind: str | None = None, detail: str | None = None):
        super().__init__(message)
        self.state = state
        self.exit_code = int(exit_code)
        self.message = str(message)
        self.blocked_kind = blocked_kind
        self.detail = detail


class WriteRejected(Exception):
    """Bridge answered 4xx with {"error"}: the write did NOT happen."""

    def __init__(self, err: BridgeError):
        super().__init__(str(err))
        self.err = err
        self.status = err.status
        self.error = err.error


class WriteBusy(Exception):
    def __init__(self, detail: str):
        super().__init__(str(detail))
        self.detail = str(detail)


class WriteUncertain(Exception):
    def __init__(self, message: str, status=None):
        super().__init__(str(message))
        self.status = status


class WriteCancelled(Exception):
    pass


class WriteNoCity(Exception):
    pass


class WriteUnreachable(Exception):
    pass


# =========================================================================== profile


def load_profile(path) -> dict:
    """Load and shape-check a profile JSON. Raises ValueError on any problem."""
    try:
        data = read_json(path, None)
    except ValueError as exc:
        raise ValueError(f"invalid profile JSON: {exc}") from None
    if data is None:
        raise ValueError(f"profile file not found: {path}")
    if not isinstance(data, dict):
        raise ValueError("profile must be a JSON object")
    raw_sections = {
        "zones": data.get("zones", {}), "services": data.get("services", {}), "water": data.get("water", {}),
        "roads": data.get("roads", {}), "sites": data.get("sites", {}),
    }
    for name, value in raw_sections.items():
        if value is None:
            value = {}
        if not isinstance(value, dict):
            raise ValueError(f"profile.{name} must be a JSON object")
        raw_sections[name] = value
    zones, services, water, roads, sites = (raw_sections[k] for k in ("zones", "services", "water", "roads", "sites"))

    def clean_map(m, name):
        out = {}
        for k, v in m.items():
            if v is None or (isinstance(v, str) and not v.strip()):
                continue
            if not isinstance(v, str):
                raise ValueError(f"profile.{name}.{k} must be a string")
            out[str(k).strip()] = v.strip()
        return out

    def clean_sites(lst, name):
        if lst is None:
            return []
        if not isinstance(lst, list):
            raise ValueError(f"profile.{name} must be an array of {{x, z}} objects")
        out = []
        for it in lst:
            if isinstance(it, dict):
                x, z = _num(it.get("x")), _num(it.get("z"))
            elif isinstance(it, (list, tuple)) and len(it) == 2:
                x, z = _num(it[0]), _num(it[1])
            else:
                x = z = None
            if x is None or z is None:
                raise ValueError(f"profile.{name} contains an invalid site (need numeric x and z)")
            out.append({"x": x, "z": z})
        return out

    site_map: dict = {}
    for k, v in sites.items():
        site_map[str(k).strip()] = clean_sites(v, f"sites.{k}")
    pump_sites = clean_sites(water.get("pump_sites"), "water.pump_sites") or site_map.get("pump", [])
    outlet_sites = clean_sites(water.get("outlet_sites"), "water.outlet_sites") or site_map.get("outlet", [])
    site_map["pump"] = pump_sites
    site_map["outlet"] = outlet_sites
    roads_clean = {str(k): v.strip() for k, v in roads.items() if isinstance(v, str) and v.strip()}
    return {
        "schema": data.get("schema") or PROFILE_SCHEMA,
        "zones": clean_map(zones, "zones"),
        "services": clean_map(services, "services"),
        "water": {"pump_sites": pump_sites, "outlet_sites": outlet_sites},
        "sites": site_map,
        "roads": roads_clean,
    }


def resolve_profile(client: BridgeClient, profile: dict | None, *, timeout_s: float | None = None) -> dict:
    """Resolve logical names to real, unlocked prefab names via GET /zones, /prefabs,
    /prefabs/info. Missing or locked names are disabled with a warning; never guessed."""
    warnings: list[dict] = []
    zones_res: dict = {}
    services_res: dict = {}
    if not profile:
        return {"zones": {}, "services": {}, "warnings": [], "sites": {}, "roads": {}}
    zones_wanted = profile.get("zones") or {}
    if zones_wanted:
        body = None
        try:
            body = client.get("/zones", timeout_s=timeout_s)
        except (BridgeError, BridgeUnreachable) as exc:
            warnings.append({"code": "zones_unavailable", "detail": str(exc), "message": "GET /zones failed; no zone type can be resolved from the profile"})
        if isinstance(body, dict):
            catalog = [z for z in (body.get("zones") or []) if isinstance(z, dict) and z.get("name")]
            for key, name in zones_wanted.items():
                match = [z for z in catalog if str(z["name"]).lower() == name.lower()]
                if not match:
                    warnings.append({"code": "profile_zone_missing", "key": key, "name": name, "message": f"profile zone {key!r} -> {name!r} was not found in /zones; disabled"})
                    continue
                z = match[0]
                if z.get("locked") is True:
                    warnings.append({"code": "profile_zone_locked", "key": key, "name": str(z["name"]), "message": f"profile zone {key!r} -> {z['name']!r} is locked; disabled"})
                    continue
                zones_res[key] = {"name": str(z["name"]), "areaType": z.get("areaType"), "office": z.get("office")}
    services_wanted = profile.get("services") or {}
    for key, name in services_wanted.items():
        try:
            body = client.get("/prefabs", {"category": "building", "query": name, "limit": 200}, timeout_s=timeout_s)
        except (BridgeError, BridgeUnreachable) as exc:
            warnings.append({"code": "prefabs_unavailable", "key": key, "name": name, "detail": str(exc), "message": f"GET /prefabs?category=building&query={name} failed; service {key!r} disabled"})
            continue
        prefabs = [p for p in (body.get("prefabs") or []) if isinstance(p, dict) and p.get("name")]
        match = [p for p in prefabs if str(p["name"]).lower() == name.lower()]
        if not match:
            warnings.append({"code": "profile_service_missing", "key": key, "name": name, "message": f"profile service {key!r} -> {name!r} was not found in unlocked building prefabs; disabled"})
            continue
        unlocked = [p for p in match if p.get("locked") is not True]
        if not unlocked:
            warnings.append({"code": "profile_service_locked", "key": key, "name": name, "message": f"profile service {key!r} -> {name!r} is locked; disabled"})
            continue
        canonical = str(unlocked[0]["name"])
        entry = {"name": canonical, "constructionCost": None, "locked": False, "type": unlocked[0].get("type")}
        try:
            info = client.get("/prefabs/info", {"name": canonical}, timeout_s=timeout_s)
        except (BridgeError, BridgeUnreachable) as exc:
            warnings.append({"code": "prefab_info_unavailable", "key": key, "name": canonical, "detail": str(exc), "message": "could not read /prefabs/info; constructionCost unknown"})
            info = None
        if isinstance(info, dict):
            if info.get("locked") is True:
                warnings.append({"code": "profile_service_locked", "key": key, "name": canonical, "message": f"profile service {key!r} -> {canonical!r} reports locked; disabled"})
                continue
            placement = info.get("placement") if isinstance(info.get("placement"), dict) else {}
            entry["constructionCost"] = _num(placement.get("constructionCost"))
            entry["type"] = info.get("type") or entry["type"]
        services_res[key] = entry
    return {"zones": zones_res, "services": services_res, "warnings": warnings, "sites": profile.get("sites", {}), "roads": profile.get("roads", {})}


# =========================================================================== pure decision functions


def choose_zone_types(demand_s: dict | None, unemployment_rate, resolved_zones: dict, *, threshold: float = DEFAULT_DEMAND_THRESHOLD,
                      jobs_unemployment: float = DEFAULT_JOBS_UNEMPLOYMENT) -> list[str]:
    """Demand / unemployment driven logical zone keys (benchmark section 5.7), filtered to
    keys present in ``resolved_zones``. unemployment > jobs_unemployment (strict) = jobs mode."""
    d = demand_s if isinstance(demand_s, dict) else {}
    res = d.get("residential") if isinstance(d.get("residential"), dict) else {}
    low, med, high = _num(res.get("low")), _num(res.get("medium")), _num(res.get("high"))
    com, ind, off = _num(d.get("commercial")), _num(d.get("industrial")), _num(d.get("office"))
    unemp = _num(unemployment_rate)

    def above(v):
        return v is not None and v > threshold

    jobs = unemp is not None and unemp > jobs_unemployment
    types: list[str] = []
    if jobs:
        if above(ind):
            types.append("industry")
        if above(off):
            types.append("office")
        if above(com):
            types += ["com_high", "com_low"]
        if above(high):
            types.append("res_high")
        if above(med):
            types.append("res_med")
        if above(low):
            types.append("mixed")
        if not types:
            types = list(JOBS_FALLBACK)
    else:
        if above(high):
            types.append("res_high")
        if above(med):
            types.append("res_med")
        if above(off):
            types.append("office")
        if above(com):
            types += ["com_high", "com_low"]
        if above(ind):
            types.append("industry")
        if above(low):
            types += ["mixed", "res_low"]
        if not types:
            types = list(NORMAL_FALLBACK)
    usable = resolved_zones if isinstance(resolved_zones, dict) else {}
    out: list[str] = []
    for key in types:
        if key in usable and key not in out:
            out.append(key)
    return out


def water_advice(services: dict | None, *, peak_ratio: float = DEFAULT_WATER_PEAK_RATIO) -> dict:
    """Capacity-utilisation advice. Only ratios from /city/services are used; no flow
    direction or pollution is inferred."""
    svc = services if isinstance(services, dict) else {}
    w = svc.get("water") if isinstance(svc.get("water"), dict) else {}
    fc, fu, sc, su = (_num(w.get("freshCapacity")), _num(w.get("freshConsumption")), _num(w.get("sewageCapacity")), _num(w.get("sewageConsumption")))
    fresh_util = (fu / fc) if (fc is not None and fu is not None and fc > 0) else None
    sew_util = (su / sc) if (sc is not None and su is not None and sc > 0) else None
    recs: list[dict] = []
    warnings: list[dict] = []
    if fc is None or fc <= 0:
        warnings.append({"code": "water_capacity_zero", "message": "fresh water capacity is zero or unknown; check water facilities manually (no automatic build)"})
    elif fresh_util is not None and fresh_util >= peak_ratio - 1e-12:
        recs.append({"action": "add_pump", "service": "water", "logical": "pump", "reason": f"fresh water capacity utilisation {fresh_util * 100:.1f}% >= {peak_ratio * 100:.0f}%", "evidence": {"freshCapacity": fc, "freshConsumption": fu, "utilisation": round(fresh_util, 4)}})
    if sc is None or sc <= 0:
        warnings.append({"code": "sewage_capacity_zero", "message": "sewage capacity is zero or unknown; check water facilities manually (no automatic build)"})
    elif sew_util is not None and sew_util >= peak_ratio - 1e-12:
        recs.append({"action": "add_outlet", "service": "water", "logical": "outlet", "reason": f"sewage capacity utilisation {sew_util * 100:.1f}% >= {peak_ratio * 100:.0f}%", "evidence": {"sewageCapacity": sc, "sewageConsumption": su, "utilisation": round(sew_util, 4)}})
    if fc is not None and fu is not None and fu > fc:
        warnings.append({"code": "shortage_suspected", "service": "water", "message": f"fresh water consumption {fu} exceeds capacity {fc}"})
    if sc is not None and su is not None and su > sc:
        warnings.append({"code": "shortage_suspected", "service": "sewage", "message": f"sewage consumption {su} exceeds capacity {sc}"})
    return {"fresh_util": fresh_util, "sew_util": sew_util, "freshCapacity": fc, "freshConsumption": fu, "sewageCapacity": sc, "sewageConsumption": su, "recommendations": recs, "warnings": warnings}


def budget_breakdown(budget: dict | None) -> dict:
    """Monthly budget with a robust balance: the bridge's ``balance`` field when numeric,
    else totalIncome + totalExpenses (the bridge's GetTotalExpenses is negative in practice
    even though some comments say positive costs). Import service fees are the positive-cost
    ``Import*`` lines, summed as absolute values."""
    b = budget if isinstance(budget, dict) else {}
    income, expenses, balance = _num(b.get("totalIncome")), _num(b.get("totalExpenses")), _num(b.get("balance"))
    if balance is None and income is not None and expenses is not None:
        balance = income + expenses if expenses <= 0 else income - expenses
    exp = b.get("expenses") if isinstance(b.get("expenses"), dict) else {}
    imports: dict = {}
    for k, v in exp.items():
        amt = _num(v)
        if amt is None:
            continue
        if str(k).startswith("Import") and abs(amt) > 0:
            imports[str(k)] = abs(amt)
    return {
        "balance": balance,
        "totalIncome": income,
        "totalExpenses": expenses,
        "totalTaxIncome": _num(b.get("totalTaxIncome")),
        "moneyDelta": _num(b.get("moneyDelta")),
        "imports": imports,
        "import_total": sum(imports.values()),
        "expenses": exp,
        "note": b.get("note"),
    }


def critical_alert_types(counts_by_type: dict | None) -> dict:
    out: dict = {}
    for k, v in (counts_by_type or {}).items():
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 and CRITICAL_ALERT_RE.search(str(k)):
            out[str(k)] = int(v)
    return out


def evaluate_gates(*, overview: dict | None, budget: dict | None, notifications: dict | None, reserve: float,
                   min_balance: float = 0.0, max_import_fees: float = 0.0, max_critical_alerts: int = 0) -> dict:
    """Pure safety-gate evaluation. Hard blocks: reserve, budget, critical alerts. The import
    gate is soft: it refuses discretionary growth (zones, tiles, services) unless capacity
    actions bring import fees back under the threshold first."""
    money = _num((overview or {}).get("money"))
    bb = budget_breakdown(budget)
    balance = bb["balance"]
    counts = (notifications or {}).get("countsByType") if isinstance((notifications or {}).get("countsByType"), dict) else {}
    crit = critical_alert_types(counts)
    crit_total = sum(crit.values())
    cash_ok = money is not None and money >= reserve
    balance_ok = balance is not None and balance >= min_balance
    alerts_ok = crit_total <= max_critical_alerts
    imports_ok = bb["import_total"] <= max_import_fees + 1e-9
    gates = {
        "cash": {"ok": bool(cash_ok), "money": money, "reserve": reserve, "rule": "money >= reserve"},
        "budget": {"ok": bool(balance_ok), "balance": balance, "min_balance": min_balance, "totalIncome": bb["totalIncome"], "totalExpenses": bb["totalExpenses"], "rule": "monthly balance >= min_monthly_balance"},
        "alerts": {"ok": bool(alerts_ok), "critical_total": crit_total, "critical_types": crit, "max_critical_alerts": max_critical_alerts, "rule": "critical shortage/pollution/disaster alerts <= max_critical_alerts"},
        "imports": {"ok": bool(imports_ok), "import_total": bb["import_total"], "imports": bb["imports"], "max_import_fees": max_import_fees, "rule": "monthly import service fees <= max_import_fees"},
    }
    hard = None
    if not cash_ok:
        hard = "reserve"
    elif not balance_ok:
        hard = "budget_deficit" if balance is not None else "budget_unknown"
    elif not alerts_ok:
        hard = "critical_alerts"
    gates["hard_block"] = hard
    gates["discretionary_ok"] = hard is None and imports_ok
    gates["would_pause_reserve"] = not cash_ok
    return gates


def classify_notification_type(ntype: str) -> str | None:
    """Map a bridge notification type name to a service category (heuristic)."""
    text = str(ntype or "")
    if not text or SKIP_NOTIFICATION_RE.search(text):
        return None
    for cat, rx, _keys in SERVICE_CATEGORY_RULES:
        if rx.search(text):
            return cat
    return None


def notification_categories(counts_by_type: dict | None) -> dict:
    cats: dict = {}
    for ntype, count in (counts_by_type or {}).items():
        if not isinstance(count, (int, float)) or isinstance(count, bool) or count <= 0:
            continue
        cat = classify_notification_type(str(ntype))
        if cat is None:
            continue
        entry = cats.setdefault(cat, {"count": 0, "types": {}})
        entry["count"] += int(count)
        entry["types"][str(ntype)] = int(count)
    return cats


def build_recommendations(snapshot: dict, resolved: dict | None, *, alert_threshold: int = 0, peak_ratio: float = DEFAULT_WATER_PEAK_RATIO) -> dict:
    """Prioritised, evidence-carrying recommendations: utilities -> imports -> services.
    Nothing here writes; each rec says whether an automatic guarded action is possible."""
    resolved = resolved or {}
    overview = snapshot.get("overview") or {}
    services = snapshot.get("services") or {}
    budget_b = snapshot.get("budget") or {}
    notifications = snapshot.get("notifications") if isinstance(snapshot.get("notifications"), dict) else {}
    sbudgets = snapshot.get("service_budgets") if isinstance(snapshot.get("service_budgets"), dict) else {}
    sb_list = sbudgets.get("services") if isinstance(sbudgets.get("services"), list) else []
    resolved_services = resolved.get("services") or {}
    sites = resolved.get("sites") or {}
    recs: list[dict] = []

    def auto_info(logical):
        entry = resolved_services.get(logical)
        if not entry:
            return {"capable": False, "reason": "no unlocked prefab resolved from the profile (or no profile)"}
        site_list = sites.get(logical) or []
        if not site_list:
            return {"capable": False, "reason": "no candidate sites in the profile", "prefab": entry["name"]}
        return {"capable": True, "prefab": entry["name"], "constructionCost": entry.get("constructionCost"), "sites": len(site_list), "needs_flag": logical in WATER_LOGICAL}

    wa = water_advice(services, peak_ratio=peak_ratio)
    warnings = list(wa["warnings"])
    priority = 10
    for r in wa["recommendations"]:
        recs.append({"priority": priority, "kind": "utilities", "action": r["action"], "logical": r["logical"], "service": "water", "reason": r["reason"], "evidence": r["evidence"], "auto": auto_info(r["logical"])})
        priority += 1
    elec = services.get("electricity") if isinstance(services.get("electricity"), dict) else {}
    e_prod, e_cons, e_imp = _num(elec.get("production")), _num(elec.get("consumption")), _num(elec.get("import"))
    if (e_imp is not None and e_imp > 0) or (e_prod is not None and e_cons is not None and e_prod < e_cons):
        recs.append({"priority": priority, "kind": "utilities", "action": "add_power", "logical": "power", "service": "electricity", "reason": f"electricity import {e_imp} (production {e_prod} vs consumption {e_cons})", "evidence": {"production": e_prod, "consumption": e_cons, "import": e_imp, "export": _num(elec.get("export"))}, "auto": auto_info("power")})
        priority += 1
    bb = budget_breakdown(budget_b)
    if bb["import_total"] > 0:
        trim = []
        for sb in sb_list:
            if not isinstance(sb, dict):
                continue
            bp, up = _num(sb.get("budgetPercent")), _num(sb.get("estimatedUpkeep"))
            if bp is not None and bp > 100 and up is not None and up > 0:
                trim.append({"service": sb.get("name"), "budgetPercent": bp, "efficiencyPercent": sb.get("efficiencyPercent"), "estimatedUpkeep": up, "savings_if_100_estimate": round(up * (bp - 100) / bp, 1)})
        trim.sort(key=lambda t: -t["savings_if_100_estimate"])
        recs.append({
            "priority": priority, "kind": "imports", "action": "reduce_imports", "logical": None, "service": "budget",
            "reason": f"monthly import service fees total {bb['import_total']} ({', '.join(f'{k}={v}' for k, v in sorted(bb['imports'].items()))}); restore own capacity rather than paying for imported services",
            "evidence": {"imports": bb["imports"], "import_total": bb["import_total"], "budget_trim_suggestions": trim, "note": "savings_if_100_estimate assumes upkeep scales with budgetPercent; budgets are NOT changed automatically because lowering them can cut service efficiency"},
            "auto": {"capable": False, "reason": "no bridge parameter directly caps import fees; grow refuses discretionary spending while imports exceed --max-import-fees"},
        })
        priority += 1
    counts = notifications.get("countsByType") if isinstance(notifications.get("countsByType"), dict) else {}
    cats = notification_categories(counts)
    items = notifications.get("notifications") if isinstance(notifications.get("notifications"), list) else []
    service_priority = 30
    for cat in SERVICE_ORDER:
        info = cats.get(cat)
        if not info or info["count"] < max(1, int(alert_threshold)):
            continue
        keys = SERVICE_CATEGORY_KEYS.get(cat, [])
        budget_view, seen_names = [], set()
        for hint in BUDGET_HINTS.get(cat, ()):
            for sb in sb_list:
                if isinstance(sb, dict) and hint in str(sb.get("name", "")).lower() and sb.get("name") not in seen_names:
                    seen_names.add(sb.get("name"))
                    budget_view.append({"name": sb.get("name"), "budgetPercent": sb.get("budgetPercent"), "efficiencyPercent": sb.get("efficiencyPercent"), "buildings": sb.get("buildings")})
        targets = []
        for n in items:
            if not isinstance(n, dict) or classify_notification_type(str(n.get("type") or "")) != cat:
                continue
            t = n.get("target")
            if isinstance(t, dict) and len(targets) < 5:
                targets.append({"type": n.get("type"), "target": t})
        type_text = ", ".join(f"{k} x{v}" for k, v in sorted(info["types"].items()))
        if keys:
            reason = f"{info['count']} notification(s) in category '{cat}': {type_text}" + (f"; related service budgets: {', '.join(str(b['name']) for b in budget_view[:4])}" if budget_view else "")
            for k in keys:
                recs.append({"priority": service_priority, "kind": "service", "action": "add_service", "logical": k, "service": cat, "reason": reason, "evidence": {"notifications": info, "targets": targets, "service_budgets": budget_view[:4]}, "auto": auto_info(k)})
                service_priority += 1
        else:
            recs.append({"priority": service_priority, "kind": "service", "action": "investigate", "logical": None, "service": cat, "reason": f"{info['count']} '{cat}' notification(s): {type_text} (no building placement mapped; traffic / road access needs manual review)", "evidence": {"notifications": info, "targets": targets}, "auto": {"capable": False, "reason": "advisory only"}})
            service_priority += 1
    return {"recommendations": recs, "warnings": warnings, "water": wa, "categories": cats}


# =========================================================================== tiles, zoning (pure)


def tile_centroid(tiles: list | None) -> tuple[float, float] | None:
    """Area-weighted centroid of owned tile bounds."""
    sx = sz = area = 0.0
    for t in tiles or []:
        if not isinstance(t, dict) or t.get("owned") is not True or not isinstance(t.get("bounds"), dict):
            continue
        b = t["bounds"]
        vals = [_num(b.get(k)) for k in ("minX", "maxX", "minZ", "maxZ")]
        if None in vals:
            continue
        w, h = vals[1] - vals[0], vals[3] - vals[2]
        if w <= 0 or h <= 0:
            continue
        a = w * h
        sx += (vals[0] + vals[1]) / 2.0 * a
        sz += (vals[2] + vals[3]) / 2.0 * a
        area += a
    if area <= 0:
        return None
    return (sx / area, sz / area)


def _overlap_gap(a0: float, a1: float, b0: float, b1: float) -> tuple[float, float]:
    return min(a1, b1) - max(a0, b0), max(a0, b0) - min(a1, b1)


def tile_candidates(tiles: list | None, centroid: tuple[float, float] | None = None, *, overlap_min: float = 10.0, gap_max: float = 1.0) -> list[dict]:
    """Unowned tiles orthogonally adjacent to an owned tile (overlap > ``overlap_min`` on the
    shared edge, gap <= ``gap_max`` in the other axis), nearest to the centroid first."""
    usable = [t for t in (tiles or []) if isinstance(t, dict) and isinstance(t.get("bounds"), dict) and isinstance(t.get("entity"), dict)]
    owned = [t for t in usable if t.get("owned") is True]
    unowned = [t for t in usable if t.get("owned") is False]
    if centroid is None:
        centroid = tile_centroid(usable)
    if centroid is None:
        return []

    def bounds(t):
        b = t["bounds"]
        vals = [_num(b.get(k)) for k in ("minX", "maxX", "minZ", "maxZ")]
        return None if None in vals else vals

    out = []
    for u in unowned:
        ub = bounds(u)
        if ub is None:
            continue
        ux0, ux1, uz0, uz1 = ub
        adjacent = False
        for o in owned:
            ob = bounds(o)
            if ob is None:
                continue
            ox0, ox1, oz0, oz1 = ob
            ovx, gx = _overlap_gap(ux0, ux1, ox0, ox1)
            ovz, gz = _overlap_gap(uz0, uz1, oz0, oz1)
            if (ovx > overlap_min and gz <= gap_max) or (ovz > overlap_min and gx <= gap_max):
                adjacent = True
                break
        if not adjacent:
            continue
        cx, cz = (ux0 + ux1) / 2.0, (uz0 + uz1) / 2.0
        out.append({"entity": {"index": u["entity"].get("index"), "version": u["entity"].get("version")}, "bounds": u["bounds"], "center": {"x": cx, "z": cz}, "distance": round(math.hypot(cx - centroid[0], cz - centroid[1]), 1)})
    out.sort(key=lambda c: (c["distance"], c["entity"]["index"] if isinstance(c["entity"].get("index"), int) else 0))
    return out


def plan_zone_rects(cells: list | None, *, cell_size: float = 8.0, types: list[str] | None, bins_m: float = DEFAULT_BINS_M,
                    min_free_cells: int = DEFAULT_MIN_FREE_CELLS, max_fields: int = DEFAULT_ZONE_MAX_FIELDS,
                    max_ops: int = DEFAULT_ZONE_MAX_OPS, pad: float | None = None) -> dict:
    """Free-cell-only zoning rectangles. A cell is usable only when ``zone == -1 and occupied == 0``.
    Free cells are bucketed by ``(floor(x/bins_m), floor(z/bins_m))``; buckets with at least
    ``min_free_cells`` free cells are taken by free count (desc) up to ``max_fields`` (0 = all);
    within a bucket consecutive x runs are merged per z row and identical runs stacked in z.
    Each rectangle is ``[min_x-pad, max_x+pad] x [min_z-pad, max_z+pad]`` with pad = cell_size/2
    so it covers exactly whole cells. Types rotate per kept bucket."""
    if pad is None:
        pad = float(cell_size) / 2.0
    types = [str(t) for t in (types or [])]
    free: list[tuple[float, float]] = []
    skipped_cells = 0
    for c in cells or []:
        if not isinstance(c, (list, tuple)) or len(c) < 4:
            skipped_cells += 1
            continue
        x, z, zone, occ = c[0], c[1], c[2], c[3]
        if isinstance(x, bool) or isinstance(z, bool) or not isinstance(x, (int, float)) or not isinstance(z, (int, float)):
            skipped_cells += 1
            continue
        if zone == -1 and occ == 0:
            free.append((float(x), float(z)))
    buckets: dict = {}
    for x, z in free:
        key = (int(math.floor(x / bins_m)), int(math.floor(z / bins_m)))
        buckets.setdefault(key, []).append((x, z))
    kept = [(k, v) for k, v in buckets.items() if len(v) >= min_free_cells]
    kept.sort(key=lambda kv: (-len(kv[1]), kv[0][0], kv[0][1]))
    if max_fields and max_fields > 0:
        kept = kept[:max_fields]
    rects: list[dict] = []
    truncated = False
    for k, (key, pts) in enumerate(kept):
        if not types:
            break
        ztype = types[k % len(types)]
        rows: dict = {}
        for x, z in pts:
            rows.setdefault(z, []).append(x)
        merged: list[dict] = []
        for z in sorted(rows):
            xs = sorted(set(rows[z]))
            start = prev = xs[0]
            runs = []
            for x in xs[1:]:
                if x - prev <= cell_size + 1e-6:
                    prev = x
                    continue
                runs.append((start, prev))
                start = prev = x
            runs.append((start, prev))
            for xs_, xe_ in runs:
                target = None
                for m in merged:
                    if abs(m["z1"] + cell_size - z) <= 1e-6 and abs(m["x_start"] - xs_) <= 1e-6 and abs(m["x_end"] - xe_) <= 1e-6:
                        target = m
                        break
                if target is not None:
                    target["z1"] = z
                else:
                    merged.append({"z0": z, "z1": z, "x_start": xs_, "x_end": xe_})
        merged.sort(key=lambda m: (m["z0"], m["x_start"]))
        for m in merged:
            if max_ops is not None and max_ops >= 0 and len(rects) >= max_ops:
                truncated = True
                break
            rect = {
                "bucket": [key[0], key[1]], "bucket_free_cells": len(pts), "zone": ztype,
                "x1": _clean(m["x_start"] - pad), "z1": _clean(m["z0"] - pad), "x2": _clean(m["x_end"] + pad), "z2": _clean(m["z1"] + pad),
                "overwrite": False,
            }
            rect["free_cells_in_rect"] = sum(1 for x, z in pts if rect["x1"] <= x <= rect["x2"] and rect["z1"] <= z <= rect["z2"])
            rects.append(rect)
        if truncated:
            break
    warnings = []
    if truncated:
        warnings.append({"code": "max_ops_reached", "message": f"zone rectangle planner stopped at max_ops={max_ops}; remaining free cells wait for the next pass"})
    return {"rects": rects, "free_cells_total": len(free), "buckets_total": len(buckets), "fields_considered": len(kept), "truncated": truncated, "warnings": warnings, "skipped_cells": skipped_cells}


def zone_rects_to_steps(rects: list[dict]) -> list[dict]:
    """Runsteps-compatible zone.rect steps for a planned rectangle list."""
    return [
        {"id": f"zone-{i:04d}", "action": "zone.rect", "params": {"zone": r["zone"], "x1": r["x1"], "z1": r["z1"], "x2": r["x2"], "z2": r["z2"], "overwrite": False}, "note": f"bucket {r.get('bucket')} free_cells={r.get('free_cells_in_rect')}"}
        for i, r in enumerate(rects)
    ]


# =========================================================================== guarded writes


def poll_tools_idle(client: BridgeClient, timeout_s: float | None = None) -> tuple[bool, str]:
    """Same readiness rule as runsteps: all tools Idle and activeTool not a Bridge tool."""
    try:
        body = client.get("/build/tools/status", timeout_s=timeout_s if timeout_s is not None else client.poll_timeout())
    except (BridgeError, BridgeUnreachable) as exc:
        return False, f"tools status unavailable: {exc}"
    tools = body.get("tools")
    if not isinstance(tools, list) or not tools:
        return False, f"tools status has no tool list (activeTool={body.get('activeTool')!r})"
    busy = []
    for entry in tools:
        if not isinstance(entry, dict):
            return False, "tools status contains a malformed tool entry"
        stage = entry.get("stage")
        if str(stage).lower() != "idle":
            busy.append(f"{entry.get('tool')} stage={stage} stuckSeconds={entry.get('stuckSeconds')}")
    if busy:
        return False, "; ".join(busy)
    active = str(body.get("activeTool") or "")
    if "bridge" in active.lower():
        return False, f"activeTool={active} (a bridge tool is still selected)"
    return True, f"all tools Idle (activeTool={active or 'None'})"


def guarded_post(client: BridgeClient, path: str, params, *, stop: StopController, emit=None, busy_timeout_s: float = DEFAULT_BUSY_TIMEOUT_S,
                 busy_poll_s: float = DEFAULT_BUSY_POLL_S, timeout_s: float | None = None) -> dict:
    """POST with bounded busy-wait/retry. Never retries after an uncertain outcome.
    Raises WriteRejected / WriteBusy / WriteUncertain / WriteCancelled / WriteNoCity / WriteUnreachable."""
    deadline = None
    attempt = 0
    retry_after_idle = False
    last_busy = ""
    while True:
        if stop.requested():
            raise WriteCancelled("stop requested")
        attempt += 1
        try:
            return client.post(path, params, timeout_s=timeout_s)
        except BridgeUncertain as exc:
            raise WriteUncertain(f"POST {path}: {exc}", status=getattr(exc, "status", None)) from exc
        except BridgeUnreachable as exc:
            raise WriteUnreachable(f"POST {path}: {exc}") from exc
        except BridgeError as err:
            if is_no_city(err):
                raise WriteNoCity(err.error) from err
            if is_tool_busy(err) or (err.status == 409 and ("operation is in progress" in err.error.lower() or "selection tool is open" in err.error.lower())):
                last_busy = err.error
                if deadline is None:
                    deadline = time.monotonic() + float(busy_timeout_s)
                    if busy_timeout_s <= 0:
                        raise WriteBusy(err.error) from err
                elif retry_after_idle:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise WriteBusy(last_busy) from err
                    if stop.sleep(min(busy_poll_s, remaining)):
                        raise WriteCancelled("stop requested while waiting for a busy bridge tool")
                if emit:
                    emit("busy.wait", path=path, http_status=err.status, detail=err.error, message=f"bridge tool busy on {path}: {err.error}")
                idle = False
                detail = ""
                while True:
                    idle, detail = poll_tools_idle(client, timeout_s)
                    if idle:
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise WriteBusy(detail or last_busy) from err
                    if stop.sleep(min(busy_poll_s, remaining)):
                        raise WriteCancelled("stop requested while waiting for a busy bridge tool")
                retry_after_idle = True
                continue
            raise WriteRejected(err) from err


# =========================================================================== snapshot


REQUIRED_READS = [
    ("overview", "/city/overview", None),
    ("demand", "/city/demand", None),
    ("labor", "/city/labor", None),
    ("services", "/city/services", None),
    ("budget", "/city/budget", None),
    ("notifications", "/city/notifications", {"limit": 300}),
    ("service_budgets", "/city/service-budgets", None),
]
OPTIONAL_READS = [
    ("popups", "/ui/popups", None),
    ("loan", "/city/loan", None),
    ("tiles_list", "/city/tiles/list", {"owned": "all", "limit": 1000, "features": "false"}),
]


def fetch_snapshot(client: BridgeClient, *, timeout_s: float | None = None, warnings: list | None = None) -> dict:
    """Read-only diagnostic snapshot. Required reads failing -> GrowStop(blocked
    snapshot_failed, exit 4) (or preflight exit 3 when the bridge says no city)."""
    warnings = warnings if warnings is not None else []
    snap: dict = {}
    for key, path, params in REQUIRED_READS:
        try:
            body = client.get(path, params, timeout_s=timeout_s)
        except BridgeError as err:
            if is_no_city(err):
                raise GrowStop("failed", EXIT_PREFLIGHT, f"GET {path}: no city loaded ({err.error})") from err
            raise GrowStop("blocked", EXIT_BLOCKED, f"required snapshot read GET {path} failed: {err}", blocked_kind="snapshot_failed", detail=str(err)) from err
        except BridgeUnreachable as exc:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"GET {path}: {exc}") from exc
        if not isinstance(body, dict):
            raise GrowStop("blocked", EXIT_BLOCKED, f"GET {path} returned a non-object JSON value", blocked_kind="snapshot_failed")
        snap[key] = body
    for key, path, params in OPTIONAL_READS:
        try:
            body = client.get(path, params, timeout_s=timeout_s)
            snap[key] = body if isinstance(body, dict) else None
            if not isinstance(body, dict):
                warnings.append({"code": f"{key}_unavailable", "path": path, "message": f"GET {path} returned a non-object JSON; ignored"})
        except BridgeError as err:
            snap[key] = None
            warnings.append({"code": f"{key}_unavailable", "path": path, "detail": f"{err.status}: {err.error}", "message": f"optional read GET {path} failed; continuing without it"})
        except BridgeUnreachable as exc:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"GET {path}: {exc}") from exc
    return snap


def snapshot_summary(snap: dict) -> dict:
    labor = snap.get("labor") if isinstance(snap.get("labor"), dict) else {}
    notif = snap.get("notifications") if isinstance(snap.get("notifications"), dict) else {}
    counts = notif.get("countsByType") if isinstance(notif.get("countsByType"), dict) else {}
    sb = snap.get("service_budgets") if isinstance(snap.get("service_budgets"), dict) else {}
    tiles = snap.get("tiles_list") if isinstance(snap.get("tiles_list"), dict) else None
    return {
        "overview": snap.get("overview"),
        "labor": {k: labor.get(k) for k in ("employed", "unemploymentRate", "homelessCitizens", "homelessnessRate", "jobs", "ageStructure")},
        "demand": snap.get("demand"),
        "demand_summary": demand_summary(snap.get("demand")),
        "services": snap.get("services"),
        "budget": snap.get("budget"),
        "budget_breakdown": budget_breakdown(snap.get("budget")),
        "notifications": {"total": notif.get("total"), "returned": notif.get("returned"), "countsByType": counts, "categories": notification_categories(counts)},
        "service_budgets": sb.get("services") if isinstance(sb.get("services"), list) else None,
        "popups": snap.get("popups"),
        "loan": snap.get("loan"),
        "tiles": None if tiles is None else {k: tiles.get(k) for k in ("totalTiles", "ownedTiles", "permitsRemaining", "moreMilestonesGrantPermits", "money", "totalMatches", "returned")},
    }


def round_log_line(round_no: int, snap: dict) -> str:
    ov = snap.get("overview") if isinstance(snap.get("overview"), dict) else {}
    labor = snap.get("labor") if isinstance(snap.get("labor"), dict) else {}
    d = demand_summary(snap.get("demand"))
    rs = d.get("residential") or {}
    svc = snap.get("services") if isinstance(snap.get("services"), dict) else {}
    water = svc.get("water") if isinstance(svc.get("water"), dict) else {}
    unemp = _num(labor.get("unemploymentRate"))
    unemp_text = f"{unemp:.1f}" if unemp is not None else "?"
    return (
        f"R{round_no} POP {ov.get('population')} MONEY {ov.get('money')} HAPPY {ov.get('averageHappiness')} UNEMP {unemp_text}% "
        f"DEMAND res(l/m/h)=({rs.get('low')},{rs.get('medium')},{rs.get('high')}) com={d.get('commercial')} ind={d.get('industrial')} off={d.get('office')} "
        f"WATER {water.get('freshConsumption')}/{water.get('freshCapacity')} SEWAGE {water.get('sewageConsumption')}/{water.get('sewageCapacity')}"
    )


def _refresh_money(client: BridgeClient, timeout_s: float | None = None):
    try:
        ov = client.get("/city/overview", timeout_s=timeout_s)
    except (BridgeError, BridgeUnreachable):
        return None
    return _num(ov.get("money")) if isinstance(ov, dict) else None


# =========================================================================== apply-side executors


def _execute_placement(client: BridgeClient, rec: dict, *, resolved: dict, options, stop: StopController, emit, money, phase: str, actions: list) -> tuple[dict, float, bool]:
    """Place one service/utility building for a recommendation. The action record is appended
    to ``actions`` immediately so partial evidence survives a GrowStop raised mid-way."""
    logical = rec.get("logical")
    out: dict = {"phase": phase, "action": rec.get("action"), "logical": logical, "service": rec.get("service"), "prefab": None, "attempts": [], "ok": False, "placed": False}
    actions.append(out)
    entry = (resolved.get("services") or {}).get(logical)
    sites = (resolved.get("sites") or {}).get(logical) or []
    shoreline = logical in WATER_LOGICAL
    if not entry:
        out["skipped"] = True
        out["skip_reason"] = "no prefab resolved from profile"
        return out, money, False
    name = str(entry["name"])
    out["prefab"] = name
    cost = entry.get("constructionCost")
    out["constructionCost"] = cost
    if not sites:
        out["skipped"] = True
        out["skip_reason"] = "no candidate sites in profile"
        return out, money, False
    need = options.min_build_budget if cost is None else max(options.min_build_budget, float(cost))
    endpoint = "/build/place/shoreline" if shoreline else "/build/place"

    def headroom_ok(m):
        return m is not None and (m - options.reserve) >= need and (cost is None or (m - options.reserve) >= float(cost))

    if not options.apply:
        if logical in WATER_LOGICAL and not options.allow_water_actions:
            out["planned"] = False
            out["skipped"] = True
            out["skip_reason"] = "requires --allow-water-actions"
            out["detail"] = f"would preview {name} at ({sites[0]['x']}, {sites[0]['z']}) with POST /build/place/shoreline?dryRun=true and place it only with --allow-water-actions, a usable computed.roadAccess and sufficient budget"
        elif headroom_ok(money):
            out["planned"] = True
            out["site"] = sites[0]
            out["detail"] = f"would place {name} via POST {endpoint} at ({sites[0]['x']}, {sites[0]['z']})" + (" after a shoreline dryRun preview" if shoreline else "") + f" (headroom {money - options.reserve} >= {need})"
        else:
            out["planned"] = False
            out["skipped"] = True
            out["skip_reason"] = "below_min_build_budget"
            out["detail"] = f"headroom {(money - options.reserve) if money is not None else None} < required {need} (money - reserve >= max(min-build-budget, constructionCost))"
        return out, money, False

    if shoreline and not options.allow_water_actions:
        out["skipped"] = True
        out["skip_reason"] = "requires --allow-water-actions"
        return out, money, False
    if not headroom_ok(money):
        out["skipped"] = True
        out["skip_reason"] = "below_min_build_budget"
        out["detail"] = f"headroom {(money - options.reserve) if money is not None else None} < required {need} (money - reserve >= max(min-build-budget, constructionCost))"
        return out, money, False
    for site in sites[: max(1, int(options.max_site_attempts))]:
        if not headroom_ok(money):
            out["attempts"].append({"site": site, "skipped": True, "reason": "below_min_build_budget", "headroom": (money - options.reserve) if money is not None else None, "required": need})
            break
        attempt: dict = {"site": {"x": site["x"], "z": site["z"]}}
        try:
            if shoreline:
                preview = guarded_post(client, "/build/place/shoreline", {"prefab": name, "x": site["x"], "z": site["z"], "dryRun": True}, stop=stop, emit=emit, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, timeout_s=options.http_timeout_s)
                computed = preview.get("computed") if isinstance(preview, dict) else None
                attempt["dry_run"] = {"dryRun": preview.get("dryRun") if isinstance(preview, dict) else None, "roadAccess": computed.get("roadAccess") if isinstance(computed, dict) else None, "position": computed.get("position") if isinstance(computed, dict) else None}
                if not isinstance(preview, dict) or preview.get("dryRun") is not True or not isinstance(computed, dict):
                    attempt.update({"ok": False, "reason": "shoreline dry-run did not return a computed preview"})
                    out["attempts"].append(attempt)
                    continue
                ra = computed.get("roadAccess")
                usable = not (ra is False or ra is None or (isinstance(ra, (str, list, dict)) and len(ra) == 0) or (isinstance(ra, str) and ra.strip().lower() in ("none", "false", "no", "unavailable")))
                if not usable:
                    attempt.update({"ok": False, "reason": f"computed.roadAccess is not usable ({ra!r})"})
                    out["attempts"].append(attempt)
                    continue
            params = {"prefab": name, "x": site["x"], "z": site["z"]}
            resp = guarded_post(client, endpoint, params, stop=stop, emit=emit, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, timeout_s=options.http_timeout_s)
            attempt["response"] = resp
            if not isinstance(resp, dict) or resp.get("placed") is not True:
                raise WriteUncertain(f"POST {endpoint} returned HTTP 200 without placed=true; outcome unknown", status=200)
            attempt["ok"] = True
            out["attempts"].append(attempt)
            out.update({"ok": True, "placed": True, "response": resp, "site": {"x": site["x"], "z": site["z"]}, "detail": f"placed {name} at ({site['x']}, {site['z']})"})
            if emit:
                emit("grow.placed", phase=phase, logical=logical, prefab=name, site={"x": site["x"], "z": site["z"]}, message=f"placed {logical} prefab {name!r} at ({site['x']}, {site['z']})")
            new_money = _refresh_money(client, options.http_timeout_s)
            if new_money is not None:
                money = new_money
                out["money_after"] = money
            return out, money, True
        except WriteRejected as rej:
            attempt.update({"ok": False, "http_status": rej.status, "error": rej.error})
            out["attempts"].append(attempt)
            if is_validation_rejected(rej.err):
                continue  # geometry rejected by the game: try the next candidate site
            out["detail"] = f"rejected: {rej.error}"
            return out, money, False
        except WriteBusy as busy:
            out["attempts"].append({**attempt, "ok": False, "reason": "tool_busy", "detail": busy.detail})
            raise GrowStop("blocked", EXIT_BLOCKED, f"bridge tool busy while placing {name}: {busy.detail}", blocked_kind="tool_busy", detail=busy.detail)
        except WriteUncertain as unc:
            out["attempts"].append({**attempt, "ok": False, "reason": "outcome_uncertain", "detail": str(unc)})
            out["uncertain"] = True
            raise GrowStop("blocked", EXIT_BLOCKED, f"outcome uncertain placing {name} at ({site['x']}, {site['z']}): {unc}; verify with read-only endpoints before resuming", blocked_kind="outcome_uncertain", detail=str(unc))
        except WriteCancelled:
            out["attempts"].append({**attempt, "ok": False, "reason": "cancelled"})
            raise GrowStop("cancelled", EXIT_CANCELLED, f"stop requested while placing {name}", detail="stop_during_place")
        except WriteNoCity as nc:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"bridge reports no city: {nc}")
        except WriteUnreachable as un:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"bridge unreachable during placement: {un}")
    if not out.get("detail"):
        out["detail"] = "no candidate site accepted" if out["attempts"] else "no candidate site tried"
    return out, money, False


def _quadrants(rect: dict) -> list[dict]:
    x1, z1, x2, z2 = rect["x1"], rect["z1"], rect["x2"], rect["z2"]
    x1, z1, x2, z2 = _clean(x1), _clean(z1), _clean(x2), _clean(z2)
    mx, mz = _clean((x1 + x2) / 2.0), _clean((z1 + z2) / 2.0)
    return [
        {"zone": rect["zone"], "x1": x1, "z1": z1, "x2": mx, "z2": mz, "overwrite": False},
        {"zone": rect["zone"], "x1": mx, "z1": z1, "x2": x2, "z2": mz, "overwrite": False},
        {"zone": rect["zone"], "x1": x1, "z1": mz, "x2": mx, "z2": z2, "overwrite": False},
        {"zone": rect["zone"], "x1": mx, "z1": mz, "x2": x2, "z2": z2, "overwrite": False},
    ]


def execute_zone_plan(client: BridgeClient, rects: list[dict], *, stop: StopController, emit, options) -> dict:
    """POST /build/zone?zone=&x1=&z1=&x2=&z2=&overwrite=false for each planned rectangle.
    A validation rejection splits the rectangle into four quadrants while the longer side is
    > 16 m and the halves stay >= 8 m. Consecutive rejected leaves >= limit or a success ratio
    below 0.5 after 20 ops aborts the pass.

    ``options.zone_max_ops`` is a HARD cap on logical POST /build/zone operations for the whole
    call, enforced before every attempt inside the quadrant recursion: once the cap is reached
    no further request is sent. A rectangle whose split was cut short by the cap is recorded
    with ``partial: true`` and the result carries ``truncated: true``. (A transport-level busy
    retry inside one already-counted attempt re-sends that same request within guarded_post and
    is not counted as a new operation.) Raises GrowStop for busy / uncertain / cancel."""
    stats = {"ops": 0, "leaves_ok": 0, "leaves_failed": 0, "split_parents": 0}
    errors: list[dict] = []
    consecutive = 0
    cap = options.zone_max_ops

    def at_cap() -> bool:
        return cap is not None and stats["ops"] >= cap

    def attempt(rect: dict, depth: int):
        """Returns (ok_leaves, failed_leaves, complete). ``complete`` is False when the op cap
        stopped the recursion before every planned attempt of this rectangle was made."""
        nonlocal consecutive
        if at_cap():
            return 0, 0, False
        stats["ops"] += 1
        params = {"zone": rect["zone"], "x1": rect["x1"], "z1": rect["z1"], "x2": rect["x2"], "z2": rect["z2"], "overwrite": False}
        try:
            body = guarded_post(client, "/build/zone", params, stop=stop, emit=emit, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, timeout_s=options.http_timeout_s)
        except WriteCancelled:
            raise GrowStop("cancelled", EXIT_CANCELLED, "stop requested during zoning", detail="stop_during_zone")
        except WriteBusy as busy:
            raise GrowStop("blocked", EXIT_BLOCKED, f"bridge tool busy during zoning: {busy.detail}", blocked_kind="tool_busy", detail=busy.detail)
        except WriteUncertain as unc:
            raise GrowStop("blocked", EXIT_BLOCKED, f"outcome uncertain during POST /build/zone: {unc}; verify /city/zoning/cells before resuming", blocked_kind="outcome_uncertain", detail=str(unc))
        except WriteNoCity as nc:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"bridge reports no city: {nc}")
        except WriteUnreachable as un:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"bridge unreachable during zoning: {un}")
        except WriteRejected as rej:
            consecutive += 1
            side_x, side_z = abs(rect["x2"] - rect["x1"]), abs(rect["z2"] - rect["z1"])
            if is_validation_rejected(rej.err) and depth < ZONE_MAX_SPLIT_DEPTH and max(side_x, side_z) > ZONE_SPLIT_MAX_SIDE_M + 1e-9 and min(side_x, side_z) / 2.0 >= CELL_MIN_SIDE_M - 1e-9:
                stats["split_parents"] += 1
                sub_ok = sub_failed = 0
                complete = True
                for q in _quadrants(rect):
                    if at_cap():
                        complete = False
                        break
                    r_ok, r_failed, r_complete = attempt(q, depth + 1)
                    sub_ok += r_ok
                    sub_failed += r_failed
                    if not r_complete:
                        complete = False
                        break
                return sub_ok, sub_failed, complete
            stats["leaves_failed"] += 1
            errors.append({"zone": rect["zone"], "x1": rect["x1"], "z1": rect["z1"], "x2": rect["x2"], "z2": rect["z2"], "depth": depth, "http_status": rej.status, "error": rej.error})
            return 0, 1, True
        if not isinstance(body, dict) or body.get("zoned") is not True:
            raise GrowStop("blocked", EXIT_BLOCKED, "POST /build/zone returned HTTP 200 without zoned=true; outcome uncertain", blocked_kind="outcome_uncertain", detail="unexpected zone response")
        consecutive = 0
        stats["leaves_ok"] += 1
        return 1, 0, True

    results: list[dict] = []
    ok = failed = partial = 0
    truncated = False
    aborted = None
    for idx, rect in enumerate(rects):
        if at_cap():
            truncated = True
            break
        if stop.requested():
            raise GrowStop("cancelled", EXIT_CANCELLED, "stop requested before next zone rectangle", detail="stop_before_zone")
        r_ok, r_failed, r_complete = attempt(rect, 0)
        results.append({"index": idx, "id": f"zone-{idx:04d}", "zone": rect["zone"], "ok": bool(r_complete and r_failed == 0 and r_ok > 0), "leaves_ok": r_ok, "leaves_failed": r_failed, "partial": not r_complete})
        if r_complete and r_failed == 0 and r_ok > 0:
            ok += 1
        elif not r_complete:
            partial += 1
            truncated = True
        else:
            failed += 1
        if not r_complete:
            break
        if consecutive >= options.zone_max_consecutive_fails:
            aborted = f"consecutive zone failures reached {consecutive} (limit {options.zone_max_consecutive_fails})"
            break
        leaves_total = stats["leaves_ok"] + stats["leaves_failed"]
        if stats["ops"] >= 20 and leaves_total and (stats["leaves_ok"] / leaves_total) < 0.5:
            aborted = f"zone success ratio below 0.5 after {stats['ops']} ops ({stats['leaves_ok']} ok / {stats['leaves_failed']} failed)"
            break
    if emit:
        emit("grow.zones", ok=ok, failed=failed, partial=partial, ops=stats["ops"], truncated=bool(truncated), message=f"zoning: {ok} rectangle(s) ok, {failed} failed, {partial} partial, {stats['ops']} POST /build/zone op(s)" + (f" (stopped at --zone-max-ops {cap})" if truncated and cap is not None and stats["ops"] >= cap else ""))
    return {
        "rects": len(rects), "attempted": len(results), "ok": ok, "failed": failed, "partial": partial, "ops": stats["ops"],
        "split_parents": stats["split_parents"], "leaves_ok": stats["leaves_ok"], "leaves_failed": stats["leaves_failed"],
        "truncated": bool(truncated), "aborted": aborted, "errors": errors[:50], "results": results,
    }

def run_save_step(*, workdir, client: BridgeClient, name: str, stop: StopController, options, suffix: str, emit=None) -> dict:
    """Canonical checkpoint: run a one-step runsteps ``save`` queue in its own sub-workdir and
    return its structured result. Maps non-OK exits to GrowStop."""
    save_dir = Path(workdir) / "checkpoint" / f"save-{suffix}"
    save_dir.mkdir(parents=True, exist_ok=True)
    raw_steps = [{"id": f"save-{suffix}", "action": "save", "params": {"name": name}}]
    steps = normalize_steps(raw_steps)
    info = {"file": f"checkpoint-save-{suffix}.json", "sha256": sha256_bytes(json.dumps(raw_steps).encode("utf-8")), "total": 1}
    run_id = new_run_id()
    ev = EventLog(save_dir, run_id=run_id, tool="runsteps", fsync=options.fsync, echo=False)
    try:
        opts = RunnerOptions(
            reserve=options.reserve, from_index=0, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s,
            http_timeout_s=options.http_timeout_s, fsync=options.fsync, save_confirm_wait_s=options.save_confirm_wait_s,
            save_confirm_timeout_s=options.save_confirm_timeout_s, save_confirm_interval_s=options.save_confirm_interval_s,
        )
        runner = QueueRunner(workdir=save_dir, client=client, steps=steps, queue_info=info, options=opts, events=ev, stop=stop, bridge_url=client.base_url)
        try:
            code = runner.run()
        except Exception as exc:  # noqa: BLE001 - convert to a grow failure with evidence
            return {"exit_code": EXIT_INTERNAL, "state": "failed", "detail": f"internal error: {type(exc).__name__}: {exc}", "message": str(exc), "dir": str(save_dir), "run_id": run_id}
        st = runner.final_status or runner.status
        last = st.get("last_result") if isinstance(st.get("last_result"), dict) else {}
        res = {"exit_code": code, "state": st.get("state"), "detail": last.get("detail"), "message": st.get("message"), "blocked": st.get("blocked"), "run_id": run_id, "dir": str(save_dir)}
        if emit:
            emit("grow.checkpoint", name=name, exit_code=code, detail=res.get("detail"), message=f"checkpoint save '{name}': exit {code} detail={res.get('detail')}")
        if code == EXIT_OK:
            return res
        if code == EXIT_RESERVE:
            raise GrowStop("paused_for_reserve", EXIT_RESERVE, f"checkpoint save paused for reserve: {st.get('message')}", detail="cash_below_reserve")
        if code == EXIT_CANCELLED:
            raise GrowStop("cancelled", EXIT_CANCELLED, f"checkpoint save cancelled: {st.get('message')}", detail="stop_during_save")
        if code == EXIT_BLOCKED:
            blk = st.get("blocked") if isinstance(st.get("blocked"), dict) else {}
            raise GrowStop("blocked", EXIT_BLOCKED, f"checkpoint save blocked ({blk.get('kind')}): {st.get('message')}", blocked_kind=blk.get("kind") or "tool_busy", detail=blk.get("detail"))
        if code == EXIT_PREFLIGHT:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"checkpoint save preflight failed: {st.get('message')}")
        raise GrowStop("failed", EXIT_FAILED, f"checkpoint save failed: {st.get('message')}")
    finally:
        ev.close()


# =========================================================================== options


class GrowOptions:
    def __init__(self, **kw):
        self.rounds = int(kw.get("rounds", DEFAULT_ROUNDS))
        self.reserve = float(kw.get("reserve", DEFAULT_RESERVE))
        self.mode = kw.get("mode", "full")
        self.profile = kw.get("profile")  # dict or None (already loaded)
        self.sleep_s = float(kw.get("sleep_s", DEFAULT_SLEEP_S))
        sp = kw.get("speed")  # None (keep) or a number 1..8
        if sp is not None:
            sp = float(sp)
            sp = int(sp) if sp.is_integer() else sp
        self.speed = sp
        self.checkpoint_every = int(kw.get("checkpoint_every", DEFAULT_CHECKPOINT_EVERY))
        self.demand_threshold = float(kw.get("demand_threshold", DEFAULT_DEMAND_THRESHOLD))
        self.jobs_unemployment = float(kw.get("jobs_unemployment", DEFAULT_JOBS_UNEMPLOYMENT))
        self.water_peak_ratio = float(kw.get("water_peak_ratio", DEFAULT_WATER_PEAK_RATIO))
        self.tiles_batch = int(kw.get("tiles_batch", DEFAULT_TILES_BATCH))
        self.allow_water_actions = bool(kw.get("allow_water_actions", False))
        self.min_build_budget = float(kw.get("min_build_budget", DEFAULT_MIN_BUILD_BUDGET))
        self.bins_m = float(kw.get("bins_m", DEFAULT_BINS_M))
        self.min_free_cells = int(kw.get("min_free_cells", DEFAULT_MIN_FREE_CELLS))
        self.zone_max_fields = int(kw.get("zone_max_fields", DEFAULT_ZONE_MAX_FIELDS))
        self.zone_max_ops = int(kw.get("zone_max_ops", DEFAULT_ZONE_MAX_OPS))
        self.zone_max_consecutive_fails = int(kw.get("zone_max_consecutive_fails", DEFAULT_ZONE_MAX_CONSECUTIVE_FAILS))
        self.max_placements_per_key = int(kw.get("max_placements_per_key", DEFAULT_MAX_PLACEMENTS_PER_KEY))
        self.max_site_attempts = int(kw.get("max_site_attempts", DEFAULT_MAX_SITE_ATTEMPTS))
        self.max_import_fees = float(kw.get("max_import_fees", 0.0))
        self.min_monthly_balance = float(kw.get("min_monthly_balance", 0.0))
        self.max_critical_alerts = int(kw.get("max_critical_alerts", 0))
        self.busy_timeout_s = float(kw.get("busy_timeout_s", DEFAULT_BUSY_TIMEOUT_S))
        self.busy_poll_s = float(kw.get("busy_poll_s", DEFAULT_BUSY_POLL_S))
        self.http_timeout_s = float(kw.get("http_timeout_s", DEFAULT_HTTP_TIMEOUT_S))
        self.save_confirm_wait_s = float(kw.get("save_confirm_wait_s", SAVE_CONFIRM_WAIT_S))
        self.save_confirm_timeout_s = float(kw.get("save_confirm_timeout_s", SAVE_CONFIRM_TIMEOUT_S))
        self.save_confirm_interval_s = float(kw.get("save_confirm_interval_s", SAVE_CONFIRM_INTERVAL_S))
        self.fsync = bool(kw.get("fsync", True))
        self.apply = bool(kw.get("apply", False))
        self.checkpoint_prefix = kw.get("checkpoint_prefix", "grow")

    def summary(self) -> dict:
        return {
            "rounds": self.rounds, "reserve": self.reserve, "mode": self.mode, "sleep_s": self.sleep_s, "speed": self.speed if self.speed is not None else "keep",
            "checkpoint_every": self.checkpoint_every, "demand_threshold": self.demand_threshold, "jobs_unemployment": self.jobs_unemployment,
            "tiles_batch": self.tiles_batch, "allow_water_actions": self.allow_water_actions, "min_build_budget": self.min_build_budget,
            "bins_m": self.bins_m, "min_free_cells": self.min_free_cells, "zone_max_fields": self.zone_max_fields, "zone_max_ops": self.zone_max_ops,
            "max_import_fees": self.max_import_fees, "min_monthly_balance": self.min_monthly_balance, "max_critical_alerts": self.max_critical_alerts,
            "busy_timeout_s": self.busy_timeout_s, "http_timeout_s": self.http_timeout_s, "apply": self.apply, "dry_run": not self.apply, "profile": bool(self.profile),
        }


# =========================================================================== one round


def run_round(*, round_no: int, rounds_total: int, workdir, client: BridgeClient, options: GrowOptions, stop: StopController, emit,
              bridge_url: str, run_id: str, round_file=None, manage_status: bool = False, status: dict | None = None) -> dict:
    """Execute one grow round in-process (used by the grow CLI and by autopilot). Never raises
    for expected stop conditions: returns ``{state, exit_code, message, blocked, round}``."""
    workdir = Path(workdir)
    round_file = Path(round_file) if round_file is not None else workdir / "rounds" / f"round-{round_no:04d}.json"
    started = now_iso()
    actions: list[dict] = []
    record: dict = {
        "schema": ROUND_SCHEMA, "tool": TOOL, "round": round_no, "rounds_total": rounds_total, "run_id": run_id,
        "mode": options.mode, "apply": bool(options.apply), "dry_run": not options.apply,
        "started_at": started, "finished_at": None, "state": "running", "exit_code": None, "message": "", "blocked": None,
        "gates": {}, "snapshot": {}, "line": None, "recommendations": [], "warnings": [], "errors": [], "actions": actions,
        "zones": None, "tiles": None, "checkpoint": None, "profile_resolved": None, "would_stop": None, "would_pause_reserve": False, "popup": None,
    }
    result: dict = {"state": "done", "exit_code": EXIT_OK, "message": "", "blocked": None, "round": record}
    money = None
    emit("grow.round.start", round=round_no, rounds=rounds_total, apply=bool(options.apply), dry_run=not options.apply, message=f"grow round {round_no}/{rounds_total} start ({'apply' if options.apply else 'dry-run'})")
    try:
        # -- 1. preflight --------------------------------------------------------------------------
        try:
            ping = client.ping()
        except (BridgeError, BridgeUnreachable) as exc:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"preflight failed: cannot reach bridge /ping: {exc}")
        if ping.get("ok") is not True or ping.get("mod") != "CS2MCP":
            raise GrowStop("failed", EXIT_PREFLIGHT, f"preflight failed: /ping did not identify a CS2MCP bridge (got {ping!r})")
        try:
            state = client.get("/state", timeout_s=client.poll_timeout())
        except (BridgeError, BridgeUnreachable) as exc:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"preflight failed: GET /state: {exc}")
        if not isinstance(state, dict) or state.get("cityLoaded") is not True or state.get("gameMode") != "Game":
            raise GrowStop("failed", EXIT_PREFLIGHT, f"preflight failed: no city loaded in play mode (gameMode={state.get('gameMode') if isinstance(state, dict) else None!r}, cityLoaded={state.get('cityLoaded') if isinstance(state, dict) else None!r}); load a save first")
        record["bridge"] = {"url": bridge_url, "mod": ping.get("mod"), "version": ping.get("version"), "city": state.get("cityName")}
        if manage_status and status is not None:
            status["bridge"] = {"url": bridge_url, "mod": ping.get("mod"), "mod_version": ping.get("version")}
        emit("preflight", bridge_url=bridge_url, mod=ping.get("mod"), version=ping.get("version"), city=state.get("cityName"), game_mode=state.get("gameMode"), message=f"preflight ok: {ping.get('mod')} {ping.get('version')} city={state.get('cityName')}")

        # -- 2. optional simulation speed ------------------------------------------------------------
        if options.speed is not None:
            if options.apply:
                try:
                    body = guarded_post(client, "/sim/control", {"speed": options.speed}, stop=stop, emit=emit, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, timeout_s=options.http_timeout_s)
                except WriteCancelled:
                    raise GrowStop("cancelled", EXIT_CANCELLED, "stop requested before setting simulation speed", detail="stop_before_speed")
                except WriteRejected as rej:
                    actions.append({"phase": "speed", "action": "sim.control", "ok": False, "http_status": rej.status, "error": rej.error})
                    raise GrowStop("failed", EXIT_FAILED, f"POST /sim/control?speed={options.speed:g} rejected: {rej.error}")
                except WriteBusy as busy:
                    raise GrowStop("blocked", EXIT_BLOCKED, f"bridge tool busy while setting speed: {busy.detail}", blocked_kind="tool_busy", detail=busy.detail)
                except WriteUncertain as unc:
                    raise GrowStop("blocked", EXIT_BLOCKED, f"outcome uncertain while setting simulation speed: {unc}", blocked_kind="outcome_uncertain", detail=str(unc))
                actions.append({"phase": "speed", "action": "sim.control", "path": "/sim/control", "ok": True, "detail": f"speed={options.speed:g}", "response": body})
            else:
                actions.append({"phase": "speed", "action": "sim.control", "path": "/sim/control", "planned": True, "detail": f"would POST /sim/control?speed={options.speed:g} (only with --apply)"})

        # -- 3. snapshot -----------------------------------------------------------------------------
        snap = fetch_snapshot(client, timeout_s=options.http_timeout_s, warnings=record["warnings"])
        record["snapshot"] = snapshot_summary(snap)
        money = _num((snap.get("overview") or {}).get("money"))
        line = round_log_line(round_no, snap)
        record["line"] = line
        emit("grow.snapshot", round=round_no, message=line, money=money)
        if manage_status and status is not None:
            status["cash"] = {"money": money, "reserve": options.reserve, "floor_ok": (money is not None and money >= options.reserve), "checked_at": now_iso()}

        # -- 4. blocking popup -----------------------------------------------------------------------
        sim = state.get("simulation") if isinstance(state.get("simulation"), dict) else {}
        popups = snap.get("popups") if isinstance(snap.get("popups"), dict) else {}
        popup_blocking = sim.get("forcedPause") == "popup" or popups.get("forcedPause") == "popup"
        record["popup"] = {"blocking": bool(popup_blocking), "forcedPause": sim.get("forcedPause") if sim.get("forcedPause") == "popup" else popups.get("forcedPause")}
        if popup_blocking:
            if options.apply:
                try:
                    dismissed = guarded_post(client, "/ui/popups/dismiss", None, stop=stop, emit=emit, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, timeout_s=options.http_timeout_s)
                except WriteCancelled:
                    raise GrowStop("cancelled", EXIT_CANCELLED, "stop requested while dismissing popups", detail="stop_before_popup_dismiss")
                except (WriteRejected, WriteBusy, WriteUncertain, WriteNoCity, WriteUnreachable) as exc:
                    raise GrowStop("blocked", EXIT_BLOCKED, f"POST /ui/popups/dismiss did not complete cleanly: {exc}", blocked_kind="popup", detail=str(exc))
                actions.append({"phase": "popup", "action": "ui.popups.dismiss", "path": "/ui/popups/dismiss", "ok": True, "detail": f"dismissed={dismissed.get('dismissed')}", "response": dismissed})
                try:
                    state2 = client.get("/state", timeout_s=client.poll_timeout())
                    popups2 = client.get("/ui/popups", timeout_s=client.poll_timeout())
                except (BridgeError, BridgeUnreachable) as exc:
                    raise GrowStop("blocked", EXIT_BLOCKED, f"cannot verify popup state after dismiss: {exc}", blocked_kind="popup")
                sim2 = state2.get("simulation") if isinstance(state2.get("simulation"), dict) else {}
                still = sim2.get("forcedPause") == "popup" or (isinstance(popups2, dict) and popups2.get("forcedPause") == "popup")
                record["popup"].update({"dismissed": dismissed.get("dismissed"), "still_blocking": bool(still)})
                if still:
                    raise GrowStop("blocked", EXIT_BLOCKED, "blocking popup is still holding the simulation after one POST /ui/popups/dismiss", blocked_kind="popup", detail="popup still blocking")
            else:
                actions.append({"phase": "popup", "action": "ui.popups.dismiss", "path": "/ui/popups/dismiss", "planned": True, "detail": "would POST /ui/popups/dismiss once, then re-read /state and /ui/popups"})
                record["popup"]["would_dismiss"] = True

        # -- 5. profile resolution -------------------------------------------------------------------
        resolved = resolve_profile(client, options.profile, timeout_s=options.http_timeout_s) if options.profile else {"zones": {}, "services": {}, "warnings": [], "sites": {}, "roads": {}}
        record["profile_resolved"] = {"zones": resolved["zones"], "services": resolved["services"], "sites": {k: len(v) for k, v in (resolved.get("sites") or {}).items()}, "roads": resolved.get("roads") or {}}
        record["warnings"].extend(resolved["warnings"])

        # -- 6. gates ----------------------------------------------------------------------------------
        gates = evaluate_gates(overview=snap.get("overview"), budget=snap.get("budget"), notifications=snap.get("notifications"), reserve=options.reserve, min_balance=options.min_monthly_balance, max_import_fees=options.max_import_fees, max_critical_alerts=options.max_critical_alerts)
        record["gates"] = gates

        # -- 7. recommendations ------------------------------------------------------------------------
        rec_info = build_recommendations(snap, resolved, peak_ratio=options.water_peak_ratio)
        recs = rec_info["recommendations"]
        record["recommendations"] = recs
        record["warnings"].extend(rec_info["warnings"])

        def apply_only_or_stop(state_dry: str, exit_dry: int, msg: str, *, kind: str | None = None, detail: str | None = None, would: str | None = None):
            if options.apply:
                raise GrowStop(state_dry, exit_dry, msg, blocked_kind=kind, detail=detail)
            record["would_stop"] = would
            actions.append({"phase": "gate", "action": "stop", "planned": True, "detail": "would block: " + msg})
            raise GrowStop("done", EXIT_OK, "dry-run: " + msg, detail="dry_run_gate")

        if not gates["cash"]["ok"]:
            msg = f"cash {gates['cash']['money']} is below the reserve {options.reserve} (or money is missing)"
            if options.apply:
                raise GrowStop("paused_for_reserve", EXIT_RESERVE, msg + "; pausing before any action", detail="cash_below_reserve")
            record["would_pause_reserve"] = True
            record["would_stop"] = "reserve"
            actions.append({"phase": "gate", "action": "stop", "planned": True, "detail": f"would pause for reserve: money {gates['cash']['money']} < reserve {options.reserve}"})
            raise GrowStop("done", EXIT_OK, "dry-run: " + msg + "; nothing would be done", detail="dry_run_reserve")
        if gates["hard_block"] == "budget_deficit":
            msg = f"monthly budget balance {gates['budget']['balance']} is below --min-monthly-balance {options.min_monthly_balance} (income {gates['budget']['totalIncome']}, expenses {gates['budget']['totalExpenses']}); refusing growth until the budget is repaired"
            apply_only_or_stop("blocked", EXIT_BLOCKED, msg, kind="budget_deficit", detail=f"balance={gates['budget']['balance']}", would="budget_deficit")
        if gates["hard_block"] == "budget_unknown":
            msg = "monthly budget balance is unknown (balance/totalIncome/totalExpenses missing); refusing growth without a budget diagnosis"
            apply_only_or_stop("blocked", EXIT_BLOCKED, msg, kind="budget_deficit", detail="balance unknown", would="budget_deficit")
        if gates["hard_block"] == "critical_alerts":
            msg = f"{gates['alerts']['critical_total']} critical alert(s) exceed --max-critical-alerts {options.max_critical_alerts}: {gates['alerts']['critical_types']}; refusing growth until they are resolved"
            apply_only_or_stop("blocked", EXIT_BLOCKED, msg, kind="critical_alerts", detail=str(gates["alerts"]["critical_types"]), would="critical_alerts")

        # -- 8. priority actions ------------------------------------------------------------------------
        import_blocked = not gates["imports"]["ok"]
        if options.mode == "full":
            util_recs = [r for r in recs if r["kind"] == "utilities" and r.get("logical")]
            svc_recs = [r for r in recs if r["kind"] == "service"]
            placed_count: dict = {}
            # 8a. utilities first (they are the only actions allowed while the import gate is unhappy)
            for rec in util_recs:
                key = rec["logical"]
                if placed_count.get(key, 0) >= options.max_placements_per_key:
                    continue
                out, money, placed = _execute_placement(client, rec, resolved=resolved, options=options, stop=stop, emit=emit, money=money, phase="utilities", actions=actions)
                if placed:
                    placed_count[key] = placed_count.get(key, 0) + 1
            if options.apply and any(a.get("placed") for a in actions if a.get("phase") == "utilities") and import_blocked:
                # own capacity was added: re-read the budget before deciding to refuse discretionary growth
                try:
                    new_budget = client.get("/city/budget", timeout_s=options.http_timeout_s)
                except (BridgeError, BridgeUnreachable) as exc:
                    raise GrowStop("blocked", EXIT_BLOCKED, f"cannot re-read /city/budget after utility actions: {exc}", blocked_kind="snapshot_failed")
                gates = evaluate_gates(overview={"money": money}, budget=new_budget, notifications=snap.get("notifications"), reserve=options.reserve, min_balance=options.min_monthly_balance, max_import_fees=options.max_import_fees, max_critical_alerts=options.max_critical_alerts)
                record["gates"] = gates
                import_blocked = not gates["imports"]["ok"]
            if import_blocked:
                msg = f"monthly import service fees {gates['imports']['import_total']} exceed --max-import-fees {options.max_import_fees} ({gates['imports']['imports']}); discretionary growth (services, zoning, land purchase) is refused until own capacity covers the demand or the fees are explained"
                if options.apply:
                    raise GrowStop("blocked", EXIT_BLOCKED, msg, blocked_kind="import_fees", detail=str(gates["imports"]["imports"]))
                record["would_stop"] = "import_fees"
                actions.append({"phase": "gate", "action": "stop", "planned": True, "detail": "would block discretionary growth: " + msg})
                raise GrowStop("done", EXIT_OK, "dry-run: " + msg, detail="dry_run_imports")
            # 8b. services (education / healthcare / fire / police / ...) from notifications + profile sites
            if money is not None and money < options.reserve:
                raise GrowStop("paused_for_reserve", EXIT_RESERVE, f"cash {money} dropped below the reserve {options.reserve} after utility actions; pausing", detail="cash_below_reserve")
            for rec in svc_recs:
                if rec.get("action") != "add_service" or not rec.get("logical"):
                    if not options.apply:
                        actions.append({"phase": "services", "action": rec.get("action"), "service": rec.get("service"), "logical": rec.get("logical"), "planned": False, "skipped": True, "skip_reason": "advisory only", "detail": rec.get("reason")})
                    continue
                key = rec["logical"]
                if placed_count.get(key, 0) >= options.max_placements_per_key:
                    continue
                out, money, placed = _execute_placement(client, rec, resolved=resolved, options=options, stop=stop, emit=emit, money=money, phase="services", actions=actions)
                if placed:
                    placed_count[key] = placed_count.get(key, 0) + 1
                if money is not None and money < options.reserve:
                    raise GrowStop("paused_for_reserve", EXIT_RESERVE, f"cash {money} dropped below the reserve {options.reserve} after service actions; pausing", detail="cash_below_reserve")

        # -- 9. zoning (full mode only) ------------------------------------------------------------------
        if options.mode == "full":
            resolved_zones = {k: v["name"] for k, v in (resolved.get("zones") or {}).items()}
            unemp = _num(((snap.get("labor") or {}).get("unemploymentRate")) if isinstance(snap.get("labor"), dict) else None)
            ds = demand_summary(snap.get("demand"))
            zone_keys = choose_zone_types(ds, unemp, resolved_zones, threshold=options.demand_threshold, jobs_unemployment=options.jobs_unemployment)
            if not zone_keys:
                record["warnings"].append({"code": "no_zone_types", "message": "no usable zone type selected (no resolved profile zones, or demand below/above thresholds with fallbacks missing); zoning skipped"})
                record["zones"] = {"planned": False, "reason": "no_zone_types", "logical_types": [], "types": []}
            else:
                names = [resolved_zones[k] for k in zone_keys]
                try:
                    cells_body = client.get("/city/zoning/cells", timeout_s=options.http_timeout_s)
                except (BridgeError, BridgeUnreachable) as exc:
                    raise GrowStop("blocked", EXIT_BLOCKED, f"cannot read /city/zoning/cells for zoning: {exc}", blocked_kind="snapshot_failed")
                cells = cells_body.get("cells") if isinstance(cells_body, dict) and isinstance(cells_body.get("cells"), list) else []
                cell_size = _num(cells_body.get("cellSize"), 8.0) if isinstance(cells_body, dict) else 8.0
                plan = plan_zone_rects(cells, cell_size=cell_size or 8.0, types=names, bins_m=options.bins_m, min_free_cells=options.min_free_cells, max_fields=options.zone_max_fields, max_ops=options.zone_max_ops)
                steps = zone_rects_to_steps(plan["rects"])
                try:
                    normalize_steps(steps)
                except SchemaError as exc:
                    raise GrowStop("failed", EXIT_INTERNAL, f"zone planner produced an invalid step list: {exc}")
                zinfo: dict = {
                    "planned": True, "executed": False, "logical_types": zone_keys, "types": names, "cells_read": len(cells), "cell_size": cell_size,
                    "free_cells_total": plan["free_cells_total"], "buckets_total": plan["buckets_total"], "fields_considered": plan["fields_considered"],
                    "rects_planned": len(plan["rects"]), "rects": plan["rects"], "steps": steps, "truncated_plan": plan["truncated"], "warnings": plan["warnings"],
                }
                record["warnings"].extend(plan["warnings"])
                record["zones"] = zinfo
                if not options.apply:
                    actions.append({"phase": "zones", "action": "zones.plan", "planned": True, "detail": f"would POST /build/zone overwrite=false for {len(plan['rects'])} rectangle(s) over {plan['fields_considered']} field(s); types {names}", "rects": len(plan["rects"]), "fields": plan["fields_considered"]})
                else:
                    zres = execute_zone_plan(client, plan["rects"], stop=stop, emit=emit, options=options)
                    zinfo.update({"executed": True, "attempted": zres["attempted"], "ok": zres["ok"], "failed": zres["failed"], "partial": zres["partial"], "ops": zres["ops"], "split_parents": zres["split_parents"], "leaves_ok": zres["leaves_ok"], "leaves_failed": zres["leaves_failed"], "truncated": zres["truncated"], "aborted": zres["aborted"], "errors": zres["errors"], "results": zres["results"]})
                    actions.append({"phase": "zones", "action": "zones.execute", "ok": zres["failed"] == 0 and not zres.get("aborted"), "detail": f"ok={zres['ok']} failed={zres['failed']} partial={zres['partial']} ops={zres['ops']}", "counts": {k: zres[k] for k in ("rects", "attempted", "ok", "failed", "partial", "ops", "split_parents")}})
                    if zres.get("truncated"):
                        record["warnings"].append({"code": "zone_max_ops_reached", "ops": zres["ops"], "zone_max_ops": options.zone_max_ops, "ok": zres["ok"], "failed": zres["failed"], "partial": zres["partial"], "message": f"zoning stopped at the --zone-max-ops {options.zone_max_ops} cap after {zres['ops']} POST /build/zone op(s): {zres['ok']} rectangle(s) ok, {zres['failed']} failed, {zres['partial']} partially attempted; run another round to continue"})
                    if zres.get("aborted"):
                        raise GrowStop("failed", EXIT_FAILED, f"zoning circuit breaker: {zres['aborted']}", detail=zres["aborted"])
                    if zres["failed"] > 0:
                        raise GrowStop("failed", EXIT_FAILED, f"zoning failed for {zres['failed']} rectangle(s) after quadrant retries ({zres['leaves_failed']} rejected leaf leaf(s))", detail="zone_rects_failed")

        # -- 10. tiles ------------------------------------------------------------------------------------
        tiles_body = snap.get("tiles_list") if isinstance(snap.get("tiles_list"), dict) else None
        tinfo: dict = {"planned": False}
        if not isinstance(tiles_body, dict) or not isinstance(tiles_body.get("tiles"), list):
            tinfo.update({"skipped": True, "reason": "tiles_unavailable"})
            record["warnings"].append({"code": "tiles_unavailable", "message": "tiles list was not available; land purchase skipped this round"})
        else:
            tiles = tiles_body["tiles"]
            centroid = tile_centroid(tiles)
            cands = tile_candidates(tiles, centroid)
            permits_raw = _num(tiles_body.get("permitsRemaining"))
            permits = int(permits_raw) if permits_raw is not None else 0
            batch_n = max(0, min(permits, options.tiles_batch, 50, len(cands)))
            total_matches = _num(tiles_body.get("totalMatches"), len(tiles))
            tinfo.update({"owned_tiles": tiles_body.get("ownedTiles"), "total_matches": total_matches, "returned": len(tiles), "permitsRemaining": permits, "candidates": len(cands), "batch_size": batch_n})
            if centroid is not None:
                tinfo["centroid"] = {"x": round(centroid[0], 1), "z": round(centroid[1], 1)}
            if total_matches is not None and total_matches > len(tiles):
                record["warnings"].append({"code": "tiles_truncated", "totalMatches": total_matches, "returned": len(tiles), "message": "tiles list was truncated at the bridge limit (1000); adjacency is computed on the returned tiles only"})
            if batch_n <= 0:
                tinfo.update({"skipped": True, "reason": "no adjacent unowned tile or no permits"})
            else:
                batch = cands[:batch_n]
                chosen = [f"{c['entity']['index']}:{c['entity']['version']}" for c in batch]
                tinfo["chosen"] = [{"tile": t, "center": c["center"], "distance": c["distance"]} for t, c in zip(chosen, batch)]
                if not options.apply:
                    tinfo["planned"] = True
                    tinfo["would_buy"] = chosen
                    actions.append({"phase": "tiles", "action": "tile.buy", "path": "/city/tiles/buy", "planned": True, "detail": f"would POST /city/tiles/buy?tiles={';'.join(chosen)}", "tiles": chosen})
                else:
                    remaining = list(batch)
                    last_err = None
                    while remaining:
                        param = ";".join(f"{c['entity']['index']}:{c['entity']['version']}" for c in remaining)
                        try:
                            resp = guarded_post(client, "/city/tiles/buy", {"tiles": param}, stop=stop, emit=emit, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, timeout_s=options.http_timeout_s)
                        except WriteRejected as rej:
                            err = rej.err
                            low = err.error.lower()
                            if is_insufficient_funds(err) or is_insufficient_permits(err) or "permit" in low or "not enough money" in low:
                                last_err = err.error
                                actions.append({"phase": "tiles", "action": "tile.buy", "path": "/city/tiles/buy", "ok": False, "recovered": True, "http_status": err.status, "error": err.error, "tiles": param, "requested": len(remaining), "halving": len(remaining) > 1})
                                tinfo.setdefault("halving_retries", []).append({"rejected": err.error, "http_status": err.status, "batch_size": len(remaining)})
                                if len(remaining) <= 1:
                                    break
                                remaining = remaining[: len(remaining) // 2]
                                continue
                            actions.append({"phase": "tiles", "action": "tile.buy", "path": "/city/tiles/buy", "ok": False, "http_status": err.status, "error": err.error})
                            raise GrowStop("failed", EXIT_FAILED, f"tile purchase rejected: {err.error}", detail="tile_buy_rejected")
                        except WriteBusy as busy:
                            raise GrowStop("blocked", EXIT_BLOCKED, f"bridge tool busy during tile purchase: {busy.detail}", blocked_kind="tool_busy", detail=busy.detail)
                        except WriteUncertain as unc:
                            actions.append({"phase": "tiles", "action": "tile.buy", "path": "/city/tiles/buy", "ok": False, "uncertain": True, "error": str(unc), "tiles": param})
                            raise GrowStop("blocked", EXIT_BLOCKED, f"outcome uncertain during tile purchase: {unc}; verify /city/tiles/list before resuming", blocked_kind="outcome_uncertain", detail=str(unc))
                        except WriteCancelled:
                            raise GrowStop("cancelled", EXIT_CANCELLED, "stop requested during tile purchase", detail="stop_during_tile_buy")
                        except WriteNoCity as nc:
                            raise GrowStop("failed", EXIT_PREFLIGHT, f"bridge reports no city: {nc}")
                        except WriteUnreachable as un:
                            raise GrowStop("failed", EXIT_PREFLIGHT, f"bridge unreachable during tile purchase: {un}")
                        purchased = resp.get("purchased")
                        cost = _num(resp.get("cost"))
                        money_after = _num(resp.get("moneyAfter"))
                        act = {"phase": "tiles", "action": "tile.buy", "path": "/city/tiles/buy", "ok": purchased == len(remaining), "http_status": 200, "tiles": param, "requested": len(remaining), "purchased": purchased, "cost": cost, "moneyAfter": money_after, "response": resp}
                        actions.append(act)
                        if purchased != len(remaining):
                            raise GrowStop("failed", EXIT_FAILED, f"tile purchase returned purchased={purchased} for {len(remaining)} requested tile(s)", detail="tile_purchase_mismatch")
                        tinfo.update({"bought": purchased, "cost": cost, "moneyAfter": money_after, "tiles": [f"{c['entity']['index']}:{c['entity']['version']}" for c in remaining], "done": True})
                        if money_after is not None:
                            money = money_after
                        else:
                            fresh = _refresh_money(client, options.http_timeout_s)
                            if fresh is not None:
                                money = fresh
                        if money_after is not None and money_after < options.reserve:
                            tinfo["reserve_after_purchase"] = True
                            record["tiles"] = tinfo
                            raise GrowStop("paused_for_reserve", EXIT_RESERVE, f"moneyAfter {money_after} is below the reserve {options.reserve} after buying {purchased} tile(s); pausing", detail="cash_below_reserve_after_tile_buy")
                        record["tiles"] = tinfo
                        break
                    if not tinfo.get("done"):
                        tinfo.update({"skipped": True, "reason": "insufficient_funds_or_permits", "last_error": last_err})
                        record["warnings"].append({"code": "tile_purchase_unaffordable", "detail": last_err, "message": "tile purchase was refused for money/permits even at the smallest batch; skipped"})
        record["tiles"] = tinfo

        # -- 11. checkpoint save ----------------------------------------------------------------------------
        if options.checkpoint_every > 0 and round_no % options.checkpoint_every == 0:
            name = f"{options.checkpoint_prefix}-{run_id}-r{round_no}"
            cp: dict = {"name": name, "planned": False, "done": False}
            if not options.apply:
                cp.update({"planned": True, "detail": "would save"})
                actions.append({"phase": "checkpoint", "action": "save", "path": "/game/save", "planned": True, "detail": f"would POST /game/save?name={name} then poll /game/saves", "name": name})
                record["checkpoint"] = cp
            else:
                record["checkpoint"] = cp
                save_res = run_save_step(workdir=workdir, client=client, name=name, stop=stop, options=options, suffix=f"{run_id}-r{round_no}", emit=emit)
                cp.update(save_res)
                cp["done"] = save_res.get("exit_code") == EXIT_OK
                actions.append({"phase": "checkpoint", "action": "save", "path": "/game/save", "ok": cp["done"], "http_status": 200, "detail": save_res.get("detail"), "name": name})
                if cp["done"] and save_res.get("detail") == "save_unconfirmed":
                    record["warnings"].append({"code": "save_unconfirmed", "message": f"save '{name}' was accepted (saving=true) but did not appear in /game/saves within the confirmation window"})
                    emit("save.unconfirmed", level="warn", name=name, message=f"save '{name}' was accepted but not confirmed by /game/saves")

        ok_actions = sum(1 for a in actions if a.get("ok"))
        planned_actions = sum(1 for a in actions if a.get("planned") and not a.get("skipped"))
        msg = (f"round {round_no}: dry-run plan complete ({planned_actions} planned action(s), {len(recs)} recommendation(s)); nothing was written to the game" if not options.apply else f"round {round_no}: applied ({ok_actions} successful action(s), {len(recs)} recommendation(s))")
        raise GrowStop("done", EXIT_OK, msg, detail="round_complete")
    except GrowStop as gs:
        blocked = {"kind": gs.blocked_kind, "since": now_iso(), "detail": gs.detail or gs.message} if gs.blocked_kind else None
        result.update({"state": gs.state, "exit_code": gs.exit_code, "message": gs.message, "blocked": blocked})
        record.update({"state": gs.state, "message": gs.message, "blocked": blocked, "detail": gs.detail})
        if gs.blocked_kind or gs.state in ("cancelled", "failed", "paused_for_reserve"):
            emit("blocked" if gs.blocked_kind else "grow.stop", level="warn", round=round_no, kind=gs.blocked_kind or gs.state, detail=gs.detail or gs.message, message=gs.message)
    except BridgeUnreachable as exc:
        msg = f"bridge unreachable: {exc}"
        result.update({"state": "failed", "exit_code": EXIT_PREFLIGHT, "message": msg})
        record.update({"state": "failed", "message": msg}); record["errors"].append(msg)
    except Exception as exc:  # noqa: BLE001 - a round must always leave evidence
        msg = f"internal error: {type(exc).__name__}: {exc}"
        result.update({"state": "failed", "exit_code": EXIT_INTERNAL, "message": msg})
        record.update({"state": "failed", "message": msg}); record["errors"].append(msg); record["traceback"] = traceback.format_exc()[-3000:]
    finally:
        record["finished_at"] = now_iso()
        record["exit_code"] = result["exit_code"]
        record["money"] = money
        try:
            atomic_write_json(round_file, record, fsync=options.fsync)
            result["round_file"] = str(round_file)
        except OSError as exc:
            record["errors"].append(f"could not write round file: {exc}")
        emit("grow.round.end", round=round_no, state=record["state"], exit_code=result["exit_code"], dry_run=not options.apply, actions_ok=sum(1 for a in actions if a.get("ok")), actions_planned=sum(1 for a in actions if a.get("planned")), would_stop=record.get("would_stop"), message=f"grow round {round_no} end: {record['state']} (exit {result['exit_code']})")
        result["round"] = record
    return result


# =========================================================================== CLI


def build_parser(prog: str = "grow") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Diagnostic-driven, safety-gated growth loop. DRY-RUN BY DEFAULT: prints/writes a plan and never sends a POST unless --apply is given. Never run --apply against a live game without a backup save and an operator watching.",
    )
    add_bridge_args(parser)
    parser.add_argument("--rounds", type=int, default=DEFAULT_ROUNDS, metavar="N", help=f"Number of grow rounds, 1-{MAX_ROUNDS} (default {DEFAULT_ROUNDS}; long runs such as 8 are never the default)")
    parser.add_argument("--reserve", type=float, default=float(DEFAULT_RESERVE), metavar="N", help=f"Cash reserve; below it the round pauses (exit 5) (default {DEFAULT_RESERVE})")
    parser.add_argument("--mode", choices=("full", "light"), default="full", help="full = utilities/services/zoning/tiles/checkpoint; light = snapshot, recommendations, tiles, checkpoint only")
    parser.add_argument("--profile", default=None, metavar="FILE", help="Profile JSON mapping logical zone/service names to real prefab names, plus candidate sites (see profiles/example.json). Nothing is placed without it")
    parser.add_argument("--sleep", type=float, default=DEFAULT_SLEEP_S, metavar="S", help=f"Seconds to wait between rounds (default {DEFAULT_SLEEP_S:g}; only relevant with --rounds > 1; STOP interrupts the sleep)")
    parser.add_argument("--speed", default="keep", metavar="keep|N", help="'keep' (default) never touches simulation speed; an explicit number 1-8 sets /sim/control?speed=N at the start of each round (only with --apply)")
    parser.add_argument("--checkpoint-every", type=int, default=DEFAULT_CHECKPOINT_EVERY, metavar="N", help=f"Save every N rounds (0 disables; default {DEFAULT_CHECKPOINT_EVERY})")
    parser.add_argument("--demand-threshold", type=float, default=DEFAULT_DEMAND_THRESHOLD, metavar="N", help=f"buildingDemand (0-255) above which a zone type is selected (default {DEFAULT_DEMAND_THRESHOLD:g})")
    parser.add_argument("--jobs-unemployment", type=float, default=DEFAULT_JOBS_UNEMPLOYMENT, metavar="PCT", help=f"Unemployment rate in percent, strictly above which jobs mode is used (default {DEFAULT_JOBS_UNEMPLOYMENT:g})")
    parser.add_argument("--zone-max-fields", type=int, default=DEFAULT_ZONE_MAX_FIELDS, metavar="N", help=f"Max 150 m bins zoned per round, 0-10000; 0 = unlimited (default {DEFAULT_ZONE_MAX_FIELDS})")
    parser.add_argument("--bins-m", type=float, default=DEFAULT_BINS_M, metavar="M", help=f"Free-cell bin size for zoning (default {DEFAULT_BINS_M:g} m)")
    parser.add_argument("--min-free-cells", type=int, default=DEFAULT_MIN_FREE_CELLS, metavar="N", help=f"Min free (zone==-1 and occupied==0) cells for a bin to be zoned (default {DEFAULT_MIN_FREE_CELLS})")
    parser.add_argument("--zone-max-ops", type=int, default=DEFAULT_ZONE_MAX_OPS, metavar="N", help=f"Hard cap on POST /build/zone operations per round, 1-100000, enforced inside quadrant recursion (default {DEFAULT_ZONE_MAX_OPS}); a busy retry of the same request is not counted again")
    parser.add_argument("--zone-max-consecutive-fails", type=int, default=DEFAULT_ZONE_MAX_CONSECUTIVE_FAILS, metavar="N", help=f"Circuit breaker: consecutive rejected zone rectangles (default {DEFAULT_ZONE_MAX_CONSECUTIVE_FAILS})")
    parser.add_argument("--tiles-batch", type=int, default=DEFAULT_TILES_BATCH, metavar="N", help=f"Max tiles bought per round, 1-50 (default {DEFAULT_TILES_BATCH}); halved on insufficient funds/permits")
    parser.add_argument("--allow-water-actions", action="store_true", help="Allow placing pumps/outlets from profile candidate sites (default: recommendations only). Requires --apply to actually place; each candidate is previewed with POST /build/place/shoreline?dryRun=true first")
    parser.add_argument("--min-build-budget", type=float, default=DEFAULT_MIN_BUILD_BUDGET, metavar="N", help=f"Free cash (money - reserve) required before any service/utility building placement (default {DEFAULT_MIN_BUILD_BUDGET:g})")
    parser.add_argument("--max-import-fees", type=float, default=0.0, metavar="N", help="Monthly import service fees above which discretionary growth (services, zoning, tiles) is refused (default 0: any import fee). Utility capacity actions may still run first")
    parser.add_argument("--min-monthly-balance", type=float, default=0.0, metavar="N", help="Hard budget gate: monthly balance must be >= this (default 0)")
    parser.add_argument("--max-critical-alerts", type=int, default=0, metavar="N", help="Hard alert gate: critical shortage/pollution/disaster alerts must be <= this (default 0)")
    parser.add_argument("--max-placements-per-key", type=int, default=DEFAULT_MAX_PLACEMENTS_PER_KEY, metavar="N", help="Max buildings placed per logical service key per round (default 1)")
    parser.add_argument("--max-site-attempts", type=int, default=DEFAULT_MAX_SITE_ATTEMPTS, metavar="N", help="Max candidate sites tried per logical key per round (default 3)")
    parser.add_argument("--busy-timeout-s", type=float, default=DEFAULT_BUSY_TIMEOUT_S, metavar="S", help=f"Max seconds to wait for a busy bridge tool (default {DEFAULT_BUSY_TIMEOUT_S:g}; 0 = do not wait)")
    parser.add_argument("--busy-poll-s", type=float, default=DEFAULT_BUSY_POLL_S, metavar="S", help=f"Poll interval while waiting (default {DEFAULT_BUSY_POLL_S:g})")
    parser.add_argument("--http-timeout-s", type=float, default=DEFAULT_HTTP_TIMEOUT_S, metavar="S", help=f"Socket timeout for writes (default {DEFAULT_HTTP_TIMEOUT_S:g}; keep above the bridge's 10 s)")
    parser.add_argument("--save-confirm-wait-s", type=float, default=SAVE_CONFIRM_WAIT_S, metavar="S", help=f"Wait after POST /game/save before polling /game/saves (default {SAVE_CONFIRM_WAIT_S:g})")
    parser.add_argument("--save-confirm-timeout-s", type=float, default=SAVE_CONFIRM_TIMEOUT_S, metavar="S", help=f"Extra seconds to poll /game/saves (default {SAVE_CONFIRM_TIMEOUT_S:g})")
    parser.add_argument("--save-confirm-interval-s", type=float, default=SAVE_CONFIRM_INTERVAL_S, metavar="S", help=f"Interval between /game/saves polls (default {SAVE_CONFIRM_INTERVAL_S:g})")
    parser.add_argument("--apply", action="store_true", help="ACTUALLY send the guarded write requests. Without it grow is a read-only dry run (the default)")
    parser.add_argument("--dry-run", action="store_true", help="Explicit dry run (already the default; mutually exclusive with --apply)")
    parser.add_argument("--no-fsync", action="store_true", help="Skip fsync when writing status/round files and events (faster, less durable)")
    return parser


def _validate_cli(parser, args: argparse.Namespace) -> float | None:
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are mutually exclusive")
    if not (1 <= args.rounds <= MAX_ROUNDS):
        parser.error(f"--rounds must be between 1 and {MAX_ROUNDS}")
    if not (math.isfinite(args.reserve) and args.reserve >= 0):
        parser.error("--reserve must be a finite number >= 0")
    if not (math.isfinite(args.sleep) and args.sleep >= 0):
        parser.error("--sleep must be >= 0")
    speed = None
    if str(args.speed).strip().lower() != "keep":
        try:
            speed = float(args.speed)
        except ValueError:
            parser.error("--speed must be 'keep' or a number between 1 and 8")
        if not (math.isfinite(speed) and 1.0 <= speed <= 8.0):
            parser.error("--speed must be 'keep' or a number between 1 and 8")
    if not (0 <= args.checkpoint_every <= 1000):
        parser.error("--checkpoint-every must be between 0 and 1000")
    if not (math.isfinite(args.demand_threshold) and args.demand_threshold >= 0):
        parser.error("--demand-threshold must be >= 0")
    if not (math.isfinite(args.jobs_unemployment) and args.jobs_unemployment >= 0):
        parser.error("--jobs-unemployment must be >= 0")
    if not (0 <= args.zone_max_fields <= 10000):
        parser.error("--zone-max-fields must be between 0 and 10000 (0 = unlimited)")
    if not (math.isfinite(args.bins_m) and args.bins_m >= 8):
        parser.error("--bins-m must be >= 8")
    if not (1 <= args.min_free_cells <= 100000):
        parser.error("--min-free-cells must be between 1 and 100000")
    if not (1 <= args.zone_max_ops <= 100000):
        parser.error("--zone-max-ops must be between 1 and 100000")
    if not (1 <= args.zone_max_consecutive_fails <= 10000):
        parser.error("--zone-max-consecutive-fails must be between 1 and 10000")
    if not (1 <= args.tiles_batch <= 50):
        parser.error("--tiles-batch must be between 1 and 50")
    if not (math.isfinite(args.min_build_budget) and args.min_build_budget >= 0):
        parser.error("--min-build-budget must be a finite number >= 0")
    if not (math.isfinite(args.max_import_fees) and args.max_import_fees >= 0):
        parser.error("--max-import-fees must be >= 0")
    if not (math.isfinite(args.min_monthly_balance) and args.min_monthly_balance >= 0):
        parser.error("--min-monthly-balance must be >= 0")
    if args.max_critical_alerts < 0:
        parser.error("--max-critical-alerts must be >= 0")
    if not (1 <= args.max_placements_per_key <= 50):
        parser.error("--max-placements-per-key must be between 1 and 50")
    if not (1 <= args.max_site_attempts <= 50):
        parser.error("--max-site-attempts must be between 1 and 50")
    if not (math.isfinite(args.busy_timeout_s) and args.busy_timeout_s >= 0):
        parser.error("--busy-timeout-s must be >= 0")
    if not (math.isfinite(args.busy_poll_s) and args.busy_poll_s > 0):
        parser.error("--busy-poll-s must be > 0")
    if not (math.isfinite(args.http_timeout_s) and args.http_timeout_s > 0):
        parser.error("--http-timeout-s must be > 0")
    for name in ("save_confirm_wait_s", "save_confirm_timeout_s", "save_confirm_interval_s"):
        val = getattr(args, name)
        if not (math.isfinite(val) and val >= 0):
            parser.error(f"--{name.replace('_', '-')} must be >= 0")
    if args.save_confirm_interval_s <= 0:
        parser.error("--save-confirm-interval-s must be > 0")
    return speed


def options_from_args(args, *, speed, profile, apply_override=None) -> GrowOptions:
    return GrowOptions(
        rounds=args.rounds, reserve=args.reserve, mode=args.mode, profile=profile, sleep_s=args.sleep, speed=speed,
        checkpoint_every=args.checkpoint_every, demand_threshold=args.demand_threshold, jobs_unemployment=args.jobs_unemployment,
        tiles_batch=args.tiles_batch, allow_water_actions=bool(args.allow_water_actions), min_build_budget=args.min_build_budget,
        bins_m=args.bins_m, min_free_cells=args.min_free_cells, zone_max_fields=args.zone_max_fields, zone_max_ops=args.zone_max_ops,
        zone_max_consecutive_fails=args.zone_max_consecutive_fails, max_placements_per_key=args.max_placements_per_key,
        max_site_attempts=args.max_site_attempts, max_import_fees=args.max_import_fees, min_monthly_balance=args.min_monthly_balance,
        max_critical_alerts=args.max_critical_alerts, busy_timeout_s=args.busy_timeout_s, busy_poll_s=args.busy_poll_s,
        http_timeout_s=args.http_timeout_s, save_confirm_wait_s=args.save_confirm_wait_s, save_confirm_timeout_s=args.save_confirm_timeout_s,
        save_confirm_interval_s=args.save_confirm_interval_s, fsync=not getattr(args, "no_fsync", False),
        apply=bool(args.apply) if apply_override is None else bool(apply_override), checkpoint_prefix=getattr(args, "checkpoint_prefix", "grow"),
    )


def format_human(status: dict, workdir) -> str:
    ts = status.get("tool_specific") or {}
    lines = [f"grow {status.get('run_id')}: {status.get('state')} - {status.get('message')}"]
    last = ts.get("last_line")
    if last:
        lines.append("  " + last)
    gates = ts.get("gates") or {}
    if gates:
        lines.append("  gates: " + "  ".join(f"{k}={'ok' if v.get('ok') else 'FAIL'}" for k, v in gates.items() if isinstance(v, dict)))
    recs = ts.get("recommendations") or []
    if recs:
        lines.append(f"  recommendations ({len(recs)}):")
        for r in recs:
            auto = r.get("auto") or {}
            lines.append(f"    [P{r.get('priority')}] {r.get('kind')}/{r.get('action')} {r.get('logical') or ''} - {r.get('reason')}" + ("" if auto.get("capable") else f"  (manual: {auto.get('reason')})"))
    actions = ts.get("last_actions") or []
    if actions:
        lines.append("  actions:")
        for a in actions:
            tag = "PLAN" if a.get("planned") and not a.get("ok") else ("OK" if a.get("ok") else ("SKIP" if a.get("skipped") else ("FAIL" if a.get("ok") is False else "INFO")))
            detail = a.get("detail") or a.get("skip_reason") or ""
            lines.append(f"    [{tag}] {a.get('phase')}/{a.get('action')} {a.get('logical') or ''} {detail}".rstrip())
    if ts.get("would_stop"):
        lines.append(f"  would_stop: {ts.get('would_stop')} (dry-run only; nothing was done)")
    if ts.get("would_pause_reserve"):
        lines.append("  would_pause_reserve: true (dry-run only)")
    ck = ts.get("checkpoint")
    if ck:
        lines.append(f"  checkpoint: {ck.get('name')} planned={bool(ck.get('planned'))} done={bool(ck.get('done'))} detail={ck.get('detail')}")
    warns = ts.get("warnings") or []
    if warns:
        lines.append(f"  warnings ({len(warns)}):")
        for w in warns:
            lines.append(f"    - [{w.get('code')}] {w.get('message')}")
    lines.append(f"  round file: {ts.get('last_round_file')}   status: {Path(workdir) / 'status.json'}")
    return "\n".join(lines)


def run_cli(argv=None, *, prog: str = "grow") -> int:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    speed = _validate_cli(parser, args)
    try:
        bridge_url = resolve_bridge_url(args.bridge_url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        workdir = resolve_workdir(args.workdir, create=True)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    profile = None
    if args.profile:
        try:
            profile = load_profile(args.profile)
        except ValueError as exc:
            parser.error(f"invalid --profile: {exc}")
    try:
        client = BridgeClient(bridge_url, timeout_s=args.http_timeout_s)
    except ValueError as exc:
        parser.error(str(exc))
    options = options_from_args(args, speed=speed, profile=profile)
    run_id = new_run_id()
    lock = RunLock(workdir, tool=TOOL, run_id=run_id)
    try:
        lock.acquire()
    except LockHeld as held:
        print_error(prog, f"workdir {workdir} is locked by pid {held.info.get('pid')} ({held.info.get('tool')}); one writer per workdir")
        if args.json:
            print_json(lock_held_status(TOOL, held.info))
        return EXIT_BLOCKED
    stop = StopController(workdir)
    events = None
    status = new_status(TOOL, run_id, params=options.summary(), bridge={"url": bridge_url, "mod": None, "mod_version": None})
    status["tool_specific"] = {"phase": "starting", "dry_run": not options.apply, "apply": options.apply, "rounds": options.rounds, "grow_rounds_done": 0, "rounds_dir": str(workdir / "rounds")}
    status_path = workdir / "status.json"
    final_code = EXIT_INTERNAL
    try:
        stop.install()
        events = EventLog(workdir, run_id=run_id, tool=TOOL, fsync=options.fsync, echo=True)
        events.emit("lock.acquired", pid=os.getpid(), stale_taken=lock.stale_taken is not None, message=f"lock acquired for {TOOL} in {workdir}")
        if lock.stale_taken is not None:
            events.emit("lock.stale_taken", level="warn", stale_pid=lock.stale_taken.get("pid"), stale_tool=lock.stale_taken.get("tool"), message=f"took over stale lock from pid {lock.stale_taken.get('pid')} ({lock.stale_taken.get('tool')})")
        status["state"] = "running"
        status["message"] = f"starting {options.rounds} round(s) ({'apply' if options.apply else 'dry-run'})"
        status["updated_at"] = now_iso()
        atomic_write_json(status_path, status, fsync=options.fsync)
        events.emit("run.start", rounds=options.rounds, apply=options.apply, dry_run=not options.apply, reserve=options.reserve, mode=options.mode, message=f"run {run_id}: grow {options.rounds} round(s) ({'APPLY' if options.apply else 'DRY-RUN'})")
        final_code = EXIT_OK
        last_round_no = 0
        for rnd in range(1, options.rounds + 1):
            if stop.requested():
                final_code = EXIT_CANCELLED
                status["state"] = "cancelled"
                status["message"] = f"stop requested before round {rnd}"
                events.emit("run.cancel", level="warn", detail="stop_before_round", message=status["message"])
                break
            last_round_no = rnd
            status["tool_specific"].update({"phase": "grow", "current_round": rnd})
            status["message"] = f"round {rnd}/{options.rounds}"
            status["updated_at"] = now_iso()
            atomic_write_json(status_path, status, fsync=options.fsync)
            res = run_round(round_no=rnd, rounds_total=options.rounds, workdir=workdir, client=client, options=options, stop=stop, emit=events.emit, bridge_url=bridge_url, run_id=run_id, manage_status=True, status=status)
            rec = res["round"]
            status["tool_specific"].update({
                "phase": "round_done", "current_round": rnd, "grow_rounds_done": rnd, "last_round_file": res.get("round_file"),
                "last_line": rec.get("line"), "gates": rec.get("gates"), "recommendations": rec.get("recommendations"), "warnings": rec.get("warnings"),
                "last_actions": rec.get("actions"), "would_stop": rec.get("would_stop"), "would_pause_reserve": rec.get("would_pause_reserve"),
                "zones": None if rec.get("zones") is None else {k: rec["zones"].get(k) for k in ("planned", "types", "rects_planned", "ok", "failed", "partial", "ops", "executed", "truncated")},
                "tiles_bought": (rec.get("tiles") or {}).get("bought", 0), "checkpoint": rec.get("checkpoint"), "dry_run": not options.apply,
            })
            status["last_result"] = {"round": rnd, "state": rec.get("state"), "exit_code": res["exit_code"], "message": rec.get("message"), "round_file": res.get("round_file")}
            status["counts"]["complete"] = sum(1 for a in rec.get("actions", []) if a.get("ok")) + sum(1 for a in rec.get("actions", []) if a.get("planned") and not a.get("skipped"))
            status["counts"]["failed"] = sum(1 for a in rec.get("actions", []) if a.get("ok") is False and not a.get("planned") and not a.get("recovered"))
            if res.get("exit_code") != EXIT_OK:
                final_code = res["exit_code"]
                status["state"] = rec.get("state", "failed")
                status["message"] = rec.get("message", "")
                status["blocked"] = rec.get("blocked")
                status["finished_at"] = now_iso()
                status["updated_at"] = status["finished_at"]
                atomic_write_json(status_path, status, fsync=options.fsync)
                break
            status["state"] = "running"
            status["blocked"] = None
            status["message"] = rec.get("message", "")
            status["updated_at"] = now_iso()
            atomic_write_json(status_path, status, fsync=options.fsync)
            if rnd < options.rounds:
                if options.apply and options.sleep_s > 0:
                    status["tool_specific"]["phase"] = "sleep"
                    status["message"] = f"sleeping {options.sleep_s:g}s before round {rnd + 1}"
                    status["updated_at"] = now_iso()
                    atomic_write_json(status_path, status, fsync=options.fsync)
                    if stop.sleep(options.sleep_s):
                        final_code = EXIT_CANCELLED
                        status["state"] = "cancelled"
                        status["message"] = f"stop requested while sleeping before round {rnd + 1}"
                        events.emit("run.cancel", level="warn", detail="stop_during_sleep", message=status["message"])
                        break
                elif not options.apply and options.sleep_s > 0:
                    events.log(f"[grow] dry-run: not sleeping {options.sleep_s:g}s before round {rnd + 1}")
        if final_code == EXIT_OK:
            status["state"] = "done"
            status["blocked"] = None
            status["message"] = f"completed {options.rounds} round(s) ({'apply' if options.apply else 'dry-run'})"
            events.emit("run.end", state="done", exit_code=EXIT_OK, message=status["message"], rounds=options.rounds)
        elif final_code == EXIT_CANCELLED:
            events.emit("run.end", state="cancelled", exit_code=EXIT_CANCELLED, message=status["message"])
        else:
            events.emit("run.end", state=status["state"], exit_code=final_code, message=status["message"])
        status["finished_at"] = now_iso()
        status["updated_at"] = status["finished_at"]
        status["tool_specific"]["phase"] = "finished"
        atomic_write_json(status_path, status, fsync=options.fsync)
        if args.json:
            print_json(status)
        else:
            print(format_human(status, workdir))
        return final_code
    except KeyboardInterrupt:
        final_code = EXIT_CANCELLED
        status["state"] = "cancelled"
        status["message"] = "interrupted (KeyboardInterrupt); any in-flight request had already returned"
        status["finished_at"] = now_iso()
        status["updated_at"] = status["finished_at"]
        try:
            atomic_write_json(status_path, status, fsync=options.fsync)
        except Exception:
            pass
        return final_code
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        detail = f"{type(exc).__name__}: {exc}"
        try:
            if events is not None:
                events.emit("internal.error", level="error", error=detail, traceback=traceback.format_exc()[-3000:])
            status["state"] = "failed"
            status["message"] = f"internal error: {detail}"
            status["finished_at"] = now_iso()
            status["updated_at"] = status["finished_at"]
            atomic_write_json(status_path, status, fsync=options.fsync)
        except Exception:
            pass
        print_error(prog, f"internal error: {detail}")
        return EXIT_INTERNAL
    finally:
        try:
            stop.restore()
        except Exception:
            pass
        if events is not None:
            events.close()
        lock.release()


def main(argv=None) -> int:
    setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
