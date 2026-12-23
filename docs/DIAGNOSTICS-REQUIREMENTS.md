# CS2 V1 实战诊断需求与只读体检规格（DIAGNOSTICS-REQUIREMENTS）

> 任务：t10。对象：<private-city> V1（约 20 万节点优化阶段，实测人口 216,723–220,931）。日期：2026-12-21 夜（+08:00）。
> 性质：**只读调研 + 端点/助手规格**。本文所有 live 数据均由 `GET` 得到；本文作者没有发过任何 `POST`、没有暂停/改速/开关/保存/重载游戏、没有改桥或助手代码。
> 交付：仅本文件。实现任务另立；`helpers/` 与 `bridge/` 的现有文件在本文中只读引用。

---

## 0. 摘要（给排期的 12 行）

1. **实时读已足够做“红黄绿只读体检”的骨架，但各端点不是同一帧快照**：采样期间外部流程照常推进游戏——`/state` 从 `paused:true, frame 11929262, 11:29` 变为 `paused:false, speed 4, frame 11957716, 14:06`；公交线 13→11 条；`717717:1` 从存在变为 404。所有诊断必须带 `snapshot{frameIndex, gameDateTime, paused, …}` 并在首尾不一致时标 `stable:false`；不得缓存实体引用跨帧复用。
2. **A/B/C 总览**（逐条见 §2）：六类需求都要读侧增强；没有一类只能靠“再跑久一点”解决。核心新只读端点 5 个：`/city/diagnostics/snapshot`、`/city/utility-topology`、`/city/service-diagnostics`、`/city/industry-diagnostics`、`/city/toggle-impact`；货运另加**只预览不 Apply** 的 `POST /transit/routes/preflight`。
3. **公用事业**：`/city/services` 只有 6 组总量；`road-graph?nets=all` 2000 m 内 4,837 条仅回 3,000 条，绝大多数是 `Invisible * Path` 车道，真实水/污/电宿主 `UtilityLane` 不出现（样例仅 4 条 `Combined Small Pipe`、46 条 `High-voltage Line`、3 条 `High-voltage Ground Cable`）。`Medium Road` 的 `NetData.m_RequiredLayers` 只显示 `Road`，**不能**用 `prefabs/info.network.layers` 判断道路是否自带水电。必须读 `UtilityLane`/`UtilityLaneData`/`UtilityLaneFlags`（Game.dll 元数据存在）＋建筑 `HasWaterNode/HasSewageNode/HasLowVoltageNode` 与 `ElectricityProducer/Consumer`、`WaterConsumer`、`WaterPumpingStation`、`SewageOutlet` 等组件建模（候选类型见 §2.1）。
4. **公共服务**：26 座 `Crematorium01`、6 座 `ParkMaintenanceDepot01`、16 座墓地、5 医院、13 诊所、3 焚烧厂、1 填埋、4 回收、32 学校、9 学院、9 大学、10 消防、8 警察；但 `/city/service-budgets` 的 `buildings` **全部 12 项都是 0**（明显不可信）。`Hearse Notification` 的 `target` 是市民（`CitizenFemale/Male`）不是设施，代表“5 具遗体未被接走”，无法区分总量不足/覆盖/堵车。6 座 ParkMaintenanceDepot01 确实让 `LowMaintenance` 30→0（V1 文档），但当前无覆盖评分/在岗上限/覆盖半径接口。
5. **交通**：实测全市 `flow 39%`、体积 131、839 条路参与均值；1,164 条有流量、723 条 <50%、303 条 <25%；瓶颈 19 个 owner / 20 条车道（区采样 12/13）；最差路段 2%、含 4 时段与 volume。`/city/vehicles` 有队列头（某 Medium Road 排队 353 辆）与死锁计数，但无 OD、无逐车道容量/车道级归因。
6. **交通需求里“只能选车型不能增减车辆”已过时**：`/transit/lines/policies?index=&version=` 已返回 **`Route Vehicle Count`** 滑杆（`min 0, max 200, default 100, step 10`，`active:false, adjustment:0`；全部可解析线路一致）。未验证其数值语义/是否只影响新增车辆；先只读展示，人工批准后再改。实测 `1路·西城环线 243403:1` 10 辆、载客 0、usage 0，随后在外部操作中被删除（列表 13→11），故其后续 404 是实体失效，不是端点坏。
7. **信号相位/时长**：当前桥 `/build/junction` 仅 `lights/nolights/stop/default`，没有相位/配时；游戏侧是否暴露可写参数未知 → 归 C，只能“模式切换 + 前后对照”。
8. **产业**：20 个特化区 `totalExtracted` **全部 0.0**；`resourceAmount==0` 的有 6 个（4 个 Ore Lot：644517/644518/644519/644520；2 个 Forestry Lot：667446/667450）；4 个 `renters==0`（644518/644519/667446/667450）；`/city/production` 同一存档窗口 `Timber production=4,874,844, consumption=483,401, balance=4,391,443, stored=637,099, maxProduction=4,874,844`。抽取器 `/entity/inspect` 的 renter `employees:0`（如 717693 `Industrial_ForestryExtractor`），而制造业 renter `employees:71`（714419 `Industrial_MetalSmelter`）。结论：`totalExtracted` 不可当实际产量；`employees` 只读 renter 的 `Game.Companies.Employee` buffer，对抽取器不是有效就业口径。新端点须从公司/工作提供者（`ExtractorCompanySystem`、`ExtractorFacilityAISystem`、`WorkProviderSystem`、`WorkProviderStatisticsSystem`）取数；取不到就返回 `null + coverage:false`，不许编造。
9. **货运**：`/transit/stops` 70 个：bus38/airplane20/train8/ship4。货站 162296:1（train, cargo, active）在 `CargoHarbor01 Railway Connection`；三个 train 外联 377383/377384/377385 均 active, cargo；机场旧货机站 1406610 v87、1406611 v93、train 站 1406612/1406613 v93 全 **inactive**。`CargoCountTrain=0`、`CargoCountAirplane=0`、`CargoCountShip=6,952,725`、`CargoCountTruck=45,916,427`。本地铁路采样显示港口内部轨（partOfBuilding）与主线在节点上相连，且主线与东外联 377385 的支线在节点 1191636/1191644 相交 → **物理图连续仍 PathfindFailed**，静态连通性不足以解释；权威预检需原生路径预览端点。
10. **可控实验**：桥只能开关（`/build/toggle` 已实测可逆）与 dryRun 道路/岸线/网格；没有事务、没有 toggle dryRun、没有快照 diff。P0 只做**只读影响预测**（`/city/toggle-impact`）与**回滚计划文本**；真实开关实验必须人工批准、先 `/game/save`、短时运行、可重载检查点，不放进自动循环。
11. **P0 推荐顺序**：① 只读 `diagnose` 红黄绿（仅现有 GET）+ `freight` 静态预检，零桥改动；② 桥只读层：`/city/diagnostics/snapshot` → `/city/service-diagnostics`(a) → `/city/utility-topology`(inventory→islands 实验旗标) → `/city/industry-diagnostics` → `/transit/routes/preflight` → `/city/toggle-impact`。每条有独立验收（§4）。
12. **绝不自动写**：诊断/体检/预检/影响预测永不发 `POST`（`freight` 的原生路径预览是 P0-B4、也是唯一例外，需显式调用、只 `ApplyMode.Clear` 且验证零新增线路）；建议生成只写报告与人工审批模板，不执行。

---

## 1. 采样口径、时间线与现有 GET 字段缺口

### 1.1 只读保证与波动证据

