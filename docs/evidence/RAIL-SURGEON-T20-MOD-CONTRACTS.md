<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T20-MOD-CONTRACTS.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t20 — Mod 适配器版本契约只读检查器（`GET /mods/contracts`）实现与自测证据

- 任务：t20（work；依据 t17 `MOD-ADAPTER-VERSION-CONTRACT-SPEC.md` 第一阶段只读检查器）
- 执行者：bridge-mod-engineer
- attempt_id：f3adb3e6-6543-4004-847e-96cfa66772f9
- 日期：2026-12-23（Asia/Shanghai）
- 结论：已新增独立 `RequestHandlers.ModContracts.cs` 与内嵌版本化 manifest，`SkipDeploy` 构建 **0 warning / 0 error**；纯函数契约自测 **49 passed / 0 failed**。真实 TTE 4.2.0 / Fiscal 1.3.3 在真实盘上哈希/版本/依赖/契约检查匹配，但 `expectedDigest=null`、`verification.status=pending` → **status=unverified，绝不 supported**；`enforcement.active=false`，**本阶段不拦截/不改变任何既有 `/tte/*` `/fiscal/*` 写入行为**。新 DLL 未部署、未重启；未修改任何第三方 Mod/游戏/存档。

## 1. 改动文件

| 文件 | 变更 | 最终 SHA-256 |
|---|---|---|
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.ModContracts.cs` | **新增** 90,895 B：manifest 读取、真实只读 probe、纯 `ModContractsEvaluate`、`GET /mods/contracts` handler | `A87EC370FF1C9841259B2FC9D00F83357CECBA2EB953F5304FEB87FABAFD988E` |
| `cs2-comayor/bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json` | **新增** 10,997 B：正式 schema `cs2mcp/mod-adapter-manifest-v1` manifest（TTE/Fiscal testedMods+deps+endpoints+verification pending；3 个 disabled adapters；6 个 nonAdapterRegistry） | `13C156FBCFD17064A310798C52ED1DC2B0BBA72AE4EBA6E32CBDB11DE470B5DB` |
| `cs2-comayor/bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj` | 新增 `<EmbeddedResource Include="mod-adapter-manifest-v1.json" LogicalName="CS2MCP.mod-adapter-manifest-v1.json" />`（只读内嵌资源） | `FC761C49A35509D8DC75A5A7BD0F4FCA7690E10298F632D73FF8DC27C0175423` |
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.cs` | `Handle` switch 仅新增 1 个 case：`case "/mods/contracts": return GetModContracts(request);` | `A3CF8E9FA41B18469B1029027D7E624239A64EC877524C9338F13ED8ED4FEE97` |
| `cs2-comayor/bridge/CS2MCP.Bridge/HttpBridgeServer.cs` | `IsMutatingPath` 增加 `if (path == "/mods/contracts") return false;`（只读白名单；`/mods/status` 与其它既有规则未动） | `5A4470C7C147704E04235515831795FFDD60F495A7007882E7EE04D895305E70` |

未修改 t18 的 `RequestHandlers.PowerGrid.Precheck.cs`、mods 本体、`ModHost.cs`、`ModTte.cs`、`ModFiscal.cs` 或任何既有写入口逻辑；未修改 `RequestHandlers.ModHost.cs` 的 `/mods/status`。已检查工作树，与 t18 文件错开。

## 2. `GET /mods/contracts` 实现

- **只读/方法**：handler 仅接受 GET（非 GET → 405 `/mods/contracts is read-only; use GET`）；`IsMutatingPath("/mods/contracts")=false`（反射验证）；任何 GET 都返回 200 诊断 JSON（即使 manifest 坏也返回结构化 `ok:false,errorCode:"MANIFEST_INVALID"`，不 500）。`cacheControl:"no-store"`，每次重新只读 probe/evaluate（`cache.enabled=false`）。
- **manifest 加载**：
  1. 环境变量 `CS2MCP_MOD_MANIFEST_PATH`（测试/运维显式覆盖；文件不存在则 manifest 错误，不静默忽略）；
  2. 否则 `%LocalLow%/Mods/CS2MCP/mod-adapter-manifest-v1.json` 若存在；
  3. 否则构建 DLL 内嵌资源 `CS2MCP.mod-adapter-manifest-v1.json`（正式默认）。
  响应 `manifest{schema,manifestVersion,sha256,loaded,source,loadedAt}`；内嵌 manifest 为 10,997 B，SHA-256 `13C156FB…B5DB`。`schema` 必须精确等于 `cs2mcp/mod-adapter-manifest-v1`，否则 `MANIFEST_INVALID`。
