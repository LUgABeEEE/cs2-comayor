# CS2 Co-Mayor — Rail Surgeon & human-in-the-loop CS2 operations bridge

[![CI](https://github.com/LUgABeEEE/cs2-comayor/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/LUgABeEEE/cs2-comayor/actions/workflows/ci.yml)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-red.svg)](LICENSE)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Game 1.7.0f1](https://img.shields.io/badge/Cities%3A%20Skylines%20II-1.7.0f1-4B9CD3)

> **Beta channel:** [`v0.9.1-beta.1`](https://github.com/LUgABeEEE/cs2-comayor/releases/tag/v0.9.1-beta.1) is a **source-only prerelease** adding the repository-hygiene CI and contributor/security/support/architecture documentation on top of the reviewed `v0.9.0` runtime source. No bridge gameplay or write behavior was expanded in this beta. See [docs/BETA-TESTING.md](docs/BETA-TESTING.md); the latest stable source release remains [v0.9.0](https://github.com/LUgABeEEE/cs2-comayor/releases/tag/v0.9.0).

**CS2 Co-Mayor is a human-in-the-loop AI co-mayor toolkit for Cities: Skylines II: a locally built operations bridge (a source fork of CS2MCP), an optional Python helper suite, read-only city diagnostics, and the Rail Surgeon precision-rail workbench.**

> **What this release is — and what it is not.** This repository is a **public source release under MITNC-1.0** (a source-available, non-OSI license; see [License](#license--credits)). It is **not** an official CS2 product and has been end-to-end verified **only on Cities: Skylines II 1.7.0f1 (1452.d68f) [6384.36357] on Windows/Steam**. Read the verified-status table below before relying on any route. Plans, proposals and diagnostics are not implemented enforcement.

**Start here:** [CHANGELOG.md](CHANGELOG.md) (release notes) · [docs/API-REFERENCE.md](docs/API-REFERENCE.md) (read/write API) · [docs/MOD-ADAPTER-CONTRACTS.md](docs/MOD-ADAPTER-CONTRACTS.md) (Mod contract diagnostics) · [docs/evidence/README.md](docs/evidence/README.md) (verification reports) · [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](docs/OPEN-SOURCE-RELEASE-CHECKLIST.md) (release gate) · [docs/PLAYBOOK.md](docs/PLAYBOOK.md) (operator briefing)

---

## Release snapshot — 2026-12-23

The last independently reviewed snapshot is the **t26 final build**: `CS2MCP.dll` **`D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`** (1,859,072 B; PDB `0CD70E03…18A6`). The t22 reviewer bound its verdict to those bytes and the live game at PID 35232, paused at frame 10406234. t21 had one blocker (G1, a wrong Fiscal type name in the manifest); t25 fixed only that manifest, and t26 re-verified the fixed build. If you rebuild after committing, the assembly informational version and DLL hash may differ from this reviewed snapshot: re-run the checks before claiming the same hash.

> **Documentation privacy status (final, after independent t28 re-audit).** t27 redacted the remaining private identifiers found by t24 (SteamID64 account-directory metadata, private save names, private custom city names and personal paths) with stable placeholders. Independent t28 re-audit then passed the cleaned worktree. This public repository was created as a new single-root-commit snapshot from those audited files only: old private commits and the removed third-party excerpt are not reachable here and remain only in the separately archived private repository.

### Verified and usable now (on 1.7.0f1 only)

| Area | What is implemented and verified | Status / evidence |
|---|---|---|
| **Rail Surgeon — read-only graph** | `GET /rail/graph`: placed `Train Track` rail edges/nodes, real ECS `Bezier4x3` curves, `NodeGeometry`/`Elevation`/`Aggregated`/`Composition` and ECS connected components; optional component/node/edge filters, `includeLanes`, `limit`, `offset`. `GET /rail/snap/candidates`: cross-component node proximity hints (default max 10 m; geometric only — **not** a weld/merge). | Read-only, GET only; verified live in t9/t21/t26. Snapshot counts are save-dependent; the reviewed snapshot had 281 edges / 282 nodes / 1 component. |
| **Rail Surgeon — single-node move + undo** | `POST /rail/node/move` (dry-run preflight or confirmed single-node move) and `POST /rail/node/move/undo` (preview or real restore). Since t11: journal is cleared on bridge create, game preload, loading complete and destroy; undo defaults to preview; stale checks cover node/edge identity and values, `NodeGeometry` fields, `Elevation` values and incident-edge `Aggregated` presence/aggregate entity. | Live move/undo verified in t9/t14 (real undo restore J1 in t14); t11 hardening live-verified in t14. t19/t21/t26 were read-only regression checks — **t26 did not call undo**; t22 separately checked undo preview/confirm gates with read-only probes. **Experimental single-node geometry only** — see the strict limits below. |
| **Census (four domains)** | `GET /power/grid`, `GET /tram/census`, `GET /bus/census`, `GET /seaport/census`: read-only snapshots of network lines, stops/depots/lines and planning hints. | Read-only GET; verified t8/t9/t26. Unverified/static model parts are labelled (`confidence`/warnings); not native power flow or pathfinding. |
| **Power-line precheck (geometry)** | `POST /power/line/precheck`: read-only prefab/endpoint/Bezier/ground-cable elevation/span/slope/coarse-conflict precheck for four buildable power-line prefabs. F1 (free-end elevation not applied to the Bezier handles) was fixed in t18 and independently re-verified in t19/t21/t26. | Read-only, POST-only, **`nativeValidated=false` always**. Geometry/rule **approximation** only — not native `CheckOverlap`/`ValidateEdge` and not approval to build. |
| **Mod contract diagnostics** | `GET /mods/contracts`: read-only version/hash/dependency/type-contract diagnostics backed by an embedded, versioned `cs2mcp/mod-adapter-manifest-v1` manifest. TTE 4.2.0 and Fiscal Overhaul 1.3.3 are evaluated. | **Diagnostic only, not enforced.** Live result: `supported=0`, `unverified=2`, `incompatible=0`, `disabled=3`, `writesEnabled=[]`, `enforcement.active=false`; TTE/Fiscal are `unverified` because capability digests and sign-off are pending. This **does not block or gate** `/tte/*` or `/fiscal/*`. |
| **Pre-existing bridge & helpers** | Native in-game operations through the game's tool pipelines; native terrain flatten and building toggle; six read-only city diagnostics routes; Python helper suite with offline fake-bridge tests. | See [Existing capabilities](#existing-capabilities-and-helpers) and [docs/PLAYBOOK.md](docs/PLAYBOOK.md). Helper **write** paths are verified offline only, not on a live save. |

### Explicitly not verified, not enforced, or not implemented

- **No enforced Mod version lock.** `/mods/contracts` is a phase-1 diagnostic. `ready`/`gate`/`endpointGates` describe a target contract; `enforcement.active=false`, `readsEnforced=false`, `writesEnforced=false`. Existing TTE/Fiscal handlers keep their current behaviour. Do not read `unverified` as “safe to write”, or `gate.writes=blocked` as “writes are blocked today”.
- **No real power-line build via precheck.** No native validation pass (`ApplyMode.Clear/Temp`, `ValidationHelpers`, `CutCourse`) is run; no power line was built by the precheck work. `predictedErrorTypes` (`OverlapExisting`, `LongDistance`, `SteepSlope`) are heuristic hints, not native error enums.
- **No welding, merging, deleting, lane editing or aggregate editing** in Rail Surgeon. `undo` restores only from the current process's in-memory journal (capacity 8); after a save reload or city change the journal is empty by design — use a backup save.
- **No live validation of helper write paths** in this release; their acceptance is offline fake-bridge tests and rule models. TTE/Fiscal write routes are pre-existing optional adapters and are **not** part of this release's live acceptance; this release's live checks for them were read-only.
- **No general game-version support.** Only CS2 1.7.0f1 Windows/Steam is validated. Other builds, platforms, macOS/Linux game hosts, consoles and future patches are untested. The C# bridge is not compiled in hosted CI because it needs the licensed game's managed DLLs locally.
- **No bundled Mods, binaries, decompiled code, saves, logs or backups.** No third-party code is relicensed. TTE has no detected license grant; Fiscal Overhaul's license was not audited here; Auto Bus Lines is All Rights Reserved; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

## Architecture

```text
Human / operator
  │  approves risky plans, owns the clock, keeps backups/checkpoints
  ▼
AI agent / operator CLI
  ├─ docs/PLAYBOOK.md + docs/API-REFERENCE.md + helpers/ (Python 3.10+, stdlib only)
  │        localhost HTTP · 127.0.0.1:8642 · optional X-CS2MCP-Token
  ▼
CS2MCP bridge fork (C# mod in-game · bridge/CS2MCP.Bridge)
  ├─ Native operations: native tool pipelines + read-only ECS diagnostics
  ├─ Rail Surgeon: /rail/graph · /rail/snap/candidates · /rail/node/move[/undo]
  ├─ Planning diagnostics: /power/grid · /tram|census · /power/line/precheck
  └─ Optional ModHost adapters (TTE/Fiscal) + /mods/contracts diagnostic
  ▼
Cities: Skylines II 1.7.0f1 (Windows/Steam validated only)
```

There are three layers:

1. **In-game bridge** (`bridge/CS2MCP.Bridge/`) — a source fork of [CS2MCP](https://github.com/LancerComet/cities-skylines-2-mcp) (Apache-2.0; see [`bridge/LICENSE-CS2MCP`](bridge/LICENSE-CS2MCP)). It is built locally against your own game installation and is **not bundled as a binary** here. Original additions in this fork are offered under MITNC-1.0; upstream files remain Apache-2.0 (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
2. **Python helpers** (`helpers/`, pure standard library, Python 3.10+) — guarded bridge client, read-only reconnaissance, grid planner, resumable step queue, bounded simulation pushes, dry-run-by-default growth loops and a strictly read-only health check.
3. **Docs, evidence & release material** — API reference, Mod contract documentation, operating playbook, diagnostics specs, integration reports, independent verification reports and the release checklist/changelog.

---

## What is in the repository

| Path | Contents |
|---|---|
| `bridge/CS2MCP.Bridge/` | C# bridge fork: native in-game operations, terrain flatten, building on/off toggle, read-only diagnostics, **Rail Surgeon**, **four-domain census**, **power-line precheck**, guarded external-mod adapters and **Mod contract diagnostics** |
| `bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json` | Versioned adapter contract manifest (embedded read-only in the built DLL as `CS2MCP.mod-adapter-manifest-v1.json`) |
| `helpers/` | Python helper suite + offline fake-bridge tests ([`helpers/README.md`](helpers/README.md)) |
| `docs/API-REFERENCE.md` | Read/write API overview, method gates, dryRun/confirm/nativeValidated notes, full route index |
| `docs/MOD-ADAPTER-CONTRACTS.md` | Versioned Mod manifest schema, status semantics, current TTE/Fiscal diagnostics, phase-1 limits |
| `docs/evidence/` | Public copies of independent verification reports and the verification timeline |
| `docs/OPEN-SOURCE-RELEASE-CHECKLIST.md` | Final release record: reviewed hashes, t28 hygiene audit, license/NOTICE, evidence, clean-history publication steps and caveats |
| `CHANGELOG.md` | Initial release notes and evidence links |
| `docs/PLAYBOOK.md` | **Operator briefing:** hard rules, command cheat-sheets, flows, recovery checklists |
| `docs/BENCHMARK-UPGRADE.md` | Capability benchmark against upstream stacks + verified route table + helper design contract |
| `docs/DIAGNOSTICS-REQUIREMENTS.md`, `docs/DIAGNOSTICS-IMPLEMENTATION.md` | Six diagnostics requirement classes, schemas and endpoint implementation/limits |
| `docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`, `docs/V1-FOLLOWUP-IMPLEMENTATION.md` | Real-save evidence on extractor jobs, rail pathfinding, deathcare staffing and follow-up fields |
| `analysis/` | Integration reports for ModHost, Traffic Tool Essentials (TTE) and Fiscal Overhaul; smoke script; patch |
| `evidence/` | Earlier independent verification reports, raw outputs, rule-model checks and read-only baseline data |
| `tools/` | `launch_hidden.ps1`, `cdp.mjs` (Gameface CDP client), `camshot.mjs` (camera-pinned screenshots) |
| `ROADMAP.md` | What was done in earlier work and what remains open; see the 2026-12-23 release note at its top |

### Rail Surgeon: what the single-node move actually does

- **Scope:** exactly one existing rail `Node` in the current city, incident to placed rail edges of the allowed prefabs (`Double Train Track`, `Twoway Train Track`). Only pure rail nodes (rail degree ≤ 2) are eligible. No tram/subway tracks, no welding/merging/creating/deleting, no junction redesign and no aggregate editing.
- **Limits:** displacement ≤ **5 m**, vertical delta ≤ **0.5 m**; strict finite/alignment checks; incident edges are re-derived from the game's real ECS relations, not inferred from coordinates.
- **Write gate:** `POST /rail/node/move` defaults to **`dryRun=true`** (preview only, zero ECS writes). A real move requires **`dryRun=false` AND `confirm=true`**; missing confirm returns `400 CONFIRM_REQUIRED` before any write. On success it returns a `journalId`; there is no force option and no automatic retry.
- **Undo gate (t11):** `POST /rail/node/move/undo` also defaults to **`dryRun=true`** (preview). A real undo requires **`dryRun=false` AND `confirm=true`**. Preview does not mutate the journal.
- **Staleness (t11):** before real undo, the bridge compares the current city/node/edges/curves/`NodeGeometry`/`Elevation`/incident-edge `Aggregated` state with the recorded post-apply snapshot. Any mismatch returns `409 UNDO_STALE` with explicit reasons and zero writes; use a backup save if native/external edits changed geometry.
- **Journal lifecycle:** in-memory FIFO, capacity **8**, process-local. It is explicitly cleared on bridge create, game preload, loading complete and bridge destroy. It is **not** persisted; an old `journalId` after reload/city change returns `404 JOURNAL_NOT_FOUND`. There is no cross-save undo.
- **Evidence:** [t9 verification](docs/evidence/RAIL-SURGEON-T9-VERIFY.md), [t11 hardening](docs/evidence/RAIL-SURGEON-T11-HARDENING.md), [t14 verification](docs/evidence/RAIL-SURGEON-T14-POWER-HARDENING-VERIFY.md) (live undo/hardening), [t19 re-verification](docs/evidence/RAIL-SURGEON-T19-F1-REVERIFY.md), [release reviews](docs/evidence/INDEPENDENT-REVIEWS.md).

### Power-line precheck: what `nativeValidated=false` means

`POST /power/line/precheck` is a **read-only, POST-only** geometry/rule **approximation** for the four buildable power-line prefabs (`High-voltage Line`, `High-voltage Ground Cable`, `Low-voltage Line`, `Low-voltage Ground Cable`). It reads live prefabs, endpoints/terrain and placed lines/buildings, builds a candidate Bezier and reports spans, rise/slope and coarse conflict hints.

- It **never** calls native `CheckOverlap`/`ValidateEdge`/`ApplyMode.Clear/Temp`, never queues a tool, never writes ECS and never builds a line. `nativeValidated` is always `false`, `nativePrecheck.ran=false`, `nativeBuildWouldPass=null`; `mayAttemptActualBuild=true` is only a heuristic “no obvious blocker found”.
- The **F1** defect (free-end `e` raised `Position.y` but not the elevation used for `b.y/c.y` interpolation) was fixed in t18: free-end `Elevation=clamp(e,-30,60)` is now applied both to `Position.y` and to the Bezier handle interpolation, matching `ConnectRoad`; clamped/no-cx/e=0/explicit/snapped cases were re-verified in t19/t21/t26. Evidence: [t13 prototype](docs/evidence/RAIL-SURGEON-T13-POWER-PRECHECK.md), [t14 verification with F1 finding](docs/evidence/RAIL-SURGEON-T14-POWER-HARDENING-VERIFY.md), [t18 fix](docs/evidence/RAIL-SURGEON-T18-FIX-F1.md), [t19 re-verification](docs/evidence/RAIL-SURGEON-T19-F1-REVERIFY.md).
- Not modelled: native validation, exact CutCourse segmentation/elevation, tree/prop/water/zone/3D clearance, precise collisions and native error parity. The coarse conflict scan is planar only. `curveMode:"straight"` on a ground cable without `cx/cz` describes the input shape; the candidate is still terrain-adjusted by `AdjustPosition`. Do not use this route as an “it will build” oracle.
- Returns `200` with `readOnly:true`, `wrote:false`, `nativeValidated:false` for successful geometry evaluation; deterministic errors include `400 BAD_REQUEST`, `422 UNSUPPORTED_PREFAB` (markers/other networks), `404 NODE_NOT_FOUND`, `409 NODE_VERSION_MISMATCH`, `422 SAME_ENDPOINT`/`LENGTH_TOO_SHORT`/`LENGTH_TOO_LONG`. GET returns `405 METHOD_NOT_ALLOWED` (handler POST-only).

### Mod contract diagnostics: versioned, but not enforced

`GET /mods/contracts` is a read-only, GET-only diagnostic. The embedded manifest declares five adapters and a non-adapter registry; the current TTE 4.2.0 and Fiscal Overhaul 1.3.3 entries are checked against loaded assembly identity/version, on-disk SHA-256, dependency (TTE: `C2VM.CommonLibraries.LaneSystem` 0.0.17), exact game version and required type names. Both are currently **`unverified`** because capability fingerprints are not captured (`expectedDigest`/`actualDigest` null, no collector) and verification is pending — **not** because they are `supported`. `POST /mods/contracts` returns `405`.

- Machine details and the full schema/semantics are in [docs/MOD-ADAPTER-CONTRACTS.md](docs/MOD-ADAPTER-CONTRACTS.md). Current manifest: [bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json](bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json) (SHA-256 `B3703764…C310A7`).
- The G1 manifest bug (two Fiscal type names missing the `Logic.` namespace) was found by t21, fixed in t25 and independently re-tested in t26. Evidence: [t20 implementation](docs/evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md), [t21 verification (G1 finding)](docs/evidence/MOD-CONTRACTS-T21-VERIFY.md), [t25 fix](docs/evidence/RAIL-SURGEON-T25-FIX-G1.md), [t26 retest](docs/evidence/MOD-CONTRACTS-T26-G1-RETEST.md).
- **Phase-1 limits:** no enforcement, no blocking, no signing, no digest collector. Manifest override via `CS2MCP_MOD_MANIFEST_PATH` or `%LocalLow%/Mods/CS2MCP/mod-adapter-manifest-v1.json` is unsigned and intended for testing/operations only; its source and SHA are reported. TTE/Fiscal loaded `Assembly.Location` is empty in the live game, so SHA checks bind a unique on-disk candidate plus loaded identity/type metadata — not raw in-memory bytes. Do not treat this diagnostic as authorization or as an enforced version lock.

---

## Existing capabilities and helpers

The bridge fork also contains normal in-game operations through the game's tool pipelines: placement, roads/rail/pipes, zoning, demolition, grid build, junction modes, road replace/upgrade, districts, specialized areas, transit routes and more.

- **Native terrain flatten / building toggle** — `POST /build/terrain/flatten` (experimental Level brush; **no undo entry**) and `GET /build/toggle/state` + `POST /build/toggle` (vanilla Out of Service policy).
- **Read-only diagnostics (GET-only)** — six routes, with follow-up fields added earlier:
  - `GET /city/diagnostics/snapshot` — same-frame aggregate of overview/services/demand/labor/budget/notifications/zoning/production (+ optional traffic/transit/tiles)
  - `GET /city/utility-topology` — real ECS facilities/carriers; `mode=full&experimental=true` exposes an **unverified static connectivity model** (`confidence:"unverified-model"`), never green by default
  - `GET /city/service-diagnostics` — staffed-subset aggregation (workers/maxWorkers), configured capacity, measured runtime load, deathcare flags/hearses; old `capacity/load/coverageScore` remain `null` + `coverageFlags:false`
  - `GET /city/industry-diagnostics` — real city resource balances; `extractorDiagnostics` with area cells, `maxWorkersPerCell`, `fittingWorkers`, gate reasons, assessment and prediction-only fields
  - `GET /city/freight-diagnostics[?probe=1]` — static freight preflight; `probe=1` returns `railProbe` (`directed-lane-reachability-v1`, `graph-heuristic-not-native-pathfinder`, `nativePathfind:false`) with lane/stop blockers. It is **not** a native pathfinder and never creates routes
  - `GET /city/toggle-impact` — read-only target state + rollback plan; default `confidence:"insufficient"`, never executes the toggle
- **Guard rails** — loopback-only HTTP, Host/Origin checks, optional `X-CS2MCP-Token`, mutating paths require POST, policy hooks and rollback tokens for guarded operations. Unknown values stay `null` with reasons/coverage rather than being fabricated.
- **External-mod adapters (`ModHost`)** — optional source integration for Traffic Tool Essentials 4.2.0 and Fiscal Overhaul 1.3.3 (`/mods/status`, guarded `/tte/*`, `/fiscal/*` routes). These require matching external mods; they are **not** needed for the core helper suite or Rail Surgeon. See [`analysis/bridge/modhost-integration-report.md`](analysis/bridge/modhost-integration-report.md), [`analysis/tte/TTE-INTEGRATION-REPORT.md`](analysis/tte/TTE-INTEGRATION-REPORT.md) and [`analysis/fiscal/FiscalOverhaul-integration-report.md`](analysis/fiscal/FiscalOverhaul-integration-report.md) for historical design/safety notes. The new contracts diagnostic does not enforce gates on these routes.

### Python helpers

Stdlib-only, Python 3.10+. Every game-state change goes through the local bridge (`http://127.0.0.1:8642` by default); **nothing edits saves, memory or processes**. Shared exit codes: `0` OK, `2` usage, `3` preflight, `4` blocked, `5` reserve, `6` failed, `7` cancelled.

| Tool | Purpose | Writes to the game? |
|---|---|---|
| `helpers/cs2.py` | Flat client + read-only probe CLI (`ping` / `state`) | never |
| `helpers/mapscan.py` | One-shot read-only reconnaissance: ASCII map, `map.json`, `ascii.txt`, `raw/*.json` | never (zero POST) |
| `helpers/district.py` / `gridplan.py` | Offline 150 m grid planner → runsteps-compatible `steps.json` (+ opt-in zoning, `--validate`, `--skip-existing`) | never |
| `helpers/runsteps.py` | Resumable step queue: busy-wait, road splitting (≤150 m sub-segments), cash reserve, STOP/signals, partial-split resume, `grid.build`/`sim.run`/`save` actions | yes, per step (`--dry-run` preview) |
| `helpers/sim.py` | Bounded `POST /sim/run` push with polling, cash floor cancel (exit 5), popup/timeout/time limit | controls the clock for one bounded run |
| `helpers/grow.py` | Diagnostic-driven growth/health loop: gates (cash, budget, critical alerts, import fees), profile-resolved services, free-cell-only zoning, tiles, periodic checkpoints | **dry-run by default; only `--apply` writes** |
| `helpers/autopilot.py` | Single-process alternation of grow rounds, tile grids and build-queue chunks; `add` appends steps without touching `queue.pos` | **dry-run by default; only `--apply` writes** |
| `helpers/doctor.py` / `diagnose.py` | Strictly read-only live-save health check: 29 red/yellow/green/gray checks, `diagnose.json` (`cs2-helpers/diagnose-v1`), optional diagnostics probes, `--fail-on red\|yellow`, `--strict-paused` | **never** (GET only; no writer lock; never pauses or changes speed) |

**Live-testing status of helpers:** all helper **write** paths are verified only against fake bridges and rule models; no helper write path has been run against a live save. Read-only `doctor`/`mapscan` and the earlier diagnostics GET routes have been exercised live. See [`evidence/`](evidence/) and [`ROADMAP.md`](ROADMAP.md) for exact historical records and remaining unknowns.

---

## Install, build, and quick start

### Requirements

- Windows 10/11 with Cities: Skylines II (only **1.7.0f1 Windows/Steam** is validated).
- PowerShell or any shell; Python **3.10+** for helpers (standard library only).
- .NET SDK **8+** to build the bridge, plus a licensed local game installation (its managed DLLs are referenced locally and never redistributed).
- Optional: Traffic Tool Essentials 4.2.0 / Fiscal Overhaul 1.3.3 for the separately guarded ModHost routes; neither is needed for Rail Surgeon, census, power precheck, or Mod contract diagnostics.

### Get the source and run offline checks

```powershell
git clone https://github.com/LUgABeEEE/cs2-comayor.git
cd cs2-comayor

# Offline helper tests — no game, no bridge, no network beyond loopback fake bridges
$env:PYTHONDONTWRITEBYTECODE = "1"
python -m unittest discover -s helpers\tests -v
```

### Build the bridge locally (never against a game you have not backed up)

```powershell
# -p:SkipDeploy=true builds into bridge\CS2MCP.Bridge\bin\<config>\ without touching the installed Mod.
# If the game is not found automatically, point GamePath at your own install:
dotnet build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true -p:GamePath="X:\path\to\Cities Skylines II" --nologo --no-incremental
```

- Without `-p:SkipDeploy=true`, the project's `DeployToLocalMods` target copies `CS2MCP.dll` (+ PDB) into `%LOCALAPPDATA%Low\Colossal Order\Cities Skylines II\Mods\CS2MCP`. **Do not do that while the game is running or without explicit approval and a rollback copy.**
- Building does **not** require any Mod binary; all game references are local licensed assemblies. The repository never ships the built DLL/PDB.
- Suggested game-path selection order is in the csproj: `-p:GamePath=...`, then `CS2_PATH`, then `CSII_INSTALLATIONPATH`, then common Steam locations.
- Installing a locally built DLL is manual: back up the existing installed DLL/PDB + a save checkpoint, close the game normally, copy the new files, restart, load a backup save, then verify read-only endpoints before any write. See [docs/PLAYBOOK.md](docs/PLAYBOOK.md).

### Quick start against a running bridge

The bridge listens on **`http://127.0.0.1:8642`** by default. Read-only checks (safe on any loaded save; everything below except clearly marked write routes is GET/read-only):

```powershell
# Basic health / state
Invoke-RestMethod http://127.0.0.1:8642/ping
Invoke-RestMethod http://127.0.0.1:8642/state

# Rail Surgeon read-only snapshot and proximity hints
Invoke-RestMethod "http://127.0.0.1:8642/rail/graph"
Invoke-RestMethod "http://127.0.0.1:8642/rail/snap/candidates?maxDistance=10&limit=20"

# Four-domain read-only census
Invoke-RestMethod "http://127.0.0.1:8642/power/grid?topology=summary"
Invoke-RestMethod "http://127.0.0.1:8642/tram/census"
Invoke-RestMethod "http://127.0.0.1:8642/bus/census"
Invoke-RestMethod "http://127.0.0.1:8642/seaport/census"

# Read-only Mod contract diagnostics (not enforcement)
Invoke-RestMethod "http://127.0.0.1:8642/mods/contracts"
```

Power-line precheck is read-only but **POST-only**; this example performs no build and no ECS write:

```powershell
$body = @{
  prefab = "High-voltage Ground Cable"
  x1 = -3000; z1 = -1300; x2 = -2800; z2 = -1200
  e1 = -20; e2 = -20; cx = -2950; cz = -1150; snap = 8
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8642/power/line/precheck" -ContentType "application/json" -Body $body
```

The coordinates above are illustrative world coordinates; use real coordinates from your own `/rail/graph`, `/power/grid`, or prefab/query data. The response has `nativeValidated:false`; see [Power-line precheck](#power-line-precheck-what-nativevalidatedfalse-means).

Preview a rail node move (still **no write**; `dryRun` defaults to true), then only after reading [docs/API-REFERENCE.md](docs/API-REFERENCE.md), taking a backup and obtaining explicit approval, use `dryRun=false` **and** `confirm=true` for an apply. `POST /rail/node/move/undo` is likewise preview by default.

```powershell
# Preview only: no ECS write; read node/edge ids from GET /rail/graph first
$preview = @{ node = "12345:1"; dx = 0.05; dy = 0.0; dz = 0.0 } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8642/rail/node/move" -ContentType "application/json" -Body $preview
```

> The exact `node`/`edge` ids and allowed request fields are schema-specific; always inspect a fresh `/rail/graph`, follow the error codes, and never replay an uncertain write. `docs/API-REFERENCE.md` documents the verified contract and limits.

### Configuration

| Variable / setting | Purpose |
|---|---|
| `CS2MCP_PORT` | Optional bridge port; default `8642`; loopback listener only |
| `CS2MCP_TOKEN` | Optional shared token for the bridge; when set, non-`/ping` requests carry `X-CS2MCP-Token`. Never commit a token; responses/status indicate only whether it is configured. If unset, the loopback listener is reachable by local processes (warned in logs/status). |
| `CS2MCP_MOD_MANIFEST_PATH` | Optional **read-only test/operations override** for the contract manifest path; unsigned; the reported response shows `manifest.source` and SHA. Embedded manifest is the default. |
| `CS2_PATH` / `-p:GamePath=...` | Local CS2 install used to resolve managed DLLs at build time |
| `CS2_BRIDGE_URL` / `--bridge-url` | Helper bridge URL; only `http://127.0.0.1:<port>` or `http://localhost:<port>` accepted |
| `CS2_HELPER_WORKDIR` / `--workdir` | Helper work directory for plans/status/logs; keep outside the repository or in ignored local scratch |
| `PYTHONDONTWRITEBYTECODE=1` | Avoid `__pycache__` during CI/docs runs |

---

## Safety and permission model

- **Loopback only.** The bridge binds `127.0.0.1`; `Host` must be `127.0.0.1:<port>` or `localhost:<port>`, and any request with an `Origin` header is rejected. This is a local tool, not an internet service. Do not expose the port or reverse-proxy it.
- **Optional shared token.** If `CS2MCP_TOKEN` is set for the game process, use the same env var in the helper/bridge client (`X-CS2MCP-Token`). `CS2MCP_TOKEN` is never written to logs, status or command lines by the helpers. When unset, any local process can reach the loopback API: set a token on shared machines and treat local access as trusted.
- **Method gates.** State-changing paths require `POST`; read-only paths are GET-only or explicitly documented POST-only prechecks. `/mods/contracts` is GET-only. `/power/line/precheck` is POST-only but non-mutating. `/rail/node/move*` requires POST. `HttpBridgeServer.IsMutatingPath` is the authoritative gate; some routes also reject wrong methods inside the handler.
- **Default-preview gates on Rail Surgeon.** `dryRun=true` is the default for both move and undo; real apply/undo requires `dryRun=false` **and** `confirm=true`; missing confirm returns `400 CONFIRM_REQUIRED` before journal lookup or writes. No write is performed on previews; no real write is automatically retried.
- **Backups first.** Any write — especially a rail node move, save load, terrain flatten, demolition or toggle — requires a save checkpoint/backup and explicit operator approval. Prefer pausing the simulation and verifying with read-only probes before and after. `POST /game/load` is itself a write route: it can replace the current city state.
- **Journal is not a backup.** The rail undo journal is process-local memory (capacity 8) and is cleared at game preload, load completion, bridge create and destroy. Undo cannot span saves/cities; stale detection can also refuse undo after native/external changes. If state is uncertain, stop and restore the backup save.
- **No save editing or memory patching.** Bridge operations use normal in-game tool pipelines; helpers never edit saves or processes. Third-party Mods are not bundled or patched.
- **Mod contract phase-1 boundary.** `/mods/contracts` reports diagnostics only; `enforcement.active=false`; `writesEnabled=[]`; `supported=0`; TTE/Fiscal are `unverified`. Do not build automation that treats `gate`/`ready` as active enforcement or `unverified` as safe write authorization. Future enforcement requires signed manifests, digest collection/sign-off and explicit handler gating — not present here.
- **Secrets & release hygiene.** Never commit `.env`, tokens, local save files (`.cok`/`.cok.cid`), Mod DLLs/PDBs, build outputs, backups, decompiled scratch or large raw logs; `.gitignore` covers these local artifacts. The release checklist records the hygiene audit.

---

## Known limitations and compatibility

- **Game/version:** CS2 **1.7.0f1 (1452.d68f) [6384.36357]**, Windows/Steam is the only validated environment. Other game versions/platforms are unsupported and untested. Game updates can break ECS layouts, prefab names, Mod internals or reflection contracts.
- **Bridge build:** .NET Framework 4.7.2 target (`net472`, C# 9), local reference to game managed DLLs. Hosted CI only compiles/tests Python helpers and checks docs; it cannot compile the C# bridge without the licensed game assemblies. Local build evidence: 0 warnings / 0 errors on .NET SDK 8.0.428 for the reviewed snapshot.
- **Rail Surgeon scope:** single existing pure-rail node, allowed prefab names, ≤ 5 m, vertical delta ≤ 0.5 m, degree ≤ 2, strict preflight, no weld/merge/delete/lane/aggregate edits. The node/edge identifiers are reload-volatile (`index:version` from a fresh `/rail/graph`); do not reuse stale ids. `undo` only covers the latest/named applied entry in the current process's journal.
- **Power-line precheck:** geometry/rule **approximation**, not native validation; `nativeValidated=false`; no actual build is performed by tests or the route. It does not model all native errors, terrain/water/finance/signals, 3D clearance, trees/props/water/zones or exact `CutCourse` output. F1 fixed; other numeric edges remain approximate and bounded by tested cases (31 cases + regressions, not exhaustive).
- **Census:** read-only snapshots with domain warnings/confidence labels. `/power/grid` "islands/buildings/sourceAdjacentNodes" come from an unverified static `UtilityLane`/frontage-road model, not native power flow; `includeLanes`/pagination/filters have domain limits. Tram/bus/seaport planning candidates are heuristics, not native pathfinding or a guarantee of buildability.
- **Mod contracts:** phase-1 diagnostic only; `enforcement.active=false`; no signed manifest, no digest collector, no `supported` adapter; TTE/Fiscal `unverified`; `Assembly.Location` empty in live game so disk hash + loaded metadata is not a raw memory-byte binding; overrides unsigned. Existing TTE/Fiscal write routes are optional pre-existing adapters and were not part of this release's live write acceptance.
- **Helpers:** write paths are offline-only verified; run with `--dry-run` and human supervision. `doctor` is strictly read-only.
- **Licensing:** repository original work is MITNC-1.0 (source-available, not OSI-approved; excludes Anthropic as defined in [LICENSE](LICENSE)); CS2MCP fork portions remain Apache-2.0. TTE/Fiscal/Auto Bus Lines and other third-party Mods are not bundled or relicensed; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

---

## API overview

The full read/write route index, method gates and parameter notes live in [docs/API-REFERENCE.md](docs/API-REFERENCE.md). In brief:

- **Read-only new routes:** `GET /rail/graph`, `GET /rail/snap/candidates`, `GET /power/grid`, `GET /tram/census`, `GET /bus/census`, `GET /seaport/census`, `GET /mods/contracts`; and `POST /power/line/precheck` (non-mutating geometry check, POST-only, `nativeValidated=false`).
- **Write routes added for Rail Surgeon:** `POST /rail/node/move` and `POST /rail/node/move/undo` — **default dry-run**, real write requires `dryRun=false&confirm=true`, and errors include `CONFIRM_REQUIRED`, `JOURNAL_NOT_FOUND`, `UNDO_STALE`.
- **Existing reads/writes:** read families (`/state`, `/city/*`, `/prefabs`, `/entity/inspect`, `/transit/*` listings, `/mods/status`, six `/city/*diagnostics*` routes) and guarded writes (`/build/*`, `/city/*/set`, `/sim/*`, `/game/*`, `/transit/*/create|delete|place|set`, etc.) are documented in the API reference and [docs/PLAYBOOK.md](docs/PLAYBOOK.md). Do not assume a route's `dryRun` default from the path alone; check its handler documentation.

---

## Versioned Mod adapter contract — documentation index

| Resource | Role |
|---|---|
| [bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json](bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json) | Manifest (`cs2mcp/mod-adapter-manifest-v1`, 11,009 B, SHA-256 `B3703764…C310A7`): 5 adapters (TTE/Fiscal enabled; Road Builder/Advanced Line Tool/Tree Controller disabled) + 6 non-adapter registry entries; identity policy exact/no-force; fingerprint digests pending |
| [docs/MOD-ADAPTER-CONTRACTS.md](docs/MOD-ADAPTER-CONTRACTS.md) | Versioned contract documentation: `GET /mods/contracts` schema, status semantics (`supported/unverified/incompatible/disabled`), checks, limits, update/re-certification procedure |
| [docs/evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md](docs/evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md) | Implementation and read-only audit |
| [docs/evidence/MOD-CONTRACTS-T21-VERIFY.md](docs/evidence/MOD-CONTRACTS-T21-VERIFY.md) | Independent verification with G1 finding (historical fail) |
| [docs/evidence/RAIL-SURGEON-T25-FIX-G1.md](docs/evidence/RAIL-SURGEON-T25-FIX-G1.md) | Manifest-only G1 fix and real-metadata check |
| [docs/evidence/MOD-CONTRACTS-T26-G1-RETEST.md](docs/evidence/MOD-CONTRACTS-T26-G1-RETEST.md) | Final independent re-test: TTE/Fiscal `unverified`; `supported=0`; `enforcement.active=false` |
| [docs/evidence/INDEPENDENT-REVIEWS.md](docs/evidence/INDEPENDENT-REVIEWS.md) | Reviewer summaries for t15 (hardening/power precheck) and t22 (Mod contracts + final byte binding) |

The manifest is embedded read-only in the built bridge DLL (`CS2MCP.mod-adapter-manifest-v1.json`). Updating a tested Mod version is a reviewed change: capture contract/fingerprint evidence independently, update the manifest, rebuild/verify the embedded SHA, run contract fixtures and live read-only checks, and only then update support claims. Do not edit third-party Mod binaries to make a check pass.

---

## Documentation, evidence & release index

- [CONTRIBUTING.md](CONTRIBUTING.md) — development setup, safety/provenance rules, tests and PR expectations
- [SECURITY.md](SECURITY.md) — private vulnerability reporting, in/out-of-scope and safe-research rules
- [SUPPORT.md](SUPPORT.md) — where to look first and what redacted information to include
- [ARCHITECTURE.md](ARCHITECTURE.md) — runtime layers, capability tiers, guarded rail-node edit and trust boundaries
- [docs/BETA-TESTING.md](docs/BETA-TESTING.md) — beta-channel scope and safe test recipe
- [CHANGELOG.md](CHANGELOG.md) — stable and beta release notes with evidence links
- [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](docs/OPEN-SOURCE-RELEASE-CHECKLIST.md) — final release record: verified hashes, t28 hygiene/license audit, clean-history publication and rebuild caveats
- [docs/API-REFERENCE.md](docs/API-REFERENCE.md) — API by read/write, dryRun/confirm and nativeValidated notes
- [docs/MOD-ADAPTER-CONTRACTS.md](docs/MOD-ADAPTER-CONTRACTS.md) — versioned Mod contract documentation
- [docs/evidence/README.md](docs/evidence/README.md) — evidence timeline and per-report status (t8 → t26) with reviewer verdicts
- [docs/PLAYBOOK.md](docs/PLAYBOOK.md) — operating rules, commands, opening flow, diagnostics, doctor, recovery checklists (historical operator briefing; release snapshot sections take precedence for new Rail Surgeon/contract routes)
- [helpers/README.md](helpers/README.md) — every helper option, exit code and known limitation
- [docs/BENCHMARK-UPGRADE.md](docs/BENCHMARK-UPGRADE.md) — upstream comparison, licensing facts, route table, helper contract
- [docs/DIAGNOSTICS-REQUIREMENTS.md](docs/DIAGNOSTICS-REQUIREMENTS.md) / [docs/DIAGNOSTICS-IMPLEMENTATION.md](docs/DIAGNOSTICS-IMPLEMENTATION.md) — diagnostics design and endpoints
- [docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md](docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md) / [docs/V1-FOLLOWUP-IMPLEMENTATION.md](docs/V1-FOLLOWUP-IMPLEMENTATION.md) — extractor/rail/deathcare findings and follow-up implementation
- [analysis/bridge/modhost-integration-report.md](analysis/bridge/modhost-integration-report.md), [analysis/tte/TTE-INTEGRATION-REPORT.md](analysis/tte/TTE-INTEGRATION-REPORT.md), [analysis/fiscal/FiscalOverhaul-integration-report.md](analysis/fiscal/FiscalOverhaul-integration-report.md) — historical external-mod integration notes
- [ROADMAP.md](ROADMAP.md) — historical work log and open questions; top release note supersedes old “next” bullets
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) — third-party components, references and licenses
- [bridge/LICENSE-CS2MCP](bridge/LICENSE-CS2MCP) — upstream CS2MCP Apache-2.0 license text

---

## Continuous integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on pushes/PRs to `main`, on version tags `v*`, and by manual dispatch:

- **repository-hygiene** on `ubuntu-latest`: runs [`tools/check_release_hygiene.py`](tools/check_release_hygiene.py), a local-runnable stdlib check for the MITNC-1.0 root license markers, required docs, complete local Markdown links, reviewed Mod-adapter manifest shape/exact tested versions/SHA-256 format, and tracked-file hygiene (no binary/archive/log suffixes, no oversized files, no selected high-confidence secrets or private account identifiers). On `v*` tags it also verifies a matching `## [x.y.z...]` heading in CHANGELOG.
- **python-helpers** on `windows-latest`: Python 3.10 and 3.13; byte-compiles `helpers/` and the hygiene checker; runs the full offline fake-bridge suite (`python -m unittest discover -s helpers/tests -v`, 191 tests — no game and no network beyond loopback fake bridges).

The C# bridge is **not** compiled in hosted CI because it needs the game's managed DLLs (`Game.dll` etc.) from a licensed local game installation. Build it locally with the command above; PRs touching `bridge/` should include a local `SkipDeploy=true` build result (0 warnings / 0 errors) and read-only smoke evidence. Dependabot keeps GitHub Actions versions current ([`.github/dependabot.yml`](.github/dependabot.yml)).

---

## License & credits

**Original code and documentation in this repository** are licensed under the **MIT + NO CLAUDE License (MITNC-1.0)** — see [`LICENSE`](LICENSE). It grants MIT-style rights to everyone except Anthropic, PBC and its affiliates as defined in the license. It is a **source-available** license (GitHub shows it as Other/custom); because it targets a specific organization it is not OSI-approved open source or FSF Free Software. The license text is based on [`the-shop/mitnc`](https://github.com/the-shop/mitnc); copyright © 2026 lugabe (GitHub: [LUgABeEEE](https://github.com/LUgABeEEE)).

**Third-party components keep their own licenses and are not relicensed:**

- [`bridge/CS2MCP.Bridge/`](bridge/CS2MCP.Bridge/) is a modified source fork of [CS2MCP](https://github.com/LancerComet/cities-skylines-2-mcp) by LancerComet, licensed **Apache-2.0** — see [`bridge/LICENSE-CS2MCP`](bridge/LICENSE-CS2MCP). Only original additions in this repository are offered under MITNC-1.0; upstream/derived fork files remain Apache-2.0.
- The Gameface CDP probing pattern is modelled after public notes/scripts of [AIRI Mayor](https://github.com/proj-airi/airimayor) (Apache-2.0); no code is copied.
- Design reference only (no code copied): [Zedas030/cs2-agent-helpers](https://github.com/Zedas030/cs2-agent-helpers) (MIT) and [FTPAiYT/cities2-agent-bridge-ndc](https://github.com/FTPAiYT/cities2-agent-bridge-ndc) (no license; old game build).
- **Traffic Tool Essentials** and **Fiscal Overhaul** are third-party Mods by their respective authors; **Auto Bus Lines** is All Rights Reserved; other surveyed Mods are not redistributed. This repository contains only optional adapter source, the versioned contract manifest, and our own study/integration reports — **no Mod binaries, decompiled scratch source or copied third-party code**. TTE had no detected license grant at review time; Fiscal Overhaul's license was not audited here. Do not copy or redistribute those Mods from this repository.
- Cities: Skylines II is a trademark of its respective owners. This project is not affiliated with Colossal Order or Paradox Interactive.

See [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) for details.
