<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T13-POWER-PRECHECK.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T13-POWER-PRECHECK.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t13 — 只读 `/power/line/precheck` 电网建线预检原型：实现、自测与边界证据

- 任务：t13（依据 t12《POWER-LINE-PRECHECK-SPEC-20261223.md》）
- 执行者：bridge-mod-engineer
- attempt_id：77b9fba3-66d9-4bf5-bfdd-ba0aaee93e69
- 日期：2026-12-23（Asia/Shanghai）
- 结论：已新增独立 `RequestHandlers.PowerGrid.Precheck.cs`，实现只读 `POST /power/line/precheck` 几何/规则预检原型；`SkipDeploy` 构建成功（exit 0，0 warning / 0 error）。**新 DLL 未部署、未重启/重载游戏；本轮未向 live 桥发任何 HTTP 请求（无 GET/POST），未写游戏/Mod/存档。** `nativeValidated` 始终 false；原生 ApplyMode.Clear/Temp 校验未实现，留给后续实机验证与 native 层任务。

## 1. 改动文件（尽量少改共享文件）

| 文件 | 变更 | 最终 SHA-256 |
|---|---|---|
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.PowerGrid.Precheck.cs` | **新增** 1,227 行：`PowerLinePrecheck` handler、端点解析、候选曲线、切片/坡度/单跨估算、粗冲突提示、响应/错误合同 | `15B937458D288BB0E973671AF5B790966A5EEE871DB15FF2265A0C770D994C33` |
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.cs` | `Handle` switch 仅增加 1 个 case：`case "/power/line/precheck": return PowerLinePrecheck(request);`（在 census cases 之后） | `72DBA32690613DE3018928386F9AA0772E4373F93629CF221D5FF616940E42B5` |
| `cs2-comayor/bridge/CS2MCP.Bridge/HttpBridgeServer.cs` | `IsMutatingPath` 增加 `if (path == "/power/line/precheck") return false;`（3 行注释+判断，显式登记为不改持久状态的非写路由；行为与原默认非变更一致） | `18AF7E1852B4F4C1C608C64BF5E1D2047DBC7D82FD26F4F3F378C16D3FB3F154` |

未修改任何其它源码、既有路由行为、t3/t6/t11 rail 逻辑、t8 census 逻辑、MCP wrapper 或构建配置。`/power/grid` 等只读路由保持不变。

## 2. 路由与参数合同

- `POST /power/line/precheck`（handler 内强制 POST；GET/PUT 等 → 405 `METHOD_NOT_ALLOWED` 并说明用 POST）。参数可放 query 或 `application/json` body，**body 中非 null 属性优先**（复用既有 `RailMoveParseJsonBody/RailMoveRead*` 解析器）。`IsMutatingPath` 返回 false（非持久写入类），与 `/build/road/connect?dryRun=true` 同类。
- 参数：

| 参数 | 规则 |
|---|---|
| `prefab` | 必填，必须是 4 个可建名之一（**精确、大小写敏感**）：`High-voltage Line`、`High-voltage Ground Cable`、`Low-voltage Line`、`Low-voltage Ground Cable`。Marker、其它 PowerLinePrefab、其它网络 → 422 `UNSUPPORTED_PREFAB`（detail.reason = `marker` / `not_power_line_prefab` / `not_in_allowlist` / `unknown_prefab`，并列表 allowlist） |
| `x1,z1` / `x2,z2` | 世界坐标（米）；某端未给对应 `startNode`/`endNode` 时两端坐标必须齐备，否则 400 `BAD_REQUEST`。NaN/Inf/超 float 范围 → 400 `BAD_REQUEST` |
| `startNode,endNode` | 可选 `index:version`；显式节点优先于该端坐标（若同时给坐标，坐标被忽略并加 warning）。实体不存在/无 `Node` → 404 `NODE_NOT_FOUND`；同 Index 但 Version 不同（经 `NetEdgeQuery` 找当前节点）→ 409 `NODE_VERSION_MISMATCH`。显式节点无兼容 incident 边层 → 422 `ENDPOINT_LAYER_INCOMPATIBLE`；无 incident 边时 warning `EXPLICIT_NODE_LAYER_UNKNOWN_*` |
| `e1,e2` | float 可选，默认 0；仅 free 坐标端生效：`clamp(e, -30, 60)` 后加到该端 `Position.y`（与 `/build/road/connect` 完全一致）。snap-node/snap-segment/explicit-node 端点忽略并 warning `E_IGNORED_FOR_*`；e 被 clamp 时 warning `E_CLAMPED_BY_BRIDGE_*`。free 端最终 clamped e 不在 prefab `PlaceableNetData.m_ElevationRange` 内 → 422 `ENDPOINT_ELEVATION_OUT_OF_PREFAB_RANGE` |
| `cx,cz` | 可选，必须成对；非有限/缺一 → 400 `BAD_REQUEST`。仅对无 `GeometryFlags.StraightEdges` 的 prefab（Ground Cable）建模二次过控点转三次 Bezier；架空 Line 请求 cx/cz → warning `CURVED_REQUEST_IGNORED_FOR_STRAIGHT_EDGES` 并强制直线 |
| `snap` | float 可选，默认 8，clamp [0,50]；仅坐标端点使用（显式 node 无效） |
| `native` | bool 可选，默认 true；原型始终不运行 native：请求 true → `nativePrecheck.ran=false, reason="native-geometry-gate-disabled-not-implemented"` + warning；false → reason `"native-disabled-by-request"`；均返回 200 几何结果 |
| `detail` | `full|summary`，默认 full；summary 时 `segmentation.segments/conflicts/checks` 为空并带 `*SuppressedBySummaryDetail:true`，仍给 totals/predicted/verdict/native 状态 |

