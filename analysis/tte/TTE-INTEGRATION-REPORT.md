# Traffic Tool Essentials 4.2.0 × CS2MCP 桥集成报告（只读逆向 + 最小可控写闭环）

日期：2026-12-22。执行：tte-reverse。
范围：只读反编译 + 在 `bridge/CS2MCP.Bridge/RequestHandlers.ModTte.cs` 新增 partial 处理器；**未修改** 其他现有桥文件、未部署、未重启游戏、未触碰运行中存档或游戏文件。构建使用 `-p:SkipDeploy=true`（仅仓库 `bin/Release` 产物）。

---

## 0. 结论摘要

- TTE 用 **每个信号节点 Entity 上的 ECS 数据** 保存全部自定义信号状态：
  - `C2VM.TrafficToolEssentials.Components.CustomTrafficLights`（`IComponentData`，与游戏 `Game.Net.TrafficLights` 在同一 node Entity 上）；
  - `C2VM.TrafficToolEssentials.Components.CustomPhaseData`（`IBufferElementData`，同一 Entity 上的相位/配时/自适应学习缓冲，每相位一项）。
- 公共读入口：桥在主线程用 `EntityManager` 查询 `TrafficLights + Node`，再反射读取上述组件与缓冲。**不需要**写存档或调用游戏 UI。
- 安全写闭环（与 TTE 自身 `UISystem` 已验证的两条路径一一对应）：
  1. **改配时** `POST /tte/phases/set`：对已是 `CustomPhase`、非绿波成员、`dynamicPhaseMode == 0`、非 Green Wave 参考/跟随角色、且已有相位缓冲的节点，写 `CustomPhaseData[i].m_MinimumDuration / m_MaximumDuration`（秒，0..9999，镜像 `PatternParkOps.ClampPhaseSeconds` 与 UI 的 min/max 互推规则）。**不加 `Updated`**（UI 的 `CallUpdateCustomPhaseData` 也不加），当前相位不会被打断；TTE 的 `PatchedTrafficLightSystem` 每个模拟 tick 直接读取缓冲。
  2. **切模式** `POST /tte/pattern/set`：仅支持 `vanilla(0) / splitPhasing(1) / protectedCentreTurn(2) / modDefault(4) / customPhase(5)`；镜像 `UISystem.CallMainPanelUpdatePattern`：保留高 16 位选项位、替换低 16 位、非 Vanilla 清 `0x00040000`；`modDefault` 移除 `CustomTrafficLights` 组件（回到未定制）；随后给节点加 `Game.Common.Updated` 标签 → TTE 的 `PatchedTrafficLightInitializationSystem`（`UpdateBefore<TrafficLightInitializationSystem>`，phase 7）在后续帧重算车道组掩码/信号组。
- 每个写操作先拍**内存快照**并返回一次性 `rollbackToken`，`POST /tte/rollback {token}` 恢复组件/相位缓冲并（若原操作加过 `Updated`）重新打 `Updated` 让 TTE 重建。回滚只覆盖当前进程内、未被新存档持久化的状态；编辑一旦被游戏保存则随存档持久化。
- 风险边界：所有写端点**拒绝**绿波同步组成员（`IsGreenWaveMember()`：`m_UseSyncedCycle && m_SyncGroupId != 0`）、自适应相位节点（`m_DynamicPhaseMode > 0`）、Green Wave pattern 角色非 `Free` 的节点、未定制节点、非 CustomPhase 节点的配时编辑。TTE 版本不是 `4.2.0`、未加载、World 不一致、hook 失败、patched 系统未启用时：状态端点如实报告；其余端点返回结构化 503/409，不写 ECS，不影响基础桥。
- **未实机验证**：本交付只做了 Release 离线编译（0 警告 / 0 错误）与反编译名称静态核对；没有任何 `/tte/*` 请求在运行中的游戏里执行过。部署与实机冒烟需由用户/lead 决定。

---

## 1. 证据基线

- 程序集：`…\.cache\Mods\pdx_mods\125342_22\C2VM.TrafficToolEssentials.dll`（3,969,024 B），依赖同目录 `C2VM.CommonLibraries.LaneSystem.dll`、`C2VM.TrafficToolEssentials.mjs`（2,145,135 B）。
- 反编译（ILSpy 9.1，`tools\ilspycmd`）：产物在 `analysis/tte/decompiled/`：
  - `Mod.cs`
  - `tte_CustomTrafficLights.cs`, `tte_CustomPhaseData.cs`, `tte_SyncGroup.cs`, `tte_SyncGroupManager.cs`, `tte_ExtraLaneSignal.cs`
  - `PatchedTrafficLightInitializationSystem.cs`, `PatchedTrafficLightSystem.cs`
  - `CustomPhaseProcessor.cs`, `PredefinedPatternsProcessor.cs`, `GroupPatternCore.cs`, `SyncGroupSystem.cs`, `GwPatternAdapter.cs`, `PatternParkOps.cs`
  - `UISystem.cs`, `ToolSystem.cs`, `ModificationUpdateSystem.cs`, `SimulationUpdateSystem.cs`, `TrafficToolEssentialsSettings.cs`
  - 游戏侧：`game_TrafficLights.cs`, `game_TrafficLightState.cs`, `game_Node.cs`；Unity 侧 `ue_EntityManager.cs`, `ue_World.cs`, `ue_DynamicBuffer.cs`
- 类型全表：`tools/ilspycmd/tte_types.txt`（779 项；注意该表不包含部分 `Components.*` 类型，直接 `-t` 反编译可用）。

---

## 2. 已证实的类型、字段与调度

### 2.1 `C2VM.TrafficToolEssentials.Mod`（public class : IMod）

| 成员 | 可见性 | 证据 |
|---|---|---|
| `public static readonly string m_InformationalVersion` | public static | `Mod.cs:52` |
| `public static World m_World` | public static | `Mod.cs:58`；`LoadCore` 中赋值 `m_World = updateSystem.World`（`Mod.cs:260`） |
| `public static TrafficToolEssentialsSettings m_Settings` | public static | `Mod.cs:56`, `287` |
| `public static bool TrafficLightHookFailed { get; private set; }` | public static getter | `Mod.cs:96` |
| `public static string TrafficLightHookError { get; private set; }` | public static getter | `Mod.cs:98` |
| `public static bool LegacyForkDetected / string LegacyForkName` | public static | `Mod.cs:84-90` 区段 |
| `LoadCore(UpdateSystem)`：创建 `PatchedTrafficLightInitializationSystem`、`PatchedTrafficLightSystem`、`SyncGroupSystem` 等托管系统 | private | `Mod.cs:260-284` |
| `SystemSetup`：`UpdateBefore<PatchedTrafficLightInitializationSystem, TrafficLightInitializationSystem>(phase 7)`、`UpdateBefore<PatchedTrafficLightSystem, TrafficLightSystem>(phase 12)`、`UpdateAt<UISystem>(22)` 等 | public | `Mod.cs:364-365`、`Mod.cs:344-398` |
| `SetCompatibilityMode(bool)`：兼容模式关闭 patched 系统、启用 vanilla 系统 | public static | `Mod.cs:399+` |

桥的发现方式：`AppDomain.CurrentDomain.GetAssemblies()` 找 `C2VM.TrafficToolEssentials` → `Assembly.GetType(...)` 逐个解析类型 → 读 `Mod.m_World` 与桥 `World` 做引用比较 → `World.GetExistingSystemManaged(type)` 检查 patched 系统 `.Enabled`。全部在请求时进行，**无 TTE 静态缓存**。

### 2.2 `C2VM.TrafficToolEssentials.Components.CustomTrafficLights`（public struct : IComponentData）

