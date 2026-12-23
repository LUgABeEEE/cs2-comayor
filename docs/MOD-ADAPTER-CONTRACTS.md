# Versioned Mod adapter contract — `GET /mods/contracts`

**Status in this release: phase-1 read-only diagnostic, not enforced.** Do not describe it as an enforced version lock or as having blocked any write. The module was implemented in t20, found a manifest blocker (G1) in t21, fixed in t25, and independently re-tested in t26 (PASSED). The final reviewed build is `CS2MCP.dll` `D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D` (1,859,072 B) with game version `1.7.0f1 (1452.d68f) [6384.36357]`. See [docs/evidence/README.md](evidence/README.md) and [docs/evidence/INDEPENDENT-REVIEWS.md](evidence/INDEPENDENT-REVIEWS.md).

## What it is

`GET /mods/contracts` is a read-only route implemented in `bridge/CS2MCP.Bridge/RequestHandlers.ModContracts.cs` (source SHA-256 `A87EC370…D988E`). It compares a versioned, embedded manifest against:

- the **loaded** TTE/Fiscal/LaneSystem assemblies (`AppDomain.CurrentDomain.GetAssemblies()`, already-loaded only — no `Assembly.Load`/`LoadFrom`),
- their on-disk candidates under `%LocalLow%/.cache/Mods/pdx_mods/*/…` and `%LocalLow%/Mods/*/…` (byte-exact SHA-256 and size),
- the exact game version from `%LocalLow%/version`,
- the display version from a candidate's sibling `mod.json` or `Logs/Modding.log`,
- required type names from each tested Mod's declared `assemblyContract.requiredTypes`.

It does **not** write files, change ECS/game/Mod state, instantiate Mods, call Mod methods, enqueue tools or enforce gates. POST returns `405 {"error":"/mods/contracts is read-only; use GET"}`. The response is uncached (`cacheControl:"no-store"`), runs a fresh read-only probe per request, and is HTTP 200 diagnostics even if the manifest is malformed (`ok:false`, `errorCode:"MANIFEST_INVALID"`, `readOnly:true`).

- **Manifest (source):** [`bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json`](../bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json) — 11,009 B, SHA-256 **`B3703764E016DDA801B998E8D0DB46C74280CA2A3AD4E23DF242E67BA2C310A7`**.
- **Embedded resource:** `CS2MCP.mod-adapter-manifest-v1.json` (via the csproj `EmbeddedResource` item); t26 verified the embedded text equals the source file byte-for-byte, 11,009 UTF-8 bytes.
- **Schema:** `cs2mcp/mod-adapter-manifest-v1` (`manifestVersion` `1.0.0`); **response schema:** `cs2mcp/mods-contracts-v1`.
- **Manifest override (test/operations only, unsigned):** env `CS2MCP_MOD_MANIFEST_PATH`, else `%LocalLow%/Mods/CS2MCP/mod-adapter-manifest-v1.json` if present, else the embedded resource. The response reports `manifest.source` and `manifest.sha256`; never treat an override-derived state as authorization.

## Current live result (t26 final build; also re-checked by t22)

`GET /mods/contracts` → HTTP 200, 34,627 B (timestamp fields vary), `ok:true`, `readOnly:true`, `errors:[]`, `warnings:3`:

```json
{
  "manifest": {"schema":"cs2mcp/mod-adapter-manifest-v1","manifestVersion":"1.0.0","sha256":"b3703764e016dda801b998e8d0db46c74280ca2a3ad4e23df242e67ba2c310a7","loaded":true,"source":"embedded-resource:CS2MCP.mod-adapter-manifest-v1.json"},
  "game": {"versionFull":"1.7.0f1 (1452.d68f) [6384.36357]","matchesTested":true},
  "enforcement": {"active":false,"writesEnforced":false,"readsEnforced":false,"phase":"diagnostic-only"},
  "summary": {"adaptersTotal":5,"supported":0,"unverified":2,"incompatible":0,"disabled":3,"writesEnabled":[],"readsAllowedUnverified":["tte","fiscal"],"incompatibleAdapters":[],"nativeCoreUnaffected":true,"enforcementActive":false}
}
```

Every adapter's `gate` / `endpointGates` says `"enforcement":"diagnostic-only-not-enforced"`. `warnings` contains the phase-1 diagnostic-only notice and one `unverified` warning per TTE/Fiscal.

