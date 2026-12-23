# t18 后续诊断扩展（extractor / deathcare staffed / rail probe）独立验收证据 · 2026-12-22

> 验收对象：**t18**（platform-engineer）在 t11 只读诊断端点上的后续扩展：`Industry.cs` 的 `extractorDiagnostics`/`inspect`、`Services.cs` 的 staffed 子集聚合与 capacity/runtime/hearse 字段、`Freight.cs` + 新 `FreightProbe.cs` 的只读 `?probe=1` 铁路原因 probe。依据：t17 取证 [`V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`](../docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md)、t18 说明 [`V1-FOLLOWUP-IMPLEMENTATION.md`](../docs/V1-FOLLOWUP-IMPLEMENTATION.md)。
> 方式：verifier 独立 Release 重建（`SkipDeploy=true`）、git 基线 diff、静态只读/公式/降级审计、独立 Python 规则复算模型、当前已部署 t11 桥的只读 live GET 探测。**不部署、不写游戏、不改实现/文档**；本轮 verifier 仅新增 evidence 文件。
> 结论：**源码 + Release 构建可交付（0 警告 / 0 错误，独立重建哈希一致）；无 blocker、无 medium。发现 3 条 Low 静态/文档问题（1 条 heuristic reason-code 分支不可达、1 条硬编码 0 计数、1 条 excluded 列表边角）与若干 Info/残余风险。未实机执行任何新字段，部署需另行批准并完成 §6 冒烟清单后才能作为实机可用。**

---

## 1. 环境与快照

| 项 | 值 |
|---|---|
| 时间窗口 | 2026-12-22 01:52–02:00（Asia/Shanghai）；t18 `completed` 后开始；t20 文档同步进行中（未参与本轮验收） |
| 环境 | Windows 11 专业版（NT 10.0.26300.0）、Python 3.13.9、.NET SDK 8.0.428（`<user-home>\.dotnet\dotnet.exe`）、工作目录 `<repo>` |
| git 基线 | `HEAD = 04a4e34 Add CS2 agent helper suite, diagnostics endpoints, and playbook`（包含 t11 版本；因此 t18 对三个已跟踪 C# 文件的 diff 可直接对照 t11） |
| 运行中游戏 | `Cities2` **PID 7460**，启动 **2026-12-22 00:52:59**，`Responding=True`；t18/t19 均未重启（t19 构建前后同一 PID/启动时间） |
| 运行中模组 DLL（必须不改） | `%LOCALAPPDATA%Low\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll`：**850,944 B，mtime 2026-12-22 00:08:41，SHA-256 `c856662009540a4caed27e8fd67d72e56cf436ef20e6b5dbda603b2352e21162`**；同目录 `CS2MCP.pdb` 128,416 B / 00:08:41。这是已部署的 **t11 构建**（与 t13 独立重建产物哈希一致）；t13 时部署的是 564,224 B/19:14:55 旧 DLL，之后（t16–t18 之间）已有人完成 t11 部署与 00:52:59 重启，**不是 t18 或 t19 所为** |
| t18 构建产物（仓库 bin only） | `bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll`：**1,018,368 B**；verifier 重建前（t18 构建产物）mtime **01:50:09**、SHA-256 **`e9d3731d5539c7bba00f2782f15a2144562226659a3a3f18e2a558e1e3e799c3`**；独立重建后 mtime 01:53:19，**哈希仍完全相同** |
| 本轮 live 访问 | 仅 **5 个只读 GET**（`/ping`、`/state`、`/city/industry-diagnostics?limit=2`、`/city/service-diagnostics?service=deathcare&limit=1`、`/city/freight-diagnostics?probe=1`），**0 个 POST/PUT/DELETE**；未暂停/改速/存档/拆建/部署/重启 |

**被验文件 SHA-256（快照）**

| 文件 | 大小 / 行数 | SHA-256 |
|---|---|---|
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Industry.cs` | 55,532 B / 916 行 | `4f42cb49e2049c517dee0870420d1a850e000e91db97cd20cf03e0329ea66172` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Services.cs` | 52,332 B / 848 行 | `26fec320e0d90c8da9594c71dd4f020912887982439f54a07bb7bf9215e5b7a6` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Freight.cs` | 36,339 B / 663 行 | `5a06d7c7d7b56d8b56eace2533a5b1bd9f0add25ad2dc131ea2981a7fd4188f2` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.FreightProbe.cs`（新） | 54,929 B / 899 行 | `0c4b404ce92a85b56555c09cc1ca20abc85a19a4787aef59e47bae9e4ad03e30` |
| `bridge/CS2MCP.Bridge/RequestHandlers.cs`（未改） | 21,943 B | `26d7efe9fab28bb79df2d76d0f6c05605a21460a94a45d8bf6e10b35d3228aef`（= t13） |
| `RequestHandlers.Diagnostics.cs` / `.Utility.cs`（未改） | — | `a97b07f4…6efa` / `ef920b6d…131ca`（= t13） |
| `docs/V1-FOLLOWUP-IMPLEMENTATION.md`（t18 说明） | 22,991 B / 97 行 | `fe3026b2e4b5904a155a633f7e6cba3ed126548e1af32d9cb65184bd3aa8c349` |
| `docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`（t17 取证） | 61,455 B | `903d164a9e052a38172f3a2bc00db1938c8bd11c691495a77f55b0e1681cc773` |
| `evidence/t18-followup-build.log` | 3,596 B | `58ce845ca1ca91df6a658e789cab0947df670481945a84d1a3f44709b1e05207` |
| `evidence/verify_t18_model.py`（本轮新增，独立模型） | 24,433 B | `0141d2e8447bf3f58232cfce6dc4bdd32942508a69ddfdbe3489b11645ee0efc` |
| `evidence/verify_t18_model_output.txt`（本轮新增，模型输出） | 5,994 B | `9d64f9c56bdfbb95978c4d84b319655e43c86fdff759dc29c86ee00cc07aeb15` |

**变更范围确认（git 基线 `04a4e34`）**：工作树中 t18 相关的已跟踪改动只有 `RequestHandlers.Diagnostics.{Industry,Services,Freight}.cs` + 新增 `FreightProbe.cs`（`git diff --stat` 仅 3 个桥文件；`README.md`/`docs/PLAYBOOK.md` 的当前 diff 来自进行中的 t20 文档任务，与 t18 无关）。`RequestHandlers.cs`、`Diagnostics.cs`、`Utility.cs`、`docs/DIAGNOSTICS-IMPLEMENTATION.md`（哈希 `4e5e787a…0acb`）、`helpers/`、`helpers/tests/` 均未被 t18 改；t18 报告 `changedPaths` 与文件哈希一致。本轮 verifier 只新增 3 个 evidence 文件（本报告 + 模型脚本 + 模型输出），未改实现/文档/测试；独立重建仅刷新仓库 `bin/Release`（哈希不变）；`helpers/__pycache__` 在验收开始前已存在，非本轮产生。