- **运行时只读 probe（`ModContractsBuildProbe`，不写文件/不加载程序集/不实例化 Mod）**：
  - 真实游戏版本：读 `%LocalLow%/version` 首行 → `1.7.0f1 (1452.d68f) [6384.36357]`（`source:"%LocalLow%/version"`）；与 manifest `gameVersion.testedFull` 精确比较。
  - 已加载程序集：只遍历 `AppDomain.CurrentDomain.GetAssemblies()`，只挑 manifest `testedMods/dependencies` 所需的 simpleName（TTE/Fiscal/LaneSystem）；读取 `GetName().Version`、`AssemblyInformationalVersionAttribute`、`AssemblyFileVersionAttribute`、`Assembly.Location`（可为空）、`IsDynamic`、`ModuleVersionId`、`GetTypes()` 类型全名（`typesReadable`，ReflectionTypeLoadException 记录）。**绝不调用 Assembly.Load/LoadFrom、绝不调用 Mod 成员/静态构造**。
  - 盘上候选：只展开 manifest `sourcePathCandidates` 中允许的根 `%LocalLow%/.cache/Mods/pdx_mods/*/…` 与 `%LocalLow%/Mods/*/…`（拒绝 `..` 和任意根）；对发现的文件重算字节数、SHA-256、mtime、`FileVersionInfo` 的 FileVersion/ProductVersion，并读取同目录 `mod.json` 的 id/version（若存在）。`Assembly.Location` 非空时额外作为候选参与哈希（必须同样匹配）。
  - 显示版 modVersion 佐证：优先 `mod.json`（TTE 真实 `125342_22/mod.json` id `C2VM.TrafficToolEssentials` version `4.2.0`）；否则读取 `Logs/Modding.log` 最后一个 Enabled Mods 列表中的 `- <name> v<version> (<id>)` 行（Fiscal `Fiscal Overhaul: Economy and UI v1.3.3`）。
  - 实际能力摘要：`actualCapabilityDigests` 在运行时**故意为空**——t17 的 `cs2mcp-capfp-1` collector 是后续独立任务，本阶段不计算也不编造任何 digest；`capabilityFingerprint.actualDigest=null,digestComputedAt=null,status:"not_captured"`（真实 manifest expectedDigest 为 null 时）。`capabilityFingerprint.collectorImplemented=false` + note 说明。
