<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/MOD-CONTRACTS-V1-VERIFY.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `MOD-CONTRACTS-V1-VERIFY.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t21 独立验收 — 只读 Mod 适配器版本契约检查器（`GET /mods/contracts`）与 t20 构建字节

- 任务：t21（verification，独立于 t20 实现者）
- 验收人：rail-verifier
- attempt_id：`27279eec-d128-46d2-b288-71143814468c`
- 时间：2026-12-23 14:28–14:42（Asia/Shanghai）
- 对象：t20 完成后的当前 bridge 工作树，独立重编产物 `A3966E7F…0244`
- 原始证据：`cs2-feasibility/evidence/rail-surgeon-t21/`（`t21/`，78文件约2.88MB，不含 typeprobe bin/obj）
- 回滚备份：`cs2-feasibility/evidence/rail-surgeon-t21-backup/`

## 0. 结论

**verdict: FINDINGS — 整体验收不通过（status failed）。** 新构建/部署/只读边界/异常夹具/既有功能回归均 PASS，且实机**没有谎报 supported**；但发现一项阻断 finding **G1（high/blocker，属于 t20 manifest 数据缺陷，不是 evaluator 逻辑错误）**：

- 实机 `GET /mods/contracts`：**TTE** 正确 `unverified / MOD_CAPABILITY_UNVERIFIED`（真实身份、哈希、依赖、5 requiredTypes 全匹配，fingerprint/verification pending）。
- **Fiscal** 实机为 **`incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH`**，并非 t20 报告所称的 `unverified`。原因：manifest 把两个真实类型写成不存在的顶层名 `FiscalOverhaul.TaxRateTable`、`FiscalOverhaul.TaxLimits`；独立PE元数据枚举证明真实全名为 **`FiscalOverhaul.Logic.TaxRateTable`、`FiscalOverhaul.Logic.TaxLimits`**。Fiscal 的版本/哈希/loaded identity 检查全部通过，仅这两项错误 requiredTypes 导致误判 incompatible。
- Evaluator 行为正确（对坏契约 fail-closed，零写入、未虚构 supported、未编造 digest）；需要修复的是 manifest（及发现它的 selftest）。在修正前，`/mods/contracts` 对真实 Fiscal 给出错误状态，不能满足“真实 TTE/Fiscal unverified 或按签核状态”的验收。全程 `enforcement.active=false / writesEnforced=false / readsEnforced=false`，仅诊断、**未 enforce 任何写入**。

| Acceptance | 结果 | 摘要 |
|---|---|---|
| 冻结哈希和全量构建成功；live部署/新PRE/回滚可追溯 | **passed** | §1–§3：源文件10项冻结；`-t:Rebuild` exit0 0warning/0error，DLL `A396…0244` 1,859,072B；旧live备份 `F13D…/C699…`；PRE `User/<redacted>…` EasyMode落盘；部署live=src match；最终PID17652 paused |
| GET /mods/contracts实机结果符合预期：真实TTE/Fiscal unverified或按签核状态，绝不谎报supported | **failed（G1）** | §4：TTE unverified PASS；Fiscal 应为 unverified（身份/哈希全过、只有软 fingerprint pending）却因 manifest 两处类型全名写错被评 incompatible。supported=0/writesEnabled=[] 诚实 PASS；enforcement false PASS；Fiscal状态不符合预期 FAIL |
| 异常manifest/不匹配路径有测试；既有rail/precheck/census无回归 | **passed** | §5–§7：独立反射夹具 **24/24 PASS**（malformed/schema/version/hash/dep/not-loaded/assemblyContract/fingerprint mismatch/合成supported）；修正Fiscal名字后同probe→unverified且合成supported仍enforcement false。rail/snap逐字节同；precheck F1四组+9个e0基线独立积分0 failures；四域census原始响应逐字节同；无写入副作用 |

---

## 1. 冻结与独立全量构建

冻结 `t21/frozen_hashes.json` 2026-12-23T14:28:44.616+08:00；t20 已完成（team status completed），t15 reviewer只读并行。git HEAD `a14c8be`，4 modified（BridgeSystem.cs、CS2MCP.Bridge.csproj、HttpBridgeServer.cs、RequestHandlers.cs）+6 untracked（Census、ModContracts、Precheck、Move、RailSurgeon、mod-adapter-manifest-v1.json）。`t21/git_worktree.diff`保存。验收结束逐文件复核 **10/10 same=True**（无漂移）。

| 文件（bridge/CS2MCP.Bridge/） | 字节/行 | SHA-256 |
|---|---|---|
| `RequestHandlers.ModContracts.cs`（t20新增） | 90,895 /1432 | `A87EC370FF1C9841259B2FC9D00F83357CECBA2EB953F5304FEB87FABAFD988E` |
| `mod-adapter-manifest-v1.json`（t20新增） | 10,997 /64 | `13C156FBCFD17064A310798C52ED1DC2B0BBA72AE4EBA6E32CBDB11DE470B5DB` |
| `CS2MCP.Bridge.csproj`（嵌资源） | 6,335 /119 | `FC761C49A35509D8DC75A5A7BD0F4FCA7690E10298F632D73FF8DC27C0175423` |
| `RequestHandlers.cs`（新增 `/mods/contracts` case） | 24,633 /549 | `A3CF8E9FA41B18469B1029027D7E624239A64EC877524C9338F13ED8ED4FEE97` |
| `HttpBridgeServer.cs`（只读白名单） | 15,094 /370 | `5A4470C7C147704E04235515831795FFDD60F495A7007882E7EE04D895305E70` |
| `BridgeSystem.cs` / RailSurgeon.cs / Move.cs / Census.cs / Precheck.cs | 同t19冻结 | `FB667E…8482` / `B4B1CB…0424` / `FF9F9E…0D7` / `C3827F…279F` / `EAE32D…C4F4`（完整见json） |

**独立全量重编**：`dotnet build … -t:Rebuild -p:SkipDeploy=true`，SDK8.0.428，**exit0，0warnings/0errors，5.61s**（`t21/t21-build.log`）。`bin/Debug/CS2MCP.dll` **1,859,072 B** 2026-12-23 14:30:50 SHA-256 **`A3966E7FA916DC8CDD9A973701DAC56F2328CB7134CCE4B9BA26666BFC3A0244`**；PDB 319,032 B `0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`。DLL与t20构建记录一致；构建时live仍旧F13D，SkipDeploy未覆盖。

## 2. 静态审查 — ModContracts 只读/诊断不强制

- `HttpBridgeServer.IsMutatingPath`：新增 `/mods/contracts` 精确false；`/mods/status`、四域census、`/rail/graph`、`/rail/snap/candidates`、`/power/line/precheck` 均false；`/rail/node/move*` true。反射独立实调分组：`/mods/contracts=False,/mods/status=False,/tte/status=False,/power/line/precheck=False,/rail/graph=False,/rail/node/move=True,/rail/node/move/undo=True,/power/grid=False,/tram/census=False,/bus/census=False,/seaport/census=False`（`t21/probe_dump.txt`）。
- `RequestHandlers.Handle` 只加一个 `/mods/contracts`→GetModContracts；csproj只加 `<EmbeddedResource Include="mod-adapter-manifest-v1.json" LogicalName="CS2MCP.mod-adapter-manifest-v1.json" />`。`ModHost.cs/ModTte.cs/ModFiscal.cs`和其它既有写入口无改动（git diff校验）。
- `RequestHandlers.ModContracts.cs`写/主动I/O token独立统计（`t21/static_audit.txt`）：`File.Write/Append/Delete/Create` **0**、`Directory.Create`0、`Process.Start`0、`Assembly.Load/LoadFrom/LoadFile` **0**、`SetComponentData/AddComponent/CreateEntity/DestroyEntity/RemoveComponent/TryQueue/ApplyMode.Apply/SetBuffer/AddBuffer/GetRefRW` **0**。读面：`File.OpenRead`1(计算SHA256流)、`ReadAllBytes`1、`ReadAllText`3、`ReadLines`2、`Exists`若干；`AppDomain.CurrentDomain.GetAssemblies()`1、`GetTypes()`1（只对已加载的所需 simpleName）、`GetCustomAttribute`4读元数据、`GetManifestResourceStream`1读嵌入manifest、`FileVersionInfo`4。无实例化Mod/调用Mod成员/静态构造；不写文件。
- getter `GetModContracts` L556仅GET，否则405；每次重新只读probe/evaluate，`cacheControl:"no-store"`。失败 manifest 返回结构化 `MANIFEST_INVALID`（ok:false）而非改状态。
- **不强制写入**：L69 `kModContractsEnforcementActive=false`；L1279–1285 payload `enforcement{active:false,writesEnforced:false,readsEnforced:false,phase:"diagnostic-only"}`；gate/ready/endpointGates note均为 `diagnostic-only-not-enforced` / `target contract only`。这是只读诊断器，本报告不声称已enforce写入。

## 3. 备份/PRE/部署/重启/最终状态

| 项 | 实证 |
|---|---|
| 部署前live（t18修复版） | DLL 1,797,632 B `F13D99AA…5CD3`，PDB 302,332 B `C699451E…18D4` mtime14:17:33；`/ping` ok0.9.0，`/state` paused frame10406205 00:55。 |
| t21回滚备份 | `t21-backup/manifest.json`：旧DLL/PDB live=backup match=true bytes/mtime/hash齐全；`t19-backup`等更早备份保留。 |
| 新PRE（旧桥t18版存） | `POST /sim/control?paused=true&speed=0`→200；`POST /game/save?name=<private-save>`→200 saving:true14:31:14.331+08。`/game/saves`核验 **id `User/<redacted-save-id>`**, name exact, city<private-city>,mapSunshine Peninsula,pop15283,money13740197,lastModified2026-12-23T14:31:15.3429631+08,**EasyMode**,autoSave false,cheats全false。磁盘 `Saves\<steam-user>\<private-save>.cok` **39,682,341 B** mtime14:31:15 +`.cid`32B。`t21/pre_save_verified.json`。 |
| 部署（`t21/deployment.txt`） | 复制bin DLL/PDB→`Mods\CS2MCP`：DLL `F13D…`→**`A3966E7FA916DC8CDD9A973701DAC56F2328CB7134CCE4B9BA26666BFC3A0244`** 1,859,072B match=true；PDB `C699…`→`0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`319,032B match=true。 |
| 正常关闭（`close_game.txt`） | PID38072 (start14:18:38) Responding true；CloseMainWindow14:32:05.702→**4s后自然退出14:32:09.735**，未强杀。 |
| 重启（`relaunch.txt`） | Start-Process Cities2.exe14:32:09.746→新 **PID17652**；ping62.9s后可达（初态Other），随后MainMenu READY。 |
| 载入PRE并暖机 | `POST /game/load?saveId=User%2F<redacted-save-id>`→200；约9.3s后Game isLoadingfalse。立即暂停frame10406205，暖机运行至 **frame10406218** paused true；prefabs stalenessWarning空。之后全部调用保持该冻结帧。 |
| 最终 | **PID17652 Responding=True，窗口Cities: Skylines II，paused:true,selectedSpeed0,effectiveSpeed0,frameIndex10406218,gameDateTime2027-01-09 00:55,forcedPause:null**。live保持 `A396…0244`/`0CD7…18A6`。全程无move/build/toggle/apply，只读GET与只读POST precheck及POST `/mods/contracts`门禁探测。 |

## 4. 实机 `GET /mods/contracts`（新DLL A396…，PID17652，paused frame10406218）

原始响应 `t21/mods_contracts_call1.json`、`call2.json` 各 **34,754 B，SHA-256 均 `CBF935A5BF87A6E313280A45284C0A9AC301E3ABDDFB8DFFA65237C08D02D3FB`**；第一次223ms（冷）第二次58ms（热），两次JSON深比较diff0。POST `/mods/contracts`→**HTTP405 `{"error":"/mods/contracts is read-only; use GET"}`**，未调用handler写路径。独立校验 `t21/verify_mod_contracts.py` → `mod_contracts_verification.json` **44/44 PASS**。

### 4.1 顶层/manifest/enforcement

- `ok:true, schema:"cs2mcp/mods-contracts-v1", readOnly:true, cacheControl:"no-store", errors:[]`。
- `bridge{version0.9.0, assemblyVersion0.4.0.0, informationalVersion0.4.0+a14c8be…, processId17652}`；`game{versionFull:"1.7.0f1 (1452.d68f) [6384.36357]",short1.7.0f1,source:"%LocalLow%/version",testedFull同,matchesTested:true}`。
- `manifest{schema:"cs2mcp/mod-adapter-manifest-v1",manifestVersion:"1.0.0",sha256:"13c156fbcfd17064a310798c52ed1dc2b0bba72ae4eba6e32cbdb11de470b5db",loaded:true,source:"embedded-resource:CS2MCP.mod-adapter-manifest-v1.json",loadedAt}`；sha256等于独立计算源码manifest文件SHA-256 `13C156FB…B5DB`（字节10,997一致）。
- `identityPolicy` exact-string/exact-bytes，requireModVersion/AssemblyVersion/InformationalVersion/AssemblyContract/CapabilityFingerprint/GameVersion/TestedVerification全true；allowPrefixOrRange:false,forceAllowed:false,allowUnverifiedReads:true（manifest默认允许unverified只读，target-only）。
- `enforcement{active:false,writesEnforced:false,readsEnforced:false,phase:"diagnostic-only",note:"…does not enforce any Mod gate. Existing /tte/* and /fiscal/* read and write handlers keep current behavior; gate/ready/endpointGates …NOT active enforcement."}`。所有adapter `gate.enforcement="diagnostic-only-not-enforced"`，所有 `endpointGates[].enforcement` 同；warnings顶部明确DIAGNOSTIC ONLY phase1。
- **`summary`（实机原始）**：`adaptersTotal:5, supported:0, unverified:1, incompatible:1, disabled:3, writesEnabled:[], readsAllowedUnverified:["tte"], incompatibleAdapters:["fiscal"], nativeCoreUnaffected:true, enforcementActive:false`。supported=0/writesEnabled空：绝无虚构supported。

### 4.2 TTE — 实机 `unverified`（符合预期）

- `status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED", ready{reads:true,readsPolicy:"allowed_unverified",writes:false}`；gate目标读allowed_unverified/写blocked409 MOD_CAPABILITY_UNVERIFIED，注明target only/not enforced。
- `actual.mods[0]`：id C2VM.TrafficToolEssentials，loaded exactly1 `{simpleName C2VM.TrafficToolEssentials, version4.2.0.0, informationalVersion4.2.0, fileVersion4.2.0.0, location:null, dynamic:false,mvid真实GUID}`；disk候选唯一、resolved路径 `.cache\Mods\pdx_mods\125342_22\C2VM.TrafficToolEssentials.dll`，bytes3,969,024，sha256 `61477c5a…b3f07`。独立磁盘Get-FileHash同值/同字节；mod.json sibling id/version4.2.0佐证。
- checks：`adapter_enabled,mod_loaded,mod_version(4.2.0),assembly_version(4.2.0.0),informational_version(4.2.0),file_version(4.2.0.0),product_version(4.2.0),sha256,assembly_contract,dependency:C2VM.CommonLibraries.LaneSystem:version,dependency:C2VM.CommonLibraries.LaneSystem:sha256,game_version` 全 `pass:true`。依赖loaded `C2VM.CommonLibraries.LaneSystem 0.0.17.0 / info0.0.17`，磁盘11,264B sha `f5d64456…d9d4`，独立哈希同。真正的metadata枚举TTE 1776类型定义中包含manifest全部5 requiredTypes（Mod、Components.CustomTrafficLights、Components.CustomPhaseData、…PatchedTrafficLightInitializationSystem、…SyncGroupSystem）→`assembly_contract.pass:true found5 missing[] typesReadable:true`。
- `capabilityFingerprint{contractVersion:"tte-4.2.0-v1",algorithm:"cs2mcp-capfp-1",expectedDigest:null,actualDigest:null,digestComputedAt:null,status:"not_captured",collectorImplemented:false,note:"…no digest invented"}`；check `capability_fingerprint pass:null code MOD_CAPABILITY_UNVERIFIED`；`evidence_verified pass:false actual:"pending"`。→正确unverified，未supported。

