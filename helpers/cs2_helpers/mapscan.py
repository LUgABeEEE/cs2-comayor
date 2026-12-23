"""Read-only map reconnaissance for the CS2MCP bridge (``mapscan``).

Pure GETs only: this module never sends a POST, never takes the writer lock and never
touches the game except through :class:`cs2_helpers.bridge.BridgeClient`.

What it produces under ``<out>`` (default ``<workdir>/map``):

* ``map.json``  - schema ``cs2-helpers/map-v1``: extent, tiles, roads, junctions count,
  zoning aggregate, terrain raster, natural-resource clusters, summary and warnings;
* ``ascii.txt`` - the bare grid (no header): outer rows ``j`` with z increasing from
  ``extent.z0`` to ``extent.z1``, characters ``i`` with x increasing from ``extent.x0``;
* ``raw/*.json`` - the raw bridge responses that went into the map.

Legend (one glyph per ``cell_m`` x ``cell_m`` cell, sampled at the cell centre):

    ``~``  water: the terrain sample nearest the cell centre has waterDepth > 0.05
    ``H``  at least one Highway road midpoint falls in the cell
    ``+``  at least one other road midpoint falls in the cell
    ``#``  at least one occupied zoning cell (occupied==1) or building position in the cell
    ``*``  a natural-resource cluster centre falls in the cell (only on otherwise empty land;
           fish clusters live on water and are therefore listed in map.json only)
    ``.``  land, nothing else mapped here

Known limitations (also emitted as warnings by the CLI where relevant): the bridge exposes
no water-flow velocity, so upstream/downstream cannot be derived - only water depth; roads
and buildings lists are capped by the bridge (500 / 500) and the road graph by ``limit``.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from . import EXIT_BLOCKED, EXIT_INTERNAL, EXIT_OK, EXIT_PREFLIGHT, EXIT_USAGE
from .bridge import BridgeClient, BridgeError, BridgeUnreachable
from .cli import add_bridge_args, print_error, print_json, resolve_bridge_url, setup_stdio
from .store import atomic_write_json, atomic_write_text, now_iso

TOOL = "mapscan"
MAP_SCHEMA = "cs2-helpers/map-v1"

DEFAULT_CELL_M = 200.0
DEFAULT_TERRAIN_RES = 64
DEFAULT_GRAPH_STEP = 1000.0
TILE_MARGIN_M = 200.0
ROAD_GRAPH_RADIUS_MAX = 2000.0
GRAPH_LIMIT = 3000
FALLBACK_STEP_M = 400.0
FALLBACK_RADIUS_M = 300.0
FALLBACK_LIMIT = 500
MAX_CELLS = 40000
RESOURCE_LAYERS = ("fertility", "ore", "oil", "fish", "forest")
RESOURCE_RESOLUTION = 32
RESOURCE_CLUSTERS = 8

LEGEND = {
    "~": "water (nearest terrain sample waterDepth > 0.05)",
    "H": "Highway road midpoint in cell",
    "+": "other road midpoint in cell",
    "#": "occupied zoning cell or building in cell",
    "*": "natural-resource cluster centre on otherwise empty land (fish is listed in map.json only)",
    ".": "land",
}

GLYPH_ORDER = ("~", "H", "+", "#", "*", ".")


class MapscanError(Exception):
    """Failure with a CLI exit code attached."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = int(code)
        self.message = str(message)


# --------------------------------------------------------------------------- small numeric helpers