`tte_CustomTrafficLights.cs`：

- 模式枚举 `Patterns : uint`（`L11` 起）：
  `Vanilla=0`, `SplitPhasing=1`, `ProtectedCentreTurn=2`, `SplitPhasingAdvancedObsolete=3`, `ModDefault=4`, `CustomPhase=5`；高位选项 `ExclusivePedestrian=0x10000`, `AlwaysGreenKerbsideTurn=0x20000`, `CentreTurnGiveWay=0x40000`。
- 私有字段 `private Patterns m_Pattern`（`L28`）；公开方法 `GetPattern()`、`GetPatternOnly()`（`L551`，取低 16 位）、`SetPattern(Patterns)` / `SetPattern(uint)`（`L561` 区段）、`SetPatternOnly`。
- 公开字段：`uint m_Timer`（`L30`）、`byte m_ManualSignalGroup`（`L32`）、`byte m_AvoidSignalGroup`（`L34`）。
- 公开属性（private set）：`m_UseSequentialPhases`、`m_DynamicPhaseMode`（`L86`）、`m_SyncGroupId`、`m_UseSyncedCycle`、`m_CycleOffsetSeconds`、`m_SyncPhaseIndex`、`m_SyncGroupName`、`m_SyncGroupBaseCycle` 等；公开方法 `SetUseSequentialPhases(bool)`（`L655`）、`IsGreenWaveMember()`（`L660`：`m_UseSyncedCycle && m_SyncGroupId != 0`）、`SetDynamicPhaseMode(byte)`（`L681`）、`ClearSyncMembership()`。
- 自适应学习运行态字段：`m_DynPhaseWindowChanges`, `m_DynPhaseWindowDirty`, `m_DynPhaseAllClamped`, `m_DynPhaseTicksSinceCalc`, `m_DynPhaseRound`, `m_DynPhaseLearnedPhaseCount`, `m_DynPhaseNeedsReset`（及 `FixedList64Bytes<uint> m_DynPhaseChipLog`）。
- 序列化 schema 13（`Serialize` 写 `m_SchemaVersion = 13`），说明该组件随存档持久化。

### 2.3 `C2VM.TrafficToolEssentials.Components.CustomPhaseData`（public struct : IBufferElementData）

`tte_CustomPhaseData.cs`：

- `public enum Options : uint`：`PrioritiseTrack=1`, `PrioritisePublicCar=2`, `PrioritisePedestrian=4`, `LinkedWithNextPhase=8`, `EndPhasePrematurely=16`, `PrioritiseBicycle=32`, `HasDynPhaseSnapshot=64`, `ExcludeFromDynPhase=128`（`L9-19`）。
- 配时字段：`ushort m_MinimumDuration`（`L71`）、`ushort m_MaximumDuration`（`L73`）、`float m_TargetDurationMultiplier`、`float m_LaneOccupiedMultiplier`、`float m_IntervalExponent`、`Options m_Options`（`L69`）；默认 `m_MinimumDuration=2, m_MaximumDuration=300`（`L288-289`）。
- 自适应/统计字段：`m_TargetDuration`, `m_Priority`, `m_DemandAccum`, `m_PedDemandAccum`, `m_FlowAccum`, `m_GreenTicks`, `m_QueueVehicles`, `m_ChainVehicles`, `m_QueueDemandAccum`, `m_LastCalcDelta`, `m_LastFlowRate`, `m_LastAvgDemand`, `m_LastQueueShare`, `m_WeightedWaiting`, `m_CarFlow(float3)`, `m_CarLaneOccupied` / `m_PublicCarLaneOccupied` / `m_TrackLaneOccupied` / `m_PedestrianLaneOccupied` / `m_BicycleLaneOccupied`, `m_TurnsSinceLastRun`, `m_LowFlowTimer`, `m_LowPriorityTimer`。
- 自适应快照字段：`m_SavedMinimumDuration`, `m_SavedMaximumDuration`, `m_SavedTargetDurationMultiplier`, `m_LearnedTargetDuration`（`L81-87`）。
- 初始化与清洗：`Initialisation()`（`L259-297`）、`SanitizePhaseFactor`（`L339`）、`Deserialize` 中保证 `min <= max`（`L249-252`）。
- 单位：**秒**。UI 的 `CallUpdateCustomPhaseData` 对 key `"MinimumDuration"/"MaximumDuration"` 直接以秒调用 `PatternParkOps.ClampPhaseSeconds`（0..9999，NaN 保持原值）。

### 2.4 运行时系统如何消费（调度证据）

- `PatchedTrafficLightInitializationSystem.OnCreate`（`PatchedTrafficLightInitializationSystem.cs:1400-1422`）：用 `TrafficLights` 与 `Updated` 的只读组件类型构造实体查询，并调用 `RequireForUpdate`；这里只描述其行为，不转载第三方反编译源码。
  `OnUpdate`（`:2123+`）对查询 `ScheduleParallel<InitializeTrafficLightsJob>`，命令缓冲由 `ModificationBarrier4B` 落地。
- `PatchedTrafficLightSystem.UpdateTrafficLightsJob.Execute`（`PatchedTrafficLightSystem.cs:191-232`）：每个 chunk 读取 `CustomTrafficLights` 与 `CustomPhaseData` 缓冲，调用
  `CustomStateMachine.CalculatePriority / CalculateFlow / UpdateFlowHistory / CountApproachQueues / AccumulateDynPhaseDemand / CalculateDynamicPhaseDurations / UpdateTrafficLightState(...)`，并写回 `customTrafficLights`。
  ⇒ **改相位缓冲后下一个模拟 tick 就生效**，无需结构变更或 `Updated`。
- `PatchedTrafficLightSystem.UpdateTrafficLightState`（`:350-500`）：直接改写 `TrafficLights.m_State / m_CurrentSignalGroup / m_NextSignalGroup / m_Timer`。
- `GroupPatternCore.PhaseTicks(ushort min, uint transitionTicks) = (min + 1) + transitionTicks`（`GroupPatternCore.cs:118-121`）、`TransitionTicks(int extraClearTicks) = 2 + extraClearTicks + 2`（`:123-126`）、`MAX_PHASES = 16`、`MIN_PHASES = 2`、`DEFAULT_MAX = 300`（`:5-13`）。
- `CustomPhaseProcessor.ProcessLanes(ref InitializeTrafficLightsJob, …, DynamicBuffer<CustomPhaseData>)`（`CustomPhaseProcessor.cs:24`）：初始化时按 `CustomTrafficLights` 模式与相位掩码重算 `LaneSignal.m_GroupMask`。
- `SyncGroupSystem`（public class : GameSystemBase，`SyncGroupSystem.cs:21`）：
  - public 结构 `IntersectionInfo`（`:112-141`，字段 Entity/Index/CycleOffset/SyncPhaseIndex/UseSyncedCycle/TotalCycleDuration/PhaseCount/CurrentPhaseProgress/CurrentPhaseIndex/IsSyncPhaseActive/IsWaiting/IsReference/Position/OrderKey）。
  - public 方法：`CurrentGwTransitionTicks()`（`:270`）、`ResetForNewGame()`、`ForceGroupResync(uint)`（`:519`）、`SetCycleWarningsDirty()`（`:538`）、`UpdateSync()`、`EnsureGroupsLoaded()`、`UpdateGroupBaseCycle(uint)`（`:3754`）、`CreateGroup(string, ushort)`（`:4516`）、`DeleteGroup(uint)`（`:4554`）、`GetGroupCount()`、`GetAllGroups(Allocator)`（`:4678`）、`RenameGroup`、`SetGroupTimeWindows(uint,bool,6×byte)`（`:4751`）、`CountAllGroupMembers()`、`GetIntersectionsInGroup(uint)`（`:4947`）、`RemoveIntersectionFromGroup(Entity)`（`:5087`）等。
  - 绿波成员判定：`CustomTrafficLights.IsGreenWaveMember()`；`SyncGroupSystem` 读取 `m_SyncGroupLookup`/`m_CustomPhaseDataLookup`/`m_TrafficLightsLookup` 等。本交付未调用 SyncGroupSystem 写方法（因拒绝绿波成员）。

