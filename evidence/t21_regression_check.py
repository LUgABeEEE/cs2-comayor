#!/usr/bin/env python3
"""t21 independent regression model/check for V1-F1, V1-F2, V1-F3.

No network, no imports from helpers/tests, no C# execution: this is an independent
Python transcription of the fixed rules plus narrow source-pattern assertions that the
C# in bridge/CS2MCP.Bridge actually contains the fixed shapes. It does NOT replace a
Unity runtime test (the DLL is not deployed by t21).
"""
from __future__ import annotations

import itertools
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRIDGE = ROOT / "bridge" / "CS2MCP.Bridge"
PROBE_SRC = (BRIDGE / "RequestHandlers.Diagnostics.FreightProbe.cs").read_text(encoding="utf-8")
FREIGHT_SRC = (BRIDGE / "RequestHandlers.Diagnostics.Freight.cs").read_text(encoding="utf-8")
SERVICES_SRC = (BRIDGE / "RequestHandlers.Diagnostics.Services.cs").read_text(encoding="utf-8")

checks = 0
failures: list[str] = []
observations: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global checks
    checks += 1
    if cond:
        print(f"PASS {name}" + (f" :: {detail}" if detail else ""))
    else:
        print(f"FAIL {name}" + (f" :: {detail}" if detail else ""))
        failures.append(name)


# ---------------------------------------------------------------------------
# A. Source-shape assertions (the C# contains the fixed logic, not the old bug)
# ---------------------------------------------------------------------------
print("== A. Source assertions ==")
rev_start = PROBE_SRC.find("// Reverse reachability:")
rev_end = PROBE_SRC.find("if (reverseReach)", rev_start)
rev_block = PROBE_SRC[rev_start:rev_end] if rev_start >= 0 and rev_end > rev_start else ""
check("A1 reverse block present", bool(rev_block), f"chars={len(rev_block)}")
check("A2 reverse BFS seeds from target set tn", "foreach (Entity t in tn) if (rev.Add(t)) rq.Enqueue(t);" in rev_block)
check("A3 reverse BFS checks arrival at source set sn", "if (sn.Contains(cur)) { reverseReach = true; break; }" in rev_block)
check("A4 reverse BFS walks OUT arcs from target (not inArcs from target)", "outArcs.TryGetValue(cur, out var nextFromTarget)" in rev_block and "inArcs" not in rev_block)
check("A5 inArcs no longer exists in FreightProbe.cs", "inArcs" not in PROBE_SRC)
check("A6 one_way_against_route branch still sets reachable=false", re.search(r"if \(reverseReach\)\s*\{\s*reachable = false;\s*reasonCodes\.Add\(\"one_way_against_route\"\);", PROBE_SRC) is not None)
check("A7 unknown-direction branch still returns null", "reachable = null;\n                        reasonCodes.Add(\"direction_unknown_edges_on_path\");" in PROBE_SRC)
check("A8 confidence/native flags unchanged", '["confidence"] = "graph-heuristic-not-native-pathfinder"' in PROBE_SRC and '["nativePathfind"] = false' in PROBE_SRC and '["applied"] = false' in PROBE_SRC)

check("A9 existingCargoTrainLinesInService no longer literal 0", '["existingCargoTrainLinesInService"] = 0' not in PROBE_SRC)
check("A10 existingCargoTrainLinesInService assigned from parameter", '["existingCargoTrainLinesInService"] = existingCargoTrainLines,' in PROBE_SRC)
check("A11 probe signature accepts int? existingCargoTrainLines", "List<DiagFreightStop> cargoStops, int? existingCargoTrainLines)" in PROBE_SRC)
check("A12 Freight.cs derives count from cargoRouteCounts[train] guarded by lines array presence", 'linesArrayPresent && cargoRouteCounts.TryGetValue("train", out int knownTrainCargoLines)' in FREIGHT_SRC)
check("A13 Freight.cs passes count into probe", "stops, cargoStops, existingCargoTrainLines);" in FREIGHT_SRC)
check("A14 probe exposes source + unavailable reason fields", '["existingCargoTrainLinesSource"]' in PROBE_SRC and '["existingCargoTrainLinesUnavailableReason"]' in PROBE_SRC)

