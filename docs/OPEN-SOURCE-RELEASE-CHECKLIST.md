# Open-source release record — v0.9.0 / v0.9.1-beta.1 (2026-12-23)

> **Status: RELEASED as a clean, source-only snapshot.** Independent audit t28 passed the cleaned worktree. The public `LUgABeEEE/cs2-comayor` repository was then initialized as a **new, single-root-commit history** from the audited files only. The previous private repository was renamed to `LUgABeEEE/cs2-comayor-private-archive` and keeps its old history private; none of those commits, tags, objects or reflogs were pushed to the new public repository.
>
> This record supersedes the pre-publication status notes written during t23/t27. Historical failures (t14 F1, t21 G1, t24 privacy/history findings) are retained where they explain the verified final result.

## Beta prerelease follow-up — v0.9.1-beta.1

- **Scope:** source-only GitHub **prerelease**; runtime/bridge/helpers logic remains the reviewed `v0.9.0` source. No new game-operation claim or live write test is introduced.
- **Additions:** repository-hygiene checker (`tools/check_release_hygiene.py`), enhanced CI on branches/PRs/`v*` tags, contributor/security/support/architecture/beta-testing docs, README beta banner and CHANGELOG entry.
- **CI gate:** repository hygiene validates MITNC markers, required docs, every tracked Markdown local link, reviewed Mod manifest structure/pins and tracked-file hygiene; Windows Python 3.10/3.13 offline helper suites remain. A tagged run additionally requires a matching CHANGELOG version heading.
- **License:** root MITNC-1.0 and upstream CS2MCP Apache-2.0 notices are unchanged.

## 1. Release identity and reviewed bytes

- **Release label:** `v0.9.0` — “Rail Surgeon & Mod Contracts — initial public source release”.
- **Repository:** <https://github.com/LUgABeEEE/cs2-comayor> (branch `main`).
- **Reviewed source build:** `CS2MCP.dll` 1,859,072 B, SHA-256 `D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`; PDB 319,032 B, `0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`.
- **Verification state:** t26 final live verification PASSED; t22 independent review passed, bound to the final bytes. t19/t21/t26 established the F1 fix and G1 manifest fix through read-only regressions. Real undo-restore write evidence is t9/t14, not t26.
- **Game boundary:** validated only on Cities: Skylines II `1.7.0f1 (1452.d68f) [6384.36357]`, Windows/Steam. Hosted CI checks docs and offline Python helpers; the C# bridge requires the licensed local game assemblies to build.
- **Source hash binding:** the ten reviewed bridge source files matched the t26 frozen hashes at audit time. Clean checkout/rebuild can yield a different DLL/PDB hash because informational/build metadata and PDB paths differ. This release distributes **source and evidence only**; no compiled DLL/PDB, game assemblies, Mod binaries, saves or raw evidence bundles are attached. A rebuilt binary is not claimed bit-identical to the reviewed build.

## 2. Verified capabilities and explicit limits

- Read-only diagnostics verified live: `/rail/graph`, `/rail/snap/candidates`, `/power/grid`, `/tram/census`, `/bus/census`, `/seaport/census`, `/mods/contracts`.
- Experimental guarded write scope: `/rail/node/move` and `/rail/node/move/undo`, default dry-run/preview; real writes require `dryRun=false&confirm=true`; journal is cleared on game load/change; stale checks cover node, connected curves, geometry, elevation and aggregate identity. Live move/undo covered one aligned degree-1 terminal over roughly 5 cm; do not generalize to arbitrary curve reconstruction, welding, large displacement or vertical experiments.
- `/power/line/precheck` is read-only **approximate geometry/rule reasoning** and always reports `nativeValidated=false`. It never builds or natively validates a line. The F1 free-end elevation interpolation bug was fixed and re-verified on the corrected build.
- `/mods/contracts` is **phase-1 diagnostic only**. Real TTE 4.2.0 and Fiscal Overhaul 1.3.3 evaluate as `unverified` (capability fingerprints pending), not `supported`; `enforcement.active=false`; existing `/tte/*` and `/fiscal/*` writes are not gated by this release.
- Helper infrastructure and other pre-existing bridge routes are documented with their own limits. No TTE/Fiscal/helper write acceptance is implied by this release's live read-only tests.

## 3. Privacy, history and licensing gates

- [x] t24 found residual SteamID64 directory metadata, private save/city names in worktree text and earlier private history leaks (personal paths, a removed third-party decompiled excerpt).
- [x] t27 replaced private identifiers in working-tree docs/evidence with stable placeholders, corrected inaccurate cleanup claims, removed the verbatim excerpt from the worktree and fixed historical broken links.
- [x] t28 independently re-audited 169 candidate files: actual private identifiers, personal paths, real secrets, binaries and the TTE excerpt absent. Source hashes matched t26; offline helpers passed 191 tests.
- [x] The public repository contains a **fresh root commit only**, created from the 169 audited files. Old commits, tags, refs and the archived private remote are not part of the new repository.
- [x] `LICENSE` is **MITNC-1.0** (`MIT + NO CLAUDE License`, SPDX `LicenseRef-MITNC-1.0`, copyright © 2026 lugabe). It is source-available, not an OSI-approved license. GitHub may display `Other`/custom for `LicenseRef`.
- [x] [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) preserves Apache-2.0 terms for the CS2MCP fork and records that TTE/Fiscal/ARR and other surveyed Mods are not bundled or relicensed. No third-party binaries/decompiled source are in this tree.

## 4. Publication record (captain-performed)

1. Archived the original private repository under a new name; updated the old local clone's archive remote separately.
2. Built a new local repository containing only the audited 169 files. Commit: **`a9d63a58888154cbdc565995b9e0caa3b64d020a`** — `chore: publish clean MITNC open-source snapshot` (author `LUgABeEEE <LUgABeEEE@users.noreply.github.com>` via one-shot `git -c` identity; no git config changed globally).
3. Created new GitHub repo `LUgABeEEE/cs2-comayor`; pushed it first privately. Verified API: one root commit, 169 blobs, LICENSE/README present, no binary artifacts.
4. Added a documentation-only finalization commit recording that t28 passed and that this fresh history excludes the old private archive; tagged `v0.9.0`; published the repository and source-only GitHub release.
5. Raw audit evidence remains outside the public repository.

## 5. Safety checklist if maintaining this repository

- Treat the t26 byte hashes as a historical reviewed snapshot; rebuild/retest after any change and never claim the old binary hash for a new build.
- Do not import old private history or add DLL/PDB/save/log archives. Keep the private archive separate.
- Re-run the privacy scan before every release: no real SteamID64/save/city identifiers, personal paths, secrets, game binaries or unlicensed third-party code.
- Keep `/mods/contracts` described as diagnostics until a capability collector, signed manifest/verification and write enforcement are actually implemented and independently tested.
