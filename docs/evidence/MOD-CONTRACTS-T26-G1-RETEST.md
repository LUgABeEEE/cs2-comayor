<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/MOD-CONTRACTS-G1-RETEST.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `MOD-CONTRACTS-G1-RETEST.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t26 — G1 修复独立复验：真实 Fiscal 类型契约实机重测与零回归

- 任务：t26（verification，独立于 t25 实现者）
- 验收人：rail-verifier
- attempt_id：`186fff7f-0d0f-4908-9285-7d1a311efa77`
- 时间：2026-12-23 14:48–14:54（Asia/Shanghai）
- 对象：t25 仅修改 manifest 后的工作树，独立重编部署产物 `D0F81E22…BF4D`
- 原始证据：`cs2-feasibility/evidence/rail-surgeon-t26/`（`t26/`，73文件约2.87MB）
- 回滚备份：`cs2-feasibility/evidence/rail-surgeon-t26-backup/`

## 0. 结论

**verdict: PASSED（无剩余 blocker）。** G1 修复已独立实机确认：真实 Fiscal 1.3.3 从误报 `incompatible` 恢复为正确的 **`unverified / MOD_CAPABILITY_UNVERIFIED`**；TTE 4.2.0 继续 `unverified`；两者仅能力指纹未捕获、verification pending 的软未签核，所有身份、版本、哈希、依赖、真实类型契约与游戏版本硬检查全部通过。`supported:0 / unverified:2 / incompatible:0 / disabled:3 / writesEnabled:[]`，`enforcement` 全 false，仍是 **diagnostic-only，未 enforce 写入**。错误类型夹具仍被 fail-closed 拒绝为 `incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH`，evaluator 未放宽。既有 rail/precheck F1/四域 census/tte/fiscal 只读接口零回归，未调用任何写路由。

| Acceptance | 结果 | 证据 |
|---|---|---|
| 冻结哈希/全量构建/部署与回滚可追溯 | **passed** | §1–§3：相对 t21 仅 manifest 变（9文件same，manifest旧13C156→新B370，+12字节）；全量重编 exit0 0warn/0err；嵌入资源文本==源manifest、SHA均B370；旧live A396备份t26-backup；新PRE User/91b2… EasyMode落盘；部署D0F81 live=src；最终PID35232 paused |
| 真实TTE/Fiscal均unverified且原因仅能力未签核，旧错误夹具仍被拒绝 | **passed** | §4–§5：GET /mods/contracts raw 34,627B两次SHA CB3D…相同；TTE unverified（硬检查12 pass，只有 fingerprint null/evidence pending）；Fiscal unverified（硬检查10 pass，assembly_contract found10 missing0 typesReadable，只 fingerprint null/evidence pending）；独立夹具21/21 PASS，4类错类型回归仍incompatible |
| 无既有功能回归，仍为diagnostic-only未enforce | **passed** | §6：14只读探针pre/post逐字节同（mods/status仅generatedAt时间戳）；rail graph/snap/census/tools/tte/fiscal status同；precheck F1四组+e0基线独立积分0失败同t19/t21；enforcement active/writesEnforced/readsEnforced全false，所有gate diagnostic-only-not-enforced；未调用写路由 |

---

## 1. 冻结与“仅 manifest 修复”核对

`t26/frozen_hashes.json` 冻结 2026-12-23T14:48:24.475+08:00；git HEAD `a14c8be`，4 modified+6 untracked 同 t21。验收结束逐文件复核 10/10 same=True。与 `t21/frozen_hashes.json` 逐文件比较：**9个源码/csproj哈希完全相同，仅 `mod-adapter-manifest-v1.json` 改变**。

| 文件（bridge/CS2MCP.Bridge/） | t26冻结 | 与t21 |
|---|---|---|
| `mod-adapter-manifest-v1.json` | **11,009 B /64行 / SHA-256 `B3703764E016DDA801B998E8D0DB46C74280CA2A3AD4E23DF242E67BA2C310A7`**，mtime14:45:06.763 | 旧10,997B `13C156FB…B5DB`；+12字节恰为两处 `Logic.` 前缀 |
| `RequestHandlers.ModContracts.cs` | 90,895 B /1432行 `A87EC370FF1C9841259B2FC9D00F83357CECBA2EB953F5304FEB87FABAFD988E` | **same**（evaluator/handler逻辑零改动） |
| `CS2MCP.Bridge.csproj` | 6,335 B `FC761C49…5423` | same |
| `RequestHandlers.cs` | 24,633 B `A3CF8E9F…EE97` | same |
| `HttpBridgeServer.cs` | 15,094 B `5A4470C7…5E70` | same |
| `BridgeSystem.cs`/`RailSurgeon.cs`/`Move.cs`/`Census.cs`/`Precheck.cs` | `FB667E…`/`B4B1CB…`/`FF9F9E…`/`C3827F…`/`EAE32D…` | 全部 same |

Manifest独立解析：schema `cs2mcp/mod-adapter-manifest-v1`、manifestVersion1.0.0；identityPolicy 仍 exact-string/exact-bytes、requireModVersion/AssemblyVersion/InformationalVersion/AssemblyContract/CapabilityFingerprint/GameVersion/TestedVerification全true，allowPrefixOrRange:false,forceAllowed:false，无range/prefix/force放宽。Fiscal `testedMods[0].assemblyContract.requiredTypes`现为精确10项：
`FiscalOverhaul.TaxRatesSystem, TaxEngineSystem, DistrictBudgetSystem, ServiceUpkeepSystem, DistrictServiceBudgetSystem, DensityTaxState, TaxRateResolver, FiscalOverhaul.Logic.TaxRateModel, FiscalOverhaul.Logic.TaxRateTable, FiscalOverhaul.Logic.TaxLimits`；旧错误顶层名 `FiscalOverhaul.TaxRateTable`/`FiscalOverhaul.TaxLimits` 已不存在。TTE requiredTypes/expected identity未变；两adapter expectedDigest仍null、digestStatus pending、verification.status pending。disabled三adapter仍disabled。

## 2. 独立全量重编与嵌入资源同步

- `dotnet build cs2-comayor\bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -t:Rebuild -p:SkipDeploy=true`，SDK8.0.428，**exit0，0 warnings/0 errors，1.20s**（`t26/t26-build.log`）。
- `bin/Debug/CS2MCP.dll` **1,859,072 B** 2026-12-23 14:48:35 SHA-256 **`D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`**（相对t20 A396… 仅嵌入manifest变化；DLL大小同因manifest在PE资源区对齐）；PDB 319,032 B `0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`（源码未变故PDB哈希同t20）。构建期间live仍旧A396，SkipDeploy未覆盖。
- 独立反射新建DLL调用 `ModContractsLoadManifest`（`t26/probe_embedded_manifest.ps1/.txt`）：source=`embedded-resource:CS2MCP.mod-adapter-manifest-v1.json`, err空, chars **11009**, UTF8 bytes **11009**, embedded SHA-256 **`B3703764E016DDA801B998E8D0DB46C74280CA2A3AD4E23DF242E67BA2C310A7`**；`embedded text equals source text: True`；source file bytes11009 sha同。**嵌入资源与源manifest逐字节同步**，打印的Fiscal requiredTypes正是修正后的10项。

## 3. 备份/PRE/部署/重启/最终状态

| 项 | 实证 |
|---|---|
| 部署前live（t20构建，G1未修） | DLL 1,859,072 B `A3966E7F…A0244`，PDB 319,032 B `0CD70E…18A6` mtime14:30:50；`/ping` ok0.9.0；`/state` paused frame10406218 00:55。 |
| t26回滚备份 | `t26-backup/manifest.json` 旧DLL `A3966E7F…A0244`/PDB `0CD70E03…18A6` bytes/mtime/hash live=backup match=true。更早t21/t19/t14/t9/t3备份保留。 |
| 新PRE（旧桥t20版存） | `POST /sim/control?paused=true&speed=0`→200；`POST /game/save?name=<private-save>`→200 saving:true14:49:06.559+08。`/game/saves`核验 **id `User/<redacted-save-id>`**, name exact, city<private-city>,mapSunshine Peninsula,pop15283,money13740197,lastModified2026-12-23T14:49:07.5462483+08,**EasyMode**,autoSave false,cheats全false。磁盘 `Saves\<steam-user>\<private-save>.cok` **39,731,137 B** mtime14:49:07 +`.cid`32B。`t26/pre_save_verified.json`。 |
| 部署（`deployment.txt`） | 复制bin DLL/PDB→live：DLL `A396…`→**`D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`** 1,859,072B match=true；PDB `0CD7…`→同hash0CD7…319,032B match=true（源PDB未变仅覆盖内容相同）。 |
| 正常关闭（`close_game.txt`） | PID17652(start14:32:09) Responding true；CloseMainWindow14:49:27.094→**3s后自然退出14:49:30.114**，未强杀。 |
| 重启（`relaunch.txt`） | Start-Process Cities2.exe14:49:30.120→新 **PID35232**；ping38.2s后可达，MainMenu READY。 |
| 载入PRE/暖机 | `POST /game/load?saveId=User%2F<redacted-save-id>`→200；约8.5s后Game/isLoadingfalse；立即暂停frame10406218；暖机运行至 **frame10406234** paused true；prefabs stalenessWarning空。此后全部探测保持该冻结帧。 |
| 最终 | **PID35232 Responding=True，窗口Cities: Skylines II，paused:true,selectedSpeed0,effectiveSpeed0,frameIndex10406234,gameDateTime2027-01-09 00:55,forcedPause:null**；live保持 `D0F81E22…BF4D`/`0CD70E03…18A6`；城市<private-city>，未移动轨道/未建线/未改Mod。 |

## 4. 实机 `GET /mods/contracts`（新DLL D0F81…，PID35232，paused frame10406234）

原始 `t26/mods_contracts_call1.json`,`call2.json` 各 **34,627 B，SHA-256 均 `CB3D0C1FC05429D13EEAE41F0C2BD3CECE2257E6809B018551C41C492B0B7FB8`**；冷172ms/热54ms；两次JSON深比较diff0。POST `/mods/contracts`→**HTTP405 `{"error":"/mods/contracts is read-only; use GET"}`**。独立 `t26/verify_g1_retest.py`→`g1_retest_verification.json` **26/26 PASS**。

- 顶层：`ok:true,schema:"cs2mcp/mods-contracts-v1",readOnly:true,cacheControl:"no-store",errors:[],warnings:3`（2条unverified软警告+phase1 diagnostic警告，无incompatible警告）。
- `manifest{loaded:true,source:"embedded-resource:CS2MCP.mod-adapter-manifest-v1.json",schema:"cs2mcp/mod-adapter-manifest-v1",manifestVersion:"1.0.0",sha256:"b3703764e016dda801b998e8d0db46c74280ca2a3ad4e23df242e67ba2c310a7"}`与独立源文件哈希/嵌入资源一致。
- `game{versionFull:"1.7.0f1 (1452.d68f) [6384.36357]",short1.7.0f1,source:"%LocalLow%/version",testedFull同,matchesTested:true}`。
- **`summary`原始**：`{"adaptersTotal":5,"supported":0,"unverified":2,"incompatible":0,"disabled":3,"writesEnabled":[],"readsAllowedUnverified":["tte","fiscal"],"incompatibleAdapters":[],"nativeCoreUnaffected":true,"enforcementActive":false}`。supported0/writesEnabled空，无虚构签核。
- **`enforcement`原始**：`{"active":false,"writesEnforced":false,"readsEnforced":false,"phase":"diagnostic-only","note":"DIAGNOSTIC ONLY (phase 1): this endpoint does not enforce any Mod gate. Existing /tte/* and /fiscal/* read and write handlers keep their current behavior; gate/ready/endpointGates describe the target contract and are NOT active enforcement."}`；所有adapter gate及endpointGates仍`diagnostic-only-not-enforced`。

### 4.1 TTE 4.2.0 — unverified（与t21一致）

- `status:"unverified",reasonCode:"MOD_CAPABILITY_UNVERIFIED",ready{reads:true,readsPolicy:"allowed_unverified",writes:false}`；`statusReasons:["MOD_CAPABILITY_UNVERIFIED: verification.status='pending' (not signed off)"]`。
- checks：pass **12**、fail1（仅 `evidence_verified pass:false actual:"pending"`）、null1（仅 `capability_fingerprint pass:null code:MOD_CAPABILITY_UNVERIFIED`）。通过项：`adapter_enabled,mod_loaded,mod_version(4.2.0),assembly_version(4.2.0.0),informational_version(4.2.0),file_version(4.2.0.0),product_version(4.2.0),sha256,assembly_contract,dependency:C2VM.CommonLibraries.LaneSystem:version,dependency:C2VM.CommonLibraries.LaneSystem:sha256,game_version`。
- 真实 loaded版本/info与t21相同；resolvedPath `125342_22\C2VM.TrafficToolEssentials.dll` sha `61477c5a…b3f07`；LaneSystem `0.0.17.0/0.0.17` sha `f5d64456…d9d4`。`assembly_contract pass:true found5 missing[] typesReadable:true`（Mod、CustomTrafficLights、CustomPhaseData、PatchedTrafficLightInitializationSystem、SyncGroupSystem）。`capabilityFingerprint{contractVersion:"tte-4.2.0-v1",expectedDigest:null,actualDigest:null,status:"not_captured",collectorImplemented:false}`。只有能力未签核，未supported。

### 4.2 Fiscal 1.3.3 — **现为 unverified（G1已修复）**

- **`status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED", ready{reads:true,readsPolicy:"allowed_unverified",writes:false}`**；`statusReasons:["MOD_CAPABILITY_UNVERIFIED: verification.status='pending' (not signed off)"]`。不再 `incompatible/MOD_ASSEMBLY_CONTRACT_MISMATCH`，warnings无incompatible项。
- checks原始序列：`adapter_enabled=True,mod_loaded=True,mod_version=True,assembly_version=True,informational_version=True,file_version=True,product_version=True,sha256=True,assembly_contract=True,capability_fingerprint=null,game_version=True,evidence_verified=False` → pass **10**、fail1仅evidence pending、null1仅fingerprint。
- 真实 loaded `FiscalOverhaul version1.0.0.0, informationalVersion1.0.0+cc34c96a1fc2037718527c7fb3c026640f818761`；modVersion evidence `1.3.3` (Modding.log)；磁盘唯一 `166297_9\FiscalOverhaul.dll` bytes209,920 sha `ae9884b6…e6ad`，独立Get-FileHash同。
- **`assembly_contract pass:true, typesReadable:true`**；`actual.assemblyContract.requiredTypesFound` 10项 = `[FiscalOverhaul.TaxRatesSystem, FiscalOverhaul.TaxEngineSystem, FiscalOverhaul.DistrictBudgetSystem, FiscalOverhaul.ServiceUpkeepSystem, FiscalOverhaul.DistrictServiceBudgetSystem, FiscalOverhaul.DensityTaxState, FiscalOverhaul.TaxRateResolver, FiscalOverhaul.Logic.TaxRateModel, FiscalOverhaul.Logic.TaxRateTable, FiscalOverhaul.Logic.TaxLimits]`，`requiredTypesMissing:[]`。
- `capabilityFingerprint{contractVersion:"fiscal-1.3.3-v1",algorithm:"cs2mcp-capfp-1",expectedDigest:null,actualDigest:null,digestComputedAt:null,status:"not_captured",collectorImplemented:false,note:"…no digest invented"}`；`evidence_verified pass:false actual:"pending"`。因此仅软未签核→unverified，未supported；目标gate读allowed_unverified/写blocked但注明not enforced。
- 自写只读PE metadata reader在t21枚举的真实130 TypeDefs（`t26/fiscal_types.txt`独立副本）仍证明真实类型含 `FiscalOverhaul.Logic.TaxRateTable`、`FiscalOverhaul.Logic.TaxLimits` 且没有旧顶层错名；TTE1776条定义含5项。真实盘哈希与独立Get-FileHash三方一致。

