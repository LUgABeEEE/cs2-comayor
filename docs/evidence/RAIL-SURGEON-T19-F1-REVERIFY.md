<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T19-F1-REVERIFY.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T19-F1-REVERIFY.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t19 — F1 修复独立复验：非零高程 precheck 回归与实机只读验收

- 任务：t19（verification，独立于 t18 实现者）
- 验收人：rail-verifier
- attempt_id：`0721b175-9c2c-49cc-9819-f8e661014fd3`
- 时间：2026-12-23 14:16–14:24（Asia/Shanghai）
- 对象：t18 F1 修复后的 bridge 工作树（冻结快照），新 live 构建 `F13D99AA…9CD3`
- 原始证据：`cs2-feasibility/evidence/rail-surgeon-t19/`（`t19/`，69文件约2.7MB）
- 回滚备份：`cs2-feasibility/evidence/rail-surgeon-t19-backup/`

## 0. 结论

**verdict: PASSED（对 t18 F1 修复及新部署构建 F13D99AA…9CD3；无剩余 blocker）。**

t14 的唯一阻断 finding F1 已被独立源码审查、全量重编、实际部署与**新DLL实机只读响应**证明修复：四组非零/clamp 高程回归的 `b.y/c.y` 与 ConnectRoad-corrected 公式一致，端点 `elevation` 与 `clampedE` 一致并参与 lerp；独立高精度积分/128点分段复算吻合；e=0 九个基线与 t14 旧响应逐字段无差；显式节点端点不回归；nativeValidated仍false；零写探针全同。t11 只读回归 journal 仍空。

| Acceptance | 结果 | 证据 |
|---|---|---|
| F1 列出的四组非零/clamp回归与独立计算吻合，e=0基线不退化 | **passed** | §2、§4：4/4 非零回归旧bug值→修复值精确匹配；dense Simpson与t18参考一致；独立脚本0 failures；9个e=0基线27字段each diff0；显式节点candidate不变 |
| 新构建哈希/live部署/只读零写/游戏恢复状态可追溯 | **passed** | §1/§3/§5：冻结源码、`-t:Rebuild` exit0，DLL F13D…1,797,632B部署 live=src match；PRE `User/<redacted>…` EasyMode落盘；9 probes pre/post逐字节同；PID38072 paused frame10406205 |
| verdict PASSED或列明剩余blocker，不以旧t13结果代替 | **passed** | 本报告所有回归来自新DLL实机响应；旧t14响应仅作bug前后基线对照；无剩余 blocker；t20并发改动边界见§6 |

---

## 1. 冻结与独立全量构建

冻结 `t19/frozen_hashes.json` 2026-12-23T14:16:52.493+08:00，git HEAD `a14c8be`，git status 3 modified（BridgeSystem.cs、HttpBridgeServer.cs、RequestHandlers.cs）+4 untracked（Census、Precheck、Move、RailSurgeon）；`t19/git_worktree.diff`保存。相对于 t14，只有 `RequestHandlers.PowerGrid.Precheck.cs` 改变：

| 文件 | 冻结字节/行 | SHA-256 |
|---|---|---|
| `RequestHandlers.PowerGrid.Precheck.cs` | 72,464 /1247 | **`EAE32D502628D839E22707D05ADE98B67076838E1DB2CAE2E5657C766308C4F4`** |
| `RequestHandlers.RailSurgeon.Move.cs`（t11未改） | 120,146 /2314 | `FF9F9E2EE640F192FA9739560D55953A1826B38EB79E3340ACF3862950D0B5D7` |
| `BridgeSystem.cs`（未改） | 7,660 /191 | `FB667EF833E722982DB42F88731122C33717AE8C5E80AB71C79DDCE689828482` |
| `RequestHandlers.cs`（冻结时，t13/t14同） | 24,432 /546 | `72DBA32690613DE3018928386F9AA0772E4373F93629CF221D5FF616940E42B5` |
| `HttpBridgeServer.cs`（冻结时） | 14,934 /368 | `18AF7E1852B4F4C1C608C64BF5E1D2047DBC7D82FD26F4F3F378C16D3FB3F154` |
| `RailSurgeon.cs` / `Census.cs` / csproj | 同t14 | `B4B1CB…F0424` / `C3827F…8279F` / `7FAAE5…C877B` |

