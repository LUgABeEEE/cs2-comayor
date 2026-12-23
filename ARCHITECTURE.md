# Architecture

CS2 Co-Mayor is a local, human-in-the-loop operations toolkit for Cities: Skylines II.
It combines a source-forked C# in-game bridge with a read-first Python helper layer.
The design favors observable boundaries and rollback over unverifiable autonomy.

## 1. Runtime layers

```text
+--------------------------- local machine ---------------------------+
|  AI operator / human / Python helpers                               |
|             |  HTTP on loopback + optional local token            |
|             v                                                       |
|  CS2MCP.Bridge HTTP server (request validation, route/method gate)  |
|             |  queue -> main-thread BridgeSystem.OnUpdate          |
|             v                                                       |
|  Native tool adapters: roads, zoning, buildings, transit, terrain   |
|  Rail Surgeon ECS reads / guarded node move + undo                  |
|  Read-only census + power-line approximation precheck               |
|  Mod adapter contracts (phase-1 diagnostics, no write enforcement)  |
|             |                                                       |
|             v                                                       |
|  Cities: Skylines II / Unity ECS / licensed local game assemblies   |
+---------------------------------------------------------------------+
```

The bridge listens on loopback. Game-facing work is serialized onto the game's main
tool/update thread. The C# bridge is not compiled in hosted CI because the game's managed
DLLs are licensed and must remain local.

## 2. Capability tiers

### Native Core (self-developed, no third-party Mod dependency)

- Existing native game-tool operations exposed by the forked CS2MCP bridge.
- **Rail Surgeon read-only graph** (`/rail/graph`, `/rail/snap/candidates`): real ECS
  entities, curves, ConnectedEdge buffers and components. Coordinates alone never prove
  topological connectivity.
- **Census** (`/power/grid`, `/tram/census`, `/bus/census`, `/seaport/census`): real reads
  with separate derived/unverified fields clearly labelled.
- **Power-line precheck** (`/power/line/precheck`): read-only approximate geometry/rule
  reasoning. It never calls native build/Apply and always declares `nativeValidated=false`.

### Mod Adapter layer (optional, version-guarded design)

- TTE/Fiscal adapters already exist in the bridge; Rail Surgeon/census/precheck do not
  require them.
- `/mods/contracts` is **diagnostic only**. It compares an embedded versioned manifest with
  real assembly identity, disk hashes, dependencies, game version and required types.
- Real TTE 4.2.0 and Fiscal 1.3.3 currently evaluate as `unverified` because capability
  fingerprints are not collected/signed off. `enforcement.active=false`; this release does
  **not** block existing Mod routes.
- The future enforced gate requires a capability collector, signed/verified evidence,
  runtime provenance and write-path integration. None of those is claimed here.

### Python helpers / GUI fallback

- `helpers/` provides dry-run-by-default planning/execution utilities; write paths are
  accepted only with offline fake-bridge tests in this source release.
- Some workflows remain human-driven through Mod UIs. They are not silently emulated.

## 3. Guarded rail-node edit

`POST /rail/node/move` is intentionally narrow:

1. default `dryRun=true` returns a pure preview; real apply requires both
   `dryRun=false` and `confirm=true`;
2. only placed, non-Owner nodes of exactly Double Train Track / Twoway Train Track are
   eligible; degree > 2, excessive displacement, vertical movement beyond limit,
   topology inconsistency and endpoint/curve misalignment are rejected;
3. preview reports old/new Bezier control points, length estimates, endpoint deviation and
   expected NodeAlign pull; any unsafe drift blocks apply;
4. apply records an in-memory undo journal, updates connected curve endpoint/handle values
   consistently with node/geometry/elevation and marks entities for native rebuild;
5. journal entries are cleared on bridge create, game preload/loading complete and destroy;
   `undo` defaults to preview, real restore requires confirmation and stale checks reject
   external geometry/curve changes.

Verified live scope is one aligned degree-1 terminal moved about 5 cm and restored. It is
not a general curve CAD system, does not weld nodes, edit lanes/signals or replace Move It.

## 4. Repository layout

| Path | Purpose |
|---|---|
| `bridge/CS2MCP.Bridge/` | C# in-game HTTP bridge and game adapters (local build only) |
| `helpers/` | Python operator/helper package, CLI entry points and offline tests |
| `tools/check_release_hygiene.py` | release/docs/manifest/privacy hygiene check run by CI |
| `tools/camshot.mjs`, `tools/cdp.mjs`, `tools/launch_hidden.ps1` | optional local capture/launch utilities |
| `docs/API-REFERENCE.md` | complete route index and method/read-write semantics |
| `docs/MOD-ADAPTER-CONTRACTS.md` | versioned adapter diagnostics and non-enforcement boundary |
| `docs/evidence/` | redacted own verification reports and independent review summaries |
| `analysis/`, `evidence/` | earlier research/implementation records; no binaries or raw bundles |

## 5. Non-goals / trust boundaries

- No hosted game service, cloud account, automatic Mod installation or closed-mod binary
  redistribution.
- No claim of universal game-version support; only the documented 1.7.0f1 snapshot is tested.
- No claim that an approximate precheck is native game validation or permission to build.
- No claim that diagnostics are enforcement. Plans and target gates are labelled separately
  from what is active in this release.