check("A15 Services excluded list no longer gated on MaxWorkers-missing only", "if (!(b.Employees.HasValue && b.MaxWorkers.HasValue))" in SERVICES_SRC)
check("A16 Services excluded reasons cover missing Employee buffer", "missing_Employee_buffer (WorkProvider.m_MaxWorkers present" in SERVICES_SRC)
check("A17 Services excluded reasons cover missing WorkProvider", "missing_WorkProvider_m_MaxWorkers (Employee buffer present" in SERVICES_SRC)
check("A18 Services excluded reasons cover both missing", "missing_Employee_buffer_and_WorkProvider_m_MaxWorkers" in SERVICES_SRC)
check("A19 staffCoverage exposes employee-only/max-only counts + excludedStaffSubset", "buildingsWithEmployeesOnly = staffEmployeesOnly" in SERVICES_SRC and "buildingsWithMaxWorkersOnly = staffMaxWorkersOnly" in SERVICES_SRC and "excludedStaffSubset = staffExcluded" in SERVICES_SRC)


# ---------------------------------------------------------------------------
# B. Rail pair model (transcribed from fixed DiagProbePair)
# ---------------------------------------------------------------------------
print("\n== B. Rail directed-graph model (DiagProbePair logic) ==")


def edge_name(e):
    return e["id"]


def build_undirected(edges):
    """C# union-find: edges are unioned when they share an endpoint node."""
    parent = {e["id"]: e["id"] for e in edges}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    node_owner = {}
    for e in edges:
        for node in (e["u"], e["v"]):
            if node in node_owner:
                a, b = find(node_owner[node]), find(e["id"])
                if a != b:
                    parent[a] = b
            else:
                node_owner[node] = e["id"]
    return find


def pair_result(edges, start_edge_id, target_edge_id):
    """Mirror of fixed DiagProbePair. Edge dict: id,u,v,forward,backward,unknown."""
    out_arcs = {}
    for e in edges:
        if e["unknown"] or e["u"] is None or e["v"] is None:
            continue
        if e["forward"]:
            out_arcs.setdefault(e["u"], []).append((e["v"], e["id"]))
        if e["backward"]:
            out_arcs.setdefault(e["v"], []).append((e["u"], e["id"]))
    find = build_undirected(edges)
    se = next(e for e in edges if e["id"] == start_edge_id)
    te = next(e for e in edges if e["id"] == target_edge_id)
    sn = {se["u"], se["v"]}
    tn = {te["u"], te["v"]}
    # C# resolves adjacent edges from the node sets
    start_edges = [e for e in edges if e["u"] in sn or e["v"] in sn]
    target_edges = [e for e in edges if e["u"] in tn or e["v"] in tn]
    start_unknown = any(e["unknown"] for e in start_edges)
    target_unknown = any(e["unknown"] for e in target_edges)
    undirected = any(find(e["id"]) == find(start_edges[0]["id"]) for e in target_edges)
    reasons = []
    reachable = None
    hops = -1
    forward_reach = False
    reverse_reach = False
    if len(sn) == 0 or len(tn) == 0:
        reasons.append("from_stop_no_rail_nodes" if len(sn) == 0 else "to_stop_no_rail_nodes")
    else:
        # forward BFS from source node set along out arcs
        seen = set()
        q = []
        for s in sn:
            if s not in seen:
                seen.add(s)
                q.append((s, 0))
        while q:
            cur, d = q.pop(0)
            if cur in tn:
                forward_reach = True
                hops = d
                break
            for nxt, _ in out_arcs.get(cur, []):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append((nxt, d + 1))
        # FIXED reverse reachability: BFS from target set along OUT arcs, looking for source set.
        # (Computed here for invariants; the C# only consults it when !forwardReach.)
        seen2 = set()
        q2 = []
        for t in tn:
            if t not in seen2:
                seen2.add(t)
                q2.append(t)
        while q2:
            cur = q2.pop(0)
            if cur in sn:
                reverse_reach = True
                break
            for nxt, _ in out_arcs.get(cur, []):
                if nxt not in seen2:
                    seen2.add(nxt)
                    q2.append(nxt)
        if forward_reach:
            reachable = True
        elif not undirected:
            reachable = False
            reasons.append("line_break_gap")
        else:
            if reverse_reach:
                reachable = False
                reasons.append("one_way_against_route")
            elif start_unknown or target_unknown:
                reachable = None
                reasons.append("direction_unknown_edges_on_path")
            else:
                reachable = False
                reasons.append("switch_no_turn_or_direction_conflict")
    if reachable is not True:
        reasons.append("native_unknown")
    return {
        "reachable": reachable,
        "hops": hops if forward_reach else None,
        "reasons": reasons,
        "undirected": undirected,
        "forward_reach": forward_reach,
        "reverse_reach": reverse_reach,
        "start_unknown": start_unknown,
        "target_unknown": target_unknown,
    }