- **纯函数 `ModContractsEvaluate(manifestJson, probeJson)`**：不做任何 I/O/ECS，只用 Newtonsoft JObject/JArray 计算，测试可直接注入任意 manifest/probe JSON。Probe JSON 内部 schema 在文件头 XML 注释中说明（probeStatus/gameVersionFull/loadedAssemblies/diskFiles/moddingLogVersions/actualCapabilityDigests）。
- **响应 schema `cs2mcp/mods-contracts-v1`**（顶层）：`ok,schema,readOnly:true,generatedAt,cacheControl:"no-store",bridge{version,assemblyVersion,informationalVersion,processId},manifest{...},identityPolicy{versionMatch:"exact-string",hash:"sha256-exact-bytes",requireModVersionExact:true,requireAssemblyVersionExact:true,requireInformationalVersionExact:true,requireAssemblyContract:true,requireCapabilityFingerprint:true,requireGameVersion:true,requireTestedVerification:true,allowPrefix:false,allowPrefixOrRange:false,force:false,forceAllowed:false,allowUnverifiedReads},enforcement{active:false,writesEnforced:false,readsEnforced:false,phase:"diagnostic-only",note},game{versionFull,short,source,testedFull,matchesTested},adapters[],nonAdapterRegistry[],summary{adaptersTotal,supported,unverified,incompatible,disabled,writesEnabled[],readsAllowedUnverified[],incompatibleAdapters[],nativeCoreUnaffected:true,enforcementActive:false},warnings[],errors[]`。
- **每个 adapter**：`key,displayName,decision,status,ready{reads,readsPolicy,writes},reasonCode,statusReasons[],expected{gameVersion,mods[{id,modVersion,assemblyName,assemblyVersion,informationalVersion,fileVersion,productVersion,bytes,sha256}],dependencies[],contractVersion,fingerprint{algorithm,expectedDigest},endpoints{read,write},capabilities},actual{observedAt,game,mods[{id,assemblyName,loaded[],matchedLoadedAssemblies,disk{expectedSha256,expectedBytes,candidates[{path,bytes,sha256,mtimeUtc,match}],resolvedPath,resolvedSha256,bytes,mtimeUtc},modVersionEvidence{version,source},assemblyContract{requiredTypesFound,requiredTypesMissing,typesReadable}}],dependencies[],assemblyContract,fingerprint{algorithm,actualDigest,durationMs,captured}},checks[],capabilityFingerprint{contractVersion,algorithm,expectedDigest,actualDigest,digestComputedAt,status,evaluateMs,collectorImplemented,note},license,testedEndpoints{read,write},endpointGates[],gate{reads,writes,blockedHttpStatus,blockedCode,degradeTo:"native-core",nativeCoreRoutesUnaffected:true,nativeAlternatives[],enforcement:"diagnostic-only-not-enforced",note},nextActions[],evidence[],evaluatedAt,evaluateDurationMs,cache`。

### 状态判定（与 t17 §4.3 对齐）

1. `disabled`：manifest `implemented=false/enabledByDefault=false/status=disabled/decision deferred|manual_only|rejected` → `ADAPTER_DISABLED`（reads/writes false，target gate blocked）。enabled 但主 Mod 未加载 → `disabled`,`reasonCode:"MOD_NOT_LOADED"`（reads/writes false，target writes blocked 503/MOD_NOT_LOADED）；多个同名已加载主程序集 → `incompatible`,`MOD_PROBE_AMBIGUOUS`。
2. `incompatible`（collect 全部失败原因，按优先级取首要 reasonCode）：`MOD_CONTRACT_PROBE_FAILED`(503) > `MOD_PROBE_AMBIGUOUS`(409) > `MOD_VERSION_UNSUPPORTED` > `MOD_SHA256_MISMATCH` > `MOD_DEPENDENCY_MISMATCH` > `MOD_GAME_VERSION_UNSUPPORTED` > `MOD_ASSEMBLY_CONTRACT_MISMATCH` > `MOD_FINGERPRINT_MISMATCH`。reads/writes false。
   - `mod_version`：mod.json/Modding.log 佐证 version 与 manifest `modVersion` **ordinal 精确相等**；无佐证 fail-closed。
   - `assembly_version` / `informational_version`：与 loaded assembly 的完整字符串 ordinal 精确相等（禁止前缀/截断；Fiscal 必须整串 `1.0.0+cc34…`）。`file_version`/`product_version` 为辅助：loaded 属性缺失时回退到已解析盘上候选的 FileVersionInfo；若仍为 null 则 pass=null（不当作通过亦不判失败），非 null 不等则失败。
   - `sha256`：`bytes`+`sha256` 精确匹配；无候选→`MOD_SHA256_MISMATCH`（detail no candidate）；同名多候选哈希不同→`MOD_PROBE_AMBIGUOUS` fail-closed；多候选全部同哈希同大小→接受并记录。
   - 依赖（LaneSystem）：已加载恰好 1 个简单名 + `assemblyVersion`/`informationalVersion` 精确 + 盘上字节/哈希精确；缺/不符→`MOD_DEPENDENCY_MISMATCH`（歧义→`MOD_PROBE_AMBIGUOUS`）。
   - `assembly_contract`：`requiredTypes` 全部存在于 loaded 主程序集 `typeNames`；缺失→`MOD_ASSEMBLY_CONTRACT_MISMATCH`；类型元数据不可读→`MOD_CONTRACT_PROBE_FAILED`。
   - `capability_fingerprint`：expectedDigest 为 null → check `pass:null, code:MOD_CAPABILITY_UNVERIFIED`, status `not_captured`；expectedDigest 非 null 但非 64 位小写 hex、actualDigest 缺失或不等 → `incompatible,MOD_FINGERPRINT_MISMATCH`；相等→pass true,status match（仅此仍不够 supported）。