### 4.3 Fiscal — 实机 `incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH`（G1：不符合预期）

- `status:"incompatible", reasonCode:"MOD_ASSEMBLY_CONTRACT_MISMATCH", ready{reads:false,readsPolicy:"blocked",writes:false}`；gate读/写均blocked（target-only not enforced），`warnings`明确 “Fiscal Overhaul: status incompatible (MOD_ASSEMBLY_CONTRACT_MISMATCH) — target contract would block reads+writes; phase1 only reports this, nothing is enforced”。
- 身份本身全部匹配：loaded exactly1 `{FiscalOverhaul, version1.0.0.0, informationalVersion:"1.0.0+cc34c96a1fc2037718527c7fb3c026640f818761", fileVersion1.0.0.0, location:null,dynamic:false}`；disk唯一 `.cache\Mods\pdx_mods\166297_9\FiscalOverhaul.dll`，bytes209,920，sha `ae9884b6…e6ad`（独立哈希/字节同）；modVersion evidence from Modding.log显示1.3.3。checks `adapter_enabled/mod_loaded/mod_version(1.3.3)/assembly_version(1.0.0.0)/informational_version(完整+commit)/file_version/product_version/sha256/game_version` 全部 `pass:true`。
- **唯一失败** `assembly_contract pass:false`：`actual.assemblyContract{typesReadable:true, requiredTypesFound:[FiscalOverhaul.TaxRatesSystem,TaxEngineSystem,DistrictBudgetSystem,ServiceUpkeepSystem,DistrictServiceBudgetSystem,DensityTaxState,TaxRateResolver,FiscalOverhaul.Logic.TaxRateModel] (8), requiredTypesMissing:["FiscalOverhaul.TaxRateTable","FiscalOverhaul.TaxLimits"], note:"missing required types…"}`。因此 evaluator 按严格 exact type names 判incompatible并阻止目标读/写，**这是正确的fail-closed行为，不是evaluator bug**；但结果不是应有的unverified（指纹pending是软unverified），而是由manifest事实错误导致。
- `capabilityFingerprint{contractVersion:"fiscal-1.3.3-v1",expectedDigest:null,actualDigest:null,status:"not_captured",collectorImplemented:false}`，无digest虚构。
- Disabled3：`roadBuilder`、`advancedLineTool`、`treeController`均`status:"disabled", reasonCode:"ADAPTER_DISABLED", ready reads/writes false`，check adapter_enabled false actual“disabled in manifest”；非supported。`nonAdapterRegistry`6项（MoveIt/Anarchy/BetterBulldozer/AutoBusLines/ExtraLandscapingTools等manual/不纳入），无adapter gate。