def E(eid, u, v, forward=False, backward=False, unknown=False):
    return {"id": eid, "u": u, "v": v, "forward": forward, "backward": backward, "unknown": unknown}


# M-RL-1 forward one-way (same-edge pair shares both endpoint nodes -> trivially true with 0 hops)
r = pair_result([E("e1", "A", "B", forward=True)], "e1", "e1")
check("B1 forward one-way same-edge A->B: reachable true hops 0 (shared endpoint nodes)", r["reachable"] is True and r["hops"] == 0 and r["reasons"] == [], str(r))

# M-RL-2 reverse of one-way (V1-F1 exact scenario: from B to A on edge A->B)
r = pair_result([E("e1", "A", "B", forward=True)], "e1", "e1")
# same-edge pair is trivially true because sn==tn contains endpoints; a real reverse pair uses two distinct stops/edges.
# Build the reverse pair as two stops joined by one forward edge A->B: stop at B-side is a distinct edge B->?; instead
# model the verifier's M-RL-2 shape: graph A->B and the pair node sets are {B} -> {A}. The C# pair uses edge endpoint
# sets, so to get fromSet {B,...} without A and toSet {A,...} without B we use a chain C->B (wait: arcs) ...
# Use explicit graph: edges A->B forward, plus target edge A->A2? endpoints sets must be disjoint to avoid hop0.
# Shape: start stop at node B reached by edge B->? no: simpler 3 edges: X->B (forward), A->B (forward), A->Y (forward).
# Start edge = X->B  => sn={X,B}; target edge = A->Y => tn={A,Y}; undirected: edges share node A? start edge X-B no shared
# with target A-Y unless middle A->B links them: add edge A->B forward. Then arcs: X->B, A->B, A->Y. Forward from {X,B}:
# reaches only B (dead end). Reverse from {A,Y}: outArcs[A]=B,Y -> reaches B; B in sn -> reverseReach True.
rev_edges = [E("start", "X", "B", forward=True), E("mid", "A", "B", forward=True), E("target", "A", "Y", forward=True)]
r = pair_result(rev_edges, "start", "target")
check("B2 V1-F1 reverse one-way (start X->B, target A->Y, mid A->B): reachable false + one_way_against_route (NOT switch...)",
      r["reachable"] is False and r["reasons"] == ["one_way_against_route", "native_unknown"] and "switch_no_turn_or_direction_conflict" not in r["reasons"] and r["reverse_reach"] and not r["forward_reach"],
      str(r))

# M-RL-3 simple chain A->B->C: from stop near A? Use edges AB, BC: pair start=AB target=BC -> sn={A,B}, tn={B,C} share B => true hop0.
# Distinct non-adjacent edges: A->B->C->D, start=AB target=CD: sn={A,B}, tn={C,D}; forward B->C reaches C => true hops 2? BFS from A/B: B at 0 -> C at 1 => hops1.
chain = [E("ab", "A", "B", forward=True), E("bc", "B", "C", forward=True), E("cd", "C", "D", forward=True)]
r = pair_result(chain, "ab", "cd")
check("B3 chain A->B->C->D: AB to CD forward reachable true hops 1", r["reachable"] is True and r["hops"] == 1 and r["reasons"] == [], str(r))
r = pair_result(chain, "cd", "ab")
check("B4 chain reverse CD to AB: false + one_way_against_route", r["reachable"] is False and r["reasons"] == ["one_way_against_route", "native_unknown"], str(r))

