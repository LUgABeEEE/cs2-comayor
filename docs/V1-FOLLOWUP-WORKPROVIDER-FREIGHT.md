# V1 后续取证：Extractor WorkProvider 语义、铁路 PathfindFailed 与 deathcare 岗位字段

> 任务：t17（只读调研；不改代码/不部署/不写游戏）。日期：2026-12-22 凌晨（+08:00）。
> 本研究只发 **GET**：`/ping /state /city/overview /city/industry-diagnostics /city/service-diagnostics /city/freight-diagnostics /entity/inspect /transit/stops /transit/lines /city/road-graph /city/production`；未调用任何 POST/工具/存档/速度/开关。Game.dll 只做只读 Mono.Cecil 元数据/IL 转储（临时目录 `%TEMP%\cs2_t17\cecil`，不修改游戏目录/进程）。
> 交付仅本文件；实现由 t18 另做（`helpers`/`bridge` 不在本任务改动）。

## 0. 先给结论（t18 可直接照此做）

| 问题 | 结论 | 证据强度/不确定性 |
|---|---|---|
| A1 `maxWorkers=0` 读错层了吗？ | **没有读错组件/实体**。`/city/industry-diagnostics` 对 extractor 读的是**租户公司实体**（building `Renter` buffer 的 `m_Renter`）上的 `Game.Companies.WorkProvider.m_MaxWorkers`；live 16/16 家 extractor 公司为 0，且公司实体 `/entity/inspect` 直接返回 `employees:0`、`Employee` buffer 长度 0；制造业对照 SawMill=28 正常。`Game.Buildings.ExtractorFacility` 只有 `m_Flags/m_Timer/m_MainBuildingFlags`（采掘动画/设施），**不是岗位来源**。 | 源码 `Diagnostics.Industry.cs:203-204,323-334` + live inspect + Game.dll IL（§2）。确定 |
| A2 0 是“真 0 岗位”还是“区域太小/需要重建/需要时间”？ | **0 是该时刻游戏自己维护的 extractor 岗位上限（真实 cap），不是缺失值**；但“为什么是 0”**尚不能判定**。IL：`ExtractorAISystem/ExtractorAITickJob` 自行读写 extractor 公司的 `WorkProvider.m_MaxWorkers` 并驱动它增长：`fittingWorkers=ceil(m_MaxWorkersPerCell*areaCells/2)`，只有 `employees==m_MaxWorkers && fittingWorkers-m_MaxWorkers>1 && outputStored<storageLimit` 才 `m_MaxWorkers=min(80,fittingWorkers)`（超过 80 后每次 +1）；常量 `kMinimumEmployee=5`、`kMaximumInitEmployee=80`。当前 live 连 **768 m²(=12 cells) 的 8 个农业/矿场区也全 0**；V1 已做“扩围 4.5×、拆旧重建全新 L1、跑 1.5h”仍 0 → 不能再说“先扩大区域就会招工”；必须补 `m_MaxWorkersPerCell/areaCells/fittingWorkers/gating` 字段才能区分：`fitting≤1`（规模仍不够）、`m_MaxWorkersPerCell=0`（扩围永远无效）、`property/Attached/owner SubArea` 链未满足（ExtractorAI 根本跳过）或 `outputStored` 限制。 | IL `ExtractorAISystem/ExtractorAITickJob`、`ExtractorCompanySystem/ExtractorJob`、`WorkProviderSystem` + live + V1 Round13/16 记录。机制确定，root cause 未知 |
| B 铁路 PathfindFailed | 现有 `rail.connectedPairs` 只是**启发式**：取与货站/外联位置最近的 Train 边**中点**（≤250 m）归入边-节点并查集，不看站台/车道；`74479:7` 与 `1469709:7` 同 comp0。lane 方向/道岔/站台接入/`RouteConnectionData` 全未读。历史真实 attempt 409 为 `no cargo train route path from stop #1 to stop #2; ... PathfindFailed`，同版本 active 站/外联、静态校验 `valid=true`（Cargo Train Route 未锁、snap 8 m）仍失败。**建议 t18 做 ECS 有向 lane 可达性 probe（纯读）并明确标 heuristics/非原生寻路**；最可能的阻断在 `TrackLane.m_Flags`（Invert/Twoway/Station/StartingLane/EndingLane/Switch/Turn*）、`ConnectionLane.m_Flags/m_TrackTypes`、`RouteConnectionData` 类型不匹配、站台 `PathTargets`/Owner 链上的 CargoTransportStation 接入、或道岔转向；没有原生寻路结果前不保证。 | live + `Freight.cs:341-466` + Game.dll IL 类型字段；具体是哪一项尚未实测（§3） |
| C deathcare `maxWorkers=null` | **不是读不到**：是 `Services.cs:369-395` 聚合条件过严——要求全部 42 栋都有 `maxWorkers` 才输出总和。实际 40 栋有 `WorkProvider`：26×Crematorium01 `20/20`、12×Cemetery02 `10/10`、2×Cemetery01 `18/18` → 合计 **workers=676 / maxWorkers=676 / 100%**；仅 2×`RuinsOldCemetery01`（`1242315:7`, `1242319:7`）无 `Employee`/`WorkProvider`（只有 `hasPolicy`），使 `maxKnown=false` → 整个服务 `maxWorkers=null, staffedPercent=null`。 | live 42 栋逐项 + 源码 `Diagnostics.Services.cs:358-395,462-483`。确定 |
| C 可信任的真实容量/覆盖字段 | 现在可读且可信：逐楼 `Employee` buffer 长度、`WorkProvider.m_MaxWorkers`（40/42 栋）；`Game.Buildings.DeathcareFacility{m_Flags,m_ProcessingState,m_LongTermStoredCount}`（flags 可解码：1=HasAvailableHearses, 2=HasRoomForBodies, 4=CanProcessCorpses, 8=CanStoreCorpses, 16=IsFull）；prefab `Game.Prefabs.DeathcareFacilityData{m_HearseCapacity,m_StorageCapacity,m_ProcessingRate,m_LongTermStorage}`；facility 的 `OwnedVehicle` buffer + `Game.Vehicles.Hearse{m_State,m_TargetCorpse,m_TargetRequest}`/`Game.Prefabs.HearseData{m_CorpseCapacity}` 可数实际灵车/状态。**覆盖率/服务半径仍不可得**（`ServiceCoverageSystem`/`Game.Net.ServiceCoverage` 尚未读，保持 null + `coverage:false`）。 | live `nativeRaw` + Game.dll 字段 + `Services.cs:127-160`（§4） |

**给 t18 的边界**：所有新增只读字段放进现有 GET 端点或新只读端点；**不要**调用 `RouteToolSystem`/`BridgeTransitToolSystem`/任何工具帧，**不要**调用 `/transit/routes/create`、`/build/toggle`、`/sim/*`、`/game/*`；不要修改/覆盖运行中 DLL；不要用 `ExtractorFacility`/`Workplaces` 或 `service-budgets.buildings` 当岗位依据；任何未知（例如没有 `m_MaxWorkersPerCell` 证据）返回 `null + reason`，不把 0 或 250 m 近似当“真值”。

---

## 1. 采样口径与外部波动（先读，避免拿错 ID/帧）

- 运行中桥 `/ping`：`{"ok":true,"mod":"CS2MCP","version":"0.9.0","gameMode":"Game","isLoading":false}`。城市：<private-city>。
- **外部流程正在同时推进/操作游戏**（V1 Goal/其他助手；不是本研究——本研究全部只读 GET）：
  - 01:29:21 左右：`/state` = `paused:true, selectedSpeed:0, frameIndex:12057636, gameDateTime:2028-01-05 23:15`（部署文档记载载入快照 `<private-save>` 为 236,517 人；本研究不依赖该人口数）。`/city/freight-diagnostics` 当时 `cargoStopCount:20`，货站 `74479:5`、外联 `1469706:5/1469707:5/1469708:5`。
  - 01:36:07 左右：`frameIndex:12063097, gameDateTime:23:45`，`cargoStopCount:16`，版本 `…:7`，外联变为 `1469707:7/1469708:7/1469709:7`；`/city/industry-diagnostics` `snapshot.stable:true`（同帧首尾）。
  - 01:38:19：`/city/freight-diagnostics?...proposal` 的 `snapshot.frameIndex:12066846`（外部又推进）；01:40:13 `/state` 变为 `paused:false, selectedSpeed:4.0, effectiveSpeed:3.957, frameIndex:12077264, gameDateTime:2028-01-06 01:02`。**这些变化不是本研究造成**。