### 4.4 G1 根因独立证据 — 真实 Fiscal DLL 元数据

- 使用自写只读 **PE metadata reader**（`t21/typeprobe/Program.cs`，`System.Reflection.Metadata.PEReader`，不加载/不执行DLL）枚举真实 `.cache\Mods\pdx_mods\166297_9\FiscalOverhaul.dll` 130个 TypeDef → `t21/fiscal_types.txt`。独立确认：
  - 存在 `FiscalOverhaul.TaxRatesSystem`、`TaxEngineSystem`、`DistrictBudgetSystem`、`ServiceUpkeepSystem`、`DistrictServiceBudgetSystem`、`DensityTaxState`、`TaxRateResolver`、`FiscalOverhaul.Logic.TaxRateModel`；
  - **`FiscalOverhaul.Logic.TaxRateTable` 存在**（另有 nested `+AreaKind`等），**`FiscalOverhaul.Logic.TaxLimits` 存在**；
  - manifest写的 `FiscalOverhaul.TaxRateTable`、`FiscalOverhaul.TaxLimits` 作为完整全名 **不存在**。
- 既有只读 `/fiscal/status`（非本t20新路由）runtime类型检测 `types.taxRateTable:true,taxLimits:true`，进一步佐证实际Mod有这些类型；其检测使用的真实名称含Logic（t19/t14状态已知），不是缺类型。
- 独立反射夹具（§5）：同一真实probe+真实metadata types，仅把**manifest副本**两个字符串改为 `FiscalOverhaul.Logic.TaxRateTable`/`FiscalOverhaul.Logic.TaxLimits` → Fiscal `assembly_contract 10/10 found,pass:true`、`status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED", ready reads allowed_unverified,writes:false`、summary `supported0,unverified2,incompatible0,disabled3,writesEnabled[]`。这证明唯一根因是manifest命名空间笔误，而不是DLL升级/缺依赖/probe失败/evaluator过度严格。
- t20报告/自测预期 unverified2/incompatible0未在实际handler+真实GetTypes路径验证成功；其selftest注入了错误的typeNames（`FiscalOverhaul.TaxRateTable`,`FiscalOverhaul.TaxLimits`）而非真实DLL类型，因而掩盖了此缺陷。本验收独立枚举真实DLL才暴露。