本次只用 `curl.exe` 发 GET。采样窗口约 `2026-12-21T23:18:50+08:00` 至 `23:29:24+08:00`；原始 JSON 放在临时目录 `%TEMP%\cs2_diag_t10\`（不随仓库提交），本文已内嵌所有用于结论的数值。

| 采样时刻 | `/ping` / `/state` | `/city/overview` | 说明 |
|---|---|---|---|
| T0 23:18:49 起 | `ok:true, mod:"CS2MCP", version:"0.9.0", gameMode:"Game", isLoading:false`；`paused:true, selectedSpeed:0, effectiveSpeed:0, frameIndex:11929262, gameDateTime:"2028-01-05 11:29", forcedPause:null` | `population:216723, money:3339344, averageHappiness:86, averageHealth:76, xp:532150` | 与 V1 文档 `<private-save>`（23:05:36 写出，11:29、216,723、3,339,344）吻合；随后约 23:24 外部流程推进 |
| T1 约 23:24–23:27 | `paused:true, selectedSpeed:0, frameIndex:11956572, gameDateTime:"2028-01-05 13:59"` | `population:220931, money:3826888, xp:537933` | 与 V1 文档 Round 4 最终快照（13:59、220,931、3,826,888）吻合；说明中间有外部推进/改动 |
| T2 23:29:24 | `paused:false, selectedSpeed:4.0, effectiveSpeed:3.02661848, frameIndex:11957716, gameDateTime:"2028-01-05 14:06"` | — | 外部在运行；本次所有调用仍为 GET |

同一窗口的外部变化（V1 日志佐证，不是本次作者所为）：公交线列表从 **13→11**（243403 `1路·西城环线` 与 243402 `Intercity Line 1` 被外部删除）；243408 `4路·西城线` 车辆数 3→5；`717717:1`（旧地下水井）在早期通知中 `Turned Off`，后来 `/entity/inspect`、`toggle/state` 都 404。**结论**：跨多个 GET 的“报告”不是原子快照；任何诊断端点都必须返回 `snapshot`，helper 必须做首尾稳定性核对，且不得拿缓存 `index:version` 直接写/复读。

### 1.2 现有 GET 返回字段与缺口（金额/数量/时间戳）

| 端点（本次均实测 200，另有注明除外） | 实测关键字段/数值（按采样时刻） | 缺口 |
|---|---|---|
| `/city/services` | `electricity{production:14800154,consumption:2631196,fulfilledConsumption:2631196,batteryCharge:5000000,batteryCapacity:5000000,import:0,export:5000000}`；`water{freshCapacity:2728033,freshConsumption:1004326,sewageCapacity:3304000,sewageConsumption:1004326,freshImport:0,freshExport:0,sewageExport:0}`；`garbage.accumulationRate:2665568` | 只有全市总量；无设施级、无孤岛/建筑归属、无网络/覆盖率；`note` 自认医疗/教育覆盖需查 statistics |
| `/city/budget` | `totalIncome:28157014, totalExpenses:-22956870, balance:5200144, moneyDelta:216672, ServiceUpkeep:22956870`；Import* 全 0、`LoanInterest:0`、`ExportElectricity:2500000` | `totalExpenses` 为负（与 note “positive costs”不一致，明细 expenses 为正）；无逐设施成本；无采样时间戳 |
| `/city/taxes` | Res 2 / Com 5 / Ind 4 / Office 2；allowed -10..30 | — |
| `/city/service-budgets` | 12 项：Police 130%/119%/920,335；Parks 150%/125%/1,286,475；Roads 150%/125%/606,538；Landscaping 150%/125%/127；Education 130%/119%/4,733,625；Electricity 100%/100%/1,865,950；Fire 130%/119%/304,720；Garbage 130%/119%/2,556,190；Health & Deathcare 130%/119%/6,127,300；Transportation 150%/125%/2,377,660；Water & Sewage 100%/100%/1,454,750；Communications 100%/100%/723,200。**`buildings` 全部 0** | `buildings` 字段当前失效/不可信；`estimatedUpkeep` 是预算推算不是实付；无逐楼效率/员工 |
| `/city/statistics` | 合法类型表见错误回包（Population…ServiceCount…CargoCount*）；样例 current：`CityServiceWorkers 330 / CityServiceMaxWorkers 330`；`ServiceCount` p2=160,p3=102,p5=15,p8=25,p9=70,p10=25,p11=9；`ServiceWorkers/ServiceMaxWorkers` p2=5795/5795,p3=1731/1731,p5=733/733,p8=945/946,p9=1574/1574,p10=647/647,p11=776/777；`DeathRate 1052`、`CollectedMail 103412`、`DeliveredMail 230073`、`CrimeRate 2`、`CargoCountTrain 0`、`CargoCountShip 6952725`、`CargoCountAirplane 0`、`CargoCountTruck 45916427`、`PassengerCountBus 3999`、`PassengerCountTrain 6811`、`EducationCount 37386`、`Unemployed 21985`；`Money current 3741872`、`Income 1101930`、`Expense 0` | `parameter` 为未标注的数字枚举（哪些 p 对应殡葬/医疗/教育/消防/警察/公园未知，0 与非零混杂）；`Expense 0` 与 budget 支出矛盾（口径不同）；`frames` 为统计采样帧（样例 11943936/11952128/11960320），与同时刻 `/state.frameIndex`（11956572）不一致，不能直接比较；无响应级 takenAt；多数系列是“当前速率/平滑值”不是累计 |
| `/city/notifications?limit=500` | `total:453`；`Leveling Building 344, No Inputs 67, Traffic Bottleneck Notification 16, Ground Pollution 5, Hearse Notification 5, Turned Off 4, Powerline Not Connected 3, No Vehicles 3, No Train Access 2, Dead End 2, Pipeline Not Connected 1, Selected 1` | 只有图标类型/位置/owner；`Hearse` target=Citizen、`Traffic Bottleneck` target=Car/Highway Drive Lane、`No Inputs` target=`IndustrialManufacturing01/02_L4_*`；无严重度（priority 仅 10/50/100/150 粗略）、无原因/容量/时间戳；Leveling/Selected 是噪声，需白名单 |
| `/city/buildings?query=` | 200 可查：Crematorium 26（Crematorium01）、Cemetery 16（Cemetery01:2,Cemetery02:12,RuinsOldCemetery01:2）、Hospital 5（Hospital01）、MedicalClinic 13、Landfill 1、Incineration 3、Recycling 4、School 32、College 9、University 9、FireHouse 10（01:8,02:2）、PoliceStation 8、ParkMaintenanceDepot 6；公用：PowerPlant 5（GasPowerPlant01:3+FuelStorage:1,NuclearPowerPlant01:1）、TransformerStation 2、EmergencyBatteryStation 1、GroundwaterPumpingStation 10、WaterPumpingStation 3、WastewaterTreatmentPlant 7；WindTurbine/CoalPower/Sewage 字面 0 | 只有 `entity,prefab,isSubBuilding,position`；无 capacity/员工/覆盖/启用；`query` 是 prefab 名子串，非语义类别，随主题/语言差异；无 offset 分页 |
| `/entity/inspect` | Crematorium01 446147:1 → `flags:["building"], employees:20`；ParkMaintenanceDepot01 665522:5 → `employees:12`；GasPowerPlant01 415215:1 → `employees:130`；IncinerationPlant01 94953:1 → `employees:60`；抽取器 717693:1（`IndustrialForestryHub03_L1`）→ `renterCount:1, renters:[{prefab:"Industrial_ForestryExtractor", citizens:0, employees:0}]`；813481:1（`IndustrialOreHub02_L1`）→ `renterCount:0`；717684:1（`IndustrialAgricultureHub03_L1`）→ `Industrial_CottonExtractor, employees:0`；制造业 714419:1（`IndustrialManufacturing01_L4_5x6`）→ `Industrial_MetalSmelter, employees:71` | 只有 rener 的 `Game.Companies.Employee` buffer 长度；无 max employees、无效率、无岗位；抽取器此口径为 0；无外观/覆盖；单实体 N+1 查询慢 |
| `/build/toggle/state`（GET） | 446147 inactive false/enabled true；665522 enabled true；415215 **inactive:true, enabled:false, optionMask:2**；94953 enabled true；717717 已 404 | 只回答该楼是否 Out of Service；不回答关掉/打开影响；只适用于带 Policy+Efficiency 的市政/服务建筑与升级（`Toggle.cs:107-118`） |
| `/city/traffic` | 全市 `cityTrafficFlowPercent:39, cityTrafficVolume:131, cityRoadsAveraged:839, roadsInArea:1182, roadsWithTraffic:1164, congestedRoads:{below50Percent:723,below25Percent:303}, bottlenecks:{count:19,lanes:20}, worstRoads[0]{road:824731, prefab:Medium Road, flowPercent:2, worstPeriodFlowPercent:1, flowByPeriod:[2,1,2,2], volume:55}`；区 x=500,z=-800,r=2000 → `roadsInArea:511, bottlenecks 12组/13道`；产业区 x=2600,z=-2000,r=2500 → `roadsInArea:338, bottlenecks 1/1` | 无 OD、无逐车道路段容量/lane id（bottleneck 只有 owner+lanes 数+平均位置）、无车道排队；`flowPercent` 由 4 时段平均；无响应时间戳；值随时间/外部运行波动（V1 记录 19–26 车道、39–40%） |
| `/city/vehicles` | 全市 `drivingVehicles:4279, stoppedVehicles:1610`；区域 r=1500 `vehicles:1640, byType{deliveryTruck:731, personalCar:767, postVan:58, …}, destinations{residential:631, industrial:477, serviceOrOtherBuilding:261, commercial:124, outsideCity:103, office:27}`, `stoppedWaitingFor{Continuing:785,Signal:22,Crossing:54,Temporary:9,None:11}`；`queueHeads` 15，样例 location `Medium Road 824870 @(275,-774)` 排队 353 辆；`deadlocks.count:0` | 仅路网行驶车辆目标分类计数，不是 OD 矩阵（无起终点配对/时段）；`destinations` 是当前车内目的地类别；重型/服务车去向有限 |
| `/transit/lines?limit=500` | T0 13 条（后续外部删为 11）：如 `243407 train 城际客运1 veh2 pax277 usage0.165 stops2 len16824`；`243403 bus 1路·西城环线 veh10 pax0 usage0.0 stops8 len11604.6`；`243405 ship cargo veh2 pax340000 usage0.68`；`1362285 ship cargo veh4 pax120000 usage0.03`；`243406/1362280/1374465 airplane pax 81/176/84 usage~1.0`；`243401/714093/243404/243408/243400 bus` | 统计来自 `TransportUIUtils.BuildTransportLine`；`passengersOnBoard` 对货船是货量不是人数；无逐车位置/上下客历史；游戏无逐线客流过历史（note 明说，只 city-wide `PassengerCount*` 序列）；实体会被外部删除/版本变化 |
| `/transit/lines/policies` & `/vehicles` | 可解析线路均返回 `Route Ticket Price`（active true, adj 8, 1–50）、**`Route Vehicle Count`**（active false adj 0，slider 0–200 default100 step10）、`Day Route`、`Night Route`、`Route Out of Service`；`/vehicles` 如 243408 bus selected `Bus01`，候选 Bus01/Bus02 capacity80；243405 cargo ship selected `ShipCargo02`，候选 `ShipPassenger01`(2800) | 查询时 243403 正被外部删除 → 404 属正常实体失效；滑杆语义（百分比？目标数？是否仅新车）未验证；模型选择注释说只影响新增车辆；无当前车龄/到站时间 |
| `/transit/stops?limit=500` | `totalMatches:70`；类型 bus38/airplane20/train8/ship4；详见 §2.5 | 返回 bus/airplane/train/ship 站点与 outsideConnection；含 `active:false` 及旧版本停靠点；无“是否在任一可用路径上”字段；无分页（上限 500 够用） |
| `/city/production` | 36 种资源；`Timber production 4874844, consumption 483401, balance 4391443, stored 637099, maxProduction 4874844, companies 328960, households0, panelFinalConsumers:["LevelUp"], importExport30648`；`Paper prod136078/cons106551`、`Furniture 127112/190532`、`Vehicles 908198/100550`、`Machinery 1111991/0`；`topDeficits: Ore -2664391, Grain -2426287, Wood -1698129, Stone -1259639, Oil -1137774, Livestock -920825, Vegetables -795523, Concrete -679048, Cotton -611294, …`；`topSurpluses: Timber +4391443, Machinery +1111991, Textiles +868339, Vehicles +807648, Beverages +609756, …` | 只到“资源品种”级，不到公司、不到特化区；`production` 是全市产出（含加工），不能分摊给某个区；`importExport` 符号是桥代码推断；值 32 次/游戏日更新；无时间戳；`topDeficits` 只前 10 |
| `/build/specialized-area/list` | `placeholders` 12 种；`existingAreas` 20；每项 `{entity,prefab,mapFeature,center,surfaceArea,resourceAmount,maxConcentration,totalExtracted,owner{index,version,prefab,position,extractorBuilding{index,version,prefab,renters},broken}}`。`totalExtracted` 全 0.0；`resourceAmount==0` 6 个；`renters==0` 4 个；`broken` 全 false | 没有真实开采量、当前员工、投入/产出/库存、公司缺料；`totalExtracted` 与 `/city/production` 的 Timber 产量矛盾 |
| `/prefabs/info?name=` | `Medium Road` type RoadPrefab, layers=`Road`, connects=`Road,TrainTrack,Pathway,TramTrack,Fence,PublicTransportRoad`, width24；`Combined Small Pipe` type PipelinePrefab layers=`WaterPipe,SewagePipe` width3.5；`High-voltage Line` type PowerLinePrefab layers=`PowerlineHigh` width30；`WaterPumpingStation01` cost25000 lot32×48 flags含 `RequireRoad,HasWaterNode`；`SewageOutlet01` cost25000 lot16×16 flags含 `HasSewageNode`；`Crematorium01` cost240000 lot64×80 flags含 RequireRoad/HasInsideRoom；`ParkMaintenanceDepot01` cost90000 lot56×80；`Cemetery01` 114000 128×200；`Hospital01` 1880000 184×80；`FireHouse01` 120000 40×40；`PoliceStation03` 220000 48×48；`IncinerationPlant01` 1000000 200×216 flags含 `HasLowVoltageNode`；`GasPowerPlant01` 650000 216×304 flags含 `HasLowVoltageNode` | 有成本/地块/flags/网络层，但**道路层的 `layers` 不含 WaterPipe/SewagePipe/PowerlineLow**（实际随路公用管线在 UtilityLane 里）；无岗位/容量/覆盖半径/产出 |

### 1.3 对所有新诊断端点的统一时间戳规则

- 每个响应顶层必须带 `schema` + `snapshot`：`cityName, frameIndex, frameIndexEnd, gameDateTime, paused, selectedSpeed, takenAt, bridgeVersion, stable, drift{framesElapsed,speedChanged}`。同一处理器在一个 UIUpdate 帧内完成则 `stable=true`；若桥检测到城市/帧在采集前后变化，要明确 `stable=false` 与 `warnings[]`。
- 禁止把多端点拼接结果标成“同一时刻”；helper 在报告层面读取 `/state` 首尾并标 `snapshotStable`、`crossEndpoint`。
- 所有数值带原字段名与单位；未知一律 `null` + `coverage` 标志，不得 0 代替“未采集”。

---

## 2. 六类需求逐条：证据 → 现有覆盖 → 建议端点 → 验收 → 限制

图中“A”=现有 API 直接聚合；“B”=需要新增只读桥端点；“C”=当前无法可靠实现，给替代指标/更安全实验。

### 2.1 公用事业拓扑：联网、孤岛、建筑归属、接线建议

**现象证据（live + 源码）**

- `/city/services`（T0）：电 production 14,800,154 / consumption 2,631,196 / export 5,000,000 / batteryCharge=batteryCapacity=5,000,000；水 freshCap 2,728,033 / freshUse 1,004,326（36.8%）；污 sewageCap 3,304,000 / sewageUse 1,004,326（30.4%）。总量健康，但同一时刻 `/city/notifications` 有 `Powerline Not Connected×3`：target `IncinerationPlant01 94953:1`（通知位置 (-1896,-82)，建筑实际位置 (-1896,-190)）、`GasPowerPlant01 415215:1`（通知位置 (-664,-2832)，建筑实际位置 (-816,-2920)）、`High-voltage Line 94878 @(80,-527)`；`Pipeline Not Connected×1`：`GroundwaterPumpingStation01 717717 @(-891,-25)`（后来被外部拆除）；`Turned Off×4`：`GasPowerPlant01 415215:1`、`GroundwaterPumpingStation01 717717:1/1251162:1`、`ContainerYard03 621484:7`。注意通知 `location` 是图标位置，与建筑 `position` 不一定相同。
- `/city/buildings?query=`：PowerPlant 5（GasPowerPlant01×3+燃料仓扩展×1,Nuclear×1）、TransformerStation01/02 各 1、EmergencyBatteryStation01 1、GroundwaterPumpingStation01 10、WaterPumpingStation01 3、WastewaterTreatmentPlant01 7；这些只是 prefab 名子串，不是权威类别，`WindTurbine` 字面 0 不能说明没有风电。
- `/prefabs/info`：`Medium Road` 的 `layers=Road`、`connects=Road,TrainTrack,Pathway,TramTrack,Fence,PublicTransportRoad`；`Combined Small Pipe` `layers=WaterPipe,SewagePipe` width3.5 elev -50..-10；`High-voltage Line` `layers=PowerlineHigh` width30；`WaterPumpingStation01` flags `RequireRoad,HasWaterNode`；`SewageOutlet01` `HasSewageNode`；`IncinerationPlant01`/`GasPowerPlant01` `HasLowVoltageNode`。
- `/city/road-graph?x=500&z=-800&radius=2000&limit=3000&nets=all`：`roadsMatched:4837, returned:3000`（**截断**）；返回中 `Invisible Pedestrian Path 806`、`Invisible Car Path - 1xOneway 609`、`Invisible Road Path - 1xTwoway 535`、`Invisible Car Path - 1xTwoway 304`、`Invisible Road Path - 2xTwoway 242`、`Invisible Road Path - 1xOneway 239`、`Invisible Car Path - 2xTwoway 183` 占绝大多数；真正公用载体仅 `High-voltage Line 46`、`Double Train Track 16`、`Combined Small Pipe 4`、`High-voltage Ground Cable 3`，未见道路内置水管/电缆。默认（非 all）同点仅 511 条道路、414 个路口。
- 源码：`RequestHandlers.CityData.cs:17-58` 只读 ElectricityStatisticsSystem/WaterStatisticsSystem 等总量；`RequestHandlers.Vehicles.cs:377-492` 的 RoadGraph 只对 `NetEdgeQuery`（`nets=all`）或 `TrafficRoadQuery` 列出边+节点，不读取 `UtilityLane`/建筑消费组件；`RequestHandlers.Placement.cs:69-99` 只把 `NetData.m_RequiredLayers/ConnectLayers` 字符串化，不能区分 road 内置公用管线。

**现有覆盖**

- **A（可直接聚合，仅够“库存 + 警情”）**：`/city/services` 容量/负载；`/city/notifications` 的 `Turned Off`/`Powerline Not Connected`/`Pipeline Not Connected`/`Electricity Notification`/`Water Notification`/`Sewage Notification`/`Dirty Water` 等计数；`/city/buildings?query=` 按 profile 别名查设施位置；逐个 `/entity/inspect` 得员工数；逐个 `/build/toggle/state` 得 enabled；`/city/road-graph?nets=all&query=High-voltage` / `query=Combined` 能列出部分**显式**高压线/独立管（按中点半径、会截断）；`/city/statistics?type=Service...` 只有未标注汇总。
- **B（必须新增只读桥端点）**：真正设施清单/类型/容量/启用状态；道路内嵌 UtilityLane 载体、显式管网/高压线、节点连通分量；建筑到载体/设施归属；按孤岛汇总供需与“假设关闭/开启设施 X 后剩余容量”；官方告警与模型的交叉核对。
- **C（不可靠/不可自动判定）**：真实潮流/水压/污水流向与污染羽流的逐时刻因果；关闭某厂后的连锁（如 V1 记录东南燃气厂关后 235 条停电通知、局部电网孤岛；关停抽到脏水的井；拆路会切断路下水电）；“建议关哪座厂”的无人值守决策。替代：先用只读模型算静态影响面（必须标 `confidence`），只给建议；任何开关/拆改须人工批准 + 存档 + 单变量短时运行验证。

**建议端点：`GET /city/utility-topology`（P0 只读）**

Query：`domain=all|electricity|water|sewage`（默认 all）；`mode=summary|full`（默认 summary；`full` 才做孤岛与建筑归属）；`x=&z=&radius=`（可选区域过滤，米；不给=全城）；`includeCarriers=false|true`（默认 summary false，full true）；`includeBuildings=false|true`；`limit=1..5000`（默认 2000，仅 carriers/buildings 截断并标 `truncated`）。

```json
{
  "schema": "cs2-diag/utility-topology-v1",
  "snapshot": {"schema":"cs2-diag/snapshot-v1","cityName":"<private-city>","frameIndex":11929262,"frameIndexEnd":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"selectedSpeed":0.0,"takenAt":"2026-12-21T23:18:50+08:00","bridgeVersion":"0.9.0","stable":true,"drift":{"framesElapsed":0,"speedChanged":false}},
  "domain": "all",
  "mode": "summary",
  "summary": {
    "electricity": {"production":14800154,"consumption":2631196,"fulfilledConsumption":2631196,"batteryCharge":5000000,"batteryCapacity":5000000,"import":0,"export":5000000,"reservePercent":33.3,"facilitiesKnown":true,"facilities":5},
    "water": {"freshCapacity":2728033,"freshConsumption":1004326,"freshLoadPercent":36.8,"sewageCapacity":3304000,"sewageConsumption":1004326,"sewageLoadPercent":30.4,"facilities":19},
    "garbage": {"accumulationRate":2665568}
  },
  "facilities": [
    {"entity":{"index":415215,"version":1},"prefab":"GasPowerPlant01","domain":"electricity","kind":"producer","position":{"x":-816.0,"y":210.19,"z":-2920.0},"enabled":false,"employees":130,"capacity":null,"output":null,"load":null,"source":"toggle-state+inspect","extra":{"notification":"Turned Off"}},
    {"entity":{"index":94953,"version":1},"prefab":"IncinerationPlant01","domain":"electricity","kind":"producer","position":{"x":-1896.0,"y":234.68,"z":-190.0},"enabled":true,"employees":60,"capacity":null,"output":null,"load":null,"source":"toggle-state+inspect","extra":{"notification":"Powerline Not Connected"}}
  ],
  "carriers": {
    "inventoryComplete": false,
    "roadsAsImplicitCarriers": true,
    "explicit": [
      {"entity":{"index":94878,"version":1},"prefab":"High-voltage Line","kind":"PowerlineHigh","from":{"x":0,"z":0},"to":{"x":0,"z":0},"partOfBuilding":false}
    ],
    "excluded": [{"reason":"invisible_path","count":2900}],
    "truncated": true
  },
  "islands": [
    {"id":"e-1","domain":"electricity","nodeCount":0,"edgeCount":0,"sources":[{"index":415215,"version":1,"enabled":false}],"sourceCapacity":null,"load":null,"loadPercent":null,"buildingsAssigned":0,"deficitEstimate":null,"confidence":"unverified-model","warnings":["sourceCapacity/load unavailable until native flow adapter is verified"]}
  ],
  "alerts": [{"type":"Powerline Not Connected","count":3,"targets":[{"entity":{"index":94953,"version":1},"prefab":"IncinerationPlant01"}]}],
  "coverage": {"aggregate":true,"facilityInventory":"partial","explicitCarriers":"partial","implicitCarrierModel":"not-implemented-in-summary","islandMembership":false,"nativeFlow":false,"limitations":["roads carry utilities through UtilityLane; NetData layers alone do not show pipes/low-voltage","no flow/pressure/voltage data"]},
  "warnings": []
}
```

数据来源/系统（`Game.dll` 元数据只读扫描已确认存在这些名字；实现前按现有桥的引用方式逐一编译核实）：

- 总量：`ElectricityStatisticsSystem`、`ElectricityTradeSystem`、`WaterStatisticsSystem`、`WaterTradeSystem`（现有 `RequestHandlers.CityData.cs` 用法）。
- 设施：Game.dll #Strings 已确认类型名 `ElectricityProducer`、`ElectricityConsumer`、`WaterConsumer`、`WaterPumpingStation`、`SewageOutlet`（元数据还可见对应 `__Game_Buildings_ElectricityConsumer_*`/`WaterConsumer` 等组件句柄）；`BuildingData.m_Flags` 的 `HasWaterNode`、`HasSewageNode`、`HasLowVoltageNode` 已由 `/prefabs/info` 实测输出。`TransformerStation01/02`、`EmergencyBatteryStation01` 是 `/city/buildings` 实测 prefab 名；其 ECS 组件类型以编译期核实为准，未确认前按 prefab flags/组件探测结果列入 `unrecognized` 补全。
- 载体：`NetEdgeQuery` + `PrefabRef` + `NetData.m_RequiredLayers/m_ConnectLayers` + `Game.Net.Curve` + `Edge.m_Start/m_End` + `ConnectedEdge`；道路内嵌公用管线用 `Game.Net.UtilityLane`/`UtilityLaneData`/`UtilityLaneFlags`（元数据确认）；高压/独立管用 `PowerLinePrefab/PowerLineData`（`PowerlineHigh`/`PowerlineLow`）和 `PipelinePrefab`（`WaterPipe`/`SewagePipe`）。
- 可选权威流量：`Game.Simulation.ElectricityFlowSystem`、`ElectricityFlowNode/Edge`、`WaterPipeFlowSystem`、`WaterPipeEdge`、`WaterPipeBuildingConnection`、`WaterPipePollutionSystem`（元数据确认；内部 job buffer 读取时序风险高，必须 `Complete()` 后只读，最初只做存在性/校准，不直接承诺）。
- 实现难度/风险：**中–高**。`summary`（设施+显式载体+告警+aggregate）约 0.5–1 人日，低风险；`full` 孤岛图与建筑归属约 2–4 人日，需要实验确定 `UtilityLane` 与建筑 `Has*Node`/frontage 的连接规则，先在一次性存档上以“假设关闭东厂”对照原生通知校准；未校准前 `confidence:"unverified-model"`，helper 不得据此给绿色结论或建议自动关闭。

**验收标准**

1. 只读：fake/live 请求记录零 POST；不调用 `BridgeToolSystem`、不改速度/弹窗/开关；与 `/city/services` 同一帧数值完全一致。
2. `summary` 设施数量/名称/位置/enabled/employees 与按 profile 别名查询的 `/city/buildings` + `/entity/inspect` + `/build/toggle/state` 一致；`alerts` 与 `/city/notifications.countsByType` 一致；未识别出的设施列在 `unrecognized[]` 而非静默丢弃。
3. `full`：每个应用作载体的边要么进 `carriers`、要么进 `excluded` 并带原因；每个建筑要么在唯一 island、要么在 `unassigned[]`，不得按最近设施猜测；各 island 负载之和与总量在标注误差内；查询 `index` 不存在/版本陈旧时返回 404 语义 JSON（不是 500）。
4. 假设某设施从 enabled→disabled：对应 island 的 `sourceCapacity` 减少该设施贡献（若该值可得），`deficitEstimate` 只作估算并标 `confidence`；`/city/toggle-impact` 必须复用本端点结果，不另起算法。
5. 实机只读验证：在<private-city> V1 当前存档跑一次 `mode=full`，用 30 s 内 `/state` 首尾确认 `stable`；结果与 3 条 Powerline Not Connected、1 条 Pipeline Not Connected、4 条 Turned Off（当时快照）对得上。

**限制**

- 图模型只能预测“有没有连通”，不能等价于游戏内的压力/流量/电压约束与建设/服务延迟；`production/consumption` 单位是游戏统计口径，不能当 MW/m³。
- 不读/不写存档、不碰内存；`ElectricityFlowSystem` 等内部数据若不能安全读取则明确 `nativeFlow:false`，用人工开关试验校准。
- 任何“建议关厂/改线”只输出到报告；写动作永不由诊断工具执行。

---

### 2.2 公共服务量化诊断：殡葬/医疗/垃圾/教育/消防/警察/公园维护

**现象证据**

- 殡葬：`/city/buildings?query=Crematorium&limit=500` → `totalMatches:26, returned:26`，全部 `Crematorium01`；另有 `Cemetery` 16（Cemetery01×2,Cemetery02×12,RuinsOldCemetery01×2）。`/city/notifications` 当时 `Hearse Notification:5`，5 个 target 分别是 `CitizenMale 1179254`, `CitizenFemale 441167/441281/257234/441109`，位置 `(798,-457),(789,7),(5148,260),(-912,-2696),(629,11)`；**不是设施**。`/entity/inspect?index=446147&version=1`（Crematorium01 @(1449,-1960)）返回 `employees:20`。V1 文档记载 Hearse 在加建后仍在 1–5（午间/13:59）波动，26 座左右仍不恒为 0。
- 公园维护：`/city/buildings?query=ParkMaintenanceDepot&limit=500` → 6 座（665522:5,1440816:9,1439591:1,578077:3,1441825:13,1326410:159），位置 `(1405,-748),(-1732,-1780),(3404,336),(3564,-874),(1804,-1552),(-2202,-654)`；`/entity/inspect?index=665522&version=5` → `employees:12`；当时 `/city/notifications` 无 `LowMaintenance`（V1 记录从 30 降至 0 并维持约 3 游戏小时），但无覆盖评分/服务半径/在岗上限。
- 其他：Hospital01×5、MedicalClinic×13、Landfill01×1、IncinerationPlant01×3、RecyclingCenter01×4、School 32（Elementary02×12、Elementary03×4、HighSchool03×15、RS_HighSchool01×1）、College 9、University 9、FireHouse 10、PoliceStation03×8。`/city/service-budgets` 的 12 项 `buildings` 全为 0；`Health & Deathcare` 130%/119%/6,127,300；`Garbage Management` 130%/119%/2,556,190；`Education & Research` 130%/119%/4,733,625；`Fire & Rescue` 130%/119%/304,720；`Police & Administration` 130%/119%/920,335；`Parks & Recreation` 150%/125%/1,286,475；`Water & Sewage` 100%/100%/1,454,750；`Electricity` 100%/100%/1,865,950。
- `/city/statistics`：`CityServiceWorkers=330=CityServiceMaxWorkers`；`ServiceCount/ServiceWorkers/ServiceMaxWorkers` 的 parameter 2/3/5/8/9/10/11 有值（见 §1.2），**参数标签未知**（p0/1/4/6/7/12–14 全 0），无法可靠得出“殡葬工人 X/上限 Y”。`DeathRate` current 1052、`CollectedMail` 103412、`DeliveredMail` 230073、`CrimeRate` 2、`EducationCount` 37386。
- 源码：`RequestHandlers.CityData.cs:17-161` 只读聚合统计；`RequestHandlers.Build.cs:461-513` 的 `/city/buildings` 只列 entity/prefab/position；`Perception.cs:461-489` 的 `employees` 只是 `Employee` buffer 长度；`Economy.cs:140-178` 的 `buildings` 来自 `CityServiceBudgetSystem.GetNumberOfServiceBuildings(entity)`，live 全 0（bug/口径失效）。`Game.dll` 元数据存在：`Game.Buildings.DeathcareFacility`、`DeathcareCapacity`、`m_HearseCapacity`、`Game.Simulation.DeathcareFacilityAISystem`、`HearseAISystem`、`Hospital`/`HospitalCapacity`/`HospitalAISystem`、`GarbageFacility`/`GarbageFacilityAISystem`/`GarbageProducerSystem`、`School`/`SchoolAISystem`/`FindSchoolSystem`、`FireStation`/`FireStationAISystem`、`PoliceStation`/`PoliceStationAISystem`、`ParkMaintenance`、`MaintenanceDepot`/`MaintenanceDepotAISystem`/`MaintenanceVehicleDispatchSystem`、`ServiceCoverage`/`ServiceCoverageSystem`、`Game.Buildings.ModifiedServiceCoverage`、`Game.Net.ServiceCoverage` buffer、`WorkProvider`/`WorkProviderStatisticsSystem`/`CityServiceWorkplaceInitializeSystem`、`BuildingEfficiencySystem`、`CityServiceEfficiencySystem`、`CityServiceBudgetSystem`。

**现有覆盖**

- **A（可立即做，部分覆盖）**：设施清单（按 profile 别名查询）、位置、启停状态（`/build/toggle/state`）、员工当前数（`/entity/inspect`，仅市政/有 Employee buffer 的建筑；抽取器例外见 §2.4）；服务告警计数（`Hearse Notification`、`LowMaintenance`、`No Healthcare`/`Sickness`/`Crime Scene`/`Garbage Notification` 等，需从 `countsByType` 动态匹配，live 无独立“Garbage”告警时不能当 0 覆盖）；预算/效率百分比；`/city/statistics` 无标签统计。
- **B（新增只读 `/city/service-diagnostics`）**：逐服务/逐楼的 `capacity, load, loadPercent, workers, maxWorkers, staffedPercent, efficiency, coverage(radius/grid/uncovered), unmet(count), unmetReasons[]`；修复 `service-budgets.buildings`；把 `ServiceCoverage` 原生覆盖层暴露为可查询网格/按楼覆盖分。
- **C（当前不能精确判定）**：某条 Hearse 告警到底因“全城灵车不足 / 该区域覆盖不到 / 灵车堵路 / 死亡峰值波动”；低维护 0 是否等于所有公园无未来风险；每类服务未满足原因的因果归因。替代：给 `capacity/staff/coverage/unmet` 四个可测轴 + 告警计数 + `confidence`；用单变量、有人值守短时运行验证；**不要**根据 5 条 Hearse 自动加建（V1 已证 26 座后仍 1–5 波动）。

**建议端点：`GET /city/service-diagnostics`（P0 基础 + P1 原生覆盖）**

Query：`service=all|deathcare|healthcare|garbage|education|fire|police|parks`（默认 all；别名映射到 `CityService` 枚举）；`includeBuildings=true|false`（默认 true）；`x=&z=&radius=` 可选区域（覆盖/楼列表过滤）；`limit=1..500` 默认 200；`offset=0`；`includeCoverage=true|false`（P0 默认 false，避免未验证数据；P1 开）。

```json
{
  "schema": "cs2-diag/service-diagnostics-v1",
  "snapshot": {"schema":"cs2-diag/snapshot-v1","cityName":"<private-city>","frameIndex":11929262,"frameIndexEnd":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"takenAt":"2026-12-21T23:19:00+08:00","bridgeVersion":"0.9.0","stable":true,"drift":{"framesElapsed":0,"speedChanged":false}},
  "services": {
    "deathcare": {
      "label": "Health & Deathcare",
      "internalServiceEnum": null,
      "metrics": {"capacity":null,"load":null,"loadPercent":null,"workers":330,"maxWorkers":330,"staffedPercent":100.0,"coverageScore":null,"coveredBuildings":null,"uncoveredBuildings":null,"unmet":{"hearseNotifications":5,"deathsRate":1052,"corpsesWaiting":null}},
      "buildings": [
        {"entity":{"index":446147,"version":1},"prefab":"Crematorium01","position":{"x":1449.0,"y":255.25,"z":-1960.0},"enabled":true,"inactive":false,"employees":20,"maxWorkers":null,"efficiencyPercent":null,"load":null,"capacity":null,"coverageScore":null,"hearsesOwned":null,"hearsesBusy":null,"flags":[]}
      ],
      "unmetReasons": [{"code":"hearse_calls_outstanding","count":5,"confidence":"observed-icon","evidence":["/city/notifications: Hearse Notification×5 targets are citizens, not facilities"]},{"code":"capacity|staff|coverage|traffic_delay","count":null,"confidence":"unknown"}],
      "coverageFlags": {"capacity":false,"staff":false,"coverage":false,"unmetReasons":false,"note":"P0 uses existing GET only; native capacity/coverage adapters pending P1"}
    },
    "parks": {
      "label": "Parks & Recreation",
      "metrics": {"workers":null,"maxWorkers":null,"unmet":{"lowMaintenance":0},"coverageScore":null},
      "buildings": [{"entity":{"index":665522,"version":5},"prefab":"ParkMaintenanceDepot01","position":{"x":1405.0,"y":251.12,"z":-748.0},"enabled":true,"inactive":false,"employees":12,"maxWorkers":null,"efficiencyPercent":null,"load":null,"capacity":null,"coverageScore":null,"flags":[]}],
      "unmetReasons": [],
      "coverageFlags": {"capacity":false,"staff":false,"coverage":false,"unmetReasons":false}
    }
  },
  "budgetCrossCheck": {"source":"/city/service-budgets","note":"live buildings field was 0 for all 12 services; not used","byService":[]},
  "warnings": ["service-budgets.buildings was 0 for every service at 2026-12-21T23:19 sample; endpoint ignores it"]
}
```

（以上数值中 `workers`、`deathsRate` 仅示意来源；请求参数/采样时刻需在实现时逐字段标注。 `serviceEnum` 以 Game.dll 实际枚举核实后替换，不能照抄占位。）

数据来源：P0 基础＝现有 GET 组合（`/city/buildings?query=` profile 别名、`/entity/inspect`、`/build/toggle/state`、`/city/notifications`、`/city/service-budgets`、`/city/statistics`、`/city/budget`）；P1 原生＝`Game.Buildings.{DeathcareFacility,Hospital,GarbageFacility,School,FireStation,PoliceStation,ParkMaintenance}` 与对应 AI/统计系统；`DeathcareCapacity`、`HospitalCapacity`、`GarbageCapacity`、`SchoolCapacity`（元数据含 `ElementarySchoolCapacity`/`HighSchoolCapacity`/`PoliceStationCapacity`/`m_HearseCapacity` 等，具体成员需 IL 核实）；员工上限/在岗从 `WorkProvider`/`WorkProviderSystem`/`WorkProviderStatisticsSystem` 与 `Game.Companies.Employee`；覆盖从 `ServiceCoverageSystem` + `Game.Net.ServiceCoverage` buffer / `ModifiedServiceCoverage`（注意：这是“建筑/区域覆盖分”还是“服务可达覆盖”，实现前用只读实验确认）；效率从 `BuildingEfficiencySystem`/`CityServiceEfficiencySystem`。

难度/风险：**中**。基础版 0.5–1 人日；原生容量/覆盖 2–4 人日，各服务组件差异大，需逐服务写映射并用当前存档对照告警；`ServiceCoverage` 若读取时序/语义不稳，就保持 `null` 只交付已核实字段。

**验收标准**

1. 各服务建筑清单数量与当前 `/city/buildings?query=` 精确匹配：deathcare Crematorium 26（是否把 Cemetery 归入 same service 需在响应中分别标 `kind:crematorium|cemetery`；不要混数）、parks ParkMaintenanceDepot 6、healthcare Hospital5+Clinic13 等；每栋 `enabled/employees` 与 `/build/toggle/state`、`/entity/inspect` 一致；失效实体不导致 500。
2. 告警映射：`Hearse Notification` 计入 deathcare.unmet.hearseNotifications，目标类型明确市民而非设施；`LowMaintenance` 计入 parks；`Garbage Notification` 计入 garbage；`Crime Scene`/`Crime` 计入 police；`Fire`/`Burning` 计入 fire；未识别到的通知类型列在 `unmappedIcons[]`，不丢。
3. `service-budgets.buildings` 不再被引用（或桥另修该字段并在响应中注明）；`coverageFlags` 对缺失字段必须为 false + 对应 metrics 为 null；整体 helper 对任何 `coverageFlags` 未全真的服务不得显示绿色。
4. P1 原生值：逐楼 `capacity/maxWorkers` 非空；全城同类之和与 `CityServiceWorkers/ServiceMaxWorkers` 对应的已映射 parameter 一致（先验证参数标签）；`ServiceCoverage` 覆盖分能区分至少一个“有设施但未覆盖”样例（用人工检查过的坐标）。
5. 实机只读：对 26 座 Crematorium 与 6 座 ParkMaintenanceDepot01 全量 inspect/toggle-state 采样（≤40 次 GET/类，可配上限），3 分钟内完成、零 POST。

**限制**

- 即使有容量/员工/覆盖，Hearse 仍无法区分“总量、覆盖、路堵、死亡波峰”；输出必须把四项分开并标 `confidence`；不因 5 条告警自动增建。
- 公园维护覆盖模型（维护车、公园等级/评分）与 `LowMaintenance` 图标可能滞后；`ParkMaintenance` 相关内部字段需实验核对。
- `/city/notifications` 无时间戳且会随外部运行变化；每次报告以 snapshot 为准。

---

### 2.3 交通工程：归因、车道、道路升级、公交车辆数、信号

**现象证据（live）**

- `/city/traffic?limit=25`（T0 附近）：`cityTrafficFlowPercent:39, cityTrafficVolume:131, cityRoadsAveraged:839, roadsInArea:1182, roadsWithTraffic:1164, congestedRoads.below50Percent:723, below25Percent:303, bottlenecks.count:19, lanes:20`；瓶颈样例：`Highway Oneway - 2 lanes` owner 1305262 flow3%、1188920 flow8%、1188832 lanes2 flow4%、1188981 flow4%、1188824 flow3%；`Medium Road` owner 824477 flow10%、824677 flow5%、824870 flow4%、824697 flow14%、824790 flow23%、461053 flow8%；`intersection` owner 806597 Large Road lanes1 flow27%、667720 Small Road flow28%、470743 Highway Oneway - 3 lanes flow4%、806718 Medium Road flow15%；`Highway Oneway - 1 lane` 1305241 flow11%。`worstRoads` 含 `flowByPeriod[4]`、`worstPeriodFlowPercent`、`volume`。区采样 x=500,z=-800,r=2000：roadsInArea511,bottlenecks12组/13道；产业区 x=2600,z=-2000,r=2500：roadsInArea338,bottlenecks1/1。
- `/city/vehicles?x=500&z=-800&radius=1500&limit=15`：全市 driving4279/stopped1610；区 `vehicles1640, stopped881`；`destinations{residential631,industrial477,serviceOrOtherBuilding261,commercial124,outsideCity103,office27}`；`stoppedWaitingFor{Continuing785,Signal22,Crossing54,Temporary9,None11}`；`queueHeads 15`，头车排队最多 353 辆（`location.kind:"road", entity 824870:1 Medium Road @(275,-774)`，`headWaitingFor:{Continuing:1}`）；`deadlocks.count:0`。这只是当前车内目的地分布，不是 OD。
- 公交：T0 `1路·西城环线 243403:1 bus, vehicles:10, passengersOnBoard:0, usage:0.0, stops:8, lengthMeters:11604.6`；`5路·高密大道线 243401:1 vehicles3 pax12 usage0.05`；`4路·西城线 243408:1 vehicles3 pax105 usage0.438`（后来外部改为5辆、pax40 usage0.1）；`3路·东城线 243400:1 vehicles1 pax59 usage0.738`；`6路·南城线 714093:1 vehicles3 pax55 usage0.229`；城际客运 243407 train veh2 pax62 usage0.037；客机3条各1架，usage 1.05/1.006/1.012；货船 Cargo Ship1 veh2 pax340000 usage0.68、Cargo Ship2 veh4 pax120000 usage0.03。T2 列表 11 条（243403、243402 已被外部删除）。
- 线路政策 live：243407 等全部返回 `Route Ticket Price`（active true, adjustment 8, slider 1–50, default8 step1）、**`Route Vehicle Count`（active false, adjustment0, slider min0 max200 defaultValue100 step10）**、Day/Night Route、Route Out of Service；`/transit/lines/vehicles?index=243408` visible selected Bus01，候选 Bus01/Bus02 各 capacity80；243405 cargo ship selected ShipCargo02，候选 ShipPassenger01(2800)，注释“selected 为空=每辆新车随机选；只影响新车”。
- 信号：`RequestHandlers.Junctions.cs` 的 `/build/junction` 只接 `mode=lights|nolights|stop|default`；V1 日志记录对 `node654871 @(-432,101)` 设 lights 后该路口自身不再标瓶颈但全城 flow 仍40%、bottleneck 车道43→44、below25%车道295→304，已用 nolights 回滚。
- 源码：`RequestHandlers.Traffic.cs:128-284` 计算全市/区流量、瓶颈（`Bottleneck` 组件按 owner 分组，只有条数和平均位置）、最差路；`RequestHandlers.Vehicles.cs:110-375` 车辆队列/死锁/目标分类；`RequestHandlers.Transit.cs:429-536` 线路数据来自 `TransportUIUtils.BuildTransportLine`，`:647-746`（车辆数/政策/概要）见 `/transit/lines/policies`、`LinePolicies.cs:43-109`、`LineVehicles.cs:37-112`；`Junctions.cs:20-52` 无相位参数。Game.dll 元数据：`TrafficBottleneckSystem`、`Bottleneck`、`TrafficFlowSystem`、`Game.Net.LaneFlow`、`PathInformation/PathElement/PathOwner/PathTargets`、`CitizenTravelPurposeSystem`、`TripNeeded`、`TravelPurpose`、`RouteVehicle`/`GetRouteVehiclesCount`、`VehicleCountSection`/`VehicleCountData`/`CalculateVehicleCount`、`RouteModifier`、`PublicTransportVehicleData.m_PassengerCapacity`。

**现有覆盖**

- **A**：`/city/traffic`（流量、4 时段、最差路、瓶颈 owner/lanes/平均位置/flow）、`/city/vehicles`（排队头、等待原因、死锁、目的类别）、`/city/road-graph`（路段/路口/流量/volume；可 `query=Highway` 等）；公交：`/transit/lines`（vehicles、pax、usage、length、stops、includeStops 等待人数）、`/transit/lines/policies`（**可读 `Route Vehicle Count` 和 Ticket Price**）、`/transit/lines/vehicles`（车型候选/载客量）。`Route Vehicle Count` 说明“只能选车型”不成立；但不要自动改，也不要在未验证语义前给出精确目标车数。
- **B（建议新增只读 `/city/traffic-diagnostics`）**：逐瓶颈 `owner` 下**车道级**记录（lane entity/version、prefab、lane 类型、位置、是否 Bottleneck/DeadEnd、关联路径信息可得时给出方向/下游阻塞、队列长度）；路段的 `laneCount/capacity/volume/flow/vcRatio`（容量公式可复用 `NetUtils`/Prefab `NetGeometryData`/`CarLaneData`，需核实）；把 bottleneck 与 `/city/vehicles.queueHeads` 按 owner 关联；线路级 `vehicleCountPolicy{active,adjustment,slider,min,max,default}` 与当前 vehicles/pax/usage 并排。OD 矩阵**不是简单 B**：可能需采样/汇聚车辆当前 `PathOwner`/`Target` 与 `CitizenTravelPurpose`/`TripNeeded`，部分数据只存在于内部 job buffer，归 C/实验性。
- **C**：真实 OD 矩阵与分时段客货流、逐车道归因（哪条转向/排队导致瓶颈）、精确道路升级/扩容效果预测、信号相位/配时（当前桥+未知游戏 UI API）；以及“一条 10 车 0 客线路是否可直接减车到 N”的确定结论。替代：A+B 的瓶颈 owner/车道/方向统计 + `Road` 流量时段 + 车辆队列；升级候选只作“瓶颈走廊列表”，前后评估必须单变量/存档/有人值守；信号只做模式切换前后对照；公交减车先只读展示 `Route Vehicle Count` 滑杆并用 `--apply` 人工批准后做一次改变，再跑短时对比。

**建议端点：`GET /city/traffic-diagnostics`（P1；P0 先用现有 A）**

Query：`x=&z=&radius=` 可选；`limit=1..200` 默认 50；`includeLanes=true|false`（默认 true）；`includeTransit=false|true`（默认 true）；`includeOD=false`（默认 false，实验性且可返回 `available:false`）。

```json
{
  "schema": "cs2-diag/traffic-v1",
  "snapshot": {"schema":"cs2-diag/snapshot-v1","frameIndex":11929262,"frameIndexEnd":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"takenAt":"2026-12-21T23:20:00+08:00","bridgeVersion":"0.9.0","stable":true,"drift":{"framesElapsed":0,"speedChanged":false}},
  "city": {"flowPercent":39,"volume":131,"roadsAveraged":839,"congested":{"below50Percent":723,"below25Percent":303}},
  "area": {"x":500.0,"z":-800.0,"radius":2000.0},
  "bottlenecks": [
    {"owner":{"index":1188832,"version":1},"kind":"road","prefab":"Highway Oneway - 2 lanes","position":{"x":-535.7,"z":-719.0},"flowPercent":4.0,"severity":"red","lanes":[
      {"lane":{"index":0,"version":0},"kind":"car|highway","prefab":"Highway Drive Lane 4","position":{"x":-535.7,"y":250.6,"z":-719.0},"hasBottleneck":true,"deadEnd":false,"queueVehicles":null,"blockedReason":"none|merging|signal|downstream_full|unknown"}
    ]}
  ],
  "worstRoads": [{"road":{"index":824731,"version":1},"prefab":"Medium Road","start":{"x":211.15,"z":-914.89},"end":{"x":215.50,"z":-771.77},"length":143.19,"flowPercent":2.0,"worstPeriodFlowPercent":1.0,"flowByPeriod":[2,1,2,2],"volume":55,"lanes":null,"vcRatio":null}],
  "queueHeads": [{"location":{"kind":"road","entity":{"index":824870,"version":1},"prefab":"Medium Road","position":{"x":275.0,"z":-774.0}},"vehiclesQueued":353,"headVehicles":1,"headWaitingFor":{"Continuing":1}}],
  "transit": {
    "lines": [{"entity":{"index":243403,"version":1},"name":"1路·西城环线","type":"bus","vehicles":10,"passengersOnBoard":0,"usage":0.0,"lengthMeters":11604.6,"stops":8,"vehicleCountPolicy":{"name":"Route Vehicle Count","active":false,"adjustment":0.0,"slider":{"min":0.0,"max":200.0,"defaultValue":100.0,"step":10.0}}}],
    "note": "policy semantics (percent/target, existing vs new vehicles) unverified; read-only"
  },
  "od": {"available":false,"reason":"not implemented; current /city/vehicles only gives destination category of vehicles in area", "rows":[]},
  "coverage": {"laneAttribution":"experimental","od":false,"signalPhases":false,"limitations":["game internal path buffers may not be safe to read"]},
  "warnings": []
}
```

数据来源/难度：`TrafficBottleneckSystem`/`Bottleneck`（已有用法）、`Game.Net.Curve`、`Curve` owner、`SubLane`/lane `PrefabRef`/`LaneObject`、`NetGeometryData`（车道宽度/数量）、`Road` 流量字段、`Game.Net.LaneFlow`（元数据有，语义待核实）、`TrafficFlowSystem`。**中–高**：瓶颈 owner→子车道需验证关系；OD 为研究项，不在 P1 硬承诺。公交车辆数不需要新端点（读 policies 已够）；若要批量写需人工流程。

**验收标准**

1. P1 端点仅 GET；`city.flowPercent/volume/roadsAveraged/congested` 与同帧 `/city/traffic` 完全一致；`worstRoads` 保留原字段；瓶颈 owner 与 `/city/traffic.bottlenecks.items` 可对齐（数量/位置/flow）。
2. 每条 `lanes[]` 若不可得标 `null` 并在 `coverage.laneAttribution:"unavailable"`；不得用 owner 的平均位置伪造车道位置；若可得，至少对一个 `Highway Oneway - 2 lanes` 和一个 `Medium Road` 输出 lane 实体/类型且与 `Bottleneck` 组件计数一致。
3. `transit.lines[].vehicleCountPolicy` 与 `/transit/lines/policies` 当前值一致；线路 243403 若已删则不在返回或标 missing；不返回陈旧缓存。
4. P0 helper 只读部分：`diagnose` 输出 flow/bottleneck/最差路/公交低效候选（如 `vehicles>=5 && usage<0.02` 只标 yellow 建议人工查看），不计算/声称 OD；实机零 POST。

**限制**

- 交通指标每 8192 帧（每日 32 次）更新，且受时段/外部运行影响；39% 是当时快照，不是稳定结论。
- 道路升级/信号/减车的效果必须前后对照；不得把“建议”直接交给自动写循环。`Route Vehicle Count` 的 adjustment 语义未验证（滑杆 active=false adjustment=0/default100 可能为相对默认比例），未验证前不输出具体目标车数。

---

### 2.4 产业：特化区真实开采量、员工、投入/产出/库存、缺料真因

**现象证据（live）**

- `/build/specialized-area/list`：`existingAreas` 20。逐项核对：**`totalExtracted` 20 个全部为 0.0**。`resourceAmount==0 && maxConcentration==0`：
  - 644518 `Ore Lot` `Ore Area Placeholder - Coal` @(2344,-2204)，owner 723149 @(2344,-2156)，extractor `IndustrialOreHub02_L1` 813481:1，`renters:0`；
  - 644519 `Ore Lot` `Ore Area Placeholder - Coal` @(2604,-2204)，owner 723143 @(2604,-2156)，extractor `IndustrialOreHub01_L1` 813480:1，`renters:0`；
  - 644520 `Ore Lot` `Ore Area Placeholder - Stone` @(2604,-1996)，owner 723146 @(2604,-2044)，extractor `IndustrialOreHub01_L1` 717695:1，`renters:1`；
  - 644517 `Ore Lot` `Ore Area Placeholder - Stone` @(2464,-2204)，owner 723134 @(2464,-2156)，extractor `IndustrialOreHub03_L1` 717687:1，`renters:1`；
  - 667446 `Forestry Lot` `Forest` @(3804,-1176)，owner 723132 @(3804,-1152)，extractor `IndustrialForestryHub02_L1` 813479:1，`renters:0`；
  - 667450 `Forestry Lot` `Forest` @(2204,-2156)，owner 723138 @(2204,-2132)，extractor `IndustrialForestryHub03_L1` 813482:1，`renters:0`。
  其余 14 区 `resourceAmount>0`（例：667451 Forestry @(2164,-2156) resourceAmount 2400, maxConcentration1.0, renters1；667226 Agriculture @(1664.2,-1828) 2449,1.0；644515 Ore @(3404,-2796) 348,0.172）仍 `totalExtracted 0`。`broken` 全 false。
- `/entity/inspect` 对照：抽取器 717693:1 `IndustrialForestryHub03_L1` @(2164,-2132) → `renterCount:1, renters:[{"prefab":"Industrial_ForestryExtractor","citizens":0,"employees":0}]`；717684:1 `IndustrialAgricultureHub03_L1` → `Industrial_CottonExtractor, employees:0`；717695:1 `IndustrialOreHub01_L1` → `Industrial_StoneQuarry, employees:0`；无租户 813481:1 → `renters:[]`。制造业 714419:1 `IndustrialManufacturing01_L4_5x6` → `Industrial_MetalSmelter, employees:71`。
- `/city/production`：36 资源；`Timber` 实际 `production:4874844, consumption:483401, balance:4391443, stored:637099, maxProduction:4874844, companies:328960, households:0, panelFinalConsumers:["LevelUp"], importExport:30648`（V1 任务描述的历史 3.1M→4.46M 与此刻 4.87M 均说明它在真实变化；总量存在且接近 max）；同时 `Wood production:0 consumption:1698129 (companies only)`、`Grain 0/2426287`、`Oil 0/1137774`、`Ore 0/2664391`、`Coal 0/374434`、`Stone 0/1259639`、`Livestock 0/920825`、`Cotton 0/611294`、`Vegetables 0/795523`、`Fish 0/517756` 全部 deficit；`No Inputs` 67 个图标目标全是 `IndustrialManufacturing01/02_L3/L4_*`；`topDeficits` 10 项与 `topSurpluses` 10 项见 §1.2。注意 `Timber` 是 surplus 但 `Wood` deficit，说明原料/加工链不同，不能把 Timber 剩余当作“没有缺料”。
- 源码：`RequestHandlers.SpecializedArea.cs:211-275` 直接读 `Game.Areas.Extractor.m_ResourceAmount/m_MaxConcentration/m_TotalExtracted`，`owner.extractorBuilding.renters` 取 `Game.Buildings.Renter` buffer 长度（`RequestHandlers.SpecializedArea.cs:238-250`）；`RequestHandlers.Production.cs:72-233` 来自 `CityProductionStatisticSystem` 的全市 `consumptionProductions/usages/storedResources`，非分区分公司；`Perception.cs:461-489` 的 inspect 只统计 renter 的 `Employee` buffer；`Build.cs:461-513` building 列表无公司信息。Game.dll 元数据候选：`Game.Simulation.ExtractorCompanySystem`、`Game.Companies.ExtractorCompany`、`ExtractorCompanyData`、`Game.Buildings.ExtractorFacility`/`ExtractorFacilityAISystem`、`WorkProvider`/`WorkProviderStatisticsSystem`、`ProcessingCompanySystem`、`StorageCompanySystem`、`TradeSystem`、`CityProductionStatisticSystem.CityResourceUsage`、`m_TotalExtracted`、`totalExtractedResources`（后两者说明该字段存在，但 live 全 0 证明它不能当实际产出）。

**现有覆盖**

- **A**：`/city/production` 全市真实产出/消耗/库存/最大产能/进出口/收支结构（可靠但只有品种级）；`/build/specialized-area/list` 可识别零资源区、缺租户区、地块/地块面积/浓度；`/city/buildings?query=IndustrialManufacturing` 可数制造业楼（456 栋）与位置；`/entity/inspect` 对制造业公司有员工数，对抽取器此口径不可靠；`/city/notifications` `No Inputs` 可按目标 prefab 统计（67 个全为制造业）。
- **B（新增只读 `/city/industry-diagnostics`）**：逐特化区实际开采量（来自 ExtractorCompany/Facility 账本或每公司产出，若可得）、逐抽取公司 `employees/maxEmployees/output/input/store`、逐制造公司 `inputsMissing[]/storage/output/input/员工`、`zeroResourceAreas`/`idleExtractors` 标记、以及“缺料真因”的可测分类（本地无产出 vs 无仓储/无货运 vs 无工人 vs 无需求）。
- **C**：不能用全市 Timber 产量反推某区产量；不能仅凭 `NoInputs` 图标就断言是“缺货运”还是“无工人/无投入/无仓储”；不能保证游戏内部暴露逐公司输入库存。替代：P0 输出“全市真实产量/缺口 + 零资源区清单 + 租户/员工异常”；公司将 `actualExtraction:null` 保持未知；建议先做零风险清理/复核清单（零资源区、renters=0、NoInputs 集中行业），任何拆迁/新建须人工批准；P1 若能读公司账本就补全，否则明确限制。

**建议端点：`GET /city/industry-diagnostics`（P0 只读）**

Query：`scope=areas|companies|all` 默认 all；`area=index:version` 可选单区；`resource=Timber` 可选；`includeCompanies=true|false` 默认 true；`limit=1..500` 默认 200；`offset=0`。

```json
{
  "schema": "cs2-diag/industry-v1",
  "snapshot": {"schema":"cs2-diag/snapshot-v1","frameIndex":11929262,"frameIndexEnd":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"takenAt":"2026-12-21T23:19:10+08:00","bridgeVersion":"0.9.0","stable":true,"drift":{"framesElapsed":0,"speedChanged":false}},
  "cityResources": [
    {"resource":"Timber","unit":"weight","tradable":true,"production":4874844,"consumption":483401,"balance":4391443,"status":"surplus","stored":637099,"maxProduction":4874844,"households":0,"companies":328960,"breakdown":{"companyInputs":328960,"industrial":0,"commercial":0,"retail":0,"office":0,"serviceUpkeep":0,"heating":0,"buildingLevelUp":154441},"panelFinalConsumers":["LevelUp"],"importExport":30648}
  ],
  "topDeficits": [{"resource":"Ore","balance":-2664391},{"resource":"Grain","balance":-2426287}],
  "areas": [
    {"entity":{"index":667451,"version":1},"prefab":"Forestry Lot","mapFeature":"Forest","center":{"x":2164.0,"z":-2156.0},"surfaceArea":512,"resourceAmount":2400,"maxConcentration":1.0,"reportedTotalExtracted":0.0,"reportedReliable":false,"actualExtraction":null,"extractorCompany":null,"owner":{"index":723145,"version":1,"prefab":"Forestry Area Placeholder","position":{"x":2164,"z":-2132},"broken":false},"extractorBuilding":{"index":717693,"version":1,"prefab":"IndustrialForestryHub03_L1","renters":1,"enabled":null,"workProvider":{"workers":null,"maxWorkers":null,"employees":null},"outputStored":null,"inputs":null},"flags":["reported_total_extracted_zero","actual_extraction_unavailable"]},
    {"entity":{"index":644518,"version":1},"prefab":"Ore Lot","mapFeature":"Ore","center":{"x":2344.0,"z":-2204.0},"surfaceArea":768,"resourceAmount":0,"maxConcentration":0,"reportedTotalExtracted":0,"reportedReliable":false,"actualExtraction":null,"extractorBuilding":{"index":813481,"version":1,"prefab":"IndustrialOreHub02_L1","renters":0,"workProvider":null},"flags":["zero_resource","no_renter"]}
  ],
  "companies": [
    {"entity":{"index":717693,"version":1},"prefab":"IndustrialForestryHub03_L1","companyPrefab":"Industrial_ForestryExtractor","kind":"extractor","employees":0,"employeesSource":"/entity/inspect-renter-buffer","actualEmployees":null,"maxWorkers":null,"inputs":null,"outputStored":null,"shortages":null},
    {"entity":{"index":714419,"version":1},"prefab":"IndustrialManufacturing01_L4_5x6","companyPrefab":"Industrial_MetalSmelter","kind":"manufacturer","employees":71,"employeesSource":"/entity/inspect-renter-buffer","maxWorkers":null,"inputs":null,"outputStored":null,"shortages":null,"notifications":["No Inputs"]}
  ],
  "summary": {"areas":20,"zeroResourceAreas":6,"noRenterAreas":4,"areasWithReportedExtractionZero":20,"noInputsIcons":67,"manufacturingBuildings":456},
  "coverage": {"cityProduction":true,"areaResourceStock":true,"reportedTotalExtracted":"unreliable","actualExtraction":false,"companyLedger":false,"limitations":["Extractor.m_TotalExtracted read 0 for all 20 areas while /city/production Timber=4.87M","extractor renter Employee buffer reads 0; WorkProvider path not yet implemented"]},
  "warnings": ["reportedTotalExtracted is not actual extraction"]
}
```

数据来源/难度：全市＝现有 `Production` 算法；区域基础＝现有 `Extractor` 数据；公司/员工/实际产量＝`ExtractorCompanySystem`/`ExtractorFacility`/`WorkProviderSystem`/`WorkProviderStatisticsSystem`/`Employee`（元数据确认）；逐公司投入/库存/产出＝`ProcessingCompanySystem`、`StorageCompanySystem`、`IndustrialCompany`、`Game.Companies` 相关 buffer（探索性）。**P0 基础 0.5 人日；真实公司账本中–高、2–4 人日**。若某字段在游戏内无公共读取路径，保持 `null` 并写 `coverage:false`，禁止用全市值按区数均摊。

**验收标准**

1. 只读零 POST；`cityResources` 与 `/city/production` 同一帧逐品种完全一致（含 balance/stored/maxProduction/companies/panelFinalConsumers）；`summary.areas=20`、`zeroResourceAreas=6` 与 `/build/specialized-area/list` 一致；零资源区列名/坐标精确。
2. `reportedTotalExtracted` 原样保留，同时当 `reportedTotalExtracted==0 且 cityResources 中对应品种 production>0` 时必标 `reportedReliable:false`（live 必触发）；`actualExtraction` 只能来自公司/设施账本，取不到就是 `null`。
3. `companies[].employees` 至少与 `/entity/inspect.renters[].employees` 一致（抽取器 0/制造业 71），并明确 `employeesSource`；若 P1 `actualEmployees/maxWorkers` 可用则标来源，并解释与旧口径差异。
4. 失效 area/building 版本返回 404 风格错误而不是 500；列表分页字段 `limit/offset/total/truncated` 齐全。
5. 实机只读：以 14 个非零资源区和 6 个零资源区为固定样本，验证无 `broken:true`；`No Inputs` 67 个全部映射到制造业 prefab 集合。

**限制**

- 实际产量、员工与库存若游戏不暴露可靠接口，本端点仍只能给“全市真实 + 区域/租户异常”。`No Inputs` 归因（缺料 vs 缺工人 vs 缺仓储/货运）在 P0 只能是假设标签，不自动拆建。
- 不要用 `totalExtracted` 作为任何经济/规划模型的输入；把它当“未实现/失效字段”。
- `/city/production` 值为平滑率且随运行更新；需同一 snapshot 对比。

---

### 2.5 货运预检：港口货站/外联/旧航站楼/路线失败原因

**现象证据（live + 源码 + V1 记录）**

- `/transit/stops?limit=500` 共 70：bus 38、airplane 20、train 8、ship 4。货站（cargo=true）：
  - `162296:1 train Integrated Cargo Train Stop @(-1510,-2663)`，`name:综合货运火车站`，`active:true`，`lines:[]`，`outsideConnection:false`，`station:{index:445567,version:1,prefab:"CargoHarbor01 Railway Connection"}`；
  - `1406612:93`、`1406613:93` train Integrated Cargo Train Stop @(-3,-2544)/(−23,−2544)，`active:false`，`station:{index:723217,version:169,prefab:"Airport01 Cargo Terminal"}`；
  - `1406610:87`、`1406611:93` airplane Integrated Cargo Airplane Stop @(23,-2757)/(22,-2692)，`active:false`，station 同上；
  - `255427:1`、`255428:1` ship Integrated Cargo Ship Stop @(-1478,-2900)/(-1615,-2811)，active true，station `CargoHarbor01` 667102:1；255427 已在 Cargo Ship1/2，255428 `lines:[]`。
- 三类 train outside connection：`377383:1 湖山 @(-7002,7170)`、`377384:1 柯比 @(-7172,-5518)`、`377385:1 兰索姆山谷 @(7170,-1344)`；全 `passenger:true, cargo:true, outsideConnection:true, active:true`；仅 377385 被客运 `城际客运1 243407` 使用，`377383/377384 lines:[]`。`No Train Access×2` 指向 `Airport01 232754:93 @(-15,-2218)`。
- 现运营：`/transit/lines` 中 `Cargo Ship 1`/`Cargo Ship 2` 为 `isCargo:true` 且在用（T0 2/4 船，usage 0.68/0.03；后来 2/4 船 pax340000/120000，usage0.68/0.03，波动）；无 cargo train 线路。`/city/statistics`：`CargoCountTrain=0, CargoCountAirplane=0, CargoCountShip=6,952,725, CargoCountTruck=45,916,427`。V1 日志：港口到外联仍 `PathfindFailed`；旧航站楼站过期。
- 轨道采样（`/city/road-graph?...&nets=all&query=Train`）：
  - 港口 r=1200（`x=-1510,z=-2663, nets=all, radius=1200`）：总 `roadsMatched=1237/returned=1237`，其中铁路边（prefab 名含 `Train Track`）23 条，`partOfBuilding:true` 4 条、false 19 条；内部边 `377379 (832899→832901)`、`377380 (832901→832900)` 等，经 `756936` 等节点继续到主线；港湾货站 162296 位于内部轨节点 832899–832901–832900 区间；
  - 港口 r=2000：rail 81 edges（47 Twoway+34 Double），本地三块组件（50/22/9），但注意按**线段中点**半径过滤会切断跨界连接，不能据本地分组判“孤岛”；
  - 机场 r=2000（x=-15,z=-2544）：rail 86 edges 一个组件，含港口内部轨 832899 及主线到 x≈2002；x=3600,z=-1400 r=2000：rail 19 edges，主组件 17 条 bbox x1719..5506 包含东外联节点 1191651；机场组件与 x=3600 组件**共享节点 1191636、1191644**；东外联组件（x=7170）节点集 743250/1191586/…/1191651 包含 1191651。→ 采样可证“港口内部轨—主线—东外联 377385”在物理图上连成同一分量（证据：节点交集/共享节点）。因此 V1 的 `PathfindFailed` 不能仅归因“轨网断开”；需要看方向/道岔/路径约束。
- 源码：`RequestHandlers.Routes.cs:32-139` `create route` 先校验 type/cargo/stops、至少 2 个不同 stop、间距 ≥ `RouteData.m_SnapDistance*0.5`、然后 `BridgeTransitToolSystem.TryQueueLine`；`BridgeTransitToolSystem.cs:281-321` 等路径最多 6.5 s，ready 后不通过 `GetAllowApply` 则 `DescribeLineFailure`；`:552-604` `TryGetReadyTempRoute` 查 `RouteWaypoint/RouteSegment/PathTargets/PathInformation.m_Distance/PathElement`；`:606-630` 逐段 `PathInformation.m_Distance < 0` → `no <typeName> path from stop #i to stop #j`，再拼 `CollectTempErrors()`（`:636-661`）的 `ToolErrorData.m_Error`；`:628` 返回 `409 line blocked by game validation: <detail>`。`RequestHandlers.Transit.cs:198-267` `ListTransitStops` 只支持 `type`/`limit`/`x,z,radius`/`prefabs` 过滤，`:269-330` `DescribeTransitStop` 用 `Game.Common.Owner.m_Owner` 得 `station{index,version,prefab}`、用 `Attached.m_Parent` 得路边站所属 `road`、用 `TransportStop.m_Flags & StopFlags.Active` 得 `active`、`ConnectedRoute`/`Owner` 得 `lines[]`；`Routes.cs:190-208` cargo stop 校验要求 `TransportStop` + `ConnectedRoute` + `PrefabRef` + `Transform`、无 Temp/Deleted、prefab `TransportStopData.m_TransportType==type && m_CargoTransport`；`Routes.cs:210-234` 允许传包含 stop 的建筑。Game.dll 元数据有 `CargoTransportStation`、`CargoTransport`、`CargoTransportStationData`、`TradeSystem`、`PathInformation` 等，未找到字面 `PathfindFailed`（V1 记录是之前调用返回文本；实际以 `DescribeLineFailure` 返回为准）。

