<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T8-CENSUS.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T8-CENSUS.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# P0-1 四域只读 census 诊断接口（t8）实现证据

- 任务：t8 — P0-1 电网 / 有轨电车 / 公交 / 海运只读 census
- 执行者：bridge-mod-engineer
- attempt_id：98a285f8-4b00-475b-8692-2abe1389d7fc
- 日期：2026-12-23（Asia/Shanghai）
- 结论：四个只读 GET 接口已落地并 `SkipDeploy` 编译成功（exit 0，0 warning / 0 error）。**新 DLL 未部署、未重载、未调用任何新 census 路由**；运行中 live Mod 仍是 t3 构建 `E85A…5E43`，本轮对 live 只做了既有只读 GET 交叉核对，未发 POST、未改游戏/Mod/存档。新接口的实机 JSON 需在获准部署后做只读验收（见 §7）。

## 1. 源码改动

| 文件 | 变更 | SHA-256 |
|---|---|---|
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Census.cs` | **新增** 1,667 行：四域 census handler、只读 prefab/transit/模型辅助函数、provenance | `C3827FC2B02F13D654FFE284CB0F884BE26930266614788787FF508E9D28279F` |
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.cs` | `Handle` switch 增加 4 个 case（L203–211）：`/power/grid`→`GetPowerGrid`、`/tram/census`→`GetTramCensus`、`/bus/census`→`GetBusCensus`、`/seaport/census`→`GetSeaportCensus`；既有路由与 t3/t6 rail 路由未动 | `4EFCF994580F6F825726D0E829257BB281FFA70450FF0A8F5CAB06E782EC797D` |
| `cs2-comayor/bridge/CS2MCP.Bridge/HttpBridgeServer.cs` | `IsMutatingPath` 增加只读白名单（L185–187）：`if (path == "/power/grid" \|\| path == "/tram/census" \|\| path == "/bus/census" \|\| path == "/seaport/census") return false;`；既有 `/rail/*` 规则未动 | `B4845FB35E186AF52E794F1214EBDAA398D0247A78DAAC33DFC14FFB71D0133C` |

未修改任何既有 handler 业务逻辑、既有查询定义、t3/t6 rail 模块、MCP wrapper（P0-2 的 MCP 工具注册不在本任务）或构建配置。工作区 `cs2-comayor` git status 仅显示本轮与 t3/t6 的未提交源码改动；本轮新增/修改均为上表三项。

新文件关键位置：

- `GetPowerGrid` L561；`CensusScanPowerLines` L488；`CensusCountSameLayerIncident` L458。
- `CensusScanTramRoads` L1079；`GetTramCensus` L1195。
- `GetBusCensus` L1347。
- `GetSeaportCensus` L1458。
- 只读辅助：`CensusBuildingPrefabs` L255、`CensusRoadsideStopPrefabs` L306、`CensusLinePrefabs` L339、`CensusPlacedDepots` L372、`CensusPlacedBuildings` L416、`CensusStatisticCurrent`（调用既有 `GetStatistics`）、`CensusTransitStopsJson` L127 / `CensusTransitLinesJson` L139（调用既有 `ListTransitStops` / `ListTransitLines`）。

## 2. 路由与只读保证

- 四条路由均为 GET-only：handler 首行调用既有 `DiagGetOnly(request, out error)`，非 GET 返回 405；`IsMutatingPath` 对四条精确路径显式 `return false`（不扩大权限，只固定只读语义）；仍经 `HttpBridgeServer.Dispatch` 的 Host(loopback)/Origin/token 检查。
- 反射实调构建产物（`rail-surgeon-t8-selftest.log`）：`/power/grid`、`/tram/census`、`/bus/census`、`/seaport/census` 均 `IsMutatingPath=False`；`/rail/node/move*` 仍为 True；`/rail/graph`、`/rail/snap/candidates`、`/state` 仍 False；四个新 handler 与既有 rail handler 方法均存在于程序集。
- 零写审计（新文件全文 token 统计）：`SetComponentData=0`、`AddComponent=0`、`AddComponentData=0`、`RemoveComponent=0`、`DestroyEntity=0`、`CreateEntity=0`、`GetRefRW=0`、`GetRefRO=0`、`SetBuffer=0`、`AddBuffer=0`、`RemoveComponentData=0`。唯一 `GetBuffer` 为 `EntityManager.GetBuffer<Game.Net.ConnectedEdge>(node, isReadOnly: true)`（L466）。其余读取仅 `GetComponentData`、`HasComponent`、`HasBuffer`、`Exists`、`PrefabSystem.GetPrefab`、既有只读 EntityQuery 的 `ToEntityArray(Allocator.Temp)`、既有只读 handler 调用与 `BuildUtilityModel`。
- 不调用任何工具系统（`Bridge*ToolSystem`）、不排队 build、不写文件/存档/日志（仅正常 Bridge 响应）、不等待帧、不 `Thread.Sleep`。全部在 `BridgeSystem.OnUpdate` 主线程同步执行。
- 未修改既有 `/city/utility-topology`、`/city/toggle-impact`、`/transit/stops`、`/transit/lines`、`/city/statistics`、`/city/notifications`、`/city/services` 等路由的实现；只在 `Handle` 增加新 case，既有路由路径与行为保持原样。

