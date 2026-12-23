# API Reference — read/write overview

**Scope:** this is the API map for the 2026-12-23 release snapshot. It is **not** a guarantee of native game acceptance or write safety. Only CS2 **1.7.0f1 (1452.d68f) [6384.36357]** on Windows/Steam was validated. The authoritative contract for any route is its handler in `bridge/CS2MCP.Bridge/` plus the evidence reports in [docs/evidence/README.md](evidence/README.md); older routes are documented in [docs/PLAYBOOK.md](PLAYBOOK.md).

## Transport, auth, and method gates

- **Address:** `http://127.0.0.1:8642` by default (loopback only; optional `CS2MCP_PORT`). `Host` must be `127.0.0.1:<port>` or `localhost:<port>`; any `Origin` header is rejected (403).
- **Auth:** optional shared token. Set `CS2MCP_TOKEN` for the game process and send `X-CS2MCP-Token` on non-`/ping` requests. If unset, any local process can call the API (the bridge warns about this). Never commit tokens.
- **Error envelope:** most handlers return `{ "ok": false, "code": "...", "error": "...", "detail": ..., "frameIndex": ... }`; some bridge-level rejections (for example, `405` method-gate errors) use a minimal `{ "error": "..." }`. Always check both HTTP status and `ok`/`code`; do not assume an error body has every field.
- **Method gates:** `HttpBridgeServer.IsMutatingPath(path)` marks state-changing paths, which require `POST`. Non-mutating paths may still have handler-specific methods (for example `/mods/contracts` is GET-only and `/power/line/precheck` is POST-only). Never turn a mutating route into GET.
- **Dry-run defaults vary by handler.** For `/rail/node/move` and `/rail/node/move/undo`, `dryRun` defaults to **true**; real apply/undo requires **`dryRun=false` AND `confirm=true`**. Other write routes have their own preview/force/rollback contracts (often in query parameters, not JSON body) — read [docs/PLAYBOOK.md](PLAYBOOK.md) and the handler before calling. Do not assume `dryRun=true` is supported by every write route.

## New and Rail Surgeon routes (release focus)

### Read-only

