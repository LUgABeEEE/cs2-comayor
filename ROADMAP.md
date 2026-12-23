# Roadmap

Iterating one capability at a time. Nothing here is promised until it is tested on a
live save with a backup in place.

> **Release note — 2026-12-23 (supersedes older "Next" bullets below).** The current release snapshot is documented in [README.md](README.md) and [CHANGELOG.md](CHANGELOG.md); the old sections below are retained as a historical work log from 2026-12-21/22. Status at this snapshot:
> - **Beta prerelease:** `v0.9.1-beta.1` adds repository-hygiene CI and contributor/security/support/architecture/beta docs only; runtime source is unchanged from `v0.9.0`. Stable `v0.9.0` remains the latest full source release.
> - **Done and live-verified:** Rail Surgeon read-only `/rail/graph` + `/rail/snap/candidates`; single-node `/rail/node/move` + `/rail/node/move/undo` with t11 hardening (reload-cleared in-memory journal, undo default preview + confirm gate, stale checks); four-domain read-only census; power-line geometry precheck with F1 fixed (t18/t19); read-only `/mods/contracts` diagnostic (t20/t25/t26).
> - **Not enforced / not implemented:** Mod version locks are **not enforced** (`enforcement.active=false`, `writesEnabled=[]`, `supported=0`; TTE/Fiscal `unverified`); no capability-digest collector or signed manifest; power-line precheck is **not native validation** (`nativeValidated=false`) and never builds a line; TTE/Fiscal/helper writes were not live-validated in this release.
> - **Verified environment:** CS2 1.7.0f1 (1452.d68f) [6384.36357], Windows/Steam only. Final reviewed build `D0F81E22…BF4D`; see [docs/evidence/README.md](docs/evidence/README.md) and [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](docs/OPEN-SOURCE-RELEASE-CHECKLIST.md).

## Done: Rail Surgeon, census, power precheck and Mod contract diagnostics (2026-12-23)

- [x] **Rail Surgeon read-only** (`RequestHandlers.RailSurgeon.cs`): `GET /rail/graph`, `GET /rail/snap/candidates`; real ECS components and connected components; proximity hints never weld/merge.
- [x] **Rail Surgeon guarded move** (`RequestHandlers.RailSurgeon.Move.cs`): single pure-rail node, allowed train-track prefabs, ≤5 m, vertical delta ≤0.5 m; default `dryRun=true`; real apply/undo require `dryRun=false&confirm=true`; capacity-8 in-memory journal cleared on bridge create/preload/loading-complete/destroy; stale checks; live move/undo verified in t9/t14 (hardened J1 restore in t14); t19/t21/t26 were read-only regressions (t26 did not call undo); t22 separately checked undo preview/confirm gates read-only.
- [x] **Census** (`RequestHandlers.Diagnostics.Census.cs`): `GET /power/grid`, `/tram/census`, `/bus/census`, `/seaport/census`; read-only; model confidence/warnings; not native power flow/pathfinding.
- [x] **Power-line precheck** (`RequestHandlers.PowerGrid.Precheck.cs`): `POST /power/line/precheck`, read-only geometry/rule prototype; F1 fixed in t18, re-verified t19/t21/t26; `nativeValidated=false` always — approximate, not build approval.
- [x] **Mod contract diagnostic** (`RequestHandlers.ModContracts.cs` + `mod-adapter-manifest-v1.json`): `GET /mods/contracts`; embedded manifest `B3703764…C310A7`; TTE 4.2.0 and Fiscal 1.3.3 `unverified`; `supported=0`, `writesEnabled=[]`, `enforcement.active=false`; **not enforced**; optional `/tte/*` `/fiscal/*` handlers unchanged.
- [x] **Public release documentation and clean publication**: README/API reference/adapter contracts/evidence copies/CHANGELOG/release record; t27 redaction repaired the worktree after t24 and independent t28 passed. The public repository is a fresh single-root-commit snapshot built only from the audited files; no binaries, raw evidence bundles or old private history are included. See the release checklist for final scope and caveats.
- [ ] **Future (not in this release):** require signed manifest + capability-digest collector + explicit handler enforcement before any enforced Mod version lock; native validation parity for power precheck; live validation of helper writes and TTE/Fiscal writes; broader Rail Surgeon scope only under separate review. Do not treat these as implemented.

## Done: bridge capabilities (fork of CS2MCP.Bridge)

- [x] `POST /build/terrain/flatten` — flatten a circular area via the game's
      vanilla terrain tool pipeline (déblai/remblai), with a dry-run height preview.
      Use case: prepare a gentle shoreline pad before building a cargo harbor.
- [x] `GET /build/toggle/state` + `POST /build/toggle` — read and flip a building's
      on/off state natively (Out of Service policy), by entity. Batch/query helpers pending.
      Use case: pause an old pumping station or a polluting factory without demolishing it.

## Done: helper layer P0 + verifier fixes (offline-verified; no live writes)