## 3. 四域接口与数据口径

所有响应公共字段：`ok:true, readOnly:true, schema:"cs2mcp/<domain>-census-v1"（power 为 cs2mcp/power-grid-v1）, game{frameIndex,paused,cityName}, provenance{realRead[], derived[], models[]}`。`provenance.realRead` 列实读来源，`derived` 列派生算术/分类，`models` 列静态/启发式模型及其 `confidence`、`nativeFlow`/限制说明。每域另有 `warnings[]` 与 `notes[]`。

### 3.1 `GET /power/grid`（schema `cs2mcp/power-grid-v1`）

参数：

- `topology=full|summary`（默认 **full**）：full 调用既有 `BuildUtilityModel(true)`（与 `/city/utility-topology?domain=electricity&mode=full&experimental=true` 同一个静态模型），产出 islands/unassigned/sourceAdjacent；summary 用 `BuildUtilityModel(false)`，islands 为空并给出 warning。
- `domain=electricity`（缺省 electricity；其它值 400，提示 water/sewage/all 走 `/city/utility-topology`）。
- `include=lines,islands,facilities,notifications` 逗号子集，默认全开；未知 token 400。
- `bbox=minx,minz,maxx,maxz` 可选（有限数且 min<=max，否则 400）；作用于 lines/facilities/notifications/unassigned/节点来源设施；islands 仍为全局静态模型（响应 `filters.bboxAppliedTo` 明示）。
- `limit` 默认 2000，clamp 1..5000（作用于 lines/facilities 返回条数）。

响应主要字段：

