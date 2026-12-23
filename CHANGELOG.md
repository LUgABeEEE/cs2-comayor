# Changelog

All notable changes to this project are documented here. Dates are in Asia/Shanghai local time. This is the first public source release; earlier work happened in a private working tree and is summarized under “Pre-existing in this release”.

## [0.9.1-beta.1] — 2026-12-23 — CI, contributor docs & release hygiene (prerelease)

**Release type:** GitHub prerelease, source-only. The bridge/runtime source and reviewed t26 build snapshot are unchanged from `v0.9.0`; this beta packages stronger repository CI and contributor/security/support/architecture documentation. It does not claim any new live-tested game operation.

### Added

- [`tools/check_release_hygiene.py`](tools/check_release_hygiene.py): a standard-library, locally runnable release check for:
  - the root **MITNC-1.0** markers (`MIT + NO CLAUDE License`, SPDX `LicenseRef-MITNC-1.0`) and required docs;
  - the embedded `cs2mcp/mod-adapter-manifest-v1` structure, exact adapter set, pinned tested Mod versions and SHA-256/format guards;
  - local links across every tracked Markdown file;
  - tracked-file hygiene: forbidden binary/archive/log suffixes, oversized/empty files and selected high-confidence secrets/private-account patterns.
- CI workflow now also triggers on `v*` tags; the hygiene job runs the script and verifies that a tagged release has a matching `CHANGELOG.md` version heading.
- Contributor on-ramp documents: [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), [SUPPORT.md](SUPPORT.md), [ARCHITECTURE.md](ARCHITECTURE.md) and [docs/BETA-TESTING.md](docs/BETA-TESTING.md).
- README beta-channel banner, updated documentation index and accurate CI job description.

### Changed

- Helper byte-compilation in CI also checks the hygiene tool; Windows Python 3.10/3.13 offline helper matrix remains in place.
- Required-doc and Markdown-link checks moved from an inline workflow script into a reusable local tool; coverage now includes all tracked Markdown files and contributor docs.
- The final `v0.9.0` release record is preserved; this pre-release is published as a GitHub **prerelease**, not as the latest stable release.

### Not changed / explicitly not included

- No changes to `bridge/` or `helpers/` runtime logic, no new routes, no new live write verification.
- `/mods/contracts` remains diagnostic-only (`enforcement.active=false`, real TTE/Fiscal `unverified`, `supported=0`); `/power/line/precheck` remains approximate (`nativeValidated=false`).
- No DLL/PDB/game assets, saves, third-party Mods or raw logs are attached; old private history is not part of this repository.

## [0.9.0] — 2026-12-23 — Rail Surgeon & Mod Contracts (initial public source release)

**Release label:** `v0.9.0` (the bridge `/ping` version is `0.9.0`; assembly informational version in the reviewed build is `0.4.0+a14c8be…`). **Final reviewed build:** `CS2MCP.dll` `D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D` (1,859,072 B) / `CS2MCP.pdb` `0CD70E03…18A6`, game `1.7.0f1 (1452.d68f) [6384.36357]` Windows/Steam. The reviewed bytes are a historical build snapshot; this source-only release was published from a fresh single-root-commit history as recorded in [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](docs/OPEN-SOURCE-RELEASE-CHECKLIST.md). Rebuild hashes and reproduction caveats are recorded there.

### Added

- **Rail Surgeon read-only graph diagnostics**
  - `GET /rail/graph` — placed `Train Track` rail edges/nodes, real ECS `Bezier4x3` curves, NodeGeometry/Elevation/Aggregated/Composition data, ECS connected components, optional component/node/edge filters, lane inclusion, pagination. Verified live; read-only.
  - `GET /rail/snap/candidates` — cross-component node proximity hints (≤ 50 m range, default 10 m; geometric only, **not** a weld/merge). Evidence: [t9 verification](docs/evidence/RAIL-SURGEON-T9-VERIFY.md), [t8 census](docs/evidence/RAIL-SURGEON-T8-CENSUS.md).