# M-RL-4 invert-only edge B->A (backward relative to curve A->B)
inv = [E("e", "A", "B", backward=True)]
r = pair_result(inv, "e", "e")
check("B5 invert-only same edge trivial true (both endpoints in both sets)", r["reachable"] is True, str(r))
# Use two-edge reverse pair with backward lanes: edge1 C->A backward (arc A->C), edge2 A->B backward (arc B->A)? Build
# graph with only backwards arcs: arcs B->A and C->B? Let's do edges curve A->B backward (arc B->A), curve A->C backward (arc C->A).
back_edges = [E("s", "A", "B", backward=True), E("t", "A", "C", backward=True)]
# arcs: B->A, C->A. sn(start=s)={A,B}; tn(target=t)={A,C} share A -> true hop0. Not useful.
# Keep invert-only direction test with forward/backward checks in adjacent pair where undirected path via sink:
r = pair_result([E("s", "X", "P", backward=True), E("m", "P", "Q", backward=True), E("t", "Y", "Q", backward=True)], "s", "t")
# arcs: P->X, Q->P, Q->Y. sn={X,P}, tn={Y,Q}. forward from X,P: P->X only => X; no target. undirected connected via P-Q-Y.
# reverse from {Y,Q}: Q->P, Q->Y => reaches P in sn -> reverse true => one_way_against_route.
check("B6 backward(Invert)-only arcs: reverse direction only => one_way_against_route", r["reachable"] is False and r["reasons"] == ["one_way_against_route", "native_unknown"] and r["reverse_reach"], str(r))

# Twoway edge
two = [E("e", "A", "B", forward=True, backward=True)]
r1 = pair_result(two, "e", "e")
check("B7 twoway same edge: true both directions", r1["reachable"] is True, str(r1))
# twoway chain pair non-adjacent
two_chain = [E("ab", "A", "B", forward=True, backward=True), E("bc", "B", "C", forward=True, backward=True), E("cd", "C", "D", forward=True, backward=True)]
r = pair_result(two_chain, "cd", "ab")
check("B8 twoway chain reverse CD to AB: true hops 1", r["reachable"] is True and r["hops"] == 1, str(r))

# disconnected
disc = [E("ab", "A", "B", forward=True), E("cd", "C", "D", forward=True)]
r = pair_result(disc, "ab", "cd")
check("B9 disconnected: false + line_break_gap", r["reachable"] is False and r["reasons"] == ["line_break_gap", "native_unknown"] and not r["undirected"], str(r))

# unknown direction only: two distant unknown edges joined by an unknown middle edge; disjoint endpoint sets
unk = [E("s", "A", "B", unknown=True), E("m", "B", "C", unknown=True), E("t", "C", "D", unknown=True)]
r = pair_result(unk, "s", "t")
check("B10 unknown direction edges (disjoint stops, connected): null + direction_unknown_edges_on_path (never guessed)", r["reachable"] is None and r["reasons"] == ["direction_unknown_edges_on_path", "native_unknown"] and r["undirected"], str(r))

# known forward edges at both stops connected by an unknown-direction middle edge B-C
mix = [E("s", "A", "B", forward=True), E("m", "B", "C", unknown=True), E("t", "C", "D", forward=True)]
r = pair_result(mix, "s", "t")
check("B11 mixed known/unknown connected (disjoint stops): null + direction_unknown_edges_on_path", r["reachable"] is None and r["reasons"] == ["direction_unknown_edges_on_path", "native_unknown"] and r["undirected"] and not r["reverse_reach"], str(r))

# sink pattern -> switch_no_turn_or_direction_conflict (undirected connected, neither direction works, no unknown)
sink = [E("s", "A", "B", forward=True), E("m1", "B", "M", forward=True), E("m2", "C", "M", forward=True), E("t", "D", "C", forward=True)]
r = pair_result(sink, "s", "t")
# start edge s: sn={A,B}; target edge t: D->C so tn={D,C}. arcs: A->B, B->M, C->M, D->C.
# forward from {A,B}: B->M dead end; no target. reverse from {D,C}: D->C->M dead end; no source. undirected connected through M.
check("B12 sink pattern (no permitted directed path either way): false + switch_no_turn_or_direction_conflict", r["reachable"] is False and r["reasons"] == ["switch_no_turn_or_direction_conflict", "native_unknown"] and r["undirected"] and not r["reverse_reach"] and not r["start_unknown"] and not r["target_unknown"], str(r))

# one-way against route must beat unknown fallback: if reverse path exists via known arcs, report one_way even if target has some unknown edge
rev_with_unknown = [E("start", "X", "B", forward=True), E("mid", "A", "B", forward=True), E("target", "A", "Y", forward=True), E("unk", "Y", "Z", unknown=True)]
r = pair_result(rev_with_unknown, "start", "target")
check("B13 reverse reachable still wins over unknown-direction fallback (one_way_against_route)", r["reachable"] is False and r["reasons"] == ["one_way_against_route", "native_unknown"] and r["reverse_reach"], str(r))