- `stats`：实读 `/city/services` 的 `electricity` 原值（production/consumption/fulfilledConsumption/batteryCharge/batteryCapacity/import/export），带 `source` 与 `unitsNote:"game statistic units, not MW/MWh; batteryCharge=batteryCapacity is a city statistic only"`；解析失败为 null + warning。
- `lines[]`（实读 ECS）：扫描既有 `PlacedRoadQuery`（Edge+Curve+PrefabRef，排除 Temp/Deleted/Owner），保留运行时类型 `PowerLinePrefab` 且名称精确属于 4 个可建线路 `{High-voltage Line, High-voltage Ground Cable, Low-voltage Line, Low-voltage Ground Cable}` 的边；Marker 及其它 PowerLinePrefab 被排除并计数（`lineSummary.excludedMarkers`/`excludedOtherPowerPrefabs`）。每条输出 `entity{index,version}, prefab, carrierLayer(NetData.m_RequiredLayers.ToString()), carrierClass(high-voltage/low-voltage), from/to{node,exists,position(Node.m_Position)}, lengthMeters(Curve.m_Length), lengthRecomputed(MathUtils.Length), lengthDelta, elevationRange(Game.Net.Elevation 如存在), hasOwner:false, partOfBuilding:false, sameLayerEdgesAtStart/End(节点 ConnectedEdge 中 NetData required layers 与线同层的边数，含自身), otherSameLayerEdgesAtStart/End, deadEndAtStart/End`。
- `lineSummary`：`scannedPlacedEdges, matchedInModel, inScope, returned, truncated, prefabHistogram, carrierClassHistogram, excludedMarkers, excludedOtherPowerPrefabs`；scopeNote 明示只统计显式 placed 4 类线路，道路隐式低压 UtilityLane 由 `/city/utility-topology` 的 carriers/domainCounts 反映，不在此重复。
- `nodes[]` + `nodesSummary`：**区分“直接连接到电源的节点”**。节点来自两类真实实体：① 显式扫描到的电力线路两端 `Edge.m_Start/m_End`；② 静态模型里 producer 设施通过其 `Building.m_RoadEdge` 前滩边对应的 carrier（`model.CarrierByEdge`，UtilityLane 电力类型）的 `StartNode/EndNode`。每个节点输出 `entity, position, sourceAdjacent(bool), sources[{facility entity,prefab,enabled,capacity,output,viaFrontageEdge entity,frontagePrefab,carrierTypes,islandId}], incidentExplicitPowerLineEdges[], incidentExplicitPowerLinePrefabs[], islandIds[], confidence`。`nodesSummary` 给 total/sourceAdjacent/withExplicitPowerLine/sourceAdjacentWithExplicitPowerLine/sourceAdjacentWithoutExplicitPowerLine。**sourceAdjacent 与 islandIds 来自未验证静态模型**（producer→前滩 carrier 的关联），节点/边 ID 是真实 ECS 读取；不是原生潮流结论。
- `facilities[]` + `facilitySummary`：来自同一 `DiagUtilityModel.Facilities`（实读建筑组件库存），过滤 domain=electricity；每行 `entity,prefab,domain,kind,producer,position,enabled,inactive,optionMask,toggleSupported,employees,maxWorkers,capacity,output,wantedConsumption,fulfilledConsumption,components,source`。`facilitySummary` 给 totalInModel/producers/consumers/enabledProducers/returned；note 明示明细条数=producer+consumer，与 `/city/utility-topology summary.electricity.facilities`（仅 producer）口径不同，不混算。
- `islands[]`（仅 full&include islands）：同一模型的 electricity islands；每条 `id,domain,nodeCount,edgeCount,carrierTypes,sources[],sourceCount,enabledSources,sourceCapacity,sourceOutput,load,loadFulfilled,loadPercent,buildingsAssigned,deficitEstimate,confidence:"unverified-model",nativeFlow:false,warnings`。`islandSummary` 派生 count/withSources/withoutSources/unassignedBuildingsInScope/totalBuildingsAssignedAcrossIslands。
- `unassigned[]`（full）：模型 Unassigned 中 domain=electricity 的 `entity,prefab,role,reason,position,confidence`。
- `notifications`：实读既有 `/city/notifications`（图标），按 `Powerline Not Connected`/`Electricity Notification` 过滤；`totalPowerIcons, countsByType, returned, items`（原始 type/priority/location/target）；bbox 作用于 location；note 说明是观测到的警告图标，不是因果诊断。
- `model` 与 `provenance.models[0]`：`name:"utility-topology-static-model", confidence:"unverified-model", nativeFlow:false, graphBuilt, caveat`；caveat 明确“静态岛/容量算术/sourceAdjacent 不是潮流结论；0 出力或静态孤岛不能证明真实停电，平衡岛也不能证明稳定；本桥无原生 flow/voltage/frequency/current 数据”。响应不出现任何伪造的潮流/电压/电流数值。

**与 `/city/utility-topology` 的差异**：后者是 water/sewage/electricity 通用静态图（summary/full 由调用方选 experimental，facilities 明细与 summary 口径不同，且不列真实电力线路实体或节点级 source 关联）；`/power/grid` 专注 electricity，额外给出真实 ECS 电力线实体清单/层级/端点/同层度数/死端、真实节点与 sourceAdjacent 区分，并把同一模型输出重新带 provenance/confidence/nativeFlow 标记；没有修改或替代原端点。模型仍为同一未验证静态模型，绝不把岛算术说成潮流。

### 3.2 `GET /tram/census`（schema `cs2mcp/tram-census-v1`）

参数：`limit` 可选，clamp 1..200，默认 20，仅限制 `candidateRoads` 返回条数。

