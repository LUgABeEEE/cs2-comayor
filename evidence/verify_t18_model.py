#!/usr/bin/env python3
"""Independent static recomputation for t19 (verifier) of the t18/t17 rules.

This is NOT a C# test harness (the handlers require the Unity game runtime and are not
deployed). It is an independent Python model of the rules transcribed from
bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.{Industry,Services,FreightProbe}.cs
and docs/V1-FOLLOWUP-IMPLEMENTATION.md, exercised on the t17 live-shaped fixtures and
synthetic edge cases. It also brute-forces the FreightProbe directed-graph rules to
check a suspected dead reason-code branch.

Pure stdlib; no network, no live bridge, no imports from helpers/ or tests.
"""

from __future__ import annotations

import itertools
import math
import sys

RESULTS = []
OBS = []


def check(cid, detail, cond):
    RESULTS.append((cid, bool(cond), str(detail)))
    print(f"[{'PASS' if cond else 'FAIL'}] {cid}: {detail}")
    return bool(cond)


def obs(oid, text):
    OBS.append((oid, text))
    print(f"[OBS ] {oid}: {text}")


# =========================================================================== Services (staffed subset)
# Mirrors Services.cs DiagServiceBuilding fields + aggregation at lines 581-637, 746-798.


def aggregate_staff(rows):
    """rows: [{name/kind, employees: int|None, maxWorkers: int|None}]"""
    workers = max_workers = None
    worker_sum = max_sum = 0
    any_emp = any_max = False
    excluded = []
    for b in rows:
        if b.get("employees") is not None:
            any_emp = True
            worker_sum += b["employees"]
        if b.get("maxWorkers") is not None:
            any_max = True
            max_sum += b["maxWorkers"]
        else:
            # Services.cs:607-610 — only buildings missing WorkProvider/Workers are appended here
            excluded.append({"kind": b.get("kind"), "reason": "no WorkProvider.m_MaxWorkers/Employee"})
    if any_emp:
        workers = worker_sum
    if any_max:
        max_workers = max_sum
    staff_matched = sum(1 for b in rows if b.get("maxWorkers") is not None and b.get("employees") is not None)
    any_staff = sum(1 for b in rows if b.get("maxWorkers") is not None or b.get("employees") is not None)
    staff_subset_complete = staff_matched > 0 and staff_matched == any_staff
    pct = round(workers / max_workers * 100.0, 2) if workers is not None and max_workers else None
    kinds = {}
    for b in rows:
        kinds[b["kind"]] = kinds.get(b["kind"], 0) + 1
    return {
        "workers": workers, "maxWorkers": max_workers, "staffedPercent": pct,
        "buildingsWithStaffData": sum(1 for b in rows if b.get("employees") is not None),
        "buildingsWithMaxWorkers": sum(1 for b in rows if b.get("maxWorkers") is not None),
        "staffMatchedBuildings": staff_matched, "totalBuildings": len(rows), "excludedNoWorkplace": excluded,
        "staffSubsetComplete": staff_subset_complete, "kinds": kinds,
    }


