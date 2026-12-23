<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T9-VERIFY.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T9-VERIFY.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# Rail Surgeon t9 — t6+t8 冻结构建统一复验：只读回归 / 四域 census / 单节点微位移 + 撤销实机验收

- 任务：t9（verification，独立于 t6/t8 实现者）
- 验收人：rail-verifier
- attempt_id：`b4c96e78-8619-42eb-b014-7c538d626d39`
- 时间：2026-12-23 12:27–12:40（Asia/Shanghai）
- 被验对象：`cs2-comayor` HEAD `a14c8beec843a7216e44615c22fb2dfb96911980` + 当前工作树全部未提交改动（t3+t6+t8）
- 原始证据目录：`cs2-feasibility/evidence/rail-surgeon-t9/`（140+ 文件，约 24 MB；下文 `t9/`）
- 回滚备份：`cs2-feasibility/evidence/rail-surgeon-t9-backup/{CS2MCP.dll,CS2MCP.pdb,manifest.json}`

## 0. 结论

**verdict: PASSED。** t6+t8 后的当前字节经独立冻结、全量重编、静态审查、用户授权部署/重启/载入 PRE 后完成实机只读回归、四域 census 交叉核对，以及一次谨慎的单节点 5 cm 微位移 + 多帧观察 + 按 journalId 撤销回读恢复。**无阻断 failures。**

- 独立全量重编 exit 0、0 warning / 0 error，确定性产物 `bin/Debug/CS2MCP.dll` 1,658,368 B SHA-256 `38178E86…A5B1`，与 t8 构建一致；已部署并实机运行（PID 40964）。
- `/rail/graph` 回归：**281 边（Double 239 + Twoway 42）/ 282 节点 / 1 组件**，度 `{1:10,2:264,3:8}`，`topologyConsistent:true`，0 warning；独立 Python 与旧 `/city/roads`、旧 `/city/road-graph` 全量扫描逐边/逐节点一致。`/rail/snap/candidates`：`vertices282,pairsScanned0,candidates0`。
- 四域 census 全部 HTTP 200 / `readOnly:true`；独立脚本 **59/59** 项交叉核对通过：power 21、tram 14、bus 10、seaport 14。POST 四域均 405，确认 GET-only；源码零写 API。
- t6 方法门禁实测：GET `/rail/node/move*` → 405；`dryRun=false` 不带 confirm → 400 `CONFIRM_REQUIRED`；多个候选 dryRun 筛选记录完整。**实际 apply 仅 1 次**：目标 `447933:1`（degree 1、Double Train Track、纯铁路、零端点偏差；见§6–§7），请求位移向量 `(-0.049961, 0, +0.001978)` m（沿切线外推，垂直 0，`moveDistance≈0.05000014 m`），HTTP 200 `applied:true`，journalId **`railnm-1-447933`**。
- apply 后立即及累计未暂停帧偏移 **+1、+3、+6、+10、+30**（目标尝试 +1/+3/+5/+10/+30；+5 那次因本机调度落在 +6）回读：节点位置、入射边近端 d 与切柄 c、远端 a/b、长度、NodeGeometry、Elevation、旋转，以及全图其余字段完全稳定；始终 **281 边/282 点/1 组件**、0 warning。全程只实际改动 node `447933:1` 几何字段与 edge `85411:1` 的 c/d xz 及只读派生长度字段。
- **undo 仅针对 `railnm-1-447933`**：先 `dryRun:true` 通过 stale 检查（wouldUndo:true），再真实 POST → HTTP 200 `undone:true,journalState:"undone"`。undo 后立即及 +1/+4/+6/+10/+30 帧快照与 apply 前基线**仅差 `/game/frameIndex`**；全图 281 条边的 lane 实体/顺序/属性与基线逐项相同。再次 undo 同 id → 409 `JOURNAL_ALREADY_UNDONE`；错误 id → 404 `JOURNAL_NOT_FOUND`，均无写入。
- apply 状态期间成功保存 smoke 存档，证明移动后保存管线可用；PRE 与 smoke 存档均在 `/game/saves` 和磁盘核验。
- 最终：live 保持已验证新版 DLL/PDB（`38178E…` / `97A4EB…`），游戏窗口打开、PID 40964 Responding、`paused:true`、`frameIndex:10406193`、轨道已恢复原值。

| Acceptance | 结果 | 证据摘要 |
|---|---|---|
| 冻结文件哈希/构建产物哈希可追溯；独立全量构建成功 | passed | §1–§2：frozen_hashes.json/git diff/日志；`-t:Rebuild` exit0，产物38178E… |
| 只读 rail 回归 + census 字段/只读性实机；t6 先 dryRun 筛选并记录目标及 wouldApply/blockingReasons | passed | §3–§6：静态零写；实机 6 路由；独立复算 59/59；10 次 dryRun/门禁记录 |
| 若执行 apply/undo 必须记录前后值、多帧稳定、单组件保持及回读恢复；找不到安全节点则明确未执行原因，不假报 passed | passed | §7–§8：确实执行 apply+undo；完整 before/after、+0…+30 帧、单组件保持；undo 后与基线 non-frame diff=0 |
| live 备份/回滚/保存/最终游戏打开暂停状态可查 | passed | §4/§9：t9-backup 哈希=E85A…/03D9… 旧 live；PRE 与 smoke save 落盘；最终新 live、PID40964、paused frame10406193 |

---

## 1. 冻结工作树（`t9/frozen_hashes.json`，冻结时刻 2026-12-23T12:27:38+08:00）

`git -C cs2-comayor status --short`（完整 diff 保存 `t9/git_worktree.diff`、`git_status.txt`）：

```
 M bridge/CS2MCP.Bridge/HttpBridgeServer.cs
 M bridge/CS2MCP.Bridge/RequestHandlers.cs
?? bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Census.cs
?? bridge/CS2MCP.Bridge/RequestHandlers.RailSurgeon.Move.cs
?? bridge/CS2MCP.Bridge/RequestHandlers.RailSurgeon.cs
```

| 冻结文件（`bridge/CS2MCP.Bridge/`） | 字节 | SHA-256 | 验收结束时复核 |
|---|---:|---|---|
| `RequestHandlers.RailSurgeon.cs`（t3 只读 + t6 顶部注释增量） | 61,541 | `B4B1CB359DB9731E70A01C5363D6B80CB914695B43708080E563F715081F0424` | 同 |
| `RequestHandlers.RailSurgeon.Move.cs`（t6 新增，2101 行） | 106,408 | `5716F6666423A00572CD0EB4D935A0D558675E9506B56DA289C8D717787FEC82` | 同 |
| `RequestHandlers.Diagnostics.Census.cs`（t8 新增，1667 行） | 93,992 | `C3827FC2B02F13D654FFE284CB0F884BE26930266614788787FF508E9D28279F` | 同 |
| `RequestHandlers.cs`（t3+t6+t8 路由注册） | 24,221 | `4EFCF994580F6F825726D0E829257BB281FFA70450FF0A8F5CAB06E782EC797D` | 同 |
| `HttpBridgeServer.cs`（门禁/白名单） | 14,585 | `B4845FB35E186AF52E794F1214EBDAA398D0247A78DAAC33DFC14FFB71D0133C` | 同 |
| `CS2MCP.Bridge.csproj`（未改） | 6,089 | `7FAAE58BBEA6C05394C3EFFB6BCA4AEAAD6B21A81676DA218EA0F77697EC877B` | 同 |