**现有覆盖**

- **A（P0 静态预检 helper 可立即做）**：读 `/transit/stops?limit=500`（过滤 cargo/type/active/outsideConnection/station）、`/transit/lines?limit=200`（已有货运线/车型/实际运量）、`/city/statistics?type=CargoCount*`、`/city/notifications`（No Train Access）、`/city/road-graph?nets=all&query=Train` 分片采样轨网组件提示；逐 stop 查 active/版本/类型/`station` 是否存在；`/transit/stops` 是唯一有 `active` 的站点列表，`/entity/inspect` 对站台能否补充待验证。P0 可明确回答“旧机场货站 inactive/v87 过期；港口站与三外联在列表且 active；东外联物理图有连通提示；无 train cargo 线、Train 货运统计为 0；真正的可通行性未知”。
- **B（新增预览端点，权威预检）**：`POST /transit/routes/preflight`（同 create 参数，**不 Apply**）运行游戏路径搜索/工具校验，返回逐段 `PathInformation.m_Distance`、逐段错误与 `ToolErrorData` 列表、锁定/最小间隔检查、`wouldCreate:false`、`noChanges:true`。同时可给 `/transit/stops` 加 `type/cargo/active/outsideConnection/station` 过滤与版本新鲜度提示（可选小增强）。
- **C**：不运行游戏路径搜索就精确解释 `PathfindFailed`（方向/单行/站台朝向/道岔）；修复方案（该拆哪段/该补哪条连接/改哪个站台）不能自动保证；替代：静态检查 + 原生 preview 的逐段结果 + 人工确认后单变量修复，不改线不建站。