### 4.3 Disabled / nonAdapters

`roadBuilder`、`advancedLineTool`、`treeController` 均 `status:"disabled",reasonCode:"ADAPTER_DISABLED",ready.reads/writes false`，check `adapter_enabled pass:false actual:"disabled in manifest"`；非supported。`nonAdapterRegistry`仍6项manual/不纳入，无adapter gate。

## 5. 真实异常夹具/错类型回归（独立 `eval_g1_tests.ps1` → `eval_g1_tests.log`，**21 passed / 0 failed**）

反射本次重建DLL `D0F81…BF4D` 调私有静态 `ModContractsLoadManifest/BuildProbe/Evaluate`；probe为独立进程真实只读盘扫描，loadedAssemblies为真实live `/mods/contracts`观察到的身份 + 自写元数据枚举的真实typeNames（TTE/Lane/Fiscal）；后续仅内存Clone修改，无文件/游戏/Mod写。

| 夹具 | 预期/观测 | 结果 |
|---|---|---|
| BASE 新manifest+真实metadata types | summary supported0/unverified2/incompatible0/disabled3/writesEnabled[] readsAllowed[tte,fiscal] enforcement全false；TTE unverified5/5；Fiscal unverified10/10 missing0；Fiscal expected/actual digest null not_captured、evidence pending、statusReasons仅pending | PASS |
| manifest副本：`Logic.TaxRateTable` 改回旧顶层 `FiscalOverhaul.TaxRateTable` | Fiscal `incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH`，missing恰1项 `FiscalOverhaul.TaxRateTable`，summary incompatible1/unverified1/supported0 | PASS |
| manifest副本：两个Logic名都改回旧顶层错名（旧t20 manifest） | Fiscal incompatible MOD_ASSEMBLY_CONTRACT_MISMATCH，missing2项 old TaxRateTable/TaxLimits，found8/10 | PASS |
| probe真实typeNames移除 `FiscalOverhaul.Logic.TaxLimits`（即使manifest名字改对仍缺真实类型） | Fiscal incompatible，missing恰1项 Logic.TaxLimits | PASS |
| probe真实TTE typeNames移除 `CustomPhaseData` | TTE incompatible MOD_ASSEMBLY_CONTRACT_MISMATCH，missing1 | PASS |
| malformed manifest JSON / 错schema | ok:false MANIFEST_INVALID（readOnly true） | PASS |
| TTE expected modVersion4.2.1（actual4.2.0） | incompatible MOD_VERSION_UNSUPPORTED，mod_version false | PASS |
| TTE磁盘sha256改全0 | incompatible MOD_SHA256_MISMATCH | PASS |
| LaneSystem loaded version改0.0.18.0 | TTE incompatible MOD_DEPENDENCY_MISMATCH | PASS |
| TTE从loaded移除 | disabled MOD_NOT_LOADED，writes false | PASS |
| expectedDigest aaa.. vs actual bbb.. + verified | incompatible MOD_FINGERPRINT_MISMATCH | PASS |
| 合成 corrected manifest expected==actual aaa.. + verified（仅内存） | TTE supported/ready.writes true/summary.supported1，但 `enforcement.active:false,writesEnforced:false,readsEnforced:false`，gate仍`diagnostic-only-not-enforced` | PASS（仍不enforce） |

