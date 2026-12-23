# 只读诊断端点与医生（doctor）独立验收证据 · 2026-12-21（t13 / verifier）

> 验收对象：**t11**（CS2MCP 桥 6 个只读诊断 GET 端点的 C# 源码与 Release 构建）与 **t12**（`helpers/doctor.py` 红/黄/绿只读体检器及其 19 项离线测试）。
> 方式：verifier 独立重跑全套单测、自写独立假桥 E2E（不导入实现者测试或 `cs2_helpers`）、独立重编译桥、静态审阅 C# 变更、只读 live probe 与 doctor 实机只读运行。**未部署任何 DLL、未重启游戏、未发送任何 POST、未暂停/改速/存档/拆建。**
> 结论：**通过；无 blocker、无 medium**。t12 的 190 项单测与 49 项独立 E2E 检查全部通过，doctor 实机只读运行 exit 0 且零 POST、结果与 t12 自报一致；t11 独立重编译 0 警告/0 错误，新增 6 路由均为 GET-only 且有方法守卫、未发现状态写入 API、既有 93 路由仅追加未改、运行中旧 DLL 未被覆盖、新端点实机均为 404（未部署）。记录 **1 条 Low**（doctor `--strict-paused` 在“未暂停但读期间帧未动”的边界与帮助文案不一致）与若干 Info/残余风险（t11 运行时未实机验证等）。详见 §6。

---

## 1. 环境与验证快照

| 项 | 值 |
|---|---|
| 验证窗口 | 2026-12-22 00:04–00:18（Asia/Shanghai）；任务/证据文件名沿用 2026-12-21 工作日期 |
| 工作目录 | `<repo>` |
| OS / Python / dotnet | Windows 11 专业版（NT 10.0.26300.0）；Python **3.13.9**；.NET SDK **8.0.428**（`<user-home>\.dotnet\dotnet.exe`） |
| 实时游戏 | `Cities2` 进程 **PID 20228**，启动于 2026-12-21 21:47:50（验收前后未重启，`Responding=True`） |
| 实时桥 `/ping` | `{"ok":true,"mod":"CS2MCP","version":"0.9.0","gameMode":"Game","isLoading":false}` |
| 运行中模组 DLL（未动） | `%LOCALAPPDATA%Low\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll`，**564,224 字节，mtime 2026-12-21 19:14:55，SHA-256 `66de6199019bc42137a2e8f4a5ba609c6f85418993915835b29cef3edfb9a30b`** |
| 新构建产物（仓库 bin only） | `bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll`，**850,944 字节**，t11 构建 00:03:40；verifier 独立重建后 mtime 00:08:41，**SHA-256 同为 `c856662009540a4caed27e8fd67d72e56cf436ef20e6b5dbda603b2352e21162`**（确定性构建）；**未复制/部署** |

**被验文件 SHA-256（验收结束时）**

| 文件 | SHA-256 |
|---|---|
| `bridge/CS2MCP.Bridge/RequestHandlers.cs`（21,943 B；t11 仅 +12 行） | `26d7efe9fab28bb79df2d76d0f6c05605a21460a94a45d8bf6e10b35d3228aef` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.cs`（358 行） | `a97b07f4a3e9abf14982485da8d6979a2fcaad2308602d8e929e109cfb416efa` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Utility.cs`（1,239 行） | `ef920b6d09a85eccd0e95eca98d0edb4252c369e9c13675610373a47da9131ca` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Services.cs`（535 行） | `afd597ea50511242e4b633bab0f0b3c1b8619b07bbc70a9da4489086e212578c` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Industry.cs`（457 行） | `37e5c3f0935e2570ade1de8d22a6f95ed509bbd2224c9b64299c286f780c69d6` |
| `bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.Freight.cs`（653 行） | `a3145e61393cd0b205e7d1530628b689821c760ba273f6d6b9dd94e2b9b2d139` |
| `evidence/t11-diagnostics-build.log`（t11 构建日志） | `ed628fa39fd485869eb709fb86d834ff3f3aae458b42062e4e2d0cf342875444` |
| `docs/DIAGNOSTICS-IMPLEMENTATION.md` | `4e5e787a45a8250574a23299d1e57d926c84fbf476bddcbf3470d1feda3a0acb` |
| `helpers/cs2_helpers/doctor.py`（1,287 行） | `fb28a33b57d6d57ebb7500071e49773de9ffb38aad89719693f7bf38ea94001e` |
| `helpers/tests/test_doctor.py`（1,053 行，19 测试） | `5ade0c4e7479bbd464b5a14402d12cd35125659cb65d85b4b32450430006ef63` |
| `helpers/README.md`（t12 更新后） | `8b52607966b39a68d673604ce1ea359be6b266c1475f75a6dc7cdae36ac6c025` |
| `evidence/verify_doctor_e2e.py`（本轮新增，658 行） | `e8b5283d5b3999f0d168e16792edd6b6cd9e04fe66ac96106f84452dea900410` |
| `evidence/diagnostics-doctor-e2e-raw.txt`（本轮新增，最终输出） | `8d67e452f55bf7149a92eaae75f5cc215b188758aa99df5631bd8b2360a8662c` |

---

## 2. t12 doctor：离线单测与独立 E2E

### 2.1 实现者单测（全套）

```powershell
cd "<repo>"
python -m unittest discover -s helpers\tests -v
```