---

## 2. 命令与结果

### 2.1 独立 Release 重建（不部署）

```powershell
cd "<repo>"
& "<user-home>\.dotnet\dotnet.exe" build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental
```

- **exit 0**；输出：`CS2MCP.Bridge -> ...\bin\Release\CS2MCP.dll`、`已成功生成。 0 个警告 / 0 个错误`（`已用时间 00:00:01.21`；总耗时 1.42 s）。与 t18 自带日志 `evidence/t18-followup-build.log`（本地归档，已被 `.gitignore` 排除，未随仓库分发）的 `0 个警告 / 0 个错误`、构建产物 1,018,368 B / 01:50:09 一致。
- **产物哈希**：t18 报告与构建日志只给出大小/时间、未发布 SHA-256；verifier 在重建前记录到仓库内 t18 产物哈希 **`e9d3731d…799c3`**（1,018,368 B / 01:50:09），独立重建后哈希**再次完全相同**（确定性构建），mtime 更新为 01:53:19。即独立重建产物与平台交付产物字节一致。
- **未部署/未重启**：csproj 的 `DeployToLocalMods` 只在 `SkipDeploy != true` 时执行，本次未复制任何文件；构建前后运行中 `Mods\CS2MCP\CS2MCP.dll` 均 **850,944 B / 00:08:41 / `c8566620…1162`**（哈希不变）；`Cities2` 仍 **PID 7460 / 启动 00:52:59**；模组目录仍仅 `CS2MCP.dll`+`CS2MCP.pdb`。
- **二进制内容**：重建后的 `bin\Release\CS2MCP.dll` 含 UTF-16LE 新字符串 `extractor-jobs-readonly-v1`、`extractorDiagnostics`、`missingCompanyComponents`、`fittingWorkersFormula`、`staffCoverage`、`excludedNoWorkplace`、`configuredCapacityBasis`、`directed-lane-reachability-v1`、`graph-heuristic-not-native-pathfinder`、`one_way_against_route`、`railProbe`、`runtimeStopFlags`、`staffed subset`、`existingCargoTrainLinesInService`；**运行中已部署的 t11 DLL 均不含这些字符串**（只含 t11 字符串）。

### 2.2 只读 live GET 探测（01:56:11，确认运行桥仍是 t11 旧构建、无任何 t18 新字段）

| GET | HTTP / 耗时 / 大小 | 结果 |
|---|---|---|
| `/ping` | 200 / 0.00 s / 80 B | `ok:true, mod:"CS2MCP", version:"0.9.0", gameMode:"Game", isLoading:false` |
| `/state` | 200 / 0.01 s / 229 B | 城市「<private-city>」，`cityLoaded:true, gameMode:"Game"`，`paused:true, selectedSpeed:0.0, frameIndex:12287019, forcedPause:null` |
| `/city/industry-diagnostics?limit=2` | 200 / 0.15 s / 37,706 B | schema `cs2-diag/industry-v1`；`areas` 20 个，**每个 area 均无 `extractorDiagnostics` 键**（area 键：actualExtraction/center/entity/extractorBuilding/extractorCompany/flags/mapFeature/mappedResource/maxConcentration/owner/prefab/reportedReliable/reportedTotalExtracted/resourceAmount/surfaceArea）；返回的 2 个 company 均无 `extractorDiagnostics`；`coverage` 无 `extractorJobs` |
| `/city/service-diagnostics?service=deathcare&limit=1` | 200 / 0.03 s / 5,389 B | schema `cs2-diag/service-diagnostics-v1`；deathcare `metrics` 键仅 `capacity,coverageScore,coveredBuildings,load,loadPercent,maxWorkers,staffedPercent,uncoveredBuildings,unmet,workers`——**无** `staffCoverage/configuredCapacity/runtimeLoad/capacityCoverage/native`；旧字段 `capacity=null, load=null, staffedPercent=null`，`workers=676, maxWorkers=null`（t17 观察到的未修复前状态）；首栋楼无 `configuredCapacity/hearses/facilityData/runtimeLoad` |
| `/city/freight-diagnostics?probe=1` | 200 / 0.05 s / 42,375 B | schema `cs2-diag/freight-v1`；**无顶层 `railProbe`**（`probe=1` 被旧构建忽略）；`cargoStops` 16 条均无 `runtimeStopFlags`；`coverage` 无 `probe` |

解读：运行中的 t11 DLL 正常响应 6 个 t11 端点中的相关 3 个，但完全不包含 t18 任何新字段/新参数行为；t18 新增内容只存在于仓库构建产物，**未部署、未实机执行**，与 t18 说明一致。本轮对实时桥共 5 个 GET、0 个非 GET，未改变暂停/速度/存档；t18 新加字段的运行时行为仍属未验证。

### 2.3 独立 Python 规则复算（非 C# 运行时测试）

```powershell
python -B evidence\verify_t18_model.py
```

[`verify_t18_model.py`](verify_t18_model.py) 不导入实现/测试代码，不含网络；仅把 `Industry.cs` / `Services.cs` / `FreightProbe.cs` 中的聚合、公式、门控与有向图规则按源码逐句转写为 Python，在 t17 实机形状 fixture 与合成边界用例上复算。结果（[`verify_t18_model_output.txt`](verify_t18_model_output.txt)）：**exit 0；`checks 20 total, 20 passed, 0 failed; observations 2`**。