证明 evaluator 未放宽：错类型/缺类型、版本/哈希/依赖/fingerprint/verification 均继续拒绝；真实 corrected manifest下 Fiscal 的 unverified 原因是 fingerprint expected/actual null + evidence pending，而非任何硬错误。坏manifest仅纯函数验证，未以env重启实机；未实际触发任何真实写入。

## 6. 既有功能只读回归与零写（新DLL D0F81…，冻结帧10406234 paused）

`t26/probes/pre_*.json` vs `post_*.json`（调用两次GET contracts、POST405、13次只读precheck前后）：

| 探针 | pre/post SHA-256 | 结果 |
|---|---|---|
| `/state` | `B57E88F01AE3EF22…` | 逐字节相同 |
| `/rail/graph` 629,339B | `93A9E824ED72ACF0E1F04FCC09BD742A85761CBBBC86DB4EA11A7806CD1175F8` | 同（281边/282点/1组件结构正常） |
| `/rail/snap/candidates` | `2D8721209D19FB43…` | 同 |
| `/power/grid` 394,201B | `0101C00FAFA45351…` | 同（290线） |
| `/tram/census` | `F0D171BDB430045A…` | 同 |
| `/bus/census` | `1876D6881537D9EE…` | 同 |
| `/seaport/census` | `8758833A1B915F0F…` | 同 |
| `/build/tools/status` | `D89492C3E04D1AFD…` | 同，四工具Idle/activefalse/watchdog0 |
| `/tte/status` | `F995DA154BBC35A7…` | 同（既有只读未受新诊断器影响） |
| `/fiscal/status` | `20B359999A7BC7F6…` | 同（其types.taxRateTable/taxLimits true等未变） |
| `/city/roads?query=voltage` | `CFA9BA9233F98DDD…` | 同 |
| `/city/services` | `380172164A955F6E…` | 同 |
| `/city/notifications` | `64061D53C9C0D330…` | 同 |
| `/mods/status` | pre `F8A58644…` / post不同 | 深比较唯一diff `/generatedAt` 14:50:48→14:52:39，其余mods/handlers/policy等全同 |