**exit 0；`Ran 190 tests in 94.963s` / `OK`**；逐条 `... ok` = **190**：`test_core.py` **104** + `test_growth.py` **67** + `test_doctor.py` **19**；0 FAIL / 0 ERROR / 0 skipped。t12 自报的 190/190 经独立重跑确认。

`test_doctor.py` 的 19 个用例覆盖：健康全绿（29 项检查、schema、文件、零 POST）、人读表/颜色/别名/模块入口、`--out` 与 workdir 报告一致、核心端点缺失不假绿、可选旧端点缺失降级 gray、水/电阈值、财政四检查、告警 12 类阈值与 `--alert-red` 覆盖、服务效率/失业/需求/空置阈值、建筑与通知截断标记、交通流/瓶颈阈值、产业/资源提取 gray/交通线路浪费、快照漂移/`--strict-paused`/城市切换、`--fail-on` 与 `--checks`、t11 可选探针 available 与 `--skip-diagnostics`、profile 解析与用法错误、预检失败 exit 3 零 POST 不假绿、只读客户端围栏与记录、告警分类表。

### 2.2 独立端到端验收（verifier 自写假桥脚本）

```powershell
python -B evidence\verify_doctor_e2e.py
```

[`verify_doctor_e2e.py`](verify_doctor_e2e.py) **不导入 `helpers/tests` 或 `cs2_helpers`**：每个用例启动独立脚本化回环假桥（`127.0.0.1:0`），以真实子进程运行 `helpers/doctor.py`（及 `diagnose.py` / `python -m cs2_helpers.doctor`），传入 `--bridge-url http://127.0.0.1:<ephemeral>`、`--workdir` 临时目录与 `--no-fsync`，检查退出码、stdout、报告 JSON、HTTP 方法/路径与磁盘文件。

最终结果（原始输出 [`diagnostics-doctor-e2e-raw.txt`](diagnostics-doctor-e2e-raw.txt)）：**exit 0；`checks: 49 total, 49 passed, 0 failed; observations: 1`；约 14.4 s**。

| 用例 | 主题 | 检查（通过/失败） |
|---|---|---|
| D-01 | 健康城市全绿 29 项 + schema + 值/阈值 + 快照稳定 + t11 探针 missing + 零 POST + 仅 4 文件 + `--out` 仅多 1 文件 | 12 / 0 |
| D-02 | `--skip-diagnostics` 零探针请求；人读表（plain/彩色）；`--checks finance` 只评估 4 项；`diagnose.py` 别名与 `python -m cs2_helpers.doctor` 模块入口 | 4 / 0 |
| D-03 | 核心/可选端点缺失降级 gray；建筑/通知/线路截断标记；t11 探针 available/unavailable/missing 混合；gray 不算绿 | 7 / 0 |
| D-04 | 阈值矩阵（水/污 4 档 + 严重图标；电 4 情形；财政黄/绿/红；效率/失业/需求/空置黄带与红带；交通黄/红；产业黄/红/零数据灰/No Inputs；公交浪费黄/红；告警 12 类黄/红与 `--alert-red` 覆盖）；22 个子用例全部只 GET 且只写 4 文件 | 17 / 0 |
| D-05 | `--fail-on`（red/yellow/never）退出码与 gate 记录；漂移快照与 `--strict-paused`；preflight 错误 mod exit 3 零 POST；4 类用法错误 exit 2 零请求；缺 `--workdir` exit 2 | 9 / 0 |

**关键独立观测**

