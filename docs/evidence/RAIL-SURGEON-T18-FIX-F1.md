<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T18-FIX-F1.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T18-FIX-F1.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t18 — 修复 F1：电网建线预检自由端高程未参与 Bezier 手柄插值

- 任务：t18（repair，t14 验证报告 F1 阻断 finding）
- 执行者：bridge-mod-engineer
- attempt_id：f24fb851-967c-4ea8-b554-179f5cdadea9
- 日期：2026-12-23（Asia/Shanghai）
- 结论：F1 已修复；`SkipDeploy` 构建 exit 0 / 0 warning / 0 error；编译产物 helper 自测与独立 Python 公式核对全部 PASS。**未部署、未重启/重载游戏、未向 live 桥发任何 HTTP 请求、未尝试 native Apply/建线。** live 仍为 t13 构建 `2A73…9CD3`，留给 verifier 部署复验。

## 1. 根因与修复（仅改 `RequestHandlers.PowerGrid.Precheck.cs`）

真实桥接 `/build/road/connect`（`RequestHandlers.Roads.cs` ConnectRoad）：
- L59–68：free 端 `start.Elevation = clamp(e,-30,60)` 或 `end.Elevation = ...`，随后 `start.Position.y += start.Elevation`；snap/explicit 端 Elevation 来自 Node/Curve Elevation。
- L95–99：`NetUtils.AdjustPosition(...)` 后 `bezier.b.y += math.lerp(start.Elevation,end.Elevation,1/3)`、`bezier.c.y += math.lerp(start.Elevation,end.Elevation,2/3)`，最后 `a=start.Position,d=end.Position`。

t13 缺陷：`PowerPrecheckResolveCoord` free 分支只做 `ep.Position.y += clamped`，未更新 `ep.Elevation`（保持 ResolveBuildEnd 的 terrain baseline 0），导致 L848–849 的 lerp 实际加 0；a/d 正确、b/c.y 留在接近地表，3D 长度/分段 rise/slope/maxSlope/响应 endpoints.elevation 全部系统性错误。

修复内容：

1. `PowerPrecheckResolveCoord` free 分支（原 L243–251）在 `ep.Position.y += clamped` 后新增：
   ```csharp
   // t18 F1: mirror ConnectRoad exactly. For a free endpoint ConnectRoad sets
   // start/end.Elevation = clamp(e, -30, 60) AND adds that value to Position.y; the
   // same Elevation is then used for the b.y/c.y lerp after NetUtils.AdjustPosition.
   ep.Elevation = clamped;
   ```
   因此 free 端 `ep.Position.y` 与 `ep.Elevation` 使用同一个 clamped 值；响应 `endpoints.*.elevation` 也变为最终 lerp 用的值（不再与 `clampedE:-20,eApplied:true` 矛盾地显示 0）。snap-node / snap-segment / explicit-node 分支未改：Elevation 仍来自 Node/Curve/Elevation（或 0），`e` 仍被忽略并 warning。
2. 把 AdjustPosition 后的手柄高程插值抽成纯函数并由 handler 调用（替换原内联两行）：
   ```csharp
   private static Bezier4x3 PowerPrecheckApplyEndpointElevation(Bezier4x3 adjusted, float startElevation, float endElevation)
   {
       Bezier4x3 result = adjusted;
       result.b.y += math.lerp(startElevation, endElevation, 1f / 3f);
       result.c.y += math.lerp(startElevation, endElevation, 2f / 3f);
       return result;
   }
   ```
   handler：`bezier = PowerPrecheckApplyEndpointElevation(bezier, start.Elevation, end.Elevation); bezier.a = start.Position; bezier.d = end.Position;`。后续所有采样/3D 积分/分段 rise/slope/maxSegmentSlope/conflict 平面采样均使用修正后的 `bezier`。
3. 其他逻辑未变：prefab/参数/错误码、ResolveBuildEnd、StraightEdges、候选曲线构造、nativeValidated=false 等全部保持；新文件仍零写 API（`SetComponentData/AddComponent/CreateEntity/DestroyEntity/TryQueue/ApplyMode.Apply` 计数全 0）。

最终文件：`RequestHandlers.PowerGrid.Precheck.cs` **1,247 行 / 72,464 B / SHA-256 `EAE32D502628D839E22707D05ADE98B67076838E1DB2CAE2E5657C766308C4F4`**。只改此源文件；`RequestHandlers.cs`、`HttpBridgeServer.cs` 等未动。