# Exhaustive sweep over chain graph configurations: 4 nodes, 3 edges, each edge in {forward, backward, twoway, unknown}
print("-- exhaustive sweep (4-node chain, 4^3 direction configurations x all ordered edge pairs) --")
categories = {"true": 0, "line_break_gap": 0, "one_way_against_route": 0, "direction_unknown_edges_on_path": 0, "switch_no_turn_or_direction_conflict": 0}
reverse_one_way_hits = 0
violations = []
for modes in itertools.product(["fwd", "bwd", "two", "unk"], repeat=3):
    edges = []
    for i, mode in enumerate(modes):
        u, v = "ABCD"[i], "ABCD"[i + 1]
        edges.append(E(f"e{i}", u, v, forward=mode in ("fwd", "two"), backward=mode in ("bwd", "two"), unknown=(mode == "unk")))
    for a in range(3):
        for b in range(3):
            r = pair_result(edges, f"e{a}", f"e{b}")
            # independent direct graph reachability (not using pair_result internals)
            out = {}
            for e in edges:
                if e["unknown"]:
                    continue
                if e["forward"]:
                    out.setdefault(e["u"], set()).add(e["v"])
                if e["backward"]:
                    out.setdefault(e["v"], set()).add(e["u"])

            def reach(starts, goals):
                seen, stack = set(starts), list(starts)
                while stack:
                    cur = stack.pop()
                    if cur in goals:
                        return True
                    for nxt in out.get(cur, ()):
                        if nxt not in seen:
                            seen.add(nxt)
                            stack.append(nxt)
                return False

            sn = {edges[a]["u"], edges[a]["v"]}
            tn = {edges[b]["u"], edges[b]["v"]}
            fwd = reach(sn, tn)
            rev = reach(tn, sn)
            if r["forward_reach"] != fwd or r["reverse_reach"] != rev:
                violations.append(("reachability-mismatch", modes, a, b, r, fwd, rev))
            if (r["reachable"] is True) != fwd:
                violations.append(("true-iff-forward", modes, a, b, r, fwd))
            if r["reachable"] is True:
                categories["true"] += 1
                if r["reasons"]:
                    violations.append(("true-with-reasons", modes, a, b, r))
            else:
                code = r["reasons"][0] if r["reasons"] else "none"
                if code not in categories:
                    violations.append(("unknown-code", modes, a, b, r))
                else:
                    categories[code] += 1
                if code == "one_way_against_route":
                    reverse_one_way_hits += 1
                    if not (r["undirected"] and not fwd and rev):
                        violations.append(("bad-one-way-classification", modes, a, b, r, fwd, rev))
                if code == "direction_unknown_edges_on_path" and r["reachable"] is not None:
                    violations.append(("unknown-not-null", modes, a, b, r))
                if code == "switch_no_turn_or_direction_conflict" and (not r["undirected"] or rev or r["start_unknown"] or r["target_unknown"]):
                    violations.append(("bad-switch-classification", modes, a, b, r, rev))
                if code == "line_break_gap" and r["undirected"]:
                    violations.append(("gap-but-connected", modes, a, b, r))
check("B14 exhaustive sweep has zero invariant violations", not violations, f"violations={len(violations)} first={violations[:1]}")
check("B15 exhaustive sweep exercises one_way_against_route (>0 hits)", reverse_one_way_hits > 0, f"hits={reverse_one_way_hits}")
check("B16 chain sweep exercises true / one_way_against_route / direction_unknown outcomes, no unexpected code",
      categories["true"] > 0 and categories["one_way_against_route"] > 0 and categories["direction_unknown_edges_on_path"] > 0
      and categories["line_break_gap"] == 0 and categories["switch_no_turn_or_direction_conflict"] == 0
      and sum(categories.values()) == 64 * 9, str(categories))
observations.append(f"exhaustive sweep categories: {categories}; one_way_against_route hits={reverse_one_way_hits}")


# ---------------------------------------------------------------------------
# C. Services staffed-subset model (transcribed from fixed Services.cs loop)
# ---------------------------------------------------------------------------
print("\n== C. Services staffed-subset aggregation model ==")