冻结后至报告落笔前再次逐文件哈希一致，无并发字节漂移。t6/t8 实现文档与源码哈希相符（t6 doc 中 RequestHandlers.cs/HttpBridgeServer.cs 哈希是 t8 修改前，本报告以冻结时最新值为准）。

## 2. 独立全量重编（`t9/t9-build.log`）

- `<user-home>\.dotnet\dotnet.exe` 8.0.428，`DOTNET_ROOT=<user-home>\.dotnet`。
- `dotnet build cs2-comayor\bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -t:Rebuild -p:SkipDeploy=true` → `CS2MCP.Bridge -> ...\bin\Debug\CS2MCP.dll`，**已成功生成，0 个警告，0 个错误，exit 0**，1.16 s。
- 产物：`bin/Debug/CS2MCP.dll` **1,658,368 B**，2026-12-23 12:28:39，SHA-256 **`38178E8624C538FB7D88D80FB1D5987D7DAA022B4D358DD2D954F6B7AE2FA5B1`**；PDB 288,816 B SHA-256 `97A4EB038F9A242699FEC86EEAA8AD9C7F0D1D095E6162E9C673FF0D31097F9C`。DLL 与 t8 构建日志记录的哈希字节完全一致（确定性）。构建期间 live 仍为 t4 版 `E85A…`，SkipDeploy 生效。

## 3. 源码静态审查（t6/t8 后当前字节）

### 3.1 路由与 HTTP 门禁（`git diff` 独立复核）

- `RequestHandlers.cs` L192–211：注册 8 个新 case：`/rail/graph`→GetRailGraph、`/rail/snap/candidates`→GetRailSnapCandidates、`/rail/node/move`→RailMoveNode、`/rail/node/move/undo`→RailMoveNodeUndo、`/power/grid`→GetPowerGrid、`/tram/census`→GetTramCensus、`/bus/census`→GetBusCensus、`/seaport/census`→GetSeaportCensus。之前路由案例未改。
- `HttpBridgeServer.cs` `IsMutatingPath`：`/rail/graph`、`/rail/snap/candidates` 精确返回 false（非变更）；`/power/grid`、`/tram/census`、`/bus/census`、`/seaport/census` 精确返回 false（只读白名单）；`path.StartsWith("/rail/node/move", Ordinal)` 返回 **true**（覆盖 `/rail/node/move` 与 `/undo`，POST-only）。其它 `/build/`、`/sim/`、`/save` 等原规则保留不变。所有路由仍先经 `Dispatch` Host loopback / Origin 拒绝 / 可选 token 校验再入队主线程。
- 实机门禁：`GET /rail/node/move?…` → HTTP405 `{error:"/rail/node/move changes game state and requires POST"}`；`GET /rail/node/move/undo` →405；POST `/rail/node/move` body `dryRun:false` 无 confirm → HTTP400 `code:"CONFIRM_REQUIRED"`（任何 ECS 读/写前）；四域 census 收到 POST 均 HTTP405 `{error:"… is a read-only diagnostics endpoint; use GET"}`。原始响应 `t9/gate_*.json`。

### 3.2 只读回归文件

`RequestHandlers.RailSurgeon.cs` 仍 0 个 `SetComponentData/AddComponent/RemoveComponent/CreateEntity/DestroyEntity/GetRefRW/GetRefRO/SetBuffer/AddBuffer`，`GetBuffer<T>` 仅 2 处只读（前次 t4 审计的读取逻辑未变，字节变化在顶部 XML 注释）。t4/t9 实机回归见 §5。

### 3.3 t8 census 只读审计（`RequestHandlers.Diagnostics.Census.cs`）

| token | 次数 | token | 次数 |
|---|---:|---|---:|
| `SetComponentData` / `AddComponentData` / `AddComponent` | 0 / 0 / 0 | `RemoveComponent*` / `DestroyEntity` / `CreateEntity` / `Instantiate` | 0 |
| `GetRefRW` / `GetRefRO` | 0 / 0 | `SetBuffer` / `AddBuffer` / `RemoveBuffer` / `EntityCommandBuffer` | 0 |
| `GetBuffer<T>` | 1 | `ToEntityArray(` | 10（均 `Allocator.Temp` 只读查询副本） |

唯一 `GetBuffer` L466 `EntityManager.GetBuffer<Game.Net.ConnectedEdge>(node, isReadOnly: true)`。其余仅 `GetComponentData/HasComponent/HasBuffer/Exists/PrefabSystem.GetPrefab`、只读既有查询（`PlacedRoadQuery`、`BuildingPrefabQuery`、`TransitStopPrefabQuery`、`TransitLinePrefabQuery`、`TransitDepotQuery`、`PlacedBuildingQuery`、`NetPrefabQuery`）与复用既有只读 handler/`BuildUtilityModel`。四个 handler 首行 `DiagGetOnly`；未调用任何 `Bridge*ToolSystem`、无 `Thread.Sleep/Complete/File./Save(`；所有工作在 `BridgeSystem.OnUpdate` 同步执行。实机四路由 8–226 ms，远低 10 s 超时；调用前后状态同帧同 paused。

### 3.4 t6 Move 写面与安全门（`RequestHandlers.RailSurgeon.Move.cs`）

- 写 API 精确计数：`SetComponentData` **16** 处，全部为 `Game.Net.Curve` / `Game.Net.Node` / `Game.Net.NodeGeometry` / `Game.Net.Elevation`（四组：apply L1638/1643/1647/1654、apply 异常回滚 L518/536/556/576、undo L2042/2046/2052/2058、undo 异常回滚 L611/629/649/669）；`AddComponent` **2** 处 L497 `Game.Common.Updated`、L501 `Game.Common.BatchesUpdated`（dirty union）；`AddComponentData/CreateEntity/DestroyEntity/RemoveComponent*/GetRefRW/GetRefRO/SetBuffer/AddBuffer/EntityCommandBuffer` 全 **0**；无 `m_Length =`、`m_Rotation =`、`m_SubLane =`、`m_Aggregate =`。`GetBuffer<T>` 3 处全部 `isReadOnly:true`（L1153、L1246、L1781）。无异步、无等待帧。
- 已读关键实现：`RailMoveNode` L917：强制 POST；`dryRun` 默认 true、`confirm` 默认 false，未确认在读取 ECS 前 400；数值 finite/float 范围、delta 或 absolute 互斥；节点版本区分 404/409；Temp/Deleted/Hidden/OutsideConnection/Attached parent 拒绝；目标约束 |d|≤5m、|dy|≤0.5m、|d|≥1e-4；expect 容差1e-3。L1143–1285 全量遍历 **整个 ConnectedEdge buffer**（不仅铁路项）：重复/缺边/不引用本节点/非铁路/owned/非 allowlist `Double Train Track`或`Twoway Train Track`/自环/缺 Curve/对端非法/度>2/与只读快照不一致 任一即 422 整单拒绝。L1287–1508 纯内存计算新 Bezier、偏差、dirty；L1349–1422 对齐守卫：任一端点偏差或平均拉移 >1e-3 即 `CURVE_ENDPOINT_MISALIGNED`/`NODE_ALIGN_DRIFT` blocking；L1571–1586 dryRun 在写入前返回，wouldApply=blocking.Count==0；L1591–1606 apply 有 blocking 422 不写。
- apply L1631–1657 固定顺序：逐 incident edge 读当前 Curve→`m_Bezier=newBezier`（保留当前 `m_Length`）→`Node.m_Position=target`（rotation不写）→NodeGeometry 若存在（仅 bounds±delta、offset+dy）→Elevation 若存在（x/y+dy）→最后对 dirty union 缺则加 Updated+BatchesUpdated；journal L1670–1677 只在全写成功后提交（id `railnm-<seq>-<nodeIndex>`）；失败 catch 调用 `RailMoveRollbackApply` 恢复旧值并补标脏返回500。
- undo L1910：强制 POST；指定/缺省 journalId；`RailMoveCollectStaleReasons` L1733–1880 校验城市名、节点存在/版本/标志、NodeGeometry/Elevation存在性、当前位置距记录新位置≤0.05m、ConnectedEdge buffer **实体序列含版本完全一致**、边集合/端点/标志/prefab/每条当前 Bezier 与记录 newBezier 逐分量≤1e-3、对端/aggregate存在；dryRun stale 不改状态，真实 stale 写0；恢复旧 Bezier→旧 Node.position（当前 rotation 不写）→旧 NodeGeometry bounds/offset→旧 Elevation→补标脏；异常 `RailMoveRollbackUndo`（L600）回写 post-move 值。
- 结论：写入面严格限定在授权的单节点几何+标志，无拓扑/车道/聚合内部写；静态未见绕过 guard 的写路径。