- **Services 聚合（M-ST-1）**：t17 deathcare 42 栋（26×Crematorium01 20/20、12×Cemetery02 10/10、2×Cemetery01 18/18、2×RuinsOldCemetery01 无岗位数据）→ `workers=676, maxWorkers=676, staffedPercent=100.0`；`staffMatchedBuildings=40`、`buildingsWithStaffData=40`、`buildingsWithMaxWorkers=40`；`excludedNoWorkplace=2`；`staffSubsetComplete=true`；`kinds={crematorium:26, cemetery:14, ruin:2}` —— 与 t17 实测计数及 t18 说明 §4 预期一致。
- **Services 边角（M-ST-2 / O-S1）**：若某楼有 `WorkProvider.m_MaxWorkers=10` 但无 `Employee` buffer（另一栋 5/5），模型给 `workers=5, maxWorkers=15, staffedPercent=33.33`，但 `excludedNoWorkplace=0`（缺失 Employee 的楼不在该列表，因为代码只在 MaxWorkers 缺失的 else 分支追加）；`staffMatched=1, staffSubsetComplete=false`，`buildingsWithStaffData=1` vs `buildingsWithMaxWorkers=2` 仍暴露不一致，且不会按 0 填充 workers。见 V1-F3。
- **Extractor 规则（M-EX-1…11）**：与源码逐项一致并符合文档：
  - `cells = surfaceArea/64`：512 m²→8、768 m²→12；`fittingWorkers = min(1e6, ceil(mpc*cells/2))`（含小数 mpc=1.5/2.5）。
  - 增长门：`employees==currentMax && fitting-currentMax>1 && outputStored<storageLimit`；`predictedNextMaxWorkers` 按 `cur<80 ? min(80,fitting) : cur+1`，满仓且 `cur>5` 时 `cur-1`；`predictionOnly=true`。
  - 例：8 cells、mpc=1、0/0、stored 0<limit 1000 → fitting=4、canGrow=true、predicted=4、gate `[current_max_workers_zero]`、assessment `growth_gates_open_prediction_only`；mpc=0 → fitting=0、canGrow=false、predicted=0、gates `[max_workers_per_cell_zero, fitting_workers_le_1, current_max_workers_zero]`、assessment `max_workers_per_cell_zero_expansion_never_helps`；cap 80/fitting 100 → predicted 81；满仓 cur=40 → predicted 39、`output_storage_full_cap_may_shrink`；等工人（employees5≠cap20）→ predicted 20、`waiting_for_workers_to_fill_current_cap`；fitting≤1 → `fitting_workers_le_1 + area_too_small_for_one_position` + `scale_below_one_position`；缺链路/缺 `IndustrialProcessData`/缺 7/9 组件 → 数值 null（不伪造 0）+ 对应 gate + `company_not_processed_or_chain_incomplete`。
  - 该模型是**规则/算术复算**，不替代 Unity 运行时实测（组件是否真在预期实体上、IL 规则是否与当前游戏版本一致仍须部署后核对）。
- **Rail 有向图规则（M-RL-1…7）**：forward A→B→C 可 `reachable:true, hops=2`；Twoway 双向可达；Invert 仅反向（C→A true、A→C false）；不连通 → `false + line_break_gap`；站点邻边无 Train TrackLane（unknown）→ `null + direction_unknown_edges_on_path`。**同时暴露 V1-F1**：反向单向场景（A→B 边，pair 从 B 到 A）未得到文档声称的 `one_way_against_route`，而是 `reachable:false + switch_no_turn_or_direction_conflict`；对 600 组（图×起点×终点）穷举，`undirectedConnected && !directedReach && reverseReach` 命中 **0** 次 → 该分支不可达。见 §4 V1-F1。

---

## 3. 静态审查（逐项）

### 3.1 `Industry.cs`：`extractorDiagnostics` 字段 / 公式 / null 语义（对应说明 §2）