- **零 POST**：D-01 健康全绿运行共 21 个请求，**方法只有 GET**；全部 40+ 次 doctor 调用（含阈值、错误、拒绝用例）在假桥上 **0 个非 GET 请求**；无任何 `/sim/`、`/game/`、`/ui/`、`/build/zone|road|place|demolish|toggle|grid`、`/city/tiles/buy` 请求。`--skip-diagnostics` 时 4 个 t11 路径一次都不请求。
- **只写指定输出**：健康工作目录里**仅** `diagnose.json`、`status.json`、`events.jsonl`、`run.log` 四个文件（无 `.lock`、无 `queue.pos`、无 `.tmp` 残留）；加 `--out <root>/reports/nested/diag-out.json` 后，工作目录 4 文件 + 该 out 文件，**无其他任何文件**；out 内容 == workdir `diagnose.json` == stdout JSON；`outputs` 记录两路径；阈值/门控 22+ 子用例每个都只产生这 4 个文件；预检失败（错误 mod）只产生 `status.json/events.jsonl/run.log`、不写 `diagnose.json`、只发 1 个 `GET /ping`、exit 3。
- **数据截断降级**：建筑 `totalMatches=3557/returned=500` → `city.buildings` 为 `yellow`、`coverage:"partial"`、`value:500`、`evidence.data_truncated:true`，顶层 `data_truncated:true`，`truncation[]` 记录 `/city/buildings`（limit 500 / returned 500 / total 3557）；通知 `total 900/returned 500` → `truncation[]` 记录 `/city/notifications`；线路 `totalMatches 700/returned 500` → `truncation[]` 记录 `/transit/lines`。
- **端点缺失/数据不可得降级**：`/city/services` 与 `/city/traffic` 404 → `utilities.water`、`utilities.power`、`traffic.flow`、`traffic.bottlenecks` 全部 `gray`/`unavailable`（不是 green），`warnings` 含 `services_unavailable`、`traffic_unavailable`，`overall` 为 `yellow`（gray 不升级为绿）；仅有 gray 时 `overall=yellow`、`summary{red:0,yellow:0,green:25,gray:4}`。全零 `specialized-area` 提取数据 → `industry.extraction_data` 恒 `gray`（0 个面积时才对"无提取区"给 green），从不伪造。
- **t11 探针在 doctor 中的降级**：4 个端点全 404（默认/当前实机）→ `diagnostics.probed=true`、4 个 `missing`、`available=[]`，**overall 仍可为 green**（29/29 绿，D-01）；混合情形：`/city/utility-topology` 200 → `available=["/city/utility-topology"]`、记录 `schema`/`keys`/`extract{facilities_count:2, carriers.explicit_count:2}`；`/city/industry-diagnostics` 500 → `status:"unavailable", http_status:500`；另两个 404 → `missing`（2 个）；`diagnostics` 不产生也不改变任何 check。
- **红/黄/绿阈值（独立夹具观测）**
  - 水/污利用率（`max(fresh%, sewage%)`，含边界）：79.9→green、**80.0→yellow**、94.9→yellow、**95.0→red**；污水 85%→yellow、96%→red；负荷 50% 但出现严重图标 `Not Enough Water x2` → `utilities.water` red（同时 `alerts.water` 因 2 个图标仅 yellow）。
  - 电：生产 500000 > 消费 200000、fulfilled≥cons 且无严重图标为 green；6 个非严重电力图标（`Powerline Not Connected - Low`）→ `utilities.power` yellow（`alerts.electricity` red，因分类阈值 5）；11 个 → `utilities.power` red（>10）；`NotEnoughElectricity x1`（严重短语）→ `utilities.power` red（`alerts.electricity` yellow）；production<consumption → red。
  - 财政：cash 3,000,000 green / 250,000 边界 green / 100,000 yellow / -1 red；balance 256,572 green / 50,000（<5%×income≈72,700）yellow / -500 red；LoanInterest 0 green / 50,000 yellow / 100,001 red；Import* 合计 0 green / 500 yellow / 100,001 red。
  - 服务/经济/城市：效率 95 green / 80 yellow / 70 red（阈值 90/75，yellow 为 `<90`、red 为 `<75`）；失业 3.5 green / 8 yellow / 12 red；最大 buildingDemand 100 green / 5 yellow / 0 red；空置率 10% green / 40% yellow / 60% red。
  - 交通/产业/公交：flow 78 green / 60 yellow / 40 red；瓶颈 lanes 3 green / 10 yellow / 25 red；资源赤字 0 green / 1 yellow / 4 red；`No Inputs` 图标 21 且 0 赤字 → industry red（>20）；公交低效线（vehicles≥5 且 usage<0.02，货运线排除）0 green / 1 yellow / 2 red。
  - 告警 12 类：traffic 1 yellow、5 red；garbage 4 yellow、5 red；deathcare 9 yellow、10 red（默认阈值 5/5/5/5/5/10/5/5/5/5/5/21）；`--alert-red 2` 覆盖后 2 个 traffic 图标 → red，且所有告警类 `thresholds.red` 变为 2.0。
- **门控与退出码**：黄-only → 默认 exit 0、`--fail-on red` exit 0、`--fail-on yellow` exit 4（gate `fail_on_yellow`、report/status 均记录、报告仍写出）；红情形默认 exit 0（overall red）、`--fail-on red` exit 4（`fail_on_red`）；漂移快照（frame 1000→1050，paused=true 两端）→ 默认 exit 0、`overall=yellow`、`consistency=yellow(partial)`、`summary{yellow:1,green:28}`、`snapshot_drift` 警告；`--strict-paused` → exit 4（gate `strict_paused`）；用法错误（`--notifications-limit 0`、yellow>red、未知 `--checks`、非法 `--fail-on`）→ exit 2 零请求；缺 `--workdir` → exit 2 零请求。
- **人读输出/别名**：`--color never` 无 ANSI，含 `OVERALL: GREEN` 与只读提示；`--color always` 含 ANSI；`diagnose.py` 与 `python -m cs2_helpers.doctor` 都输出同一 schema，全部 GET。

### 2.3 doctor 静态审查（`helpers/cs2_helpers/doctor.py`）

- 所有 HTTP 只经 `ReadOnlyClient`（`:106-126`）：只暴露 `get/ping/poll_timeout`，`post()` 直接 `raise AssertionError("doctor is read-only: POST is forbidden")`（`:122-123`）；`RecordingClient`（`:129-172`）记录每次 GET（method/path/query/status/bytes/ms），不记录任何 token/header。全文件无其他网络/子进程/写文件调用（`grep` 仅显示 `client.get` 风格的封装与 `atomic_write_json`）。
- 无写者锁：未导入/使用 `RunLock`；E2E 确认无 `.lock`。
- 写文件仅在 `run_cli`：`workdir.mkdir`、`status.json`、`diagnose.json`、可选 `--out`（均经 `atomic_write_json` 的 `.tmp`+`os.replace`），`EventLog`（`events.jsonl` + `run.log`）；`diagnose()` 本身不写盘（`:807`）。
- 读取清单（`:837-845`）全为 GET：`/ping`、`/state`（起始+结束）、`/city/overview|services|demand|labor|budget|loan|service-budgets|notifications|zoning|buildings|traffic|production`、`/build/specialized-area/list`、`/transit/lines`；可选 t11 探针（`:332-378`）仅当未 `--skip-diagnostics`，404/405/501 → `missing`，其它错误/畸形 → `unavailable`，从不抛出影响整体。
- 报告 schema `cs2-helpers/diagnose-v1`、`read_only:true`、`mode:"read-only"`、`overall` 取红>黄（含灰）>绿（`:917-920`）；覆盖/灰度逻辑与 README 一致。退出码 0/2/3/4/1 的取值路径与帮助一致（见 §6 D-F1 的唯一 Low 边角例外）。