## 4. 备份、PRE 快照、部署/重启/载入时间线

| 步骤 | 记录 |
|---|---|
| 部署前 live（t4/t3 版） | DLL 1,371,136 B SHA-256 `E85A11FA…5E43`，PDB 255,200 B `03D974…99F9`，mtime 2026-12-23 11:49:30。旧 t3 备份仍另有 `rail-surgeon-t3-backup`。 |
| t9 回滚备份 | `t9-backup/` 复制 live DLL/PDB，`manifest.json` 记 bytes/lastWrite/hash/live=backup match=true；报告落笔时复核备份哈希仍 `E85A…`/`03D9…` 未变。 |
| 部署前只读基线 | `/ping` ok version0.9.0；`/state` city <private-city> paused=true frameIndex10406069 gameDateTime 2027-01-09 00:51；旧 live桥 `/rail/graph` 响应 SHA256 `1B978974…63F4`（t4 版仅t3只读）；`/rail/snap/candidates`旧响应 `6F403515…A9E5`。 |
| 新 PRE 保存 | `POST /sim/control?paused=true&speed=0`→200；`POST /game/save?name=<private-save>`→200 saving:true（12:29:02.135+08:00）。`/game/saves` 核验：id **`User/<redacted-save-id>`**, name精确, city <private-city>, map Sunshine Peninsula, population15283, money13740197, lastModified 2026-12-23T12:29:03.1204197+08:00, **gameMode EasyMode**, autoSave false, 所有 cheat options false。磁盘 `Saves\<steam-user>\<private-save>.cok` **39,460,468 B** mtime12:29:03 + `.cid`32B。`t9/pre_save_verified.json`, `pre_state.json`, `pre_deploy_old_graph.json`。 |
| 部署（`t9/deployment.txt`） | 仅 `Copy-Item bin/Debug/CS2MCP.dll/.pdb → Mods\CS2MCP\`；before DLL live`E85A…`→after `38178E…` match=True 1,658,368 B；PDB `03D9…`→`97A4EB…` match=True 288,816 B。其它 Mod 未动。 |
| 正常关闭（`t9/close_game.txt`） | t4进程 Cities2 PID **10996**（start11:51:02）Responding=True；`CloseMainWindow()` 12:29:22.970 → **14 s 后自然退出 12:29:37.067**，未强杀。 |
| 重启（`t9/relaunch.txt`） | `Start-Process D:\SteamLibrary\steamapps\common\Cities Skylines II\Cities2.exe` 12:29:37.074 → 新 **PID 40964**；38.2 s 后 `/ping` 可达（初态 Other）；随后 `/state` MainMenu。 |
| 重开后存档核对 | `t9/post_restart_game_saves.json`中 PRE id/name/EasyMode/lastModified 仍在。`POST /game/load?saveId=User%2F<redacted-save-id>` → HTTP200 loading:true。轮询 `/state`/`/ping` isLoading:false cityLoaded:true gameMode:Game（约8.9 s）。 |
| 载入后冻结 | 载入后游戏短暂自动 speed1.0；立即 `POST /sim/control?paused=true&speed=0`→paused:true frameIndex 仍10406069，未越帧。**这是已授权快照保护/重建观察所需的暂停恢复，不是写轨道。** |
| 暖机清除 post-load staleness | `t9/warmup_ticks.json`：从 frame10406069 以 speed1 运行，观测 10406070/75/81/87/94/100/106/113/…/10406132，最终暂停于 **frame10406133**（+64帧），gameDateTime仍00:54。旧 `/prefabs` 的 post-load `stalenessWarning` 随之消失；之后所有权威 census/rail基线在该冻结帧采集。 |
| 最终 | PID **40964**，MainWindowTitle Cities: Skylines II，Responding=True；state `paused:true, selectedSpeed:0.0, effectiveSpeed:0.0, frameIndex:10406193, gameDateTime:"2027-01-09 00:55", forcedPause:null`；live DLL `38178E…A5B1` / PDB `97A4EB…7F9C`。 |

## 5. 实机只读回归 + 四域 census 验收

### 5.1 `/rail/graph`、`/rail/snap/candidates`（新 DLL，ticked frame10406133）

- `GET /rail/graph` HTTP200 55–69 ms，`ok:true, readOnly:true`，627,976 B：`game{10406133,paused:true,<private-city>}`；`summary{railEdges:281,railNodes:282,components:1,prefabHistogram:{Double Train Track:239,Twoway Train Track:42},degreeHistogram:{"1":10,"2":264,"3":8},danglingNodes:10,topologyConsistent:true,warnings:[]}`；`returned{nodes:282,edges:281,edgesMatched:281,truncated:false}`；`railPrefabsMatched`8 个同前。
- `GET /rail/snap/candidates` HTTP200，`vertices:282,pairsScanned:0,candidates:0,returned:0,truncated:false,nearestDistance:null,danglingPairs:0`；`candidates:[]`，warnings[]。与 t4 结论一致。
- 独立复算 `t9/verify_rail_regression.py`（t4 脚本适配 ticked 文件）→ `verify_rail_report.json`/`verify_rail_output.txt`：281/282 实体唯一；独立并查集1组件；组件归属0不符；度/incident/ConnectedEdge0错误；562条rail ConnectedEdge项；拓扑一致；旧 `/city/roads?query=Train Track` 281逐边实体/prefab/Bezier起终xz/存储长度全等（0.0 diff）；Bezier弧长独立积分最大差14.477mm、端点原始偏差同 t4（33.636/62.435m，为游戏原值）；候选按规范复算匹配。`t9/ticked_ref_city_roads_train.json`,`ticked_ref_prefabs_net_train.json`。
- 旧 `/city/road-graph?nets=all&query=Train Track` 28中心扫描 → `ticked_ref_road_graph_rail_merged.json`；`verify_rail_old_endpoint.py`→`old_endpoint_report.json`：346 Train Track边/347 junction，其中非 owned 281条与新 API 边集合完全相同，startNode/endNode/prefab mismatch0，Bezier端点与节点位置max diff **0.0**，旧 `segmentsConnected`==新 `connectedEdgeCount`，独立UF unowned=1组件；含 owned 65条时9组件。与 t4 同结论。
- **reload 后 Entity ID 重映射**：保存/重启/载入后旧 t4 graph 与新 graph 的实体 index 不同（如旧节点最小60410，新最小73787），但数量/拓扑/几何不变量相同。本报告所有 apply/dryRun 目标均为当前新快照真实ID。读回归前后 graph 哈希：gate后/dryruns后/pre_apply均 `435111F5…C25F` 与 `ticked_rail_graph.json` 相同。

### 5.2 四域 census 实机原始响应（auth: ticked frame10406133；另保留 pre-tick frame10406069 对照）

| 路由 | HTTP/耗时/大小 | schema / flags | 关键实测 |
|---|---|---|---|
| `GET /power/grid`（默认 full） | 200 / 41 ms / 394,185 B | `cs2mcp/power-grid-v1`, ok/readOnly true | `stats` 实读 production21844941, consumption289740, fulfilled253729, batteryCharge56000000, batteryCapacity56000000, import0, export20616331 与 `/city/services` 完全一致。`lines` **290**：High-voltage Line **286**、Low-voltage Ground Cable **3**、Low-voltage Line **1**。`facilitySummary` total27=producer13+consumer14，enabledProducers10；`islands`15；`unassigned`4；`nodes`300（sourceAdjacent20，withExplicitPowerLine280，sourceAdjacentWithoutExplicitPowerLine20）。model/`provenance.models[0]` `confidence:"unverified-model", nativeFlow:false`。 |
| `GET /tram/census` | 200 /14 ms /15,707 B | `cs2mcp/tram-census-v1` | `summary{independentTramTrackEdges:0,embeddedRoadsWithTramFlags:6,stops:0,lines:0,placedDepots:0,placedTramBuildings:0,placeableStopPrefabs:4,unlockedPlaceableStopPrefabs:1,lockedPrefabs:10}`；tracks.total0；candidateRoads20条启发式（confidence heuristic-derived-not-native）。 |
| `GET /bus/census` | 200 /8 ms /9,662 B | `cs2mcp/bus-census-v1` | `summary{stops:8,localStops:6,outsideConnectionStops:2,activeStops:8,lines:0,placedDepots:1,placedBusBuildings:1,depotPrefabCandidates:3,stationPrefabCandidates:9,placeableStopPrefabs:10,unlockedPlaceableStopPrefabs:10,lockedPrefabs:2,passengerCountBus:0}`；depotCandidate=Pack7-BusDepot01；linePrefab Bus Line locked。 |
| `GET /seaport/census` | 200 /20 ms /16,932 B | `cs2mcp/seaport-census-v1` | `summary{shipStops:8,cargoStops:2,cargoStopsActive:2,passengerStops:1,passengerStopsActive:0,outsideConnections:5,otherStops:0,shipLines:2,cargoLines:2,passengerLines:0,ports:2,harborPrefabs:27,ferryPrefabs:4,seawayPrefabs:6,shipLinePrefabs:2,lockedPrefabs:19,vehiclesOnShipLines:2,cargoOnBoardOnCargoLines:60000,onBoardSumAllShipLines:60000,passengerCountShip:0}`；coverage.nativePathfind=false。 |

**四域实机响应前后状态**：调用前 `ticked_state_before_reads.json` 与调用后 `state_after_census.json` 同 `paused:true, frameIndex:10406069`（首次）；暖机后重采 `ticked_*` 同帧10406133。pre-tick vs post-tick 深比较仅 `game.frameIndex` 与 power 两名设施 `employees`（145→144,18→17，模拟运行后的真实变化）不同；其余字节语义全同（track/bus/seaport/rail仅 frameIndex差）。ticked 为报告权威数值。

### 5.3 独立交叉核对（`t9/verify_t9_census.py` → `verify_census_report.json`、`verify_census_output.txt`）

脚本只读捕获 JSON，**ALL_PASSED=True；power21/21、tram14/14、bus10/10、seaport14/14，共59/59**。初版两个测试假设错误（把 Bus placeable 全当 StaticObjectPrefab、把 seaport roadsideStopPrefabs 全当空）已核对为真实数据形状而非实现失败，更正断言后重跑全过；观察如下。

**Power**
- 旧 `/city/road-graph?nets=all&query=voltage` 独立全图网格扫描（10 个中心 radius2000、去重、按四名称 allowlist 过滤）→ `ref_road_graph_power_merged.json` **290 条**，prefab hist 286/3/1 与 census `lines` 完全一致；实体集合完全相等；prefab mismatch0、rounded length diff0。旧路网曲线 Bezier start/end 与 census 的 from/to `Node.m_Position` 原始值最大差 28.535446 m（旧端点给 Curve 控制端点，census 给已对齐后的 Node 坐标；这是原始数据字段口径差，不是实体/长度不符；census 的节点位置来自真实 Node）。每线 `carrierClass` 与名称前缀、`carrierLayer`（High-voltage→PowerlineHigh，Low→PowerlineLow）、长度 finite>0、`lengthDelta==recomputed-stored`、sameLayer/otherSameLayer/deadEnd 算术全部0不符。
- `lineSummary`：scannedPlacedEdges999（全放置非owned边）、matchedInModel/inScope/returned290、truncated false、prefab/carrier hist与 rows一致。注意 t8 doc §7 预估“69 HV +3 LVGC”来自 t7 `/city/road-graph` 有限半径样本，不是全量；真实 census 290 与旧端点全图扫描及 `/city/utility-topology carriers.domainCounts.electricity.explicitEdges=290` 一致。
- `nodes`300 唯一，line端点并集280节点且全部为nodes子集，每节点 `incidentExplicitPowerLineEdges` 由 lines 重算0不符；`sourceAdjacent=true`20且均有sources；nodesSummary全部算术成立。
- `facilities`27 与旧 `/city/utility-topology?domain=electricity&mode=full&experimental=true` inventory27 的(entity index/version,prefab,domain,kind)集合完全一致；facilitySummary producers13/consumers14/enabledProducers10成立，utility summary.electricity.facilities=13（仅producers口径）一致。`islands`15 与 utility15 的 id/nodeCount/edgeCount/sourceCount/enabledSources/load/loadFulfilled/buildingsAssigned/sourceCapacity/sourceOutput 全等，均标 unverified-model/nativeFlow false；unassigned4 entity/prefab/role/reason与utility electricity子集一致；islandSummary算术成立。
- `notifications`：census总Power图标12（Powerline Not Connected9+Electricity Notification3）与旧 `/city/notifications` 过滤结果 items/counts完全一致。所有统计来自真实services/utility模型，未伪造潮流。

**Tram**
- `independentTrackEdges=[]`、tracks.total0、placed depots/buildings0。旧 `/prefabs?category=net&query=Tram` 3个 `TrackPrefab` 全未锁（Double/Oneway/Inside）是prefab可用性清单，非已放置轨。
- `embeddedTrackRoads` 6条全部为真实道路 `Medium Road`，flags仅 `Edge,Pavement`+一侧`PrimaryStop`，`hasTramTrack=false,tramTrackSides:"none"`，即只有停靠位标志、无任何电车轨道旗标。summary键名 `embeddedRoadsWithTramFlags=6`/tracks.embeddedTrackRoadCount=6 包含 stop flags，这在数值上正确但易被读成6条内嵌电车轨；实际内嵌轨0。t8 doc预估0是与实现字段口径的表述差异，非观测冲突。
- stops0/lines0 与旧 `/transit/stops?limit=500`、`/transit/lines?limit=200&includeStops=true` 按type=tram过滤完全相等；raw stop32/line4。candidateRoads20条全部 straightness≥0.98、length≥24m、confidence含heuristic/NOT，小样本形状符合，仅派生提示。
- placeableStopPrefabs4：EU_TramStop01 locked、Integrated Tram Stop **unlocked**、NA_TramStop01 locked、Pack7-TramStop01 locked → unlocked1成立。depotPrefabs2（TramDepot01、Pack7-TramDepot01）全未锁；stationPrefabs6全锁；与旧 `/prefabs?category=building&query=Tram` 8项名称/类型/IsLocked逐项相等。linePrefabs1 Tram Line locked true。lockedPrefabs派生10项（3个锁定路侧stop+6个锁定station+1个锁定line=10）与计算一致。PassengerCountTram=0 与旧`/city/statistics` current一致。

**Bus**
- stops8 与旧 `/transit/stops` type=bus原始行**逐字段完全相等**：6本地均为 BusStop02 Placeholder +2 outside；local6/outside2/active8。lines0 与旧transit lines bus过滤完全相等。
- depotCandidates1 Pack7-BusDepot01，placedBusBuildings1 同entity；depotPrefabs3（BusDepot01、BusDepot01 Extra Garage、Pack7-BusDepot01）+stationPrefabs9 =12，与旧 `/prefabs?category=building&query=Bus` 12项名称/类型/locked逐项一致（含锁定 Pack7-BusStation03）；linePrefabs Bus Line locked；lockedPrefabs2（Pack7-BusStation03+Bus Line）由行派生一致。
- placeableStopPrefabs10全未锁，其中9个 `StaticObjectPrefab`+1个 `Integrated Bus Stop`为 `MarkerObjectPrefab`；仍是真实 TransitStopPrefabQuery 表，计数/字段真实。PassengerCountBus0同旧stats。

**Seaport**
- lines2 与旧transit lines type=ship原始行逐字段完全相等：海运货线 c2（vehicles1,onBoard60000,active）与海运货线 C1备用（vehicles1,onBoard0）；均isCargo。stops分区cargo2（Integrated Cargo Ship Stop, active2, station CargoHarbor01）、passenger1（Integrated Passenger Ship Stop, active false, station Harbor01）、outside5、other0，四类并集按实体键与旧transit stops type=ship8行完全相等。
- ports2 = CargoHarbor01、Harbor01，均非subbuilding；harborPrefabs27 与旧 `/prefabs?category=building&query=Harbor` 27项名称/类型/locked逐项一致（含其 locked 清单）；ferryPrefabs4 与旧 Ferry4项一致（FerryDepot01 unlocked，FerryStop01/02/Terminal01 locked）。seaway6全为 `WaterwayPrefab` unlocked、layer Waterway；linePrefabs2 `Cargo Ship Route`(cargo true,locked false)、`Passenger Ship Line`(passenger true,locked false)。roadsideStopPrefabs2实际是 `Integrated Cargo/Passenger Ship Stop` 的 `MarkerObjectPrefab`嵌入式站（非路侧可放置静态物），t8 doc预估“通常为空”不成立；不影响计数或只读性。lockedPrefabs派生19项=各表locked并集，数量/名称/类别全部一致。
- fleet vehicles2 = Σlines vehicles；cargoOnBoard60000=Σcargo线passengersOnBoard；onBoardSumAll60000=Σalllines；PassengerCountShip0同旧stats（与货运在船货值非同一口径）。coverage.nativePathfind false、models[]空。
- transitTotals三域 stopsTotal32/linesTotal4 与旧 `/transit/stops` totalMatches32、`/transit/lines` totalMatches4一致。

**Warmup/锁状态**：刚载入未tick时旧 `/prefabs` 带 stalenessWarning；暖机+64帧后清空，ticked旧 `/prefabs` 返回各prefab locked与census逐项一致，故锁表结果是tick后的真实live状态。census调用本身不触发world变化（前后同帧）。

## 6. t6 dryRun 筛选（全部只读，frame10406133 paused=true）

先由 `ticked_rail_graph.json` 独立分类274个 degree1/2节点：aligned基本合格（deg≤2、prefab仅Double/Twoway、无Temp/Deleted/Hidden/Attached/OutsideConnection、端点最大偏差与平均拉移≤1e-3）**255**；纯铁路但曲线错位 **7**（`73820:1,73838:1,82121:1,82127:1,447871:1,447911:1,447967:1`，偏差1.049–4.016m）；有非铁路/受限标志 **12**（其中degree1有8个含owned站内互联/OutsideConnection）。唯一 aligned 的纯铁路degree1是 **`447933:1`**（Double Train Track，入射边只有`85411:1`，端点偏差0、pull0），其余254个均degree2。

实机 `POST /rail/node/move`（application/json）10次，原始响应 `t9/dryruns/*.json`：

| 用例/节点 | 构造 | HTTP / 结果 |
|---|---|---|
| **目标 `447933:1`** | deg1 Double，`dx:-0.049961,dy:0,dz:0.001978`（沿切线外推的5cm，见下） | **200** `dryRun:true,applied:false,wouldApply:true,applyBlocked:false,blockingReasons:[]`；warnings `[LOW_DEGREE_ONE,AGGREGATED_INCIDENT,SUBLANES_PRESENT]`；alignDev0,pull0 |
| `73809:1` | deg2 Double 非elev，dx+0.05 | 200 wouldApply true blocking[]；warnings `[AGGREGATED_INCIDENT,SUBLANES_PRESENT]`；alignDev0.000244,pull0 |
| `73810:1` | deg2 Twoway 非elev，dx+0.05 | 200 wouldApply true blocking[]；同上 warnings；alignDev0,pull0 |
| `73811:1` | deg2 Double 非elev，dx+0.05 | 200 wouldApply true blocking[]；alignDev0,pull0 |
| `73787:1` | deg2 Double 非elev，dx+0.05 | 200 wouldApply true blocking[]；alignDev0,pull0 |
| `73820:1` | deg2 Double，原始偏差4.015m | 200 `wouldApply:false,applyBlocked:true`；`blockingReasons:[CURVE_ENDPOINT_MISALIGNED,CURVE_ENDPOINT_MISALIGNED]`（两条入射边各一）；alignDev4.015478 |
| `90209:1` | deg1 Twoway 但含非rail ConnectedEdge（实际为owned站内） | **422 `NON_RAIL_INCIDENT`** “incident edge 446944:1 is owned by a building/asset (Owner); v1 never touches owned or station-internal tracks” |
| `508523:1` | deg1 Double outside connection | **422 `UNSUPPORTED_NODE_FLAGS`** reasons `outsideConnection` |
| `447933:1` dx6 | 超限 | **422 `MOVE_TOO_LARGE`** 6m exceeds v1 limit5m nothing written |
| `447933:1` dy0.6 | 超垂直限 | **422 `VERTICAL_LIMIT_EXCEEDED`** |dy|=0.6 exceeds0.5 nothing written |

dryRun 前后 `/state`同帧；`/rail/graph` 哈希仍 `435111F5…C25F` 与基线相同，证明 dryRun 零写。

**目标细节（`t9/dryruns/target_447933_deg1_double.json`）**：
- node `447933:1`，component c0，railDegree1，Double Train Track；位置before `(-6238.967, 631.946655, 315.644653)`；rotation `(0,0.69298023,0,-0.720956564)`；NodeGeometry bounds min `(-6244.967,629.4466,309.644653)` max `(-6232.967,638.446655,321.644653)` position631.946655 flatness0 offset0；Elevation x=y=30；非Temp/Deleted/Hidden/Attached/OutsideConnection。
- 唯一 incident edge **`85411:1`** Double Train Track，role **end**（m_End=447933:1，其他端 node `447934:1` 位于(-6160.069,631.946655,312.5212)）。a/b/c/d before 见响应/报告JSON；c=`(-6212.66748,631.946533,314.603516)`, d=`(-6238.967,631.946655,315.644653)`。
- 切线：d→c 方向 inward；向外 unit ≈(-0.9992173, +4.6e-6, +0.0395567)。取 delta `dx=-0.049961,dy=0,dz=+0.001978`（垂直分量强制0；requested |delta|=0.05000014 m）。preview nearEndpoint after `(-6239.0166,631.946655,315.646637)`；nearHandle c after `(-6212.71729,631.946533,314.6055)`；far a/b unchanged。predicted NodeGeometry after bounds各min/max x/z加delta，offset不变；Elevation after仍(30,30)。`lengthBefore78.95975`，`lengthAfterRecomputed79.00959`，`lengthDelta0.0498428345`，`lengthStoredAfter78.95975`；sublaneCount20；dirtyToAdd node447933:1、edge85411:1、otherNode447934:1、aggregate451501:1（各addUpdated=true,addBatchesUpdated=true）；targetNearestOtherNode447934:1距离79.0096m（不coincides/near）。warnings仅低度/带aggregate/有sublanes，均非阻塞。选它作为唯一aligned deg1纯铁路终端，单条受影响曲线，且位于西端高架末端远离79m内其它节点，比degree2少影响一条边；未触碰任何非铁路/owned/outside轨道。

## 7. 实际 apply 与多帧回读

**调用**：`POST /rail/node/move` JSON `{"node":"447933:1","dx":-0.049961,"dy":0,"dz":0.001978,"dryRun":false,"confirm":true,"expectX":-6238.967,"expectY":631.946655,"expectZ":315.644653}`。之前仍 frame10406133 paused true，`pre_apply_state.json`。

**响应**（`t9/apply_response.json`，HTTP200，23ms，5045B）：`ok:true,dryRun:false,applied:true,wouldApply:true,applyBlocked:null,journalId:"railnm-1-447933",undoAvailable:true,journal{id,state:"applied",createdFrameIndex:10406133,capacity8,entries1},written:["Curve.m_Bezier(edges=1)","Node.m_Position","NodeGeometry","Elevation","flags:Updated,BatchesUpdated"],warnings:[LOW_DEGREE_ONE,AGGREGATED_INCIDENT,SUBLANES_PRESENT],blockingReasons:[]`。响应time仍10406133 paused true。

**前后值（实机 `/rail/graph` 回读，不是仅信响应；数值为JSON序列化精度）**

| 对象字段 | apply 前 | apply 后 f0（立即） | 与 preview/预期 |
|---|---|---|---|
| Node447933:1 position | (-6238.967, 631.946655, 315.644653) | **(-6239.0166, 631.946655, 315.646637)** | 与preview after逐位相同；fy不变；实际float32位移≈**0.0496397 m**（dx-0.0496,dz+0.001984），因float32在|x|≈6239处ULP≈0.000488 m，略小于请求0.05000014m；仍≤0.05–0.1m目标，垂直0 |
| Node rotation | (0,0.69298023,0,-0.720956564) | 同 | rotation未写 |
| NodeGeometry bounds min | (-6244.967,629.4466,309.644653) | **(-6245.0166,629.4466,309.646637)** | x,z随delta，y不变 |
| NodeGeometry bounds max | (-6232.967,638.446655,321.644653) | **(-6233.0166,638.446655,321.646637)** | 同 |
| NodeGeometry position/flatness/offset | 631.946655 / 0 / 0 | 同 | 未变 |
| Node Elevation | (30.0,30.0) | (30.0,30.0) | dy=0故不变 |
| Edge85411:1 bezier a,b (far) | a(-6160.069,631.946655,312.5212), b(-6186.368,631.946838,313.562347) | 同 | far端点与切柄未动 |
| Edge bezier c (nearHandle) | (-6212.66748,631.946533,314.603516) | **(-6212.71729,631.946533,314.6055)** | 与preview after逐位相同 |
| Edge bezier d (nearEndpoint) | (-6238.967,631.946655,315.644653) | **(-6239.0166,631.946655,315.646637)** | 与preview after逐位相同 |
| Curve.m_Length | 78.95975 | **78.95975** | 存储长度未写 |
| curveLengthRecomputed / delta | 78.95975 / 0.0 | **79.00959 / 0.0498428345** | 与preview计算相同；仅只读派生 |
| EdgeGeometry bounds/startLength/endLength | min(-6239.18457,629.446655,307.0255) max(-6159.851,638.4468,321.14035), 39.47963/39.4801178 | 同 | 观测未变 |
| otherNode447934:1 position | (-6160.069,631.946655,312.5212) | 同 | 对端节点未移动 |
| flags readback（node/edge/other） | updated=false,batchesUpdated=false | 同（f0/f1/f3/f6/f10/f30均为false） | 写入阶段曾Add；首次GET前已被原生系统消费/清除；见O2 |

**整图前后差异**：`pre_apply_graph.json`(f10406133) vs `apply_f0_graph.json` 深比较仅 **12 个叶子**变化，全部在 target node/edge：`edges[85411].bezier.{c,d}.{x,z}`4项、`curveLengthDelta`、`curveLengthRecomputed`2项、`nodes[447933].position.{x,z}`2项、`nodeGeometry.bounds.{min,max}.{x,z}`4项。没有其它实体/拓扑/标志/旋转/长度存储/高程值变化。`topologyConsistent:true,warnings:[]`。

**多帧观察**（`t9/sample_after_apply.py`→`apply_timeline.txt/json`；每段 `/sim/control?paused=false&speed=0.5` 运行，轮询 `/state` frame≥基线+目标即 POST pause speed0，再 GET graph；实际停帧由OS调度，+5目标落在+6）：

| 快照文件 | 累计实际帧偏移 | frameIndex | Node position | edge c,d matches preview | lengths stored/recomp/delta | 全图 components | 自f0非frame差异 |
|---|---:|---:|---|---|---|---|---|
| `apply_f0_graph.json` | +0 | 10406133 | 见上 | yes | 78.95975 /79.00959 /0.0498428345 | 1 | 基线参照 |
| `apply_f1_graph.json` | +1 | 10406134 | 不变 | yes | 同 | 1 | 0（仅frame） |
| `apply_f3_graph.json` | +3 | 10406136 | 不变 | yes | 同 | 1 | 0 |
| `apply_f6_graph.json`（目标+5 overshoot） | +6 | 10406139 | 不变 | yes | 同 | 1 | 0 |
| `apply_f10_graph.json` | +10 | 10406143 | 不变 | yes | 同 | 1 | 0 |
| `apply_f30_graph.json` | +30 | 10406163 | 不变 | yes | 同 | 1 | 0 |

- 全部6个阶段：281边/282节点，度`{1:10,2:264,3:8}`，components=1，topologyConsistent=true，warnings=[]；node输入rotation保持、NodeGeometry bounds/offset保持f0值、Elevation(30,30)保持、EdgeGeometry bounds与lengths保持、far a/b保持；NodeAlign预期pull0且实测30帧**无位置漂移**（predictedStable得到运行支持）。
- **Lane**：`pre_apply_graph_lanes.json`(含全部281边sublanes) vs `apply_f30_graph_lanes.json`：除上述12几何/派生叶+frameIndex外无差异；281条边均带 `sublanes[]`，逐边比较sublaneCount变化0、lane条目（实体index:version、prefab、exists、trackLane、trainTrack、edgeLane、pathMethods、顺序）变化0。目标边85411:1仍20条：2×Oneway Train Lane 4 (94048:1,94049:1, trackLane true)、4×Train Catenary Cable Lane、2×Train Pedestrian Lane、4×Train Contact Cable Lane、8×Train Dropper Cable Lane，ID/版本与apply前完全相同。`apply_f0_graph_lanes`与pre同样仅12叶差异。**实测未观察到lane实体重建/ID更换**（不推断内部机制；只报告回读）。
- **告警/线路**：apply后f30 `apply_f30_notifications.json` 与tick后基线 `ticked_ref_notifications.json` total57、各类型计数逐项相同（含 Track Not Connected=2、No Train Access=8、No Vehicles=2等）；`apply_f30_transit_lines.json` 与基线4条线完整JSON相等（train 东岭货运R-C3 vehicles1、备用active vehicles0、ship c2 vehicles1/cargo60000、C1备用vehicles1）。无新增告警、无列车线路状态变化。
- **存档可用**：f30 paused时 `POST /game/save?name=<private-save>`→HTTP200 saving:true 12:37:41.541；2s后 `/game/saves`出现 id **`User/<redacted-save-id>`**, name匹配, city<private-city>, gameMode EasyMode, lastModified12:37:42.4808, autoSave false, options无cheat；磁盘同名 `.cok` **39,636,090 B** mtime12:37:42 + `.cid`。`t9/applied_save_verified.json`。保存后 `/state`仍10406163 paused true，未破坏journal。

## 8. Undo（仅 `railnm-1-447933`）与多帧恢复回读

**dryRun 预检**：`POST /rail/node/move/undo` body `{"journalId":"railnm-1-447933","dryRun":true}` → HTTP200 `{ok:true,undone:false,dryRun:true,wouldUndo:true,journalId:"railnm-1-447933",journalState:"applied",restored{node old pos...},dirtyToAdd 4项,rebuild required...}`；state仍10406163 paused，未写。`t9/undo_dryrun_response.json`。

**真实 undo**：`POST /rail/node/move/undo` body `{"journalId":"railnm-1-447933"}`（dryRun缺省false）→ **HTTP200**，11ms，1396B：`ok:true,undone:true,dryRun:false,wouldUndo:true,journalId:"railnm-1-447933",journalState:"undone"`；`restored.node{entity447933:1, position(-6238.967,631.946655,315.644653), rotationUntouched:true}`；`restored.edges[{edge85411:1, bezier a/b/c/d == pre}]`；`nodeGeometry{present:true,restored:true}`, `elevation{present:true,restored:true}`；dirtyToAdd同apply4实体；time10406163 paused true。`t9/undo_response.json`。

**undo 后逐帧回读**（`t9/sample_after_undo.py`→`undo_timeline.txt/json`；相同speed0.5运行/pause逻辑）：

| 快照 | 累计实际偏移 | frameIndex | Node position | edgeBezier==pre | stored/recomp/delta | components | 与pre全图diff（除frameIndex） |
|---|---:|---:|---|---|---|---:|---|
| `undo_u0_graph.json` | +0 | 10406163 | (-6238.967,631.946655,315.644653) | yes | 78.95975 /78.95975 /0.0 | 1 | **0** |
| `undo_u1_graph.json` | +1 | 10406164 | 同 | yes | 同 | 1 | 0 |
| `undo_u4_graph.json` | +4（目标+3 overshoot） | 10406167 | 同 | yes | 同 | 1 | 0 |
| `undo_u6_graph.json` | +6 | 10406169 | 同 | yes | 同 | 1 | 0 |
| `undo_u10_graph.json` | +10 | 10406173 | 同 | yes | 同 | 1 | 0 |
| `undo_u30_graph.json` | +30 | 10406193 | 同 | yes | 同 | 1 | 0 |

- 每阶段均281边/282点/1组件/度`{1:10,2:264,3:8}`/topo true/warnings[]。NodeGeometry恢复到pre bounds min/max、offset0、rotation保持；Elevation(30,30)；otherNode与flags回读与pre相同。
- 全量lanes：`undo_u0_graph_lanes.json`、`undo_u30_graph_lanes.json` 与 `pre_apply_graph_lanes.json` 深比较除 `/game/frameIndex` 外 **0 diff**（281边全部sublanes、实体ID/属性/顺序/长度完全恢复；还包含了其它所有实体字段）。`undo_u30_graph.json`与最终再取`final_graph.json`字节哈希完全相同 `5F260D30…CDA`（frame10406193）。
- 重复撤销同一id：HTTP409 `JOURNAL_ALREADY_UNDONE` “journal entry railnm-1-447933 was already undone; nothing was written”，state仍10406193，final graph hash不变。错误id `railnm-999-000000` → HTTP404 `JOURNAL_NOT_FOUND`，entries1。原始 `undo_second_attempt.json`,`undo_wrong_id.json`。
- undo后最终 `/city/notifications` total57/counts与基线逐项相同；`/transit/lines` 4条完整JSON与基线相等；`/rail/snap/candidates`仍空候选。`/game/saves` total378（含PRE与smoke），均EasyMode/非autoSave。live新DLL仍38178E…。

## 9. Failures / 非阻塞观察 / 回滚

### 9.1 Failures

**无阻断 failure。** 两个初版独立核对断言失败（Bus prefab类型、Seaport roadsideStopPrefabs为空）经查是测试预期过窄，修正后59/59；不归咎实现。无构建/运行/撤销失败；无工具错误码导致的中断。

### 9.2 非阻塞观察（供 t10 审查/后续决策）

- **O1 作用域**：实机 apply/undo 只执行了1个节点（唯一对齐的纯铁路degree1终端`447933:1` / edge `85411:1` / Double Train Track，dy=0，实际位移≈4.964 cm）。4个degree2候选（`73809:1,73810:1,73811:1,73787:1`）仅dryRun `wouldApply:true`，**没有实机apply**；因此degree2（两曲线同时平移、NodeAlign平均）及更大位移、垂直位移、失败回滚注入均未由本次运行验证。t6的5m位移上限/0.5m垂直上限等边界只静态审查与dryRun拒绝；不得把本结果外推为批量/长期可运营保证。
- **O2 原生重建可观测性**：apply响应声明写入Updated+BatchesUpdated；首次f0 GET（同frame10406133 paused）时 node/edge/otherNode 的 `has.updated`/`has.batchesUpdated` 已均false，因此本次无法通过回读确认这些标志驻留多久，也不能区分是“原生系统已消费并无需改动”还是“暂停下快速清除”。可观测结果是：Node位置/Curve c,d在+30帧内严格保持preview无漂移（predicted pull0成立）；EdgeGeometry bounds/startLength/endLength未变；NodeGeometry保持写入后的bounds；全部281边lane ID/计数/属性未变；undo后全部恢复。建议后续若需证明LaneSystem重建，增加日志/更细粒度lane几何采样，不把本次“未观察到变化”当所有场景下lane不会重建。
- **O3 Float32量化**：请求delta `(-0.049961,0,+0.001978)` norm0.05000014；实际 ECS float位置从-6238.967到-6239.0166，dx=-0.0496、dz+0.001984，实际位移0.0496397m，小于请求且≤5cm。预览`nearEndpoint.delta`/`lengthDelta`与最终回读一致；`node.delta`显示请求量而非实际float增量，属精度表现，不构成越限。
- **O4 t8文档/字段命名**：(a) `embeddedTrackRoads`/`embeddedRoadsWithTramFlags`实际6条均为PrimaryStop stop-bit only、`hasTramTrack:false`、`tramTrackSides:none`，不是6条内嵌电车轨；建议后续改名为含stop位或另给track-only计数。(b) seaport `roadsideStopPrefabs`并非空，而是2个 `Integrated Cargo/Passenger Ship Stop` 的 `MarkerObjectPrefab`嵌入式标记；bus `placeableStopPrefabs`10个中1个 `Integrated Bus Stop`同为MarkerObjectPrefab。它们仍被正确列在各自prefab表、均unlocked、未计成实际已放置站/线。(c) 文档预估power69HV+3从有限半径旧路由得出；全量真实placed非owned显式线为290（HV286+LVGC3+LVL1）与旧端点全图扫描及utility explicitEdges290一致。以上不改变只读或正确性结论，建议文档更名/更新基线以免下游误读。
- **O5 reload ID重映射**：保存/重启/载入后所有 ECS实体index/version换新；内存journal仅进程内且本次apply发生在reload之后未重启。旧/新graph不能按实体ID跨重启比较，应按当前回读；journal在bridge重启后丢失是设计边界（坏id已实测404）。本报告目标ID只在当前会话有效。

### 9.3 回滚与最终状态

- **已验证 final live**：`Mods\CS2MCP\CS2MCP.dll` 1,658,368 B SHA-256 `38178E8624C538FB7D88D80FB1D5987D7DAA022B4D358DD2D954F6B7AE2FA5B1`；PDB 288,816 B `97A4EB038F9A242699FEC86EEAA8AD9C7F0D1D095E6162E9C673FF0D31097F9C`。保持部署，不恢复到旧版（旧版也留备份）。
- **回滚到部署前 live**：`t9-backup` 中旧 t4版 DLL `E85A11FA5FAB2C36FCBFBFE77D184A61DE3F1C33461BF71BB829EE87F2595E43`、PDB `03D974029D04D92A674A98C228A40FDA376D9CB9E90A71FFB07A2FA2376C99F9` 仍完好。若需：正常关闭游戏 → 复制备份 DLL/PDB 回 live → 正常重启。该旧版无t6/t8路由，仅用于运行环境回滚。
- **轨道状态回滚**：`<private-save>`（easy, id见§4）保存于任何apply之前；smoke `<private-save>`为apply状态留档。最终已撤销回原值且多帧一致，无需恢复存档。若后续异常：正常关闭游戏→重启→`/game/load?saveId=User%2F<redacted-save-id>`（PRE）即可回原始轨道；本报告未删除任何存档/备份。
- **最终游戏**：PID40964开着且Responding，窗口Cities: Skylines II；`paused:true,speed0,frameIndex10406193,gameDateTime2027-01-09 00:55`，城市<private-city>；final graph = undo_u30 hash `5F260D30…CDA`，281边/282点/1组件，无新告警。

## 10. 证据索引（均在 `cs2-feasibility/evidence/`）

| 路径 | 内容 |
|---|---|
| `rail-surgeon-t9/frozen_hashes.json`,`git_worktree.diff`,`git_status.txt` | 冻结源码哈希/git diff |
| `rail-surgeon-t9/t9-build.log` | 全量重编原始输出 |
| `rail-surgeon-t9-backup/*`,`manifest.json` | 回滚旧 live DLL/PDB + 哈希 |
| `rail-surgeon-t9/pre_ping.json`,`pre_state.json`,`pre_deploy_old_graph.json`,`pre_save_verified.json`,`deployment.txt`,`close_game.txt`,`relaunch.txt`,`post_restart_game_saves.json`,`warmup_ticks.json`,`post_load_paused_state.json` | PRE/部署/重启/暖机时间线 |
| `rail-surgeon-t9/rail_graph_postdeploy.json`,`rail_snap_postdeploy.json`,`ticked_rail_graph.json`,`ticked_rail_snap.json`,`ticked_state_before_reads.json` | 新DLL实机只读回归原始响应 |
| `rail-surgeon-t9/pre_apply_graph.json`,`pre_apply_graph_lanes.json`,`pre_apply_target_lanes.json`,`pre_apply_state.json` | apply前基线（含281边全lanes 1.83MB） |
| `rail-surgeon-t9/ticked_power_grid.json`,`ticked_tram_census.json`,`ticked_bus_census.json`,`ticked_seaport_census.json`（及pre-tick同名 `power_grid.json`等） | 四域 census 原始响应；授权帧10406069/10406133两套 |
| `rail-surgeon-t9/ticked_ref_*.json`,`ref_road_graph_power_merged.json`,`ref_services.json`等 | 旧路由参照：services/utility-topology full/notifications/transit stops+lines/stats/prefabs、power全图扫描 |
| `rail-surgeon-t9/verify_rail_regression.py`,`verify_rail_report.json`,`verify_rail_output.txt`,`verify_rail_old_endpoint.py`,`old_endpoint_report.json`,`ticked_ref_road_graph_rail_merged.json` | t9 rail独立复算与旧端点全扫描 |
| `rail-surgeon-t9/verify_t9_census.py`,`verify_census_report.json`,`verify_census_output.txt` | 四域59项独立核对及观察细节 |
| `rail-surgeon-t9/gate_*.json`,`gate_after_graph.json` | GET/POST/confirm门禁与零写前后哈希 |
| `rail-surgeon-t9/dryruns/*.json` | 10次dryRun/拒绝原始响应（含目标完整预览） |
| `rail-surgeon-t9/apply_response.json`,`apply_f0_graph.json`,`apply_f0_graph_lanes.json`,`apply_f0_target_lanes.json`,`apply_f1/3/6/10/30_graph.json`,`apply_f30_graph_lanes.json`,`apply_timeline.json/.txt`,`sample_after_apply.py` | apply响应、前后值、全帧快照、采样脚本 |
| `rail-surgeon-t9/apply_f30_notifications.json`,`apply_f30_transit_lines.json`,`apply_f30_game_saves.json`,`applied_save_verified.json` | apply后告警/线路/存档可用性 |
| `rail-surgeon-t9/undo_response.json`,`undo_dryrun_response.json`,`undo_u0_graph.json`,`undo_u0/u1/u4/u6/u10/u30_graph.json`,`undo_u0/u30_graph_lanes.json`,`undo_timeline.json/.txt`,`sample_after_undo.py` | undo响应、逐帧恢复回读、全lanes对照 |
| `rail-surgeon-t9/undo_second_attempt.json`,`undo_wrong_id.json`,`undo_u30_notifications.json`,`undo_u30_transit_lines.json`,`undo_u30_game_saves.json`,`final_graph.json`,`final_state.json` | 幂等/错误id、最终告警/线路/存档/状态 |
| `rail-surgeon-t9/analyze_t9_apply_undo.py`,`apply_undo_analysis.json`,`apply_undo_analysis.txt` | 机器可读逐阶段对照/稳定性结论 |

关键哈希：`ticked_rail_graph`→pre_apply→dryruns/gate后均为 `435111F59ABA95EFAF1933AAE253F4853CAA78DBCA36FEA4FAD6828FEBBFC25F`；apply_f0 `EF37BF07…D0FD`；apply_f30 `5B4CE1EE…A04A`；undo_u0 `061B8D33…7236`；undo_u30=final `5F260D30…CDA`；apply_response `8A154E46…F968`；undo_response `B209D62A…1435`；verify_census_report `5D709389…0955`；apply_undo_analysis `EFCC131A…4BDE`。