- **Rail Surgeon guarded single-node move and undo**
  - `POST /rail/node/move` — dry-run preflight/apply for exactly one existing pure-rail node (allowed train-track prefabs only; ≤ 5 m displacement, vertical delta ≤ 0.5 m). `dryRun` defaults to **true**; real apply requires **`dryRun=false` + `confirm=true`**. No weld/merge/delete/lane/aggregate edits.
  - `POST /rail/node/move/undo` — real undo requires **`dryRun=false` + `confirm=true`**; preview by default. Restores from an in-memory FIFO journal (capacity 8), then native rebuild needs ≥3 simulation frames and read-back verification.
  - Evidence: [t9 verification](docs/evidence/RAIL-SURGEON-T9-VERIFY.md), [t14 live hardening verification](docs/evidence/RAIL-SURGEON-T14-POWER-HARDENING-VERIFY.md), [review summaries](docs/evidence/INDEPENDENT-REVIEWS.md).
- **Read-only four-domain census**: `GET /power/grid`, `GET /tram/census`, `GET /bus/census`, `GET /seaport/census` — network/line/stop/depot snapshots with explicit warnings and heuristic/unverified model labels. Not native power flow or pathfinding. Evidence: [t8 census](docs/evidence/RAIL-SURGEON-T8-CENSUS.md), [t26 regression](docs/evidence/MOD-CONTRACTS-T26-G1-RETEST.md).
- **Read-only power-line geometry precheck**: `POST /power/line/precheck` for the four buildable power-line prefabs — prefab/endpoint/Bezier/ground-cable elevation/span/slope/coarse-conflict hints. **POST-only, zero-write, `nativeValidated=false` always**, labelled approximations; never builds a line. Evidence: [t13 prototype](docs/evidence/RAIL-SURGEON-T13-POWER-PRECHECK.md), [t14 verification](docs/evidence/RAIL-SURGEON-T14-POWER-HARDENING-VERIFY.md), [t18 F1 fix](docs/evidence/RAIL-SURGEON-T18-FIX-F1.md), [t19 F1 re-verification](docs/evidence/RAIL-SURGEON-T19-F1-REVERIFY.md).
- **Read-only Mod adapter contract diagnostic**: `GET /mods/contracts` backed by embedded versioned manifest `bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json` (`cs2mcp/mod-adapter-manifest-v1`, SHA-256 `B3703764…C310A7`). Returns per-adapter status/checks/evidence for TTE 4.2.0, Fiscal Overhaul 1.3.3, three disabled adapters and a six-entry non-adapter registry. **Diagnostic only:** `supported=0`, `unverified=2`, `writesEnabled=[]`, `enforcement.active=false`. Evidence: [t20 implementation](docs/evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md), [t21 verification / G1](docs/evidence/MOD-CONTRACTS-T21-VERIFY.md), [t25 fix](docs/evidence/RAIL-SURGEON-T25-FIX-G1.md), [t26 retest](docs/evidence/MOD-CONTRACTS-T26-G1-RETEST.md), [t22 review](docs/evidence/INDEPENDENT-REVIEWS.md).
- **Documentation & release pack**
  - New [README.md](README.md) first-screen positioning, verified/unverified boundaries, install/build/quick start, configuration, security model, compatibility and license.
  - New [docs/API-REFERENCE.md](docs/API-REFERENCE.md): read-only vs write routes, `dryRun`/`confirm`/`nativeValidated` notes, complete 110-case route index by method gate.
  - New [docs/MOD-ADAPTER-CONTRACTS.md](docs/MOD-ADAPTER-CONTRACTS.md): manifest schema, four status semantics, TTE/Fiscal checks, phase-1 limits, update/re-certification procedure.
  - New [docs/evidence/](docs/evidence/README.md): working-tree public copies of our verification reports (t8/t9/t11/t13/t14/t18/t19/t20/t21/t25/t26) plus [independent review summaries](docs/evidence/INDEPENDENT-REVIEWS.md). These copies were redacted in t27 after the t24 audit (personal paths, save IDs/names, private city name, account-directory metadata); independent re-audit t28 later passed; the public repository is a fresh one-root-commit snapshot built only from those audited files.
  - New [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](docs/OPEN-SOURCE-RELEASE-CHECKLIST.md): hashes, evidence, license/NOTICE, hygiene audit and GitHub release steps.
  - Updated [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): explicit no-redistribution notes for TTE (no license detected), Fiscal Overhaul (license not audited), Auto Bus Lines (All Rights Reserved), other surveyed Mods and Apache-2.0 CS2MCP fork terms.

### Changed / hardened