---

## 3. t11 C# 只读诊断端点：独立构建与路由/静态审计

### 3.1 独立 Release 重建（不部署）

```powershell
& "<user-home>\.dotnet\dotnet.exe" build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental
```

结果：**exit 0**；输出 `CS2MCP.Bridge -> ...\bin\Release\CS2MCP.dll`；**`已成功生成。 0 个警告 / 0 个错误`**（`已用时间 00:00:00.83`）。csproj 审阅：`DeployToLocalMods` 目标的条件是 `'$(SkipDeploy)' != 'true'`，因此本次构建**不会**执行复制到 `Mods\CS2MCP` 的部署步骤。

**未部署/未重启确认（构建前后对比）**

| 检查 | 构建前（00:07 左右） | 独立构建后（00:08:41） |
|---|---|---|
| 运行中模组 DLL | 564,224 B / 19:14:55 / SHA-256 `66de61…a30b` | **完全相同**（哈希一致，mtime 未变） |
| 仓库构建产物 | 850,944 B / 00:03:40 / SHA-256 `c85666…1162` | 850,944 B / 00:08:41 / **SHA-256 仍 `c85666…1162`** |
| 游戏进程 | Cities2 PID 20228，启动 21:47:50 | **同一 PID、同一启动时间**（未重启） |
| 模组目录 | 仅 `CS2MCP.dll` | 仍仅该文件 |

**二进制内容核对**：新构建的 `bin\Release\CS2MCP.dll` 内含全部 6 条新路由字符串（如 `/city/diagnostics/snapshot`、`/city/utility-topology`、`/city/service-diagnostics`、`/city/industry-diagnostics`、`/city/freight-diagnostics`、`/city/toggle-impact`）、6 个 `cs2-diag/*` schema（`diagnostics-snapshot-v1`、`utility-topology-v1`、`service-diagnostics-v1`、`industry-v1`、`freight-v1`、`toggle-impact-v1`）与 `read-only diagnostics endpoint; use GET` 的 UTF-16LE 元数据字符串；**运行中已部署的旧 DLL 不含这些路由**。t11 提供的构建日志 `evidence/t11-diagnostics-build.log`（本地归档，已被 `.gitignore` 排除，未随仓库分发）与本次独立重建一致（0/0）。

### 3.2 路由与既有语义审计

- **顶层路由表**：解析 `RequestHandlers.cs` 的 `switch (request.Path)`（`:52` 起至 `default` 前）：**99 个 `case`，99 个唯一**（t5 前基线 93 + t11 新增 6）；无重复；新增 6 条均存在并位于 `default` 之前：`/city/diagnostics/snapshot`、`/city/utility-topology`、`/city/service-diagnostics`、`/city/industry-diagnostics`、`/city/freight-diagnostics`、`/city/toggle-impact`。
- **既有 93 路由语义未改**：`git diff -- bridge/CS2MCP.Bridge/RequestHandlers.cs` 只有**一个 hunk，`@@ -239,0 +240,12 @@`**，仅在 `switch` 末尾追加 12 行（6 个 `case` + `return Handler(request)`），没有任何删除/修改行；`RequestHandlers.cs` 其他部分未动。四个此前已有未提交改动的 `Bridge*ToolSystem*.cs` mtime 均为 19:13（早于 t11 约 4.5 小时），不是 t11 所改；`HttpBridgeServer.cs`、csproj mtime 分别为 11:56 / 09:57，也未改；其余 `RequestHandlers.Diagnostics*.cs` 为新增文件，不与旧方法重名（编译通过）。
- **只读 GET / 非 GET 守卫**：6 个入口 handler 的第一条语句都是 `if (!DiagGetOnly(request, out getError)) return getError;`——`GetDiagnosticsSnapshot`（`Diagnostics.cs:241`）、`GetUtilityTopology`（`Utility.cs:640`）、`GetToggleImpact`（`Utility.cs:1073`）、`GetServiceDiagnostics`（`Services.cs:208`）、`GetIndustryDiagnostics`（`Industry.cs:87`）、`GetFreightDiagnostics`（`Freight.cs:65`）。`DiagGetOnly`（`Diagnostics.cs:92-101`）对任何非 `GET` 方法返回 `BridgeResponse.Error(405, "<path> is a read-only diagnostics endpoint; use GET")`。
- **HTTP 服务器层**：`HttpBridgeServer.IsMutatingPath`（`HttpBridgeServer.cs:179-195`）不包含这 6 条 `/city/...` 路由，所以 GET 不会被误拦；非 GET 请求经服务器到达 handler 后由 `DiagGetOnly` 返回 405。`POST/PUT/DELETE` 都不会产生副作用。
- **状态写入静态审计**：对 5 个新文件搜索 `CreateEntity|CreateArchetype|DestroyEntity|AddComponent|AddBuffer|RemoveComponent|SetComponentData|SetBuffer|SetComponentObject|EntityManager.Set|BeginWrite|AsParallelWriter|toolSystem.|ApplyMode|SetAutoPause|Queue(|Enqueue|Modify(|SimRun(|SimControl(|SaveGame(|LoadGame(|GameManager.instance|World.Create|World.Destroy` 等：**唯一命中是注释/字符串中说明“不调用 ApplyMode/Clear”与 `CreateEntityQuery`（读查询）；无任何 ECS 写调用、无工具激活/队列请求、无模拟控制/存档/策略/预算写入**。所有 `GetBuffer` 调用均带 `isReadOnly: true`；读取组件前有 `HasComponent` 守卫或位于 `PlacedBuildingQuery`（其过滤器 `All = Building+Transform+PrefabRef`，见 `RequestHandlers.Build.cs`）与 `IconQuery`（`All = Icon+PrefabRef`，排除 Temp/Deleted，见 `RequestHandlers.Perception.cs:26-50`）保证存在的组件上。`toggle-impact` 的 `manualRollbackRequest` 只是数据（`executed:false`），不执行；`freight-diagnostics` 的 `proposal` 仅做参数校验，不调用任何工具（原生 `POST /transit/routes/preflight` 未实现，见文档声明）。
- **参数校验/空值路径（静态审阅）**：
  - `/city/diagnostics/snapshot`：未知 `domains` 值 → 400 并列出合法域；空/全逗号列表 → 400；`notificationsLimit`/`linesLimit` 只在可解析时夹取（1..500 / 1..200）否则用默认；无城市 → `TryGetCity` 409 JSON；每个域独立 `try/catch`，非 200 或非 JSON → 进入 `missing[]`（status/error），不会整包 500（`Diagnostics.cs:239-356`）。
  - `/city/utility-topology`：非法 `domain`（非 all/electricity/water/sewage）→ 400；非法 `mode`（非 summary/full）→ 400；`limit` 夹取 1..5000，`radius` 最小 1，缺省安全；`mode=full` 而无 `experimental=true` 只警告不跑模型；`/city/services` 非 JSON → 503 JSON（`Utility.cs:638-760`）。
  - `/city/service-diagnostics`：非法 `service` → 400；`limit` 1..500，`offset` ≥0，`radius` 最小 1（`Services.cs:206-232`）；服务预算子调用非 200 时以 `null` 处理（`:322-324`）。
  - `/city/industry-diagnostics`：非法 `scope` → 400；`limit` 1..500、`offset` ≥0；`area=index:version` 未匹配 → 404 JSON；`resource` 只做过滤；production 不可解析 → 503 JSON（`Industry.cs:85-141`，`:369-371`）。
  - `/city/freight-diagnostics`：给了 `type` 或 `stops` 但缺另一项/类型非 train|ship|airplane → 400；提案最多 100 个 stops；每个 `index:version` 用 `TryParseEntityRef` + `Exists`/`IsValidRouteStop`/`TryFindRouteStopInBuilding` 校验，问题进 `errors[]` 而不是抛异常；prefab 解析失败/锁定记入 `proposal.errors`；`GetStatistics` 每类 `try/catch`（`Freight.cs:73-102, 169-180, 470-525`）。
  - `/city/toggle-impact`：缺 `index`/`version` 整型或 `enabled=true|false` → 400；实体不存在/版本陈旧/非建筑 → 404 JSON；纯读（`Utility.cs:1071-1105`）。
