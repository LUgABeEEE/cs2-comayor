"""Resumable, budget-aware step-queue runner for the CS2MCP bridge.

Executes a JSON array of step objects (see README / docs/BENCHMARK-UPGRADE.md section 5.4)
strictly in order. Safety properties:

* schema is validated before any request; bad queues exit 2 with zero bridge traffic;
* every state-changing step is a POST with query-string parameters (never a body);
* the workdir is protected by a single-writer lock and a durable cursor (status.json,
  queue.pos, events.jsonl);
* ``--cash-reserve`` is checked before every step / split sub-segment via GET
  /city/overview, and again from ``moneyAfter`` after a tile purchase;
* a busy tool (409 "... operation is in progress" / selection tool open) is waited out with
  bounded /build/tools/status polling and the same request is retried;
* a write whose outcome is unknown (5xx, timeout, reset, malformed 200) is recorded as
  ``outcome_uncertain`` and is NEVER replayed automatically - resuming requires an explicit
  ``--from N``;
* a road rejected by game validation may be split into <=150 m straight sub-segments once;
* repeated road failures in the same 625 m tile bucket trip a per-tile circuit breaker.

The bridge is only ever spoken to through :class:`cs2_helpers.bridge.BridgeClient`.
"""

from __future__ import annotations

import argparse
import json
import math
import os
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
from . import bridge as bridge_mod
from .bridge import (
    BridgeClient,
    BridgeError,
    BridgeUncertain,
    BridgeUnreachable,
    is_busy,
    is_locked,
    is_no_city,
    is_selection_busy,
    is_tool_busy,
    is_validation_rejected,
)
from .cli import add_bridge_args, lock_held_status, print_error, print_json, resolve_bridge_url, setup_stdio
from .store import (
    EventLog,
    LockHeld,
    RunLock,
    StopController,
    atomic_write_json,
    atomic_write_text,
    new_run_id,
    new_status,
    now_iso,
    read_json,
    resolve_workdir,
    sha256_bytes,
)

TOOL = "runsteps"
SPLIT_LENGTH_M = 150.0
TILE_SIZE_M = 625.0

# Defaults that tests may shorten through CLI flags (production values first).
DEFAULT_RESERVE = 250000
DEFAULT_BUSY_TIMEOUT_S = 120.0
DEFAULT_BUSY_POLL_S = 2.0
DEFAULT_MAX_FAILS_PER_TILE = 3
DEFAULT_HTTP_TIMEOUT_S = 30.0
SAVE_CONFIRM_WAIT_S = 8.0
SAVE_CONFIRM_TIMEOUT_S = 12.0
SAVE_CONFIRM_INTERVAL_S = 2.0
SIM_POLL_S = 1.0
GRID_POLL_S = 1.0
GRID_TIMEOUT_S = 1800.0
CANCEL_WAIT_S = 10.0
SAVE_CONFIRM_MIN_WAIT_S = 0.0

STEP_KEYS = ("id", "action", "params", "critical", "split_on_fail", "note")

ACTION_PATHS = {
    "road.connect": "/build/road/connect",
    "road.build": "/build/road",
    "zone.rect": "/build/zone",
    "place.building": "/build/place",
    "place.roadside": "/build/place/roadside",
    "place.shoreline": "/build/place/shoreline",
    "tile.buy": "/city/tiles/buy",
    "demolish": "/build/demolish",
    "toggle": "/build/toggle",
    "grid.build": "/build/grid",
    "sim.run": "/sim/run",
    "save": "/game/save",
}

ALLOWED_PARAMS = {
    "road.connect": {"prefab", "x1", "z1", "x2", "z2", "snap", "e1", "e2", "cx", "cz", "force"},
    "road.build": {"prefab", "x1", "z1", "x2", "z2", "e1", "e2", "cx", "cz", "force"},
    "zone.rect": {"zone", "x1", "z1", "x2", "z2", "overwrite"},
    "place.building": {"prefab", "x", "z", "rotation", "y", "force"},
    "place.roadside": {"prefab", "road", "side", "t", "gap", "force"},
    "place.shoreline": {"prefab", "x", "z", "force"},
    "tile.buy": {"tiles"},
    "demolish": {"index", "version"},
    "toggle": {"index", "version", "enabled"},
    "grid.build": {
        "x0", "z0", "x1", "z1", "dx", "dz", "xs", "zs", "major", "medium", "minor",
        "majorX", "majorZ", "mediumEvery", "exclude", "skipExisting", "water", "snap",
        "gapMs", "zone", "force", "poll_s", "timeout_s",
    },
    "sim.run": {"hours", "speed", "dismissPopups", "poll_s", "timeout_s"},
    "save": {"name"},
}

ENTITY_REF_KEYS = {"road", "tiles"}


# --------------------------------------------------------------------------- schema


class SchemaError(ValueError):
    """Queue JSON violates the step schema (CLI exits 2 before any bridge request)."""


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _need_str(p, key, where, *, allow_empty=False):
    if key not in p:
        raise SchemaError(f"{where}: params.{key} is required")
    v = p[key]
    if not isinstance(v, str) or (not allow_empty and not v.strip()):
        raise SchemaError(f"{where}: params.{key} must be a non-empty string")
    return v


def _need_num(p, key, where, *, lo=None, hi=None, integer=False):
    if key not in p:
        raise SchemaError(f"{where}: params.{key} is required")
    v = p[key]
    if integer:
        if isinstance(v, float) and math.isfinite(v) and v.is_integer():
            v = int(v)
        if not _is_int(v):
            raise SchemaError(f"{where}: params.{key} must be a finite integer")
    elif not _is_num(v):
        raise SchemaError(f"{where}: params.{key} must be a finite number")
    if lo is not None and v < lo:
        raise SchemaError(f"{where}: params.{key}={v} is below the minimum {lo}")
    if hi is not None and v > hi:
        raise SchemaError(f"{where}: params.{key}={v} is above the maximum {hi}")
    return v


def _opt_num(p, key, where, *, lo=None, hi=None, integer=False, default=None):
    if key not in p:
        return default
    return _need_num(p, key, where, lo=lo, hi=hi, integer=integer)


def _opt_bool(p, key, where, default=None):
    if key not in p:
        return default
    v = p[key]
    if not isinstance(v, bool):
        raise SchemaError(f"{where}: params.{key} must be true or false")
    return v


def _need_bool(p, key, where):
    if key not in p:
        raise SchemaError(f"{where}: params.{key} is required (true or false)")
    v = p[key]
    if not isinstance(v, bool):
        raise SchemaError(f"{where}: params.{key} must be true or false")
    return v


def _is_entity_ref(text: str) -> bool:
    if ":" not in text:
        return False
    a, _, b = text.partition(":")
    return a.strip().isdigit() and b.strip().isdigit()


def _axis_list(value, key, where, *, allow_string=True):
    """Normalise xs/zs/majorX/majorZ/exclude-style coordinate lists to a float list."""
    if isinstance(value, str):
        if not allow_string:
            raise SchemaError(f"{where}: params.{key} must be a list of numbers")
        parts = [part.strip() for part in value.split(",") if part.strip() != ""]
        if not parts:
            raise SchemaError(f"{where}: params.{key} must not be empty")
        out = []
        for part in parts:
            try:
                num = float(part)
            except ValueError:
                raise SchemaError(f"{where}: params.{key} contains a non-numeric value {part!r}") from None
            if not math.isfinite(num):
                raise SchemaError(f"{where}: params.{key} must contain finite numbers")
            out.append(_clean_num(num))
        return out
    if isinstance(value, (list, tuple)):
        if not value:
            raise SchemaError(f"{where}: params.{key} must not be empty")
        out = []
        for item in value:
            if not _is_num(item):
                raise SchemaError(f"{where}: params.{key} must contain finite numbers")
            out.append(_clean_num(item))
        return out
    raise SchemaError(f"{where}: params.{key} must be a list of numbers (or comma separated string)")


def _clean_num(v):
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _fmt_axis(values) -> str:
    out = []
    for v in values:
        if isinstance(v, float) and v.is_integer():
            out.append(str(int(v)))
        else:
            out.append(repr(v) if isinstance(v, float) else str(v))
    return ",".join(out)


def normalize_steps(raw) -> list[dict]:
    """Validate and normalise a queue (list of step dicts). Raises SchemaError."""
    if not isinstance(raw, list):
        raise SchemaError("queue file must contain a JSON array of step objects")
    normalized = []
    seen_ids = set()
    for i, item in enumerate(raw):
        where = f"step #{i}"
        if not isinstance(item, dict):
            raise SchemaError(f"{where}: must be a JSON object")
        unknown = sorted(set(item) - set(STEP_KEYS))
        if unknown:
            raise SchemaError(f"{where}: unknown step field(s): {', '.join(unknown)}")
        action = item.get("action")
        if not isinstance(action, str) or action not in ACTION_PATHS:
            raise SchemaError(
                f"{where}: unknown action {action!r}; supported: {', '.join(sorted(ACTION_PATHS))}"
            )
        if "params" not in item:
            raise SchemaError(f"{where} ({action}): params is required")
        params = item["params"]
        if not isinstance(params, dict):
            raise SchemaError(f"{where} ({action}): params must be a JSON object")
        step_id = item.get("id")
        if step_id is None:
            step_id = f"s{i:04d}"
        if not isinstance(step_id, str) or not step_id.strip():
            raise SchemaError(f"{where}: id must be a non-empty string")
        if step_id in seen_ids:
            raise SchemaError(f"{where}: duplicate step id {step_id!r}")
        seen_ids.add(step_id)
        critical = _opt_bool(item, "critical", where, default=False)
        split_on_fail = _opt_bool(item, "split_on_fail", where, default=True)
        note = item.get("note")
        if note is not None and not isinstance(note, str):
            raise SchemaError(f"{where}: note must be a string")
        extra_keys = sorted(set(params) - ALLOWED_PARAMS[action])
        if extra_keys:
            raise SchemaError(f"{where} ({action}): unknown params key(s): {', '.join(extra_keys)}")
        norm_params, exec_opts = _normalize_params(action, params, f"{where} ({action}, id={step_id})")
        step = {
            "index": i,
            "id": step_id,
            "action": action,
            "params": norm_params,
            "exec": exec_opts,
            "critical": critical,
            "split_on_fail": split_on_fail,
        }
        if note is not None:
            step["note"] = note
        normalized.append(step)
    return normalized


