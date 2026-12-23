# 只读诊断端点实现说明（t11 / DIAGNOSTICS-IMPLEMENTATION）

> 对应需求：`docs/DIAGNOSTICS-REQUIREMENTS.md`（t10）。本文件记录 t11 实际落地的 6 个桥只读端点、与需求的差异、离线验证证据、**未实机验证声明**与后续部署步骤。
> 状态：**源码已完成并通过 Release 离线编译（0 警告 / 0 错误）；未部署、未覆盖运行中的 DLL、未重启游戏、未做任何实机请求验证**。实机只读冒烟需用户批准后另行执行。

## 1. 变更文件

| 文件 | 说明 |
|---|---|
| `bridge/CS2MCP.Bridge/RequestHandlers.cs` | 仅新增 6 个 `case` 路由分发（+12 行），既有 93 条路由代码未动；未触碰任何 linger 补丁文件（`Bridge*ToolSystem*.cs` 等既有改动保持原样） |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.cs`（新） | 共享：`snapshot`（首尾帧/速度/暂停对比）、`DiagGetOnly`（非 GET → 405）、子请求/JSON 工具、图标扫描；`GET /city/diagnostics/snapshot` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Utility.cs`（新） | `GET /city/utility-topology`、`GET /city/toggle-impact` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Services.cs`（新） | `GET /city/service-diagnostics` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Industry.cs`（新） | `GET /city/industry-diagnostics` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Freight.cs`（新） | `GET /city/freight-diagnostics`（静态预检） |
| `docs/DIAGNOSTICS-IMPLEMENTATION.md`（本文件）、`evidence/t11-diagnostics-build.log` | 说明与离线证据 |

csproj 未改（SDK 风格自动包含 `*.cs`）。新代码只用现有引用（Game / Unity.Entities / Unity.Mathematics / Newtonsoft.Json / Unity.Collections），无第三方新依赖。

## 2. 新增路由（全部只读 GET；其它 HTTP 方法在 handler 内返回 405）

| 路由 | schema | 顶层键 | 参数 |
|---|---|---|---|
| `GET /city/diagnostics/snapshot` | `cs2-diag/diagnostics-snapshot-v1` | `schema, snapshot, requestedDomains, domains, missing, coverage, warnings` | `domains=`（默认 `overview,services,demand,labor,budget,service-budgets,notifications,zoning,production`；可选 `traffic,transit-lines,transit-stops,tiles`）、`notificationsLimit`、`linesLimit`；其余查询参数透传给 zoning/production/traffic |
| `GET /city/utility-topology` | `cs2-diag/utility-topology-v1` | `schema, snapshot, domain, mode, experimental, confidence, summary, facilities, unrecognized, carriers, islands, buildings, unassigned, buildingsTruncated, unassignedTruncated, alerts, coverage, warnings` | `domain=all\|electricity\|water\|sewage`、`mode=summary\|full`、`experimental=true`（full 图模型必须）、`includeCarriers`、`includeBuildings`、`x,z,radius`、`limit=1..5000` |
| `GET /city/service-diagnostics` | `cs2-diag/service-diagnostics-v1` | `schema, snapshot, request, services, unmappedIcons, budgetCrossCheck, cityServiceWorkers, diagnostics, pagination, coverage, warnings` | `service=all\|deathcare\|healthcare\|garbage\|education\|fire\|police\|parks`、`includeBuildings`、`x,z,radius`、`limit=1..500`、`offset`、`includeCoverage` |
| `GET /city/industry-diagnostics` | `cs2-diag/industry-v1` | `schema, snapshot, request, cityResources, topDeficits, topSurpluses, areas, companies, summary, pagination, coverage, warnings` | `scope=areas\|companies\|all`、`area=index:version`、`resource=Timber`、`includeCompanies`、`includeIdle`、`limit=1..500`、`offset` |
| `GET /city/freight-diagnostics` | `cs2-diag/freight-v1` | `schema, snapshot, stops, stopCount, cargoStops, cargoStopCount, outsideConnections, lines, existingCargoRoutes, statistics, stations, rail, issues, repairSuggestions, proposal, coverage, warnings` | 可选 `type=train\|ship\|airplane&cargo=true\|false&stops=index:version;...` → `proposal` 静态校验；否则 `proposal=null` |
| `GET /city/toggle-impact` | `cs2-diag/toggle-impact-v1` | `schema, snapshot, target, readOnly, writesPerformed, confidence, predicted, expectedAlerts, knownCaveats, rollbackPlan, coverage, warnings` | 必填 `index,version,enabled=true\|false`；可选 `experimental=true`、`checkpointName=` |

所有响应嵌入统一 `snapshot{schema:"cs2-diag/snapshot-v1", cityName, frameIndex, frameIndexEnd, gameDateTime, paused, selectedSpeed, effectiveSpeed, forcedPause, takenAt, bridgeVersion:"0.9.0", stable, drift{framesElapsed,speedChanged,pauseChanged}}`（同一主线程调用首尾各读一次；`stable=false` 时如实标出漂移）。`coverage`/`warnings` 明示未知与限制；取不到的数值一律 `null`，不伪造。

## 3. 各端点真实数据来源与已知限制

### 3.1 `/city/diagnostics/snapshot`（P0-B0）
- 单次主线程调用内直接调用既有只读处理器（`GetCityOverview/GetServices/GetDemand/GetLabor/GetBudget/GetServiceBudgets/GetNotifications/GetZoning/GetProduction/CityTraffic/ListTransitLines/ListTransitStops/GetTilesInfo`），把返回的 JSON 原样放进 `domains[name]`（与单独 GET 同帧等值）。
- 某域非 200 / 抛异常 → 写入 `missing[{domain,status,error}]`，其余域照常返回，不会整体 500。
- 未实现 `/city/statistics` 域（统计是时序数据且未列入默认集合）。

### 3.2 `/city/utility-topology`（P0-B1；B1a + B1b 实验模型）
- `summary`：调用现有 `GetServices()` 同帧解析：electricity/water/sewage/garbage 原始字段 + `reservePercent`(电池 charge/capacity)、`freshLoadPercent`、`sewageLoadPercent`；`facilities` 计数来自真实 ECS 组件。
- `facilities` / `unrecognized`：扫描 `PlacedBuildingQuery`；真实读取 `Game.Buildings.ElectricityProducer{m_Capacity,m_LastProduction}`、`WaterPumpingStation{m_Capacity,m_LastProduction,m_Pollution}`、`SewageOutlet{m_Capacity,m_LastProcessed,m_LastPurified,m_UsedPurified}`、`ElectricityConsumer{m_WantedConsumption,m_FulfilledConsumption}`、`WaterConsumer`、`Building.m_OptionMask`(Inactive→enabled)、`Employee` buffer 长度、`WorkProvider.m_MaxWorkers`、`Policy`+`Efficiency`(toggleSupported)。名称像公用设施但无识别组件的建筑进 `unrecognized[]`，不静默丢弃。
- `carriers`：全量扫描净边 `Edge+Curve+PrefabRef`（排除 Temp/Deleted）及其 `SubLane` buffer；**只**把带运行时 `Game.Net.UtilityLane` 组件的子车道当公用载体，类型取该车道 prefab（`NetLanePrefab`）上的 `Game.Prefabs.UtilityLane.m_UtilityType`（经 `PrefabBase.TryGet<Game.Prefabs.UtilityLane>`），flags 取运行时 `m_Flags`。`explicit` = `PowerLinePrefab`/`PipelinePrefab` 或名称含 `High-voltage`/`Pipe`；其余为道路/轨道内嵌 implicit。返回 `scannedEdges/edgesWithoutLaneBuffer/edgesWithoutUtilityLane/unclassifiedUtilityLanes/domainCounts/excluded/truncated`。
- `islands` / `buildings` / `unassigned`（**仅 `mode=full&experimental=true`**）：静态图模型 —— 同域（electricity=LowVoltageLine|HighVoltageLine，water=WaterPipe，sewage=SewagePipe）载体边共享 `Edge.m_Start/m_End` 净节点即并查集连通；建筑按 `Building.m_RoadEdge`（临街路）是否携带该域 UtilityLane 归属到分量；source（电厂/泵站/污水厂）容量/产出取真实组件字段并只累加 enabled 的；consumer 负载 = `m_WantedConsumption`， fulfilled 取 `m_FulfilledConsumption/m_FulfilledFresh/m_FulfilledSewage`；`deficitEstimate=max(0,load-sourceCapacity)` 仅当二者可得；`confidence:"unverified-model"`，无原生潮流/水压/电压数据（`nativeFlow:false`），**未校准、永不产绿**。`unassigned[]` 记录每个未归属建筑/来源及原因（no_frontage_road / frontage_road_carries_no_<domain>_lane 等），不按最近设施猜测。
- `alerts`：`IconQuery` 真实告警图标里名字与公用事业相关的类型（Powerline/Electricity/Water/Sewage/Pipeline/Dirty Water/Ground Pollution/Turned Off/Not Connected…），给计数与 owner targets（前 25 个，标 `targetsTruncated`）。仅为观测图标，不代表因果。

### 3.3 `/city/service-diagnostics`（P0-B2a；B2b 原生容量/覆盖未实现，保持 null/gray）
- 扫描 `PlacedBuildingQuery`，按 prefab 名 + 组件（`DeathcareFacility/Hospital/GarbageFacility/School/FireStation/PoliceStation/ParkMaintenance`）归类 7 个服务并给 `kind`（crematorium/cemetery/hospital/clinic/landfill/incineration/recycling/school/college/university/fire_house/police_station/park_maintenance_depot 等）；名称启发式在主题/语言不同 prefab 命名下可能漏判，已标 `coverage.buildingInventory`。
- 逐楼真实字段：`enabled/inactive/optionMask`、`employees`(Employee buffer 长度或 null)、`maxWorkers`(WorkProvider.m_MaxWorkers 或 null)、`staffedPercent`、`efficiencyRaw`(Efficiency buffer 首项 `m_Efficiency` 原值，不转百分比)、`efficiencyPercent:null`、`capacity/load/coverageScore:null`、`flags`、`notifications`(图标 owner=本楼)、`nativeRaw`（DeathcareFacility/Hospital/GarbageFacility/School/FireStation/PoliceStation/Park 的原始字段：flags、processingState、processingRate、graduationTime 等，不解释语义）。
- 服务级：`workers/maxWorkers/staffedPercent` 由逐楼求和（仅当全部楼有 maxWorkers 才非 null）；`unmet`/`unmetReasons` 来自真实告警图标计数映射（Hearse→deathcare、LowMaintenance→parks、Garbage→garbage、Healthcare/Sickness→healthcare、Fire/Burning→fire、Crime/Police→police、Education/School/Student→education）；未映射图标全部列入 `unmappedIcons[]`；未知原因码 `count:null,confidence:"unknown"`。
- `budgetCrossCheck`：调用现有 `GetServiceBudgets()`，只转出 name/budgetPercent/efficiencyPercent/estimatedUpkeep，**明确忽略 buildings 字段**；`cityServiceWorkers` 读 `StatisticType.CityServiceWorkers/CityServiceMaxWorkers` parameter 0（城市汇总，不与单个服务强行对应）。
- `includeCoverage=true` 只追加警告，不伪造容量/覆盖值；`coverageFlags` 中 capacity/coverage 恒 false，staff 仅当 WorkProvider 数据齐全时 true，unmetReasons 仅当有映射图标时 true。

### 3.4 `/city/industry-diagnostics`（P0-B3）
- `cityResources/topDeficits/topSurpluses`：直接调用现有 `GetProduction` 同一请求（透传 `resource/includeIdle`），与 `/city/production` 同帧等值。
- `areas`：调用现有 `ListSpecializedAreas` 取 `existingAreas` 真实数据（Extractor.m_ResourceAmount/m_MaxConcentration/m_TotalExtracted、owner、extractorBuilding renters），并补充：`reportedTotalExtracted` 原值 + `reportedReliable`（=false 当值为 0 且对应资源全市 production>0；Forest→Timber、Ore→Ore、Oil→Oil、FertileLand→Grain、Fish→Fish）、`actualExtraction:null`、`extractorBuilding.enabled`(真实 Building.m_OptionMask)、`workProvider{workers=租户 Employee buffer 合计, maxWorkers=WorkProvider 合计, employees:null}`、`flags`（zero_resource/no_renter/reported_total_extracted_zero/actual_extraction_unavailable/owner_broken…）；`area=index:version` 过滤无匹配 → 404 语义 JSON；`resource` 同时过滤全市资源与对应区域。
- `companies`：从各楼 `Renter` buffer 真实读取租户公司（ExtractorCompany/IndustrialCompany/ProcessingCompany/StorageCompany 组件判 kind：extractor/manufacturer/processor/storage）；`employees`=公司 `Employee` buffer 长度（旧口径，提取器已知读 0 → `flags:["employees_zero_suspect_extractor_gauge"]`、`employeesReliable:false`）；`maxWorkers`=WorkProvider.m_MaxWorkers；`notifications`（如 No Inputs）；`actualEmployees/inputs/outputStored/shortages` 一律 null，`coverage.companyLedger:false`、`actualExtraction:false`。不按区均摊、不估算。
- `summary`：areas、zeroResourceAreas、noRenterAreas、areasWithReportedExtractionZero、noInputsIcons（图标名含 "No Inputs" 计数）、companies、companyKinds、manufacturingBuildings、returnedCityResources。

### 3.5 `/city/freight-diagnostics`（静态只读预检；**替代**原生 `POST /transit/routes/preflight`）
- **未实现原生工具帧路径预览**：`POST /transit/routes/preflight`（`BridgeTransitToolSystem` 增加 Preview 标志、`ApplyMode.Clear`、6.5 s 超时、零残留验证）需要部署后在有游戏进程的环境里至少 3 次只读实测才能证明不产生残留临时实体/线路；本任务禁止部署，因此按 t10 §4.1/§2.5 的降级条款保持 P1 研究，**不合并**，也不伪造 `pathDistance/pathFound`（恒 null，`nativePathfind:false`、`applied:false`）。
- 实际提供：调用现有 `ListTransitStops(limit=500)`、`ListTransitLines(limit=200)`、`GetStatistics(CargoCountTrain/Ship/Airplane/Truck)`、`GetNotifications`；解析出 `cargoStops`（含 active/inactive、station、lines 数）、`outsideConnections`（cargo+outside）、`stations` 汇总、`existingCargoRoutes{counts,lines}`、`statistics.cargoCount`；生成 `issues[]` 与 `repairSuggestions[]`（全部 `requiresHumanApproval:true, autoExecute:false`）：cargo_stop_inactive、cargo_stop_unused、no_cargo_route_for_type、access_notification、rail_physically_connected_without_cargo_train_route、investigate_rail_pathfinding 等。
- `rail`：**全量 ECS 扫描** 净边中 prefab 名含 "Train" 的轨道（排除 RoadPrefab/PathwayPrefab 与 station/stop/depot 名），按共享 `Edge.m_Start/m_End` 并查集；给 railEdgeCount/componentCount/largestComponentEdges/各 cargo train stop 最近轨道分量（≤250 m）/cargo stop × 外联 sameComponent 对；`physicalHintOnly:true`，明确"物理连通 ≠ 可寻路"。
- `proposal`（给了 `type&cargo&stops` 时）：复用与 `/transit/routes/create` 相同的参数校验 — `TryResolveRoutePrefab`（锁定/不存在）、`TryParseEntityRef`、`Exists`、`IsValidRouteStop`、`TryFindRouteStopInBuilding`、≥2 个不同站、环形相邻站间距 ≥ `RouteData.m_SnapDistance*0.5`；`legs[]` 标 `error:"native_pathfind_not_available"`、`toolErrors:["native_preview_not_implemented"]`；`wouldCreate:false, noChanges:true, valid, errors[]`。**不调用任何工具/不建线/不改站**。
- 现实机只读验收时，可在部署后的桥验证 cargo 站清单与 t10 实测（1406610:87 等 inactive、162296/377383–5 active）对照；本任务未执行。

### 3.6 `/city/toggle-impact`（P0-B5）
- 只读当前 `Building.m_OptionMask`/inactive/enabled、prefab、position、Employee 数、`toggleSupported`(Policy+Efficiency buffer)、组件域；`readOnly:true, writesPerformed:false` 恒为常量；**从不**调用 `/build/toggle`、不创建事件、不碰 EndFrameBarrier。
- 默认 `confidence:"insufficient"`：`predicted` 各域数值 null、`risk:"unknown"`（不产绿）。`experimental=true` 且目标是 `ElectricityProducer` 且接入了静态模型岛屿时：用 `utility-topology` 同一模型算 `remainingIslandSourceCapacity / islandLoad / marginPercent / affectedBuildings / affectedBuildingRefs / islandId / sourceReduction`，`confidence:"unverified-model"`，`risk` 仅当建模余量为负时给 `"high"`，否则仍 `"unknown"`；水/污水/服务预测不建模保持 unknown。
- `rollbackPlan`：previousEnabled/previousInactive、reversibleByToggle、checkpointRequired:true、preferredCheckpointName(可用 `checkpointName` 覆盖)、`manualRollbackRequest{method:"POST", path:"/build/toggle?...&enabled=<previous>", requiresExplicitHumanApproval:true, executed:false}`（仅数据，不执行）、`verifyAfterChange[]`、`fallback`（人工 UI 或经批准后 `/game/load` 回检查点，实体 id 需重读）。版本陈旧 → 404 语义 JSON。

## 4. 离线验证（已执行）

见 `evidence/t11-diagnostics-build.log`：
- 构建命令：`<user-home>\.dotnet\dotnet.exe build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental` → **已成功生成，0 个警告，0 个错误**（产物仅在仓库 `bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll`，850,944 字节，mtime 2026-12-22 00:03:40）。
- 未部署证据：运行中的模组 DLL `<user-home>\AppData\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll` 保持 564,224 字节、mtime 2026-12-21 19:14:55（构建前），未被覆盖；未重启游戏。
- 路由审计：`RequestHandlers*.cs` case 路由 93 → **99 条（全部唯一）**；6 条新路由各指向存在的 handler；6 个 handler 均有 `DiagGetOnly` 守卫（非 GET → 405）。
- 只读静态审计：新 Diagnostics*.cs 中无 `CreateEntity/CreateArchetype/AddComponent/SetComponent/DestroyEntity/ApplyMode/Queue*/ToggleBuilding/SimRun/SimControl/SaveGame/Dismiss...` 调用（仅注释/字符串/`CreateEntityQuery` 读查询）。
- 无 C# 单元测试工程（依赖游戏运行时）；本任务未新增自动化测试脚本，离线可验证项为编译 + 静态审计；运行时行为待部署后只读冒烟。

## 5. 未实机验证声明与风险

**明确声明：以上 6 个端点的源码只经过离线编译与静态审计，从未在游戏内执行过；不保证运行时零异常或字段语义与真实存档完全吻合。** 主要待核实假设：
1. 运行时 `Game.Net.UtilityLane` 组件确实挂在道路内生公用管线的子车道实体上、且这些子车道出现在所属 Edge 的 `SubLane` buffer 中；`Game.Prefabs.UtilityLane.m_UtilityType` 可通过 `PrefabBase.TryGet` 读到（若实际运行时挂在别的实体上，`carriers` 会为空/偏少——`edgesWithoutUtilityLane` 会显现）。
2. 建筑公用接入 = `Building.m_RoadEdge` 临街边携带对应 UtilityLane 的静态近似；真实游戏还涉及节点连接、变压器、管线容量等，模型未覆盖 → 一律 `unverified-model`。
3. `Efficiency` 为 buffer，取首项 `m_Efficiency` 作为 `efficiencyRaw`（语义/量纲未校准，未换算百分比）。
4. `Game.Prefabs.UtilityLane`、`PowerLinePrefab/PipelinePrefab` 判断与 `IconQuery`/`PlacedBuildingQuery` 等既有查询在部署版本可正常使用；服务归类部分依赖 prefab 英文名子串（主题/本地化可能漏判，`kind`/计数会体现）。
5. `StatisticType.CityServiceWorkers/CityServiceMaxWorkers` 在运行中可读（失败时 `cityServiceWorkers` 为 null 并加 warning，不崩溃）。
6. 性能未实测：utility-topology 每次调用全量扫描所有净边 + `SubLane`（预计数十万次 ECS 读，10 s 主线程预算内应可完成但未验证）；如超时需缩范围/缓存查询。`diagnostics/snapshot` 默认 9 域预计 < 1 s。

## 6. 后续部署与只读冒烟步骤（需用户批准；本任务未执行）

1. 备份 `%LOCALAPPDATA%\..\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll`（及 `.pdb`，若有）到带时间戳的备份目录。
2. 关闭游戏到桌面（确保模组 DLL 未被锁定）；**不要**覆盖正在运行的 DLL。
3. 将 `cs2-comayor\bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll`（与 `CS2MCP.pdb`，如需要）复制到上述 `Mods\CS2MCP\`；不要复制其他文件。
4. 启动游戏并加载存档，`GET /ping` 确认 `mod:"CS2MCP"`、版本与 `GET /state.cityLoaded=true`（若部署方同时带入其他未发布的 linger 补丁，请另行确认其来源；t11 的 Release 产物包含当前工作树里的既有未提交改动）。
5. 只读冒烟（全部 GET，逐条确认 HTTP 200 + `snapshot.stable` + 与既有端点对照）：
   - `GET /city/diagnostics/snapshot`（默认域；核对 domains 与各单端点同帧等值、missing=[]）
   - `GET /city/utility-topology`（summary；facilities/alerts 对照 `/city/services`、`/city/notifications`；确认 carriers.scannedEdges>0）
   - `GET /city/utility-topology?mode=full&experimental=true`（核对 islands/buildings/unassigned 与 t10 告警/人工已知孤岛；只作 unverified 证据）
   - `GET /city/service-diagnostics`（对照 live 26×Crematorium、6×ParkMaintenanceDepot、5 Hospital+13 Clinic 等）
   - `GET /city/industry-diagnostics`（对照 20 区、6 零资源、4 无租户、production 同帧一致）
   - `GET /city/freight-diagnostics` 与 `...?type=train&cargo=true&stops=162296:1;377385:1`（核对 inactive 旧航站楼、active 港站/外联、静态 proposal.errors、rail 分量）
   - `GET /city/toggle-impact?index=415215&version=1&enabled=true` 与 `enabled=false`（核对 target 与 `/build/toggle/state` 一致、confidence=insufficient、rollbackPlan.manualRollbackRequest.executed=false；可选 `&experimental=true` 看 unverified 模型预测）
6. 记录冒烟输出到 `evidence/`（脱敏，不提交存档）；任何端点 500/超时：立即停用该端点并回滚备份 DLL，重启游戏。若 `utility-topology` 报错或过慢，先只用 `mode=summary`，把响应时间/异常文本带回再修。
7. 未部署前，helper 侧医生/体检对新端点的 OPTIONAL 探针应把 404 当"missing"降级（planner-engineer t12 已按此约定对接）。