- **声明与实现对照**：`docs/DIAGNOSTICS-IMPLEMENTATION.md` 的 6 路由/schema/默认参数/降级说明与源码一致（抽样核对全部 6 个 schema 字符串与入口校验）；文档已明确写出“仅编译与静态审计，从未在游戏内执行；未部署；原生 `POST /transit/routes/preflight` 未实现为有意降级”。

**无法离线证明的部分（已知限制，不当作通过项）**：Unity 运行时实际组件/`UtilityLane`/`PrefabBase.TryGet` 行为、全量净边扫描耗时（10 s 主线程预算）与任何未预见 ECS 状态下的异常路径，只有在用户批准部署后的游戏内只读冒烟才能确认（`DIAGNOSTICS-IMPLEMENTATION.md` §5/§6 已如实声明并给出步骤）。

---

## 4. 只读 live 验证（未部署旧桥 + doctor 实机只读运行）

### 4.1 只读 GET 探测（00:14:39 左右，Python `http.client`，仅 GET）

| GET 路径 | HTTP | 结果摘要 |
|---|---|---|
| `/ping` | 200 | `ok:true, mod:"CS2MCP", version:"0.9.0", gameMode:"Game", isLoading:false` |
| `/state` | 200 | `cityLoaded:true, cityName:"<private-city>", paused:true, selectedSpeed:0.0, effectiveSpeed:0.0, frameIndex:12057636, gameDateTime:"2028-01-05 23:15", forcedPause:null` |
| `/city/diagnostics/snapshot` | **404** | `unknown endpoint: /city/diagnostics/snapshot; available: /ping /state /city/overview …` |
| `/city/utility-topology` | **404** | `unknown endpoint: /city/utility-topology; …` |
| `/city/service-diagnostics` | **404** | `unknown endpoint: /city/service-diagnostics; …` |
| `/city/industry-diagnostics` | **404** | `unknown endpoint: /city/industry-diagnostics; …` |
| `/city/freight-diagnostics` | **404** | `unknown endpoint: /city/freight-diagnostics; …` |
| `/city/toggle-impact` | **404** | `unknown endpoint: /city/toggle-impact; …` |

解读：运行中的桥是**未包含 t11 新端点的旧 DLL**（与 DLL 哈希/大小一致），符合“未部署”的交付状态；旧桥对 6 条新路由全部回 404，不存在半部署。此时实时游戏恰好处于暂停（`paused:true`），verifier 未发送任何暂停/改速/写请求。

### 4.2 doctor 实机只读运行（00:15:03–00:15:04）

