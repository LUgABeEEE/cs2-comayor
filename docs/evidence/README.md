# Verification evidence — index and timeline

This directory contains **public-release copies of our own verification/implementation reports** for Rail Surgeon, census, power-line precheck and the Mod contract diagnostics. Each copied report begins with a public-release header. **Redaction status (t27, after the t24 audit):** the working-tree copies have been redacted for the private identifiers found by t24 — SteamID64 account-directory metadata, private save names, the private custom city name, plus personal paths and local save IDs — using stable placeholders (`<steam-user>`, `<private-save>`, `<private-city>`, `<user-home>`, `<workspace>`, `<repo>`, `<original-evidence-root>`, `<redacted-save-id>`). Technical results, hashes, error codes and verdicts are unchanged. **This cleanup awaits independent re-audit (t28); it is not a claim that every possible identifier or the git history is cleared.** The existing git history still contains earlier unredacted copies and a removed third-party excerpt (t24 B2); a clean-history/orphan snapshot step is required before public release. Raw evidence bundles (JSON responses, raw logs, DLL/PDB backups, PRE saves) stay outside the repository and are not redistributed.

> **Historical reports are snapshots.** Later reports can supersede earlier verdicts. Read the timeline below; do not quote an early FAIL or `unverified` line out of context. The final reviewed build is the t26 build `D0F81E22…BF4D`; see [INDEPENDENT-REVIEWS.md](INDEPENDENT-REVIEWS.md) for the t22 review bound to those bytes.

## Timeline and status

| Order | Task / report copy | Result at that time | Superseded by / current meaning |
|---:|---|---|---|
| 1 | [t8 census](RAIL-SURGEON-T8-CENSUS.md) | Implemented read-only `/power/grid`, `/tram/census`, `/bus/census`, `/seaport/census` with read-only/write-token audits and offline selftests | Final t26 regression re-read all census routes unchanged; live-verified read-only in t8/t9. Unverified static model warnings remain. |
| 2 | [t9 verification](RAIL-SURGEON-T9-VERIFY.md) | Live validation of Rail Surgeon graph/candidates and one 5 cm single-node move + real undo restore; census checks | Rail-first live basis. Later t11 changed undo to default preview and added the confirm gate; real undo under the hardened gate was verified live in t14. t19/t21/t26 were read-only regressions; **t26 did not call undo**. |
| 3 | [t11 hardening](RAIL-SURGEON-T11-HARDENING.md) | Added journal lifecycle clearing, undo default `dryRun=true` + confirm gate, stronger stale checks | Live-verified in t14 (real undo J1 + stale J2/J3); t22 separately checked undo preview/confirm gates with read-only probes; t19/t21/t26 only had limited read-only journal/regression checks (t26 did not call undo). |
| 4 | [t13 power precheck](RAIL-SURGEON-T13-POWER-PRECHECK.md) | Implemented read-only `/power/line/precheck`; took initial baseline measurements on the old build | Contained F1 discovered in t14; fixed in t18. Do not use t13 numbers as final elevated-curve truth. |
| 5 | [t14 verification](RAIL-SURGEON-T14-POWER-HARDENING-VERIFY.md) | **FINDINGS:** t11 hardening PASS live; t13 read-only/contract boundaries PASS; **F1 blocker** in nonzero free-end elevation 3D candidate | F1 fixed in t18 and re-verified in t19/t21/t26; t14 is the historical discovery report. |
| 6 | [t18 F1 fix](RAIL-SURGEON-T18-FIX-F1.md) | Fixed free-end elevation to apply `clamped e` to both `Position.y` and Bezier handle elevation; only `RequestHandlers.PowerGrid.Precheck.cs` changed; regression baseline checked | Source hash `EAE32D50…C4F4`; re-verified live in t19. |
| 7 | [t19 F1 re-verification](RAIL-SURGEON-T19-F1-REVERIFY.md) | **PASSED** on t18-fixed build `F13D99AA…5CD3`: four nonzero/clamp cases, e=0 baselines unchanged, explicit/snap cases non-regression, zero-write probes | Build `F13D…` was live at t19/t15; superseded by t20/t26 build after Mod contract work. |
| 8 | [t20 Mod contract implementation](RAIL-SURGEON-T20-MOD-CONTRACTS.md) | Implemented read-only `GET /mods/contracts` + manifest; initial report asserted real TTE/Fiscal matched | Manifest had G1; t21 found it. Do not cite t20's initial real-Fiscal status claim as final. |
| 9 | [t21 Mod contract verification](MOD-CONTRACTS-T21-VERIFY.md) | **FINDINGS (G1):** TTE correct; real Fiscal wrongly `incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH` because manifest required two wrong top-level names; read-only/no-false-supported/regressions PASS | G1 fixed by t25 manifest-only change and re-tested in t26. Historical FAIL is preserved here. |
| 10 | [t25 G1 fix](RAIL-SURGEON-T25-FIX-G1.md) | Manifest-only fix: `FiscalOverhaul.Logic.TaxRateTable`, `FiscalOverhaul.Logic.TaxLimits`; real metadata enumeration; 59/0 fixtures | Manifest `B3703764…C310A7`; t26 re-verified live. |
| 11 | [t26 G1 retest](MOD-CONTRACTS-T26-G1-RETEST.md) | **PASSED:** TTE/Fiscal both `unverified` (not incompatible), `supported=0`, `writesEnabled=[]`, `enforcement.active=false`; 21/21 negative fixtures; read-only regression on contracts/status/precheck/census (**no undo call**) | Final reviewed build `D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`; t22 review passed these bytes and separately probed undo preview/confirm gates read-only. Real undo restore live evidence is t9/t14. |
| 12 | [Independent reviews t15/t22](INDEPENDENT-REVIEWS.md) | Reviewer summaries: t15 pass bound to frozen t18 build `F13D…`; t22 pass bound to final t26 build `D0F81…` | t22 is the final release review; t15 addressed t11/t13/t18 only. |