def _normalize_params(action, p, where):
    exec_opts = {}
    out = {}
    if action in ("road.connect", "road.build"):
        out["prefab"] = _need_str(p, "prefab", where)
        for k in ("x1", "z1", "x2", "z2"):
            out[k] = _need_num(p, k, where)
        if action == "road.connect":
            snap = _opt_num(p, "snap", where, lo=0, hi=50)
            if snap is not None:
                out["snap"] = snap
        for k in ("e1", "e2"):
            v = _opt_num(p, k, where)
            if v is not None:
                out[k] = v
        has_cx = "cx" in p
        has_cz = "cz" in p
        if has_cx != has_cz:
            raise SchemaError(f"{where}: params.cx and params.cz must be given together")
        if has_cx:
            out["cx"] = _need_num(p, "cx", where)
            out["cz"] = _need_num(p, "cz", where)
        force = _opt_bool(p, "force", where)
        if force is not None:
            out["force"] = force
        return out, exec_opts

    if action == "zone.rect":
        zone = _need_str(p, "zone", where)
        for k in ("x1", "z1", "x2", "z2"):
            out[k] = _need_num(p, k, where)
        overwrite = _opt_bool(p, "overwrite", where, default=False)
        if zone.lower() == "none" and not overwrite:
            raise SchemaError(f"{where}: params.zone='None' (dezone) requires explicit overwrite:true; refusing to run")
        out["zone"] = zone
        out["overwrite"] = bool(overwrite)
        return out, exec_opts

    if action == "place.building":
        out["prefab"] = _need_str(p, "prefab", where)
        out["x"] = _need_num(p, "x", where)
        out["z"] = _need_num(p, "z", where)
        for k in ("rotation", "y"):
            v = _opt_num(p, k, where)
            if v is not None:
                out[k] = v
        force = _opt_bool(p, "force", where)
        if force is not None:
            out["force"] = force
        return out, exec_opts

    if action == "place.roadside":
        out["prefab"] = _need_str(p, "prefab", where)
        road = _need_str(p, "road", where)
        if not _is_entity_ref(road):
            raise SchemaError(f"{where}: params.road must look like 'index:version' (e.g. '123:1')")
        out["road"] = road
        side = _need_str(p, "side", where)
        if side not in ("left", "right"):
            raise SchemaError(f"{where}: params.side must be 'left' or 'right'")
        out["side"] = side
        t = _opt_num(p, "t", where, lo=0, hi=1)
        if t is not None:
            out["t"] = t
        gap = _opt_num(p, "gap", where)
        if gap is not None:
            out["gap"] = gap
        force = _opt_bool(p, "force", where)
        if force is not None:
            out["force"] = force
        return out, exec_opts

    if action == "place.shoreline":
        out["prefab"] = _need_str(p, "prefab", where)
        out["x"] = _need_num(p, "x", where)
        out["z"] = _need_num(p, "z", where)
        force = _opt_bool(p, "force", where)
        if force is not None:
            out["force"] = force
        return out, exec_opts

    if action == "tile.buy":
        tiles = p.get("tiles")
        if not isinstance(tiles, list) or not (1 <= len(tiles) <= 50):
            raise SchemaError(f"{where}: params.tiles must be a list of 1-50 'index:version' strings")
        unique = []
        for item in tiles:
            if not isinstance(item, str) or not _is_entity_ref(item):
                raise SchemaError(f"{where}: params.tiles entries must be strings like 'index:version' (got {item!r})")
            if item not in unique:
                unique.append(item)
        if not unique:
            raise SchemaError(f"{where}: params.tiles must contain at least one tile")
        out["tiles"] = unique
        return out, exec_opts

    if action == "demolish":
        out["index"] = _need_num(p, "index", where, lo=0, integer=True)
        out["version"] = _need_num(p, "version", where, lo=0, integer=True)
        return out, exec_opts

    if action == "toggle":
        out["index"] = _need_num(p, "index", where, lo=0, integer=True)
        out["version"] = _need_num(p, "version", where, lo=0, integer=True)
        enabled = _opt_bool(p, "enabled", where)
        if enabled is not None:
            out["enabled"] = enabled
        return out, exec_opts

    if action == "grid.build":
        for k in ("x0", "z0", "x1", "z1"):
            out[k] = _need_num(p, k, where)
        for axis in ("x", "z"):
            list_key = axis + "s"
            step_key = "d" + axis
            if list_key in p:
                vals = _axis_list(p[list_key], list_key, where)
                if len(vals) < 2:
                    raise SchemaError(f"{where}: params.{list_key} needs at least 2 coordinates")
                if len(vals) > 200:
                    raise SchemaError(f"{where}: params.{list_key} has more than 200 coordinates")
                out[list_key] = _fmt_axis(vals)
            elif step_key in p:
                out[step_key] = _need_num(p, step_key, where, lo=8)
            else:
                raise SchemaError(f"{where}: params.{step_key} (>= 8) or params.{list_key} is required")
        out["minor"] = _need_str(p, "minor", where)
        for k in ("major", "medium"):
            if k in p:
                out[k] = _need_str(p, k, where)
        for k in ("majorX", "majorZ"):
            if k in p:
                vals = _axis_list(p[k], k, where)
                out[k] = _fmt_axis(vals)
        every = _opt_num(p, "mediumEvery", where, lo=0, integer=True)
        if every is not None:
            out["mediumEvery"] = every
        if "exclude" in p:
            raw_ex = p["exclude"]
            if isinstance(raw_ex, str):
                circles = [c.strip() for c in raw_ex.split(";") if c.strip()]
            elif isinstance(raw_ex, list):
                circles = raw_ex
            else:
                raise SchemaError(f"{where}: params.exclude must be a ';'-separated string or a list of 'x,z,r' circles")
            formatted = []
            for circle in circles:
                if isinstance(circle, str):
                    parts = [c.strip() for c in circle.split(",")]
                    if len(parts) != 3:
                        raise SchemaError(f"{where}: params.exclude circle {circle!r} must be 'x,z,r'")
                    try:
                        nums = [float(c) for c in parts]
                    except ValueError:
                        raise SchemaError(f"{where}: params.exclude circle {circle!r} must be numeric") from None
                elif isinstance(circle, (list, tuple)) and len(circle) == 3 and all(_is_num(c) for c in circle):
                    nums = [float(c) for c in circle]
                else:
                    raise SchemaError(f"{where}: params.exclude entries must be 'x,z,r' strings or [x,z,r] lists")
                if not all(math.isfinite(n) for n in nums) or nums[2] < 0:
                    raise SchemaError(f"{where}: params.exclude circle needs finite x,z and r >= 0")
                formatted.append(",".join(repr(_clean_num(n)) for n in nums))
            if formatted:
                out["exclude"] = ";".join(formatted)
        skip_existing = _opt_bool(p, "skipExisting", where)
        if skip_existing is not None:
            out["skipExisting"] = skip_existing
        if "water" in p:
            water = _need_str(p, "water", where)
            if water not in ("skip", "bridge"):
                raise SchemaError(f"{where}: params.water must be 'skip' or 'bridge'")
            out["water"] = water
        snap = _opt_num(p, "snap", where, lo=0, hi=50)
        if snap is not None:
            out["snap"] = snap
        gap_ms = _opt_num(p, "gapMs", where, lo=0, hi=5000)
        if gap_ms is not None:
            out["gapMs"] = gap_ms
        if "zone" in p:
            zone = p["zone"]
            if isinstance(zone, str):
                if not zone.strip():
                    raise SchemaError(f"{where}: params.zone must not be empty")
                out["zone"] = zone
            elif isinstance(zone, (list, dict)):
                if (isinstance(zone, list) and not zone) or (isinstance(zone, dict) and not zone):
                    raise SchemaError(f"{where}: params.zone JSON must not be empty")
                out["zone"] = json.dumps(zone, ensure_ascii=False, separators=(",", ":"))
            else:
                raise SchemaError(f"{where}: params.zone must be a string or a JSON array/object")
        force = _opt_bool(p, "force", where)
        if force is not None:
            out["force"] = force
        poll_s = _opt_num(p, "poll_s", where, lo=0.01, default=GRID_POLL_S)
        timeout_s = _opt_num(p, "timeout_s", where, lo=0.01, default=GRID_TIMEOUT_S)
        exec_opts["poll_s"] = float(poll_s)
        exec_opts["timeout_s"] = float(timeout_s)
        return out, exec_opts

    if action == "sim.run":
        hours = _need_num(p, "hours", where, lo=0.1, hi=96)
        out["hours"] = hours
        out["speed"] = _opt_num(p, "speed", where, lo=0.5, hi=8, default=4)
        dismiss = _opt_bool(p, "dismissPopups", where, default=False)
        if dismiss:
            out["dismissPopups"] = True
        poll_s = _opt_num(p, "poll_s", where, lo=0.01, default=SIM_POLL_S)
        default_timeout = max(120.0, float(hours) * 900.0)
        timeout_s = _opt_num(p, "timeout_s", where, lo=0.01, default=default_timeout)
        exec_opts["poll_s"] = float(poll_s)
        exec_opts["timeout_s"] = float(timeout_s)
        return out, exec_opts

    if action == "save":
        out["name"] = _need_str(p, "name", where)
        return out, exec_opts

    raise SchemaError(f"{where}: unsupported action {action!r}")


# --------------------------------------------------------------------------- control flow


class StepFailed(Exception):
    def __init__(self, message, *, http_status=None, detail=None, error=None, validation=False, extra=None):
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.detail = detail or "failed"
        self.error = error if error is not None else message
        self.validation = validation
        self.extra = extra or {}


class StepUncertain(Exception):
    def __init__(self, message, *, http_status=None, detail=None, extra=None):
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.detail = detail or "outcome_uncertain"
        self.extra = extra or {}