```powershell
python -B helpers\doctor.py --bridge-url http://127.0.0.1:8642 --workdir <临时目录>\wd --json --no-fsync
```

（工作目录为 `%TEMP%\cs2_t13_live_doctor\wd` 临时目录；未写入仓库；输出全文含完整 live 报告，未作为原始文件入库，摘要如下。命令可由用户在桥在线时重跑复现。）

- **exit 0**，耗时约 **0.61 s**，`schema=cs2-helpers/diagnose-v1`、`tool=doctor`、`mode=read-only`、`read_only=true`。
- **HTTP 方法**：`endpointsUsed` 共 **21 次，全部 GET，POST 0**；非 200 的只有 4 个 t11 探针（`/city/utility-topology`、`/city/service-diagnostics`、`/city/industry-diagnostics`、`/city/freight-diagnostics` 均 404）。检查时 `snapshot` 首尾两次 `/state` 相同：`frameIndex=12057636, paused=true, selectedSpeed=0.0, cityName=<private-city>`，`snapshot.stable=true`，`drift={framesElapsed:0, speedChanged:false, cityChanged:false}`。
- **报告**：`overall="red"`，`summary={"red":6,"yellow":4,"green":18,"gray":1}`（与 t12 自报的实机 smoke 数字完全一致，独立确认）；`data_truncated=true`，`truncation=[/city/buildings limit=500 returned=500 total=3569]`，`warnings=[]`。
- **t11 诊断探针**：`diagnostics.probed=true`；`available=[]`；`missing=[/city/utility-topology, /city/service-diagnostics, /city/industry-diagnostics, /city/freight-diagnostics]`；4 项均 `status:"missing", http_status:404` —— 未部署新端点被正确降级记录，未影响总体诊断与 29 项检查。
- **非绿检查明细（实机只读结果，供参考）**：

| 状态 | 检查 id | 值 | 摘要 |
|---|---|---|---|
| red | `alerts.industry_inputs` | 77 | `No Inputs x77`（> 默认 red 21） |
| red | `alerts.traffic` | 19 | `Traffic Bottleneck Notification x19`（≥ 默认 red 5） |
| red | `labor.unemployment` | 31.06% | 失业 31.06%，employed 63854 / jobs 64873 |
| red | `traffic.flow` | 40.0% | 城市交通流 40%，839 条路平均，瓶颈 62 lanes |
| red | `traffic.bottlenecks` | 62 | 瓶颈 62 lanes（> 20），最差采样路 2.0% |
| red | `industry.city_balance` | 10 | 10 个 top deficit，No Inputs 77 |
| yellow | `utilities.power` | 15,034,964 | 生产远大于消费，但存在 3 个电力告警图标（1–10 个 → yellow） |
| yellow | `alerts.electricity` | 3 | `Powerline Not Connected x3`（1–4 → yellow） |
| yellow | `alerts.no_road` | 2 | `Dead End x2` |
| yellow | `city.buildings` | 500 | 仅返回 500 / 3569 栋，`data_truncated`（partial，非健康结论） |
| gray | `industry.extraction_data` | 0 | 20 个专业区 `totalExtracted` 全为 0，数据不可信 → gray，不判绿/红 |

- **文件**：临时 workdir 内只有 `diagnose.json`、`status.json`、`events.jsonl`、`run.log` 四个文件；无 `.lock`、无 `.queue.pos`。验收后已删除临时目录。
- **与 t12 自报对照**：t12 报告“exit 0，21 GET，0 POST，stable，overall red {red 6, yellow 4, green 18, gray 1}，buildings truncated flagged，t11 endpoints missing (not deployed)” —— verifier 独立运行的每一项数字均一致（城市状态略有变化：frame 12057636、paused=true）。

**只读约束确认**：本轮 verifier 对实时 `127.0.0.1:8642` 共发 **8 个 GET 探针 + doctor 的 21 个 GET**，合计 29 个 GET、**0 个 POST/PUT/DELETE**，未发送 `/sim/control`、`/build/*` 写、`/game/save` 等请求，未暂停/取消暂停/改速/存档/拆建/杀进程；doctor 自身快照首尾一致（同一帧、同一暂停状态）表明其读取期间未改变模拟状态。

---

## 5. 验收矩阵（任务要求 → 结论 → 证据）