**G1 required fix（给t20实现者）**：将 `mod-adapter-manifest-v1.json` 中 fiscal `testedMods[0].assemblyContract.requiredTypes` 两项更正为 `FiscalOverhaul.Logic.TaxRateTable` 与 `FiscalOverhaul.Logic.TaxLimits`（其余8项保持）；更新selftest从真实元数据读取类型名或至少使用正确全名并断言真实handler路径unverified2；重新构建、部署，实机GET确认Fiscal unverified、summary unverified2/incompatible0/supported0。无需修改evaluator逻辑（其fail-closed正确）。

## 5. 独立纯函数/只读夹具测试（`eval_contract_tests.ps1` → `eval_contract_tests.log`，**24 passed / 0 failed**）

方法：独立反射加载本次重建的 `bin/Debug/CS2MCP.dll` SHA `A396…0244`，调用私有静态 `ModContractsLoadManifest/BuildProbe/Evaluate`。probe来自独立进程的真实只读盘扫描（真实LocalLow version、真实TTE/Lane/Fiscal磁盘bytes/hash/mod.json/Modding.log版本）；loadedAssemblies注入**真实live `/mods/contracts` 观察到的已加载身份**+本验收自写PE metadata枚举的**真实typeNames**（TTE1776、Lane9、Fiscal130）；不加载Mod到该进程。所有后续变体均只在内存Clone字符串修改，无游戏/Mod/文件写入。

