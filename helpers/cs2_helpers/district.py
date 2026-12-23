"""District grid planner (``district`` / alias ``gridplan``): turn a road grid into a
runsteps-compatible step list, purely offline unless validation / existing-road detection /
anchoring is requested.

Geometry (same direction conventions as the upstream district scripts):

* ``X[i] = x0 + block*i`` (i = 0..cols, +x)   and   ``Z[j] = z0 - block*j`` (j = 0..rows, -z)
* E-W lines run along every ``Z[j]`` from ``X[0]`` to ``X[cols]`` (emitted first)
* N-S lines run along every ``X[i]`` from ``Z[0]`` to ``Z[rows]``
* every line is pre-split into segments no longer than ``--max-segment`` (default 600 m):
  whole blocks per segment while possible, the remainder in the last segment; if
  ``max_segment`` is smaller than one block the line is divided into equal parts.
* default road prefab is the *name* ``Medium Road`` (use ``--road "Large Road"`` etc.);
  numeric prefab ids are never emitted. ``--axis-mode connect`` (default) emits
  ``road.connect`` with ``snap`` 8; ``build`` emits ``road.build`` without snap.
* zoning is opt-in: ``--zone-types "Type A,Type B" --zone-ratios "70:30"`` adds
  ``zone.rect`` steps (always ``overwrite=false``, inset from the road centre lines)
  for the blocks of the grid, assigned to types in column bands (or row bands / flat
  when there are fewer columns than types).
* ``--skip-existing`` drops road segments already covered by an existing parallel road
  (sampled every ~150 m, point-to-segment distance <= tolerance and direction within
  ``--max-angle`` degrees) and zone rectangles that already contain zoned/occupied cells.
* ``--validate`` checks the road prefab against ``/prefabs?category=road`` (exact,
  case-insensitive, unlocked) and may tighten ``--max-segment`` from
  ``/prefabs/info.network.segmentLength``.

The planner never sends a POST and never changes game state. Steps are validated with
``runsteps.normalize_steps`` before they are written.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from . import EXIT_INTERNAL, EXIT_OK, EXIT_PREFLIGHT, EXIT_USAGE
from .bridge import BridgeClient, BridgeError, BridgeUnreachable
from .cli import add_bridge_args, print_error, print_json, resolve_bridge_url, setup_stdio
from .mapscan import MapscanError, _num, collect_roads, normalize_road
from .runsteps import SchemaError, normalize_steps
from .store import atomic_write_json, now_iso, read_json

TOOL = "district"
PLAN_SCHEMA = "cs2-helpers/district-v1"
DEFAULT_ROAD = "Medium Road"
DEFAULT_BLOCK = 150.0
DEFAULT_MAX_SEGMENT = 600.0
DEFAULT_SNAP = 8.0
DEFAULT_INSET = 8.0
DEFAULT_TOLERANCE = 15.0
DEFAULT_COVERAGE = 0.8
DEFAULT_MAX_ANGLE = 25.0
DEFAULT_COLS = 3
DEFAULT_ROWS = 3


class DistrictError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = int(code)
        self.message = str(message)


def _r1(v: float):
    """Round to 1 decimal; int when integral."""
    v = round(float(v), 1)
    if v == 0:
        v = 0.0
    return int(v) if float(v).is_integer() else v


# --------------------------------------------------------------------------- pure road grid


def split_span(total_blocks: int, block: float, max_segment: float) -> list[tuple[float, float]]:
    """Split a line of ``total_blocks * block`` metres into pieces no longer than ``max_segment``.
    Returns (offset_start, offset_end) pairs measured from the line start."""
    total_blocks = int(total_blocks)
    if total_blocks <= 0:
        return []
    total = total_blocks * float(block)
    if max_segment is None or total <= max_segment + 1e-9:
        return [(0.0, total)]
    if max_segment >= block:
        k = max(1, int(max_segment // block))
        if k >= total_blocks:
            return [(0.0, total)]
        chunks = []
        s = 0
        while s < total_blocks:
            e = min(total_blocks, s + k)
            chunks.append((s * block, e * block))
            s = e
        return chunks
    n = max(2, int(math.ceil(total / max_segment - 1e-9)))
    return [(total * i / n, total * (i + 1) / n) for i in range(n)]


def grid_lines(x0: float, z0: float, cols: int, rows: int, block: float) -> tuple[list[float], list[float]]:
    xs = [float(x0) + block * i for i in range(cols + 1)]
    zs = [float(z0) - block * j for j in range(rows + 1)]
    return xs, zs


def build_grid_roads(*, x0: float, z0: float, cols: int, rows: int, block: float = DEFAULT_BLOCK,
                     road: str = DEFAULT_ROAD, axis_mode: str = "connect", max_segment: float = DEFAULT_MAX_SEGMENT,
                     snap: float = DEFAULT_SNAP, prefix: str = "r") -> dict:
    """Pure road-grid step generator. Returns steps + plan info."""
    if axis_mode not in ("connect", "build"):
        raise ValueError("axis_mode must be 'connect' or 'build'")
    if not road or not str(road).strip():
        raise ValueError("road prefab name must be a non-empty string")
    if cols < 1 or rows < 1:
        raise ValueError("cols and rows must be >= 1")
    if block <= 0 or max_segment <= 0:
        raise ValueError("block and max_segment must be > 0")
    X, Z = grid_lines(x0, z0, cols, rows, block)
    action = "road.connect" if axis_mode == "connect" else "road.build"
    steps: list[dict] = []
    total_len = 0.0
    # E-W lines first (along each Z[j], x increasing).
    for j, z in enumerate(Z):
        chunks = split_span(cols, block, max_segment)
        for s, (t0, t1) in enumerate(chunks):
            sid = f"{prefix}-ew{j:02d}" + (f"-s{s + 1}" if len(chunks) > 1 else "")
            xa, xb = x0 + t0, x0 + t1
            if abs(xb - xa) <= 0 or abs(xb - xa) > max_segment + 0.05:
                raise ValueError("internal split error on E-W line")
            params = {"prefab": road, "x1": _r1(xa), "z1": _r1(z), "x2": _r1(xb), "z2": _r1(z)}
            if axis_mode == "connect":
                params["snap"] = _r1(snap)
            steps.append({"id": sid, "action": action, "params": params, "note": f"E-W j={j} z={_r1(z)} x {_r1(xa)} -> {_r1(xb)}"})
            total_len += xb - xa
    # N-S lines (along each X[i], z decreasing).
    for i, x in enumerate(X):
        chunks = split_span(rows, block, max_segment)
        for s, (t0, t1) in enumerate(chunks):
            sid = f"{prefix}-ns{i:02d}" + (f"-s{s + 1}" if len(chunks) > 1 else "")
            za, zb = z0 - t0, z0 - t1
            if abs(za - zb) <= 0 or abs(za - zb) > max_segment + 0.05:
                raise ValueError("internal split error on N-S line")
            params = {"prefab": road, "x1": _r1(x), "z1": _r1(za), "x2": _r1(x), "z2": _r1(zb)}
            if axis_mode == "connect":
                params["snap"] = _r1(snap)
            steps.append({"id": sid, "action": action, "params": params, "note": f"N-S i={i} x={_r1(x)} z {_r1(za)} -> {_r1(zb)}"})
            total_len += za - zb
    return {
        "steps": steps,
        "road_length_m": _r1(total_len),
        "x_lines": [_r1(v) for v in X],
        "z_lines": [_r1(v) for v in Z],
        "action": action,
        "max_segment": max_segment,
        "block": block,
        "cols": cols,
        "rows": rows,
        "road": road,
        "axis_mode": axis_mode,
    }


# --------------------------------------------------------------------------- pure zoning


def apportion(n: int, weights: list[float]) -> list[int]:
    """Largest-remainder apportionment of ``n`` items across ``weights``."""
    n = int(n)
    w = [float(x) for x in weights]
    if n < 0 or not w or any((not math.isfinite(x)) or x < 0 for x in w) or sum(w) <= 0:
        raise ValueError("apportion needs n >= 0 and positive finite weights")
    total = sum(w)
    raw = [n * x / total for x in w]
    floors = [int(math.floor(q + 1e-9)) for q in raw]
    rem = n - sum(floors)
    order = sorted(range(len(w)), key=lambda k: (-(raw[k] - floors[k]), k))
    for k in order[: max(0, rem)]:
        floors[k] += 1
    return floors


def assign_zone_types(cols: int, rows: int, types: list[str], ratios: list[float] | None = None, axis: str | None = None) -> list[list]:
    """Deterministic block -> zone type grid ``grid[j][i]`` (j = z row 0..rows-1 north to south,
    i = x column 0..cols-1 west to east). Bands run along columns when ``cols >= len(types)``
    (or ``axis='cols'``), else along rows, else flattened row-major."""
    types = [str(t) for t in (types or [])]
    if not types:
        return [[None] * cols for _ in range(rows)]
    n = len(types)
    if ratios is None:
        ratios = [1.0] * n
    if len(ratios) != n:
        raise ValueError("zone ratios count must match zone types count")
    if axis not in (None, "cols", "rows", "flat"):
        raise ValueError("axis must be cols, rows, flat or None")
    grid = [[None] * cols for _ in range(rows)]
    if axis == "cols" or (axis is None and cols >= n):
        seq: list[str] = []
        for t, count in zip(types, apportion(cols, ratios)):
            seq.extend([t] * count)
        for i in range(cols):
            for j in range(rows):
                grid[j][i] = seq[i]
        return grid
    if axis == "rows" or (axis is None and rows >= n):
        seq = []
        for t, count in zip(types, apportion(rows, ratios)):
            seq.extend([t] * count)
        for j in range(rows):
            for i in range(cols):
                grid[j][i] = seq[j]
        return grid
    seq = []
    for t, count in zip(types, apportion(cols * rows, ratios)):
        seq.extend([t] * count)
    k = 0
    for j in range(rows):
        for i in range(cols):
            grid[j][i] = seq[k]
            k += 1
    return grid


def build_zone_steps(*, x0: float, z0: float, cols: int, rows: int, block: float, types: list[str],
                     ratios: list[float] | None = None, inset: float = DEFAULT_INSET, prefix: str = "z",
                     axis: str | None = None) -> tuple[list[dict], list[list]]:
    """Zone rectangles for each grid block, inset from the road centre lines. Always
    ``overwrite=false``. Returns (steps, assignment grid)."""
    if not types:
        return [], [[None] * cols for _ in range(rows)]
    if inset < 0 or 2 * inset >= block:
        raise ValueError("zone inset must be >= 0 and less than half the block size")
    grid = assign_zone_types(cols, rows, types, ratios, axis=axis)
    X, Z = grid_lines(x0, z0, cols, rows, block)
    steps: list[dict] = []
    for j in range(rows):
        for i in range(cols):
            zone = grid[j][i]
            if not zone:
                continue
            x1, x2 = X[i] + inset, X[i + 1] - inset
            z1, z2 = Z[j + 1] + inset, Z[j] - inset
            if x2 - x1 < 8.0 - 1e-9 or z2 - z1 < 8.0 - 1e-9:
                raise ValueError("zone rectangle would be smaller than the bridge minimum of 8 m per side; reduce --zone-inset")
            steps.append({
                "id": f"{prefix}-{i:02d}-{j:02d}",
                "action": "zone.rect",
                "params": {"zone": zone, "x1": _r1(x1), "z1": _r1(z1), "x2": _r1(x2), "z2": _r1(z2), "overwrite": False},
                "note": f"zone block i={i} j={j} type={zone} inset={inset:g}m",
            })
    return steps, grid


# --------------------------------------------------------------------------- pure coverage / existing detection


def point_segment_distance(px: float, pz: float, ax: float, az: float, bx: float, bz: float) -> float:
    dx, dz = bx - ax, bz - az
    l2 = dx * dx + dz * dz
    if l2 <= 0:
        return math.hypot(px - ax, pz - az)
    t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / l2))
    return math.hypot(px - (ax + t * dx), pz - (az + t * dz))


def _direction_ok(dir1: tuple[float, float], dir2: tuple[float, float], max_angle_deg: float | None) -> bool:
    if max_angle_deg is None or max_angle_deg >= 90.0:
        return True
    n1, n2 = math.hypot(*dir1), math.hypot(*dir2)
    if n1 == 0 or n2 == 0:
        return False
    cosang = min(1.0, max(0.0, abs(dir1[0] * dir2[0] + dir1[1] * dir2[1]) / (n1 * n2)))
    return math.degrees(math.acos(cosang)) <= max_angle_deg + 1e-9


def road_coverage(x1: float, z1: float, x2: float, z2: float, existing_roads: list, *, tolerance: float = DEFAULT_TOLERANCE,
                  coverage_threshold: float = DEFAULT_COVERAGE, max_angle_deg: float | None = DEFAULT_MAX_ANGLE,
                  sample_spacing: float = 150.0) -> dict:
    """Fraction of sample points along the planned segment (midpoints of ~150 m pieces) that
    lie within ``tolerance`` of an existing road running in roughly the same direction."""
    length = math.hypot(x2 - x1, z2 - z1)
    if length <= 0:
        return {"covered": False, "ratio": 0.0, "samples": 0, "covered_samples": 0, "length": 0.0}
    n = max(1, int(math.ceil(length / sample_spacing - 1e-9)))
    covered = 0
    for k in range(n):
        t = (k + 0.5) / n
        px, pz = x1 + (x2 - x1) * t, z1 + (z2 - z1) * t
        for road in existing_roads or []:
            if not isinstance(road, dict):
                continue
            s, e = road.get("start") or {}, road.get("end") or {}
            ax, az, bx, bz = _num(s.get("x")), _num(s.get("z")), _num(e.get("x")), _num(e.get("z"))
            if None in (ax, az, bx, bz):
                continue
            if point_segment_distance(px, pz, ax, az, bx, bz) > tolerance:
                continue
            if not _direction_ok((x2 - x1, z2 - z1), (bx - ax, bz - az), max_angle_deg):
                continue
            covered += 1
            break
    ratio = covered / n
    return {"covered": ratio + 1e-9 >= coverage_threshold, "ratio": round(ratio, 3), "samples": n, "covered_samples": covered, "length": round(length, 1)}


def filter_existing_road_steps(steps: list[dict], existing_roads: list, *, tolerance: float = DEFAULT_TOLERANCE,
                               coverage_threshold: float = DEFAULT_COVERAGE, max_angle_deg: float | None = DEFAULT_MAX_ANGLE) -> tuple[list[dict], list[dict]]:
    kept, skipped = [], []
    for step in steps:
        params = step.get("params") or {}
        if not str(step.get("action", "")).startswith("road."):
            kept.append(step)
            continue
        res = road_coverage(params["x1"], params["z1"], params["x2"], params["z2"], existing_roads,
                            tolerance=tolerance, coverage_threshold=coverage_threshold, max_angle_deg=max_angle_deg)
        if res["covered"]:
            skipped.append({"id": step.get("id"), "action": step.get("action"), "reason": "existing_road", "coverage": res["ratio"], "samples": res["samples"]})
        else:
            kept.append(step)
    return kept, skipped


def filter_existing_zone_steps(steps: list[dict], cells: list, existing_roads: list | None = None, *, tolerance: float = DEFAULT_TOLERANCE) -> tuple[list[dict], list[dict]]:
    """Drop zone rectangles that cannot be zoned without touching existing zoning: any cell
    inside (or within ``tolerance`` of) the rectangle that is already zoned or occupied, or an
    existing road crossing it, skips the rectangle."""
    kept, skipped = [], []
    for step in steps:
        p = step.get("params") or {}
        x1, x2 = sorted((float(p.get("x1", 0)), float(p.get("x2", 0))))
        z1, z2 = sorted((float(p.get("z1", 0)), float(p.get("z2", 0))))
        existing = 0
        for c in cells or []:
            if not isinstance(c, (list, tuple)) or len(c) < 4:
                continue
            cx, cz, zone, occ = c[0], c[1], c[2], c[3]
            if isinstance(cx, bool) or isinstance(cz, bool) or not isinstance(cx, (int, float)) or not isinstance(cz, (int, float)):
                continue
            if x1 <= cx <= x2 and z1 <= cz <= z2 and (zone != -1 or occ == 1):
                existing += 1
        road_hit = False
        if existing_roads:
            # any existing road segment with a sample point inside the rectangle
            for road in existing_roads:
                if not isinstance(road, dict):
                    continue
                s, e = road.get("start") or {}, road.get("end") or {}
                ax, az, bx, bz = _num(s.get("x")), _num(s.get("z")), _num(e.get("x")), _num(e.get("z"))
                if None in (ax, az, bx, bz):
                    continue
                for k in range(1, 8):
                    t = k / 8.0
                    px, pz = ax + (bx - ax) * t, az + (bz - az) * t
                    if x1 <= px <= x2 and z1 <= pz <= z2:
                        road_hit = True
                        break
                if road_hit:
                    break
        if existing > 0 or road_hit:
            skipped.append({"id": step.get("id"), "action": "zone.rect", "reason": "already_zoned" if existing > 0 else "existing_road_in_block", "existing_cells": existing, "zone": p.get("zone")})
        else:
            kept.append(step)
    return kept, skipped


# --------------------------------------------------------------------------- bridge-assisted helpers (GET only)


def preflight(client: BridgeClient) -> dict:
    try:
        ping = client.ping()
    except (BridgeError, BridgeUnreachable) as exc:
        raise DistrictError(EXIT_PREFLIGHT, f"preflight failed: cannot reach bridge /ping: {exc}") from exc
    if ping.get("ok") is not True or ping.get("mod") != "CS2MCP":
        raise DistrictError(EXIT_PREFLIGHT, f"preflight failed: /ping did not identify a CS2MCP bridge (got {ping!r})")
    try:
        state = client.get("/state", timeout_s=client.poll_timeout())
    except (BridgeError, BridgeUnreachable) as exc:
        raise DistrictError(EXIT_PREFLIGHT, f"preflight failed: GET /state: {exc}") from exc
    if state.get("cityLoaded") is not True or state.get("gameMode") != "Game":
        raise DistrictError(EXIT_PREFLIGHT, f"preflight failed: no city loaded in play mode (gameMode={state.get('gameMode')!r}, cityLoaded={state.get('cityLoaded')!r})")
    return {"url": client.base_url, "mod": ping.get("mod"), "version": ping.get("version"), "city": state.get("cityName")}


def validate_road(client: BridgeClient, road: str, max_segment: float) -> tuple[str, float, list[dict]]:
    """Exact case-insensitive unlocked match in /prefabs?category=road, then tighten
    max_segment from /prefabs/info network.segmentLength when smaller. Raises DistrictError(3)."""
    query = str(road).strip()
    try:
        body = client.get("/prefabs", {"category": "road", "query": query, "limit": 200})
    except (BridgeError, BridgeUnreachable) as exc:
        raise DistrictError(EXIT_PREFLIGHT, f"GET /prefabs?category=road failed: {exc}") from exc
    prefabs = body.get("prefabs") if isinstance(body.get("prefabs"), list) else []
    matches = [p for p in prefabs if isinstance(p, dict) and str(p.get("name", "")).lower() == query.lower()]
    unlocked = [p for p in matches if p.get("locked") is not True]
    if not unlocked:
        candidates = [str(p.get("name")) for p in prefabs if isinstance(p, dict) and p.get("locked") is not True]
        if matches:
            raise DistrictError(EXIT_PREFLIGHT, f"road prefab {road!r} exists but is locked (milestone not reached); unlocked candidates: {', '.join(candidates[:20]) or '(none)'}")
        raise DistrictError(EXIT_PREFLIGHT, f"unknown road prefab {road!r}; candidates from /prefabs?category=road&query={query}: {', '.join(candidates[:20]) or '(none)'}")
    canonical = str(unlocked[0]["name"])
    warnings: list[dict] = []
    effective = float(max_segment)
    try:
        info = client.get("/prefabs/info", {"name": canonical})
    except (BridgeError, BridgeUnreachable) as exc:
        warnings.append({"code": "prefab_info_unavailable", "detail": str(exc), "message": "could not read /prefabs/info; segment length not tightened"})
        return canonical, effective, warnings
    net = info.get("network") if isinstance(info.get("network"), dict) else {}
    seg = _num(net.get("segmentLength"))
    if info.get("locked") is True:
        raise DistrictError(EXIT_PREFLIGHT, f"road prefab {canonical!r} reports locked in /prefabs/info")
    if seg is not None and 4.0 <= seg < effective:
        effective = max(8.0, float(seg))
        warnings.append({"code": "max_segment_tightened", "prefab": canonical, "segmentLength": seg, "from": float(max_segment), "to": effective, "message": f"{canonical} segmentLength {seg:g} m < --max-segment {float(max_segment):g}; max segment tightened to {effective:g} m"})
    return canonical, effective, warnings


def resolve_zone_names(client: BridgeClient, requested: list[str], profile: dict | None = None) -> tuple[list[str], list[dict]]:
    """Resolve requested zone (or profile logical key) names against GET /zones; only
    unlocked, exact (case-insensitive) matches are accepted."""
    try:
        body = client.get("/zones")
    except (BridgeError, BridgeUnreachable) as exc:
        raise DistrictError(EXIT_PREFLIGHT, f"GET /zones failed: {exc}") from exc
    zones = [z for z in (body.get("zones") or []) if isinstance(z, dict) and z.get("name")]
    available = [str(z["name"]) for z in zones if z.get("locked") is not True]
    names: list[str] = []
    for raw in requested:
        key = str(raw).strip()
        if not key:
            continue
        target = key
        if isinstance(profile, dict) and isinstance(profile.get("zones"), dict):
            mapped = profile["zones"].get(key)
            if isinstance(mapped, str) and mapped.strip():
                target = mapped.strip()
        matches = [z for z in zones if str(z["name"]).lower() == target.lower()]
        if not matches:
            raise DistrictError(EXIT_PREFLIGHT, f"unknown zone {key!r}" + (f" (profile maps it to {target!r})" if target != key else "") + f"; available unlocked zones: {', '.join(available) or '(none)'}")
        zone = matches[0]
        if zone.get("locked") is True:
            raise DistrictError(EXIT_PREFLIGHT, f"zone {zone['name']!r} is locked (milestone not reached); available unlocked zones: {', '.join(available) or '(none)'}")
        if zone["name"] not in names:
            names.append(str(zone["name"]))
    return names, zones


def choose_anchor_road(roads: list[dict], near: tuple[float, float] | None = None) -> dict | None:
    """Pick the anchor road: nearest midpoint to ``near`` when given, else the longest road."""
    usable = [r for r in roads if isinstance(r, dict) and isinstance(r.get("start"), dict) and isinstance(r.get("end"), dict)]
    usable = [r for r in usable if None not in (_num(r["start"].get("x")), _num(r["start"].get("z")), _num(r["end"].get("x")), _num(r["end"].get("z")))]
    if not usable:
        return None
    if near is not None:
        nx, nz = near
        return min(usable, key=lambda r: math.hypot((float(r["start"]["x"]) + float(r["end"]["x"])) / 2 - nx, (float(r["start"]["z"]) + float(r["end"]["z"])) / 2 - nz))
    return max(usable, key=lambda r: float(_num(r.get("length"), 0.0) or 0.0))


def anchor_grid_origin(anchor: dict, cols: int, rows: int, block: float) -> tuple[float, float]:
    """Grid origin (X[0], Z[0]) so the grid is centred near the anchor midpoint and its lines
    sit on multiples of ``block`` (a 150 m lattice when block=150)."""
    mx = (float(anchor["start"]["x"]) + float(anchor["end"]["x"])) / 2.0
    mz = (float(anchor["start"]["z"]) + float(anchor["end"]["z"])) / 2.0
    cx = mx - cols * block / 2.0
    cz = mz + rows * block / 2.0
    return float(round(cx / block) * block), float(round(cz / block) * block)


# --------------------------------------------------------------------------- CLI


def build_parser(prog: str = "district") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Generate a runsteps-compatible road grid (and optional zoning rectangles) for a district. Offline by default; never sends a POST and never changes game state.",
    )
    add_bridge_args(parser)
    parser.add_argument("--out", default=None, metavar="FILE", help="Steps JSON output path (default: <workdir>/plan/steps.json)")
    parser.add_argument("--plan", default=None, metavar="FILE", help="Plan JSON output path (default: <directory of steps>/district.json)")
    parser.add_argument("--x0", type=float, default=None, metavar="X", help="Grid origin west edge X[0] (world metres); with --z0. Omit both to anchor on an existing road (GET /city/roads)")
    parser.add_argument("--z0", type=float, default=None, metavar="Z", help="Grid origin north edge Z[0] (world metres); the grid extends +x and -z")
    parser.add_argument("--near", default=None, metavar="X,Z", help="With road anchoring: pick the existing road whose midpoint is nearest to X,Z (default: the longest road)")
    parser.add_argument("--cols", type=int, default=DEFAULT_COLS, metavar="N", help=f"Number of 1-block columns (default {DEFAULT_COLS})")
    parser.add_argument("--rows", type=int, default=DEFAULT_ROWS, metavar="N", help=f"Number of 1-block rows (default {DEFAULT_ROWS})")
    parser.add_argument("--block", type=float, default=DEFAULT_BLOCK, metavar="M", help=f"Grid spacing in metres (default {DEFAULT_BLOCK:g})")
    parser.add_argument("--road", default=DEFAULT_ROAD, metavar="NAME", help=f"Road prefab name used verbatim (default {DEFAULT_ROAD!r}; e.g. \"Large Road\")")
    parser.add_argument("--axis-mode", choices=("connect", "build"), default="connect", help="road.connect with snap (default) or road.build without snap")
    parser.add_argument("--max-segment", type=float, default=DEFAULT_MAX_SEGMENT, metavar="M", help=f"Pre-split each line into segments no longer than this, 60-1500 (default {DEFAULT_MAX_SEGMENT:g})")
    parser.add_argument("--snap", type=float, default=DEFAULT_SNAP, metavar="M", help=f"snap value for road.connect steps, 0-50 (default {DEFAULT_SNAP:g})")
    parser.add_argument("--zone-types", default=None, metavar="A,B", help="Optional: add zone.rect steps with these zone names (or profile logical keys), comma separated. Validated against /zones (unlocked only)")
    parser.add_argument("--zone-ratios", default=None, metavar="W1:W2", help="Weights for --zone-types, e.g. 70:30 (default equal). Count must match --zone-types")
    parser.add_argument("--zone-inset", type=float, default=DEFAULT_INSET, metavar="M", help=f"Inset of each zone rectangle from the road centre lines (default {DEFAULT_INSET:g} m; rectangles are always overwrite=false)")
    parser.add_argument("--profile", default=None, metavar="FILE", help="Optional profile JSON (zones logical key -> real zone name; roads.grid) used by --zone-types / default road")
    parser.add_argument("--skip-existing", action="store_true", help="GET the road network and /city/zoning/cells; omit road segments already covered by a parallel existing road and zone rectangles that already contain zoning or a road")
    parser.add_argument("--existing-tolerance", type=float, default=DEFAULT_TOLERANCE, metavar="M", help=f"Distance tolerance for existing-road coverage (default {DEFAULT_TOLERANCE:g} m)")
    parser.add_argument("--coverage-threshold", type=float, default=DEFAULT_COVERAGE, metavar="F", help=f"Fraction of sample points that must be covered to skip a segment, 0-1 (default {DEFAULT_COVERAGE:g})")
    parser.add_argument("--max-angle", type=float, default=DEFAULT_MAX_ANGLE, metavar="DEG", help=f"Max direction difference between planned and existing road for coverage (default {DEFAULT_MAX_ANGLE:g} deg; 90 disables)")
    parser.add_argument("--graph-step", type=float, default=1000.0, metavar="M", help="Road sampling spacing for --skip-existing (default 1000 m)")
    parser.add_argument("--validate", action="store_true", help="GET /prefabs + /prefabs/info to verify the road prefab is known and unlocked; may tighten --max-segment")
    parser.add_argument("--dry-run", action="store_true", help="Explicit no-op: planning always only writes the local steps/plan files and never changes the game")
    parser.add_argument("--http-timeout-s", type=float, default=30.0, metavar="S", help="Socket timeout for the read-only lookups (default 30)")
    parser.add_argument("--no-fsync", action="store_true", help="Skip fsync when writing the plan files")
    return parser


def _validate_cli(parser, args):
    if not (math.isfinite(args.block) and 8.0 <= args.block <= 1500.0):
        parser.error("--block must be between 8 and 1500")
    if not (1 <= args.cols <= 50 and 1 <= args.rows <= 50):
        parser.error("--cols and --rows must be between 1 and 50")
    if not (math.isfinite(args.max_segment) and 60.0 <= args.max_segment <= 1500.0):
        parser.error("--max-segment must be between 60 and 1500")
    if not (math.isfinite(args.snap) and 0.0 <= args.snap <= 50.0):
        parser.error("--snap must be between 0 and 50")
    if (args.x0 is None) != (args.z0 is None):
        parser.error("--x0 and --z0 must be given together (or omit both to anchor on an existing road)")
    if args.x0 is not None and not (math.isfinite(args.x0) and math.isfinite(args.z0)):
        parser.error("--x0/--z0 must be finite")
    if args.zone_inset < 0 or 2 * args.zone_inset >= args.block:
        parser.error("--zone-inset must be >= 0 and less than half of --block")
    if not (math.isfinite(args.existing_tolerance) and args.existing_tolerance >= 0):
        parser.error("--existing-tolerance must be >= 0")
    if not (math.isfinite(args.coverage_threshold) and 0.0 <= args.coverage_threshold <= 1.0):
        parser.error("--coverage-threshold must be between 0 and 1")
    if not (math.isfinite(args.max_angle) and 0.0 < args.max_angle <= 90.0):
        parser.error("--max-angle must be in (0, 90]")
    if not (math.isfinite(args.graph_step) and 100.0 <= args.graph_step <= 1400.0):
        parser.error("--graph-step must be between 100 and 1400")
    if args.zone_ratios and not args.zone_types:
        parser.error("--zone-ratios requires --zone-types")
    if args.zone_types is not None and not args.zone_types.strip():
        parser.error("--zone-types must not be empty")
    if not (math.isfinite(args.http_timeout_s) and args.http_timeout_s > 0):
        parser.error("--http-timeout-s must be > 0")


def parse_zone_ratios(text: str | None, types: list[str]) -> list[float]:
    if not text:
        return [1.0] * len(types)
    parts = [p for p in str(text).replace(",", ":").split(":") if p.strip() != ""]
    try:
        weights = [float(p) for p in parts]
    except ValueError:
        raise ValueError("--zone-ratios must be numbers separated by ':' (e.g. 70:30)")
    if len(weights) != len(types):
        raise ValueError(f"--zone-ratios has {len(weights)} value(s) but --zone-types has {len(types)} type(s)")
    if any((not math.isfinite(w)) or w < 0 for w in weights) or sum(weights) <= 0:
        raise ValueError("--zone-ratios must be finite, non-negative and not all zero")
    return weights


def plan_district(*, client: BridgeClient | None, x0: float | None, z0: float | None, near: tuple[float, float] | None,
                  cols: int, rows: int, block: float, road: str, axis_mode: str, max_segment: float, snap: float,
                  validate: bool, skip_existing: bool, zone_types: list[str] | None, zone_ratios_text: str | None,
                  zone_inset: float, profile: dict | None, tolerance: float, coverage_threshold: float, max_angle: float,
                  graph_step: float) -> tuple[list[dict], dict]:
    """Build the plan (and steps). ``client`` may be None only when no bridge feature is used."""
    warnings: list[dict] = []
    bridge_info = None
    needs_bridge = validate or skip_existing or x0 is None or bool(zone_types)
    if needs_bridge and client is None:
        raise DistrictError(EXIT_USAGE, "this option needs a bridge connection")
    if client is not None and needs_bridge:
        bridge_info = preflight(client)

    # -- road name / segment limit -------------------------------------------------------------------
    canonical_road = str(road).strip()
    if not canonical_road:
        raise DistrictError(EXIT_USAGE, "--road must not be empty")
    effective_max = float(max_segment)
    if validate:
        canonical_road, effective_max, vw = validate_road(client, canonical_road, effective_max)
        warnings.extend(vw)
    if effective_max > 1500.0:
        effective_max = 1500.0

    # -- anchor ---------------------------------------------------------------------------------------
    anchor_info = None
    if x0 is None:
        try:
            body = client.get("/city/roads", {"limit": 500})
        except (BridgeError, BridgeUnreachable) as exc:
            raise DistrictError(EXIT_PREFLIGHT, f"GET /city/roads failed while looking for an anchor: {exc}") from exc
        raw_roads = [normalize_road(r, source="roads") for r in (body.get("roads") or [])]
        raw_roads = [r for r in raw_roads if r is not None]
        total = _num(body.get("totalMatches"), len(raw_roads))
        if total is not None and total > len(raw_roads):
            warnings.append({"code": "anchor_roads_truncated", "totalMatches": total, "returned": len(raw_roads), "message": "only the first 500 roads were inspected for an anchor"})
        anchor = choose_anchor_road(raw_roads, near)
        if anchor is None:
            raise DistrictError(EXIT_PREFLIGHT, "no existing roads found to anchor the grid on; pass --x0 and --z0 explicitly")
        x0, z0 = anchor_grid_origin(anchor, cols, rows, block)
        anchor_info = {"mode": "nearest_midpoint" if near is not None else "longest_road", "near": list(near) if near else None, "road_prefab": anchor.get("prefab"), "road_start": anchor["start"], "road_end": anchor["end"], "midpoint": anchor["mid"], "grid_origin": {"x0": _r1(x0), "z0": _r1(z0)}}
    x0, z0 = float(x0), float(z0)

    # -- road steps -----------------------------------------------------------------------------------
    grid = build_grid_roads(x0=x0, z0=z0, cols=cols, rows=rows, block=block, road=canonical_road, axis_mode=axis_mode, max_segment=effective_max, snap=snap)
    road_steps = grid["steps"]
    road_length_all = grid["road_length_m"]
    skipped_existing: list[dict] = []
    zone_skipped: list[dict] = []
    roads_sampled = None
    cells_count = None

    if skip_existing:
        pad = 150.0
        extent = {"x0": x0 - pad, "z0": z0 - rows * block - pad, "x1": x0 + cols * block + pad, "z1": z0 + pad}
        try:
            rr = collect_roads(client, extent, graph_step=graph_step, warnings=warnings)
        except BridgeUnreachable as exc:
            raise DistrictError(EXIT_PREFLIGHT, f"bridge connection failed while sampling existing roads: {exc}") from exc
        existing_roads = rr["roads"]
        roads_sampled = {"source": rr["source"], "count": len(existing_roads), "graph_calls": rr.get("graph_calls"), "fallback_calls": rr.get("fallback_calls")}
        road_steps, skipped_existing = filter_existing_road_steps(road_steps, existing_roads, tolerance=tolerance, coverage_threshold=coverage_threshold, max_angle_deg=max_angle)

    # -- zone steps -----------------------------------------------------------------------------------
    zone_steps: list[dict] = []
    assignment = [[None] * cols for _ in range(rows)]
    resolved_types: list[str] = []
    weights: list[float] = []
    if zone_types:
        resolved_types, _catalog = resolve_zone_names(client, zone_types, profile)
        weights = parse_zone_ratios(zone_ratios_text, resolved_types)
        zone_steps, assignment = build_zone_steps(x0=x0, z0=z0, cols=cols, rows=rows, block=block, types=resolved_types, ratios=weights, inset=zone_inset)
        if skip_existing:
            try:
                cells_body = client.get("/city/zoning/cells")
            except (BridgeError, BridgeUnreachable) as exc:
                raise DistrictError(EXIT_PREFLIGHT, f"GET /city/zoning/cells failed: {exc}") from exc
            cells = cells_body.get("cells") if isinstance(cells_body.get("cells"), list) else []
            cells_count = len(cells)
            zone_steps, zone_skipped = filter_existing_zone_steps(zone_steps, cells, existing_roads)

    steps = road_steps + zone_steps
    try:
        normalize_steps(steps)
    except SchemaError as exc:  # planner bug: never write an invalid queue
        raise DistrictError(EXIT_INTERNAL, f"generated steps failed runsteps schema validation: {exc}") from exc

    kept_road_length = 0.0
    for st in road_steps:
        p = st["params"]
        kept_road_length += math.hypot(p["x2"] - p["x1"], p["z2"] - p["z1"])
    plan = {
        "schema": PLAN_SCHEMA,
        "tool": TOOL,
        "generated_at": now_iso(),
        "dry_run": True,
        "bridge": bridge_info,
        "params": {
            "x0": _r1(x0), "z0": _r1(z0), "cols": cols, "rows": rows, "block": block, "road": canonical_road,
            "axis_mode": axis_mode, "max_segment": effective_max, "requested_max_segment": max_segment, "snap": snap if axis_mode == "connect" else None,
            "validate": bool(validate), "skip_existing": bool(skip_existing), "zone_types": resolved_types, "zone_ratios": weights,
            "zone_inset": zone_inset if zone_types else None, "existing_tolerance": tolerance if skip_existing else None,
            "coverage_threshold": coverage_threshold if skip_existing else None, "max_angle": max_angle if skip_existing else None,
        },
        "road": canonical_road,
        "action": grid["action"],
        "axis_mode": axis_mode,
        "block": block,
        "cols": cols,
        "rows": rows,
        "x_lines": grid["x_lines"],
        "z_lines": grid["z_lines"],
        "anchor": anchor_info,
        "road_steps_total": len(road_steps) + len(skipped_existing),
        "road_steps": len(road_steps),
        "zone_steps": len(zone_steps),
        "step_count": len(steps),
        "road_length_m": _r1(kept_road_length),
        "road_length_planned_m": road_length_all,
        "skipped_existing": skipped_existing,
        "zone_skipped": zone_skipped,
        "zones": {"types": resolved_types, "ratios": weights, "assignment": assignment, "rows": "j=0 north (z0) .. rows-1 south", "cols": "i=0 west (x0) .. cols-1 east"},
        "existing_check": {"roads_sampled": roads_sampled, "zoning_cells": cells_count},
        "validated_by_runsteps": True,
        "warnings": warnings,
    }
    return steps, plan


def format_human(plan: dict, steps_path: Path, plan_path: Path) -> str:
    lines = [
        f"district plan {plan['generated_at']}  grid {plan['cols']}x{plan['rows']} blocks of {plan['block']:g} m  origin (x0={plan['params']['x0']}, z0={plan['params']['z0']})  -> +x / -z",
        f"  road: {plan['road']!r} via {plan['action']}" + (f" (snap {plan['params']['snap']:g})" if plan["axis_mode"] == "connect" else "") + f"  max segment {plan['params']['max_segment']:g} m  -> {plan['road_steps']} road step(s), {plan['road_length_m']:g} m",
        f"  zones: {plan['zone_steps']} zone.rect step(s) (overwrite=false)" + (f"  types {plan['zones']['types']} ratios {plan['zones']['ratios']}" if plan["zones"]["types"] else "  (none: pass --zone-types to add zoning)"),
        f"  skipped: {len(plan['skipped_existing'])} existing road segment(s), {len(plan['zone_skipped'])} already-zoned block(s)",
        f"  steps JSON: {steps_path}  ({plan['step_count']} step(s), validated by runsteps.normalize_steps)",
        f"  plan JSON:  {plan_path}",
    ]
    if plan.get("anchor"):
        a = plan["anchor"]
        lines.append(f"  anchor: {a['mode']} on {a['road_prefab']!r} midpoint ({a['midpoint']['x']:.1f}, {a['midpoint']['z']:.1f})")
    for w in plan.get("warnings", []):
        lines.append(f"  warning [{w.get('code')}] {w.get('message')}")
    lines.append("  dry run: nothing was sent to the game; feed the steps JSON to runsteps --queue ... --dry-run first")
    return "\n".join(lines)


def run_cli(argv=None, *, prog: str = "district") -> int:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    _validate_cli(parser, args)
    try:
        bridge_url = resolve_bridge_url(args.bridge_url)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.out and not args.workdir:
        parser.error("--workdir DIR or --out FILE is required (or set CS2_HELPER_WORKDIR)")
    steps_path = Path(args.out).expanduser().resolve() if args.out else (Path(args.workdir).expanduser().resolve() / "plan" / "steps.json")
    plan_path = Path(args.plan).expanduser().resolve() if args.plan else steps_path.parent / "district.json"
    profile = None
    if args.profile:
        try:
            profile = read_json(args.profile, None)
        except ValueError as exc:
            parser.error(f"invalid --profile: {exc}")
        if not isinstance(profile, dict):
            parser.error(f"--profile {args.profile} must be a JSON object")
        if args.road == DEFAULT_ROAD and isinstance(profile.get("roads"), dict) and isinstance(profile["roads"].get("grid"), str) and profile["roads"]["grid"].strip():
            args.road = profile["roads"]["grid"].strip()
    near = None
    if args.near:
        parts = args.near.split(",")
        if len(parts) != 2:
            parser.error("--near must be X,Z")
        try:
            near = (float(parts[0]), float(parts[1]))
        except ValueError:
            parser.error("--near must be X,Z (numbers)")
        if not (math.isfinite(near[0]) and math.isfinite(near[1])):
            parser.error("--near must be finite")
    zone_types = [t.strip() for t in args.zone_types.split(",") if t.strip()] if args.zone_types else None
    if args.zone_types is not None and not zone_types:
        parser.error("--zone-types must list at least one zone")
    if zone_types and args.zone_ratios:
        try:
            parse_zone_ratios(args.zone_ratios, zone_types)
        except ValueError as exc:
            parser.error(str(exc))  # pure usage error: never contacts the bridge
    client = None
    needs_bridge = args.validate or args.skip_existing or args.x0 is None or bool(zone_types)
    if needs_bridge:
        try:
            client = BridgeClient(bridge_url, timeout_s=args.http_timeout_s)
        except ValueError as exc:
            parser.error(str(exc))
    try:
        steps, plan = plan_district(
            client=client, x0=args.x0, z0=args.z0, near=near, cols=args.cols, rows=args.rows, block=args.block, road=args.road,
            axis_mode=args.axis_mode, max_segment=args.max_segment, snap=args.snap, validate=args.validate, skip_existing=args.skip_existing,
            zone_types=zone_types, zone_ratios_text=args.zone_ratios, zone_inset=args.zone_inset, profile=profile,
            tolerance=args.existing_tolerance, coverage_threshold=args.coverage_threshold, max_angle=args.max_angle, graph_step=args.graph_step,
        )
    except DistrictError as exc:
        print_error(prog, exc.message)
        return exc.code
    except ValueError as exc:
        parser.error(str(exc))
    except BridgeUnreachable as exc:
        print_error(prog, f"bridge unreachable: {exc}")
        return EXIT_PREFLIGHT
    except BridgeError as exc:
        print_error(prog, f"bridge error: {exc}")
        return EXIT_PREFLIGHT
    plan["steps_file"] = str(steps_path)
    plan["plan_file"] = str(plan_path)
    try:
        atomic_write_json(steps_path, steps, fsync=not args.no_fsync, indent=2)
        file_plan = dict(plan)
        atomic_write_json(plan_path, file_plan, fsync=not args.no_fsync, indent=2)
    except OSError as exc:
        print_error(prog, f"failed to write plan files: {exc}")
        return EXIT_INTERNAL
    if args.json:
        payload = dict(plan)
        payload["steps"] = steps
        print_json(payload)
    else:
        print(format_human(plan, steps_path, plan_path))
    return EXIT_OK


def main(argv=None) -> int:
    setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