| 任务要求 | 结论 | 证据 |
|---|---|---|
| 跑 doctor 离线单测 | **通过** | §2.1：`Ran 190 tests in 94.963s` OK（104 core + 67 growth + 19 doctor），0 FAIL/ERROR/skip |
| 独立 E2E（自写假桥） | **通过** | §2.2：`verify_doctor_e2e.py` 49/49 检查通过、0 失败、1 observation，约 14.4 s；原始输出留档 |
| 确认 doctor 零 POST | **通过** | 所有假桥用例仅 GET、0 非 GET；实机 `endpointsUsed` 21 次全 GET；`ReadOnlyClient.post` 抛 AssertionError（静态）；E2E D-01h/全部 q 检查 |
| 不写文件除指定输出 | **通过** | 健康工作目录仅 4 文件；`--out` 仅多 1 文件；无 `.lock`/`.tmp`/`queue.pos`；预检失败仅 3 文件无 `diagnose.json`；E2E D-01i/l、D-04q、D-05g |
| 数据截断/端点缺失降级正确 | **通过** | D-03a–g：建筑/通知/线路截断标记；服务/交通 404 → gray 且 never green；t11 探针 404→missing、500→unavailable、200→available+schema/extract；overall 不被 missing 污染 |
| 红黄绿阈值有测试 | **通过** | 19 项单测（t12）逐一重跑通过 + 独立 E2E D-04a–q 覆盖水/污/电/财政/效率/失业/需求/空置/交通/产业/公交/告警阈值与 `--alert-red` 覆盖；另 D-05 覆盖 `--fail-on`/`--strict-paused` 等门控 |
| t11 构建日志 0 errors/0 warnings | **通过** | t11 日志 `evidence/t11-diagnostics-build.log`（本地归档，已被 `.gitignore` 排除，未随仓库分发）记录 0/0；verifier 独立 `dotnet build -c Release -p:SkipDeploy=true --nologo --no-incremental` exit 0，`0 个警告 / 0 个错误`，产物哈希与 t11 构建一致 |
| 新路由均为只读 GET | **通过（静态+构建）** | §3.2：6 路由+6 个 `DiagGetOnly` 守卫（非 GET→405）；服务器 `IsMutatingPath` 不含新路由，GET 可达；无 ECS/工具/模拟/存档写 API（唯一 `CreateEntityQuery` 读查询，`GetBuffer` 全 `isReadOnly:true`） |
| 参数校验/空值/异常不 500 | **静态通过；运行时未实机验证（已声明）** | §3.2 逐端点入口校验（400/404/405/503 JSON、snapshot 每域 try/catch、freight 每统计 try/catch）；无法在未部署情况下运行 C# 处理器，残留风险见 §6 D-I1 |
| 不改变既有 93 路由语义 | **通过** | §3.2：switch 99 唯一（93+6）；`RequestHandlers.cs` diff 仅 `@@ -239,0 +240,12 @@` 追加 12 行无删改；其他既有 C# 文件非 t11 所改 |
| 确认未部署运行中 DLL / 未重启游戏 | **通过** | §1/§3.1/§4.1：运行中 DLL 564,224 B/19:14:55/`66de61…` 构建前后不变；新 DLL 只在仓库 `bin\Release`（850,944 B/`c85666…`）；游戏 PID 20228 启动时间 21:47:50 未变；实机 6 条新路由全 404，旧 DLL 不含新路由字符串 |
| 可选只读 live：ping/state + doctor 只读运行 | **已执行并通过** | §4：ping 200、state paused=true；doctor exit 0、21 GET/0 POST、overall red{6,4,18,1}、4 个 t11 探针 missing、stable、数据截断标记正确（与 t12 自报一致） |
| 证据文档记录命令/输出/问题 severity | **通过** | 本文件；E2E 脚本 [`verify_doctor_e2e.py`](verify_doctor_e2e.py) 与原始输出 [`diagnostics-doctor-e2e-raw.txt`](diagnostics-doctor-e2e-raw.txt) |
| 禁止实机部署/写操作 | **遵守** | 未部署/未 POST/未暂停/改速/存档/重启；仅构建到仓库 bin、只读 GET、临时目录文件 |

---

## 6. 缺陷 / 观察清单

> 无 blocker、无 medium/high。仅 1 条 Low 边角与若干 Info/残余风险。