| 夹具 | 观测/断言 | 结果 |
|---|---|---|
| BASE真实manifest+真实metadata类型 | summary supported0/unverified1/incompatible1/disabled3,writesEnabled[],enforcement全false；TTE unverified且5/5类型通过；Fiscal incompatible缺且仅缺两个错误名，身份/哈希/版本仍pass | PASS |
| 修正manifest副本两个Fiscal requiredTypes（同一probe） | Fiscal assembly_contract 10/10 found pass:true→unverified MOD_CAPABILITY_UNVERIFIED，fingerprint仍not_captured/actualDigest null；summary unverified2, incompatible0,supported0 | PASS（定位G1） |
| manifest `{not valid json` | `ok:false,errorCode:MANIFEST_INVALID,readOnly:true,adapters0,errors非空` | PASS |
| manifest schema v0错误 | MANIFEST_INVALID | PASS |
| TTE expected modVersion 4.2.1（actual4.2.0） | status incompatible, reason MOD_VERSION_UNSUPPORTED, `mod_version.pass:false`, reads/writes false | PASS |
| TTE expected assemblyVersion 4.2.0.1 | incompatible MOD_VERSION_UNSUPPORTED, `assembly_version.pass:false` | PASS |
| TTE expected informationalVersion改串 | incompatible MOD_VERSION_UNSUPPORTED, `informational_version.pass:false`（精确字符串，无prefix/range） | PASS |
| probe磁盘TTE sha256改全0 | TTE incompatible `MOD_SHA256_MISMATCH`, `sha256.pass:false` | PASS |
| LaneSystem loaded version改0.0.18.0 | TTE incompatible `MOD_DEPENDENCY_MISMATCH`, dependency version check false | PASS |
| LaneSystem磁盘sha改全1 | TTE incompatible `MOD_DEPENDENCY_MISMATCH`, dependency sha check false | PASS |
| probe移除TTE loaded assembly | TTE `disabled / MOD_NOT_LOADED`, reads/writes false, summary supported0 | PASS |
| corrected manifest + 从真实Fiscal类型列表移除TaxRatesSystem | Fiscal incompatible `MOD_ASSEMBLY_CONTRACT_MISMATCH`, assembly_contract false, missing1 | PASS |
| corrected Fiscal manifest设expectedDigest=`a`×64, verification verified；probe actualDigest=`b`×64 | incompatible `MOD_FINGERPRINT_MISMATCH`, capability_fingerprint false,writes false | PASS |
| corrected manifest expectedDigest=`a`×64, verified；probe actualDigest=`a`×64 | **合成** Fiscal `supported`, ready.writes true, summary.supported1/writesEnabled["fiscal"]；但 `enforcement.active:false,writesEnforced:false,readsEnforced:false,enforcementActive:false`，gate仍diagnostic-only-not-enforced，fingerprint status match | PASS（链路可达且仍仅诊断） |