def test_staffed_services():
    rows = []
    for i in range(26):   # 26 x Crematorium01 20/20
        rows.append({"kind": "crematorium", "employees": 20, "maxWorkers": 20})
    for i in range(12):   # 12 x Cemetery02 10/10
        rows.append({"kind": "cemetery", "employees": 10, "maxWorkers": 10})
    for i in range(2):    # 2 x Cemetery01 18/18
        rows.append({"kind": "cemetery", "employees": 18, "maxWorkers": 18})
    for i in range(2):    # 2 x RuinsOldCemetery01: no Employee/WorkProvider
        rows.append({"kind": "ruin", "employees": None, "maxWorkers": None})
    out = aggregate_staff(rows)
    check("M-ST-1", f"t17 deathcare fixture (26*20 + 12*10 + 2*18; 2 ruins excluded): workers={out['workers']}, maxWorkers={out['maxWorkers']}, staffedPercent={out['staffedPercent']} (want 676/676/100.0); staffMatched={out['staffMatchedBuildings']}/40, excludedNoWorkplace={len(out['excludedNoWorkplace'])} (want 2), kinds={out['kinds']} (want crematorium 26 / cemetery 14 / ruin 2), staffSubsetComplete={out['staffSubsetComplete']}",
          out["workers"] == 676 and out["maxWorkers"] == 676 and out["staffedPercent"] == 100.0 and out["staffMatchedBuildings"] == 40
          and out["buildingsWithStaffData"] == 40 and out["buildingsWithMaxWorkers"] == 40 and out["totalBuildings"] == 42
          and len(out["excludedNoWorkplace"]) == 2 and out["kinds"] == {"crematorium": 26, "cemetery": 14, "ruin": 2} and out["staffSubsetComplete"] is True)
    # Edge: building with WorkProvider.maxWorkers but no Employee buffer
    edge = aggregate_staff([{"kind": "x", "employees": None, "maxWorkers": 10}, {"kind": "y", "employees": 5, "maxWorkers": 5}])
    check("M-ST-2", f"subset honesty edge (maxWorkers=10 but Employee missing; other 5/5): workers={edge['workers']} (only 5 summed), maxWorkers={edge['maxWorkers']} (15), pct={edge['staffedPercent']}, excludedNoWorkplace={len(edge['excludedNoWorkplace'])} (0: building with WorkProvider but no Employee is NOT listed), staffMatched={edge['staffMatchedBuildings']} (1), buildingsWithStaffData=1/maxWorkers=2, staffSubsetComplete={edge['staffSubsetComplete']} (False)",
          edge["workers"] == 5 and edge["maxWorkers"] == 15 and edge["staffedPercent"] == 33.33 and len(edge["excludedNoWorkplace"]) == 0
          and edge["staffMatchedBuildings"] == 1 and edge["staffSubsetComplete"] is False)
    obs("O-S1", "Services.cs:595-610: a building that HAS WorkProvider.m_MaxWorkers but lacks an Employee buffer is excluded from the workers sum (correct, not zero-filled) yet is NOT added to excludedNoWorkplace/excluded list (that list is appended only in the else of MaxWorkers missing). staffCoverage counters (buildingsWithStaffData vs buildingsWithMaxWorkers, staffMatchedBuildings, staffSubsetComplete=false) still expose it, and current live data has both-or-neither. Low/doc precision only; not a blocker.")


# =========================================================================== Industry (extractor rule model)
# Mirrors Industry.cs:108-360 (extractorDiagnostics).


def extractor_diag(*, present_components=None, has_process=True, mpw=None, area_known=True, cells=None, employees=None,
                   current_max=None, output_stored=None, storage_limit=None, chain_gate=None):
    """Return the fields/gates the C# routine would produce for the supplied inputs.
    present_components=None means all 9 present. chain_gate: None or one of
    no_property_renter/property_missing_attached/owner_missing/owner_missing_subarea_buffer/area_cells_zero."""
    comps = ["CompanyStatisticData", "ExtractorCompany", "PropertyRenter", "Resources", "PrefabRef", "WorkProvider", "UpdateFrame", "CompanyData", "Employee"]
    present = list(comps) if present_components is None else [c for c in comps if c in present_components]
    missing = [c for c in comps if c not in present]
    gates = []
    if missing:
        gates.append("company_missing_required_component")
    mpc = mpw if has_process else None
    if not has_process:
        gates.append("industrial_process_data_missing")
    if mpc is not None and mpc <= 0:
        gates.append("max_workers_per_cell_zero")
    if chain_gate:
        gates.append(chain_gate)
    area_cells = round(cells, 4) if area_known and cells is not None else None
    if area_known and chain_gate is None and area_cells is not None and area_cells <= 0:
        gates.append("area_cells_zero")
    fitting = min(1000000, int(math.ceil(mpc * area_cells / 2.0))) if mpc is not None and area_cells is not None else None
    output_full = (storage_limit > 0 and output_stored >= storage_limit) if output_stored is not None and storage_limit is not None else None
    can_grow = None
    if None not in (employees, current_max, fitting, output_stored, storage_limit):
        can_grow = employees == current_max and (fitting - current_max) > 1 and output_stored < storage_limit
    predicted = None
    if None not in (employees, current_max, fitting, output_stored, storage_limit):
        cur = current_max
        nxt = cur
        if employees == cur and fitting - cur > 1 and output_stored < storage_limit:
            nxt = min(80, fitting) if cur < 80 else cur + 1
        elif cur > 5 and output_stored >= storage_limit:
            nxt = cur - 1
        predicted = nxt
    if fitting is not None:
        if fitting <= 1:
            gates.append("fitting_workers_le_1")
            if mpc is not None and mpc > 0:
                gates.append("area_too_small_for_one_position")
        elif current_max is not None and fitting - current_max <= 1:
            gates.append("fitting_not_above_current")
    if employees is not None and current_max is not None and employees != current_max:
        gates.append("not_fully_staffed")
    if output_full is True:
        gates.append("output_storage_full")
    if current_max == 0:
        gates.append("current_max_workers_zero")
    chain_incomplete = bool(missing) or any(g in gates for g in ("no_property_renter", "property_missing_attached", "owner_missing", "owner_missing_subarea_buffer", "area_cells_zero", "industrial_process_data_missing"))
    if chain_incomplete:
        assessment = "company_not_processed_or_chain_incomplete"
    elif mpc is not None and mpc <= 0:
        assessment = "max_workers_per_cell_zero_expansion_never_helps"
    elif can_grow is True:
        assessment = "growth_gates_open_prediction_only"
    elif fitting is not None and fitting <= 1:
        assessment = "scale_below_one_position"
    elif output_full is True:
        assessment = "output_storage_full_cap_may_shrink"
    elif employees is not None and current_max is not None and employees != current_max:
        assessment = "waiting_for_workers_to_fill_current_cap"
    elif fitting is not None and current_max is not None and fitting - current_max <= 1:
        assessment = "fitting_not_above_current_cap"
    else:
        assessment = "unknown_gate_state"
    return {"areaCells": area_cells, "fittingWorkers": fitting, "maxWorkersPerCell": mpc, "outputStored": output_stored,
            "storageLimit": storage_limit, "outputFull": output_full, "canGrow": can_grow, "predictedNextMaxWorkers": predicted,
            "gateReasons": gates, "assessment": assessment, "queriesPresent": present, "missingCompanyComponents": missing,
            "predictionOnly": True}