3. `unverified`：全部身份/契约/依赖/游戏版本检查通过，但 expectedDigest null/未采集或 `verification.status != "verified"` → `MOD_CAPABILITY_UNVERIFIED`。`ready.reads = allowUnverifiedReads`（manifest `identityPolicy.allowUnverifiedReadsDefault` 与构建常量都为 true）；`ready.writes=false`；target gate `reads:"allowed_unverified",writes:"blocked",blockedHttpStatus:409,blockedCode:"MOD_CAPABILITY_UNVERIFIED"`。
4. `supported`：所有检查通过 **且** expectedDigest 合法 64hex **且** actualDigest 精确相等 **且** verification.status=="verified" → reads/writes 目标允许；`summary.writesEnabled` 才出现 key。**当前真实 embedded manifest 对 TTE/Fiscal 的 expectedDigest=null、verification.status="pending"，因此真实结果永远不可能是 supported。**

### 本阶段不 enforce（重要声明）

- 响应顶层 `enforcement:{active:false,writesEnforced:false,readsEnforced:false,phase:"diagnostic-only",note:"DIAGNOSTIC ONLY (phase 1): this endpoint does not enforce any Mod gate. Existing /tte/* and /fiscal/* read and write handlers keep their current behavior; gate/ready/endpointGates describe the target contract and are NOT active enforcement."}`；每个 adapter `gate.enforcement`、`endpointGates[].enforcement` 均为 `diagnostic-only-not-enforced`；summary `enforcementActive:false`。
- 未改 `/tte/*`、`/fiscal/*`、Dispatcher 或 ModHost 任何逻辑。**不得宣称 t20 已阻止/拦截任何现有写入**；gate/ready/endpointGates 仅为后续 P1 强制门禁的目标合同诊断。`/mods/contracts` 仅只读观测，不调用任何 Mod 方法、不改变任何 Mod/游戏状态。

## 3. 验证

### 3.1 构建

```
dotnet build cs2-comayor/bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj -p:SkipDeploy=true
```
- SDK 8.0.428 `<user-home>\.dotnet\dotnet.exe`（DOTNET_ROOT 设置）。
- **exit 0，0 个警告，0 个错误**。日志 `rail-surgeon-t20-build.log`。
- 最终 `bin/Debug/CS2MCP.dll` **1,859,072 B**，2026-12-23T14:24:16，SHA-256 `A3966E7FA916DC8CDD9A973701DAC56F2328CB7134CCE4B9BA26666BFC3A0244`；PDB 同步。**未复制到 Mods。**
- live Mod 仍为 t18 构建 `F13D99AA9CA63D96586BC8F25D1353EC88CD2E9DB5F6C254DAEA1BA57F9C5CD3`（2026-12-23T14:17:33）；本轮未部署、未重启。

### 3.2 反射/路由验证（`rail-surgeon-t20/route-selftest.log`，针对最终 DLL `A396…0244`）

- `IsMutatingPath("/mods/contracts")=False`；`/mods/status=False`；`/power/line/precheck=False`；`/rail/node/move=True`；`/rail/graph=False`。
- `GetModContracts`、`ModContractsEvaluate`、`ModContractsBuildProbe`、`ModContractsLoadManifest`、既有 `GetModsStatus`、`PowerLinePrecheck` 均 present=True。
- 程序集资源 `CS2MCP.mod-adapter-manifest-v1.json` 存在；内嵌 manifest 可经 `ModContractsLoadManifest` 读出 10,997 字符，source=`embedded-resource:CS2MCP.mod-adapter-manifest-v1.json`。