def aggregate(buildings):
    any_emp = None
    any_max = None
    worker_sum = 0
    max_sum = 0
    excluded = []
    for b in buildings:
        emp, mx = b.get("employees"), b.get("maxWorkers")
        if emp is not None:
            any_emp = True
            worker_sum += emp
        if mx is not None:
            any_max = True
            max_sum += mx
        if not (emp is not None and mx is not None):
            if emp is not None:
                reason = "missing_WorkProvider_m_MaxWorkers"
            elif mx is not None:
                reason = "missing_Employee_buffer"
            else:
                reason = "missing_Employee_buffer_and_WorkProvider_m_MaxWorkers"
            excluded.append({"name": b["name"], "hasEmployeeBuffer": emp is not None, "employees": emp, "hasMaxWorkers": mx is not None, "maxWorkers": mx, "reason": reason})
    workers = worker_sum if any_emp else None
    max_workers = max_sum if any_max else None
    staffed = round(workers / max_workers * 100.0, 2) if (workers is not None and max_workers is not None and max_workers > 0) else None
    matched = sum(1 for b in buildings if b.get("Employees") is not None or b.get("employees") is not None) if False else sum(1 for b in buildings if b.get("employees") is not None and b.get("maxWorkers") is not None)
    subset_complete = matched > 0 and matched == sum(1 for b in buildings if b.get("employees") is not None or b.get("maxWorkers") is not None)
    return {
        "workers": workers,
        "maxWorkers": max_workers,
        "staffedPercent": staffed,
        "staffMatched": matched,
        "staffSubsetComplete": subset_complete,
        "excluded": excluded,
        "buildingsWithStaffData": sum(1 for b in buildings if b.get("employees") is not None),
        "buildingsWithMaxWorkers": sum(1 for b in buildings if b.get("maxWorkers") is not None),
        "employeesOnly": sum(1 for b in buildings if b.get("employees") is not None and b.get("maxWorkers") is None),
        "maxWorkersOnly": sum(1 for b in buildings if b.get("employees") is None and b.get("maxWorkers") is not None),
        "noData": sum(1 for b in buildings if b.get("employees") is None and b.get("maxWorkers") is None),
    }


# C1: t17 deathcare fixture
fixture = [{"name": f"crem{i}", "employees": 20, "maxWorkers": 20} for i in range(26)]
fixture += [{"name": f"cem02_{i}", "employees": 10, "maxWorkers": 10} for i in range(12)]
fixture += [{"name": f"cem01_{i}", "employees": 18, "maxWorkers": 18} for i in range(2)]
fixture += [{"name": f"ruin{i}", "employees": None, "maxWorkers": None} for i in range(2)]
a = aggregate(fixture)
check("C1 t17 deathcare fixture: 676/676/100.0, 40 matched, excluded 2 ruins, subset complete",
      a["workers"] == 676 and a["maxWorkers"] == 676 and a["staffedPercent"] == 100.0 and a["staffMatched"] == 40 and a["staffSubsetComplete"] is True and len(a["excluded"]) == 2 and all("missing_Employee_buffer_and_WorkProvider" in x["reason"] for x in a["excluded"]) and a["maxWorkersOnly"] == 0,
      str({k: a[k] for k in ("workers", "maxWorkers", "staffedPercent", "staffMatched", "staffSubsetComplete")}) + f" excluded={len(a['excluded'])}")

# C2: V1-F3 boundary — WorkProvider/MaxWorkers present but Employee buffer missing
b = aggregate([{"name": "maxOnly10", "employees": None, "maxWorkers": 10}, {"name": "full5", "employees": 5, "maxWorkers": 5}])
check("C2 V1-F3 maxWorkers-only building listed in excluded with missing_Employee_buffer; workers not zero-filled",
      b["workers"] == 5 and b["maxWorkers"] == 15 and b["staffedPercent"] == 33.33 and b["staffMatched"] == 1 and b["staffSubsetComplete"] is False
      and b["buildingsWithStaffData"] == 1 and b["buildingsWithMaxWorkers"] == 2 and b["maxWorkersOnly"] == 1 and len(b["excluded"]) == 1
      and b["excluded"][0]["name"] == "maxOnly10" and "missing_Employee_buffer" in b["excluded"][0]["reason"]
      and b["excluded"][0]["hasEmployeeBuffer"] is False and b["excluded"][0]["hasMaxWorkers"] is True and b["excluded"][0]["employees"] is None,
      str(b))