- **ID 只在当前进程/当前载入会话有效**：同一存档/同一 `frameIndex:12057636`，V1 保存的 `cs2-feasibility/v1work/diag_after_deploy/freight_round14.json`（落盘 01:01:41）里货站为 `1321174:5`、外联 `808688:3`（兰索姆山谷）；本研究 01:29:21 的 live 响应同一帧却是 `74479:5` 与 `1469708:5`；01:36 后为 `74479:7` 与 `1469709:7`。01:36 对 `1321174:5/808688:3` 的 `/entity/inspect` 均 404。**禁止在 helper/文档/测试中写死这些 index/version；每次从当前 `/transit/stops`/freight 响应动态解析，并处理重载/版本变化（`entity_not_found_or_stale_version`）。**
- 本研究临时原始响应：`%TEMP%\cs2_t17\`（`now/` 为 01:36:07–01:36:08 快照；`cecil/` 为临时 IL 工具），不随仓库提交；关键值均写在本文件。

---

## 2. A —— Extractor `WorkProvider.maxWorkers=0 / workers=0` 的语义

### 2.1 当前代码到底读什么

`bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Industry.cs`：

- `:195-218`：遍历 `PlacedBuildingQuery` 建筑 → `Game.Buildings.Renter` buffer → 每个 `renter` 公司实体；
  - `Employees = HasBuffer<Game.Companies.Employee>(renter) ? GetBuffer<Employee>(renter).Length : null`（`:203`）；
  - `MaxWorkers = HasComponent<Game.Companies.WorkProvider>(renter) ? GetComponentData<WorkProvider>(renter).m_MaxWorkers : null`（`:204`）；
  - `DiagClassifyCompany` 用 `ExtractorCompany` 组件判 `kind:"extractor"`（`:59-83`）。
- `:305-336`：对每个 area 的 `owner.extractorBuilding` 实体 `eb`：
  - 读 `Building.m_OptionMask` 得 `enabled`（`:300-304`）；
  - 遍历 `eb` 的 `Renter` 公司 `r`：若 `r` 有 `Employee` buffer，`renterWorkersKnown=true; renterWorkers += Employee.Length`（`:318-322`）；若 `r` 有 `WorkProvider`，`renterMax=(renterMax??0)+m_MaxWorkers`（`:323-327`）——**注意 `0` 也会被计入并令 `renterMax=0`，不会落到 `eb` 的 fallback**；
  - 仅当没有任何 renter 有 WorkProvider 时才读 `eb` 的 WorkProvider（`:330-334`）；
  - 输出 `workProvider = { workers = renterWorkersKnown ? renterWorkers : null, maxWorkers = renterMax, employees = null, source = "renters' Employee buffer length + WorkProvider.m_MaxWorkers" }`（`:336`）。
- `companies[]`：`:382-399` 写 `employeesSource:"company Employee buffer length (legacy renter gauge)"`, extractor `employeesReliable:false`, `actualEmployees:null`；但 `maxWorkers` 仍是 `WorkProvider.m_MaxWorkers`。
- `/entity/inspect`（`RequestHandlers.Perception.cs:461-491`）：对传入实体本身读 `Renter` buffer 与 `Employee` buffer；所以 inspect 输入公司实体时 `employees=0` 是**公司自己**的 `Employee` buffer 长度，不是读建筑。

### 2.2 live 证据（01:36:07，frame 12063097，`snapshot.stable:true`）

`GET /city/industry-diagnostics?scope=areas&limit=50`：

- `summary`: `{areas:20, zeroResourceAreas:6, noRenterAreas:4, areasWithReportedExtractionZero:20, noInputsIcons:77, companies:1522, companyKinds:{manufacturer:582, processor:924, extractor:16}, manufacturingBuildings:1506, returnedCityResources:36}`。
- 20 个 area 全部有 `extractorBuilding`；16 个有租户的 area：`enabled:true, workProvider:{workers:0,maxWorkers:0}`；4 个无租户的 area（`740884:7`, `740886:7`, `1488041:7`, `1488043:7`）：`renters:0, workProvider:{workers:null,maxWorkers:null}`。
- 代表样本（当前 live，版本 7）：

| area | prefab/特征 | surfaceArea(m²) | resourceAmount | extractorBuilding | renters | extractorCompany | workProvider |
|---|---|---|---:|---|---:|---|---|
| 740883:7 | Forestry Lot/Forest | 512 | 4800 | 717114:7 `IndustrialForestryHub02_L1` | 1 | Industrial_ForestryExtractor | workers 0, maxWorkers 0, enabled true |
| 740885:7 | Forestry Lot/Forest | 512 | 2400 | 717112:7 `IndustrialForestryHub03_L1` | 1 | Industrial_ForestryExtractor | 0 / 0 |
| 1416541:7 | Agriculture Lot/FertileLand | 768 | 2074 | 717108:7 `IndustrialAgricultureHub03_L1` | 1 | Industrial_CottonExtractor | 0 / 0 |
| 1416548:7 | Agriculture Lot/FertileLand | 768 | 2236 | 717118:7 `IndustrialAgricultureHub02_L1` | 1 | Industrial_LivestockExtractor | 0 / 0 |
| 1488042:7 | Ore Lot/Ore | 768 | **0** | 717107:7 `IndustrialOreHub01_L1` | 1 | Industrial_StoneQuarry | 0 / 0 |
| 1488045:7 | Ore Lot/Ore | 768 | 348 | 717106:7 `IndustrialOreHub02_L1` | 1 | Industrial_CoalMine | 0 / 0 |
| 1488043:7 | Ore Lot/Ore | 768 | 0 | 82478:7 `IndustrialOreHub01_L1` | 0 | — | null / null |
| 1488044:7 | Ore Lot/Ore | 768 | **0** | 717109:7 `IndustrialOreHub03_L1` | 1 | Industrial_StoneQuarry | 0 / 0 |

（完整 20 项在 `%TEMP%\cs2_t17\now\industry_areas.json`；6 个 `resourceAmount=0` 的 area 为 `740884:7, 740886:7, 1488041:7, 1488042:7, 1488043:7, 1488044:7`；4 个无租户为 `740884/740886/1488041/1488043`。）

- `/city/industry-diagnostics?scope=companies&limit=500&offset=0/500/1000/1500` 拉全 1522 家：16 家 extractor 全部 `employees:0, maxWorkers:0, flags:["employees_zero_suspect_extractor_gauge"]`；样本：
  - `1427666:7 Industrial_ForestryExtractor` @ building `205722:7 IndustrialForestryHub03_L2` → `employees:0, maxWorkers:0`；
  - `1427675:7 Industrial_ForestryExtractor` @ `205723:7 IndustrialForestryHub01_L2` → `0/0`；
  - 制造业对照：`770292:7 Industrial_SawMill` @ `74531:7 IndustrialManufacturing01_L4_2x6` → `employees:28, maxWorkers:28`；`1348167:5 Industrial_PaperMill`（较早样本）→ `employees:50, maxWorkers:51`；`770128:11 Industrial_VehicleFactory`→67/67；`770475:5 Industrial_SteelPlant`→19/19。
- `/entity/inspect` 直接查：
  - `1427666:7`（extractor 公司实体本身）→ `{"prefab":"Industrial_ForestryExtractor","flags":[],"employees":0}`；
  - `205722:7`（采掘楼，hub03_L2，3336,-2400）→ `renterCount:1, renters:[{"prefab":"Industrial_ForestryExtractor","citizens":0,"employees":0}]`；
  - `205723:7`（3272,-2400）→ 同样 employees 0；
  - `770292:7`（SawMill 公司实体）→ `employees:28`；`74531:7`（制造业楼，-2020,-930）→ renter `employees:28`。
- `/city/production`（01:40 左右）：`Wood production:0, maxProduction:0, consumption:2,462,729, balance:-2,462,729, stored:834,961, panelFinalConsumers:["Heating"]`；`Timber production:2,027,850, consumption:995,321, balance:+1,032,529, maxProduction:2,027,850`。即原木（Wood）本地开采确实为 0，Timber 是另一资源链，不能把 Timber 产量当采掘区产出。V1 Round13/16 文档：扩围 4.5×/重建全新 L1 并累计运行 1.5h 后，`workers0/maxWorkers0`、全市 Wood `production=0,maxProduction=0` 持续。

### 2.3 Game.dll IL：哪个组件才是真岗位上限？为什么是 0？

用只读 Mono.Cecil 转储（`Game.dll` 13,093,376 bytes；临时 `%TEMP%\cs2_t17\cecil`）确认（类型/字段/方法）：

1. `Game.Companies.WorkProvider` 字段：`Int32 m_MaxWorkers`、`m_UneducatedCooldown`、`m_EducatedCooldown`、`m_UneducatedNotificationEntity`、`m_EducatedNotificationEntity`、`m_EfficiencyCooldown`。**`m_MaxWorkers` 就是岗位上限字段**；没有别的“FreeWorkplaces”组件参与：`FreeWorkplaces` 是 `Workplaces` 结构按学历分桶的可用槽位计算结果。
2. `Game.Simulation.WorkProviderSystem/WorkProviderTickJob.Execute`（通用维护）：
   - IL_0096-00bc：对每个带 `WorkProvider` 的实体找 `PrefabRef→WorkplaceData`；找不到 `WorkplaceData` 则跳过；
   - IL_00d2-0122：带 `CompanyData` 的公司取 `PropertyRenter.m_Property`；无房产 → `Liquidate`；否则继续；
   - IL_017a/01a6-021f：`GetBuildingLevel(propertyPrefab)`，用 `WorkplaceData.m_Complexity` 与当前 `m_MaxWorkers` 调 `EconomyUtils.CalculateNumberOfWorkplaces(...)` 得 `Workplaces`；`RefreshFreeWorkplace(...)`、`UpdateNotificationAndEfficiency(...)` 更新缺工/效率通知。本方法的 IL 里 `stfld WorkProvider.m_MaxWorkers` 只出现在 OutsideConnection 分支（IL_017a）与 `UpdateSchoolMaxWorkers`（IL_002d）；普通制造业公司的 28/28、50/51 已由游戏在租赁/其它初始化路径写入（本报告未逐条追踪该路径，只确认 live 值可读且与员工一致），**extractor 专有的动态 cap 写入在 ExtractorAISystem**（见下条）。
3. **extractor 专用**：`Game.Simulation.ExtractorAISystem/ExtractorAITickJob.Execute`（IL 对象是 `WorkProvider` 数组 + `Employee` buffer + `Resources` buffer；只处理带 `PropertyRenter`、其 `Property` 带 `Attached` 且 `Attached.m_Parent` 有 `SubArea` 的 extractor 公司）：
   - 取 `property = PropertyRenter.m_Property`（IL_00b2）；若 `property` 有 `Attached`（IL_00ba），其 `m_Parent` 作为 owner；`GetArea(owner, m_SubAreas, m_InstalledUpgrades, m_Lots, m_Geometries)`：对 owner 及其 `InstalledUpgrade` 的每一 `SubArea`，仅当该 area 有 `Game.Areas.Lot` 组件时累加 `Geometry.m_SurfaceArea / 64`（`ExtractorAISystem::GetArea(DynamicBuffer<SubArea>…)` IL_0021-0034）。live 512→8 cells，768→12 cells。
   - `employeeCount = Employee buffer.Length`（IL_0191）。
   - `fittingWorkers = CompanyUtils.GetExtractorFittingWorkers(areaCells, 1f, IndustrialProcessData)`；该方法 IL 唯一公式：`CeilToInt(processData.m_MaxWorkersPerCell * areaCells * 1f / 2f)`。
   - `stored = EconomyUtils.GetResources(processData.m_Output.m_Resource, company.Resources buffer)`（IL_01a6-01c0）；`limit = StorageLimitData.m_Limit`（含升级合并后的，IL_00e1-016b）。
   - 决策（IL_01c2-022f）：
     - 若 `m_MaxWorkers > kMinimumEmployee(=5)` 且 `stored >= limit` → `m_MaxWorkers--`（满仓裁到 5 为止）；
     - 否则若 `employeeCount == m_MaxWorkers` 且 `fittingWorkers - m_MaxWorkers > 1`：若 `m_MaxWorkers < kMaximumInitEmployee(=80)` → `m_MaxWorkers = min(80, fittingWorkers)`（一次跳），否则 `m_MaxWorkers++`；
     - 最后写回公司数组的 `WorkProvider.m_MaxWorkers`（IL_0230-0236）。
   - `ExtractorAISystem` `.cctor`：`kUpdatesPerDay=32`、`kMinimumEmployee=5`、`kMaximumInitEmployee=80`。
4. `Game.Simulation.ExtractorCompanySystem/ExtractorJob.Execute`（资源/生产）：
   - 同样以 `PropertyRenter.m_Property` → `Attached.m_Parent` 取 owner，遍历 `SubArea` 里 `Extractor` 区域：`ProcessArea` 把每日产出量累加到 `Extractor.m_WorkAmount`、`m_ExtractedAmount`、`m_TotalExtracted`（IL_00d8-010d），所以 20 区 `totalExtracted=0` 表示它们确实没有完成任何开采，不是“字段没实现”。
   - 产出量 `GetCompanyProductionPerDay(efficiency, true, Employee buffer, processData, …, ServiceAvailable, ServiceCompanyData)`（IL_02b5-02cc）基于该公司的 `Employee` buffer；`m_WorkAmount` 受 `m_Workers` 不足/0 影响 → 0 产出。`ExtractorCompanySystem.OnCreate` 的 query 明确要求：`CompanyStatisticData, ExtractorCompany, PropertyRenter, Resources, PrefabRef, WorkProvider, UpdateFrame, CompanyData, Employee`（共 9 个组件，`m_CompanyGroup`）；任一缺失该公司不被处理。
5. `Game.Buildings.ExtractorFacility`（被怀疑的“ExtractorFacility”）：字段只有 `ExtractorFlags m_Flags`、`Byte m_Timer`、`BuildingFlags m_MainBuildingFlags`；`ExtractorFacilityData` 只有 `RotationRange/HeightOffset/Requirements`；`ExtractorFacilityAISystem` 做旋转/工作动画（PointOfInterest），**不含岗位、工人、产出上限** → 不要读它来做岗位。`Game.Buildings.Extractor`/`ExtractorCompanyData` 在 game 类型里也不是岗位字段来源（真正的公司岗位在 WorkProvider/Employee）。

### 2.4 判断与不确定性（不能把 0 当真实值也不能直接归因）

- **确定**：`maxWorkers=0` 是当前 extractor 公司的 `WorkProvider.m_MaxWorkers` 原值（公司实体 + 建筑 inspect 一致）；`workers=0` 是公司 `Employee` buffer 长度 0（不是统计缺失）。此 `0` 是 `ExtractorAITickJob` 可写的动态上限在本次采样时的状态；与“招不到人（有岗位但空岗）”不同——它是“岗位上限也 0”。
- **不确定/根因**：要让 `m_MaxWorkers` 从 0 增长，必须同时满足 IL 的三个条件。当前无法从只读数据判断是哪一条卡住：
  1. `fittingWorkers <= 1`（`m_MaxWorkersPerCell*areaCells/2 <= 1`）：若 prefab 的 `m_MaxWorkersPerCell` 约为 0.25，areaCells 需 >8（512 m²=8 恰好 ≤1；但 live 768 m²=12 的 8 区也全 0 → 0.25 不成立，或 updater 未进入）。由 live 12-cell 仍 0 可推断（若 ExtractorAITickJob 正常处理该批公司）`m_MaxWorkersPerCell <= 1/6≈0.1667`；若 `m_MaxWorkersPerCell=0`，则无论区域多大 `fittingWorkers=0`，扩围永远无效（这是需要优先读取的常量）。
  2. ExtractorAI 路径不满足：公司无 `PropertyRenter`/property 无 `Attached`/owner 无带 `Lot` 的 `SubArea`/area 几何为 0 → 直接跳过，保持 0。live `/build/specialized-area/list` 显示每区有 owner/subarea 和 `extractorBuilding`，但未直接读 `PropertyRenter.m_Property` 与 `Attached.m_Parent` 链；t18 要确认。
  3. `outputStored >= storageLimit` 只在 `m_MaxWorkers>5` 时扣减，不会让 0 增长；若 `employeeCount != m_MaxWorkers`（例如公司有 0 员工但 cap>0）也不增长——live 二者均 0，排除这条；若 `Employee` buffer 因公司未初始化被视 0 且 cap 也0，仍需 `m_MaxWorkers` 下一步才可判断。
- **V1 已排除的假设**：单次扩围 4.5× 并运行 1.5h、以及官方 bulldoze 后用官方特化产业工具重建全新 L1（新 owner/new company/new building）仍 `workers0/maxWorkers0`、Wood 0（见 `cs2-feasibility/docs/V1-200k-OPTIMIZATION-20261221.md` Round 13 与 Round 16 段）。所以不是“旧占位建筑坏了只需重建”，也不能声称“新 hub 多等一会儿必好”（1.5h≈约 2–3 个 32/日 update，且新楼同样 0；但若需更大面积阈值，1.5h 不足无法证明）。**在 t18 输出 `m_MaxWorkersPerCell/fittingWorkers/canGrow` 之前，不再建议继续扩围/重建/新增特化区。**
- **不能把 `workers=0` 说成“读不到”**：inspect 与 buffer 长度一致，都是 0；但 UI/其他系统可能用不同统计口径（本报告未检查 UI；只读口径已足够）。`m_TotalExtracted=0` 与 `Wood production=0` 互证采掘公司没有产出，不是 `Extractor.m_TotalExtracted` 字段失效；修正 t10 文档中“该字段可能未实现”的猜测：现在是真实的 0，因为 ProcessArea 没产量；需保留 `reportedReliable` 语义但说明原因（不能把 0 当故障）。

### 2.5 t18 对 `/city/industry-diagnostics` 的具体新增（A）

位置：`RequestHandlers.Diagnostics.Industry.cs` 的 area 记录 (`extractorBuilding`) 与 `companies[]`；全部在现有 GET 内主线程只读，**不创建/修改实体**。

- 对每个 extractor 公司/area 增 `extractorDiagnostics`（建议顶层每 area 一份，companies 同值）：
  - `company:{entity,version,prefab,kind}`；`building:{entity,version,prefab}`；`owner:{entity,version,prefab}`（从 `Attached.m_Parent` 得；与 `/build/specialized-area/list.owner` 一致）；
  - `queriesPresent[]`: 对 `ExtractorCompanySystem` 的 9 个组件逐一 `HasComponent/HasBuffer` 布尔值（CompanyStatisticData, ExtractorCompany, PropertyRenter, Resources, PrefabRef, WorkProvider, UpdateFrame, CompanyData, Employee）；缺项 `missingCompanyComponents[]`；
  - `propertyRenter:{exists:bool, property:{index,version,prefab}, propertyHasAttached:bool, ownerParent:{index,version,prefab}}`；
  - `companyPrefab:{name, industrialProcess:{m_OutputResource:string, m_MaxWorkersPerCell:float?, m_WorkersPerCell?:…}}`（读 `PrefabRef→PrefabBase` 上的 `Game.Prefabs.IndustrialProcessData`；若 prefab 上取不到则 null+reason，不抛异常）；
  - `area:{cells:double(=Σ surfaceArea/64 incl. upgrades per ExtractorAISystem.GetArea), surfaceAreaTotal, lotAreas[]}`；
  - `workforce:{employees:int(=Employee.Length), maxWorkers:int(=WorkProvider.m_MaxWorkers), fittingWorkers:int?(=ceil(m_MaxWorkersPerCell*cells/2)), outputResource, outputStored:int?(=GetResources), storageLimit:int?(=StorageLimitData.m_Limit incl. upgrades), canGrow:bool?, outputFull:bool?, m_MaxWorkersRule:"ExtractorAISystem", gateReasons:[…], predictedNextMaxWorkers:int?}`；
  - `gateReasons` 枚举：`company_missing_required_component`, `no_property_renter`, `property_missing_attached`, `owner_missing_subarea`, `area_cells_zero`, `industrial_process_data_missing`, `max_workers_per_cell_zero`, `fitting_workers_le_1`, `not_fully_staffed`, `output_storage_full`, `unknown`；`coverage.extractorWorkforce:{maxWorkers:true, employees:true, fittingWorkers:true|false, perCell:true|false, nativeProduction:false}`。
  - `predictedNextMaxWorkers` 只按 IL 规则演算（读取当前值），必须带 `predictionOnly:true`，不得写回。
- 验证（只读、离线/假桥 + live GET）：fixture 数据检查公式（mpc=0.25,cells=8→1；mpc=0.25,cells=12→2；mpc=0→0）；live 断言当前 16 家 `employees=0,maxWorkers=0` 且输出 `missingCompanyComponents` 不含或列出确定缺失；`m_MaxWorkersPerCell` 若读到 0 则标 `max_workers_per_cell_zero`，若 >0 则 `fittingWorkers` 必填并给 gateReasons（预期 `fitting_workers_le_1` 或 `not_fully_staffed` 等）。任何字段读取失败 → null + reason，不导致 500。

---

## 3. B —— 铁路 `PathfindFailed`：证据、可能阻断与只读预检设计

### 3.1 live 证据（01:36:07 / 01:38:19；外部已把版本推进到 7）

- `/city/freight-diagnostics`（frame12063097，`cargoStopCount:16`）：
  - active 货站：`74479:7 Integrated Cargo Train Stop` @(-1509.7, 217.5, -2662.8)，`active:true, cargo:true, outsideConnection:false`，`station:{1364773:7,"CargoHarbor01 Railway Connection"}`，`lines:0`；
  - active train 外联：`1469707:7 湖山`、`1469708:7 柯比`、`1469709:7 兰索姆山谷`（均 `Train Outside Connection - Twoway`，`active:true,cargo:true,passenger:true,outsideConnection:true`，`station` 分别 `305715:7/305716:7/305717:7 Double Train Track`）；`1469709` 是唯一与货站同静态轨道分量的 (`sameComponent:true, stopComponent:0, outsideComponent:0`)；`1469707` comp1、`1469708` comp2。
  - `rail:{railEdgeCount:185, componentCount:3, componentEdgeCounts:[115,45,25], method:"full ECS scan … Train … union-find over shared net nodes", physicalHintOnly:true, truncated:false}`。
  - `existingCargoRoutes:{total:2, counts:{train:0,ship:2,airplane:0}}`；`statistics.cargoCount:{train:0, ship:7,042,725, airplane:0, truck:47,740,691}`（较 00:54 的 6,952,725/45,916,427 增长）；`No Train Access×2`。
  - 旧机场 inactive：cargo stops 中 `74480:7/74481:7 Integrated Cargo Train Stop`（station `736244:7 Airport01 Cargo Terminal`）与 `1242481:7/1242482:7 Integrated Cargo Airplane Stop` 均 `active:false`；`issues[]` 标 `cargo_stop_inactive`；它们仅剩历史记录，不应拿来试线。
- `/entity/inspect`（01:36 动态解析当前 ID）：
  - `74479:7` → `{"prefab":"Integrated Cargo Train Stop","position":(-1509.65,217.50,-2662.83),"flags":["hasOwner"]}`；`/entity/inspect` 不输出 owner 链；
  - `1364773:7`（station owner）→ `{"prefab":"CargoHarbor01 Railway Connection","position":(-1502.04,217.72,-2789.11),"flags":["hasOwner"]}`；其 Owner 再向上一层应是主楼 `CargoHarbor01 561441:7`（inspect: `flags:["building"], employees:127`；ship stop 同 station `561441:7`）。**即 stop→Owner 的 `station` 只是 Railway Connection 子楼，真正 CargoHarbor01 主楼（可能是 CargoTransportStation 所在）在 owner 链上一级**；当前 `/city/freight-diagnostics.stations[]` 只列 `1364773` 不展示父楼/组件。
  - `1469709:7` → Train Outside Connection - Twoway @(7170.25,265.38,-1344.41), `hasOwner`（station `305717:7` `Double Train Track`，inspect 无 flags/employees）。
- 静态 proposal（`GET /city/freight-diagnostics?type=train&cargo=true&stops=74479:7;1469709:7`，frame 12066846，01:38:19）：`prefab:{name:"Cargo Train Route",locked:false,snapDistanceMeters:8.0}`；两站 `valid:true, errors:[], warnings:[]`（类型 train、cargo true、active true、outsideConnection 正确）；`errors:[]` → `valid:true`；`wouldCreate:false,noChanges:true`；`legs[].error:"native_pathfind_not_available"`、`toolErrors:["native_preview_not_implemented"]`。
- 历史实际创建（V1 Round14 记录，`cs2-feasibility/docs/V1-200k-OPTIMIZATION-20261221.md` Round14 段 + `v1work/diag_after_deploy/freight_round14.json`）：使用当时的 active `1321174:5`（station `1310517:3 CargoHarbor01 Railway Connection`）与外联 `808688:3 兰索姆山谷`（station `1432914:3 Double Train Track`），人工执行一次 `/transit/routes/create?type=train&cargo=true&stops=1321174:5;808688:3&name=Cargo Rail 1` → 游戏 409 拒绝，错误 `no cargo train route path from stop #1 to stop #2; ... PathfindFailed. Nothing was created`；复核无新增线路。**ID 同帧不同进程会变（§1），但“同物理分量 + active + 静态校验通过 ≠ 可寻路”这一结论已实证。**
- 旧版本/旧 ID 静态 proposal 测试（`1321174:5;808688:3`）：`valid:false`, `errors:["route_needs_at_least_2_different_stops"]`，各站 `entity_not_found_or_stale_version` → 说明当前静态校验能识别 stale，但不会替用户解析新 ID。