- `tracks{prefabCounts,total,embeddedTrackRoadCount,source}` + `independentTrackEdges[]`：实读 placed 非 owned `PlacedRoadQuery` 边，运行时类型 `TrackPrefab` 且名称含 `Tram`（Double/Oneway/Oneway Inside Tram Track 等）计数与实体列表；baseline 预期 0。
- `embeddedTrackRoads[]`：实读 placed 非 owned 且 prefab 带 `Game.Prefabs.RoadData` 的边 → `Game.Net.Composition.m_Edge` → `NetCompositionData.m_Flags`；识别左右侧 `CompositionFlags.Side` 的 `PrimaryTrack/SecondaryTrack/TertiaryTrack/QuaternaryTrack` 与 `PrimaryStop/SecondaryStop/TertiaryStop` 位，输出 `entity,prefab,compositionEdge,compositionFlags{general,left,right},tramTrackSides(left|right|both|none),hasTramTrack,hasTramStopFlag,leftStopFlag,rightStopFlag,source`；仅当出现这些位时列入。baseline 预期 0。限定 RoadData prefab，避免把独立 Train/Tram TrackPrefab 误算为内嵌轨。
- `stops[]`：复用既有 `ListTransitStops(limit=500)` 原始行，过滤 `type=="tram"`；每行保留 entity/type/passenger/cargo/outsideConnection/name/prefab/position/station/road/active/lines。
- `lines[]`：复用既有 `ListTransitLines(limit=200&includeStops=true)` 原始行，过滤 `type=="tram"`；保留 entity/name/number/type/isCargo/prefab/color/active/visible/schedule/stops/vehicles/passengersOnBoard/usage/lengthMeters/stopList。
- `placeableStopPrefabs[]`：`TransitStopPrefabQuery` 中 `TransportStopData.m_TransportType==Tram` 的路侧站 prefab，`name,type,transportType,passenger,cargo,locked`（live `IsLocked`）。
- `depotPrefabs[] / stationPrefabs[]`：`BuildingPrefabQuery` 中名称含 `Tram` 的建筑 prefab，再按名称是否含 `Depot` 拆分；每行 `name,type,locked,lotCells,lotMeters,cost,placementFlags`（及存在时的 depot/stop 数据）。baseline 预期 TramDepot01/Pack7-TramDepot01 未锁、TramStation* 锁定。
- `linePrefabs[]`：`TransitLinePrefabQuery` 中 `TransportLineData.m_TransportType==Tram`，带 live locked/passenger/cargo。
- `placedDepots[]`：`TransitDepotQuery` 中 prefab `TransportDepotData.m_TransportType==Tram` 的实体，`entity,prefab,transportType,position,availableVehicles,depotFlags,vehicleCapacity`；baseline 预期 0。
- `placedBuildings[]`：`PlacedBuildingQuery` 中名称含 `Tram` 的已建建筑（站/段等）。
- `candidateRoads[]`：**派生启发式，不是原生验证**。扫描 placed 非 owned RoadData 边，排除已有 tram track/stop Composition flags 的边，取 `straightness = |a−d| / MathUtils.Length(bezier) >= 0.98` 且长度 >=24m，按 straightness 降序、长度降序取 limit；每行 `entity,prefab,lengthMeters,straightness,from{x,z},to{x,z},confidence:"heuristic-derived (...); NOT a road-suitability, traffic, width, slope or native-validation result"`。`candidateRoadsMeta` 给 rule/returned/limit/scannedRoadEdges。无交通/宽度/坡度原生校验，不声称可升级。
- `statistics{PassengerCountTram}`：既有 `/city/statistics` 的 current（实读）；失败为 null+warning。
- `lockedPrefabs[]`：从 roadsideStop/depot/station/line prefab 行派生所有 live locked 名称与 category。
- `summary` 派生计数：independentTramTrackEdges/embeddedRoadsWithTramFlags/stops/lines/placedDepots/placedTramBuildings/placeableStopPrefabs/unlockedPlaceableStopPrefabs/lockedPrefabs。
- warnings：无轨/无站/无线的明确 `NO_*_IN_THIS_SNAPSHOT`；无车辆段 warning；tram upgrade/create 源码存在但未实测、census 不跑原生寻路/放置预览；candidateRoads 仅启发式。

**与 `/transit/*` 的差异**：`/transit/stops`、`/transit/lines` 是原始交通实体列表（支持 bus/tram/metro/train/airplane 过滤，不含 ship）；`/tram/census` 在其上增加 tram-only rollup、独立轨/内嵌 Composition 旗标 ECS 实读、车辆段/站/线路 prefab 的 live locked/cost/lot 表、已建建筑与启发式候选路。未新增或修改 `/transit/*`。

### 3.3 `GET /bus/census`（schema `cs2mcp/bus-census-v1`）