**独立全量重编**：`dotnet build cs2-comayor\bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -t:Rebuild -p:SkipDeploy=true`，SDK8.0.428，**exit0，0 warnings/0 errors，2.10s**（`t19/t19-build.log`）。新产物 2026-12-23 14:17:33：
- `bin/Debug/CS2MCP.dll` **1,797,632 B** SHA-256 **`F13D99AA9CA63D96586BC8F25D1353EC88CD2E9DB5F6C254DAEA1BA57F9C5CD3`**（与t18报告一致，比t13 2A73…大512B）。
- `bin/Debug/CS2MCP.pdb` 302,332 B SHA-256 `C699451E412079D5CD05D63AA9690D0D8C2916643E45632FAD26FA6C2C8E18D4`。
构建期间 live 仍旧 t13 `2A73…9CD3`，SkipDeploy未覆盖。

## 2. 静态审查：F1 根因修复

- `RequestHandlers.PowerGrid.Precheck.cs` L258–272 free分支：计算 `clamped=clamp(eProvided?requestedE:0,-30,60)`，`ep.ClampedE=clamped; ep.EApplied=true; ep.EClamped=...; ep.Position.y += clamped;` 后 **L272 `ep.Elevation = clamped;`**。同一 clamped 值同时进入 Position.y 和 Elevation，修复 t13 仅改 Position.y而 Elevation留 terrain baseline0 的根因。snap-node/snap-segment/explicit-node 分支未改（仍读 Node/Curve Elevation 或0；e仍被忽略并 warning）。
- 新纯函数 L123–136 `PowerPrecheckApplyEndpointElevation(Bezier4x3 adjusted,float startElevation,float endElevation)`：`result.b.y += math.lerp(startElevation,endElevation,1f/3f); result.c.y += math.lerp(startElevation,endElevation,2f/3f); return result;`。Handler L867–871：raw/`AdjustPosition` 后 **L869 `bezier = PowerPrecheckApplyEndpointElevation(bezier, start.Elevation, end.Elevation);`**，随后 L870–871 `a=start.Position,d=end.Position`。与 `RequestHandlers.Roads.cs` ConnectRoad L59–68/L95–99 语义一致：free端 Elevation=clamp(e)，a/d已是加clamped e后的最终位置，b/c加对应elevation lerp。
- e=0：free端 clamped0，Elevation0，helper加lerp(0,0)=0；候选、采样、分段应与旧版逐字段相同。
- 显式节点/吸附：Elevation来源未被新赋值覆盖，helper调用形式与原内联两行等价（start/end Elevation可为0或节点值）；`eApplied:false`，e不应用。端点 `endpoints.*.elevation` 对free端现在报告最终lerp用的clamped值，与 `clampedE` 一致，消除t14 F1中的0/-20矛盾。
- 只读审计：新文件 `SetComponentData/AddComponent/AddComponentData/RemoveComponent/CreateEntity/DestroyEntity/GetRefRW/GetRefRO/SetBuffer/AddBuffer/TryQueue/ApplyMode.Apply/EndFrameBarrier` 全0；`GetBuffer<`仅1只读ConnectedEdge，`ToEntityArray`4只读查询。`nativeValidated=false/nativePrecheckAvailable=false/ran=false/errors[]` 代码路径未改。

## 3. 备份、PRE、部署、重启与最终状态