### 3.2 当前 `rail` 启发式的准确局限（源码 `RequestHandlers.Diagnostics.Freight.cs:341-466`）

- 扫全部 `Edge+Curve+PrefabRef`（排除 Temp/Deleted），prefab 名含 `train` 且非 RoadPrefab/PathwayPrefab，排除名称含 station/stop/depot（`:359-364`）；按共享 `Edge.m_Start/m_End` 并查集形成分量（`:371-397`）；**不读 `SubLane/TrackLane`、不读节点转向、不读 `ConnectedEdge` 方向**。
- 把每个 train stop 的 `m_Position` 归到“最近铁路边 `(a+d)/2` 距离 ≤250 m”的分量（`:403-421`）；**不读取 stop 的 `RouteConnectionData`、`PathTargets`/`AccessLane`、站台是否在轨道旁真正接入；250 m 阈值只是启发式**。`connectedPairs`/`sameComponent` 仅表示“最近边中点属于同一无向边集分量”（`:424-434`）。
- 轨道局部取证（fresh `/city/road-graph?...&nets=all&query=Train`）：
  - 货站 r=300 m：仅 2 条 `Twoway Train Track`（`1366174:7`, `1366175:7`，均 `partOfBuilding:true`，节点 74566–74569–74568，位置 (-1546,-2639)→(-1399,-2734)→(-1252,-2830)），junction 74566 segs1、74569 segs2、74568 segs2；
  - 货站 r=1200 m：23 条铁路（13 Twoway +10 Double），形成 11-edge 主分量（bbox -1546..-242, -2869..-2417，含内部 2 条 partOfBuilding 边 + 1444642→156893 继续）；证明货站内部轨经节点 74568/156893 连入外部铁路网。
  - 外联 1469709 r=300 m：1 条 `Double Train Track`（`388847:7`，节点 556384–305717，`partOfBuilding:false`，6922→7170 z=-1344），305717 segs1（terminal）。两处均为 terminal 端到端物理连通证据，但不含 lane 级别方向。