### Adapter states

| Adapter | Manifest intent | Live status | Why |
|---|---|---|---|
| `tte` — Traffic Tool Essentials 4.2.0 | implemented + enabled; 1 tested Mod + 1 dependency | **`unverified` / `MOD_CAPABILITY_UNVERIFIED`** | Pass 12 checks (mod loaded/version 4.2.0, assembly 4.2.0.0, info 4.2.0, file 4.2.0.0, product 4.2.0, SHA-256 `61477c5a…3F07`/3,969,024 B, required types 5/5, LaneSystem 0.0.17.0/0.0.17 SHA `f5d64456…D9D4`, game version); only failures are soft: `capability_fingerprint` not captured (expected/actual null) and `evidence_verified` pending. |
| `fiscal` — Fiscal Overhaul 1.3.3 | implemented + enabled; 1 tested Mod | **`unverified` / `MOD_CAPABILITY_UNVERIFIED`** | Pass 10 checks: display version 1.3.3 (`Logs/Modding.log`), loaded assembly 1.0.0.0 / info `1.0.0+cc34c96…`, SHA-256 `ae9884b6…6EAD`/209,920 B, required types **10/10 found** (`typesReadable:true`), game version; soft-only: fingerprint not captured and evidence pending. **No longer `incompatible`** after t25 fixed the manifest. |
| `roadBuilder` | `implemented:false`, disabled/deferred | `disabled` / `ADAPTER_DISABLED` | Not probed; reads/writes false. |
| `advancedLineTool` | `implemented:false`, disabled/deferred | `disabled` / `ADAPTER_DISABLED` | Not probed; reads/writes false. |
| `treeController` | `implemented:false`, disabled/deferred | `disabled` / `ADAPTER_DISABLED` | Not probed; reads/writes false. |

There are also six `nonAdapterRegistry` entries (Move It, Anarchy, Better Bulldozer, Auto Bus Lines, TimeWeatherAnarchy, ExtraLandscapingTools) which are **not** adapters and have no gate.

### Current TTE/Fiscal contract details

- **TTE** `testedMods`: id/assembly `C2VM.TrafficToolEssentials`, `modVersion` 4.2.0, `assemblyVersion` 4.2.0.0, `informationalVersion` 4.2.0, sha256 `61477c5a6256d96dae0e54cce0d46f29edb46a5aa5c2071b43102f9c249b3f07`, bytes 3,969,024. `assemblyContract.requiredTypes` (5): `C2VM.TrafficToolEssentials.Mod`, `…Components.CustomTrafficLights`, `…Components.CustomPhaseData`, `…Systems.TrafficLightSystems.Initialisation.PatchedTrafficLightInitializationSystem`, `…Systems.TrafficLightSystems.Simulation.SyncGroupSystem`. Dependency: `C2VM.CommonLibraries.LaneSystem`, assembly 0.0.17.0, info 0.0.17, sha256 `f5d6445656509f413e80f5ff15fdc0371ce9364aad1bb94500964cf25298d9d4`, 11,264 B.
- **Fiscal** `testedMods`: id/assembly `FiscalOverhaul`, `modVersion` 1.3.3 (from enabled-mods `Logs/Modding.log` line), `assemblyVersion` 1.0.0.0, `informationalVersion` `1.0.0+cc34c96a1fc2037718527c7fb3c026640f818761`, sha256 `ae9884b6e8cb2b0e55f4785b8536cec5c19dff4ad40b5d67bf1edd1203346ead`, bytes 209,920. `assemblyContract.requiredTypes` (10): `FiscalOverhaul.TaxRatesSystem`, `…TaxEngineSystem`, `…DistrictBudgetSystem`, `…ServiceUpkeepSystem`, `…DistrictServiceBudgetSystem`, `…DensityTaxState`, `…TaxRateResolver`, `…Logic.TaxRateModel`, `…Logic.TaxRateTable`, `…Logic.TaxLimits`.
- **Fingerprints:** both `expectedDigest:null`, `actualDigest:null`, `status:"not_captured"`, `collectorImplemented:false`; the `cs2mcp-capfp-1` collector is not implemented in this phase, so no digest is computed or invented.

## Status semantics (only four values)