| 项 | 实证 |
|---|---|
| 部署前 live（t13构建，带F1） | DLL 1,797,120 B `2A73B061…9CD3`，PDB 302,256 B `8641007B…987D`，mtime13:52:13；`pre_ping.json` ok version0.9.0，`pre_state.json` <private-city> paused true frame10406193 00:55。 |
| t19回滚备份 | `t19-backup/manifest.json` DLL/PDB old live=backup match=true，bytes/mtime/hashes记同上；`t14-backup`/`t9-backup`仍保留未动。 |
| 新PRE | 旧live桥(t13) `POST /sim/control?paused=true&speed=0`→200；`POST /game/save?name=<private-save>`→200 saving:true 14:17:57.249+08；`/game/saves`核验 **id `User/<redacted-save-id>`**, name exact, city<private-city>,mapSunshine Peninsula,pop15283,money13740197,lastModified2026-12-23T14:17:58.281+08, **EasyMode**,autoSave false,cheat options全false。磁盘 `Saves\<steam-user>\<private-save>.cok` **39,615,267 B** mtime14:17:58 +`.cid`32B。`t19/pre_save_verified.json`。 |
| 部署（`deployment.txt`） | Copy bin DLL/PDB→live Mods\CS2MCP：DLL live `2A73…`→`F13D99AA…5CD3` 1,797,632B match=true；PDB `8641…`→`C699451E…18D4` 302,332B match=true；无其它Mod改动。 |
| 正常关闭（`close_game.txt`） | Cities2 PID41396 (start13:53:08) Responding true；CloseMainWindow 14:18:34.014 → **4s后自然退出14:18:38.053**，未强杀。 |
| 重启（`relaunch.txt`） | Start-Process Cities2.exe 14:18:38.060 → 新 **PID38072**；38.3s后ping可达，MainMenu READY。 |
| 载入PRE | `POST /game/load?saveId=User%2F<redacted-save-id>`→200 loading:true；约8.6s后Game/isLoadingfalse。立即暂停frame10406193 paused true。随后暖机运行至 **frame10406205** paused true（`pre_baseline_state.json`），prefabs stalenessWarning空；实机回归均在此冻结帧。 |
| 最终 | **PID38072 Responding=True，窗口Cities: Skylines II，paused:true,selectedSpeed0,effectiveSpeed0,frameIndex10406205,gameDateTime2027-01-09 00:55,forcedPause:null**。live最终哈希仍 DLL `F13D99AA…5CD3` / PDB `C699451E…18D4`。无轨道移动：本轮仅只读precheck与一次只读空journal undo探测，未调用move/apply/build/route/toggle。 |

## 4. 实机回归结果（新 DLL `F13D…5CD3`，PID38072，paused frame10406205）

全套 `run_precheck_cases.py` 31组只读 POST，原始响应 `t19/precheck/<case>.json`、摘要 `summary.json`/`precheck_matrix_output.txt`。重载后世界实体ID重新映射：旧t14真实节点 `488873:1→522364:1`、`488827:1→522391:1`、`488730:1→522562:1`、`54476:1→76691:1`；显式节点用例改用当前真实ID重发（否则会用旧ID得到404，不是实现失败）。

### 4.1 F1 四组非零/clamp回归 — 实机响应 vs 独立计算

独立脚本 `t19/verify_f1_t19.py` 只读捕获响应：对返回Bezier的float控制点做 **dense Simpson N=200,000** 3D/平面积分；另按handler文档的128-sample弦和独立复算 reported total3d；由返回 t0/t1 重算每段rise/chord3d/slope。结果 `t19/f1_reverify_report.json` TOTAL FAILURES **0**。

| 用例（实机） | 实机端点 `elevation` / `clampedE` | 实机 b.y / c.y（括号：t14旧bug值） | 源码公式期望 b.y/c.y（old + lerp(e1,e2,k)） | 实机 total3d | 独立128弦和（同算法） | Dense Simpson真弧长（t18参考） | 实机 maxSegSlope / 独立重算（t18参考） |
|---|---|---|---|---|---|---|---|
| **valid_hvgc_curved_e-20** HVGC curved | -20 / -20 | **597.8013 / 597.655151**（旧617.8013/617.655151） | 597.8013 / 597.655151（old+lerp(-20,-20)） ✓ | **256.652954** | 256.652972（差18µm） | 256.654580（t18 256.654580；报告比真弧长低1.626mm，为128弦和离散误差） | **0.00103543384** / 0.001035400（t18 0.001035；旧bug 0.1179） |
| **valid_lvgc_curved_e-15** LVGC curved | -15 / -15 | **602.478149 / 602.7156**（旧617.478149/617.7156） | 602.478149 / 602.7156 ✓ | **160.982224** | 160.982236（差12µm） | 160.982871（t18 160.982871；低0.647mm） | **0.00024416775** / 0.000244276（t18 0.000244；旧0.1370） |
| **hvgc_e-40_clamped…valid** HVGC e=-40→bridge clamp | **-30 / -30**（请求-40） | **587.7075 / 587.5614**（旧617.7075/617.5614） | 587.7075 / 587.5614 ✓ | **200.000076** | 200.000079（差3µm） | 200.000079（t18 200.000079；低0.003mm） | **0.000625** / 0.000625375（t18 0.000625；旧0.2256） |
| **steep_6m_e0_to_e10** HV架空 e1=0,e2=+10 | **0 / 10** | **613.46344 / 616.9039**（旧610.1301/610.2372） | 613.46344 / 616.9039（old+3.333/+6.667） ✓ | **11.7203169** | 11.720330（差13µm） | 11.720330（t18 11.720330；低0.013mm） | **1.677978** / 1.677982774（t18 1.677983；主坡度端点主导） |