**建议端点：`POST /transit/routes/preflight`（P0-B4；只预览、不 Apply）**

Query 与 `/transit/routes/create` 相同：`type=train|ship|airplane`，`cargo=true|false`（非 airplane 的 passenger 由 `/transit/lines` 管），`stops=index:version;…`；不接受也不写入 color/name（忽略或仅校验）。响应：

```json
{
  "schema": "cs2-diag/route-preflight-v1",
  "snapshot": {"schema":"cs2-diag/snapshot-v1","frameIndex":11929262,"frameIndexEnd":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"takenAt":"2026-12-21T23:21:00+08:00","bridgeVersion":"0.9.0","stable":true,"drift":{"framesElapsed":0,"speedChanged":false}},
  "request": {"type":"train","cargo":true,"stops":["162296:1","377385:1"]},
  "prefab": {"name":"Cargo Train Route","locked":false,"snapDistanceMeters":0.0},
  "stops": [
    {"input":"162296:1","entity":{"index":162296,"version":1},"type":"train","cargo":true,"active":true,"outsideConnection":false,"station":{"index":445567,"version":1,"prefab":"CargoHarbor01 Railway Connection"},"valid":true,"errors":[]},
    {"input":"377385:1","entity":{"index":377385,"version":1},"type":"train","cargo":true,"active":true,"outsideConnection":true,"station":{"index":743250,"version":1,"prefab":"Double Train Track"},"valid":true,"errors":[]}
  ],
  "legs": [
    {"fromIndex":0,"toIndex":1,"fromStop":"162296:1","toStop":"377385:1","pathDistance":null,"pathFound":false,"error":"PathfindFailed|NoPath|null","toolErrors":["PathfindFailed"]}
  ],
  "toolErrors": ["PathfindFailed"],
  "wouldCreate": false,
  "noChanges": true,
  "coverage": {"nativePathfind":true,"applied":false,"limitations":["preview only; never calls ApplyMode.Apply","tool frames activated; do not call concurrently with other tools"]},
  "warnings": []
}
```