### 2.5 UISystem（真正执行用户编辑的地方）与 JS 接口

`UISystem.cs`（`C2VM.TrafficToolEssentials.Systems.UI.UISystem`）：

- 选择状态：`m_SelectedEntity`（节点 Entity）、工作副本 `m_CustomTrafficLights`。
- `UpdateEntity(bool keepTimer = true, bool addUpdated = true)`（`:1586-1713`）：把工作副本写回 ECS；无 `CustomTrafficLights` 则 `AddComponentData`；若模式为 `ModDefault(4)` 或节点不再有 `TrafficLights`，先恢复动态相位用户值再 `RemoveComponent<CustomTrafficLights>`；最后（`addUpdated` 时）`AddComponentData<Updated>`。
- `CallUpdateCustomPhaseData(string jsonString)`（`:11257-11490`）：`{index,key,value}`；校验 `m_SelectedEntity`、`GwPatternIsBound`、`CustomTrafficLights.m_DynamicPhaseMode > 0 && 非 ExcludeFromDynPhase` 时拒绝 Min/Max/TargetDurationMultiplier 编辑；对 `val[num]` 修改后 `val[num] = phase`；若为绿波成员调用 `m_SyncGroupSystem.UpdateGroupBaseCycle(groupId)`、`RequestIntersectionOverviewRefreshForWave()`、`SetCycleWarningsDirty()`；随后 `UpdateEntity(keepTimer: true, addUpdated: false)`。**不添加 `Updated`**。
- `CallMainPanelUpdatePattern(string input)`（`:10490-10645`）：离开 `CustomPhase` 时若 `m_DynamicPhaseMode>0` 先 `DynPhaseRestorePhases` 并 `SetDynamicPhaseMode(0)`；若为绿波成员 `RemoveIntersectionFromGroup` + `ClearSyncMembership`；`SetPattern((pattern & 0xFFFF0000) | num)`；非 Vanilla 清 `0x00040000`；进入 `CustomPhase` 时要求/补齐 `CustomPhaseData`、`EdgeGroupMask`、`SubLaneGroupMask` 缓冲；`UpdateEntity()`（默认 `addUpdated:true`）；若刚进入 CustomPhase 调 `GwPatternAfterJoin`；若曾离开绿波组调 `ForceGroupResync/UpdateGroupBaseCycle/SetCycleWarningsDirty`。
- `CallSetPhaseMode(string)`（`:12253-12358`）：`{useSequentialPhases:bool}`；拒绝绿波成员与 `m_DynamicPhaseMode>0`；`SetUseSequentialPhases` + `SetComponentData<CustomTrafficLights>`。
- `CallSetDynamicPhaseMode(string)`（`:12360-12481`）：`{mode:0..3}`；拒绝绿波成员；`PatternRole.Bound/Source` 拒绝；`SetDynamicPhaseMode(b)`；>0 时 `DynPhaseTakeoverPhases`（若原为 0 再 `DynPhaseTryResumeLearned`）；=0 时 `DynPhaseRestorePhases`；写回组件。
- `CallResetDynPhaseLearning(string)`（`:12483-12566`）：`PatternRole` 无要求；`DynPhaseRestartLearning` 或重置 window；写回组件。
- `TryGetPhaseEditBuffers`（`:10790-10863`）：按需 `AddBuffer<CustomPhaseData>/<EdgeGroupMask>/<SubLaneGroupMask>` 后取可写缓冲。
- 绑定：`AddBinding(new CallBinding<string,string>("C2VM.TLE", "CallUpdateCustomPhaseData", CallUpdateCustomPhaseData, null))`（`:9247`；`CallSetPhaseMode` `:9255`；`CallSetDynamicPhaseMode` `:9261`；`CallResetDynPhaseLearning` `:9262`）；`CallMainPanelUpdatePattern` 作为 `ItemDropdown.engineEventName = "C2VM.TLE.CallMainPanelUpdatePattern"` 暴露（`:9236`, `:10166`）。
- `.mjs` 侧：`x_("C2VM.TLE.CallUpdateCustomPhaseData", JSON.stringify({index:e,key:a,value:i}))`（索引约 1,364,655 字节处）、`x_("C2VM.TLE.CallSetPhaseMode", JSON.stringify({useSequentialPhases:e}))`（约 1,365,900）。`x_` 是游戏 UI 引擎事件分发（`engine.trigger` 类）。**桥没有 JS 引擎/UI 运行时，不能调用这条路径**；且这些方法依赖 `UISystem` 的 `m_SelectedEntity`、`m_MainPanelBinding.Update()`、`m_FlowRiversSystem` 等 UI 状态，直接反射调用会带来副作用与空引用风险，所以桥不调用 `Call*` 方法，而是复刻它们对 ECS 的净写入并加上更严格的守卫。

### 2.6 游戏侧与 Unity 侧

- `Game.Net.TrafficLights`（struct，`game_TrafficLights.cs`）：`TrafficLightState m_State`、`TrafficLightFlags m_Flags`、`byte m_SignalGroupCount`、`byte m_CurrentSignalGroup`、`byte m_NextSignalGroup`、`byte m_Timer`。
- `Game.Net.TrafficLightState : byte`：`None=0, Beginning=1, Ongoing=2, Ending=3, Changing=5, Extending=6, Extended=7`（枚举值按 `game_TrafficLightState.cs` 声明顺序；桥输出数值与名字）。
- `Game.Net.Node`（`game_Node.cs`）：`float3 m_Position`、`quaternion m_Rotation`。
- `Game.Common.Updated`（`Game.dll`）：空 `IComponentData` tag。
- `Unity.Entities.EntityManager`（`ue_EntityManager.cs`）提供桥用到的泛型 API：`HasComponent<T>(Entity)`、`HasBuffer<T>(Entity)`、`GetComponentData<T>(Entity)`、`SetComponentData<T>(Entity,T)`、`AddComponentData<T>(Entity,T)`、`AddComponent<T>(Entity)`、`RemoveComponent<T>(Entity)`、`GetBuffer<T>(Entity,bool isReadOnly)`、`AddBuffer<T>(Entity)`；`World.GetExistingSystemManaged(Type)`（`ue_World.cs`）。
- `Unity.Entities.DynamicBuffer<T>`（`ue_DynamicBuffer.cs`）：`Length`、`this[int]`、`Clear()`、`Add(T)`、`Resize(int, NativeArrayOptions)`、`AsNativeArray()` 等（桥的缓冲读写经反射使用这些成员）。

---

## 3. CS2MCP 集成实现

### 3.1 文件与构建

- 新文件：`bridge/CS2MCP.Bridge/RequestHandlers.ModTte.cs`（`public sealed partial class RequestHandlers` 内 `HandleTte(BridgeRequest)`；文件末尾 `internal static class TteRefl` 为 Unity.Entities 泛型 API 反射缓存与 TTE 结构成员访问器）。
- 路由（由 bridge-scout 的 `RequestHandlers.cs` 用反射调用 `HandleTte`；`ModRoutePolicy` 白名单）：
  - 只读（GET）：`/tte/status`、`/tte/diagnostics`（同 status）、`/tte/intersections`、`/tte/intersection`、`/tte/inspect`（同 intersection）。
  - 写（POST，`HandleTte` 内再次校验 `POST`）：`/tte/phases/set`、`/tte/pattern/set`、`/tte/rollback`。