- 其它确定性错误：`409 PREFAB_LOCKED`（detail 给 live unlockedAlternatives，禁 force）；`409 TOOL_BUSY`（四个 Bridge 工具任一 IsBusy，不排队）；`422 SAME_ENDPOINT`（两端解析为同一非 Null 节点/实体，与 ConnectRoad 同规则）；`422 LENGTH_TOO_SHORT`（端点平面距 <4m，bridge 限制）；`422 LENGTH_TOO_LONG`（>1500m，bridge 一次性限制，提示拆分；注明不是 native LongDistance）；`422 ENDPOINT_NOT_FINITE`（解析端点/Bezier 非有限）；`409 NODE_VERSION_MISMATCH`。错误信封 `{ok:false, code, error, detail, frameIndex}`（复用 `RailError` 格式）。

## 3. 计算口径（明确实读 vs 近似）

### 3.1 实读（真实 prefab/ECS/terrain，只读）

- prefab 实时字段：`PowerLinePrefab/NetData/NetGeometryData/PlaceableNetData/LocalConnectData` + live `IsLocked`：required/connect/localConnect layers、width、maxSlope、elevationRange、`m_EdgeLengthRange.max`、`m_ElevatedLength`、`m_MaxPylonDistance`、`m_Hanging`、`m_ElevationLimit`、geometry flags、straightEdges、underground、bridgeEClamp。响应 `prefab` 块逐项输出这些实读值。
- 端点：坐标端复用**既有 `ResolveBuildEnd`**（与 `/build/road/connect` 完全相同的 NetEdgeQuery/layer 双向兼容测试/最近 node 优先→最近 curve split→free terrain、snap clamp、Elevation 均值）；显式 node 直接读 `Node.m_Position`、`Elevation` 平均 (x+y)/2；e 处理与 ConnectRoad 同。
- 候选曲线：mirrors `/build/road/connect`：StraightCurve，或 Ground Cable 带 cx/cz 的二次→三次 Bezier；随后 `NetUtils.AdjustPosition(raw, start.Entity!=Null, false, end.Entity!=Null, ref heightData)` 与 `b.y/c.y += lerp(start.Elevation,end.Elevation,1/3,2/3)`、`a=start.Position,d=end.Position`。StraightEdges prefab 强制直线（忽略 cx/cz）。响应 `candidate.curve` 给最终 a/b/c/d、planar/3D 长度、rise、mainCurveSlopeRatio、threshold、equivalent slope；`curveMode` 标明 straight/quadratic-to-cubic/native-straight-edges-forced。
- 粗冲突候选仅读现有只读 query：`PlacedRoadQuery`（已排除 Temp/Deleted/Owner）中的 placed 边 + `PlacedBuildingQuery` 中的已建建筑；输出真实 entity/prefab 与近似距离。

### 3.2 近似/派生（全部标 approx，未调用游戏校验）