Implemented under `helpers/` against the contract in `docs/BENCHMARK-UPGRADE.md` §5 and
documented for operators in `docs/PLAYBOOK.md` + `helpers/README.md`.

- [x] Client + error model (`cs2_helpers/bridge.py`, `cs2.py`): loopback-only, token from
      `CS2MCP_TOKEN` only, 30 s timeout, one connect retry, `BridgeError` /
      `BridgeUncertain` / `BridgeUnreachable`, busy vs validation vs locked classifiers.
- [x] Workdir plumbing (`cs2_helpers/store.py`): atomic JSON, `status.json` (status-v1),
      `events.jsonl`, `run.log`, single-writer `.lock` with stale-PID takeover, `STOP` file and
      graceful signal handling.
- [x] `runsteps`: 12 action types, cursor/`queue.pos` resume, `--from`, queue-sha guard,
      `outcome_uncertain` never replayed, busy-wait via `/build/tools/status`, road validation
      split into ≤150 m sub-segments, 625 m per-tile breaker, reserve checks, `grid.build`
      polling/cancel, `sim.run` polling/cancel, `save` confirmation, `--dry-run` plan.
      Partial splits are sub-segment resumable (`tool_specific.partial_split`); a cash precheck
      that cannot be read mid-split is a blocked `read_failure` (exit 4, not uncertain) whose
      plain rerun resumes at the next unfinished sub-segment without resending the rejected
      parent road (t7 fix for F-4).
- [x] `sim.py` / `simstep`: bounded `/sim/run` push, cash floor with cancel (exit 5), popup
      and timeout handling, city summary.
- [x] `mapscan`: read-only ASCII map + `map.json`/`ascii.txt`/`raw/*.json`, zero POSTs.
- [x] `district` / `gridplan`: offline 150 m grid planner → runsteps-compatible steps, opt-in
      zoning (`overwrite=false` only), `--validate`, `--skip-existing`, road anchoring.
- [x] `grow`: diagnostic snapshot, four safety gates (cash / budget / critical alerts /
      import fees), profile-resolved services, free-cell-only zoning, tiles, checkpoints.
      `--zone-max-fields` 0–10000 (0 = unlimited); `--zone-max-ops` is a hard cap on logical
      `POST /build/zone` operations enforced inside quadrant recursion (a cut-short rectangle is
      `partial`, `zones.truncated`, warning `zone_max_ops_reached`, round still `done`).
      **Dry-run by default; `--apply` required to write.**
- [x] `autopilot`: single-process alternation of checkpoint → grow → tile grids → build
      chunks → pause; `add` subcommand. If `<workdir>/build/status.json` holds an unresolved
      uncertain write, `--apply` refuses at startup (exit 4, zero bridge requests) and only the
      explicit per-run `--allow-uncertain-replay` replays the chunk, flagged in events/status.
      **Dry-run by default; `--apply` required to write.**
- [x] `profiles/example.json` template (placeholder prefab names only; `com_high` is
      deliberately `CHANGE_ME_commercial_high` and logs `profile_zone_missing` until replaced;
      logical keys resolved at runtime, never numeric prefab IDs).
- [x] `doctor.py` / `diagnose.py` (t12; `cs2_helpers/doctor.py`, wrappers and the
      `cs2_helpers/diagnose.py` alias): strictly read-only live-save health check — 29
      red/yellow/green/gray checks from existing GETs (finance, utilities, 12 alert categories,
      service-budget efficiency, labour/demand, zoning vacancy, buildings truncation, traffic,
      industry balances, transit waste, snapshot consistency); `diagnose.json`
      (`cs2-helpers/diagnose-v1`), `status.json`, optional probes of the t11 routes (404/405/501
      → `missing`, never affects `overall`); `--fail-on red|yellow` / `--strict-paused` gates
      (exit 4 is a diagnostic gate, report still written); `--profile` read-only resolution.
      GET only (`ReadOnlyClient.post()` raises), no writer lock, never pauses/changes speed.
      20 offline tests (t15 added the `--strict-paused` regression test).
- [x] `docs/DIAGNOSTICS-REQUIREMENTS.md` (t10): V1 read-only evidence (utility topology, services,
      traffic, industry, freight, controlled experiments) and the diagnostics specification /
      P0–P2 plan behind the doctor and the new endpoints.
- [x] Bridge diagnostics source (t11): six read-only GET routes in
      `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics*.cs` + `RequestHandlers.cs` (93 → 99
      cases): `/city/diagnostics/snapshot`, `/city/utility-topology`, `/city/service-diagnostics`,
      `/city/industry-diagnostics`, `/city/freight-diagnostics`, `/city/toggle-impact`.
      Release build `SkipDeploy=true` succeeded with 0 warnings / 0 errors
      (`evidence/t11-diagnostics-build.log`); behaviour, limits and the deviation for
      `POST /transit/routes/preflight` are documented in `docs/DIAGNOSTICS-IMPLEMENTATION.md`.
      Later **deployed with user approval on 2026-12-22 00:52–00:56** as the 850,944 B t11 DLL (see
      "Done: t11 diagnostics deployment" below); t18 extends three handlers with follow-up fields.