- 构建命令：`<user-home>\.dotnet\dotnet.exe build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental`
  - 结果：**0 警告 / 0 错误**（`CS2MCP.dll` 1,139,200 B，2026-12-22 10:49:04，仅仓库 `bin/Release`，未部署）。
- 静态核对：脚本检查了 ModTte.cs 中所有反射成员名在反编译 `CustomTrafficLights` / `CustomPhaseData` 中逐一存在（`GetPattern/GetPatternOnly/IsGreenWaveMember/SetPattern`、`m_MinimumDuration/m_MaximumDuration/m_Options/...`、`m_AvoidSignalGroup/m_ManualSignalGroup/m_Timer/...`）。

### 3.2 `GET /tte/status`（只读，永不 503）

```json
{
  "ok": true,                       // loaded && compatible && worldMatches && !hookFailed && 两 patched 系统启用
  "tte": {
    "loaded": true, "assembly": "C2VM.TrafficToolEssentials", "expectedVersion": "4.2.0",
    "version": "4.2.0", "assemblyVersion": "…", "compatible": true,
    "worldMatches": true, "hookFailed": false, "hookError": "",
    "legacyForkDetected": false, "legacyForkName": "",
    "initializationSystemEnabled": true, "simulationSystemEnabled": true,
    "settingsLoaded": true, "debugLogging": false, "extraClearTicks": 0
  },
  "cityLoaded": true,
  "counts": { "signalizedNodes": 0, "customizedNodes": 0, "customPhasePatternNodes": 0,
              "nodesWithPhaseBuffer": 0, "dynamicPhaseNodes": 0, "greenWaveMemberNodes": 0 },
  "writeReady": true, "writeBlockedReason": null,
  "endpoints": { "readOnly": ["/tte/status","/tte/intersections","/tte/intersection?index=&version=","/tte/inspect?index=&version="],
                 "writePost": ["/tte/phases/set","/tte/pattern/set","/tte/rollback"] }
}
```

TTE 未加载时仍返回 200：`ok:false`、`tte.loaded:false`、`counts:null`、`writeBlockedReason:"TTE_NOT_LOADED"`、`hint`。版本不符 `compatible:false`、`writeBlockedReason:"TTE_VERSION_UNSUPPORTED"`；兼容模式/系统禁用 `TTE_TRAFFIC_LIGHT_SYSTEMS_INACTIVE`；hook 失败 `TTE_TRAFFIC_LIGHT_HOOK_FAILED`。

### 3.3 `GET /tte/intersections?offset=0&limit=200&summary=false`

- 查询 `TrafficLights + Node` 的全部节点，按 `(index, version)` 排序；`offset` 默认 0，`limit` 默认 200（最大 2000）；`summary=true` 或 `includePhases=false` 省略相位数组。
- 返回：`{ ok, tteVersion, total, offset, limit, count, note, intersections:[Intersection…] }`。
- `Intersection`：
```json
{
  "entity": {"index": 12345, "version": 1},
  "position": {"x": 0, "y": 0, "z": 0},
  "edges": [{"index": 234, "version": 1}],
  "trafficLights": {"state":"None|Beginning|Ongoing|Ending|Changing|Extending|Extended","stateValue":0,"flags":0,
                    "signalGroupCount":0,"currentSignalGroup":0,"nextSignalGroup":0,"timer":0},
  "tte": null
}
```
当节点有 `CustomTrafficLights` 时 `tte` 为：
```json
{
  "customized": true, "pattern": "Vanilla|SplitPhasing|ProtectedCentreTurn|SplitPhasingAdvancedObsolete|ModDefault|CustomPhase",
  "patternValue": 0, "patternOnlyValue": 0, "optionFlags": 0,
  "useSequentialPhases": false, "dynamicPhaseMode": 0,
  "manualSignalGroup": 0, "avoidSignalGroup": 0, "timer": 0,
  "dynPhaseRound": 0, "dynPhaseLearnedPhaseCount": 0,
  "sync": {"isGreenWaveMember": false, "useSyncedCycle": false, "groupId": 0, "groupName": "",
           "groupBaseCycleSeconds": 60, "offsetSeconds": 0, "syncPhaseIndex": 0},
  "phases": [{
    "phase": 0, "minSeconds": 2, "maxSeconds": 300, "options": 1, "optionsText": "PrioritiseTrack",
    "savedMinSeconds": 2, "savedMaxSeconds": 300, "targetDuration": 0, "learnedTargetDuration": 0,
    "targetDurationMultiplier": 1, "laneOccupiedMultiplier": 1, "intervalExponent": 2,
    "greenTicks": 0, "queueVehicles": 0, "turnsSinceLastRun": 0
  }],
  "timing": {"unit":"seconds","phaseCount":3,"extraClearTicks":0,"transitionTicksPerPhase":4,
             "nominalCycleMinTicks":0,"nominalCycleMaxTicks":0,
             "note":"Nominal sum of (min+1+transitionTicks) per phase from GroupPatternCore.PhaseTicks/TransitionTicks; …"}
}
```
说明：`trafficLights.currentSignalGroup` 为 1 起算的当前信号组（0 表示过渡/全红），`timer` 为原版状态机当前状态的 tick 计数，**不是**校准后的绿灯倒计时；TTE 自定义/自适应配时的实时剩余时间由 `CustomStateMachine.UpdateTrafficLightState` 在模拟内部计算，没有已证实的只读字段可直接当作“剩余绿灯秒数”。`timing.nominalCycle*Ticks` 只是按 TTE `PhaseTicks` 公式对相位求和的名义周期（tick）；绿波成员按组基础周期运行、`dynamicPhaseMode>0` 时运行时长度会变化。

### 3.4 `GET /tte/intersection?index=&version=`（别名 `GET /tte/inspect`）

返回 `{ ok, tteVersion, intersection: Intersection }`；缺失/非法 `index|version` → 400 `TTE_BAD_REQUEST`；节点不存在或无 `Node|TrafficLights` → 404 `TTE_NODE_NOT_SIGNALIZED`；TTE 不可用 → 503/409（见 §3.8）。

### 3.5 `POST /tte/phases/set`

