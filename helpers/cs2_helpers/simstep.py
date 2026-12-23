"""Bounded simulation push via ``POST /sim/run`` with cash-floor protection.

* preflight (GET /ping, /state) -> POST /sim/run?hours=&speed=[&dismissPopups=true]
* poll GET /state until the bridge auto-pauses at targetFrame;
* poll GET /city/overview at most every ``cash_check_interval_s`` (first check right away):
  money < cash floor -> POST /sim/run?cancel=true, wait for paused, state paused_for_reserve,
  exit 5;
* forcedPause == "popup" -> cancel, blocked(kind="popup"), exit 4 (never dismisses popups
  silently; only the explicit --dismiss-popups flag is forwarded to /sim/run);
* timeout -> cancel, wait for paused, blocked(kind="sim_timeout"), exit 4;
* STOP file / SIGINT / SIGTERM / SIGBREAK -> cancel, wait for paused, cancelled, exit 7;
* a 5xx / timeout / malformed 200 on POST /sim/run -> blocked(kind="outcome_uncertain"), exit 4.

The text summary prints population, cash, monthly balance, demand, water/power and alerts.
This module never touches the game directly: everything goes through BridgeClient.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
import traceback

from . import (
    EXIT_BLOCKED,
    EXIT_CANCELLED,
    EXIT_FAILED,
    EXIT_INTERNAL,
    EXIT_OK,
    EXIT_PREFLIGHT,
    EXIT_RESERVE,
)
from .bridge import BridgeClient, BridgeError, BridgeUncertain, BridgeUnreachable, is_no_city
from .cli import add_bridge_args, lock_held_status, print_error, print_json, resolve_bridge_url, setup_stdio
from .store import (
    EventLog,
    LockHeld,
    RunLock,
    StopController,
    new_run_id,
    new_status,
    now_iso,
    resolve_workdir,
)

TOOL = "simstep"

DEFAULT_SPEED = 4.0
DEFAULT_RESERVE = 250000
DEFAULT_POLL_S = 1.0
DEFAULT_TIMEOUT_S = 300.0
DEFAULT_HTTP_TIMEOUT_S = 30.0
CASH_CHECK_INTERVAL_S = 5.0
CANCEL_WAIT_S = 10.0
MIN_HOURS = 0.1
MAX_HOURS = 96.0
MIN_SPEED = 0.5
MAX_SPEED = 8.0


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _fmt(v, digits=0):
    if v is None:
        return "n/a"
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        if digits == 0:
            return str(int(round(v)))
        return f"{v:.{digits}f}"
    return str(v)


class SimStep:
    def __init__(self, *, workdir, client, stop, events, bridge_url, options):
        self.workdir = workdir
        self.client = client
        self.stop = stop
        self.events = events
        self.bridge_url = bridge_url
        self.options = options
        self.run_id = events.run_id
        self.status_path = workdir / "status.json"
        self.params = {
            "hours": options["hours"],
            "speed": options["speed"],
            "reserve": options["reserve"],
            "cash_floor": options["cash_floor"],
            "dismiss_popups": options["dismiss_popups"],
            "poll_s": options["poll_s"],
            "timeout_s": options["timeout_s"],
            "snapshot": options["snapshot"],
        }
        self.status = new_status(TOOL, self.run_id, params=self.params)
        self.status["bridge"]["url"] = bridge_url
        self.counts = self.status["counts"]
        self._stop_emitted = False
        self.final_status = None
        self.warnings = []
        self.summary = None
        self.last_result = None
        self.money_before = None
        self.money_now = None

    # -- helpers --------------------------------------------------------------------------

    def persist(self):
        from .store import atomic_write_json

        self.status["updated_at"] = now_iso()
        atomic_write_json(self.status_path, self.status, fsync=self.options["fsync"])

    def emit(self, event, **fields):
        return self.events.emit(event, **fields)

    def _poll_timeout(self):
        return self.client.poll_timeout()

    def _check_stop(self):
        if self.stop.requested():
            if not self._stop_emitted:
                self._stop_emitted = True
                src = self.stop.source() or "unknown"
                self.emit("stop.requested", source=src, message=f"stop requested via {src}")
            return True
        return False

    def _read_overview(self):
        """Best-effort GET /city/overview -> dict or None (records a warning)."""
        try:
            ov = self.client.get("/city/overview", timeout_s=self._poll_timeout())
        except (BridgeError, BridgeUnreachable) as exc:
            self.warnings.append(f"GET /city/overview failed: {exc}")
            return None
        if not isinstance(ov, dict):
            return None
        money = ov.get("money")
        if _is_num(money):
            self.money_now = money
            self.status["cash"] = {
                "money": money,
                "reserve": self.options["cash_floor"],
                "floor_ok": (money >= self.options["cash_floor"]) if self.options["cash_floor"] > 0 else None,
                "checked_at": now_iso(),
            }
        return ov

    def _cancel(self, why):
        """POST /sim/run?cancel=true and wait (bounded) for /state paused=true."""
        info = {"ok": False, "why": why}
        try:
            resp = self.client.post("/sim/run", {"cancel": True})
            info["response"] = resp
            if resp.get("paused") is True:
                info["ok"] = True
        except (BridgeError, BridgeUncertain, BridgeUnreachable) as exc:
            info["error"] = str(exc)
            self.emit("sim.cancel_failed", level="warn", error=str(exc), message=f"cancel request failed: {exc}")
            return info
        deadline = time.monotonic() + self.options["cancel_wait_s"]
        while True:
            try:
                st = self.client.get("/state", timeout_s=self._poll_timeout())
                sim = st.get("simulation")
                if isinstance(sim, dict) and sim.get("paused") is True:
                    info["ok"] = True
                    info["paused"] = True
                    info["frame"] = sim.get("frameIndex")
                    return info
            except (BridgeError, BridgeUnreachable) as exc:
                info["poll_error"] = str(exc)
            if time.monotonic() >= deadline:
                if not info.get("ok"):
                    info["error"] = info.get("error") or "simulation did not report paused after cancel"
                return info
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))

    # -- summary --------------------------------------------------------------------------

    def _read_summary(self):
        """Read read-only city endpoints and build the summary dict (tolerant of failures)."""
        client = self.client
        pt = self._poll_timeout()
        summary = {
            "population": None,
            "money": None,
            "averageHappiness": None,
            "unemploymentRate": None,
            "demand": None,
            "water": None,
            "electricity": None,
            "budget": None,
            "alerts": None,
        }

        def safe_get(path, params=None):
            try:
                body = client.get(path, params, timeout_s=pt)
                return body if isinstance(body, dict) else None
            except (BridgeError, BridgeUnreachable) as exc:
                self.warnings.append(f"GET {path} failed: {exc}")
                return None

        ov = safe_get("/city/overview")
        if ov:
            summary["population"] = ov.get("population")
            summary["money"] = ov.get("money")
            summary["averageHappiness"] = ov.get("averageHappiness")
            if _is_num(ov.get("money")):
                self.money_now = ov.get("money")
        labor = safe_get("/city/labor")
        if labor:
            summary["unemploymentRate"] = labor.get("unemploymentRate")
        demand = safe_get("/city/demand")
        if demand:
            res = demand.get("residential") if isinstance(demand.get("residential"), dict) else {}
            bd = res.get("buildingDemand") if isinstance(res.get("buildingDemand"), dict) else {}
            summary["demand"] = {
                "residential": {
                    "low": bd.get("lowDensity"),
                    "medium": bd.get("mediumDensity"),
                    "high": bd.get("highDensity"),
                },
                "commercial": (demand.get("commercial") or {}).get("buildingDemand") if isinstance(demand.get("commercial"), dict) else None,
                "industrial": (demand.get("industrial") or {}).get("buildingDemand") if isinstance(demand.get("industrial"), dict) else None,
                "office": (demand.get("office") or {}).get("buildingDemand") if isinstance(demand.get("office"), dict) else None,
            }
        services = safe_get("/city/services")
        if services:
            water = services.get("water") if isinstance(services.get("water"), dict) else {}
            power = services.get("electricity") if isinstance(services.get("electricity"), dict) else {}
            summary["water"] = {
                "freshCapacity": water.get("freshCapacity"),
                "freshConsumption": water.get("freshConsumption"),
                "sewageCapacity": water.get("sewageCapacity"),
                "sewageConsumption": water.get("sewageConsumption"),
            }
            summary["electricity"] = {
                "production": power.get("production"),
                "consumption": power.get("consumption"),
                "fulfilledConsumption": power.get("fulfilledConsumption"),
                "batteryCharge": power.get("batteryCharge"),
            }
        budget = safe_get("/city/budget")
        if budget:
            summary["budget"] = {
                "balance": budget.get("balance"),
                "totalIncome": budget.get("totalIncome"),
                "totalExpenses": budget.get("totalExpenses"),
                "moneyDelta": budget.get("moneyDelta"),
            }
        alerts = safe_get("/city/notifications", {"limit": 200})
        if alerts:
            counts = alerts.get("countsByType") if isinstance(alerts.get("countsByType"), dict) else {}
            top = sorted(((k, v) for k, v in counts.items() if _is_num(v)), key=lambda kv: (-kv[1], str(kv[0])))[:10]
            summary["alerts"] = {
                "total": alerts.get("total"),
                "returned": alerts.get("returned"),
                "countsByType": {k: v for k, v in top},
            }
        self.summary = summary
        return summary

    def format_summary(self, summary) -> str:
        lines = []
        lines.append(
            f"POP {_fmt(summary.get('population'))}  MONEY {_fmt(summary.get('money'))}  HAPPY {_fmt(summary.get('averageHappiness'), 1)}  "
            f"UNEMP {_fmt(summary.get('unemploymentRate'), 1)}%"
        )
        demand = summary.get("demand")
        if isinstance(demand, dict):
            res = demand.get("residential") or {}
            lines.append(
                "DEMAND res(l/m/h)={}/{}/{}  com={}  ind={}  off={}".format(
                    _fmt(res.get("low")), _fmt(res.get("medium")), _fmt(res.get("high")),
                    _fmt(demand.get("commercial")), _fmt(demand.get("industrial")), _fmt(demand.get("office")),
                )
            )
        water = summary.get("water")
        power = summary.get("electricity")
        if isinstance(water, dict) or isinstance(power, dict):
            w = water or {}
            p = power or {}
            lines.append(
                "WATER fresh {}/{}  sewage {}/{}  POWER {}/{}".format(
                    _fmt(w.get("freshConsumption")), _fmt(w.get("freshCapacity")),
                    _fmt(w.get("sewageConsumption")), _fmt(w.get("sewageCapacity")),
                    _fmt(p.get("consumption")), _fmt(p.get("production")),
                )
            )
        budget = summary.get("budget")
        if isinstance(budget, dict):
            lines.append(
                "BUDGET balance {} (income {}, expenses {})".format(
                    _fmt(budget.get("balance")), _fmt(budget.get("totalIncome")), _fmt(budget.get("totalExpenses"))
                )
            )
        alerts = summary.get("alerts")
        if isinstance(alerts, dict):
            counts = alerts.get("countsByType") or {}
            if counts:
                top = ", ".join(f"{k}={_fmt(v)}" for k, v in list(counts.items())[:6])
                lines.append(f"ALERTS total={_fmt(alerts.get('total'))}: {top}")
            else:
                lines.append(f"ALERTS total={_fmt(alerts.get('total'))}")
        return "\n".join(lines)

    # -- run ------------------------------------------------------------------------------

    def _finish(self, state, code, message, *, blocked=None):
        self.status["state"] = state
        self.status["message"] = message
        self.status["blocked"] = blocked
        self.status["finished_at"] = now_iso()
        self.status["last_result"] = self.last_result
        self.status["tool_specific"] = {
            "hours": self.options["hours"],
            "speed": self.options["speed"],
            "reason": self._reason,
            "summary": self.summary,
            "warnings": list(self.warnings),
            "snapshot": bool(self.options["snapshot"]),
        }
        self.persist()
        self.emit("run.end", state=state, exit_code=code, message=message)
        self.final_status = self.status
        return code

    def run(self) -> int:
        # ---- preflight ----------------------------------------------------------------
        try:
            ping = self.client.ping()
        except (BridgeError, BridgeUnreachable) as exc:
            self._reason = "preflight_failed"
            return self._finish("failed", EXIT_PREFLIGHT, f"preflight failed: cannot reach bridge /ping: {exc}")
        if ping.get("ok") is not True or ping.get("mod") != "CS2MCP":
            self._reason = "preflight_failed"
            return self._finish("failed", EXIT_PREFLIGHT, f"preflight failed: /ping did not identify a CS2MCP bridge (got {ping!r})")
        self.status["bridge"] = {"url": self.bridge_url, "mod": ping.get("mod"), "mod_version": ping.get("version")}
        try:
            state = self.client.get("/state", timeout_s=self._poll_timeout())
        except (BridgeError, BridgeUnreachable) as exc:
            self._reason = "preflight_failed"
            return self._finish("failed", EXIT_PREFLIGHT, f"preflight failed: GET /state: {exc}")
        if state.get("cityLoaded") is not True or state.get("gameMode") != "Game":
            self._reason = "preflight_failed"
            return self._finish(
                "failed",
                EXIT_PREFLIGHT,
                f"preflight failed: no city is loaded in play mode (gameMode={state.get('gameMode')!r}, cityLoaded={state.get('cityLoaded')!r})",
            )
        self.emit("preflight", bridge_url=self.bridge_url, mod=ping.get("mod"), version=ping.get("version"), city=state.get("cityName"),
                  message=f"preflight ok: {ping.get('mod')} {ping.get('version')} city={state.get('cityName')}")
        self.status["state"] = "running"
        self.persist()

        opts = self.options
        hours = opts["hours"]
        speed = opts["speed"]
        cash_floor = opts["cash_floor"]
        poll_s = opts["poll_s"]
        timeout_s = opts["timeout_s"]
        self._reason = "unknown"
        ov = self._read_overview()
        if isinstance(ov, dict) and _is_num(ov.get("money")):
            self.money_before = ov.get("money")
            self.money_now = ov.get("money")

        # ---- start the run ------------------------------------------------------------
        run_params = {"hours": hours, "speed": speed}
        if opts["dismiss_popups"]:
            run_params["dismissPopups"] = True
        try:
            body = self.client.post("/sim/run", run_params)
        except BridgeUncertain as exc:
            self._reason = "outcome_uncertain"
            self.counts["unverified"] += 1
            self.last_result = {
                "index": 0, "step_id": "sim", "action": "sim.run", "outcome": "unverified", "http_status": exc.status,
                "money_before": self.money_before, "money_after": None, "detail": "outcome_uncertain", "error": str(exc),
            }
            blocked = {"kind": "outcome_uncertain", "since": now_iso(), "detail": str(exc)}
            self.emit("blocked", level="warn", kind="outcome_uncertain", detail=str(exc), message=str(exc))
            return self._finish(
                "blocked", EXIT_BLOCKED,
                f"POST /sim/run outcome uncertain: {exc}. The simulation may be running; check /state before retrying.",
                blocked=blocked,
            )
        except BridgeError as exc:
            if is_no_city(exc):
                self._reason = "no_city"
                self.last_result = {"index": 0, "step_id": "sim", "action": "sim.run", "outcome": "failed", "http_status": exc.status,
                                    "money_before": self.money_before, "money_after": None, "detail": "no_city", "error": str(exc)}
                self.emit("step.end", index=0, step_id="sim", action="sim.run", outcome="failed", http_status=exc.status, error=str(exc))
                return self._finish("failed", EXIT_PREFLIGHT, f"bridge reports no city: {exc}")
            self._reason = "start_rejected"
            self.last_result = {"index": 0, "step_id": "sim", "action": "sim.run", "outcome": "failed", "http_status": exc.status,
                                "money_before": self.money_before, "money_after": None, "detail": "rejected", "error": str(exc)}
            self.emit("step.end", index=0, step_id="sim", action="sim.run", outcome="failed", http_status=exc.status, error=str(exc))
            return self._finish("failed", EXIT_FAILED, f"POST /sim/run was rejected: {exc}")
        except BridgeUnreachable as exc:
            self._reason = "bridge_unreachable"
            self.last_result = {"index": 0, "step_id": "sim", "action": "sim.run", "outcome": "failed", "http_status": None,
                                "money_before": self.money_before, "money_after": None, "detail": "bridge_unreachable", "error": str(exc)}
            return self._finish("failed", EXIT_PREFLIGHT, f"bridge unreachable before /sim/run could be sent: {exc}")

        target = body.get("targetFrame")
        start = body.get("startFrame")
        if not isinstance(target, int) or isinstance(target, bool) or not isinstance(start, int) or isinstance(start, bool):
            self._reason = "outcome_uncertain"
            self.counts["unverified"] += 1
            self.last_result = {"index": 0, "step_id": "sim", "action": "sim.run", "outcome": "unverified", "http_status": 200,
                                "money_before": self.money_before, "money_after": None, "detail": "unexpected_response",
                                "error": "POST /sim/run returned HTTP 200 without integer startFrame/targetFrame"}
            blocked = {"kind": "outcome_uncertain", "since": now_iso(), "detail": "POST /sim/run returned an unexpected body; the run may be active"}
            self.emit("blocked", level="warn", kind="outcome_uncertain", detail=blocked["detail"])
            return self._finish("blocked", EXIT_BLOCKED, blocked["detail"], blocked=blocked)

        self.status["job"] = {"kind": "sim", "target_frame": target, "start_frame": start, "submitted_at": now_iso(), "polled_at": now_iso()}
        self.persist()
        self.emit("sim.start", start_frame=start, target_frame=target, hours=hours, speed=speed, cash_floor=cash_floor,
                  message=f"sim.run started: frame {start} -> {target} ({hours} in-game hours at speed {speed})")

        t0 = time.monotonic()
        deadline = t0 + timeout_s
        next_cash_check = t0
        last_frame = start
        outcome = None  # (state, code, reason, message, blocked_kind)
        cancel_info = None

        if body.get("forcedPause") == "popup" and not opts["dismiss_popups"]:
            cancel_info = self._cancel("popup")
            outcome = ("blocked", EXIT_BLOCKED, "popup", "a blocking popup holds the simulation at speed 0 (forcedPause=popup); run cancelled", "popup")

        while outcome is None:
            if self._check_stop():
                cancel_info = self._cancel("stop")
                last_frame = cancel_info.get("frame", last_frame)
                outcome = ("cancelled", EXIT_CANCELLED, "stop_requested", "stop requested; simulation cancelled and paused", None)
                break
            now = time.monotonic()
            if now >= deadline:
                cancel_info = self._cancel("timeout")
                last_frame = cancel_info.get("frame", last_frame)
                outcome = ("blocked", EXIT_BLOCKED, "sim_timeout",
                           f"sim.run did not pause at target frame {target} within {timeout_s}s (last frame {last_frame}); cancel sent",
                           "sim_timeout")
                break
            if self.stop.sleep(min(poll_s, max(0.0, deadline - now))):
                continue
            try:
                st = self.client.get("/state", timeout_s=self._poll_timeout())
            except (BridgeError, BridgeUnreachable) as exc:
                self.emit("sim.poll_failed", level="warn", error=str(exc))
                continue
            sim = st.get("simulation")
            if not isinstance(sim, dict):
                cancel_info = self._cancel("no_simulation")
                outcome = ("failed", EXIT_PREFLIGHT, "no_simulation", "simulation state is unavailable (no city loaded or still loading); cancel sent", None)
                break
            frame = sim.get("frameIndex")
            if isinstance(frame, int) and not isinstance(frame, bool):
                last_frame = frame
            paused = sim.get("paused") is True
            forced = sim.get("forcedPause")
            self.status["job"]["polled_at"] = now_iso()
            self.status["job"]["frame"] = last_frame
            self.persist()
            if paused and isinstance(frame, int) and not isinstance(frame, bool) and frame >= target:
                outcome = ("done", EXIT_OK, "paused_at_target", f"simulation auto-paused at frame {frame} (target {target})", None)
                break
            if forced == "popup":
                cancel_info = self._cancel("popup")
                last_frame = cancel_info.get("frame", last_frame)
                extra = "" if opts["dismiss_popups"] else " (run again with --dismiss-popups to let the bridge close blocking popups at start)"
                outcome = ("blocked", EXIT_BLOCKED, "popup",
                           f"a blocking popup holds the simulation at speed 0 (frame {last_frame}/{target}); cancel sent{extra}", "popup")
                break
            now = time.monotonic()
            if cash_floor > 0 and now >= next_cash_check:
                next_cash_check = now + opts["cash_check_interval_s"]
                ov = self._read_overview()
                if isinstance(ov, dict) and _is_num(ov.get("money")):
                    money = ov.get("money")
                    if money < cash_floor:
                        cancel_info = self._cancel("cash_floor")
                        last_frame = cancel_info.get("frame", last_frame)
                        outcome = ("paused_for_reserve", EXIT_RESERVE, "cash_floor",
                                   f"cash {money} fell below the cash floor {cash_floor}; simulation cancelled and paused (last frame {last_frame})", None)
                        break

        state, code, reason, message, blocked_kind = outcome
        self._reason = reason
        # ---- post-run state -------------------------------------------------------------
        final_frame = cancel_info.get("frame", last_frame) if isinstance(cancel_info, dict) else last_frame
        if state == "done":
            self.status["job"]["state"] = "done"
            self.status["job"]["end_frame"] = final_frame
        else:
            self.status["job"]["state"] = reason
            self.status["job"]["end_frame"] = final_frame
            if cancel_info is not None:
                self.status["job"]["cancel_ok"] = bool(cancel_info.get("ok"))
                if cancel_info.get("error"):
                    self.status["job"]["cancel_error"] = cancel_info.get("error")
        if state == "done":
            self.emit("sim.end", start_frame=start, target_frame=target, end_frame=final_frame, reason=reason, message=message)
        elif state == "blocked":
            self.emit("sim.end", start_frame=start, target_frame=target, end_frame=final_frame, reason=reason, message=message)
            self.emit("blocked", level="warn", kind=blocked_kind, detail=message, message=message)
        elif state == "paused_for_reserve":
            self.emit("sim.end", start_frame=start, target_frame=target, end_frame=final_frame, reason=reason, message=message)
            self.emit("cash.pause", level="warn", money=self.money_now, cash_floor=cash_floor, detail="cash_floor", message=message)
        elif state == "cancelled":
            self.emit("run.cancel", level="warn", detail="stop_requested", message=message)
        # Refresh money after the run (best effort) and build the summary.
        ov = self._read_overview()
        money_after = self.money_now
        if opts["snapshot"] or state == "done":
            summary = self._read_summary()
        else:
            summary = None
        if isinstance(ov, dict) and _is_num(ov.get("money")):
            money_after = ov.get("money")
            self.money_now = money_after

        outcome_map = {"done": "complete", "blocked": "failed", "paused_for_reserve": "failed", "cancelled": "cancelled", "failed": "failed"}
        if state == "done":
            self.counts["complete"] += 1
        self.last_result = {
            "index": 0,
            "step_id": "sim",
            "action": "sim.run",
            "outcome": outcome_map.get(state, "failed"),
            "http_status": 200,
            "money_before": self.money_before,
            "money_after": money_after,
            "detail": reason,
            "error": message if state not in ("done",) else None,
            "sim": {
                "start_frame": start,
                "target_frame": target,
                "end_frame": final_frame,
                "reason": reason,
                "money_before": self.money_before,
                "money_after": money_after,
                "summary": summary,
            },
        }
        blocked = {"kind": blocked_kind, "since": now_iso(), "detail": message} if state == "blocked" else None
        if state == "paused_for_reserve":
            reserve_info = self.status.get("cash") or {}
            reserve_info["floor_ok"] = False
            self.status["cash"] = reserve_info
        return self._finish(state, code, message, blocked=blocked)


# --------------------------------------------------------------------------- CLI


def build_parser(prog="simstep"):
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Advance the simulation by a bounded number of in-game hours (POST /sim/run), poll /state until paused, and print a city summary.",
    )
    add_bridge_args(parser)
    parser.add_argument("--hours", type=float, required=True, metavar="H", help="In-game hours to advance, 0.1-96")
    parser.add_argument("--speed", type=float, default=DEFAULT_SPEED, metavar="S", help=f"Simulation speed 0.5-8 (default {DEFAULT_SPEED:g})")
    parser.add_argument("--reserve", type=float, default=float(DEFAULT_RESERVE), metavar="N", help=f"Recorded cash reserve (default {DEFAULT_RESERVE})")
    parser.add_argument("--cash-floor", type=float, default=None, metavar="N", help="Abort (cancel + exit 5) when money drops below this; defaults to --reserve; 0 disables")
    parser.add_argument("--dismiss-popups", action="store_true", help="Forward dismissPopups=true to /sim/run so the bridge closes blocking popups at start")
    parser.add_argument("--poll-s", type=float, default=DEFAULT_POLL_S, metavar="S", help=f"/state poll interval (default {DEFAULT_POLL_S:g})")
    parser.add_argument("--timeout-s", type=float, default=DEFAULT_TIMEOUT_S, metavar="S", help=f"Give up and cancel after this many seconds (default {DEFAULT_TIMEOUT_S:g})")
    parser.add_argument("--snapshot", action="store_true", help="Also read the city summary when the run ends early (blocked / reserve / cancelled)")
    parser.add_argument("--http-timeout-s", type=float, default=DEFAULT_HTTP_TIMEOUT_S, metavar="S", help=f"Socket timeout for write requests (default {DEFAULT_HTTP_TIMEOUT_S:g})")
    parser.add_argument("--cash-check-interval-s", type=float, default=CASH_CHECK_INTERVAL_S, metavar="S", help=f"Min seconds between /city/overview cash checks (default {CASH_CHECK_INTERVAL_S:g})")
    parser.add_argument("--cancel-wait-s", type=float, default=CANCEL_WAIT_S, metavar="S", help=f"Max seconds to wait for paused=true after a cancel (default {CANCEL_WAIT_S:g})")
    parser.add_argument("--no-fsync", action="store_true", help="Skip fsync when appending events / writing state")
    return parser


def run_cli(argv=None, *, prog="simstep") -> int:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    if not (math.isfinite(args.hours) and MIN_HOURS <= args.hours <= MAX_HOURS):
        parser.error(f"--hours must be within {MIN_HOURS}-{MAX_HOURS}")
    if not (math.isfinite(args.speed) and MIN_SPEED <= args.speed <= MAX_SPEED):
        parser.error(f"--speed must be within {MIN_SPEED}-{MAX_SPEED}")
    if not (math.isfinite(args.reserve) and args.reserve >= 0):
        parser.error("--reserve must be >= 0")
    cash_floor = args.reserve if args.cash_floor is None else args.cash_floor
    if not (math.isfinite(cash_floor) and cash_floor >= 0):
        parser.error("--cash-floor must be >= 0 (0 disables the floor)")
    if not (math.isfinite(args.poll_s) and args.poll_s > 0):
        parser.error("--poll-s must be > 0")
    if not (math.isfinite(args.timeout_s) and args.timeout_s > 0):
        parser.error("--timeout-s must be > 0")
    if not (math.isfinite(args.http_timeout_s) and args.http_timeout_s > 0):
        parser.error("--http-timeout-s must be > 0")
    if not (math.isfinite(args.cash_check_interval_s) and args.cash_check_interval_s > 0):
        parser.error("--cash-check-interval-s must be > 0")
    if not (math.isfinite(args.cancel_wait_s) and args.cancel_wait_s >= 0):
        parser.error("--cancel-wait-s must be >= 0")
    try:
        bridge_url = resolve_bridge_url(args.bridge_url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        workdir = resolve_workdir(args.workdir)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    try:
        client = BridgeClient(bridge_url, timeout_s=args.http_timeout_s)
    except ValueError as exc:
        parser.error(str(exc))

    run_id = new_run_id()
    lock = RunLock(workdir, tool=TOOL, run_id=run_id)
    try:
        lock.acquire()
    except LockHeld as held:
        msg = f"workdir {workdir} is locked by pid {held.info.get('pid')} ({held.info.get('tool')}); one writer per workdir"
        print_error(prog, msg)
        if args.json:
            print_json(lock_held_status(TOOL, held.info))
        return EXIT_BLOCKED

    stop = StopController(workdir)
    events = None
    try:
        stop.install()
        events = EventLog(workdir, run_id=run_id, tool=TOOL, fsync=not args.no_fsync, echo=True)
        events.emit("lock.acquired", pid=os.getpid(), stale_taken=lock.stale_taken is not None, message=f"lock acquired for {TOOL} in {workdir}")
        if lock.stale_taken is not None:
            events.emit("lock.stale_taken", level="warn", stale_pid=lock.stale_taken.get("pid"), stale_tool=lock.stale_taken.get("tool"),
                        message=f"took over stale lock from pid {lock.stale_taken.get('pid')} ({lock.stale_taken.get('tool')})")
        options = {
            "hours": args.hours,
            "speed": args.speed,
            "reserve": args.reserve,
            "cash_floor": cash_floor,
            "dismiss_popups": bool(args.dismiss_popups),
            "poll_s": args.poll_s,
            "timeout_s": args.timeout_s,
            "snapshot": bool(args.snapshot),
            "fsync": not args.no_fsync,
            "cash_check_interval_s": args.cash_check_interval_s,
            "cancel_wait_s": args.cancel_wait_s,
        }
        sim = SimStep(workdir=workdir, client=client, stop=stop, events=events, bridge_url=bridge_url, options=options)
        sim._reason = "starting"
        sim.emit(
            "run.start",
            hours=args.hours,
            speed=args.speed,
            cash_floor=cash_floor,
            timeout_s=args.timeout_s,
            message=f"run {run_id}: simstep hours={args.hours:g} speed={args.speed:g} cash_floor={cash_floor:g}",
        )
        sim.status["state"] = "running"
        sim.persist()
        try:
            code = sim.run()
        except KeyboardInterrupt:
            try:
                sim._cancel("keyboard_interrupt")
            except Exception:
                pass
            sim._reason = "interrupted"
            code = sim._finish("cancelled", EXIT_CANCELLED, "interrupted (KeyboardInterrupt); simulation cancel requested")
        except SystemExit:
            raise
        except BaseException as exc:
            detail = f"{type(exc).__name__}: {exc}"
            try:
                events.emit("internal.error", level="error", error=detail, traceback=traceback.format_exc()[-4000:])
                sim._reason = "internal_error"
                sim.last_result = {"index": 0, "step_id": "sim", "action": "sim.run", "outcome": "failed", "http_status": None,
                                   "money_before": sim.money_before, "money_after": sim.money_now, "detail": "internal_error", "error": detail}
                sim._finish("failed", EXIT_INTERNAL, f"internal error: {detail}")
            except Exception:
                pass
            print_error(prog, f"internal error: {detail}")
            return EXIT_INTERNAL
        status = sim.final_status or sim.status
        if args.json:
            print_json(status)
        else:
            _print_human(status, sim, workdir)
        return code
    finally:
        try:
            stop.restore()
        except Exception:
            pass
        if events is not None:
            events.close()
        lock.release()


def _print_human(status, sim, workdir):
    print(f"simstep {status.get('run_id')}: {status.get('state')} - {status.get('message')}")
    if sim.summary is not None:
        print(sim.format_summary(sim.summary))
    for warning in sim.warnings:
        print(f"  warning: {warning}")
    blocked = status.get("blocked")
    if isinstance(blocked, dict):
        print(f"  blocked: kind={blocked.get('kind')} detail={blocked.get('detail')}")
    print(f"  status file: {workdir / 'status.json'}")


def main(argv=None):
    setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