实现：在 `BridgeTransitToolSystem` 增加 `PreviewOnly` 标志（新方法 `TryQueueLinePreview` 或 `TryQueueRoutePreview`），`CreateDefinitions` 后 `WaitForPaths` 到 ready/timeout，记录临时路线各 `RouteSegment` 的 `PathInformation.m_Distance`、`PathElement` 数量、`CollectTempErrors()`；始终 `applyMode=Clear`，不设置 `m_Applied`、不执行 Apply/Finish 的落地；最后清掉 temp 并归还 activeTool。必须验证 `/transit/lines` 数量不变、无新 entity 残留、不触发 No Vehicle/No Route 图标残留；保留 6.5 s 超时返回 `PathfindTimeout`。这是只读游戏状态但会激活工具帧（类似已有 dryRun 预览），因此：P0 helper 不自动调用它，只在人工执行 `--native-preview` 时 POST 一次；任何失败只报告，不重试/不创建。

**验收标准**

1. 静态 helper：只 GET；输出必须把 `stops[].active/version/station` 与 `lines[]` 对比列出；live 下检测 `1406610:87`、`1406611:93`、`1406612:93`、`1406613:93` 为 inactive（并标 stale if version differs from station? 至少 active=false）；162296:1 与 377383/4/5 active+cargo；`existingCargoRoutes{ship:2,train:0,airplane:0}`；`CargoCountTrain/airplane 0`；rail 采样注记 `sampled/truncated` 与“physical hint only”。
2. 原生 preflight：对 `type=train&cargo=true&stops=162296:1;377385:1`（或三外联分别）返回逐段结果，不抛 500；**调用前后 `/transit/lines?limit=200` 的 `totalMatches`/各线 entity+vehicles 完全不变，`/transit/stops` 不变**；`noChanges:true`；工具状态回到全 Idle；失败/超时/忙返回 409/503 语义且无残留。若实现无法满足“零残留”，降级为 P1 研究并保持仅静态预检。
3. 测试覆盖：stops 中过期版本（例如传 1406610:87 与传当前版本）区分“不存在/版本陈旧”；cargo=false 的站被拒；少于 2 个不同站；间距不足（如可获取 RouteData）；外联站允许；超时无副作用。C# 侧原生路径难以单测，至少用 live 只读核验“无新增线路”≥3 次。