Body（JSON，或同名 query 参数；body 优先）：
```json
{"index": 12345, "version": 1, "phase": 0, "min": 8, "max": 40, "dryRun": true}
```
- `phase` 从 0 起；`min` / `max` 至少一个，整数秒 `0..9999`（`PatternParkOps.ClampPhaseSeconds` 语义，越界直接 400；不做静默截断）。
- 处理顺序与 UI 一致：先 `min`（若 `min > max` 则把 `max` 推到 `min`），再 `max`（若 `max < min` 则把 `min` 拉回 `max`）。
- 前置条件：TTE 4.2.0 可用且写就绪；城市已加载；节点存在且有 `TrafficLights + Node`；有 `CustomTrafficLights`（否则 409 `TTE_NOT_CUSTOMIZED`）；`patternOnly == CustomPhase`（否则 409 `TTE_NOT_CUSTOM_PHASE`）；非 `IsGreenWaveMember()`（409 `TTE_GREEN_WAVE_MEMBER`）；`m_DynamicPhaseMode == 0`（409 `TTE_DYNAMIC_PHASE_ACTIVE`）；`GwPatternAdapter.RoleOf(em,node)` 为 `Free`（否则 409 `TTE_GREEN_WAVE_PATTERN_ROLE`）；存在 `CustomPhaseData` 缓冲（409 `TTE_NO_PHASE_BUFFER`）；`phase < length`（404 `TTE_PHASE_OUT_OF_RANGE`）。
- `dryRun=true`：只做全部校验并返回 `before/after/changed/wouldWrite`，不写 ECS、不给 token。`dryRun` 时即使 patched 系统未启用也能算出 diff（但 TTE 未加载/版本不符/World 不一致仍拒绝）。
- 实际写入（`dryRun=false` 且 `changed`）：快照（组件 + 全量相位缓冲）→ 反射改 `phaseObj` 两个字段 → `DynamicBuffer<T>[i] = phaseObj` → 回读校验（不一致则自动恢复快照并 500 `TTE_WRITE_VERIFY_FAILED`）→ 返回 `rollbackToken`。
- 响应：`{ ok, dryRun, action:"phases/set", code:"TTE_DRY_RUN|TTE_NO_CHANGE|TTE_PHASE_UPDATED", entity, phase, phaseCount, before:{minSeconds,maxSeconds}, after:{…}, changed, wouldWrite, rollbackToken?, note }`。
- 副作用：与 UI 的 `CallUpdateCustomPhaseData` 相同，**不添加 `Updated`**、不重置当前相位计时；不调用 `SyncGroupSystem`（因绿波成员已被拒绝）。如果未来允许绿波成员，须补 `UpdateGroupBaseCycle(groupId)`、`SetCycleWarningsDirty()`（两者均为 public）。

### 3.6 `POST /tte/pattern/set`

Body：`{"index":12345,"version":1,"pattern":"vanilla|splitPhasing|protectedCentreTurn|modDefault|customPhase|0|1|2|4|5","dryRun":false}`。
- 不支持 3（`SplitPhasingAdvancedObsolete`）与未知值（400）。
- 前置条件：TTE 可写；节点有 `TrafficLights + Node` 且有 `CustomTrafficLights`（否则 409 `TTE_NOT_CUSTOMIZED`）；非绿波成员、`dynamicPhaseMode == 0`、GW pattern 角色为 `Free`（否则 409，同 §3.5）。切到 `customPhase(5)` 额外要求：已有 `CustomPhaseData` 缓冲且相位数为 2..16（`TTE_PHASE_TOPOLOGY_INVALID`），`EdgeGroupMask` / `SubLaneGroupMask` 缓冲存在（`TTE_NO_MASK_BUFFERS`；类型解析不到时跳过该检查）。桥**不会**隐式创建缓冲（比 UI 更保守）。
- 计算：`newFull = (currentFull & 0xFFFF0000) | newPattern`；若 `newPattern != 0`，`newFull &= 0xFFFBFFFF`（清 `CentreTurnGiveWay`，镜像 UI）。`modDefault(4)` 视为移除 `CustomTrafficLights` 组件；其余写回组件。
- `dryRun=true`：返回 `before/after`、`wouldWrite`、`wouldAddUpdatedTag`、`wouldRemoveCustomTrafficLights`，不写。
- 写入：快照 → `SetPattern(newFull)` + `SetComponentData<CustomTrafficLights>`（或 `modDefault` 时 `RemoveComponent<CustomTrafficLights>`）→ `AddComponent<Updated>`（若尚无）→ 返回 `rollbackToken` 与 `updatedTagAdded:true`、`note`。TTE 的 `PatchedTrafficLightInitializationSystem` 会在后续帧重建该节点信号分组/掩码；建议等几帧后再读 `/tte/intersection`。
- 从 CustomPhase 切到其他模式时，`CustomPhaseData` 缓冲保留（与 UI 一致；`Updated` 重跑后 TTE 按新模式重建 `LaneSignal`）。

### 3.7 `POST /tte/rollback`

Body/query：`{"token":"tte-1"}`。一次性消费令牌（取出即从字典删除）；TTE 须写就绪；节点须仍存在且带 `TrafficLights`（否则 409 `TTE_ENTITY_GONE`）。恢复：按快照写回/添加/移除 `CustomTrafficLights`、清空并重建 `CustomPhaseData`（先 `Clear()` 再逐项 `Add(T)`）；若原操作是 `pattern/set`（`RestoreNeedsUpdated=true`）则再加 `Updated`。返回 `{ok, action:"rollback", code:"TTE_ROLLED_BACK", rollback:{token, actionRolledBack, capturedUtc, entity, restored:true}}`。未知/已用/被淘汰 → 404 `TTE_ROLLBACK_TOKEN_UNKNOWN`。内存最多保留最近 32 个快照（超出淘汰最旧），仅当前进程有效；不会自动回滚因 DLC/重新读档导致的实体失效。

### 3.8 错误码一览

| HTTP | code | 触发 |
|---|---|---|
| 503 | `TTE_NOT_LOADED` | 进程未加载 `C2VM.TrafficToolEssentials` |
| 503 | `TTE_SURFACE_MISSING` | 程序集在但 4.2.0 类型缺失 |
| 503 | `TTE_VERSION_UNSUPPORTED` | 版本非 `4.2.0*` |
| 409 | `TTE_WORLD_MISMATCH` | `Mod.m_World` 与桥 World 不同 |
| 409 | `TTE_TRAFFIC_LIGHT_HOOK_FAILED` | `TrafficLightHookFailed` 为真（写） |
| 409 | `TTE_TRAFFIC_LIGHT_SYSTEMS_INACTIVE` | patched 初始化/模拟系统未同时启用（写） |
| 404 | `TTE_NODE_NOT_SIGNALIZED` / `TTE_PHASE_OUT_OF_RANGE` | 节点/相位不存在 |
| 409 | `TTE_NOT_CUSTOMIZED` / `TTE_NOT_CUSTOM_PHASE` / `TTE_GREEN_WAVE_MEMBER` / `TTE_DYNAMIC_PHASE_ACTIVE` / `TTE_GREEN_WAVE_PATTERN_ROLE` / `TTE_NO_PHASE_BUFFER` / `TTE_NO_MASK_BUFFERS` / `TTE_PHASE_TOPOLOGY_INVALID` | 写前置条件不满足 |
| 400 | `TTE_BAD_REQUEST` | 参数缺失/越界/JSON 非对象 |
| 405 | `TTE_POST_REQUIRED` | 写路径非 POST（桥层 `ModRoutePolicy` 也会先拦） |
| 404 | `TTE_UNKNOWN_ENDPOINT` | 未知 `/tte/*` |
| 500 | `TTE_INTERNAL_ERROR` / `TTE_WRITE_VERIFY_FAILED` / `TTE_ROLLBACK_FAILED` | 反射异常/回读不一致（写不一致时先自动恢复快照）/回滚异常 |
| 409 | （基础桥）`no city loaded…` | 列表/单查/写时城市未加载（复用 `TryGetCity`） |
| 503/500 | （桥层）外部处理器缺失/异常 | `RequestHandlers.DispatchExternalMod` 兜底 |

---

## 4. 安全设计与已知风险