- 因此 `sameComponent=true` 与历史 `PathfindFailed` 同时成立**不矛盾**：真正阻断点不在无向边/节点级，而在更细的 lane/track/route/站台语义。

### 3.3 可能阻断原因（按可检验性排序；均需 t18 新字段或原生预览证实）

1. **轨道 lane 方向/单向与站台端**：`Game.Net.TrackLane.m_Flags`（`TrackLaneFlags: Invert, Twoway, Switch, DiamondCrossing, Exclusive, LevelCrossing, AllowMiddle, CrossingTraffic, MergingTraffic, StartingLane, EndingLane, Station, TurnLeft, TurnRight, DoubleSwitch`）+ `m_SpeedLimit/m_Curviness`。TWOWAY 边名不等于每个 lane 双向：道岔/站台内可能只有 Enter 方向或 `Invert` 反向；从货站站台出发的 `PathTargets.m_StartLane` 可能无法沿出站方向进入 mainline，或到达外联站台 `m_EndLane` 的最后一转是逆向/无道岔。`TrackLaneFlags.Station`/`StartingLane`/`EndingLane` 可区分站台轨与区间轨。
2. **`RouteConnectionData`（route/stop/station prefab）不匹配**：字段 `m_AccessConnectionType, m_RouteConnectionType, m_AccessTrackType, m_RouteTrackType, m_AccessRoadType, m_RouteRoadType, m_RouteSizeClass, m_StartLaneOffset, m_EndMargin, m_RequireAuthorization, m_PathAccessRequirement`（`RouteConnectionType: None/Road/Pedestrian/Track/Cargo/Air/Parking/Offroad`；`PathAccessRequirement: None/RequireEntryAccess/RequireExitAccess`）。例如 cargo 站需要 Cargo 连接/相应 TrackTypes（`Train`），`Cargo Train Route` 的 `m_RouteTrackType` 若与站台/外联的 track type/access type 不一致即 `PathfindFailed`；`RequireAuthorization` 可能要求额外条件。当前 freight 静态校验完全没读这些。
3. **站台/站房接入与 Owner 链**：`TransportStop.m_Flags`（`Active/AllowEnter`；当前只查 Active）、`TransportStop.m_AccessRestriction`、`ConnectedRoute`、`RouteWaypoint`/`Waypoint`；站台实体 `Connected`/`AccessLane`/`RouteLane` 等访问点；stop 的 image owner `1364773:7 Railway Connection` 再上层 owner 为 `561441:7 CargoHarbor01` 主楼——应检查主楼/子楼上是否存在 `Game.Buildings.CargoTransportStation`（含 `m_WorkAmount`）/`Game.Buildings.TransportStation`/`CargoTransportStationData.m_WorkMultiplier`，以及这些楼 `enabled`/`OptionMask`；资源/货运站不可用（该主楼是否被停用/无员工？561441 inspect employees127，但需读组件确认）。
4. **节点/道岔连通与断头**：虽然并查集连成一个分量，但真实轨道是 lane graph：需要沿每个 edge 的 `SubLane` buffer 读 `TrackLane`+`ConnectionLane`，在 net node 处按 `ConnectedEdge`/`TrackLaneFlags.Switch/TurnLeft/TurnRight/StartingLane/EndingLane` 构造有向可达；检查是否存在 dead-end、是否允许从 starting lane 到 mainline、在支线/交叉道岔处是否有合法转向、道岔是否缺 lane。`TrackLaneData.m_TrackTypes`（`None/Train/Tram/Subway`）与 `ConnectionLane.m_TrackTypes` 必须为 Train；`Curviness`/`MaxCurviness` 若超限也可能导致寻路拒绝（`TightCurve` 类）。
5. **PathTargets / 路径结果本身**：`Game.Routes.PathTargets{m_StartLane,m_EndLane,m_CurvePositions,m_ReadyStartPosition,m_ReadyEndPosition}`、`PathOwner.m_State`、`PathInformation{m_Origin,m_Destination,m_Distance,m_Duration,m_TotalCost,m_Methods,m_State,m_TargetAvailability}`、`PathElement{m_Target,m_TargetDelta,m_Flags}`。若 `m_TargetAvailability = NoStartTargets/NoEndTargets` 或 `m_State` 带 `Failed`，说明起点/终点站台找不到 access lane（与上面的 `RouteConnectionData`/`m_Flags AllowEnter` 相关）；原始工具错误枚举 `Game.Tools.ErrorType.PathfindFailed` 只是通用失败码，其他相邻错误码包括 `NoTrainAccess/NoTrackAccess/NoCargoAccess/LongDistance/TightCurve/NotAllowedOnNet/BlocksConnection`，t18 可把 `ToolErrorData.m_Error` 原值/枚举名保留。
6. **外部状态变化/旧数据**：若在外部运行/重载后仍缓存旧 stop ID，静态校验会返回 stale；实际尝试前必须重新 GET。另有 `No Train Access×2` 指向 `Airport01` 旧航站楼目标（当前旧站 inactive），不应把旧机场误当货站。