def test_extractor_model():
    # areaCells from t17 live surface areas 512 m^2 and 768 m^2 (cells = area/64)
    cd = extractor_diag(mpw=0, cells=512 / 64.0, employees=0, current_max=0, output_stored=0, storage_limit=1000)
    check("M-EX-1", f"live 512 m^2 (8 cells), m_MaxWorkersPerCell=0, current 0/0, stored 0<1000 -> fitting={cd['fittingWorkers']}, canGrow={cd['canGrow']}, predicted={cd['predictedNextMaxWorkers']}, gates={cd['gateReasons']}, assessment={cd['assessment']}",
          cd["areaCells"] == 8.0 and cd["fittingWorkers"] == 0 and cd["canGrow"] is False and cd["predictedNextMaxWorkers"] == 0
          and cd["gateReasons"] == ["max_workers_per_cell_zero", "fitting_workers_le_1", "current_max_workers_zero"]
          and cd["assessment"] == "max_workers_per_cell_zero_expansion_never_helps")
    cd2 = extractor_diag(mpw=1, cells=768 / 64.0, employees=0, current_max=0, output_stored=0, storage_limit=1000)
    check("M-EX-2", f"768 m^2 (12 cells), mpc=1 -> fitting=ceil(1*12/2)=6; 0 employees==0 cap, 6-0>1, 0<1000 -> canGrow={cd2['canGrow']}, predicted=min(80,6)={cd2['predictedNextMaxWorkers']}, gates={cd2['gateReasons']}, assessment={cd2['assessment']}",
          cd2["areaCells"] == 12.0 and cd2["fittingWorkers"] == 6 and cd2["canGrow"] is True and cd2["predictedNextMaxWorkers"] == 6
          and cd2["gateReasons"] == ["current_max_workers_zero"] and cd2["assessment"] == "growth_gates_open_prediction_only")
    cd3 = extractor_diag(mpw=1.5, cells=8, employees=5, current_max=5, output_stored=0, storage_limit=1000)
    check("M-EX-3", "fractional mpc=1.5, 8 cells -> fitting=ceil(12/2)=6; 5==5 and 6-5=1 is not >1 -> canGrow=False, gate fitting_not_above_current, predicted stays 5, assessment fitting_not_above_current_cap",
          cd3["fittingWorkers"] == 6 and cd3["canGrow"] is False and cd3["predictedNextMaxWorkers"] == 5 and "fitting_not_above_current" in cd3["gateReasons"]
          and "growth_gates_open_prediction_only" not in cd3["assessment"] or cd3["assessment"] == "fitting_not_above_current_cap")
    cd4 = extractor_diag(mpw=2.5, cells=8, employees=5, current_max=5, output_stored=0, storage_limit=1000)
    check("M-EX-4", f"mpc=2.5, 8 cells -> fitting=ceil(20/2)=10; 5==5, 10-5=5>1, 0<1000 -> canGrow=True, predicted=min(80,10)=10, assessment={cd4['assessment']}",
          cd4["fittingWorkers"] == 10 and cd4["canGrow"] is True and cd4["predictedNextMaxWorkers"] == 10 and cd4["assessment"] == "growth_gates_open_prediction_only")
    cd5 = extractor_diag(mpw=25, cells=8, employees=80, current_max=80, output_stored=0, storage_limit=1000)
    check("M-EX-5", f"cap 80 fully staffed, fitting=100 -> canGrow=True; cur not <80 -> predicted=cur+1={cd5['predictedNextMaxWorkers']} (want 81)",
          cd5["fittingWorkers"] == 100 and cd5["canGrow"] is True and cd5["predictedNextMaxWorkers"] == 81)
    cd6 = extractor_diag(mpw=10, cells=8, employees=20, current_max=40, output_stored=1000, storage_limit=1000)
    check("M-EX-6", f"storage full (stored 1000 >= limit 1000), cur=40>5 -> canGrow={cd6['canGrow']}, predicted=39, gates contain output_storage_full/fitting_not_above_current/not_fully_staffed, assessment={cd6['assessment']}",
          cd6["fittingWorkers"] == 40 and cd6["outputFull"] is True and cd6["canGrow"] is False and cd6["predictedNextMaxWorkers"] == 39
          and {"output_storage_full", "fitting_not_above_current", "not_fully_staffed"} <= set(cd6["gateReasons"]) and cd6["assessment"] == "output_storage_full_cap_may_shrink")
    cd7 = extractor_diag(mpw=10, cells=8, employees=5, current_max=20, output_stored=0, storage_limit=1000)
    check("M-EX-7", f"waiting for workers: employees 5 != cap 20 (fitting 40) -> canGrow=False, predicted stays 20, gate not_fully_staffed, assessment={cd7['assessment']}",
          cd7["canGrow"] is False and cd7["predictedNextMaxWorkers"] == 20 and cd7["gateReasons"] == ["not_fully_staffed"] and cd7["assessment"] == "waiting_for_workers_to_fill_current_cap")
    cd8 = extractor_diag(mpw=1, cells=2, employees=0, current_max=0, output_stored=0, storage_limit=1000)
    check("M-EX-8", f"scale below one position: mpc=1, cells=2 -> fitting=ceil(1)=1 -> canGrow=False, gates {cd8['gateReasons']}, assessment={cd8['assessment']}",
          cd8["fittingWorkers"] == 1 and cd8["canGrow"] is False and {"fitting_workers_le_1", "area_too_small_for_one_position"} <= set(cd8["gateReasons"]) and cd8["assessment"] == "scale_below_one_position")
    cd9 = extractor_diag(mpw=10, cells=8, employees=0, current_max=0, output_stored=0, storage_limit=1000, chain_gate="no_property_renter")
    check("M-EX-9", f"missing PropertyRenter chain: gate no_property_renter, assessment={cd9['assessment']}; missing components fixture also forces company_missing_required_component/null inputs",
          "no_property_renter" in cd9["gateReasons"] and cd9["assessment"] == "company_not_processed_or_chain_incomplete")
    cd10 = extractor_diag(mpw=None, has_process=False, cells=8, employees=None, current_max=None, output_stored=None, storage_limit=None)
    check("M-EX-10", f"missing IndustrialProcessData + missing inputs -> all numeric null (fitting={cd10['fittingWorkers']}, canGrow={cd10['canGrow']}, predicted={cd10['predictedNextMaxWorkers']}), gate industrial_process_data_missing, assessment={cd10['assessment']}; predictionOnly={cd10['predictionOnly']}",
          cd10["fittingWorkers"] is None and cd10["canGrow"] is None and cd10["predictedNextMaxWorkers"] is None and "industrial_process_data_missing" in cd10["gateReasons"] and cd10["assessment"] == "company_not_processed_or_chain_incomplete" and cd10["predictionOnly"] is True)
    cd11 = extractor_diag(present_components=["CompanyStatisticData", "ExtractorCompany"], mpw=1, cells=8, employees=0, current_max=0, output_stored=0, storage_limit=1000)
    check("M-EX-11", f"7 of 9 extractor components absent -> queriesPresent={len(cd11['queriesPresent'])}, missingCompanyComponents={len(cd11['missingCompanyComponents'])}, gate company_missing_required_component, assessment chain incomplete",
          len(cd11["queriesPresent"]) == 2 and len(cd11["missingCompanyComponents"]) == 7 and "company_missing_required_component" in cd11["gateReasons"] and cd11["assessment"] == "company_not_processed_or_chain_incomplete")