- `stops[]`：既有 `/transit/stops` 原始行过滤 `type=="bus"`；`summary` 派生 `stops, localStops(!outsideConnection), outsideConnectionStops, activeStops`。baseline 预期 8 = 6 本地 BusStop02 Placeholder + 2 Road Outside Connection - Oneway。
- `lines[]`：既有 `/transit/lines?includeStops=true` 原始行过滤 `type=="bus"`（含 vehicles/usage/passengersOnBoard/active/visible/schedule/stops/stopList 等）；baseline 预期 0。
- `placeableStopPrefabs[]`：`TransitStopPrefabQuery` 中 `TransportStopData.m_TransportType==Bus` 的路侧站 prefab，`name,type,transportType,passenger,cargo,locked`（live）。
- `depotCandidates[]`：`TransitDepotQuery` 中 prefab `TransportDepotData.m_TransportType==Bus` 的已建车辆段，`entity,prefab,transportType,position,availableVehicles,depotFlags,vehicleCapacity`；baseline 预期 1 个 Pack7-BusDepot01。
- `placedBusBuildings[]`：PlacedBuildingQuery 中 prefab 名含 Bus 的已建建筑。
- `depotPrefabs[] / stationPrefabs[]`：`BuildingPrefabQuery` 名称含 Bus 且分别含 Depot / Station 的 prefab，带 live `locked`、`cost`、`lotCells/lotMeters`、`placementFlags`、depot/stop 数据。
- `linePrefabs[]`：`TransitLinePrefabQuery` 中 `TransportLineData.m_TransportType==Bus`，live locked/passenger/cargo。
- `statistics{PassengerCountBus}`：既有 `/city/statistics` current。
- `lockedPrefabs[]`：从上述 prefab 行派生 live locked 列表；不传 force、不修改任何锁定。
- `summary` 派生：stops/localStops/outsideConnectionStops/activeStops/lines/placedDepots/placedBusBuildings/depotPrefabCandidates/stationPrefabCandidates/placeableStopPrefabs/unlockedPlaceableStopPrefabs/lockedPrefabs/passengerCountBus。
- warnings：无 bus 线（census only，未跑原生寻路）、无车辆段、存在 locked prefab、`PassengerCountBus` 是全市统计不是单线客流（0 不能证明无服务/非 0 不能证明某线可运营）、写路由未由本 census 调用、Auto Bus Lines 未接入。

**与 `/transit/*` 的差异**：raw `/transit/stops|lines` 不提供车辆段/站房/线路 prefab 的 live locked/cost/lot 表、已建 depot 专用清单、PassengerCountBus 汇总或 bus-only summary；`/bus/census` 只读组合这些，不改变原路由。锁定口径完全用实时 `IsLocked`（IEnableable Locked 的 HasComponent+IsComponentEnabled），不凭快照宣称“已解锁”。

### 3.4 `GET /seaport/census`（schema `cs2mcp/seaport-census-v1`）