| Route | Method / gate | Parameters / behaviour | Guarantees and limits |
|---|---|---|---|
| `/rail/graph` | `GET`; non-mutating gate | Optional: `component=<cN>`, `node=<index:version>`, `edge=<index:version>`, `includeLanes=true|false`, `limit` (default 2000, clamp 1..5000), `offset>=0`. Returns snapshot `summary` (whole graph) and `returned` (filtered/paged view): placed `Train Track` edges/nodes, real `Bezier4x3` curves, `NodeGeometry`/`Elevation`/`Aggregated`/`Composition`, ECS connected components. | Read-only GET; only railway `Train Track` prefabs (tram/subway excluded); coordinates do not define connectivity. Unknown `component` → empty filtered view + warning; unknown `node`/`edge` → 404. Entity ids are reload-volatile; re-fetch after load. Verified t9/t21/t26. |
| `/rail/snap/candidates` | `GET`; non-mutating gate | Optional: `maxDistance` (default 10 m, clamp 0.1..50), `distanceMode=3d|xz` (default `3d`), `onlyDangling=true|false`, `limit` (default 200, clamp 1..1000). Sorted pairs of nodes in **different ECS connected components** within distance. | Read-only; **geometric proximity hints only**. Moving a node onto a candidate does **not** weld, merge or split ECS entities. Not a native junction-creation API. |
| `/power/grid` | `GET`; non-mutating gate | `domain=electricity` only (`/city/utility-topology` for water/sewage/all); `topology=summary|full`; `include=lines,islands,facilities,notifications`; `limit` clamp 1..5000; `bbox=minx,minz,maxx,maxz`. | Read-only census. `islands`/buildings/source-adjacent-node model is **unverified static** `UtilityLane`+frontage-road analysis, **not** native power flow/voltage/capacity. `topology=summary` skips static islands. Verified t8/t9/t26. |
| `/tram/census` | `GET`; non-mutating gate | Optional `limit` (candidate roads, clamp 1..200). Reports placed tram tracks/stops/lines/depots and planning candidates. | Read-only census; `candidateRoads` is heuristic, not upgrade validation; missing tracks/stops/lines/depots produce warnings; no placement/pathfinding. |
| `/bus/census` | `GET`; non-mutating gate | Reports bus lines/stops, depot candidates/buildings, prefab availability/locked prefabs, vehicle/passenger statistics. | Read-only census; passenger count is city-wide statistic, not per-line ridership; does not prove a line can be created; Auto Bus Lines is **not** integrated. |
| `/seaport/census` | `GET`; non-mutating gate | Reports ship stops/lines, harbour/depot/candidate data from existing read-only sources. | Read-only census; heuristic candidate hints, not native pathfinding or buildability; incomplete reads produce warnings. |
| `/mods/contracts` | `GET` only; non-mutating gate | No write parameters. Reads embedded manifest (or documented unsigned override), loaded assembly metadata, declared disk candidates, game version and Modding.log display versions. | **Diagnostic only; no enforcement.** `enforcement.active=false`, `writesEnabled=[]`, `supported=0`; TTE/Fiscal `unverified`. POST → 405. Full details: [docs/MOD-ADAPTER-CONTRACTS.md](MOD-ADAPTER-CONTRACTS.md). |
| `/mods/status` | `GET` | Existing ModHost view: detected TTE/Fiscal, handler availability, read-only routes, identity/runtime info, warnings. | Read-only. It is separate from `/mods/contracts`; it does not activate contract enforcement. |
| `/city/diagnostics/snapshot`, `/city/utility-topology`, `/city/service-diagnostics`, `/city/industry-diagnostics`, `/city/freight-diagnostics`, `/city/toggle-impact` | `GET`; read-only | Earlier diagnostics suite. See [docs/DIAGNOSTICS-IMPLEMENTATION.md](DIAGNOSTICS-IMPLEMENTATION.md) and [docs/PLAYBOOK.md](PLAYBOOK.md). | GET-only. Unknown/unmodelled fields are `null`/`false` with reasons; `utility-topology` static model and `freight-diagnostics` probe are explicitly non-native. |

### Read-only geometry precheck (POST-only)

**`POST /power/line/precheck`** — non-mutating gate; the handler **requires POST** (GET → `405 METHOD_NOT_ALLOWED`). It reads live prefab/ECS/terrain data and performs arithmetic only: **no apply, no tool queue, no ECS writes, no line built**.

| Input | Rules |
|---|---|
| `prefab` | Required; exact case-sensitive one of `High-voltage Line`, `High-voltage Ground Cable`, `Low-voltage Line`, `Low-voltage Ground Cable`. Markers/other networks → `422 UNSUPPORTED_PREFAB`. |
| Endpoint coordinates | `x1,z1` and/or `x2,z2` world metres; required for an end without an explicit node; missing/non-finite/out-of-float-range → `400 BAD_REQUEST`. |
| `startNode`, `endNode` | Optional existing node `index:version`; takes precedence over that end's coordinates (ignored coords produce a warning). Missing → `404 NODE_NOT_FOUND`; same index/wrong version → `409 NODE_VERSION_MISMATCH`; incompatible layer → `422 ENDPOINT_LAYER_INCOMPATIBLE`. |
| `e1`, `e2` | Optional free-end elevation offsets (metres), default 0; clamped to **[-30, 60]**, applied to both `Position.y` and the Bezier handle elevation (t18 F1 fix, matching `ConnectRoad`). Ignored with a warning for explicit/snapped ends. Out of prefab elevation range → `422 ENDPOINT_ELEVATION_OUT_OF_RANGE`. |
| `cx`, `cz` | Optional curve control point, required as a pair. Ground cables (non-`StraightEdges`) use quadratic-to-cubic Bezier; overhead lines ignore it with a warning (native forces straight edges). |
| `snap` | Optional metres, default 8, clamped [0, 50]; only for coordinate endpoints. |
| `native` | Optional bool, default true; **does not run native validation** in this prototype. `nativePrecheck.ran=false` with reason; both true/false return geometry. |
| `detail` | `full|summary`; summary suppresses per-segment/conflict/check arrays with flags, keeping totals/verdict/native status. |