- [x] 191 offline fake-bridge tests (`python -m unittest discover -s helpers\tests`: 104 core +
      67 planner/growth + 20 doctor) green after t15 added the `--strict-paused` regression test
      (was 190 after the t12 additions; t13 independently reran 190 OK).
- [x] Independent verification (t5): `evidence/helper-verification-2026-12-21.md`, script
      `evidence/verify_helpers_e2e.py`, raw output `evidence/helper-verification-e2e-raw.txt` —
      142/142 independent fake-bridge end-to-end checks, no blocker (measured on the pre-fix
      157-test tree; findings F-1…F-7 fixed in t6/t7, docs synced in t8).
- [x] Independent follow-up verification (t9): `evidence/helper-verification-followup-2026-12-21.md`
      + `evidence/helper-verification-followup-e2e-raw.txt` — 165/165 independent checks,
      39 scenarios, 0 observations; F-1 fixed and positively verified by independent E2E,
      F-2/F-4/F-5 fixed and reproduced, F-3/F-6/F-7 docs/templates synced (171-test tree).
- [x] Independent diagnostics verification (t13): `evidence/diagnostics-verification-2026-12-21.md`,
      `evidence/verify_doctor_e2e.py`, `evidence/diagnostics-doctor-e2e-raw.txt` — doctor
      49/49 independent fake-bridge checks (190-test tree rerun OK); t11 statically audited and
      independently rebuilt (0 warnings / 0 errors, identical DLL hash; not yet deployed at t13 time);
      live read-only doctor run exit 0, 21 GET / 0 POST, `overall:red`,
      `summary {red:6, yellow:4, green:18, gray:1}`, buildings truncated 500/3569, four t11
      probes `missing`; no blocker, no medium; one Low edge in `--strict-paused` (D-F1).
- [x] t15 fix for D-F1: `--strict-paused` now exits 4 unless the simulation was paused at
      BOTH the start and end `/state` samples **and** the snapshot is stable (missing/null
      paused counts as not paused); `report.gate` adds `strict_paused_ok` /
      `strict_paused_reasons`; help/docstring updated; D-F1 closed by t16 (offline only, no live
      re-run; `docs/PLAYBOOK.md` §3.11 / §8.5 / §8.6).
- [x] Independent D-F1 re-verification (t16): `evidence/diagnostics-df1-reverification-2026-12-21.md`
      + `evidence/diagnostics-doctor-e2e-raw-t16.txt` — D-F1 fixed and closed; 55/55 independent
      E2E checks, 0 observations, 191 tests OK (doctor 20/20); offline only (0 live requests).
- [x] t11 diagnostics DLL deployed (external V1 workflow, **user-approved**, 2026-12-22
      00:52–00:56): old DLL backed up; t11 DLL 850,944 B (SHA-256 `c8566620…1162`) deployed;
      game restarted and save `<private-save>` loaded; GET-only smoke: all six
      diagnostics routes returned 200 (`snapshot` 0.06 s, `industry` 0.15 s, `freight` 0.05 s,
      `service` 0.05 s, `utility` summary 0.11 s, `utility` full+experimental 0.12 s,
      `unverified-model`; `toggle-impact` 200 via the then-current entity, stale id → 404).
      Record: `cs2-feasibility/docs/V1-DIAGNOSTICS-DEPLOYMENT-20261222.md` (outside this repo);
      summary in `docs/PLAYBOOK.md` §8.6.
- [x] t17 read-only follow-up research: `docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md` (304 lines;
      GET only on the deployed t11 bridge + Game.dll metadata, 01:29–01:40) — extractor
      `maxWorkers=0` is a real current cap (root cause unknown; expanding/rebuilding is not
      recommended until the new fields are read), Timber ≠ Wood, rail `PathfindFailed` needs
      lane-level evidence (native preview still P1), deathcare `maxWorkers=null` was a
      stricter-than-needed aggregation; IDs are reload-volatile.
- [x] t18 follow-up diagnostics **source + offline build only**: `extractorDiagnostics` /
      `gateReasons` / `assessment` / `predictedNextMaxWorkers` (predictionOnly) /
      `extractorRaw` / `?includeRawComponents=true` / `?inspect=index:version` on
      `/city/industry-diagnostics`; `railProbe` via `/city/freight-diagnostics?probe=1`
      (`directed-lane-reachability-v1`, `confidence:"graph-heuristic-not-native-pathfinder"`,
      `nativePathfind:false`, `applied:false`, directed-lane `pairs`/`proposalPairs`,
      `blockers[]`; heuristic only); `staffCoverage` subset aggregation +
      `configuredCapacity`/`runtimeLoad`/`facilityData`/`hearses`/`metrics.native` on
      `/city/service-diagnostics` (old `capacity/load/coverageScore` still `null` +
      `coverageFlags.capacity/load/coverage:false`). Default responses stay backward
      compatible (`railProbe:null` + `cargoStops[].runtimeStopFlags` in the t18 DLL; the
      running t11 DLL has no `railProbe` key). `SkipDeploy=true` Release build: 0 warnings /
      0 errors; t18's initial repo bin DLL was **1,018,368 B** (mtime 2026-12-22 01:50:09,
      SHA-256 `e9d3731d…799c3`; superseded by the t21 rebuild below); log
      `evidence/t18-followup-build.log`; docs `docs/V1-FOLLOWUP-IMPLEMENTATION.md`. **NOT
      deployed (running DLL still t11 850,944 B), not restarted, new fields never executed
      in-game** — see "Next" below.
