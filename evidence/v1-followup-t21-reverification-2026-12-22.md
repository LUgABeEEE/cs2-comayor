# t21 修复复核证据（t22 / verifier）：V1-F1 / V1-F2 / V1-F3 针对性复核

> 对象：t21（platform-engineer）对 t19 验收 3 条 Low 的源码修复：`FreightProbe.cs`（V1-F1 反向可达 + V1-F2 字段输出）、`Freight.cs`（V1-F2 真实计数）、`Services.cs`（V1-F3 excluded 子集）；t21 同步更新 `docs/V1-FOLLOWUP-IMPLEMENTATION.md` 与 `evidence/t18-followup-build.log`。
> 方式：等 t21 `completed` 后，独立 `SkipDeploy=true` Release 重建并核对哈希/部署 DLL/游戏进程；按源码逐项静态复核；复制 t19 模型为独立 `verify_t18_model_t22.py` 并按 t21 修复后的规则更新断言后重跑（保留 t19 原始脚本/输出不变）；复跑 t21 自带自检脚本作交叉核对；核对 V1 文档与实际代码/构建日志；确认范围、只读安全与无回归。
> 结论：**V1-F1、V1-F2、V1-F3 均已修复并经独立验证关闭；独立重建 0 警告 / 0 错误，产物哈希与 t21 报告一致；运行中部署 DLL（t11 850,944 B）与游戏进程未变；无 blocker、无 medium、无新 Low。** t21/t22 全程未部署、未写游戏、**未向实时桥发任何请求**。修复仍只存在于源码/仓库构建与离线规则模型中，尚未在 Unity 运行时执行；部署需另行批准并完成只读冒烟（见 §6）。

---

## 1. 环境与快照

| 项 | 值 |
|---|---|
| 时间窗口 | 2026-12-22 02:02–02:13（Asia/Shanghai）；t21 于 02:07:42 `completed`，其后运行全部验证 |
| 环境 | Windows 11 专业版（NT 10.0.26300.0）、Python 3.13.9、.NET SDK 8.0.428（`<user-home>\.dotnet\dotnet.exe`）、工作目录 `<repo>` |
| git 基线 | `HEAD = 04a4e34`（t11 基线；t18+t21 均为工作树改动） |
| 运行中游戏 | `Cities2` **PID 7460**，启动 **2026-12-22 00:52:59**，`Responding=True`；本轮重建前后 PID/启动时间不变（t21/t22 未重启） |
| 运行中部署 DLL（未动） | `%LOCALAPPDATA%Low\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll`：**850,944 B / mtime 2026-12-22 00:08:41 / SHA-256 `c856662009540a4caed27e8fd67d72e56cf436ef20e6b5dbda603b2352e21162`**（t11 构建）；同目录 `CS2MCP.pdb` 128,416 B / 00:08:41；本轮前后一致 |
| 仓库构建产物 | t21 交付产物（verifier 重建前）：`bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll` **1,026,048 B / mtime 2026-12-22 02:05:57 / SHA-256 `0fe44c2bb870baa16e5227db16ec9ae9adfc0494c0935def4c987912615a321d`**；独立重建后 mtime 02:09:24、**哈希完全相同**（确定性） |
| 本轮 live 访问 | **0 请求**（t22 未访问 `127.0.0.1:8642`；t21 报告其亦为 0 实时调用）；无 POST/暂停/改速/存档/部署/重启 |

**t21 变更文件与 SHA-256（快照）**