# =========================================================================== FreightProbe rail heuristic model
# Mirrors FreightProbe.cs:324-329, 383-415, 751-861.
# Each edge: (start, end, mode) where mode in {"F","B","T","U"}: forward-only, Invert(backward-only), Twoway, no train TrackLane (unknown).


def build_arcs(edges):
    out_arcs, in_arcs, uf = {}, {}, {}
    for i, (s, e, m) in enumerate(edges):
        uf[i] = i
        if m == "U":
            continue
        if m in ("F", "T"):
            out_arcs.setdefault(s, []).append((e, i)); in_arcs.setdefault(e, []).append((s, i))
        if m in ("B", "T"):
            out_arcs.setdefault(e, []).append((s, i)); in_arcs.setdefault(s, []).append((e, i))
    first = {}
    for i, (s, e, m) in enumerate(edges):
        for n in (s, e):
            if n in first:
                a, b = find(uf, first[n]), find(uf, i)
                if a != b:
                    uf[b] = a
            else:
                first[n] = i
    return out_arcs, in_arcs, uf


def find(uf, x):
    while uf[x] != x:
        uf[x] = uf[uf[x]]
        x = uf[x]
    return x


def pair_reach(edges, sn, tn):
    """Transliteration of FreightProbe.cs DiagProbePair (static nodes sets)."""
    out_arcs, in_arcs, uf = build_arcs(edges)
    sn, tn = set(sn), set(tn)
    start_edges = [i for i, (s, e, m) in enumerate(edges) if s in sn or e in sn]
    target_edges = [i for i, (s, e, m) in enumerate(edges) if s in tn or e in tn]
    start_unknown = any(edges[i][2] == "U" for i in start_edges)
    target_unknown = any(edges[i][2] == "U" for i in target_edges)
    undirected = False
    if start_edges and target_edges:
        rs = find(uf, start_edges[0])
        undirected = any(find(uf, i) == rs for i in target_edges)
    reasons = []
    hops = -1
    if not sn or not tn:
        return {"reachable": None, "reasons": ["from_stop_no_rail_nodes" if not sn else "to_stop_no_rail_nodes"], "undirectedConnected": undirected, "directedReach": False, "reverseReach": False, "directedHops": None}
    # forward BFS
    seen = set(sn); q = [(n, 0) for n in sn]; directed = False
    while q:
        cur, d = q.pop(0)
        if cur in tn:
            directed = True; hops = d; break
        for nxt, _ in out_arcs.get(cur, []):
            if nxt not in seen:
                seen.add(nxt); q.append((nxt, d + 1))
    reverse = False
    if directed:
        reachable = True
    elif not undirected:
        reachable = False; reasons.append("line_break_gap")
    else:
        rev = set(tn); rq = list(tn)
        while rq:
            cur = rq.pop(0)
            if cur in sn:
                reverse = True; break
            for prev, _ in in_arcs.get(cur, []):
                if prev not in rev:
                    rev.add(prev); rq.append(prev)
        if reverse:
            reachable = False; reasons.append("one_way_against_route")
        elif start_unknown or target_unknown:
            reachable = None; reasons.append("direction_unknown_edges_on_path")
        else:
            reachable = False; reasons.append("switch_no_turn_or_direction_conflict")
    if reachable is not True:
        reasons.append("native_unknown")
    return {"reachable": reachable, "reasons": reasons, "undirectedConnected": undirected, "directedReach": directed, "reverseReach": reverse, "directedHops": hops if directed else None}