- [x] t19 independent verification of t18: `evidence/v1-followup-t18-verification-2026-12-22.md`,
      `evidence/verify_t18_model.py`, `evidence/verify_t18_model_output.txt` (20 PASS / 2 OBS)
      — source + build deliverable, **no blocker / no medium**; independent Release rebuild
      0/0 and byte-identical (1,018,368 B, SHA-256 `e9d3731d…799c3`); running t11 DLL untouched
      (850,944 B); live GETs at 01:56 (5 GET, 0 non-GET) confirmed the running bridge has none
      of the t18 fields. Its original three Low findings (historical; all fixed in t21 and
      closed by t22, below): **V1-F1** `railProbe` `one_way_against_route` reason code
      unreachable (binary `reachable:false` still correct); **V1-F2**
      `existingCargoTrainLinesInService` hardcoded 0 (not a live count; use `/transit/lines`);
      **V1-F3** `excludedNoWorkplace` only lists buildings missing `WorkProvider`. New fields
      remain unexecuted in-game and unbenchmarked. (All three Low findings were subsequently
      fixed in source by t21 — see below.)
- [x] t21 fixed the three t19 Low findings **in source only** (FreightProbe/Freight/Services;
      helpers/tests/routes untouched; zero live requests; NOT deployed, not restarted):
      **V1-F1** reverse reachability now BFS from the target set `tn` along `outArcs` to the
      source set `sn` → reverse one-way pairs report `reachable:false` +
      `["one_way_against_route","native_unknown"]` (no more
      `switch_no_turn_or_direction_conflict`); forward-only `reachable:true` semantics,
      unknown-direction `null` and graph-heuristic flags unchanged. **V1-F2**
      `existingCargoTrainLinesInService` is computed from `cargoRouteCounts["train"]`
      (`/transit/lines?limit=200`, `isCargo==true && type=="train"`), or `null` +
      `existingCargoTrainLinesUnavailableReason` when the `lines` array / `train` key is
      missing (plus `existingCargoTrainLinesSource`); no hardcoded 0. **V1-F3**
      `excludedStaffSubset[]` (alias `excludedNoWorkplace`) lists every building outside the
      staffed subset with `hasEmployeeBuffer/employees/hasMaxWorkers/maxWorkers/reason`
      (`missing_Employee_buffer` / `missing_WorkProvider_m_MaxWorkers` /
      `missing_Employee_buffer_and_WorkProvider_m_MaxWorkers`); `staffCoverage` adds
      `buildingsWithEmployeesOnly`/`buildingsWithMaxWorkersOnly`/`buildingsWithoutAnyStaffData`/
      `excludedNoWorkplaceNote`; aggregation formula unchanged (deathcare fixture still
      676/676=100%). `SkipDeploy=true --no-incremental` rebuild: 0 warnings / 0 errors; repo
      bin DLL **1,026,048 B** (mtime 2026-12-22 02:05:57, SHA-256
      `0FE44C2BB870BAA16E5227DB16EC9AE9ADFC0494C0935DEF4C987912615A321D`); deployed/running t11
      DLL untouched (850,944 B / 00:08:41 / `c8566620…1162`). Self-check:
      `evidence/t21_regression_check.py` → `evidence/t21-regression-check-output.txt`,
      **45/45 checks passed, 0 failed, 1 observation** (independent Python rule model +
      source-shape assertions — **not a C#/Unity runtime test**); build/hash appended to
      `evidence/t18-followup-build.log`; details in `docs/V1-FOLLOWUP-IMPLEMENTATION.md` §5.1.
- [x] t22 independent re-verification of t21: `evidence/v1-followup-t21-reverification-2026-12-22.md`,
      `evidence/verify_t18_model_t22.py`, `evidence/t22_model_output.txt` — **V1-F1/F2/F3 all
      fixed and closed; no blocker / no medium / no new Low.** Independent `SkipDeploy=true`
      rebuild 0/0 and byte-identical (1,026,048 B, SHA-256 `0fe44c2b…a321d`); running t11 DLL
      untouched (850,944 B; PID 7460), not deployed, no live requests. Independent model 33/33
      checks, 0 observations (1,368-case rail sweep: `one_way_against_route` 262 hits, 0
      invariant violations); t21 self-check cross-run 45/45. Fixes remain unexecuted in the
      Unity runtime; deployment needs user approval and must use the 1,026,048 B DLL (not the
      old t18 1,018,368 B build).
- [x] `docs/PLAYBOOK.md` (agent briefing), `docs/BENCHMARK-UPGRADE.md` (benchmark + route
      table + gaps), updated `README.md`, `helpers/README.md`.

## Next: live validation of the helper layer (backed-up save, operator watching)

Nothing in this section has been run against a live save with writes yet, and no helper write
path has been exercised on a live save. Read-only live evidence does exist: t13 independently
ran `doctor.py` against the live bridge (paused=true at the time) — exit 0, 21 GET / 0 POST,
`overall:red`, `summary {red:6, yellow:4, green:18, gray:1}`, `data_truncated` (`/city/buildings`
500/3569) and four t11 probes `missing` (404) — recorded in
`evidence/diagnostics-verification-2026-12-21.md`; t13 also confirmed all six t11 routes
return 404 on the running old DLL. That was before the 00:52–00:56 user-approved deployment:
the t11 DLL is now live and its six routes answered 200 in the deployment smoke and in t17's
read-only sampling (external V1 records, no helper writes; `docs/PLAYBOOK.md` §8.6). Earlier, the t5 verifier probed the live bridge with two
read-only GETs (`/ping`, `/state`); because the game reported `paused:false`, its live smoke
was skipped and no live city data was read. An earlier documentation pass (t4) self-reported
read-only dry-runs against the live bridge, but the temporary artifacts were not kept and
the verifier did not repeat them; treat those as unconfirmed until repeated with sanitized
output kept in `evidence/`. Order matters: small, one variable group at a time, checkpoint
before each step, read back after.

- [ ] `runsteps` smoke on a backup save: a tiny queue first (one `save` + a few road steps),
      then stop/resume; confirm `status.json`, `events.jsonl`, `queue.pos` and read-back
      roads/money match.
- [ ] `sim.py` 1–2 in-game hours at `--speed 2` with `--reserve 250000`; verify the summary
      line against direct GETs and that the run ends paused.
- [ ] `grow` 1–2 read-only dry-run rounds on the target city; replace every placeholder in the
      profile with real names from `/zones` and `/prefabs`; record which gates fire
      (`cash`, `budget`, `alerts`, `imports`) and review `recommendations[]`.
- [ ] `grow --apply --rounds 1` on a backed-up save with the operator watching; compare
      `rounds/round-0001.json` actions/tiles with read-back money, zoning cells, tiles and
      alerts. Tune `--demand-threshold`, `--bins-m`, `--min-free-cells`, `--zone-inset`,
      alert regexes and placement headroom from evidence, not guesses.
- [ ] Water actions (`--allow-water-actions`): only after an operator has verified clean
      water, upstream intake, downstream outlet ≥ 1 km apart, and `shoreline dryRun`
      `computed.roadAccess` for each candidate site in the profile.
- [ ] `autopilot --max-rounds 1` dry-run then `--apply` with an explicit `--tiles-every`
      choice (in a mature city, inspect `autopilot.tiles.plan` first — the “fewer than 4 road
      midpoints in the 15 m inset” heuristic is uncalibrated; a t4 self-reported dry-run once
      planned 194 tiles / 1,552 road steps, not independently repeated). Also rehearse the
      refuse-and-replay flow on the fake bridge (or a throwaway workdir): after an
      `outcome_uncertain` chunk, a plain `--apply` must exit 4 with zero requests, and only
      `--allow-uncertain-replay` after manual read-only verification may replay.
- [ ] Capture before/after evidence for each smoke into `evidence/` (no player identifiers,
      no save binaries).

## Diagnostics: six requirement classes (t10) → status (t11 deployed / t17 evidence / t18 source / t12 doctor)

`docs/DIAGNOSTICS-REQUIREMENTS.md` (t10) turned read-only V1 evidence into six requirement
classes. **t11's six read-only GET routes are deployed** (user-approved, 2026-12-22
00:52–00:56; 850,944 B DLL; GET-only smoke all 200) and were sampled read-only by t17
(`docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`). **t18's follow-up fields are source + offline
build only** (t21-rebuilt repo bin DLL 1,026,048 B, SHA-256 `0FE44C2B…A321D`; the initial t18
build was 1,018,368 B / `e9d3731d…799c3`; running DLL still the t11 850,944 B build; never
executed in-game). t19 verified the t18 source + build as deliverable (no blocker/medium; 3
Low V1-F1/F2/F3) and confirmed with live GETs that the running t11 bridge has none of the new
fields; **t21 fixed all three Low findings in source** (45/45 model + source-shape checks;
not a runtime test) and rebuilt the DLL; **t22 independently re-verified and closed all three**
(33/33 independent model checks, rebuild hash identical; still not runtime-tested, not deployed). doctor (t12)
is delivered and only uses existing GETs; t18/t21 did not change helpers/tests.

