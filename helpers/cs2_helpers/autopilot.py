"""Single-process autopilot: alternates diagnostic grow rounds with an external build
queue executed in-process through :class:`cs2_helpers.runsteps.QueueRunner`.

Like ``grow``, autopilot is **DRY-RUN BY DEFAULT**: without ``--apply`` it only reads the
bridge and plans (grow rounds run in dry-run, build chunks are listed but not executed,
pause is not slept, nothing is written to queue.json / queue.pos / tiles_done.json).

With ``--apply`` one round is:

1. checkpoint (``round % checkpoint-every == 0``): canonical runsteps ``save`` (name
   ``auto-r<round>``), then re-apply ``--speed`` when an explicit speed is configured;
2. grow (``round % grow-every == 0``): ``grow.run_round`` in-process on the shared workdir,
   round evidence in ``rounds/auto-r<round>.json``; reserve -> exit 5, blocked -> exit 4,
   failed -> exit 6;
3. tiles (``round % tiles-every == 1``): owned tiles with fewer than 4 existing road
   midpoints inside their 15 m inset get a 150 m road grid (``district.build_grid_roads``),
   nearest to the owned centroid first, inserted at ``queue[pos:]``; tile keys recorded in
   ``tiles_done.json``;
4. build: when ``money > --build-threshold`` and ``queue.pos < len(queue)`` run
   ``queue[pos:pos+chunk]`` through ``QueueRunner`` in ``<workdir>/build/`` (its own
   ``status.json`` / ``events.jsonl`` / ``run.log``); the autopilot advances ``queue.pos``
   from the structured ``cursor.next_index`` - never from text logs. failed -> exit 6;
   outcome_uncertain -> exit 4; tool_busy -> cooldown (no bridge commands), re-check
   ``/build/tools/status`` and exit 4 if still busy; paused_for_reserve -> exit 5;
5. pause (``--pause`` seconds, no bridge commands; STOP-aware) unless the round limit is reached.

``add`` subcommand: ``autopilot --workdir DIR --queue queue.json add <file.json>`` validates
the steps with ``runsteps.normalize_steps`` and atomically appends them to the queue
without touching ``queue.pos``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import traceback
from datetime import datetime, timedelta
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
from . import grow as grow_mod
from .bridge import BridgeClient, BridgeError, BridgeUnreachable, is_no_city
from .cli import add_bridge_args, lock_held_status, print_error, print_json, resolve_bridge_url, setup_stdio
from .district import build_grid_roads
from .grow import GrowOptions, GrowStop, guarded_post, poll_tools_idle, run_save_step, tile_centroid
from .mapscan import _clean, _num, collect_roads
from .runsteps import QueueRunner, RunnerOptions, SchemaError, normalize_steps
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

TOOL = "autopilot"
TILES_SCHEMA = "cs2-helpers/autopilot-tiles-v1"
DEFAULT_BUILD_THRESHOLD = 400000
DEFAULT_RESERVE = 250000
DEFAULT_CHUNK = 20
DEFAULT_PAUSE_S = 150.0
DEFAULT_GROW_EVERY = 2
DEFAULT_TILES_EVERY = 3
DEFAULT_CHECKPOINT_EVERY = 8
DEFAULT_BUSY_COOLDOWN_S = 120.0
DEFAULT_MAX_ROUNDS = 1
DEFAULT_ROAD = "Medium Road"
GRID_BLOCK_M = 150.0
GRID_MAX_SEGMENT_M = 600.0
GRID_SNAP = 8.0
TILE_INSET_M = 15.0
TILE_MIN_ROAD_MIDPOINTS = 4


class QueueFileError(Exception):
    pass


def parse_steps_text(text: str, *, source: str) -> tuple[list, list]:
    """Parse + validate a steps JSON document. Returns (raw_list, normalized)."""
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise QueueFileError(f"{source} is not valid JSON: {exc}") from exc
    try:
        normalized = normalize_steps(raw)
    except SchemaError as exc:
        raise QueueFileError(f"{source} is not a valid step queue: {exc}") from exc
    return raw, normalized


def load_queue_file(path: Path) -> list:
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise QueueFileError(f"cannot read queue {path}: {exc}") from exc
    raw, _normalized = parse_steps_text(text, source=f"queue {path}")
    return raw


def read_queue_pos(path: Path, total: int, *, emit=None):
    """Return (pos, note). Invalid or out-of-range values fall back to 0 / clamp."""
    if not path.exists():
        return 0, None
    try:
        value = int(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        note = "queue.pos is unreadable; starting from 0"
        if emit:
            emit("warn", level="warn", message=note)
        return 0, note
    if value < 0 or value > total:
        note = f"queue.pos={value} is outside 0..{total}; clamped"
        if emit:
            emit("warn", level="warn", message=note)
        return max(0, min(total, value)), note
    return value, None


def _step_midpoint(step: dict) -> tuple[float, float]:
    p = step.get("params") or {}
    try:
        if "x1" in p and "x2" in p:
            return (float(p["x1"]) + float(p["x2"])) / 2.0, (float(p["z1"]) + float(p["z2"])) / 2.0
        if "x" in p and "z" in p:
            return float(p["x"]), float(p["z"])
    except (TypeError, ValueError, KeyError):
        pass
    return 0.0, 0.0


def pending_uncertain_in_build(workdir) -> dict | None:
    """Inspect ``<workdir>/build/status.json`` (written by the in-process runsteps chunk runner).

    Returns an info dict when the last build chunk ended with an UNRESOLVED uncertain write:

    * ``state == "blocked"`` and ``blocked.kind == "outcome_uncertain"``;
    * ``state == "running"`` with ``cursor.in_flight_index`` not null (the process died while a
      write was in flight, so its outcome is unknown);
    * ``last_result.outcome == "unverified"``;
    * the file exists but is unreadable / not a JSON object (fail closed).

    Returns ``None`` when there is no build status, it belongs to another tool, or it records a
    resolved state (done / failed / cancelled / paused_for_reserve / tool_busy / popup / ...).
    The check is deliberately independent of the chunk sha256 or queue.pos: after an uncertain
    write the same step may still sit anywhere in the upcoming chunk, so no plain rerun is
    allowed to send build writes until a human resolves it."""
    path = Path(workdir) / "build" / "status.json"
    if not path.exists():
        return None
    try:
        status = read_json(path, None)
    except ValueError as exc:
        return {"kind": "unreadable_build_status", "path": str(path), "detail": f"build/status.json is not valid JSON: {exc}"}
    if status is None:
        return None
    if not isinstance(status, dict):
        return {"kind": "unreadable_build_status", "path": str(path), "detail": "build/status.json is not a JSON object"}
    if status.get("tool") != "runsteps":
        return None
    state = status.get("state")
    blocked = status.get("blocked") if isinstance(status.get("blocked"), dict) else {}
    cursor = status.get("cursor") if isinstance(status.get("cursor"), dict) else {}
    last = status.get("last_result") if isinstance(status.get("last_result"), dict) else {}
    queue = status.get("queue") if isinstance(status.get("queue"), dict) else {}
    info = {
        "path": str(path), "tool": status.get("tool"), "state": state, "run_id": status.get("run_id"),
        "blocked": status.get("blocked"), "in_flight_index": cursor.get("in_flight_index"), "in_flight_step_id": cursor.get("in_flight_step_id"),
        "next_index": cursor.get("next_index"), "last_result": last or None,
        "chunk": {"file": queue.get("file"), "sha256": queue.get("sha256"), "total": queue.get("total"), "start_pos": queue.get("start_pos")},
    }
    if state == "blocked" and blocked.get("kind") == "outcome_uncertain":
        info["kind"] = "outcome_uncertain"
        info["detail"] = f"build/status.json (run {status.get('run_id')}) is blocked with outcome_uncertain: {blocked.get('detail') or status.get('message')}"
        return info
    if state == "running" and cursor.get("in_flight_index") is not None:
        info["kind"] = "interrupted_in_flight"
        info["detail"] = f"build/status.json (run {status.get('run_id')}) stopped while step #{cursor.get('in_flight_index')} ({cursor.get('in_flight_step_id')!r}) was in flight; its outcome is unknown"
        return info
    if last.get("outcome") == "unverified":
        info["kind"] = "outcome_uncertain"
        info["detail"] = f"build/status.json (run {status.get('run_id')}) last_result is unverified ({last.get('step_id')!r}); its outcome is unknown"
        return info
    return None


# =========================================================================== chunk executor (reuses runsteps)


def run_chunk(*, workdir, client: BridgeClient, chunk_raw: list, bridge_url: str, reserve: float, stop: StopController,
              busy_timeout_s: float = grow_mod.DEFAULT_BUSY_TIMEOUT_S, busy_poll_s: float = grow_mod.DEFAULT_BUSY_POLL_S,
              http_timeout_s: float = grow_mod.DEFAULT_HTTP_TIMEOUT_S, fsync: bool = True,
              save_confirm_wait_s: float = grow_mod.SAVE_CONFIRM_WAIT_S, save_confirm_timeout_s: float = grow_mod.SAVE_CONFIRM_TIMEOUT_S,
              save_confirm_interval_s: float = grow_mod.SAVE_CONFIRM_INTERVAL_S, chunk_index: int = 0, start_pos: int | None = None) -> dict:
    """Execute one build chunk in-process with runsteps.QueueRunner inside ``<workdir>/build``.
    Returns structured results: exit_code, state, counts, consumed (cursor.next_index relative
    to the chunk start), last_result, blocked, message, status."""
    build_dir = Path(workdir) / "build"
    build_dir.mkdir(parents=True, exist_ok=True)
    try:
        steps = normalize_steps(chunk_raw)
    except SchemaError as exc:
        return {"exit_code": EXIT_USAGE, "state": "failed", "counts": None, "consumed": 0, "next_index": 0, "last_result": None, "blocked": None, "message": f"invalid chunk: {exc}", "status": None}
    raw_bytes = json.dumps(chunk_raw, ensure_ascii=False).encode("utf-8")
    queue_info = {"file": f"chunk@round-{chunk_index}", "sha256": sha256_bytes(raw_bytes), "total": len(steps), "start_pos": start_pos}
    run_id = new_run_id()
    events = EventLog(build_dir, run_id=run_id, tool="runsteps", fsync=fsync, echo=False)
    try:
        events.emit("lock.acquired", detail="in-process build chunk under the autopilot workdir lock", message=f"build chunk {chunk_index}: {len(steps)} step(s) in {build_dir}")
        options = RunnerOptions(
            reserve=reserve, from_index=0, busy_timeout_s=busy_timeout_s, busy_poll_s=busy_poll_s, http_timeout_s=http_timeout_s,
            fsync=fsync, save_confirm_wait_s=save_confirm_wait_s, save_confirm_timeout_s=save_confirm_timeout_s, save_confirm_interval_s=save_confirm_interval_s,
        )
        runner = QueueRunner(workdir=build_dir, client=client, steps=steps, queue_info=queue_info, options=options, events=events, stop=stop, bridge_url=bridge_url)
        try:
            code = runner.run()
        except KeyboardInterrupt:
            code = runner._finish("cancelled", EXIT_CANCELLED, "interrupted (KeyboardInterrupt); in-flight request had already returned")
        except Exception as exc:  # noqa: BLE001 - structured failure for the caller
            detail = f"{type(exc).__name__}: {exc}"
            try:
                events.emit("internal.error", level="error", error=detail, traceback=traceback.format_exc()[-2000:])
                runner.status["state"] = "failed"
                runner.status["message"] = f"internal error: {detail}"
                runner.status["cursor"]["in_flight_index"] = None
                runner.status["cursor"]["in_flight_step_id"] = None
                runner.status["finished_at"] = now_iso()
                runner.persist()
            except Exception:
                pass
            return {"exit_code": EXIT_INTERNAL, "state": "failed", "counts": None, "consumed": 0, "next_index": 0, "last_result": None, "blocked": None, "message": f"internal error: {detail}", "status": None}
        status = runner.final_status or runner.status
        cursor = status.get("cursor") if isinstance(status.get("cursor"), dict) else {}
        nxt = cursor.get("next_index")
        consumed = int(nxt) if isinstance(nxt, int) and nxt >= 0 else 0
        consumed = min(len(steps), consumed)
        return {
            "exit_code": code, "state": status.get("state"), "counts": status.get("counts"), "consumed": consumed, "next_index": nxt,
            "last_result": status.get("last_result"), "blocked": status.get("blocked"), "message": status.get("message"), "status": status,
            "build_dir": str(build_dir), "run_id": run_id,
        }
    finally:
        events.close()


# =========================================================================== tiles phase


def tiles_phase(*, client: BridgeClient, state: dict, options, workdir: Path, queue_path: Path, centroid: tuple[float, float] | None,
                stop: StopController, emit) -> dict:
    """Plan road grids for owned tiles that have no road network yet; with --apply insert the
    new steps at ``queue[pos:]`` and persist queue.json / tiles_done.json."""
    result: dict = {"checked": 0, "with_roads": 0, "queued": [], "already_queued": [], "insufficient": [], "new_steps": 0, "warnings": []}
    emit("autopilot.phase", phase="tiles", message="scanning owned tiles for missing road grids")
    try:
        body = client.get("/city/tiles/list", {"owned": "owned", "limit": 1000, "features": "false"}, timeout_s=options.http_timeout_s)
    except BridgeError as err:
        raise GrowStop("blocked", EXIT_BLOCKED, f"GET /city/tiles/list failed: {err}", blocked_kind="snapshot_failed")
    except BridgeUnreachable as exc:
        raise GrowStop("failed", EXIT_PREFLIGHT, f"GET /city/tiles/list: {exc}")
    tiles = [t for t in (body.get("tiles") if isinstance(body, dict) else []) or [] if isinstance(t, dict) and isinstance(t.get("bounds"), dict)]
    total_matches = _num(body.get("totalMatches"), len(tiles)) if isinstance(body, dict) else len(tiles)
    if total_matches is not None and total_matches > len(tiles):
        result["warnings"].append({"code": "tiles_truncated", "totalMatches": total_matches, "returned": len(tiles)})
    if centroid is None:
        centroid = tile_centroid(tiles)
    if centroid is None:
        centroid = (0.0, 0.0)
    # existing roads over the owned extent (GET only)
    bounds_list = []
    for t in tiles:
        b = t["bounds"]
        vals = [_num(b.get(k)) for k in ("minX", "maxX", "minZ", "maxZ")]
        if None not in vals:
            bounds_list.append(vals)
    midpoints: list[tuple[float, float]] = []
    if bounds_list:
        pad = 120.0
        extent = {"x0": min(v[0] for v in bounds_list) - pad, "z0": min(v[2] for v in bounds_list) - pad, "x1": max(v[1] for v in bounds_list) + pad, "z1": max(v[3] for v in bounds_list) + pad}
        try:
            rr = collect_roads(client, extent, graph_step=1000.0, warnings=result["warnings"], timeout_s=options.http_timeout_s)
        except BridgeUnreachable as exc:
            raise GrowStop("failed", EXIT_PREFLIGHT, f"bridge connection failed while sampling roads for tiles: {exc}")
        for r in rr["roads"]:
            m = r.get("mid") or {}
            mx, mz = _num(m.get("x")), _num(m.get("z"))
            if mx is not None and mz is not None:
                midpoints.append((float(mx), float(mz)))
        result["roads_sampled"] = {"source": rr.get("source"), "count": len(rr["roads"])}
    done_path = workdir / "tiles_done.json"
    try:
        done_doc = read_json(done_path, None)
    except ValueError as exc:
        emit("warn", level="warn", message=f"tiles_done.json unreadable ({exc}); starting a fresh record")
        done_doc = None
    if not isinstance(done_doc, dict) or not isinstance(done_doc.get("tiles"), dict):
        done_doc = {"schema": TILES_SCHEMA, "tiles": {}}
    existing_ids = set()
    for i, st in enumerate(state["queue"]):
        if isinstance(st, dict):
            existing_ids.add(str(st.get("id") or f"s{i:04d}"))
    new_steps: list[dict] = []
    updated = False
    planned_tile_info: dict = {}
    for t in tiles:
        result["checked"] += 1
        b = t["bounds"]
        try:
            min_x, max_x, min_z, max_z = float(b["minX"]), float(b["maxX"]), float(b["minZ"]), float(b["maxZ"])
        except (KeyError, TypeError, ValueError):
            continue
        key = f"{min_x:.0f},{min_z:.0f}"
        rec = done_doc["tiles"].get(key) if isinstance(done_doc["tiles"].get(key), dict) else None
        if rec and rec.get("status") in ("queued", "insufficient_size"):
            if rec.get("status") == "queued":
                result["already_queued"].append(key)
            else:
                result["insufficient"].append(key)
            continue
        x0, x1 = min_x + TILE_INSET_M, max_x - TILE_INSET_M
        z_low, z_high = min_z + TILE_INSET_M, max_z - TILE_INSET_M
        inside = sum(1 for mx, mz in midpoints if x0 <= mx <= x1 and z_low <= mz <= z_high)
        if inside >= TILE_MIN_ROAD_MIDPOINTS:
            result["with_roads"] += 1
            if not (rec and rec.get("status") == "done" and rec.get("roads_inside") == inside):
                done_doc["tiles"][key] = {"status": "done", "roads_inside": inside, "at": now_iso()}
                updated = True
            continue
        cols = int((x1 - x0) // GRID_BLOCK_M)
        rows = int((z_high - z_low) // GRID_BLOCK_M)
        if cols < 1 or rows < 1:
            done_doc["tiles"][key] = {"status": "insufficient_size", "at": now_iso(), "roads_inside": inside}
            updated = True
            result["insufficient"].append(key)
            continue
        if not options.road:
            result["warnings"].append({"code": "no_road_prefab", "message": "no grid road prefab configured; tile grids skipped"})
            continue
        gx0 = float(_clean(x0))
        gz0 = float(_clean(z_high))
        prefix = f"tile-{key.replace(',', '-').replace('.', '_')}"
        grid = build_grid_roads(x0=gx0, z0=gz0, cols=cols, rows=rows, block=GRID_BLOCK_M, road=options.road, axis_mode="connect", max_segment=GRID_MAX_SEGMENT_M, snap=GRID_SNAP, prefix=prefix)
        for st in grid["steps"]:
            sid = st["id"]
            n = 2
            while sid in existing_ids:
                sid = f"{st['id']}-{n}"
                n += 1
            st["id"] = sid
            existing_ids.add(sid)
            new_steps.append(st)
        rec_new = {"status": "queued", "at": now_iso(), "cols": cols, "rows": rows, "steps": len(grid["steps"]), "grid_origin": {"x0": gx0, "z0": gz0}, "road": options.road, "roads_inside_before": inside}
        result["queued"].append(key)
        planned_tile_info[key] = rec_new
        if options.apply:
            done_doc["tiles"][key] = rec_new
            updated = True
    result["new_steps"] = len(new_steps)
    if new_steps:
        new_sorted = sorted(new_steps, key=lambda st: (round(math.hypot(_step_midpoint(st)[0] - centroid[0], _step_midpoint(st)[1] - centroid[1]), 3), st["id"]))
        pos = int(state["pos"])
        if options.apply:
            combined = list(state["queue"][:pos]) + new_sorted + list(state["queue"][pos:])
            try:
                normalize_steps(combined)
            except SchemaError as exc:
                raise GrowStop("failed", EXIT_INTERNAL, f"queue after tile-grid insertion fails step schema validation: {exc}")
            atomic_write_json(queue_path, combined, fsync=options.fsync, indent=2)
            state["queue"] = combined
            emit("autopilot.tiles", queued=len(result["queued"]), new_steps=len(new_steps), pos=pos, message=f"queued {len(new_steps)} road step(s) for {len(result['queued'])} tile(s) at queue.pos={pos}")
        else:
            result["would_queue"] = [{"tile": k, **planned_tile_info[k]} for k in result["queued"] if k in planned_tile_info]
            emit("autopilot.tiles.plan", queued=len(result["queued"]), new_steps=len(new_steps), message=f"dry-run: would queue {len(new_steps)} road step(s) for {len(result['queued'])} tile(s); queue.json untouched")
    if options.apply and updated:
        atomic_write_json(done_path, done_doc, fsync=options.fsync)
    return result


# =========================================================================== options / CLI


class AutopilotOptions:
    def __init__(self, **kw):
        self.queue_path = Path(kw["queue_path"])
        self.build_threshold = float(kw.get("build_threshold", DEFAULT_BUILD_THRESHOLD))
        self.reserve = float(kw.get("reserve", DEFAULT_RESERVE))
        self.chunk = int(kw.get("chunk", DEFAULT_CHUNK))
        self.pause = float(kw.get("pause", DEFAULT_PAUSE_S))
        self.grow_every = int(kw.get("grow_every", DEFAULT_GROW_EVERY))
        self.grow_mode = kw.get("grow_mode", "full")
        self.tiles_every = int(kw.get("tiles_every", DEFAULT_TILES_EVERY))
        self.checkpoint_every = int(kw.get("checkpoint_every", DEFAULT_CHECKPOINT_EVERY))
        self.busy_cooldown_s = float(kw.get("busy_cooldown_s", DEFAULT_BUSY_COOLDOWN_S))
        self.busy_timeout_s = float(kw.get("busy_timeout_s", grow_mod.DEFAULT_BUSY_TIMEOUT_S))
        self.busy_poll_s = float(kw.get("busy_poll_s", grow_mod.DEFAULT_BUSY_POLL_S))
        self.http_timeout_s = float(kw.get("http_timeout_s", grow_mod.DEFAULT_HTTP_TIMEOUT_S))
        sp = kw.get("speed")
        if sp is not None:
            sp = float(sp)
            sp = int(sp) if sp.is_integer() else sp
        self.speed = sp
        self.max_rounds = int(kw.get("max_rounds", DEFAULT_MAX_ROUNDS))
        self.apply = bool(kw.get("apply", False))
        self.allow_uncertain_replay = bool(kw.get("allow_uncertain_replay", False))
        self.fsync = bool(kw.get("fsync", True))
        self.road = kw.get("road") or DEFAULT_ROAD
        self.profile_path = kw.get("profile_path")

    def summary(self) -> dict:
        return {
            "build_threshold": self.build_threshold, "reserve": self.reserve, "chunk": self.chunk, "pause": self.pause, "grow_every": self.grow_every,
            "grow_mode": self.grow_mode, "tiles_every": self.tiles_every, "checkpoint_every": self.checkpoint_every, "busy_cooldown_s": self.busy_cooldown_s,
            "busy_timeout_s": self.busy_timeout_s, "http_timeout_s": self.http_timeout_s, "speed": self.speed if self.speed is not None else "keep",
            "max_rounds": self.max_rounds, "apply": self.apply, "dry_run": not self.apply, "allow_uncertain_replay": self.allow_uncertain_replay, "road": self.road, "profile": self.profile_path,
        }


def build_parser(prog: str = "autopilot") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Single-process autopilot that alternates grow rounds with an external build queue run through runsteps. DRY-RUN BY DEFAULT (--apply to execute; long runs need --apply and explicit --max-rounds 0). Also provides the 'add' subcommand to append validated steps to the queue.",
    )
    add_bridge_args(parser)
    parser.add_argument("command", nargs="?", choices=("run", "add"), default="run", help="'run' (default) executes the autopilot loop; 'add FILE' appends a validated steps JSON file to the queue")
    parser.add_argument("file", nargs="?", default=None, help="Steps JSON file for the 'add' subcommand")
    parser.add_argument("--queue", default=None, metavar="FILE", help="Build queue JSON (default: <workdir>/queue.json); missing file = empty queue")
    parser.add_argument("--build-threshold", type=float, default=DEFAULT_BUILD_THRESHOLD, metavar="N", help=f"Run a build chunk only while money > this (default {DEFAULT_BUILD_THRESHOLD})")
    parser.add_argument("--reserve", type=float, default=DEFAULT_RESERVE, metavar="N", help=f"Cash reserve passed to runsteps and grow (default {DEFAULT_RESERVE})")
    parser.add_argument("--chunk", type=int, default=DEFAULT_CHUNK, metavar="N", help=f"Steps per build chunk, 1-100 (default {DEFAULT_CHUNK})")
    parser.add_argument("--pause", type=float, default=DEFAULT_PAUSE_S, metavar="S", help=f"Seconds without any bridge command after each round (default {DEFAULT_PAUSE_S:g}; not slept in dry-run)")
    parser.add_argument("--grow-every", type=int, default=DEFAULT_GROW_EVERY, metavar="N", help=f"Run a grow round every N rounds (default {DEFAULT_GROW_EVERY})")
    parser.add_argument("--grow-mode", choices=("full", "light"), default="full", help="Mode passed to grow (default full)")
    parser.add_argument("--tiles-every", type=int, default=DEFAULT_TILES_EVERY, metavar="N", help=f"Plan road grids for owned tiles on rounds 1, 1+N, 1+2N, ... where N is this value; 0 disables (default {DEFAULT_TILES_EVERY})")
    parser.add_argument("--checkpoint-every", type=int, default=DEFAULT_CHECKPOINT_EVERY, metavar="N", help=f"Save as auto-r<round> every N rounds; 0 disables (default {DEFAULT_CHECKPOINT_EVERY})")
    parser.add_argument("--busy-cooldown-s", type=float, default=DEFAULT_BUSY_COOLDOWN_S, metavar="S", help=f"After a tool_busy chunk, seconds with no bridge commands before re-checking tools (default {DEFAULT_BUSY_COOLDOWN_S:g})")
    parser.add_argument("--busy-timeout-s", type=float, default=grow_mod.DEFAULT_BUSY_TIMEOUT_S, metavar="S", help=f"Busy-wait timeout passed to runsteps/grow (default {grow_mod.DEFAULT_BUSY_TIMEOUT_S:g})")
    parser.add_argument("--busy-poll-s", type=float, default=grow_mod.DEFAULT_BUSY_POLL_S, metavar="S", help=f"Busy poll interval passed to runsteps/grow (default {grow_mod.DEFAULT_BUSY_POLL_S:g})")
    parser.add_argument("--http-timeout-s", type=float, default=grow_mod.DEFAULT_HTTP_TIMEOUT_S, metavar="S", help=f"Socket timeout for writes (default {grow_mod.DEFAULT_HTTP_TIMEOUT_S:g})")
    parser.add_argument("--speed", default="keep", metavar="keep|N", help="'keep' (default) never touches simulation speed; an explicit number 1-8 sets it before grow rounds and after checkpoints (only with --apply)")
    parser.add_argument("--profile", default=None, metavar="FILE", help="Profile JSON passed to grow; its roads.grid is the default grid road name")
    parser.add_argument("--road", default=None, metavar="NAME", help=f"Road prefab name for tile grids (default: profile roads.grid or {DEFAULT_ROAD!r})")
    parser.add_argument("--max-rounds", type=int, default=DEFAULT_MAX_ROUNDS, metavar="N", help=f"Number of autopilot rounds; default {DEFAULT_MAX_ROUNDS}; 0 = run until STOP (only with --apply)")
    # grow pass-throughs
    parser.add_argument("--demand-threshold", type=float, default=grow_mod.DEFAULT_DEMAND_THRESHOLD, metavar="N", help="Passed to grow: buildingDemand threshold for zone selection")
    parser.add_argument("--jobs-unemployment", type=float, default=grow_mod.DEFAULT_JOBS_UNEMPLOYMENT, metavar="PCT", help="Passed to grow: unemployment rate in percent, strictly above which jobs mode is used")
    parser.add_argument("--tiles-batch", type=int, default=grow_mod.DEFAULT_TILES_BATCH, metavar="N", help="Passed to grow: max tiles bought per grow round")
    parser.add_argument("--allow-water-actions", action="store_true", help="Passed to grow: allow pump/outlet placement from profile candidate sites")
    parser.add_argument("--min-build-budget", type=float, default=grow_mod.DEFAULT_MIN_BUILD_BUDGET, metavar="N", help="Passed to grow: free cash required before placing a service building")
    parser.add_argument("--max-import-fees", type=float, default=0.0, metavar="N", help="Passed to grow: monthly import fee threshold for the discretionary-spending gate")
    parser.add_argument("--min-monthly-balance", type=float, default=0.0, metavar="N", help="Passed to grow: hard monthly balance gate")
    parser.add_argument("--max-critical-alerts", type=int, default=0, metavar="N", help="Passed to grow: hard critical-alert gate")
    parser.add_argument("--max-placements-per-key", type=int, default=grow_mod.DEFAULT_MAX_PLACEMENTS_PER_KEY, metavar="N", help="Passed to grow")
    parser.add_argument("--max-site-attempts", type=int, default=grow_mod.DEFAULT_MAX_SITE_ATTEMPTS, metavar="N", help="Passed to grow")
    parser.add_argument("--save-confirm-wait-s", type=float, default=grow_mod.SAVE_CONFIRM_WAIT_S, metavar="S", help="Passed to runsteps/grow save confirmation")
    parser.add_argument("--save-confirm-timeout-s", type=float, default=grow_mod.SAVE_CONFIRM_TIMEOUT_S, metavar="S", help="Passed to runsteps/grow save confirmation")
    parser.add_argument("--save-confirm-interval-s", type=float, default=grow_mod.SAVE_CONFIRM_INTERVAL_S, metavar="S", help="Passed to runsteps/grow save confirmation")
    parser.add_argument("--apply", action="store_true", help="ACTUALLY execute grow writes and build chunks (default is a read-only dry run)")
    parser.add_argument("--allow-uncertain-replay", action="store_true", help="ESCAPE HATCH, default off (only meaningful with --apply): deliberately replay build-chunk writes after the previous chunk ended in an unresolved uncertain state (build/status.json blocked outcome_uncertain or interrupted in flight). Without it such a rerun is refused with exit 4 and zero requests. Only pass it after verifying the game state with read-only endpoints; the replay is flagged in events/logs/status")
    parser.add_argument("--dry-run", action="store_true", help="Explicit dry run (already the default; mutually exclusive with --apply)")
    parser.add_argument("--no-fsync", action="store_true", help="Skip fsync for status/events/queue writes")
    return parser


def _validate_run(parser, args) -> float | None:
    if args.apply and args.dry_run:
        parser.error("--apply and --dry-run are mutually exclusive")
    if not (1 <= args.chunk <= 100):
        parser.error("--chunk must be between 1 and 100")
    if not (math.isfinite(args.pause) and args.pause >= 0):
        parser.error("--pause must be >= 0")
    if args.grow_every < 1:
        parser.error("--grow-every must be >= 1")
    if not (0 <= args.tiles_every <= 100000):
        parser.error("--tiles-every must be >= 0")
    if not (0 <= args.checkpoint_every <= 100000):
        parser.error("--checkpoint-every must be >= 0")
    if not (math.isfinite(args.busy_cooldown_s) and args.busy_cooldown_s >= 0):
        parser.error("--busy-cooldown-s must be >= 0")
    if not (math.isfinite(args.busy_timeout_s) and args.busy_timeout_s >= 0):
        parser.error("--busy-timeout-s must be >= 0")
    if not (math.isfinite(args.busy_poll_s) and args.busy_poll_s > 0):
        parser.error("--busy-poll-s must be > 0")
    if not (math.isfinite(args.http_timeout_s) and args.http_timeout_s > 0):
        parser.error("--http-timeout-s must be > 0")
    if not (math.isfinite(args.build_threshold) and args.build_threshold >= 0):
        parser.error("--build-threshold must be >= 0")
    if not (math.isfinite(args.reserve) and args.reserve >= 0):
        parser.error("--reserve must be >= 0")
    if not (0 <= args.max_rounds <= 1000000):
        parser.error("--max-rounds must be >= 0 (0 = until STOP)")
    if args.max_rounds == 0 and not args.apply:
        parser.error("--max-rounds 0 (infinite) requires --apply; dry-run needs a finite --max-rounds")
    for name in ("save_confirm_wait_s", "save_confirm_timeout_s", "save_confirm_interval_s"):
        if not (math.isfinite(getattr(args, name)) and getattr(args, name) >= 0):
            parser.error(f"--{name.replace('_', '-')} must be >= 0")
    if args.save_confirm_interval_s <= 0:
        parser.error("--save-confirm-interval-s must be > 0")
    speed = None
    if str(args.speed).strip().lower() != "keep":
        try:
            speed = float(args.speed)
        except ValueError:
            parser.error("--speed must be 'keep' or a number between 1 and 8")
        if not (math.isfinite(speed) and 1.0 <= speed <= 8.0):
            parser.error("--speed must be 'keep' or a number between 1 and 8")
    return speed


def _cmd_add(parser, args) -> int:
    if not args.file:
        parser.error("autopilot add requires a steps JSON file: autopilot --workdir DIR --queue queue.json add <file.json>")
    try:
        workdir = resolve_workdir(args.workdir, create=True)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    queue_path = Path(args.queue).expanduser().resolve() if args.queue else workdir / "queue.json"
    try:
        new_text = Path(args.file).read_text(encoding="utf-8-sig")
    except OSError as exc:
        print_error("autopilot add", f"cannot read {args.file}: {exc}")
        return EXIT_USAGE
    try:
        new_raw, _new_norm = parse_steps_text(new_text, source=str(args.file))
    except QueueFileError as exc:
        print_error("autopilot add", str(exc))
        return EXIT_USAGE
    existing: list = []
    if queue_path.exists():
        try:
            existing = load_queue_file(queue_path)
        except QueueFileError as exc:
            print_error("autopilot add", str(exc))
            return EXIT_USAGE
    combined = list(existing) + list(new_raw)
    try:
        normalize_steps(combined)
    except SchemaError as exc:
        print_error("autopilot add", f"appending would make the queue invalid (duplicate ids?): {exc}")
        return EXIT_USAGE
    try:
        atomic_write_json(queue_path, combined, fsync=True, indent=2)
    except OSError as exc:
        print_error("autopilot add", f"cannot write queue {queue_path}: {exc}")
        return EXIT_INTERNAL
    summary = {"schema": "cs2-helpers/autopilot-add-v1", "ok": True, "queue": str(queue_path), "added": len(new_raw), "total": len(combined), "queue.pos_touched": False}
    if args.json:
        print_json(summary)
    else:
        print(f"autopilot add: appended {len(new_raw)} step(s) to {queue_path} (total {len(combined)}); queue.pos untouched")
    return EXIT_OK


def _set_phase(status: dict, phase: str, message: str, *, state: str = "running") -> None:
    status["tool_specific"]["phase"] = phase
    status["state"] = state
    status["message"] = message
    status["updated_at"] = now_iso()


def format_human(status: dict, workdir) -> str:
    ts = status.get("tool_specific") or {}
    lines = [f"autopilot {status.get('run_id')}: {status.get('state')} - {status.get('message')}"]
    lines.append(f"  phase={ts.get('phase')} rounds_done={ts.get('autopilot_round', 0)}/{ts.get('max_rounds')} grow_rounds={ts.get('grow_rounds_done', 0)} build_steps_done={ts.get('build_steps_done', 0)} queue_pos={ts.get('queue_pos')}/{ts.get('queue_total')} apply={ts.get('apply')}")
    if ts.get("last_grow_round"):
        g = ts["last_grow_round"]
        lines.append(f"  last grow: round {g.get('round')} state={g.get('state')} exit={g.get('exit_code')} file={g.get('round_file')}")
    if ts.get("last_chunk"):
        c = ts["last_chunk"]
        lines.append(f"  last chunk: round {c.get('round')} pos={c.get('pos')} size={c.get('size')} consumed={c.get('consumed')} exit={c.get('exit_code')} state={c.get('state')} counts={c.get('counts')}")
    if ts.get("last_tiles"):
        t = ts["last_tiles"]
        lines.append(f"  tiles: checked={t.get('checked')} with_roads={t.get('with_roads')} queued={len(t.get('queued') or [])} new_steps={t.get('new_steps')}")
    if isinstance(status.get("blocked"), dict):
        lines.append(f"  blocked: kind={status['blocked'].get('kind')} detail={str(status['blocked'].get('detail'))[:200]}")
    for w in ts.get("warnings") or []:
        lines.append(f"  warning [{w.get('code')}] {w.get('message')}")
    lines.append(f"  status: {Path(workdir) / 'status.json'}   queue: {ts.get('queue_file')}")
    return "\n".join(lines)


def run_cli(argv=None, *, prog: str = "autopilot") -> int:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    if args.command == "add":
        return _cmd_add(parser, args)
    speed = _validate_run(parser, args)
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
            profile = grow_mod.load_profile(args.profile)
        except ValueError as exc:
            parser.error(f"invalid --profile: {exc}")
    queue_path = Path(args.queue).expanduser().resolve() if args.queue else workdir / "queue.json"
    try:
        queue_raw = load_queue_file(queue_path)
    except QueueFileError as exc:
        print_error(prog, str(exc))
        return EXIT_USAGE
    try:
        client = BridgeClient(bridge_url, timeout_s=args.http_timeout_s)
    except ValueError as exc:
        parser.error(str(exc))
    road = args.road or ((profile or {}).get("roads") or {}).get("grid") or DEFAULT_ROAD
    if not str(road).strip():
        road = DEFAULT_ROAD
    options = AutopilotOptions(
        queue_path=queue_path, build_threshold=args.build_threshold, reserve=args.reserve, chunk=args.chunk, pause=args.pause,
        grow_every=args.grow_every, grow_mode=args.grow_mode, tiles_every=args.tiles_every, checkpoint_every=args.checkpoint_every,
        busy_cooldown_s=args.busy_cooldown_s, busy_timeout_s=args.busy_timeout_s, busy_poll_s=args.busy_poll_s, http_timeout_s=args.http_timeout_s,
        speed=speed, max_rounds=args.max_rounds, apply=args.apply, allow_uncertain_replay=bool(args.allow_uncertain_replay), fsync=not args.no_fsync, road=road, profile_path=args.profile,
    )
    grow_options = GrowOptions(
        rounds=1, reserve=args.reserve, mode=args.grow_mode, profile=profile, sleep_s=0.0, speed=speed, checkpoint_every=0,
        demand_threshold=args.demand_threshold, jobs_unemployment=args.jobs_unemployment, tiles_batch=args.tiles_batch,
        allow_water_actions=bool(args.allow_water_actions), min_build_budget=args.min_build_budget, max_import_fees=args.max_import_fees,
        min_monthly_balance=args.min_monthly_balance, max_critical_alerts=args.max_critical_alerts, max_placements_per_key=args.max_placements_per_key,
        max_site_attempts=args.max_site_attempts, busy_timeout_s=args.busy_timeout_s, busy_poll_s=args.busy_poll_s, http_timeout_s=args.http_timeout_s,
        save_confirm_wait_s=args.save_confirm_wait_s, save_confirm_timeout_s=args.save_confirm_timeout_s, save_confirm_interval_s=args.save_confirm_interval_s,
        fsync=not args.no_fsync, apply=args.apply, checkpoint_prefix="auto",
    )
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
    status = new_status(TOOL, run_id, params=options.summary(), queue={"file": str(queue_path), "sha256": sha256_bytes(json.dumps(queue_raw, ensure_ascii=False).encode("utf-8")), "total": len(queue_raw)})
    status["tool_specific"] = {
        "phase": "starting", "dry_run": not options.apply, "apply": options.apply, "autopilot_round": 0, "max_rounds": options.max_rounds,
        "grow_rounds_done": 0, "build_steps_done": 0, "chunks_done": 0, "queue_pos": 0, "queue_total": len(queue_raw), "queue_file": str(queue_path),
        "grow_rounds": [], "warnings": [],
    }
    status_path = workdir / "status.json"
    pos_path = workdir / "queue.pos"
    state = {"queue": list(queue_raw), "pos": 0}
    final_code = EXIT_OK
    try:
        stop.install()
        events = EventLog(workdir, run_id=run_id, tool=TOOL, fsync=options.fsync, echo=True)
        emit = events.emit
        emit("lock.acquired", pid=os.getpid(), stale_taken=lock.stale_taken is not None, message=f"lock acquired for {TOOL} in {workdir}")
        if lock.stale_taken is not None:
            emit("lock.stale_taken", level="warn", stale_pid=lock.stale_taken.get("pid"), stale_tool=lock.stale_taken.get("tool"), message=f"took over stale lock from pid {lock.stale_taken.get('pid')} ({lock.stale_taken.get('tool')})")
        pos, pos_note = read_queue_pos(pos_path, len(state["queue"]), emit=emit)
        state["pos"] = pos
        status["tool_specific"]["queue_pos"] = pos
        if pos_note:
            status["tool_specific"]["warnings"].append({"code": "queue_pos", "message": pos_note})
        status["cursor"]["next_index"] = pos
        # ---- unresolved uncertain build state: refuse (apply) / warn (dry-run) ---------------------
        pending_uncertain = pending_uncertain_in_build(workdir)
        if pending_uncertain is not None:
            status["tool_specific"]["uncertain_gate"] = {"refused": False, "replay_allowed": False, "replayed": False, "pending": pending_uncertain}
            if options.apply and not options.allow_uncertain_replay:
                final_code = EXIT_BLOCKED
                status["state"] = "blocked"
                status["blocked"] = {"kind": "outcome_uncertain", "since": now_iso(), "detail": pending_uncertain["detail"]}
                status["message"] = (
                    f"refusing to run: {pending_uncertain['detail']}. No request was sent. Verify the game state with read-only endpoints first; "
                    "then either rerun with --allow-uncertain-replay to deliberately replay the uncertain write(s), or skip them by advancing queue.pos "
                    "and clearing build/status.json only after manual verification."
                )
                status["tool_specific"]["uncertain_gate"]["refused"] = True
                status["tool_specific"]["phase"] = "refused_uncertain"
                status["finished_at"] = now_iso()
                status["updated_at"] = status["finished_at"]
                atomic_write_json(status_path, status, fsync=options.fsync)
                emit("autopilot.uncertain_refused", level="warn", kind=pending_uncertain["kind"], pending=pending_uncertain, blocked=status["blocked"], message=status["message"])
                emit("run.end", state="blocked", exit_code=EXIT_BLOCKED, message=status["message"])
                if args.json:
                    print_json(status)
                else:
                    print(format_human(status, workdir))
                return EXIT_BLOCKED
            if options.apply and options.allow_uncertain_replay:
                status["tool_specific"]["uncertain_gate"].update({"replay_allowed": True, "replay_flag": "--allow-uncertain-replay"})
                emit("autopilot.uncertain_replay_allowed", level="warn", kind=pending_uncertain["kind"], pending=pending_uncertain, message=f"--allow-uncertain-replay given: the next build chunk will REPLAY the unresolved uncertain write(s) recorded in {pending_uncertain['path']} ({pending_uncertain['kind']}); this is a deliberate manual-confirmation replay")
            else:
                status["tool_specific"]["warnings"].append({"code": "uncertain_build_pending", "message": pending_uncertain["detail"] + "; --apply would refuse to run until the uncertain state is resolved or --allow-uncertain-replay is given (dry-run sends no writes)"})
                emit("autopilot.uncertain_pending", level="warn", kind=pending_uncertain["kind"], pending=pending_uncertain, message=pending_uncertain["detail"] + " (dry-run: plan only, nothing refused)")
        status["state"] = "running"
        status["message"] = f"starting autopilot ({'apply' if options.apply else 'dry-run'}, max_rounds={options.max_rounds})"
        status["updated_at"] = now_iso()
        atomic_write_json(status_path, status, fsync=options.fsync)
        emit("run.start", max_rounds=options.max_rounds, apply=options.apply, dry_run=not options.apply, queue=str(queue_path), queue_total=len(state["queue"]), queue_pos=pos, grow_every=options.grow_every, tiles_every=options.tiles_every, checkpoint_every=options.checkpoint_every, chunk=options.chunk, message=f"run {run_id}: autopilot ({'APPLY' if options.apply else 'DRY-RUN'}), queue {pos}/{len(state['queue'])}")

        def persist():
            status["cursor"]["next_index"] = state["pos"]
            status["tool_specific"]["queue_pos"] = state["pos"]
            status["tool_specific"]["queue_total"] = len(state["queue"])
            status["tool_specific"]["autopilot_round"] = round_no
            status["updated_at"] = now_iso()
            atomic_write_json(status_path, status, fsync=options.fsync)

        round_no = 0
        stop_now = False
        while True:
            if options.max_rounds > 0 and round_no >= options.max_rounds:
                break
            round_no += 1
            if stop.requested():
                final_code = EXIT_CANCELLED
                status["state"] = "cancelled"; status["message"] = f"stop requested before round {round_no}"
                emit("run.cancel", level="warn", detail="stop_before_round", message=status["message"])
                break
            # ---- checkpoint -------------------------------------------------------------------------------
            if options.checkpoint_every > 0 and round_no % options.checkpoint_every == 0:
                cp_name = f"auto-r{round_no}"
                _set_phase(status, "checkpoint", f"round {round_no}: checkpoint save {cp_name}")
                persist()
                emit("autopilot.phase", phase="checkpoint", round=round_no, message=f"round {round_no}: checkpoint save {cp_name}")
                if options.apply:
                    try:
                        sres = run_save_step(workdir=workdir, client=client, name=cp_name, stop=stop, options=grow_options, suffix=f"auto-r{round_no}", emit=emit)
                    except GrowStop as gs:
                        final_code = gs.exit_code
                        status["state"] = gs.state; status["message"] = gs.message
                        status["blocked"] = {"kind": gs.blocked_kind, "since": now_iso(), "detail": gs.detail or gs.message} if gs.blocked_kind else None
                        emit("run.end", state=status["state"], exit_code=final_code, message=status["message"])
                        persist(); break
                    status["tool_specific"]["last_checkpoint"] = {"round": round_no, "name": cp_name, "detail": sres.get("detail"), "run_id": sres.get("run_id")}
                    if sres.get("detail") == "save_unconfirmed":
                        status["tool_specific"]["warnings"].append({"code": "save_unconfirmed", "message": f"save '{cp_name}' was accepted but not confirmed within the window"})
                    if options.speed is not None:
                        try:
                            guarded_post(client, "/sim/control", {"speed": options.speed}, stop=stop, emit=emit, busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, timeout_s=options.http_timeout_s)
                        except grow_mod.WriteCancelled:
                            final_code = EXIT_CANCELLED; status["state"] = "cancelled"; status["message"] = "stop requested after checkpoint save"; emit("run.end", state="cancelled", exit_code=final_code, message=status["message"]); persist(); break
                        except grow_mod.WriteRejected as rej:
                            final_code = EXIT_FAILED; status["state"] = "failed"; status["message"] = f"POST /sim/control after checkpoint rejected: {rej.error}"; emit("run.end", state="failed", exit_code=final_code, message=status["message"]); persist(); break
                        except grow_mod.WriteBusy as busy:
                            final_code = EXIT_BLOCKED; status["state"] = "blocked"; status["blocked"] = {"kind": "tool_busy", "since": now_iso(), "detail": busy.detail}; status["message"] = f"bridge tool busy after checkpoint: {busy.detail}"; emit("run.end", state="blocked", exit_code=final_code, message=status["message"]); persist(); break
                        except (grow_mod.WriteUncertain, grow_mod.WriteNoCity, grow_mod.WriteUnreachable) as exc:
                            final_code = EXIT_BLOCKED if isinstance(exc, grow_mod.WriteUncertain) else EXIT_PREFLIGHT
                            status["state"] = "blocked" if final_code == EXIT_BLOCKED else "failed"; status["blocked"] = {"kind": "outcome_uncertain", "since": now_iso(), "detail": str(exc)} if final_code == EXIT_BLOCKED else None; status["message"] = f"simulation speed after checkpoint not confirmed: {exc}"; emit("run.end", state=status["state"], exit_code=final_code, message=status["message"]); persist(); break
                else:
                    status["tool_specific"]["last_checkpoint"] = {"round": round_no, "name": cp_name, "planned": True, "detail": "would save"}
                    emit("autopilot.checkpoint.plan", round=round_no, name=cp_name, message=f"dry-run: would POST /game/save?name={cp_name} then poll /game/saves")
            # ---- grow -------------------------------------------------------------------------------------
            if round_no % options.grow_every == 0:
                _set_phase(status, "grow", f"round {round_no}: grow ({'apply' if options.apply else 'dry-run'})")
                persist()
                emit("autopilot.phase", phase="grow", round=round_no, message=f"round {round_no}: grow ({'apply' if options.apply else 'dry-run'})")
                round_file = workdir / "rounds" / f"auto-r{round_no}.json"
                try:
                    gres = grow_mod.run_round(round_no=round_no, rounds_total=round_no, workdir=workdir, client=client, options=grow_options, stop=stop, emit=emit, bridge_url=bridge_url, run_id=run_id, round_file=round_file, manage_status=False)
                except Exception as exc:  # noqa: BLE001 - run_round should not raise; be safe
                    gres = {"state": "failed", "exit_code": EXIT_INTERNAL, "message": f"grow round crashed: {type(exc).__name__}: {exc}", "blocked": None, "round": {}}
                status["tool_specific"]["grow_rounds_done"] = status["tool_specific"].get("grow_rounds_done", 0) + 1
                status["tool_specific"]["grow_rounds"].append({"round": round_no, "state": gres.get("state"), "exit_code": gres.get("exit_code"), "round_file": gres.get("round_file"), "message": gres.get("message"), "would_stop": (gres.get("round") or {}).get("would_stop")})
                status["tool_specific"]["last_grow_round"] = status["tool_specific"]["grow_rounds"][-1]
                status["last_result"] = {"kind": "grow", "round": round_no, "state": gres.get("state"), "exit_code": gres.get("exit_code"), "message": gres.get("message")}
                status["counts"]["complete"] += sum(1 for a in (gres.get("round") or {}).get("actions", []) if a.get("ok") or (a.get("planned") and not a.get("skipped")))
                if gres.get("exit_code") != EXIT_OK:
                    final_code = gres.get("exit_code", EXIT_FAILED)
                    status["state"] = gres.get("state") or "failed"
                    status["message"] = gres.get("message") or "grow round stopped"
                    status["blocked"] = gres.get("blocked")
                    emit("run.end", state=status["state"], exit_code=final_code, message=status["message"])
                    persist(); break
                persist()
            # ---- tiles -------------------------------------------------------------------------------------
            if options.tiles_every > 0 and (round_no - 1) % options.tiles_every == 0:  # rounds 1, 1+N, 1+2N, ...
                _set_phase(status, "tiles", f"round {round_no}: plan road grids for owned tiles")
                persist()
                try:
                    tres = tiles_phase(client=client, state=state, options=options, workdir=workdir, queue_path=queue_path, centroid=None, stop=stop, emit=emit)
                except GrowStop as gs:
                    final_code = gs.exit_code
                    status["state"] = gs.state; status["message"] = gs.message
                    status["blocked"] = {"kind": gs.blocked_kind, "since": now_iso(), "detail": gs.detail or gs.message} if gs.blocked_kind else None
                    emit("run.end", state=status["state"], exit_code=final_code, message=status["message"])
                    persist(); break
                status["tool_specific"]["last_tiles"] = tres
                for w in tres.get("warnings") or []:
                    status["tool_specific"]["warnings"].append(w)
                status["queue"] = {"file": str(queue_path), "sha256": sha256_bytes(json.dumps(state["queue"], ensure_ascii=False).encode("utf-8")), "total": len(state["queue"])}
                persist()
            # ---- build ------------------------------------------------------------------------------------
            _set_phase(status, "build", f"round {round_no}: build phase")
            persist()
            try:
                ov = client.get("/city/overview", timeout_s=options.http_timeout_s)
                money = _num(ov.get("money")) if isinstance(ov, dict) else None
            except BridgeError as err:
                money = None
                if is_no_city(err):
                    final_code = EXIT_PREFLIGHT; status["state"] = "failed"; status["message"] = f"no city loaded: {err.error}"; emit("run.end", state="failed", exit_code=final_code, message=status["message"]); persist(); break
                status["tool_specific"]["warnings"].append({"code": "overview_unavailable", "detail": str(err), "message": "GET /city/overview failed; build phase skipped this round"})
            except BridgeUnreachable as exc:
                final_code = EXIT_PREFLIGHT; status["state"] = "failed"; status["message"] = f"bridge unreachable during build phase: {exc}"; emit("run.end", state="failed", exit_code=final_code, message=status["message"]); persist(); break
            emit("autopilot.phase", phase="build", round=round_no, money=money, threshold=options.build_threshold, pos=state["pos"], queue_len=len(state["queue"]), dry_run=not options.apply, message=f"round {round_no}: build phase money={money} threshold={options.build_threshold:g} pos={state['pos']}/{len(state['queue'])}")
            if money is not None and money > options.build_threshold and state["pos"] < len(state["queue"]):
                chunk_raw = state["queue"][state["pos"]: state["pos"] + options.chunk]
                if not options.apply:
                    emit("autopilot.build.plan", round=round_no, pos=state["pos"], size=len(chunk_raw), steps=[str(s.get("id") or f"s{i:04d}") for i, s in enumerate(chunk_raw)], message=f"dry-run: would run {len(chunk_raw)} build step(s) from queue.pos={state['pos']} (chunk={options.chunk}, reserve={options.reserve:g})")
                    status["tool_specific"].setdefault("planned_chunks", []).append({"round": round_no, "pos": state["pos"], "size": len(chunk_raw)})
                else:
                    # defense in depth: never start a build chunk while build/status.json records an unresolved uncertain write
                    pending_now = pending_uncertain_in_build(workdir)
                    replay_now = False
                    if pending_now is not None:
                        gate = status["tool_specific"].setdefault("uncertain_gate", {"refused": False, "replay_allowed": False, "replayed": False})
                        gate["pending"] = pending_now
                        if not options.allow_uncertain_replay:
                            final_code = EXIT_BLOCKED
                            status["state"] = "blocked"
                            status["blocked"] = {"kind": "outcome_uncertain", "since": now_iso(), "detail": pending_now["detail"]}
                            status["message"] = f"refusing to run build chunk: {pending_now['detail']}. No build request was sent; verify the game state with read-only endpoints and rerun with --allow-uncertain-replay only after manual confirmation."
                            gate["refused"] = True
                            emit("autopilot.uncertain_refused", level="warn", kind=pending_now["kind"], pending=pending_now, blocked=status["blocked"], message=status["message"])
                            emit("run.end", state="blocked", exit_code=EXIT_BLOCKED, message=status["message"])
                            persist(); break
                        replay_now = True
                        chunk_sha = sha256_bytes(json.dumps(chunk_raw, ensure_ascii=False).encode("utf-8"))
                        gate["replay_allowed"] = True
                        gate["replayed"] = True
                        emit("autopilot.uncertain_replay", level="warn", round=round_no, kind=pending_now["kind"], chunk_sha256=chunk_sha, start_pos=state["pos"], pending=pending_now, message=f"REPLAY (--allow-uncertain-replay): round {round_no} build chunk at queue.pos={state['pos']} (sha256 {chunk_sha[:12]}, {len(chunk_raw)} step(s)) deliberately re-sends writes after unresolved {pending_now['kind']} in {pending_now['path']}")
                    cres = run_chunk(
                        workdir=workdir, client=client, chunk_raw=chunk_raw, bridge_url=bridge_url, reserve=options.reserve, stop=stop,
                        busy_timeout_s=options.busy_timeout_s, busy_poll_s=options.busy_poll_s, http_timeout_s=options.http_timeout_s, fsync=options.fsync,
                        save_confirm_wait_s=grow_options.save_confirm_wait_s, save_confirm_timeout_s=grow_options.save_confirm_timeout_s,
                        save_confirm_interval_s=grow_options.save_confirm_interval_s, chunk_index=round_no, start_pos=state["pos"],
                    )
                    consumed = int(cres.get("consumed") or 0)
                    consumed = max(0, min(len(chunk_raw), consumed))
                    state["pos"] += consumed
                    atomic_write_text(pos_path, f"{state['pos']}\n", fsync=options.fsync)
                    for k in ("complete", "exists", "skipped", "failed", "unverified"):
                        status["counts"][k] += int(((cres.get("counts") or {}).get(k)) or 0)
                    status["tool_specific"]["build_steps_done"] = status["tool_specific"].get("build_steps_done", 0) + consumed
                    status["tool_specific"]["chunks_done"] = status["tool_specific"].get("chunks_done", 0) + 1
                    chunk_rec = {"round": round_no, "pos": state["pos"] - consumed, "size": len(chunk_raw), "consumed": consumed, "exit_code": cres.get("exit_code"), "state": cres.get("state"), "counts": cres.get("counts"), "message": cres.get("message"), "blocked": cres.get("blocked"), "build_dir": cres.get("build_dir"), "replayed_uncertain": bool(replay_now)}
                    status["tool_specific"]["last_chunk"] = chunk_rec
                    status["last_result"] = {"kind": "build", "round": round_no, "pos": chunk_rec["pos"], "consumed": consumed, "next_pos": state["pos"], "exit_code": cres.get("exit_code"), "state": cres.get("state"), "last_result": cres.get("last_result"), "blocked": cres.get("blocked"), "message": cres.get("message"), "replayed_uncertain": bool(replay_now)}
                    emit("autopilot.build.result", round=round_no, exit_code=cres.get("exit_code"), state=cres.get("state"), consumed=consumed, next_pos=state["pos"], counts=cres.get("counts"), replayed_uncertain=bool(replay_now), message=f"build chunk{(' [REPLAY --allow-uncertain-replay]' if replay_now else '')}: exit {cres.get('exit_code')} state {cres.get('state')}, consumed {consumed} step(s), queue.pos -> {state['pos']}")
                    ccode = cres.get("exit_code")
                    if ccode != EXIT_OK:
                        blocked = cres.get("blocked") if isinstance(cres.get("blocked"), dict) else None
                        if ccode == EXIT_RESERVE:
                            final_code = EXIT_RESERVE; status["state"] = "paused_for_reserve"; status["message"] = cres.get("message") or "cash below reserve during build chunk"; status["blocked"] = None
                            emit("run.end", state="paused_for_reserve", exit_code=final_code, message=status["message"]); persist(); break
                        if ccode == EXIT_BLOCKED and blocked and blocked.get("kind") == "tool_busy":
                            status["state"] = "waiting_busy"; status["blocked"] = blocked
                            status["message"] = f"tool busy; cooling down {options.busy_cooldown_s:g}s without bridge commands (queue.pos={state['pos']})"
                            persist()
                            emit("autopilot.busy_cooldown", seconds=options.busy_cooldown_s, round=round_no, detail=blocked.get("detail"), message=status["message"])
                            if options.busy_cooldown_s > 0 and stop.sleep(options.busy_cooldown_s, tick=0.1):
                                final_code = EXIT_CANCELLED; status["state"] = "cancelled"; status["blocked"] = None; status["message"] = "stop requested during busy cooldown"; emit("run.cancel", level="warn", detail="stop_during_busy_cooldown", message=status["message"]); emit("run.end", state="cancelled", exit_code=final_code, message=status["message"]); persist(); break
                            if stop.requested():
                                final_code = EXIT_CANCELLED; status["state"] = "cancelled"; status["blocked"] = None; status["message"] = "stop requested during busy cooldown"; emit("run.end", state="cancelled", exit_code=final_code, message=status["message"]); persist(); break
                            idle, detail = poll_tools_idle(client, options.http_timeout_s)
                            if not idle:
                                final_code = EXIT_BLOCKED; status["state"] = "blocked"; status["message"] = f"bridge tools still busy after {options.busy_cooldown_s:g}s cooldown: {detail}"; status["blocked"] = {"kind": "tool_busy", "since": now_iso(), "detail": detail}
                                emit("run.end", state="blocked", exit_code=final_code, message=status["message"]); persist(); break
                            status["state"] = "running"; status["blocked"] = None; status["message"] = f"tools idle again after cooldown: {detail}"
                            emit("autopilot.busy_resolved", round=round_no, detail=detail, message=status["message"])
                            persist()
                        elif ccode == EXIT_BLOCKED:
                            final_code = EXIT_BLOCKED; status["state"] = "blocked"; kind = (blocked or {}).get("kind") or "tool_busy"; status["message"] = cres.get("message") or f"build chunk blocked ({kind})"; status["blocked"] = blocked or {"kind": kind, "since": now_iso(), "detail": cres.get("message")}
                            emit("run.end", state="blocked", exit_code=final_code, message=status["message"]); persist(); break
                        elif ccode == EXIT_CANCELLED:
                            final_code = EXIT_CANCELLED; status["state"] = "cancelled"; status["message"] = cres.get("message") or "build chunk cancelled"; emit("run.end", state="cancelled", exit_code=final_code, message=status["message"]); persist(); break
                        elif ccode == EXIT_PREFLIGHT:
                            final_code = EXIT_PREFLIGHT; status["state"] = "failed"; status["message"] = cres.get("message") or "build chunk preflight failed"; emit("run.end", state="failed", exit_code=final_code, message=status["message"]); persist(); break
                        else:
                            final_code = EXIT_FAILED if ccode in (EXIT_FAILED, EXIT_USAGE) else ccode
                            status["state"] = "failed"; status["message"] = f"build chunk failed: {cres.get('message')}"; emit("run.end", state="failed", exit_code=final_code, message=status["message"]); persist(); break
                    persist()
            # ---- pause ------------------------------------------------------------------------------------
            if options.max_rounds > 0 and round_no >= options.max_rounds:
                break
            if options.pause > 0 and options.apply:
                until = (datetime.now().astimezone() + timedelta(seconds=options.pause)).isoformat(timespec="seconds")
                _set_phase(status, "pause", f"pause without bridge commands until {until}")
                persist()
                emit("autopilot.phase", phase="pause", round=round_no, seconds=options.pause, until=until, message=f"round {round_no}: pausing {options.pause:g}s without bridge commands (until {until})")
                if stop.sleep(options.pause, tick=0.1):
                    final_code = EXIT_CANCELLED; status["state"] = "cancelled"; status["message"] = f"stop requested during pause after round {round_no}"
                    emit("run.cancel", level="warn", detail="stop_during_pause", message=status["message"])
                    break
            elif options.pause > 0:
                emit("autopilot.phase", phase="pause", round=round_no, seconds=0, dry_run=True, message=f"dry-run: would pause {options.pause:g}s without bridge commands")
        # ---- finish ----------------------------------------------------------------------------------------
        if final_code == EXIT_OK:
            status["state"] = "done"
            status["blocked"] = None
            status["message"] = f"completed {round_no} autopilot round(s) ({'apply' if options.apply else 'dry-run'})"
            emit("run.end", state="done", exit_code=EXIT_OK, message=status["message"], rounds=round_no)
        elif final_code == EXIT_CANCELLED and status.get("state") != "cancelled":
            status["state"] = "cancelled"
        status["finished_at"] = now_iso()
        status["updated_at"] = status["finished_at"]
        status["tool_specific"]["phase"] = "finished"
        persist()
        if args.json:
            print_json(status)
        else:
            print(format_human(status, workdir))
        return final_code
    except KeyboardInterrupt:
        status["state"] = "cancelled"; status["message"] = "interrupted (KeyboardInterrupt); any in-flight request had already returned"; status["finished_at"] = now_iso(); status["updated_at"] = status["finished_at"]
        try:
            atomic_write_json(status_path, status, fsync=options.fsync)
        except Exception:
            pass
        return EXIT_CANCELLED
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        detail = f"{type(exc).__name__}: {exc}"
        try:
            if events is not None:
                events.emit("internal.error", level="error", error=detail, traceback=traceback.format_exc()[-3000:])
            status["state"] = "failed"; status["message"] = f"internal error: {detail}"; status["finished_at"] = now_iso(); status["updated_at"] = status["finished_at"]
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
