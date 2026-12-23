<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/POWER-PRECHECK-AND-HARDENING-VERIFY.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `POWER-PRECHECK-AND-HARDENING-VERIFY.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t14 独立验收 — t11 安全加固实机验证 + t13 只读 `/power/line/precheck` 原型

- 任务：t14（verification，独立于 t11/t13 实现者）
- 验收人：rail-verifier
- attempt_id：`9ab669e3-c2b0-4d22-98fa-633445bb0e8c`
- 时间：2026-12-23 13:50–14:08（Asia/Shanghai）
- 被验对象：`cs2-comayor` HEAD `a14c8beec843a7216e44615c22fb2dfb96911980` + 当前未提交工作树（t3/t6/t8/t11/t13）
- 原始证据：`cs2-feasibility/evidence/rail-surgeon-t14/`（下文 `t14/`，107 文件约 10.7 MB）
- 回滚备份：`cs2-feasibility/evidence/rail-surgeon-t14-backup/{CS2MCP.dll,CS2MCP.pdb,manifest.json}`

## 0. 结论

**verdict: FINDINGS — 整体验收不通过（status failed），其中 t11 安全加固全部实机 PASS；t13 只读/合同/无原生校验边界 PASS，但近似几何候选曲线存在一项阻断性正确性缺陷 F1，修复前不应作为可信的 Ground Cable/非零高度 3D 预检数值下游依据。**

| 验收项 | 结果 | 摘要 |
|---|---|---|
| 新构建哈希/文件/备份/快照可追溯；零写校验通过 | **passed** | §1–§3：全量重编 exit0/0 warning/0 error，DLL `2A73B061…9CD3`；旧 live 备份 `38178E…/97A4EB…`；PRE `129f36…` EasyMode 落盘；precheck 31 次前后 8 组只读哈希全同 |
| undo/reload/stale 边界实机结果符合新规格 | **passed** | §4：omitted/journalId-only/confirm-only 都仅预览零写；缺 confirm 400；confirmed undo 200 并精确恢复；真实经第二轮/第三轮移动篡改后 409 UNDO_STALE 明确列出 `node_geometry_value_changed_since_apply`、`elevation_value_changed_since_apply`、`edge_curve_changed`；save→reload 后旧 journal id 404 `clearedOnGameLoad:true`；Aggregated 类原因未实机触发（见 O1） |
| power precheck 输出与反编译规则/原生可验证结果交叉核对，清晰列未验证边界 | **failed (F1)** | §5：31 组输入（16 HTTP200/15 预期 4xx）合同、错误码、prefab 实读值、单跨公式、主坡度提示、近似 Overlap 提示大多正确，独立核对 484/484 通过；但 **F1：非零 free-end `e` 的 candidate `b.y/c.y` 未加 ConnectRoad 要求的 end-Elevation lerp，所有合法 Ground Cable 与抬高架空线 3D 候选数值系统性错误（最高约 30 m 手柄偏差）**。未实际建线，nativeValidated 永远 false/null 本身符合规格。 |

**阻断 finding：F1（high/blocker，属于 t13 实现，不属于 t11）**，见 §5.4。安全加固部分可独立通过；t13 只读性和“不冒充原生”合同通过。因 F1 会让下游读到错误的 Ground Cable per-segment rise/slope/3D length，本验收不把整体写成 PASSED。

---

## 1. 冻结、独立全量构建

`t14/frozen_hashes.json` 冻结 2026-12-23T13:51:19.6+08:00；git status：3 modified（BridgeSystem.cs、HttpBridgeServer.cs、RequestHandlers.cs）+4 untracked（Census、Precheck、Move、RailSurgeon），HEAD `a14c8be`。`git_worktree.diff` 保存完整 diff（相对 HEAD +64 行于 BridgeSystem/HttpBridgeServer/RequestHandlers，其余新增文件）。验收结束逐文件复核全部 same=True。

| 文件（bridge/CS2MCP.Bridge/） | 字节/行 | SHA-256 |
|---|---|---|
| `BridgeSystem.cs`（t11 生命周期清 journal） | 7,660 / 191 | `FB667EF833E722982DB42F88731122C33717AE8C5E80AB71C79DDCE689828482` |
| `RequestHandlers.cs`（路由） | 24,432 / 546 | `72DBA32690613DE3018928386F9AA0772E4373F93629CF221D5FF616940E42B5` |
| `HttpBridgeServer.cs`（门禁/白名单） | 14,934 / 368 | `18AF7E1852B4F4C1C608C64BF5E1D2047DBC7D82FD26F4F3F378C16D3FB3F154` |
| `RequestHandlers.RailSurgeon.cs`（只读，自 t9 未改） | 61,541 /1320 | `B4B1CB359DB9731E70A01C5363D6B80CB914695B43708080E563F715081F0424` |
| `RequestHandlers.RailSurgeon.Move.cs`（t11 加固 2101→2314 行） | 120,146 /2314 | `FF9F9E2EE640F192FA9739560D55953A1826B38EB79E3340ACF3862950D0B5D7` |
| `RequestHandlers.Diagnostics.Census.cs`（未改） | 93,992 /1667 | `C3827FC2B02F13D654FFE284CB0F884BE26930266614788787FF508E9D28279F` |
| `RequestHandlers.PowerGrid.Precheck.cs`（t13 新增） | 71,131 /1227 | `15B937458D288BB0E973671AF5B790966A5EEE871DB15FF2265A0C770D994C33` |
| `CS2MCP.Bridge.csproj`（未改） | 6,089 /114 | `7FAAE58BBEA6C05394C3EFFB6BCA4AEAAD6B21A81676DA218EA0F77697EC877B` |

`t14/t14-build.log`：SDK 8.0.428 `dotnet build … -t:Rebuild -p:SkipDeploy=true` → **exit0，0 warning /0 error，1.45 s**。产物 `bin/Debug/CS2MCP.dll` **1,797,120 B** 2026-12-23 13:52:13 SHA-256 **`2A73B0610A25ECFB80BD5CF99651240C1D90FFA3693417CB976DDB6881C79CD3`**、`CS2MCP.pdb` 302,256 B `8641007B08FAFB70BF3FFAC8254BA6020B8A2E3BAAD1A3BFFB4ADB28DA44987D`。DLL 哈希与 t13 实现日志一致（确定性）。全量构建期间 live 仍旧 t8 `38178E…`，SkipDeploy 未覆盖。

## 2. 静态审查（t11/t13 当前字节）

### 2.1 路由/门禁差异

- `HttpBridgeServer.IsMutatingPath`：`/rail/graph`、`/rail/snap/candidates`、四域 census 保持 false；新增 `/power/line/precheck` 精确 false（handler 层 POST-only，非持久写原型）；`path.StartsWith("/rail/node/move", Ordinal)` 仍 true，覆盖 `/rail/node/move`、`/undo`。所有请求仍经统一 Host/Origin/token 与主线程派发。
- `RequestHandlers.Handle` 仅新增一个 `/power/line/precheck`→`PowerLinePrecheck`；t11 不新增路由，仅在既有 undo handler 改默认/确认并加 stale 校验，在 BridgeSystem 接生命周期。
- `BridgeSystem.cs`：`OnCreate`、新增 `OnGamePreload(Purpose,GameMode)` override、既有 `OnGameLoadingComplete`、`OnDestroy` 均调用私有静态 `ClearRailMoveJournal(reason)`；helper 调 `RequestHandlers.ClearRailMoveJournalOnGameChange(reason)` 并记录有清除时日志。未改 `OnUpdate` 请求循环。

### 2.2 写面检查

- `RailSurgeon.cs`/`Census.cs` 未改哈希同 t9，写 token 仍零。
- `Move.cs`：`SetComponentData` **16**（仍只 Game.Net.Curve/Node/NodeGeometry/Elevation 四组：apply、apply 回滚、undo、undo 回滚）；`AddComponent<` **2**（Updated/BatchesUpdated）；`AddComponentData/RemoveComponent*/CreateEntity/DestroyEntity/GetRefRW/GetRefRO/SetBuffer/AddBuffer` 全0；`GetBuffer<`3 全只读。t11 新代码只清内存 static journal、比较读值、门控。
- `Precheck.cs`：`SetComponentData/AddComponent/AddComponentData/RemoveComponent/DestroyEntity/CreateEntity/GetRefRW/GetRefRO/SetBuffer/AddBuffer/TryQueue/ApplyMode.Apply/EndFrameBarrier` 全 **0**；`GetBuffer<`仅1且 `ConnectedEdge ... isReadOnly:true`；`ToEntityArray`4均 `Allocator.Temp` 既有只读查询。未调用工具系统/未创建实体/未写文件。

### 2.3 t11 代码核对（已读关键行）

- 常量 `RailMoveUndoDefaultDryRun=true`、`RailMoveUndoDefaultConfirm=false`；`ClearRailMoveJournalOnGameChange` L115–123 Clear+bump epoch/clearCount+lastReason，序列号不清零。
- `RailMoveNodeUndo` L2055：先方法/城市/JSON解析，读取 dryRun默认true、confirm默认false；L2083 `RailMoveUndoNeedsConfirm`→400 CONFIRM_REQUIRED 在 journal 查找/stale/写入前返回；journalId指定/缺省只查 applied 条目；preview L2198–2231在写入前返回；真实恢复 L2234–2260；响应含 `previewOnly/realUndoPerformed/confirmed/journalEpoch/undoPolicy`。
- stale：原存在性检查保留；新增 NodeGeometry 9字段值 vs `entry.NewNodeGeometry` 容差1e-3→`node_geometry_value_changed_since_apply: fields=[...] recordedNew{...} current{...}`；Elevation vs `entry.NewElevation` 容差1e-4→`elevation_value_changed_since_apply`；每边 Aggregated 存在性/aggregate Entity(Index+Version)→`edge_aggregated_presence_changed`/`edge_aggregate_entity_changed`（辅助 L479/484）。预检默认 dryRun 时 stale 不改条目状态；真实（dryRun=false且confirm=true）才置 stale。

（F1 的代码对照见 §5.4。）

## 3. 备份/PRE/部署/重启/最终状态

| 步骤 | 实证 |
|---|---|
| 部署前 live（t8/t9已验证版） | DLL `38178E86…A5B1` 1,658,368 B，PDB `97A4EB03…7F9C` 288,816 B；`/state` <private-city> paused=true frame10406193 2027-01-09 00:55；`t14/pre_ping.json`,`pre_state.json`。 |
| t14备份 | `t14-backup/manifest.json`：DLL/PDB bytes/hash live=backup match=true；报告落笔复核同。旧 `t9-backup`/`t3-backup` 未动。 |
| 新PRE | 旧桥（t8版）`POST /sim/control?paused=true&speed=0`→200，`POST /game/save?name=<private-save>`→200（13:52:27.666+08）。`/game/saves`核验 id **`User/<redacted-save-id>`**，name精确，city<private-city>，mapSunshine Peninsula，pop15283，money13740197，lastModified 13:52:28.695+08，**EasyMode**，autoSave false，cheat options全false。磁盘 `...\Saves\<steam-user>\<private-save>.cok` **39,638,333 B** mtime13:52:28 + `.cid`32B。`t14/pre_save_verified.json`。 |
| 部署（`t14/deployment.txt`） | 仅复制 bin DLL/PDB 到 `Mods\CS2MCP`：DLL live `38178E…`→`2A73B061…9CD3` 1,797,120 B match；PDB `97A4EB…`→`8641007B…987D` 302,256 B match。 |
| 正常关闭（`t14/close_game.txt`） | Cities2 PID40964 start12:29:37 Responding true；CloseMainWindow 13:52:54.751 → **14 s后自然退出13:53:08.866**，未强杀。 |
| 重启（`t14/relaunch.txt`） | Start-Process Cities2.exe 13:53:08.872 → 新 **PID41396**；38.8s后 ping可达，MainMenu READY。 |
| 载入PRE并冻结 | `POST /game/load?saveId=User%2F<redacted-save-id>`→200；约9.2s后Game/isLoadingfalse；立即暂停 frame10406193 paused true。暖机（`warmup_ticks.json`）运行至 frame10406227 paused true，清post-load prefabs stalenessWarning=[]，预检/基线在此帧。 |
| 最终 | 完成专用副本测试后再次载入同一主 PRE（见§4.5），最终 **PID41396 Responding=True，paused:true speed0，frameIndex10406193，gameDateTime2027-01-09 00:55**。`t14/final_state.json`/`final_graph.json`：281边/282节点/1组件/度{1:10,2:264,3:8}/topo true/0 warning；node near old target id `182376:7` pos(-6238.967,631.946655,315.644653) Elevation(30,30)，即主基线已恢复原值（**主 PRE 从未做过任何 move apply**）。live仍新DLL `2A73…`/PDB`8641…`。 |

## 4. t11 安全加固实机验收（新DLL PID41396）

### 4.1 载入即空 journal

主PRE初次载入后（尚未任何 apply）直接 POST undo：
- `{}`（省略所有参数）→ HTTP404 `JOURNAL_NOT_FOUND`，detail `entries:0, states:[], journalEpoch:4, journalClearCount:4, lastClearedReason:"game_loading_complete:LoadGame:Game", clearedOnGameLoad:true, dryRun:true, realUndoPerformed:false`，带 lifecycle policy。证明新 BridgeSystem 创建/预载/载入完成多次清空，且空 journal 时默认 dryRun 不要求 confirm。
- `{"journalId":"railnm-1-447933"}`（t9旧id）→ HTTP404 同上 `journalId` detail、epoch4、clearedOnGameLoad true。
- `{"dryRun":false}` 无confirm → HTTP400 `CONFIRM_REQUIRED` detail `dryRun:false,confirm:false,defaultDryRun:true,defaultConfirm:false,realUndoRequires:{false,true},realUndoPerformed:false`。原始 `t14/hardening/undo_noarg_after_load.json`、`undo_old_t9_id_after_load.json`、`undo_noarg_dryRun_false_no_confirm.json`。

### 4.2 专用 PAST-APPLIED 副本

为避免碰主 PRE，破坏性测试仅载入 t9 留档 `<private-save>`（id `User/<redacted-save-id>`，EasyMode）。副本世界实体ID重新映射；对应旧目标 `447933:1` 变为 **`182358:3`**、入射 Double edge `85411:1` 变 **`160208:3`**、对端 `182359:3`、aggregate `494981:3`。`copy0_graph.json`：该节点 pos `(-6239.0166,631.946655,315.646637)`（t9已移动5cm的 applied状态）、NodeGeometry bounds min(-6245.0166,629.446655,309.646637) max(-6233.0166,638.446655,321.646637)、offset0、Elevation(30,30)，唯一入射边 role=end、length stored/recomputed79.00959，纯铁路degree1 aligned（pull0）。载入后暂停 frame10406163；此时 journal 也已被清空。

### 4.3 move→默认预览/确认门→真实undo（J1）

1. dryRun target `182358:3` delta `(-0.049961,0,+0.001978)` →200 wouldApply true blocking[] warnings `[LOW_DEGREE_ONE,AGGREGATED_INCIDENT,SUBLANES_PRESENT]`，before/after位置 `(-6239.0166,631.946655,315.646637)`→`(-6239.06641,631.946655,315.648621)`，dirty node182358:3,edge160208:3,other182359:3,aggregate494981:3。`move1_dryrun.json`。（move2_dryrun.json 首次为验证脚本畸形JSON误发的400，另以 `move3_dryrun.json` 有效dryRun为准；不影响状态。）
2. 真实 `POST /rail/node/move` `dryRun=false&confirm=true&expect…` → **HTTP200 `applied:true`**, journalId **`railnm-1-182358`**, `undoAvailable:true`; `journal{state:"applied",createdFrameIndex:10406163,entries:1,journalEpoch:6,clearedOnGamePreloadAndLoadingComplete:true}`；`undoPolicy{defaultDryRun:true,defaultConfirm:false,realUndoRequires:{dryRun:false,confirm:true},note:"POST … without parameters only previews … real undo requires dryRun=false AND confirm=true."}`；`rebuild.next`同步说明新默认。回读 `move1_graph.json` SHA-256 `FBF0535F…0676`：pos与预览一致，geometry bounds随delta；Elevation仍30，281/282/1 warnings0。`move1_apply.json`。
3. 在 J1 applied 上有针对性测 undo 门：

| 请求 body | HTTP / 响应要点 | `/rail/graph` vs 已apply状态 |
|---|---|---|
| `{}`（完全省略参数） | 200 `ok:true,undone:false,dryRun:true,wouldUndo:true,previewOnly:true,realUndoPerformed:false,journalState:"applied",journalEpoch:6`，restored.node旧pos/old Bezier等预览；`undoPolicy`完整 | 哈希 `FBF0535F…0676` **不变** |
| `{"journalId":"railnm-1-182358"}` 仅id | 同上200 仅预览，`dryRun:true,previewOnly:true,realUndoPerformed:false,journalState:"applied"` | 不变 |
| `{"journalId":"railnm-1-182358","dryRun":false}` 无confirm | **400 `CONFIRM_REQUIRED`**，“real undo requires dryRun=false AND confirm=true; nothing was written. dryRun defaults to true…” detail同§4.1 | 不变 |
| `{"journalId":"railnm-1-182358","confirm":true}` 未给dryRun | 200 **仍仅预览** `dryRun:true,previewOnly:true,realUndoPerformed:false,journalState:"applied"` | 不变 |

原始 `undo_noargs_applied.json`,`undo_only_journalId_default.json`,`undo_dryRun_false_no_confirm.json`,`undo_only_confirm_true_default_dryRun.json`。证明省略/仅id/仅confirm均不写、400不标stale不改登账。

4. 真实 **`{"journalId":"railnm-1-182358","dryRun":false,"confirm":true}`** → **HTTP200** `ok:true,undone:true,dryRun:false,previewOnly:false,realUndoPerformed:true,confirmed:true,journalId:"railnm-1-182358",journalState:"undone",journalEpoch:6`；`undoPolicy.note:"Real undo was explicitly requested with dryRun=false AND confirm=true."`；restored.node pos(-6239.0166,631.946655,315.646637), rotationUntouched:true；restored.edge Bezier=copy基线 a/b/c/d；rebuild requiredFrames3。`undo1_real.json`。回读 `undo1_graph.json` 与副本基线 `copy0_graph.json` 深比较 **diff leaves=0（连frameIndex都同10406163）**，281/282/1 warnings0。

### 4.4 新 stale 检查实机：NodeGeometry + Elevation（J2 vs J3）

在撤销回副本基线后继续仅在该副本上做两次小位移：
- **apply2 J2 `railnm-2-182358`**：delta `(dx+0.03,dy+0.01,dz0)` →200 applied:true；回读 pos `(-6238.987,631.956665,315.646637)`，Elevation `(30.01,30.01)`，NodeGeometry bounds min(-6244.987,629.456665,309.646637), max(-6232.987,638.456665,321.646637), offset0.01。`move2_apply.json`,`move2_graph.json`。
- **apply3 J3 `railnm-3-182358`**：有效 dryRun `move3_dryrun.json` →200 wouldApply true pull0，before Elevation30.01→after30.03；真实 delta `(dx0,dy+0.02,dz+0.02)` →200 applied:true；回读 pos `(-6238.987,631.9767,315.666626)`，Elevation `(30.03,30.03)`，bounds min(-6244.987,629.4767,309.666626) max(-6232.987,638.4767,321.666626), offset0.03；281/282/1 topo true。`move3_apply.json`,`move3_graph.json` SHA `E4CA4139…DB61`。此时内存journal entries3：J1 undone、J2 applied（已被J3改动）、J3 applied。
- **J2 stale default preview** `POST undo {"journalId":"railnm-2-182358"}`（dryRun缺省true）→ **HTTP409 `UNDO_STALE`**，`detail.state:"applied", dryRun:true`，错误文案“dry run: journal state left unchanged”；reasons：
  1. `node_geometry_value_changed_since_apply: fields=[bounds.min.y,bounds.min.z,bounds.max.y,bounds.max.z,offset] recordedNew{min(-6244.987,629.4567,309.6466) max(-6232.987,638.456700,321.6466) position=631.9467 flatness=0 offset=0.01} current{min(-6244.987,629.4767,309.6666) max(-6232.987,638.476700,321.6666) position=631.9467 flatness=0 offset=0.03} tolerance=0.001 m per field`
  2. `elevation_value_changed_since_apply: recordedNew(30.01,30.01) current(30.03,30.03) tolerance=0.0001 m per component`
  3. `edge_curve_changed: 160208:3 no longer matches the recorded post-move Bezier within 0.001 m per component`
  graph哈希E4CA…不变。`stale_J2_preview_default.json`。
- **J2 stale 真实尝试** `{"journalId":"railnm-2-182358","dryRun":false,"confirm":true}` → **HTTP409 `UNDO_STALE`**，`detail.state:"stale", dryRun:false`，同三项reasons；不回滚/不写任何组件，graph仍E4CA…。`stale_J2_real.json`。之后缺省 undo `{}` 仍定位最新 applied J3 →200 `dryRun:true,previewOnly:true,realUndoPerformed:false,journalId:"railnm-3-182358",journalState:"applied"`，graph不变。`undo_noargs_after_J2_stale.json`。
- 实机确认新 NodeGeometry值字段级 + Elevation值宽容差触发；`node_position_changed`因J3位移0.0283m小于0.05m位置容差未触发（设计）。`edge_aggregated_presence_changed`/`edge_aggregate_entity_changed`/aggregate missing/temp 类原因本次**未能通过授权路由篡改 Aggregated**：move API 不改变 edge Aggregated 绑定，其他建线/拆除路由不适合在验证中调用；仅源码存在且实现者反射纯函数自测记录，独立运行未覆盖（O1，不假报已实测）。

### 4.5 apply→保存→重载清 journal

- J3 applied 状态（frame10406163 paused）`POST /game/save?name=<private-save>`→200（14:03:19.906）；2s后 `/game/saves`出现 id **`User/<redacted-save-id>`**，EasyMode，autoSave false，lastModified14:03:20.903，pop15283,money13740197,cheats false；磁盘 `.cok` **39,644,938 B** mtime14:03:20 + `.cid`。`copy_applied_save_verified.json`。
- `POST /game/load?saveId=User%2F<redacted-save-id>`→200，约4.8s后Game，暂停frame10406163 paused true。`after_reload_state.json`。
- 重载后旧 J3 id：`POST undo {"journalId":"railnm-3-182358"}` → **HTTP404 `JOURNAL_NOT_FOUND`**，detail `journalId, entries:0, journalEpoch:8, journalClearCount:8, lastClearedReason:"game_loading_complete:LoadGame:Game", clearedOnGameLoad:true, dryRun:true, realUndoPerformed:false, journalPolicy`。`after_reload_old_J3_id.json`。
- 重载后即使显式 `{"dryRun":false,"confirm":true}` 缺省 undo → **HTTP404 `JOURNAL_NOT_FOUND`** `entries:0, states:[], epoch8, clearedOnGameLoad:true, dryRun:false, realUndoPerformed:false`，无恢复动作。`after_reload_undo_noargs_confirmed.json`。
- 重载后 `after_reload_graph.json` 显示存档确实保留了 applied状态：新ID `149351:5` pos`(-6238.987,631.9767,315.666626)` Elevation30.03；281/282/1 topo true warnings0。说明旧journal被清而非移动被回滚；跨reload不可undo为设计，需备份存档恢复。
- 随后载入主PRE `User/129f…`（约4.7s，暂停10406193）恢复原始主基线并清journal：final graph target `182376:7` pos旧值；`final_undo_nojournal.json`再次 confirmed缺省 undo→404 epoch10 clearCount10 reason game_loading_complete clearedOnGameLoad true。

**t11结论：三项加固实机符合新规格，PASS。** 旧默认真实undo的破坏性行为已关闭；必须双条件。专用副本留下 applied状态存档供后续审查；主PRE未被移动改动。

## 5. `/power/line/precheck` 只读原型验收

全部通过 `t14/run_precheck_cases.py` 向 `POST /power/line/precheck` 发送 JSON（只预检，不调用任何 build/route/create/toggle/apply）。31组原始响应 `t14/precheck/<case>.json`，摘要 `summary.json`/`precheck_matrix_output.txt`。**独立核对 `verify_precheck_outputs.py` → `precheck_verification.json`：484/484 合同/规则检查通过；另量测到 F1。**

### 5.1 只读/零写证据

31次预检 + 只读参照调用前后，在 frame10406227 paused=true 同一帧逐字节比较：

| 只读探针 | 前→后 SHA-256（完整） | 相同 |
|---|---|---|
| `/state` | `D61ED4DE0C89A7E321690FFB842BDEF472D45722198DA001F1A1FC4494A679D2` | ✓ |
| `/rail/graph` | `2AA8971F86434F9F39A7BBD39F82CD2B1DF21C9CA8F273D314A74C6B9371758B` | ✓ |
| `/power/grid` | `EA4C9CC4EE275A1793C255FC9922E873EE8A73572B470D85E10E1AC0BA39D7AE` | ✓ |
| `/build/tools/status` | `D89492C3E04D1AFD…`（与 before 同；全部 Idle/active false/watchdog0） | ✓ |
| `/city/roads?query=voltage&limit=500` | `580DCCCC8844D8B0…` | ✓ |
| `/city/services` | `380172164A955F6E…` | ✓ |
| `/city/notifications` | `79E8426033CEFD81…` | ✓ |
| `/rail/snap/candidates` | `5AED2E397A4BC4FC…` | ✓ |

- `/power/grid` lines仍290（HV Line286+LVGC3+LVL1），无新增power边；`/rail/graph`281/282/1无变化；工具四系统 Idle无临时/排队。预检响应自身 `readOnly:true,wrote:false,applyCalled:false`，`zeroResidue.staticAudit{applyCalled:false,toolSystemTouched:false,toolQueued:false,ecsWrites:0,tempCreation:false}`；源码零写API（§2.2）。
- 为核对端点另调用既有 `POST /build/road/connect?…&dryRun=true` 两次（**只 dryRun 分支，未实际建线**）：`ref_connect_dryrun_hvgc_e-20.json`、`ref_connect_dryrun_hv_steep.json`，返回200 `dryRun:true` 仅snap/resolved start/end/length预览；之后 `/rail/graph` 哈希仍 `2AA897…`、state同帧、tools仍Idle。GET该路径会405 mutating requires POST（被正确挡，未建线）。全程未发 `dryRun=false` 的 connect/build。

### 5.2 通过项：prefab 实读、合法输入、错误合同

所有16个 HTTP200 响应顶层 `ok:true, readOnly:true, schema…, nativeValidated:false, nativePrecheckAvailable:false, nativePrecheckVerified:false`，`verdict.nativeBuildWouldPass:null,nativeRawWouldAllowApply:null,confidence:"approximate-geometry-only"`；`nativePrecheck{available:false,verified:false,ran:false,mode:null,wouldAllowApply:null,errors:[],warnings:[],tempEdges:[],tempNodes:[]}`。`native`默认true reason `native-geometry-gate-disabled-not-implemented`；`native:false` reason `native-disabled-by-request`；均带 `NATIVE_PRECHECK_NOT_RUN`/不冒充原生声明。预测类型全 `confidence:"approx"`。

**实读prefab字段与t12反编译/实测表逐项一致**（独立脚本核对width/maxSlope/elevRange/span/elevatedSpan/longTol/layers/locked/bridgeEClamp）：HV Line width30、maxSlope1.0、elev[0,10]、span180、longTol198、StraightEdges=true、layerPowerlineHigh；HVGC width8、slope1.0、elev[-50,-10]、span180、long198、straightEdges=false、layerPowerlineHigh；LV Line width4、slope1.0、elev[0,10]、span90、long99、StraightEdges=true、PowerlineLow；LVGC width1.5、slope1.0、elev[-50,-10]、span90、long99、straightEdges=false、PowerlineLow(localConnect "Road, PowerlineLow")。四者live locked:false、typeName PowerLinePrefab、bridgeEClamp[-30,60]。与`/prefabs?category=net&query=voltage`7项(4可用+3 Marker)一致；Marker/Tram/wrongcase全部422。

| 合法/行为用例 | HTTP | 结果（响应原始） |
|---|---|---|
| valid_hv_300m | 200 | HV free/free straight强制；planar300.0，原始曲线3d300.043182，rise+5.031006，mainSlope0.01677002≤1.0005；rawCount1.6657778 → **N=2**，2段弧长[150,150]，均withinSpan/longTol；conflicts0，predicted[]，verdict approxClear true mayAttempt true（仅启发式）。 |
| valid_hv_100m_single_span | 200 | planar100，rise2.003845，mainSlope0.02003845，raw0.5546666→N1段[100]。 |
| hv_700m_over_single_span | 200 | planar700，rise7.301697，raw3.888→**N4**，段[175,175,175,175]每段≤180≤198，无predicted LongDistance（与原生自动切段一般不再LongDistance的t12结论一致）；conflicts0 predicted[]。 |
| valid_lv_200m_over_90_span | 200 | LV width4 span90：planar200，rise0.20758，raw2.220444→**N3**，段[66.6667×3]≤90，conflicts0 pred[]。 |
| valid_lv_80m_single_span | 200 | planar80，raw0.887111→N1 [80]，pred[]。 |
| valid_hvgc_curved_e-20 | 200 | HVGC curved `quadratic-to-cubic-bezier`，e1=e2=-20 applied非clamped，planar256.652863，emitted rawN1.424960→N2段128.3264×2≤180，conflicts0 pred[]；**3D candidate数值错误见F1**。 |
| valid_lvgc_curved_e-15 | 200 | LVGC curved，e-15 applied，planar160.982117，rawN1.786912→N2段80.4911×2≤90，pred[]；**F1**。 |
| hvgc_e-40_clamped_by_bridge_valid_native_range | 200 | 请求-40被桥clamp到**-30**（在prefab[-50,-10]内故通过）；warnings `E_CLAMPED_BY_BRIDGE_START/END`、`BRIDGE_ELEVATION_CLAMP_LIMITS_PREFAB_RANGE`(提到低于-30不可达 t12 H6)、native not run；planar200 raw1.110222→N2段100×2；**F1**。 |
| overhead_cxcz_ignored_warning | 200 | HV带cx/cz → `native-straight-edges-forced`，warning `CURVED_REQUEST_IGNORED_FOR_STRAIGHT_EDGES`；candidate b.z=a.z、c.z=d.z（xz共线），planar200，N2；与StraightEdges规则一致。 |
| reversed_coords_negative_direction_300m | 200 | 方向反转(-2700→-3000)仍planar **+300.0**，rise -5.031006（符号随方向），mainSlope取绝对值0.01677002；N2。接口无带符号长度字段，长度始终非负距离；过短另拒。 |
| steep_6m_e0_to_e10 | 200 | planar6.000002，a.y610.2077→d.y620.2756 rise+10.067871；mainSlope1.677978>1.0005 → `predictedErrorTypes:[SteepSlope approx]`、verdict approxClearfalse mayAttemptfalse blocking[SteepSlope]；nativePrecheck.errors仍[]/ranfalse。近似拒绝合理，但candidate手柄数值也受F1影响（主坡度用端点不受影响）。 |
| valid_lv_native_false | 200 | native requested:false,ranfalse reason native-disabled-by-request，无NATIVE warning，几何正常。 |
| valid_hv_detail_summary | 200 | `detail:"summary"`：segments[]、conflicts[]、checks[]空，三个 `*SuppressedBySummaryDetail:true`；rawCount/count/totals.segmentsSumMeters300/maxSegmentSlope等保留，pred/verdict不变。 |

**错误/边界输入（15组）合同全部符合预期**：NaN x1、Infinity x2→400 `BAD_REQUEST`（必须finite float）；缺x2/z2→400；cx无cz→400；长度3m→422 `LENGTH_TOO_SHORT`（桥下限4m）；长度2000m→422 `LENGTH_TOO_LONG`（桥一次上限1500m，注明不是native LongDistance）；LVGC默认e0→422 `ENDPOINT_ELEVATION_OUT_OF_PREFAB_RANGE`（free clamped e=0不在[-50,-10]）；HV e=20→同422（不在[0,10]）；显式节点 version2 vs实际1→409 `NODE_VERSION_MISMATCH`（提示当前488873:1）；不存在9999999:1→404 `NODE_NOT_FOUND`；低层节点54476:1配HV→422 `ENDPOINT_LAYER_INCOMPATIBLE`（要求PowerlineHigh）；start=end同节点488873:1→422 `SAME_ENDPOINT`；`High-voltage Marker`→422 `UNSUPPORTED_PREFAB`理由marker；`Double Tram Track`→422理由not_power_line_prefab；小写`high-voltage line`→422理由not_in_allowlist（错误回显规范化名但原输入大小写不匹配）。错误信封带ok:false/code/error/detail(部分)/frameIndex，均为只读预检拒绝。

### 5.3 通过项：单跨/坡度/Overlap 交叉核对与近似边界

- **分段独立复算**：对16个200逐一用返回 planar L 与 spanCap 检查 `raw=(L-0.16)/cap`、`N=ceil(raw)`、段数/各段≤cap且≤longTol、弧长和≈L；全部匹配（HV span180 longTol198；LV span90 longTol99）。t12公式来源 `CourseSplitSystem.TryAddCoursePhase2`；这是算术近似，非游戏 CutCourse 输出。
- **主坡度独立复算**：`|d.y-a.y|/max(0.1,planar)` 与响应mainCurveSlopeRatio误差<2e-5；阈值maxSlope+0.0005=1.0005一致；仅mainSlope超阈值时predicted SteepSlope（1.677978）。注意预测器仅看主曲线端点坡度，不看maxSegmentSlopeRatio、不建模起终节点geometry坡度2×阈值、地形/水面、InvalidShape等；属已声明近似边界。
- **Overlap召回示例**：用真实现有HV线路节点 `488873:1`(from -5215.13,-345.83)→`488827:1`(to -5393.87,-345.98)，显式节点模式返回200 explicit-node/explicit-node，planar178.7378 N1约为原边178.76；`conflicts`3条：真实已放置边 **130121:1、130196:1、130339:1** 均prefab High-voltage Line、kind `existing-edge`、centerlineDistance0、distance/clearanceGap **-30.0**（gap = centerlineDistance 0 − 候选中线半宽15 − 对方半宽15 = −30），severity possible-overlap，`approx:true`，note非原生判定；predicted `OverlapExisting approx`，verdict approxClearfalse mayAttemptfalse。三个实体均独立核对存在于`pre_baseline_power_grid.json`的290显式线。free坐标精确给同端点→ResolveBuildEnd两者`snap-node`到同488873:1/488827:1，得相同3条冲突。另一对真实HV节点488873:1→488730:1→9条现有HV近走廊冲突predicted OverlapExisting。说明对明显“沿已有线重合”的粗略召回有效；**未实机建线，不能证明原生会报哪一错误（OverlapExisting vs NotEnoughClearance等）或没有假阳性/假阴性**。
- 未验证边界（如实列明）：nativeValidated永远false、nativePrecheck.errors永远空；未运行ValidationHelpers.CheckOverlap/ValidateEdge、ApplyMode.Clear/Temp、CutCourse/CalculateElevation；粗冲突只平面中心线/建筑lot半径，不扫描树/道具/水/分区/3D净空；未验证真实能否Apply/资金/水位/地形/信号；主坡度只近似；错误名SteepSlope/OverlapExisting仅启发式提示。native=false同样不调用原生。未做实际建线（遵守任务禁止），故不声称native parity。

### 5.4 阻断 finding F1 — 非零 free-end `e` 的 candidate 手柄高度漏加 elevation lerp，3D候选数值错误

**位置/性质（high, blocker，t13 实现缺陷）**：`RequestHandlers.PowerGrid.Precheck.cs`
- L243–256 `PowerPrecheckResolveCoord` 对free端只做 `ep.Position.y += clamped`（L251）、记 `ep.ClampedE/EApplied`，**从未把 `ep.Elevation` 更新为 clamped e**；它保持 `ResolveBuildEnd` 的 terrain baseline（实测0）。
- L848–849 随后按镜像 `/build/road/connect` 写法 `bezier.b.y += lerp(start.Elevation,end.Elevation,1/3)`、`c.y += lerp(...,2/3)`。实际这里 start/end.Elevation 仍是0，等于加了0。
- 而真实 `RequestHandlers.Roads.cs` ConnectRoad：L59–68 对free端 `start.Elevation = clamp(e,-30,60)`（后Elevation已非0）且 `start.Position.y += start.Elevation`；L95–99 在 `NetUtils.AdjustPosition` 后加 `lerp(start.Elevation,end.Elevation,1/3)`/`2/3`。所以 precheck 的 b/c 比它声称镜像的桥接候选高 **|lerp(e1,e2,k)|**；对合法 Ground Cable（e必须∈[-30,-10]经桥clamp；原生范围[-50,-10]）该误差必为数十米。两段端点 a/d 已加clamped e故位置正确，`references response endpoints.elevation`却仍0与`clampedE:-20,eApplied:true`并存，也误导调用者。

**独立量测（`verify_precheck_outputs.py`→`precheck_verification.json.finding_candidate_handles`；用返回Bezier a/b/c/d数值积分，与响应total3d交叉验证同一数学公式；“Corrected”按上述真实ConnectRoad Elevation语义只校正b.y/c.y，其他不改）**

| 用例 | e1,e2 (clamped) | b.y 报告→Corrected | c.y 报告→Corrected | total3d报告→独立积分报告曲线→Corrected | planar | maxSegmentSlopeRatio 报告→Corrected |
|---|---|---|---|---|---|---|
| valid_hvgc_curved_e-20（HVGC curved） | -20,-20 | 617.8013→**597.8013**（高20.0m） | 617.6552→**597.6552**（高20.0m） | 258.804→258.806→**256.655** | 256.654 | 0.1179→**0.00104**（报告夸大2个数量级） |
| valid_lvgc_curved_e-15（LVGC curved） | -15,-15 | 617.4781→**602.4781** | 617.7156→**602.7156** | 163.022→163.023→**160.983** | 160.983 | 0.1370→**0.00024** |
| hvgc_e-40_clamped…valid（HVGC straight input e=-30） | -30,-30 | 617.7075→**587.7075** | 617.5614→**587.5614** | 206.558→206.559→**200.000** | 200.000 | 0.2256→**0.00063** |
| steep_6m_e0_to_e10（HV overhead合法e0→10） | 0,+10 | 610.1301→**613.4634**（低3.333m） | 610.2372→**616.9039**（低6.667m） | 12.800→12.800→**11.720** | 6.000 | 1.67798（端点主坡度主导，数值巧合相近） |

例 HVGC curved e-20：端点y597.57/597.70在地下（terrain617.57/617.70−20），报告b/c却617.80/617.66接近地表，甚至在a/d上方20.2m；分段 per-segment `riseMeters` 报告 +15.133/−15.008、`slopeRatio` 0.1179/0.1170，按ConnectRoad正确手柄应为平缓微降约0.1m量级、斜率约0.001量级。代码/数值双重证明这是系统性错误，不是native可能有别的重算或近似四舍五入。对于 e=0的5个合法HV/LV直线用例，lerp=0两实现一致，独立3D积分与报告吻合（见输出 regression：300.04318 vs300.04320等），所以缺陷仅非零e分支，但覆盖 **所有合法Ground Cable（HVGC/LVGC/e=-30..-10）以及抬高架空线**。

**影响**：响应 `candidate.curve.b/c.y`、总3D长度、每段 `chord3dMeters/riseMeters/slopeRatio/slopePercent`、`maxSegmentSlopeRatio` 均不可信；冲突扫描/分段基于平面xz可能不受此y误差影响，主坡度与equivalentSlopeRatio用a/d端点不受影响，所以部分摘要看似合理，更易误导。下游若用per-segment坡度/3D几何决定是否建线或选线会得到错误结论。对本任务验收，t13输出与“镜像ConnectRoad”规则交叉核对**失败**。

**Required fix（给实现者）**：free端在加clamped e到Position.y时同时把用于lerp的最终Elevation设为clamped e（如 `ep.Elevation = clamped`或新增`FinalElevation`字段供L848-849用，保留raw terrain另行标注），保持a/d=start/end.Position；重生成 Ground Cable/抬高架空线候选并补回归测试核对b/c.y、total3d、每段rise/slope；考虑明确 `curveMode`（输入straight vs 经地形adjusted的Bezier不一定直）以及endpoint `elevation`返回语义。修复后需重新部署只读复验；本次验收不修改源码。

## 6. 其它观察/边界（不改变 F1 阻断）

- **O1 Aggregated stale 实机未触发**：新NodeGeometry/Elevation值检查、既有Bezier/position检查已实测；Aggregated组件/绑定无法通过授权 move/undo 路由或安全只读预检改动，未执行外部篡改。t11 的 aggregate 原因仅源码及实现者反射纯函数日志可参考，需在专用测试副本用受控注入/其他机制另行验证，不应声称本轮已覆盖。`other_node/aggregate entity version`等相同限制未实机改变。
- **O2 真实undo后native多帧未重复长测**：本轮t11重点转义/门控；t9已对同一build几何逻辑在专用副本验证+30帧稳定恢复，新DLL下 undo1立即全图哈希等于baseline，尚未额外跑+30帧（不是本次验收硬要求）。实机 undo 后持续运营影响仍需更大样本。
- **O3 t13其他近似风险**：a) `curveMode:"straight"` for Ground Cable无cx请求仍会经AdjustPosition使Bezier三维沿地形弯曲，标签指输入形状可能误读；b) native slope check比实现主坡度更复杂，候选其他误差可能影响近似预测；修复F1后需重跑全部Ground Cable回归和独立数值核对；c) 未对建筑/树/道具重叠做真实验证，仅现有线重合案例；d) 文档t13称“tuning/字段均近似”，但F1不是容差近似而是公式漏项。
- **O4 存档变化**：新增 `<private-save>`（主基线，保留）、`<private-save>`（专用副本 apply2+apply3 后存档，故意保留用于审查，不是主基线）。旧 `<private-save>`等未动；未删除任何存档。

## 7. 回滚/最终状态

- 最终 live 保持新构建 DLL **`2A73B0610A25ECFB80BD5CF99651240C1D90FFA3693417CB976DDB6881C79CD3`** 1,797,120 B、PDB `8641007B…987D` 302,256 B；已实测运行于PID41396。
- 如需回滚到部署前 t8已验证版：`t14-backup` 的 DLL `38178E8624C538FB7D88D80FB1D5987D7DAA022B4D358DD2D954F6B7AE2FA5B1`、PDB `97A4EB038F9A242699FEC86EEAA8AD9C7F0D1D095E6162E9C673FF0D31097F9C`（`manifest.json` match）。正常关游戏→复制备份回 `Mods\CS2MCP`→正常重启；该旧版无t11/t13修复/原型，仅环境回滚。
- 轨道回滚：主 PRE `User/<redacted-save-id>`（EasyMode，cok39,638,333B）保存于test前；最终已重新载入并暂停，主基线原值目标pos(-6238.967,631.946655,315.644653)确认。专用副本的额外move2/move3 applied状态只写在新存档 `User/<redacted-save-id>`，重载后内存journal已清不可undo；弃用它或重新载入主PRE即可。未删除任何备份/存档，未修改冻结源码。
- 最终 `t14/final_state.json`：Game/isLoadingfalse/cityLoadedtrue/<private-city>/paused true/selectedSpeed0/effective0/frameIndex10406193/gameDateTime2027-01-09 00:55/forcedPause null；`final_graph.json`与 above invariant。

## 8. 证据索引（`cs2-feasibility/evidence/rail-surgeon-t14/`）

| 路径 | 内容 |
|---|---|
| `frozen_hashes.json`,`git_worktree.diff`,`git_status.txt`,`t14-build.log` | 冻结源码/差异/全量重编原始日志 |
| `rail-surgeon-t14-backup/*`（上一级 evidence） | 旧 live DLL/PDB回滚备份/manifest |
| `pre_ping.json`,`pre_state.json`,`pre_save_verified.json`,`deployment.txt`,`close_game.txt`,`relaunch.txt`,`post_restart_game_saves.json`,`warmup_ticks.json`,`post_load_paused_state.json` | PRE/部署/重启/暖机 |
| `hardening/undo_*after_load*.json`,`undo_noarg_dryRun_false_no_confirm.json` | 初次载入空journal/门控默认 |
| `copy0_state.json`,`copy0_graph.json` | 专用PAST-APPLIED副本基线（新ID182358:3等） |
| `hardening/move1_dryrun.json`,`move1_apply.json`,`move1_graph.json`,`undo_noargs_applied.json`,`undo_only_journalId_default.json`,`undo_dryRun_false_no_confirm.json`,`undo_only_confirm_true_default_dryRun.json`,`undo1_real.json`,`undo1_graph.json` | J1申请/预览门/真实undo回读 |
| `hardening/move2_apply.json`,`move2_graph.json`,`move3_dryrun.json`,`move3_apply.json`,`move3_graph.json`,`stale_J2_preview_default.json`,`stale_J2_real.json`,`undo_noargs_after_J2_stale.json` | J2/J3新NodeGeometry/Elevation stale实测 |
| `hardening/copy_applied_save_verified.json`,`after_reload_state.json`,`after_reload_old_J3_id.json`,`after_reload_undo_noargs_confirmed.json`,`after_reload_graph.json`,`final_undo_nojournal.json` | apply→save→reload清journal404 |
| `pre_baseline_graph.json`,`pre_baseline_candidates.json`,`pre_baseline_power_grid.json`,`pre_power_grid2.json`,`pre_build_tools_status.json`,`pre_city_roads_voltage.json`,`pre_city_services.json`,`pre_city_notifications.json` 及对应 `post_precheck_*.json`,`post_build_tools_status.json`,`post_city_*.json` | precheck前后零写探针原文 |
| `run_precheck_cases.py`,`precheck/<case>.json`×31+`summary.json`,`precheck_matrix_output.txt` | 31组原始响应/摘要 |
| `ref_connect_dryrun_hvgc_e-20.json`,`ref_connect_dryrun_hv_steep.json` | 既有ConnectRoad dryRun=true只读预览端点/长度，未建线 |
| `verify_precheck_outputs.py`,`precheck_verification.json`（66,155B SHA256 `2AA10070…D9774`）`,`precheck_verification_output.txt` | 484项合同/规则核对结果 + F1修正前后数值量化 |
| `final_state.json`,`final_graph.json`,`final_candidates.json` | 最终主PRE重开暂停状态/轨道回归 |

关键原始响应哈希：move1_apply `75CBA2AA…B99E`；undo1_real `DE964832…42A8`；stale_J2_real `0681EE3B…15B9`；after_reload_old_J3_id `0E719B4B…02DE`；pre/post graph均 `2AA8971F…758B`；pre/post power grid均 `EA4C9CC4…D7AE`。