class StepBlocked(Exception):
    def __init__(self, kind, message, *, detail=None, http_status=None, extra=None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.detail = detail or message
        self.http_status = http_status
        self.extra = extra or {}


class StepCancelled(Exception):
    def __init__(self, message, *, detail=None, extra=None):
        super().__init__(message)
        self.message = message
        self.detail = detail or "cancelled"
        self.extra = extra or {}


class StepSplit(Exception):
    def __init__(self, message, *, detail, substeps, http_status=200):
        super().__init__(message)
        self.message = message
        self.detail = detail
        self.substeps = substeps
        self.http_status = http_status
        self.extra = {"substeps": substeps}


class ReserveHit(Exception):
    def __init__(self, money, message, *, detail="cash_below_reserve", extra=None):
        super().__init__(message)
        self.money = money
        self.message = message
        self.detail = detail
        self.extra = extra or {}


class NoCity(Exception):
    pass


class _ReadFailure(Exception):
    pass


class StepPrecheckAbort(Exception):
    """The cash precheck (or the city itself) became unreadable between split
    sub-segments. Nothing was sent for the sub-segment that hit this, so its outcome
    stays ``pending`` (never ``unverified``/``outcome_uncertain``); the leading
    sub-segments that already completed are carried along so a later rerun continues at
    the first unfinished sub-segment instead of replaying the parent road or the built
    sub-segments."""

    def __init__(self, kind, message, *, substeps, ok, total, detail=None):
        super().__init__(message)
        self.kind = kind  # "read_failure" | "no_city"
        self.message = message
        self.substeps = [dict(r) for r in (substeps or []) if isinstance(r, dict)]
        self.ok = int(ok)
        self.total = int(total)
        if detail is None:
            detail = "split_cash_precheck_failed" if kind == "read_failure" else "split_cash_precheck_no_city"
        self.detail = detail
        self.extra = {"substeps": self.substeps, "split_progress": {"completed": self.ok, "total": self.total}}


class _Refused(Exception):
    def __init__(self, code, message, status=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _road_length(params) -> float:
    return math.hypot(float(params["x2"]) - float(params["x1"]), float(params["z2"]) - float(params["z1"]))


def _split_count(params) -> int:
    """Number of sub-segments a validation-rejected road is split into (>= 2)."""
    return max(2, int(math.ceil(_road_length(params) / SPLIT_LENGTH_M)))


def _tile_of(params):
    mid_x = (float(params["x1"]) + float(params["x2"])) / 2.0
    mid_z = (float(params["z1"]) + float(params["z2"])) / 2.0
    return (math.floor(mid_x / TILE_SIZE_M), math.floor(mid_z / TILE_SIZE_M))


def _r3(value: float) -> float:
    rounded = round(value, 3)
    return int(rounded) if float(rounded).is_integer() else rounded


def _fmt_num(v) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


# --------------------------------------------------------------------------- options


class RunnerOptions:
    def __init__(
        self,
        *,
        reserve=DEFAULT_RESERVE,
        from_index=None,
        busy_timeout_s=DEFAULT_BUSY_TIMEOUT_S,
        busy_poll_s=DEFAULT_BUSY_POLL_S,
        max_fails_per_tile=DEFAULT_MAX_FAILS_PER_TILE,
        http_timeout_s=DEFAULT_HTTP_TIMEOUT_S,
        fsync=True,
        save_confirm_wait_s=SAVE_CONFIRM_WAIT_S,
        save_confirm_timeout_s=SAVE_CONFIRM_TIMEOUT_S,
        save_confirm_interval_s=SAVE_CONFIRM_INTERVAL_S,
        cancel_wait_s=CANCEL_WAIT_S,
    ):
        self.reserve = reserve
        self.from_index = from_index
        self.busy_timeout_s = float(busy_timeout_s)
        self.busy_poll_s = float(busy_poll_s)
        self.max_fails_per_tile = int(max_fails_per_tile)
        self.http_timeout_s = float(http_timeout_s)
        self.fsync = bool(fsync)
        self.save_confirm_wait_s = float(save_confirm_wait_s)
        self.save_confirm_timeout_s = float(save_confirm_timeout_s)
        self.save_confirm_interval_s = float(save_confirm_interval_s)
        self.cancel_wait_s = float(cancel_wait_s)


# --------------------------------------------------------------------------- runner


class QueueRunner:
    """Executes a normalised queue inside a locked workdir. Use :func:`run_cli` normally;
    programmatic callers construct this with an existing client/event log if needed."""

    def __init__(self, *, workdir, client, steps, queue_info, options, events, stop, bridge_url, echo=True):
        self.workdir = Path(workdir)
        self.client: BridgeClient = client
        self.steps = steps
        self.queue_info = queue_info
        self.options: RunnerOptions = options
        self.events: EventLog = events
        self.stop: StopController = stop
        self.bridge_url = bridge_url
        self.status_path = self.workdir / "status.json"
        self.pos_path = self.workdir / "queue.pos"
        self.run_id = events.run_id
        self.status = new_status(TOOL, self.run_id, params=self._params_summary(), queue=queue_info)
        self.counts = self.status["counts"]
        self.status["bridge"]["url"] = bridge_url
        self._money_before = None
        self._stop_emitted = False
        self.tile_fails = {}
        self.blocked_tiles = set()
        self.final_status = None
        self._pending_old_status = None
        self._pending_queue_pos = None
        self._resume_split = None

    # -- helpers --------------------------------------------------------------------------

    def _params_summary(self):
        return {
            "reserve": self.options.reserve,
            "busy_timeout_s": self.options.busy_timeout_s,
            "max_fails_per_tile": self.options.max_fails_per_tile,
            "http_timeout_s": self.options.http_timeout_s,
            "from": self.options.from_index,
            "dry_run": False,
        }

    def persist(self):
        self.status["updated_at"] = now_iso()
        atomic_write_json(self.status_path, self.status, fsync=self.options.fsync)

    def _write_pos(self, index: int):
        atomic_write_text(self.pos_path, f"{int(index)}\n", fsync=self.options.fsync)

    def emit(self, event, **fields):
        return self.events.emit(event, **fields)

    def _set_cash(self, money, floor_ok=None):
        reserve = self.options.reserve
        self.status["cash"] = {
            "money": money,
            "reserve": reserve,
            "floor_ok": (money >= reserve) if floor_ok is None else bool(floor_ok),
            "checked_at": now_iso(),
        }

    def _poll_timeout(self):
        return self.client.poll_timeout()

    def _check_stop(self):
        """Return True when stop was requested (emits stop.requested once)."""
        if self.stop.requested():
            if not self._stop_emitted:
                self._stop_emitted = True
                src = self.stop.source() or "unknown"
                self.emit("stop.requested", source=src, message=f"stop requested via {src}")
            return True
        return False

    # -- startup --------------------------------------------------------------------------

    def _read_old_state(self):
        old_status = None
        try:
            loaded = read_json(self.status_path, None)
            if isinstance(loaded, dict):
                old_status = loaded
            elif loaded is not None:
                self.emit("warn", level="warn", message="existing status.json is not an object; ignoring it")
        except ValueError as exc:
            self.emit("warn", level="warn", message=f"existing status.json is unreadable ({exc}); ignoring it")
        queue_pos = None
        if self.pos_path.exists():
            try:
                text = self.pos_path.read_text(encoding="utf-8").strip()
                queue_pos = int(text)
            except (OSError, ValueError):
                self.emit("warn", level="warn", message="queue.pos is unreadable; ignoring it")
                queue_pos = None
        return old_status, queue_pos

    def _decide_start(self):
        """Return the start index or raise _Refused (status.json / queue.pos left untouched)."""
        old, queue_pos = self._pending_old_status, self._pending_queue_pos
        total = len(self.steps)
        from_arg = self.options.from_index
        old_tool = old.get("tool") if isinstance(old, dict) else None
        old_state = old.get("state") if isinstance(old, dict) else None
        old_blocked = old.get("blocked") if isinstance(old, dict) else None
        old_cursor = old.get("cursor") if isinstance(old, dict) and isinstance(old.get("cursor"), dict) else {}
        new_sha = self.queue_info["sha256"]

        if from_arg is None and old_tool == TOOL:
            if old_state == "blocked" and isinstance(old_blocked, dict) and old_blocked.get("kind") == "outcome_uncertain":
                self.emit(
                    "resume.refused",
                    reason="outcome_uncertain",
                    blocked=old_blocked,
                    cursor_next=old_cursor.get("next_index"),
                    message="previous run stopped with outcome_uncertain; verify the game state via read-only endpoints first",
                )
                raise _Refused(
                    EXIT_BLOCKED,
                    (
                        "refusing to resume automatically: the previous run ended with outcome_uncertain "
                        f"({old_blocked.get('detail') or old_blocked.get('kind')}). "
                        "Check the game state with read-only endpoints, then rerun with --from N to replay that step "
                        "or --from N+1 to skip it."
                    ),
                    old,
                )
            in_flight = old_cursor.get("in_flight_index")
            if old_state == "running" and in_flight is not None:
                self.emit(
                    "resume.refused",
                    reason="interrupted_in_flight",
                    in_flight_index=in_flight,
                    in_flight_step_id=old_cursor.get("in_flight_step_id"),
                    message="previous run was interrupted while a write was in flight; outcome is unknown",
                )
                raise _Refused(
                    EXIT_BLOCKED,
                    (
                        f"refusing to resume automatically: the previous run was interrupted while step #{in_flight} "
                        f"({old_cursor.get('in_flight_step_id')}) was in flight, so its outcome is unknown. "
                        "Verify with read-only endpoints, then rerun with --from N to replay it or --from N+1 to skip it."
                    ),
                    old,
                )

        queue_sha_old = None
        if old_tool == TOOL and isinstance(old.get("queue"), dict):
            queue_sha_old = old["queue"].get("sha256")
        changed = bool(queue_sha_old) and queue_sha_old != new_sha
        if changed:
            self.emit(
                "queue.changed",
                level="warn",
                old_sha256=queue_sha_old,
                new_sha256=new_sha,
                explicit_from=from_arg is not None,
                message="queue file changed since the previous run",
            )
            if from_arg is None:
                raise _Refused(
                    EXIT_USAGE,
                    "queue file changed since the previous run (sha256 mismatch); pass --from N to choose the resume point explicitly",
                    None,
                )

        if from_arg is not None:
            return from_arg

        candidates = []
        if old_tool == TOOL:
            nxt = old_cursor.get("next_index")
            if _is_int(nxt) and 0 <= nxt <= total:
                candidates.append(nxt)
        if _is_int(queue_pos) and 0 <= queue_pos <= total:
            candidates.append(queue_pos)
        if not candidates:
            return 0
        start = min(candidates)
        if len(set(candidates)) > 1:
            self.emit(
                "cursor.mismatch",
                level="warn",
                status_next=old_cursor.get("next_index"),
                queue_pos=queue_pos,
                chosen=start,
                message=f"status.cursor.next_index and queue.pos disagree; continuing from the smaller value {start}",
            )
        return start

    def _preflight(self):
        """GET /ping and /state. Returns None on success or an exit code after finalising status."""
        try:
            ping = self.client.ping()
        except (BridgeError, BridgeUnreachable) as exc:
            return self._finish("failed", EXIT_PREFLIGHT, f"preflight failed: cannot reach bridge /ping: {exc}")
        if ping.get("ok") is not True or ping.get("mod") != "CS2MCP":
            return self._finish(
                "failed", EXIT_PREFLIGHT, f"preflight failed: /ping did not identify a CS2MCP bridge (got {ping!r})"
            )
        self.status["bridge"] = {
            "url": self.bridge_url,
            "mod": ping.get("mod"),
            "mod_version": ping.get("version"),
        }
        try:
            state = self.client.get("/state", timeout_s=self._poll_timeout())
        except (BridgeError, BridgeUnreachable) as exc:
            return self._finish("failed", EXIT_PREFLIGHT, f"preflight failed: GET /state: {exc}")
        if state.get("cityLoaded") is not True or state.get("gameMode") != "Game":
            return self._finish(
                "failed",
                EXIT_PREFLIGHT,
                (
                    "preflight failed: no city is loaded in play mode "
                    f"(gameMode={state.get('gameMode')!r}, cityLoaded={state.get('cityLoaded')!r}, isLoading={state.get('isLoading')!r}); "
                    "load a save first"
                ),
            )
        self.emit(
            "preflight",
            bridge_url=self.bridge_url,
            mod=ping.get("mod"),
            version=ping.get("version"),
            city=state.get("cityName"),
            game_mode=state.get("gameMode"),
            message=f"preflight ok: {ping.get('mod')} {ping.get('version')} city={state.get('cityName')}",
        )
        return None

    # -- partial split progress (resumable sub-segments) ----------------------------------

    @staticmethod
    def _completed_prefix(records):
        """Count the leading sub-segment records that completed (built) successfully."""
        prefix = 0
        for rec in records or []:
            if isinstance(rec, dict) and rec.get("outcome") == "complete":
                prefix += 1
            else:
                break
        return prefix

    def _remember_partial_split(self, step, idx, records):
        """Persist how many leading split sub-segments of step #idx are already built.

        Stored under ``status.tool_specific.partial_split`` so that a later run which is
        allowed to continue (plain rerun after a non-uncertain stop, or ``--from idx``
        after an uncertain one) resumes at the first unfinished sub-segment instead of
        re-sending the rejected parent road and the already built sub-segments.
        """
        tool_specific = self.status.setdefault("tool_specific", {})
        cleaned = [dict(r) for r in (records or []) if isinstance(r, dict)]
        prefix = self._completed_prefix(cleaned)
        if not step["action"].startswith("road.") or prefix <= 0:
            tool_specific.pop("partial_split", None)
            return None
        total = _split_count(step["params"])
        if prefix >= total:
            tool_specific.pop("partial_split", None)
            return None
        descriptor = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "total": total,
            "ok": prefix,
            "substeps": cleaned,
        }
        tool_specific["partial_split"] = descriptor
        return descriptor

    def _pick_partial_resume(self, old, start):
        """Return a verified partial-split descriptor for the step at ``start``, or None.

        Only trusted when the previous status.json belongs to runsteps, the queue sha256
        is unchanged, the descriptor addresses the same index/step/action, and the
        completed sub-segment ids match the sub-segments recomputed from this step.
        """
        if not isinstance(old, dict) or old.get("tool") != TOOL:
            return None
        if start is None or not (0 <= start < len(self.steps)):
            return None
        old_queue = old.get("queue") if isinstance(old.get("queue"), dict) else {}
        if old_queue.get("sha256") != self.queue_info.get("sha256"):
            return None  # different queue file: never assume old sub-segments belong to this geometry
        tool_specific = old.get("tool_specific") if isinstance(old.get("tool_specific"), dict) else {}
        ps = tool_specific.get("partial_split")
        if not isinstance(ps, dict):
            return None
        step = self.steps[start]
        if not step["action"].startswith("road."):
            return None
        if ps.get("index") != start or ps.get("step_id") != step["id"] or ps.get("action") != step["action"]:
            return None
        total = _split_count(step["params"])
        if ps.get("total") != total:
            return None
        records = [r for r in (ps.get("substeps") or []) if isinstance(r, dict)]
        prefix = self._completed_prefix(records)
        if prefix <= 0 or prefix >= total:
            return None
        for j in range(prefix):
            if records[j].get("step_id") != f"{step['id']}.s{j + 1}":
                return None
        return {
            "index": start,
            "step_id": step["id"],
            "action": step["action"],
            "total": total,
            "ok": prefix,
            "substeps": [dict(r) for r in records],
        }

    # -- main -----------------------------------------------------------------------------

    def run(self) -> int:
        self._pending_old_status, self._pending_queue_pos = self._read_old_state()
        try:
            start = self._decide_start()
        except _Refused as ref:
            self.final_status = ref.status
            print_error(TOOL, ref.message)
            return ref.code
        self.status["cursor"]["next_index"] = start
        self.emit(
            "run.start",
            queue=self.queue_info.get("file"),
            total=len(self.steps),
            start_index=start,
            reserve=self.options.reserve,
            message=f"run {self.run_id}: {len(self.steps)} step(s), starting at index {start}",
        )
        self._resume_split = self._pick_partial_resume(self._pending_old_status, start)
        if self._resume_split is not None:
            self.status["tool_specific"]["partial_split"] = self._resume_split
            self.emit(
                "split.resume_available",
                index=start,
                step_id=self._resume_split["step_id"],
                already_complete=self._resume_split["ok"],
                total=self._resume_split["total"],
                message=(
                    f"resuming split of step #{start} ({self._resume_split['step_id']}): "
                    f"{self._resume_split['ok']}/{self._resume_split['total']} sub-segment(s) already complete; "
                    "only the remaining sub-segments will be sent"
                ),
            )
        self.persist()
        code = self._preflight()
        if code is not None:
            return code
        self.status["state"] = "running"
        self.persist()

        total = len(self.steps)
        idx = start
        while idx < total:
            step = self.steps[idx]
            if self._check_stop():
                return self._finish_cancelled_before_step(step, idx)
            action = step["action"]
            if action.startswith("road."):
                tile = _tile_of(step["params"])
                if tile in self.blocked_tiles:
                    self._mark_skipped(step, idx, tile)
                    idx += 1
                    continue
            # Cash reserve is checked before every step.
            try:
                self._cash_precheck(idx, step)
            except ReserveHit as hit:
                return self._finish_reserve(step, idx, hit)
            except NoCity as nc:
                return self._finish_no_city_before_step(step, idx, nc)
            except _ReadFailure as rf:
                return self._finish("failed", EXIT_PREFLIGHT, f"cannot verify cash before step #{idx}: {rf}")

            self._begin_step(step, idx)
            resume_split = None
            if (
                self._resume_split is not None
                and self._resume_split.get("index") == idx
                and self._resume_split.get("step_id") == step["id"]
                and action.startswith("road.")
            ):
                resume_split = self._resume_split
            self._resume_split = None
            try:
                result = self._execute(step, idx, resume_split=resume_split)
            except StepCancelled as c:
                return self._on_cancelled(step, idx, c)
            except StepBlocked as b:
                return self._on_blocked(step, idx, b)
            except StepUncertain as u:
                return self._on_uncertain(step, idx, u)
            except ReserveHit as hit:
                return self._finish_reserve(step, idx, hit, partial=True)
            except StepPrecheckAbort as pa:
                return self._on_precheck_abort(step, idx, pa)
            except NoCity as nc:
                return self._on_no_city(step, idx, nc)
            except StepSplit as s:
                code = self._on_split(step, idx, s)
                if code is not None:
                    return code
                idx += 1
                continue
            except StepFailed as f:
                code = self._on_failed(step, idx, f)
                if code is not None:
                    return code
                idx += 1
                continue
            except BridgeUnreachable as bu:
                return self._on_infra(step, idx, bu)
            except (BridgeError, BridgeUncertain) as exc:  # defensive: should be converted earlier
                return self._on_uncertain(
                    step, idx, StepUncertain(f"unexpected bridge outcome while executing step: {exc}", detail="unexpected_bridge_outcome")
                )

            # Success.
            self.counts["complete"] += 1
            money_after = result.get("money_after")
            last = {
                "index": idx,
                "step_id": step["id"],
                "action": action,
                "outcome": "complete",
                "http_status": result.get("http_status", 200),
                "money_before": self._money_before,
                "money_after": money_after,
                "detail": result.get("detail", "complete"),
                "error": None,
            }
            for key in ("substeps", "response", "job_final", "sim", "cost"):
                if key in result and result[key] is not None:
                    last[key] = result[key]
            self.status["last_result"] = last
            if money_after is not None:
                self._set_cash(money_after)
            self._complete_step(step, idx)
            idx += 1

        if self.counts["failed"] > 0:
            return self._finish(
                "failed",
                EXIT_FAILED,
                f"finished with {self.counts['failed']} failed step(s), {self.counts['complete']} completed",
            )
        return self._finish("done", EXIT_OK, f"all steps completed ({self.counts['complete']} completed, queue length {total})")

    # -- cash / tool polling ----------------------------------------------------------------

    def _cash_precheck(self, idx, step):
        try:
            ov = self.client.get("/city/overview", timeout_s=self._poll_timeout())
        except BridgeError as err:
            if is_no_city(err):
                raise NoCity(str(err)) from err
            raise _ReadFailure(f"GET /city/overview failed: {err}") from err
        except BridgeUnreachable as exc:
            raise _ReadFailure(str(exc)) from exc
        money = ov.get("money")
        if not _is_num(money):
            raise _ReadFailure("GET /city/overview returned no numeric money field")
        self._money_before = money
        self._set_cash(money)
        if money < self.options.reserve:
            raise ReserveHit(
                money,
                f"cash {money} is below the reserve {self.options.reserve}; paused before step #{idx} ({step['id']}, {step['action']})",
            )
        return money

    def _poll_tools_idle(self):
        try:
            body = self.client.get("/build/tools/status", timeout_s=self._poll_timeout())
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

    def _post_write(self, path, params, ctx):
        """POST with busy-wait/retry. Translates errors into the control-flow exceptions."""
        deadline = None
        busy_start = None
        busy_since_iso = None
        last_busy_error = ""
        attempt = 0
        while True:
            attempt += 1
            try:
                return self.client.post(path, params)
            except BridgeUncertain as exc:
                raise StepUncertain(str(exc), http_status=exc.status, detail="outcome_uncertain") from exc
            except BridgeUnreachable as exc:
                raise
            except BridgeError as err:
                if is_no_city(err):
                    raise NoCity(str(err)) from err
                if is_tool_busy(err):
                    last_busy_error = err.error
                    retry_after_idle = deadline is not None
                    if deadline is None:
                        busy_start = time.monotonic()
                        busy_since_iso = now_iso()
                        deadline = busy_start + self.options.busy_timeout_s
                        if self.options.busy_timeout_s <= 0:
                            raise StepBlocked(
                                "tool_busy",
                                f"tool busy: {err.error} (busy-timeout is 0, not waiting)",
                                detail=err.error,
                                http_status=err.status,
                            )
                        self.status["state"] = "waiting_busy"
                        self.status["blocked"] = {"kind": "tool_busy", "since": busy_since_iso, "detail": err.error}
                        self.persist()
                        self.emit(
                            "busy.wait",
                            index=ctx.get("index"),
                            step_id=ctx.get("step_id"),
                            parent_id=ctx.get("parent_id"),
                            state="waiting_busy",
                            http_status=err.status,
                            detail=err.error,
                            message=f"bridge tool busy: {err.error}",
                        )
                        self.emit(
                            "waiting_busy",
                            index=ctx.get("index"),
                            step_id=ctx.get("step_id"),
                            parent_id=ctx.get("parent_id"),
                            http_status=err.status,
                            detail=err.error,
                        )
                    self.status["state"] = "waiting_busy"
                    if self.status.get("blocked") is None:
                        self.status["blocked"] = {"kind": "tool_busy", "since": busy_since_iso, "detail": last_busy_error}
                    # First busy encounter: look at the tools right away. A retry that was
                    # answered "busy" again (e.g. the game's selection tool is open while
                    # the bridge tools are idle) waits busy_poll_s before polling again so
                    # the request is never hammered in a tight loop.
                    if retry_after_idle:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise StepBlocked(
                                "tool_busy",
                                f"tool busy after {self.options.busy_timeout_s:.1f}s; resume from cursor.next_index={ctx.get('index')}",
                                detail=last_busy_error,
                                http_status=err.status,
                            )
                        if self.stop.sleep(min(self.options.busy_poll_s, remaining)):
                            self._check_stop()
                            raise StepCancelled(
                                "stop requested while waiting for the bridge tool to become idle",
                                detail="stop_during_busy_wait",
                            )
                    while True:
                        idle, detail = self._poll_tools_idle()
                        self.status["blocked"] = {"kind": "tool_busy", "since": busy_since_iso, "detail": detail}
                        self.persist()
                        if idle:
                            break
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise StepBlocked(
                                "tool_busy",
                                f"tool busy after {self.options.busy_timeout_s:.1f}s; resume from cursor.next_index={ctx.get('index')}",
                                detail=detail,
                                http_status=err.status,
                            )
                        if self.stop.sleep(min(self.options.busy_poll_s, remaining)):
                            self._check_stop()
                            raise StepCancelled(
                                "stop requested while waiting for the bridge tool to become idle",
                                detail="stop_during_busy_wait",
                            )
                        if time.monotonic() >= deadline:
                            # One last look at the tools before giving up.
                            idle, detail = self._poll_tools_idle()
                            self.status["blocked"] = {"kind": "tool_busy", "since": busy_since_iso, "detail": detail}
                            self.persist()
                            if idle:
                                break
                            raise StepBlocked(
                                "tool_busy",
                                f"tool busy after {self.options.busy_timeout_s:.1f}s; resume from cursor.next_index={ctx.get('index')}",
                                detail=detail,
                                http_status=err.status,
                            )
                    # Tools are idle: retry the same request.
                    self.status["state"] = "running"
                    self.status["blocked"] = None
                    self.persist()
                    self.emit(
                        "step.retry_busy",
                        index=ctx.get("index"),
                        step_id=ctx.get("step_id"),
                        parent_id=ctx.get("parent_id"),
                        attempt=attempt + 1,
                        waited_s=round(time.monotonic() - busy_start, 2),
                        message=f"tools idle again; retrying the same request (attempt {attempt + 1})",
                    )
                    continue
                raise StepFailed(
                    str(err),
                    http_status=err.status,
                    error=err.error,
                    detail="rejected" if is_validation_rejected(err) else ("locked" if is_locked(err) else "http_error"),
                    validation=is_validation_rejected(err),
                    extra={"locked": True} if is_locked(err) else None,
                ) from err

    # -- step bookkeeping -------------------------------------------------------------------

    def _begin_step(self, step, idx):
        self.status["state"] = "running"
        self.status["blocked"] = None
        # Any previous partial-split descriptor is consumed by this attempt (a resumed
        # split re-records its progress as it advances).
        self.status.setdefault("tool_specific", {}).pop("partial_split", None)
        self.status["cursor"]["in_flight_index"] = idx
        self.status["cursor"]["in_flight_step_id"] = step["id"]
        self.status["cursor"]["parent_split_of"] = None
        self.status["last_result"] = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "running",
            "http_status": None,
            "money_before": self._money_before,
            "money_after": None,
            "detail": None,
        }
        self.persist()
        fields = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "money": self._money_before,
            "critical": step["critical"],
        }
        if step.get("note"):
            fields["note"] = step["note"]
        self.emit("step.start", **fields)

    def _complete_step(self, step, idx):
        self.status.setdefault("tool_specific", {}).pop("partial_split", None)
        self.status["cursor"]["next_index"] = idx + 1
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self.status["cursor"]["parent_split_of"] = None
        self.status["state"] = "running"
        self.status["blocked"] = None
        self.persist()
        self._write_pos(idx + 1)
        last = self.status.get("last_result") or {}
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="complete",
            http_status=last.get("http_status", 200),
            detail=last.get("detail"),
            money=last.get("money_after") if last.get("money_after") is not None else self._money_before,
            error=None,
        )

    def _mark_skipped(self, step, idx, tile):
        self.status["state"] = "running"
        self.status["blocked"] = None
        self.status.setdefault("tool_specific", {}).pop("partial_split", None)
        self.counts["skipped"] += 1
        self.status["last_result"] = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "skipped",
            "http_status": None,
            "money_before": None,
            "money_after": None,
            "detail": "tile_blocked",
            "skip_reason": "tile_blocked",
            "error": None,
            "tile": list(tile),
        }
        self.status["cursor"]["next_index"] = idx + 1
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self.persist()
        self._write_pos(idx + 1)
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="skipped",
            skip_reason="tile_blocked",
            detail=f"road steps in tile bucket {tile} already failed {self.tile_fails.get(tile, 0)} time(s); request not sent",
            error=None,
        )

    def _record_tile_failure(self, tile, step):
        if tile is None:
            return
        count = self.tile_fails.get(tile, 0) + 1
        self.tile_fails[tile] = count
        if tile not in self.blocked_tiles and count >= self.options.max_fails_per_tile:
            self.blocked_tiles.add(tile)
            self.emit(
                "tile.blocked",
                level="warn",
                tile=list(tile),
                fails=count,
                threshold=self.options.max_fails_per_tile,
                step_id=step["id"],
                message=(
                    f"tile bucket {tile} failed {count} road step(s) (threshold {self.options.max_fails_per_tile}); "
                    "later road steps in this bucket will be skipped"
                ),
            )

    # -- finalisers -------------------------------------------------------------------------

    def _finish(self, state, code, message, *, blocked=None):
        self.status["state"] = state
        self.status["message"] = message
        self.status["blocked"] = blocked
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self.status["finished_at"] = now_iso()
        self.persist()
        self.emit("run.end", state=state, exit_code=code, message=message, counts=dict(self.counts))
        self.final_status = self.status
        return code

    def _finish_cancelled_before_step(self, step, idx):
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        self.emit("run.cancel", level="warn", index=idx, step_id=step["id"], detail="stop_before_step", message=f"stop requested before step #{idx} ({step['id']}); stopping cleanly")
        return self._finish("cancelled", EXIT_CANCELLED, f"cancelled before step #{idx} ({step['id']}); resume from next_index={idx}")

    def _finish_reserve(self, step, idx, hit, *, partial=False):
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        reserve = self.options.reserve
        self.status["cash"] = {"money": hit.money, "reserve": reserve, "floor_ok": False, "checked_at": now_iso()}
        if partial:
            # Keep the built sub-segments on disk: the next run continues at the first
            # unfinished sub-segment instead of replaying the parent road or built ones.
            self._remember_partial_split(step, idx, (hit.extra or {}).get("substeps"))
            last = {
                "index": idx,
                "step_id": step["id"],
                "action": step["action"],
                "outcome": "pending",
                "http_status": None,
                "money_before": self._money_before,
                "money_after": None,
                "detail": "split_paused_at_reserve",
                "error": None,
            }
            last.update(hit.extra or {})
            self.status["last_result"] = last
            self.emit(
                "step.end",
                index=idx,
                step_id=step["id"],
                action=step["action"],
                outcome="pending",
                detail="split_paused_at_reserve",
                money=hit.money,
                error=None,
            )
        self.emit(
            "cash.pause",
            level="warn",
            index=idx,
            step_id=step["id"],
            money=hit.money,
            reserve=reserve,
            detail=hit.detail,
            message=hit.message,
        )
        return self._finish("paused_for_reserve", EXIT_RESERVE, hit.message)

    def _finish_no_city_before_step(self, step, idx, nc):
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.emit("step.end", index=idx, step_id=step["id"], action=step["action"], outcome="failed", detail="no_city", error=str(nc))
        return self._finish("failed", EXIT_PREFLIGHT, f"bridge reports no city before step #{idx} ({step['id']}): {nc}")

    def _on_no_city(self, step, idx, nc):
        self.counts["failed"] += 1
        self.status.setdefault("tool_specific", {}).pop("partial_split", None)
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        self.status["last_result"] = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "failed",
            "http_status": 409,
            "money_before": self._money_before,
            "money_after": None,
            "detail": "no_city",
            "error": str(nc),
        }
        self.emit("step.end", index=idx, step_id=step["id"], action=step["action"], outcome="failed", http_status=409, detail="no_city", error=str(nc))
        return self._finish("failed", EXIT_PREFLIGHT, f"step #{idx} ({step['id']}) hit a no-city condition: {nc}")

    def _on_cancelled(self, step, idx, c):
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        last = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "cancelled",
            "http_status": getattr(c, "http_status", None),
            "money_before": self._money_before,
            "money_after": None,
            "detail": c.detail,
            "error": None,
        }
        last.update(c.extra or {})
        self.status["last_result"] = last
        self._remember_partial_split(step, idx, (c.extra or {}).get("substeps"))
        self.emit("run.cancel", level="warn", index=idx, step_id=step["id"], detail=c.detail, message=c.message)
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="cancelled",
            detail=c.detail,
            money=self._money_before,
            error=None,
        )
        return self._finish("cancelled", EXIT_CANCELLED, f"cancelled during step #{idx} ({step['id']}): {c.message}")

    def _on_blocked(self, step, idx, b):
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        since = (self.status.get("blocked") or {}).get("since") or now_iso()
        blocked = {"kind": b.kind, "since": since, "detail": b.detail}
        last = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "failed",
            "http_status": b.http_status,
            "money_before": self._money_before,
            "money_after": None,
            "detail": f"blocked_{b.kind}",
            "error": b.message,
        }
        last.update(b.extra or {})
        self.status["last_result"] = last
        self._remember_partial_split(step, idx, (b.extra or {}).get("substeps"))
        self.emit("blocked", level="warn", kind=b.kind, index=idx, step_id=step["id"], detail=b.detail, message=b.message)
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="failed",
            http_status=b.http_status,
            detail=f"blocked_{b.kind}",
            error=b.message,
        )
        return self._finish("blocked", EXIT_BLOCKED, b.message, blocked=blocked)

    def _on_uncertain(self, step, idx, u):
        self.counts["unverified"] += 1
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        last = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "unverified",
            "http_status": u.http_status,
            "money_before": self._money_before,
            "money_after": None,
            "detail": u.detail,
            "error": u.message,
        }
        last.update(u.extra or {})
        self.status["last_result"] = last
        self._remember_partial_split(step, idx, (u.extra or {}).get("substeps"))
        blocked = {"kind": "outcome_uncertain", "since": now_iso(), "detail": u.message}
        self.emit("blocked", level="warn", kind="outcome_uncertain", index=idx, step_id=step["id"], detail=u.message, http_status=u.http_status, message=u.message)
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="unverified",
            http_status=u.http_status,
            detail=u.detail,
            error=u.message,
        )
        msg = (
            f"step #{idx} ({step['id']}, {step['action']}): outcome uncertain - {u.message}. "
            f"Not retried automatically. Verify with read-only endpoints, then rerun with --from {idx} to replay "
            f"or --from {idx + 1} to skip."
        )
        return self._finish("blocked", EXIT_BLOCKED, msg, blocked=blocked)

    def _on_precheck_abort(self, step, idx, pa):
        """The cash precheck inside a split could not be read (or the city vanished).

        No request was sent for the pending sub-segment, so nothing is uncertain: the
        parent stays ``outcome="pending"`` with the completed sub-segments recorded in
        ``last_result.substeps`` and ``tool_specific.partial_split``; the cursor stays on
        the parent, but a rerun resumes at the first unfinished sub-segment without
        re-sending the rejected parent road or the already built sub-segments.

        A read failure is a *blocked* stop: exit 4, ``blocked.kind="read_failure"`` (not
        ``outcome_uncertain``, ``counts.unverified`` unchanged). A no-city answer is the
        contract preflight stop: exit 3, ``state="failed"``.
        """
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        self._remember_partial_split(step, idx, pa.substeps)
        last = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "pending",
            "http_status": None,
            "money_before": self._money_before,
            "money_after": None,
            "detail": pa.detail,
            "error": pa.message,
        }
        last.update(pa.extra)
        self.status["last_result"] = last
        self.emit(
            "step.precheck_failed",
            level="warn",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            kind=pa.kind,
            substep=pa.ok + 1,
            of=pa.total,
            already_complete=pa.ok,
            detail=pa.detail,
            error=pa.message,
            message=(
                f"cannot verify cash before sub-segment {pa.ok + 1}/{pa.total} of step #{idx} ({step['id']}): "
                f"{pa.message}; {pa.ok} completed sub-segment(s) recorded, nothing was sent for the pending one"
            ),
        )
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="pending",
            detail=pa.detail,
            error=pa.message,
        )
        if pa.kind == "read_failure":
            blocked = {"kind": "read_failure", "since": now_iso(), "detail": pa.message}
            self.emit("blocked", level="warn", kind="read_failure", index=idx, step_id=step["id"], detail=pa.message, message=pa.message)
            msg = (
                f"cannot verify cash before sub-segment {pa.ok + 1}/{pa.total} of step #{idx} "
                f"({step['id']}, {step['action']}): {pa.message}. Nothing was sent for that sub-segment "
                f"(this is not an uncertain write). {pa.ok} completed sub-segment(s) are recorded; a plain rerun "
                f"resumes at sub-segment {pa.ok + 1} without replaying the parent road or the completed sub-segments."
            )
            return self._finish("blocked", EXIT_BLOCKED, msg, blocked=blocked)
        msg = (
            f"bridge reports no city before sub-segment {pa.ok + 1}/{pa.total} of step #{idx} "
            f"({step['id']}, {step['action']}): {pa.message}. Nothing was sent for that sub-segment. "
            f"{pa.ok} completed sub-segment(s) are recorded; after loading a city a plain rerun resumes at sub-segment {pa.ok + 1}."
        )
        return self._finish("failed", EXIT_PREFLIGHT, msg)

    def _on_split(self, step, idx, s):
        self.counts["failed"] += 1
        self.status.setdefault("tool_specific", {}).pop("partial_split", None)
        tile = _tile_of(step["params"]) if step["action"].startswith("road.") else None
        self._record_tile_failure(tile, step)
        self.status["last_result"] = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "split",
            "http_status": s.http_status,
            "money_before": self._money_before,
            "money_after": None,
            "detail": s.detail,
            "error": s.message,
            "tile": list(tile) if tile else None,
            "substeps": s.substeps,
        }
        self.status["cursor"]["next_index"] = idx + 1
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self.status["state"] = "running"
        self.status["blocked"] = None
        self.persist()
        self._write_pos(idx + 1)
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="split",
            http_status=s.http_status,
            detail=s.detail,
            error=s.message,
        )
        if step["critical"]:
            return self._finish(
                "failed",
                EXIT_FAILED,
                f"critical step #{idx} ({step['id']}) only partially completed after split: {s.detail} segments ok ({s.message})",
            )
        return None

    def _on_failed(self, step, idx, f):
        self.counts["failed"] += 1
        self.status.setdefault("tool_specific", {}).pop("partial_split", None)
        tile = _tile_of(step["params"]) if step["action"].startswith("road.") else None
        self._record_tile_failure(tile, step)
        last = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "failed",
            "http_status": f.http_status,
            "money_before": self._money_before,
            "money_after": None,
            "detail": f.detail,
            "error": f.error,
        }
        if tile is not None:
            last["tile"] = list(tile)
        last.update(f.extra or {})
        self.status["last_result"] = last
        self.status["cursor"]["next_index"] = idx + 1
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self.status["state"] = "running"
        self.status["blocked"] = None
        self.persist()
        self._write_pos(idx + 1)
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="failed",
            http_status=f.http_status,
            detail=f.detail,
            error=f.error,
        )
        if step["critical"]:
            return self._finish("failed", EXIT_FAILED, f"critical step #{idx} ({step['id']}) failed: {f.error}")
        return None

    def _on_infra(self, step, idx, exc):
        self.status["cursor"]["next_index"] = idx
        self.status["cursor"]["in_flight_index"] = None
        self.status["cursor"]["in_flight_step_id"] = None
        self._write_pos(idx)
        self.status["last_result"] = {
            "index": idx,
            "step_id": step["id"],
            "action": step["action"],
            "outcome": "failed",
            "http_status": None,
            "money_before": self._money_before,
            "money_after": None,
            "detail": "bridge_unreachable",
            "error": str(exc),
        }
        self.emit(
            "step.end",
            index=idx,
            step_id=step["id"],
            action=step["action"],
            outcome="failed",
            detail="bridge_unreachable",
            error=str(exc),
        )
        return self._finish(
            "failed",
            EXIT_PREFLIGHT,
            f"bridge unreachable before step #{idx} ({step['id']}) could be sent (the request was NOT delivered): {exc}",
        )

    # -- action execution -------------------------------------------------------------------

    def _execute(self, step, idx, resume_split=None):
        action = step["action"]
        params = step["params"]
        if action == "road.connect":
            return self._exec_road(step, idx, "/build/road/connect", resume_split=resume_split)
        if action == "road.build":
            return self._exec_road(step, idx, "/build/road", resume_split=resume_split)
        if action == "zone.rect":
            body = self._post_write("/build/zone", params, {"index": idx, "step_id": step["id"], "action": action})
            if body.get("zoned") is not True:
                raise StepUncertain("POST /build/zone: HTTP 200 without zoned=true; outcome unknown", http_status=200, detail="unexpected_response")
            return {
                "http_status": 200,
                "detail": "dezoned" if body.get("dezone") is True else "zoned",
                "response": {k: body.get(k) for k in ("zoned", "zone", "dezone", "blocks") if k in body},
            }
        if action == "place.building":
            return self._exec_place(step, idx, "/build/place")
        if action == "place.roadside":
            return self._exec_place(step, idx, "/build/place/roadside")
        if action == "place.shoreline":
            return self._exec_place(step, idx, "/build/place/shoreline")
        if action == "tile.buy":
            return self._exec_tile_buy(step, idx)
        if action == "demolish":
            body = self._post_write("/build/demolish", params, {"index": idx, "step_id": step["id"], "action": action})
            if body.get("demolished") is not True:
                raise StepUncertain("POST /build/demolish: HTTP 200 without demolished=true; outcome unknown", http_status=200, detail="unexpected_response")
            return {"http_status": 200, "detail": "demolished", "response": {k: body.get(k) for k in ("demolished", "prefab", "entity") if k in body}}
        if action == "toggle":
            body = self._post_write("/build/toggle", params, {"index": idx, "step_id": step["id"], "action": action})
            detail = "toggled"
            if body.get("enabled") is True:
                detail = "enabled"
            elif body.get("enabled") is False:
                detail = "disabled"
            return {"http_status": 200, "detail": detail, "response": body}
        if action == "grid.build":
            return self._exec_grid(step, idx)
        if action == "sim.run":
            return self._exec_sim(step, idx)
        if action == "save":
            return self._exec_save(step, idx)
        raise StepFailed(f"unsupported action {action!r}", detail="unsupported_action")

    def _exec_place(self, step, idx, path):
        body = self._post_write(path, step["params"], {"index": idx, "step_id": step["id"], "action": step["action"]})
        if body.get("dryRun") is True:
            raise StepUncertain(f"POST {path}: bridge answered with a dryRun preview instead of placing; outcome unknown", http_status=200, detail="unexpected_dry_run")
        if body.get("placed") is not True:
            raise StepUncertain(f"POST {path}: HTTP 200 without placed=true; outcome unknown", http_status=200, detail="unexpected_response")
        return {"http_status": 200, "detail": "placed", "response": {k: body.get(k) for k in ("placed", "prefab", "position") if k in body}}

    def _exec_road(self, step, idx, path, resume_split=None):
        params = step["params"]
        if resume_split is not None:
            # An earlier run already got a validation rejection for the full-length road
            # and built a prefix of its sub-segments. Continue with the remaining
            # sub-segments only: do not re-send the parent road or the built prefix.
            return self._exec_split(step, idx, path, resume=resume_split)
        try:
            body = self._post_write(path, params, {"index": idx, "step_id": step["id"], "action": step["action"]})
        except StepFailed as fail:
            if fail.validation and step["split_on_fail"] and _road_length(params) > SPLIT_LENGTH_M:
                return self._exec_split(step, idx, path)
            raise
        ok = body.get("placed") is True or body.get("built") is True
        if not ok or body.get("dryRun") is True:
            raise StepUncertain(f"POST {path}: HTTP 200 without placed=true/built=true; outcome unknown", http_status=200, detail="unexpected_response")
        detail = "built" if body.get("built") is True else "placed"
        response = {k: body.get(k) for k in ("placed", "built", "prefab", "start", "end") if k in body}
        if isinstance(body.get("segments"), list):
            response["segments"] = len(body["segments"])
        return {"http_status": 200, "detail": detail, "response": response}

    def _exec_split(self, step, idx, path, resume=None):
        params = step["params"]
        parent_id = step["id"]
        action = step["action"]
        x1, z1, x2, z2 = (float(params[k]) for k in ("x1", "z1", "x2", "z2"))
        length = _road_length(params)
        n = int(math.ceil(length / SPLIT_LENGTH_M))
        if n < 2:
            n = 2
        keep = ("prefab", "snap", "e1", "e2", "force")
        base = {k: params[k] for k in keep if k in params}
        subs = []
        for i in range(n):
            t0 = i / n
            t1 = (i + 1) / n
            if i == 0:
                ax, az = params["x1"], params["z1"]
            else:
                ax, az = _r3(x1 + (x2 - x1) * t0), _r3(z1 + (z2 - z1) * t0)
            if i == n - 1:
                bx, bz = params["x2"], params["z2"]
            else:
                bx, bz = _r3(x1 + (x2 - x1) * t1), _r3(z1 + (z2 - z1) * t1)
            sp = dict(base)
            sp["x1"], sp["z1"], sp["x2"], sp["z2"] = ax, az, bx, bz
            subs.append({"substep": i + 1, "id": f"{parent_id}.s{i + 1}", "params": sp})
        start_i = 0
        prior_records = []
        if isinstance(resume, dict):
            candidate = [dict(r) for r in (resume.get("substeps") or []) if isinstance(r, dict)]
            prefix = self._completed_prefix(candidate)
            if (
                resume.get("step_id") == parent_id
                and resume.get("action") == action
                and resume.get("total") == n
                and 0 < prefix <= n
                and all(candidate[j].get("step_id") == subs[j]["id"] for j in range(prefix))
            ):
                start_i = prefix
                prior_records = candidate[:prefix]
        if start_i >= n:
            self.status.setdefault("tool_specific", {}).pop("partial_split", None)
            return {"http_status": 200, "detail": f"split:{n}", "substeps": prior_records}
        split_event = {
            "index": idx,
            "step_id": parent_id,
            "action": action,
            "parts": n,
            "length_m": round(length, 3),
            "substeps": [{"substep": s["substep"], "step_id": s["id"], "length_m": round(_road_length(s["params"]), 3)} for s in subs[start_i:]],
        }
        if start_i > 0:
            split_event["resumed_from"] = start_i + 1
            split_event["already_complete"] = start_i
            split_message = (
                f"resuming split of {action} at sub-segment {start_i + 1}/{n} "
                f"({start_i} completed sub-segment(s) kept; parent road not re-sent)"
            )
        else:
            split_message = f"{action} rejected by game validation; splitting {length:.1f} m into {n} segments of <= {SPLIT_LENGTH_M:.0f} m"
        self.emit("step.split", message=split_message, **split_event)
        records = list(prior_records)
        ok = start_i
        for sub in subs[start_i:]:
            k = sub["substep"]
            sub_id = sub["id"]
            sp = sub["params"]
            if self._check_stop():
                raise StepCancelled(
                    f"stop requested before sub-segment {k}/{n} of step #{idx} ({parent_id})",
                    detail="stop_during_split",
                    extra={"substeps": records},
                )
            try:
                self._cash_precheck(idx, step)
            except ReserveHit as hit:
                hit.detail = "split_paused_at_reserve"
                hit.extra = {"substeps": records}
                raise
            except _ReadFailure as rf:
                # GET /city/overview failed before this sub-segment was sent: nothing is
                # in flight, so the parent stays "pending" and the built prefix is kept.
                raise StepPrecheckAbort("read_failure", str(rf), substeps=records, ok=ok, total=n) from rf
            except NoCity as nc:
                raise StepPrecheckAbort("no_city", str(nc), substeps=records, ok=ok, total=n) from nc
            self.emit(
                "step.start",
                index=idx,
                step_id=sub_id,
                parent_id=parent_id,
                action=action,
                substep=k,
                of=n,
                money=self._money_before,
            )
            try:
                body = self._post_write(path, sp, {"index": idx, "step_id": sub_id, "parent_id": parent_id, "substep": k})
            except StepCancelled as c:
                records.append({"substep": k, "step_id": sub_id, "outcome": "cancelled", "detail": c.detail})
                self.emit("step.end", index=idx, step_id=sub_id, parent_id=parent_id, substep=k, outcome="cancelled", detail=c.detail, error=None)
                c.extra = {"substeps": records}
                raise
            except StepBlocked as b:
                records.append({"substep": k, "step_id": sub_id, "outcome": "failed", "http_status": b.http_status, "detail": f"blocked_{b.kind}", "error": b.message})
                self.emit("step.end", index=idx, step_id=sub_id, parent_id=parent_id, substep=k, outcome="failed", http_status=b.http_status, detail=f"blocked_{b.kind}", error=b.message)
                b.extra = {"substeps": records}
                raise
            except StepUncertain as u:
                records.append({"substep": k, "step_id": sub_id, "outcome": "unverified", "http_status": u.http_status, "error": u.message})
                self.emit("step.end", index=idx, step_id=sub_id, parent_id=parent_id, substep=k, outcome="unverified", http_status=u.http_status, error=u.message)
                u.detail = "split_substep_uncertain"
                u.extra = {"substeps": records}
                raise
            except StepFailed as f:
                records.append({"substep": k, "step_id": sub_id, "outcome": "failed", "http_status": f.http_status, "error": f.error})
                self.emit("step.end", index=idx, step_id=sub_id, parent_id=parent_id, substep=k, outcome="failed", http_status=f.http_status, error=f.error)
                # Stop at the first rejected sub-segment: continuing past a rejected
                # geometry only produces cascading failures. detail becomes "<ok>/<n>".
                break
            except NoCity as nc:
                raise StepPrecheckAbort("no_city", str(nc), substeps=records, ok=ok, total=n) from nc
            if body.get("dryRun") is True or not (body.get("built") is True or body.get("placed") is True):
                u = StepUncertain(
                    f"POST {path}: HTTP 200 without placed=true/built=true for sub-segment {sub_id}; outcome unknown",
                    http_status=200,
                    detail="split_substep_uncertain",
                )
                records.append({"substep": k, "step_id": sub_id, "outcome": "unverified", "http_status": 200, "error": u.message})
                self.emit("step.end", index=idx, step_id=sub_id, parent_id=parent_id, substep=k, outcome="unverified", http_status=200, error=u.message)
                u.extra = {"substeps": records}
                raise u
            ok += 1
            records.append({"substep": k, "step_id": sub_id, "outcome": "complete", "http_status": 200, "detail": "built" if body.get("built") is True else "placed"})
            self.emit(
                "step.end",
                index=idx,
                step_id=sub_id,
                parent_id=parent_id,
                substep=k,
                outcome="complete",
                http_status=200,
                detail="built" if body.get("built") is True else "placed",
                error=None,
            )
            if ok < n:
                # Remember progress on disk after every built sub-segment: a crash or any
                # interruption before the next one resumes here, never from the parent.
                self._remember_partial_split(step, idx, records)
                self.persist()
        if ok == n:
            self.status.setdefault("tool_specific", {}).pop("partial_split", None)
            return {"http_status": 200, "detail": f"split:{n}", "substeps": records}
        raise StepSplit(
            f"{action}: split into {n} segment(s), only {ok}/{n} completed",
            detail=f"{ok}/{n}",
            substeps=records,
        )

    def _exec_tile_buy(self, step, idx):
        tiles = step["params"]["tiles"]
        expected = len(tiles)
        body = self._post_write("/city/tiles/buy", {"tiles": tiles}, {"index": idx, "step_id": step["id"], "action": "tile.buy"})
        purchased = body.get("purchased")
        if isinstance(purchased, bool) or not isinstance(purchased, int):
            raise StepUncertain("POST /city/tiles/buy: HTTP 200 without an integer purchased count; outcome unknown", http_status=200, detail="unexpected_response")
        if purchased != expected:
            raise StepUncertain(
                f"POST /city/tiles/buy: bridge reported purchased={purchased} for {expected} requested tile(s); outcome unknown",
                http_status=200,
                detail="purchase_count_mismatch",
            )
        money_after = body.get("moneyAfter")
        if not _is_num(money_after):
            money_after = None
        cost = body.get("cost")
        return {
            "http_status": 200,
            "detail": f"purchased:{purchased}",
            "money_after": money_after,
            "cost": cost if _is_num(cost) else None,
            "response": {
                "purchased": purchased,
                "cost": cost if _is_num(cost) else None,
                "moneyAfter": money_after,
                "permitsRemaining": body.get("permitsRemaining"),
            },
        }

    # -- long-running actions ----------------------------------------------------------------

    def _exec_grid(self, step, idx):
        params = step["params"]
        opts = step.get("exec", {})
        poll_s = float(opts.get("poll_s", GRID_POLL_S))
        timeout_s = float(opts.get("timeout_s", GRID_TIMEOUT_S))
        body = self._post_write("/build/grid", params, {"index": idx, "step_id": step["id"], "action": "grid.build"})
        job_id = body.get("jobId")
        if isinstance(job_id, bool) or not isinstance(job_id, int):
            raise StepUncertain(
                "POST /build/grid: HTTP 200 without an integer jobId; the job may or may not exist", http_status=200, detail="unexpected_response"
            )
        state = body.get("state") if isinstance(body.get("state"), str) else "queued"
        last_state = state
        self.status["job"] = {"kind": "grid", "id": job_id, "state": last_state, "submitted_at": now_iso(), "polled_at": now_iso()}
        self.persist()
        self.emit("job.submitted", index=idx, step_id=step["id"], job_kind="grid", job_id=job_id, state=last_state, message=f"grid job {job_id} submitted (state={last_state})")
        deadline = time.monotonic() + timeout_s
        while True:
            if self._check_stop():
                info = self._cancel_grid(job_id, poll_s)
                final_state = info.get("state", last_state)
                self.status["job"]["state"] = final_state
                self.emit("job.cancelled", index=idx, step_id=step["id"], job_id=job_id, state=final_state, detail=info, message=f"stop requested: cancel sent for grid job {job_id} (state={final_state})")
                raise StepCancelled(
                    f"stop requested while grid job {job_id} was {last_state}; cancel requested (state now {final_state})",
                    detail="job_cancel_requested",
                    extra={"job_final": {"id": job_id, "state": final_state, "counts": info.get("counts")}},
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise StepUncertain(
                    f"grid job {job_id} still {last_state} after {timeout_s}s; the job may still be running (not cancelled)",
                    http_status=None,
                    detail="job_poll_timeout",
                    extra={"job_final": {"id": job_id, "state": last_state}},
                )
            if self.stop.sleep(min(poll_s, remaining)):
                continue
            try:
                st = self.client.get("/build/grid/status", {"id": job_id, "pieces": "none"}, timeout_s=self._poll_timeout())
            except (BridgeError, BridgeUnreachable) as exc:
                raise StepUncertain(
                    f"grid job {job_id}: status poll failed ({exc}); the job may still be running",
                    detail="job_status_unavailable",
                    extra={"job_final": {"id": job_id, "state": last_state}},
                ) from exc
            jstate = st.get("state")
            if isinstance(jstate, str):
                last_state = jstate
            self.status["job"]["state"] = last_state
            self.status["job"]["polled_at"] = now_iso()
            self.persist()
            if jstate == "done":
                counts = st.get("counts") if isinstance(st.get("counts"), dict) else {}
                summary = st.get("summary")
                self.status["job"]["counts"] = counts
                return {
                    "http_status": 200,
                    "detail": "grid_done",
                    "job_final": {"id": job_id, "state": "done", "counts": counts, "summary": summary},
                }
            if jstate == "failed":
                err = st.get("error") or "grid job failed"
                counts = st.get("counts") if isinstance(st.get("counts"), dict) else {}
                summary = st.get("summary")
                raise StepFailed(
                    f"grid job {job_id} failed: {err}",
                    http_status=200,
                    detail="grid_failed",
                    error=str(err),
                    extra={"job_final": {"id": job_id, "state": "failed", "error": err, "counts": counts, "summary": summary}},
                )
            if jstate == "cancelled":
                counts = st.get("counts") if isinstance(st.get("counts"), dict) else {}
                self.status["job"]["counts"] = counts
                raise StepCancelled(
                    f"grid job {job_id} was cancelled outside this runner (not replayed automatically)",
                    detail="job_cancelled",
                    extra={"job_final": {"id": job_id, "state": "cancelled", "counts": counts}},
                )

    def _cancel_grid(self, job_id, poll_s):
        info = {}
        try:
            resp = self.client.post("/build/grid/cancel", {"id": job_id})
            info["cancel_response"] = resp
            if isinstance(resp.get("state"), str):
                info["state"] = resp["state"]
        except (BridgeError, BridgeUncertain, BridgeUnreachable) as exc:
            info["cancel_error"] = str(exc)
            self.emit("job.cancel_failed", level="warn", job_kind="grid", job_id=job_id, error=str(exc))
        deadline = time.monotonic() + self.options.cancel_wait_s
        while time.monotonic() < deadline:
            time.sleep(min(max(0.02, min(poll_s, 0.25)), max(0.0, deadline - time.monotonic())))
            try:
                st = self.client.get("/build/grid/status", {"id": job_id, "pieces": "none"}, timeout_s=self._poll_timeout())
            except (BridgeError, BridgeUnreachable) as exc:
                info["poll_error"] = str(exc)
                break
            state = st.get("state")
            if isinstance(state, str):
                info["state"] = state
            if state in ("done", "failed", "cancelled"):
                info["counts"] = st.get("counts") if isinstance(st.get("counts"), dict) else {}
                break
            time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        return info

    def _cancel_sim(self):
        """POST /sim/run?cancel=true then wait (bounded) until /state reports paused."""
        info = {"ok": False}
        try:
            resp = self.client.post("/sim/run", {"cancel": True})
            info["response"] = resp
            if resp.get("paused") is True:
                info["ok"] = True
        except (BridgeError, BridgeUncertain, BridgeUnreachable) as exc:
            info["error"] = str(exc)
            self.emit("sim.cancel_failed", level="warn", error=str(exc))
            return info
        deadline = time.monotonic() + self.options.cancel_wait_s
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
                return info
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))

    def _exec_sim(self, step, idx):
        params = step["params"]
        opts = step.get("exec", {})
        poll_s = float(opts.get("poll_s", SIM_POLL_S))
        timeout_s = float(opts.get("timeout_s", 120.0))
        dismiss = params.get("dismissPopups") is True
        body = self._post_write("/sim/run", params, {"index": idx, "step_id": step["id"], "action": "sim.run"})
        target = body.get("targetFrame")
        start = body.get("startFrame")
        if not _is_int(target) or not _is_int(start):
            raise StepUncertain(
                "POST /sim/run: HTTP 200 without integer startFrame/targetFrame; the run may be active", http_status=200, detail="unexpected_response"
            )
        self.status["job"] = {"kind": "sim", "target_frame": target, "start_frame": start, "submitted_at": now_iso(), "polled_at": now_iso()}
        self.persist()
        self.emit("job.submitted", index=idx, step_id=step["id"], job_kind="sim", start_frame=start, target_frame=target, message=f"sim.run started: frame {start} -> {target} ({params.get('hours')} in-game hours at speed {params.get('speed')})")
        if body.get("forcedPause") == "popup" and not dismiss:
            self._cancel_sim()
            raise StepBlocked("popup", f"a blocking popup holds the simulation at speed 0 (targetFrame={target}); pass dismissPopups=true or dismiss popups first", detail="forcedPause=popup")
        deadline = time.monotonic() + timeout_s
        last_frame = start
        while True:
            if self._check_stop():
                info = self._cancel_sim()
                final_frame = info.get("frame", last_frame)
                self.status["job"]["state"] = "cancelled"
                raise StepCancelled(
                    f"stop requested during sim.run (frame {final_frame}/{target}); cancel sent (paused={info.get('ok')})",
                    detail="sim_cancelled",
                    extra={"sim": {"start_frame": start, "target_frame": target, "end_frame": final_frame, "reason": "stop_requested"}},
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                info = self._cancel_sim()
                final_frame = info.get("frame", last_frame)
                self.status["job"]["state"] = "timeout"
                raise StepBlocked(
                    "sim_timeout",
                    f"sim.run did not pause at targetFrame {target} within {timeout_s}s (last frame {final_frame}); cancel sent",
                    detail=f"last_frame={final_frame} target_frame={target}",
                )
            if self.stop.sleep(min(poll_s, remaining)):
                continue
            try:
                st = self.client.get("/state", timeout_s=self._poll_timeout())
            except (BridgeError, BridgeUnreachable) as exc:
                self.emit("sim.poll_failed", level="warn", index=idx, step_id=step["id"], error=str(exc))
                continue
            sim = st.get("simulation")
            if not isinstance(sim, dict):
                raise NoCity("simulation state is unavailable (no city loaded or still loading)")
            frame = sim.get("frameIndex")
            if _is_int(frame):
                last_frame = frame
            paused = sim.get("paused") is True
            forced = sim.get("forcedPause")
            self.status["job"]["polled_at"] = now_iso()
            self.status["job"]["frame"] = last_frame
            self.persist()
            if forced == "popup":
                info = self._cancel_sim()
                self.status["job"]["state"] = "popup"
                raise StepBlocked(
                    "popup",
                    f"a blocking popup holds the simulation at speed 0 (frame {last_frame}/{target}); dismiss popups or pass dismissPopups=true",
                    detail="forcedPause=popup",
                )
            if paused and _is_int(frame) and frame >= target:
                self.status["job"]["state"] = "done"
                self.status["job"]["end_frame"] = frame
                return {
                    "http_status": 200,
                    "detail": "sim_paused_at_target",
                    "sim": {"start_frame": start, "target_frame": target, "end_frame": frame, "reason": "paused_at_target"},
                }

    def _exec_save(self, step, idx):
        name = step["params"]["name"]
        body = self._post_write("/game/save", {"name": name}, {"index": idx, "step_id": step["id"], "action": "save"})
        if body.get("saving") is not True:
            raise StepUncertain("POST /game/save: HTTP 200 without saving=true; outcome unknown", http_status=200, detail="unexpected_response")
        self.status["job"] = {"kind": "save", "name": name, "submitted_at": now_iso()}
        self.persist()
        self.emit("job.submitted", index=idx, step_id=step["id"], job_kind="save", name=name, message=f"save requested: {name}")
        confirmed = self._confirm_save(name)
        if confirmed:
            detail = "save_confirmed"
        else:
            detail = "save_unconfirmed"
            self.emit(
                "save.unconfirmed",
                level="warn",
                index=idx,
                step_id=step["id"],
                name=name,
                message=f"save '{name}' was accepted by the bridge (saving=true) but did not appear in /game/saves within the confirmation window",
            )
        self.status["job"] = {"kind": "save", "name": name, "state": "confirmed" if confirmed else "unconfirmed", "finished_at": now_iso()}
        return {"http_status": 200, "detail": detail, "response": {"saving": True, "name": name, "confirmed": confirmed}}

    def _confirm_save(self, name):
        wait_s = max(SAVE_CONFIRM_MIN_WAIT_S, self.options.save_confirm_wait_s)
        timeout_s = max(0.0, self.options.save_confirm_timeout_s)
        interval = max(0.01, self.options.save_confirm_interval_s)
        start = time.monotonic()
        first_check = start + wait_s
        deadline = first_check + timeout_s
        next_check = first_check
        while True:
            now = time.monotonic()
            if now >= next_check:
                try:
                    body = self.client.get("/game/saves", timeout_s=self._poll_timeout())
                    saves = body.get("saves")
                    if isinstance(saves, list):
                        for save in saves:
                            if isinstance(save, dict) and save.get("name") == name:
                                return True
                except (BridgeError, BridgeUnreachable) as exc:
                    self.emit("save.confirm_read_failed", level="warn", name=name, error=str(exc))
                if now >= deadline:
                    return False
                next_check = min(deadline, now + interval)
            if self.stop.requested():
                return False
            target = min(next_check, deadline)
            remaining = target - time.monotonic()
            if remaining <= 0:
                continue
            if self.stop.sleep(min(remaining, 0.1), tick=0.05):
                return False


# --------------------------------------------------------------------------- dry run


def build_plan(steps, start_index, queue_info, client, bridge_url):
    """Read-only preflight + printable plan. Returns (exit_code, plan_or_None, message)."""
    try:
        ping = client.ping()
    except (BridgeError, BridgeUnreachable) as exc:
        return EXIT_PREFLIGHT, None, f"preflight failed: cannot reach bridge /ping: {exc}"
    if ping.get("ok") is not True or ping.get("mod") != "CS2MCP":
        return EXIT_PREFLIGHT, None, f"preflight failed: /ping did not identify a CS2MCP bridge (got {ping!r})"
    try:
        state = client.get("/state", timeout_s=client.poll_timeout())
    except (BridgeError, BridgeUnreachable) as exc:
        return EXIT_PREFLIGHT, None, f"preflight failed: GET /state: {exc}"
    if state.get("cityLoaded") is not True or state.get("gameMode") != "Game":
        return EXIT_PREFLIGHT, None, (
            "preflight failed: no city is loaded in play mode "
            f"(gameMode={state.get('gameMode')!r}, cityLoaded={state.get('cityLoaded')!r}); load a save first"
        )
    plan_steps = []
    for i, step in enumerate(steps):
        if i < start_index:
            continue
        entry = {
            "index": i,
            "id": step["id"],
            "action": step["action"],
            "method": "POST",
            "path": ACTION_PATHS[step["action"]],
            "params": step["params"],
            "critical": step["critical"],
        }
        if step.get("exec"):
            entry["runner"] = step["exec"]
        if step.get("split_on_fail") is not None and step["action"].startswith("road."):
            entry["split_on_fail"] = step["split_on_fail"]
        if step.get("note"):
            entry["note"] = step["note"]
        plan_steps.append(entry)
    plan = {
        "schema": "cs2-helpers/plan-v1",
        "tool": TOOL,
        "dry_run": True,
        "bridge": {"url": bridge_url, "mod": ping.get("mod"), "mod_version": ping.get("version"), "city": state.get("cityName")},
        "queue": queue_info,
        "total": len(steps),
        "start_index": start_index,
        "steps": plan_steps,
    }
    return EXIT_OK, plan, None


def format_plan_human(plan) -> str:
    lines = [
        f"runsteps plan (dry run, no writes): {plan['total']} step(s), starting at index {plan['start_index']}",
        f"  bridge: {plan['bridge']['url']} {plan['bridge']['mod']} {plan['bridge']['mod_version']} city={plan['bridge']['city']}",
    ]
    for entry in plan["steps"]:
        crit = " [critical]" if entry.get("critical") else ""
        lines.append(f"  #{entry['index']} {entry['id']} {entry['action']}{crit} -> POST {entry['path']}")
        for key, value in entry["params"].items():
            lines.append(f"      {key}={value}")
        if entry.get("runner"):
            lines.append(f"      runner={entry['runner']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI


def build_parser(prog="runsteps"):
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Execute a step queue against the CS2MCP bridge with resume, busy-wait, cash reserve and road splitting.",
    )
    add_bridge_args(parser)
    parser.add_argument("--queue", required=True, metavar="FILE", help="Steps JSON file (array of step objects)")
    parser.add_argument("--reserve", "--cash-reserve", dest="reserve", type=float, default=float(DEFAULT_RESERVE), metavar="N", help=f"Cash reserve; pause (exit 5) when money < reserve (default {DEFAULT_RESERVE}; alias --cash-reserve)")
    parser.add_argument("--from", dest="from_index", type=int, default=None, metavar="N", help="0-based index of the first step to run (explicit resume point)")
    parser.add_argument("--busy-timeout-s", type=float, default=DEFAULT_BUSY_TIMEOUT_S, metavar="S", help=f"Max seconds to wait for a busy tool before exiting 4; 0 = do not wait (default {DEFAULT_BUSY_TIMEOUT_S:g})")
    parser.add_argument("--max-fails-per-tile", type=int, default=DEFAULT_MAX_FAILS_PER_TILE, metavar="N", help=f"Skip further road steps in a 625 m tile bucket after N failures (default {DEFAULT_MAX_FAILS_PER_TILE})")
    parser.add_argument("--http-timeout-s", type=float, default=DEFAULT_HTTP_TIMEOUT_S, metavar="S", help=f"Socket timeout for write requests (default {DEFAULT_HTTP_TIMEOUT_S:g}; keep well above the bridge's 10 s)")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print the plan; only /ping and /state are read, nothing is written and no POST is sent")
    parser.add_argument("--no-fsync", action="store_true", help="Skip fsync when appending events / writing state (faster, less durable)")
    parser.add_argument("--busy-poll-s", type=float, default=DEFAULT_BUSY_POLL_S, metavar="S", help=f"Poll interval for /build/tools/status while waiting on a busy tool (default {DEFAULT_BUSY_POLL_S:g})")
    parser.add_argument("--save-confirm-wait-s", type=float, default=SAVE_CONFIRM_WAIT_S, metavar="S", help=f"Wait after POST /game/save before polling /game/saves (default {SAVE_CONFIRM_WAIT_S:g})")
    parser.add_argument("--save-confirm-timeout-s", type=float, default=SAVE_CONFIRM_TIMEOUT_S, metavar="S", help=f"Extra seconds to poll /game/saves for the save name (default {SAVE_CONFIRM_TIMEOUT_S:g})")
    parser.add_argument("--save-confirm-interval-s", type=float, default=SAVE_CONFIRM_INTERVAL_S, metavar="S", help=f"Interval between /game/saves polls (default {SAVE_CONFIRM_INTERVAL_S:g})")
    return parser


def _validate_cli_args(parser, args):
    if not (isinstance(args.reserve, (int, float)) and math.isfinite(args.reserve) and args.reserve >= 0):
        parser.error("--reserve must be a finite number >= 0")
    if not (math.isfinite(args.busy_timeout_s) and args.busy_timeout_s >= 0):
        parser.error("--busy-timeout-s must be >= 0")
    if not (math.isfinite(args.busy_poll_s) and args.busy_poll_s > 0):
        parser.error("--busy-poll-s must be > 0")
    if args.max_fails_per_tile < 0:
        parser.error("--max-fails-per-tile must be >= 0")
    if not (math.isfinite(args.http_timeout_s) and args.http_timeout_s > 0):
        parser.error("--http-timeout-s must be > 0")
    if args.from_index is not None and args.from_index < 0:
        parser.error("--from must be >= 0")
    for name in ("save_confirm_wait_s", "save_confirm_timeout_s", "save_confirm_interval_s"):
        val = getattr(args, name)
        if not (math.isfinite(val) and val >= 0):
            parser.error(f"--{name.replace('_', '-')} must be >= 0")
    if args.save_confirm_interval_s <= 0:
        parser.error("--save-confirm-interval-s must be > 0")


def _read_queue(parser, queue_arg):
    try:
        raw_bytes = Path(queue_arg).read_bytes()
    except OSError as exc:
        parser.error(f"cannot read --queue {queue_arg}: {exc}")
    try:
        raw = json.loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        parser.error(f"--queue {queue_arg} is not valid UTF-8 JSON: {exc}")
    try:
        steps = normalize_steps(raw)
    except SchemaError as exc:
        parser.error(f"invalid queue: {exc}")
    info = {"file": str(queue_arg), "sha256": sha256_bytes(raw_bytes), "total": len(steps)}
    return steps, info


def run_cli(argv=None, *, prog="runsteps") -> int:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    _validate_cli_args(parser, args)
    try:
        bridge_url = resolve_bridge_url(args.bridge_url)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        workdir = resolve_workdir(args.workdir, create=not args.dry_run)
    except (ValueError, OSError) as exc:
        if args.dry_run:
            workdir = None  # dry-run never writes to the workdir
        else:
            parser.error(str(exc))
    steps, queue_info = _read_queue(parser, args.queue)
    total = len(steps)
    if args.from_index is not None and args.from_index > total:
        parser.error(f"--from {args.from_index} is beyond the queue length ({total})")
    try:
        client = BridgeClient(bridge_url, timeout_s=args.http_timeout_s)
    except ValueError as exc:
        parser.error(str(exc))

    if args.dry_run:
        start_index = args.from_index if args.from_index is not None else 0
        code, plan, message = build_plan(steps, start_index, queue_info, client, bridge_url)
        if code != EXIT_OK:
            print_error(prog, message)
            return code
        if args.json:
            print_json(plan)
        else:
            print(format_plan_human(plan))
        return EXIT_OK

    if workdir is None:
        parser.error("--workdir is required")

    options = RunnerOptions(
        reserve=int(args.reserve) if float(args.reserve).is_integer() else args.reserve,
        from_index=args.from_index,
        busy_timeout_s=args.busy_timeout_s,
        busy_poll_s=args.busy_poll_s,
        max_fails_per_tile=args.max_fails_per_tile,
        http_timeout_s=args.http_timeout_s,
        fsync=not args.no_fsync,
        save_confirm_wait_s=args.save_confirm_wait_s,
        save_confirm_timeout_s=args.save_confirm_timeout_s,
        save_confirm_interval_s=args.save_confirm_interval_s,
    )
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
    runner = None
    try:
        stop.install()
        events = EventLog(workdir, run_id=run_id, tool=TOOL, fsync=not args.no_fsync, echo=True)
        events.emit(
            "lock.acquired",
            pid=os.getpid(),
            stale_taken=lock.stale_taken is not None,
            message=f"lock acquired for {TOOL} in {workdir}",
        )
        if lock.stale_taken is not None:
            events.emit(
                "lock.stale_taken",
                level="warn",
                stale_pid=lock.stale_taken.get("pid"),
                stale_tool=lock.stale_taken.get("tool"),
                message=f"took over stale lock from pid {lock.stale_taken.get('pid')} ({lock.stale_taken.get('tool')})",
            )
        runner = QueueRunner(
            workdir=workdir,
            client=client,
            steps=steps,
            queue_info=queue_info,
            options=options,
            events=events,
            stop=stop,
            bridge_url=bridge_url,
        )
        try:
            code = runner.run()
        except KeyboardInterrupt:
            # Signals normally set the stop flag; if one still raises, treat as cancelled.
            code = runner._finish("cancelled", EXIT_CANCELLED, "interrupted (KeyboardInterrupt); in-flight request had already returned")
        except SystemExit:
            raise
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt,)):
                raise
            detail = f"{type(exc).__name__}: {exc}"
            try:
                events.emit("internal.error", level="error", error=detail, traceback=traceback.format_exc()[-4000:])
                runner.status["state"] = "failed"
                runner.status["message"] = f"internal error: {detail}"
                runner.status["cursor"]["in_flight_index"] = None
                runner.status["cursor"]["in_flight_step_id"] = None
                runner.status["finished_at"] = now_iso()
                runner.persist()
                runner.final_status = runner.status
            except Exception:
                pass
            print_error(prog, f"internal error: {detail}")
            return EXIT_INTERNAL
        status = runner.final_status or runner.status
        if args.json:
            print_json(status)
        else:
            _print_human(status, workdir)
        return code
    finally:
        try:
            stop.restore()
        except Exception:
            pass
        if events is not None:
            events.close()
        lock.release()