**限制**

- 物理轨网连通≠可通行；`road-graph` 的 `query=Train` 采样受半径/limit/中点规则截断，仅作 hint；不把“图上有交集”宣称为可通。
- 原生 preview 仍是游戏工具帧操作（临时实体），有与其它工具并发/HUD 风险：只在无工具忙且人工确认时执行一次，不进自动循环；结果只建议下一步，不自动建线/改站/拆线。
- `PathfindFailed` 具体字面会随游戏/工具错误枚举变化，helper 应按 `legs[].error/toolErrors` 显示而不硬编码匹配。

---

### 2.6 可控实验：toggle/信号的影响预测、快照对比、回滚

**现象证据（live + 源码 + V1 记录）**

- `/build/toggle/state` live：`415215:1 GasPowerPlant01` → `inactive:true, enabled:false, optionMask:2`（V1 西南备用厂，当前有意停用）；`94953:1 IncinerationPlant01` → enabled true；`446147:1 Crematorium01` enabled true；`665522:5 ParkMaintenanceDepot01` enabled true。
- `/entity/inspect`：415215 employees130，94953 employees60，446147 employees20，665522 employees12。
- V1 记录：东燃气厂可安全关；东南燃气厂一关爆 **235 条 Electricity Notification**（孤岛）；停用抽到脏水的井消除 Dirty Water；拆两口停用井后 `Pipeline Not Connected` 清零且 `Turned Off` 降低；拆路会切断道路内水管/污水管/低压电缆 → Water 740/Sewage740/Electricity454 类告警（V2 教训）；外部删除小煤电后 `Turned Off` 变化；旧版本 `ContainerYard03 621484:1` 首次 404，刷新到 version7 才成功（V1 Round4）。
- 源码：`RequestHandlers.Toggle.cs:58-154`：GET 读 `Building.m_OptionMask & BuildingOption.Inactive`；POST 仅允许带 `Game.Policies.Policy` + `Game.Buildings.Efficiency` 的建筑或 `ExtensionFlags.Disabled` 的服务升级，在 `EndFrameBarrier` 发 `Game.Policies.Modify` 事件；无 dryRun/无影响预测/无回滚栈。`HttpBridgeServer.cs:179-195` 把 `/build/toggle` 列为变更，必须 POST；`/build/toggle/state` 只读白名单。`interface-test-2026-12-21.md` 实测 toggle 可逆（GroundwaterPumpingStation01 off→on 通知消失，再 off 恢复）；README 明说实验性、须留 checkpoint。无事务端点。
- `/city/notifications`/`/city/services` 的副作用滞后：切 toggle 后服务/告警/满意度需运行若干帧/游戏小时才变化；earlier V1 关东南燃气立刻（或短时）出 235 条 Electricity Notification；T0 采样时 `Turned Off×4` 仍含主动停用的设施；实时体检中 `No Vehicles` 等可自清。说明需要 `before/after` 多域对照与时间窗，而非单次读。

**现有覆盖**

- **A**：`/build/toggle/state`（当前状态）、`/entity/inspect`（员工/位置/类型）、`/city/services`/`/city/notifications`/`/city/budget`/`/city/service-budgets` 等只读对照；`/game/save` 可保存检查点（POST，写操作，人工）；`/game/saves` 核对存档；`/game/load` 重载（POST，高风险，人工）；`/build/grid` dryRun、`/build/road/connect` dryRun、`/build/place/shoreline|roadside` dryRun（只读预览已有）、`/sim/run` 有界推进（POST，实验需要）。**注意**：`grow`/`autopilot --apply` 属于写循环，不是诊断；本任务不启用。
- **B（P0 新增只读端点）**：`/city/toggle-impact?index=&version=&enabled=` 基于 `utility-topology` + `service-diagnostics` 的**只读影响预测**：当前状态、目标方向、同一孤岛/服务的受影响建筑/负载/剩余容量/风险色/未知项、`rollbackPlan`（数据）；`/city/diagnostics/snapshot` 聚合一致快照；P1 的 `diff`/回归与 `experiment-plan` 由 helper 纯函数完成。
- **C**：真正“事务式”原子回滚 / 跨帧因果预测 / 开关服务后脏水、烧毁、人口迁出等连锁的精确预测。游戏没有 undo；toggle 只是策略事件，后果由模拟逐步扩散。替代：**禁止自动实验**；P1 人工审批流程＝存档（命名+核对 `/game/saves`）→ 快照 S0 → 单次 toggle（人工/外部执行）→ 小步 `/sim/run` 或人工运行 → 快照 S1 → 指标 diff → 若变红：反向 toggle 并验证 `toggle/state`+告警回落，必要时 `/game/load` 回检查点；如涉及拆路/拆设施，不提供自动实验，只走人工备份存档+重载。

**建议只读端点：`GET /city/toggle-impact`（P0）**

Query：`index=&version=`（必须，来自最新 `/city/buildings` 或 notification target）；`enabled=true|false`（必须，是**提议**目标状态，不是执行）；可选 `checkpointName=` 仅回填到 `rollbackPlan`。响应：

```json
{
  "schema": "cs2-diag/toggle-impact-v1",
  "snapshot": {"schema":"cs2-diag/snapshot-v1","frameIndex":11929262,"frameIndexEnd":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"takenAt":"2026-12-21T23:21:30+08:00","bridgeVersion":"0.9.0","stable":true,"drift":{"framesElapsed":0,"speedChanged":false}},
  "target": {"entity":{"index":415215,"version":1},"prefab":"GasPowerPlant01","position":{"x":-816.0,"y":210.19,"z":-2920.0},"enabled":false,"inactive":true,"optionMask":2,"employees":130,"toggleSupported":true,"proposedEnabled":true},
  "readOnly": true,
  "writesPerformed": false,
  "confidence": "insufficient|unverified-model|calibrated",
  "predicted": {
    "electricity": {"remainingIslandSourceCapacity":null,"islandLoad":null,"marginPercent":null,"affectedBuildings":null,"affectedBuildingRefs":[],"risk":"unknown"},
    "water": {"risk":"unknown"}, "sewage": {"risk":"unknown"},
    "service": {"domain":null,"affectedCapacityPercent":null,"risk":"unknown"}
  },
  "expectedAlerts": [],
  "knownCaveats": ["toggle emits Out-of-Service policy; service/coverage/alerts may lag several frames or game hours", "no atomic undo; side effects include service loss, dirty water, fire/burn-down chains in extreme cases"],
  "rollbackPlan": {
    "previousEnabled": false,
    "previousInactive": true,
    "reversibleByToggle": true,
    "checkpointRequired": true,
    "preferredCheckpointName": "<private-save>",
    "manualRollbackRequest": {"method":"POST","path":"/build/toggle?index=415215&version=1&enabled=false","requiresExplicitHumanApproval":true,"executed":false},
    "verifyAfterChange": ["GET /state","GET /city/overview","GET /city/services","GET /city/notifications?limit=500","GET /city/service-budgets","GET /build/tools/status"],
    "fallback": "if service shortage persists/worsens or new severe alerts appear: human reloads checkpoint via /game/load or game UI after helper stopped; entity IDs re-read"
  },
  "coverage": {"predictionModel":"utility-topology+service-diagnostics","available":false,"limitations":["utility-topology full mode not yet validated; returning this as insufficient rather than green"]},
  "warnings": ["No changes made. This endpoint is prediction-only."]
}
```

P0 实现逻辑：若 `/city/utility-topology` full 模型未校准（`confidence != calibrated`）或目标不在建模范围内，返回 `confidence:"insufficient"`, 所有数值 `null`、`risk:"unknown"`；**禁止**把未知显示为绿色。P1 校准后对“关闭一台电厂/泵站/焚烧厂”可给出岛内剩余容量/负载与受影响建筑列表（仍标 `unverified-model` 直到人工对照），并沿用上述 `rollbackPlan`。

**验收标准**

1. 只读：真实桥/fake 请求记录零 POST；服务端不调用 `/build/toggle` 或 `BridgeToolSystem`；`writesPerformed:false` 固定。
2. 对 live `415215:1`（当前 inactive）查 `enabled=false` 与 `enabled=true`：`target.enabled/inactive/optionMask/employees` 与 `/build/toggle/state`、`/entity/inspect` 一致；方向不一致的提案仍明确返回 `previousEnabled/proposedEnabled`；版本陈旧 404。
3. 当 topology 未校准，响应必须 `confidence:"insufficient"`、predicted 全 null/unknown、`warnings` 提示不得执行；helper `diagnose` 不得把该建议计入自动计划。
4. `rollbackPlan` 必须包含上一状态、人工回滚请求（`executed:false`）、核验清单、存档前置、失败 fallback；不得包含自动执行代码路径。
5. 合成 fixture 测试：被建模的电厂在孤岛内 → 关闭提议算出剩余容量下降并标对应风险；孤岛外 → 影响为空；不明确 → unknown。

**限制与安全操作（P1 人工实验协议）**

- 没有事务/undo；toggle 可逆不等于所有后果瞬时可逆。绝不自动执行 toggle、拆路、拆楼、改信号；P0 诊断工具一律不发写请求。
- 人工流程（仅作为 P1 文档/模板）：① `diagnose` 红黄绿 + 记录当前 `frameIndex`；② 人工确认单变量与回滚条件；③ 人工存档并核对 `/game/saves`；④ `toggle-impact` 预测（若 insufficient 则不做或降级为极短观察）；⑤ **人工**调 `/build/toggle` 一次；⑥ 用现有 `sim.py --hours 0.5 --speed 2`（人工执行，开启现金地板）短跑；⑦ 重读 `diagnose`/关键指标 diff；⑧ 若告警/服务/预算恶化：人工反向 toggle 并核对 `toggle/state`、必要则 `/game/load` 回检查点；⑨ 记录前后证据到 `%workdir%/experiments/`，不提交存档。
- 游戏存在瞬时 `Dirty Water`、`Turned Off` 残留、`No Vehicles` 自清等波动：阈值与观察窗必须可配；不得用单帧结论。

---

## 3. 只读体检 `diagnose` 红黄绿规格（P0-H1，现有 GET 即可开工）

### 3.1 模块/CLI/文件

- 新文件：`helpers/cs2_helpers/diagnose.py`（实现）、`helpers/diagnose.py`（薄包装，同现有 wrapper 模式）、`helpers/tests/test_diagnose.py`；可选后续 `helpers/cs2_helpers/advice.py`（P1 建议）。
- 复用现有 `helpers/cs2_helpers/bridge.py` 的 `BridgeClient`/`client_from_env`/`BridgeError`/`BridgeUnreachable` 与 `store.py` 的 `resolve_workdir`、`new_run_id`、`new_status`、`EventLog`、`atomic_write_json`；**只调用 `client.get()`**。为保证硬约束，诊断模块可包一层 `ReadOnlyClient`：`post()` 直接抛 `AssertionError("diagnose is read-only")`，测试断言假桥请求记录里 POST 数为 0。
- CLI：

```text
python helpers/diagnose.py --workdir DIR [--profile FILE]
  [--checks all|consistency,utilities,deathcare,healthcare,garbage,education,fire,police,parks,traffic,transit,industry,freight,alerts]
  [--notifications-limit 500] [--max-buildings-per-service 80] [--max-inspect 120]
  [--flow-red-below 50] [--flow-yellow-below 70]
  [--water-yellow 80] [--water-red 95]
  [--save-snapshot NAME] [--fail-on never|red|yellow] [--json]
```

- 文件：`<workdir>/diagnose.json`（主输出）、`status.json`（`tool:"diagnose"`, state `done/failed`；无写动作/不取写锁，因为纯只读）、`events.jsonl`、`run.log`、`snapshots/<NAME>.json`（`--save-snapshot`）。退出码沿用现有 helpers 表：`0` 成功完成（无论红黄绿，除非 `--fail-on` 触发）；`1` 内部异常；`2` 参数/schema；`3` `/ping` 或 `/state` 预检失败（桥不可达/无城市/非 Game）；`--fail-on red|yellow` 时存在 `red`/`yellow` 及更严重 → `4`（诊断阻断，语义同 BLOCKED；文档写清非写动作失败）。不调用任何 `/sim/*`、`/game/save`、`/build/toggle` 等写。
- 运行顺序：读 `/ping`、`/state`（记 S0）→ overview/services/demand/labor/budget/loan/service-budgets → notifications → traffic → transit lines/stops → production → specialized-area/list → 按 profile 别名查询建筑 → 限量 inspect/toggle-state → `/state`（记 S1）→ 计算 `stable = (S0.cityName==S1.cityName && frameIndex 相等 && paused/selectedSpeed 相等)`，不等则加 `warnings[]` 并降低相关 checks 置信度（不伪造稳定快照）→ 原子写 `diagnose.json`/`status.json`。

### 3.2 `diagnose.json` schema

```json
{
  "schema": "cs2-helpers/diagnose-v1",
  "run_id": "20261221T233000-a1b2",
  "generated_at": "2026-12-21T23:30:00+08:00",
  "mode": "read-only",
  "snapshot": {
    "start": {"takenAt":"2026-12-21T23:30:00+08:00","cityName":"<private-city>","gameMode":"Game","cityLoaded":true,"frameIndex":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"selectedSpeed":0.0,"forcedPause":null},
    "end": {"takenAt":"2026-12-21T23:30:04+08:00","frameIndex":11929262,"gameDateTime":"2028-01-05 11:29","paused":true,"selectedSpeed":0.0,"forcedPause":null},
    "stable": true,
    "drift": {"framesElapsed":0,"speedChanged":false,"cityChanged":false}
  },
  "overall": "yellow",
  "summary": {"red":0,"yellow":2,"green":11,"gray":1},
  "checks": [
    {"id":"utilities.water.load","domain":"utilities","title":"供水负载","status":"green","value":36.8,"unit":"%","thresholds":{"yellow":80,"red":95},"summary":"freshConsumption/freshCapacity=1004326/2728033=36.8%","evidence":{"endpoint":"/city/services","values":{"freshCapacity":2728033,"freshConsumption":1004326},"snapshot":"start"},"coverage":"complete","notes":[]},
    {"id":"utilities.power.alerts","domain":"utilities","title":"电力连接告警","status":"yellow","value":3,"unit":"icons","thresholds":{"red":1},"summary":"Powerline Not Connected×3（目标 IncinerationPlant01/GasPowerPlant01? /High-voltage Line）","evidence":{"endpoint":"/city/notifications?limit=500","targets":["IncinerationPlant01:94953","GasPowerPlant01:415215","High-voltage Line:94878"]},"coverage":"complete","notes":["Turned Off 4 项中部分为有意停用，需人判断"]},
    {"id":"deathcare.hearse","domain":"deathcare","title":"待接运遗体告警","status":"yellow","value":5,"unit":"icons","thresholds":{"yellow":1},"summary":"Hearse Notification×5，target=市民；26座Crematorium01在册且员工样本20","evidence":{"endpoint":"/city/notifications?limit=500","buildingsEndpoint":"/city/buildings?query=Crematorium","count":26},"coverage":"partial","notes":["无法区分总量/覆盖/路堵，禁止自动加建"]},
    {"id":"traffic.flow","domain":"traffic","title":"全市交通流","status":"red","value":39,"unit":"%","thresholds":{"red":"<50","yellow":"<70"},"summary":"cityTrafficFlowPercent=39，bottleneck 19组/20车道，below50=723","evidence":{"endpoint":"/city/traffic?limit=25"},"coverage":"complete","notes":[]},
    {"id":"industry.extraction_data","domain":"industry","title":"特化区实际开采量可信度","status":"gray","value":0,"unit":"areas with actual extraction","thresholds":{"gray":"native actuals unavailable"},"summary":"20区 totalExtracted 全0；/city/production Timber=4,874,844。数据不可信，标未知","evidence":{"endpoint":"/build/specialized-area/list","cityProduction":"/city/production"},"coverage":"unavailable","notes":["需要 /city/industry-diagnostics actualExtraction；P0 不得显示 green"]}
  ],
  "domains": {"utilities": {}, "deathcare": {}, "traffic": {}, "transit": {}, "industry": {}, "freight": {}},
  "warnings": [],
  "endpointsUsed": [{"method":"GET","path":"/city/services","status":200,"bytes":493,"ms":4}]
}
```