| 说明/需求 | 代码位置与核对结果 |
|---|---|
| 9 项公司组件存在性 `queriesPresent[]` / `missingCompanyComponents[]` | `Industry.cs:87-91` 数组 = `CompanyStatisticData, ExtractorCompany, PropertyRenter, Resources, PrefabRef, WorkProvider, UpdateFrame, CompanyData, Employee`（9 项，与文档一致）；`:119-136` `HasComponent/HasBuffer` 逐项判定；任一缺失 → gate `company_missing_required_component`（`:136`）；company 不存在/空 → `available:false, reason:"company_entity_missing"`（`:112-118`） |
| `company` / `building` / `companyPrefab.industrialProcess` | `:290-307`；`IndustrialProcessData` 先公司实体、再公司 prefab（`:140-153`），缺 → `industrialProcess:null` + `industrialProcessMissingReason`（`:306`）+ gate `industrial_process_data_missing`（`:156`）；字段 source/outputResource/outputAmount/maxWorkersPerCell/workPerUnit/isImport 与文档吻合 |
| `propertyRenter` 链 | `:159-180, 310-316`：`PropertyRenter.m_Property` → `property`，`Attached.m_Parent` → owner；逐级 `Exists/HasComponent/HasBuffer` 守卫并给 `no_property_renter / property_missing_attached / owner_missing / owner_missing_subarea_buffer` |
| `area{known,cells,surfaceAreaTotal,cellSize:64,ownerSubAreaCount,lotAreas,lotAreasTruncated,basis}` | `:181-206, 317-327`：遍历 owner `SubArea` buffer（`isReadOnly:true`），只累计同时带 `Lot` 与 `Geometry` 的子区 `m_SurfaceArea`；`cells = round(surfaceArea/64, 4)`；lotAreas ≤50（`lotAreasTruncated = Count>=50`，恰为 50 时也标 truncated 的轻微保守，文档一致）；`cells<=0` → `area_cells_zero` |
| `workforce.employees` / `currentMaxWorkers` / `maxWorkersSource` | `:213-214`：company `Employee` buffer 长度（`isReadOnly:true`）；`WorkProvider.m_MaxWorkers`（公司实体）；`:330-333` 注明是 ExtractorAISystem 维护的真实 cap；缺任一为 null；`:275` `employees != currentMaxWorkers` → `not_fully_staffed`；`:277` cap==0 → `current_max_workers_zero` |
| `fittingWorkers` / 公式 | `:215-216`：`Math.Ceiling(mpc * areaCells / 2.0)`，上限 1,000,000（内部防溢出 guard，文档公式未提上限）；`:334-336` 原样输出公式字符串；`:263-274` 处理 `fitting_workers_le_1`、`area_too_small_for_one_position`（仅 mpc>0）、`fitting_not_above_current` |
| `outputStored` / `storageLimit` / `outputFull` | `:218-239`：公司 `Resources` buffer（`isReadOnly:true`）中输出资源 `m_Amount` 求和（`matched || resBuf.Length==0` 才给数值；有其它资源但无输出资源项 → null，不伪造 0）；`StorageLimitData.m_Limit`（公司实体，无合并升级）；`outputFull = limit>0 && stored>=limit`（`:240`）；`output_storage_full` gate（`:276`） |
| `canGrow` / `predictedNextMaxWorkers` / `nextMaxWorkersIfUpdated` / `predictionOnly` | `:241-262`：canGrow 五输入全有才计算，规则与 t17 IL 一致；预测 `cur<80 ? Math.Min(80,fitting) : cur+1`，否则满仓且 `cur>5` 时 `cur-1`，否则不变；任一输入缺失 → null；`:344-347` 两个预测字段同值、`predictionOnly:true`、rule 文本；无任何写回代码 |
| `gateReasons[]`（14 个代码） | 代码实际可产生：`company_missing_required_component, no_property_renter, property_missing_attached, owner_missing, owner_missing_subarea_buffer, area_cells_zero, industrial_process_data_missing, max_workers_per_cell_zero, fitting_workers_le_1, area_too_small_for_one_position, fitting_not_above_current, not_fully_staffed, output_storage_full, current_max_workers_zero` —— 与说明 §2.1 列表逐一对应；`fitting<=1` 时若 mpc>0 同时给两个原因 |
| `assessment`（8 种） | `:278-289` 顺序：链不完整 → mpc<=0 → canGrow → fitting<=1 → outputFull → 等工人 → fitting 不高于当前 → `unknown_gate_state`；与说明 §2.1 完全一致；不会把 0 归因为单一根因 |
| `raw{...}`、`rawComponents`、`?includeRawComponents=true` | `:349-367`：raw 含 companyStatsPresent/resources/resourcesTruncated/storageLimitSource/workProviderRaw/employeeBufferLength/surfaceAreaTotal；`includeRaw` 时追加 `rawComponents{Workplaces_note, ExtractorFacilityOnCompany(bool), UpdateFrame{note}, resourcesFullBuffer}`；`Workplaces/FreeWorkplaces` 仅字符串说明，未被当作组件读取；`UpdateFrame` 只读存在性不读 `m_Index`；`includeRawComponents` 解析 `:518` 默认 false，向上传入各调用点 |
| `extractorRaw` / `reportedTotalExtracted` | `:478-491` `DiagExtractorRaw`：resourceAmount/maxConcentration/extractedAmount/workAmount/harvestedAmount/totalExtracted/workType/note（8 字段与说明一致）；`:714-720, 795` 挂到 area；`totalExtracted` 仍标 unreliable，`coverage.reportedTotalExtracted="unreliable"`、`actualExtraction=false/actualEmployees=false/companyLedger=false`（`:884-887`）未变 |
| `inspect=index:version` | `:519-527` 解析+`Exists` 校验，失败/陈旧 → **404 JSON** `inspect entity '...' does not exist ...`；`DiagInspectEntity`（`:372-476`）返回 `present/absent/readOnly:true/raw`，对带 PropertyRenter 公司同时附 `extractorDiagnostics`；覆盖文档列出的组件（PrefabRef/Transform/Building/Attached/Owner/PropertyRenter/ExtractorCompany/WorkProvider/Employee/Renter/Resources/StorageLimitData/IndustrialProcessData/ExtractorFacility/Extractor/Geometry/Lot/SubArea/OwnedVehicle/DeathcareFacility/Hospital/GarbageFacility/School/FireStation/PoliceStation/Park） |
| `extractorBuilding.outputStored` 改为真实值 | `:764-778, 804-808`：从 `extractorDiagnostics.workforce.outputStored` 取回并输出；原 t11 为恒 `null`（git diff 仅此 1 行替换）；缺失时仍 null |
| 每个 area 与每个 extractor 公司条目带 `extractorDiagnostics` | `:843`（companies 中 `c.Kind=="extractor"`），`:766-775`（area 顶层；无有效公司/建筑时给 `available:false` + reason）；`coverage.extractorJobs` 新增（`:889-899`）与 `rawComponents`/`inspection` 标记 |
| 参数/降级安全 | `TryGetBool` 容错（无效值按 false）；`inspect` 空串忽略；各 `HasComponent/HasBuffer` 后才 `GetComponentData/GetBuffer`；`GetBuffer` 全部 `isReadOnly:true`（§3.4 grep）；`DiagResourceName`/`IndustrialProcessData` 缺失不抛异常。未见因用户参数导致的 500 路径（未实机运行时验证） |

### 3.2 `Services.cs`：staffed 子集聚合 + capacity/runtime/hearse（对应说明 §4）

| 说明/需求 | 代码位置与核对结果 |
|---|---|
| staffed 子集聚合（不计 0、排除楼列名单） | `:581-637`：仅对 `Employees.HasValue` 的楼累加 workerSum、仅对 `MaxWorkers.HasValue` 的楼累加 maxSum；任一存在才给 `workers/maxWorkers`；`staffedPercent` 仅 `maxWorkers>0` 时计算（`:758`）；`excludedNoWorkplace` 仅收录 **MaxWorkers 缺失** 的楼（`:602-610`，见 V1-F3）；`staffMatched = count(MaxWorkers && Employees)`；`staffSubsetComplete = staffMatched>0 && staffMatched == count(MaxWorkers || Employees)`（`:634-635`） |
| staffCoverage 字段 | `:759-767`：buildingsWithStaffData、buildingsWithMaxWorkers、staffMatchedBuildings、totalBuildings、aggregation 文本、excludedNoWorkplace；`coverageFlags.staff = staffSubsetComplete`（`:793`） |
| 旧字段语义保持 | `:663-665, 673` 逐楼 `load=null, loadPercent=null, capacity=null, coverageScore=null`；`:748-750, 781-783` metrics `capacity/load/loadPercent/coverageScore/coveredBuildings/uncoveredBuildings` 仍 null；`:791-794` `coverageFlags.capacity=false, load=false, coverage=false`；`unmetReasons` 中 `capacity/staff/coverage/...` 仍 `count:null, confidence:"unknown"`。git diff 对旧行只改了 `kind`（ruin）、`maxKnown→staffSubsetComplete` 与 note 文案，其余旧字段保留 |
| `kind:"ruin"` 与 deathcare 归类 | `:98-104`：名称含 ruin 的建筑 kind=`ruin`（仍归 deathcare 服务）；Crematorium/Cemetery/其他死亡服务分别 `crematorium/cemetery/deathcare_facility`；t17 live 预期 kinds 26/14/2（模型 M-ST-1 复算一致） |
| 逐楼 `configuredCapacity` | `:223-235` deathcare：prefab `DeathcareFacilityData.m_StorageCapacity`（hearseCapacity/processingRate/longTermStorage 进 `facilityData`）；healthcare `HospitalData.m_PatientCapacity`（`:263-273`）；garbage `GarbageFacilityData.m_GarbageCapacity`（`:277-288`）；education `SchoolData.m_StudentCapacity`（`:293-300`）；fire `FireStationData.m_FireEngineCapacity`（`:305-312`）；police `PoliceStationData.m_PatrolCarCapacity`（`:317-329`）；parks `ParkData.m_MaintenancePool`（`:333-341`）。全部读取 **prefab 实体基础组件（不合并升级）**；缺组件/缺 prefab → `Capacity=null` + `CapacityUnavailableReason`（不写 0）；`capacityBasis` 字段注明来源 |
| 逐楼 `runtimeLoad` | deathcare 运行时 `DeathcareFacility.m_LongTermStoredCount` → `Load`（`:236-253`），并解码 flags（HasAvailableHearses/HasRoomForBodies/CanProcessCorpses/CanStoreCorpses/IsFull）到 `nativeRaw.deathcareFacilityDecoded`；其它服务 runtimeLoad=null + reason；`runtimeLoadPercentOfConfiguredCapacity` 仅两者齐全且 capacity>0（`:672`） |
| 聚合 `metrics.configuredCapacity/runtimeLoad` + coverage | `:611-625, 636-637, 751-755, 768-780`：仅对有值楼求和；`capacityCoverage{buildingsWithCapacity,totalBuildings,missing[],basis}`、`loadCoverage{buildingsWithLoad,totalBuildings,basis}`；无数据给 null 不是 0 |
| 灵车统计 `hearses` | `:352-425`：`OwnedVehicle` buffer（`isReadOnly:true`）→ 每辆有 `Game.Vehicles.Hearse` 组件的车计入 `hearseCount`、解码 `m_State` 六标志（Returning/Dispatched/Transporting/AtTarget/Disembarking/Disabled）、从车辆 prefab `HearseData.m_CorpseCapacity` 求 `corpseCapacity`、`vehicles` 最多 40 条、`vehiclesTruncated = hearseCount>40`；无 buffer → `known:false + reason`（不伪造 0） |
| `metrics.native`（仅 deathcare） | `:703-734`：configuredHearseCapacity/configuredStorageCapacity（仅 withData>0 时求和）、configuredHearseCapacityBuildings、longTermStoredBodies、hearseCorpseCapacityTotal、hearseDataBuildings、ownedHearses、hearsesByState 六项、basis、coverageNote；其它服务 `native=null`（`:703, 788`） |
| 不读原生覆盖率 | 未引用 `ServiceCoverageSystem`/`Game.Net.ServiceCoverage`；`includeCoverage=true` 仅追加警告并保持旧字段 null/false（`:800-803`）；未使用 `service-budgets.buildings`；无任何写操作。 |

