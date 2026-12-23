# Open-source release checklist — v0.9.0 (2026-12-23)

> **Status: t27 worktree repair applied; awaiting independent t28 re-audit — NOT yet a release PASS and NOT committed/tagged/pushed/published.** t23 release docs and t27 repair changed docs/config only; no verified bridge source logic, Mods, saves, binaries, git history or remote were modified. The captain owns the final history decision, commit, tag, push and GitHub release.
>
> **Two separate gates remain before publishing:** (1) independent re-audit of the t27 worktree cleanup (t28); (2) t24's **B2 git-history blocker** — the existing history still contains old personal paths and the removed third-party excerpt. Working-tree redaction does not clean git history; the captain must perform an authorized history rewrite or publish a clean orphan snapshot first. Do not publish existing history as-is.

## 0. Release identity and reviewed bytes

- **Release label (proposed):** `v0.9.0` — “Rail Surgeon & Mod Contracts — first public source release”. Bridge `/ping` version: `0.9.0`; assembly informational version in the reviewed build: `0.4.0+a14c8be…`.
- **Repository:** `https://github.com/LUgABeEEE/cs2-comayor` (branch `main`; base HEAD `a14c8beec843a7216e44615c22fb2dfb96911980`). The release includes reviewed uncommitted work on top of that base.
- **Final reviewed build (t26 final):** `CS2MCP.dll` **1,859,072 B**, SHA-256 **`D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`**; `CS2MCP.pdb` 319,032 B, SHA-256 `0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`.
- **Final independent reviews:** t26 verification PASSED (report `531E17AA…434E`); t22 review **verdict=pass** bound to the t26 final bytes and live PID 35232 / paused frame 10406234. t15 review pass applies to the earlier frozen t18 build `F13D99AA…5CD3` only.
- **Required source hashes** (`bridge/CS2MCP.Bridge/`; all 10 matched `rail-surgeon-t26/frozen_hashes.json` at t27 audit time; unchanged by t23/t27 documentation work):

| File | Bytes | SHA-256 |
|---|---:|---|
| `BridgeSystem.cs` | 7,660 | `FB667EF833E722982DB42F88731122C33717AE8C5E80AB71C79DDCE689828482` |
| `RequestHandlers.cs` | 24,633 | `A3CF8E9FA41B18469B1029027D7E624239A64EC877524C9338F13ED8ED4FEE97` |
| `HttpBridgeServer.cs` | 15,094 | `5A4470C7C147704E04235515831795FFDD60F495A7007882E7EE04D895305E70` |
| `RequestHandlers.RailSurgeon.cs` | 61,541 | `B4B1CB359DB9731E70A01C5363D6B80CB914695B43708080E563F715081F0424` |
| `RequestHandlers.RailSurgeon.Move.cs` | 120,146 | `FF9F9E2EE640F192FA9739560D55953A1826B38EB79E3340ACF3862950D0B5D7` |
| `RequestHandlers.Diagnostics.Census.cs` | 93,992 | `C3827FC2B02F13D654FFE284CB0F884BE26930266614788787FF508E9D28279F` |
| `RequestHandlers.PowerGrid.Precheck.cs` | 72,464 | `EAE32D502628D839E22707D05ADE98B67076838E1DB2CAE2E5657C766308C4F4` |
| `RequestHandlers.ModContracts.cs` | 90,895 | `A87EC370FF1C9841259B2FC9D00F83357CECBA2EB953F5304FEB87FABAFD988E` |
| `mod-adapter-manifest-v1.json` | 11,009 | `B3703764E016DDA801B998E8D0DB46C74280CA2A3AD4E23DF242E67BA2C310A7` |
| `CS2MCP.Bridge.csproj` | 6,335 | `FC761C49A35509D8DC75A5A7BD0F4FCA7690E10298F632D73FF8DC27C0175423` |

**Hash caveat for the captain:** the reviewed DLL was built from the working tree at base HEAD `a14c8be`. `AssemblyVersion` is 0.4.0 and `InformationalVersion` includes the commit hash (`0.4.0+a14c8be…`). A rebuild after committing (or after history rewrite) may produce a different informational version and therefore different DLL/PDB SHA-256 even with identical source. If that happens, either publish source + the reviewed t26 evidence and clearly state the reviewed snapshot hash applies to the pre-commit build, or re-run the read-only checks on the rebuilt binary and update the evidence hashes before claiming equivalence. Do not edit the manifest's `bridgeBaseline` or evidence reports just to force a match. t24 independently confirmed the current source builds cleanly and the clean-built DLL differs (`4F51…`) from the reviewed `D0F81…` due to build-path/PDB metadata.