### 3.4 t18 只读预检/字段设计（不激活任何工具）

**推荐分两层：**

- **B1 纯 ECS 只读 probe（先在 GET `/city/freight-diagnostics` 增 `railProbe` / `routeConnections` 字段）**：
  - `routePrefab`: 解析 `Cargo Train Route`（已有 `TryResolveRoutePrefab`），读取其上 `RouteConnectionData`（若存在）：`routeConnectionType/accessConnectionType/trackType/roadType/sizeClass/startLaneOffset/endMargin/requireAuthorization/pathAccessRequirement` + `RouteData.m_SnapDistance`；
  - `stops[]`（当前 active cargo train stop + 三外联）：prefab 上 `TransportStopData`（m_TransportType/m_CargoTransport/m_PassengerTransport）、`RouteConnectionData`、运行时 `TransportStop{m_Flags,m_AccessRestriction}` 解码 `active/allowEnter`、`Owner` 链 `station→parent building` 及每层 prefab/组件存在性（`Game.Buildings.CargoTransportStation`、`TransportStation`、`CargoTransportStationData`、`Building.m_OptionMask` enabled）；`Waypoint/RouteWaypoint` 若可读的 access lanes（`Connected.m_Connected`/`AccessLane`/`RouteLane`）列出 `startLanes[]`/`endLanes[]`（entity index/version、lane prefab）；
  - `railGraphProbe`：全量 `Edge+Curve+SubLane` → 对每条 Train 轨道边的每个 `TrackLane` 读 `m_Flags`（解码 `Invert/Twoway/Switch/Station/StartingLane/EndingLane/TurnLeft/TurnRight/...`）、`m_SpeedLimit`, `TrackLaneData.m_TrackTypes/m_MaxCurviness`；`ConnectionLane` 读 `m_Flags`（Outside/Start/End/Track/AllowCargo/AllowEnter/AllowExit/NoRestriction…）、`m_TrackTypes`；`Edge`/`Owner`/`Attached` 标出 `partOfBuilding` 与 owner building；`ConnectedEdge` 计数/节点方向；至少输出：
    ```json
    "railProbe": {
      "method": "directed-lane-reachability-v1",
      "confidence": "graph-heuristic-not-native-pathfinder",
      "nativePathfind": false, "applied": false,
      "counts": {"edges":185,"trackLanes":null,"oneWayLanes":null,"twoWayLanes":null,"switches":null,"stationLanes":null,"components":3},
      "stops": [{"stop":"74479:7","prefab":"Integrated Cargo Train Stop","active":true,"allowEnter":null,
                 "routeConnectionData":{...},"stationChain":[{"index":1364773,"version":7,"prefab":"CargoHarbor01 Railway Connection","hasOwner":true,"owner":561441,"components":["..."],"enabled":null}],
                 "startLanes":[{"lane":"index:version","prefab":"...","flags":["Twoway"],"trackTypes":"Train","connected":true}]}],
      "reachable": [{"fromStop":"74479:7","toOutside":"1469709:7","reachable":null,"reasonCodes":["track_lane_data_unavailable"],
                     "path":null,"direction":"unknown"}],
      "blockers": [{"code":"route_connection_data_missing|track_type_mismatch|stop_allow_enter_false|no_start_lane|no_outgoing_lane_from_station|one_way_invert_against_travel|switch_turn_not_allowed|dead_end|station_parent_not_cargo_transport_station|path_targets_missing|unknown","confidence":"hypothesis|observed","detail":"..."}],
      "coverage": {"trackLaneFlags": false, "connectionLaneFlags": false, "routeConnectionData": false, "ownerChain": true,
                   "limitations": ["有向图可达仅为静态模型，不等价于游戏原生寻路/车辆净空/信号/站台调度", "不得据此自动建线/拆轨"]}
    }
    ```
  - 先在 `RequestHandlers.Diagnostics.Freight.cs` 的 `DiagBuildRailHint` 现有 ECS 扫描里扩展或并行新增 `DiagBuildRailProbe`；所有字段读取用 `TryGetComponent/TryGetBuffer`，缺失进 `null + blockers`；不得 `new Entity/AddComponent/SetComponent`；不得调用 pathfinding 系统（`PathfindSetupSystem`/`PathQuery` 等）；仅枚举 ECS。
  - **有向图定义（若 t18 实现）**：节点可用 `(edge, lane index)`；对每个 `TrackLane`（由 owner edge 的 `SubLane` 或 lane entity 上的 `Curve`/`Owner` 找）读取 flags；`Twoway` 为双向，`Invert` 为相对 edge 方向的反向，其他 default 方向按 `Curve` 起终点；在边缘端点（node）连接：沿 edge 的 `ConnectedEdge`/`ConnectedLane` 与 `TrackLaneFlags`（`StartingLane/EndingLane/Switch/TurnLeft/TurnRight/DiamondCrossing/LevelCrossing/Exclusive`）决定可进入的下一 lane；节点处若只走 `ConnectionLane`（Outside/Start/End/AllowCargo/Track/Types）要匹配；站台（Station lane）必须 `AllowEnter`/`Active` 且与 `PathTargets.m_StartLane/m_EndLane` 对齐。任何规则拿不准的边/转向 → `unknown`（不猜），`reachable:null`，输出 `blockers[]`；不要把它标成 `valid:true` 或自动执行路线创建。若实现时间紧，**优先把原始字段与 blockers 暴露出来（不做有向推断也可）**，让 helper/人判断；但不可把 250m 站-边近似升级成“可达”。