异常handler路径实测：GET只读200；POST→405无副作用。`CS2MCP_MOD_MANIFEST_PATH`坏manifest的实机override需以env重启游戏，本轮未改进程环境/未实际用bad manifest覆盖live；已用**编译后真实DLL的纯Evaluator**覆盖malformed/schema/不匹配全部路径（符合任务“纯函数或只读夹具”）。未声称坏manifest已通过HTTP实机呈现。

## 6. 既有功能回归（新DLL A396…，同一冻结帧10406218 paused）

1. **rail只读回归**：`pre/post probes/rail_graph.json` 629,185B SHA-256均 **`C1C4E45EC0B214C19D22DDC419C222003E9F503A7409D4241268C80B32921D1A`**；`rail_snap.json`均`B70501424854AC6F…`；`/state`均`E2EBA146…`。图含281边/282点/1组件（哈希与t19不同仅因reload实体ID/帧变化；结构不变量正常）。`/rail/graph`、`/rail/snap/candidates` 原始响应逐字节未变。
2. **precheck F1回归**：对映射后的当前free坐标用例发13组只读POST（含HVGC curved e=-20、LVGC curved e=-15、HVGC e=-40 clamp-30、HV架空e0→10、5个e0直线/标记基线、steep、nativefalse、summary、reversed、overhead）；`verify_f1_regression.py`（dense Simpson N=200000+独立128弦+逐段重算，来自t19验证脚本，仅秩除显式节点旧ID段）→ **TOTAL FAILURES 0**，`t21/f1_reverify_report.json`：
   - HVGC -20：elev/clamped -20/-20，b/c597.8013/597.655151；total3d报告256.652954/chords256.652972/dense256.654580；maxSegSlope0.001035434；
   - LVGC -15：elev-15，b/c602.478149/602.7156；total160.982224/chords160.982236/dense160.982871；maxSlope0.000244168；
   - HVGC clamp-30：elev-30，b/c587.7075/587.5614；total200.000076/chords/dense200.000079；maxSlope0.000625；
   - HV架空10：elev0/10，b/c613.46344/616.9039；total11.7203169/chords/dense11.720330；maxSlope1.677978，predicted SteepSlope approx。
   - 9个e0基线对比t14旧响应27字段each differences0；F1修复保持，不退化。所有200 nativeValidated:false/nativePrecheck.ran:false/errors[]，未实际建线。