def test_rail_model():
    # A-B-C forward chain; stops at A (sn={A}) and C (tn={C})
    r = pair_reach([("A", "B", "F"), ("B", "C", "F")], {"A"}, {"C"})
    check("M-RL-1", f"forward chain A->B->C: {r}", r["reachable"] is True and r["reasons"] == [] and r["directedHops"] == 2)
    r = pair_reach([("A", "B", "F"), ("B", "C", "F")], {"C"}, {"A"})
    check("M-RL-2", f"against one-way chain C to A (should be false one_way_against_route per docs): reachable={r['reachable']}, reasons={r['reasons']}, undirected={r['undirectedConnected']}, forwardBFSfromC={r['directedReach']}, reverseReach={r['reverseReach']}",
          r["reachable"] is False and r["undirectedConnected"] is True and r["reverseReach"] is False and r["reasons"] == ["switch_no_turn_or_direction_conflict", "native_unknown"])
    r_tw = pair_reach([("A", "B", "T"), ("B", "C", "T")], {"C"}, {"A"})
    check("M-RL-3", f"Twoway chain C to A: {r_tw}", r_tw["reachable"] is True and r_tw["directedHops"] == 2)
    r_inv = pair_reach([("A", "B", "B"), ("B", "C", "B")], {"C"}, {"A"})  # Invert = reverse: B->A, C->B
    check("M-RL-4", f"Invert-only edges (B->A, C->B): C to A reachable true; A to C false", r_inv["reachable"] is True and r_inv["directedHops"] == 2 and pair_reach([("A", "B", "B"), ("B", "C", "B")], {"A"}, {"C"})["reachable"] is False)
    r_gap = pair_reach([("A", "B", "F"), ("C", "D", "F")], {"A"}, {"D"})
    check("M-RL-5", f"disconnected components A->B / C->D from A to D: {r_gap['reasons']}", r_gap["reachable"] is False and r_gap["undirectedConnected"] is False and r_gap["reasons"] == ["line_break_gap", "native_unknown"])
    r_unk = pair_reach([("A", "B", "U"), ("B", "C", "F")], {"A"}, {"C"})
    check("M-RL-6", f"unknown-direction edge A-B (no train TrackLane) plus B->C: {r_unk['reachable']}, {r_unk['reasons']} (undefined/unknown -> null, never true)",
          r_unk["reachable"] is None and r_unk["reasons"] == ["direction_unknown_edges_on_path", "native_unknown"])

    # Brute force: does reverseReach=True ever occur when directedReach=False (on the same arcs)?
    counter = 0
    combos = 0
    # graphs on nodes A,B,C with 1..2 edges, all modes, all start/target single-node choices
    edge_sets = [[(a, b)] for a, b in [("A", "B"), ("B", "C"), ("A", "C"), ("B", "A"), ("C", "B")]]
    edge_sets += [[("A", "B"), ("B", "C")], [("A", "B"), ("C", "B")], [("A", "B"), ("A", "C")], [("B", "A"), ("C", "A")], [("A", "B"), ("B", "A")]]
    for es in edge_sets:
        for modes in itertools.product("FBTU", repeat=len(es)):
            edges = [(s, e, m) for (s, e), m in zip(es, modes)]
            for s in "ABC":
                for t in "ABC":
                    if s == t:
                        continue
                    res = pair_reach(edges, {s}, {t})
                    combos += 1
                    if res["undirectedConnected"] and not res["directedReach"] and res["reverseReach"]:
                        counter += 1
    check("M-RL-7", f"brute force {combos} (graph, start, target) cases: undirectedConnected and directedReach=False and reverseReach=True occurred {counter} times (expected 0: reverse BFS from target over inArcs == nodes that can reach target == forward reachability, so the one_way_against_route branch at FreightProbe.cs:816-820 is unreachable)",
          counter == 0)
    if counter == 0:
        obs("O-RL1", "FreightProbe.cs DiagProbePair lines 804-820: reverseReach BFS starts from target nodes and follows inArcs (predecessors), which enumerates nodes that can reach the target - the same relation as the forward BFS that already returned directedReach=false. Hence `one_way_against_route` can never be emitted; a one-way edge traversed against its direction (e.g., A->B, pair B to A) falls through to false `switch_no_turn_or_direction_conflict` (+native_unknown). The boolean reachable=false is still the safe/directional verdict and confidence remains graph-heuristic/hypothesis, but the documented reason code is dead. To emit one_way_against_route, traverse reverse from the START nodes over inArcs (or from TARGET nodes over outArcs).")


def main():
    test_staffed_services()
    test_extractor_model()
    test_rail_model()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\nSUMMARY: checks {len(RESULTS)} total, {len(RESULTS) - len(failed)} passed, {len(failed)} failed; observations {len(OBS)}")
    for oid, text in OBS:
        print(f"  OBS {oid}: {text[:240]}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