### 3.3 真实文件/身份评估（`rail-surgeon-t20/selftest.ps1` → `selftest.log`，49 passed / 0 failed）

selftest 直接加载最终 Debug DLL，经反射调用真实 `ModContractsLoadManifest` 与 `ModContractsBuildProbe`：

- probe 真实读到 `%LocalLow%/version` = `1.7.0f1 (1452.d68f) [6384.36357]`；真实盘上发现：
  - `C2VM.TrafficToolEssentials.dll` 3,969,024 B，SHA-256 `61477c5a6256d96dae0e54cce0d46f29edb46a5aa5c2071b43102f9c249b3f07`，同目录 mod.json id `C2VM.TrafficToolEssentials` version `4.2.0`，FileVersion `4.2.0.0`，ProductVersion `4.2.0`；
  - `C2VM.CommonLibraries.LaneSystem.dll` 11,264 B，SHA-256 `f5d6445656509f413e80f5ff15fdc0371ce9364aad1bb94500964cf25298d9d4`，FileVersion `0.0.17.0`，ProductVersion `0.0.17`；
  - `FiscalOverhaul.dll` 209,920 B，SHA-256 `ae9884b6e8cb2b0e55f4785b8536cec5c19dff4ad40b5d67bf1edd1203346ead`，无 mod.json，FileVersion `1.0.0.0`，ProductVersion `1.0.0+cc34c96a1fc2037718527c7fb3c026640f818761`；
  - Modding.log 解析出 `Traffic Tool Essentials=4.2.0 (125342)`、`Fiscal Overhaul: Economy and UI=1.3.3 (166297)`。
- **已加载程序集身份**：selftest PowerShell 进程本身不含游戏 Mod；loadedAssemblies 注入的是本轮只读 `GET /mods/status` 观测到的真实运行值（TTE assemblyVersion `4.2.0.0` / informationalVersion `4.2.0`、LaneSystem `0.0.17.0`/`0.0.17`、Fiscal `1.0.0.0`/`1.0.0+cc34c96a1fc2037718527c7fb3c026640f818761`，location 均为空）；typeNames 使用真实 DLL 中用 ilspycmd 核对存在的 requiredTypes（TTE 5 个：Mod/Components.CustomTrafficLights/Components.CustomPhaseData/…PatchedTrafficLightInitializationSystem/…SyncGroupSystem；Fiscal 10 个：TaxRatesSystem/TaxEngineSystem/DistrictBudgetSystem/ServiceUpkeepSystem/DistrictServiceBudgetSystem/DensityTaxState + struct TaxRateResolver + Logic.TaxRateModel/TaxRateTable/TaxLimits；已用 ilspycmd 类型清单确认全部存在，TaxRateResolver 为 struct）。真实游戏进程内 `ModContractsBuildProbe` 会从 AppDomain 自己取到相同 loaded 身份/类型。
- 真实评估结果（embedded manifest + 真实盘 probe + 真实身份注入）：
  - `summary:{adaptersTotal:5,supported:0,unverified:2,incompatible:0,disabled:3,writesEnabled:[],readsAllowedUnverified:["tte","fiscal"],enforcementActive:false}`；`enforcement.active=false,writesEnforced=false,readsEnforced=false`；`game.matchesTested=true`。
  - **TTE**：`status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED"`；checks 全部身份通过：`mod_version`(4.2.0 via mod.json)、`assembly_version`(4.2.0.0)、`informational_version`(4.2.0)、`file_version`(4.2.0.0)、`product_version`(4.2.0)、`sha256`(61477c…b3f07)、`dependency:C2VM.CommonLibraries.LaneSystem:version`(0.0.17.0/0.0.17) 与 `:sha256`(f5d644…d9d4)、`game_version`、`assembly_contract`(5 requiredTypes)；`capability_fingerprint` pass=null code=MOD_CAPABILITY_UNVERIFIED，`capabilityFingerprint.status:"not_captured", expectedDigest:null, actualDigest:null`；`evidence_verified` pass=false actual=`pending`。ready reads=true allowed_unverified/writes=false；target gate reads=allowed_unverified writes=blocked blockedHttpStatus=409 blockedCode=MOD_CAPABILITY_UNVERIFIED，enforcement=diagnostic-only-not-enforced。
  - **Fiscal**：`status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED"`；`mod_version`=1.3.3 via Modding.log；assemblyVersion1.0.0.0/infoVersion 完整 `1.0.0+cc34…8761`；SHA-256 ae9884…6ead；assembly_contract(10 types)、game_version 通过；fingerprint not_captured、evidence pending；ready reads=true allowed_unverified/writes=false；target gate writes blocked。
  - **disabled**：roadBuilder/advancedLineTool/treeController `status:"disabled", reasonCode:"ADAPTER_DISABLED", ready.reads=false,writes=false`；nonAdapterRegistry 6 条保留（MoveIt 自研 native/manual GUI 等）。