- `lines[]`：既有 `/transit/lines?includeStops=true` 原始行过滤 `type=="ship"`；保留 entity/name/number/isCargo/prefab/active/visible/schedule/stops/vehicles/passengersOnBoard/usage/lengthMeters/stopList。注意 `/transit/lines?type=ship` 本身会 400，本 handler 读未过滤结果后自行分类。baseline 预期 2 条货线（海运货线 c2 / C1 备用），isCargo=true。
- `stops{cargo[], passenger[], outsideConnections[], other[]}`：既有 `/transit/stops` 原始行过滤 `type=="ship"` 后分类：`outsideConnection==true` → outsideConnections；否则 prefab 名含 Cargo 或 (cargo&&!passenger) → cargo；含 Passenger 或 (passenger&&!cargo) → passenger；其余 other。保留原行字段。baseline 预期 cargo 2（Integrated Cargo Ship Stop，active=true）、passenger 1（Integrated Passenger Ship Stop，active=false）、outside 5（Ship Outside Connection - Twoway）。
- `ports[]`：PlacedBuildingQuery 中 prefab 名含 `Harbor` 或 `Ferry` 的已建建筑 `{entity,prefab,position,isSubBuilding}`；baseline 预期 CargoHarbor01、Harbor01 两栋。
- `prefabs{harbors[], ferry[], seaway[], linePrefabs[], roadsideStopPrefabs[]}`：harbors/ferry 来自 BuildingPrefabQuery 名称含 Harbor/Ferry（live locked/cost/lot/placementFlags 等）；seaway 来自 NetPrefabQuery 中运行时类型名含 Waterway 或名称含 Seaway 的 prefab（name,type,locked,layers）；linePrefabs 来自 TransitLinePrefabQuery type=Ship（live locked/passenger/cargo）；roadsideStopPrefabs 来自 TransitStopPrefabQuery type=Ship（通常为空，ship 站属港口建筑内嵌站，不冒充路侧可放置站）。
- `fleet`：`vehiclesOnShipLines`（所有 ship 线 vehicles 之和）、`cargoOnBoardOnCargoLines`（cargo 线 passengersOnBoard 之和）、`onBoardSumAllShipLines`、source 说明为游戏交通面板 helper 的逐线派生合计，不是实时船舶位置列表也不是原生寻路。注意货线 `passengersOnBoard` 是游戏货运在船货值/货量口径（不是乘客）。
- `statistics{PassengerCountShip}`：既有 `/city/statistics` current（baseline 0；与货线在船货值不同口径，不混淆）。
- `lockedPrefabs[]`：harbors/ferry/linePrefabs/roadsideStopPrefabs/seaway 中 live locked 的派生列表；FerryStop01/02、FerryTerminal01、HarborComplexPassengerTerminal01 等锁定状态以实时 `IsLocked` 为准，禁 force。
- `summary` 派生：shipStops/cargoStops/cargoStopsActive/passengerStops/passengerStopsActive/outsideConnections/otherStops/shipLines/cargoLines/passengerLines/ports/harborPrefabs/ferryPrefabs/seawayPrefabs/shipLinePrefabs/lockedPrefabs/vehiclesOnShipLines/cargoOnBoardOnCargoLines/onBoardSumAllShipLines/passengerCountShip。
- `coverage`：`nativePathfind:false, passengerShipLineApiSupported:false, cargoShipLineCreateRoute:"source-present ... not exercised by this census", channelEditing:false`。
- warnings：无 ship 站/线；nativePathfind=false；客运渡轮/客船线路当前桥不支持且 Ferry/码头 prefab 可能锁定；Seaway prefab 仅列可用性/锁定，不代表可航，Python seaway A* 不在本端点；货线 on-board 为货运口径；存在 locked prefab。

**与 `/transit/*`、`/city/freight-diagnostics` 的差异**：`/transit/stops|lines` 不支持 `type=ship`（会 400），`/seaport/census` 读取未过滤结果自行分类并加港口建筑/prefab 锁定表/船队派生合计；`/city/freight-diagnostics` 是静态货运预检/建议视图，本端点是观测 census，不重复其 proposal/railProbe，也不声称 native pathfinding 或航线可运营。未改任何既有路由。

## 4. Provenance：实读 / 派生 / 未验证模型

- 每个响应顶层 `provenance.realRead[] / derived[] / models[]` 显式列出字段来源。
- 电网：`provenance.models[0]` 与顶层 `model` 明确 `confidence:"unverified-model", nativeFlow:false`；islands/unassigned/sourceAdjacent/islandIds 都标注该模型；stats/facilities/lines/nodes 实体/通知为实读或实读库存，派生统计列在 derived。没有任何原生潮流/电压/频率/电流字段被编造。
- 电车：`provenance.models[0] = candidateRoadsHeuristic, confidence:"heuristic-derived-not-native", nativeFlow:false`；其余为 ECS/prefab/既有 transit handler 实读，summary/histogram/locked 为派生。
- 公交/海运：`provenance.models = []`（无未验证模型）；实读源与派生统计分别列出；海运 `coverage.nativePathfind=false` 明示未做原生寻路。
- 所有“0”均附口径说明：电车无轨/站/线是观测计数，不代表 tram upgrade/create 失败或可用；公交 PassengerCountBus=0 不代表无公交服务；海运 PassengerCountShip=0 与货线在船货值不是同一口径；电网静态孤岛/零出力不当作潮流/停电结论。

## 5. 构建与验证

### 5.1 SkipDeploy 构建（最终一次）

```
dotnet build cs2-comayor/bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj -p:SkipDeploy=true
```

- SDK 8.0.428：`<user-home>\.dotnet\dotnet.exe`（`DOTNET_ROOT=<user-home>\.dotnet`）。
- 结果：`CS2MCP.Bridge -> ...\bin\Debug\CS2MCP.dll`；**已成功生成，0 个警告，0 个错误；exit 0**。日志 `rail-surgeon-t8-build.log`。
- 产物：`bin/Debug/CS2MCP.dll` 1,658,368 B，2026-12-23T12:25:32，SHA-256 `38178E8624C538FB7D88D80FB1D5987D7DAA022B4D358DD2D954F6B7AE2FA5B1`。**仅 Debug 构建产物，未复制到 Mods。**
- 编译期间修正：`UtilityTypes` 位于 `Game.Net`，补 `using Game.Net;`；删除未使用 stub；最终 0 warning。