- **分段**：按 t12 `CourseSplitSystem.TryAddCoursePhase2` 公式 `N = ceil((planarLength − 0.16) / spanCap)`，spanCap=`NetGeometryData.m_EdgeLengthRange.max`（power prefab 为 m_MaxPylonDistance；elevated 用 m_ElevatedLength，两者 power 实测同值）；采用**单精度 float 运算**匹配原生边界：自测边界 L=0/0.16/180/**180.16**→1、181→2、**360.16**→2、360.17→3、540→3（span 180）；span 90 时 90/90.16→1、91→2、180→2、181→3。等平面弧长切片由候选 Bezier 128 段采样查找 t，输出每段 `index,t0,t1,arcLengthMeters(=planar slice),planarLengthMeters,chord3dMeters,riseMeters,slopeRatio,slopePercent,startPoint,endPoint,withinSingleSpan,withinLongDistanceTolerance,confidence:"approx-derived-from-t12-formula; NOT native CutCourse output"`。`longDistanceThreshold = spanCap*1.1`。这不是原生 CutCourse/SampleCourseHeight/CalculateElevation 输出。
- **坡度**：mainCurveSlopeRatio=`|d.y−a.y| / max(0.1, curvePlanar)`，与 `maxSlope + 0.0005` 比较；每段另报 `slopeRatio`（`|rise|/max(0.1,各自planar)`）。原生还查起终节点几何坡度（2×阈值）、地形、水面、特殊形状，未建模。
- **端点高度**：free 端 clamped e 与 prefab elevationRange 的硬规则；snap/node 端只读/报告 Elevation 并在超出范围时 warning `ENDPOINT_ELEVATION_OUTSIDE_PREFAB_RANGE_APPROX_*`（不硬拒）；`BRIDGE_ELEVATION_CLAMP_LIMITS_PREFAB_RANGE` 提醒 Ground Cable 原生 [-50,-10] 而桥 clamp 仅 [-30,60]，低于 −30 不可达（t12 H6）。
- **粗冲突扫描**：候选曲线 24 个平面采样点 vs 现有 placed 边 8 个采样点（平面中心线最小距离）；clearance gap = 中心距 − 候选中线半宽(DefaultWidth/2) − 对方半宽(DefaultWidth/2 或 4m)；建筑用中心点 vs 候选采样点距离 − 候选中线半宽 − `0.5*max(lot宽,lot高)` 半径。AABB 粗筛后 gap≤2m 列冲突：`kind:"existing-edge"|"building"`, real entity/prefab, `distanceMeters/clearanceGapMeters`（可负）, `centerlineDistanceMeters`, `approx:true`, `severityHint:"possible-overlap"(gap≤0)|"near-corridor"`, note。固定最多返回 100 条（totalFound/truncated 另报）。**不扫描树/道具/水/分区，不复刻 CollisionMask/3D clearance/NetIterator.ObjectIterator**。
- **predictedErrorTypes（近似推断，永不写入 nativePrecheck.errors）**：possible-overlap 冲突 → `OverlapExisting`；planned segment 超 span/长距容差 → `LongDistance`；main slope 超阈值 → `SteepSlope`。均 `confidence:"approx"` + 原因。其它原生错误（InvalidShape/NotEnoughClearance/InWater/LowElevation/ExceedsCityLimits 等）未建模，不凭空生成。
- **verdict**：`nativeBuildWouldPass:null`、`nativeRawWouldAllowApply:null` 始终；`approxGeometryClear` = predictedErrorTypes 为空；`mayAttemptActualBuild` 仅作几何启发式建议（同上），note 明示 nativeValidated=false、不保证游戏接受；`confidence:"approximate-geometry-only"`；`blocking` 列 predicted 类型；summary 明示非原生批准/拒绝。

### 3.3 native 未运行声明

顶层与嵌套：
```
nativeValidated: false
nativePrecheckAvailable: false
nativePrecheckVerified: false
nativePrecheck: { available:false, verified:false, requested:..., ran:false, reason:"native-geometry-gate-disabled-not-implemented"|"native-disabled-by-request", mode:null, wouldAllowApply:null, errors:[], warnings:[], tempEdges:[], tempNodes:[], note:"...intentionally not implemented/enabled..." }
```
- 原因：t12 §3 要求的 native 预检必须复用游戏 `ValidationHelpers.CheckOverlap/ValidateEdge` 与工具管线的 `ApplyMode.Clear` Temp/Error/图标状态机，需在游戏主线程/工具帧中短暂创建 Temp 实体并满足零残留自审+外部只读前后比对+人工审查后才能 `verified=true`。本原型按 t12 §2.4 门禁（`nativePrecheckAvailable=false`, `nativePrecheckVerified=false`）**未实现也不调用**这些路径；避免未证明零残留就激活/清理工具。因此 `errors[]/tempEdges[]/tempNodes[]` 故意为空，原生校验是否通过/失败未知（null）。**绝不把 predictedErrorTypes/conflicts/segments 表述为原生 ValidationHelpers 结果。**
- `zeroResidue:{required:false,pass:true,staticAudit:{applyCalled:false,toolSystemTouched:false,toolQueued:false,ecsWrites:0,tempCreation:false}, note:"geometry-only prototype..."}`：没有工具调用/Temp 创建/Apply，故不存在残留；这不是对 native Clear 模式的零残留证明。

## 4. 只读/零写审计

新文件 `RequestHandlers.PowerGrid.Precheck.cs`（1,227 行）全文 token 统计：

| token | 次数 |
|---|---:|
| `SetComponentData` | 0 |
| `AddComponent` / `AddComponentData` / `RemoveComponent` | 0 |
| `DestroyEntity` / `CreateEntity` / `CreateEntityQuery` | 0 |
| `GetRefRW` / `GetRefRO` / `SetBuffer` / `AddBuffer` | 0 |
| `TryQueue` | 0 |
| `ApplyMode.Apply` / `m_Applied` / `EndFrameBarrier` | 0 |

- 实际读取仅 `GetComponentData<T>`（15 处，均用于 Node/Edge/Elevation/NetData/NetGeometryData/PlaceableNetData/LocalConnectData/PrefabRef/Curve/Transform/BuildingData 等只读数据）、`HasComponent<T>`（21）、`HasBuffer<ConnectedEdge>`（1）、`GetBuffer<ConnectedEdge>(..., isReadOnly:true)`（1）、既有只读 EntityQuery `ToEntityArray(Allocator.Temp)`（4：NetEdgeQuery/NetPrefabQuery/PlacedRoadQuery/PlacedBuildingQuery）、`PrefabSystem.GetPrefab`、`IsLocked`、`ResolveBuildEnd`、`NetUtils.StraightCurve/AdjustPosition`、`MathUtils` 纯函数。未创建 query、未调用任何工具系统方法、未调用 Apply/UpdateCourse、未写文件/存档/日志。
- `ApplyMode` 字样只出现在注释/响应 note 文本中（说明 native 未运行），没有任何代码路径。
- 共享文件仅：`RequestHandlers.cs` 一个 switch case；`HttpBridgeServer.cs` 一行只读白名单（`/rail/node/move*` 仍 true；census/rail 只读不变）。

## 5. 验证

### 5.1 SkipDeploy 构建（最终）

```
dotnet build cs2-comayor/bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj -p:SkipDeploy=true
```
- SDK 8.0.428 `<user-home>\.dotnet\dotnet.exe`（DOTNET_ROOT 设置）。
- 结果：`CS2MCP.Bridge -> ...\bin\Debug\CS2MCP.dll`；**已成功生成，0 个警告，0 个错误；exit 0**。日志 `rail-surgeon-t13-build.log`。
- 最终产物：`bin/Debug/CS2MCP.dll` **1,797,120 B**，2026-12-23T13:48:35，SHA-256 `2A73B0610A25ECFB80BD5CF99651240C1D90FFA3693417CB976DDB6881C79CD3`；PDB 同步。**未复制到 Mods。**
- 编译期间修正：`Temp` 需全名 `Game.Tools.Temp`；`PowerPrecheckFinite` 补 `Bezier4x3` 重载；minDistance lambda 类型改为 `float2[]`；移除重复匿名属性；分段公式改为单精度以对齐 t12 边界。最终 0 warning。
- live Mod 仍为 t8 构建：`CS2MCP.dll` 1,658,368 B，SHA-256 `38178E8624C538FB7D88D80FB1D5987D7DAA022B4D358DD2D954F6B7AE2FA5B1`，LastWrite 2026-12-23T12:28:39；`CS2MCP.pdb` `97A4EB038F9A242699FEC86EEAA8AD9C7F0D1D095E6162E9C673FF0D31097F9C`。构建前后 live 未变。

### 5.2 反射自测（`rail-surgeon-t13-selftest.log`，针对最终 DLL SHA-256 `2A73…9CD3`）

- 门禁：`/power/line/precheck` IsMutatingPath=**False**（只读分类）；`/power/grid` False；`/rail/node/move` True；`/rail/graph` False；`/state` False。
- 方法存在：`PowerLinePrecheck` present=True；`GetPowerGrid/GetTramCensus/GetBusCensus/GetSeaportCensus/RailMoveNode/RailMoveNodeUndo` 均仍 present=True。
- `PowerPrecheckSpanCount(L, spanCap)` 单精度边界自测（全部符合 t12 预期）：
  - spanCap=180：L=0→1，0.16→1，180→1，**180.16→1**，181→2，**360.16→2**，360.17→3，540→3；
  - spanCap=90：90→1，90.16→1，91→2，180→2，181→3。
- `PowerPrecheckFinite(float)`: NaN→False，1.0→True，+Inf→False。

### 5.3 未做（运行时边界）

- **未部署**新 Debug DLL/PDB；未重启/重载游戏或 Mod；**本轮没有向 live 桥发送任何 HTTP 请求**（连 GET 也没有；因此新 precheck 路由的真实 200/4xx 响应、延迟、冲突提示命中率均未实机验证）。未修改 live、游戏、Mod、存档；没有发 POST，也没有调用 Apply/建线。
- 实机验证方法（获准部署后，verifier/后续任务）：
  1. 部署并读 `/ping` 确认新 DLL；在暂停存档上保持 `/build/tools/status` 全 Idle、`/state` frameIndex 不变，记录 `/power/grid`/`/city/road-graph?nets=all`/`/city/roads`/`/city/services`/`/city/notifications` 基线哈希。
  2. 参数/错误合同：对 Marker（High-voltage Marker、Low-voltage Marker - Small）、Tram Track、不存在的 prefab、大小写错误名 → 422 `UNSUPPORTED_PREFAB` 及 reason；缺坐标/NaN/∞/cx 单独 → 400 `BAD_REQUEST`；`LENGTH_TOO_SHORT(<4m)`、`LENGTH_TOO_LONG(>1500m)`、`SAME_ENDPOINT`、`ENDPOINT_ELEVATION_OUT_OF_PREFAB_RANGE`（HV Line e=-40/e=20；LV Ground Cable 无 e 默认0）→ 422；显式节点错 id → 404、改 version → 409、低层节点配 HV → 422；Ground Cable e=-40 应 200 且 warning E_CLAMPED/BRIDGE clamp limits；请求 `native=true` 应 `nativeValidated:false,nativePrecheck.ran:false,reason=native-geometry-gate-disabled-not-implemented` 且 nativePrecheck.errors=[]。
  3. 响应断言：所有成功响应 `ok:true,readOnly:true,wrote:false,applyCalled:false,nativeValidated:false,nativePrecheckAvailable:false,nativePrecheckVerified:false,verdict.nativeBuildWouldPass:null,nativePrecheck.ran:false,nativePrecheck.errors:[]`；近似字段 segments/conflicts/predictedErrorTypes 带 approx/confidence 说明；summary detail 时 segments/conflicts/checks 为空且 totals/verdict 保留。
  4. 已知历史失败输入（t12 的 OverlapExisting 样例坐标）：调用 precheck 看 `conflicts[]`/`predictedErrorTypes[]` 是否给出 `possible-overlap`/`OverlapExisting` 提示（仅近似召回评估，不要求与原生完全一致）；同时调用 `/build/road/connect?...&dryRun=false`（需用户批准/备份档）记录实际 409 错误名与后验 `/power/grid` 新边/长度，与 precheck 提示对照——parity 仅用于评估近似质量，**不改变 nativeValidated=false**。
  5. 只读零残留：precheck 前后上述只读集合哈希一致、`/build/tools/status` 全 Idle、无 Temp/新边/新图标/资金变化；因 geometry-only 不触工具，预期成立。native ApplyMode.Clear 模式若未来实现，须按 t12 §3 单独完成 self-audit/10 次重复/外部前后比对后才可把 verified 置 true；本任务未做。
  6. 性能：冲突扫描遍历 placed 边/建筑；实际延迟与内存需实机测量（预计在 10s 主线程超时内，但未测）。
- 不声称：本接口不是原生 ValidationHelpers.CheckOverlap/ValidateEdge 等价实现；`mayAttemptActualBuild=true` 不代表游戏会接受，`false` 也不代表原生错误枚举已确认；不预测 native 最终端点高度/CutCourse 精确分段/信号/资金/水位/地形合法性。

## 6. 证据文件

- `cs2-feasibility/evidence/RAIL-SURGEON-T13-POWER-PRECHECK.md`（本文件）
- `cs2-feasibility/evidence/rail-surgeon-t13-build.log`（最终 SkipDeploy 构建输出）
- `cs2-feasibility/evidence/rail-surgeon-t13-selftest.log`（最终 DLL 反射自测：门禁/handler/span 边界/finite）