**Response status:** `200` for successful geometry evaluation includes `readOnly:true`, `wrote:false`, `applyCalled:false`, `nativeValidated:false`, `nativePrecheckAvailable:false`, `nativePrecheckVerified:false`, `nativePrecheck.ran:false`, `nativePrecheck.errors:[]`, `verdict.nativeBuildWouldPass:null`, and `candidate/endpoints/totals/segments/conflicts` with `approx` / `confidence` labels. `predictedErrorTypes` (`OverlapExisting`, `LongDistance`, `SteepSlope`) are heuristic hints, not native error enums. `mayAttemptActualBuild=true` means only “no obvious heuristic blocker”; **it does not mean the game will accept the line**. `nativeValidated=false` is permanent for this prototype; no native `CheckOverlap`/`ValidateEdge`/`ApplyMode.Clear/Temp` is called.

**Limits:** not modelled — native validation, exact `CutCourse`/`CalculateElevation`, trees/props/water/zones/3D clearance, precise collisions, finance/signals; coarse conflicts are planar corridor/lot-radius hints. `curveMode:"straight"` on a no-`cx/cz` ground cable describes the input shape; the candidate is still terrain-adjusted by `AdjustPosition`. Check the docs/response warnings before relying on any numeric threshold. F1 fixed & verified in t19/t21/t26.

### Writes (Rail Surgeon)

| Route | Default & gate | Contract |
|---|---|---|
| `/rail/node/move` | POST; mutating gate; **`dryRun` default `true`; `confirm` default `false`** | Move one existing rail node of an allowed prefab (`Double Train Track`, `Twoway Train Track`; pure rail degree ≤ 2). Node ref `node="index:version"` (or integer `index`+`version` from a fresh `/rail/graph`). Target either absolute `x,y,z` or delta `dx,dy,dz` (all three required together; `mode=set|translate` is inferred or explicit; do not mix formats). Optional preconditions `expectX/Y/Z`. Limits: displacement ≤ 5 m, vertical delta ≤ 0.5 m. Preview (`dryRun=true`) performs **zero ECS writes**. Real apply requires `dryRun=false AND confirm=true`; missing confirm → `400 CONFIRM_REQUIRED` before writes. On success updates node + incident edge curves and records an in-memory journal entry (`journalId`); no weld/merge/delete. Failures are structured with reasons; do not retry uncertain writes automatically. |
| `/rail/node/move/undo` | POST; mutating gate; **`dryRun` default `true`; `confirm` default `false`** | Undo an applied entry by `journalId` (or latest applied when omitted). Preview returns `wouldUndo`/`previewOnly` with zero writes; real undo requires `dryRun=false AND confirm=true` (missing confirm → `400 CONFIRM_REQUIRED` before journal lookup). Missing/expired id → `404 JOURNAL_NOT_FOUND`; stale state → `409 UNDO_STALE` with reasons and zero writes; already undone → 409. Success restores source Curve/Node/NodeGeometry/Elevation values and marks the entry `undone`, then requires ≥3 simulation frames for native rebuild; re-GET `/rail/graph` to verify. **Journal is process memory only (FIFO capacity 8), cleared on game preload, loading complete, bridge create and destroy; no cross-save/city undo.** Use a backup save when undo is unavailable/stale. |