`checks[]` 必填字段：`id, domain, title, status(red|yellow|green|gray), value, unit, thresholds, summary, evidence, coverage(complete|partial|unavailable), notes`。`overall`：有 `red` → red；否则有 `yellow` 或 `gray` → yellow；全 green → green；若预检失败则在 status.json 里 `state:"failed"`，不输出假绿。**gray/partial 不得升级成 green**。

### 3.3 检查项与默认阈值（全部可由 flags 覆盖）

| id | 数据源（现有 GET） | 绿 | 黄 | 红 | 灰/未知规则 |
|---|---|---|---|---|---|
| `consistency` | `/state` 首尾、`/ping` | 同城、同帧、paused/speed 未变 | 帧推进或速度/暂停切换（数据可能跨时刻） | city 改变/桥中途不可达 | — |
| `utilities.water` | `/city/services.water` | fresh 与 sewage 负载均 <80% | 任一 ≥80% 且 <95% | 任一 ≥95%，或容量 ≤0 且消耗 >0 | 字段缺失 |
| `utilities.power` | `/city/services.electricity` + notifications | production ≥ consumption、fulfilled==consumption、无 Electricity/Water/Sewage/Dirty Water 告警 | 有 Turned Off 公用设施或 Powerline/Pipeline Not Connected >0（1–2 类） | production < consumption 或 任一 Electricity/Water/Sewage/Dirty Water 告警 >0 或连接告警覆盖 ≥3 类 | 字段缺失 |
| `deathcare.hearse` | notifications.countsByType.Hearse Notification + Crematorium/Cemetery 数量 | 0 条 | 1–9 条 | ≥10 条，或 0 座 Crematorium 且 0 座 Cemetery 而人口>0 | 告警列表不可用或缺设施清单→gray |
| `deathcare.staff` | inspect 样本员工 | 采样的 Crematorium 员工均 >0 | 任一员工=0 | 全部 0 或 inspect 全 404 | 未采样/字段缺失→gray |
| `healthcare` | notifications（Ambulance/Sickness/No Healthcare 等动态匹配）+ Hospital/Clinic 清单 | 相关告警 0 且两类设施存在 | 相关告警 >0 或诊所/医院全为 0 | Ambulance/Sickness 告警 ≥5 或相关设施全 0 且相关告警>0 | 匹配不到类型→gray（只报清单，不冒绿） |
| `garbage` | notifications Garbage/垃圾相关 + Landfill/Incineration/Recycling 清单 + budget ImportGarbageService | 告警 0、处理设施存在、ImportGarbageService=0 | 告警 1–4 或设施员工采样为 0 | 告警 ≥5 或 ImportGarbageService>0 | 无设施/无采样→gray |
| `education` | School/College/University 清单 + inspect 员工 + 通知含 School/Education/Student 类型 | 相关告警 0 且学校员工>0 | 任一相关告警 >0 或任一学校员工=0 | 相关告警 ≥5 或所有学校员工=0 | 无覆盖/无容量接口时只报局部→gray 备注 |
| `fire` | FireHouse 清单 + inspect + notifications Fire/Burning + budget ImportFireEngineService | 告警 0、Import=0、抽样员工>0 | ImportFireEngineService>0 或任一员工=0 或告警 1–4 | 火警告警 ≥5 或所有消防员工=0 | — |
| `police` | PoliceStation 清单 + inspect + notifications Crime/Crime Scene + ImportPoliceService | 告警 0、Import=0、抽样员工>0 | ImportPoliceService>0 或任一员工=0 | Crime Scene ≥5 或所有警察员工=0 | 注意 `CrimeRate` 是统计不是告警 |
| `parks` | ParkMaintenanceDepot 清单 + inspect + notifications LowMaintenance + Park* 清单 | LowMaintenance=0 且维护站员工>0 | LowMaintenance 1–9 或维护站员工任一=0 | LowMaintenance ≥10 或 LowMaintenance>0 且无维护站 | 无维护站数据→gray |
| `traffic.flow` | `/city/traffic` | cityTrafficFlowPercent ≥70 且 bottlenecks.lanes ≤5 | 50–69，或 <70 且 lanes>5 | <50 | 端点失败→gray |
| `traffic.bottlenecks` | `/city/traffic.bottlenecks` + worstRoads | lanes ≤5 且无 <25% 最差路 | lanes 6–20 | lanes >20 | — |
| `transit.waste` | `/transit/lines` | 无 `vehicles>=5 && usage<0.02` 线，且无 0 载客长线 | 1 条低效候选（如 243403 10辆/0客/usage0/0） | ≥2 条，或 `No Vehicles` 图标>0 且全城客运 usage 中位<0.05 | 列表变化导致实体不存在→标 drift；不报红 |
| `transit.vehicle_policy` | `/transit/lines/policies` 对高车低载线路 | 可读 `Route Vehicle Count` 政策 | 不可解析/实体已删（如 243403 被外部删除） | — | 只展示滑杆，不建议具体车数（P0） |
| `industry.city_balance` | `/city/production` + notifications No Inputs | 无 top deficits 且 No Inputs=0 | 有 1–3 个 top deficits 或 No Inputs≤20 | ≥4 个 top deficits 或 No Inputs>20（live 10 个 deficits、No Inputs 67 → red） | — |
| `industry.extraction_data` | `/build/specialized-area/list` + `/city/production` | 仅在 actual 真实且与全市产量一致时绿 | — | — | **P0 默认 gray**：20区 totalExtracted 全 0 而 Timber production >0；同时报告 zeroResourceAreas=6、noRenterAreas=4、reportedReliable=false |
| `freight` | `/transit/stops` cargo/active + `/transit/lines` cargo + `/city/statistics.CargoCount*` + notifications No Train Access | 有 cargo 线或全城对应 CargoCount>0、无 inactive 货站被用、无 No Train Access | 某货运方式为 0 且存在可用货站（live Train/Airplane 0）或存在 inactive 货站 | 预检目标含不存在/版本失效站，或 No Train Access>0 且无可用替代 | 未调用原生 preview 时 `coverage:partial`；不因静态检查为 0 自行建线 |
| `alerts.critical` | `/city/notifications.countsByType` | 白名单外严重类型全 0（白名单：Leveling Building、Selected、No Vehicles、Traffic Bottleneck、Ground Pollution 等按需配置） | 任一严重类型 1–4 | 任一严重类型 ≥5（Hearse、Electricity、Water、Sewage、Dirty Water、Fire、Deathcare 等） | 新未知通知类型列 `unmappedIcons` |

> live T0 预期（按本表）：`overall=red`（traffic.flow 39<50，industry.city_balance 10 个 top deficits / No Inputs 67），同时 yellow（Powerline/Pipeline 告警、Hearse 5、traffic.bottlenecks=20；若当时 243403 仍在列则 transit.waste≥1——外部删除后该项可变绿），gray（industry.extraction_data、部分服务覆盖率）。这份预期可直接作为 live 只读冒烟断言（T0 固定样本），但阈值集中配置、文档注明不是“唯一正确阈值”；因外部操作/时段波动，实机测试应对“预期红/黄/灰必出现或根据数据重算”，不要硬编码具体告警条数。

### 3.4 P0-H2 `freight` 静态预检 CLI（与 diagnose 分开的模块）

- 新文件：`helpers/cs2_helpers/freight.py`、`helpers/freight.py`、`helpers/tests/test_freight.py`。
- CLI：

```text
python helpers/freight.py --workdir DIR [--type train|ship|airplane] [--cargo] --stops "162296:1;377385:1;377384:1;377383:1"
  [--include-all-cargo-stops] [--rail-sample-radius 2000] [--rail-limit 3000] [--max-samples 24] [--json]
```

若不给 `--stops`，自动列出 `cargo:true` 的全部 stop 并标注 active/inactive/outside/station；仍只 GET。输出 `<workdir>/freight-preflight.json`：

```json
{
  "schema": "cs2-helpers/freight-preflight-v1",
  "run_id": "20261221T233100-c3d4",
  "generated_at": "2026-12-21T23:31:00+08:00",
  "mode": "read-only-static",
  "snapshot": {"stable": true, "start": {"frameIndex": 11929262, "gameDateTime": "2028-01-05 11:29"}, "end": {"frameIndex": 11929262, "gameDateTime": "2028-01-05 11:29"}},
  "intent": {"type": "train", "cargo": true, "stops": ["162296:1", "377385:1", "377384:1", "377383:1"]},
  "stops": [
    {"input": "162296:1", "entity": {"index": 162296, "version": 1}, "exists": true, "versionMatch": true, "type": "train", "cargo": true, "active": true, "outsideConnection": false, "station": {"index": 445567, "version": 1, "prefab": "CargoHarbor01 Railway Connection"}, "lines": [], "checks": [{"code": "type_match", "ok": true}, {"code": "cargo", "ok": true}, {"code": "active", "ok": true}]}
  ],
  "inactiveCargoStops": [
    {"entity": {"index": 1406610, "version": 87}, "type": "airplane", "cargo": true, "active": false, "station": {"index": 723217, "version": 169, "prefab": "Airport01 Cargo Terminal"}, "note": "旧货机站；station 版本 169 远高于 stop 版本 87，且 sibling 1406611 为 93"},
    {"entity": {"index": 1406611, "version": 93}, "type": "airplane", "cargo": true, "active": false, "station": {"index": 723217, "version": 169, "prefab": "Airport01 Cargo Terminal"}},
    {"entity": {"index": 1406612, "version": 93}, "type": "train", "cargo": true, "active": false, "station": {"index": 723217, "version": 169, "prefab": "Airport01 Cargo Terminal"}},
    {"entity": {"index": 1406613, "version": 93}, "type": "train", "cargo": true, "active": false, "station": {"index": 723217, "version": 169, "prefab": "Airport01 Cargo Terminal"}}
  ],
  "existingCargo": {"shipLines": 2, "trainLines": 0, "airplaneLines": 0, "cityCargoCounts": {"CargoCountTrain": 0, "CargoCountAirplane": 0, "CargoCountShip": 6952725, "CargoCountTruck": 45916427}},
  "railHint": {"sampled": true, "samples": [{"x": -15.0, "z": -2544.0, "radius": 2000, "railEdges": 86, "truncated": false}, {"x": 3600.0, "z": -1400.0, "radius": 2000, "railEdges": 19, "truncated": false}], "sharedNodes": [1191636, 1191644], "harborComponentContainsNode": 832899, "eastOutsideContainsNode": 1191651, "verdict": "physical_graph_hint_only", "caveats": ["midpoint radius breaks cross-boundary edges; limit 3000 truncates; one-way/track-type constraints not modeled"]},
  "verdict": "unknown_native_pathfind_required",
  "reasons": ["station 162296:1 active+cargo 且在册", "三个 train outside connections active+cargo 且在册", "rail samples show physical connectivity hint to east outside", "CargoCountTrain=0; no existing cargo train line", "previous V1 create-route calls returned PathfindFailed; cannot explain statically"],
  "nextActions": [{"kind": "read-only", "suggestion": "使用 P0-B4 POST /transit/routes/preflight（人工一次、不 Apply）取得逐段结果"}, {"kind": "human-review", "suggestion": "若要试建，先存档、人工执行一次 /transit/routes/create 并核对返回的 per-leg detail；不要自动重试"}],
  "coverage": {"stops": "complete", "existingRoutes": "complete", "railTopology": "sampled-hint", "nativePathfind": false}
}
```

- 仅 GET；`--max-samples` 默认 24，按停靠点/外联坐标各取 2000 m 半径、`nets=all&query=Train&limit=3000` 采样并标注截断；若耗时>20 s 可减少。`existingCargo.shipLines` 从 `/transit/lines` 实时数（T2 后仍 2），`trainLines/airplaneLines` 为 0；`CargoCount*` 来自 statistics current（每个独立时间点，标出）。`nextActions` 只是文本，不执行。

---

## 4. 分阶段实施计划（P0 / P1 / P2）

### 4.1 P0——可立即开工（只读、先零桥改动的 helper，再桥只读端点）

| 编号 | 交付（文件/路由） | 依赖 | 验收/测试（可直接写） |
|---|---|---|---|
| **P0-H1** | `helpers/cs2_helpers/diagnose.py` + `helpers/diagnose.py` + `helpers/tests/test_diagnose.py`：§3 红黄绿只读体检（现有 GET；可选消费新端点，404/缺字段自动降级并标 `coverage`） | 现有 bridge.py/store.py/fake_bridge | fake bridge：零 POST、零 `/sim/*`、零 lock；快照稳定/漂移两用例；阈值边界（80/95、50/70、Hearse 0/1/9/10、No Inputs 0/20/21）表驱动；live 只读跑一次（允许外部漂移→`stable:false`）产出 `diagnose.json`；`--fail-on` 退出码测试；部分端点 500 → 对应 check gray 而非崩溃/伪绿 |
| **P0-H2** | `helpers/cs2_helpers/freight.py` + `helpers/freight.py` + `tests/test_freight.py`：§3.4 静态货运预检（只 GET） | 现有 GET | fake stops fixtures：过期/不存在版本、inactive、cargo=false、<2 stop、外联；live 只读验证 1406610:87 inactive、162296/377383/4/5 active、CargoCountTrain 0、rail hint truncated 标注；零 POST |
| **P0-B0** | 桥 `GET /city/diagnostics/snapshot`（§1.3、§4.2 schema）：单请求按 `domains` 组合关键读端点，统一 `snapshot`；部分失败进 `missing[]` 不整体 500 | 现有 handlers 重构 | 只读 GET；fake/集成测试各域与单端点同帧等值；`missing` 场景；默认 `domains=overview,services,demand,labor,budget,service-budgets,notifications,zoning,production`（traffic/transit/production 可选，响应<~250KB）；实机与 `/state` 同帧一致 |
| **P0-B1a** | 桥 `GET /city/utility-topology?mode=summary`（§2.1）：aggregate+设施清单/启停/员工/告警+显式高压线/独立管（`nets=all` 安全子集） | B0 snapshot 可选 | 只读零 POST；summary 与 `/city/services`、`/city/notifications`、profile 设施查询逐项一致；未识别设施列 `unrecognized`；live 只读输出 |
| **P0-B1b** | 桥 `GET /city/utility-topology?mode=full`：UtilityLane/NetData/建筑节点建模 islands/建筑归属，`confidence:"unverified-model"`，默认实验旗标 `experimental=true` 才启；未校准不产绿 | B1a、Game.dll 组件核实、一次性存档校准 | 载体/排除清单完整；建筑 only in island 或 unassigned；sum 负载≈总量（标误差）；关闭假设容量下降；**用人工既定测试（此前实测东厂可关/东南厂关出 235 通知）只读重放对照预测**，校准前 helper 不消费为 green |
| **P0-B2a** | 桥 `GET /city/service-diagnostics` 基础版（§2.2）：逐服务建筑清单→entities/enabled/employees/maxWorkers(若可得)、通知映射、城市工人汇总（映射后的 parameter）；`coverage` 如实 | B0、现有 Game.Buildings 组件 | 逐服务清单数量对照 live（Crematorium 26、Park 6、Hospital5+Clinic13 等）；样本 inspect/toggle 一致；Hearse target 是 citizen；`service-budgets.buildings` 不再引用；失效实体 404 语义；只读零 POST |
| **P0-B2b** | 桥 `GET /city/service-diagnostics?includeCoverage=true`（P0 末尾/P1 交接）：容量/员工上限/覆盖分/未满足原因（原生组件） | B2a、Game.dll IL 核实 | 仅当字段可测才非 null；`coverageFlags` 明确；与 `CityServiceWorkers` 汇总核对；无覆盖数据时保持 gray，不伪造 |
| **P0-B3** | 桥 `GET /city/industry-diagnostics`（§2.4）：全市真实资源+区域 flags/零资源/renters/Extractor 原值+实际抽取/员工（可得则填，不可得 null+`coverage:false`） | B0、Production 逻辑复用 | `cityResources` 与 `/city/production` 同帧全等；20 区、6 零资源、4 无租户；`reportedReliable:false` 必触发；`actualExtraction` 不编造；只读 |
| **P0-B4** | 桥 `POST /transit/routes/preflight`（§2.5）：原生路径预览，同 create 参数、绝不 Apply、逐段结果+`wouldCreate:false` | BridgeTransitToolSystem 重构/新 Preview 标志 | 只接受人工/显式调用（诊断 helper 不自动调）；响应逐段 pathDistance/error/toolErrors；调用前后 `/transit/lines`、`/transit/stops` 不变、工具回 Idle、无 temp 残留；对 `type=train,cargo=true,stops=162296:1;377385:1` live 只读测试一次；失败/超时/忙安全语义；若无法零残留则降级 P1，不合并 |
| **P0-B5** | 桥 `GET /city/toggle-impact`（§2.6）+ 在 `diagnose` 中输出“人工回滚/实验计划”文本（不执行） | B1/B2；未就绪返回 insufficient | 只读零 POST；live 415215:1 当前 inactive 的正确回显/方向/rollbackPlan；insufficient 全 null/unknown；fake fixture 预测切换；禁止绿色未知 |
| **P0-DOC** | 本文件 + 更新 `docs/PLAYBOOK.md` §7/§1.1 的缺口指引，指向 `diagnose`/`freight` P0 用法与红黄绿说明（另一文档任务） | 本文件、H1/H2 | 两处链接/命令/阈值与实现一致；无“自动写”暗示 |