## 2. F1 回归核对（t14 捕获的真实基线 → 修正公式）

证据来源：`cs2-feasibility/evidence/rail-surgeon-t14/precheck/*.json` 是 t14 在旧 t13 构建（live `2A73…`，带 F1）上对真实游戏世界得到的 200 响应。旧构建中 free 端 Elevation 始终 0（lerp 加 0），所以其 `candidate.curve` 就是 **AdjustPosition 后、lerp 前**的 Bezier，而 a/d/endpoints.position 已是加上 clamped e 后的最终位置。t18 以此为输入，用新编译产物中的 `PowerPrecheckApplyEndpointElevation` 施加正确 clamped Elevation 的 lerp，独立用纯 Python 三次 Bezier 公式（dense 200,000 点 3D 积分 + 128 点平面累积弧长切片，标准公式非调用 C#）核对。

### 2.1 编译产物 helper 结果（`rail-surgeon-t18-selftest.log`，DLL SHA-256 `F13D99AA…5CD3`）

| 用例 | clamped e1,e2 | 基线 b.y / c.y（旧 bug） | 编译 helper 修正后 b.y / c.y | t14 期望 b.y / c.y | 结果 |
|---|---|---|---|---|---|
| `valid_hvgc_curved_e-20`（HVGC curved） | −20, −20 | 617.8013 / 617.655151 | **597.8012695 / 597.6551514** | ~597.8013 / ~597.6552 | PASS |
| `valid_lvgc_curved_e-15`（LVGC curved） | −15, −15 | 617.478149 / 617.7156 | **602.4781494 / 602.7155762** | ~602.4781 / ~602.7156 | PASS |
| `hvgc_e-40_clamped_by_bridge_valid_native_range`（HVGC 直，e=−40→−30） | −30, −30 | 617.7075 / 617.5614 | **587.7075195 / 587.5614014** | ~587.7075 / ~587.5614 | PASS |
| `steep_6m_e0_to_e10`（HV 架空，e1=0,e2=10） | 0, 10 | 610.1301 / 610.2372 | **613.4634399 / 616.9038696** | old + lerp(0,10,1/3)=613.4634333 / old + lerp(0,10,2/3)=616.9038667 | PASS |
| `valid_hv_100m_single_span`（HV 架空 e=0 基线） | 0, 0 | 610.91748 / 611.224609 | 610.9174805 / 611.2246094（不变） | 基线不变 | PASS |
| `valid_lv_80m_single_span`（LV 架空 e=0 基线） | 0, 0 | 617.536743 / 617.367249 | 617.5367432 / 617.3672485（不变） | 基线不变 | PASS |
| `valid_hv_100m_single_span` **SYNTHETIC helper check**：HV 架空两端 e=10（在捕获的 e=0 基线几何上仅施加 helper） | 10, 10 | 610.91748 / 611.224609 | 620.9174805 / 621.2246094（各 +10） | old + lerp(10,10)=old+10 | PASS |

说明：t14 实际捕获过的 HV 架空非零 e 用例为 `steep_6m_e0_to_e10`（e1=0,e2=10）；表中 HV 架空两端 e=10 是额外对编译 helper 的合成公式检查（不是新实机响应），验证统一两端抬高时 b/c 各加 10 m 的 lerp 行为。e=0 的 HV/LV 架空基线保持不变；短坡用例修正后 total3d 从报告 12.7999 变为独立计算 11.7203（因为 b/c 不再留在地表附近而是被抬到端点高度之间），mainSlope 仍约 1.678>1.0005 → `SteepSlope` approx 结论不变。

### 2.2 独立 Python 公式核对（`rail-surgeon-t18/verify_f1.py` → `rail-surgeon-t18/independent-verify.log`）

修正 Bezier：`b.y += lerp(e1c,e2c,1/3)`、`c.y += lerp(e1c,e2c,2/3)`，a/d 为最终端点位置；纯 Python 标准三次 Bezier 采样 dense=200,000 计算 3D 弧长；按 handler 同样的 128 点平面累积弧长等分公式计算分段与斜率（N=ceil((planar−0.16)/spanCap)）。