- **Rail journal lifecycle & safety (t11)**
  - Journal is explicitly cleared on bridge create, `OnGamePreload`, `OnGameLoadingComplete` and bridge destroy; sequence counter stays monotonic; reload/city change cannot undo old entries (404 `JOURNAL_NOT_FOUND`).
  - `undo` now defaults to preview (`dryRun=true`, `confirm=false`); real undo needs `dryRun=false&confirm=true`; missing confirm returns 400 `CONFIRM_REQUIRED` before journal lookup/stale checks/writes.
  - Stale detection strengthened: NodeGeometry nine fields (±1e-3 m), Elevation (±1e-4 m), incident-edge Aggregated presence/aggregate entity identity, in addition to node/city/edges/curve checks. Mismatch → 409 `UNDO_STALE` with reasons and zero writes.
- **Documentation redaction and correction (t27, after the t24 audit; supersedes the earlier t23 hygiene claims)**
  - The t23 statement that all personal identifiers had been cleared was **inaccurate**: t24 found remaining SteamID64 account-directory metadata (5 occurrences/5 files in `docs/evidence/`), private save names (26 occurrences/10 files) and the private custom city name (20 occurrences/8 tracked docs). t27 replaced those with stable placeholders (`<steam-user>`, `<private-save>`, `<private-city>`, `<user-home>`, `<workspace>`, `<repo>`, `<external-evidence>`, `<redacted-save-id>`), and updated the related headers/notices. **Independent t28 re-audit later passed this repaired worktree; the public repository was then built from those audited files as a fresh single-root-commit history.**
  - Removed the single verbatim TTE decompiled code excerpt from `analysis/tte/TTE-INTEGRATION-REPORT.md` in the worktree and replaced it with a behavioural description. The old excerpt and earlier personal paths remain only in the separately archived private history (t24 B2); they are not reachable from this new single-root-commit public repository.
  - `.gitignore` and CI docs checks expanded; see checklist for details.

### Fixed

- **G1 — Fiscal contract false `incompatible` (manifest only)** — t21 found the manifest required `FiscalOverhaul.TaxRateTable`/`TaxLimits` instead of the actual `FiscalOverhaul.Logic.TaxRateTable`/`Logic.TaxLimits`; t25 fixed those two strings (`B3703764…C310A7`), t26 re-verified TTE/Fiscal both `unverified`, Fiscal contract 10/10 found/missing 0; 21/21 negative fixtures still fail closed. Manifest SHA and source were unchanged otherwise.
- **F1 — power-line precheck free-end elevation interpolation** — t14 found free-end `e` changed `Position.y` but not the elevation applied to Bezier handles; t18 applies `clamped e` to both `Position.y` and handle elevation (matching `ConnectRoad`); t19/t21/t26 re-verified four nonzero/clamp cases, nine e=0 baselines, explicit/snapped non-regression. Only `RequestHandlers.PowerGrid.Precheck.cs` changed.
- No source logic changes were made by release documentation tasks t23/t27 (docs/config only; the 10 reviewed bridge source hashes remain unchanged).

### Security & read-only guarantees

- All new read-only routes perform only read APIs/metadata/arithmetic; no ECS/file writes, no tool queue, no `ApplyMode`, no `Assembly.Load`/`LoadFrom`/Mod member invocation. `POST /power/line/precheck` is read-only despite POST; `GET /mods/contracts` is GET-only and POST returns 405.
- Live read-only regression on the final build: **t26** checked contracts/status/precheck/census and pre/post hashes of `/state`, `/rail/graph`, `/rail/snap/candidates`, `/power/grid`, `/build/tools/status`, `/tte/status`, `/fiscal/status`, `/city/services` unchanged (`/mods/status` changed only `generatedAt`); **t26 did not call `/rail/node/move/undo`**. **t22** separately probed undo preview/confirm gates read-only and re-checked the hand-built F1 samples; **real undo restore live evidence is t9/t14 (J1 in t14)**, and t19/t21 were limited read-only regressions. No write request was issued by these checks; no line built, no rail moved, no Mod/save changed.
- **Explicit non-claims:** `/mods/contracts` does not enforce, block or sign anything; TTE/Fiscal are `unverified`, not `supported`; `/power/line/precheck` never runs native validation (`nativeValidated=false`) and is not proof that a line can be built; no TTE/Fiscal/helper live write validation is included in this release acceptance.

### Compatibility