- 报告 `total3dLengthMeters` 是handler L877–891明示的 **128段弦长和**，略小于真实弧长是离散化预期（最大差1.626mm / 相对6.3e-6）；与独立同算法128弦和差≤0.000018m；与dense真弧长相对误差<1e-5，可判定数值吻合。`totalPlanarLengthMeters` 同理等于独立128平面弦和（HVGC256.6528709、LVGC160.9821538、HVGC-30 200.0、HV6.0；报告256.652863/160.982117/200.0/6.000002，差≤0.05mm以内float舍入）。
- 每段独立重算（实机 reported vs 由返回Bezier/t重算）：
  - HVGC -20：seg1 rise **+0.132873535**（独立0.132869124）/ slope **0.00103543384**（0.0010353995）/ chord3d125.000069；seg2 rise **-0.007873535**（-0.007869124）/ slope **6.13555239e-05**（6.13211478e-05）/ chord3d125.0。t14旧bug rise+15.133/-15.008、slope0.1179/0.1170数量级错误消失。两段planar各128.326431≤180。
  - LVGC -15：seg1 rise0.01965332/slope0.00024416775（独立0.019662042/0.0002442761）chord77.73242；seg2 rise0.01763916/slope0.000219144349（独立0.017637958/0.0002191294）chord80.04558；两段80.49106≤90。旧bug slope0.1370/0.1365消失。
  - HVGC -30：seg1/2 rise各0.0625/slope0.000625（独立0.0625375→0.000625375、0.0624625→0.000624625，float打印精度内），chord100.000023 each，段各100≤180。
  - HV steep：单段rise10.0678711/slope1.677978（独立10.067900/1.677982774），chord11.7201548，planar6.000002；mainSlope1.677978>1.0005 → predicted仍 `[SteepSlope approx]`, `approxGeometryClear:false,mayAttemptActualBuild:false,blocking:["SteepSlope"]`，未变为native错误。
- 独立dense值与t18参考四例均差<0.0002m（实际打印同到小数点后6位）；maxSegSlope与t18参考差<3e-5（float取整），逐段/总斜率与旧bug相比正确数量级。修复方向、公式与数值全部一致。

### 4.2 e=0 基线不退化（与 t14 旧版实机响应逐字段比较）

`f1_reverify_report.json.e0_baselines`：9个e=0用例如下，每个比较 **27个顶层/嵌套字段**（ok/schema/readOnly/wrote/applyCalled/nativeValidated/detail/input/prefab/endpoints/candidate/segmentation/totals/checks/…/predictedErrorTypes/nativePrecheck/verdict/zeroResidue/warnings/note），**differences=0**，b/c.y逐位不变：

| e=0用例 | total3d 新DLL = t14旧值 | b/c.y不变 |
|---|---|---|
| valid_hv_100m_single_span | 100.020653 | ✓ (610.91748…/611.2246…) |
| valid_lv_80m_single_span | 80.00027 | ✓ |
| valid_hv_300m | 300.043182 | ✓ |
| valid_lv_200m_over_90_span | 200.000183 | ✓ |
| hv_700m_over_single_span | 700.04670 | ✓ |
| overhead_cxcz_ignored_warning | 200.000183 | ✓ |
| valid_hv_detail_summary | 300.043182 | ✓（summary抑制行为同） |
| valid_lv_native_false | 80.00027 | ✓（native=false reason同） |
| reversed_coords_negative_direction_300m | 300.043182 | ✓（rise -5.031006同） |

Dense/独立128弦也验证了e0基线的弧长（§4.1脚本输出）：报告100.020653 vs dense100.020656，80.00027 vs80.000269，300.043182 vs300.043197（参考t18），200.000183 vs200.000182；均128弦近似差以内。

### 4.3 显式节点/吸附端点不回归；合同与 native 边界不变