3. **四域census**：`/power/grid`、`/tram/census`、`/bus/census`、`/seaport/census` 原始响应 pre/post逐字节相同，SHA-256分别 `D9D3631E6F630A2B…`、`D2C77F8203FCBA85…`、`09FFD26F26EBE1E4…`、`12FA60280088E3DB…`。tram/bus/seaport schema/readOnly等与t9已验收一致（新build只新增mods route）。未再逐字段重复59项脚本，原始响应哈希证明输出完全未回归；四域仍只读GET200。
4. **TTE/Fiscal既有只读路由未被新诊断器改变**：`/tte/status` pre/post `F995DA15…`同；`/fiscal/status` `20B35999…`同；`/mods/status` pre/post深比较仅 `/generatedAt` 时间戳变化（其余mods/handlers/policy等全同）。`/build/tools/status`均`D89492…`四工具Idle/activefalse/watchdog0无临时残留。未调用任何TTE/Fiscal/TTE写路由、无move/build/toggle/save写路由。
5. **零写探针**：`/state`、`/rail/graph`、`/rail/snap/candidates`、`/power/grid`、四域census、`/build/tools/status`、`/tte/status`、`/fiscal/status`、`/city/roads?query=voltage`、`/city/services`、`/city/notifications` 共14份逐字节相同；`/mods/status`唯一diff为generatedAt。调用前后同帧paused10406218。ModContracts源码无写API；`GET /mods/contracts`两次语义diff0；POST405。未改任何Mod/Mod文件/版本。