def _num(value, default=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    if not math.isfinite(float(value)):
        return default
    return value


def _clean(value: float):
    """Round to 1 decimal; return int when integral (keeps JSON/ASCII maths readable)."""
    v = round(float(value), 1)
    if v == 0:
        v = 0.0
    return int(v) if float(v).is_integer() else v


def cell_of(x: float, z: float, cell_m: float) -> tuple[int, int]:
    """Grid cell (i, j) containing world point (x, z); cells are anchored at the world origin."""
    return int(math.floor(float(x) / float(cell_m))), int(math.floor(float(z) / float(cell_m)))


# --------------------------------------------------------------------------- extent


def compute_extent(tiles, *, include_all: bool, cell_m: float, margin_m: float = TILE_MARGIN_M) -> tuple[dict, dict]:
    """Bounding box of the owned (or all) tiles, expanded by ``margin_m`` and snapped to the
    world-anchored ``cell_m`` grid. Returns (extent, info)."""
    tiles = [t for t in (tiles or []) if isinstance(t, dict)]
    owned = [t for t in tiles if t.get("owned") is True and isinstance(t.get("bounds"), dict)]
    all_b = [t for t in tiles if isinstance(t.get("bounds"), dict)]
    source = "all" if include_all else "owned"
    chosen = all_b if include_all else owned
    fallback = False
    if not chosen:
        if all_b:
            chosen = all_b
            source = "all_fallback"
            fallback = True
        else:
            raise MapscanError(EXIT_PREFLIGHT, "tiles list has no tile bounds to build a map extent from")
    min_x = min(float(t["bounds"]["minX"]) for t in chosen)
    max_x = max(float(t["bounds"]["maxX"]) for t in chosen)
    min_z = min(float(t["bounds"]["minZ"]) for t in chosen)
    max_z = max(float(t["bounds"]["maxZ"]) for t in chosen)
    if not all(math.isfinite(v) for v in (min_x, max_x, min_z, max_z)):
        raise MapscanError(EXIT_PREFLIGHT, "tiles list contains non-finite bounds")
    i0 = int(math.floor((min_x - margin_m) / cell_m))
    i1 = int(math.ceil((max_x + margin_m) / cell_m))
    j0 = int(math.floor((min_z - margin_m) / cell_m))
    j1 = int(math.ceil((max_z + margin_m) / cell_m))
    if i1 <= i0:
        i1 = i0 + 1
    if j1 <= j0:
        j1 = j0 + 1
    cols, rows = i1 - i0, j1 - j0
    if cols * rows > MAX_CELLS:
        raise MapscanError(
            EXIT_USAGE,
            f"map extent would be {cols}x{rows} cells at --cell-m {cell_m:g} (limit {MAX_CELLS}); use a larger --cell-m",
        )
    extent = {
        "x0": _clean(i0 * cell_m),
        "z0": _clean(j0 * cell_m),
        "x1": _clean(i1 * cell_m),
        "z1": _clean(j1 * cell_m),
        "i0": i0,
        "j0": j0,
        "i1": i1,
        "j1": j1,
        "cols": cols,
        "rows": rows,
        "cell_m": cell_m,
    }
    info = {
        "source": source,
        "fallback": fallback,
        "tile_count": len(chosen),
        "owned_tile_count": len(owned),
        "all_tile_count": len(all_b),
        "world_bounds": {"minX": min_x, "maxX": max_x, "minZ": min_z, "maxZ": max_z},
        "margin_m": margin_m,
    }
    return extent, info


# --------------------------------------------------------------------------- roads


def _centers(lo: float, hi: float, step: float) -> list[float]:
    span = max(0.0, float(hi) - float(lo))
    if span <= 0:
        return [float(lo)]
    n = max(1, int(math.ceil(span / float(step) - 1e-9)))
    width = span / n
    return [float(lo) + (k + 0.5) * width for k in range(n)]


def normalize_road(raw_road, *, source: str) -> dict | None:
    """Normalise one road record from /city/road-graph (``road``) or /city/roads (``entity``)."""
    if not isinstance(raw_road, dict):
        return None
    ref = raw_road.get("road") if isinstance(raw_road.get("road"), dict) else raw_road.get("entity")
    ref = ref if isinstance(ref, dict) else {}
    start = raw_road.get("start") if isinstance(raw_road.get("start"), dict) else {}
    end = raw_road.get("end") if isinstance(raw_road.get("end"), dict) else {}
    sx, sz, ex, ez = (_num(start.get("x")), _num(start.get("z")), _num(end.get("x")), _num(end.get("z")))
    if None in (sx, sz, ex, ez):
        return None
    prefab = str(raw_road.get("prefab") or "")
    idx, ver = ref.get("index"), ref.get("version")
    if isinstance(idx, int):
        key = f"{idx}:{ver}"
    else:
        key = f"{prefab}|{sx:.1f},{sz:.1f}|{ex:.1f},{ez:.1f}"
    return {
        "key": key,
        "index": idx,
        "version": ver,
        "prefab": prefab,
        "start": {"x": sx, "z": sz},
        "end": {"x": ex, "z": ez},
        "mid": {"x": (sx + ex) / 2.0, "z": (sz + ez) / 2.0},
        "length": _num(raw_road.get("length")),
        "highway": "highway" in prefab.lower(),
        "flowPercent": _num(raw_road.get("flowPercent")),
        "volume": _num(raw_road.get("volume")),
        "source": source,
    }


def collect_roads(
    client: BridgeClient,
    extent: dict,
    *,
    graph_step: float = DEFAULT_GRAPH_STEP,
    limit: int = GRAPH_LIMIT,
    timeout_s: float | None = None,
    warnings: list | None = None,
) -> dict:
    """Sample /city/road-graph over ``extent`` (centres every ``graph_step``), dedupe by
    road index:version; if the graph endpoint answers with a BridgeError fall back to
    /city/roads sampled every 400 m. Read-only; raises BridgeUnreachable upward."""
    warnings = warnings if warnings is not None else []
    step = float(graph_step)
    x0, z0, x1, z1 = (float(extent["x0"]), float(extent["z0"]), float(extent["x1"]), float(extent["z1"]))
    xs, zs = _centers(x0, x1, step), _centers(z0, z1, step)
    radius = min(ROAD_GRAPH_RADIUS_MAX, int(math.ceil(step * 1.42)) + 40)
    roads: dict[str, dict] = {}
    junctions: set = set()
    truncated = False
    fallback_reason = None
    graph_calls = 0
    for cz in zs:
        for cx in xs:
            params = {"x": _clean(cx), "z": _clean(cz), "radius": radius, "limit": limit}
            try:
                body = client.get("/city/road-graph", params, timeout_s=timeout_s)
            except BridgeError as err:
                fallback_reason = f"{err.status}: {err.error}"
                break
            graph_calls += 1
            items = body.get("roads") if isinstance(body.get("roads"), list) else []
            matched = _num(body.get("roadsMatched"), len(items))
            if matched is not None and (matched > len(items) or len(items) >= limit):
                truncated = True
                warnings.append(
                    {
                        "code": "road_graph_truncated",
                        "where": {"x": _clean(cx), "z": _clean(cz)},
                        "roadsMatched": matched,
                        "returned": len(items),
                        "limit": limit,
                        "message": "road graph sample was truncated; some roads are missing from the map",
                    }
                )
            for item in items:
                road = normalize_road(item, source="road-graph")
                if road is not None and road["key"] not in roads:
                    roads[road["key"]] = road
            juncs = body.get("junctions") if isinstance(body.get("junctions"), list) else []
            for j in juncs:
                if not isinstance(j, dict):
                    continue
                node = j.get("node") if isinstance(j.get("node"), dict) else {}
                pos = j.get("position") if isinstance(j.get("position"), dict) else {}
                key = ("node", node.get("index")) if isinstance(node.get("index"), int) else (
                    "pos", round(float(_num(pos.get("x"), 0.0)), 1), round(float(_num(pos.get("z"), 0.0)), 1)
                )
                junctions.add(key)
        if fallback_reason is not None:
            break
    if fallback_reason is None:
        return {
            "roads": list(roads.values()),
            "junctions_count": len(junctions),
            "source": "road-graph",
            "graph_calls": graph_calls,
            "fallback_calls": 0,
        }

    # ---- fallback: /city/roads sampled every 400 m -------------------------------------------------
    warnings.append(
        {
            "code": "road_graph_fallback",
            "detail": fallback_reason,
            "message": "/city/road-graph failed; fell back to /city/roads sampled every 400 m (no junction data, higher truncation risk)",
        }
    )
    roads = {}
    truncated_fb = False
    fxs, fzs = _centers(x0, x1, FALLBACK_STEP_M), _centers(z0, z1, FALLBACK_STEP_M)
    fallback_calls = 0
    for cz in fzs:
        for cx in fxs:
            params = {"x": _clean(cx), "z": _clean(cz), "radius": int(FALLBACK_RADIUS_M), "limit": int(FALLBACK_LIMIT)}
            try:
                body = client.get("/city/roads", params, timeout_s=timeout_s)
            except BridgeError as err:
                warnings.append(
                    {
                        "code": "roads_fallback_failed",
                        "where": {"x": _clean(cx), "z": _clean(cz)},
                        "detail": f"{err.status}: {err.error}",
                        "message": "road fallback sample failed; roads in this area are missing from the map",
                    }
                )
                continue
            fallback_calls += 1
            items = body.get("roads") if isinstance(body.get("roads"), list) else []
            total = _num(body.get("totalMatches"), len(items))
            if total is not None and total > len(items):
                truncated_fb = True
                warnings.append(
                    {
                        "code": "roads_truncated",
                        "where": {"x": _clean(cx), "z": _clean(cz)},
                        "totalMatches": total,
                        "returned": len(items),
                        "limit": FALLBACK_LIMIT,
                        "message": "/city/roads sample was truncated; some roads are missing from the map",
                    }
                )
            for item in items:
                road = normalize_road(item, source="roads-fallback")
                if road is not None and road["key"] not in roads:
                    roads[road["key"]] = road
    return {
        "roads": list(roads.values()),
        "junctions_count": 0,
        "junctions_available": False,
        "source": "roads-fallback",
        "graph_calls": graph_calls,
        "fallback_calls": fallback_calls,
        "truncated": truncated or truncated_fb,
    }


# --------------------------------------------------------------------------- pure map assembly


def _terrain_sampler(terrain: dict | None):
    """Return f(x, z) -> water depth at the terrain sample nearest to (x, z)."""
    if not isinstance(terrain, dict):
        return lambda x, z: 0.0
    res = terrain.get("resolution")
    depths = terrain.get("waterDepths")
    world_min = _num(terrain.get("worldMin"), -7168.0)
    cell = _num(terrain.get("cellSize"))
    if not isinstance(res, int) or res <= 0 or not isinstance(depths, list) or len(depths) < res * res or not cell or cell <= 0:
        return lambda x, z: 0.0

    def sample(x: float, z: float) -> float:
        col = int(math.floor((x - world_min) / cell))
        row = int(math.floor((z - world_min) / cell))
        col = max(0, min(res - 1, col))
        row = max(0, min(res - 1, row))
        val = depths[row * res + col]
        return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else 0.0

    return sample


def build_grid(
    extent: dict,
    *,
    cell_m: float,
    terrain: dict | None,
    roads: list,
    buildings: list,
    occupied_cells: list,
    resource_markers: list,
) -> tuple[list[str], dict]:
    """Pure ASCII grid builder. Returns (rows, glyph_counts)."""
    cols, rows = int(extent["cols"]), int(extent["rows"])
    i0, j0 = int(extent["i0"]), int(extent["j0"])
    flags = [[{"water": False, "highway": False, "road": False, "building": False, "resource": False} for _ in range(cols)] for _ in range(rows)]
    water_at = _terrain_sampler(terrain)

    def slot(x, z):
        i, j = cell_of(x, z, cell_m)
        if i0 <= i < i0 + cols and j0 <= j < j0 + rows:
            return flags[j - j0][i - i0]
        return None

    for r in range(rows):
        for c in range(cols):
            cx, cz = (i0 + c + 0.5) * cell_m, (j0 + r + 0.5) * cell_m
            if water_at(cx, cz) > 0.05:
                flags[r][c]["water"] = True
    for road in roads:
        if not isinstance(road, dict):
            continue
        start, end, prefab = road.get("start") or {}, road.get("end") or {}, str(road.get("prefab") or "")
        sx, sz, ex, ez = (_num(start.get("x")), _num(start.get("z")), _num(end.get("x")), _num(end.get("z")))
        if None in (sx, sz, ex, ez):
            continue
        s = slot((sx + ex) / 2.0, (sz + ez) / 2.0)
        if s is None:
            continue
        s["highway" if "highway" in prefab.lower() else "road"] = True
    for occ in occupied_cells:
        s = slot(occ[0], occ[1])
        if s is not None:
            s["building"] = True
    for b in buildings:
        pos = b.get("position") if isinstance(b, dict) else None
        if not isinstance(pos, dict):
            continue
        bx, bz = _num(pos.get("x")), _num(pos.get("z"))
        if bx is None or bz is None:
            continue
        s = slot(bx, bz)
        if s is not None:
            s["building"] = True
    for m in resource_markers:
        mx, mz = _num(m.get("x")), _num(m.get("z"))
        if mx is None or mz is None:
            continue
        s = slot(mx, mz)
        if s is not None:
            s["resource"] = True

    counts = {g: 0 for g in GLYPH_ORDER}
    out_rows = []
    for r in range(rows):
        chars = []
        for c in range(cols):
            f = flags[r][c]
            if f["water"]:
                g = "~"
            elif f["highway"]:
                g = "H"
            elif f["road"]:
                g = "+"
            elif f["building"]:
                g = "#"
            elif f["resource"]:
                g = "*"
            else:
                g = "."
            counts[g] += 1
            chars.append(g)
        out_rows.append("".join(chars))
    return out_rows, counts


def demand_summary(demand: dict | None) -> dict:
    demand = demand if isinstance(demand, dict) else {}

    def bd(section):
        sec = demand.get(section) if isinstance(demand.get(section), dict) else {}
        if section == "residential":
            inner = sec.get("buildingDemand") if isinstance(sec.get("buildingDemand"), dict) else {}
            return {
                "low": inner.get("lowDensity"),
                "medium": inner.get("mediumDensity"),
                "high": inner.get("highDensity"),
            }
        return sec.get("buildingDemand")

    return {
        "residential": bd("residential"),
        "commercial": bd("commercial"),
        "industrial": bd("industrial"),
        "office": bd("office"),
    }


def summarize(overview: dict | None, demand: dict | None, services: dict | None, labor: dict | None) -> dict:
    overview = overview if isinstance(overview, dict) else {}
    services = services if isinstance(services, dict) else {}
    water = services.get("water") if isinstance(services.get("water"), dict) else {}
    elec = services.get("electricity") if isinstance(services.get("electricity"), dict) else {}
    garbage = services.get("garbage") if isinstance(services.get("garbage"), dict) else {}
    labor = labor if isinstance(labor, dict) else {}
    return {
        "cityName": overview.get("cityName"),
        "population": overview.get("population"),
        "money": overview.get("money"),
        "averageHappiness": overview.get("averageHappiness"),
        "averageHealth": overview.get("averageHealth"),
        "gameYear": overview.get("gameYear"),
        "unemploymentRate": labor.get("unemploymentRate"),
        "demand": demand_summary(demand),
        "water": {k: water.get(k) for k in ("freshCapacity", "freshConsumption", "sewageCapacity", "sewageConsumption", "freshImport", "sewageExport")},
        "electricity": {k: elec.get(k) for k in ("production", "consumption", "import", "export", "batteryCharge", "batteryCapacity")},
        "garbage": {"accumulationRate": garbage.get("accumulationRate")},
    }


def assemble_map(raw: dict, *, cell_m: float, terrain_res: int, include_all: bool, graph_step: float,
                 extent: dict, extent_info: dict, roads_result: dict, warnings: list) -> dict:
    """Pure assembly of ``map.json`` from already-fetched raw bodies."""
    overview = raw.get("overview")
    demand = raw.get("demand")
    services = raw.get("services")
    labor = raw.get("labor")
    terrain = raw.get("terrain") if isinstance(raw.get("terrain"), dict) else None
    zoning = raw.get("zoning") if isinstance(raw.get("zoning"), dict) else {}
    zcells = raw.get("zoning_cells") if isinstance(raw.get("zoning_cells"), dict) else {}
    buildings_body = raw.get("buildings") if isinstance(raw.get("buildings"), dict) else {}
    tiles_body = raw.get("tiles_list") if isinstance(raw.get("tiles_list"), dict) else {}
    tiles = tiles_body.get("tiles") if isinstance(tiles_body.get("tiles"), list) else []
    cells = zcells.get("cells") if isinstance(zcells.get("cells"), list) else []
    buildings = buildings_body.get("buildings") if isinstance(buildings_body.get("buildings"), list) else []
    resources = raw.get("resources") if isinstance(raw.get("resources"), dict) else {}

    occupied = []
    occupied_n = 0
    zoned_n = 0
    for c in cells:
        if not isinstance(c, (list, tuple)) or len(c) < 4:
            continue
        if c[2] != -1:
            zoned_n += 1
        if c[3] == 1:
            occupied_n += 1
            occupied.append((c[0], c[1]))
    resource_markers = []
    for layer in RESOURCE_LAYERS:
        body = resources.get(layer) if isinstance(resources.get(layer), dict) else {}
        for cl in body.get("clusters") or []:
            center = cl.get("center") if isinstance(cl, dict) else None
            if isinstance(center, dict):
                resource_markers.append({"x": center.get("x"), "z": center.get("z"), "resource": layer})

    roads = roads_result["roads"]
    rows, glyph_counts = build_grid(
        extent,
        cell_m=cell_m,
        terrain=terrain,
        roads=roads,
        buildings=buildings,
        occupied_cells=occupied,
        resource_markers=resource_markers,
    )
    terrain_out = None
    if terrain is not None:
        terrain_out = {
            "resolution": terrain.get("resolution"),
            "cell_size": terrain.get("cellSize"),
            "world_min": terrain.get("worldMin"),
            "world_max": terrain.get("worldMax"),
            "heights": terrain.get("heights"),
            "water_depths": terrain.get("waterDepths"),
        }
    return {
        "schema": MAP_SCHEMA,
        "tool": TOOL,
        "generated_at": now_iso(),
        "params": {"cell_m": cell_m, "terrain_res": terrain_res, "all": bool(include_all), "graph_step": graph_step},
        "extent": extent,
        "extent_source": extent_info,
        "cell_m": cell_m,
        "origin_cell": {
            "i0": extent["i0"],
            "j0": extent["j0"],
            "i1": extent["i1"],
            "j1": extent["j1"],
            "rule": "cell (i,j) covers x in [i*cell_m,(i+1)*cell_m), z in [j*cell_m,(j+1)*cell_m); its centre is ((i+0.5)*cell_m,(j+0.5)*cell_m). ascii.txt has one line per j from j0 (smallest z) to j1-1 and one character per i from i0 (smallest x) to i1-1.",
        },
        "legend": LEGEND,
        "tiles": tiles,
        "tiles_info": raw.get("tiles_info"),
        "roads": roads,
        "roads_source": roads_result.get("source"),
        "graph_calls": roads_result.get("graph_calls"),
        "fallback_calls": roads_result.get("fallback_calls"),
        "junctions_count": roads_result.get("junctions_count"),
        "junctions_available": roads_result.get("source") == "road-graph",
        "buildings": {
            "totalMatches": buildings_body.get("totalMatches"),
            "returned": buildings_body.get("returned", len(buildings)),
            "items": [
                {"entity": b.get("entity"), "prefab": b.get("prefab"), "position": b.get("position")}
                for b in buildings
                if isinstance(b, dict)
            ],
        },
        "resources": {
            layer: {
                "clusters": (resources.get(layer) or {}).get("clusters") if isinstance(resources.get(layer), dict) else None,
                "totals": (resources.get(layer) or {}).get("totals") if isinstance(resources.get(layer), dict) else None,
            }
            for layer in RESOURCE_LAYERS
        },
        "resource_markers": resource_markers,
        "zoning": {
            "cells": len(cells),
            "zoned": zoned_n,
            "occupied": occupied_n,
            "free": len(cells) - zoned_n,
            "by_zone": zoning.get("byZone") if isinstance(zoning.get("byZone"), dict) else {},
            "zone_names": zcells.get("zones") if isinstance(zcells.get("zones"), list) else [],
            "zonableCells": zoning.get("zonableCells"),
            "zonedCells": zoning.get("zonedCells"),
        },
        "terrain": terrain_out,
        "summary": summarize(overview, demand, services, labor),
        "ascii": {"rows": rows, "glyph_counts": glyph_counts, "row_order": "j ascending (z from extent.z0 to extent.z1)", "col_order": "i ascending (x from extent.x0 to extent.x1)"},
        "warnings": warnings,
    }


def summarize_for_json(map_obj: dict, outputs: dict) -> dict:
    """Compact stdout payload for ``--json`` (the full map stays in map.json)."""
    return {
        "schema": MAP_SCHEMA,
        "ok": True,
        "generated_at": map_obj["generated_at"],
        "extent": map_obj["extent"],
        "cell_m": map_obj["cell_m"],
        "ascii": map_obj["ascii"]["rows"],
        "glyph_counts": map_obj["ascii"]["glyph_counts"],
        "legend": LEGEND,
        "summary": map_obj["summary"],
        "roads_source": map_obj["roads_source"],
        "roads_count": len(map_obj["roads"]),
        "junctions_count": map_obj["junctions_count"],
        "tiles_count": len(map_obj["tiles"]),
        "zoning": {k: map_obj["zoning"][k] for k in ("cells", "zoned", "occupied", "free")},
        "warnings": map_obj["warnings"],
        "outputs": outputs,
    }


# --------------------------------------------------------------------------- scan (orchestration)


def _get_optional(client, path, params, warnings, *, raw, key, timeout_s=None):
    try:
        body = client.get(path, params, timeout_s=timeout_s)
    except BridgeError as err:
        warnings.append({"code": f"{key}_unavailable", "path": path, "detail": f"{err.status}: {err.error}", "message": f"GET {path} failed; {key} omitted from the map"})
        return None
    raw[key] = body
    return body


def scan(client: BridgeClient, *, out_dir, include_all: bool = False, cell_m: float = DEFAULT_CELL_M,
         terrain_res: int = DEFAULT_TERRAIN_RES, graph_step: float = DEFAULT_GRAPH_STEP) -> tuple[dict, dict]:
    """Run the whole read-only scan, write outputs and return (map, outputs)."""
    warnings: list = []
    raw: dict = {}
    # ---- preflight (GET only) -----------------------------------------------------------------
    try:
        ping = client.ping()
    except (BridgeError, BridgeUnreachable) as exc:
        raise MapscanError(EXIT_PREFLIGHT, f"preflight failed: cannot reach bridge /ping: {exc}") from exc
    if ping.get("ok") is not True or ping.get("mod") != "CS2MCP":
        raise MapscanError(EXIT_PREFLIGHT, f"preflight failed: /ping did not identify a CS2MCP bridge (got {ping!r})")
    try:
        state = client.get("/state", timeout_s=client.poll_timeout())
    except (BridgeError, BridgeUnreachable) as exc:
        raise MapscanError(EXIT_PREFLIGHT, f"preflight failed: GET /state: {exc}") from exc
    if state.get("cityLoaded") is not True or state.get("gameMode") != "Game":
        raise MapscanError(EXIT_PREFLIGHT, f"preflight failed: no city loaded in play mode (gameMode={state.get('gameMode')!r}, cityLoaded={state.get('cityLoaded')!r})")

    def required(key, path, params=None):
        try:
            body = client.get(path, params)
        except BridgeError as err:
            if err.status == 409 and ("no city loaded" in err.error.lower() or "city entity not initialized" in err.error.lower()):
                raise MapscanError(EXIT_PREFLIGHT, f"GET {path}: {err.error}") from err
            raise MapscanError(EXIT_BLOCKED, f"required read GET {path} failed: {err}") from err
        except BridgeUnreachable as exc:
            raise MapscanError(EXIT_PREFLIGHT, f"GET {path}: {exc}") from exc
        raw[key] = body
        return body

    overview = required("overview", "/city/overview")
    demand = required("demand", "/city/demand")
    services = required("services", "/city/services")
    tiles_body = required("tiles_list", "/city/tiles/list", {"limit": 1000, "features": "false"})
    tiles = tiles_body.get("tiles") if isinstance(tiles_body.get("tiles"), list) else []
    total_matches = _num(tiles_body.get("totalMatches"), len(tiles))
    if total_matches is not None and total_matches > len(tiles):
        warnings.append({"code": "tiles_truncated", "totalMatches": total_matches, "returned": len(tiles), "message": "tiles list was truncated at the bridge limit (1000); extent may be incomplete"})
    tiles_info = _get_optional(client, "/city/tiles", None, warnings, raw=raw, key="tiles_info")
    terrain = _get_optional(client, "/city/terrain", {"resolution": int(terrain_res)}, warnings, raw=raw, key="terrain")
    if isinstance(terrain, dict):
        res = terrain.get("resolution")
        if not (isinstance(res, int) and isinstance(terrain.get("heights"), list) and isinstance(terrain.get("waterDepths"), list) and len(terrain["heights"]) >= res * res and len(terrain["waterDepths"]) >= res * res):
            warnings.append({"code": "terrain_malformed", "message": "/city/terrain response is missing a full heights/waterDepths raster; water is not rendered"})
            raw["terrain"] = None
    _get_optional(client, "/city/zoning", None, warnings, raw=raw, key="zoning")
    _get_optional(client, "/city/zoning/cells", None, warnings, raw=raw, key="zoning_cells")
    labor = _get_optional(client, "/city/labor", None, warnings, raw=raw, key="labor")
    buildings = _get_optional(client, "/city/buildings", {"limit": 500}, warnings, raw=raw, key="buildings")
    if isinstance(buildings, dict):
        b_total = _num(buildings.get("totalMatches"), len(buildings.get("buildings") or []))
        b_ret = len(buildings.get("buildings") or [])
        if b_total is not None and b_total > b_ret:
            warnings.append({"code": "buildings_truncated", "totalMatches": b_total, "returned": b_ret, "limit": 500, "message": "buildings list is capped at 500 by the bridge; some buildings are missing from the map (# still uses occupied zoning cells)"})
    resources = {}
    for layer in RESOURCE_LAYERS:
        body = _get_optional(client, "/city/resources", {"resource": layer, "resolution": RESOURCE_RESOLUTION, "clusters": RESOURCE_CLUSTERS}, warnings, raw=raw, key=f"resources_{layer}")
        if isinstance(body, dict):
            resources[layer] = body
    raw["resources"] = resources

    extent, extent_info = compute_extent(tiles, include_all=include_all, cell_m=cell_m)
    if extent_info["fallback"]:
        warnings.append({"code": "no_owned_tiles", "message": "no owned tiles were returned; the extent falls back to all tiles"})
    try:
        roads_result = collect_roads(client, extent, graph_step=graph_step, warnings=warnings)
    except BridgeUnreachable as exc:
        raise MapscanError(EXIT_PREFLIGHT, f"bridge connection failed while sampling roads: {exc}") from exc
    raw["roads_result"] = roads_result
    raw["ping"] = ping
    raw["state"] = state

    map_obj = assemble_map(
        {**raw, "labor": labor},
        cell_m=cell_m,
        terrain_res=terrain_res,
        include_all=include_all,
        graph_step=graph_step,
        extent=extent,
        extent_info=extent_info,
        roads_result=roads_result,
        warnings=warnings,
    )
    map_obj["bridge"] = {"url": client.base_url, "mod": ping.get("mod"), "version": ping.get("version")}
    map_obj["state"] = {"cityName": state.get("cityName"), "simulation": state.get("simulation")}

    # ---- write outputs (never the game) -----------------------------------------------------------
    out = Path(out_dir)
    raw_dir = out / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_files = []
    raw_map = {
        "ping": ping, "state": state, "overview": overview, "demand": demand, "services": services,
        "labor": labor, "tiles_list": tiles_body, "tiles_info": tiles_info, "terrain": terrain if raw.get("terrain") is not None else None,
        "zoning": raw.get("zoning"), "zoning_cells": raw.get("zoning_cells"), "buildings": buildings,
        "roads": {"source": roads_result.get("source"), "roads": roads_result["roads"], "junctions_count": roads_result.get("junctions_count"), "graph_calls": roads_result.get("graph_calls"), "fallback_calls": roads_result.get("fallback_calls")},
    }
    for layer in RESOURCE_LAYERS:
        if layer in resources:
            raw_map[f"resources_{layer}"] = resources[layer]
    for name, body in raw_map.items():
        if body is None:
            continue
        path = raw_dir / f"{name}.json"
        atomic_write_json(path, body, fsync=False)
        raw_files.append(str(path))
    ascii_text = "\n".join(map_obj["ascii"]["rows"]) + "\n"
    ascii_path = out / "ascii.txt"
    atomic_write_text(ascii_path, ascii_text, fsync=False)
    map_path = out / "map.json"
    map_obj["outputs"] = {"map": str(map_path), "ascii": str(ascii_path), "raw_dir": str(raw_dir)}
    map_obj["raw_files"] = raw_files
    atomic_write_json(map_path, map_obj, fsync=False)
    return map_obj, map_obj["outputs"]


# --------------------------------------------------------------------------- CLI


def build_parser(prog: str = "mapscan") -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Read-only city map reconnaissance: GET terrain, tiles, roads, buildings, zoning, resources, overview and demand; print an ASCII map and save map.json/ascii.txt/raw/*.json. Never sends a POST.",
    )
    add_bridge_args(parser)
    parser.add_argument("--out", default=None, metavar="DIR", help="Output directory for map.json / ascii.txt / raw/ (default: <workdir>/map)")
    parser.add_argument("--all", action="store_true", help="Use every tile from /city/tiles/list for the extent instead of only owned tiles")
    parser.add_argument("--cell-m", type=float, default=DEFAULT_CELL_M, metavar="M", help=f"ASCII / grid cell size in metres (default {DEFAULT_CELL_M:g})")
    parser.add_argument("--terrain-res", type=int, default=DEFAULT_TERRAIN_RES, metavar="N", help=f"/city/terrain resolution 16-256 (default {DEFAULT_TERRAIN_RES})")
    parser.add_argument("--graph-step", type=float, default=DEFAULT_GRAPH_STEP, metavar="M", help=f"Road-graph sampling spacing in metres, 100-1400 (default {DEFAULT_GRAPH_STEP:g})")
    parser.add_argument("--http-timeout-s", type=float, default=30.0, metavar="S", help="Socket timeout for reads (default 30)")
    return parser


def _validate_args(parser, args):
    if not (isinstance(args.cell_m, float) and math.isfinite(args.cell_m) and 20.0 <= args.cell_m <= 2000.0):
        parser.error("--cell-m must be a finite number between 20 and 2000")
    if not (16 <= args.terrain_res <= 256):
        parser.error("--terrain-res must be between 16 and 256")
    if not (isinstance(args.graph_step, float) and math.isfinite(args.graph_step) and 100.0 <= args.graph_step <= 1400.0):
        parser.error("--graph-step must be between 100 and 1400 (the bridge caps the graph radius at 2000 m)")
    if not (math.isfinite(args.http_timeout_s) and args.http_timeout_s > 0):
        parser.error("--http-timeout-s must be > 0")


def format_human(map_obj: dict) -> str:
    ext = map_obj["extent"]
    lines = [
        f"mapscan {map_obj['generated_at']}  city={map_obj['summary'].get('cityName')}  bridge={map_obj.get('bridge', {}).get('mod')} {map_obj.get('bridge', {}).get('version')}",
        f"extent x[{ext['x0']}, {ext['x1']}) z[{ext['z0']}, {ext['z1']})  cell={map_obj['cell_m']:g} m  grid={ext['cols']}x{ext['rows']}  source={map_obj['extent_source']['source']} ({map_obj['extent_source']['tile_count']} tiles)",
        f"legend: ~ water  H highway  + road  # building  * resource  . land",
        "",
    ]
    lines.extend(map_obj["ascii"]["rows"])
    counts = map_obj["ascii"]["glyph_counts"]
    s = map_obj["summary"]
    lines += [
        "",
        "cells: " + " ".join(f"{g}={counts.get(g, 0)}" for g in GLYPH_ORDER),
        f"roads: {len(map_obj['roads'])} ({map_obj['roads_source']})  junctions: {map_obj['junctions_count']}  buildings: {map_obj['buildings']['returned']}  zoning cells: {map_obj['zoning']['cells']} (zoned {map_obj['zoning']['zoned']}, occupied {map_obj['zoning']['occupied']})",
        f"summary: POP {s.get('population')}  MONEY {s.get('money')}  HAPPY {s.get('averageHappiness')}  UNEMP {s.get('unemploymentRate')}",
        "water flow direction: NOT DETERMINABLE (the bridge exposes water depth only, no velocity field) - verify upstream/downstream in-game before siting pumps/outlets",
    ]
    outs = map_obj["outputs"]
    lines.append(f"saved: {outs['map']}  {outs['ascii']}  {outs['raw_dir']}")
    if map_obj["warnings"]:
        lines.append(f"warnings ({len(map_obj['warnings'])}):")
        for w in map_obj["warnings"]:
            lines.append(f"  - [{w.get('code')}] {w.get('message')}")
    return "\n".join(lines)


def run_cli(argv=None, *, prog: str = "mapscan") -> int:
    parser = build_parser(prog)
    args = parser.parse_args(argv)
    _validate_args(parser, args)
    try:
        bridge_url = resolve_bridge_url(args.bridge_url)
    except ValueError as exc:
        parser.error(str(exc))
    out_dir = args.out
    if not out_dir:
        if not args.workdir:
            parser.error("--workdir DIR or --out DIR is required (or set CS2_HELPER_WORKDIR)")
        out_dir = str(Path(args.workdir).expanduser().resolve() / "map")
    try:
        client = BridgeClient(bridge_url, timeout_s=args.http_timeout_s)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        map_obj, outputs = scan(
            client,
            out_dir=out_dir,
            include_all=bool(args.all),
            cell_m=float(args.cell_m),
            terrain_res=int(args.terrain_res),
            graph_step=float(args.graph_step),
        )
    except MapscanError as exc:
        print_error(prog, exc.message)
        return exc.code
    except (OSError, ValueError) as exc:
        print_error(prog, f"failed to write map outputs: {exc}")
        return EXIT_INTERNAL
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print_error(prog, f"internal error: {type(exc).__name__}: {exc}")
        return EXIT_INTERNAL
    if args.json:
        print_json(summarize_for_json(map_obj, outputs))
    else:
        print(format_human(map_obj))
    return EXIT_OK


def main(argv=None) -> int:
    setup_stdio()
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