| Requirement (t10) | t11 — deployed & smoke-tested read-only | t18/t21 follow-up — source only, NOT deployed, not live-validated | Helper side (t12 doctor) | Still missing / to validate |
|---|---|---|---|---|
| Utility topology | `GET /city/utility-topology`: summary + facilities/carriers/alerts; `mode=full&experimental=true` static union-find model (islands/buildings/unassigned); `confidence:"unverified-model"`, `nativeFlow:false`, never green. Smoke: summary 0.11 s, full 0.12 s | unchanged | `utilities.water`, `utilities.power`, optional probe | model uncalibrated; no native power-flow / water-pressure / voltage data; deployment reading (external): 10,172 edges, 14 static islands, 3,537 buildings assigned, `unverified-model` only |
| Quantified services | `GET /city/service-diagnostics`: per-building enabled/employees/maxWorkers/staffedPercent/efficiencyRaw/nativeRaw, `unmappedIcons`, `budgetCrossCheck`. t17 live: deathcare 42 buildings, workers 676, but `maxWorkers:null` under the old all-buildings aggregation | staff aggregation over the **staffed subset** (`staffCoverage.excludedStaffSubset[]`/alias `excludedNoWorkplace[]` — t21 lists every building outside the subset with one of three reasons; expected deathcare `workers:676, maxWorkers:676, staffedPercent:100`; Ruins → `kind:"ruin"`); per-building `configuredCapacity`/`runtimeLoad`/`facilityData` (+ `configuredHearseCapacity`/`configuredStorageCapacity`/`hearses`/`metrics.native`, deathcare flags decoded); **old `capacity/load/loadPercent/coverageScore` still `null`, `coverageFlags.capacity/load/coverage:false`** | `service_budgets.efficiency`, `alerts.*` (12 categories incl. deathcare) | native coverage/capacity still P1 (not read from `ServiceCoverageSystem`); t18 `configuredCapacity` is base-prefab value (upgrades not merged) and `runtimeLoad` currently only deathcare `LongTermStoredCount` — **not coverage**; 676/676 is a post-deploy expectation, to be confirmed live |
| Traffic engineering | no dedicated traffic endpoint (only `/city/diagnostics/snapshot?domains=…,traffic,transit-lines,transit-stops` bundling existing reads) | unchanged | `traffic.flow`, `traffic.bottlenecks`, `transit.waste` | lane-level attribution, OD, signal timing still missing; `Route Vehicle Count` slider returned read-only but semantics unverified — never auto-adjust |
| Real industry metrics | `GET /city/industry-diagnostics`: `reportedTotalExtracted` + `reportedReliable` + flags, workProvider, companies with `employeesReliable:false` for extractors. t17 live: 16/16 extractor companies `employees:0, maxWorkers:0` (real current cap); Wood production 0 vs Timber 2,027,850 (different chains) | `extractorDiagnostics` (per area + extractor company): `companyPrefab.industrialProcess{maxWorkersPerCell,…}`, `area.cells`, `workforce{fittingWorkers=ceil(m_MaxWorkersPerCell*cells/2), currentMaxWorkers, employees, outputStored, storageLimit, canGrow, gateReasons[], assessment, predictedNextMaxWorkers (predictionOnly:true)}`, `propertyRenter`/`owner` chain, `queriesPresent[]`; `extractorRaw`; `?includeRawComponents=true`; `?inspect=index:version` | `industry.city_balance`, `industry.extraction_data` (all-zero → gray, never fake green) | `actualExtraction` / company-level inputs-outputs-shortages remain `null` (`coverage` false). **`0` is a real cap but root cause unknown: do not recommend expanding/rebuilding/adding specialized areas until the new fields are read.** Missing components → `gateReasons` (not fabricated 0); runtime component assumptions unverified |
| Freight preflight | `GET /city/freight-diagnostics` static only: cargo stops active/inactive, outside connections, CargoCount*, rail physical components (`physicalHintOnly`), issues/repairSuggestions (human approval only), `proposal` static validation. t17 live: 185 rail edges / 3 components [115,45,25]; active harbour stop + same-component outside connection, train cargo 0, historical `PathfindFailed` | `?probe=1` (also `true\|yes\|reason\|rail` or empty `?probe`) → `railProbe`: `method:"directed-lane-reachability-v1"`, `confidence:"graph-heuristic-not-native-pathfinder"`, `nativePathfind:false`, `applied:false`; `counts`, `routePrefab.routeConnectionData`, `routeConnectionDataMismatches[]`, `stops[]` (`stopFlags`, `stationChain`, `railAccessSource`, `startLanes`), `pairs[]` (`reachable` true/false/null + `reasonCodes`), `proposalPairs[]` (train cargo proposals only), `blockers[]` (`observed-ecs`/`observed-ecs-graph`/`hypothesis`), `sampleEdges[]`; default → `railProbe:null` + `cargoStops[].runtimeStopFlags` | optional probe | **native `POST /transit/routes/preflight` NOT implemented** (P1 safety review; `nativePathInfo.available:false`); `railProbe` is a static graph heuristic — `reachable:true` ≠ operable, never auto-create lines; runtime `TrackLane/ConnectionLane` placement and probe performance (<100 ms expected) unmeasured; H2 `freight.py` CLI not delivered |
| Controlled experiments | `GET /city/toggle-impact`: read-only echo, default `confidence:"insufficient"`, experimental `ElectricityProducer` static model only (deployment smoke: current east gas plant → 200 `unverified-model`, stale id → 404), `rollbackPlan` data only (`executed:false`), `readOnly:true, writesPerformed:false`; never calls `/build/toggle` | unchanged | `--fail-on` / `--strict-paused` are health gates (D-F1 fixed in t15, closed by t16) | prediction unavailable by default, no water/sewage/service prediction; **no auto toggle / auto experiment**; P1 `compare`/`advice`/experiment-plan not implemented; doctor has no `--save-snapshot` |