| ID | 严重度 | 位置 | 问题 | 证据 | 建议 |
|---|---|---|---|---|---|
| **D-F1** | **Low**（门控与帮助文案的边角不一致） | `helpers/cs2_helpers/doctor.py:1063`（`--strict-paused` 帮助：“Exit 4 when the simulation was not paused or the snapshot drifted”）、`:7-9`（模块 docstring 同义）；实现 `:898`（`stable = ... frames_elapsed == 0 ...`，不要求 paused）与 `:1214-1215`（gate 仅判断 `not report["snapshot"]["stable"]`） | 当两次 `/state` 采样都为 `paused:false` 但读期间 `frameIndex` 未变化（例如极低帧率/失焦/引擎未推进）时，`snapshot.stable=true`，`--strict-paused` **不会** exit 4。正常运行的游戏帧会前进 → 漂移 → 触发；实机此次 paused=true 未触发该边角；但自动化若依赖“未暂停必 exit 4”的文案，此边角会漏检 | 独立 E2E **D-05f / OBS-STRICT-PAUSED**：`state_seq=[paused=false,frame=1000 ; paused=false,frame=1000]` → `snapshot.stable=true`、`start.paused=false`、`--strict-paused` exit **0**。t12 单测只测了 paused=false 且 frame 1000→1500（有漂移 → exit 4），未覆盖零漂移的未暂停情形 | 在 `--strict-paused` 门（或 `stable` 的定义）里同时要求 `snapshot.start.paused is True`（及 end paused true），即 `gate = strict_paused and (not stable or not paused)`；同步 docstring/帮助；补一条“paused=false 且 frame 不变 → exit 4”的单测。非紧急 |
| **D-I1** | **Info / 主要残余风险**（已披露，不是缺陷） | `docs/DIAGNOSTICS-IMPLEMENTATION.md` §5–§6；`RequestHandlers.Diagnostics.*.cs` 全文 | t11 的 6 个新端点只经过编译（0/0）与静态审计，**从未在 Unity 游戏运行时执行**，未部署。运行时 `UtilityLane` 组件实际挂载位置/字段、`PrefabBase.TryGet<Game.Prefabs.UtilityLane>` 行为、`CityServiceWorkers` 统计可读性、全量净边扫描在 10 s 主线程预算内的耗时、以及任何未预见 ECS 异常（BridgeSystem 会把未捕获异常转成 500 JSON）均未经实测；性能/语义假设已在 t11 文档列明 | §3.1/§3.2/§4.1；实机新路由全 404，说明运行中的仍是旧 DLL | 保持“源码已构建、未部署、未实机验证”的标注（t14 文档同步）；按 `DIAGNOSTICS-IMPLEMENTATION.md` §6 清单备份后在用户批准下部署并逐端点只读冒烟（先 `utility-topology` 的 summary 模式看耗时，再 full/experimental 与 toggle-impact；任何 500/超时回滚旧 DLL）；不把本次通过解读为实机端点已可用 |
| **D-I2** | **Info**（启发式分类注意） | `helpers/cs2_helpers/doctor.py:92-93, 508-586, 244-273` | 告警严重度与分类依赖英文通知类型名启发式（文档/检查 notes 已声明“icons are not volumes; classification by type-name heuristic”）。实机基线类型多为通用名（`Electricity Notification`、`Water Notification`、`Sewage Notification`、`Powerline Not Connected - Low`、`Hearse Notification`、`Ground Pollution` 等）；其中严重短语正则只识别 `NotEnoughElectricity`/`Not Enough Electricity`/`No Power`/`Water Pollution` 等特定写法，不识别如 `Electricity Not Enough` 这样的词序（`Powerline Not Connected - Low` 归为电力类但非严重）。当前实机结果里电力只是 yellow（3 个图标 + 发电远大于消费）；水务检查依赖利用率阈值（≥80 黄、≥95 红）与任何水务图标至少升级为 yellow，不会把高负荷误判为绿 | 实机 doctor 结果（3 个 power 图标→yellow、水电利用率低→green）；`grep`/分类检查：`Electricity Not Enough`→electricity 但 severe_power=False；t12 单测中严重名称用 `NotEnoughElectricity`/`Not Enough Water` 等 | 作为已声明的启发式限制保留；后续用实机告警类型样本校准严重短语（例如加入 `electricity not enough`、`water not enough` 等词序）并补表驱动测试，不改 thresholds 语义。与本次通过无关 |
| **D-I3** | **Info**（部署注意） | `docs/DIAGNOSTICS-IMPLEMENTATION.md:96`；四个 `bridge/CS2MCP.Bridge/Bridge*ToolSystem*.cs`（mtime 19:13） | 构建出的 `bin\Release\CS2MCP.dll` 会包含工作树里**先前已有的未提交改动**（BridgeAreaToolSystem*.cs、BridgeRoadToolSystem.cs、BridgeToolSystem.cs 等），不只是 t11 的诊断新文件；t11 文档已提示部署方确认这些改动的来源。本次独立构建产物哈希与 t11 一致，不含任何 verifier 引入的改动 | `git status` / mtime；文档 §6 第 4 条 | 部署前由负责人审阅并按需提交这些既有改动；部署仅复制该 DLL（必要时 pdb），保留备份与回滚步骤；不是 t11 缺陷 |

---

## 7. 覆盖边界 & 复现

- **没有部署/重启/写游戏**：t11 的运行时行为（含“异常不 500”）无法在未部署情况下动态测试；本报告明确区分“编译+静态通过”与“实机未验证”。若需要真实的端点响应 schema 验证，必须在负责人批准并完成备份/部署后进行（见 t11 文档 §6）；本次没有执行。
- **C# 未新增单元测试工程**：该项目依赖游戏运行时程序集，离线只能编译与静态审计；本次未修改桥或测试代码。
- **实机 doctor 只运行了默认全量检查一次**（`--json --no-fsync`，paused=true）；未对实机尝试 `--fail-on`、`--strict-paused`、`--out` 等门控（这些已在假桥 E2E 与 19 项单测中验证）。实机报告只摘录了汇总/非绿项，未把完整 live JSON 留存进仓库（避免提交完整存档衍生数据；命令可复现）。
- **本轮 verifier 只新增/修改自己 evidence 下的文件**：[`verify_doctor_e2e.py`](verify_doctor_e2e.py)、[`diagnostics-doctor-e2e-raw.txt`](diagnostics-doctor-e2e-raw.txt)、本文件。未改动 t11 C# 源码、t12 doctor 代码/测试、README/PLAYBOOK/ROADMAP（t14 正在另行同步文档，不在 t13 范围）。独立重建仅刷新了仓库 `bin/Release`（内容哈希与 t11 产物相同）；unittest 生成的 `__pycache__` 与临时 live 报告目录均已清理。
- **复现命令**：

```powershell
cd "<repo>"
python -m unittest discover -s helpers\tests -v                          # Ran 190 tests ... OK (104+67+19)
python -B evidence\verify_doctor_e2e.py                                  # 49/49 checks, 1 observation (OBS-STRICT-PAUSED)
& "<user-home>\.dotnet\dotnet.exe" build bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj -c Release -p:SkipDeploy=true --nologo --no-incremental   # 0 warnings / 0 errors; no deploy
# 只读 live（可选；游戏为 paused=true 时实测）：
python -B helpers\doctor.py --bridge-url http://127.0.0.1:8642 --workdir <短临时目录>\wd --json --no-fsync
```

**交付物**：本报告 [`evidence/diagnostics-verification-2026-12-21.md`](diagnostics-verification-2026-12-21.md)、独立 doctor E2E 脚本 [`evidence/verify_doctor_e2e.py`](verify_doctor_e2e.py)、其最终原始输出 [`evidence/diagnostics-doctor-e2e-raw.txt`](diagnostics-doctor-e2e-raw.txt)。
