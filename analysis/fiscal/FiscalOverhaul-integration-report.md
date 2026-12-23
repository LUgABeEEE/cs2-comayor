# Fiscal Overhaul v1.3.3 × CS2MCP 桥接入报告

日期：2026-12-22（Asia/Shanghai）
角色：fiscal-reverse（逆向/控制接口助手）
范围：只读逆向 + 新增桥文件 `bridge/CS2MCP.Bridge/RequestHandlers.ModFiscal.cs`；未改 CS2MCP 其他源码、未改游戏/mod 文件、未操作游戏进程。

---

## 1. 证据与样本标识

| 项 | 值 |
|---|---|
| 目标程序集 | `<user-home>\AppData\LocalLow\Colossal Order\Cities Skylines II\.cache\Mods\pdx_mods\166297_9\FiscalOverhaul.dll`（209,920 B） |
| SHA-256 | `AE9884B6E8CB2B0E55F4785B8536CEC5C19DFF4AD40B5D67BF1EDD1203346EAD` |
| AssemblyName | `FiscalOverhaul, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null` |
| 目标框架 | net48（反编译 csproj）；宿主桥 net472 |
| 同目录资产 | `FiscalOverhaul.mjs`(68KB UI bundle)、`.css`、`FiscalOverhaul_win_x86_64.dll`(185KB)、`.pdb`、跨平台 so/bundle |
| 游戏日志 | `...\Logs\FiscalOverhaul.Mod.log` 2026-12-22 10:33–10:34：TaxEngine decision **Engine**、vanilla TaxSystem disabled；TaxHappiness running（vanilla CitizenHappinessSystem disabled）；TaxHomeChoice running（vanilla HouseholdFindPropertySystem disabled）；DemandTaxView ok；District service budgets restore pass 0 overrides；TaxBooking 月账（Residential/Commercial/Industrial/Office 收入分别 1518760 / 10552876 / 20130743 / 3389236） |
| 反编译中间产物 | `analysis\fiscal\decompiled\`（ilspycmd 9.1，`-p` 整工程）、`analysis\fiscal\types.txt`、`decompile.log` |
| 编译校验产物 | `analysis\fiscal\build\CS2MCP.check.dll`（1,231,360 B，Roslyn csc，`-langversion:9.0`，exit 0；包含桥全部 *.cs + scout 的 ModHost/路由） |

### 1.1 设置文件
- `<user-home>\AppData\LocalLow\Colossal Order\Cities Skylines II\ModsSettings\` 仅见 `C2VM.TrafficToolEssentials`、`Placemaker`、`RoadBuilder`，**无 FiscalOverhaul 配置目录/文件**（设置仍为默认值）。
- `Setting`（`[FileLocation("FiscalOverhaul")]`，继承 ModSetting）：`EnableBudgetChart=true`、`EnableDistrictBudget=true`、`EnableServicesTable=true`、`EnableSimulationChanges=true`、`EnableDensityTaxes=true`、`EnableDistrictServiceBudget=true`、`RunOnUntestedGameVersion=false`、`DensityTaxOffsets=""`、Tab 配色等。设置经 `AssetDatabase.global.LoadSettings` 加载，由 Mod 的私有静态回调即时应用到各系统。
- 桥不读取/修改 mod 私有 `Setting` 实例；状态接口只报告从公开 API 推导的**生效状态**（Mode/DensityTaxState.Enabled/IsCharged/Applies/TaxSystem.Enabled）。

### 1.2 是否存在官方/内部 HTTP、IPC 或文件接口
**没有。** 证据：
- 类型清单（83 个类，`types.txt`）无任何 HTTP/socket/命名管道/文件轮询控制器；System 均为 `GameSystemBase`/`UISystemBase`。
- `FiscalOverhaul.mjs` 中 `fetch(`、`XMLHttpRequest`、`WebSocket` 计数均为 0；UI 通过游戏内置 Colossal UI 绑定层 `window["cs2/bindings"]` 发 `trigger(...)`（如 `setTaxRate`、`clearTaxRate`、`resetDistrictTaxRates`、`setDistrictServiceBudget`、`setDensityTax`、`setDistrict`、`setSpan` 等），读取通过 RawValue/Value binding（`taxRates`、`history`、`districtServiceBudgets`、`servicesTable` 等）。
- 这些 binding 由 `UISystemBase.AddBinding` 注册在游戏 UI 消息层，没有对外可调用入口；从另一个 mod 订阅/触发需要伪造 Colossal UI binding 客户端，非稳定接口。**直接反射读取 mod 已注册到同一 World 的公开 System/静态公开 API 是最小可用路径。**

---

## 2. Fiscal Overhaul 关键公开 API（已证实）

命名空间：系统/状态/UI 在 `FiscalOverhaul`；纯逻辑在 `FiscalOverhaul.Logic`；`TaxRateResolver`（struct）与 `TaxKeyResolver` 在 `FiscalOverhaul`。

### 2.1 持久化税率存储
- `FiscalOverhaul.TaxRatesSystem : GameSystemBase, IDefaultSerializable, ISerializable`
  - `TaxRateTable Rates { get; }`（public）— 唯一税率存储：城市密度偏移 + 区/outside 覆盖。
  - `ISerializable.Serialize/Deserialize` 格式版本 3；随存档保存/恢复；`OnGameLoadingComplete` 调用 `PruneDistricts` 清理已不存在区；`SetDefaults` 可用 `Setting.DensityTaxOffsets` 模板 seed 密度偏移。
  - 注册：`updateSystem.UpdateAt<TaxRatesSystem>(SystemUpdatePhase 12)`。
- `FiscalOverhaul.Logic.TaxRateTable`（sealed，非 ECS 组件，纯 C# 字典 `Dictionary<(TaxType,int zone,int key,int area,int areaVersion),int>`）
  - `enum AreaKind { City=0, District=1, Outside=2 }`；`FormatVersion=3`，`RateGuard=100`。
  - `List<TaxRateEntry> Entries()`（public）：每行 `Type(TaxType) / Zone / Key / Area / AreaVersion / Value`；`TryGet(type,zone,key,area,areaVersion,out value)`；`Get(...)`；`Set(...)`；`Remove(...)`；`Count`。
  - `TaxRateEntry`：`IsCity`（Area==0&&AreaVersion==0）、`IsOutside`（Area==-1&&AreaVersion==0）。
  - **不是 ECS Component**：没有 `IComponentData`；桥不能靠 EntityQuery 读，必须拿到该对象。
- 枚举：
  - `TaxType { Density=0, District=1, ZoneRate=2, ResourceRate=3 }`（`District=1` 为旧式，写入 switch 不支持）
  - `TaxZone { Residential=0, Commercial=1, Industrial=2, Office=3 }`
  - `Density { Low=0, Medium=1, High=2 }`
- 行语义（来自 `TaxRateModel.SetDistrictValue/DistrictZoneRate/DistrictItemRate/DistrictDensityRate/DistrictDeltas`）：
  - `ZoneRate`（zone, key=0）：区级整区税率**绝对值**；等于城市同区税率时 mod 自动移除覆盖。
  - `ResourceRate`（zone, key）：`key=0..4`（Residential=job level）或 `0..40`（Commercial/Industrial/Office=资源索引，`EconomyUtils.GetResourceIndex(resource)`）；存储值是**相对区 ZoneRate 的偏移**；对外“项目有效率”= `Clamp(DistrictZoneRate + offset, ItemMin/Max, limits)`。
  - `Density`（zone, key=density）：城市行（area=0,0）是全市密度偏移；区行是区级密度偏移绝对值；有效值优先区行否则城市行。支持组合：Residential 全部；Commercial/Office 仅 Low/High；Industrial 仅 Low（`DensityTaxTable.IsSupported`）。范围 -5..10。
  - 范围：`TaxRateTable.RangeOf` ZoneRate/ResourceRate [-100,100]；实际 UI/模型 clamp 使用 `TaxLimits`（`TaxRateResolver.LimitsFrom(TaxParameterData)`：ZoneMin/ZoneMax[4]、JobLevelMin/Max、ResourceMin/Max）。
  - 存储粒度：**按 district Entity(index,version)**，不是按名字；`outside` 为 (area=-1, version=0)；地区合并/删除后由 `PruneDistricts` 处理。
- `FiscalOverhaul.Logic.TaxLimits`：public 字段 `int[] ZoneMin/ZoneMax`(4)、`JobLevelMin/Max`、`ResourceMin/Max`；`Wide()` 全 -100..100。
- `FiscalOverhaul.TaxRateResolver`（**注意命名空间是 FiscalOverhaul，不是 .Logic**）
  - `public static int[] CityRates(TaxSystem taxSystem)` → `taxSystem.GetTaxRates().ToArray()`（92 项：`rates[0]` 基础、`rates[1+zone]` 区增量、`rates[5+k]/[10+k]/[51+k]` 项偏移）。
  - `public static TaxLimits LimitsFrom(TaxParameterData p)`。
- `FiscalOverhaul.Logic.TaxRateModel`：`CityZoneRate(rates,zone)=rates[0]+rates[1+zone]`、`CityItemRate`、`DistrictZoneRate`、`DistrictItemRate`、`DistrictDensityRate`、`DistrictDeltas`、`DistrictDensityRates`、`IsValidKey`、`SetDistrictValue`、`ClearDistrictValue` 等（纯静态，无状态）。
- `FiscalOverhaul.DensityTaxState`（public static，全局门面，包装 TaxRatesSystem.Rates）
  - `static DensityTaxTable Table { get; }`（`.Rates` 即上述 TaxRateTable）
  - `static bool Enabled { get; }`、`static bool IsCharged { get; }`、`static int Version { get; }`
  - `static int[] Snapshot()`（12 格有效偏移）、`static void ClearAll()`、`static void SetEnabled(bool)`、`static int[] ...`
  - `static bool SetDistrictValue(TaxType type, TaxZone zone, int key, int area, int areaVersion, int value, int[] cityRates, TaxLimits limits)` — **UI 写入口**：`TaxRatesUISystem.SetTaxRate`（binding `fiscalOverhaul.setTaxRate`）在调用方校验后正是调用它（area=0,0 时改走 `DensityTaxState.Set(zone,density,offset)`）。成功返回 true，Version++。
  - `static bool ClearDistrictValue(TaxType type, TaxZone zone, int key, int area, int areaVersion)` — `clearTaxRate` binding 调用；`static int ClearDistrict(area, areaVersion)` — `resetDistrictTaxRates`；`static int Set(zone,density,offset)` — 城市密度偏移 `setDensityTax`。

### 2.2 税务引擎
- `FiscalOverhaul.TaxEngineSystem : GameSystemBase`（UpdateBefore TaxSystem，Phase 12）
  - public `TaxBookingLedger Ledger { get; }`、`TaxEngineMode Mode { get; }`（`Vanilla=0/Engine=1/Blocked=2`）、`TaxEngineWarning Warning { get; }`（`None=0/Incompatible=3`）、`long RateSignatureNow { get; }`、`void ApplyMode()`、`void SetSettings(Setting)`。
  - `OnUpdate` 读 `DensityTaxState.Table.Rates` 构建 `TaxRateResolver`，对 Residential/Commercial/Industrial 税收 payer 按 `EffectiveTaxRate.Compute(baseRate, densityAdjustment, districtAdjustment, min,max, untaxedIncome)` 计算；`Mode!=Engine` 时清空 ledger 并 return。
- `FiscalOverhaul.Logic.TaxBookingLedger`
  - `bool IsEmpty`、`bool Settled(long signature)`、`long VanillaMonthly(TaxZone zone)`、`void Monthly(TaxZone zone, out long district, out long densityPositive, out long densityNegative)`、`void CellMonthly(int cell, out long taxableIncome, out long density)`、`Add*/BeginFrame/Clear`。16 帧环形 × 4 zone；12 个 density cell（zone*3+density）。
  - `TaxBookingSystem`（UpdateAfter CityServiceBudgetSystem，Phase 9）在 Engine 模式下把 ledger 月账写回 `CityServiceBudgetSystem` 的收入/补贴行（Residential→Income 0/Expense 0；Commercial→1/6；Industrial→2/7；Office→11/8）。`settled=false` 表示窗口混用旧/新税率（日志头原文）。
- `TaxBookingLog` 仅日志格式化；`TaxHappinessSystem`/`TaxFindPropertySystem`/`DemandTaxViewSystem` 为行为替换，不提供需读取的独立业务数据（`DemandTaxViewSystem.Active` 可读）。

### 2.3 历史/预算/服务成本
- `FiscalOverhaul.DistrictBudgetSystem : GameSystemBase`（UpdateAfter TaxSystem，Phase 12；间隔 8192 frames）
  - public `IEnumerable<Entity> Areas`、`ServiceColumns ServiceColumns`、`bool TryGetHistory(Entity district, out DistrictHistory history)`、`bool TryGetServiceWeights(Entity district, out ServiceWeightHistory weights)`、`float[] LiveValues(Entity district)`（16 槽）。
  - 仅在设置 `EnableBudgetChart && EnableDistrictBudget` 时 `Sample()`；内部字典 `Dictionary<Entity, DistrictHistory>` / `Dictionary<Entity, ServiceWeightHistory>`；随存档序列化。
  - `FiscalOverhaul.Logic.DistrictHistory`：最多 1152 个样本，每样本 16 float；`Series(slot)`、`ToFlat()`。
  - **槽位映射**（`DistrictBudgetMath.Spread` + `DistrictIncomeSources={0,1,2,11,4,13,3,6,12,9,10}`、`DistrictExpenseSources={0,6,7,8,5}`）：
    - 0..10 收入：TaxResidential、TaxCommercial、TaxIndustrial、TaxOffice、FeeElectricity、FeeWater、FeeHealthcare、FeeEducation、FeeGarbage、FeePublicTransport、FeeParking
    - 11..15 支出：SubsidyResidential、SubsidyCommercial、SubsidyIndustrial、SubsidyOffice、ServiceUpkeep
  - `ServiceWeightHistory`：`Count / TagAt(i) / At(i) / ForTag(tag)`，每样本 float[] 服务权重（与 `ServiceColumns.Names` 对齐）。
- `FiscalOverhaul.ServiceUpkeepSystem : GameSystemBase, ISerializable`（间隔 8192，offset 4096）
  - public `ServiceColumns Columns`、`ServiceWeightHistory History`、`float[] LiveWeights()`、`List<int> ColumnOrder()`。
  - `LiveWeights` 按 `CollectedCityServiceBudgetData` prefab 顺序调用 `CityServiceBudgetSystem.GetEstimatedServiceBudget`；`History` 记录每统计采样的权重。
  - `FiscalOverhaul.Logic.ServiceUpkeepSplit.Split(long total, IReadOnlyList<double> weights)`（public static）：按权重最大余数法拆分 `|ExpenseSource.ServiceUpkeep|`；`ServiceUpkeepSystem`/`BudgetHistoryUISystem` 用它生成每项服务月成本序列。
- `FiscalOverhaul.BudgetHistoryUISystem`（UI Phase 22，**仅当 Economy 面板 active 时才构建 binding 数据**）：`WriteHistory` 展示城市/区两种视图；城市级月序列来源 `CityStatisticsSystem.GetStatisticArray((StatisticType)2 收入 / 3 支出, param).m_Value`，`BudgetHistoryMath.MonthlyRates`（每样本 ×32，32 samples/月），`WithLiveNow` 追加 `CityServiceBudgetSystem.GetIncome/GetExpense` 实时值；服务成本行取 `expense[(int)ExpenseSource.ServiceUpkeep]`（索引 5，已用 ilspy 确认 `ExpenseSource` 顺序）按权重拆分；区视图直接用 DistrictHistory 16 槽 + `LiveValues`。该 System 的 Write 方法私有且需要 `IJsonWriter`，**桥不复用其绑定输出**，而是直接读公开 system 数据并复刻其只读数学。
- `FiscalOverhaul.DistrictServiceBudgetSystem : GameSystemBase, ISerializable`（UpdateAfter CityServiceEfficiencySystem，Phase 9）
  - public `DistrictServiceBudgetTable<Entity> Table`、`bool Applies`、`NativeHashMap<ServiceDistrictKey,int> GetOverrides()`、`int Set(string service, bool isOutside, Entity district, int budget)`、`void ResetAll()`、`bool IsKnownService(string service)`、`Entity ResolveService(string service)`、`string ServiceKey(Entity service)`。
  - `DistrictServiceBudgetUISystem` binding `fiscalOverhaul.setDistrictServiceBudget` 的 `SetBudget` 正是解析区名后调用 `m_Store.Set(text, isOutside, entity, budget)`。**预算 0 = 清除覆盖；>0 被 clamp 到 50..150。** service 名来自 `PrefabSystem.GetPrefabName(CollectedCityServiceBudgetData entity)`；district 为 `Entity`，outside 用 `Entity.Null` 作 key。
  - `DistrictServiceBudgetTable<T>.ToEntries()` 返回 Entry{Service,IsOutside,District,Budget}；`TryGet(service, area, out budget)`。
  - `DistrictServiceUpkeepSystem` 根据覆盖与城市预算实际改写服务维护费（日志 `District service budgets: restore pass (... 0 overrides stored)`），`EnableSimulationChanges && EnableDistrictServiceBudget && HasAny` 时才生效。
- ECS 组件：除系统自身序列化数据外，**mod 没有专门暴露供外部读写的自定义 IComponentData/IBufferElementData 类型**（类型清单无此类）；数据都在 System 的托管字段里，通过上列 public 成员访问。

---

## 3. 现有桥能力 vs 缺口

| 能力 | 现状（改写前） | 缺口 / Fiscal 接入后 |
|---|---|---|
| 城市级税率读/写 | `RequestHandlers.Economy.cs` `GetTaxes()`（`TaxSystem.GetTaxRate(area)`、`GetTaxRateRange`、allowedRange），`HandleSetTax` `TaxSystem.SetTaxRate` | 只有 4 个城市整区税率；看不到 Fiscal 的 district/outside ZoneRate 覆盖、ResourceRate 行、Density 偏移/门控；Engine 模式下 `TaxSystem` 被禁用但仍可读值，真实征收由 Fiscal 引擎计算（`EffectiveTaxRate` 叠加 density/district delta） |
| 资源税率 | `ResourceTax.cs`：`TaxSystem.GetIndustrialTaxRate` / `SetIndustrialTaxRate`（只工业资源） | 不能设置某区/outside 的 Commercial/Industrial/Office 资源税率；不暴露 Fiscal 的 ResourceRate 覆盖偏移 |
| 预算 | `GetBudget()`：`CityServiceBudgetSystem` 的 income/expense/total/balance（实时） | 无历史序列；无 Fiscal ledger（district/density 分解）；无 district 级预算样本 |
| 服务预算 | `GetServiceBudgets()` / `HandleSetServiceBudget()`：城市级 50–150% | 无区级服务预算覆盖读/写（Fiscal `DistrictServiceBudgetTable`） |
| 服务成本拆分 | 无 | 新增 `serviceUpkeep`（城市权重、历史样本、按权重拆分的估算月成本）与 district `serviceWeights`/历史 |
| 地区列表 | `/districts` 只有 index/version/中心/策略数（无名称） | Fiscal 端点按渲染名解析并回显名称/键 |
| 密度税 | 完全不可见 | 只读：`densityTax.enabled/charged/cityOffsets[12]`、分区 `densityRates[12]`、覆盖与有效值 |

---

## 4. 接入方案与实现（已落盘）

文件：`<repo>\bridge\CS2MCP.Bridge\RequestHandlers.ModFiscal.cs`（新增，partial `RequestHandlers`，约 2317 行 / 124KB）
入口：`private BridgeResponse HandleFiscal(BridgeRequest request)`；由 bridge-scout 在 `RequestHandlers.Handle` 按 `/fiscal/*` 分流（反射按方法名，缺方法 503，不硬依赖）。
**未改** `RequestHandlers.cs`、`csproj` 或其他现有文件；路由/方法策略（`ModRoutePolicy`）由 bridge-scout 写入。

技术选型：**运行期反射**，不添加编译引用。
- 不引用 FiscalOverhaul.dll：mod 缺失/未启用时桥仍可正常加载；Game DLL net472 vs mod net48 无强绑定；避免 csproj 改动与加载顺序问题。
- 反射全部在调用时进行（无静态构造/字段初始化触碰外部程序集）；先 `AppDomain.CurrentDomain.GetAssemblies()` 按简单名 `FiscalOverhaul` 找已加载程序集，再 `World.Systems` 按 `Type.FullName` 找已注册系统（**不调用** `GetOrCreateSystemManaged` 创建 mod 系统）。
- 异常全部在 `HandleFiscal` 捕获并转为结构化 JSON：`FiscalModException`→对应 HTTP；`MissingMember/Method`→503 `MOD_INCOMPATIBLE`；`ArgumentException/FormatException`→400 `BAD_REQUEST`；其余→500 `FISCAL_ERROR`；不向基础桥抛出。

### 4.1 端点清单

**只读（GET 白名单；bridge-scout 已加入 `ModRoutePolicy.s_ReadOnlyExternalModRoutes`）**

| 路径 | 说明 |
|---|---|
| `GET /fiscal/status` | mod 是否加载/版本/位置、期望类型与系统是否注册、是否在城市中、生效状态（Engine Mode/Warning、Density enabled/charged、TaxSystem.Enabled、DistrictServiceBudgets.Applies）、写能力与契约。mod 缺失时 **HTTP 200** + `ok:false, loaded:false, error:{code:"MOD_NOT_LOADED"}`（状态查询本身成功）。 |
| `GET /fiscal/summary` | 一次快照：`mod`、`data.{engine,taxes,budget,serviceUpkeep,districtServiceBudgets,districts}`，`sectionErrors` 容错；任一可选子系统异常只影响该 section。 |
| `GET /fiscal/tax-rates[?district=...]` | 城市税率向量解读（cityBaseRate、cityZoneRates 4 区、vanillaReportedTaxRates、limits、densityTax 12 格）、原始 `entries`、`overrides`；带 `district` 时附该区 `effective`。 |
| `GET /fiscal/district?district=<name\|index:version\|outside>` | 该区原始 overrides、有效 `zoneRates`、`densityRates[12]`、`itemRates`（Residential 5 项/其余 41 项：districtItemRate/cityItemRate/hasDistrictOverride）、`history`（16 槽样本序列 + live 末值）、`serviceWeights`（最新权重+列名）。 |
| `GET /fiscal/service-budgets` | `districtServiceBudgets.{available,applies,overrideCount,entries[{service,district,isOutside,budgetPercent}]}` + `cityServiceBudgets[{name,budgetPercent,efficiencyPercent,estimatedUpkeep,buildings}]`。 |
| `GET /fiscal/history[?district=...]` | 带 `district`：该区 16 槽历史与服务权重；不带：Fiscal `engine`（Mode/Ledger 月账/密度 cell）+ 城市 `serviceUpkeep`（列、实时权重、历史样本数/最后 tag/权重、按 `ServiceUpkeepSplit.Split` 估算月维护费）+ 各区历史样本数。 |

**写（POST-only；桥路由层对非白名单 `/fiscal/*` 要求 POST，handler 内再防御一次：GET 调用返回 405 `POST_REQUIRED`）**

| 路径 | 参数 | 说明 |
|---|---|---|
| `POST /fiscal/district-tax/set` | `district`, `zone`, `type=zone\|item\|density`(默认 zone), `key`, `value`, `dryRun`(默认 true), `confirm`(默认 false), `verify`(默认 true), `rollback`(默认 false) | 调 `DensityTaxState.SetDistrictValue` 设置区/outside 税率；返回 before/afterExpected/after/previousState。 |
| `POST /fiscal/district-tax/clear` | 同上（无 value）+ `dryRun/confirm/verify/rollback` | 调 `ClearDistrictValue` 清除指定覆盖，恢复继承父级税率。 |
| `POST /fiscal/district-tax/restore` | `district,zone,type,key,hadOverride,rawValue,dryRun,confirm,verify` | 用 `previousState.{hadOverride,rawValue}` 精确恢复原行；ResourceRate 自动按当前区 ZoneRate 还原偏移。 |
| `POST /fiscal/district-service-budget/set` | `service`, `district`, `percent`, `dryRun/confirm/verify/rollback` | 调 `DistrictServiceBudgetSystem.Set`；percent≤0 清除，>0 clamp 50..150。 |
| `POST /fiscal/district-service-budget/restore` | `service,district,hadOverride,budgetPercent,dryRun,confirm,verify` | 用 `previousState` 恢复服务预算覆盖。 |

参数来源：query string 与 body 合并（JSON object body 或 `a=b&c=d` 表单；**query 优先**；数值/布尔从 JSON 标量转字符串）。`district` 解析顺序：`outside` → `index:version`（必须为存活的 `District` 且无 Deleted/Temp）→ 渲染名称精确不区分大小写匹配（多个匹配返回 409 `DISTRICT_NAME_AMBIGUOUS` 并列出候选 key；无匹配 404）。

#### 写安全契约（两种写操作统一）
1. 仅 POST。
2. `dryRun` 默认 `true`：只做本地模拟并返回 `before/afterExpected/wouldChange/appliedValueParameter/clamped`，**不触碰 mod**。
3. 真实写入必须同时 `dryRun=false` 且 `confirm=true`；只给 `dryRun=false` 返回 400 `CONFIRMATION_REQUIRED`，不写。
4. 写入调用的是 mod **public** 入口（与其 UI binding 同一方法），不写任何私有字段/不绕过校验；输入在桥侧先做范围/枚举/支持组合校验（值仍由 mod 内部再 clamp；返回 `clamped` 与 `appliedValueParameter`）。
5. 写入后重新读取实时表（`Entries()`/`TryGet`）做读回：`verified` = API 返回成功 && 实际 raw 行等于期望行（覆盖存在性+rawValue）&& 实际有效值等于期望有效值（`verify=true` 时）。响应含 `rawRowMatchedExpected`、`effectiveRateMatchedExpected`、`after`、`previousState`。
6. `rollback=true`：写入+验证后立即恢复原行（原先无覆盖→`ClearDistrictValue`；原先有→按原 raw 值/偏移 `SetDistrictValue`）并再次读回校验，返回 `rolledBack/restoreVerified/restoredState`；恢复失败返回 500 并保留 `previousState` 供 `/restore`。
7. 幂等：目标状态与现状 raw 行一致时不再调用写 API，返回 `applied:false, changed:false, verified:true`（`dryRun` 下 `wouldChange:false`）。
8. 恢复失败/校验失败：HTTP 500 + 结构化 `error.code`（`VERIFICATION_FAILED`/`ROLLBACK_FAILED`/`RESTORE_VERIFICATION_FAILED`），响应仍带完整状态供排查。

### 4.2 JSON 响应摘要（写入示例）

`POST /fiscal/district-tax/set?district=DistrictName&zone=Commercial&type=zone&value=12&dryRun=true`（预览）：
```json
{
  "ok": true,
  "operation": "set",
  "dryRun": true,
  "applied": false,
  "changed": false,
  "verified": null,
  "rolledBack": null,
  "modVersion": "1.0.0.0",
  "engineMode": "Engine",
  "densityTaxCharged": true,
  "district": { "key": "123:1", "name": "DistrictName", "index": 123, "version": 1 },
  "zone": "Commercial",
  "type": "ZoneRate",
  "key": 0,
  "requestedValue": 12,
  "appliedValueParameter": 12,
  "clamped": false,
  "before": { "hasOverride": false, "rawValue": null, "effectiveRate": 10 },
  "afterExpected": { "hasOverride": true, "rawValue": 12, "effectiveRate": 12 },
  "wouldChange": true,
  "writeApi": "FiscalOverhaul.DensityTaxState.SetDistrictValue (public static; same entry point as the mod's TaxRatesUISystem binding)",
  "note": "for type=zone, value is the absolute district zone rate; ...",
  "message": "dry run only: nothing was written. Re-send with dryRun=false&confirm=true to apply."
}
```
真实应用（`POST` + `dryRun=false&confirm=true[&rollback=true]`）在同结构上追加：
```json
{
  "applied": true, "changed": true, "verified": true,
  "rawRowMatchedExpected": true, "effectiveRateMatchedExpected": true,
  "after": { "hasOverride": true, "rawValue": 12, "effectiveRate": 12 },
  "previousState": { "hadOverride": false, "rawValue": null, "valueToPassForResourceRestore": null, "restoreEndpoint": "/fiscal/district-tax/restore" },
  "rolledBack": null, "restoredState": null, "rollbackVerified": null
}
```
`/fiscal/summary` `data` 主要字段：
- `engine`: `{available, mode, warning, rateSignatureNow, ledger:{isEmpty,settled,note,monthly:{Residential:{districtRevenueDelta,densitySurcharge,densitySubsidy,vanillaIncome},...},densityCells:[{cell,zone,density,supported,taxableIncomeBooked,densityTaxBooked}]}}`
- `taxes`: `{cityBaseRate, cityZoneRates:{Residential,Commercial,Industrial,Office}, vanillaReportedTaxRates, limits:{zoneMin{},zoneMax{},jobLevelMin,jobLevelMax,resourceMin,resourceMax,densityMin,densityMax}, densityTax:{enabled,charged,cityOffsets:[{zone,density,key,offset,supported,charged}]}, tableIsTaxRatesStore, rawRowCount, cityDensityEntries[], overrides[{type,zone,zoneIndex,key,areaKey,areaIndex,areaVersion,areaKind,value}], overrideCount}`
- `budget`: `{note,totalIncome,totalExpenses,totalTaxIncome,balance,income:{...15},expenses:{...16}}`（来自 `CityServiceBudgetSystem` 实时值）
- `serviceUpkeep`: `{available,columns[],liveWeights[],liveWeightsByName{},historySampleCount,lastHistoryTag,lastHistoryWeights[],columnOrder[],cityServiceUpkeepExpense,estimatedMonthlyUpkeepByName{},estimatedMonthlyUpkeep[{name,estimatedMonthlyUpkeep,weight}],estimateNote}`
- `districtServiceBudgets`: `{available,applies,overrideCount,entries[{service,district,isOutside,budgetPercent}],note}`
- `districts`: `[{index,version,key,name,historySamples}]`

错误结构：`{ "ok": false, "error": { "code": "...", "message": "..." } }`；状态码：400 参数/确认缺失，404 未知端点/区不存在，405 写端点非 POST，409 无城市/系统未就绪/区名歧义，503 mod 未加载/类型不匹配/未注册，500 校验/回滚失败或未预期异常。`sectionErrors` 中为可选 section 的降级错误字符串。

### 4.3 桥内实现要点（文件内方法）
- 路由：`HandleFiscal`（唯一入口，白名单/写方法检查+switch+异常映射）。
- 只读：`FiscalRouteStatus`, `FiscalRouteSummary`, `FiscalRouteTaxRates`, `FiscalRouteDistrict`, `FiscalRouteServiceBudgets`, `FiscalRouteHistory`, `FiscalDistrictDetail`, `FiscalEngineJson`, `FiscalBudgetJson`, `FiscalServiceUpkeepSection`, `FiscalDistrictServiceBudgetsSection`, `FiscalCityTaxesJson`。
- 读 mod：`FiscalLoadEnv`（类型+系统发现）、`FiscalReadRates`（CityRates/LimitsFrom/DensityTaxState/Entries）、`FiscalTryDistrictHistory`, `FiscalTryDistrictWeights`, `FiscalListDistricts`/`FiscalEnumerateDistricts`。
- 写：`FiscalRouteDistrictTaxSet/Clear/Restore`, `FiscalRestoreTaxRow`, `FiscalRouteServiceBudgetSet/Restore`, `FiscalWriteFlags`, `FiscalReadParams`, `FiscalResolveArea`。
- 模拟：`FiscalRateSnapshot.SimulateSet/RemoveRow/Upsert` 精确镜像 `TaxRateModel.SetDistrictValue` 的 raw 行效应（含“等于继承率即删除覆盖”和 ResourceRate 偏移换算），用于 dryRun 与写后期望对比；读回以真实 `Entries()` 为准，不用模拟结果冒充实际。

---

## 5. 编译/验证记录

- 反编译：`dotnet ilspycmd -p -o analysis\fiscal\decompiled <FiscalOverhaul.dll>` exit 0；`-l c` 得 83 类型（含编译器生成闭包/嵌套类）。
- 独立编译（未覆盖 `bin\Release\CS2MCP.dll`，未部署，未重启游戏）：
  - 编译器：`C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\MSBuild\Current\Bin\Roslyn\csc.exe`（本机无 dotnet SDK；VS BuildTools Roslyn 可用）。
  - 引用：`~\.nuget\packages\microsoft.netframework.referenceassemblies.net472\1.0.3\...\v4.7.2\*.dll`（排除无元数据的 EnterpriseServices.Thunk/Wrapper）+ 游戏 Managed 的 `netstandard, Game, Colossal.*, Unity.*, UnityEngine*, Newtonsoft.Json`。
  - 命令：`csc.exe @analysis\fiscal\build\compile.rsp`；源文件 = `bridge\CS2MCP.Bridge\*.cs` 全部（含新文件与 scout 的 `RequestHandlers.ModHost.cs`、更新后的 `RequestHandlers.cs`）。
  - 结果：**exit 0**，生成 `analysis\fiscal\build\CS2MCP.check.dll`（1,231,360 B）。日志 `analysis\fiscal\build\err.txt` 旧错误行已被覆盖清理。
  - 修复记录：`Version`→`System.Version`；`GameMode`→`Game.GameMode`；`Temp`→`Game.Tools.Temp`；补 `using Game.Prefabs; using Game.Tools;`；并把反射类型名从 `FiscalOverhaul.Logic.TaxRateResolver` 修正为 `FiscalOverhaul.TaxRateResolver`（反编译文件 `TaxRateResolver.cs` 的 namespace 是 `FiscalOverhaul`；这是运行期关键修正）。
- **未做运行时实测**：按任务约束不操作游戏、不重启、不部署运行中 DLL。以上运行期行为由反编译证据 + 编译通过支撑；首次在游戏内启用前请按第 7 节冒烟。

---

## 6. 风险 / 限制 / 回滚

| 风险 | 评估与缓解 |
|---|---|
| 运行时反射签名与 v1.3.3 不符（mod 升级） | 每请求解析公开成员；`MissingMember/Method`→503 `MOD_INCOMPATIBLE`，基础桥不受影响。当前样本全部成员已逐一核对；`/fiscal/status` 可先探活。 |
| 修改税率的经济后果 | 只改指定区/outside 的单行；默认 dryRun，真实写入需 `confirm=true`；建议先 `rollback=true` 验证闭环，再按需真正应用；`previousState` + `/restore` 可恢复。写入即时生效于 `DensityTaxState`（TaxEngine 下一轮 `OnUpdate` 构建 resolver 时读取，RateSignature 变化会使 ledger settled=false 一段时间——属 mod 既定行为）。 |
| 写入时 `ResourceRate` 恢复精度 | mod 存的是相对区 ZoneRate 的偏移；若区 ZoneRate 在期间也被改动，/restore 用当前区率+原偏移并在 [ItemMin,ItemMax] clamp，可能夹紧；响应 `rollbackVerified/verified` 会如实报告 false。分步恢复顺序：先恢复 ZoneRate 行再恢复 ResourceRate 行。 |
| 仅修改内存但未存盘/读档 | 行由 `TaxRatesSystem` 存档序列化；不存盘读档即回退。服务预算覆盖由 `DistrictServiceBudgetSystem` 持久化。桥不触发存档。 |
| DistrictHistory/ServiceWeights 无数据 | 样本由 mod 每 8192 frames 采样且依赖设置/面板使用情况；接口返回 `history.available:false` + `reason`，不报错不编造。 |
| 城市级月度预算历史 | Fiscal 的 `BudgetHistoryUISystem` 仅 Economy 面板打开时构建且依赖 `IJsonWriter` binding；桥未复制其 UI binding。`/fiscal/history` 提供 Fiscal 自己记录的区级样本、服务权重和 ledger；城市级月序列可后续通过 `CityStatisticsSystem.GetStatisticArray(StatisticType 2/3)` 复刻 `BudgetHistoryMath` 追加（现有桥 `/city/statistics` 已有基础数据）。 |
| 区按名字歧义/重命名 | 支持 `index:version` 精确键；名字冲突返回 409；区删除后 mod `PruneDistricts` 自动清覆盖。 |
| 不在本实现范围 | 城市密度偏移写入（`DensityTaxState.Set`）、mod 设置开关写（`EnableSimulationChanges` 等）、`DensityTaxOffsets` 模板、服务预算全量重置（`ResetAll`）、mod 的估计税收/需求 UI 数据。 |
| 回滚代码 | 删除新增文件 `RequestHandlers.ModFiscal.cs` 并撤销 scout 的路由/白名单行（`RequestHandlers.cs` 的 `/fiscal` 分流调用、`ModHost` 中 `/fiscal/*` 只读白名单；删除文件后 `DispatchExternalMod` 会自然返回 503，不破坏基础桥）。 |

---

## 7. 实施步骤（已完成的开发闭环 + 建议上线冒烟）

已完成：
1. 反编译并核对 `FiscalOverhaul.dll` 与 `.mjs`/日志 → 确认无外部 HTTP/IPC，写入口是 `DensityTaxState`/`DistrictServiceBudgetSystem` 的 public 方法，读数据在 `TaxRatesSystem`/`TaxEngineSystem`/`DistrictBudgetSystem`/`ServiceUpkeepSystem`。
2. 新增 `RequestHandlers.ModFiscal.cs`（`HandleFiscal` + 6 读 + 5 写端点；反射自包含；容错 JSON）。
3. 与 bridge-scout 对齐路由与 GET 白名单；由其全量构建部署（本 subagent 不覆盖运行中 DLL）。
4. 独立 csc 全量编译通过（exit 0）。

上线后建议的最小安全闭环（由 lead/用户在游戏内执行）：
1. `GET /fiscal/status` → 确认 `loaded:true`、各 systems true、`effectiveState.engineMode:"Engine"`。
2. `GET /fiscal/summary` → 记录 `taxes.overrides` 与 `districtServiceBudgets.entries` 作为基线；`GET /fiscal/district?district=<name>` 查看当前区税率与历史。
3. 预览：`POST /fiscal/district-tax/set?district=<区名或index:version>&zone=Commercial&type=zone&value=<新区率>&dryRun=true` → 检查 `wouldChange/before/afterExpected`。
4. 闭环演练：同参数加 `dryRun=false&confirm=true&rollback=true` → 检查 `applied:true, verified:true, rolledBack:true, rollbackVerified:true, restoredState == before`（此后该区应无残留覆盖）。
5. 正式写入：`dryRun=false&confirm=true&verify=true`（不带 rollback）→ 检查 `verified:true, after.rawValue/effectiveRate`；需要恢复时用响应 `previousState` 调 `/fiscal/district-tax/restore`（或直接传 `hadOverride`/`rawValue`）。
6. 服务预算同理：先 `dryRun=true`，再 `rollback=true` 演练，再正式写入；恢复用 `/fiscal/district-service-budget/restore`。
7. 观察 `GET /fiscal/history`（ledger settled 状态、区 history 样本增长）与游戏内财政面板/日志；保存后重读 `GET /fiscal/tax-rates` 确认覆盖持久化。

---

## 8. 关键文件索引
- 新增实现：`<repo>\bridge\CS2MCP.Bridge\RequestHandlers.ModFiscal.cs`
- 本报告：`<repo>\analysis\fiscal\FiscalOverhaul-integration-report.md`
- 反编译：`analysis\fiscal\decompiled\FiscalOverhaul\`、`...\FiscalOverhaul.Logic\`
- 类型清单/日志：`analysis\fiscal\types.txt`、`decompile.log`
- 编译校验：`analysis\fiscal\build\compile.rsp`、`CS2MCP.check.dll`
- 关键证据源码：`TaxRatesSystem.cs`、`TaxRateTable.cs`、`TaxRateModel.cs`、`TaxRateResolver.cs`、`DensityTaxState.cs`、`TaxRatesUISystem.cs`、`TaxEngineSystem.cs`、`TaxBookingLedger.cs`、`TaxBookingSystem.cs`、`DistrictBudgetSystem.cs`、`DistrictBudgetMath.cs`、`DistrictServiceBudgetSystem.cs`、`DistrictServiceBudgetUISystem.cs`、`DistrictServiceBudgetTable.cs`、`ServiceUpkeepSystem.cs`、`ServiceUpkeepSplit.cs`、`BudgetHistoryUISystem.cs`、`BudgetHistoryMath.cs`、`Mod.cs`、`Setting.cs`。