- **Validated:** Cities: Skylines II **1.7.0f1 (1452.d68f) [6384.36357]**, Windows/Steam; .NET SDK 8.0.428 local build (`net472`, C# 9), 0 warnings / 0 errors for the reviewed snapshot; Python 3.10+ helpers, stdlib only.
- **Not validated:** any other game version/build/platform/console; hosted CI does not compile the C# bridge (requires locally licensed game assemblies); TTE/Fiscal versions other than those named in the manifest; Road Builder, Advanced Line Tool, Tree Controller, Auto Bus Lines, Anarchy, Better Bulldozer, Move It, TimeWeatherAnarchy, ExtraLandscapingTools are not integrated adapters in this release.

### Pre-existing in this release (earlier private work, included in the source tree)

- CS2MCP bridge fork: normal in-game tool operations, native terrain flatten (`POST /build/terrain/flatten`, no undo) and building toggle (`/build/toggle`), six read-only city diagnostics routes, external-mod ModHost adapters (TTE/Fiscal, optional), loopback/Host/Origin/token guardrails.
- Python helpers (`helpers/`) with 191 offline fake-bridge tests; read-only doctor/mapscan live-tested; **helper write paths offline-only**, not live-verified.
- Earlier historical evidence and operator docs (`docs/PLAYBOOK.md`, `docs/BENCHMARK-UPGRADE.md`, `docs/DIAGNOSTICS-*.md`, `docs/V1-FOLLOWUP-*.md`, `analysis/`, `evidence/`).

### Not in this release / known limitations

- **No enforced Mod version lock.** `GET /mods/contracts` is diagnostic only; `enforcement.active=false`; existing `/tte/*` and `/fiscal/*` handlers unchanged. No signed manifest or capability-digest collector; `expectedDigest/actualDigest` are null; `supported` is unreachable for real adapters; `Assembly.Location` is empty for TTE/Fiscal so verification uses disk candidate SHA + loaded identity/type metadata (not raw memory bytes). Manifest overrides are unsigned/test-only.
- **No native power-line validation or build.** `/power/line/precheck` is an approximate geometry/rule prototype; not exhaustive; does not model native errors/water/terrain/finance/signals/trees/props/zones/3D clearance; fixed F1 is verified but other numeric edges remain approximate.
- **Rail Surgeon is narrow and experimental:** single existing pure-rail node, two allowed train-track prefabs, ≤5 m, vertical ±0.5 m, degree ≤2; no weld/merge/delete; undo is process-local and cleared on reload/city change; stale geometry may refuse undo — use a backup save.
- **Census models** contain unverified static/heuristic parts; not native power flow or pathfinding.
- **Helpers write paths** are offline-only verified; TTE/Fiscal write routes were not part of this release's live acceptance.
- **License:** MITNC-1.0 is source-available, not OSI-approved open source or FSF Free Software (it excludes Anthropic as defined in [LICENSE](LICENSE)); CS2MCP fork portions remain Apache-2.0. Third-party Mods are not bundled, relicensed or redistributed.

### Verification evidence

Public report copies in this clean-history repository (redacted in t27 after the t24 audit; independently passed t28; raw bundles and old private history not included):

- Rail / census / hardening: [t8](docs/evidence/RAIL-SURGEON-T8-CENSUS.md) · [t9](docs/evidence/RAIL-SURGEON-T9-VERIFY.md) · [t11](docs/evidence/RAIL-SURGEON-T11-HARDENING.md) · [t13](docs/evidence/RAIL-SURGEON-T13-POWER-PRECHECK.md) · [t14](docs/evidence/RAIL-SURGEON-T14-POWER-HARDENING-VERIFY.md) · [t18](docs/evidence/RAIL-SURGEON-T18-FIX-F1.md) · [t19](docs/evidence/RAIL-SURGEON-T19-F1-REVERIFY.md)
- Mod contracts: [t20](docs/evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md) · [t21 (G1 finding)](docs/evidence/MOD-CONTRACTS-T21-VERIFY.md) · [t25 fix](docs/evidence/RAIL-SURGEON-T25-FIX-G1.md) · [t26 retest](docs/evidence/MOD-CONTRACTS-T26-G1-RETEST.md)
- Independent reviews: [t15 / t22 summaries](docs/evidence/INDEPENDENT-REVIEWS.md)
- Timeline and final frozen hashes: [docs/evidence/README.md](docs/evidence/README.md)
- Release gate & hygiene audit: [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](docs/OPEN-SOURCE-RELEASE-CHECKLIST.md)

### License

Original work in this release is under **MIT + NO CLAUDE License (MITNC-1.0)**; see [LICENSE](LICENSE). Third-party components retain their own terms; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). No third-party binaries or copied source are included.