### 5.2 反射自测（`rail-surgeon-t8-selftest.log`，直接加载最终 `bin/Debug/CS2MCP.dll`）

- 路由门禁：四条新 census 路由 `IsMutatingPath=False`；`/rail/node/move`、`/rail/node/move/undo` 仍 True；`/rail/graph`、`/rail/snap/candidates`、`/state` 仍 False。
- 方法存在：`GetPowerGrid`、`GetTramCensus`、`GetBusCensus`、`GetSeaportCensus`、`GetRailGraph`、`GetRailSnapCandidates`、`RailMoveNode`、`RailMoveNodeUndo` 均 present=True。
- JSON 辅助函数实测：`CensusString("type")→"ship"`、null 值→null；`CensusLong("vehicles")→2`、`"current"→60000`、缺失→null；`CensusBool("isCargo")→True`、缺失→False；`CensusRows(obj,"arr").Count→2`、非数组→0。

### 5.3 只读 live 交叉核对（旧桥既有 GET；未调用任何新 census 路由）

本轮对 live `http://127.0.0.1:8642` 只发既有只读 GET，结果与实现口径对照：

- `/state`：cityLoaded=True, paused=True, frameIndex=10406069, city=<private-city>。
- `/prefabs?category=net&query=voltage` total=7：`High-voltage Line`、`High-voltage Ground Cable`、`Low-voltage Line`、`Low-voltage Ground Cable` 均为 `type=PowerLinePrefab, locked=False`；另有 3 个 Marker 也为 PowerLinePrefab（被 4 名称 allowlist 排除）→ 证实电网类型/名称过滤依据。
- `/prefabs?category=net&query=Tram` total=3：`Double Tram Track`、`Oneway Tram Track`、`Oneway Tram Track - Inside`，均 `type=TrackPrefab` → 证实 tram 独立轨过滤依据。
- `/prefabs?category=building&query=Bus` total=12：BusStation01/02/03、Pack7-BusStation01/02/03、RS_BusStation01(+Sub01)、BusDepot01、Pack7-BusDepot01、BusDepot01 Extra Garage、BusStation02 Services；其中 Pack7-BusStation03 LOCKED，其余未锁 → 证实 Bus building prefab 表及 locked 实读来源。
- `/transit/stops?limit=500`：total=32（airplane 4, bus 8, ship 8, train 12）。bus 8 = 6×BusStop02 Placeholder(本地, active) + 2×Road Outside Connection - Oneway(outside)；ship 8 = 2×Integrated Cargo Ship Stop(active, cargo=True, passenger=False, station CargoHarbor01) + 1×Integrated Passenger Ship Stop(active=False, passenger=True, station Harbor01) + 5×Ship Outside Connection - Twoway(outside=True) → 与 `/seaport/census` 分类规则、`/bus/census` 本地/外联计数一致。
- `/transit/lines?limit=20`：total=4：train 货线 2 条 + ship 货线 2 条（`141578:1 海运货线 c2` vehicles=1 onBoard=60000；`141579:1 海运货线 C1 备用` vehicles=1 onBoard=0，均 cargo=True）；无 bus/tram → 与 census 过滤依据一致（注意 raw 行 stops 字段与 t7 报告里的摘要口径可能不同，本 census 原样输出 raw 行，不重算）。
- `/city/services` electricity：production=21844941, consumption=289740, fulfilledConsumption=253729, batteryCharge=56000000, batteryCapacity=56000000, import=0, export=20616331 → `/power/grid stats` 直接透传这些实读值。
- `/city/statistics?type=PassengerCountBus|PassengerCountTram|PassengerCountShip`：current 均为 0 → census `statistics` 实读来源；同时 warning 明示这些是全市统计，不能单独证明服务/运营状态。

以上只读 GET 未发 POST、未改游戏状态；live 仍 paused=true frame 10406069。新 census handler 的响应尚未在实机执行。

## 6. 源码审计摘要