1. **不硬引用 TTE 程序集**：csproj 未改；TTE 缺失/换版本只影响 `/tte/*`，基础桥照常。反射按 4.2.0 校验，版本不符即拒绝读写（`/tte/status` 仍可用）。
2. **写面最小**：只支持已定制节点的配时修改与模式切换；不提供创建/删除节点、不创建同步组、不改 Green Wave、不改自适应相位、不改相位拓扑/车道掩码（这些操作要么缺已证实的纯 ECS 安全路径，要么依赖 UISystem 状态与 `GwPatternAdapter` 复杂重排）。
3. **与 TTE 自身写入路径对齐**：`phases/set` 对齐 `UISystem.CallUpdateCustomPhaseData`（不发 `Updated`）；`pattern/set` 对齐 `UISystem.CallMainPanelUpdatePattern` + `UpdateEntity`（发 `Updated`、`modDefault` 移除组件、清 `0x40000` 位）。没有调用 `Call*` 方法，避免 `m_MainPanelBinding` 等 UI 状态空引用。
4. **并发**：`RequestHandlers` 所有方法都在模拟主线程（`BridgeSystem.OnUpdate`）执行；写 ECS 与游戏 Job 的同步依赖 Unity 的依赖管理。反射 `EntityManager.GetBuffer`/`SetComponentData` 为同步主线程 API；TTE 的 `GetBuffer(..., isReadOnly:true)` 仅用于读。
5. **反射脆弱性**：依赖私有字段名/方法签名（`m_Pattern` 经 public `GetPattern*` 访问；私有字段只读 `m_MinimumDuration` 等 public 字段与 `m_AvoidSignalGroup`；`GwPatternAdapter.RoleOf` 为 internal static）。TTE 升级须重新跑静态核对与实机冒烟。`TteRefl` 对 `EntityManager` 泛型重载按参数类型固定到 `Entity` 版（`HasComponent<T>(Entity)` 而非 `SystemHandle` 版）。
6. **性能**：`/tte/intersections` 对每个信号节点做若干次反射（组件取值 + 相位缓冲逐项反射），节点数很多时开销高于原生；默认 `limit=200`，最大 2000；`summary=true` 可跳过相位数组。未做缓存（保证数据新鲜）。`/tte/status` 的 `counts` 会遍历全部信号节点，仅适合诊断。
7. **回滚局限**：内存快照最多 32 个、进程退出/重载存档丢失；只恢复该节点组件与相位缓冲的捕获值，不恢复车道 `LaneSignal` 的瞬时状态（若 `pattern/set` 后 TTE 已重建掩码，回滚靠重新加 `Updated` 让 TTE 重算）；不处理回滚前其他系统对该节点的并发改动（如玩家随后又在 UI 改过）。**未捕获 `CustomPhaseData` 以外的缓冲（EdgeGroupMask/SubLaneGroupMask），因为写操作不修改它们。**
8. **存档持久化**：`CustomTrafficLights`（schema 13）与 `CustomPhaseData`（schema 5）均为 `ISerializable`，写入会被保存；若需“试验后彻底还原”，使用 `rollbackToken` 或重新载入写前存档。API 不是存档备份工具。
9. **实机状态未知**：尚未在运行游戏中验证反射绑定（尤其是 `IsGreenWaveMember()` 返回值、`RoleOf` 枚举名 `Free` 是否匹配、`AddComponent<Updated>` 的后续帧行为、`m_Settings.m_ExtraClearTimeTicks` 字段类型）。实机冒烟建议：先只读 `/tte/status` → `/tte/intersections?limit=5` → 选一个玩家已定制为 CustomPhase 的非绿波路口 → `dryRun:true` → 小改 1 秒 → 读回 → `rollback` → 再读回。

---

## 5. 实施/部署/回滚步骤（建议，未执行）

1. 审核并提交 `bridge/CS2MCP.Bridge/RequestHandlers.ModTte.cs`（以及 bridge-scout 的 `ModHost.cs` 路由/白名单、`HttpBridgeServer.IsMutatingPath` 接线）。本工作**没有** stage/commit git。
2. 离线构建：`dotnet build … -c Release -p:SkipDeploy=true --nologo --no-incremental`（已验证 0/0）。
3. 部署（需用户批准）：按既有流程备份当前已部署 `CS2MCP.dll`，复制 `bin\Release\CS2MCP.dll` 到游戏 Mods 目录并重启游戏；保持游戏存档备份。
4. 冒烟：`GET /tte/status`（看 `loaded/compatible/worldMatches/hookFailed/systems`）→ `GET /tte/intersections?limit=5` → `GET /tte/intersection?index=&version=` → `POST /tte/phases/set {dryRun:true}` → 实际小改并读回 → `POST /tte/rollback {token}` → 读回验证快照；模式切换同样先 `dryRun`，成功后再读回并观察后续帧。
5. 回滚交付：移除/停用 TTE 路由或恢复备份的 `CS2MCP.dll` 并重启；游戏内把对应路口模式切回 `vanilla`（或 `modDefault` 移除自定义组件）；必要时重载写前存档。API 级回滚见 §3.7。
6. 不在本轮做：MCP server 工具暴露（`mcp-server/src/index.ts` 的 tool schema/描述）、`/tte/groups` 只读列表（`SyncGroupSystem.GetAllGroups/GetIntersectionsInGroup` 已验证 public，可作后续迭代）、绿波/自适应相位写、JS 引擎调用。

---

## 6. 关键文件索引

| 文件 | 说明 |
|---|---|
| `bridge/CS2MCP.Bridge/RequestHandlers.ModTte.cs` | 本次实现（唯一修改的桥源文件） |
| `analysis/tte/TTE-INTEGRATION-REPORT.md` | 本报告 |
| `analysis/tte/decompiled/*.cs` | 反编译证据（TTE、Game、Unity.Entities 相关类型） |
| `analysis/tte/tte_all_types_ilspy.txt` | ILSpy 列出的 TTE 类型（779 项） |
| `tools/ilspycmd/tte_types.txt` | 任务提供的类型表 |

构建：`<user-home>\.dotnet\dotnet.exe build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental` → 0 警告 / 0 错误（未部署、未实机运行）。

---

# 迭代 2（2026-12-22 11:00）：原生信号节点实验性 bootstrap `POST /tte/customize`

背景：首版实机验证后，原生（未定制）`TrafficLights` 节点被 `TTE_NOT_CUSTOMIZED` 挡住。本轮只改 `RequestHandlers.ModTte.cs`，新增默认关闭的实验性初始化端点，并加固 `pattern/set` 进入 `customPhase` 的条件（要求 `EdgeGroupMask` 缓冲非空）。

## A. 首个原生死路口在 TTE UI 中如何被创建（证据）

1. **选中节点**：`UISystem.ChangeSelectedEntity`（`UISystem.cs:1726-1799`）：
   - 若节点已有 `CustomTrafficLights`：`m_CustomTrafficLights = GetComponentData<CustomTrafficLights>(entity)`；
   - 否则：`m_CustomTrafficLights = new CustomTrafficLights(Patterns.Vanilla)`（`UISystem.cs:1774-1778`）——即 `Initialisation()` 默认值：schema 13、pattern Vanilla、pedestrian multiplier 1、groupMask 0、timer 0、syncGroupId 0、useSyncedCycle false、useSequentialPhases false、dynamicPhaseMode 0、syncGroupBaseCycle 60、alwaysActive true、时间窗 255、其余运行态 0。
2. **选择预定义模式**（Vanilla / SplitPhasing / ProtectedCentreTurn）：`CallMainPanelUpdatePattern`（`UISystem.cs:10490-10645`）调用 `m_CustomTrafficLights.SetPattern((pattern & 0xFFFF0000) | num)`，非 Vanilla 清 `0x00040000` 位；随后 `UpdateEntity()`（`:1586-1713`，默认 `addUpdated:true`）：
   - 节点无 `CustomTrafficLights` → `AddComponentData<CustomTrafficLights>(node, m_CustomTrafficLights)`；
   - 节点有 `TrafficLights` 且 pattern != `ModDefault` → 不删除组件；
   - `AddComponentData<Updated>(node, default)`。
   - **不创建** `CustomPhaseData` / `EdgeGroupMask` / `SubLaneGroupMask` 缓冲——预定义模式不需要它们。
