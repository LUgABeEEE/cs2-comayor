#!/usr/bin/env python3
"""Independent static recomputation for t22 (verifier) of the t21-fixed rules.

This is NOT a C# test harness (the handlers require the Unity game runtime and are not
deployed). It is an independent Python model of the rules transcribed from the CURRENT
(t21-fixed) bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.{Industry,Services,Freight,FreightProbe}.cs
and docs/V1-FOLLOWUP-IMPLEMENTATION.md, exercised on the t17 live-shaped fixtures and
synthetic edge cases. Compared with evidence/verify_t18_model.py (t19, kept unchanged):
  * V1-F1: reverse reachability is BFS from TARGET nodes over OUT arcs (not inArcs);
    against-one-way pairs must now be reachable=false + one_way_against_route.
  * V1-F2: existingCargoTrainLinesInService is computed from the parsed /transit/lines
    array (isCargo==true && type=="train"), null+reason when no lines array.
  * V1-F3: excludedStaffSubset/excludedNoWorkplace lists every building outside the
    staffed subset (missing Employee buffer, missing MaxWorkers, or both) with reasons.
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
    """rows: [{name/kind, employees: int|None, maxWorkers: int|None}]
    Mirrors Services.cs t21 lines 595-658 and staffCoverage lines 782-795."""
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
        if not (b.get("employees") is not None and b.get("maxWorkers") is not None):
            # Services.cs:607-629 (t21): ANY building outside the staffed subset is listed,
            # with the exact missing piece and its observed values (never zero-filled).
            if b.get("employees") is not None:
                reason = "missing_WorkProvider_m_MaxWorkers (Employee buffer present: contributes to workers, excluded from the staffed subset)"
            elif b.get("maxWorkers") is not None:
                reason = "missing_Employee_buffer (WorkProvider.m_MaxWorkers present: contributes to maxWorkers denominator, contributes NO workers, never zero-filled)"
            else:
                reason = "missing_Employee_buffer_and_WorkProvider_m_MaxWorkers (no staff data on this building; excluded, never zero-filled)"
            excluded.append({"kind": b.get("kind"), "hasEmployeeBuffer": b.get("employees") is not None, "employees": b.get("employees"),
                             "hasMaxWorkers": b.get("maxWorkers") is not None, "maxWorkers": b.get("maxWorkers"), "reason": reason})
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
        "staffMatchedBuildings": staff_matched, "totalBuildings": len(rows),
        "buildingsWithEmployeesOnly": sum(1 for b in rows if b.get("employees") is not None and b.get("maxWorkers") is None),
        "buildingsWithMaxWorkersOnly": sum(1 for b in rows if b.get("employees") is None and b.get("maxWorkers") is not None),
        "buildingsWithoutAnyStaffData": sum(1 for b in rows if b.get("employees") is None and b.get("maxWorkers") is None),
        "excludedStaffSubset": excluded, "excludedNoWorkplace": excluded,  # alias, same list (t21 Services.cs:792-794)
        "excludedNoWorkplaceNote": "legacy field name kept for compatibility; it now lists every building outside the staffed subset, not only those without WorkProvider",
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
    check("M-ST-1", f"t17 deathcare fixture (26*20 + 12*10 + 2*18; 2 ruins excluded): workers={out['workers']}, maxWorkers={out['maxWorkers']}, staffedPercent={out['staffedPercent']} (want 676/676/100.0); staffMatched={out['staffMatchedBuildings']}/40, excludedStaffSubset={len(out['excludedStaffSubset'])} (want 2, alias excludedNoWorkplace={len(out['excludedNoWorkplace'])}), reasons both-missing={all('missing_Employee_buffer_and_WorkProvider_m_MaxWorkers' in e['reason'] for e in out['excludedStaffSubset'])}; kinds={out['kinds']} (26/14/2); staffSubsetComplete={out['staffSubsetComplete']}",
          out["workers"] == 676 and out["maxWorkers"] == 676 and out["staffedPercent"] == 100.0 and out["staffMatchedBuildings"] == 40
          and out["buildingsWithStaffData"] == 40 and out["buildingsWithMaxWorkers"] == 40 and out["totalBuildings"] == 42
          and len(out["excludedStaffSubset"]) == 2 and out["excludedNoWorkplace"] == out["excludedStaffSubset"]
          and all("missing_Employee_buffer_and_WorkProvider_m_MaxWorkers" in e["reason"] for e in out["excludedStaffSubset"])
          and out["buildingsWithEmployeesOnly"] == 0 and out["buildingsWithMaxWorkersOnly"] == 0 and out["buildingsWithoutAnyStaffData"] == 2
          and out["kinds"] == {"crematorium": 26, "cemetery": 14, "ruin": 2} and out["staffSubsetComplete"] is True)
    # V1-F3 edge (t21 fixed): building with WorkProvider.maxWorkers=10 but NO Employee buffer
    edge_rows = [{"kind": "maxOnly", "employees": None, "maxWorkers": 10}, {"kind": "full", "employees": 5, "maxWorkers": 5}]
    edge = aggregate_staff(edge_rows)
    ex = edge["excludedStaffSubset"]
    check("M-ST-2", f"V1-F3 edge: maxWorkers=10 with missing Employee buffer + other 5/5 -> workers={edge['workers']} (only 5 summed, never zero-filled), maxWorkers={edge['maxWorkers']} (15), staffedPercent={edge['staffedPercent']} (33.33), staffMatched={edge['staffMatchedBuildings']} (1), staffSubsetComplete={edge['staffSubsetComplete']} (False), buildingsWithMaxWorkersOnly={edge['buildingsWithMaxWorkersOnly']} (1); excludedStaffSubset now lists the maxOnly building: len={len(ex)}, hasEmployeeBuffer={ex[0]['hasEmployeeBuffer'] if ex else None}, employees={ex[0]['employees'] if ex else None}, hasMaxWorkers={ex[0]['hasMaxWorkers'] if ex else None}, maxWorkers={ex[0]['maxWorkers'] if ex else None}, reason starts missing_Employee_buffer={bool(ex and ex[0]['reason'].startswith('missing_Employee_buffer ('))}; legacy alias same list={edge['excludedNoWorkplace'] == ex}",
          edge["workers"] == 5 and edge["maxWorkers"] == 15 and edge["staffedPercent"] == 33.33 and edge["staffMatchedBuildings"] == 1
          and edge["staffSubsetComplete"] is False and edge["buildingsWithMaxWorkersOnly"] == 1 and edge["buildingsWithEmployeesOnly"] == 0 and edge["buildingsWithoutAnyStaffData"] == 0
          and len(ex) == 1 and ex[0]["hasEmployeeBuffer"] is False and ex[0]["employees"] is None and ex[0]["hasMaxWorkers"] is True and ex[0]["maxWorkers"] == 10
          and ex[0]["reason"].startswith("missing_Employee_buffer (") and "never zero-filled" in ex[0]["reason"] and edge["excludedNoWorkplace"] == ex
          and edge["buildingsWithStaffData"] == 1 and edge["buildingsWithMaxWorkers"] == 2)
    # employees-only building: listed with missing_WorkProvider reason; workers includes it, max does not
    eo = aggregate_staff([{"kind": "empOnly", "employees": 7, "maxWorkers": None}, {"kind": "full", "employees": 5, "maxWorkers": 5}])
    check("M-ST-3", f"employees-only building (7, no WorkProvider) + 5/5 -> workers={eo['workers']} (12), maxWorkers={eo['maxWorkers']} (5), pct={eo['staffedPercent']} (240.0), staffMatched={eo['staffMatchedBuildings']} (1), staffSubsetComplete={eo['staffSubsetComplete']} (False), employeesOnly={eo['buildingsWithEmployeesOnly']} (1), excluded len={len(eo['excludedStaffSubset'])} with reason missing_WorkProvider...={bool(eo['excludedStaffSubset'] and eo['excludedStaffSubset'][0]['reason'].startswith('missing_WorkProvider_m_MaxWorkers ('))}",
          eo["workers"] == 12 and eo["maxWorkers"] == 5 and eo["staffedPercent"] == 240.0 and eo["staffMatchedBuildings"] == 1 and eo["staffSubsetComplete"] is False
          and eo["buildingsWithEmployeesOnly"] == 1 and eo["buildingsWithMaxWorkersOnly"] == 0 and len(eo["excludedStaffSubset"]) == 1
          and eo["excludedStaffSubset"][0]["reason"].startswith("missing_WorkProvider_m_MaxWorkers (") and eo["excludedStaffSubset"][0]["hasEmployeeBuffer"] is True)
    # mixed: all three missing shapes listed exactly once with distinct reasons
    mx = aggregate_staff([{"kind": "maxOnly", "employees": None, "maxWorkers": 10}, {"kind": "empOnly", "employees": 7, "maxWorkers": None},
                          {"kind": "full", "employees": 5, "maxWorkers": 5}, {"kind": "bothMissing", "employees": None, "maxWorkers": None}])
    reasons = [e["reason"].split(" (")[0] for e in mx["excludedStaffSubset"]]
    check("M-ST-4", f"mixed staff data: workers={mx['workers']} (12), maxWorkers={mx['maxWorkers']} (15), pct={mx['staffedPercent']} (80.0), staffMatched={mx['staffMatchedBuildings']} (1), staffSubsetComplete={mx['staffSubsetComplete']} (False); excluded={len(mx['excludedStaffSubset'])} with reasons {reasons} (want one each of missing_Employee_buffer, missing_WorkProvider_m_MaxWorkers, missing_Employee_buffer_and_WorkProvider_m_MaxWorkers); counters employeesOnly={mx['buildingsWithEmployeesOnly']}, maxWorkersOnly={mx['buildingsWithMaxWorkersOnly']}, noData={mx['buildingsWithoutAnyStaffData']}",
          mx["workers"] == 12 and mx["maxWorkers"] == 15 and mx["staffedPercent"] == 80.0 and mx["staffMatchedBuildings"] == 1 and mx["staffSubsetComplete"] is False
          and len(mx["excludedStaffSubset"]) == 3 and sorted(reasons) == sorted(["missing_Employee_buffer", "missing_WorkProvider_m_MaxWorkers", "missing_Employee_buffer_and_WorkProvider_m_MaxWorkers"])
          and (mx["buildingsWithEmployeesOnly"], mx["buildingsWithMaxWorkersOnly"], mx["buildingsWithoutAnyStaffData"]) == (1, 1, 1))
    # all missing: workers/max/pct null, every building listed, not complete
    al = aggregate_staff([{"kind": "ruin", "employees": None, "maxWorkers": None}, {"kind": "ruin", "employees": None, "maxWorkers": None}])
    check("M-ST-5", f"all staff data missing: workers={al['workers']}, maxWorkers={al['maxWorkers']}, pct={al['staffedPercent']} (all None, not 0), excluded={len(al['excludedStaffSubset'])} (2 both-missing), noData={al['buildingsWithoutAnyStaffData']}, staffSubsetComplete={al['staffSubsetComplete']} (False)",
          al["workers"] is None and al["maxWorkers"] is None and al["staffedPercent"] is None and len(al["excludedStaffSubset"]) == 2
          and all(e["reason"].startswith("missing_Employee_buffer_and_WorkProvider_m_MaxWorkers") for e in al["excludedStaffSubset"])
          and al["buildingsWithoutAnyStaffData"] == 2 and al["staffSubsetComplete"] is False)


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
    """t21 FreightProbe.cs: only outArcs exist (inArcs removed). Forward arc start->end,
    backward arc end->start; unknown-direction edges (no train TrackLane) add no arc."""
    out_arcs, uf = {}, {}
    for i, (s, e, m) in enumerate(edges):
        uf[i] = i
        if m == "U":
            continue
        if m in ("F", "T"):
            out_arcs.setdefault(s, []).append((e, i))
        if m in ("B", "T"):
            out_arcs.setdefault(e, []).append((s, i))
    first = {}
    for i, (s, e, m) in enumerate(edges):
        for n in (s, e):
            if n in first:
                a, b = find(uf, first[n]), find(uf, i)
                if a != b:
                    uf[b] = a
            else:
                first[n] = i
    return out_arcs, uf


def find(uf, x):
    while uf[x] != x:
        uf[x] = uf[uf[x]]
        x = uf[x]
    return x


def pair_reach(edges, sn, tn):
    """Transliteration of t21-fixed FreightProbe.cs DiagProbePair (lines 760-873):
    forward BFS from sn over outArcs -> true; else undirected gap -> false line_break_gap;
    else reverse BFS from TARGET tn over outArcs (is target->source directed?) ->
    false one_way_against_route; else stop-adjacent unknown -> null direction_unknown_edges_on_path;
    else false switch_no_turn_or_direction_conflict; non-true adds native_unknown."""
    out_arcs, uf = build_arcs(edges)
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
        return {"reachable": None, "reasons": ["from_stop_no_rail_nodes" if not sn else "to_stop_no_rail_nodes"], "undirectedConnected": undirected, "directedReach": False, "reverseReach": False, "directedHops": None, "startUnknown": start_unknown, "targetUnknown": target_unknown}
    # forward BFS from sn -> tn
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
        # t21 fix: BFS from TARGET node set along OUT arcs; reaching SOURCE means target->source exists
        rev = set(tn); rq = list(tn)
        while rq:
            cur = rq.pop(0)
            if cur in sn:
                reverse = True; break
            for nxt, _ in out_arcs.get(cur, []):
                if nxt not in rev:
                    rev.add(nxt); rq.append(nxt)
        if reverse:
            reachable = False; reasons.append("one_way_against_route")
        elif start_unknown or target_unknown:
            reachable = None; reasons.append("direction_unknown_edges_on_path")
        else:
            reachable = False; reasons.append("switch_no_turn_or_direction_conflict")
    if reachable is not True:
        reasons.append("native_unknown")
    return {"reachable": reachable, "reasons": reasons, "undirectedConnected": undirected, "directedReach": directed, "reverseReach": reverse, "directedHops": hops if directed else None, "startUnknown": start_unknown, "targetUnknown": target_unknown}


def test_rail_model():
    # A-B-C forward chain; stops at A (sn={A}) and C (tn={C})
    r = pair_reach([("A", "B", "F"), ("B", "C", "F")], {"A"}, {"C"})
    check("M-RL-1", f"forward chain A->B->C, pair A to C: {r['reachable']}, reasons={r['reasons']}, hops={r['directedHops']}", r["reachable"] is True and r["reasons"] == [] and r["directedHops"] == 2 and r["directedReach"] is True and r["reverseReach"] is False)
    r = pair_reach([("A", "B", "F"), ("B", "C", "F")], {"C"}, {"A"})
    check("M-RL-2", f"V1-F1: against one-way chain C to A (A->B->C): reachable={r['reachable']} (want False), reasons={r['reasons']} (want ['one_way_against_route','native_unknown']), NO switch_no_turn_or_direction_conflict; undirected={r['undirectedConnected']} (True), forwardBFSfromC={r['directedReach']} (False), reverseReach from target A over outArcs={r['reverseReach']} (True)",
          r["reachable"] is False and r["reasons"] == ["one_way_against_route", "native_unknown"] and "switch_no_turn_or_direction_conflict" not in r["reasons"]
          and r["undirectedConnected"] is True and r["directedReach"] is False and r["reverseReach"] is True)
    r_tw = pair_reach([("A", "B", "T"), ("B", "C", "T")], {"C"}, {"A"})
    check("M-RL-3", f"Twoway chain C to A: reachable={r_tw['reachable']}, hops={r_tw['directedHops']}, reasons={r_tw['reasons']}", r_tw["reachable"] is True and r_tw["directedHops"] == 2 and r_tw["reasons"] == [])
    r_inv = pair_reach([("A", "B", "B"), ("B", "C", "B")], {"C"}, {"A"})  # Invert = reverse: B->A, C->B
    r_inv_against = pair_reach([("A", "B", "B"), ("B", "C", "B")], {"A"}, {"C"})
    check("M-RL-4", f"Invert-only edges (arcs B->A, C->B): C to A reachable={r_inv['reachable']} hops={r_inv['directedHops']} (True/2); A to C reachable={r_inv_against['reachable']} reasons={r_inv_against['reasons']} (False/one_way_against_route)",
          r_inv["reachable"] is True and r_inv["directedHops"] == 2 and r_inv_against["reachable"] is False and r_inv_against["reasons"] == ["one_way_against_route", "native_unknown"])
    r_gap = pair_reach([("A", "B", "F"), ("C", "D", "F")], {"A"}, {"D"})
    check("M-RL-5", f"disconnected components A->B / C->D from A to D: reachable={r_gap['reachable']}, reasons={r_gap['reasons']} (line_break_gap still used; reverse never runs on disconnected graph)", r_gap["reachable"] is False and r_gap["undirectedConnected"] is False and r_gap["reasons"] == ["line_break_gap", "native_unknown"] and r_gap["reverseReach"] is False)
    r_unk = pair_reach([("A", "B", "U"), ("B", "C", "F")], {"A"}, {"C"})
    check("M-RL-6", f"unknown-direction edge A-B (no train TrackLane) plus B->C, pair A to C: reachable={r_unk['reachable']}, reasons={r_unk['reasons']} (null direction_unknown_edges_on_path, never true; reverse from target C finds no out arc)",
          r_unk["reachable"] is None and r_unk["reasons"] == ["direction_unknown_edges_on_path", "native_unknown"] and r_unk["reverseReach"] is False and r_unk["startUnknown"] is True)
    # the t19 reproducer: single forward edge A->B, pair from B to A
    r_one = pair_reach([("A", "B", "F")], {"B"}, {"A"})
    check("M-RL-7", f"V1-F1 minimal reproducer: single forward arc A->B, pair B to A -> reachable={r_one['reachable']} (False), reasons={r_one['reasons']} (want ['one_way_against_route','native_unknown']), reverseReach={r_one['reverseReach']} (True: target A -> out arc B reaches source B), not switch conflict",
          r_one["reachable"] is False and r_one["reasons"] == ["one_way_against_route", "native_unknown"] and r_one["reverseReach"] is True and r_one["directedReach"] is False)
    # genuine sink structure: X->A and X->B; pair A to B: neither A->B nor B->A directed path; undirected connected; no unknown
    r_sink = pair_reach([("X", "A", "F"), ("X", "B", "F")], {"A"}, {"B"})
    check("M-RL-8", f"sink structure X->A, X->B; pair A to B: reachable={r_sink['reachable']} (False), reasons={r_sink['reasons']} (must remain ['switch_no_turn_or_direction_conflict','native_unknown']; neither forward nor reverse directed path; undirected=True, reverseReach=False)",
          r_sink["reachable"] is False and r_sink["reasons"] == ["switch_no_turn_or_direction_conflict", "native_unknown"] and r_sink["undirectedConnected"] is True and r_sink["directedReach"] is False and r_sink["reverseReach"] is False)
    # reverse path exists AND stop-adjacent unknown edge exists: reverse branch wins (false one_way), matching t21 code order
    r_prio = pair_reach([("A", "B", "U"), ("C", "A", "F")], {"A"}, {"C"})
    check("M-RL-9", f"reverse path C->A exists while start-adjacent A-B edge is unknown; pair A to C: reachable={r_prio['reachable']} (False), reasons={r_prio['reasons']} (one_way_against_route wins over null; startUnknown={r_prio['startUnknown']}, reverseReach={r_prio['reverseReach']})",
          r_prio["reachable"] is False and r_prio["reasons"] == ["one_way_against_route", "native_unknown"] and r_prio["startUnknown"] is True and r_prio["reverseReach"] is True)

    # Exhaustive invariant sweep: 3-node edge sets (1..2 edges) + 4-node chain, all F/B/T/U modes, all ordered start!=target node pairs
    edge_sets = [[(a, b)] for a, b in [("A", "B"), ("B", "C"), ("A", "C"), ("B", "A"), ("C", "B")]]
    edge_sets += [[("A", "B"), ("B", "C")], [("A", "B"), ("C", "B")], [("A", "B"), ("A", "C")], [("B", "A"), ("C", "A")], [("A", "B"), ("B", "A")]]
    combos = 0
    cat = {"true": 0, "one_way_against_route": 0, "direction_unknown_edges_on_path": 0, "line_break_gap": 0, "switch_no_turn_or_direction_conflict": 0, "no_nodes": 0}
    violations = []
    for es in edge_sets:
        for modes in itertools.product("FBTU", repeat=len(es)):
            edges = [(s, e, m) for (s, e), m in zip(es, modes)]
            for s in "ABC":
                for t in "ABC":
                    if s == t:
                        continue
                    res = pair_reach(edges, {s}, {t})
                    combos += 1
                    reasons = res["reasons"]
                    if res["reachable"] is True:
                        cat["true"] += 1
                        if not res["directedReach"] or reasons:
                            violations.append((edges, s, t, "true without directed path or with reasons", res))
                    elif res["reachable"] is None:
                        code = reasons[0]
                        cat[code] = cat.get(code, 0) + 1
                        if not (res["startUnknown"] or res["targetUnknown"] or not res["undirectedConnected"]):
                            violations.append((edges, s, t, "null without unknown/gap", res))
                    else:
                        code = reasons[0]
                        cat[code] = cat.get(code, 0) + 1
                        if code == "one_way_against_route" and not (res["reverseReach"] and not res["directedReach"] and res["undirectedConnected"]):
                            violations.append((edges, s, t, "one_way without reverse reach", res))
                        if code == "switch_no_turn_or_direction_conflict" and (res["reverseReach"] or res["startUnknown"] or res["targetUnknown"] or not res["undirectedConnected"]):
                            violations.append((edges, s, t, "switch conflict with reverse/unknown/disconnected", res))
                        if code == "line_break_gap" and res["undirectedConnected"]:
                            violations.append((edges, s, t, "gap but undirected connected", res))
                        if code == "direction_unknown_edges_on_path" and (res["reachable"] is not None or res["reverseReach"]):
                            violations.append((edges, s, t, "unknown but not null/reverse", res))
    # 4-node chain sweep (all 4^3 modes x ordered pairs among A,B,C,D)
    chain4_hits = 0
    for modes in itertools.product("FBTU", repeat=3):
        edges = [(a, b, m) for a, b, m in zip(["A", "B", "C"], ["B", "C", "D"], modes)]
        for s in "ABCD":
            for t in "ABCD":
                if s == t:
                    continue
                res = pair_reach(edges, {s}, {t})
                combos += 1
                if res["reachable"] is True:
                    cat["true"] += 1
                    if not res["directedReach"] or res["reasons"]:
                        violations.append((edges, s, t, "chain4 true violation", res))
                elif res["reachable"] is None:
                    code = res["reasons"][0]
                    cat[code] = cat.get(code, 0) + 1
                    if not (res["startUnknown"] or res["targetUnknown"] or not res["undirectedConnected"]):
                        violations.append((edges, s, t, "chain4 null violation", res))
                else:
                    code = res["reasons"][0]
                    cat[code] = cat.get(code, 0) + 1
                    if code == "one_way_against_route":
                        chain4_hits += 1
                        if not (res["reverseReach"] and not res["directedReach"] and res["undirectedConnected"]):
                            violations.append((edges, s, t, "chain4 one_way violation", res))
                    if code == "switch_no_turn_or_direction_conflict" and (res["reverseReach"] or res["startUnknown"] or res["targetUnknown"] or not res["undirectedConnected"]):
                        violations.append((edges, s, t, "chain4 switch violation", res))
    check("M-RL-10", f"exhaustive invariant sweep {combos} (graph,start,target) cases: categories={cat}; one_way_against_route now hit {cat['one_way_against_route']} times (4-node chain hits={chain4_hits}, t19 model had 0); violations={len(violations)} (want 0: true only with directed path; one_way only with reverse reach; switch conflict only when no reverse/unknown/disconnected)",
          not violations and cat["one_way_against_route"] > 0 and chain4_hits > 0 and cat["direction_unknown_edges_on_path"] > 0 and cat["switch_no_turn_or_direction_conflict"] > 0)
    if violations:
        for v in violations[:3]:
            print("   VIOLATION:", v)


# =========================================================================== V1-F2 cargo-train line count
# Mirrors Freight.cs t21 lines 144-167 + FreightProbe.cs lines 559-574.
# A "lines" JArray present -> counts initialized {train:0, ship:0, airplane:0}; each JObject line with
# truthy isCargo increments counts[type-string]; existingCargoTrainLines = counts["train"] (int, 0 if none).
# No "lines" JArray -> null; probe outputs source only when value present, unavailableReason only when null.


def diag_try_bool(obj, key):
    """Model of DiagTryGetBool: JSON true / "true" (case-insensitive) counts as True."""
    v = obj.get(key)
    if v is True:
        return True
    if isinstance(v, str) and v.strip().lower() == "true":
        return True
    return False


def cargo_train_line_probe(lines_json):
    lines_array_present = isinstance(lines_json, dict) and isinstance(lines_json.get("lines"), list)
    counts = {"train": 0, "ship": 0, "airplane": 0}
    if lines_array_present:
        for lo in lines_json["lines"]:
            if not isinstance(lo, dict):
                continue
            if diag_try_bool(lo, "isCargo"):
                lt = "" if lo.get("type") is None else str(lo.get("type"))
                counts[lt] = counts.get(lt, 0) + 1
    value = counts["train"] if (lines_array_present and "train" in counts) else None
    if value is None:
        native_reason = "cargo train line count is unavailable; native path information is not read and PathfindSetupSystem/ApplyMode preview is intentionally not invoked by this read-only build (P1 safety review)"
    elif value == 0:
        native_reason = "no existing cargo train line/service path is read; native PathfindSetupSystem/ApplyMode preview is intentionally not invoked by this read-only build (P1 safety review)"
    else:
        native_reason = "existing cargo train line(s) are present (count read separately), but their native path information is not read by this probe; native PathfindSetupSystem/ApplyMode preview is intentionally not invoked by this read-only build (P1 safety review)"
    return {
        "existingCargoTrainLinesInService": value,
        "existingCargoTrainLinesSource": ("cargoRouteCounts[\"train\"] computed from GET /transit/lines (limit 200; lines with isCargo=true and type=train) in the same request; also exposed as existingCargoRoutes.counts.train" if value is not None else None),
        "existingCargoTrainLinesUnavailableReason": (None if value is not None else "GET /transit/lines returned no parseable \"lines\" array, so the cargo-train line count is unknown (null, never a fabricated 0)"),
        "counts": counts, "nativePathInfo": {"available": False, "reason": native_reason},
    }


def test_cargo_line_count():
    p0 = cargo_train_line_probe({"lines": [{"type": "ship", "isCargo": True}, {"type": "ship", "isCargo": True}, {"type": "train", "isCargo": False}]})
    check("M-CG-1", f"lines array present, 2 cargo ships + 1 non-cargo train, 0 cargo trains -> existingCargoTrainLinesInService={p0['existingCargoTrainLinesInService']} (0, real zero not hardcoded), source non-null={p0['existingCargoTrainLinesSource'] is not None}, unavailableReason={p0['existingCargoTrainLinesUnavailableReason']}, counts={p0['counts']}, nativePathInfo.available={p0['nativePathInfo']['available']}, reason mentions no existing cargo train line={'no existing cargo train line' in p0['nativePathInfo']['reason']}",
          p0["existingCargoTrainLinesInService"] == 0 and p0["existingCargoTrainLinesSource"] is not None and p0["existingCargoTrainLinesUnavailableReason"] is None
          and p0["counts"] == {"train": 0, "ship": 2, "airplane": 0} and p0["nativePathInfo"]["available"] is False and "no existing cargo train line" in p0["nativePathInfo"]["reason"])
    p1 = cargo_train_line_probe({"lines": [{"type": "train", "isCargo": True}, {"type": "ship", "isCargo": True}, {"type": "train", "isCargo": True}]})
    check("M-CG-2", f"2 cargo train lines (+1 ship) -> value={p1['existingCargoTrainLinesInService']} (2, not constant 0), source non-null={p1['existingCargoTrainLinesSource'] is not None}, unavailableReason={p1['existingCargoTrainLinesUnavailableReason']}, native reason mentions existing cargo train line(s) present={'existing cargo train line(s) are present' in p1['nativePathInfo']['reason']}",
          p1["existingCargoTrainLinesInService"] == 2 and p1["existingCargoTrainLinesSource"] is not None and p1["existingCargoTrainLinesUnavailableReason"] is None
          and "existing cargo train line(s) are present" in p1["nativePathInfo"]["reason"] and p1["nativePathInfo"]["available"] is False)
    p3 = cargo_train_line_probe({"lines": [{"type": "train", "isCargo": True}, {"type": "train", "isCargo": True}, {"type": "train", "isCargo": True}, {"type": "airplane", "isCargo": True}]})
    check("M-CG-3", f"3 cargo train lines (+1 airplane) -> value={p3['existingCargoTrainLinesInService']} (3), counts={p3['counts']}", p3["existingCargoTrainLinesInService"] == 3 and p3["counts"] == {"train": 3, "ship": 0, "airplane": 1})
    pn1 = cargo_train_line_probe({"stops": []})
    check("M-CG-4", f"'lines' array absent -> value={pn1['existingCargoTrainLinesInService']} (None, never fake 0), source={pn1['existingCargoTrainLinesSource']}, unavailableReason non-null={pn1['existingCargoTrainLinesUnavailableReason'] is not None}, native reason mentions unavailable={'count is unavailable' in pn1['nativePathInfo']['reason']}",
          pn1["existingCargoTrainLinesInService"] is None and pn1["existingCargoTrainLinesSource"] is None and pn1["existingCargoTrainLinesUnavailableReason"] is not None
          and "count is unavailable" in pn1["nativePathInfo"]["reason"] and pn1["nativePathInfo"]["available"] is False)
    pn2 = cargo_train_line_probe({"lines": None})
    check("M-CG-5", f"'lines': null -> value={pn2['existingCargoTrainLinesInService']} (None) + unavailableReason non-null={pn2['existingCargoTrainLinesUnavailableReason'] is not None}", pn2["existingCargoTrainLinesInService"] is None and pn2["existingCargoTrainLinesUnavailableReason"] is not None and pn2["existingCargoTrainLinesSource"] is None)
    pe = cargo_train_line_probe({"lines": []})
    check("M-CG-6", f"empty 'lines': [] array -> value={pe['existingCargoTrainLinesInService']} (0, known empty; source non-null={pe['existingCargoTrainLinesSource'] is not None})", pe["existingCargoTrainLinesInService"] == 0 and pe["existingCargoTrainLinesSource"] is not None and pe["existingCargoTrainLinesUnavailableReason"] is None)
    ps = cargo_train_line_probe({"lines": [{"type": "train", "isCargo": "true"}]})
    check("M-CG-7", f"string isCargo='true' parsed like DiagTryGetBool -> value={ps['existingCargoTrainLinesInService']} (1); malformed non-object entries ignored", cargo_train_line_probe({"lines": [None, "x", {"type": "train", "isCargo": True}]})["existingCargoTrainLinesInService"] == 1 and ps["existingCargoTrainLinesInService"] == 1)
    # Note: Freight.cs initializes cargoRouteCounts with train/ship/airplane keys, so the doc's defensive
    # "missing train key" case cannot occur through this handler while linesArrayPresent is true; if it did,
    # C# TryGetValue would return null. Model only the reachable branches above.


def main():
    test_staffed_services()
    test_extractor_model()
    test_rail_model()
    test_cargo_line_count()
    failed = [r for r in RESULTS if not r[1]]
    print(f"\nSUMMARY: checks {len(RESULTS)} total, {len(RESULTS) - len(failed)} passed, {len(failed)} failed; observations {len(OBS)}")
    for oid, text in OBS:
        print(f"  OBS {oid}: {text[:240]}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