### 3.3 `Freight.cs` + `FreightProbe.cs`：只读铁路 probe（对应说明 §3）

- **默认向后兼容**：git diff `Freight.cs` 仅 **+10 行、0 删除**：新增 `bool probe = DiagProbeRequested(request)`；`railProbe = null`，仅 `probe` 为真时调用 `DiagBuildRailProbe`；`cargoStops[]` 追加 `runtimeStopFlags`；顶层追加 `railProbe`、`coverage.probe`、`coverage.railProbeNativePathfind=false`。旧字段、旧顺序、静态 `proposal` 校验逻辑原样保留。
- **路由/方法**：未新增路由（`RequestHandlers.cs` 未改）；handler 沿用首句 `DiagGetOnly`（非 GET→405）。
- **只读安全静态审计（对 4 个被改/新文件全量 grep）**：未出现可执行的 `CreateEntity`（除 `CreateEntityQuery` 读查询——FreightProbe 仅 `:251` 一处建 Edge+Curve+PrefabRef 查询并 `Dispose`）、`AddComponent/RemoveComponent/SetComponentData/SetBuffer`、`EntityManager.Set`、`ApplyMode`、`PathfindSetupSystem`、`RouteToolSystem`、`BridgeTransitToolSystem`、`toolSystem`、`SetAutoPause/SimRun/SimControl/SaveGame/LoadGame/GameManager`、`World.Create/Destroy`、组件写入。命中的 `ApplyMode/PathfindSetup/RouteToolSystem/Queue*/CreateEntity` 全部是**注释或字符串**（`:27-28, :536, :565, :581` 等）；全部 `GetBuffer` 均带 `isReadOnly: true`（Industry 9 处、Services 3 处、Freight 1 处、FreightProbe 1 处）；`Queue<...>` 仅是 `DiagProbePair` 内 BFS 的 `System.Collections.Generic.Queue`（`:783-814`）。`GetOrCreateSystemManaged` 只取只读 `PrefabSystem`（`:245`）与既有 `CityStatisticsSystem`（Services `:563`，t11 既有）。**未发现任何写游戏/工具激活/原生寻路调用。**
- **probe 参数**：`DiagProbeRequested`（`:109-114`）接受 `""`（`?probe` 空值）、`1`、`true`、`yes`、`reason`、`rail`（大小写/空白规范化），其它值（0/false/no/垃圾）→ false；说明 §3 列了 `1|true|reason|rail` 和空值，未列 `yes`（无妨碍）。
- **`runtimeStopFlags`**：`DiagStopRuntimeFlags`（`:116-137`）仅在 `HasComponent<TransportStop>` 时读取 `m_Flags`（Active/AllowEnter 解码、`flagNames`、accessRestriction 实体/存在性、comfort/loading、source）；缺组件 → `known:false+reason`。用于默认响应 `cargoStops[]`，纯读。
- **RouteConnectionData 解码**：`:139-163` 缺 prefab/缺组件 → `{found:false, source}`；存在则解 11 个字段（access/route connection type、track type、road type、routeSizeClass、startLaneOffset、endMargin、requireAuthorization、pathAccessRequirement），`ToString()` 仅输出，不写。
- **全量轨道扫描**：`DiagBuildRailProbe`（`:243-586`）建立 `Edge+Curve+PrefabRef`（排除 Temp/Deleted）查询；按 prefab 名含 `Train` 且排除 RoadPrefab/PathwayPrefab、名称含 station/stop/depot 的边；对每条边只读 `SubLane` buffer，把带 `TrackLane` 的 lane 解 flags（Twoway/Invert 决定 Forward/Backward：`Twoway→both`、`Invert→backward`、否则 forward；`:325-329`）、speedLimit/curviness、prefab `TrackLaneData.m_TrackTypes`（仅 Train 兼容计入，缺 TrackLaneData 时按兼容 true）与 `ConnectionLane`（flags/type 计数）；无边 TrackLane 的边标 `DirectionUnknown=true`（`:370-374`）且不加有向弧（`:388`）；无向并查集仍包含全部边（`:404-415`）。计数 `counts` 16 个字段与说明 §3 一致（`:537-555`），并输出 `edgesDirectionUnknown`。
- **Route/prefab/pairs/proposal**：routePrefab 只读解析（`resolved/locked/error/snapDistanceMeters/routeConnectionData`，`:417-438`）；`routeConnectionDataMismatches` 四类 code（`:863-895`）；只处理 **active cargo train stops**（`:444-456`），pairs = each active local × each active outside（`:453-464`）；`proposalPairs` 仅在 `hasProposal && type==Train && cargo && stops` 时按 `?stops` 顺序解析站（含建筑内含站，`:465-500`）并逐对调用同一判定（`addBlockers=false`）；`blockers` 按 `code|scope` 去重（`:521-528`），confidence 区分 `observed-ecs` / `observed-ecs-graph` / `hypothesis`；`sampleEdges` ≤30（优先站台自有/邻近边，`:502-519`）；`nativePathInfo.available=false`（`:565`）；`coverage.directedReachability = edgesWithTrack>0`、`nativePathfind:false, applied:false` 与 limitations 文本（`:567-582`）。
- **有向可达性判定**：`DiagProbePair`（`:751-861`）——节点集合取各站解析边的端点集（`resolvedStartNodes`，`:705-711`；配对时两端皆读该键）；无节点 → null + `from/to_stop_no_rail_nodes`；forward BFS 可达 → true + directedHops；无向不连通 → false `line_break_gap`；否则反向 BFS，若 reverseReach → false `one_way_against_route`；否则 start/target 邻边有未知方向 → null `direction_unknown_edges_on_path`；否则 false `switch_no_turn_or_direction_conflict`；非 true 追加 `native_unknown`；返回 `confidence:"graph-heuristic-not-native-pathfinder"`、`nativePathfind:false`、note “reachable:true does NOT prove native pathfinder”。**发现 V1-F1（reverse BFS 用了 inArcs 导致 `one_way_against_route` 分支不可达）与 V1-F2（`existingCargoTrainLinesInService` 硬编码 0）**，见 §4。
- **未验证的运行时假设**：`TrackLane`/`ConnectionLane` 是否确在 Train 边的 `SubLane` buffer；`TrackLaneData`/`RouteConnectionData` 是否可直接从 lane/stop/route prefab 实体读取；`SubLane`/`PrefabRef` 缺失时 lane 计入 `OtherLanes` 或 prefab name null（代码安全但仍需实测）；`TransportStop.m_Flags` 位语义；station Owner 链深度仅 4 且只在首跳回退 `Attached.m_Parent`（`:639-675`，后续仅沿 `Owner.m_Owner`），若真实站台层级更深/经 Attached 连接，chain/owned edges 会为空并回退 250 m 启发式（`railAccessSource` 明示）——说明 §5 第 3/5 条已列风险。