**Evidence for these routes:** [t9 verification](evidence/RAIL-SURGEON-T9-VERIFY.md), [t11 hardening](evidence/RAIL-SURGEON-T11-HARDENING.md), [t14 verification](evidence/RAIL-SURGEON-T14-POWER-HARDENING-VERIFY.md), [t19 re-verification](evidence/RAIL-SURGEON-T19-F1-REVERIFY.md), [t22 review summary](evidence/INDEPENDENT-REVIEWS.md).

### Optional ModHost routes (pre-existing, not contract-enforced)

TTE 4.2.0 and Fiscal Overhaul 1.3.3 add optional routes under `/tte/*` and `/fiscal/*` (dispatched outside the main switch). Their exact read-only allowlists are reported by `GET /mods/status`:

- TTE read-only: `/tte/status`, `/tte/diagnostics`, `/tte/intersections`, `/tte/intersection`, `/tte/inspect`; writes include `/tte/phases/set`, `/tte/pattern/set`, `/tte/customize`, `/tte/rollback`.
- Fiscal read-only: `/fiscal/status`, `/fiscal/summary`, `/fiscal/tax-rates`, `/fiscal/district`, `/fiscal/service-budgets`, `/fiscal/history`; writes include district tax and service-budget set/restore routes.

These routes are optional and depend on matching third-party Mods. They have their own guarded dry-run/rollback designs; **the contract diagnostic does not enforce or block them** and they were not part of this release's live write acceptance. See [analysis/bridge/modhost-integration-report.md](https://github.com/LUgABeEEE/cs2-comayor/blob/main/analysis/bridge/modhost-integration-report.md), [analysis/tte/TTE-INTEGRATION-REPORT.md](https://github.com/LUgABeEEE/cs2-comayor/blob/main/analysis/tte/TTE-INTEGRATION-REPORT.md), [analysis/fiscal/FiscalOverhaul-integration-report.md](https://github.com/LUgABeEEE/cs2-comayor/blob/main/analysis/fiscal/FiscalOverhaul-integration-report.md).

## Full route index by method gate

Generated from the 110 cases in `RequestHandlers.Handle` for this snapshot. **Classification below is exactly `HttpBridgeServer.IsMutatingPath`** (plus the `/rail/node/move*` rule): “non-mutating gate” means the bridge does **not** require POST at the gate; it does not override a handler's own method requirement or mean every such route is free of local side effects (for example `/screenshot`). External-mod routes are not in this switch. Always consult the handler/PLAYBOOK for parameters and dry-run/confirm behaviour. Historical routes are pre-existing and not all were re-validated by t26; this release's live evidence focuses on the new routes listed above.

### Non-mutating gate (`IsMutatingPath=false`) — 66 cases