- **B2 原生只读预览（P1/后续单独安全评审，不要在本轮 t18 做）**：`POST /transit/routes/preflight`（t10 设计）需激活 `BridgeTransitToolSystem` 的 tool frames（`ApplyMode.Clear` 不 Apply），必须至少 3 次实机只读验证 `lines/stops` 零变化、工具回 Idle、无 temp 残留才可开放；风险未解前保持 `nativePathfind:false`，继续用静态字段/有向图 hint。**不得用 `POST /transit/routes/create` 作探测**。
- 新增 `route_connection`/`trackLane` 等字段的验收：
  1. 只读静态审计无 `CreateEntity/AddComponent/ApplyMode/Queue/PathfindSetupSystem` 调用；GET-only；
  2. live 当前 active stop `74479:7` 与三外联（`1469707:7/1469708:7/1469709:7`）：`routeConnectionData` 若读到，输出字段与 enum 名；`ownerChain` 到 `561441:7 CargoHarbor01`（父楼）且能指出 `CargoTransportStation` 存在/缺失；
  3. 至少对一个轨道组件（货站内部 `1366174/1366175` 与外部 `388847`）输出 `TrackLane` flags 统计/方向来源；若运行时 `TrackLane` 不在预期位置 → `trackLanes:null, reason:...`，不要报 0/安全；
  4. `blockers[]` 中不许出现无证据的“确定原因”；对历史 `PathfindFailed` 只能列 `hypothesis`，直到原生预览/专业验证；`sameComponent` 保留为物理边连通 hint，并在 note 说明不含 lane 方向；
  5. 任何旧 ID（`1321174:5/808688:3`）输入得到 `entity_not_found_or_stale_version`；不写死 ID；外部运行中按当前响应动态解析。

---

## 4. C —— Deathcare `maxWorkers=null`：为什么，能读哪些真值

### 4.1 live 证据（01:36:08，frame 12063097，`stable:true`）

`GET /city/service-diagnostics?service=deathcare&limit=50`：

- `request:{service:"deathcare", includeBuildings:true, includeCoverage:false, limit:50, offset:0}`；`diagnostics:{scannedBuildings:3568,totalServiceBuildings:42,regionFilter:null}`；`pagination:{limit:50,offset:0,totalBuildings:42,returnedBuildings:42,truncated:false}`。
- `kinds:{crematorium:26, cemetery:16}`；`prefabs:{Crematorium01:26, Cemetery02:12, Cemetery01:2, RuinsOldCemetery01:2}`。
- `metrics:{capacity:null,load:null,loadPercent:null,workers:676,maxWorkers:null,staffedPercent:null,coverageScore:null,coveredBuildings:null,uncoveredBuildings:null,unmet:{}}`。
- 逐楼 `maxWorkers` 分布：`20×26`（Crematorium01），`10×12`（Cemetery02），`18×2`（Cemetery01），`null×2`（RuinsOldCemetery01 `1242315:7`, `1242319:7`）；`employees` 分布相同（20/10/18/null）。40 栋 `flags:["hasPolicy","hasEfficiency","hasWorkProvider"]`；2 栋 ruins `flags:["hasPolicy"]`，`nativeRaw:{}`。
- 每栋 `staffedPercent`（有值者）均 100%；40 栋合计 `workers=26*20+12*10+2*18=520+120+36=676`，`maxWorkers=676`。`efficiencyRaw`：Crematorium01 1.1903；Cemetery02 1.1903；Cemetery01 1.1885；ruins null。
- `nativeRaw.deathcareFacility`：Crematorium01 样本 `{flags:15, processingState:0.0, longTermStoredCount:0}`；Cemetery01 `{flags:11, processingState:0.0, longTermStoredCount:539}`；Cemetery02 `{flags:11, processingState:0.0, longTermStoredCount:15}`；`flags` 解码（Game.dll `DeathcareFacilityFlags`）：1 `HasAvailableHearses`、2 `HasRoomForBodies`、4 `CanProcessCorpses`、8 `CanStoreCorpses`、16 `IsFull`。→ Crematorium flags15 = 1+2+4+8（有灵车、有空间、可处理、可储存；未满）；Cemetery flags11 = 1+2+8（有灵车、有空间、可储存；不处理火化）；stored 是长期墓位占用（累计）。
- `unmetReasons`: 全部 `count:null, confidence:"unknown"`（capacity/staff/coverage/traffic_delay 等）；`unmappedIcons` 无 Hearse（当前快照 `Hearse Notification` 为 0；`unmappedIcons` 列 Leveling283、No Inputs77、Traffic Bottleneck18、Ground Pollution11、Powerline Not Connected3、Dead End2、Turned Off1）。
- `cityServiceWorkers:{workers:330,maxWorkers:330,staffedPercent:100}`（`/city/statistics` 的 CityServiceWorkers/MaxWorkers param0 全服务汇总，不是 deathcare 专属；`deployment doc` 记载旧快照亦同）。
- 对照 00:54 部署文档读数 `deathcare 42栋 workers676 maxWorkers=null` 与此一致；版本从 5→7 后仍同构（说明不是偶发 transient）。

### 4.2 为什么 `maxWorkers=null`：源码定位

`bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Services.cs`：

- 分类 `:81-125`：`n.Contains("crematorium")||n.Contains("cemetery")||n.Contains("mortuary")||HasComponent<DeathcareFacility>` → service `"deathcare"`；`kind`：名称含 crematorium→`crematorium`，含 cemetery/grave→`cemetery`，否则 `deathcare_facility`。**`RuinsOldCemetery01` 因名称含 `cemetery` 被归入，而不是因为它有 staff 组件**（它实际只有 `Policy`，可能是遗迹/装饰类 prefab）。
- 逐楼记录 `:127-160`：`Employees` 仅当有 `Game.Companies.Employee` buffer；`MaxWorkers` 仅当有 `Game.Companies.WorkProvider` 组件（`:142-143`）；`flags` 记录 `hasPolicy/hasEfficiency/hasWorkProvider/hasRenter/abandoned/condemned`；`nativeRaw.deathcareFacility` 仅取 `DeathcareFacility` 的 `flags(整数), processingState, longTermStoredCount`（`:156-160`）。
- **服务级聚合 `:358-395`**：`maxKnown = all.Count>0`；遍历所有建筑，若 `b.MaxWorkers.HasValue` 则 `maxSum += b.MaxWorkers.Value`，否则 `maxKnown=false`（`:379-386`）；仅当 `maxKnown` 时 `maxWorkers = maxSum`（`:392-395`）。`workers` 则只要求 `anyEmployees`（`:374-378,388-391`），所以 676 可以通过，2 个 ruins 让 `maxKnown=false` → `maxWorkers=null`；`:462-469` 的 `staffedPercent` 因 `maxWorkers` 为空也为 null。`coverageFlags.staff` 在注释里“需要所有楼都有 WorkProvider 才 true”，同样被 2 个 ruins 拖为 false。**不是读不到，是口径把没有岗位概念的建筑也纳入“全员必须有上限”的条件。**
- `coverage` 字段 `:520-527` 明说 `capacity/load/coverage` 未建模（P0 故意 null），`staffMax` 是 WorkProvider.m_MaxWorkers nullable；所以 `capacity/load/coverageScore=null` 属当前设计，而不是 bug；但 `maxWorkers/staffedPercent/coverageFlags.staff` 的 null 是可修的聚合 bug。

### 4.3 可读且可信的真实字段（P0 现在 / P1 后续）