- **precheck F1回归**：13组只读POST（HVGC curved e-20、LVGC curved e-15、HVGC e-40 clamp-30、HV架空 e0→10、e0直线/标记/summary/nativefalse/reversed/steep等）。`t26/verify_f1_regression.py`（真实新DLL响应+dense Simpson N200000+独立128弦+逐段重算）→ **TOTAL FAILURES 0**，`f1_reverify_report.json` 与t19/t21同值：HVGC-20 b/c597.8013/597.655151、total3d256.652954/chords256.652972/dense256.654580、maxSlope0.001035434；LVGC-15 b/c602.478149/602.7156、3d160.982224/chords160.982236/dense160.982871；HVGC clamp-30 b/c587.7075/587.5614、3d200.000076；HV架空10 b/c613.46344/616.9039、3d11.7203169、maxSlope1.677978 predSteepSlope。9个e0基线对比t14旧响应27字段each diff0。所有200 `nativeValidated:false/nativePrecheck.ran:false/errors[]`。无建线。
- 源码只读：ModContracts与t21同hash A87…逻辑未改，无写API；`GET /mods/contracts`两次diff0；POST405。全程未调用move/undo/build/connect/toggle/apply/save/TTE写入/Fiscal写入，未改任何Mod文件/存档轨道。只是诊断，**未enforce**。