- 新文件 1,667 行；写 API token 计数全 0；`GetBuffer` 唯一一处带 `isReadOnly: true`；10 处 `ToEntityArray(Allocator.Temp)` 均来自既有只读 query 属性（PlacedRoadQuery、BuildingPrefabQuery、TransitStopPrefabQuery、TransitLinePrefabQuery、TransitDepotQuery、PlacedBuildingQuery、NetPrefabQuery）。
- 既有查询属性来自 `RequestHandlers.Build.cs` / `Transit.cs` / `Vehicles.cs` 等；新文件未创建 EntityQuery、未调用工具系统、未使用 `World` 写入 API。
- 修改的既有文件仅 `RequestHandlers.cs` 增加 4 个 case、`HttpBridgeServer.cs` 增加 1 行只读白名单；既有 rail 路由/白名单保留，既有 census 外路由兼容。
- 未改 `cs2-comayor` 之外的 MCP wrapper；P0-2（MCP 工具封装与基线固化）按规格不属于本任务。

## 7. 未做 / 运行时验证边界

- **未部署**新 Debug DLL/PDB（live 仍为 t3 构建 `E85A11FA5FAB2C36FCBFBFE77D184A61DE3F1C33461BF71BB829EE87F2595E43`，LastWrite 2026-12-23T11:49:30；构建后核对未变）。未重启/重载游戏或 Mod；未调用 `/power/grid`、`/tram/census`、`/bus/census`、`/seaport/census` 实机；未发 POST。未做新备份（本轮无部署、无写入）。
- 因此新接口的真实 JSON 形状、字段值、延迟与边界行为仍需获准部署后的只读验收：
  1. `/power/grid` 实机应与 `/city/utility-topology?domain=electricity&mode=full&experimental=true` 的 facilities/islands/carriers 对账（facility 明细 27=14 consumer+13 producer；islands 预期 15；unassigned 4；carriers HighVoltageLine 286/LowVoltageLine 563 来自模型 domainCounts，不要求与显式 lines 69+3 相同——口径不同已写明）；`/power/grid` 默认 topology=full 会在单次 handler 内运行与 utility-topology full 相同的静态模型扫描，实际延迟/超时风险未实机测量；若接近 10s 主线程超时，可先调用 `topology=summary` 或由后续任务优化模型复用。
  2. `/tram/census` 实机预期 tracks=0、embeddedTrackRoads=0、stops=0、lines=0、placedDepots=0、placeableStopPrefabs 4（仅 Integrated Tram Stop unlocked）、TramStation* locked、TramDepot01/Pack7-TramDepot01 unlocked；candidateRoads 数量依赖实际路网，仅启发式。
  3. `/bus/census` 实机预期 stops=8（local 6/outside 2/active 8）、lines=0、depotCandidates=1（Pack7-BusDepot01）、placedBusBuildings=1、PassengerCountBus=0、placeableStopPrefabs=10 全 unlocked（以实时 IsLocked 为准）；depot/station prefab 列表应覆盖 12 个 Bus building prefab（含 locked Pack7-BusStation03）。
  4. `/seaport/census` 实机预期 ship stops 8（cargo 2 active、passenger 1 inactive、outside 5）、ship lines 2（均 cargo）、ports 2（CargoHarbor01、Harbor01）、fleet vehiclesOnShipLines=2、cargoOnBoardOnCargoLines=60000、PassengerCountShip=0；harbors 列表数量（t7 约 27）与 seaway prefab 列表需实机核对；FerryStop/Terminal/HarborComplexPassengerTerminal locked 状态以实时 IsLocked 为准。
  5. 本次未对既有路由做回归 POST；只读 GET 已确认 live 既有路由仍正常响应（`/state`、`/prefabs`、`/transit/stops`、`/transit/lines`、`/city/services`、`/city/statistics`）。编译保证既有路由 switch 未被删除/改名，但完整回归需在部署后由验证任务执行。
- 未做真实潮流/船舶运营/公交运营/tram 升级验证；census 只报告观测与既有未验证静态模型，不构成任何可运营/可升级/可建线保证。

## 8. 证据文件

- `cs2-feasibility/evidence/rail-surgeon-t8-build.log`（最终构建输出）
- `cs2-feasibility/evidence/rail-surgeon-t8-selftest.log`（最终构建产物反射门禁/方法/解析自测）
- `cs2-feasibility/evidence/RAIL-SURGEON-T8-CENSUS.md`（本文件）