## 1. Scope and technical claims — reviewed by t24; t27 wording corrections awaiting t28

- [x] First-screen README positions the project as **CS2 human-in-the-loop AI operations bridge + Rail Surgeon**, not an official game tool; license is stated as MITNC-1.0 **source-available, not OSI-approved open source**.
- [x] Verified features listed with limits: `/rail/graph`, `/rail/snap/candidates`, `/rail/node/move` + `/undo` (t11 hardening), `/power/grid` + `/tram|census` + `/bus|census` + `/seaport/census`, `/power/line/precheck` (F1 fixed, approximate, `nativeValidated=false`), `/mods/contracts` (read-only diagnostic, no enforcement). t24 independently verified the technical boundaries and 110-route API index as accurate.
- [x] **No draft/diagnostic written as enforced:** README/CHANGELOG/API/MOD-ADAPTER-CONTRACTS/evidence index state `enforcement.active=false`, `writesEnabled=[]`, `supported=0`, TTE/Fiscal `unverified`; `/mods/contracts` does not block `/tte/*` or `/fiscal/*`; no signed manifest/collector; no enforced version lock.
- [x] **No unverified write claimed:** helpers write paths are offline-only; TTE/Fiscal/helper writes were not part of this release's live write acceptance; rail move is experimental narrow scope; power precheck never builds/validates natively.
- [x] **Version boundary accurate:** only CS2 `1.7.0f1 (1452.d68f) [6384.36357]`, Windows/Steam validated; no general support; hosted CI does not compile C# bridge; other Mods not integrated.
- [x] Historical t13/t20 claims superseded by t14→t18/t19 (F1) and t21→t25/t26 (G1); the timeline records both FAILs and fixes.
- [x] **B4 evidence attribution corrected in t27:** t26's final verification was a **read-only regression** on contracts/status/precheck/census and **did not call `/rail/node/move/undo`**. t22's independent review separately performed **read-only undo preview/confirm gate probes** (`{}`/`dryRun:true` → 404 `JOURNAL_NOT_FOUND`; `dryRun:false` without confirm → 400 `CONFIRM_REQUIRED`) and precheck probes; t22 did not perform a real undo write. Real undo restore live evidence is **t9 and t14** (hardened J1 restore in t14). t19/t21 were limited read-only regression checks. README, `docs/evidence/README.md`, `INDEPENDENT-REVIEWS.md` and CHANGELOG were updated to this wording, replacing the earlier over-broad "t26 re-validated undo" phrasing.

## 2. License and third-party compliance — t24 PASS for LICENSE/NOTICE/worktree; t27 edits awaiting t28; B2 history remains

- [x] Root [`LICENSE`](../LICENSE) is intact: `MIT + NO CLAUDE License (MITNC-1.0)` / `SPDX-License-Identifier: LicenseRef-MITNC-1.0`, copyright © 2026 lugabe; adapted from `the-shop/mitnc`. MITNC-1.0 is correctly described as source-available, not OSI/FSF open source.
- [x] [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) updated with t27 history caveat: MITNC original work; CS2MCP fork Apache-2.0 with [`bridge/LICENSE-CS2MCP`](../bridge/LICENSE-CS2MCP) retained; design references; explicit non-redistribution/license audit table for TTE (no license detected), Fiscal Overhaul (not audited), Auto Bus Lines (All Rights Reserved) and other surveyed Mods; no bundled Mods/binaries.
- [x] **Worktree third-party code:** the single verbatim TTE decompiled `csharp` excerpt in `analysis/tte/TTE-INTEGRATION-REPORT.md` was replaced with a behavioural description (t23); the only remaining `csharp` blocks are our own `PowerPrecheckApplyEndpointElevation` F1-fix code in the t18 report. **History caveat (B2):** the old TTE excerpt still exists in prior commits/HEAD; it is not removed by t27 worktree edits. A clean-history/orphan snapshot rewrite is mandatory before public release.
- [x] No binaries/third-party Mod DLLs/saves/log archives are in the worktree candidate; tracked files contain no `.dll/.exe/.pdb/.cok/.zip/...`; ignored local artifacts (see §3.3) are never staged.
- [ ] **B2 clean-history step (captain-only, not done in t27):** rewrite history or publish a clean orphan snapshot so no reachable commit contains old personal paths or the third-party excerpt; re-scan all objects and rebind evidence/hash notes. Do not push existing history to a public remote before this.

## 3. Privacy cleanup and hygiene — t27 worktree repair; independent t28 re-audit pending

