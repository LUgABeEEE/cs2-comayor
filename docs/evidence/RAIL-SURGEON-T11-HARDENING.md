<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T11-HARDENING.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T11-HARDENING.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# Rail Surgeon t11 — 安全加固（reload 清 journal / undo 默认预览+确认 / 补强 stale）：实现与自测证据

- 任务：t11（work；基于 t10 非阻断建议）
- 执行者：bridge-mod-engineer
- attempt_id：8bb44888-80f2-40a9-8852-b1bd45d42bc8
- 日期：2026-12-23（Asia/Shanghai）
- 结论：三项加固与 API 文档/自测均已完成；`SkipDeploy` 构建成功（exit 0，0 warning / 0 error）。**未部署、未重启/重载游戏、未调用任何新行为实机接口**；运行中 live Mod 仍是 t8 构建 `38178E…FA5B1`，未改动。实机验收留给 verifier。

## 1. 改动文件

| 文件 | 变更 | 最终 SHA-256 |
|---|---|---|
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.RailSurgeon.Move.cs` | 增量加固（原 t6 文件 2,101 行 → 2,314 行）：journal 生命周期清理入口、undo 默认 dryRun 预览+confirm 门、GE/height/aggregate stale 检查与辅助函数、响应/文档更新 | `FF9F9E2EE640F192FA9739560D55953A1826B38EB79E3340ACF3862950D0B5D7` |
| `cs2-comayor/bridge/CS2MCP.Bridge/BridgeSystem.cs` | 接入游戏/工具生命周期：OnCreate、新增 OnGamePreload、既有 OnGameLoadingComplete、OnDestroy 调用清 journal 并记录日志 | `FB667EF833E722982DB42F88731122C33717AE8C5E80AB71C79DDCE689828482` |

未改动 `RequestHandlers.cs`、`HttpBridgeServer.cs`、`RequestHandlers.RailSurgeon.cs`、census 文件或其它任何既有路由/只读逻辑；`/rail/node/move` 的预检、confirm 门、写入顺序、回滚和 journal 记录逻辑保持不变；`/rail/graph`、`/rail/snap/candidates`、四域 census 保持只读。

## 2. 加固 1：reload / 生命周期显式清空 journal

- `RequestHandlers.RailSurgeon.Move.cs` L115 新增 `internal static int ClearRailMoveJournalOnGameChange(string reason)`：`RailMoveJournal.Clear()`，递增 `RailMoveJournalEpoch`、`RailMoveJournalClearCount`，记录 `RailMoveJournalLastClearReason`，返回清除条目数；`RailMoveJournalSequence` 保持单调（本进程内不复用旧 ID）。
- `BridgeSystem.cs` 四个生命周期入口全部调用 `ClearRailMoveJournal(reason)`（私有静态 helper L170，内部调用上面的方法，有清除时为每条日志 `Mod.Log.Info("rail move journal cleared (N entries): reason")`）：
  - `OnCreate` L62：`"bridge_system_create"`（新 BridgeSystem 实例绝不继承旧静态 journal）；
  - `OnGamePreload(Purpose,GameMode)` L87–92（新增 override）：`"game_preload:" + purpose + ":" + mode`（新游戏/读档开始加载即清空）；
  - `OnGameLoadingComplete(Purpose,GameMode)` L95–100（既有 override 内）：`"game_loading_complete:" + purpose + ":" + mode`（加载完成再清一次）；
  - `OnDestroy` L180–183：`"bridge_system_destroy"`（系统销毁/ Mod 卸载清空）。
- 因此 City A → 读档 City B、同一城市重读旧存档、游戏重启/桥重建后旧 journal 均不存在；任何旧 `journalId` 或缺省 undo 都查不到条目，返回 **404 `JOURNAL_NOT_FOUND`**（detail 带 `journalEpoch / journalClearCount / lastClearedReason / clearedOnGameLoad:true / journalPolicy`），绝不跨城/跨读档恢复旧坐标或曲线。
- 验证证据：
  - 构建产物反射自测（§5.2）：列出 `BridgeSystem.OnCreate/OnGamePreload/OnGameLoadingComplete/OnDestroy` 均为声明 override、`ClearRailMoveJournal` helper 存在；直接向静态 `RailMoveJournal` 注入 2 条后调用 `ClearRailMoveJournalOnGameChange("selftest:game_preload")` → removed=2, remaining=0, epoch 0→1, clearCount 0→1, lastReason=`selftest:game_preload`；再注入 1 条并调 `"selftest:game_loading_complete"` → removed=1, remaining=0, epoch 2, clearCount 2；sequence 计数未被清零。
  - 用 ilspycmd 反编译构建出的 `CS2MCP.BridgeSystem`（日志 `rail-surgeon-t11-bridge-system.il.txt`）：确认 `OnCreate`、`OnGamePreload`、`OnGameLoadingComplete`、`OnDestroy` 四处均实际调用 `ClearRailMoveJournal(...)`，helper 内调用 `RequestHandlers.ClearRailMoveJournalOnGameChange(reason)`。

## 3. 加固 2：undo 默认 dryRun=true 预览；真实恢复需 dryRun=false AND confirm=true

- 常量 `RailMoveUndoDefaultDryRun = true`、`RailMoveUndoDefaultConfirm = false`（Move.cs L97–98）；纯门函数 `RailMoveUndoNeedsConfirm(dryRun, confirm) => !dryRun && !confirm`（L490）。
- `RailMoveNodeUndo`（L2055）解析参数改为：`dryRun` 缺省用 `RailMoveUndoDefaultDryRun=true`；新增读取 `confirm`（缺省 false）。若 `!dryRun && !confirm` → **400 `CONFIRM_REQUIRED`**，且在 journal 查找/stale 检查/任何写入之前返回；不会改 journal 状态、不写 ECS。detail 给 `dryRun,confirm,defaultDryRun,defaultConfirm,realUndoRequires:{dryRun:false,confirm:true},realUndoPerformed:false`。
- 行为矩阵：
  - `POST /rail/node/move/undo`（无参数）或仅 `journalId=...`：`dryRun=true` → **仅预览**，200 `{ok:true, undone:false, dryRun:true, wouldUndo:true, previewOnly:true, realUndoPerformed:false, ...}`；不写任何组件、不改 journal（包括 stale 时仅返回 409 `UNDO_STALE` 且不把条目置 stale）。
  - `dryRun=true`（无论 confirm）：仍只预览；`confirm=true` 单独不带 `dryRun=false` 也只预览（响应 note 明示仍需同时 dryRun=false）。
  - `dryRun=false` 且 `confirm` 缺省/false → 400 `CONFIRM_REQUIRED`，不写、不标记 stale、不改 journal。
  - `dryRun=false` 且 `confirm=true` → 才做真实 stale 检查/恢复；成功 200 `{ok:true, undone:true, dryRun:false, previewOnly:false, realUndoPerformed:true, confirmed:true, ...}`；stale 时照旧 409 `UNDO_STALE` 并（仅真实尝试）置 stale。
- 响应说明明确：预览与真实成功响应均附 `undoPolicy{defaultDryRun:true, defaultConfirm:false, realUndoRequires:{dryRun:false,confirm:true}, confirmationRequiredForWrite:true, journalClearedOnGamePreloadAndLoadingComplete:true, note}`；预览 `note` = `"dry run only (DEFAULT): nothing was written; staleness checks passed. To actually restore the recorded old values, POST again with dryRun=false AND confirm=true."`；真实成功 note/confirmed 明示已显式确认。
- `/rail/node/move` apply 成功响应同步更新说明（行为不变）：`journal` 增加 `journalEpoch / clearedOnGamePreloadAndLoadingComplete / lifecyclePolicy`；新增 `undoPolicy`；`rebuild.next` 改为提示 undo 默认只预览、真实 undo 需 `dryRun=false AND confirm=true`。
- 模块顶部 XML 文档（Move.cs L15–65）更新了 undo 默认/确认、journal 生命周期和补强 stale 规则。

## 4. 加固 3：补强 stale 检查（NodeGeometry / Elevation 身份+值、Aggregated 及相关实体版本）

`RailMoveCollectStaleReasons`（Move.cs）在原检查基础上新增：

1. **NodeGeometry**：
   - 原 presence（组件身份）检查保留：current HasComponent 与记录 `NodeGeometryPresent` 不一致 → `node_geometry_presence_changed`。
   - 新增值检查：记录 apply 后应达到的 `NewNodeGeometry`（整结构）；current `GetComponentData<NodeGeometry>` 的 9 个字段（bounds.min/max x/y/z、m_Position、m_Flatness、m_Offset）逐一与记录比，容差 `RailMoveUndoGeometryToleranceMeters = 1e-3 m`（NaN 视为不等）。有不符/非有限 → stale reason `node_geometry_value_changed_since_apply: fields=[...] recordedNew{...} current{...} tolerance=0.001 m per field`（明确列出变了哪些字段与前后值）。`RailMoveNodeGeometryChangedFields` 为纯函数（L422 附近），自测覆盖 identical/within-tolerance/changed。
2. **Elevation**：
   - 原 presence 检查保留 → `elevation_presence_changed`。
   - 新增值检查：current `Elevation.m_Elevation` 与记录 `NewElevation` 比，容差 `RailMoveUndoElevationToleranceMeters = 1e-4 m`；不符/NaN → `elevation_value_changed_since_apply: recordedNew(x,y) current(x,y) tolerance=0.0001 m per component`。纯函数 `RailMoveElevationChanged` 自测覆盖。
3. **Aggregated / aggregate 身份与版本**：逐条 incident edge 在当前状态重新读取 `EntityManager.HasComponent<Game.Net.Aggregated>(edge)` 与 `Aggregated.m_Aggregate`（Entity 含 Index+Version），与 apply 时保存在 `RailMoveEdgeRecord.HasAggregated / Aggregate` 的值比较：
   - 组件有无变化 → `edge_aggregated_presence_changed: <edge> recorded HasAggregated=..., current=...`；
   - 两者都有但 aggregate Entity（含 Version）不同（版本变化/换绑）→ `edge_aggregate_entity_changed: <edge> recorded aggregate <i:v>, current <i:v>`。
   - 原 `aggregates[]` 记录实体仍用完整 Entity 做 `Exists`（版本敏感）并检查 Temp/Deleted → `aggregate_missing` / `aggregate_temp_or_deleted`；`otherNodes[]` 仍用完整 Entity `Exists`+HasComponent<Node>+非 Temp/Deleted → `other_node_changed_or_missing`；journal 里其它 Entity（node、每条 edge、ConnectedEdgeBuffer）同样按含 Version 的 Entity 精确比较。
4. 既有检查全部保留：城市名、node 存在/版本/标志、Node.m_Position 距记录新位置 ≤0.05 m、ConnectedEdge buffer 实体序列（含版本、顺序）完全一致、rail 边集合、每条 Edge 存在/版本/端点/标志/prefab、每条 Curves 对记录 newBezier 逐分量 ≤1e-3 m、对端节点、aggregates。
5. 保守策略说明：NodeGeometry/Elevation 采用“必须仍等于 apply 时记录的新值”而不是尝试判断变化来源；如果原生系统或外部编辑把它们改离记录值，无法证明旧快照仍是当前状态的直接前驱，undo 会拒绝并给出字段/值原因，操作者应改用备份存档。t9 实机观察（apply 后 +1…+30 帧 NodeGeometry 保持 apply 写入值、Elevation/rotation 稳定）支持该保守检查在已测场景可用；未实机覆盖的 native 重算场景可能因此拒绝，这是有意的安全取舍。

## 5. 验证

### 5.1 SkipDeploy 构建（最终）

```
dotnet build cs2-comayor/bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj -p:SkipDeploy=true
```

- SDK 8.0.428 `<user-home>\.dotnet\dotnet.exe`（DOTNET_ROOT 设置）。
- 结果：`CS2MCP.Bridge -> ...\bin\Debug\CS2MCP.dll`；**已成功生成，0 个警告，0 个错误；exit 0**。日志 `rail-surgeon-t11-build.log`。
- 产物：`bin/Debug/CS2MCP.dll` 1,683,968 B，2026-12-23T13:27:56，SHA-256 `7AFE71043A6ED3EE0EA1256BA1353F57ABAFA3D55C788E20ABADC674FA3EDA67`；`bin/Debug/CS2MCP.pdb` 同步生成。**未复制到 Mods。**
- live Mod 仍为 t8 构建：`CS2MCP.dll` 1,658,368 B，SHA-256 `38178E8624C538FB7D88D80FB1D5987D7DAA022B4D358DD2D954F6B7AE2FA5B1`，LastWrite 2026-12-23T12:28:39；构建前后未变。

### 5.2 反射自测（`rail-surgeon-t11-selftest.log`，针对最终 `bin/Debug/CS2MCP.dll` SHA-256 `7AFE…DA67`）

- undo 默认常量：`RailMoveUndoDefaultDryRun=True`，`RailMoveUndoDefaultConfirm=False`。
- 门函数 `RailMoveUndoNeedsConfirm(dryRun,confirm)` 真值表：
  - dryRun=True confirm=False → needsConfirm=False（默认/仅 journalId：预览，不要求 confirm）
  - dryRun=False confirm=False → needsConfirm=True（返回 CONFIRM_REQUIRED）
  - dryRun=False confirm=True → needsConfirm=False（唯一进入真实恢复的组合）
  - dryRun=True confirm=True → needsConfirm=False（仍为 dryRun 预览）
- `RailMoveReadBool` 缺省行为：key=dryRun 缺省 default=True → ok=True,value=True；confirm 缺省 default=False → ok=True,value=False。
- journal 清理自测：注入 2 条（applied/undone）→ clear(`selftest:game_preload`) removed=2 rem=0 epoch=1 clearCount=1 lastReason=`selftest:game_preload`；再注入 1 条 → clear(`selftest:game_loading_complete`) removed=1 rem=0 epoch=2 clearCount=2；sequence 保持 0（未因清除重置）。
- BridgeSystem 反射：OnCreate/OnGamePreload/OnGameLoadingComplete/OnDestroy 声明 override=True；ClearRailMoveJournal helper present=True。
- 反编译构建产物日志 `rail-surgeon-t11-bridge-system.il.txt`：四处调用与 helper 内部调用均存在（见 §2）。
- stale 纯函数自测：
  - `RailMoveNodeGeometryChangedFields`: identical → `[]`；within-tolerance（各差 ≤0.0005 <0.001）→ `[]`；changed（bounds.min.x 等）→ `[bounds.min.x,bounds.max.x,position,flatness,offset]`。
  - `RailMoveElevationChanged`: identical → False；within-tolerance（0.00005 <0.0001）→ False；changed（x=30.2）→ True。
  - `RailMoveAggregateStaleReason`: same HasAggregated=true 同 aggregate → 无原因；presence removed true→false → `edge_aggregated_presence_changed: 85411:1 recorded HasAggregated=True, current=False`；presence added false→true → 对应 reason；aggregate version changed `451501:1→451501:2` → `edge_aggregate_entity_changed: 85411:1 recorded aggregate 451501:1, current 451501:2`；retargeted `451501:1→451502:1` → 对应 reason。

### 5.3 源码审计

- Move.cs 写 API 计数：`SetComponentData` 仍为 **16**（仅 `Game.Net.Curve/Node/NodeGeometry/Elevation` 四组：apply、apply 回滚、undo、undo 回滚）；`AddComponent<` 仍为 **2**（仅 `Updated`、`BatchesUpdated`，同一 dirty helper）；`RemoveComponent/DestroyEntity/CreateEntity/AddComponentData/GetRefRW/GetRefRO/SetBuffer/AddBuffer` 全 0；无 `m_Length = / m_Rotation = / m_Start = / m_End = / m_SubLane = / m_Aggregate =` 赋值。
- t11 新增代码本身只做内存列表清理、读 stale 比较、布尔门控，不新增任何 ECS 写。
- `RequestHandlers.RailSurgeon.cs`（只读 graph/candidates）写 token 计数仍全 0；census 文件未改。
- `/rail/node/move` 行为与 t6/t8 构建一致：默认 dryRun=true 零写预览、apply 需 dryRun=false&confirm=true、写入顺序/回滚/规则不变；本轮仅追加 journal/undoPolicy 响应说明与 rebuild.next 文案。

## 6. 更新后的 API 文档（增量）

- `POST /rail/node/move/undo`：
  - 参数：`journalId` 可选（缺省最近一条 `state=="applied"`）；`dryRun` **默认 true**；`confirm` **默认 false**；body（JSON）优先于 query；POST-only。
  - 默认预览：200 `{ok:true, undone:false, dryRun:true, wouldUndo:true, previewOnly:true, realUndoPerformed:false, journalId, journalState, journalEpoch, game, restored{node,edges,nodeGeometry{present,restored},elevation{present,restored}}, dirtyToAdd, undoPolicy{...}, rebuild{...frameIndexNow}, note}`；零写、journal 状态不变（stale 预览也不改状态）。
  - 真实恢复：必须 `dryRun=false` **且** `confirm=true`（query 或 JSON body 均可）；缺少 confirm → 400 `CONFIRM_REQUIRED`（`realUndoPerformed:false`，journal 不变）；成功 200 `undone:true, realUndoPerformed:true, confirmed:true, journalState:"undone", undoneFrameIndex=...` 并返回 restored/dirtyToAdd/rebuild{frameIndexAtUndo}/undoPolicy。
  - stale：409 `UNDO_STALE`，reasons[] 含既有原因及新增 `node_geometry_presence_changed`/`node_geometry_value_changed_since_apply`/`elevation_presence_changed`/`elevation_value_changed_since_apply`/`edge_aggregated_presence_changed`/`edge_aggregate_entity_changed`/`aggregate_missing`/`aggregate_temp_or_deleted`/`other_node_changed_or_missing` 等；真实尝试才置 stale，预览不置。
  - journal 生命周期：内存 FIFO 容量 8；BridgeSystem OnCreate / OnGamePreload / OnGameLoadingComplete / OnDestroy 显式清空；跨城/读档/重启不可撤销，旧 id 返回 404 `JOURNAL_NOT_FOUND`（detail 含 epoch/clearCount/lastClearedReason/clearedOnGameLoad/journalPolicy）。已撤销再次 undo → 409 `JOURNAL_ALREADY_UNDONE`。
- `POST /rail/node/move`：行为不变；apply 成功响应的 `journal`/`undoPolicy`/`rebuild.next` 文案更新（明确 undo 默认只预览，真实 undo 需双条件）。
- 只读路由 `/rail/graph`、`/rail/snap/candidates`、`/power/grid`、`/tram/census`、`/bus/census`、`/seaport/census` 不变。

## 7. 未做 / 运行时验证边界

- **未部署**新 Debug DLL/PDB；未重启/重载游戏或 Mod；未调用 live 的 undo/move 新行为。live 仍是 t8 构建 `38178E…FA5B1`，本轮未修改 live/存档/游戏状态，未发任何 POST（本轮仅本地构建、反射、反编译；未访问 live HTTP）。
- 以下需 verifier 在获准部署后实机验证：
  1. 部署后迁移/重启/读档场景：apply 产生 journal → 存档/读档或切换城市 → `/rail/node/move/undo`（旧 id 与缺省）应 404 `JOURNAL_NOT_FOUND`，detail 显示 clearedOnGameLoad/epoch/lastClearedReason；新载入后的 apply 可正常生成新 journal。借助游戏日志可看到 `rail move journal cleared (N entries): game_preload:...`/`game_loading_complete:...`。
  2. 新默认：`POST /rail/node/move/undo` 无参数与仅 journalId → 200 预览、dryRun:true、realUndoPerformed:false、前后 `/rail/graph` 哈希一致、journalState 仍 applied；`dryRun=false` 无 confirm → 400 CONFIRM_REQUIRED 且无写入/不改 stale；`dryRun=false&confirm=true` 才真实恢复并得到 undone:true/confirmed:true。
  3. stale 补强：apply 后人为/经其他手段改变 NodeGeometry bounds/offset/position/flatness、Elevation、incident edge 的 Aggregated 组件或 aggregate Entity/版本、otherNode/aggregate 版本等，真实 undo 应 409 UNDO_STALE 且 reasons 明确列出对应新原因，零写入；原生/外部几何变化若触发 `node_geometry_value_changed_since_apply`/`elevation_value_changed_since_apply`，按设计拒绝并改用备份存档。
  4. 构建/反射自测已覆盖默认常量、门控真值表、journal 清理与 stale 纯函数；真实 handler 的 400/200/409 与 ECS 写入仍未由本轮实机执行。
- 既有 `/rail/node/move` 实机行为（t9 已证）未被本轮代码改变；但新 undo 默认与确认是相对 t6/t9 的有意破坏性默认变更，verifier 的脚本必须显式传 `dryRun=false&confirm=true` 才能真实撤销。API 文档/模块注释/响应 note 已同步。

## 8. 证据文件

- `cs2-feasibility/evidence/rail-surgeon-t11-build.log`（最终 SkipDeploy 构建：0 warning/0 error）
- `cs2-feasibility/evidence/rail-surgeon-t11-selftest.log`（反射自测：默认、门控、清 journal、生命周期 override、stale 纯函数）
- `cs2-feasibility/evidence/rail-surgeon-t11-bridge-system.il.txt`（构建产物 BridgeSystem 反编译，四处 ClearRailMoveJournal 调用）
- `cs2-feasibility/evidence/RAIL-SURGEON-T11-HARDENING.md`（本文件；含更新后的 API 文档）