## 7. 未验证边界/观察（不掩盖G1）

- **没有声称enforced**：`enforcement`/gate原文表明phase1只诊断；既有 `/tte/*`、`/fiscal/*` 写入行为未修改也未实测拦截；本验收不把`gate.writes=blocked`当作已生效。合成supported夹具也显示enforcement仍false；真正强制版本锁是后续P1任务。
- **没有虚构supported/digest**：真实supported0/writesEnabled[]；TTE/Fiscal expectedDigest/actualDigest null，collectorImplementedfalse；gates目标契约仅参考。
- **G1未修复前** Fiscal显示incompatible而非unverified；虽然“绝不谎报supported”通过、且fail-closed安全，但状态不准确会误导（例如以为Fiscal缺类型/不兼容版本），故列为阻断验收的finding。修复manifest后需新构建哈希重新部署只读reverify；本次未改源码/manifest。
- t20 selftest 49/0只证明其注入数据与预期一致；未覆盖真实GetTypes名单差异。本报告不采信其“真实TTE/Fiscal unverified2”结论，而以实机+独立元数据为准。
- Bad manifest HTTP呈现仅纯函数验证；未以环境变量重启实机。`GET /mods/contracts`性能冷223ms/热58ms，在10s主线程超时内；只读文件哈希耗时正常。

## 8. 回滚/最终状态/证据索引

- **最终live保持新t20构建** DLL `A3966E7FA916DC8CDD9A973701DAC56F2328CB7134CCE4B9BA26666BFC3A0244` 1,859,072B、PDB `0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`319,032B。PID17652 Responding，paused true frame10406218 gameDateTime2027-01-09 00:55；城市<private-city>；无轨道移动/无存档存档轨道变更。修复G1后可继续部署新字节；当前诊断器返回Fiscal incompatible是真实输出，不应据其宣称Fiscal不兼容版本。
- **回滚部署前t18版**：`t21-backup` DLL `F13D99AA…5CD3`1,797,632B / PDB `C699451E…18D4`302,332B match=true；正常关游戏→复制回live→正常重启。旧t19-backup等保留。
- **存档**：新PRE `<private-save>` id `User/<redacted-save-id>` EasyMode cok39,682,341B保留；其余旧存档未动未删。
- 证据（`t21/`）：`frozen_hashes.json`,`git_worktree.diff`,`t21-build.log`,`deployment.txt`,`close_game.txt`,`relaunch.txt`,`pre_ping.json`,`pre_state.json`,`pre_raw_state.json`,`pre_save_verified.json`,`post_restart_game_saves.json`,`pre_baseline_state.json`；`mods_contracts_call1.json`,`mods_contracts_call2.json`（SHA `CBF935A5…D3FB`）`,`gate_mods_contracts_post.json`；`probes/pre_*.json`,`probes/post_*.json`；`verify_mod_contracts.py`,`mod_contracts_verification.json`（`9CD8FB18…415C`,44/44）`,`mod_contracts_verify_output.txt`；`probe_dump.ps1/.txt`,`typeprobe/{typeprobe.csproj,Program.cs}`,`tte_types.txt`,`lane_types.txt`,`fiscal_types.txt`；`eval_contract_tests.ps1`,`eval_contract_tests.log`（`0711EA97…171C`,24/0）`,`eval_contract_console.txt`；`static_audit.txt`；`run_precheck_cases.py`,`precheck/*.json`13组+`summary.json`,`precheck_f1_regression.txt`,`verify_f1_regression.py`,`f1_reverify_report.json`（`BACEE568…5B77`,0fail）`,`precheck_f1_verify_output.txt`；`pre_raw_state.json`（T21 PRE冻结前）等。