# C3: Employees present but WorkProvider/MaxWorkers missing
c = aggregate([{"name": "empOnly7", "employees": 7, "maxWorkers": None}, {"name": "full5", "employees": 5, "maxWorkers": 5}])
check("C3 employees-only building listed in excluded with missing_WorkProvider; not silently dropped",
      c["workers"] == 12 and c["maxWorkers"] == 5 and c["staffedPercent"] == 240.0 and c["staffMatched"] == 1 and c["staffSubsetComplete"] is False
      and c["employeesOnly"] == 1 and len(c["excluded"]) == 1 and c["excluded"][0]["name"] == "empOnly7" and "missing_WorkProvider_m_MaxWorkers" in c["excluded"][0]["reason"],
      str(c))

# C4: mixed all three exclusion reasons
d = aggregate([
    {"name": "maxOnly", "employees": None, "maxWorkers": 10},
    {"name": "empOnly", "employees": 7, "maxWorkers": None},
    {"name": "bothMissing", "employees": None, "maxWorkers": None},
    {"name": "full", "employees": 5, "maxWorkers": 5},
])
check("C4 mixed staff data: all three excluded buildings listed exactly once with distinct reasons",
      d["workers"] == 12 and d["maxWorkers"] == 15 and d["staffMatched"] == 1 and d["staffSubsetComplete"] is False
      and len(d["excluded"]) == 3 and {x["name"] for x in d["excluded"]} == {"maxOnly", "empOnly", "bothMissing"}
      and d["employeesOnly"] == 1 and d["maxWorkersOnly"] == 1 and d["noData"] == 1
      and d["staffedPercent"] == 80.0,
      str(d))

# C5: only ruins / no staff data at all
e = aggregate([{"name": "r1", "employees": None, "maxWorkers": None}, {"name": "r2", "employees": None, "maxWorkers": None}])
check("C5 no staff data at all: workers/maxWorkers/staffedPercent null, both listed, subset not complete",
      e["workers"] is None and e["maxWorkers"] is None and e["staffedPercent"] is None and e["staffMatched"] == 0 and e["staffSubsetComplete"] is False and len(e["excluded"]) == 2 and e["noData"] == 2,
      str(e))


# ---------------------------------------------------------------------------
# D. existingCargoTrainLinesInService (V1-F2) model
# ---------------------------------------------------------------------------
print("\n== D. existingCargoTrainLinesInService model ==")


def cargo_train_lines_field(lines_array_present, counts):
    value = int(counts["train"]) if (lines_array_present and "train" in counts) else None
    source = 'cargoRouteCounts["train"] computed from GET /transit/lines' if value is not None else None
    unavailable = None if value is not None else 'GET /transit/lines returned no parseable "lines" array ... count is unknown (null, never a fabricated 0)'
    return value, source, unavailable


v, s, u = cargo_train_lines_field(True, {"train": 0, "ship": 2, "airplane": 0})
check("D1 no cargo train line -> 0 with source, no unavailable reason", v == 0 and s is not None and u is None, f"value={v!r}")
v, s, u = cargo_train_lines_field(True, {"train": 1, "ship": 2, "airplane": 0})
check("D2 one cargo train line -> field is 1 (not hardcoded 0)", v == 1 and s is not None and u is None, f"value={v!r}")
v, s, u = cargo_train_lines_field(True, {"train": 3, "ship": 0, "airplane": 1})
check("D3 three cargo train lines -> field is 3", v == 3 and s is not None and u is None, f"value={v!r}")
v, s, u = cargo_train_lines_field(False, {"train": 0, "ship": 2, "airplane": 0})
check("D4 lines array absent -> null + unavailable reason (never fake 0)", v is None and s is None and u is not None, f"value={v!r}")
v, s, u = cargo_train_lines_field(True, {"ship": 2})
check("D5 train key absent -> null + unavailable reason", v is None and s is None and u is not None, f"value={v!r}")


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
print("\n== Summary ==")
print(f"checks {checks} total, {checks - len(failures)} passed, {len(failures)} failed; observations {len(observations)}")
for o in observations:
    print("OBS " + o)
if failures:
    print("FAILED: " + ", ".join(failures))
    sys.exit(1)
sys.exit(0)