3. **TTE 初始化 job 如何消费**（`PatchedTrafficLightInitializationSystem.cs:327-420`）：
   - 对没有 `CustomTrafficLights` 的 chunk 使用 `new CustomTrafficLights(Patterns.ModDefault)`，再按 `m_Settings.m_DefaultSplitPhasing / m_DefaultAlwaysGreenKerbsideTurn / m_DefaultExclusivePedestrian` 生成 pattern；若 `(trafficLights.m_Flags & 2) != 0`（`MoveableBridge`）强制 Vanilla。因此 **ModDefault 只是“缺组件节点”的内部哨兵**，不会被 UI 持久化为组件（UI 选 ModDefault 时 `UpdateEntity` 执行 `RemoveComponent<CustomTrafficLights>`）。
   - chunk 有 `CustomTrafficLights` 且 `GetPatternOnly()==CustomPhase && 三个缓冲都存在 && CustomPhaseData.Length>0` → `ValidateBuffer` + `CustomPhaseProcessor.ProcessLanes`（按 `EdgeGroupMask/SubLaneGroupMask` 给每条车道赋 `GroupMask` 位）。
   - 否则进入预定义分支：`PredefinedPatternsProcessor.IsValidPattern(edgeInfoArray, pattern)`（`PredefinedPatternsProcessor.cs:13-63`）：有火车轨道 → false；`SplitPhasing(1)` 要求边数 ≤ 7；`ProtectedCentreTurn(2)` 要求无 track 车道且恰有 4 条带直行车道（car/publicCar/track straight > 0）的边；否则无效 → `pattern = Vanilla` 并 `customTrafficLights.SetPattern(pattern)`。有效则 `SetupSplitPhasing` 或 `SetupProtectedCentreTurn`，其余（Vanilla/CustomPhase 等）走原版车道分组 `ProcessVehicleLaneGroups / ProcessPedestrianLaneGroups / InitializeTrafficLights`。`nativeArray4[i] = customTrafficLights` 写回组件。
   - 结论：给原生节点加一个默认 `CustomTrafficLights(pattern=SplitPhasing/ProtectedCentreTurn/Vanilla)` + `Updated`，与 UI 首次选择该模式**完全同构**；TTE 自己按几何验证/计算，不合适时自动回退 Vanilla，不会留下坏配时。
4. **为什么不能自动做 `customPhase`**：
   - `CallMainPanelUpdatePattern` 在 CustomPhase 分支只确保缓冲存在（`AddComponent<CustomPhaseData/EdgeGroupMask/SubLaneGroupMask>`，为空缓冲），并设 pattern CustomPhase；真正的相位由 `CallAddCustomPhase`（`UISystem.cs:10865-10885`）逐个 `Add(new CustomPhaseData())`；车道分组位由 UI 小工具交互计算后通过 `CallUpdateEdgeGroupMask`（`:11004-11077`，内部 `SeedSubLaneMasksFromEdgeMask`/`CustomPhaseUtils.SeedSubLaneMask`）与 `CallUpdateSubLaneGroupMask`（`:11202+`）下发（`.mjs` 中 `CallUpdateEdgeGroupMask`/`CallUpdateSubLaneGroupMask`/`CallAddCustomPhase` 各被调用）。没有自动从几何生成默认掩码的入口。
   - `CustomPhaseProcessor.ProcessLanes`（`CustomPhaseProcessor.cs:238-308`）：只有 `CustomPhaseUtils.TryGet(edgeGroupMasks, edge, pos, out result) >= 0` 时才会给车辆车道设置 `GroupMask`；否则车辆 `m_GroupMask` 保持 0（行人 `ushort.MaxValue`）。`ValidateBuffer`（`CustomPhaseUtils.cs:322-365`）只做越界位裁剪（`ClampGhostBits/ClampSignal/ClampTurn`），不会补全空掩码。即空 `EdgeGroupMask` 会导致**所有机动车道永绿不了**，属于不安全状态。
   - 若我用反射调用 `UISystem.Call*` 来做作者化：这些方法依赖 `m_SelectedEntity`、`m_MainPanelBinding.Update()`、UI gizmo/JS 对掩码的计算，且 `CallUpdateEdgeGroupMask` 需要前端算好的 `EdgeGroupMask[]` JSON；桥没有 JS 引擎，无法可靠驱动，故不采用。
   - TTE 加载期自愈（`PatchedTrafficLightInitializationSystem.cs:1535-1650` 区段）：CustomPhase 但无相位 → 改回 Vanilla（清了 dynamic mode）；CustomPhase 有相位但缺掩码缓冲 → 只创建**空**缓冲。不提供相位/掩码自动生成。
   - 另：`SyncGroupSystem` 等也没有“从预定义模式生成 CustomPhase 缓冲”的方法（已检索反编译代码，无 ToCustomPhase/SeedDefault 类入口）。

## B. 可行方案与边界

- **安全可做**：对无 `CustomTrafficLights` 的原生信号节点，按 UI 同构方式添加默认 `CustomTrafficLights(Patterns.{Vanilla|SplitPhasing|ProtectedCentreTurn})` 并加 `Updated`。随后节点由 TTE 管理：现有 `/tte/pattern/set` 可在 vanilla/splitPhasing/protectedCentreTurn/modDefault（移除组件）间切换；`/tte/rollback` 可移除组件恢复原状。
- **条件可做**：`customPhase` 仅当节点**已存在**先前在 TTE UI 作者化过的 `CustomPhaseData`（2..16 相）、`EdgeGroupMask`（非空）、`SubLaneGroupMask` 三个缓冲（例如曾切到 `modDefault` 被 UI/桥移除组件，或外部保留了缓冲），此时 `/tte/customize` 添加全新默认组件并设 pattern CustomPhase；不改动缓冲。对真正原生节点返回 409 `TTE_CUSTOM_PHASE_NEEDS_UI_CONFIG`，说明须先在游戏内作者化相位/车道掩码一次（之后 `phases/set`、`pattern/set` 即可用）。
- **不做**：`modDefault` 作为 bootstrap 目标（内部哨兵，等价于保持原生；返回 400 说明）；`customPhase` 自动合成；`SplitPhasingAdvancedObsolete(3)`；带 `LevelCrossing/MoveableBridge/IsSubNode` 标志的特殊节点（返回 409 `TTE_NODE_SPECIAL_SIGNAL_FLAGS`；moveable bridge 会被 TTE 强制 Vanilla）。
- 与 lead 的追问对应：**不存在**“先设 splitPhasing 让初始化自动生成相位缓冲再转 customPhase”的机制；预定义模式不使用/不生成 `CustomPhaseData`，所以想用 `/tte/phases/set` 必须先有游戏内 CustomPhase 作者化数据。桥的 bootstrap 解决的是“原生节点 → TTE 管理的预定义模式（零缓冲、TTE 自己算配时）”，并为将来预作者化缓冲的节点保留 customPhase 恢复入口。

## C. 新端点 `POST /tte/customize`（experimental，默认关闭）

- 路由：`POST /tte/customize`（不在 `ModRoutePolicy` 只读白名单中 → 桥层自动按 mutating 要求 POST；`TteCustomize` 内再校验 POST，非 POST → 405 `TTE_POST_REQUIRED`）。
- Body（JSON，或同名 query；body 优先）：
```json
{"index": 12345, "version": 1, "pattern": "splitPhasing", "experimental": true, "dryRun": true}
```
  真实写入：`{"index":12345,"version":1,"pattern":"splitPhasing","experimental":true,"dryRun":false,"confirm":true}`