> **Earlier t23 statements were inaccurate.** t23 claimed that personal paths, save IDs and city names had all been cleared and marked hygiene PASS. t24's independent audit found real SteamID64 account-directory metadata and private save/city identifiers still in the worktree candidate, plus the git-history residual (B2). This section records the t27 worktree repair and its self-check; **it is not a PASS verdict** — t28 must independently verify, and B2 history cleaning is separate.

### 3.1 Before → after (t27 self-scan; no raw sensitive values reproduced here)

Scope: tracked files (146 at t24) + untracked non-ignored candidate files. Scans were run before and after cleanup; detailed per-file/line/category counts (without raw values) are in `cs2-feasibility/evidence/t27-CLEANUP-MANIFEST.md` and `rail-surgeon-t27/scan-before.json` / `scan-after.json`.

| Category | Before (t24 / t27 scan) | After t27 worktree cleanup |
|---|---|---|
| SteamID64 account-directory metadata | 5 occurrences / 5 files — `docs/evidence/` copies of t9, t14, t19, t21, t26 | **0 occurrences**; replaced with `<steam-user>` |
| Private save names | 26 occurrences / 10 files — 20/5 in `docs/evidence/` copies (t9/t14/t19/t21/t26) + 6 across 5 tracked docs (`ROADMAP`, `docs/DIAGNOSTICS-REQUIREMENTS`, `docs/PLAYBOOK`, `docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT`, `evidence/t21-live-smoke-2026-12-22.md`) | **0 occurrences**; replaced with `<private-save>` |
| Private custom city name | 20 occurrences / 8 tracked docs (`docs/DIAGNOSTICS-REQUIREMENTS`, `docs/PLAYBOOK`, `docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT`, `docs/co-mayor-notes`, `evidence/diagnostics-verification-2026-12-21.md`, `evidence/helper-verification-2026-12-21.md`, `evidence/t21-live-smoke-2026-12-22.md`, `evidence/v1-followup-t18-verification-2026-12-22.md`) | **0 occurrences**; replaced with `<private-city>` / `<private-city>-V3`; official map name `Sunshine Peninsula` retained |
| Personal absolute paths in worktree | Already 0 in worktree per t24 (previous placeholder pass); earlier t23 wording overstated completeness | Still 0 in worktree; placeholders normalised (`<user-home>`, `<workspace>`, `<repo>`, `<external-evidence>`) |
| Real secrets/private keys/API tokens | 0 real secrets found by t24 (only fake-bridge test constants/env-var names) | Still 0 real secrets; fake test constants unchanged |
| Tracked/untracked binary artifacts | 0 binaries / saves / large logs; raw evidence bundles outside repo | Still 0; `.gitignore` covers local artifacts |

**Cleanup approach:** t27 edited only documentation/evidence text files (`.md`, `.txt`, `.html`) — no bridge source, tests, helpers code, manifests, configs (other than docs/CI/.gitignore edits from t23) or game/Mod state. Replacement was exact-value/pattern-based on documentation, not fuzzy code rewriting. Preserved technical results, hashes and error codes; raw evidence bundles remain outside the repository. Note: t24's historical actor/account identifiers and old copies remain in **git history** (B2), which this task is forbidden to rewrite.

### 3.2 Links and evidence-heading corrections

- [x] **B3:** fixed the 8 historical local links that pointed to git-ignored build logs (5 in `docs/PLAYBOOK.md`, 2 in `evidence/diagnostics-verification-2026-12-21.md`, 1 in `evidence/v1-followup-t18-verification-2026-12-22.md`). They are now plain-text local-archive references explicitly marked as ignored/not distributed, not clickable missing files. Re-scan across all candidate Markdown found no remaining excluded-build-log links.
- [x] Public evidence headers (11 copied reports) updated to describe t27 redaction and the pending t28 re-audit / B2 history caveat; they no longer claim a complete prior cleanup.
- [x] README, `docs/evidence/README.md`, `CHANGELOG.md`, `THIRD_PARTY_NOTICES.md`, `INDEPENDENT-REVIEWS.md` and this checklist were corrected for t26/t14/t22 undo attribution (B4) and no longer claim "all clear"/"hygiene PASS".

### 3.3 `.gitignore` and ignored local artifacts (must NOT be staged)