### 3.4 纯函数契约失败/边界测试（同 selftest.log，全部 PASS）

| 测试 | 结果 |
|---|---|
| TTE modVersion 改为 4.2.1 | incompatible `MOD_VERSION_UNSUPPORTED`，mod_version pass=false，reads/writes false |
| TTE assemblyVersion 改为 4.2.0.1 | incompatible `MOD_VERSION_UNSUPPORTED`，assembly_version false |
| TTE informationalVersion 改为 4.2.0+changed | incompatible `MOD_VERSION_UNSUPPORTED`，informational_version false |
| probe 中 TTE 候选 sha256 改为全0 | incompatible `MOD_SHA256_MISMATCH`，sha256 false |
| probe LaneSystem loaded version 改 0.0.18.0 | incompatible `MOD_DEPENDENCY_MISMATCH`，dependency version false |
| probe LaneSystem 候选哈希改为全1 | incompatible `MOD_DEPENDENCY_MISMATCH`，dependency sha256 false |
| 删除 loaded TTE 主程序集 | `disabled` `MOD_NOT_LOADED`，mod_loaded false，target gate writes blocked 503/MOD_NOT_LOADED |
| 清空 TTE 盘上候选数组 | incompatible `MOD_SHA256_MISMATCH`，detail no candidate file |
| TTE 加第二个同名不同哈希候选 | incompatible `MOD_PROBE_AMBIGUOUS`，sha256 check code MOD_PROBE_AMBIGUOUS |
| manifest 非 JSON (`{not valid json`) | ok=false `MANIFEST_INVALID`，readOnly=true，adapters=0，errors≥1 |
| manifest schema 改错 | `MANIFEST_INVALID` |
| 从 loaded TTE typeNames 删除 1 个 requiredType | incompatible `MOD_ASSEMBLY_CONTRACT_MISMATCH`，assembly_contract false，requiredTypesMissing=1 |
| 合成 expectedDigest=aaa…64, verification=verified, actualDigest=bbb…64 | incompatible `MOD_FINGERPRINT_MISMATCH`，fingerprint status mismatch |
| 合成 expectedDigest=aaa…64, verification=verified, actualDigest 缺失 | incompatible `MOD_FINGERPRINT_MISMATCH`（fail-closed） |
| 合成 expectedDigest=actualDigest=aaa…64 + verification=verified | `supported`，reads/writes true，gate allowed，fingerprint match（仅合成路径，证明判定链完整） |
| 合成 supported 评估的 enforcement | 仍 `enforcement.active=false,writesEnforced=false`（phase1 不 enforce） |
| 真实 embedded manifest 复核 | TTE/Fiscal 仍 unverified，supported=0，writesEnabled=[]，绝不自动升格 |

### 3.5 只读审计

`RequestHandlers.ModContracts.cs` token 统计：`File.Write/File.Append/File.Delete/File.Create/Directory.Create/Process.Start/Assembly.Load/LoadFrom(/SetComponentData/AddComponent/CreateEntity/DestroyEntity/TryQueue` 全 **0**。文件只使用 `File.OpenRead/File.ReadAllBytes/File.ReadAllText/File.ReadLines/File.Exists/Directory.Exists/Directory.GetDirectories`、`FileVersionInfo.GetVersionInfo`、`AppDomain.CurrentDomain.GetAssemblies()`（不新加载）、`Assembly.GetName/GetCustomAttribute/GetTypes/ManifestModule`（元数据只读）、`Process.GetCurrentProcess().Id`（只读）。不调用 Mod 类型成员/静态成员。唯一写的动作是返回 HTTP JSON。未改任何现有写入行为。