### 3.4 文档 `V1-FOLLOWUP-IMPLEMENTATION.md` 与代码/构建日志对照

- 状态声明（顶部 line 4）与 §5 line 83/85：构建 0/0、产物 1,018,368 B/01:50:09、运行中 DLL 850,944 B/00:08:41、未部署未重启、未实机验证 —— 全部与 §1/§2 实测吻合（部署哈希更新见 §1：现运行是 t11 构建，旧于 t18）。
- §2/§3/§4 字段清单与阈值、公式、gate/assessment 名称、counts/coverage 命名经 §3.1–3.3 逐项核对与源码一致；偏差/遗漏见 §4（V1-F1/F2/F3；`probe=yes` 未列；文档 §2.1 未提 fitting 1e6 防溢出上限；`lotAreasTruncated` 恰 50 也标 truncated）。
- §5 部署清单/回滚说明清晰（备份旧 DLL/PDB → 关游戏 → 仅复制 Release DLL → 重启加载 → GET-only 冒烟 → 任何异常回滚）；未声称已执行。构建日志 `t18-followup-build.log` 的 4 个文件行数/字节数与实际一致，静态审计命中项与我们的 grep 一致。

---

## 4. 问题清单（severity）

> **无 blocker、无 medium。** 以下 3 条 Low 均为静态/文档级、不影响本次源码+构建交付；建议在依赖对应诊断字段或下次构建时修正。

| ID | 严重度 | 位置 | 问题 | 证据 | 建议 |
|---|---|---|---|---|---|
| **V1-F1** | **Low**（诊断 reason code 缺陷；非安全/不产生假 `reachable:true`） | `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.FreightProbe.cs:804-820`（反向 BFS 从 `tn` 出发沿 `inArcs`）；文档 `docs/V1-FOLLOWUP-IMPLEMENTATION.md:58`、`docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md` 要求 `one_way_against_route` | `inArcs[v]` 存的是指向 `v` 的前驱；从目标节点 `tn` 出发沿 `inArcs` 能到达的节点正是“能到达目标”的节点，与已经返回 `directedReach=false` 的前向 BFS 是同一可达关系。因此 `reverseReach` 在进入 else 分支时恒为 false，`one_way_against_route` 分支**不可达**；反向单向场景（如 A→B 边、pair 从 B 到 A）会落到 `reachable:false + switch_no_turn_or_direction_conflict (+native_unknown)`，原因码与文档不符。二元 `reachable` 仍为 false（方向冲突结论不误判为 true），且 confidence 仍标 graph-heuristic/blocker 为 hypothesis、`nativePathfind:false`，故不构成安全或假阳性问题 | 独立模型 M-RL-2（A→B→C 的 C→A：`reachable=False, undirected=True, forwardBFSfromC=False, reverseReach=False, reasons=[switch_no_turn_or_direction_conflict, native_unknown]`）；M-RL-7 对 600 组小图穷举 `undirected && !directed && reverseReach` 命中 0 次；代码 `:804-820`、`inArcs` 构造 `:391-401` | 把反向探测改为：从前向失败的信息出发，从**起点节点集合 `sn` 沿 `inArcs`** 遍历（或从目标 `tn` 沿 `outArcs`），能到达对方 ⇒ 存在反向可行路径 ⇒ `one_way_against_route`；或在文档/输出中删除该 reason code 并在 `coverage.limitations` 说明反向单向会归入 `switch_no_turn_or_direction_conflict`。部署烟测时对一条单向轨道反向 pair 核对 reason code；非阻塞 |
| **V1-F2** | **Low**（字段硬编码/会过时） | `...FreightProbe.cs:564`（`["existingCargoTrainLinesInService"] = 0`）；说明 `V1-FOLLOWUP-IMPLEMENTATION.md:62` | 该字段名表示“当前在运营的货运列车线数”，但代码硬编码常量 0，并未从已解析的 `existingCargoRoutes`/`cargoRouteCounts` 或 `/transit/lines` 取值。t17 实机快照确实是 `existingCargoRoutes.total=2, counts.train=0, ship=2`，所以当前基线值 0 碰巧正确；一旦出现任何 cargo train 线，该字段将持续报 0，属于会过时的伪测量值（与“取不到就 null 不编造”的总体原则相悖）。文档只写 `existingCargoTrainLinesInService:0`，未标明是硬编码 | 代码 grep 仅 `:564` 一处 `= 0`；t17 文档 `V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md:142` 记录 live `existingCargoRoutes` counts train 0；实时 01:56 的旧 t11 响应无该字段 | 用已解析的 `cargoRouteCounts["train"]`（或 `/transit/lines` 中 `isCargo && type=="train"` 计数）替代常量；若本版本不打算统计，则置 `null` 并在 `coverage.limitations` 写明“不读取现有货运线”，不要输出 0。补一条“存在 1 条 cargo train 线时字段为 1”的静态/单元验证；部署后与 `/transit/lines` 对账 |
| **V1-F3** | **Low**（文档精度/边角可观测性） | `...Services.cs:595-610`（`excludedNoWorkplace` 仅在 `MaxWorkers` 缺失时追加）vs 说明 `V1-FOLLOWUP-IMPLEMENTATION.md:67`（“缺失的楼列入 `excludedNoWorkplace`”） | 若某栋楼有 `WorkProvider.m_MaxWorkers` 但缺 `Employee` buffer，它不会进入 `excludedNoWorkplace`（该列表只收 MaxWorkers 缺失的楼），却也不计入 workers 总和；`staffedPercent` 会以它计入分母而降低，读者无法从 excluded 列表看出这栋楼为何缺少贡献。当前 live 死亡服务楼要么两者都有、要么（Ruins）两者都无，因此 t17 fixture 结果 676/676/100 与 excluded=2 不受影响；`staffCoverage` 的 `buildingsWithStaffData` vs `buildingsWithMaxWorkers`、`staffMatchedBuildings`、`staffSubsetComplete=false` 仍能暴露该情况，且不会按 0 计入 workers | 独立模型 M-ST-2：MaxWorkers=10/无 Employee + 5/5 → `workers=5, maxWorkers=15, staffedPercent=33.33, excludedNoWorkplace=0, staffMatched=1, buildingsWithStaffData=1, buildingsWithMaxWorkers=2, staffSubsetComplete=false`；代码 `:595-610, 634-635, 759-767` | 在 `excludedNoWorkplace`（或新增 `partialStaffData[]`）同时列出“缺 Employee buffer”的楼并注明原因；或把文档改为“缺 WorkProvider 的楼列于 excludedNoWorkplace；缺 Employee 的楼由 staffCoverage 计数/staffSubsetComplete 暴露”。非阻塞 |