- 显式节点两个用例用当前真实ID重发：`collision_existing_hv_line_explicit_nodes`（startNode522364:1,endNode522391:1）HTTP200 `explicit-node/explicit-node`，`candidate.curve` b.y615.7792/c.y612.327148与t14旧响应**逐位相同**；`collision_existing_hv_line_free_coords_snap`（free坐标snap-node）同样b/c615.7792/612.327148与旧相同；`explicit_valid_hv_nodes_other_pair`（522364:1→522562:1）b/c611.8016/613.9603与t14旧值逐位相同。三例比较 input(排除重映射node index)、prefab、endpoints(排除remapped entity ID)、candidate、segmentation、totals、predictedErrorTypes、verdict，**differences=0**。显式/吸附端 `elevation:0`仍为节点读取值（不是clamped），`eApplied:false`,`clampedE:null`,`elevationSource:none`未改。
- 31组矩阵：16 HTTP200/15预期4xx（9×422、4×400、1×409、1×404）。Adapted `t19/verify_precheck_outputs.py`（t14独立脚本按新ID/新基线适配）484/484合同/规则检查通过→`precheck_verification.json`（SHA `FA2455E0…6EF6`）：全200 `readOnly:true,wrote:false,applyCalled:false,nativeValidated:false,nativePrecheckAvailable:false,nativePrecheckVerified:false,nativePrecheck.ran:false,errors:[]/tempEdges[]/tempNodes[]`，`verdict.nativeBuildWouldPass:null,nativeRawWouldAllowApply:null,confidence:"approximate-geometry-only"`；predicted全approx；native默认reason=native-geometry-gate-disabled-not-implemented；native=false reason=native-disabled-by-request。
- 其他合同同t14：四类prefab实读值不变；HV300 N2[150,150]、HV700 N4[175×4]、LV200 N3[66.667×3]、HVGC/LVGC curved N2；NaN/Inf→400 `BAD_REQUEST`，3m→422 `LENGTH_TOO_SHORT`，2000m→422 `LENGTH_TOO_LONG`，LVGC默认e0/HV e20→422 `ENDPOINT_ELEVATION_OUT_OF_PREFAB_RANGE`，HVGC e=-40→clamp-30并带 `E_CLAMPED_BY_BRIDGE_START/END`+`BRIDGE_ELEVATION_CLAMP_LIMITS_PREFAB_RANGE`+native warning；overhead cx/cz ignored warning；summary detail抑制segments/conflicts/checks且保留totals/verdict；错version（522364:2）→409 `NODE_VERSION_MISMATCH` current522364:1；缺节点→404；低层节点76691:1配HV→422 `ENDPOINT_LAYER_INCOMPATIBLE`；同端点→422 `SAME_ENDPOINT`；Marker/Tram/wrongcase→422 `UNSUPPORTED_PREFAB`。
- Overlap近似仍工作：真实HV节点522364:1→522391:1显式/自由snap两模式冲突3条当前真实既有HV线 `472632:1,472775:1,472830:1`（`t19/pre_power_grid.json` lines存在）、kind existing-edge、gap-30、approx→predicted OverlapExisting approx；另一对522364→522562 9条。仅近似提示，未实际建线；不声称native parity。
- **未验证边界保持不变**：native Validators/ApplyMode.Clear/Temp/CutCourse未调用；`nativeValidated=false`、`nativeBuildWouldPass=null`、errors空是设计边界；冲突仅平面粗扫，主坡度只端点近似；本次未重新做native/build实际验收（任务禁止）。

## 5. 只读零写与 t11 必要回归

预检前后（frame10406205 paused=true）9个只读探针逐字节相同：

| 探针 | SHA-256（pre=post） |
|---|---|
| `/state` | `D2EFFC4BE4B3F1A1E6A9D56AA848B4008B83DD3088638CFC4343A7500EA4CF4E` |
| `/rail/graph` | `36964947594B10C9A73AA293E44D1BAB04B56252DE7B281B430B753A23421BD5`（281边/282点/1组件） |
| `/rail/snap/candidates` | `2C585A306A59E50DFB5B4424783F6C380F892CE726128A9DED6D57530EC4D32D` |
| `/power/grid` | `9019B0F85997FC6C83037CF9A624CE5EECE1B40596566035CE28EDD8C8EDA072`（lines290） |
| `/build/tools/status` | `D89492C3E04D1AFDB5C4C772DC21757F5D65877CC6A2B2F14C48582F7E01D5E6`（四工具Idle/active false/watchdog0） |
| `/city/roads?query=voltage&limit=500` | `2D65FF9F3E8FAEB3E480D53A5ABC170972064712677E058EA106793AC2C46F8D` |
| `/city/services` | `380172164A955F6E532ED40B58710E2BF6B179ACE988140CD874C9C586EE64DE` |
| `/city/notifications` | `E9B5BF8C1760E239A82707B5467CED875BB9D5F2CD63A890CAFC2C3FF6CB9FDB` |
| `/tram/census` | `95548AF916F3D430…`（同pre/post） |