本轮对 live 只调用了既有只读 `GET /mods/status` 一次（取真实 loaded 身份作 selftest 输入），未发 POST、未调用 `/mods/contracts`（新 DLL 未部署）、未改游戏/Mod/存档；live 仍为 t18 构建 DLL `F13D99AA…5CD3`（1,797,632 B，LastWrite 2026-12-23T14:17:33；PDB `C699451E…18D4`），未部署/未重启。新 Debug DLL 为 1,859,072 B `A396…0244`（2026-12-23T14:24:16），未复制到 Mods。

## 4. 未做 / 运行时验证边界与后续

- **未部署**新 Debug DLL/PDB；未重启/重载游戏或 Mod；**`GET /mods/contracts` 新 handler 尚未在游戏进程内实机调用**。上述“真实身份评估”是纯函数 evaluator 对真实盘上 probe（实际文件哈希/字节/mtime/mod.json/Modding.log/game version）+ 只读 `/mods/status` 观测到的真实 loaded 身份注入的核对；部署后真实 handler 的 AppDomain 会自行读取 loaded assembly 元数据/类型名，预期同样得到 TTE/Fiscal unverified；需 verifier 在授权部署后验证：
  1. `GET /mods/contracts` HTTP 200、`readOnly:true,enforcement.active:false,summary.supported=0,unverified=2,disabled=3`，TTE/Fiscal `MOD_CAPABILITY_UNVERIFIED`、expectedDigest/actualDigest=null；`/mods/status` 与既有写路由行为不变（本轮未强制任何写 gate）。
  2. 真实进程 `GetTypes()` 对 TTE/Fiscal 是否完全可读（若 ReflectionTypeLoadException → 当前 fail-closed 会 incompatible `MOD_CONTRACT_PROBE_FAILED`/`MOD_ASSEMBLY_CONTRACT_MISMATCH`；需核查后调整或保持诚实 fail-closed）；若 TTE/Fiscal 类型名与 manifest requiredTypes 有偏差也会 incompatible，需要按真实证据修正 manifest（本轮已用 ilspycmd 核对全部 requiredTypes 类/struct 存在于 DLL）。
  3. 文件系统访问权限/哈希耗时：单次 GET 需读 ~4.2MB 并哈希（目标 <500ms，实测 PowerShell probe 秒级内完成；游戏内耗时待测）。
  4. 反例实机可在副本/显式 env override manifest 下进行（部署批准后）：修改 manifest 指定版本/哈希/dependency/expectedDigest 看状态 incompatible/unverified；坏 JSON override → 200 `MANIFEST_INVALID`；不修改任何真实 Mod/存档。
- 后续 P1（另行任务，不在 t20）：`ModHost`/dispatcher/handler 强制门禁，使 gate/endpointGates 真正生效；真实 `cs2mcp-capfp-1` digest collector 采集 TTE/Fiscal actualDigest、填写 expectedDigest 并签署 verification 后才可能 supported；manifest 签名/版本化备份 SOP。当前不得宣称已实现强制版本锁定或已阻止写入。

## 5. 证据文件

- `cs2-feasibility/evidence/RAIL-SURGEON-T20-MOD-CONTRACTS.md`（本文件）
- `cs2-feasibility/evidence/rail-surgeon-t20-build.log`（最终 SkipDeploy 构建：0 warning / 0 error）
- `cs2-feasibility/evidence/rail-surgeon-t20/selftest.ps1`、`selftest.log`（49 passed / 0 failed：真实盘 probe + 真实身份评估 + 全部合同失败/边界/合成 supported 测试）
- `cs2-feasibility/evidence/rail-surgeon-t20/route-selftest.log`（最终 DLL 门禁/方法/嵌入资源反射）