**Info / 残余风险（非缺陷，部署前必须实机核对）**

1. **从未在 Unity 运行时执行**：t18 新字段/新参数只在编译后存在于仓库 `bin\Release`（哈希 `e9d3731d…799c3`）；运行中是 t11 DLL（§2.2 实测 3 个端点响应均不含任何 t18 新字段）。因此所有 ECS 组件位置/字段/语义假设（`IndustrialProcessData`/`StorageLimitData`/`Resources` 在公司或 prefab 实体；`PropertyRenter→Attached→owner SubArea(Lot+Geometry)` 链；`TrackLane`/`ConnectionLane` 在 Train 边 `SubLane`；`TrackLaneData`/`RouteConnectionData`/`DeathcareFacilityData`/`HearseData` 等 prefab 组件；`OwnedVehicle`/`Hearse`；`UpdateFrame` 存在性）都只在源码层匹配，尚未由真实响应证实。若假设不成立，代码设计为输出 null + gateReasons/blockers（不会伪造 0/绿色），但仍需冒烟确认。
2. **性能未实测**：`?probe=1` 每次全量扫描所有 Edge+Curve+PrefabRef、对每条边 `prefabSystem.GetPrefab<PrefabBase>`（在名称过滤前）并扫描匹配 Train 边的 SubLane/组件，另建并查集/BFS/样本；说明估计 <100 ms，但未 benchmark。Industry `extractorDiagnostics` 每轮对每个 extractor 区/公司重复读 SubArea/Resources/组件，国家 20 区量级可接受但未计时；大城市（数千建筑、更多公司）下 `service-diagnostics` 新增 prefab 组件读取（每楼 1-2 次）与 `OwnedVehicle` 遍历亦未做性能回归。部署后应先只读单端点冒烟测耗时，若逼近桥 10 s 主线程响应预算需回滚/优化。
3. **启发式而非原生寻路**：`railProbe` 的 `reachable:true/false` 仅是“共享节点 + TrackLane 方向标志”的静态有向图近似（`confidence:"graph-heuristic-not-native-pathfinder"`、`nativePathfind:false`、`applied:false`；`reachable:true` 不证明可建线/可通车，`false` 也只是 hypothesis 阻塞提示）。`TrackLane`/`ConnectionLane` flags 的精确运行时优先级、信号/车辆/站台调度/道岔转向规则未建模；站台接入优先 Owner 链（深度 ≤4，仅首跳支持 Attached 回退）否则 250 m 中点启发式；未知方向仅在无向连通且无反向路径时给 null（V1-F1 修复时一并审视）。绝不可据此自动建线或创建车辆。
4. **prefab 基础值不合并升级**：`configuredCapacity`/`DeathcareFacilityData`/`HearseData`/`IndustrialProcessData`等读的是基础 prefab 实体，未合并 `InstalledUpgrade`/扩展；实际容量可能更高。文档已注明；需要精确值时后续另做升级合并。
5. **构建产物与部署**：t18 报告/日志未给 SHA-256（verifier 已记录重建前/后一致哈希）；独立重建把 bin mtime 从 01:50:09 更新到 01:53:19、哈希不变。部署需用户批准并走说明 §5 清单；产物包含工作树中此前已有的未提交/已提交桥改动（当前 HEAD 04a4e34 已包含 t11/t14；t18 仅加 4 个文件），部署前确认范围。部署完成后必须逐项验证新字段（见 §5）。
6. **文档小遗漏**：`probe` 接受 `yes` 未列入说明；`fittingWorkers` 内部 1,000,000 上限未写；`lotAreasTruncated` 在恰 50 条时也为 true（保守）；`existingCargoTrainLinesInService` 见 V1-F2；文档 §2.1 `rawComponents` 说 `UpdateFrame` 仅存在性（代码一致）。均不影响使用。

---

## 5. 是否可交付 & 部署前必须验证项