- 参数语义：
  - `experimental=true`：**每次调用都必须**（含 dryRun），否则 403 `TTE_EXPERIMENTAL_REQUIRED`。
  - `pattern`：`vanilla(0) | splitPhasing(1) | protectedCentreTurn(2) | customPhase(5，仅限已有作者化缓冲)`；别名 `custom/custom_phase`、`split_phasing`、`protected_centre_turn` 等；`modDefault/4` → 400（解释哨兵语义）；其他 → 400 `TTE_BAD_REQUEST`。
  - `dryRun`：**省略时默认为 true**（与其它写端点不同，本端点更保守）。只返回 before/after 预览，不写 ECS。
  - `confirm`：仅 `dryRun=false` 时必须为 true，否则 400 `TTE_CONFIRM_REQUIRED`。
  - `index` / `version`：必填，节点实体 id。
- 守卫（dryRun 与真实写都执行，除 hook/系统启用只在真实写时要求）：
  - TTE 4.2.0 可用（`TTE_NOT_LOADED` / `TTE_SURFACE_MISSING` / `TTE_VERSION_UNSUPPORTED` / `TTE_WORLD_MISMATCH` / 写时 `TTE_TRAFFIC_LIGHT_HOOK_FAILED` / `TTE_TRAFFIC_LIGHT_SYSTEMS_INACTIVE`）。
  - 403 实验门禁；400 参数/确认错误；409 城市未加载（`TryGetCity`）。
  - 404 `TTE_NODE_NOT_SIGNALIZED`：节点不存在或无 `TrafficLights`/`Node`。
  - 409 `TTE_NODE_SPECIAL_SIGNAL_FLAGS`：`TrafficLightFlags & 7 != 0`（LevelCrossing=1 / MoveableBridge=2 / IsSubNode=4）。
  - 409 `TTE_ALREADY_CUSTOMIZED`：节点已有 `CustomTrafficLights`（返回当前 pattern；应改用 `/tte/pattern/set` 或 `/tte/phases/set`）。
  - `pattern=customPhase`：缺任一缓冲 → 409 `TTE_CUSTOM_PHASE_NEEDS_UI_CONFIG`；相位数不在 2..16 → 409 `TTE_PHASE_TOPOLOGY_INVALID`；`EdgeGroupMask` 为空 → 409 `TTE_CUSTOM_PHASE_NEEDS_UI_CONFIG`。
- 写入步骤（真实写）：
  1. `TteCaptureSnapshot(rt, node, "customize", restoreNeedsUpdated:true)`：记录 `HasComp=false`、已有的相位缓冲（若为 customPhase 预作者化场景；原生节点为 false/空）。
  2. `Activator.CreateInstance(CustomTrafficLights)`（公共无参构造，等价于 `new CustomTrafficLights(Patterns.Vanilla)` 的 Initialisation 默认值）→ 反射 `SetPattern((uint)pattern)`。
  3. `EntityManager.AddComponentData<CustomTrafficLights>(node, fresh)`（反射泛型）→ `AddComponent<Updated>(node)`（若尚无）。
  4. 同步回读校验：组件存在、`GetPatternOnly()==pattern`、`m_DynamicPhaseMode==0`、`!IsGreenWaveMember()`；不符则用快照还原并 500 `TTE_WRITE_VERIFY_FAILED`。
  5. 保存快照（最近 32 个，与其它写共用表）并返回 `rollbackToken`。
- 响应（真实写）：`{ok:true, dryRun:false, experimental:true, action:"customize", code:"TTE_CUSTOMIZED", entity:{index,version}, before:{customized:false, pattern:null, hasCustomPhaseData, phaseCount, hasEdgeGroupMask, edgeGroupMaskCount, hasSubLaneGroupMask, updatedTagPresent, trafficLightFlags, trafficLightState, signalGroupCount}, after:{customized:true, pattern, patternValue, fullPatternValue, freshDefaultComponent:true, createsBuffers:false, addsUpdatedTag:true, reusesExistingPhaseBuffers:false}, changed:true, updatedTagAdded:true, rollbackToken:"tte-N", note}`；dryRun 时 `code:"TTE_DRY_RUN"`、`wouldWrite:true`、无 token。
- `note` 会明确提示：预定义模式由 TTE 的 `PatchedTrafficLightInitializationSystem` 下一帧按几何验证（SplitPhasing：无火车轨道且边数 ≤ 7；ProtectedCentreTurn：恰 4 条带直行车道边且无 track 车道；不满足 TTE 自行回退 Vanilla）——应等几帧后 `GET /tte/intersection` 确认实际生效的 pattern。
- 回滚：`POST /tte/rollback {token}` 对原生节点快照（`HasComp=false`、`HasPhases=false`）→ 若当前有组件则 `RemoveComponent<CustomTrafficLights>`，不触碰任何节点缓冲（bootstrap 从未创建），然后 `RestoreNeedsUpdated=true` → 再加 `Updated`，让 TTE 按“无组件节点”的 ModDefault/Vanilla 逻辑重建。原生节点回到**无 CustomTrafficLights、无 CustomPhaseData/EdgeGroupMask/SubLaneGroupMask** 的原状（TTE 只在子车道上加/清 `ExtraLaneSignal`，不在节点上留缓冲）。若为预作者化 customPhase 恢复场景，回滚只移除组件并恢复（原样）缓冲。
- `pattern/set` 加固：`newPattern==5` 时除要求 `EdgeGroupMask` 缓冲存在外，还要求其 `Length > 0`（否则 409 `TTE_NO_MASK_BUFFERS`，原因同 A.4）；`SubLaneGroupMask` 存在性检查保留。
- `/tte/status` 的 `endpoints` 增加 `experimentalWritePost: ["/tte/customize (requires experimental=true; dryRun defaults to true; real write requires dryRun=false&confirm=true)"]`。

## D. 验证（本轮）

- 仅修改 `bridge/CS2MCP.Bridge/RequestHandlers.ModTte.cs` 与 `analysis/tte/` 下报告/反编译产物；未改其它桥源文件、未部署、未重启、未操作游戏、未提交 git。
- 独立构建：将当前 `bridge/CS2MCP.Bridge/*.cs + *.csproj`（59 个 .cs）复制到 `analysis/tte/build/src/` 后执行 `<user-home>\.dotnet\dotnet.exe build analysis\tte\build\src\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental` → **0 警告 / 0 错误**；产物 `analysis/tte/build/src/bin/Release/CS2MCP.dll` 1,150,976 B，2026-12-22 11:01:50，SHA-256 `49F4CA1DA027CF877E3FFF8677E812ECCFA742ECA77CB77413AF7332653876E1`（隔离目录，不覆盖共享 bin，不触发部署）。
- 新增/复用的反射成员名均已在反编译类型中出现：`SetPattern(uint)`、`GetPatternOnly()`、`IsGreenWaveMember()`、`m_DynamicPhaseMode`、`CustomTrafficLights()` 公共无参构造、`EntityManager.AddComponentData<T>(Entity,T)` / `AddComponent<Updated>` / `RemoveComponent<T>`。
- 仍未实机验证：`/tte/customize` 未在任何运行中的游戏执行；首次实机冒烟建议：`POST /tte/customize {index,version,pattern:"splitPhasing",experimental:true}`（默认 dryRun=true，看 before/after）→ `{…,dryRun:false,confirm:true}` → 等几帧 `GET /tte/intersection` 确认 pattern（若被 TTE 回退则显示 Vanilla）→ `POST /tte/rollback {token}` → `GET /tte/intersection` 确认 `tte:null`（并可用 `/tte/status` 的 `customizedNodes` 计数确认没有残留 CustomTrafficLights）。