**P0 里程碑检查点**：H1/H2 离线测试全绿 → B0/B1a/B2a/B3 只读 live 各一次，保存 `diagnose.json` 与 `freight-preflight.json` 证据（不提交存档）→ B1b/B2b/B4/B5 各自独立分支/PR，不通过就保持 feature-off/gray，不允许“看起来能跑”就放开给 grow/autopilot。

### 4.2 P1——回归、前后对比与建议生成（仍不自动写）

1. **P1-H1 `advice.py`**：纯函数把 `diagnose.json` + `freight-preflight.json` + 新端点数据转为 `recommendations[]`（每条带 `severity, rationale, evidence refs, expected_effect, verification_steps, requires_human_approval:true, auto_execute:false`）。例子：水务负载≥80% → “先核查/扩容，不用脚本猜上下游”；交通 flow<50% 且瓶颈 owner Top N → “按走廊/路口列出升级候选，用既有 dryRun 与人工批准试验”；高车低载线且有 `Route Vehicle Count` 滑杆 → “只读给出当前 policy 与建议人工评估，不输出未验证目标车数”；零资源 6 区/4 无租户 → “先查公司/租户/资源，不盲目扩建”；货运 → “优先用预检定位旧机场停靠站/逐段路径，不可通再讨论修复”。
2. **P1-H2 `compare`/回归**：`diagnose` 快照存档 + `python helpers/compare.py --workdir DIR --before snapA --after snapB` 输出 `diff.json`（值、阈值状态变化、漂移/什么变了）；与人工受控运行配合做前后评估；不得自行触发运行。阈值 profile 化（`diagnostics-profile-v1`）。
3. **P1-H3 人工实验模板**：`experiment-plan.json` 生成（toggle 单变量目标、checkpoint 名、观察窗 0.5–2h、前后指标清单、回滚命令 `executed:false`）；实际实验由人按 §2.6 操作；`--apply` 自动实验即使以后做也必须 P2 且单独评审（本阶段禁止）。
4. **P1-B**：`/city/traffic-diagnostics`（车道级归因与路段容量，OD 默认 `available:false`；实验性）、`/city/service-diagnostics` 原生容量/覆盖/未满足原因完善、`/city/industry-diagnostics` 公司级投入/产出/库存、`/city/toggle-impact` 校准（对人工实验前后数据回归），`/transit/routes/preflight` 扩展到 passenger lines（如适用）及站台朝向/轨道类型提示。
5. **P1 流量/回归 schema**：`cs2-helpers/diagnose-diff-v1` `{before,after,stable,changes:[{id,from,to,statusFrom,statusTo,delta}],statusTransitions:[...],newAlerts,resolvedAlerts}`；测试表驱动。

### 4.3 P2——远期/研究（不在当前 sprint）

- 真正 OD 矩阵（若游戏 Pathfinding/TravelPurpose 数据可安全采样与聚合）、信号配时读写（需确认游戏 UI/工具 API，当前不存在即不做）、基于交通仿真的路网扩容优化、自动事务/一键回滚（游戏无 undo，只能靠检查点+受控流程）。
- 全自动“预测→写→验证→回滚”闭环：必须独立安全评审、默认关闭、仅限可逆 toggle/预算且强检查点；**不是本文件 P0/P1 的目标**。
- 原生 `ServiceCoverage` 栅格可视化页/atlas、长期时序库（每轮快照持久化到独立工作目录，不写存档/不写游戏）。

### 4.4 明确永不自动执行（P0/P1 通用硬约束）

- 诊断、体检、预检、影响预测、建议生成、diff：**永不** `POST` 写游戏状态；除 P0-B4 `preflight` 的显式预览（`ApplyMode.Clear`、不 Apply、调用前后证明零新实体）外，不调用任何工具帧激活。
- 永不自动 `POST /build/toggle`、`/build/demolish`、`/build/road*`、`/build/zone*`、`/build/place*`、`/game/save|load|new`、`/sim/*`、`/city/*/set`、`/transit/lines/*`、`/transit/routes/create`、`/build/grid`（非 dryRun）；原有 `grow`/`autopilot` 默认 dry-run 与 `--apply` 人工审批机制不变，诊断结果不得成为自动写触发器。
- 永不写存档、内存、进程；不杀游戏/桥；诊断不需要锁但不与写并发保证一致性——通过 `snapshot.stable` 显式暴露。

---

## 5. 通用契约、风险与待核实

### 5.1 新端点通用约定

- 命名：`/city/diagnostics/snapshot`（汇总）、`/city/utility-topology`、`/city/service-diagnostics`、`/city/industry-diagnostics`、`/city/toggle-impact`、`/city/traffic-diagnostics`（P1）、`POST /transit/routes/preflight`。所有 GET 路由返回 `application/json; charset=utf-8`；`POST preflight` 也是同结构 JSON，非变更但仍归 `IsMutatingPath` 之外？——实现时若它是 `POST` 且 `/transit/` 不在现有白名单：`HttpBridgeServer.IsMutatingPath` 只匹配 `StartsWith("/build/")`、`StartsWith("/sim/")`、`EndsWith("/set")` 等，`/transit/routes/preflight` 不在列表会允许 GET；**强制方法校验在 handler 内要求 POST**（`request.Method != "POST"` → 405），或加入 `IsMutatingPath` 规则；文档写清。
- 路径/方法：只读统一 `GET`；`preflight` 为 `POST` 且仅预览；所有端点遵守 10 s 主线程等待，重活分页/限量；超过 10 s 则减少范围或拆任务，不延长监听层阻塞。
- 错误：统一沿用 `{"error":"..."}` + 语义状态码（400 参数、404 实体/路由、409 忙/不可预览、503 系统不可用）；不得在只读端点返回 200 但偷偷降级而无数值缺失标志。
- 兼容性：响应 `schema` 带版本 `cs2-diag/<name>-v1`；新增字段向后兼容；移除/改义升 v2。`snapshot` 嵌入每个响应。
- 安全：只读端点不创建 entity、不调用工具、不改速度、不清弹窗；所有查询完成 job 依赖后只在主线程读。

### 5.2 待核实/风险登记

| # | 风险/待核实 | 证据 | 缓解 |
|---|---|---|---|
| R1 | 多端点跨帧不一致会被误读为同一时刻 | 采样窗口 `/state` 11929262→11956572→11957716，13→11 线，717717 404 | B0 快照端点；helper 首尾 `stable`；报告标 `stable:false`；实体 404 正常处理 |
| R2 | `UtilityLane`/建筑连接模型与真实电网/水网不一致 | `Medium Road.network.layers` 只有 Road，roads 实际带 UtilityLane；本地 `nets=all` 只显示 4 条独立管；Game.dll 有 UtilityLane/WaterPipeFlowSystem 等 | B1b 默认实验旗标；用既有“东厂可关/东南厂关出 235 通知”校准；未校准 `confidence:"unverified-model"`，helper 不显示绿 |
| R3 | 读内部系统/job buffer（ServiceCoverage、ElectricityFlow、WaterPipeFlow、Pathfind）时序或 API 不可用 | 元数据有类型但桥未用过；`Traffic`/`Production` 已示范 Completion | 逐系统完成 JobHandle 后只读；不可用就 `null + coverage:false`；先只读测试，不把未验证数据进绿/建议 |
| R4 | 员工口径陷阱：`/entity/inspect` 对抽取器为 0，不是真实 0 员工 | 抽取器 renters employees0；制造业 71；V1 记录新建 Crematorium 20、Park depot 12 | B3/ B2 用 `WorkProvider`/`Employee` 多口径并标来源；旧口径保留对照 |
| R5 | `service-budgets.buildings` 全 0，`Expense` 与 budget 支出矛盾，stats `frames` 与 state 帧不一致，`totalExtracted` 全 0 | §1.2 live | 文档列为已知不可信字段；诊断用原始可核实值并写 `coverage`；不要基于这些字段做绿判定/自动动作 |
| R6 | 交通建议/公交减车语义未验证 | `Route Vehicle Count` active false adj0 slider default100；243403 10车0客后被外部删（不是参数变更效果） | P0 只读展示；人工小实验（先存档、单线、短时）再评估，未验证不输出目标车数 |
| R7 | 货运原生 preview 有工具帧/临时实体残留风险 | `BridgeTransitToolSystem` 只有 apply 流程，无 preview；临时实体由 ApplyMode.Clear 清理 | 新 Preview 路径永不 Apply；三次 live 只读核对 `lines/stops` 计数与工具回 Idle；残留或超时即降级/关闭，不自动重试 |
| R8 | 人工开关/拆路实验的连锁后果超出静态模型 | V1 东南燃气厂关→235 条 Electricity Notification；脏水井；拆路切断路下管线 | P0 仅预测+回滚计划，不出自动写；P1 人工协议：检查点、单变量、短窗、反向/重载；任何拆路不进自动实验 |
| R9 | 外部/用户/其他 agent 同时在玩/写，采样与实验被干扰 | T0→T2 外部推进与删线；V1 日志 Round 2–4；`sim` 状态可被外部改 | 所有报告先标 `snapshot.stable/drift`，外部变化不算助手成果；实验前重读状态/实体版本；诊断不缓存 entity 引用跨次 |
| R10 | 命名/语言/主题差异（中文本地化、EU/CCP prefab 名、服务名） | `/city/service-budgets` 名称带 &；通知中文本地化 title；prefab 名英文；profile 可能不同主题 | profile 逻辑名→本城实际 prefab 名，运行时校验；service 映射用内部枚举/稳定名，不靠本地化 title 字符串 |
| R11 | 资源/性能：`/city/buildings` 456 制造、26 火葬场、500 上限；`/transit/stops` 70；`road-graph nets=all` 1.7 MB/2000 m | §1.2 | 诊断默认限量（`--max-inspect`/`max-samples`），分页字段补齐，超时缩范围；全量选项显式且不默认 |
| R12 | 过度依赖“红黄绿”让 gray/partial 被当成安全 | 表中多处 `coverage:partial/unavailable` | overall 只有全绿才 green；yellow 包含 gray；报告逐项 `coverage`/`notes`；人工决策仍看证据数值 |

### 5.3 建议的实机只读验收脚本（后续实现者执行；本次未执行写）

1. 离线：`python -m unittest discover -s helpers/tests -p "test_diagnose.py"` 与 `test_freight.py`（fake bridge 断言 GET-only）；`runsteps`/`grow` 既有测试仍全绿（新模块不破坏导入）。
2. 只读 live：`python helpers\diagnose.py --workdir %TEMP%\cs2-diag-p0 --json`，检查：`mode:"read-only"`、`endpointsUsed[].method` 全 GET、`diagnose.json` 内 `snapshot.start/end`、`overall` 与列表；运行后立刻再 `GET /state`，确认模拟状态/速度未被本工具改变（若外部同时操作，记录为 drift）。
3. 只读 live：`python helpers\freight.py --workdir %TEMP%\cs2-diag-p0 --include-all-cargo-stops --json`，检查 inactiveCargoStops 含 4 个旧航站楼站、162296/377383–5 active、existingCargo 统计与 `/transit/lines`/`statistics` 一致、railHint 标 sampled/truncated、零 POST。
4. 桥新端点各自 fake/集成测试 + 一次 live 只读（B4 只在人工监督下调用一次并前后核对 lines/stops 计数）。
5. 记录：把两次 live 的 `diagnose.json`/`freight-preflight.json` 摘要与时间、快照帧写入 `evidence/`（另开文档/证据任务；不提交存档、不提交游戏内写结果）。

---

## 6. 参考路径（全部仓库内相对 `cs2-comayor/`，另有注明除外）

- 现有桥/助手：`bridge/CS2MCP.Bridge/RequestHandlers.cs`、`RequestHandlers.{CityData,Production,SpecializedArea,Traffic,Vehicles,Roads,Transit,Routes,Toggle,Perception,Build,Economy,Placement,MapTiles}.cs`、`HttpBridgeServer.cs`、`BridgeTransitToolSystem.cs`、`BridgeToolSystem.cs`、`BridgeGridBuilderSystem.cs`；`helpers/README.md`、`helpers/cs2_helpers/{bridge,store,mapscan,district,simstep}.py`、`docs/PLAYBOOK.md`（§1.1 只读体检、§7 已知缺口、§8 核对记录）。
- 本文作者上一交付：`docs/BENCHMARK-UPGRADE.md`（93 路由 + `/ping` 核实、P0 契约、许可证）。
- 仓库外只读史料：`cs2-feasibility/docs/V1-200k-OPTIMIZATION-20261221.md`（Hearse 5、LowMaintenance 30→0、交通 39%/瓶颈、铁路货运 0/PathfindFailed）、`cs2-feasibility/docs/HANDOFF-RETURN-TO-V1-20261221.md`、`cs2-feasibility/docs/V2-500K-LESSONS-AND-PLAN.md`、`cs2-feasibility/docs/V3-HANDOFF-20261221.md`；`cs2-feasibility/shots/_agent-helpers/*`（上游仅设计参考）。
- 本次 live 原始 GET 快照：`%TEMP%\cs2_diag_t10\*.json`（临时、不随仓库提交）；采样时间线/关键值已内嵌 §1–§2。
- 只读元数据核对：`D:\SteamLibrary\steamapps\common\Cities Skylines II\Cities2_Data\Managed\Game.dll`（13,093,376 bytes，仅按字节扫描 ASCII 类型名，未加载/修改游戏进程；候选组件名实现前仍需编译/反射验证）。

---

## 7. 一句话交接

先用现有 GET 上 `diagnose` 红黄绿 + `freight` 静态预检证明零写、能读、能标未知；按序落 6 个桥只读端点（snapshot → service → utility → industry → route preflight → toggle-impact），每个端点返回 `snapshot` + `coverage` + `null` 不编造；P1 只做前后对比与人工审批建议，永不自动执行写操作。