def _print_human(status, workdir):
    counts = status.get("counts", {})
    cursor = status.get("cursor", {})
    cash = status.get("cash", {})
    blocked = status.get("blocked")
    print(f"runsteps {status.get('run_id')}: {status.get('state')} - {status.get('message')}")
    print(
        "  counts: complete={complete} failed={failed} skipped={skipped} unverified={unverified} exists={exists}".format(
            complete=counts.get("complete", 0),
            failed=counts.get("failed", 0),
            skipped=counts.get("skipped", 0),
            unverified=counts.get("unverified", 0),
            exists=counts.get("exists", 0),
        )
    )
    print(f"  cursor.next_index={cursor.get('next_index')} in_flight={cursor.get('in_flight_index')}")
    if cash.get("money") is not None:
        print(f"  cash: money={_fmt_num(cash.get('money'))} reserve={_fmt_num(cash.get('reserve'))} floor_ok={cash.get('floor_ok')}")
    if isinstance(blocked, dict):
        print(f"  blocked: kind={blocked.get('kind')} detail={blocked.get('detail')}")
    last = status.get("last_result")
    if isinstance(last, dict):
        print(f"  last_result: #{last.get('index')} {last.get('step_id')} {last.get('action')} -> {last.get('outcome')} ({last.get('detail')})")
    print(f"  status file: {Path(workdir) / 'status.json'}")


def main(argv=None):
    setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