| 文件 | 大小 / 行数 | SHA-256 | 相对 t19 |
|---|---|---|---|
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.FreightProbe.cs` | 55,976 B / 911 行 | `96d62f330b4c7972544c18c3967ee90840058d79d37415682085e50af25b0c5f` | 改（t19 `0c4b404c…`，54,929 B / 899 行） |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Freight.cs` | 36,846 B / 669 行 | `10906189565ca36e4c04559c93bac98f45dc2e219ff4ce20fa2bc59ff2036744` | 改（t19 `5a06d7c7…`，36,339 B / 663 行） |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Services.cs` | 54,804 B / 876 行 | `b855d6d3c931ac32c161005b096097e28eb88a4e56896250677c7e7e52873403` | 改（t19 `26fec320…`，52,332 B / 848 行） |
| `docs/V1-FOLLOWUP-IMPLEMENTATION.md` | 31,121 B / 109 行 | `bc41608f70439e185421725e6634a75b087a18565d4ffdf12b4fcbeb0c91bd61` | 改（t19 `fe3026b2…`，97 行） |
| `evidence/t18-followup-build.log` | 8,256 B / 93 行 | `64f598203afd96a42e0b6db7c4a94c1eea64cbee93c4c8ec7cf7c84c2cb588dd` | 追加 t21 小节 |
| `evidence/t21_regression_check.py`（t21 新增） | 29,015 B | `d506c003fb8aef88dddb15c26b167211c1b3d9498aa0493cd83c6ac2ab37c26e` | 新 |
| `evidence/t21-regression-check-output.txt`（t21 新增） | 8,833 B | `643b8c145a3d2dedb59f3152942ed0523d29f51f0749d645c0f33b92d3c28e38` | 新 |
| `evidence/verify_t18_model_t22.py`（本轮新增） | 45,130 B | `c031c79da0c962bc6c8460571ebae147b96169818c90af56f74827831d769a75` | verifier 独立更新模型 |
| `evidence/t22_model_output.txt`（本轮新增） | 7,598 B | `c2ecb359b9786c40459613ff81dbda19f2a0783f95ab8ac5eb6722657cf29a1c` | 本轮模型输出 |

**未改文件（相对 t19 快照哈希一致）**：`Industry.cs` `4f42cb49…6172`（55,532 B）；`RequestHandlers.cs` `26d7efe9…8aef`；`RequestHandlers.Diagnostics.cs` `a97b07f4…6efa`；`RequestHandlers.Diagnostics.Utility.cs` `ef920b6d…131ca`；`docs/DIAGNOSTICS-IMPLEMENTATION.md`、`docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`、helpers/tests 未改（02:02:30 以来修改文件仅上表 3 个 C# + V1 说明 + 构建日志 + t21 两个新证据；本轮 verifier 仅新增 `verify_t18_model_t22.py`、`t22_model_output.txt` 与本报告）。t19 的 `verify_t18_model.py`（`0141d2e8…`）与 `verify_t18_model_output.txt`（`9d64f9c5…`）保持原样未动。顶层 `docs/PLAYBOOK.md`、`README.md`、`ROADMAP.md`、`helpers/README.md` 由 t23（docs-playbook，t22 进行期间仍在同步）更新，不在 t21 `changedPaths` 内；本报告只核对 t21 负责的 `docs/V1-FOLLOWUP-IMPLEMENTATION.md`。

---

## 2. 命令与结果

### 2.1 独立 Release 重建（SkipDeploy）

```powershell
cd "<repo>"
& "<user-home>\.dotnet\dotnet.exe" build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental
```

- **exit 0**；输出 `CS2MCP.Bridge -> ...\bin\Release\CS2MCP.dll`、`已成功生成。 0 个警告 / 0 个错误`（`已用时间 00:00:02.33`；总耗时 2.54 s）。
- **产物哈希与 t21 报告一致**：重建前 `bin\Release\CS2MCP.dll` = 1,026,048 B / 02:05:57 / SHA-256 `0fe44c2b…a321d`（与 t21 报告及 `evidence/t18-followup-build.log` t21 小节完全一致）；独立重建后 1,026,048 B / 02:09:24 / SHA-256 **仍为 `0fe44c2b…a321d`**（字节级可复现）。
- **未部署/未重启**：构建前后运行中 `Mods\CS2MCP\CS2MCP.dll` 均 850,944 B / 00:08:41 / `c8566620…1162`；`Cities2` 仍 PID 7460 / 启动 00:52:59 / Responding=True；模组目录仅 `CS2MCP.dll`+`CS2MCP.pdb`。`SkipDeploy=true` 不复制任何文件；本轮只刷新仓库 `bin/Release` 的 mtime（哈希不变）。

### 2.2 独立模型复算（t22 更新断言）

```powershell
python -B evidence\verify_t18_model_t22.py
```

**exit 0；`SUMMARY: checks 33 total, 33 passed, 0 failed; observations 0`**；输出保存于 [`t22_model_output.txt`](t22_model_output.txt)。脚本由 t19 模型复制后按 t21 修复后的代码逐句更新（不导入实现/测试，无网络），保留 t19 原脚本与输出作历史对照。

| 组 | 检查数 | 结果 |
|---|---|---|
| Services staffed 子集 / excluded（V1-F3） | 5（M-ST-1…5） | 全部通过 |
| Extractor 规则/公式/降级（回归） | 11（M-EX-1…11） | 全部通过（与 t19 相同） |
| Rail 有向可达性（V1-F1） | 10（M-RL-1…10） | 全部通过 |
| `existingCargoTrainLinesInService`（V1-F2） | 7（M-CG-1…7） | 全部通过 |

**Rail 穷举扫描（M-RL-10）**：3 节点边集 + 4 节点链、全部 F/B/T/U 模式、全部有序起终点对，共 **1,368** 例：`true=476, one_way_against_route=262（4 节点链 158）, direction_unknown_edges_on_path=404, line_break_gap=144, switch_no_turn_or_direction_conflict=82, no_nodes=0`；**不变量违约 0**：`true` 仅在有向可达时出现；`one_way_against_route` 仅在 `undirectedConnected && !directedReach && reverseReach` 时出现；`switch_no_turn_or_direction_conflict` 仅在两向均不可达且无未知/非不连通时出现；`null` 仅在节点缺失或未知方向且无反向路径时出现。t19 模型同一旧规则下 `one_way_against_route` 命中 0；t21 修复后独立命中 262。

### 2.3 t21 自带自检交叉核对

```powershell
python -B evidence\t21_regression_check.py
```

**exit 0；`checks 45 total, 45 passed, 0 failed; observations 1`**；输出与 [`t21-regression-check-output.txt`](t21-regression-check-output.txt) 一致（`one_way_against_route hits=32`，4 节点链 576 组穷举 0 违约）。该脚本为 t21 实现方自检，仅作交叉核对；验收结论以 §2.1–2.2 的独立构建/独立模型与 §3 静态复核为准。

---

## 3. 逐项复核矩阵

### 3.1 V1-F1 — `one_way_against_route` 分支不可达 → **已修复**

| 检查 | 证据与结论 |
|---|---|
| `inArcs` 移除 | 全文件 grep `\binArcs\b` 在 `FreightProbe.cs` **0 次**（`Freight.cs` 0 次）；`DiagProbePair` 签名（`:760`）仅接收 `outArcs`；`outArcs` 构造（`:384-398`）保持 `Forward → Start→End`、`Backward → End→Start`、`DirectionUnknown/Null 节点跳过` 不变；并查集仍含全部边（`:399+`） |
| 反向可达逻辑 | `FreightProbe.cs:813-827`：从 **目标节点集 `tn` 沿 `outArcs`** 做 BFS，遇到 `sn` 即 `reverseReach=true`（等价于存在 target→source 有向路径）；注释明确说明旧 `inArcs` 从 `tn` 出发等价于前向可达（即旧 bug）。`:828-842` 分支顺序：`reverseReach → false + one_way_against_route`；否则 `startUnknown||targetUnknown → null + direction_unknown_edges_on_path`；否则 `false + switch_no_turn_or_direction_conflict`；`:845` 非 true 追加 `native_unknown`；`:851` `one_way_against_route` blocker 仍为 `hypothesis`；`:862-871` `confidence:"graph-heuristic-not-native-pathfinder"`、`nativePathfind:false`、note 未变 |
| 独立模型 | **M-RL-2**：A→B→C 前向链，pair C→A → `reachable=False, reasons=['one_way_against_route','native_unknown']`，`reverseReach=True`，**不再**出现 `switch_no_turn_or_direction_conflict`。**M-RL-7**（t19 最小复现）：单条 A→B，pair B→A → `False + ['one_way_against_route','native_unknown']`。**M-RL-4**：Invert-only（B→A、C→B），A→C → `False + one_way_against_route`。 |
| 其它语义未退化 | **M-RL-1** 正向链 A→C `true, hops=2`；**M-RL-3** Twoway C→A `true, hops=2`；**M-RL-4** Invert C→A `true, hops=2`；**M-RL-5** 不连通 A→D 仍 `false + line_break_gap`；**M-RL-6** 未知方向边 A-B + B→C，A→C 仍 `null + direction_unknown_edges_on_path`；**M-RL-8** 真正两向都不通的 sink（X→A、X→B，pair A→B）仍 `false + switch_no_turn_or_direction_conflict`（该 reason 未被误删）；**M-RL-9** 反向路径存在且站点邻边未知时仍按代码顺序先判 `one_way_against_route`；**M-RL-10** 1,368 例 0 违约 |
| 结论 | **V1-F1 关闭（fixed & independently re-verified）**；仅前向有向路径存在时才 `reachable:true` 的安全语义保持不变；仍为 heuristic，非原生寻路，需部署后实测 |

### 3.2 V1-F2 — `existingCargoTrainLinesInService` 硬编码 0 → **已修复**

| 检查 | 证据与结论 |
|---|---|
| 数据来源 | `Freight.cs:144-167`：仅当 `linesJson["lines"] is JArray`（`linesArrayPresent`）时遍历 `lines` 中 `isCargo` 为真的行（`DiagTryGetBool`），按 `type` 字符串累计到 `cargoRouteCounts`（初始化 `train/ship/airplane=0`）；`existingCargoTrainLines = linesArrayPresent && cargoRouteCounts.TryGetValue("train", out knownTrainCargoLines) ? knownTrainCargoLines : null`（`int?`）。`:297` 将其传入 `DiagBuildRailProbe(..., existingCargoTrainLines)`；`:326` `existingCargoRoutes.counts` 同源。若 `/transit/lines` 非 200/无 JSON 则 handler 早先返回 503（`:101-104`），不会走到 probe。 |
| 输出字段 | `FreightProbe.cs:243` 签名接收 `int? existingCargoTrainLines`；`:559` `existingCargoTrainLinesInService = existingCargoTrainLines`（**无字面量 0 硬编码**；grep `["existingCargoTrainLinesInService"] = 0` 命中 0）；`:560-565` `existingCargoTrainLinesSource`（有值时来源说明，否则 null）与 `existingCargoTrainLinesUnavailableReason`（null 时说明“无 parseable lines 数组，unknown，never fabricated 0”，有值时 null）；`:566-574` `nativePathInfo.available=false` 且 `reason` 按 `==0` / `>0` / null 三分支动态说明（不读/不调原生 PathfindSetupSystem/ApplyMode）。 |
| 独立模型 | **M-CG-1**：`lines` 存在、2 条 cargo ship + 1 条非 cargo train、0 条 cargo train → `value=0`、`source` 非空、`unavailableReason=null`、`counts={train:0,ship:2,airplane:0}`、native reason 为“no existing cargo train line…”。**M-CG-2**：2 条 cargo train（+1 ship）→ `value=2`。**M-CG-3**：3 条 cargo train（+1 airplane）→ `value=3`。**M-CG-4**：无 `lines` 数组 → `value=null`、`source=null`、`unavailableReason` 非空、native reason 为“count is unavailable…”。**M-CG-5**：`lines:null` → `null`+原因。**M-CG-6**：空 `lines:[]` → `0`（已知空集，有 source、无 unavailable）。**M-CG-7**：字符串 `"true"` 的 isCargo 按 `DiagTryGetBool` 识别为真（值 1）；非对象条目忽略。所有分支 `nativePathInfo.available=false`。 |
| 结论 | **V1-F2 关闭**。文档小差异（Info，非缺陷）：`V1-FOLLOWUP-IMPLEMENTATION.md:64` 写“缺少 `train` 键 → null”，而 `Freight.cs:157` 的 `cargoRouteCounts` 始终初始化 `train` 键，因此经本 handler 该分支实际不可达（仅防御性写法）；`limit 200` 来自 `/transit/lines` 子请求，若未来线数超过 200 会与 `existingCargoRoutes.counts.train` 同源截断——部署后对账时以同一 limit 数据比较。 |

### 3.3 V1-F3 — excluded 列表漏“有 WorkProvider/MaxWorkers 但缺 Employee buffer”的楼 → **已修复**

| 检查 | 证据与结论 |
|---|---|
| 聚合逻辑 | `Services.cs:595-658`：`if (!(b.Employees.HasValue && b.MaxWorkers.HasValue))` 即加入 `staffExcluded`；三种 `reason`（`:614-618`）：有 Employee 缺 MaxWorkers → `missing_WorkProvider_m_MaxWorkers (Employee buffer present: contributes to workers, excluded from the staffed subset)`；有 MaxWorkers 缺 Employee → `missing_Employee_buffer (WorkProvider.m_MaxWorkers present: contributes to maxWorkers denominator, contributes NO workers, never zero-filled)`；两者皆缺 → `missing_Employee_buffer_and_WorkProvider_m_MaxWorkers (no staff data on this building; excluded, never zero-filled)`；条目含 `entity/prefab/kind/hasEmployeeBuffer/employees/hasMaxWorkers/maxWorkers/reason`（`:619-629`）。求和公式不变：workers 仅加有 Employee 的楼、maxWorkers 仅加有 MaxWorkers 的楼（`:597-606`）；`:654-658` 新增 `staffEmployeesOnly/staffMaxWorkersOnly/staffNoData` 计数；`:655` `staffSubsetComplete` 不变。 |
| 输出字段 | `Services.cs:782-795`：`staffCoverage` 含 `buildingsWithStaffData, buildingsWithMaxWorkers, staffMatchedBuildings, buildingsWithEmployeesOnly, buildingsWithMaxWorkersOnly, buildingsWithoutAnyStaffData, totalBuildings, aggregation, excludedStaffSubset, excludedNoWorkplace`（**同一列表的兼容别名**，`:792-793`）+ `excludedNoWorkplaceNote`（`:794` 说明旧名保留、现列全部子集外楼）。旧 `capacity/load/loadPercent/coverageScore/coveredBuildings/uncoveredBuildings` 仍 null、`coverageFlags.capacity/load/coverage=false` 不变。 |
| 独立模型 | **M-ST-1**：t17 deathcare 42 栋（26×20/20、12×10/10、2×18/18、2 ruins 皆缺）→ `workers=676, maxWorkers=676, staffedPercent=100.0, staffMatched=40/40, staffSubsetComplete=true`；`excludedStaffSubset=excludedNoWorkplace` 共 2 条，reason 均为 `missing_Employee_buffer_and_WorkProvider_m_MaxWorkers…`；`noData=2`、`employeesOnly=0`、`maxWorkersOnly=0`；kinds 26/14/2。**M-ST-2**（V1-F3 边界）：楼 A `MaxWorkers=10`、无 Employee + 楼 B `5/5` → `workers=5`（不零填充）、`maxWorkers=15`、`staffedPercent=33.33`、`staffMatched=1`、`staffSubsetComplete=false`、`maxWorkersOnly=1`；`excludedStaffSubset` 恰 1 条：`hasEmployeeBuffer=false, employees=null, hasMaxWorkers=true, maxWorkers=10`，reason 以 `missing_Employee_buffer (` 开头并含 `never zero-filled`；旧别名 `excludedNoWorkplace` 同内容；`buildingsWithStaffData=1` vs `buildingsWithMaxWorkers=2`。**M-ST-3**：仅 Employee 的楼（7，无 MaxWorkers）+ 5/5 → `workers=12, maxWorkers=5, pct=240.0, staffMatched=1, subsetComplete=false, employeesOnly=1`，excluded 恰 1 条 reason `missing_WorkProvider_m_MaxWorkers (` 开头。**M-ST-4**：maxOnly 10 + empOnly 7 + full 5/5 + bothMissing → `workers=12, maxWorkers=15, pct=80.0, staffMatched=1, subsetComplete=false`，excluded 3 条且三种 reason 各一。**M-ST-5**：全无数据 → `workers=maxWorkers=staffedPercent=null`（不是 0）、全部列入（2 条 both-missing）、`subsetComplete=false`。 |
| 文档准确性 | `docs/V1-FOLLOWUP-IMPLEMENTATION.md:5, 69` 已改写为“`excludedStaffSubset[]`（兼容别名 `excludedNoWorkplace` 同内容）列所有 staffed 子集外楼 + 三种精确 reason + 新增计数/别名说明”，并给出与 M-ST-2 一致的边界示例（workers=5/max=15/33.33/…）；`:70` 旧字段仍 null/false 的描述与代码一致；`:91-95` 的修复说明、自检数字（45/45）与 t21 脚本实际输出及本报告独立模型一致。**文档准确。** |
| 结论 | **V1-F3 关闭**；文档与代码/模型一致 |

### 3.4 其它代码未退化 / 只读安全 / 范围

- **未退化**：`Industry.cs` 哈希与 t19 完全一致（`4f42cb49…`），extractor 规则/公式 11 项（M-EX-1…11）全部复跑通过；`RequestHandlers.cs`/`Diagnostics.cs`/`Utility.cs` 哈希与 t19/t11 一致，路由表仍 99 case，无新增路由；Freight 默认（无 `probe`）仍 `railProbe:null`、`runtimeStopFlags` additive 未动；Services 旧字段 null/false 未动（§3.3 已核对）；`FreightProbe` 的 `DiagProbeRequested`、outArcs 构造、blockers/confidence/nativePathfind 未改（除上述修复）；`helpers/`、`helpers/tests/`、`RequestHandlers.Diagnostics.Industry.cs` 未被 t21 修改（mtime/哈希核对）。
- **只读安全**：对 4 个诊断文件（含 t21 修改的 3 个）重跑与 t19 相同的危险 token grep：无 `CreateEntity`（仅 `CreateEntityQuery` 读查询并 Dispose）、无 `Add/RemoveComponent/SetComponentData/SetBuffer`、无 `ApplyMode/PathfindSetupSystem/RouteToolSystem/BridgeTransitToolSystem/toolSystem/Sim*/SaveGame/LoadGame/GameManager/World.Create/Destroy` 可执行调用；命中的仅是注释/字符串与 `System.Collections.Generic.Queue` 的本地 BFS（`:793-826`）；全部 `GetBuffer` 均 `isReadOnly:true`（Industry 10、Services 3、Freight 1、FreightProbe 1）；`GetOrCreateSystemManaged` 仅 `PrefabSystem`（Freight/FreightProbe）与既有 `CityStatisticsSystem`（Services）。无部署命令、无游戏写、t21/t22 均 0 实时请求。
- **范围**：相对 t19 快照（02:02:30）修改的文件只有 `Freight.cs`、`FreightProbe.cs`、`Services.cs`、`docs/V1-FOLLOWUP-IMPLEMENTATION.md`、`evidence/t18-followup-build.log` 与 t21 新增的两个 evidence；verifier 只新增 `verify_t18_model_t22.py`、`t22_model_output.txt` 与本报告。t23 正在同步顶层 `PLAYBOOK/README/ROADMAP`（02:10–02:11 mtime，t22 进行中），不属 t21 `changedPaths`，本报告不评价其完成态。

---

## 4. 问题清单（severity）

**无 blocker、无 medium、无新 Low。** t19 的 3 条 Low 全部关闭：

| ID | t19 状态 | t22 复核状态 | 依据 |
|---|---|---|---|
| V1-F1 | Low（`one_way_against_route` 分支不可达） | **已修复/关闭** | 代码 `FreightProbe.cs:384-398, 760, 813-842`；`inArcs` 0 次；独立模型 M-RL-2/4/7/8/9/10；t21 自检 45/45 |
| V1-F2 | Low（硬编码 0） | **已修复/关闭** | 代码 `Freight.cs:144-167, 297`；`FreightProbe.cs:243, 559-574`；字面量 0 命中 0；独立模型 M-CG-1…7 |
| V1-F3 | Low（excluded 漏缺 Employee 楼） | **已修复/关闭** | 代码 `Services.cs:595-658, 782-795`；独立模型 M-ST-1…5；V1 说明 `:5, :69` 准确 |

**Info / 残余风险（与 t19 相同，非新问题）**

1. **未实机验证**：三项修复只在源码、重建后的仓库 DLL（`0fe44c2b…a321d`）与离线 Python 规则模型中得到验证；运行中桥仍是 t11 构建（850,944 B，不含任何 t18/t21 字段）。C# 在 Unity 运行时对 `TrackLane`/`ConnectionLane`/`WorkProvider`/`Employee` 等组件的实际读取结果、修复后的 reasonCodes/计数/排除列表在真实存档上的输出均需部署后 GET-only 冒烟确认；独立模型不是 C#/Unity 运行时测试。
2. **性能未实测**：`?probe=1` 全量 Train 边+SubLane 扫描、并查集/双向 BFS、Industry 每 extractor 组件读取、Services 每楼 prefab 读取等未 benchmark（t21 未改这些复杂度，仅修逻辑）；部署后测耗时。
3. **启发式边界**：railProbe 仍为静态有向图启发式（`confidence:"graph-heuristic-not-native-pathfinder"`、`nativePathfind:false`、`applied:false`），不建模信号/车辆/道岔转向优先级；`reachable:true` 不证明可建线，`false` 仅为 hypothesis 提示；站台 Owner 链深度 ≤4、仅首跳 Attached 回退；`directionUnknown` 边不建弧，未知仅在无反向路径时给 null；prefab 基础值不合并升级。不得据此自动建线。
4. **文档小差异（Info）**：V1 说明 `:64` 的“缺 `train` 键→null”分支因 `cargoRouteCounts` 始终初始化 `train` 键而不可达（防御性代码）；计数基于 `/transit/lines?limit=200`，与 `existingCargoRoutes.counts` 同源，若线数超过 200 会同时截断，部署后对账以同 limit 数据为准。顶层 PLAYBOOK/README/ROADMAP 的 t23 同步在 t22 进行中，不在本报告范围。

---

## 5. 是否可交付 & 部署前验证项

**可交付**：t21 修复经独立重建（exit 0、0 警告/0 错误、SHA-256 `0fe44c2b…a321d` 与交付产物一致）、独立模型（33/33、0 观察）与静态复核确认；V1-F1/F2/F3 全部关闭，无 blocker/medium/新 Low；改动范围严格限于声明的 3 个 C# 文件 + V1 说明 + 构建日志 + t21 证据；只读围栏未变；运行中 t11 DLL 与游戏进程未动。**仍未部署、未实机验证**；部署需用户另行批准，并按下述只读冒烟确认。

**部署前/首次部署后必须验证（GET-only；异常立即回滚备份 DLL；不创建线路/车辆/存档）：**

1. 备份现运行 `Mods\CS2MCP\CS2MCP.dll`（850,944 B / `c8566620…1162`）与 PDB；关闭游戏到桌面；仅复制 `cs2-comayor\bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll`（**确认 1,026,048 B / SHA-256 `0fe44c2bb870baa16e5227db16ec9ae9adfc0494c0935def4c987912615a321d`**，不要再用 t18 的 1,018,368 B/e9d3… 旧产物）；重开加载存档；`GET /ping` 仍 `CS2MCP 0.9.0`、`/state cityLoaded=true`。
2. **V1-F1 实机核对**：`GET /city/freight-diagnostics?probe=1`（及必要时 `&type=train&cargo=true&stops=<当前 active 货站>:<ver>&<active 外联>:<ver>`）——对明确单向的轨道/站台对，确认反向 pair 输出 `reachable:false` 且 `reasonCodes` 含 `one_way_against_route`（+`native_unknown`），不再落到 `switch_no_turn_or_direction_conflict`；同时确认真实 sink 结构仍为 `switch_no_turn_or_direction_conflict`、未知方向仍为 `null + direction_unknown_edges_on_path`、`confidence:"graph-heuristic-not-native-pathfinder"`、`nativePathfind:false`、`applied:false` 未变；`reachable:true` 仅作 hint，不据此建线。
3. **V1-F2 实机核对**：把 `railProbe.existingCargoTrainLinesInService`（以及 `existingCargoTrainLinesSource/UnavailableReason`）与同一时刻 `GET /transit/lines?limit=200` 中 `isCargo==true && type=="train"` 的行数、以及响应里的 `existingCargoRoutes.counts.train` 三者对账；当前基线为 0（2 条 ship）应得 0+来源；若 `lines` 数组缺失应得 null+原因而非 0；`nativePathInfo.reason` 与值一致。
4. **V1-F3 实机核对**：`GET /city/service-diagnostics?service=deathcare&limit=50`（或 `service=all`）——核对 `workers=676, maxWorkers=676, staffedPercent=100.0`（以当时存档为准）、`staffCoverage.excludedNoWorkplace`/`excludedStaffSubset` 列出 2 座 Ruins（reason `missing_Employee_buffer_and_WorkProvider_m_MaxWorkers…`）、`buildingsWithoutAnyStaffData=2`、`buildingsWithMaxWorkersOnly=0`、`kinds` 26/14/2；若存档中存在“有 WorkProvider 缺 Employee”或“仅 Employee”的楼，确认其出现在 excluded 且 reason/字段准确、workers/maxWorkers 不按 0 混入；旧 `capacity/load/loadPercent/coverageScore` 仍 null、`coverageFlags.capacity/load/coverage=false`。
5. **回归/性能**：确认默认（不带 `probe`）`railProbe:null`、旧 t11 字段/新 t18 字段并存不破坏 doctor/现有消费者；`industry` extractorDiagnostics/includeRawComponents/inspect 仍正常（Industry 未改，但整体 DLL 重新部署需复测）；记录 `freight?probe=1`、`industry?includeRawComponents=true&limit=500`、`service-diagnostics?service=all&includeBuildings=true&limit=500` 响应时间与 `snapshot.stable`，若超时/500/字段异常按说明 §5 回滚旧 DLL 并带回原文离线修复。全程只读 GET，不调用原生 preflight、不写游戏。

---

## 6. 交付物与复现

- 本报告：[`evidence/v1-followup-t21-reverification-2026-12-22.md`](v1-followup-t21-reverification-2026-12-22.md)
- 独立模型（t22 更新）：[`evidence/verify_t18_model_t22.py`](verify_t18_model_t22.py)（纯标准库，无网络/无 live 访问）
- 模型原始输出：[`evidence/t22_model_output.txt`](t22_model_output.txt)（`checks 33 total, 33 passed, 0 failed; observations 0`）
- 历史对照（未改）：[`evidence/verify_t18_model.py`](verify_t18_model.py) / [`verify_t18_model_output.txt`](verify_t18_model_output.txt)（t19：20/20、2 OBS）；t19 报告 [`v1-followup-t18-verification-2026-12-22.md`](v1-followup-t18-verification-2026-12-22.md) 未改
- 复现命令（不接触实时 8642）：

```powershell
cd "<repo>"
& "<user-home>\.dotnet\dotnet.exe" build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental   # exit 0, 0 warnings / 0 errors; sha256 0fe44c2b...a321d
python -B evidence\verify_t18_model_t22.py          # 33/33 checks, 0 observations; exit 0
python -B evidence\t21_regression_check.py          # t21 self-check cross-check: 45/45, 1 observation; exit 0
```