| 层级 | 字段 | 来源/类型 | live 值/说明 | 可信度/语义 |
|---|---|---|---|---|
| 逐楼岗位 | `employees` | `Game.Companies.Employee` buffer on building | Crematorium 20、Cemetery02 10、Cemetery01 18、Ruins null | 当前在岗人数（员工 buffer 条目）；40/42 有 |
| 逐楼岗位上限 | `maxWorkers` | `Game.Companies.WorkProvider.m_MaxWorkers` on building | 20/10/18；Ruins 无组件 null | 岗位上限；与已到岗 100% 匹配；40/42 有效 |
| 逐楼效率 | `efficiencyRaw` | `Game.Buildings.Efficiency` buffer[0].m_Efficiency | 1.1903/1.1885；Ruins null | 原值，未换算百分比；不能当“负载” |
| 运行时死亡护理状态 | `nativeRaw.deathcareFacility.flags` | `Game.Buildings.DeathcareFacility.m_Flags` (enum `DeathcareFacilityFlags`) | 15 / 11 / 11；Ruins 无组件 `{}` | 位标志见上；flags15=有灵车+有空间+可火化+可存放；flags11=有灵车+有空间+可存放（不火化）；`IsFull=16` 未置位。需在输出中解码成布尔 |
| 运行时处理/存放 | `processingState`, `longTermStoredCount` | 同上 `DeathcareFacility` | 火葬场 0.0/0；Cemetery01 0.0/539；Cemetery02 0.0/15 | `processingState` 可能为 0–1 进度/状态（语义未独立确认，标 raw）；`longTermStoredCount` 长期存放数（Cemetery 占用墓位累计/当前，待确认是 active stored 还是累计，先原样展示） |
| prefab 容量/速率 | `Game.Prefabs.DeathcareFacilityData{m_HearseCapacity:int, m_StorageCapacity:int, m_ProcessingRate:float, m_LongTermStorage:bool}` | 在 facility prefab（可能加 upgrade 组合） | t17 未读（当前 Services.cs 未暴露）；不是运行时动态值 | prefab 静态设计容量/速率；可用于 `configuredHearseCapacity/StorageCapacity/ProcessingRate`；需 `PrefabRef→PrefabBase.TryGet<DeathcareFacilityData>` 并核实是否含 upgrade；不要误当实时剩余容量 |
| 灵车车队 | `Game.Buildings.OwnedVehicle` buffer + 车辆 `Game.Vehicles.Hearse{m_State,m_TargetCorpse,m_TargetRequest,m_PathElementTime}`、`Game.Prefabs.HearseData{m_CorpseCapacity}` | facility 的 OwnedVehicle 每项指向车辆实体；Hearse.m_State 为 `HearseFlags` 位集（Returning/Dispatched/Transporting/AtTarget/Disembarking/Disabled） | t17 未读；`DeathcareFacilityAISystem` 用这些 | 可数每楼拥有灵车数、在途/回程/运输/停用数、总 corpse 容量；有实际车队才有“运力”；注意车队可能含未 spawn/Disabled，标 raw |
| 覆盖 | `ServiceCoverageSystem` / `Game.Net.ServiceCoverage` buffer / `Game.Buildings.ModifiedServiceCoverage` | 未在 Services.cs 读取 | 当前无 | P1 研究项；不要用半径/最近距离伪造 coverageScore；当前保持 null+coverage:false |
| 通知 | `Hearse Notification` target | 当前 snapshot 0；notification target 是市民（t10 证据），不是设施 | 能看到“未接走”图标数，但不含原因 | 只能当 observed icon count，不可当 capacity/coverage 原因 |

- 对 `nativeRaw.deathcareFacility.flags`：建议 t18 解码输出如 `hasAvailableHearses, hasRoomForBodies, canProcessCorpses, canStoreCorpses, isFull` 并保留 raw int；同时读 `DeathcareFacilityData` 给 `configured` 容量；若要 aggregated `capacity`，只可在明确定义（如 `configuredStorageCapacity = Σ prefab.m_StorageCapacity`、`longTermStored = Σ m_LongTermStoredCount`、`storageUsedPercent`）且标 `model` 时输出；不要声称它等于游戏实际“可用覆盖”。

### 4.4 t18 对 `/city/service-diagnostics` 的具体修复（C）

1. `Services.cs:364-395` 聚合：
   - 将 staff 聚合拆成：
     - `workers = Σ Employees (has value)`（保持现值 676）
     - `maxWorkers = Σ MaxWorkers where has value`（不再因 null 归零整个聚合；期望 676）
     - `staffedPercent = workers/maxWorkers*100`（676/676=100）
     - `staffCoverage = {buildingsWithStaffData:40, buildingsWithoutStaffData:2, excluded:[{entity:1242315:7,prefab:"RuinsOldCemetery01",reason:"no_work_provider_no_employee"},{entity:1242319:7,...}], staffedPercentOfStaffed:100}`；
     - 为兼容旧消费者可保留 `metrics.maxWorkersAllBuildings:null` 及 `metrics.maxWorkers` 新值；`coverageFlags.staff=true` 当有 staff 数据的楼全部有 MaxWorkers（40/40），并标 `coverageFlags.staffScope:"staffed_subset"`；不要改变 `workers` 语义。
   - 分类可加 `kind:"ruin"`（名称含 `Ruins`/`ruin` 或 `!HasComponent<DeathcareFacility> && !HasBuffer<Employee>`）并在 `staffCoverage.excluded` 说明；不要把它静默丢出 `buildingCount`；避免把它计入“公共殡葬容量”。
2. 逐楼输出（只读，来自 ECS）：
   - `nativeRaw.deathcareFacility.flags` 保留 +新增解码布尔字段；
   - 预读 `DeathcareFacilityData`（prefab/升级组合）：`configuredHearseCapacity, configuredStorageCapacity, configuredProcessingRate, longTermStorage`（无法读取 → null + `flags` 标记原因）；注意 Ruins 无此组件 → null；
   - 车队：遍历 `OwnedVehicle`（如存在）统计 `ownedHearses`、`byState{Returning,Dispatched,Transporting,AtTarget,Disembarking,Disabled,Other}`，可选读取 `HearseData.m_CorpseCapacity` 求 `configuredCorpseCapacity`；只读不要调用 `HearseAISystem` 或修改车辆；
   - aggregate `metrics` 增加 `native:{configuredHearseCapacity,configuredStorageCapacity,longTermStored,ownedHearses,hearsesByState}`，每项都标 `configured|runtime` 与 `null` 可能；`capacity/load/coverage` 在 P1 前仍不伪造（可保留 null 并在 `coverage` notes 说明已新增哪些 raw）；如实现 `storageUsedPercent` 必须明确是 `longTermStored / configuredStorageCapacity` 的静态推算（如可加总），标 `model`。
3. `Services.cs` 目前 `includeCoverage=true` 只追加警告；t18 不要顺手开启未验证的 `ServiceCoverageSystem` 读取（需要可能 job 依赖/语义验证），保持 false/null；若要做另列 P1。
4. 验收（live 只读 + 离线 fixture）：
   - `GET /city/service-diagnostics?service=deathcare&limit=50`：`buildingCount=42`、`kinds{crematorium:26,cemetery:14,ruin:2}`（或保留 cemetery16 + `staffCoverage.excluded=2`；不要混同）、`metrics.workers=676`、`metrics.maxWorkers=676`、`staffedPercent=100`、`staffCoverage.buildingsWithStaffData=40/excluded 2`；逐楼 20 栋/10 栋/18 栋值不变，ruins employees/maxWorkers=null。
   - flags 解码：Crematorium `flags15→hasAvailableHearses true, hasRoomForBodies true, canProcessCorpses true, canStoreCorpses true, isFull false`；Cemetery flags11→canProcessCorpses false/canStoreCorpses true；若 `DeathcareFacilityData` 读到，配置容量字段非空（值按 prefab；若某个 prefab 无该组件，null + reason 而非0）。
   - 只读保证：新增代码不得调用 `CreateEntity/AddComponent/SetComponent/Queue*/ApplyMode`；只 `TryGetComponent/HasBuffer/GetBuffer`；对已消失实体不抛异常（`EntityManager.Exists` 先判；外部运行可能删除/重建楼）。`GET` only；不改 DLL 部署配置。

---

## 5. t18 实施清单（建议按文件/函数）

| # | 文件/路由 | 改动（全部只读 ECS / GET） | 对应验收 |
|---|---|---|---|
| 1 | `RequestHandlers.Diagnostics.Industry.cs` `GetIndustryDiagnostics` | 在 `areas[].extractorBuilding` 与 `companies[]` 增加 §2.4 `extractorDiagnostics`；读取 `IndustrialProcessData`, `PropertyRenter/Attached/SubArea(Lot)/Geometry`, `StorageLimitData`, `Resources`（用 `Has/Exists` 安全访问）；`gateReasons` + `predictedNextMaxWorkers`（predictionOnly）；更新 `coverage.extractorWorkforce`/`limitations` 文案：`totalExtracted=0` 是真实无产出，不是字段失效；`WorkProvider` 是公司真实上限（含 0），`ExtractorFacility` 非岗位 | live GET：`m_MaxWorkersPerCell/fittingWorkers/areaCells` 有值或明确 reason；16 公司 0/0 仍在；制造对照 28/28 未受影响；离线 formula 测试 + 无写静态审计 |
| 2 | `RequestHandlers.Diagnostics.Services.cs` `GetServiceDiagnostics` / `DiagDescribeServiceBuilding` | §4.4：staff 聚合改 subset；增 `staffCoverage`；`DeathcareFacility.flags` 解码 + `DeathcareFacilityData` 配置容量（若可）+ `OwnedVehicle/Hearse` 统计；`kinds` 中把无岗位的 Ruins 标 `ruin` 或 `excluded`；保持 capacity/load/coverage=null | live：workers676/maxWorkers676/100%，40 staffed+2 excluded，flags 15/11 解码正确；只读；其他服务输出不回归 |
| 3 | `RequestHandlers.Diagnostics.Freight.cs` `GetFreightDiagnostics` + 新 `DiagBuildRailProbe` | 保留现有 `rail` 物理 hint 但把它标 `physicalEdgeHintOnly:true`（不改已有字段语义）；新增 §3.4 `railProbe`：route/stop/station `RouteConnectionData`、Owner 链到主楼、`TransportStop.m_Flags` 解码（active/allowEnter）、`TrackLane` flags/ConnectionLane flags/ConnectionLane.TrackTypes、可选有向 lane reachability + `blockers[]`（全部证据/假说分级）; `coverage.nativePathfind:false` 保持；**不要**工具/queue/Apply 调用 | 离线 fixture：有向图规则（Twoway/Invert/Switch/StartingLane/Station、AllowCargo/AllowEnter、TrackTypes Train vs Tram）构造 sample 验证 reachable/blockers；live GET：当前 stop/outside 字段非空或有 null+reason；`ownerChain` 显示 Railway Connection→CargoHarbor01 主楼；`sameComponent` 不再被表述为可通；无 POST/无工具激活 |
| 4 | `docs`/helper 消费（若 t18 顺手） | 在输出 `warnings[]`/`coverage` 明示“端点永只读、nativePathfind 未实现、需要人工监督”；helper `diagnose`/`freight` 保持 GET only；不把 `railProbe.reachable` 当自动建线许可 | 只读冒烟前后 `/transit/lines`、`/transit/stops` 计数与工具状态不变（如果只 GET 本就不变）；不清缓存/不覆盖 DLL |