| Route | Handler |
|---|---|
| `/state` | `GetState` |
| `/city/overview` | `GetCityOverview` |
| `/city/demand` | `GetDemand` |
| `/city/budget` | `GetBudget` |
| `/city/services` | `GetServices` |
| `/city/labor` | `GetLabor` |
| `/city/statistics` | `GetStatistics` |
| `/city/taxes` | `GetTaxes` |
| `/city/policies` | `GetPolicies` |
| `/city/service-budgets` | `GetServiceBudgets` |
| `/prefabs` | `GetPrefabs` |
| `/build/toggle/state` | `GetBuildingToggleState` |
| `/zones` | `GetZoneTypes` |
| `/city/buildings` | `ListBuildings` |
| `/city/roads` | `ListRoads` |
| `/city/loan` | `GetLoan` |
| `/city/fees` | `GetFees` |
| `/city/objects` | `ListObjects` |
| `/camera` | `GetCamera` |
| `/city/terrain` | `GetTerrain` |
| `/city/gridmap` | `GetGridMap` |
| `/city/zoning` | `GetZoning` |
| `/city/notifications` | `GetNotifications` |
| `/entity/inspect` | `InspectEntity` |
| `/ui/popups` | `GetPopups` |
| `/game/maps` | `ListMaps` |
| `/game/saves` | `ListGameSaves` |
| `/game/themes` | `ListThemes` |
| `/city/tiles` | `GetTilesInfo` |
| `/districts` | `GetDistricts` |
| `/district/policies` | `GetDistrictPolicies` |
| `/city/zoning/cells` | `GetZoneCells` |
| `/city/mapdata` | `GetMapData` |
| `/infoviews` | `ListInfoviews` |
| `/screenshot` | `Screenshot` (may produce a local screenshot; gate non-mutating) |
| `/transit/stops` | `ListTransitStops` |
| `/transit/lines` | `ListTransitLines` |
| `/city/tiles/list` | `ListMapTiles` |
| `/city/traffic` | `CityTraffic` |
| `/city/vehicles` | `VehicleCensus` |
| `/city/road-graph` | `RoadGraph` |
| `/rail/graph` | `GetRailGraph` — read-only |
| `/rail/snap/candidates` | `GetRailSnapCandidates` — read-only |
| `/power/grid` | `GetPowerGrid` — read-only census |
| `/tram/census` | `GetTramCensus` — read-only census |
| `/bus/census` | `GetBusCensus` — read-only census |
| `/seaport/census` | `GetSeaportCensus` — read-only census |
| `/power/line/precheck` | `PowerLinePrecheck` — **POST-only** read-only geometry precheck; `nativeValidated=false` |
| `/mods/contracts` | `GetModContracts` — **GET-only** diagnostic; not enforced |
| `/city/buildings/near` | `BuildingsNear` |
| `/prefabs/info` | `PrefabInfo` |
| `/transit/lines/policies` | `ListLinePolicies` |
| `/transit/lines/vehicles` | `ListLineVehicles` |
| `/city/production` | `GetProduction` |
| `/city/resources` | `GetNaturalResources` |
| `/build/specialized-area/list` | `ListSpecializedAreas` |
| `/build/grid/status` | `GridStatus` |
| `/build/tools/status` | `ToolStatus` |
| `/districts/detail` | `DistrictDetail` |
| `/city/diagnostics/snapshot` | `GetDiagnosticsSnapshot` — read-only |
| `/city/utility-topology` | `GetUtilityTopology` — read-only |
| `/city/service-diagnostics` | `GetServiceDiagnostics` — read-only |
| `/city/industry-diagnostics` | `GetIndustryDiagnostics` — read-only |
| `/city/freight-diagnostics` | `GetFreightDiagnostics` — read-only |
| `/city/toggle-impact` | `GetToggleImpact` — read-only |
| `/mods/status` | `GetModsStatus` — read-only |

### Mutating gate (`IsMutatingPath=true`) — 44 cases, POST required