| Status | Meaning | Target-policy reads/writes in payload (NOT enforced) |
|---|---|---|
| `disabled` | Adapter is disabled/deferred in the manifest, or its enabled main Mod assembly is not loaded (`MOD_NOT_LOADED`). | blocked / blocked |
| `incompatible` | A hard check failed: probe failure, ambiguity, missing/mismatched version/hash, missing required types, dependency missing/mismatch, game-version mismatch, or fingerprint expected/actual mismatch. Fail-closed. | blocked / blocked |
| `unverified` | All hard checks pass, but at least one tested Mod has no valid captured+matched capability digest or verification is not signed off (`verification.status != "verified"`). | reads `allowed_unverified` if policy allows; writes blocked — **target contract only, not enforced** |
| `supported` | Every hard check passes **and** every tested Mod has a valid 64-hex `expectedDigest` **and** runtime `actualDigest` exactly equals it **and** `verification.status == "verified"`. | allowed / allowed — target contract only; **`enforcement.active` remains false** |

**Achievability today:** the runtime probe always emits an empty `actualCapabilityDigests` object (no collector); the embedded manifest has `expectedDigest:null` and `verification.status:"pending"`. Therefore no real adapter can become `supported` in this build. A `supported` result is reachable only with a synthetic probe in compiled-function fixtures, and even then `enforcement.active=false`.

**Checks evaluated per enabled adapter:** `adapter_enabled`, `mod_loaded` (exactly one loaded assembly with expected simple name), `mod_version` (display-version evidence, exact string), `assembly_version` (ordinal exact), `informational_version` (full string exact, no prefix), `file_version`/`product_version` (auxiliary; unavailable is not a pass), `sha256` (byte-exact + size; unique candidates or identical hash; ambiguous different hashes → `MOD_PROBE_AMBIGUOUS`), `assembly_contract` (all required type names present in loaded type metadata), `capability_fingerprint`, dependency `version` + `sha256`, `game_version` (full exact string), `evidence_verified`. Missing/multiple loaded assemblies, unreadable types, missing required types, mismatches and malformed/invalid manifest all fail closed (no `supported`, no write auth).

## Phase-1 limits and known gaps

1. **Not enforced.** `enforcement.active=false`, `writesEnforced=false`, `readsEnforced=false`; existing `/tte/*` and `/fiscal/*` handlers keep their previous behaviour. `/mods/contracts` does not intercept or block any route. `gate.writes=blocked` / `ready.writes=false` are target-contract descriptions only.
2. **Diagnostic only, not an authorization.** `GET ok:true` means the diagnostic ran, not that an adapter is compatible/supported. Read `summary`, per-adapter `status`/`reasonCode`/`checks`, and `enforcement`; `unverified` is not “safe to write”.
3. **Loaded-bytes binding gap.** For TTE/Fiscal in the live game, `Assembly.Location` is empty/null. The checker verifies the disk candidate SHA-256 + loaded assembly identity/version + loaded type metadata, not a hash of the raw in-memory assembly image. Before future enforcement, strengthen provenance/TOCTOU handling (auto-update while loaded, duplicate copies) and sign/pin the manifest.
4. **Unsigned manifest and override path.** The embedded manifest is not digitally signed; `CS2MCP_MOD_MANIFEST_PATH` / LocalLow override is operator-controlled and unsigned. The response reports source/SHA. Runtime `actualDigest` is always empty, so an override still cannot make a real adapter `supported`, and nothing is enforced.
5. **Malformed-manifest HTTP path not live-tested via env restart.** `MANIFEST_INVALID` / invalid JSON / wrong schema / missing overrides were verified through the compiled pure evaluator and reflection fixtures (t21/t26), not by restarting the live game with a bad env override.
6. **Display-version heuristic.** `ModContractsActualDisplayVersion` uses the first candidate with a matching sibling `mod.json` id, otherwise the last matching enabled-mods line in `Logs/Modding.log`; current TTE/Fiscal have one candidate each. With multiple candidates, prefer the hash-resolved candidate in a future revision.
7. **Error envelope consistency.** `POST /mods/contracts` returns the minimal bridge `{"error":"/mods/contracts is read-only; use GET"}` (405), not the structured `{ok:false,code,...}` envelope.
8. **No real-mod writes were exercised** for this contract work; t20/t21/t25/t26 and t22 all stayed read-only.