**不要做（重申）**：

- 不要调用 `RouteToolSystem`、`BridgeTransitToolSystem`、`BridgeToolSystem`、任何 `PathfindSetupSystem`/`PathQuery`/`ApplyMode`/`CreateEntity`/`AddComponent/SetComponent`；不要尝试原生 `POST /transit/routes/create`/`/build/toggle`/`/sim/*`/`/game/save|load`。
- 不要覆盖/替换运行中的 `CS2MCP.dll`、不要重启游戏、不要为了实测写存档/触发外部流程。
- 不要在读数上把 `0` 当“0 真值”或“缺失”自动解释：A 中 `maxWorkers=0` 是真实公司上限但原因待新字段；C `maxWorkers=null` 是聚合问题不是缺失；freight `sameComponent=true` 是边级近似不是原生路径可达。
- 不要用 `ExtractorFacility`、`Workplaces`、`service-budgets.buildings` 当岗位；不要用 t10/旧文档的硬编码 ID（1321174/808688/162296/415215 等）作现网查询。

## 6. 验证方案（不实机写）

1. **离线/临时假桥**：在 `helpers/tests` 或独立脚本（不执行真实桥）对新增响应 schema 断言字段；纯函数测试公式 `fitting=ceil(mpc*cells/2)` 边界（mpc 0/0.1/0.25，cells 8/12/24）、deathcare 聚合（40 staffed+2 ruins→676/676/100%）、有向 rail 规则 fixture（Twoway 可进可出；Invert 反向；StartingLane 仅出；Station 需 AllowEnter；AllowCargo 必需；Train/Tram 类型 mismatch→blocker；dead-end→blocker）。`DiagGetOnly` 仍保证非 GET 405。
2. **只读 live 冒烟（只 GET；建议在暂停或可接受外部推进的窗口，事先/事后连续读 `/state` 记帧）**：
   - `GET /city/industry-diagnostics?scope=areas&limit=50`：核对 §2.4 新字段：16 家 extractor 都有 breakdown；`employees0/maxWorkers0` 不变；`IndustrialProcessData.m_MaxWorkersPerCell` 若读到、记录值；`areaCells` 512→8/768→12；`fittingWorkers` 按公式；`gateReasons` 非空；`summary` 仍 20/6/4/20、companies 1522±、无 Inputs 77±；
   - `GET /city/service-diagnostics?service=deathcare&limit=50`：`workers676/maxWorkers676/staffedPercent100`；`staffCoverage{40,2,ruins}`；flags 解码与上面样本；`capacity/load/coverageScore` 仍 null；检查没有因 ruins 空指针报 500；
   - `GET /city/freight-diagnostics` 与 `?type=train&cargo=true&stops=74479:7;1469709:7`（先用 live 动态解析当前 ID；不要用旧 ID）：核对 `railProbe` 字段、`nativePathfind=false`、`noChanges`、`ownerChain`、`blockers`；解析旧 `1321174:5/808688:3` 应报 stale；前后 `/state` frame 可能因外部变化，记录并接受 `stable:false`，但新增端点不得改变 state；不执行任何写。
   - `GET /entity/inspect` 对同一时刻 live 的 extractor company/building、manufacturer、deathcare sample、stop/station 再对照，确认新字段与 inspect 一致（inspect 本身不改，仅作交叉）。
3. **静态只读审计**：对新增方法 grep 禁止符号（`CreateEntity|AddComponent|SetComponent|ApplyMode|DestroyEntity|Queue|PathfindSetupSystem|RouteToolSystem|BridgeTransitToolSystem|BridgeToolSystem|SimulationSystem.*selectedSpeed|SaveGame|LoadGame`），确认仅查询/读取；若在 CI 中跑假桥，断言只发出 GET 请求、无 POST。
4. **实机写验证禁止**：不跑 `transit/routes/create`、不toggle、不建/拆轨、不改存档；原生寻路/path preview 另立 P1 任务并需用户批准/人工值守，至少 3 次只读验证无残留后才可讨论。

## 7. 参考与证据位置

- 部署/实测记录：`cs2-feasibility/docs/V1-DIAGNOSTICS-DEPLOYMENT-20261222.md`（新 DLL 部署、00:54 读数：16 extractor 全 0/0、deathcare 42 栋 workers676 maxWorkers=null、freight 185 edges/3 comps [115,45,25]），`V1-200k-OPTIMIZATION-20261221.md`（Round 13 扩围 4.5×仍 0；Round 14 `1321174:5;808688:3` 尝试 409 `PathfindFailed`；Round 16 重建 L1 仍 0 后回滚）。
- 已保存的旧响应：`cs2-feasibility/v1work/diag_after_deploy/freight_round14.json`（1321174:5 / 808688:3 / 430.. 见文内）、`industry_areas.json`, `service_all.json`, `freight.json`, `snapshot.json`（00:54 快照）；本次 live 原始响应临时目录 `%TEMP%\cs2_t17\now\`（`industry_areas.json`, `freight.json`, `freight_proposal.json`, `service_deathcare.json`, `inspect_*.json`, `prod_Wood.json`, `prod_Timber.json`, `rail_harbor_r1200.json`, `state_*.json`）。
- 桥源码（只读）：`bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Industry.cs`（:59-83, :195-218, :305-336, :358-399, :441-454）；`RequestHandlers.Diagnostics.Services.cs`（:81-125, :127-160, :358-395, :462-483, :520-527）；`RequestHandlers.Diagnostics.Freight.cs`（:341-466, :470-644）；`RequestHandlers.Perception.cs:461-491`；`RequestHandlers.Production.cs:72-233`；`docs/DIAGNOSTICS-IMPLEMENTATION.md`；`docs/DIAGNOSTICS-REQUIREMENTS.md`（t10 设计，部分假设已由本文件更新）。
- Game.dll 只读 IL/元数据（`D:\SteamLibrary\steamapps\common\Cities Skylines II\Cities2_Data\Managed\Game.dll`，13,093,376 bytes；工具临时在 `%TEMP%\cs2_t17\cecil`，源码仅在临时目录，不随仓库）：`Game.Companies.WorkProvider`；`Game.Simulation.WorkProviderSystem/WorkProviderTickJob`；`Game.Simulation.ExtractorAISystem`、`ExtractorAITickJob`（IL_0155-0236、`GetArea`、`.cctor` kMinimumEmployee=5/kMaximumInitEmployee=80/kUpdatesPerDay=32）；`Game.Simulation.CompanyUtils.GetExtractorFittingWorkers`；`Game.Simulation.ExtractorCompanySystem`（`OnCreate` 9 组件 query、`ExtractorJob.ProcessArea` IL_00d8-010d）；`Game.Buildings.ExtractorFacility`/`Game.Prefabs.ExtractorFacilityData`；`Game.Buildings.DeathcareFacility(+Flags)`/`Game.Prefabs.DeathcareFacilityData`/`Game.Vehicles.Hearse(+Flags)`/`Game.Prefabs.HearseData`；`Game.Net.TrackLane(+Flags)`/`TrackLaneData`/`ConnectionLane(+Flags)`/`TrackTypes`、`Game.Prefabs.RouteConnectionData`/`RouteConnectionType`/`Game.Net.TrackTypes`；`Game.Routes.TransportStop(+StopFlags)`/`Waypoint`/`ConnectedRoute`/`RouteSegment`/`PathTargets`/`PathInformation`/`PathOwner`/`PathElement`；`Game.Tools.ErrorType`（`PathfindFailed`, `NoTrainAccess`, `NoTrackAccess`, `NoCargoAccess`, `TightCurve`, `NotAllowedOnNet` 等）——均由 Mono.Cecil 读出字段名/IL 指令，未加载或修改游戏进程。
- 本任务未运行游戏内原生工具、未改任何 bridge/helper 文件；文档落盘后由 t18 实施。