| 用例 | 修正 b.y / c.y | 独立 total3d | t14 期望 total3d | planar | N | 独立 maxSegmentSlope | t14 期望 maxSegSlope | 结果 |
|---|---|---|---|---|---|---|---|---|
| HVGC curved e=−20 | 597.801300 / 597.655151 | **256.654580** | ~256.655 | 256.652871 | 2 | **0.001035** | ~0.00104 | PASS |
| LVGC curved e=−15 | 602.478149 / 602.715600 | **160.982871** | ~160.983 | 160.982154 | 2 | **0.000244** | ~0.00024 | PASS |
| HVGC e=−40→clamp −30 | 587.707500 / 587.561400 | **200.000079** | ~200.0 | 200.000000 | 2 | **0.000625** | ~0.00063 | PASS |
| HV 架空 e1=0,e2=10 (`steep_6m_e0_to_e10`) | 613.463433 / 616.903867 | **11.720330** | （无 t14 方向，lerp 公式核对 b/c） | 6.000000 | 1 | 1.677983 | — | PASS |

分段细节（独立日志）：

- HVGC curved −20：seg1 planar=128.326435，rise=+0.132869，slope=0.001035，chord3d=125.000079；seg2 planar=128.326435，rise=−0.007869，slope=0.000061，chord3d=125.000016。（旧报告 rise +15.133/−15.008、slope 0.1179/0.1170 的数量级错误消失。）
- LVGC curved −15：seg1 planar=80.491077，rise=+0.019662，slope=0.000244，chord3d=77.732550；seg2 planar=80.491077，rise=+0.017638，slope=0.000219，chord3d=80.045484。
- HVGC −40→−30：seg1/2 planar=100.0，rise=+0.062537/+0.062463，slope=0.000625 各，chord3d=100.000020 各。
- HV steep e0→e10：seg1 planar=6.000000，rise=+10.067900，slope=1.677983，chord3d=11.720180。

e=0 基线独立核对（lerp 加 0，b/c 字节不变，独立 3D 积分与旧报告 total3d 一致）：

| 用例 | e | 基线报告 total3d | 独立 total3d | b/c unchanged | 结果 |
|---|---|---|---|---|---|
| `valid_hv_100m_single_span` | 0,0 | 100.020653 | 100.020656 | True | PASS |
| `valid_hv_300m` | 0,0 | 300.043182 | 300.043197 | True | PASS |
| `valid_lv_80m_single_span` | 0,0 | 80.000270 | 80.000269 | True | PASS |
| `valid_lv_200m_over_90_span` | 0,0 | 200.000183 | 200.000182 | True | PASS |

`verify_f1.py` 的总体输出：`OVERALL: PASS`，exit 0。

### 2.3 显式节点端点非回归

- `PowerPrecheckResolveExplicitNode` 未改：仍读 `Node.m_Position`、`Elevation` 均值 `(x+y)*0.5` 作为 `ep.Elevation`，`e` 仍不应用只 warning；新增的 `ep.Elevation = clamped` 仅在 `if (be.Entity.Equals(Entity.Null))` free 分支内。
- 抽出 helper 的公式与旧内联 `b.y += lerp(start.Elevation,end.Elevation,1/3); c.y += lerp(...,2/3)` 完全一致。反射自测对 t14 捕获的 `explicit_valid_hv_nodes_other_pair`（explicit-node/explicit-node，记录 node elevations 0/0，报告 b.y=611.8016,c.y=613.9603）先还原 pre-lerp 再调用编译 helper，得到 b.y=611.8015747,c.y=613.9603271（与报告浮点打印精度内一致，unchanged=True）。非零 node Elevation 路径公式未变（helper 对任意 start/end elevation 的 lerp 即旧内联两行）；census/rail 等其它路由未动。

## 3. 构建与自测证据