- [`.gitignore`](../.gitignore) covers secrets/env/keys, saves (`*.cok`, `*.cok.cid`), backups/saves/screenshots/shots, dumps, `bridge/**/bin|obj`, `node_modules`, `.nuget-*`, `.dotnet-home`, `.tmp`, `*.dll/*.exe/*.pdb`, `*.log`, `__pycache__`, `*.pyc`, `tools/ilspycmd/`, `analysis/**/build|decompiled|pre-modhost-*|bootstrap_smoke_token.json|*ilspy*.txt|types.txt|decompile.log`, plus t23 additions `build-candidates/`, `ModsData/`, `ModsSettings/`, `.cache/`, `evidence/rail-surgeon-*/`, `evidence/*-backup/`, `*.coc`, `*.cid`, `*.tmp`, `*.bak`, `*.zip`, `*.7z`, `*.rar`.
- Ignored local artifacts at audit time (examples; not part of release): `bridge/CS2MCP.Bridge/bin/`, `bridge/CS2MCP.Bridge/obj/`, `build-candidates/` (old DLL/PDB candidates), `analysis/fiscal|tte/build/`, `analysis/fiscal|tte/decompiled/`, `analysis/tte/tte_all_types_ilspy.txt`, `analysis/tte/bootstrap_smoke_token.json` (**local secret scratch — leave ignored; never stage/read/print**), `analysis/bridge/pre-modhost-20261222/`, `analysis/bridge/__pycache__/`, `evidence/t11-diagnostics-build.log`, `evidence/t18-followup-build.log`, `tools/ilspycmd/`.
- `git check-ignore` confirms `analysis/tte/bootstrap_smoke_token.json`, `bridge/**/obj/`, `bridge/**/bin/`, `build-candidates/` and `*.log` evidence are ignored. **Do not `git add -f` any ignored path; do not delete local files.**

## 4. t27 self-checks (local; independent t28 audit still required)

- [x] `git diff --check` exit 0 (LF/CRLF autocrlf notices only; no whitespace errors).
- [x] 10 reviewed bridge source files still match `t26/frozen_hashes.json`; t27 changed docs only.
- [x] After-cleanup privacy scan (tracked + untracked non-ignored): SteamID64 metadata 0, private save names 0, private custom city name 0, personal absolute path patterns 0 in worktree; no real secret/private-key patterns; no binary/save/large-log artifacts. `docs/evidence/RAIL-SURGEON-T18-FIX-F1.md` is the only file with `csharp` blocks (our own two helper snippets). This is a self-scan only; t24's B2 history residual is unchanged and must be handled before publishing.
- [x] All-Markdown local link scan (candidate files): no broken links to excluded build logs; only five prose `≤…` parentheses in `docs/V1-FOLLOWUP-IMPLEMENTATION.md` were false positives from bracket parsing and are not links.
- [x] `PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s helpers\tests` → **Ran 191 tests, OK** (run result recorded in the t27 manifest; no `__pycache__` included).
- [x] No `git commit`, `git tag`, `git push`, GitHub release or history rewrite was run; no game/Mod/save touched. No bridge source logic changed.

## 5. Captain pre-commit staging plan (only after t28 and B2 decision)

Suggested explicit staging (do not blind-add ignored files):

```powershell
# Reviewed bridge source (unchanged since t26; only these source paths):
git add bridge/CS2MCP.Bridge/BridgeSystem.cs bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj `
        bridge/CS2MCP.Bridge/HttpBridgeServer.cs bridge/CS2MCP.Bridge/RequestHandlers.cs `
        bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Census.cs `
        bridge/CS2MCP.Bridge/RequestHandlers.ModContracts.cs `
        bridge/CS2MCP.Bridge/RequestHandlers.PowerGrid.Precheck.cs `
        bridge/CS2MCP.Bridge/RequestHandlers.RailSurgeon.Move.cs `
        bridge/CS2MCP.Bridge/RequestHandlers.RailSurgeon.cs `
        bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json