## Final reviewed snapshot (t26 final build)

- **Frozen at:** 2026-12-23 14:48:24 +08:00; git HEAD `a14c8beec843a7216e44615c22fb2dfb96911980` + reviewed uncommitted working tree (4 modified tracked files + 6 new bridge files). Only the manifest changed between t21 and t25/t26 (G1 fix); the other 9 files kept their hashes.
- **Final build:** full `-t:Rebuild -p:SkipDeploy=true` → 0 warnings / 0 errors; `CS2MCP.dll` **1,859,072 B**, SHA-256 **`D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`**; `CS2MCP.pdb` 319,032 B `0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`.
- **Live state at t26/t22 checks:** PID 35232, paused at frame 10406234, city `<private-city>` (redacted placeholder in public copies), game `1.7.0f1 (1452.d68f) [6384.36357]`.
- **Source hashes (bridge/CS2MCP.Bridge/):**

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

- **What t26's read-only regression checked (corrected per t24 B4):** `GET /mods/contracts` 200 read-only; `POST /mods/contracts` 405; `GET /rail/graph` and `/rail/snap/candidates` unchanged; `/power/line/precheck` 13 read-only POSTs (including F1 regressions and e=0 baselines); census/status/state/services/tools hashes unchanged pre/post. **t26 did not call `/rail/node/move` or `/rail/node/move/undo`.** No writes, no line built, no rail moved, no save/Mod changed.
- **What t22's independent review separately checked:** same D0F81 bytes/PID35232/frame10406234; its own read-only probes of `POST /rail/node/move/undo` `{}`/`dryRun:true` → 404 `JOURNAL_NOT_FOUND` and `dryRun:false`/`confirm:false` → 400 `CONFIRM_REQUIRED`; precheck F1 probes; contracts GET/POST; pre/post read-only hashes unchanged. **t22 performed undo gate probes only, not a real undo write; real undo restore evidence is t9 and t14 (J1).**
- **Historical before-final:** t14 build `2A73…` (had F1), t19 build `F13D…` (fixed F1), t20/t21 build `A396…` (had G1 manifest), final t26 build `D0F81…` (fixed G1). The t26-backup contains the old t20 `A396…` DLL/PDB (not part of the release).

## What these reports do and do not prove

- They are independent verification reports written by a separate verifier/reviewer where stated; implementation reports are marked as such. Their verdicts apply to the exact build/source hashes and game snapshot recorded in each report, not to arbitrary installs, saves, game versions or future changes.
- They do **not** prove native acceptance of a power line (none was built by the precheck work), native power flow/pathfinding for census models, enforced Mod gating, or safety of TTE/Fiscal/helper writes. See [README.md](../../README.md#explicitly-not-verified-not-enforced-or-not-implemented).
- Raw evidence bundles, logs, DLL/PDB binaries, PRE save files and backups are deliberately not in this repository; `.gitignore` excludes those artifacts. The copied reports retain references to their original evidence-bundle names as provenance only.
- Historical tracked reports elsewhere in the repository (`evidence/`, `analysis/`, `docs/`) were redacted in the t27 worktree pass for personal paths, private save names and private custom city names (see [docs/OPEN-SOURCE-RELEASE-CHECKLIST.md](../OPEN-SOURCE-RELEASE-CHECKLIST.md)); technical content and historical hashes are otherwise retained. This worktree pass is awaiting t28 re-audit; it does not clean git history (B2).