| Route | Handler |
|---|---|
| `/city/taxes/set` | `HandleSetTax` |
| `/city/taxes/resource` | `HandleResourceTax` |
| `/city/policies/set` | `HandleSetPolicy` |
| `/city/service-budgets/set` | `HandleSetServiceBudget` |
| `/build/place` | `PlaceBuilding` |
| `/build/road` | `BuildRoad` |
| `/build/upgrade` | `HandleUpgradeRoad` |
| `/build/junction` | `SetJunctionControl` |
| `/build/toggle` | `ToggleBuilding` |
| `/build/zone` | `ZoneArea` |
| `/build/demolish` | `Demolish` |
| `/city/loan/set` | `SetLoan` |
| `/city/fees/set` | `SetFee` |
| `/camera/set` | `SetCamera` |
| `/build/terrain/flatten` | `HandleTerrainFlatten` — **no undo entry** |
| `/sim/control` | `SimControl` |
| `/sim/run` | `SimRun` |
| `/ui/popups/dismiss` | `DismissPopups` |
| `/ui/popups/set` | `SetPopups` |
| `/game/save` | `SaveGame` |
| `/game/new` | `NewGame` |
| `/game/load` | `LoadGameSave` — replaces current city state |
| `/build/district` | `CreateDistrict` |
| `/district/policies/set` | `SetDistrictPolicy` |
| `/transit/stops/place` | `PlaceTransitStop` |
| `/transit/lines/create` | `CreateTransitLine` |
| `/transit/lines/delete` | `DeleteTransitLine` |
| `/city/tiles/buy` | `BuyMapTiles` |
| `/rail/node/move` | `RailMoveNode` — **dryRun default true; apply needs dryRun=false&confirm=true** |
| `/rail/node/move/undo` | `RailMoveNodeUndo` — **dryRun default true; real undo needs dryRun=false&confirm=true** |
| `/build/road/replace` | `ReplaceRoad` |
| `/build/net/replace` | `ReplaceNet` |
| `/build/road/connect` | `ConnectRoad` — POST required even for `dryRun=true` preview (gate is `/build/*`) |
| `/build/place/shoreline` | `PlaceShoreline` |
| `/build/place/roadside` | `PlaceRoadside` |
| `/transit/lines/policies/set` | `SetLinePolicy` |
| `/transit/lines/vehicles/set` | `SetLineVehicles` |
| `/transit/routes/create` | `CreateRoute` |
| `/build/specialized-area` | `PlaceSpecializedArea` |
| `/build/grid` | `BuildGrid` |
| `/build/grid/cancel` | `GridCancel` |
| `/build/district/reshape` | `ReshapeDistrict` |
| `/build/district/rename` | `RenameDistrict` |
| `/build/district/delete` | `DeleteDistrict` |

> Most legacy write routes are outside this release's new live evidence and were not all exercised live. Helpers' write paths are verified offline only. Before any write: save a backup, read the handler/PLAYBOOK contract, prefer a dry-run if offered, do not auto-replay uncertain outcomes, and verify by read-back.

## Common error codes (new routes)

| Code | Meaning / route |
|---|---|
| `400 BAD_REQUEST`, `400 NON_FINITE_VALUE` | Malformed/missing parameters or non-finite numeric inputs (`/rail/node/move*`, `/power/line/precheck` uses `BAD_REQUEST` for non-finite too) |
| `400 CONFIRM_REQUIRED` | `dryRun=false` without `confirm=true` for rail move/undo; nothing written; returned before journal lookup/writes |
| `404 JOURNAL_NOT_FOUND` | Undo target missing or journal cleared after reload/city change/bridge restart |
| `405 METHOD_NOT_ALLOWED` | Handler requires a different HTTP method (e.g. GET on `/rail/node/move`, GET on `/power/line/precheck`, POST on `/mods/contracts`) |
| `409 UNDO_STALE` | Current node/edge/geometry/elevation/aggregate state differs from recorded post-apply snapshot; real undo refused with reasons; use backup save |
| `409 NODE_VERSION_MISMATCH` | Explicit node reference uses a stale entity version; re-fetch graph |
| `422 UNSUPPORTED_PREFAB`, `422 ENDPOINT_LAYER_INCOMPATIBLE`, `422 ENDPOINT_ELEVATION_OUT_OF_RANGE`, `422 SAME_ENDPOINT`, `422 LENGTH_TOO_SHORT`, `422 LENGTH_TOO_LONG`, `422 ENDPOINT_NOT_FINITE` | Power precheck deterministic input/geometry errors |
| `MOD_VERSION_UNSUPPORTED`, `MOD_CAPABILITY_UNVERIFIED`, `MOD_ASSEMBLY_CONTRACT_MISMATCH`, `MOD_SHA256_MISMATCH`, `MOD_DEPENDENCY_MISMATCH`, `MOD_GAME_VERSION_UNSUPPORTED`, `MOD_FINGERPRINT_MISMATCH`, `ADAPTER_DISABLED`, `MOD_NOT_LOADED`, `MANIFEST_INVALID` | Contract diagnostic codes/status reasons (not enforced). See [docs/MOD-ADAPTER-CONTRACTS.md](MOD-ADAPTER-CONTRACTS.md) |