# Release docs/config plus t27-redacted historical docs (all plain text):
git add README.md CHANGELOG.md ROADMAP.md THIRD_PARTY_NOTICES.md .gitignore .github/workflows/ci.yml
git add docs/API-REFERENCE.md docs/MOD-ADAPTER-CONTRACTS.md docs/OPEN-SOURCE-RELEASE-CHECKLIST.md
git add docs/evidence/README.md docs/evidence/INDEPENDENT-REVIEWS.md docs/evidence/RAIL-SURGEON-*.md docs/evidence/MOD-CONTRACTS-*.md
git add docs/BENCHMARK-UPGRADE.md docs/DIAGNOSTICS-IMPLEMENTATION.md docs/DIAGNOSTICS-REQUIREMENTS.md docs/co-mayor-notes.md docs/PLAYBOOK.md docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md helpers/README.md
git add analysis/bridge/modhost-integration-report.md analysis/fiscal/FiscalOverhaul-integration-report.md analysis/tte/TTE-INTEGRATION-REPORT.md
git add evidence/diagnostics-df1-reverification-2026-12-21.md evidence/diagnostics-doctor-e2e-raw-t16.txt evidence/diagnostics-doctor-e2e-raw.txt evidence/diagnostics-verification-2026-12-21.md evidence/helper-verification-2026-12-21.md evidence/helper-verification-e2e-raw.txt evidence/helper-verification-followup-2026-12-21.md evidence/helper-verification-followup-e2e-raw.txt evidence/t21-live-smoke-2026-12-22.md evidence/v1-followup-t18-verification-2026-12-22.md evidence/v1-followup-t21-reverification-2026-12-22.md
```

Then verify:

```powershell
git status --short
git diff --cached --stat
git diff --cached --check
git diff --cached --name-only | Select-String -Pattern '(^|/)(bin|obj|build-candidates|decompiled|backups?|saves?)/|\.(dll|pdb|cok|cid|log|zip|exe)$|bootstrap_smoke_token'
Get-FileHash bridge\CS2MCP.Bridge\*.cs,bridge\CS2MCP.Bridge\mod-adapter-manifest-v1.json,bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -Algorithm SHA256
```

Never stage `bridge/**/bin`, `obj`, `build-candidates`, `analysis/**/decompiled|build`, `analysis/tte/bootstrap_smoke_token.json`, `tools/ilspycmd`, saves/backups/raw logs. Do not force-add ignored files.

**Important:** staging this worktree is **not sufficient** for a public push while B2 remains unresolved. Before any public push, the captain must rewrite history or create a clean orphan snapshot repository containing only current cleaned files (no old commits/refs/reflogs/notes objects), re-scan all reachable objects for personal paths and the TTE excerpt, then push that clean history. Coordinate remote protection/force-push with the user as needed. t27 does not perform any of these history operations.

## 6. GitHub release steps — captain only (NOT executed by t23/t27)

1. Obtain explicit user/captain authorization for public release and for the B2 history rewrite/clean-snapshot approach. Confirm remote and visibility.
2. Perform the authorized clean-history step (t24 B2): after it, re-run all-object scans to confirm no old personal paths or TTE decompiled excerpt remain anywhere reachable. Do not force-push old unredacted history to a public remote.
3. Commit staged cleaned set on the clean history; tag `v0.9.0` (or chosen label); push branch/tag. Do not force-push unexpectedly.
4. Create GitHub Release titled e.g. **“v0.9.0 — Rail Surgeon & Mod Contracts (source release)”**, body based on [`CHANGELOG.md`](../CHANGELOG.md) `[0.9.0]`; state it is a **source-only** release (no binaries/Mod DLLs/game assemblies). Link README, CHANGELOG, API-REFERENCE, MOD-ADAPTER-CONTRACTS, checklist, evidence README.
5. Note license: **MITNC-1.0 is source-available, not OSI-approved open source**; CS2MCP fork portions remain Apache-2.0; GitHub may show custom/Other.
6. If the binary is rebuilt after commit/history rewrite, follow §0 hash caveat and re-run read-only checks/update evidence before claiming equivalent hashes. Do not attach DLL/PDB/third-party Mods/saves/logs.
7. After publishing, verify rendered links and CI docs/python jobs; keep evidence reports.

## 7. Go/no-go checklist before pressing publish

- [ ] **B2 clean-history/orphan snapshot done and all-object scan clean** (personal paths and third-party excerpt absent from every reachable commit/ref/object); remote old history handled as authorized.
- [ ] **t28 independent re-audit PASSED** on the t27 worktree cleanup and corrected docs/links; no new blocker.
- [ ] t22/t26 reviewed bytes still match (or new review covers any source/build change).
- [ ] `git diff --cached --name-only` contains no ignored/binaries/logs/saves; t27/t28 scans show no SteamID64/private save/private city/personal paths in the candidate worktree; at most only fake-bridge test tokens/env names.
- [ ] README/CHANGELOG/THIRD_PARTY/checklist describe cleanup as pending t28/accurate and state B2 history caveat; no "all clear"/"hygiene PASS" premature claim.
- [ ] B4 wording accurate: t26 read-only regression did not call undo; t22 undo gate probes read-only; real undo live evidence t9/t14.
- [ ] License/THIRD_PARTY evidence accurate; no third-party decompiled source in candidate or history.
- [ ] CI docs/python checks pass on the public commit; helper 191 tests OK.
- [ ] User/captain approval for commit/tag/push/public visibility.

**t27 repair preparer:** rail-reviewer (Safety and quality reviewer) · **Date:** 2026-12-23 · **Not executed:** commit/tag/push/public release/history rewrite; **awaiting t28 independent audit.**