工具全Idle无Temp残留；未发任何 build/connect/apply/move/toggle/save写路由（本轮唯一POST为只读 `/power/line/precheck`×31与只读探测 `/rail/node/move/undo {}`）。t11加固只做必要只读回归：新DLL重新载入PRE后内存journal已清，`POST /rail/node/move/undo {}` → HTTP404 `JOURNAL_NOT_FOUND` `entries:0,states:[],journalEpoch:4,journalClearCount:4,lastClearedReason:"game_loading_complete:LoadGame:Game",clearedOnGameLoad:true,dryRun:true,realUndoPerformed:false`（`t19/t11_undo_noargs_after_load.json`）。未重复破坏性move/undo smoke（按任务不需重复；t11此前实机PASS记录仍适用，新构建仅Precheck一文件变化）。

## 6. 并发漂移边界（非本轮修改，如实披露）

验收开始时冻结的是 t18 完成后的工作树（§1）。验收测试结束后（约14:23）复核发现 **另一个并发任务 t20（bridge-mod-engineer，in_progress：Mod适配器契约）在我们冻结/构建之后修改了其它共享文件**：`RequestHandlers.cs` mtime14:22:26 now SHA `A3CF8E9F…EE97`（冻结72DBA3…）；`HttpBridgeServer.cs` mtime14:22:26 now `5A4470C7…E70`；`CS2MCP.Bridge.csproj` mtime14:20:16 now `FC761C49…423`，并新增未跟踪 `RequestHandlers.ModContracts.cs`、`mod-adapter-manifest-v1.json`。详细 `t19/post_freeze_drift_observed.json`。

- 本报告绑定并实机验证的是 **冻结 t18 快照构建产物 `F13D99AA…5CD3`**（build14:17:33、部署、PID38072运行中的哈希一致）；`Precheck.cs EAE32D…`、`Move.cs FF9F…`、`RailSurgeon.cs`、`Census.cs`、`BridgeSystem.cs` 在结束时仍与冻结相同，t20未改它们。
- 因此 live F13D **不包含** t20 的 `/mods/contracts` 新改动；t20 新工作树的新哈希/构建/回归由 t20/后续验收负责，不在本报告PASS范围。未用漂移后的工作树重新构建或替代已部署产物。
- 无任何rail-verifier写源码行为：本轮仅在 `evidence/rail-surgeon-t19*` 写证据/备份，并用授权流程写游戏PRE/部署已审artifact。

## 7. 回滚与证据

- **回滚到部署前 t13构建（带F1，仅环境回滚）**：`t19-backup` DLL `2A73B0610A25ECFB80BD5CF99651240C1D90FFA3693417CB976DDB6881C79CD3` 1,797,120B / PDB `8641007B…987D` 302,256B，manifest match；正常关游戏→复制回live→正常重启。旧t14-backup/t9-backup/t3-backup仍完好。
- **最终保持已验证修复版 live**：DLL `F13D99AA9CA63D96586BC8F25D1353EC88CD2E9DB5F6C254DAEA1BA57F9C5CD3` 1,797,632B；PDB `C699451E412079D5CD05D63AA9690D0D8C2916643E45632FAD26FA6C2C8E18D4` 302,332B。PID38072 Responding，paused true frame10406205，主PRE `User/<redacted-save-id>`原轨道值未移动；未删除任何备份/存档。
- 证据索引（`t19/`）：`frozen_hashes.json`,`t19-build.log`,`deployment.txt`,`close_game.txt`,`relaunch.txt`,`pre_save_verified.json`,`pre_state.json`,`pre_baseline_state.json`,`pre_ping.json`,`post_restart_game_saves.json`；`pre_*/post_*` 9探针；`t11_undo_noargs_after_load.json`；`run_precheck_cases.py`,`precheck/*.json`×31+`summary.json`,`precheck_matrix_output.txt`；`verify_precheck_outputs.py`,`precheck_verification.json`（484/484）；`verify_f1_t19.py`,`f1_reverify_report.json`（0 failures）,`f1_reverify_output.txt`；`post_freeze_drift_observed.json`。关键原始响应SHA：HVGC-20 `561810FA…97FA`、LVGC-15 `275E7BC1…2FC7`、HVGC-30 `6B13C19A…E42E`、HV steep `0FB3DB2C…DC3C`；pre/post graph `36964947…1BD5`；pre/post power grid `9019B0F8…A072`。