## Fix history (do not erase the blocker)

- **t20:** implemented the route and manifest (10,997 B, SHA `13C156FB…B5DB`); selftest passed 49/49 but used manifest-derived type names for part of its check.
- **t21:** independent verification FAILED on **G1**: live Fiscal evaluated `incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH` because the manifest listed `FiscalOverhaul.TaxRateTable` and `FiscalOverhaul.TaxLimits` instead of the real `FiscalOverhaul.Logic.TaxRateTable` and `FiscalOverhaul.Logic.TaxLimits`. Evaluator fail-closed behaviour was correct (no false `supported`); the manifest data was wrong.
- **t25:** changed **only the manifest** (two strings → `B3703764…C310A7`, 11,009 B); independently enumerated real DLL metadata (TTE 1,775 types, Fiscal 130) and ran real-data fixtures (59 passed / 0 failed); all 5 TTE and 10 Fiscal required types exist; the old top-level names do not.
- **t26:** refrozen/rebuilt/redeployed/re-tested independently: embedded manifest equals source; live Fiscal is now `unverified` with `assembly_contract true found10 missing0`; 21/21 fixtures pass (wrong type name, missing type, version drift, SHA zeros, dependency drift, missing loaded Mod, fingerprint mismatch, bad manifest/schema, synthetic-supported still non-enforcing); read-only regressions on rail/undo/power precheck/census also pass. Report SHA-256 `531E17AA…434E`.
- **t22:** independent review PASSED, bound to the t26 final bytes (`D0F81E…BF4D`) and live PID 35232 / frame 10406234; no remaining blocker. Non-blocking observations retained above.

## Manifest shape and maintenance rules

Top-level fields include `schema`, `manifestVersion`, `gameVersion.testedFull`, `identityPolicy`, `adapters[]`, `nonAdapterRegistry[]`. Each enabled adapter has `key`, `displayName`, `decision`, `implemented`, `enabledByDefault`, `status`, `testedMods[]`, `dependencies[]`, `endpoints`, `fallback`, `verification`, `license` and `capabilities`. Key per-Mod fields: `id`, `name`, `assemblyName`, `modVersion`, `assemblyVersion`, `informationalVersion`, `fileVersion`, `productVersion`, `sha256`, `bytes`, `sourcePathCandidates`, `assemblyContract.requiredTypes`, `capabilityFingerprint{algorithm,contractVersion,expectedDigest,requiredSurface}`. `identityPolicy` is exact/no-prefix/no-force/requires fingerprint/game-version/verification.

To support a new Mod version later (not done in this release):

1. Obtain the exact tested package (do not modify the Mod). Record version, assembly/file/product/informational versions, byte size and SHA-256 for the main assembly and every loaded dependency.
2. Enumerate the **actual loaded assembly metadata** independently (not from the manifest) and update `requiredTypes` to the real full names. Never derive expected types only from the same manifest under test.
3. Implement/run the separately reviewed `cs2mcp-capfp-1` collector; capture expected/actual capability digests and attach signed-off verification evidence. Keep expected and actual digests null until then.
4. Update the manifest, rebuild with `SkipDeploy=true`, confirm embedded-resource bytes/hash equal the source manifest, and run the compiled evaluator's failure fixtures + a fresh read-only live `GET /mods/contracts`.
5. Only after those pass, update the release evidence/support claims. Future handler enforcement (P2) requires its own task and explicit gates; it is not provided by editing this manifest.

**Evidence index:** [t20 implementation](evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md) · [t21 verification (G1)](evidence/MOD-CONTRACTS-T21-VERIFY.md) · [t25 fix](evidence/RAIL-SURGEON-T25-FIX-G1.md) · [t26 retest](evidence/MOD-CONTRACTS-T26-G1-RETEST.md) · [independent review summary](evidence/INDEPENDENT-REVIEWS.md).

## References

- [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) — TTE/Fiscal are third-party Mods, not bundled or relicensed; TTE had no detected license grant; Fiscal license not audited here; no code/binary redistribution.
- [docs/API-REFERENCE.md](API-REFERENCE.md) — `/mods/contracts` in the read-only API index.
- [README.md](../README.md) — release snapshot and explicit non-enforcement statements.