Details: `docs/DIAGNOSTICS-REQUIREMENTS.md` (t10), `docs/DIAGNOSTICS-IMPLEMENTATION.md`
(t11), `docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md` (t17),
`docs/V1-FOLLOWUP-IMPLEMENTATION.md` (t18), `docs/PLAYBOOK.md` §2.5 / §2.6 / §3.11 / §7.1.

## Next: deploy and live-validate the t18 follow-up fields (needs explicit user approval)

t18/t21 fields exist only in the repo `bin\Release\CS2MCP.dll` (**t21 rebuild: 1,026,048 B,
mtime 2026-12-22 02:05:57, SHA-256 `0FE44C2BB870BAA16E5227DB16EC9AE9ADFC0494C0935DEF4C987912615A321D`**;
the initial t18 build was 1,018,368 B); the running DLL is the t11 850,944 B build and none of
the new fields has ever executed in the game. The checklist is
`docs/V1-FOLLOWUP-IMPLEMENTATION.md` §5 and `evidence/v1-followup-t18-verification-2026-12-22.md`
§5: back up the
running t11 DLL → close the game → copy the repo Release DLL (optional `.pdb`) into
`Mods\CS2MCP\` → start the game and load a save → `GET /ping` shows `CS2MCP 0.9.0` → GET-only
smoke below → on any 500 / field anomaly / timeout, roll back the t11 backup DLL and restart,
keeping the raw response. Helpers never deploy, restart or overwrite DLLs.

- [ ] `GET /city/service-diagnostics?service=deathcare&limit=50` — expect `workers=676, maxWorkers=676, staffedPercent=100` (as of that save), `staffCoverage.excludedStaffSubset`/`excludedNoWorkplace` lists the Ruins (and any building outside the staffed subset, with `hasEmployeeBuffer/employees/hasMaxWorkers/maxWorkers/reason`), `metrics.native` and per-building `hearses`/`configuredCapacity`/`runtimeLoad` non-null, old `capacity/load` still `null`.
- [ ] `GET /city/industry-diagnostics?includeRawComponents=true&limit=5` — every area has `extractorDiagnostics` (`queriesPresent` 9 items, `missingCompanyComponents`, `propertyRenter`, `area.cells`, `workforce.{employees,currentMaxWorkers,maxWorkersPerCell,fittingWorkers,outputStored,storageLimit,canGrow,gateReasons,assessment,predictedNextMaxWorkers}`); cross-check with `/entity/inspect` and `/build/specialized-area/list`.
- [ ] `GET /city/industry-diagnostics?inspect=<current extractor company or building index:version>` — `inspection.present/absent/raw`; take IDs from the current response.
- [ ] `GET /city/freight-diagnostics?probe=1` — `counts.trackLanes>0`, `stops[].stationChain/railAccessSource/startLanes`, `pairs[].reachable/reasonCodes`, `blockers[].confidence`, `routePrefab.routeConnectionData`; then `...?probe=1&type=train&cargo=true&stops=<current active cargo stop>:<ver>&<current active outside connection>:<ver>` to view `proposalPairs`. Read-only; never creates a line; `reachable:true` is a heuristic only. **t21 checks:** a reverse one-way pair must be `reachable:false` + `["one_way_against_route","native_unknown"]`; `existingCargoTrainLinesInService` must equal the `/transit/lines` count of `isCargo && train` rows (or `null` + `existingCargoTrainLinesUnavailableReason` if unavailable), never a hardcoded 0.
- [ ] Confirm default responses stay backward compatible (`railProbe:null` + `cargoStops[].runtimeStopFlags`; no native pathfinding), and that stale IDs still yield 404/`entity_not_found_or_stale_version`.
- [ ] Record sanitized outputs in `evidence/`. t19 verified the t18 source + build (no blocker/medium; 3 Low V1-F1/F2/F3), t21 fixed those three in source (45/45 rule-model/source assertions, not a runtime test) and t22 re-verified them — but **not the runtime**: do not treat the fields as live-available until this smoke passes. On deployment, explicitly check V1-F1 (reverse one-way pair → `one_way_against_route`), V1-F2 (`existingCargoTrainLinesInService` vs `/transit/lines` cargo-train count, null+reason when unavailable) and V1-F3 (`excludedStaffSubset` lists every building outside the staffed subset, including MaxWorkers-without-Employee-buffer).
- [ ] Only after those readings, decide whether the extractor `0` cap is due to `max_workers_per_cell_zero`, `scale_below_one_position`, `waiting_for_workers_to_fill_current_cap`, `fitting_not_above_current_cap`, `output_storage_full`, or a broken property/owner chain — and only then consider recommendations (never auto-write).

## Next: remaining diagnostics and bridge improvements (P1–P2)

- [ ] Service diagnostics B2b: native coverage / old `capacity/load/coverageScore` and unmatched-reason data (only when a real component field is readable; otherwise keep `null`/gray). t18's `configuredCapacity`/`runtimeLoad`/`facilityData`/`hearses` are not coverage.
- [ ] Industry: real `actualExtraction` and company-level inputs/outputs/shortages from ExtractorCompany/WorkProvider sources; keep `null` when unavailable. After t18 deployment, confirm the extractor job-cap gate fields in live responses.
- [ ] Traffic: `/city/traffic-diagnostics` lane-level attribution/capacity; OD only if safely sampleable; verify the `Route Vehicle Count` slider semantics manually before any policy change (read-only display first); signal phase/timing only if the game exposes writable parameters — currently `lights/nolights/stop/default` only.
- [ ] Native freight path preview (`POST /transit/routes/preflight`, `ApplyMode.Clear`, zero-residue proof) as P1 research; H2 static `freight.py` CLI follow-up; extend preflight to passenger lines if applicable. `railProbe` stays heuristic (`nativePathfind:false`) until then.
- [ ] Calibrate the `/city/toggle-impact` experimental electricity model against human-controlled toggle experiments; P1 `compare`/diff, `advice.py`, experiment-plan templates (never auto-execute).
- [ ] Tune doctor heuristics/thresholds from evidence (alert regexes incl. severe-phrase wordings, industry thresholds, transit waste); optional t11/t18-driven checks only after live schema validation.
- [ ] Pagination/filtering on the old endpoints: `/city/buildings` (`offset`, `kind`/`service`, larger limit), `/city/roads` (`offset` or higher cap), `/prefabs` (`offset`, zone category), `/city/zoning/cells` (`freeOnly`/bbox) — current caps 500/500/200 truncate large cities (`mapscan` warns; doctor flags `data_truncated`). t11/t18's own `limit`/`offset` only cover their new lists.
- [ ] `/find/building-sites` (or placement candidates) and a cost quote / `maxCost` on writes; `/get_operation` or async build ids; `/sim/run` conditional stop (`cashFloor`, shortage); water-flow velocity/point sampling (still absent; `utility-topology` is a static model and provides no native flow).
- [ ] Document `POST /city/service-budgets/set` wrapper: the raw endpoint exists and
      `grow` reads `/city/service-budgets`, but no helper sets budgets on purpose (lowering a
      budget cuts efficiency and does not by itself remove import fees). Add a
      human-in-the-loop "set budget by service with expected efficiency" helper only after a
      live calibration decides a safe rule.
- [ ] Reconcile stale notes: `docs/bridge-api-notes.md` still says the toggle/terrain
      endpoints are unimplemented; `docs/BENCHMARK-UPGRADE.md` §4.2 describes
      `totalExpenses` as negative per the baseline, while current source comments say
      positive costs — the observed value is negative (`balance = totalIncome + totalExpenses`);
      read `balance` and annotate the discrepancy.

## Gameplay backlog

- [ ] Traffic: west highway exit into the 24m arterial saturates; try a bypass road
      (centre-west corridor dead-ends against a building row) or a redesign of the
      z=-427 corridor without displacing homes.
- [ ] Harbor: pick a gentler shoreline (or flatten a pad first with the new terrain endpoint),
      build the frontage road *before* placing the terminal, then create a cargo ship
      route to an outside connection.
- [ ] Passenger rail: existing tracks are >1.4 km south of downtown; site a station
      with road + track snap, then create a passenger line.
- [ ] Port / rail freight routes for the industrial park so exports are not all by truck.
- [ ] Import service fees: verify coverage/staff/road access of local police, fire,
      deathcare, healthcare and garbage buildings before adding more; `Import*` lines and
      `LoanInterest` in `/city/budget` are the first thing to read after `money`.

## Engineering niceties

- [x] Python helper CLI layer: `cs2.py ping|state`, `mapscan.py`, `district.py`/`gridplan.py`,
      `runsteps.py`, `sim.py`, `grow.py`, `autopilot.py`, `doctor.py`/`diagnose.py` (see `docs/PLAYBOOK.md`).
      The narrower `cs2 status|overview|traffic|demand|zones` one-shot wrapper was not built;
      use `cs2.py`, `mapscan` or the bridge read endpoints directly.
- [ ] Sanitized sample notebooks / reproducible baseline snapshots.
- [ ] Optional: in-game chat panel fork of AIRI Mayor rather than DSH-side chat.