**可以交付（源码与 Release 构建）：** 独立重建 exit 0、0 警告/0 错误；产物与 t18 交付字节一致（SHA-256 `e9d3731d…799c3`，1,018,368 B）；改动仅限声明的 4 个 C# 文件（相对 t11 `04a4e34`：`git diff --numstat -- bridge/CS2MCP.Bridge` → Freight **+10/-0**、Industry **+462/-3**、Services **+320/-7**；新增 FreightProbe 899 行；路由表/既有 t11 其它文件/helper/tests/文档未被 t18 改）；静态只读审计未发现写操作/工具激活/原生寻路调用；默认响应向后兼容（Freight 无 `probe` 时 `railProbe:null`、旧字段全保留，`runtimeStopFlags` 为新增字段；Services 旧 capacity/load/coverageScore 仍 null、coverageFlags.capacity/load/coverage 仍 false；Industry 旧字段保留、仅 3 行替换为扩展/真实 outputStored）。**无 blocker/medium；3 条 Low 建议部署前或下次迭代修（尤其 F1 reason code 与 F2 硬编码计数不涉及安全，但影响诊断可信度描述）。**

**不得在部署/冒烟前宣称“实机可用”**：当前运行桥仍是 t11 DLL，t18 字段未在任何真实响应中出现；本轮仅以只读 GET 证实旧构建缺少全部新字段。

**部署前/首次部署后必须验证（用户批准后；全程 GET-only，异常立即回滚备份 DLL）：**

1. 备份现运行 `Mods\CS2MCP\CS2MCP.dll`（850,944 B / `c8566620…1162`）与 `CS2MCP.pdb`；关闭游戏到桌面；仅复制 `cs2-comayor\bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll`（确认哈希 `e9d3731d…799c3`，1,018,368 B）；重开加载存档；`GET /ping` 仍 `CS2MCP 0.9.0`、`/state cityLoaded=true`。不要动存档/速度。
2. `GET /city/service-diagnostics?service=deathcare&limit=50`（只读）：核对 `metrics.workers=676`/`maxWorkers=676`/`staffedPercent=100`（以当时存档为准）；`staffCoverage.excludedNoWorkplace` 仅含 2 座 `RuinsOldCemetery01`（kind=`ruin`，kinds 26/14/2）；`metrics.configuredCapacity/runtimeLoad/native`、逐楼 `configuredCapacity*/runtimeLoad*/facilityData/hearses{...}` 有值/有理由，旧 `capacity/load/loadPercent/coverageScore` 仍 null、`coverageFlags.capacity/load/coverage=false`。核对 V1-F3（若出现 MaxWorkers 有而 Employee 缺的楼，确认 staffCoverage 计数暴露且无 0 填充）。
3. `GET /city/industry-diagnostics?includeRawComponents=true&limit=5` 与 `GET /city/industry-diagnostics?inspect=<当前 extractor 公司或建筑 index:version>`：核对每个 area/ extractor 公司有 `extractorDiagnostics`；`queriesPresent` 9 项与 `missingCompanyComponents`；`propertyRenter` 链、`area.cells`（对照 m_SurfaceArea/64）、`workforce.{employees,currentMaxWorkers,maxWorkersPerCell,fittingWorkers,outputStored,storageLimit,outputFull,canGrow,predictionOnly,gateReasons,assessment,predictedNextMaxWorkers}`；若输出 null/链不完整，按 gateReasons 判断是假设不成立还是数据确实缺失，**不把 predictedNextMaxWorkers 当实际回写**；核对 `extractorBuilding.outputStored` 为真实 Resources 求和；`inspect` 实体过期应 404 而非 500；用当前响应 ID，勿用旧缓存 ID。
4. `GET /city/freight-diagnostics?probe=1`（无 type/stops）与 `...?probe=1&type=train&cargo=true&stops=<当前 active 货站>:<ver>&<active 外联>:<ver>`：核对 `counts.trackLanes>0`（若为 0 则所有 reachable 应为 null 并给 `stop_lane_not_found`，不是假 true）、`stops[].stationChain/railAccessSource/ownedRailEdgeCount/startLanes/routeConnectionData`、`pairs[]`、`proposalPairs[]`、`blockers[].confidence`、`routeConnectionDataMismatches`、`nativePathfind:false/applied:false`；**特别核对 V1-F1**：对一条明确单向的轨道反向 pair，确认当前 reasonCodes 是 `switch_no_turn_or_direction_conflict` 还是修复后的 `one_way_against_route`；**核对 V1-F2**：把 `existingCargoTrainLinesInService` 与当前 `/transit/lines` 中 `isCargo && type=="train"` 计数对比（若存在货运列车线应暴露硬编码 0）。
5. 默认响应兼容性：`GET /city/freight-diagnostics`（不带 probe）应 `railProbe:null`、无 `probe` 触发，且旧顶层键仍为 16 个（t11 合同）+ 新增 `runtimeStopFlags`；`GET /city/service-diagnostics` 旧字段 null/false 与新字段并存；旧 t11 字段名/类型不破坏现有 doctor/README 消费者；`GET /city/industry-diagnostics` 旧 area/company 字段保留（仅 outputStored 从恒 null 变为真实/仍 null）。
6. 性能/稳定性：记录各新字段端点响应时间（尤其 `freight?probe=1`、`industry?includeRawComponents=true&limit=500`、`service-diagnostics?service=all&includeBuildings=true&limit=500`）与 `snapshot.stable`；若接近 10 s 或超时/500/字段异常，停止重试并按说明备份回滚旧 DLL、重启，带回响应原文离线修复。全程只 GET，不建线、不写存档、不调用原生 preflight。

---

## 6. 交付物与复现

- 本报告：[`evidence/v1-followup-t18-verification-2026-12-22.md`](v1-followup-t18-verification-2026-12-22.md)
- 独立规则复算脚本：[`evidence/verify_t18_model.py`](verify_t18_model.py)（纯标准库，无网络/无 live 访问）
- 模型输出：[`evidence/verify_t18_model_output.txt`](verify_t18_model_output.txt)（20 PASS / 0 FAIL / 2 OBS）
- 复现命令（不接触实时 8642）：

```powershell
cd "<repo>"
& "<user-home>\.dotnet\dotnet.exe" build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental   # exit 0, 0 warnings / 0 errors
python -B evidence\verify_t18_model.py          # 20/20 checks, 2 observations; exit 0
git diff --stat -- bridge/CS2MCP.Bridge         # t18: Industry/Services/Freight modified (+ FreightProbe untracked)
```

（本报告 §2.2 live GET 需桥在线；运行中若是 t11 旧 DLL 只能验证“新字段缺失”；本轮未再次运行，无写/无暂停。）