- 构建命令：`dotnet build cs2-comayor/bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj -p:SkipDeploy=true`（SDK 8.0.428 `<user-home>\.dotnet\dotnet.exe`）。
- 结果：**exit 0，0 个警告，0 个错误**。日志 `rail-surgeon-t18-build.log`。
- 产物：`bin/Debug/CS2MCP.dll` **1,797,632 B**，2026-12-23T14:13:03，SHA-256 `F13D99AA9CA63D96586BC8F25D1353EC88CD2E9DB5F6C254DAEA1BA57F9C5CD3`；PDB 同步。**未复制到 Mods。**
- live Mod 仍为 t13 构建：DLL `2A73B0610A25ECFB80BD5CF99651240C1D90FFA3693417CB976DDB6881C79CD3`（1,797,120 B，2026-12-23T13:52:13），PDB `8641007B08FAFB70BF3FFAC8254BA6020B8A2E3BAAD1A3BFFB4ADB28DA44987D`；未部署、未重启。
- 自测文件：
  - `rail-surgeon-t18-selftest.log`：反射加载最终 Debug DLL（sha256 前缀 F13D99AA…），调用编译后的 `PowerPrecheckApplyEndpointElevation` 检查上面 7 个 helper 用例 + explicit-node 复原；输出 `OVERALL: PASS`。
  - `rail-surgeon-t18/independent-verify.log`：独立 Python 公式 dense 积分/分段重算；输出 `OVERALL: PASS`，exit 0。
- 源码审计：新文件写/工具 token 仍全 0（`SetComponentData/AddComponent/CreateEntity/DestroyEntity/TryQueue/ApplyMode.Apply` = 0）；仅只读访问与算术。

## 4. 未做 / 运行时边界

- **未部署**新 Debug DLL/PDB；未重启/重载游戏或 Mod；**本轮未向 live 桥发任何 HTTP 请求**（未调用旧/新 precheck，未调用 apply/build/connect，未尝试 native Apply）。
- 由于 live 仍运行带 F1 的 t13 DLL，新 handler 的真实 HTTP 响应尚未实机采集；上述回归是把 t14 在真实世界捕获的端点/AdjustPosition 后基线输入修正公式后的编译 helper 与独立数学核对，验证了修复后的计算链（free Elevation→helper→Bezier→响应字段由 handler 使用同一 helper）。**需要 verifier 部署 `F13D99AA…5CD3` 后重跑只读 precheck 复验**：
  1. 对同一组用例（`valid_hvgc_curved_e-20`、`valid_lvgc_curved_e-15`、`hvgc_e-40_clamped_by_bridge_valid_native_range`、`steep_6m_e0_to_e10`、e=0 基线如 `valid_hv_100m_single_span`/`valid_lv_80m_single_span`）POST `/power/line/precheck`（只读、无 apply）；期望 new response `candidate.curve.b.y/c.y`≈表中修正值，`candidate.total3dLengthMeters`≈256.655/160.983/200.000/11.7203、`maxSegmentSlopeRatio`≈0.001035/0.000244/0.000625/1.677983，segments rise/slope 与独立日志一致（实机 float 舍入容差 ~1e-3 m / ~1e-4 3D/斜率）。注意实机地形/AdjustPosition 应产生与 t14 相同基线（同一暂停存档），若世界/坐标不同数值会变但应等于修正公式计算值。
  2. e=0 基线响应应与 t14 报告逐字段一致（total3d 100.02065/80.00027 等）。
  3. 响应 endpoints.start/end.elevation 对 free 端现在等于 clampedE（-20/-15/-30/0 或 10），不再为 0；e=10 的 HV 架空请求若两端都设 e=10，应观察到 b/c 相对同基线各抬高 10 m、total3d 应等于相应修正积分（本报告仅对编译 helper 做了合成两端 e=10 检查，未拿到真实两端 e=10 的 AdjustPosition 后基线；实机可补测记录）。
  4. explicit-node 用例与 t14 一致；nativeValidated/ran/errors 边界不变；前后只读基线哈希/工具 Idle 无残留。
- 不声称：本修复不改 nativeValidated=false；不声称几何近似等同原生 ValidationHelpers；未重新实机验证整个 t13 矩阵，仅 F1 修复与数值回归。

## 5. 证据文件

- `cs2-feasibility/evidence/RAIL-SURGEON-T18-FIX-F1.md`（本文件）
- `cs2-feasibility/evidence/rail-surgeon-t18-build.log`
- `cs2-feasibility/evidence/rail-surgeon-t18-selftest.log`（编译 helper 反射回归）
- `cs2-feasibility/evidence/rail-surgeon-t18/verify_f1.py`、`independent-verify.log`（独立 Python 公式/积分/分段重算）
- 输入基线沿用 `cs2-feasibility/evidence/rail-surgeon-t14/precheck/*.json`（未修改 t14 证据）