## 7. 边界/未验证（如实）

- 真实TTE/Fiscal仍**未签核supported**；expectedDigest/actualDigest null、collectorImplementedfalse、evidence pending是设计；不得将unverified解读为可安全写。`gate.writes=blocked`只是目标契约展示，phase1 `enforcement.active=false`不拦截任何TTE/Fiscal写；本验收不声称版本锁定强制生效。
- 合成supported只在内存夹具验证evaluator链路，不代表真实任何adapter已supported，且该夹具enforcement仍false。
- Bad manifest HTTP呈现未用环境变量重启实机；由编译后真实DLL纯Evaluator覆盖；错名字夹具均内存副本，真实manifest/Mod未改。
- precheck仍为approximate geometry only，nativeValidators未执行；本次仅证实F1修复与t19/t21结果一致无回归。
- 并发检查：验收末10文件哈希均与t26冻结一致，无t25之后的进一步漂移。

## 8. 回滚/最终状态/证据

- **最终live保持已验证G1修复版**：DLL **`D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`** 1,859,072B；PDB `0CD70E031DC7F0C30F52DD572C249576604FD459FCFA965F1BF4DE0E6D5318A6`319,032B。PID35232 Responding，paused true frame10406234 gameDateTime2027-01-09 00:55；城市<private-city>；未移动轨道；G1修复版为当前推荐live。
- **回滚部署前t20版（manifest带G1错误，仅环境回滚）**：`t26-backup` DLL `A3966E7F…A0244`1,859,072B/PDB `0CD70E03…18A6`319,032B，manifest match=true；正常关游戏→复制回live→正常重启。旧t21/t19/t14等备份仍保留。
- **存档**：新主PRE `<private-save>` id `User/<redacted-save-id>` EasyMode `.cok`39,731,137B，保留；未删改任何已有存档。
- 证据（`t26/`）：`frozen_hashes.json`,`git_worktree.diff`,`t26-build.log`,`probe_embedded_manifest.ps1/.txt`,`deployment.txt`,`close_game.txt`,`relaunch.txt`,`pre_ping.json`,`pre_state.json`,`pre_raw_state.json`,`pre_save_verified.json`,`post_restart_game_saves.json`,`pre_baseline_state.json`；`mods_contracts_call1.json`,`mods_contracts_call2.json`（SHA `CB3D0C1F…7FB8`）`,`gate_mods_contracts_post.json`；`probes/pre_*.json`,`probes/post_*.json`；`verify_g1_retest.py`,`g1_retest_verification.json`（`175C4017…D6AA`,26/26）`,`g1_retest_verify_output.txt`；`tte_types.txt`,`lane_types.txt`,`fiscal_types.txt`,`eval_g1_tests.ps1`,`eval_g1_tests.log`（`821D3115…CCF2`,21/0）`,`eval_g1_console.txt`；`run_precheck_cases.py`,`precheck/*.json`13组+`summary.json`,`precheck_f1_regression.txt`,`verify_f1_regression.py`,`f1_reverify_report.json`（`BACEE568…5B77`,0fail）`,`precheck_f1_verify_output.txt`。
