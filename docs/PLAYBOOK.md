# CS2 搭档手册 · PLAYBOOK（CS2MCP 桥 + cs2-helpers）

> **给接手 `cs2-comayor` 的新 Agent 的第一条 briefing。** 读完 §0–§1 就能安全开工；§2–§3 查命令；§4 讲规则从哪来；§5 讲出问题怎么恢复；§6–§8 是文件地图、已知缺口和本手册的核对记录。
>
> 适用环境：Cities: Skylines II **1.7.0f1**（Windows / Steam）+ 本仓库的 CS2MCP fork **0.9.0**（HTTP `http://127.0.0.1:8642`）+ `helpers/`（Python 3.10+，纯标准库）。最后核对：2026-12-21。
>
> **状态更新（2026-12-22 09:20 +08:00）**：运行中桥已部署 **t21 重建版**（1,026,048 B，SHA-256 `0FE44C2B…A321D`），只读实机冒烟确认 `extractorDiagnostics`、`railProbe`、staffed 聚合与容量字段均 200 生效，详见 [`../evidence/t21-live-smoke-2026-12-22.md`](../evidence/t21-live-smoke-2026-12-22.md)。后文 §0/§2.6/§7.1 中“t18/t21 未部署/未实机验证”的文字是部署前的历史记录，以本更新与实机冒烟证据为准（t21 三条 Low 的 C# 修复仍只经静态/模型复核，不等于原生寻路预验已实现）。
>
> **许可（2026-12-22 更新）**：本仓库原创代码与文档改为 **MIT + NO CLAUDE License (MITNC-1.0)**（[`../LICENSE`](../LICENSE)，源码可用，非 OSI 开源、非限商用）；桥 fork 仍为 Apache-2.0（[`../bridge/LICENSE-CS2MCP`](../bridge/LICENSE-CS2MCP)）；第三方声明见 [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md)。

---

## 0. 60 秒版（TL;DR）

- **你是谁**：人机协作的 co-mayor（搭档市长）。人定目标、点头、拥有游戏进程与存档；你负责读数据、提 2–3 个带代价的方案、用桥的**原生游戏操作**小步执行、复核数字、如实汇报。不是外挂，不改存档、不改内存、不刷数值。
- **三层结构**：
  1. **游戏内 C# 桥** `bridge/CS2MCP.Bridge/`（CS2MCP 的 fork，Apache-2.0）：唯一能改游戏状态的东西；所有写操作走游戏原生工具管线与校验（[`../README.md`](../README.md)、[`BENCHMARK-UPGRADE.md`](BENCHMARK-UPGRADE.md) §4）。t11 的 6 条**只读诊断 GET** 已部署在运行中的桥（850,944 B，2026-12-22 00:52–00:56 经用户批准部署并只读冒烟）；t18 的后续扩展字段只在仓库源码/构建产物（1,018,368 B）里，**未部署**（§2.5、§2.6）。
  2. **Python helpers** `helpers/`：`cs2`（客户端/探针）、`mapscan`、`district`/`gridplan`、`runsteps`、`sim`、`grow`、`autopilot`、**`doctor`/`diagnose`（只读红黄绿体检，§3.11）**。只通过 HTTP 调桥，不碰存档/进程（[`../helpers/README.md`](../helpers/README.md)）。
  3. **文档**：本手册（规则、命令、流程、恢复）+ [`BENCHMARK-UPGRADE.md`](BENCHMARK-UPGRADE.md)（对标研究、93 路由核实、缺口）+ [`DIAGNOSTICS-REQUIREMENTS.md`](DIAGNOSTICS-REQUIREMENTS.md)（V1 实测 → 六类诊断需求规格）+ [`DIAGNOSTICS-IMPLEMENTATION.md`](DIAGNOSTICS-IMPLEMENTATION.md)（t11 端点源码说明、部署/冒烟清单；其“未部署”状态已被 2026-12-22 00:52–00:56 的实际部署更新，见 §8.6）+ [`V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`](V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md)（t17 V1 只读取证：extractor 岗位 = 真实 0 cap、铁路 PathfindFailed、deathcare 岗位聚合）+ [`V1-FOLLOWUP-IMPLEMENTATION.md`](V1-FOLLOWUP-IMPLEMENTATION.md)（t18 后续字段：extractorDiagnostics/railProbe/staffCoverage…，仅源码+离线构建，未部署）+ [`co-mayor-notes.md`](co-mayor-notes.md)（后台调试法与基线）。
- **自动生效的护栏**：错误分类（忙 vs 校验拒绝 vs 结果未知）；结果未知的写**永不自动重放**；现金储备检查；单个 workdir 只允许一个写者；`STOP`/信号优雅取消；道路超长被拒自动拆段 + 每 625 m 瓦片熔断；默认不改模拟速度。
- **默认保守**：`grow` 和 `autopilot` **默认 dry-run（只读 + 出计划），只有显式 `--apply` 才发送写请求**。`runsteps --dry-run` 只读 `/ping` + `/state`。`mapscan` 与 `doctor`/`diagnose` **零 POST**。
- **只读体检**：`python helpers\doctor.py --workdir <城> --json`（别名 `diagnose.py`）只发 GET、不取锁、不暂停/改速，按红/黄/绿/灰输出 29 项检查并写 `<workdir>\diagnose.json`（§3.11）。
- **能力边界（不许夸大）**：helpers 现有 **191 项离线假桥测试**（104 核心 + 67 规划/增长 + 20 doctor；t13 验收时为 190，t15 补 1 条 `--strict-paused` 回归后为 191）。verifier 独立验收：t5 **142/142** 项检查通过（[`../evidence/helper-verification-2026-12-21.md`](../evidence/helper-verification-2026-12-21.md)）；t9 修复后复核 **165/165 项检查 / 39 场景**（[`../evidence/helper-verification-followup-2026-12-21.md`](../evidence/helper-verification-followup-2026-12-21.md)）；诊断与 doctor 的独立验收见 §8.5（t13 报告）。**从未对实机存档执行过任何 helper 写路径**（`runsteps` 真跑、`sim.py`、`grow --apply`、`autopilot --apply` 都只在假桥上验证）；t5 验收时实时桥只在 2 次只读 GET 中返回 `paused:false`，live smoke 被跳过。t4 自报过的实机只读 dry-run 未经 verifier 独立复跑（§8.2）。**t11 的 6 条只读诊断端点已部署**：运行中的 DLL 是 t11 构建（850,944 B、mtime 2026-12-22 00:08:41，2026-12-22 00:52–00:56 经用户批准部署并重启，旧 DLL 已备份），部署只读冒烟与 t17 采样均为 200（外部 V1 记录，§8.6；t13 的 404 是部署前的记录）。**t18/t21 的后续扩展字段只在源码与 `SkipDeploy` 离线构建产物里（t21 修复三条 Low 后重建：1,026,048 B，mtime 2026-12-22 02:05:57，SHA-256 `0FE44C2BB870BAA16E5227DB16EC9AE9ADFC0494C0935DEF4C987912615A321D`；t18 原始构建 1,018,368 B 已被取代）：未部署，运行中仍是 t11 850,944 B，新字段从未在游戏内执行、未实机验证**（§2.6、§7.1）。t19 验过 t18 源码+构建（可交付、无 blocker/medium，3 条 Low V1-F1/F2/F3）；**t21 已在源码修复这 3 条 Low**（45/45 Python 规则模型+源码断言，非 C#/Unity 运行时测试）；**t22 独立复核通过：V1-F1/F2/F3 全部关闭、独立重建哈希一致、无 blocker/medium/新 Low；仍未部署、未实机验证**（§8.6 G）。先在备份存档上、由人值守、小步冒烟。
- **helpers 永远不做的事**：不调 `/game/load`、`/game/new`、`/sim/control`（除非显式 `--speed N` 且 `--apply`）、税务/政策/预算 setter、`/build/terrain/flatten`；不铺独立水管；不判断水流方向；不自动回滚。回滚 = 人重载检查点存档。`doctor` 与 6 条诊断端点**只读**、永不发 POST；`/city/toggle-impact` 只预测、从不切换。
- **六条红线**：① 不确定的写不重放；② 不中途杀构建 / runner / 游戏；③ 不 `force=true` 绕过里程碑锁；④ 不一口气 8× 长跑；⑤ 现金不低于储备（默认 250,000）；⑥ 每个阶段先存档、后改动、再验收。

---

## 1. 开工硬规则

### 1.1 开工第一件事：只读体检（先读再动）

新会话或每次接手，先分清「非助手所为」（用户可能正在实时玩：手动暂停/加速/建东西/改存档），再决定动作。**读顺序：状态与工具 → 钱（budget → loan → service-budgets → imports）→ 告警 → 城市指标。**

| 读什么 | 怎么读 | 看什么 / 红旗 |
|---|---|---|
| 桥与城市 | `python helpers\cs2.py ping --json`、`python helpers\cs2.py state --json` | `mod=="CS2MCP"`；`cityLoaded==true`、`gameMode=="Game"`；`paused`、`selectedSpeed`、`forcedPause`（`popup`/`unfocused`/`null`） |
| **一键只读体检**（建议先跑） | `python helpers\doctor.py --workdir C:\cs2-run\<城名> --json`（别名 `python helpers\diagnose.py …`；详见 §3.11） | **只 GET、不取锁、不暂停/改速**；看 `overall`、`summary{red,yellow,green,gray}`、`checks[]`、`data_truncated`、`diagnostics.missing`；红/黄本身不改退出码（除非 `--fail-on` / `--strict-paused`） |
| 工具占用 | `curl.exe -s "http://127.0.0.1:8642/build/tools/status"` | 所有 `tools[].stage=="Idle"`、`activeTool` 无 `Bridge*`；有 `queued`/`working` 就先等，不要叠写操作 |
| 弹窗 | `curl.exe -s "http://127.0.0.1:8642/ui/popups"` | `forcedPause=="popup"` 时模拟不会跑；helper 遇此会 exit 4 `popup` |
| 总览/现金 | `curl.exe -s "http://127.0.0.1:8642/city/overview"` | `money`、`population`、`averageHappiness`、`averageHealth`；现金与储备（默认 250,000）的余量 |
| **预算** | `curl.exe -s "http://127.0.0.1:8642/city/budget"` | `balance`（月结余）、`moneyDelta`、`expenses` 里所有 **`Import*`**（`ImportPoliceService`、`ImportFireEngineService`、`ImportAmbulanceService`、`ImportHearseService`、`ImportGarbageService`、`ImportElectricity`、`ImportWater`）和 **`LoanInterest`**、`MapTileUpkeep`、`ServiceUpkeep` |
| **贷款** | `curl.exe -s "http://127.0.0.1:8642/city/loan"` | `currentLoan.amount / dailyInterestRate / dailyPayment`、`creditworthiness`；有贷款先算日还款占月结余多少 |
| **服务预算** | `curl.exe -s "http://127.0.0.1:8642/city/service-budgets"` | 每项 `name / budgetPercent(50–150) / efficiencyPercent / estimatedUpkeep / buildings`；低预算低效率（V3：教育 50%→效率 25%） |
| **告警** | `curl.exe -s "http://127.0.0.1:8642/city/notifications?limit=300"` | `countsByType` 与 `notifications[].target{index,version,prefab}`；先区分短缺、断接（No Road Access / Pipeline Not Connected / Powerline Not Connected）、进口服务、交通 |
| 公用事业 | `curl.exe -s "http://127.0.0.1:8642/city/services"` | 水/污 `capacity` vs `consumption`（≥80% 要扩）、电 `production/consumption/import/export`、垃圾 `accumulationRate` |
| 需求/就业 | `/city/demand`、`/city/labor` | `buildingDemand`（0–255）只在模拟运行时刷新；`unemploymentRate`（百分数）、`jobs.total/free/byEducation` |
| 存档列表 | `/game/saves` | 最近存档名、时间、人口、金额；确认你的检查点真的落盘了 |

> 说明：`budget.totalExpenses` 在源码注释与基线里口径不一致——**基线证据（[`../evidence/before/city_budget.json`](../evidence/before/city_budget.json)）是负数**（`totalExpenses:-1197437`、`balance:256572 = totalIncome + totalExpenses`），而 `expenses.*` 明细是正的成本数字；源码注释写的“expense values are positive costs”与实际字段口径不符。**永远直接读 `balance` 字段**，不要自己按明细符号推算。

### 1.2 默认暂停或低速

- **本 fork 桥不会在每条命令后自动暂停**（与上游 Agent Bridge 不同；只有 `/sim/run` 到目标帧才自动暂停）。读数据和建造不要求暂停；只有 `/sim/control`、`/sim/run` 改模拟速度。
- helpers 的 `grow` / `autopilot` 默认 `--speed keep`——**绝不碰速度**；只有显式 `--speed 1..8` 且 `--apply` 才设速。
- `sim.py` 默认 `--speed 4`；新城市/大改后第一次推进建议 `--speed 2`，每次只推 `--hours 1` 或 `2`，结束自动暂停并打印城市摘要。
- **8× 只用于很短的观察**，绝不 8× 长跑：V1 记录 8.7 万人口时 8× 已吃满约 14.7 个逻辑核，且长跑会积累缺服务、堵车、财政爆炸。

### 1.3 先存档，后改动

- 大改之前先存档并**确认它出现在 `/game/saves`**：`POST /game/save?name=...` 是异步的；桥只回 `{saving:true,name,note}`。helpers 的 `save` 动作会等 8 s 再轮询 `/game/saves` 最多 12 s，结果 `save_confirmed` 或 `save_unconfirmed`（后者只是 warning，仍是 `complete`——**要自己去 `/game/saves` 复核**）。
- 直接用桥存档：

  ```powershell
  curl.exe -s -X POST "http://127.0.0.1:8642/game/save?name=CS2-NewCity-before-roads"
  curl.exe -s "http://127.0.0.1:8642/game/saves"
  ```

- 命名约定：`CS2-<城名>-milestone-<N>k`、`CS2-<城名>-before-<改动>`、`CS2-<城名>-handoff-<人口>`。
- 高风险改动（地形平整、拆路/拆建筑、海岸施工）之前，另外备份存档文件夹：`%USERPROFILE%\AppData\LocalLow\Colossal Order\Cities Skylines II\Saves\<steamid>\`（`.cok`/`.cok.cid`，仓库外，已被 `.gitignore` 排除，不要提交进仓库）。
- 存档是唯一回滚点；helpers 没有 undo，`/build/terrain/flatten` 也没有 undo。

### 1.4 永不中途杀构建 / runner

- **绝不**在写请求进行中 `Stop-Process`/taskkill `Cities2`、桥、或 helper 进程。上游 Galesburg 的教训：杀掉跑到一半的 runner 会让桥步永久卡在 queued，Esc 也没用，只能重载城市。
- 让 helper 优雅停下：在 `<workdir>` 放 `STOP` 文件，或 Ctrl+C / SIGINT / SIGTERM / SIGBREAK。信号只置标志：**在途写会被等完并记录**，然后在下一个边界结束为 `cancelled`（exit 7）；`grid.build` 会发 `/build/grid/cancel?id=`，`sim.run` 会发 `/sim/run?cancel=true`。`STOP` 文件不会被自动删除——恢复前先删掉它。
- 工具忙：桥回 `409 another ... operation is in progress`；runner 轮询 `/build/tools/status` 等所有工具 `Idle` 后重发同一请求，最多 `--busy-timeout-s`（默认 120 s，`0`=不等）→ 仍忙则 exit 4 `blocked.kind="tool_busy"`，游标不动，交还控制权。之后由人按 Esc 或关闭游戏内面板，不要刷请求。
- 大多数建造写调用是同步阻塞的；桥等主线程最多 10 s，超时回 `503`——这表示**结果未知**，不是“失败没发生”。

### 1.5 现金底线

- 默认 `--reserve 250000`（`runsteps`/`sim`/`grow`/`autopilot` 一致）；`runsteps` 的 `--cash-reserve` 是 `--reserve` 的别名。
- **现金底线怎么执行（按工具区分，别混为一谈）**：
  - `runsteps`：在**每一步、每个拆分子段之前**读 `/city/overview.money`；`money < reserve` → `state="paused_for_reserve"`、exit 5、游标停在未执行的那一步（已建成的子段记录在 `tool_specific.partial_split`，见 §5.3）。`tile.buy` 还看响应里的 `moneyAfter`：低于储备时由**下一步**的预检暂停。
  - `grow`：`/city/overview` 在**每轮开头的快照**里读一次作为 `money`（`gates.cash` 先做硬门）；每次放置**成功后**重读 overview（`_refresh_money`）；在 utilities 之后、每次 service 之后检查 `money < reserve`，跌破即 `paused_for_reserve`、exit 5。`tile.buy` 用响应的 `moneyAfter`（缺失时重读 overview），低于储备立即 exit 5。区划等不花钱的步骤不逐次读现金，也没有“子段”。
  - `sim`：`--cash-floor`（默认 = `--reserve`），每 `--cash-check-interval-s` 查一次，跌破即取消模拟并 exit 5。
  - 三者都不保证“单笔已被接受的写”不超储备（桥无 `maxCost`）：大额动作后自己复核 `/city/overview.money`，并保留 §1.3 的检查点。
- **我们的桥没有 `maxCost`/成本预检**：一个被接受的写仍可能把现金打到储备以下。大额建造后自己复核 `money`。
- `sim.py` 另有现金地板：`--cash-floor`（默认等于 `--reserve`，`0` 关闭）；每 `--cash-check-interval-s`（5 s）检查，跌破即发 `/sim/run?cancel=true`、等暂停、exit 5。
- 不要自动借新贷来“续命”：V3 的贷款日还款 64,565，是压在 -810,876 月赤字上的第二座山。借钱/还款必须人批准。
- **V3 的血例**：现金 26,638、月结余 -810,876（其中进口服务费 930,000 + 贷款利息 64,565）时继续快进只会更快破产。财政月结余回正、现金留足（参考：≥3 个月开支）之前，不扩区、不跑 8×。

### 1.6 不要一口气 8× 长跑

- `grow --rounds` 默认 **1**（范围 1–50；8 永远不是默认）；多轮之间 `--sleep 60`。
- `autopilot --max-rounds` 默认 **1**；`0`（直到 STOP）**只在 `--apply` 时允许**。每轮之后 `--pause 150` 秒不发任何桥命令（让游戏喘气；dry-run 不睡）。
- 推荐节奏：`sim --hours 1..2` → 读 overview/budget/notifications → 存里程碑 → 再决定下一步。一次只动一个变量组，留回滚点。

### 1.7 水务硬规则

- **水泵与排污口至少相距 1 km；上游取水、下游排污。** 只在干净水面取水；不在地下水可能被污染的地方（工业/污水/垃圾附近）打井。
- **负载 ≥ 80% 就扩容**：看 `/city/services.water` 的 `freshConsumption/freshCapacity` 与 `sewageConsumption/sewageCapacity`；扩容要留冗余（V1 经验：总产能 ≥ 需求 × 1.3；核电站还吃冷却水，约 288k/月）。
- **我们的桥没有水流方向/流速、也没有水务设施清单**（`/city/terrain` 只有 `waterDepths`）。`mapscan` 会明确警告：**绝不能只凭地形给泵/排口选址**。上下游必须由人用游戏画面/水流视图核实后，把坐标写进 profile；`grow` 仅在 `--allow-water-actions` + `--apply` + 有已解析的 `services.pump/outlet` 与候选点时，先 `POST /build/place/shoreline?...&dryRun=true`，确认 `computed.roadAccess` 可用才放置。
- **岸线放置**：水泵/排污口是 shoreline 必需建筑。`dryRun=true` 返回 `computed{position,rotationDegrees,facesLandToward,waterSurfaceHeight,snapRadius,shorelinePlacement,roadAccess}`；要求**建筑正前方有路、道路中心线足够近、岸线不过陡**（V3：在 `frontCenter` 沿 `facing` 法线方向修一条接到主路的路，比反复调短支路可靠；岸线太陡会 `InWater / SteepSlope / OverlapExisting`）。
- **道路自带水电，少铺独立管**：拆任何一段路都会同时切断它下面的供水管、污水管、低压电缆（V1 实例：拆路后立刻爆出 Water 740 / Sewage 740 / Electricity 454 条告警）。独立的 `Combined Small Pipe` 很难接进道路内置管网（OverlapExisting、Pipeline Not Connected）。需要跨河/跨高速时，修一条**带管廊的道路/桥隧**让水电随路走。
- 容量够但建筑仍报 `No Road Access` / `Pipeline Not Connected` 时，先查前门接路，不要继续加泵。

### 1.8 主干道分级

| 层级 | 作用 | 间距 / 规则 |
|---|---|---|
| 高速 Highway | 过境/对外，只经立交/匝道与城市交换 | 全封闭：0 平交、0 红绿灯；高密度不直接开门在高速上 |
| 主干道 `Large Road` | 立交落地后的城市骨架，划分超级街区 | 间距约 600–800 m |
| 集散路 `Medium Road` | 街区内集散（`district` 默认路名） | 约 200–300 m |
| 本地路 `Small Road` | 本地支路/巷 | 约 80–120 m；若是程序生成网格，用 `--road "Small Road"` |

- 路名用**真实 prefab 名**，先 `GET /prefabs?category=road&query=` 核实名字与 `locked`；**不硬编码数字 prefab ID**（主题/存档不同名字不同；`EU Residential Medium`、`Industrial Manufacturing`、`Medium Road` 等只是示意，实际以本城 `GET /zones` 与 `/prefabs` 返回为准）。
- 不 `force=true` 绕过里程碑锁；锁着的路/区/建筑就换已解锁的型号或等里程碑。
- 高速口先修好替代跨线与本地支路，再拆旧路/平交。

### 1.9 每阶段验收（Definition of Done）

每个阶段（一次连贯的小改动）结束，必须：

1. **回读**：`/state`、`/city/overview`、`/city/budget`（看 `balance` 与 `Import*`/`LoanInterest`）、`/city/services`、`/city/notifications?limit=300`、`/build/tools/status`。
2. **对比数字**：before/after 的现金、月结余、人口、幸福/健康、水/电/污容量与消耗、告警类型计数、路网/建筑数量。
3. **如实汇报**：变差也要写（[`../README.md`](../README.md) Status 表就记录了交通流量 78%→71% 变差）。
4. **存里程碑**：`CS2-<城名>-milestone-<N>k` 并在 `/game/saves` 确认。
5. 有 `outcome_uncertain` 未核对、有 `blocked` 未解决，不进入下一阶段；不叠未经验证的改动。

### 1.10 自动化边界（当前真实能力）

| 能力 | 状态 |
|---|---|
| 只读侦察、ASCII 地图、静态网格规划、步骤队列 | 已实现，通过离线单测（191 项）与 verifier 独立假桥 E2E；**实机 live smoke 未由 verifier 在 t5 执行**（t5 探测时游戏未暂停，仅 2 次只读 GET；t4 自报的只读 dry-run 见 §8.2） |
| `doctor`/`diagnose` 只读红黄绿体检（29 项检查） | 已实现，19 条离线 doctor 测试 + verifier t13 独立验收（§8.5）；**只 GET、不取锁、不改速**；读运行中的游戏默认允许（`consistency` 转黄、`snapshot_drift`）；红/黄/灰阈值是启发式；可选诊断探针缺失只记 `missing`，不影响 `overall` |
| 桥只读诊断端点 · t11 六条（snapshot / utility-topology / service-diagnostics / industry-diagnostics / freight-diagnostics / toggle-impact） | **已部署并可用**：运行中的 DLL 为 t11 构建 850,944 B（mtime 00:08:41；2026-12-22 00:52–00:56 用户批准部署、旧 DLL 已备份）；部署只读冒烟与 t17 只读采样均为 200（§8.6）；doctor 可选探针此时应为 `available`（t13 的 `missing` 是部署前的记录）。原生 `POST /transit/routes/preflight` 仍未实现 |
| 桥只读诊断端点 · t18/t21 后续扩展字段（`extractorDiagnostics`/`gateReasons`/`assessment`/`predicted*`、`railProbe`、`staffCoverage`/`configuredCapacity`/`runtimeLoad`/`hearses` 等） | **仅源码 + `SkipDeploy` 离线编译 0 警告/0 错误（t21 重建后仓库 bin 产物 1,026,048 B，mtime 02:05:57，SHA-256 `0FE44C2B…A321D`；t18 原始构建 1,018,368 B / `e9d3731d…799c3` 已被取代）；未部署、未重启、新字段未实机验证**；运行中仍是 t11 850,944 B，没有这些字段（t19 实机 GET 确认）；原生 `POST /transit/routes/preflight` 仍未实现。t19 验过 t18 源码+构建（无 blocker/medium；3 条 Low V1-F1/F2/F3 已在 t21 源码修复；t21 自检 45/45，§8.6 G） |
| `runsteps`/`sim` 写路径 | 假桥测试（实现者单测 + verifier 独立 E2E）覆盖；**从未在实机存档上真跑** |
| `grow` 的 utilities/services/zoning/tiles/checkpoint | 已实现，**默认 dry-run**；服务/区划/地块启发式与阈值（需求 30、利用率 80%、告警正则、角度/内缩）**未在实机存档校准** |
| `autopilot` 交替循环 | 已实现，**默认 dry-run**；`build/status.json` 有未决不确定写时 `--apply` 默认拒绝（exit 4、零请求），只有显式 `--allow-uncertain-replay` 才重放；`--apply` 未实机验证 |
| 预算自动调整、进口费自动削减 | **不做**；只报告建议（降低预算会降效率，也不直接消除进口） |
| 自动找址、报价、水流方向、原生容量/覆盖、OD/信号配时 | **仍缺**（t11 的 utility-topology 只是未校准静态模型；t18 的岗位/容量/铁路 probe 字段未部署；覆盖率/原生寻路/信号配时仍未实现），见 §7；选址候选由人在 profile 提供；诊断结果**永不自动触发写操作** |

---

## 2. HTTP 桥关键命令速查

> 权威全表：[`BENCHMARK-UPGRADE.md`](BENCHMARK-UPGRADE.md) §4.2（原有 93 路由 + `/ping`，逐路由与 [`../bridge/CS2MCP.Bridge/RequestHandlers.cs`](../bridge/CS2MCP.Bridge/RequestHandlers.cs) 核对）。**源码现状**：原 93 条 + t11 新增 6 条只读诊断路由（§2.5）= 99 条 case（t18 未增删路由，只在既有诊断处理器里加字段/参数，§2.6）；**运行中的桥已是 t11 构建（850,944 B），六条诊断路由可用**；t18 扩展尚未部署。本节只列 playbook 常用、且参数已对照实现者 README 与 C# 源码复读的命令。**有 helper 能做的事，优先用 helper**（护栏都在 helper 里）；curl 适合只读探针和人工批准的临时写入。

### 2.1 调用契约

- **基址** `http://127.0.0.1:8642`（仅回环）；helpers 用 `--bridge-url` > 环境变量 `CS2_BRIDGE_URL` > 默认值，只接受 `http://127.0.0.1:<port>` 或 `http://localhost:<port>`。
- **方法**：读用 GET；变更必须 POST。**参数全部走查询串**（`?a=1&b=...`，值做 URL 编码）；POST 的 JSON body 不被读取（唯一例外：`/build/grid` 的 `zone` 也可放 body）。不发 `Origin`/`Referer`。
- **鉴权**：若游戏进程设了 `CS2MCP_TOKEN`，除 `/ping` 外每个请求带 `X-CS2MCP-Token`；helpers 只从同名环境变量读取，不落盘、不进日志、不放命令行参数。
- **响应**：成功 200 JSON；失败 4xx/5xx + `{"error":"..."}`；`/screenshot` 成功返回 PNG 二进制。
- **10 秒规则**：桥等主线程最多 10 s，超时回 `503 simulation thread did not respond within 10s...`。对写请求：**503 / 读超时 / 连接重置 / 非 JSON 的 200 都算“结果未知”**——请求可能已被接收并最终生效。helpers socket 超时默认 30 s（别调到 10 s 以下）。
- **409 的三种含义**（helper 按状态码 + 关键字区分，不要见 409 就当忙）：
  - 工具忙：`another build operation is in progress, retry shortly`（或 road/area/transit 版本）→ 等；
  - 游戏校验拒绝：`operation blocked by game validation (...)` / `building the connection blocked by game validation` / `area reshape blocked by ...` → 换位置或拆段；
  - 无城市：`no city loaded (in main menu or editor); load a save first`；选择工具打开：`the game's own selection tool is open ... close it and retry`。
- **`/build/` 前缀下只有四条只读 GET**：`/build/grid/status`、`/build/tools/status`、`/build/toggle/state`、`/build/specialized-area/list`；其余 `/build/*` 以及 `/sim/*`、`*/set`、`/game/save`、`/ui/popups/dismiss` 等必须 POST。

PowerShell 示例（用 `curl.exe`，不是 PowerShell 的 `curl` 别名）：

```powershell
curl.exe -s "http://127.0.0.1:8642/ping"
curl.exe -s "http://127.0.0.1:8642/state"
curl.exe -s "http://127.0.0.1:8642/city/notifications?limit=300"
curl.exe -s -X POST "http://127.0.0.1:8642/sim/control?paused=true"
curl.exe -s -X POST "http://127.0.0.1:8642/game/save?name=CS2-NewCity-before-roads"
curl.exe -s -X POST "http://127.0.0.1:8642/build/road/connect?prefab=Medium%20Road&x1=0&z1=0&x2=300&z2=0&snap=8"
```

### 2.2 只读（GET）

| 用途 | 端点与参数 | 返回要点 |
|---|---|---|
| 连通性（免 token） | `/ping` | `ok, mod:"CS2MCP", version:"0.9.0", gameMode, isLoading` |
| 会话/帧 | `/state` | `gameMode, isLoading, cityLoaded, cityName, simulation{paused, selectedSpeed, effectiveSpeed, frameIndex, gameDateTime, forcedPause}`；`forcedPause`∈`popup`/`unfocused`/`null` |
| 工具占用 | `/build/tools/status` | `activeTool, tools[{tool, stage, active, stuckSeconds}], watchdogReactivations, lastReactivated` |
| 弹窗 | `/ui/popups` | `blockingPopupsEnabled, autoDismissDuringRuns, pendingMilestonePopup, pendingSignaturePopups, forcedPause` |
| 总览 | `/city/overview` | `cityName, population, averageHappiness, averageHealth, money, xp, gameYear, gameDateTime, simulationPaused, simulationSpeed` |
| 需求 | `/city/demand` | `residential.buildingDemand{lowDensity,mediumDensity,highDensity}`、`commercial/industrial/office.buildingDemand`（0–255）、`companyDemand`、`factors`；只在模拟运行时刷新 |
| 劳动力 | `/city/labor` | `employed, unemploymentRate`（百分数）、`jobs.total/free/byEducation, ageStructure` |
| 公用事业 | `/city/services` | `electricity{production,consumption,fulfilledConsumption,batteryCharge,batteryCapacity,import,export}`、`water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption,freshImport,freshExport,sewageExport}`、`garbage.accumulationRate`；**无医疗/教育/邮递覆盖**（用 `/city/statistics` 或通知） |
| 财政 | `/city/budget` | `totalIncome, totalExpenses, totalTaxIncome, balance, moneyDelta, income{…}, expenses{…}`；读 `balance`（见 §1.1 符号说明） |
| 贷款 | `/city/loan` | `currentLoan{amount, dailyInterestRate, dailyPayment}, creditworthiness` |
| 服务预算 | `/city/service-budgets` | `services[{name, budgetPercent(50–150), efficiencyPercent, estimatedUpkeep, buildings}]` |
| 税率 | `/city/taxes` | `allowedRange{min,max}, taxRates{Residential/Commercial/Industrial/Office:{rate, effectiveRateSpan}}` |
| 通知 | `/city/notifications?limit=1..500`（默认 100） | `total, returned, countsByType, notifications[{type, priority, location{x,y,z}, target{index,version,prefab}?}]` |
| 税费/政策/费用 | `/city/policies`、`/city/fees`、`/city/taxes` | 设置前先读，参数与允许范围以返回为准 |
| 区划聚合 | `/city/zoning[?x=&z=&radius=]` | `zonableCells, zonedCells, byZone{name:{cells, occupied, empty}}` |
| 区划全量格 | `/city/zoning/cells[?zonedOnly=true]` | `{cellSize:8, zones:[…], count, cells:[[x,z,zone,occupied],…]}`；`zone==-1` 未划，`occupied==1` 已建；无分页 |
| 区划类型 | `/zones` | `zones[{name, areaType, office, locked}]`；`name` 即 `/build/zone` 的 `zone` |
| 预制件搜索 | `/prefabs?category=building\|road\|net\|tree&query=&limit=` | `prefabs[{name,type,locked}]`；**没有 zone 类别**（用 `/zones`） |
| 预制件详情 | `/prefabs/info?name=` | `locked, building{lotCells,lotMeters,flags}, geometry, placement{flags,offset,constructionCost}, network{…}` |
| 地块 | `/city/tiles`；`/city/tiles/list?owned=all\|owned\|unowned&x=&z=&radius=&limit=1..1000&features=false` | `tiles[{entity{index,version}, center, bounds{minX,minZ,maxX,maxZ}, owned, features?}], permitsRemaining, money, totalTiles, ownedTiles` |
| 道路简表 | `/city/roads?query=&limit=1..500&x=&z=&radius=` | `totalMatches, returned, roads[{entity{index,version}, prefab, start{x,z}, end{x,z}, length}]`；按中点过滤 |
| 路网+流量 | `/city/road-graph?x=&z=&radius=1..2000&limit=1..3000[&query=&nets=all]` | `roadsMatched, roads[{road{index,version}, prefab, start, end, length, partOfBuilding, flowPercent, volume}], junctions[{node, position, roadsConnected, segmentsConnected, trafficLights, roundabout, outsideConnection,…}]` |
| 建筑列表 | `/city/buildings?query=&limit=1..500` | `totalMatches, returned, buildings[{entity{index,version}, prefab, isSubBuilding, position{x,y,z}}]`；**无 offset**（大城市会截断） |
| 建筑近邻 | `/city/buildings/near?x=&z=[&radius=1..1000][&limit=1..300][&query=]` | `area, matched, buildings[{entity, prefab, kind, position, distance, facingDegrees, lotMeters}]`；`kind`∈residential/commercial/office/industrial/park/service/other |
| 地形栅格 | `/city/terrain[?resolution=16..256]`（默认 64） | 全图 ±7168 m；`heights[]`、`waterDepths[]`（>0 为水）；**没有流速/方向** |
| 专题栅格 | `/city/gridmap?layer=landValue\|groundPollution\|airPollution\|noisePollution\|groundWater\|groundWaterPollution` | `textureSize, worldMin, worldMax, cellSize, values[]` |
| 自然资源 | `/city/resources?resource=fertility\|ore\|oil\|fish\|forest&resolution=&clusters=` | 各资源层与聚类（`mapscan` 用 `resolution=32&clusters=8`） |
| 统计序列 | `/city/statistics?type=<StatisticType>[&parameter=&samples=1..512]` | 如 `Population, Money, Income, Expense, Unemployed, CrimeRate`；医疗/教育覆盖可查这里 |
| 行政区 | `/districts`、`/districts/detail`、`/district/policies?index=&version=` | 区列表与政策；政策名 `locked` 时不能设 |
| 存档列表 | `/game/saves` | `count, saves[{id, name, cityName, mapName, population, money, lastModified, autoSave, gameMode, locked, options}]` |
| 网格任务 | `/build/grid/status?id=&pieces=all\|none\|failed\|problems&offset=&limit=` | `id, state(queued/running/zoning/done/cancelled/failed), error, summary, counts{total,done,ok,failed,skipped,pending,cancelled}, zoning, pieces[]` |
| 建筑开关状态 | `/build/toggle/state?index=&version=` | `inactive, enabled, optionMask` |

### 2.3 写入（POST，参数在查询串）

| 端点与参数 | 成功返回 / 说明 |
|---|---|
| `/sim/control?speed=0..8&paused=true\|false` | `paused, selectedSpeed`。`speed` 夹到 0–8；`paused=false` 且当前为 0 时设为 1。不传任何参数 → 400。**只有人同意时才改速度** |
| `/sim/run?hours=0.1..96&speed=0.5..8[&dismissPopups=true]` | `{running, inGameHours, speed, startFrame, targetFrame, dismissPopups, dismissedNow, forcedPause, note}`；到 `targetFrame` 自动暂停，轮询 `/state.frameIndex`。`hours` 必填（否则 400）。取消：`POST /sim/run?cancel=true` → `{cancelled:true, paused:true}`。**不阻塞到结束** |
| `/game/save?name=<name>` | `{saving:true, name, note}`；异步，用 `/game/saves` 确认。不传 name 时用时间戳名 |
| `/build/road?prefab=&x1=&z1=&x2=&z2[&cx=&cz=&e1=&e2=&force=]` | `{placed:true, prefab, start, end, note}`；直线长 8–1500 m；`cx,cz` 为二次贝塞尔控制点；`e1,e2` 端口抬高/降低（−30..60 m）。锁定的 prefab 409 除非 `force=true` |
| `/build/road/connect?prefab=&x1=&z1=&x2=&z2[&snap=0..50][&cx=&cz=&e1=&e2=&force=][&dryRun=true]` | `built:true`（不是 `placed`）；端点吸附到最近节点/线段（默认 snap 8）；吸附后长 4–1500 m；两端吸到同一节点 → 400；`dryRun` 可预览 |
| `/build/zone?zone=<name\|None>&x1=&z1=&x2=&z2[&overwrite=true\|false]`（或 `x=&z=&radius=8..200`，默认 32） | `{zoned:true, zone, dezone, corners, note}`；最小 8 m；**`overwrite` 缺省 `true`（覆盖已有区划）**；`zone=None` 是清区（会清掉已建成区的区划，强制覆盖）。helpers 的 `zone.rect` 总是显式带 `overwrite:false` |
| `/build/place?prefab=&x=&z[&rotation=度][&y=][&force=true]` | `{placed:true, prefab, position, note}`；409 多为校验拒绝（重叠/水/陡坡）；精确点放置，不找址 |
| `/build/place/roadside?prefab=&road=<index>:<version>&side=left\|right[&t=0..1][&gap=][&dryRun=true][&force=]` | `placed:true`；`t` 默认 0.5；道路用 `index:version`；shoreline 必需建筑会拒绝并提示改用 shoreline |
| `/build/place/shoreline?prefab=&x=&z[&dryRun=true][&force=]` | `dryRun` 返回 `{dryRun, prefab, computed{position, rotationDegrees, facesLandToward, waterSurfaceHeight, snapRadius, shorelinePlacement, roadAccess}}`；否则 `placed:true`；无岸线 409。**dryRun 永远不算放置成功** |
| `/build/demolish?index=&version=` | `{demolished:true, …}`；版本过旧 404。`index/version` 必须从最新 `/city/buildings`（或 `notifications[].target`）取；拆后所有 entity 编号可能变化，重新读 |
| `/build/toggle?index=&version=[&enabled=true\|false]` | 翻转原生 **Out of Service** 政策（省略 `enabled` 即翻转）；仅带 Policy+Efficiency 的市政建筑/服务升级可用，否则 400；已实机验证（[`interface-test-2026-12-21.md`](interface-test-2026-12-21.md)） |
| `/city/tiles/buy?tiles=idx:ver;idx:ver;…`（或 `x,z;…`） | 1–50 个；`{purchased, tiles, cost, moneyAfter, permitsRemaining}`；已拥有/选择工具打开 → 409 |
| `/build/grid?x0=&z0=&x1=&z1=&(dx=&dz= \| xs=&zs=)&minor=[&major=&medium=&majorX=&majorZ=&mediumEvery=&exclude=x,z,r;…&skipExisting=&water=skip\|bridge&snap=&gapMs=&zone=&force=&dryRun=true]` | `dryRun`：`{dryRun:true, plan, pieces[]}`；否则 `{jobId, state, plan}` 异步。`dx/dz ≥ 8`，每轴 2–200 条线，至少给 `minor`（或 major/medium）；`snap` 默认 12、`gapMs` 默认 200ms；`exclude` 为 `x,z,r` 圆列表；`water` 默认 `skip`。取消 `POST /build/grid/cancel?id=`。**首次使用先 `dryRun=true`；helpers 的 `grid.build` 从不发 dryRun** |
| `/ui/popups/dismiss`；`/ui/popups/set?blocking=true\|false&autoDismiss=true\|false` | `dismissed`；设置弹窗行为。只有 `sim.py --dismiss-popups`、`sim.run` 步骤的 `dismissPopups:true`、`grow --apply` 在阻塞弹窗时的一次 dismiss 会碰它 |
| `/city/service-budgets/set?service=<name>&percentage=50..150` | `{service, requestedPercent, appliedPercent(夹到 50–150), efficiencyPercent}`；`service` 必须与 `/city/service-budgets` 的 `name` 完全一致（否则 404）。**helpers 不自动调用** |
| `/city/taxes/set?area=Residential\|Commercial\|Industrial\|Office&rate=<整数百分比>` | `appliedRate` 夹到游戏允许范围；先读 `/city/taxes` |
| `/city/loan/set?amount=<整数>` | 新本金；`0`=全额还清；夹到 `0..creditworthiness`；返回 `appliedAmount, offer{…}, currentLoan{…}`。**需人批准** |
| `/city/fees/set?resource=<PlayerResource>&fee=<float>`；`/city/policies/set?name=&active=&adjustment=`；`/city/taxes/resource?resource=&rate=` | 返回新值/生效值；参数名已从 `RequestHandlers.Management.cs / Policies.cs / ResourceTax.cs` 核实；设前先读对应 GET |
| `/build/district?nodes=x1,z1;x2,z2;x3,z3;…[&prefab=]` | 3–32 个逆时针多边形角点（世界米）；用原生区域工具创建，忙时 409 |
| `/build/terrain/flatten?x=&z=&radius=2..400[&height=][&strength=0.5..20][&frames=1..120]` | **实验性**：用原生地形刷逐帧整平；**同一连接一直挂到完成**（客户端超时 ≥ 帧数耗时，默认 24 帧）；返回 `flattened, targetHeight, startHeight, endHeight, probeHeightHalfRadiusAway, frames, strength, note`。**无 undo、不清理物体**；先 `GET /city/terrain` 预览；helpers 默认不调用。已在 1.7.0f1 实测（抬升 249.63→252.63 m，见 [`interface-test-2026-12-21.md`](interface-test-2026-12-21.md)） |
| `/screenshot[?width=&clean=&view=]` | 返回 PNG 截图（`clean`/可选信息视图）；独立工具 `tools/camshot.mjs` 用于固定镜头后抓游戏画面 |

### 2.4 HTTP 结果速判

| 看到什么 | 含义 | 你该做什么 |
|---|---|---|
| 200 + 预期字段 | 已处理 | 仍要回读相关状态（尤其是异步的 save、grid、sim） |
| 400 | 参数缺失/不合法（长度、最小 8 m、矩形坐标等） | 改请求；没发生写 |
| 404 | prefab 名不对 / entity 已过期 / 未知端点 | 重新 `/zones`、`/prefabs`、`/city/buildings` 取最新 |
| 409 “another … in progress” | 工具忙 | 等 `/build/tools/status` 全 Idle（helpers 自动做，最多 `--busy-timeout-s`） |
| 409 “blocked by game validation” | 几何/校验拒绝（重叠、水、陡坡、保护实体） | 换位置、拆段、换小型号；不是“忙”，不要原样重试 |
| 409 “selection tool is open” | 游戏内选择/地图购买面板开着 | 请人关闭面板；helpers 会退避重试 |
| 409 “no city loaded” | 主菜单/编辑器里 | 先载入存档（人来做） |
| 409 “locked (milestone not reached)” | 未解锁 | 换已解锁的；**不要 `force=true`** |
| 503 / 超时 / 连接重置 / 坏 JSON 的 200 | **结果未知**（请求可能已生效） | 停；只读核对；不要盲目重试（见 §5.5） |

### 2.5 只读诊断端点 · t11 六条（已部署；2026-12-22 00:52–00:56 用户批准部署并只读冒烟）

> **状态（2026-12-22 更新）**：下面 6 条 GET 路由的 C# 源码在 `RequestHandlers.cs`（新 case）与 `RequestHandlers.Diagnostics*.cs`。**2026-12-22 00:52–00:56 经用户批准，旧 DLL 已备份、t11 的 850,944 B Release DLL（mtime 00:08:41，SHA-256 `c8566620…1162`）已部署并重启游戏**（外部 V1 工作流，记录在仓库外 `cs2-feasibility/docs/V1-DIAGNOSTICS-DEPLOYMENT-20261222.md`；§8.6）。部署后的只读冒烟（只 GET）六条端点全部 200：snapshot 0.06 s（missing=[], stable）、industry 0.15 s、freight 0.05 s、service 0.05 s、utility summary 0.11 s、utility full+experimental 0.12 s（约 2 MB，标 `unverified-model`）；`/city/toggle-impact` 用旧实体 `415215:1` 得 404（重载后实体变了，非端点故障），用当时东燃气厂 `1398642:1&enabled=true&experimental=true` 得 200（`readOnly:true, writesPerformed:false, confidence:"unverified-model"`）。随后 t17 在 01:29–01:40 对这些已部署端点做了只读采样（§8.6）。**t13 验收时（00:14–00:15）这些路由还是 404，那是部署前的记录**；`DIAGNOSTICS-IMPLEMENTATION.md` 里的“未部署”状态也以这里为准。六个端点仍不提供原生潮流/覆盖/寻路保证（见各行）；**t18 新增字段不在当前运行中的 t11 DLL 里**（§2.6）。

- **方法**：全部只读 GET；非 GET 由 `DiagGetOnly` 返回 405，且不触碰任何写路径。
- **统一信封**：每个响应都带 `snapshot{schema:"cs2-diag/snapshot-v1", cityName, frameIndex, frameIndexEnd, gameDateTime, paused, selectedSpeed, effectiveSpeed, forcedPause, takenAt, bridgeVersion:"0.9.0", stable, drift{framesElapsed, speedChanged, pauseChanged}}`（同一主线程调用首尾各读一次；`stable:false` 时如实标出漂移）以及 `coverage` / `warnings`。取不到的数值一律 `null`，不伪造。

| 路由（GET） | 参数（对照 `RequestHandlers.Diagnostics*.cs` 核实） | schema / 顶层键 | 用途与限制（t11 已部署；t18 扩展见 §2.6） |
|---|---|---|---|
| `/city/diagnostics/snapshot` | `domains=` 逗号列表：默认 `overview,services,demand,labor,budget,service-budgets,notifications,zoning,production`；可选再带 `traffic,transit-lines,transit-stops,tiles`；未知域名 → 400。`notificationsLimit`（夹到 1–500，默认 500）、`linesLimit`（夹到 1–200，默认 200）；其余查询参数透传给 zoning/production/traffic | `cs2-diag/diagnostics-snapshot-v1`；`schema, snapshot, requestedDomains, domains, missing, coverage, warnings` | 单次主线程调用里调用既有只读处理器并把结果原样放进 `domains[name]`；某个域失败只写入 `missing[]`（status+error），其余域照常返回，不会整体 500；没有 `statistics` 域 |
| `/city/utility-topology` | `domain=all\|electricity\|water\|sewage`（默认 all）；`mode=summary\|full`（默认 summary）；`experimental=true`（`mode=full` 时**必须**才跑图模型；只给 full 会警告且 islands/buildings 为空）；`includeCarriers`（默认 full 时 true）、`includeBuildings`（默认 full 时 true）；`x,z,radius`（区域过滤，radius 默认 500）；`limit=1..5000`（默认 2000） | `cs2-diag/utility-topology-v1`；`schema, snapshot, domain, mode, experimental, confidence, summary, facilities, unrecognized, carriers, islands, buildings, unassigned, buildingsTruncated, unassignedTruncated, alerts, coverage, warnings` | `summary` 与 `/city/services` 同帧；`facilities` 来自真实 ECS 组件（产能/负载/启停/员工等）；`carriers` 扫 `UtilityLane` 载体（显式 PowerLine/Pipeline vs 道路内嵌 implicit）。**只有 `mode=full&experimental=true`** 才跑静态并查集模型给出 `islands/buildings/unassigned`，`confidence:"unverified-model"`、`nativeFlow:false`、`deficitEstimate` 只是估计值，**未校准、没有原生潮流/水压数据、永不产绿**；`unassigned[]` 列原因，不按最近设施猜测 |
| `/city/service-diagnostics` | `service=all\|deathcare\|healthcare\|garbage\|education\|fire\|police\|parks`（默认 all）；`includeBuildings`（默认 true）；`includeCoverage`（默认 false；只追加警告，不伪造容量/覆盖）；`x,z,radius`；`limit=1..500`（默认 200）、`offset`（默认 0） | `cs2-diag/service-diagnostics-v1`；`schema, snapshot, request, services, unmappedIcons, budgetCrossCheck, cityServiceWorkers, diagnostics, pagination, coverage, warnings` | 逐楼：`enabled/inactive/optionMask/employees/maxWorkers/staffedPercent/efficiencyRaw`（原始值，不换算百分比）/`flags/notifications/nativeRaw`；**`capacity/load/coverageScore/efficiencyPercent` 恒为 `null`**（原生容量/覆盖 B2b 未实现）。`budgetCrossCheck` 明确忽略不可信的 `service-budgets.buildings` 字段；未映射告警图标列入 `unmappedIcons[]`；服务归类部分依赖 prefab 英文名子串 |
| `/city/industry-diagnostics` | `scope=areas\|companies\|all`（默认 all）；`area=index:version`；`resource=<name>`（如 `Timber`）；`includeCompanies`（默认 true）；`includeIdle`（默认 false）；`limit=1..500`（默认 200）、`offset`（默认 0） | `cs2-diag/industry-v1`；`schema, snapshot, request, cityResources, topDeficits, topSurpluses, areas, companies, summary, pagination, coverage, warnings` | `cityResources/topDeficits/topSurpluses` 与 `/city/production` 同帧。`areas`：`reportedTotalExtracted` 原值、`reportedReliable`（值为 0 而全市在产 → false）、`actualExtraction:null`、flags、workProvider 等。`companies`：`employees` 读旧 Employee buffer（提取器已知读 0 → `employees_zero_suspect_extractor_gauge`、`employeesReliable:false`）；**`actualEmployees/inputs/outputStored/shortages` 一律 `null`**，`coverage.companyLedger:false`、`actualExtraction:false` |
| `/city/freight-diagnostics` | 不带参数=全量盘点；可选 `type=train\|ship\|airplane` + `cargo=true\|false` + `stops=index:version;…`（给了 `type` 或 `stops` 即进入 `proposal` 模式；缺 `type` 或 `stops` → 400） | `cs2-diag/freight-v1`；`schema, snapshot, stops, stopCount, cargoStops, cargoStopCount, outsideConnections, lines, existingCargoRoutes, statistics, stations, rail, issues, repairSuggestions, proposal, coverage, warnings` | **静态只读预检**：货站 active/inactive、外联、`statistics.cargoCount`、`rail` 物理连通分量（`physicalHintOnly:true`——物理连通 ≠ 可寻路）、`issues[]`/`repairSuggestions[]`（全部 `requiresHumanApproval:true, autoExecute:false`）。`proposal` 只复用创建线路的参数校验：`wouldCreate:false`、`noChanges:true`、`legs[].error:"native_pathfind_not_available"`、`toolErrors:["native_preview_not_implemented"]`。**原生 `POST /transit/routes/preflight` 未实现**（t10 P0-B4 降级为 P1 研究）；`pathFound/pathDistance` 恒 `null`；不建线、不改站 |
| `/city/toggle-impact` | 必填 `index`、`version`、`enabled=true\|false`（**提议的目标状态**，什么都不执行）；可选 `experimental=true`、`checkpointName=` | `cs2-diag/toggle-impact-v1`；`schema, snapshot, target, readOnly, writesPerformed, confidence, predicted, expectedAlerts, knownCaveats, rollbackPlan, coverage, warnings` | 只读回显当前 `enabled/inactive/optionMask/prefab/position/employees/toggleSupported`；`readOnly:true, writesPerformed:false` 恒为常量，**从不调用 `/build/toggle`**。默认 `confidence:"insufficient"`、`predicted` 各域 `null`、`risk:"unknown"`（不产绿）；只有 `experimental=true` 且目标是 `ElectricityProducer` 并接入静态模型岛屿时，才给 `confidence:"unverified-model"` 的电力余量预测（水/污水/服务仍 unknown）。`rollbackPlan.manualRollbackRequest` 只是数据（`executed:false`，需人工批准）。实体过期 → 404 |

只读示例（当前运行中的 t11 桥可用；t18 新参数见 §2.6）：

```powershell
curl.exe -s "http://127.0.0.1:8642/city/diagnostics/snapshot"
curl.exe -s "http://127.0.0.1:8642/city/diagnostics/snapshot?domains=overview,services,budget,notifications,production&notificationsLimit=300"
curl.exe -s "http://127.0.0.1:8642/city/utility-topology"
curl.exe -s "http://127.0.0.1:8642/city/utility-topology?domain=water&mode=full&experimental=true&limit=500"
curl.exe -s "http://127.0.0.1:8642/city/service-diagnostics?service=deathcare&limit=100"
curl.exe -s "http://127.0.0.1:8642/city/industry-diagnostics?scope=areas&limit=100"
curl.exe -s "http://127.0.0.1:8642/city/freight-diagnostics"
curl.exe -s "http://127.0.0.1:8642/city/freight-diagnostics?type=train&cargo=true&stops=162296:1;377385:1"
curl.exe -s "http://127.0.0.1:8642/city/toggle-impact?index=415215&version=1&enabled=false"
```

> 提醒：`index:version` 是易失实体引用（t10 实测期间 `717717:1` 就从存在变成 404），跨帧/外部操作后要重新从 `/city/buildings`、`/transit/stops` 或通知 `target` 取。部署、重启游戏、备份/回滚 DLL 都必须由用户批准并按 `DIAGNOSTICS-IMPLEMENTATION.md` §6 执行——**helpers 不会部署或重启任何东西**。

### 2.6 t18 后续诊断扩展字段（**源码 + `SkipDeploy` 离线构建 0/0；未部署；新字段从未在游戏内执行**）

> **状态（t21 后更新）**：实现见 `docs/V1-FOLLOWUP-IMPLEMENTATION.md`（t18 + t21 修复），需求取证见 `docs/V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`（t17，只读 GET + Game.dll 元数据）。t18 只改 `RequestHandlers.Diagnostics.Industry.cs`、`.Services.cs`、`.Freight.cs` 并新增 `RequestHandlers.Diagnostics.FreightProbe.cs`；**t21 仅在这三个文件里修复 t19 的三条 Low**（`FreightProbe.cs`/`Freight.cs` 的 V1-F1、V1-F2；`Services.cs` 的 V1-F3），未增删路由（仍 99 case），未改 t11 的 `snapshot`/`utility-topology`/`toggle-impact` 与任何既有路由的默认响应语义（只新增字段/参数）；未改 helper/tests。构建（`SkipDeploy=true --no-incremental`）：t18 首次构建 1,018,368 B（SHA-256 `e9d3731d…799c3`）；**t21 重建：0 警告 / 0 错误，仓库 `bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll` 1,026,048 B（mtime 2026-12-22 02:05:57，SHA-256 `0FE44C2BB870BAA16E5227DB16EC9AE9ADFC0494C0935DEF4C987912615A321D`）**（构建日志 `evidence/t18-followup-build.log` 为本地归档、已被 `.gitignore` 排除，未随仓库分发；末尾 t21 小节）。**已部署/运行中的仍是 t11 DLL 850,944 B（mtime 00:08:41，SHA-256 `c8566620…1162`）**：未覆盖、未重启；**要让运行中的桥返回下列新字段/参数，必须由用户批准部署这份 1,026,048 B 产物并重启游戏**（步骤与只读冒烟清单见 `V1-FOLLOWUP-IMPLEMENTATION.md` §5 与 `evidence/v1-followup-t18-verification-2026-12-22.md` §5；helpers 不做任何部署/重启）。**下列每个新字段都从未在游戏内出现过，属“未实机验证”**；t18/t21 只对已部署的 t11 端点做过少量只读 GET。**verifier 结论**：t19 复核 t18 源码与 Release 构建可交付（0 警告/0 错误；1,018,368 B 的 SHA-256 `e9d3731d…799c3` 与交付产物一致；已部署 t11 DLL 未动；无 blocker/medium；3 条 Low V1-F1/F2/F3 已在 t21 源码修复，t21 自检 45/45 模型+源码断言，非 C#/Unity 运行时测试）；t22 独立复核通过：V1-F1/F2/F3 全部关闭、独立重建 0/0 且哈希 `0fe44c2b…a321d` 一致、独立模型 33/33、无 blocker/medium/新 Low；仍未部署、未实机验证（§8.6 G）。

**A) `/city/industry-diagnostics` —— extractor 真实岗位/产出分层（t18）**

- 新参数：`includeRawComponents=true|false`（默认 false）、`inspect=index:version`（可选只读组件审计；实体不存在/陈旧 → 404 JSON）。原有 `scope/area/resource/includeCompanies/includeIdle/limit/offset` 不变。
- 每个 area 顶层（`areas[].extractorBuilding`）与对应 extractor 的 `companies[]` 条目都带 `extractorDiagnostics`（`method:"extractor-jobs-readonly-v1"`）：`available`、`company{entity,prefab,kind:"extractor"}`、`building{…}`、`companyPrefab{entity,name,industrialProcess{source,outputResource,outputAmount,maxWorkersPerCell,workPerUnit,isImport} | null,industrialProcessMissingReason}`、`queriesPresent[]`/`missingCompanyComponents[]`（`ExtractorCompanySystem` 需要的 9 项：`CompanyStatisticData, ExtractorCompany, PropertyRenter, Resources, PrefabRef, WorkProvider, UpdateFrame, CompanyData, Employee`；缺任一 → `gateReasons` 加 `company_missing_required_component`）、`propertyRenter{exists, property, propertyHasAttached, ownerParent}`、`area{known, cells, surfaceAreaTotal, cellSize:64.0, ownerSubAreaCount, lotAreas[], lotAreasTruncated, basis}`、`workforce{…}`、`raw{…}`。
- `workforce`：`employees`（公司 `Employee` buffer 长度）、`currentMaxWorkers`（公司 `WorkProvider.m_MaxWorkers`；**t17 已证 0 是该时刻游戏维护的真实岗位上限，不是读错层/缺失值**）、`maxWorkersSource`、`employeesSource`、`fittingWorkers`（`ceil(m_MaxWorkersPerCell * cells / 2)`，读 `IndustrialProcessData`：先公司实体再公司 prefab；缺失 → null + `industrial_process_data_missing`）、`fittingWorkersFormula`、`maxWorkersPerCell`、`outputResource`、`outputStored`（公司 `Resources` buffer 中该资源求和；`extractorBuilding.outputStored` 也改为真实求和）、`storageLimit`（`StorageLimitData.m_Limit` 基础值，未合并升级）、`outputFull`、`canGrow`（仅当 `employees == currentMaxWorkers && fittingWorkers - currentMaxWorkers > 1 && outputStored < storageLimit`；任一输入缺失 → null）、`gateReasons[]`、`assessment`、`predictedNextMaxWorkers`、`nextMaxWorkersIfUpdated`、`predictionOnly:true`、`rule`。
- `predictedNextMaxWorkers` **只是按 t17 反编译规则演算的预测，不写回游戏**：可增长时 `current<80 ? min(80,fitting) : current+1`；`current>5 && outputStored>=storageLimit` 时 `current-1`；否则不变。
- `gateReasons[]` 枚举：`company_missing_required_component, no_property_renter, property_missing_attached, owner_missing, owner_missing_subarea_buffer, area_cells_zero, industrial_process_data_missing, max_workers_per_cell_zero, fitting_workers_le_1, area_too_small_for_one_position, fitting_not_above_current, not_fully_staffed, output_storage_full, current_max_workers_zero`。`assessment` 取值：`company_not_processed_or_chain_incomplete`、`max_workers_per_cell_zero_expansion_never_helps`、`growth_gates_open_prediction_only`、`scale_below_one_position`、`output_storage_full_cap_may_shrink`、`waiting_for_workers_to_fill_current_cap`、`fitting_not_above_current_cap`、`unknown_gate_state`。
- 每个 area 另有 `extractorRaw{resourceAmount, maxConcentration, extractedAmount, workAmount, harvestedAmount, totalExtracted, workType, note}`；`reportedTotalExtracted`/`reportedReliable` 语义不变（t10 的“全 0”在 t17 被证明是**真实没有产出**，不是字段失效）；`actualExtraction/actualEmployees/companyLedger` 仍 false/null，不伪造。`coverage` 增加 `extractorJobs` 与 `rawComponents`/`inspection`。
- `includeRawComponents=true` 追加 `rawComponents{Workplaces_note, ExtractorFacilityOnCompany, UpdateFrame, resourcesFullBuffer}`：`Game.Companies.Workplaces/FreeWorkplaces` 是普通结构体不是 ECS 组件，**不能也不被当作岗位来源**；`ExtractorFacility` 只是动画/设施状态，**不是岗位依据**。
- `inspect=index:version` 返回 `inspection{entity, prefab, kind: extractor_area|company_or_workplace|building|other, readOnly:true, present[], absent[], raw{…}, extractorDiagnostics?}`（只读组件存在性 + 原值；对带 `PropertyRenter` 的公司附带 `extractorDiagnostics`）。ID 必须来自当前响应。

> **硬规则（t17/t18）**：**`0` 是真实的当前岗位上限（cap），但不能据此归因**。在读到新字段 `m_MaxWorkersPerCell / fittingWorkers / canGrow / gateReasons / assessment` 之前，**不得再建议“扩大特化区 / 拆旧重建 / 新增特化区”**——V1 已实测扩围 4.5×、重建全新 L1 并运行 1.5 h 后仍 `workers0/maxWorkers0`、Wood 0。只有 `assessment="growth_gates_open_prediction_only"` 才表示规则门槛看起来开着，且仍只是 `predictionOnly` 预测，不是保证。**Timber ≠ Wood**：t17 的 `/city/production` 显示原木 `Wood production 0 / maxProduction 0 / consumption 2,462,729 / balance -2,462,729 / stored 834,961`，而 `Timber production 2,027,850 / consumption 995,321 / balance +1,032,529 / maxProduction 2,027,850`——Timber 是另一条资源链，**不能把 Timber 产量当采掘区产出**（t10 曾把 Timber 当 surplus 举例，现予区分）。

**B) `/city/freight-diagnostics?probe=1` —— 只读铁路原因 probe（t18）**

- `probe` 的真值：`?probe`（空）、`1`、`true`、`yes`、`reason`、`rail` 才开启；其它值（如 `0`/`false`）不开启。`probe` 仍可和 `type=train&cargo=true&stops=…` 叠加（用于 `proposalPairs`）。
- **默认响应向后兼容（在 t18 构建的 DLL 中）**：不传 `probe` 时除新增 `railProbe:null` 与 `cargoStops[].runtimeStopFlags`（`TransportStop.m_Flags` 解码）外与 t11 相同；**当前运行中的 t11 DLL 连 `railProbe` 字段都没有**——用 `railProbe` 是否存在/null 区分版本。
- 传 `probe` 时顶层 `railProbe`（纯 ECS 只读枚举；**不调用** `RouteToolSystem`/`BridgeTransitToolSystem`/`PathfindSetupSystem`/`ApplyMode`/`Queue*`/`CreateEntity`，不建线、不改站、不 Apply）：
  - `method:"directed-lane-reachability-v1"`、`confidence:"graph-heuristic-not-native-pathfinder"`、`nativePathfind:false`、`applied:false`、`performedBy`、`directedGraphRules`。
  - `counts{edges, edgesWithTrackLane, edgesWithConnectionLane, edgesDirectionUnknown, trackLanes, connectionLanes, oneWayTrackLanes, twoWayTrackLanes, invertLanes, switchLanes, stationLanes, startingLanes, endingLanes, connectionLanesOutside, connectionLanesAllowCargo, connectionLanesTrainCompatible}`。
  - `routePrefab{name, resolved, locked, error, snapDistanceMeters, routeConnectionData}`；`routeConnectionDataMismatches[]`（`track_type_mismatch | route_connection_type_mismatch | authorization_required | access_connection_type_mismatch`，`confidence:"observed-ecs"`）。
  - `stops[]`（仅 **active** cargo train stop 与外联；inactive 旧站只在 `issues[]`）：`stop, entity, prefab, name, position, active, cargo, passenger, outsideConnection, stopFlags{known, flags, flagNames, active, allowEnter, accessRestriction, comfortFactor, loadingFactor, source}, transportStopData{…}, routeConnectionData, stationChain[{entity, prefab, enabled, hasCargoTransportStation, hasTransportStation, cargoTransportStationData, transportStationData, cargoTransportStationWorkAmount, routeConnectionData, nextOwner, attachedParent}], stationChainAnyCargoTransportStation, railAccessSource("owner_chain_edges" | "nearest_edges_midpoint_within_250m_heuristic" | "none"), ownedRailEdgeCount, railEdges[]（≤6）, startLanes[]（≤16）, startLaneCount`。
  - `pairs[]`（每个 active 本地 cargo train 站 × 每个 active cargo train 外联）：`{fromStop, toStop, reachable:true|false|null, direction:"from_to", directedHops, undirectedConnected, startNodeCount, targetNodeCount, startEdgeCount, targetEdgeCount, directionUnknownEdgesAtStops, reasonCodes[], confidence, nativePathfind:false, note}`。判定：有向可达 → `true`；无向不连通 → `false` `line_break_gap`；无向连通但只反向可达（存在 target→from 的有向路径：**t21 修复 V1-F1**——从目标节点集 `tn` 沿 `outArcs` 做 BFS 能到达源节点集 `sn`）→ `false` `one_way_against_route` + `native_unknown`（旧实现从 `tn` 沿 `inArcs` 与前向 BFS 等价，曾把这类反向单向 pair 误报为 `switch_no_turn_or_direction_conflict`；t21 起改为 `one_way_against_route`，`reachable` 的 true/false/null 安全语义不变，仍未实机验证）；无向连通且站点邻边含未知方向 → **`null`** `direction_unknown_edges_on_path`；否则 `false` `switch_no_turn_or_direction_conflict`；站点无轨道节点 → `null` `from_stop_no_rail_nodes | to_stop_no_rail_nodes`；非 `true` 时附 `native_unknown`。**未知方向的边不猜方向、不添弧**。
  - `proposalPairs[]`（仅当开启 probe 且请求是 `train&cargo=true&stops=…` 时产出；其他类型提案不产出）。
  - `blockers[]`（按 `code|scope` 去重；`confidence` 区分 `observed-ecs` / `observed-ecs-graph` / `hypothesis`）：`stop_missing_allow_enter, station_not_cargo_transport_station, station_no_owned_rail_edges, route_connection_data_missing_on_stop, stop_lane_not_found, stop_no_outgoing_lane, line_break_gap, one_way_against_route, direction_unknown_edges_on_path, switch_no_turn_or_direction_conflict` 等——**只列假说/观测，不写“确定原因”**。
  - `sampleEdges[]`（≤30，含 `direction/forwardAllowed/backwardAllowed/directionUnknown/trackLanes[]/connectionLanes[]/…`）、`existingCargoTrainLinesInService`（**t21 修复 V1-F2**，原硬编码 0：取本请求已解析的 `cargoRouteCounts["train"]`——`/transit/lines?limit=200` 中 `isCargo==true && type=="train"` 的行数；若响应无可解析 `lines` 数组或缺 `train` 键则为 `null` + `existingCargoTrainLinesUnavailableReason`，不伪造 0；同时输出 `existingCargoTrainLinesSource`，`nativePathInfo.reason` 随真实计数动态说明；部署后应与 `/transit/lines` 对账）、`nativePathInfo{available:false, reason}`、`coverage{…, nativePathfind:false, applied:false, limitations[]}`；顶层 `railProbeNativePathfind:false`、`coverage.probe`。
- **仍是启发式，不是原生寻路**：`reachable:true` 只代表按 `TrackLane/ConnectionLane/RouteConnectionData` 静态有向图推出来的可能，不保证游戏寻路/车辆净空/信号/调度会成功。**原生 `POST /transit/routes/preflight`（`ApplyMode.Clear` 工具帧预览）仍未实现**（保持 P1 安全评审：需在有游戏进程下多次证明零残留；`nativePathInfo.available:false`）；`proposal`/`proposalPairs` 不会建线（`wouldCreate:false`、`noChanges:true`），**不得据 `railProbe.reachable` 自动建线**；`/transit/routes/create` 不是探测工具（历史一次人工尝试返回 409 `PathfindFailed`，见 §8.6）。

**C) `/city/service-diagnostics` —— 有岗位数据子集的聚合 + 配置/运行容量字段（t18）**

- **岗位聚合改为“有岗位数据的楼子集”**：`workers = Σ Employee buffer 长度（有该 buffer 的楼）`；`maxWorkers = Σ WorkProvider.m_MaxWorkers（有该组件的楼）`；`staffedPercent = workers/maxWorkers*100`（max>0 时）。**staffed 子集 = 同时拥有 Employee buffer 与 WorkProvider.m_MaxWorkers 的楼；任何不在该子集内的楼都列入 `metrics.staffCoverage.excludedStaffSubset[]`（兼容别名 `excludedNoWorkplace` 同内容；t21 修复 V1-F3，原实现只收缺 MaxWorkers 的楼），绝不按 0 计**。每条 excluded 含 `entity/prefab/kind, hasEmployeeBuffer, employees, hasMaxWorkers, maxWorkers, reason`，`reason` 三选一：`missing_Employee_buffer`（有 WorkProvider.maxWorkers、进 maxWorkers 分母，但不贡献 workers，也不按 0 填充）/ `missing_WorkProvider_m_MaxWorkers`（有 Employee buffer、员工计入 workers，但不进 maxWorkers 分母，也不在 staffed 子集内）/ `missing_Employee_buffer_and_WorkProvider_m_MaxWorkers`（两者都无）。`staffCoverage{buildingsWithStaffData, buildingsWithMaxWorkers, staffMatchedBuildings, buildingsWithEmployeesOnly, buildingsWithMaxWorkersOnly, buildingsWithoutAnyStaffData, totalBuildings, aggregation, excludedStaffSubset[], excludedNoWorkplace[], excludedNoWorkplaceNote}`；`coverageFlags.staff` = 子集内员工与上限都齐全。**聚合公式不变**（只计同时有两者的楼求和；只有 MaxWorkers 的楼仍进 maxWorkers 分母并出现在 excluded；边界例：楼 A `MaxWorkers=10` 无 Employee buffer + 楼 B `5/5` → `workers=5, maxWorkers=15, staffedPercent=33.33, staffMatched=1, staffSubsetComplete=false, buildingsWithMaxWorkersOnly=1`）。t17 实机（t11 旧聚合）：deathcare 42 栋中 40 栋有数据（26×Crematorium01 20/20、12×Cemetery02 10/10、2×Cemetery01 18/18），2×`RuinsOldCemetery01` 无 `Employee`/`WorkProvider` → 旧聚合给出 `maxWorkers:null`；t18 部署后**预期** `workers:676, maxWorkers:676, staffedPercent:100.0`，2 座 ruins 进 excluded 并归 `kind:"ruin"`（不再混入 cemetery 计数；以部署后响应为准）。
- **旧字段语义不变**：逐楼 `capacity/load/loadPercent/coverageScore` 与 `metrics.capacity/load/loadPercent/coverageScore/coveredBuildings/uncoveredBuildings` **仍为 `null`**；`coverageFlags.capacity=false, load=false, coverage=false`——**原生覆盖率/容量仍未实现**（未读 `ServiceCoverageSystem`/`Game.Net.ServiceCoverage`，不伪造）。
- **新增真实可读字段（与旧字段分开，不冒充运行时覆盖率/容量）**：逐楼 `configuredCapacity`（+`configuredCapacityBasis`、`configuredCapacityUnavailableReason`）、`runtimeLoad`（+`runtimeLoadBasis`、`runtimeLoadUnavailableReason`）、`runtimeLoadPercentOfConfiguredCapacity`、`facilityData{}`：
  - deathcare：`DeathcareFacilityData{m_HearseCapacity,m_StorageCapacity,m_ProcessingRate,m_LongTermStorage}` → `configuredCapacity=storageCapacity`；运行时 `DeathcareFacility.m_LongTermStoredCount` → `runtimeLoad`；`nativeRaw.deathcareFacilityDecoded{hasAvailableHearses, hasRoomForBodies, canProcessCorpses, canStoreCorpses, isFull}`（flags 1/2/4/8/16 解码）；缺组件 → null + reason。
  - healthcare → `configuredCapacity=patientCapacity`（`HospitalData`；runtimeLoad null + reason）；garbage → `garbageCapacity`（`GarbageFacilityData`；runtimeLoad null + reason）；education → `studentCapacity`（`SchoolData`；runtimeLoad null + reason）；fire → `fireEngineCapacity`（`FireStationData`）；police → `patrolCarCapacity`（`PoliceStationData`）；parks → `maintenancePool`（`ParkData`；维护站 depot 通常无 → null + reason）。
- `metrics.configuredCapacity`（有数据的楼求和；`capacityCoverage{buildingsWithCapacity,totalBuildings,missing[],basis}`）、`metrics.runtimeLoad`（仅有运行时计数的楼，目前仅 deathcare 的 `LongTermStoredCount`；`loadCoverage{distribution}`）、`metrics.runtimeLoadPercentOfConfiguredCapacity`。
- **灵车统计**：逐楼 `hearses{known, reason?, ownedVehicles, hearses, corpseCapacity, corpseCapacityBasis, byFlag{returning,dispatched,transporting,atTarget,disembarking,disabled}, vehicles[]（≤40）, vehiclesTruncated}`——从 facility 的 `OwnedVehicle` buffer 读车辆 `Hearse` 状态与 `HearseData.m_CorpseCapacity` 求和；缺失 → `known:false` + reason。`metrics.native`（仅 deathcare 非 null）：`configuredHearseCapacity/configuredStorageCapacity/hearseCorpseCapacityTotal/ownedHearses/hearsesByState/…`、`basis`、`coverageNote`。
- 注意：prefab `*Data` 读的是**基础 prefab 实体**，未合并升级/`InstalledUpgrade`；`service-budgets.buildings` 仍不使用。

**部署后**的 t18 只读示例（**当前运行中的 t11 DLL 会忽略这些新参数、不返回新字段**；必须按 `V1-FOLLOWUP-IMPLEMENTATION.md` §5 获用户批准部署 t21 重建的 1,026,048 B 产物后才可用）：

```powershell
curl.exe -s "http://127.0.0.1:8642/city/industry-diagnostics?scope=areas&limit=50"                     # t11 字段（当前可用）
curl.exe -s "http://127.0.0.1:8642/city/industry-diagnostics?scope=areas&limit=50&includeRawComponents=true"   # t18 字段，部署后
curl.exe -s "http://127.0.0.1:8642/city/service-diagnostics?service=deathcare&limit=50"                # t11 字段当前可用；staffCoverage 等需部署后
curl.exe -s "http://127.0.0.1:8642/city/freight-diagnostics?probe=1"                                   # t18 railProbe，部署后
```

> **ID/version 是 reload-volatile 的，禁止硬编码**：同一存档同一帧，V1 旧记录里是 `1321174:5`、`808688:3`，t17 新进程读到的是 `74479:5`/`1469708:5`，之后版本推进到 `:7`（`74479:7`、`1469707:7/1469708:7/1469709:7`）；旧 ID 的 `/entity/inspect` 为 404、静态 proposal 报 `entity_not_found_or_stale_version`。每次从当前 `/transit/stops`、`/city/freight-diagnostics`、`/city/industry-diagnostics`、`/city/buildings` 或通知 `target` 动态取 `index:version`，并处理重载/版本变化。上文出现的 `1427666:7`、`74479:7`、`1469709:7`、`1398642:1`、`415215:1` 都只是 t17/部署当时的样本，**不是可用常量**。`inspect` 与 `?probe=1&type=train&cargo=true&stops=…` 的用法见 `V1-FOLLOWUP-IMPLEMENTATION.md` §5，其中 ID 一律从当前响应动态替换。

---

## 3. helpers 全工具速查

> 每个工具的完整参数、边界与测试清单在 [`../helpers/README.md`](../helpers/README.md)；用 `python helpers\<tool>.py --help` 可再核对。实现：`helpers/cs2_helpers/` 包内各模块，可执行别名在 `helpers/` 下（如 `helpers/runsteps.py`）。

### 3.1 共同约定

- **运行位置**：仓库根 `cs2-comayor\` 下 `python helpers\<tool>.py …`；或 `cd helpers` 后 `python <tool>.py …` / `python -m cs2_helpers.<module> …`。
- **配置优先级**：`--bridge-url` > `CS2_BRIDGE_URL` > `http://127.0.0.1:8642`（只许回环，否则 exit 2）。`--workdir` > `CS2_HELPER_WORKDIR`；写类命令必需。token 只从环境变量 `CS2MCP_TOKEN` 读。
- **workdir 用短绝对路径**，如 `C:\cs2-run\<城名>`：不要用仓库目录当 workdir，也不要写到很深的 scratchpad 路径（Windows 路径长度）；一个「城/一条工作流」一个 workdir。
- **workdir 里会出现**：`status.json`（`schema:"cs2-helpers/status-v1"`；`state, message, bridge, queue{file,sha256,total}, params, cursor{next_index,in_flight_index,in_flight_step_id,parent_split_of}, counts{complete,exists,skipped,failed,unverified}, cash, blocked{kind,since,detail}, last_result, job, tool_specific`）、`events.jsonl`（一行一 JSON，fsync）、`run.log`、`queue.pos`、`.lock`、`STOP`，以及各工具的输出：`diagnose.json`（doctor，§3.11）、`map/`、`plan/`、`rounds/`、`checkpoint/`、`build/`。
- **单写者**：`<workdir>\.lock`（`O_CREAT|O_EXCL`，记 `{pid, tool, run_id, started_at}`）。活着的持有者 → 立即 exit 4、`blocked.kind="lock_held"`、不写任何东西、不碰持有者的 `status.json`；死 PID 的陈旧锁自动接管（`lock.stale_taken`）。`mapscan` 不取锁；`runsteps --dry-run` 不取锁不写盘。
- **进度**：人类可读进度走 stderr；`--json` 时 stdout **只有**最终 JSON（runsteps 的 plan、grow/autopilot 的 status、mapscan 的摘要、district 的 plan、autopilot add 的摘要）。

**退出码（所有 CLI 共用，`cs2_helpers/__init__.py`）**

| code | 名字 | 含义 |
|---|---|---|
| 0 | OK | 全部步骤完成/跳过；`--dry-run` 打印了计划；grow dry-run 即使 `would_stop` 也是 0；doctor 完成体检（即使有红/黄/灰，除非触发 `--fail-on`/`--strict-paused` 门） |
| 1 | INTERNAL | 意外内部错误（尽量已写 `failed` 状态） |
| 2 | USAGE | 参数错、队列 schema 不合法、bridge URL 非法、队列变了却没给 `--from`（零请求） |
| 3 | PREFLIGHT | `/ping` 失败或 mod≠`CS2MCP`；无城市/不在 Game 模式；写之前桥不可达 |
| 4 | BLOCKED | `blocked.kind` ∈ `tool_busy`、`outcome_uncertain`、`lock_held`、`popup`、`sim_timeout`、`read_failure`（拆分中读不到现金，见 §5.3）、`budget_deficit`、`critical_alerts`、`import_fees`（后三者 grow）。**特例**：`doctor` 的 exit 4 是**诊断门触发**（`--fail-on red` 有红项 / `--fail-on yellow` 有黄或红项 / `--strict-paused` 时开始或结束 `/state` 不是 `paused:true`，或快照不稳定），不是写失败、没有 `blocked.kind`，报告仍会写出（§3.11） |
| 5 | RESERVE | `state="paused_for_reserve"`：现金跌破储备/现金地板 |
| 6 | FAILED | 某步失败、只拆成功一部分、critical 步失败，或 grid 任务 `failed` |
| 7 | CANCELLED | STOP/信号；或 grid 任务被外部取消 |

### 3.2 `cs2` — 客户端 + 只读探针

```powershell
python helpers\cs2.py ping --json      # GET /ping
python helpers\cs2.py state --json     # GET /state
```

```python
from helpers import cs2                       # 或 sys.path 加 helpers 后 import cs2
client = cs2.BridgeClient("http://127.0.0.1:8642")   # token 从环境变量 CS2MCP_TOKEN 读
print(client.ping()); print(client.get("/city/overview")["money"])
try:
    client.post("/build/road/connect", {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 0, "z2": 100})
except cs2.BridgeUncertain:                   # 写的结果未知：只读核对，绝不自动重试
    ...
```

错误模型（`helpers/cs2_helpers/bridge.py`）：`BridgeError`（4xx + error：已处理并拒绝）、`BridgeUncertain`（5xx/超时/重置/坏 200：结果未知）、`BridgeUnreachable`（连接被拒/GET 解码失败）。分类器：`is_busy / is_selection_busy / is_tool_busy / is_validation_rejected / is_locked / is_no_city / is_insufficient_funds / is_insufficient_permits`。只有**连接失败**重试一次（1 s 后）；写永不自动重试。

### 3.3 `mapscan` — 只读地图侦察（零 POST、不取锁）

```powershell
python helpers\mapscan.py --workdir C:\cs2-run\newcity --json
```

- 读取：`/state`、`/city/overview`、`/city/demand`、`/city/services`、`/city/tiles/list?limit=1000&features=false`、`/city/tiles`、`/city/terrain?resolution=N`、`/city/zoning`、`/city/zoning/cells`、`/city/labor`、`/city/buildings?limit=500`、`/city/resources?resource=…&resolution=32&clusters=8`、`/city/road-graph`（每 `--graph-step` m 采样一次，默认 1000 m，半径 `ceil(step*1.42)+40` ≤ 2000，limit 3000）。
- 选项：`--out DIR`（默认 `<workdir>/map`）、`--all`（全部地块而非仅已拥有）、`--cell-m M`（默认 200）、`--terrain-res N`（16–256，默认 64）、`--graph-step M`（100–1400，默认 1000）、`--http-timeout-s S`（默认 30）、`--json`。
- 产出：`<out>/map.json`（`schema:"cs2-helpers/map-v1"`：extent、tiles、roads、junctions_count、zoning、terrain、resources、buildings、summary、ascii、warnings）、`ascii.txt`（纯网格）、`raw/*.json`（原始响应）。
- 图例（每格取格心最近样本）：`~` 水（`waterDepth > 0.05`）；`H` 高速路中点；`+` 其他道路中点；`#` 有建筑/已占用区划格；`*` 自然资源聚类中心（仅在空陆地上；`fish` 只记入 `map.json`）；`.` 陆地。优先级：水 > 高速 > 路 > 建筑 > 资源 > 陆地。行从北（`z0` 最小）到南，列从西到东。
- 警告而非失败：`road_graph_truncated`、`roads_truncated`、`road_graph_fallback`、`buildings_truncated`、`buildings_unavailable`、`resources_<layer>_unavailable`、`tiles_truncated`、`terrain_malformed`。桥的 `/city/buildings` 上限 500，所以在超过 500 栋的城市里 `buildings_truncated`（`totalMatches > returned`）是常态（t4 自报的只读 dry-run 在约 20 万人口存档上见到 3557→500，未经 verifier 独立复跑）——`#` 仍靠已占用区划格补全，但别把 buildings 列表当全量。
- 预检失败（ping/mod/city）exit 3；必需读的 BridgeError exit 4。**水流方向不可判定**，警告会写进输出。

### 3.4 `district`（别名 `gridplan`）— 离线网格规划器（永不 POST）

```powershell
# 纯离线：给定原点，不访问桥
python helpers\district.py --workdir C:\cs2-run\newcity --x0 0 --z0 0 --cols 3 --rows 3 --road "Medium Road" --json
# 带已有路网/区划过滤、prefab 校验、按 profile 划区（会 GET 桥，仍不 POST）
python helpers\district.py --workdir C:\cs2-run\newcity --cols 3 --rows 3 --validate --skip-existing `
  --zone-types res_med,com_low --zone-ratios 70:30 --profile helpers\profiles\example.json --json
```

- 几何：`X[i] = x0 + block*i`（+x），`Z[j] = z0 - block*j`（−z）；先东西线（沿每个 `Z[j]`）再南北线（沿每个 `X[i]`）。默认 `--cols 3 --rows 3 --block 150`。每条线按 `--max-segment`（60–1500，默认 600）预切：能整块就整块，余数放最后一段（900 m → 600+300）。步骤 id `r-ewJJ[-sK]`、`r-nsII[-sK]`。
- `--road NAME`：**按名字原样使用**（默认 `Medium Road`；如 `Large Road`、`Small Road`）；`--axis-mode connect`（默认）发 `road.connect` + `--snap`（默认 8）；`build` 发 `road.build`（无 snap）。
- 原点：`--x0 X --z0 Z`，或全省略用已有路网锚定（GET `/city/roads?limit=500`，取离 `--near X,Z` 最近的路，否则最长的那条，以其中点对齐 `block` 格网，网格居中）；没有路 → exit 3，要求显式原点。
- 区划为可选项：`--zone-types "A,B"`（名字或 profile 逻辑键，`--profile` 时对 GET `/zones` 精确、大小写不敏感、仅未锁定）+ `--zone-ratios "70:30"`（最大余数分配；数量必须匹配）。沿列分带（`cols ≥ 类型数`），否则沿行，否则行主序铺开；矩形距道路中心线内缩 `--zone-inset`（默认 8 m），恒带 `overwrite:false`；最短边 ≥ 8 m。
- `--skip-existing`：GET 路网+格；按约 150 m 采样点判断，若 ≥ `--coverage-threshold`（0.8）的采样点被 `--existing-tolerance`（15 m）内且方向差 ≤ `--max-angle`（25°）的平行已有路覆盖则丢弃该道路步（垂直交叉不算）；区划矩形若含已划/已占格或已有路则丢弃；被丢弃的列在 `skipped_existing[]` / `zone_skipped[]`。
- `--validate`：GET `/prefabs?category=road&query=` 精确未锁匹配，再 `/prefabs/info`；若 `network.segmentLength` 更小则收紧有效 `--max-segment`（警告 `max_segment_tightened`）。
- 产出：步骤文件默认 `<workdir>/plan/steps.json`（`--out FILE` 改），计划 JSON 默认同目录 `district.json`（`--plan FILE` 改），`schema:"cs2-helpers/district-v1"`。步骤写盘前用 `runsteps.normalize_steps` 校验，保证可被 `runsteps` 接受。`--dry-run` 只是显式无操作（规划本来就不改游戏）。**给定 `--x0/--z0` 且不用桥特性时零请求、离线可跑。**

### 3.5 `runsteps` — 可恢复步骤队列

```powershell
python helpers\runsteps.py --workdir C:\cs2-run\newcity --queue C:\cs2-run\newcity\plan\steps.json --dry-run --json
python helpers\runsteps.py --workdir C:\cs2-run\newcity --queue C:\cs2-run\newcity\plan\steps.json --reserve 250000 --max-fails-per-tile 3
```

- 选项：`--queue FILE`（必填）、`--workdir DIR`（非 dry-run 必填）、`--reserve N`（别名 `--cash-reserve`，默认 250000）、`--from N`（0 起始）、`--busy-timeout-s S`（120）、`--busy-poll-s S`（2）、`--max-fails-per-tile N`（3）、`--http-timeout-s S`（30）、`--dry-run`、`--no-fsync`、`--save-confirm-wait-s/--save-confirm-timeout-s/--save-confirm-interval-s`（8/12/2 s）、`--json`。
- **队列格式**：JSON 数组；每步 `id`（可选，默认 `s0000…`，须唯一）、`action`（必填）、`params`（必填对象）、`critical`（默认 false：失败即中止）、`split_on_fail`（仅 road.*，默认 true）、`note`。未知字段/参数/动作在启动时拒绝：exit 2、零请求。

```json
[
  {"id": "save-start", "action": "save", "params": {"name": "CS2-NewCity-start"}, "critical": false},
  {"id": "r-ew00", "action": "road.connect",
   "params": {"prefab": "Medium Road", "x1": 0, "z1": 0, "x2": 600, "z2": 0, "snap": 8},
   "critical": false},
  {"id": "zone-a", "action": "zone.rect",
   "params": {"zone": "EU Residential Medium", "x1": 8, "z1": 8, "x2": 140, "z2": 140, "overwrite": false},
   "note": "only free cells; names must come from /zones"}
]
```

| action | 映射端点与参数（*斜体*为 runner 自己的参数） | 成功判定 |
|---|---|---|
| `road.connect` | `/build/road/connect` `prefab, x1, z1, x2, z2[, snap 0–50, e1, e2, cx+cz, force]` | 200 且 `built:true` 或 `placed:true` |
| `road.build` | `/build/road` 同上但无 `snap` | 200 且 `placed:true` 或 `built:true` |
| `zone.rect` | `/build/zone` `zone, x1, z1, x2, z2, overwrite`（`overwrite` 总是发送，默认 false；`zone:"None"` 必须在 schema 里显式 `overwrite:true`） | `zoned:true` |
| `place.building` | `/build/place` `prefab, x, z[, rotation, y, force]` | `placed:true` |
| `place.roadside` | `/build/place/roadside` `prefab, road("i:v"), side(left/right)[, t 0–1, gap, force]` | `placed:true` |
| `place.shoreline` | `/build/place/shoreline` `prefab, x, z[, force]` | `placed:true`（`dryRun` 回复永不算成功） |
| `tile.buy` | `/city/tiles/buy` `tiles:"idx:ver;idx:ver"`（1–50，去重，不支持 `x,z` 形式） | `purchased == 去重后数量`；记录 `cost, moneyAfter` |
| `demolish` | `/build/demolish` `index, version` | `demolished:true` |
| `toggle` | `/build/toggle` `index, version[, enabled]` | 200（记录 body） |
| `grid.build` | `/build/grid` `x0, z0, x1, z1, (dx, dz 或 xs, zs), minor[, major, medium, majorX, majorZ, mediumEvery, exclude, skipExisting, water, snap, gapMs, zone, force]`；*`poll_s`=1.0, `timeout_s`=1800*；从不发送 `dryRun` | 轮询 `/build/grid/status?id=&pieces=none` 到 `state=="done"` |
| `sim.run` | `/sim/run` `hours(0.1–96), speed(0.5–8，默认 4)[, dismissPopups:true]`；*`poll_s`=1.0, `timeout_s`=max(120, hours*900)*；轮询 `/state` | `paused==true` 且 `frameIndex >= targetFrame` |
| `save` | `/game/save?name=`，等 8 s 后轮询 `/game/saves` 至多 12 s | `saving:true`；`detail=save_confirmed` 或 `save_unconfirmed`（+warn，仍 complete） |

- **执行语义**：
  - **忙等**：步骤遇 409 busy → `waiting_busy`，轮询 `/build/tools/status` 直到工具全 `Idle` 且 `activeTool` 无 `Bridge`，再发同一请求；上限 `--busy-timeout-s` → exit 4 `tool_busy`，游标不动，普通重跑即续。重试仍忙（如选择工具开着而桥工具空闲）则退避 `--busy-poll-s`。
  - **长路拆段**：`road.connect`/`road.build` 被校验拒绝、直线长 > 150 m 且 `split_on_fail` 为真 → 拆成 `ceil(length/150)` 个等长直线子段（id `父id.s1…`，保留 prefab/snap/e1/e2/force，丢弃 `cx/cz`，**不再二次拆**）。某个子段被拒即停剩余；全成 → 父步 `complete`（`detail="split:<n>"`）；否则父步 `outcome="split"`、`detail="<成功>/<n>"`、`counts.failed+=1`、exit 6；`critical` 立即中止。**子段可续跑**：每建成一个子段就把进度写入 `status.json.tool_specific.partial_split`（`{index, step_id, action, total, ok, substeps}`）；在子段前 reserve 暂停、STOP/取消、子段忙等超时、子段结果不确定（重放需显式 `--from idx`）、以及下面“拆分中读不到现金”等情况下，已完成子段保留。下次允许该步运行时只发送 `ok+1..n` 子段，**不重发已被校验拒绝的父路**，也不重发已建子段；`step.split` 重发时带 `resumed_from`/`already_complete`，并伴随 `split.resume_available` 事件。该记录只在队列 sha256 未变且 index/step id/action/total/已完成子段 id 全部吻合时才被信任；父步完成或定稿为 split/failed 后删除。
  - **拆分中读不到现金（`read_failure`，不是 uncertain）**：子段循环里 `GET /city/overview` 失败（HTTP 错误、断连、桥不可达）或没有数字 `money` 时，待发子段**什么都没发**：`state="blocked"`、`blocked.kind="read_failure"`、exit 4、`last_result.outcome="pending"`、`last_result.detail="split_cash_precheck_failed"`、`split_progress={completed,total}`，`counts.unverified` 保持 0（不再落进 INTERNAL exit 1）。同一位置的 `no city loaded` 归约为 `state="failed"`、exit 3、`detail="split_cash_precheck_no_city"`。两种情况下已完成子段都记入 `last_result.substeps` 与 `tool_specific.partial_split`，`cursor.next_index`/`queue.pos` 留在父步索引；**普通重跑**从第一个未完成子段继续，不重发被拒父路或已建子段。
  - **每 625 m 瓦片熔断**：失败/部分拆分的 `road.*` 按计划中点归入 625 m 瓦片；同一瓦片累计 `--max-fails-per-tile`（3）次后，该桶后续道路步直接 `skipped`（`skip_reason="tile_blocked"`），不发请求。
  - **grid.build**：`done`→complete；`failed`→失败（记 error/summary/counts，exit 6）；外部 `cancelled`→exit 7；轮询超时→blocked `outcome_uncertain` 且**不**取消任务（它可能还在跑）；STOP→`POST /build/grid/cancel?id=` 后等终态→exit 7。
  - **sim.run（队列内）**：`forcedPause=="popup"` → 先取消，blocked `popup` exit 4；超时 → 取消，blocked `sim_timeout` exit 4；STOP → 取消 exit 7。**队列版不会因现金原因取消模拟**（用 `sim.py`/`grow` 的现金地板/门槛）。
  - **--dry-run**：校验队列，只读 `/ping` + `/state`，打印计划（`--json` 时 `schema:"cs2-helpers/plan-v1"`），不取锁、不写 workdir、不发 POST。预检失败 exit 3（t4 自报在本机实时桥跑过一次 exit 0：3×3 网格 = 8 条线 8 步；未经 verifier 独立复跑）。
  - **恢复规则**见 §5.4。

### 3.6 `sim`（`cs2_helpers.simstep`）— 有界推进模拟

```powershell
python helpers\sim.py --workdir C:\cs2-run\newcity --hours 1 --speed 2 --reserve 250000 --timeout-s 600
python helpers\sim.py --workdir C:\cs2-run\newcity --hours 2 --speed 4 --json --snapshot
```

- 选项：`--hours`（0.1–96，必填）、`--speed`（0.5–8，默认 4）、`--reserve`（默认 250000，记录用）、`--cash-floor`（默认 = `--reserve`；`0` 关闭）、`--dismiss-popups`（转发 `dismissPopups=true`）、`--poll-s`（1）、`--timeout-s`（300）、`--snapshot`（提前结束时也读摘要）、`--http-timeout-s`（30）、`--cash-check-interval-s`（5）、`--cancel-wait-s`（10）、`--json`、`--no-fsync`。
- 流程：预检 → `POST /sim/run` → 轮询 `/state` 到 `paused`；现金立即查一次、之后至多每 `--cash-check-interval-s` 查一次：`money < cash_floor` → `POST /sim/run?cancel=true`、等暂停 → `state="paused_for_reserve"`、exit 5。弹窗 → 取消、blocked `popup` exit 4；超时 → 取消、blocked `sim_timeout` exit 4；STOP → 取消 exit 7；5xx/畸形启动回复 → `outcome_uncertain` exit 4。
- 成功（或带 `--snapshot` 的提前结束）后读取 overview/labor/demand/services/budget/notifications，打印摘要行（也在 `status.json.tool_specific.summary` 与 `last_result.sim`）：`POP, MONEY, HAPPY, UNEMP, DEMAND res(l/m/h) com ind off, WATER fresh/sewage, POWER consumption/production, BUDGET balance (income, expenses), ALERTS total: top types`。

### 3.7 `grow` — 诊断驱动、带安全门的增长/健康循环（**默认 dry-run**）

```powershell
# 第 1 步永远是只读演练（零 POST；仍会写自己的 status/rounds/events 到 workdir）
python helpers\grow.py --workdir C:\cs2-run\newcity --profile C:\cs2-run\newcity\profile.json --rounds 1 --json
# 只有在人批准、已存档、有人值守时才谈 --apply
python helpers\grow.py --workdir C:\cs2-run\newcity --profile C:\cs2-run\newcity\profile.json --rounds 1 --apply --json
```

- 关键默认：`--rounds 1`（1–50）、`--reserve 250000`、`--mode full`（`light`：仅快照+建议+买地+存档）、`--profile FILE`、`--sleep 60`、`--speed keep`（显式 1–8 且 `--apply` 才设速）、`--checkpoint-every 3`、`--demand-threshold 30`、`--jobs-unemployment 10`、`--tiles-batch 4`、`--min-build-budget 1500000`、`--max-import-fees 0`、`--min-monthly-balance 0`、`--max-critical-alerts 0`、`--bins-m 150`、`--min-free-cells 12`、`--zone-max-fields 10`（0–10000，0=不限）、`--zone-max-ops 400`（1–100000，硬上限）、`--zone-max-consecutive-fails 20`、`--max-placements-per-key 1`、`--max-site-attempts 3`、`--busy-timeout-s 120`、`--allow-water-actions`（默认关）、`--apply` / `--dry-run`（互斥）。
  - `--zone-max-fields N`：每轮最多保留空闲格数最多的前 N 个 150 m 分箱来规划区划（0 = 不限；仍受下面的 ops 上限约束）。默认 10。
  - `--zone-max-ops N`：每轮逻辑 `POST /build/zone` 次数的**硬上限**，在象限递归内的每次尝试之前都检查；同一请求的传输级忙重试不重复计数。默认 400。语义详见下面第 4 条。
- 一轮顺序：预检 →（可选设速）→ 快照（必需：overview、demand、labor、services、budget、notifications?limit=300、service-budgets；可选：popups、loan、tiles/list?owned=all&limit=1000）→ 阻塞弹窗处理（`--apply` 发**一次** `/ui/popups/dismiss` 再读；仍阻塞 → exit 4 `popup`）→ profile 解析 → 安全门 → 建议 → 动作 → 写 `rounds/round-NNNN.json`（`schema:"cs2-helpers/grow-round-v1"`）。
- **安全门**（都在 `round.gates`，不要绕过）：
  - `cash`（硬）：`money >= reserve`；`--apply` 不满足 → exit 5 `paused_for_reserve`；dry-run 记 `would_pause_reserve:true`、exit 0。
  - `budget`（硬）：月 `balance >= --min-monthly-balance`（默认 0）；否则 exit 4 `blocked.kind="budget_deficit"`。
  - `alerts`（硬）：`critical_total <= --max-critical-alerts`（默认 0）；否则 exit 4 `critical_alerts`。critical 由内置正则 `CRITICAL_ALERT_RE` 判定（不是所有通知：缺水/缺电/缺污水/断电、污染/污染水、流行病/疾病、deathcare/hearse、破产等计入；`Mail Not Enough`、`Air Pollution` 不计入）——以 `gates.alerts.critical_types` 为准。
  - `imports`（软）：月 `Import*` 合计 ≤ `--max-import-fees`（默认 0）。超了：公用事业扩容动作可以照跑，之后的自由增长（服务、区划、买地）被拒——`--apply` exit 4 `import_fees`，dry-run 记 `would_stop:"import_fees"`。
  - 硬门在 dry-run 中表现为 `state:"done"`、exit 0、`would_stop`/`gates.hard_block` 有值（t4 自报在本机存档的一次只读 dry-run 中为 `Hearse Notification×5` → `would_stop:"critical_alerts"`；该次运行未经 verifier 独立复跑）。这不是命令失败，但**不要忽略它直接 `--apply`**。
- **`--apply` 实际可能写什么**（按优先级；全部有 profile 限定与预算复核）：
  1. 公用事业：供水/污水利用率 ≥ 80% → `add_pump`/`add_outlet`（产能为 0 只告警）；进口电或发电 < 消耗 → `add_power`。泵/排口仅当 `--allow-water-actions` + profile `services.pump/outlet` + 候选点（`water.pump_sites/outlet_sites` 或 `sites.pump/outlet`）+ `POST /build/place/shoreline?...&dryRun=true` 的 `computed.roadAccess` 可用 + 预算余量足够。
  2. 进口：`reduce_imports` 建议（列出 Import 行；对 `budgetPercent > 100` 的服务给 `estimatedUpkeep` 削减估算）。**不调用 `/city/service-budgets/set`**。
  3. 服务：从通知类别正则映射（workforce 类忽略）：healthcare→`clinic`、fire→`fire`、police→`police`、education→`elem`,`high`、garbage→`garbage`、mail→`post`、leisure→`park`、water→`pump`,`outlet`、electricity→`power`。只有逻辑键在 profile 里有**已解析且未锁**的 prefab **且**有候选点（`sites.<key>`）才放；预算检查 `money - reserve >= max(--min-build-budget, constructionCost)`；409 几何拒绝换下一个候选；成功后重读 overview；每键每轮至多 `--max-placements-per-key`。
  4. 区划（full）：`choose_zone_types`（失业率严格 > `--jobs-unemployment` 用 jobs 模式；回退 `[res_med,com_low]`/`[com_low,res_med]`）→ GET `/city/zoning/cells` → 只用 `zone==-1 && occupied==0` 的格，按 `--bins-m` 分箱，保留空闲格 ≥ `--min-free-cells` 的箱按空闲数排序，取前 `--zone-max-fields` 个（0=不限），合并成矩形，pad = cellSize/2，`POST /build/zone?...&overwrite=false`；409 且长边 > 16 m 且对半后仍 ≥ 8 m 则四象限拆分（深度 ≤ 4）。**`--zone-max-ops` 是整轮逻辑 `POST /build/zone` 操作的硬上限**：每次尝试（顶层矩形、每个象限、递归每一层）之前都检查，达到上限后不再发任何请求；被上限截断的矩形记为 `partial:true`（不算 ok 也不算 failed），`zones.truncated:true`，追加警告 `zone_max_ops_reached`（含 `ops, zone_max_ops, ok, failed, partial`），本轮继续并最终以 `done` 结束（**不是 exit 6**），下一轮可接着做；一次已计数尝试内部的传输级忙重试不重复计数。连续被拒叶子 ≥ `--zone-max-consecutive-fails` 或 20 次操作后成功率 < 0.5 → 熔断 `failed` exit 6；有矩形在完整尝试后仍失败（`failed > 0`）→ exit 6。
  5. 买地：与已拥有地块正交相邻（重叠 > 10 m、间隙 ≤ 1 m）的未拥有地块，按到已拥有面积加权质心距离排序，至多 `min(permitsRemaining, --tiles-batch, 50)`；钱/许可不足时批量减半到 1；其它 4xx → exit 6；`purchased != requested` → exit 6；`moneyAfter < reserve` → 立即 exit 5。
  6. 存档：每 `--checkpoint-every` 轮在 `<workdir>/checkpoint/save-<run>-r<N>/` 跑一个规范 `save` 动作（名字 `grow-<run_id>-r<N>`），确认语义同 runsteps。
- **dry-run 事实**：零 POST；但仍会 GET `/zones`、`/prefabs`、`/prefabs/info` 解析 profile，并写 `rounds/round-NNNN.json`、`status.json`、`events.jsonl`、`run.log`；`status.json.tool_specific` 里有 `dry_run, apply, gates, recommendations, warnings, would_stop, would_pause_reserve, last_round_file, checkpoint…`。
- **任何结果未知的写**：立即 exit 4 `blocked.kind="outcome_uncertain"`，绝不重放。STOP/信号 → exit 7；预检 → 3；用法/profile 错误 → exit 2 且零请求；意外 → 1。**每一轮都写 round 文件，即使提前停止。**

### 3.8 `autopilot` — 单进程交替 grow 与构建队列（**默认 dry-run**）

```powershell
# 往队列追加校验过的步骤（离线；不碰 queue.pos，不联系桥）
python helpers\autopilot.py --workdir C:\cs2-run\newcity --queue C:\cs2-run\newcity\queue.json add C:\cs2-run\newcity\plan\steps.json
# 只读演练
python helpers\autopilot.py --workdir C:\cs2-run\newcity --queue C:\cs2-run\newcity\queue.json --profile C:\cs2-run\newcity\profile.json --max-rounds 1 --json
# 实跑（仅在备份存档、人值守、已 dry-run 校准后）：显式 --apply
python helpers\autopilot.py --workdir C:\cs2-run\newcity --queue C:\cs2-run\newcity\queue.json --profile C:\cs2-run\newcity\profile.json --max-rounds 1 --apply --json
# 仅在人用只读端点核对之后，有意重放未决不确定的 build chunk（默认关；每次运行单独显式给）
python helpers\autopilot.py --workdir C:\cs2-run\newcity --queue C:\cs2-run\newcity\queue.json --profile C:\cs2-run\newcity\profile.json --max-rounds 1 --apply --allow-uncertain-replay --json
```

- 选项（默认）：`--queue FILE`（默认 `<workdir>/queue.json`；不存在=空队列）、`--build-threshold 400000`、`--reserve 250000`、`--chunk 20`（1–100）、`--pause 150`、`--grow-every 2`、`--grow-mode full|light`、`--tiles-every 3`（第 1, 1+N, … 轮；0 关闭）、`--checkpoint-every 8`、`--busy-cooldown-s 120`、`--busy-timeout-s 120`、`--busy-poll-s 2`、`--speed keep|1..8`、`--profile FILE`、`--road NAME`（默认 profile `roads.grid` 或 `Medium Road`）、`--max-rounds 1`（`0`=直到 STOP，仅 `--apply`）、`--allow-uncertain-replay`（`store_true`，默认关，仅 `--apply` 时有意义，人工确认后的重放逃生口，见下）、grow 透传项同 §3.7、`--apply` / `--dry-run`。
- `--apply` 的一轮顺序：
  1. **checkpoint**：`round % checkpoint-every == 0` → 规范 `save`，名字 `auto-r<round>`；若显式 `--speed`，之后重设速度。
  2. **grow**：`round % grow-every == 0` → 进程内 `grow.run_round`（共享 workdir，round 文件 `rounds/auto-r<round>.json`；exit 5/4/6/7 原样传播）。
  3. **tiles**：`(round-1) % tiles-every == 0` → GET `/city/tiles/list?owned=owned` + 已拥有范围内的路网；**已拥有地块中，在其 15 m 内缩范围内道路中点少于 4 个的**会被规划 150 m 路网（600 m 预切、snap 8），按质心距离插入 `queue[pos:]`；键记入 `tiles_done.json`（`queued/insufficient_size/done`）；已排队的不重复。
  4. **build**：`money > --build-threshold` 且还有步骤 → 用 `runsteps.QueueRunner` 在 `<workdir>/build/`（自己的 status/events/run.log）跑 `queue[pos:pos+chunk]`；autopilot 只按结构化的 `cursor.next_index` 推进 `queue.pos`（不确定的 chunk 消耗 0，`queue.pos` 停在同一索引；chunk 记录带 `queue.start_pos` = chunk 开始时 autopilot 的 `queue.pos`）。failed → exit 6；`outcome_uncertain`/`popup`/`sim_timeout` → exit 4；`tool_busy` → `waiting_busy`，`--busy-cooldown-s` 冷却（不发桥命令）后复查工具，仍忙 → exit 4，空闲则同 pos 进下一轮；reserve → exit 5。启动前与每次 `run_chunk` 前都要过下面的“未决不确定写”门。
  5. **pause**：`--pause` 秒不发任何桥命令（STOP 可打断；dry-run 与最后一轮不睡）。
- **调度提醒**：默认 `--grow-every 2` 时，**第 1 轮不跑 grow**（grow 在第 2、4… 轮）；`--checkpoint-every 8` 时第 1 轮也不存档。所以 `--max-rounds 1` 的演练只做 tiles 规划 + build 规划（t4 自报在本机存档的一次只读 dry-run 中，tiles 规划给出 194 块地 / 1552 个道路步骤；该次运行未经 verifier 独立复跑——这个“缺路”启发式没在成熟城市校准过；在现有大城上先用 `--tiles-every 0` 或不要 apply）。
- **未决不确定写默认拒绝（F-1 修复后的行为）**：每次 `--apply` 启动时（取锁、读 `queue.pos` 之后，**任何桥请求之前**）以及每个 `run_chunk` 之前，autopilot 读取 `<workdir>\build\status.json`。当 `tool=="runsteps"` 且满足任一条件即视为“未决不确定写”：`state=="blocked"` 且 `blocked.kind=="outcome_uncertain"`；`state=="running"` 且 `cursor.in_flight_index` 非空（chunk 进程在写进行中死掉）；`last_result.outcome=="unverified"`；或文件存在但不可读 / 不是 JSON 对象（fail closed）。**该检查故意不看 chunk sha256 或 `queue.pos`**——不确定的那一步可能仍落在即将运行的 chunk 里，所以普通重跑不得再发 build 写。
  - **默认（未给逃生口）**：`autopilot --apply` 拒绝运行——exit 4、`state="blocked"`、`blocked.kind="outcome_uncertain"`、`tool_specific.phase="refused_uncertain"`、`tool_specific.uncertain_gate={refused:true, replay_allowed:false, replayed:false, pending:{kind, state, blocked, in_flight_index, in_flight_step_id, next_index, last_result, chunk{file, sha256, total, start_pos}, path, detail}}`；事件 `autopilot.uncertain_refused`（warn）+ `run.end`。**零新桥请求（连 GET 都不发）**，`queue.pos` 与 `build/status.json` 原样不动。已解决的普通状态（`done`、`failed`、`cancelled`、`paused_for_reserve`、blocked `tool_busy`/`popup` 等）不触发此门。
  - **逃生口 `--allow-uncertain-replay`**（默认关，仅 `--apply` 时有意义，**每次运行单独显式给**）：只在人用只读端点核对之后，用于**有意重放**该 chunk。启动发 `autopilot.uncertain_replay_allowed`（warn），gate 记 `replay_allowed:true, replay_flag:"--allow-uncertain-replay", refused:false`；chunk 将要运行时发 `autopilot.uncertain_replay`（warn，带 `round, kind, chunk_sha256, start_pos, pending`，message 以 `REPLAY (--allow-uncertain-replay):` 开头），`gate.replayed:true`；结果里 `replayed_uncertain:true` 写入 `tool_specific.last_chunk`、`last_result` 与 `autopilot.build.result` 事件（message 含 `[REPLAY --allow-uncertain-replay]`），events.jsonl / run.log 都留痕。重放 chunk 一旦以已解决状态结束，`build/status.json` 被覆盖、gate 清除（之后普通重跑恢复允许）；若重放后仍是不确定，下一次普通运行会再次被拒。`status.params.allow_uncertain_replay` 记录本次是否带了该开关。
  - **dry-run 与 `add`**：dry-run 永不拒绝、永不重放——`build/status.json` 有未决不确定写时仍 exit 0、`state:"done"`，`tool_specific.uncertain_gate={refused:false, replay_allowed:false, replayed:false, pending:{...}}`，向 `tool_specific.warnings` 追加 `uncertain_build_pending`，发 `autopilot.uncertain_pending`（warn）；`--allow-uncertain-replay` 在没有 `--apply` 时无效。`add` 不读这个门、从不联系桥，照常校验并追加，不碰 `queue.pos` 或 `build/status.json`。
- **dry-run（无 `--apply`）**：grow 轮走 dry-run，build 块只在 events/status 里列出（`planned_chunks`），tiles 只规划（`would_queue`），不睡 pause，**不写** `queue.json` / `queue.pos` / `tiles_done.json` / `build/`；零 POST（测试断言）。仍会取 workdir 锁并写 `status.json`/`events.jsonl`/`run.log`（包括上面的 `uncertain_gate`/`uncertain_build_pending`，若有）。
- `add`：`autopilot --workdir DIR --queue FILE add STEPS.json`——解析并用 `runsteps.normalize_steps` 校验（并与已有队列合并查重 id），原子追加到队列，**不碰 `queue.pos`、不联系桥**；输入非法 exit 2 且队列不变；`--json` 输出 `schema:"cs2-helpers/autopilot-add-v1"`。
- 退出码同全局；`status.json.tool_specific` 含 `phase, dry_run, apply, autopilot_round, grow_rounds, build_steps_done, queue_pos, queue_total, planned_chunks…`。

### 3.9 Profile（`profile-v1`）：逻辑名 → 本城真实 prefab 名 + 候选点

[`../helpers/profiles/example.json`](../helpers/profiles/example.json) 是**模板，不是可用配置**：每个非空名字都只是示意占位（如 `EU Residential Medium`、`Medium Road`），**必须替换成你这条存档里 `GET /zones` 与 `GET /prefabs?category=building` 返回的真实名字**。其中 `zones.com_high` 故意写成 `CHANGE_ME_commercial_high`（**不是真实 prefab 名**）：照抄不改会在运行时得到 `profile_zone_missing` 警告并禁用该键（`com_high`），直到你填入真实的商业高密度区划名。拿模板跑一次只读 dry-run 做冒烟可以，但别把它当已校准的配置。

```json
{
  "schema": "cs2-helpers/profile-v1",
  "zones":    {"res_med": "<real zone name from /zones>", "com_high": "CHANGE_ME_commercial_high", "com_low": "<...>", "office": "", "industry": ""},
  "services": {"pump": "", "outlet": "", "power": "", "post": "", "clinic": "", "elem": "", "high": "",
               "park": "", "police": "", "fire": "", "garbage": ""},
  "water":    {"pump_sites": [], "outlet_sites": []},
  "sites":    {"clinic": [], "fire": [], "police": [], "elem": [], "high": [], "garbage": [],
               "post": [], "park": [], "power": []},
  "roads":    {"grid": "Medium Road"}
}
```

- `zones`：逻辑键 → 区划名（用于 `district --zone-types` 与 grow 的选型过滤）；`services`：逻辑键 → 建筑 prefab 名；`water.pump_sites/outlet_sites` 与 `sites.<key>`：`[x, z]` 或 `{x, z}` 候选坐标（**世界米，必须是人核实过的位置**）。
- 空字符串忽略；缺失或锁定（`locked:true`）的名字在运行时被禁用并记警告，**从不猜**。`com_high` 占位写成 `CHANGE_ME_commercial_high` 就是为了让“复制模板却没改”在 `profile_resolved`/警告里一眼可见（`profile_zone_missing`），而不是被误当成真实名字。没有 profile 的 grow 只能做需求/区划/买地/建议，不会放置任何建筑。
- 坐标候选怎么来：用 `mapscan` 的 ASCII 图 + `/city/buildings/near` + 游戏画面/截图 + `/build/place/shoreline?dryRun=true` 的 `computed.roadAccess` 人工核实；不要从地形栅格推水流方向。

### 3.10 典型开城流程（start → mapscan → district → runsteps → sim → grow → milestone checkpoint）

> **状态说明**：下面是从 P0 契约与各工具实现拼出的**目标流程**。标 ✅ 的只读段只是 t4 自报曾在实机做过只读 dry-run（**未经 t5 verifier 独立复跑**；t5 验收时实时桥 `paused:false`，live smoke 已跳过，t4 的临时工件也未留档，详见 §8.2）；标 ⚠️ 的写段**从未在实机运行过**，只在实现者离线测试与 verifier 独立假桥 E2E 中验证。第一次实机请按 §5/§7 由人值守、先备份、小步冒烟。所有 `C:\cs2-run\newcity` 都是示例短路径，可换成任意短的绝对路径；`<城名>` 换成实际城名。在仓库根目录 `<repo>` 下执行。

```powershell
$W = 'C:\cs2-run\newcity'                 # workdir（短路径，不在仓库里）
$P = "$W\profile.json"                    # 你的 profile（先照 profiles\example.json 复制再填真实名字）
New-Item -ItemType Directory -Force -Path $W | Out-Null
```

**Step 0 · start（人来做载入，你只读体检）** ✅ 只读段

- 由**人**启动游戏/载入存档/（必要时）暂停；helpers 不启动、不退出、不重载游戏。后台启动与 CDP 见 [`co-mayor-notes.md`](co-mayor-notes.md)（`tools/launch_hidden.ps1`、`tools/cdp.mjs`、`tools/camshot.mjs`）。
- 你读：`python helpers\cs2.py ping --json`、`state --json`、`curl.exe -s ".../build/tools/status"`、`".../ui/popups"`，再按 §1.1 读完 budget / loan / service-budgets / notifications / services / demand / labor / saves。记下基线（钱、月结余、Import*、告警、人口、幸福/健康）。

**Step 0b · doctor 只读体检（红/黄/绿/灰，只 GET）** ✅ 只读（t12 自报做过只读 live smoke，数值见 §8.5）

```powershell
python helpers\doctor.py --workdir $W --json --color never
# 或：把同一份 JSON 报告另存，并对红项设门（有红项则 exit 4，报告仍写出）
python helpers\doctor.py --workdir $W --out "$W\doctor-report.json" --fail-on red
```

    看 `overall`、`summary{red,yellow,green,gray}` 与 `checks[]` 里的红/黄项；`data_truncated` 与 `diagnostics.missing` 是**正常降级**（t11 六条端点已部署，正常应为 `available`；若为 `missing` 说明运行的是旧 DLL 或路由不可用，不影响 `overall`——t13 实机记录的 `missing` 是部署前的状态）。doctor **只读**：不取锁、不暂停、不改速、不修复任何东西——红/黄项只是提示，按 §3.11 的解释回到预算/告警/服务/交通等对应章节，由人或经批准后的步骤处理。带上 `--profile $P` 可顺带只读校验 profile 名字解析（不影响 `overall`）。

**Step 1 · 读基线并存 `start` 检查点** ⚠️ 写（先备份存档文件夹）

```powershell
# 最小队列：只存档
@'
[{"id": "save-start", "action": "save", "params": {"name": "CS2-<城名>-start"}, "critical": true}]
'@ | Set-Content -Encoding utf8 "$W\save-start.json"
python helpers\runsteps.py --workdir $W --queue "$W\save-start.json" --json
curl.exe -s "http://127.0.0.1:8642/game/saves"
```

    通过标准：exit 0、`detail=save_confirmed`（或 `/game/saves` 里看到该名字）、`state=="done"`。存档是后面一切的回滚点。

**Step 2 · mapscan（只读地图侦察）** ✅

```powershell
python helpers\mapscan.py --workdir $W --json
Get-Content "$W\map\ascii.txt" -Encoding utf8 -TotalCount 40
```

    找：高速公路/入口、河湖岸线（`~`）、平地、已有路网（`+`/`H`）、已占用地（`#`）、资源点（`*`）；看 `warnings`（截断/回退）。**不要**从 `~` 推断水流方向。用 `--all` 看全图、`--cell-m 100` 看细节。

**Step 3 · 核对该城已解锁的 prefab 与区划名（只读）** ✅ 只读

```powershell
curl.exe -s "http://127.0.0.1:8642/zones"
curl.exe -s "http://127.0.0.1:8642/prefabs?category=road&query=Road"
curl.exe -s "http://127.0.0.1:8642/prefabs?category=building&query=Water"
curl.exe -s "http://127.0.0.1:8642/prefabs?category=building&query=Police"
```

    用真实名字填 `$P`（§3.9）。锁着的先别碰。

**Step 4 · district 规划第一片街区（离线出步骤，不写游戏）** ✅

```powershell
# 4×4 街区示例（新城市从高速入口旁小块开始；--road 用已解锁的路名）
python helpers\district.py --workdir $W --x0 <X0> --z0 <Z0> --cols 4 --rows 4 --block 150 --road "Medium Road" --json
# 想先校验路名/已有路网/加区划（仍不 POST）：
python helpers\district.py --workdir $W --x0 <X0> --z0 <Z0> --cols 4 --rows 4 --road "Medium Road" --validate --skip-existing --json
# 产出：$W\plan\steps.json 与 $W\plan\district.json
```

    注意：默认 `Medium Road`、150 m 块、600 m 预切、+x/−z；区划是 opt-in（`--zone-types`/`--zone-ratios`，恒 `overwrite:false`）。先在 ASCII 图上确认网格不落水/不压已有建筑。

**Step 5 · 用 runsteps 的只读计划验收（accept the plan）** ✅

```powershell
python helpers\runsteps.py --workdir $W --queue "$W\plan\steps.json" --dry-run --json
```

    通过标准：`schema=="cs2-helpers/plan-v1"`、`total` 等于步骤数、每步 method/path/params 看起来正确、exit 0。**这一步不写游戏、不取锁、不写 workdir。**

**Step 6 · runsteps 真跑（第一批：小块、暂停或低速、有人在看）** ⚠️ 写

```powershell
# 建议先暂停模拟（人工批准后）：curl.exe -s -X POST "http://127.0.0.1:8642/sim/control?paused=true"
# 后台/另一终端跑；不要在本进程中途掐断；要停就放 STOP 文件或 Ctrl+C
python helpers\runsteps.py --workdir $W --queue "$W\plan\steps.json" --reserve 250000 --max-fails-per-tile 3 --json
```

    期间/之后看：`Get-Content "$W\run.log" -Tail 30 -Encoding utf8`、`(Get-Content "$W\status.json" -Raw | ConvertFrom-Json) | Select-Object state,message,counts,blocked,cash`。通过标准：exit 0、`state=="done"`、`counts.failed==0`、`counts.unverified==0`；回读 `/city/overview.money` 与 `/city/roads`/`/city/zoning` 确认真的建出来了。遇到 exit 4/5/6/7 按 §5 处理。**先只跑小队列（几条路 + 一次 save）验证整条链路，再放量。**

**Step 7 · sim 推进一小段并复核** ⚠️ 写（`POST /sim/run`）

```powershell
python helpers\sim.py --workdir $W --hours 1 --speed 2 --reserve 250000 --timeout-s 600
# 免弹窗（仅当你确认可以关掉阻塞弹窗）：加 --dismiss-popups
```

    通过标准：exit 0、摘要里 `POP/MONEY/...` 出来了、`/state.simulation.paused==true`；马上回读 budget/notifications/services，和 Step 0 对比。**不要一口气 8× 长跑。**

**Step 8 · grow：先只读 dry-run，读 round 文件；再由人批准 `--apply` 1 轮** ✅ dry-run / ⚠️ apply

```powershell
python helpers\grow.py --workdir $W --profile $P --rounds 1 --mode full --json
# 读：$W\status.json（tool_specific.gates / recommendations / would_stop）与 $W\rounds\round-0001.json
# 只有 gates 全部 ok、建议合理、已存档、人点头后：
python helpers\grow.py --workdir $W --profile $P --rounds 1 --apply --json
```

    通过标准：dry-run exit 0 且零 POST（看 `dry_run:true`）；`gates.cash/budget/alerts/imports` 符合预期；apply 后 exit 0、`rounds/round-0001.json` 的 `actions`、`tiles`、`checkpoint` 与回读的 `/city/overview.money`、`/city/notifications` 一致。若 `gates.alerts.ok==false` 等硬门在 dry-run 里出现（`would_stop`），**先处理告警，不要直接 apply**。水务动作默认关闭；要开必须 `--allow-water-actions` 且 profile 有已核实候选点。

**Step 9 · （可选，最后才用）autopilot：先 dry-run，再显式 `--apply`** ✅ dry-run / ⚠️ apply

```powershell
python helpers\autopilot.py --workdir $W --queue "$W\queue.json" add "$W\plan\steps.json"   # 追加构建步骤，不碰 queue.pos
python helpers\autopilot.py --workdir $W --queue "$W\queue.json" --profile $P --max-rounds 1 --json
python helpers\autopilot.py --workdir $W --queue "$W\queue.json" --profile $P --max-rounds 1 --apply --json   # 人批准后
```

    检查 `status.json.tool_specific.planned_chunks`、events 里的 `autopilot.tiles.plan`/`autopilot.build.plan`；确认 `queue.pos` 只在 apply 后前进；每轮后回读并考虑存里程碑。

**Step 10 · milestone checkpoint（每阶段收尾）** ⚠️ 写（存档）

```powershell
@'
[{"id": "milestone", "action": "save", "params": {"name": "CS2-<城名>-milestone-50k"}, "critical": true}]
'@ | Set-Content -Encoding utf8 "$W\save-milestone.json"
python helpers\runsteps.py --workdir $W --queue "$W\save-milestone.json" --json
curl.exe -s "http://127.0.0.1:8642/game/saves"
```

    通过标准：新存档出现在 `/game/saves`（名称、时间、人口、money 对得上）；向人汇报 before/after 表（钱、月结余、Import*、LoanInterest、人口、幸福/健康、需求、失业、水/电/污容量与消耗、告警 top 类型、已完成/跳过/失败/未验证步骤数）。里程碑建议 5k/10k/20k/50k… 按城市实际增长设定。

**阶段验收表**

| 阶段 | 通过标准（进下一阶段的门） | 不通过 |
|---|---|---|
| start 读基线 + save-start | 桥/城市 OK；`/game/saves` 有 start 存档 | 先解决桥/存档；不进入改动 |
| doctor 只读体检 | exit 0（或用了 `--fail-on` 后 exit 4 且报告已写出）；已读 `overall`/`summary`/红项 | 读 `checks[]` 与 `diagnostics.missing`（缺端点=正常降级）；红/黄项按 §3.11 对照处理，**不要用 doctor 触发写** |
| mapscan | exit 0；`map.json`+`ascii.txt` 产出；已读 warnings | 缺数据项看警告；必需读失败 exit 4 先修桥连接 |
| district plan | steps 合法、`runsteps --dry-run` exit 0；不压水/不压已建 | 换原点/路名/网格；`--validate` 查 prefab |
| runsteps 第一批 | exit 0、failed=0、unverified=0；回读确认路/区真的存在；money 对账 | 按下表 §5 定位 exit 4/5/6/7；不要叠下一批 |
| sim 1–2 h | exit 0、暂停、摘要与回读一致；好/坏变化都记录 | 现金地板 exit 5 → 先救财政；`popup`/超时 → §5 |
| grow dry-run | exit 0、`dry_run:true`、gates 清楚、推荐可解释 | `would_stop` 硬门先处理；不要直接 apply |
| grow --apply 1 轮 | exit 0、round 文件与回读一致、支出与储备 OK | 任一 uncertain/blocked → 停、核对、再决定 |
| milestone save | `/game/saves` 可见新里程碑存档 | 再存一次/换名；未确认前不宣称已存档 |

---

### 3.11 `doctor`（别名 `diagnose`）— 只读红/黄/绿/灰体检

实现：`helpers/cs2_helpers/doctor.py`（模板 `helpers/cs2_helpers/diagnose.py` 为别名）＋可执行别名 `helpers/doctor.py`、`helpers/diagnose.py`；测试 `helpers/tests/test_doctor.py`（19 条离线）。完整参数见 `python helpers\doctor.py --help` 与 [`../helpers/README.md`](../helpers/README.md) 的 `doctor` 一节；需求规格见 [`DIAGNOSTICS-REQUIREMENTS.md`](DIAGNOSTICS-REQUIREMENTS.md) §3。

```powershell
python helpers\doctor.py --workdir C:\cs2-run\newcity --json --color never
python helpers\doctor.py --workdir C:\cs2-run\newcity --out C:\cs2-run\newcity\doctor-report.json --fail-on red
python helpers\doctor.py --workdir C:\cs2-run\newcity --checks finance,utilities,alerts,traffic --profile C:\cs2-run\newcity\profile.json --json
python helpers\diagnose.py --workdir C:\cs2-run\newcity --skip-diagnostics --json
python helpers\doctor.py --workdir C:\cs2-run\newcity --strict-paused --fail-on yellow
```

- **只读保证（代码强制）**：所有请求都是 `GET`（外加 `/ping`），经 `ReadOnlyClient`（它的 `post()` 直接抛 `AssertionError("doctor is read-only: POST is forbidden")`）再包 `RecordingClient`（把每次调用记进 `endpointsUsed[]`）。**不取写者锁、不调用 `/sim/*`、`/game/save`、`/build/*`、弹窗或任何会改状态的端点，不暂停、不改速、不写游戏。** 输出只写本地 workdir（以及 `--out` 指定文件）。
- **可以读运行中的游戏**：默认允许未暂停/漂移——若模拟在推进（帧在动）或暂停/速度状态改变，`consistency` 检查转黄、报告 `snapshot.stable:false`、记 `snapshot_drift` 警告。**`--strict-paused` 比 `stable` 更严（t15 修复后的行为）**：要求**开始与结束两次 `/state` 都是 `paused:true`**，**并且**快照稳定（同城、`framesElapsed==0`、暂停/速度未变）；任一不满足（`stable!=true`、`start.paused!=true`、`end.paused!=true`；`paused` 缺失/null 视为未暂停）→ 触发 `strict_paused` 门 **exit 4**（报告仍写出；`report.gate.strict_paused_ok=false`、`report.gate.strict_paused_reasons` 与 `gate.reasons[0].detail` 列出每个未满足条件）。所以“未暂停但帧没动”在 `--strict-paused` 下也会 exit 4。doctor 从不替人暂停。
- **输出**：`<workdir>\diagnose.json`（`schema:"cs2-helpers/diagnose-v1"`、`tool:"doctor"`、`mode:"read-only"`；`--out FILE` 另存同一份 JSON）、`status.json`（`tool:"doctor"`、`state`、`tool_specific.overall/summary/exit_reason/report`）、`events.jsonl`、`run.log`。`--json` 把报告打到 stdout；否则打印普通表格（`--color always` 或 TTY 下 `--color auto` 且未设 `NO_COLOR` 才有 ANSI 色；`--color never`/非 TTY 为纯文本）。
- **报告结构**：`snapshot{start,end,stable,drift{framesElapsed,speedChanged,cityChanged}}`、`overall`、`summary{red,yellow,green,gray}`、`checks[]`（每项 `id, domain, title, status(red|yellow|green|gray), value, unit, thresholds, summary, evidence, coverage(complete|partial|unavailable), notes`）、`domains{}`、`diagnostics{}`、`data_truncated`、`truncation[]`、`profile`、`warnings[]`、`errors{}`、`endpointsUsed[]`、`gate{}`、`outputs{}`。
- **颜色规则**：`overall = red` 若任一红；否则有黄或灰 → `yellow`；否则 `green`。**灰/部分结果永不提升为绿**：数据源缺失的检查是 `gray`、`coverage:"unavailable"`、`value:null`。
- **29 项检查（全量时）与默认阈值**（全部可由 flags 覆盖；阈值是启发式，不是唯一真理——见 `--help`）：
  - `consistency`：比较首尾 `/state`；同城、`framesElapsed==0`、暂停/速度未变才绿；运行中/漂移 → 黄；城市变了或末尾 `/state` 失败 → 红。（`stable` 只看是否漂移；要强制“已暂停”请用 `--strict-paused`，它额外要求首尾 `/state` 的 `paused:true`。）
  - `finance.cash`（红 `money<0`；黄 `money < --cash-reserve`，默认 250000）、`finance.monthly_balance`（红 `balance<0`；黄 `balance < income*--balance-yellow-ratio`，默认 0.05；`balance` 缺失时按 income ± totalExpenses 推导）、`finance.loan_interest`（绿 0；黄 >0；红 >`--loan-red`，默认 100000；用预算行 `LoanInterest` + `/city/loan`）、`finance.import_fees`（绿 0；黄 >`--import-yellow` 默认 0；红 >`--import-red` 默认 100000；汇总 `Import*` 支出行）。
  - `utilities.water`（`/city/services` 的 fresh 与 sewage 负载：两者都 `< --water-yellow` 默认 80% 才绿；任一 ≥80% 黄；≥`--water-red` 默认 95%，或 `capacity<=0` 且 `consumption>0` 红；水/污告警图标会升级：严重短缺/污染类 → 红，任意相关图标 → 至少黄）。`utilities.power`（`production<consumption` 或 `fulfilledConsumption<consumption` 或严重短缺图标 或电力图标 > `--power-alerts-red` 默认 10 → 红；有电力图标 → 黄；平衡且无电力图标才绿）。
  - `alerts.<category>` 共 12 类：`electricity, water, sewage, healthcare, deathcare, police, fire, garbage, no_road, abandoned, industry_inputs, traffic`——计数来自 `/city/notifications?limit=N`（默认 500）的 `countsByType`（全市），按类型名启发式归类；黄在 ≥ `--alert-yellow`（默认 1），红在各分类默认阈值（多数 5；deathcare(Hearse) 10；industry_inputs(No Inputs) 21；`--alert-red` 覆盖全部，0 = 用分类默认）。未分类类型列在 `domains.alerts.detail.unmappedIcons`（如 Leveling Building、Turned Off、缺工人通知）。通知不可用 → 灰。
  - `service_budgets.efficiency`（`/city/service-budgets` 最差 `efficiencyPercent`：绿 ≥ `--efficiency-yellow` 默认 90；低于则黄；< `--efficiency-red` 默认 75 红；桥的 `buildings` 字段不可信，被忽略并注明）。
  - `labor.unemployment`（绿 ≤ `--unemployment-yellow` 默认 5%；黄高于；红 > `--unemployment-red` 默认 10%）、`demand.building`（最大 `buildingDemand`：0 红；≤ `--demand-yellow` 默认 10 黄；否则绿）。
  - `zoning.vacancy`（`/city/zoning.byZone` 的空置占已划格比例：绿 ≤ `--vacancy-yellow` 默认 30%；黄高于；红 > `--vacancy-red` 默认 50%）、`city.buildings`（GET `/city/buildings?limit=500`：`totalMatches<=returned` 绿；`totalMatches>returned` → 黄、`coverage:"partial"`、`evidence.data_truncated:true`、顶层 `data_truncated:true` 并在 `truncation[]` 记 `{source,limit,returned,total}`；不可用 → 灰）。
  - `traffic.flow`（`/city/traffic`：低于 `--flow-red-below` 默认 50 红；低于 `--flow-yellow-below` 默认 70 或瓶颈车道 > `--bottleneck-yellow` 默认 5 → 黄；附最差路段样本及其四时段最小值）、`traffic.bottlenecks`（车道数：≤5 绿；6–20 黄；> `--bottleneck-red` 默认 20 红）。
  - `industry.city_balance`（`/city/production.topDeficits` 数量与 No Inputs 图标：0 逆差且 0 图标绿；1–3 逆差或 No Inputs ≤20 黄；≥4 逆差或 No Inputs >20 红）、`industry.extraction_data`（`/build/specialized-area/list`：无区 → 绿“无可疑数据”；所有区 `totalExtracted==0.0` → **灰**、`coverage:"unavailable"`、带 zeroResource/noRenter 计数与 `reportedReliable:false`；有正数 → 黄 partial；**绝不伪绿**）。
  - `transit.waste`（`/transit/lines`，排除货运线：载客线 `vehicles>=5` 且 `usage<0.02` 记一条：0 绿、1 黄、≥2 红；只读，绝不建议车数）。
- **`--checks LIST`**：`all` 或域列表 `consistency,finance,utilities,alerts,services,economy,city,traffic,industry,transit`；别名 `labor,demand,zoning,buildings,power,water,service-budgets,deathcare,healthcare,garbage,education,fire,police,parks`；也接受点分 id（如 `alerts.fire` 选中其所在域）。未知值 → exit 2、零请求。
- **可选 t11 诊断探针（只 GET）**：`/city/utility-topology`、`/city/service-diagnostics`、`/city/industry-diagnostics`、`/city/freight-diagnostics`（注意名字是 `industry`/`freight`，不是早期草稿里的 production-diagnostics/freight-preflight）。每个探针状态：`available`（200 JSON，校验 schema 并把精简摘要放 `diagnostics.endpoints.<name>.extract`）、`missing`（404/405/501 或 "unknown endpoint"；列入 `diagnostics.missing`）、`unavailable`（其它错误）。**缺失的探针绝不让体检失败、也绝不影响 `overall`**；`--skip-diagnostics` 完全不发探针。**t11 六条端点已于 2026-12-22 00:52–00:56 部署（§2.5、§8.6），部署后四个探针应返回 `available`；t13 的实机记录（§8.5）是部署前，故当时全为 `missing`。t18 的新字段在未部署的源码产物里，不改变探针路径与现有 extract 键。t11 数据在体检里只作展示，是否据此调整既有检查的颜色仍需按实机响应另行验证——当前不翻转。** `--profile FILE` 只读解析 grow profile（`/zones`、`/prefabs`、`/prefabs/info`），结果与警告（如 `CHANGE_ME_commercial_high` → `profile_zone_missing`）只放在 `profile`，不影响 `overall`。
- **退出码**：`0` 体检完成（红/黄/灰也是 0，除非触发门）；`1` 内部错误；`2` 用法/profile/`--checks`/阈值参数错（零请求）；`3` 预检失败（`/ping` 或 `/state` 失败、无城市/不在 Game 模式；`status.json` 记 `failed`，不写 `diagnose.json`，不伪造绿色）；**`4` 诊断门**——`--fail-on red` 且至少 1 个红项；`--fail-on yellow` 且至少 1 个黄或红项（**灰本身不触发**）；或 `--strict-paused` 时开始/结束 `/state` 的 `paused` 不是 `true`，或快照不稳定（`stable:false`）。门的细节在 `report.gate{triggered,reasons[],exit_code}` 与 `status.json.tool_specific.exit_reason`；**报告仍会写出**。这里的 exit 4 是“体检门”，不是写失败——doctor 不执行任何写。
- **局限（别把医生当预言机）**：没有 `/entity/inspect` 逐楼抽样员工；没有公交车辆政策检查；**没有 H2 货运静态预检 CLI**（`freight.py` 留作后续；可选的 `/city/freight-diagnostics` 探针在桥提供时覆盖货运数据）；没有 `--save-snapshot`；告警分类正则与阈值是启发式（`--alert-yellow/--alert-red`、各 `--*-yellow/red` 可调）——**严重短语只识别特定英文写法**：如 `Electricity Not Enough` 这种词序会被归入 electricity 类但不当作 severe，`Powerline Not Connected - Low` 只归电力类非严重（t13 D-I2）；需用实机告警类型样本校准。`/city/traffic`、`/city/production`、`/build/specialized-area/list`、`/transit/lines` 是可选现有端点，失败时对应检查转灰而不是崩溃；`/city/buildings` 截断会显式标黄并设 `data_truncated`，不会假装修全。全部测试离线跑在假桥（19 条）；实机只读运行已由 t13 独立确认（exit 0、21 GET/0 POST、`overall=red {red 6, yellow 4, green 18, gray 1}`，详见 §8.5；那是 t11 尚未部署时的一次，四个探针为 `missing`；t11 部署后的 doctor 实机读数本手册未另行记录）。实机只跑过默认全量一次（`--json --no-fsync`，当时游戏已暂停）；`--fail-on`/`--strict-paused`/`--out`/`--checks` 等门控只在假桥单测与独立 E2E 中验证过。

---

## 4. 规则从哪来：上游 PLAYBOOK、我们的适配、V1/V3 教训

### 4.1 从 `cs2-agent-helpers` 的 PLAYBOOK 学到的（以及不照搬的）

上游来源：Zedas030/cs2-agent-helpers（MIT，助手脚本）+ FTPAiYT/cities2-agent-bridge-ndc（无 license，锁 1.6.2f1）。逐条出处与版本/许可/脚本 caveat 见 [`BENCHMARK-UPGRADE.md`](BENCHMARK-UPGRADE.md) §2–§3（本机参考副本：`cs2-feasibility\shots\_agent-helpers\PLAYBOOK.md`，在仓库外）。**我们只学设计，没有把上游代码或对方桥装进来**：我们的桥是自研 CS2MCP fork（Apache-2.0），helpers 是纯标准库重写，按**名字**寻址 prefab。

| 上游 PLAYBOOK 规则 / 教训 | 我们的适配（本仓库实际做法） |
|---|---|
| 游戏一直跑、不主动暂停；桥每条命令后自动暂停，所以命令后要重发 `set_simulation_speed 4` | **不照搬**：我们的桥不会自动暂停。`grow/autopilot` 默认 `--speed keep` 不碰速度；只有显式 `--speed N` 且 `--apply` 才设速；读/建造不要求暂停；不调 `/camera/set` |
| 不用脚本铺水管（道路自带水电），只报有证据的水短缺 | 队列没有铺管动作；水/污只认 `/city/services` 的容量与消耗或通知；没数据就报“未知”。V1 证明独立管几乎接不进路网 |
| 主干道分级：主轴宽路 450 m 一条、其间 Large、开局缺钱用 Medium；只沿已有路划区；不在机场上建 | `district --road <已解锁路名>` 选路；`--skip-existing` 跳过已被平行已有路覆盖的段，省略 `--x0/--z0` 时围绕已有路中点布网；不内置任何数字 prefab ID；我们的分级见 §1.8（`Large Road` 主干 600–800 m、`Medium Road` 200–300 m、`Small Road` 80–120 m） |
| 钱要舍得花但留 250,000 储备；禁止作弊；未经许可不启动/退出/重载游戏；大改前存档并等 8 s | 默认 `--reserve 250000`；helpers 不调 `/game/new`、`/game/load`、不直接改存档文件（存档只经 `/game/save`）；`save` 后等 8 s + 最多 12 s 确认；地形平整等高风险动作前备份存档目录 |
| 所有长跑后台启动并轮询日志/状态；把工具复制到 `%TEMP%\cs` 短路径工作 | 一律用 `--workdir` 短绝对路径（如 `C:\cs2-run\<城名>`），运行态不进仓库；后台跑、轮询 `status.json`/`events.jsonl`/`run.log` |
| 工具一直 active 要 `finish_or_cancel_current_tool_first`；`construction_busy` 卡死只能重载；**永不硬杀正在跑的 runner** | helpers 永不杀进程；遇忙有界等待 `/build/tools/status`（默认 120 s）→ exit 4 `tool_busy` 交给用户按 Esc；STOP/信号优雅停；在途写等完再退 |
| 上游 `zone_rectangle` 不覆盖已有区划；`clear_zoning` 会清掉矩形内所有区划（含已建成） | **反向差异**：我们的 `/build/zone` 不传 `overwrite` 时**默认覆盖**。所以 helper 的 `zone.rect` 总是显式 `overwrite:false`，grow 只为 `zone==-1 && occupied==0` 的格构造矩形；`zone="None"` 必须步骤里显式 `overwrite:true`（禁止批量清区） |
| 一长串 prefab 数字（道路/服务/区划 ID）与 `maxCost` 每步 100 万（大医院 188 万放不下，改诊所） | **数字全部作废**：按名字寻址，运行时用 `/zones`、`/prefabs`、`/prefabs/info` 解析且不猜；**我们无 `maxCost`**，只能看 `placement.constructionCost` + 资金，支出后立即复核余额；`--min-build-budget` 默认 1,500,000 留出建设余量 |
| 水厂上游、排口下游且 ≥ 1 km；只在干净水面取水 | 写成硬规则（§1.7）。我们的桥没有流速/方向 → 不能自动验证；grow 只在人给候选点 + `--allow-water-actions` + shoreline `dryRun` roadAccess 可用时才放泵/排口，否则只给容量告警与建议 |
| 岗位/学历平衡：早且多地划高密度办公；每约 3 个住宅块配约 1 个商业/办公块；每约 15,000 人一所小学/中学，先放学校再划区 | 写进规则与验收；grow 的 jobs 模式用失业率（> `--jobs-unemployment`，默认 10%）与需求选型；教育/邮递等只能从通知名给建议（缺诊断因子端点），高密度办公占比、学校配比仍是人/Agent 的规划判断，不由 helper 自动保证 |
| 上游 `grow.py` “**Not yet tested live**, check with 1–2 rounds on the first run” | **同样坦诚**：我们的 `grow`/`autopilot` 也只在假桥测试过；默认 dry-run，统一要求先 1–2 轮只读演练再谈 apply |
| 上游脚本的具体坑（见 BENCHMARK §3.7） | 不复制：① 硬编码数字两套互相矛盾；② `fix_services` 把 wants 重复三遍配给聚类、每轮重复叠建、无去重；③ `fix_water` 在旧泵 400 m 内反复加泵、可能落在污染羽流边缘；④ `zone_free` 的魔法数字 92；⑤ `buy_tiles` 写死城市中心且只特殊处理 InsufficientFunds；⑥ `runsteps` 的 `RESUME k` 只是日志文本、每 15 步才查现金、拆分与游标关系未定义；⑦ 全部依赖 CWD 相对路径、并发互相踩；⑧ `zoneall.py` 注释与默认行为不一致。**我们的对应设计**：profile 运行时解析；grow 每键每轮限次 + 候选点人给 + 预算复核；区划只碰空闲格 + 四象限重试 + 熔断；`queue.pos`/`cursor` 机器状态 + `--from`；按计划中点分桶的瓦片熔断；workdir 绝对路径 + `.lock` 单写者；阈值全部显式参数 |

### 4.2 V1 教训（<private-city>，约 18 万人口，R72；史料：`cs2-feasibility\docs\V2-500K-LESSONS-AND-PLAN.md`，仓库外）

1. **需求条是结果，不是进度条**：一次把高密度住宅/商业/办公划了上万格，需求长期 0、空置 3,000+ 格。只划能立刻起楼的前沿线/小街区；先补岗位、教育、公园/服务、幸福度，再划高密度。grow 的 `--demand-threshold 30` 是起点，不是真理。
2. **失业率高 + 空岗少 = 结构性错配**：17 万+ 时失业 18–21% 而空岗只有 4–15 个。新区同步建大学/学院/高中/小学、商业/办公与住宅按就业半径匹配；查 `MissingEducatedWorkers`/`MissingUneducatedWorkers`。
3. **所有水、污、电都长在道路上**：拆南北向道路（哪怕只拆红绿灯平交口）立刻切断下面水管/污水管/电缆 → Water 740 / Sewage 740 / Electricity 454 条告警 + `Powerline Not Connected`。独立 `Combined Small Pipe` 与架空电缆很难接进路网，`OverlapExisting` 频发，最可靠的修复是修一条带管廊的路（跨河/跨高速用桥或隧道）。**拆路前先建替代通道，再拆；拆后立刻查 `No Road Access`/`Condemned`/公用告警。**
4. **干净水源是隐形雷**：西南整片地下水被污染，连试 13 处地下水井全被标 `Dirty Water Pump`、健康掉到 66。地表水泵三条件：合法岸线（shoreline `dryRun` 验证）、附近有路且接到自身（`No Road Access` 就不供水不接电）、岸线不能太陡/在水里。先测水质/看污染，再建水厂/水井；污染区不碰地下水。
5. **电力出口有上限**：`export` 实测封顶 5,000,000，电费收入约 2.5M/月封顶；总产 16.7–19.4M 时多出来的电卖不掉、只烧维护费（燃气约 50 万/月/座）。以需定供；先做电网连通再关电厂；把电厂当电网节点不是赚钱工具。
6. **殡葬是“没被接走”不是“死亡原因”**：快速长大的年轻城市会集中老龄；火葬场/墓地按人口分片提前布，别让老城堵车堵住灵车。我们的 grow 把 `Hearse Notification` 计入 critical 告警正是为此（t4 自报的一次只读 dry-run 在本机 V1 存档见到 `Hearse Notification×5`；该次运行未经 verifier 独立复跑）。
7. **交通：高速全封闭、分层**：高速与城市道路平交是灾难（3–5% flow）；拆平交会留下 `No Road Access`/`Condemned`/断网公交站，先补本地支路再让模拟跑。层级：高速 → `Large Road` 主干 → `Medium Road` 集散 → `Small Road` 本地；高密度不开门在高速/主干上。轨道/海运/航空是网络题：轨道急弯会 `Track Not Connected`、港湾要用航道接外海、机场要道路真正可达且员工够。
8. **财政**：税是油门也是刹车（案例最优：住宅/办公 2%、商业/工业 5% 兼顾增长与结余；全 0% 税 + 高支出 → 单月 -490 万）。电厂/过多泵站是维护费黑洞；`LowMaintenance` 加预算到 150% 也没用，要有维护站覆盖。
9. **性能**：8× 在 8.7 万人口吃满约 14.7 逻辑核；日常 1–2× 或 4×，批量任务用 4× 短时分段。
10. **不要 `force=true` 绕过里程碑锁**；世界边缘的告警多是统计噪声，不要为它们乱改城市。

### 4.3 V3 教训（<private-city>-V3 / <private-city>，失败试验档；史料：`cs2-feasibility\docs\V3-HANDOFF-20261221.md`，仓库外）

- **进口服务费黑洞**：本地已有 2 座消防、2 座警察、1 座火葬场/停尸、1 座诊所、1 座垃圾填埋，预算里仍有 `ImportPoliceService 300,000`、`ImportFireEngineService 300,000`、`ImportAmbulanceService 150,000`、`ImportHearseService 150,000`、`ImportGarbageService 30,000`，**合计 930,000/月**；加上 `LoanInterest 64,565`、`ServiceUpkeep 404,184`，月结余 **-810,876**，现金只剩 **26,638**。告警消失了但进口费没降——本地建筑是否真覆盖、有员工、前门接上路，都没验证过。**教训**：先读 `budget.expenses` 的 Import 行与 `notifications`；本地服务建成 ≠ 进口费消失；不要用“再建一座”当唯一答案，先验证覆盖/员工/道路可达；财政月结余回正前不扩区、不快进（每 30 分钟游戏时间查一次余额）。`grow` 的 imports 门就是为此：进口费 > 阈值时拒绝自由增长（公用事业扩容仍可跑），并报告 Import 行，但**不自动调预算**（降预算 = 降效率，也不直接消除进口）。
- **贷款利息**：`/city/loan` 显示本金 570,000、日利率 0.11327%、`dailyPayment 64,565`、`creditworthiness 1,100,000`（能借更多但利息更重）。**教训**：贷款是带日息的真实成本，不是免费资金；helpers 不会自动借/还；借钱必须人批准并先算清还款能力。
- **海岸坡度**：<private-city>东侧海岸地形很陡，沿岸修路反复被 `InWater / SteepSlope / OverlapExisting` 拒绝，留下半截小街/管道杂物。**教训**：别在陡岸无限试错；`shoreline dryRun` 先看 `computed.roadAccess`（`frontCenter`、`nearestRoad.edgeGapMeters`、`reachesRoad`、`suggestedRoad`）；要修就从 `frontCenter` 沿朝向法线修一条接到主路的路（端点 `snap=4` 的 `road.connect`）比反复调短支路可靠；实在要整平用 `/build/terrain/flatten`（实验性、无 undo、先备份、先小半径试）。
- **水管接驳**：排污口附近最初 `No Road Access`（309 m 无路），仅用 `Combined Small Pipe` 从远处接过去不保证连接到道路内置管网，仍报 `Pipeline Not Connected`；最终服务正常靠的是路+带管廊的连接。**教训**：泵/排口/任何建筑先确保有路可达，再谈水污电。
- **取水/排污距离**：V3 的泵 `(765,-1099)` 与排口 `(905,-1429)` 相距约 358 m，虽然当时用户接受了、暂时服务正常，但**小于上游 ≥ 1 km 的硬规则**，而且当时无法证明“下游”。**我们的规则不降级**：≥ 1 km、上游取水、下游排污；没有流速数据就不自动选点位。
- **不要盲目快进**：现金 26,638、月烧 -810,876 时按原速快进只会更快破产。改一个变量 → 用 `sim --hours 1..2 --speed 2` 小步 → 立刻回读 → 再决定。
- **分清“非助手所为”**：V3 只读复核时发现用户手动扩建了大量路网/区划/服务建筑。每轮汇报先说明哪些变化不是助手做的；不要拆/改用户刚建的东西，除非人明确要求。

### 4.4 谁在兜底（自动 vs 靠纪律）

| 规则 | 自动化程度 |
|---|---|
| 只走原生游戏操作、不改存档/内存/杀进程 | **代码保证**（helpers 无此能力；桥只走工具管线） |
| 只读体检/诊断/影响预测不发写请求 | **代码保证**：`doctor` 只经 `ReadOnlyClient.get()`（POST 直接抛错）、不取锁、不调 `/sim/*`/`/game/save`/`/build/*`；t11 六条诊断端点有 `DiagGetOnly`（非 GET → 405）且无写调用；`/city/toggle-impact` 只返回预测与回滚计划文本，**不调用 `/build/toggle`**。诊断结果只是报告，**永不自动触发写**。t11 六条已部署并只读冒烟/t17 采样；t18 新增字段仅在仓库 1,018,368 B 产物中，未部署、未实机验证（§2.6、§7.1） |
| 结果未知不重放、单写者锁、STOP 优雅停、储备检查、长路拆段 + 子段续跑、拆分中读不到现金 → blocked `read_failure`（exit 4）、瓦片熔断、忙等上限、autopilot 未决不确定写默认拒绝（仅 `--allow-uncertain-replay` 重放） | **代码强制**（runsteps/grow/autopilot/sim；autopilot 拒绝门、zone ops 硬上限与 `read_failure` 子段续跑是 t6/t7 按 t5 发现项补的，回归测试见 §8） |
| `grow`/`autopilot` 默认只读、显式 `--apply` 才写 | **代码保证**（并有离线测试断言 dry-run 零 POST） |
| 默认不改速度、默认 1 轮、不自动改预算/税/政策/贷款、不调 game load/new | **代码保证** |
| 区划只用空闲格 `overwrite=false`、服务放置要 profile 候选点 + 预算余量、泵/排口要 shoreline 预览 | **代码保证**（apply 路径） |
| 现金/预算/告警/进口费四道门 | **代码强制**（grow；阈值可调但默认保守） |
| 先存档、备份存档目录、水 ≥1 km 上下游、道路分级、每阶段验收、不 8× 长跑、不 force | **靠 Agent 纪律 + 人监督**（helpers 不会替你判断“该不该建档/该不该扩区”） |
| 诊断因子驱动的服务补齐、自动找址/报价、水流方向 | **做不到（桥缺端点）** → 见 §7 |

---

## 5. 故障与恢复

### 5.1 一眼定位

| 退出码 / `state` / `blocked.kind` | 发生了什么 | 第一步 |
|---|---|---|
| 0 / `done` | 全部完成/跳过（或 dry-run 计划） | 回读验收（§1.9）；grow dry-run 的 `would_stop` 仍要看 |
| 2 / USAGE | 参数、队列 schema、URL、队列 sha 变了没给 `--from` | 看 stderr/`message`；修参数；没发任何请求 |
| 3 / PREFLIGHT | 桥不通、mod 不对、无城市、写前断连；拆分中子段前桥回 `no city loaded`（`detail="split_cash_precheck_no_city"`，已建子段保留） | `cs2.py ping/state`；请人载入存档/检查游戏；载入后普通重跑从第一个未完成子段续；不重试写 |
| 4 `tool_busy` | 忙等超时 | 看 `/build/tools/status`；请人按 Esc/关面板；稍后普通重跑（游标不动） |
| 4 `outcome_uncertain` | 写的结果未知（`runsteps` 步骤，或 `autopilot` 的 build chunk） | **停**；§5.5 只读核对。`runsteps`：由人定 `--from N`（重放）或 `--from N+1`（跳过）。`autopilot`：普通 `--apply` 重跑会被拒（exit 4、零请求）；核对后由人决定是否加 `--allow-uncertain-replay` 重放该 chunk，或人工跳过（§5.4） |
| 4 `read_failure` | 拆分子段循环中读不到现金（`GET /city/overview` 失败/无数字 `money`）；待发子段**什么都没发**，不是 uncertain、也不是 INTERNAL | 读 `last_result`/`tool_specific.partial_split`；桥恢复后**普通重跑**即从第一个未完成子段继续（不重发被拒父路或已建子段）；见 §5.3 |
| 4 `popup` | 阻塞弹窗把模拟按在 0 | 处理弹窗（`sim.py --dismiss-popups`、grow apply 的一次 dismiss、或人点掉）；重跑 |
| 4 `sim_timeout` | 模拟没在时限内到目标帧 | 看 `/state.forcedPause`（`unfocused` 不算弹窗，但窗口失焦时帧不走）；恢复焦点或请人处理；重跑/续跑 |
| 4 `lock_held` | 另一个写者持有 workdir | 等它结束或换 workdir；**不要删活锁** |
| 4 `budget_deficit` / `critical_alerts` / `import_fees` | grow 的硬/软门 | 读 `round.gates`；先修财政/告警/进口覆盖，不绕过 |
| 5 / `paused_for_reserve` | 现金 < 储备（或 sim 跌破现金地板，已取消模拟） | 读 `/city/overview.money`、`/city/budget`；补现金/砍非必要支出/经人批准调整 `--reserve`；钱够了普通重跑从停住的步骤继续 |
| 6 / `failed` | 某步失败、部分拆段、critical 失败、grid 失败 | 看 `last_result`/`counts`/`events.jsonl`；修正后 `--from N` 重试那一步 |
| 7 / `cancelled` | STOP/信号/外部取消 grid | 读 status 确认停在哪；删 `STOP`；普通重跑从游标续 |
| 1 / INTERNAL | 内部错误 | 看 `run.log`/`events.jsonl` 尾部与 stderr；保留 workdir 证据 |

### 5.2 工具忙（`tool_busy`）

- **表现**：写请求收到 409 `another build/road/area/transit operation is in progress, retry shortly`；helper 进入 `waiting_busy`，轮询 `/build/tools/status`；工具全 `Idle` 且 `activeTool` 不含 `Bridge` 后自动重发同一请求。
- **有界**：`--busy-timeout-s` 默认 120 s（`0` = 不等）。超时 → exit 4、`blocked.kind="tool_busy"`、游标不变；**普通重跑即可从原处继续**（不需要 `--from`）。
- **选择工具开着**（`the game's own selection tool is open`）：桥工具可能是 Idle 但重试仍 409——helper 按 `--busy-poll-s` 退避重试；请人关闭游戏内面板（地图购买/服务区面板）。
- **一直不空闲**：别杀进程、别连发请求；把 `tools[].tool/stage/stuckSeconds` 与 `activeTool` 发给用户，请人按 Esc 或在游戏内取消当前工具。`/build/tools/status` 的 `watchdogReactivations` 可看桥看门狗是否在救场。
- 队列版 `runsteps` **不会**自己取消正在进行的游戏工具；它只是等。

### 5.3 长路被拒、拆段与熔断

- **触发**：`road.connect`/`road.build` 被校验拒绝（409 `…blocked by game validation…`）、直线长 > 150 m、且该步 `split_on_fail` 为真（默认）。→ 自动拆成 `ceil(length/150)` 个等长直线子段（id `父id.s1…`；保留 prefab/snap/e1/e2/force；丢弃 `cx/cz`；子段不再拆）。
- **部分成功**：某个子段被拒即停剩余；父步 `outcome="split"`、`detail="<成功数>/<n>"`、`counts.failed+=1`、exit 6；`critical:true` 的步立即中止。
- **全部成功**：父步 `complete`、`detail="split:<n>"`；游标越过父步。
- **不是校验拒绝**（404 未知 prefab、400 长度不对、409 锁定、409 忙）**不触发拆段**；忙走 §5.2；锁定换已解锁路名；未知 prefab 用 `--validate` 重新核对名字。
- **瓦片熔断**：失败/部分拆分的 `road.*` 按计划中点归入 625 m 桶；同一桶累计失败达到 `--max-fails-per-tile`（默认 3）后，该桶后续道路步 `skipped`（`skip_reason="tile_blocked"`，不发请求）。这是“这个片区地基/地形/已有路有问题，别硬刷”。
- **拆到一半的可恢复情形（子段续跑）**：每建成一个子段，进度写入 `status.json.tool_specific.partial_split`（`{index, step_id, action, total, ok, substeps}`）。以下情况都保留已完成子段：子段前 reserve 暂停（`paused_for_reserve`，exit 5，`last_result.outcome="pending"`、`detail="split_paused_at_reserve"`）、STOP/取消（exit 7）、子段忙等超时（exit 4 `tool_busy`）、子段写结果不确定（`outcome="unverified"`；重放需显式 `--from idx`）、拆分中读不到现金（下一条）。当恢复规则允许该步再次运行（`paused_for_reserve`/`cancelled`/`tool_busy`/`read_failure` 普通重跑；`outcome_uncertain` 用 `--from idx`）时，runner 保留开头 `ok` 个已完成子段，**不重发已被校验拒绝的父路**，只发子段 `ok+1..n`；`step.split` 重发时带 `resumed_from`/`already_complete` 并伴随 `split.resume_available` 事件。该记录只在队列 sha256 不变、且 index/step id/action/total 与已完成子段 id 全部吻合时才被信任，否则从父路重来。**一个 workdir 只跑一条工作流**：若别的工具覆盖了 `status.json` 或队列文件变了（sha 不同），`partial_split` 丢失/失效，父路会从头再发——所以拆分未收尾时不要把同一 workdir 交给其他写工具（`grow`/`autopilot` 会写自己的 `status.json`）。
- **拆到一半读不到现金 → `read_failure`（不是 `outcome_uncertain`）**：若 `GET /city/overview` 失败（HTTP 错误、连接断开、桥不可达）或返回里没有数字 `money`，待发子段**什么都没发**：`state="blocked"`、`blocked.kind="read_failure"`、exit 4、`last_result.outcome="pending"`、`last_result.detail="split_cash_precheck_failed"`、`error`=读错误、`split_progress={completed,total}`，`counts.unverified` 保持 0；不再掉进 `INTERNAL`（exit 1）。同一位置桥回 `no city loaded` 则归约为 `state="failed"`、exit 3、`detail="split_cash_precheck_no_city"`。两者都把已完成子段记入 `last_result.substeps` 与 `tool_specific.partial_split`，`cursor.next_index`/`queue.pos` 留在父步索引；桥恢复（或载入城市）后**普通重跑**从第一个未完成子段继续，不重发父路或已建子段。
- **处理**：读 `status.json.last_result` 与 `events.jsonl` 里的失败详情（哪个子段、error 文本）→ 看 `mapscan` 的该格是否在水里(`~`)/已建(`#`)→ 换路线/换路名/缩短/改小街区，或把该区域从计划里去掉后再 `--from N` 重试。不要原样重跑整个队列赌运气。

### 5.4 断点续跑

- **正常续跑（runsteps）**：`runsteps` 每一步完成后落 `queue.pos`（下一索引）与 `status.json.cursor`。`tool_busy`、`paused_for_reserve`、`cancelled`、`popup`、`sim_timeout`、`read_failure` 之后：**同一条命令普通重跑**即从 `cursor.next_index` / `queue.pos` 继续（两者不一致取较小值并警告 `cursor.mismatch`；`status.json` 若属于别的工具，只信 `queue.pos`）。若停在拆分子段中途，普通重跑会按 `tool_specific.partial_split` 从第一个未完成子段续（不重发被拒父路或已建子段，见 §5.3）；`read_failure` **不是** `outcome_uncertain`，不会触发拒绝。
- **`--from N`（0 起始）最高优先**：指定从第 N 步开始。
  - 某步 `failed`（exit 6）后游标已越过它：修好后用 `--from N` 重试该步；
  - 上一轮 `outcome_uncertain` 或 `state=="running"` 且 `in_flight_index` 非空（进程被杀/崩溃）：普通重跑被拒（exit 4、零请求）——必须先按 §5.5 核对，再由人决定 `--from N`（重放）或 `--from N+1`（跳过，假定已生效）。
- **队列内容变了**：`queue.pos` 只记数字；若队列文件 sha256 与上次记录不同，必须显式 `--from`，否则 exit 2 `queue.changed`（防止索引错位）。改了队列就用 `--json` 计划重新确认索引。
- **autopilot 的断点与未决不确定写（F-1 修复后的行为）**：autopilot 自己维护 `queue.pos` 与 `tiles_done.json`；每个 build chunk 在 `<workdir>\build\` 里由进程内 `runsteps.QueueRunner` 执行，有自己的 `status.json`/`events.jsonl`/`run.log`（`queue.start_pos` 记录 chunk 开始时的 autopilot `queue.pos`）。不确定的 chunk 消耗 0 步，autopilot 的 `queue.pos` 停在原索引。
  - **默认拒绝**：只要 `<workdir>\build\status.json` 属于 `runsteps` 且是“未决不确定”——(a) `state=="blocked"` 且 `blocked.kind=="outcome_uncertain"`；(b) `state=="running"` 且 `cursor.in_flight_index` 非空（进程在写进行中死掉）；(c) `last_result.outcome=="unverified"`；(d) 文件存在但不可读 / 不是 JSON 对象（fail closed）——普通 `autopilot --apply` 在启动时（**任何桥请求之前**）就 **exit 4、`state="blocked"`、`blocked.kind="outcome_uncertain"`、零请求（连 GET 都不发）**，并把 `tool_specific.phase="refused_uncertain"`、`tool_specific.uncertain_gate{refused:true, replay_allowed:false, replayed:false, pending{…}}` 写入 `status.json`，发 `autopilot.uncertain_refused`（warn）+ `run.end`；`queue.pos` 与 `build/status.json` 原样不动。该检查**故意不看 chunk sha256 或 `queue.pos`**，并在每个 `run_chunk` 之前再查一次（纵深防御）。已解决的普通状态（`done`/`failed`/`cancelled`/`paused_for_reserve`/blocked `tool_busy`、`popup` 等）不触发此门。
  - **核对之后怎么办**：先按 §5.5 用只读端点核对游戏状态。① 未生效、决定**有意重放**该 chunk → 重跑时加 `--apply --allow-uncertain-replay`（`store_true`，默认关，每次运行单独给）：启动发 `autopilot.uncertain_replay_allowed`（warn），chunk 前发 `autopilot.uncertain_replay`（warn，message 以 `REPLAY (--allow-uncertain-replay):` 开头），gate 记 `replay_allowed:true, replayed:true`，结果带 `replayed_uncertain:true`（写入 `tool_specific.last_chunk`、`last_result` 与 `autopilot.build.result` 事件），events.jsonl / run.log 留痕。重放 chunk 以已解决状态结束后 `build/status.json` 被覆盖、门清除；若再次不确定，下一次普通运行又会被拒。② 已生效、决定**跳过** → 由人在核对后人工推进 `queue.pos` 并清除 `build/status.json`（autopilot 没有 `--from`；不要手改数字跳过未验证的写）。③ 无法判定（例如 grid 还可能运行）→ 等终态，或回滚到改动前的检查点存档。
  - **dry-run / add**：dry-run 永不拒绝、永不重放——存在未决不确定写时仍 exit 0、`state:"done"`，只记 `tool_specific.uncertain_gate{refused:false, replay_allowed:false, replayed:false, pending{…}}`、向 `tool_specific.warnings` 追加 `uncertain_build_pending`，并发 `autopilot.uncertain_pending`（warn）事件；`--allow-uncertain-replay` 在没有 `--apply` 时无效。`add` 不读这个门、不联系桥，照常校验并追加。
  - **与 runsteps 的区别**：`runsteps` 的重放是 `--from N`（显式起始索引）；`autopilot` 不接受 `--from`，它用布尔逃生口 `--allow-uncertain-replay` 重放 `queue.pos` 处的 chunk。两者不要混用。
- **grow 的多轮**：每轮都写 `rounds/round-NNNN.json`（即使提前停）；`--rounds N` 中途被 blocked/reserve 打断时看最后一个 round 文件的 `actions/zones/tiles/checkpoint` 与 `status.json`，修好后重新跑（轮号从 1 开始；不会“接着 last round”自动续加）。
- **幂等提醒**：helpers 不保证每步幂等（例如已经建好的路再发一次可能被校验拒绝或重复放置）。续跑前用只读端点确认哪些已生效（路：`/city/roads`、`/city/road-graph`；区划：`/city/zoning/cells`；建筑：`/city/buildings`；资金：`/city/overview`）。

### 5.5 `outcome_uncertain` 的核对清单（绝不自动重放）

**哪些算**：写请求得到 5xx（含 503 的 10 s 超时）、读超时、连接重置、或 200 但回复不是可解析 JSON / 缺预期字段。**此时写可能已生效甚至稍后生效。**

1. **停**：不要重发那条写。`runsteps` 的普通重跑会被拒；`autopilot --apply` 只要 `build/status.json` 处于未决不确定状态，普通重跑也会在启动时被拒（exit 4、零请求）。不要删锁，也不要手改 `queue.pos`、`status.json` 或 `build/status.json`（那是证据）。
2. **先看桥/游戏是否还忙**：`/build/tools/status`、`/build/grid/status?id=<jobId>`（若 `grid.build` 超时，任务**没有被取消**，可能仍在跑）、`/state`。
3. **按动作类型只读核对**：
   - `road.*`：`/city/roads?query=&limit=500` 或 `/city/road-graph?x=&z=&radius=` 看该端点附近有没有新路；
   - `zone.rect`：`/city/zoning/cells`（或 `/city/zoning`）看目标矩形内的 `zone/occupied` 变化；
   - `place.*`：`/city/buildings?query=<prefab 关键字>`、`/city/buildings/near?x=&z=&radius=`、`/city/overview.money` 是否扣款；
   - `tile.buy`：`/city/tiles/list?owned=owned`、`/city/overview.money`（对比 `last_result`/预期 `cost`）；
   - `demolish`/`toggle`：`/city/buildings`、`/build/toggle/state?index=&version=`、`/city/notifications`；
   - `grid.build`：`/build/grid/status?id=` 直到终态，再抽查 `/city/roads`；
   - `sim.run`（队列内）：`/state`（若仍在跑，可能需要 `/sim/run?cancel=true` 由人决定）；
   - `save`：`/game/saves` 看名字是否出现（存档不会因为“不确定”而变坏，但可能要再存一次）。
4. **记账**：把核对结果写进给用户的汇报/事件记录；必要时截图或保存只读输出。
5. **由人决定**：`runsteps`——确认未生效 → `--from N` 重放该步；确认已生效 → `--from N+1` 跳过。`autopilot` 的 build chunk——确认未生效且决定重放 → 重跑时显式加 `--apply --allow-uncertain-replay`（**仅此一次**；风险：若那条写其实已经生效，再发一次可能造成重复/被校验拒绝）；确认已生效 → 人工推进 `queue.pos` 并清除 `build/status.json`（核对之后）；若无法判定（例如 grid 还在跑）→ 等终态或回滚到改动前的检查点存档。

### 5.6 其他常见状况

- **现金储备 exit 5**：`status.state=="paused_for_reserve"`；游标停在未执行步。读 money/budget，先解决现金（等人批准调预算、减支出、必要时贷款）；或经人明确同意降低 `--reserve`（例如大额买地前）。然后普通重跑。`sim.py` 的 exit 5 已替你把模拟取消并暂停。
- **拆分中读不到现金（`read_failure`，exit 4）**：`state="blocked"`、`blocked.kind="read_failure"`、`last_result.outcome="pending"`、`detail="split_cash_precheck_failed"`；待发子段**没有发送**，不是 `outcome_uncertain`、`counts.unverified` 仍为 0。确认 `/city/overview` 可读（桥/游戏恢复）后**普通重跑**；已完成子段保留在 `tool_specific.partial_split`，从下一个未完成子段续，不重发被拒父路或已建子段。若同一位置桥回 `no city loaded`，则是 exit 3 `split_cash_precheck_no_city`，载入城市后同样普通重跑续。
- **弹窗 `popup`**：`runsteps` 永不替人关弹窗——需人处理，或用 `sim.py --dismiss-popups` / grow `--apply`（会发一次 `/ui/popups/dismiss` 再读）。`/ui/popups/set?blocking=&autoDismiss=` 是持久设置，别乱改。
- **`sim_timeout`**：模拟在 `timeout_s` 内没到目标帧 → helper 已 `POST /sim/run?cancel=true`。看 `/state.forcedPause`：`unfocused` 表示窗口失焦（这不算阻塞弹窗，但帧不走），`popup` 是弹窗；`/state.simulation.frameIndex` 是否在动。让用户把游戏窗口恢复焦点/清弹窗；下次缩短 `--hours` 或加大 `--timeout-s`。
- **`save_unconfirmed`**：save 动作仍是 `complete` 但带警告——自己去 `/game/saves` 看名字/时间；没有就再存一次。**未确认前不要宣称“已存档”。**
- **锁 `lock_held`**：等持有者结束（看 `.lock` 里的 pid/tool/run_id）或换 workdir。死 PID 的锁会被自动接管；**活的锁不要删**。
- **PREFLIGHT exit 3**：`/ping` 不通 → 游戏没开/桥没加载；`mod != "CS2MCP"`；`cityLoaded=false` 或 `gameMode!="Game"` → 人在主菜单/编辑器；写前断连 → 检查桥进程。helpers 不会重试写。
- **`queue.changed` / 索引错位**：改过队列文件后必须显式 `--from N`；用 `--dry-run --json` 看每个索引对应的步骤后再跑。
- **桥不可达但游戏在跑**：`cs2.py ping --json` 看重试；不要因此重启/杀游戏——问用户。桥的构建/部署是另一条线（`bridge/CS2MCP.Bridge/`，见 [`../README.md`](../README.md)）。

### 5.7 误操作回滚（重载存档）

- **helpers 没有回滚/undo**；唯一可靠的“撤销”是**重载改动前的检查点存档**（`/game/load` 或游戏菜单）。helpers 从不调用 `/game/load`；重载必须由人批准并执行（或在人明确指示下用游戏 UI/CDP 工具）。
- 流程：① 立即让 helper 停下（`STOP` 文件/Ctrl+C，等它退出；不要杀游戏）→ ② 确认 `STOP` 已清理、无在途写（`/build/tools/status` 全 Idle）→ ③ 人载入上一检查点（如 `CS2-<城名>-before-<改动>` 或里程碑档）→ ④ 回读 `/state.cityName`、`/city/overview`、`/game/saves` 确认回到预期状态 → ⑤ 删除/改名该 workdir 的 `queue.pos` 等运行态，或换新 workdir 重新规划（**旧游标对新存档无意义**）→ ⑥ 记录事故与原因。
- **载入后 entity 的 `index:version` 全部失效**：任何之前缓存的建筑/道路/地块引用都要重新从 `/city/buildings`、`/city/roads`、`/city/tiles/list` 取。
- **没有 undo 的桥操作**：`/build/terrain/flatten`（无 undo、无物体清理——只靠检查点）、拆除、`/build/zone` 的 `overwrite:true`（会覆盖已有区划）、`zone=None`（清区，含已建成区）、`/build/toggle`（关市政建筑可逆，但影响服务）。
- “误操作”也可能是**用户手动改的**：先读当前状态、向用户确认，不要擅自回滚用户的操作；回滚只针对自己造成且已确认的错误。
- 每次大改前的存档文件夹备份是最底层保险（存档损坏/覆盖/连锁失败时）。

### 5.8 绝对不要做

- 不要在写请求在途时杀 runner / 桥 / 游戏；不要为了“解锁”删活锁或手改 `status.json`、`queue.pos`、`events.jsonl`。
- 不要对 `outcome_uncertain` 的步骤直接重发同一个 curl 或删状态重跑；不要在看不清 `build/status.json` 时用 `--allow-uncertain-replay`（它是人工只读核对之后的“有意重放”开关，不是“再试一次”）；也不要在 autopilot 被 `refused_uncertain` 拒绝后直接删掉 `build/status.json` 了事。
- 不要用 `force=true` 绕过里程碑锁；不要用 `zone=None`/`overwrite:true` 批量清区；不要调 `/game/new`、`/game/load` 当“试一下”。
- 不要在没读 budget/loan/service-budgets/Import*/notifications 的情况下开跑；不要无视 grow dry-run 的 `would_stop` 直接 `--apply`。
- 不要在成熟城市上直接把 autopilot `--apply`（先看 dry-run 的 `autopilot.tiles.plan`/events 会不会像 t4 自报的只读 dry-run 那样一口气排上千条路）。
- 不要 8× 长跑、不要叠未验证改动、不要把“dry-run 通过”说成“实机验证通过”。

---

## 6. 文件地图

| 路径 | 是什么 |
|---|---|
| [`../README.md`](../README.md) / [`../ROADMAP.md`](../ROADMAP.md) / [`../LICENSE`](../LICENSE) / [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md) | 仓库门面 / 路线图 / MITNC-1.0 许可（桥 fork Apache-2.0） / 第三方声明 |
| `docs/PLAYBOOK.md`（本文件） | 规则、命令速查、流程、故障恢复（新 Agent 首条 briefing） |
| [`BENCHMARK-UPGRADE.md`](BENCHMARK-UPGRADE.md) | 对标研究：上游事实/许可/版本、93 路由核实表、缺口、P0/P1/P2、helpers 契约 |
| [`co-mayor-notes.md`](co-mayor-notes.md) | 隐藏桌面后台调试法、基线记录、借鉴清单 |
| [`bridge-api-notes.md`](bridge-api-notes.md) | 地形/建筑开关端点的调研笔记（历史；当前状态见 [`interface-test-2026-12-21.md`](interface-test-2026-12-21.md)） |
| [`interface-test-2026-12-21.md`](interface-test-2026-12-21.md) | toggle 与 terrain flatten 的 1.7.0f1 实机测试记录 |
| [`DIAGNOSTICS-REQUIREMENTS.md`](DIAGNOSTICS-REQUIREMENTS.md) | t10：V1 只读实测 → 六类诊断需求（公用事业拓扑/服务量化/交通工程/产业真实指标/货运预检/可控实验）、红黄绿体检规格、P0/P1/P2 路线（规格，不等于已实现） |
| [`DIAGNOSTICS-IMPLEMENTATION.md`](DIAGNOSTICS-IMPLEMENTATION.md) | t11：6 条只读诊断端点的源码说明、与需求的差异（原生货运 preflight 未实现）、离线构建证据、部署与只读冒烟清单（其“未部署”状态已被 2026-12-22 00:52–00:56 的实际部署更新，§8.6） |
| [`V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`](V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md) | t17：对已部署 t11 桥的 V1 只读取证——extractor `maxWorkers=0` 是真实当前 cap（原因待定）、铁路 `PathfindFailed` 与 lane 级可能阻断、deathcare `maxWorkers=null` 是聚合口径问题；ID 易失警告 |
| [`V1-FOLLOWUP-IMPLEMENTATION.md`](V1-FOLLOWUP-IMPLEMENTATION.md) | t18：后续诊断扩展字段（extractorDiagnostics/gateReasons/assessment/predicted*、railProbe、staffCoverage/configuredCapacity/runtimeLoad/hearses 等）的源码说明、**未部署/未实机验证声明**、部署与只读冒烟清单 |
| [`../evidence/README.md`](../evidence/README.md)、[`../evidence/before/`](../evidence/before/) | 只读基线诊断（目录内：city_budget.json、city_services.json、city_demand.json、city_labor.json、city_notifications.json、city_traffic.json、city_taxes.json、city_zoning.json、build_tools_status.json、ui_popups.json） |
| [`../evidence/helper-verification-2026-12-21.md`](../evidence/helper-verification-2026-12-21.md)、[`helper-verification-e2e-raw.txt`](../evidence/helper-verification-e2e-raw.txt)、[`verify_helpers_e2e.py`](../evidence/verify_helpers_e2e.py) | t5 独立验收报告（发现项 F-1…F-7）/ 142 条独立假桥端到端检查的原始输出 / 可重复执行的验收脚本（只绑定回环临时端口） |
| [`../evidence/helper-verification-followup-2026-12-21.md`](../evidence/helper-verification-followup-2026-12-21.md)、[`helper-verification-followup-e2e-raw.txt`](../evidence/helper-verification-followup-e2e-raw.txt) | t9 修复复核报告（F-1…F-7 已验证修复；165/165 独立检查、39 场景；171 测试基线）与原始输出 |
| [`../evidence/diagnostics-verification-2026-12-21.md`](../evidence/diagnostics-verification-2026-12-21.md)、[`verify_doctor_e2e.py`](../evidence/verify_doctor_e2e.py)、[`diagnostics-doctor-e2e-raw.txt`](../evidence/diagnostics-doctor-e2e-raw.txt) | t13 独立验收报告（t11 源码/构建静态审计 + t12 doctor；49/49 独立假桥 E2E；只读 live doctor exit 0 / 21 GET / 0 POST / `overall red {6,4,18,1}`；D-F1 Low 等）/ 独立 E2E 脚本 / 原始输出 |
| `evidence/t11-diagnostics-build.log`（本地归档构建日志，已被 `.gitignore` 排除，未随仓库分发） | t11 离线 Release 构建日志（`SkipDeploy=true`：0 警告 / 0 错误；产物 850,944 B 后来于 00:52–00:56 经用户批准部署，§8.6） |
| [`../evidence/diagnostics-df1-reverification-2026-12-21.md`](../evidence/diagnostics-df1-reverification-2026-12-21.md)、[`diagnostics-doctor-e2e-raw-t16.txt`](../evidence/diagnostics-doctor-e2e-raw-t16.txt) | t16 对 t15 D-F1 修复的独立复核（D-F1 关闭；55 PASS / 0 FAIL / 0 OBS；191 tests OK）与原始输出 |
| `evidence/t18-followup-build.log`（本地归档构建日志，已被 `.gitignore` 排除，未随仓库分发） | t18 离线 Release 构建与静态只读审计日志 + 末尾 t21 小节（`SkipDeploy=true`：0 警告 / 0 错误；t18 初次产物 1,018,368 B / SHA-256 `e9d3731d…799c3`；**t21 重建产物 1,026,048 B / mtime 02:05:57 / SHA-256 `0FE44C2BB870BAA16E5227DB16EC9AE9ADFC0494C0935DEF4C987912615A321D`**；运行中部署 DLL 保持 t11 850,944 B / `c8566620…1162`；未部署、未重启） |
| [`../evidence/t21_regression_check.py`](../evidence/t21_regression_check.py)、[`t21-regression-check-output.txt`](../evidence/t21-regression-check-output.txt) | t21 对 t19 三条 Low（V1-F1/F2/F3）的源码修复自检：独立 Python 规则模型 + 源码形状断言 **45/45 通过**（含穷举 576 组方向配置中 `one_way_against_route` 命中 32 次；D1–D5 货运线计数 0/1/3/null；C1–C5 staffed 子集边界）——**不是 C#/Unity 运行时测试** |
| [`../evidence/v1-followup-t21-reverification-2026-12-22.md`](../evidence/v1-followup-t21-reverification-2026-12-22.md)、[`verify_t18_model_t22.py`](../evidence/verify_t18_model_t22.py)、[`t22_model_output.txt`](../evidence/t22_model_output.txt) | t22 对 t21 的独立复核（V1-F1/F2/F3 全部修复并关闭、无 blocker/medium/新 Low；独立重建 0/0 且哈希 `0fe44c2b…a321d` 一致；运行中 t11 DLL 未动；独立模型 33/33、0 obs；修复仍未在 Unity 运行时执行、未部署）/ 独立模型脚本 / 输出 |
| [`../evidence/v1-followup-t18-verification-2026-12-22.md`](../evidence/v1-followup-t18-verification-2026-12-22.md)、[`verify_t18_model.py`](../evidence/verify_t18_model.py)、[`verify_t18_model_output.txt`](../evidence/verify_t18_model_output.txt) | t19 对 t18 的独立验收（源码+构建可交付、无 blocker/medium、3 条 Low V1-F1/F2/F3；独立重建哈希 `e9d3731d…799c3` 一致；只读 live GET 确认运行中的 t11 桥无任何 t18 字段）/ 独立规则复算模型 / 其输出（20 PASS / 0 FAIL / 2 OBS） |
| [`../bridge/CS2MCP.Bridge/RequestHandlers.cs`](../bridge/CS2MCP.Bridge/RequestHandlers.cs) 及 `RequestHandlers.*.cs` | 桥路由与各端点实现（参数/返回/错误的最终依据）；t11 诊断端点位于 `RequestHandlers.Diagnostics*.cs`（已部署为运行中 850,944 B DLL）；t18 在 Industry/Services/Freight 加字段并新增 [`RequestHandlers.Diagnostics.FreightProbe.cs`](../bridge/CS2MCP.Bridge/RequestHandlers.Diagnostics.FreightProbe.cs)，t21 修复 V1-F1/F2/F3 并重建（源码 + 仓库 bin 1,026,048 B，SHA-256 `0FE44C2B…A321D`，未部署） |
| [`../bridge/CS2MCP.Bridge/HttpBridgeServer.cs`](../bridge/CS2MCP.Bridge/HttpBridgeServer.cs) | HTTP 监听、鉴权/token、Origin 检查、只读白名单、10 s 主线程等待 |
| [`../bridge/CS2MCP.Bridge/BridgeGridBuilderSystem.cs`](../bridge/CS2MCP.Bridge/BridgeGridBuilderSystem.cs)、[`GridPlanValidation.cs`](../bridge/CS2MCP.Bridge/GridPlanValidation.cs) | 服务端网格任务执行与规划校验 |
| [`../bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj`](../bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj)、[`../bridge/LICENSE-CS2MCP`](../bridge/LICENSE-CS2MCP) | 桥工程与 Apache-2.0 许可 |
| [`../helpers/README.md`](../helpers/README.md) | helpers 权威参考（全部参数、语义、测试清单、已知限制） |
| [`../helpers/cs2.py`](../helpers/cs2.py) / [`../helpers/cs2_helpers/bridge.py`](../helpers/cs2_helpers/bridge.py) | 客户端门面 / 唯一说 HTTP 的模块（超时、重试、错误分类、token） |
| [`../helpers/cs2_helpers/store.py`](../helpers/cs2_helpers/store.py) | workdir、原子 JSON、status-v1、events/run.log、`.lock`、`STOP`/信号 |
| [`../helpers/cs2_helpers/runsteps.py`](../helpers/cs2_helpers/runsteps.py) + [`../helpers/runsteps.py`](../helpers/runsteps.py) | 步骤队列执行器 |
| [`../helpers/cs2_helpers/simstep.py`](../helpers/cs2_helpers/simstep.py) + [`../helpers/sim.py`](../helpers/sim.py) | 有界模拟推进 |
| [`../helpers/cs2_helpers/mapscan.py`](../helpers/cs2_helpers/mapscan.py) + [`../helpers/mapscan.py`](../helpers/mapscan.py) | 只读地图侦察 |
| [`../helpers/cs2_helpers/district.py`](../helpers/cs2_helpers/district.py) + [`../helpers/district.py`](../helpers/district.py) / [`../helpers/gridplan.py`](../helpers/gridplan.py) | 网格规划器（别名） |
| [`../helpers/cs2_helpers/grow.py`](../helpers/cs2_helpers/grow.py) + [`../helpers/grow.py`](../helpers/grow.py) | 增长/健康循环（默认 dry-run） |
| [`../helpers/cs2_helpers/autopilot.py`](../helpers/cs2_helpers/autopilot.py) + [`../helpers/autopilot.py`](../helpers/autopilot.py) | 交替循环 + `add`（默认 dry-run） |
| [`../helpers/cs2_helpers/doctor.py`](../helpers/cs2_helpers/doctor.py) + [`../helpers/doctor.py`](../helpers/doctor.py) / [`../helpers/diagnose.py`](../helpers/diagnose.py) | 只读红/黄/绿/灰体检（29 项检查；只 GET、不取锁、不改速；`diagnose.json`）；[`../helpers/cs2_helpers/diagnose.py`](../helpers/cs2_helpers/diagnose.py) 为别名 |
| [`../helpers/profiles/example.json`](../helpers/profiles/example.json) | profile 模板（占位名，全部必须替换；`com_high` 故意写作 `CHANGE_ME_commercial_high`） |
| [`../helpers/tests/fake_bridge.py`](../helpers/tests/fake_bridge.py)、[`test_core.py`](../helpers/tests/test_core.py)、[`test_growth.py`](../helpers/tests/test_growth.py)、[`test_doctor.py`](../helpers/tests/test_doctor.py) | 可编排假桥 + 104 核心测试 + 67 规划/增长测试 + 20 doctor 测试（共 191，全离线；t13 时为 19/190，t15 增 1 条 `--strict-paused` 回归） |
| [`../tools/launch_hidden.ps1`](../tools/launch_hidden.ps1)、[`../tools/cdp.mjs`](../tools/cdp.mjs)、[`../tools/camshot.mjs`](../tools/camshot.mjs) | 隐藏桌面启动 / Gameface CDP / 定镜截图 |

---

## 7. 已知缺口与诊断现状（别假装有）

### 7.1 诊断能力：t10 六类需求 → t11（已部署）/ t17 取证 / t18（源码未部署）/ t12 doctor

t10 的 [`DIAGNOSTICS-REQUIREMENTS.md`](DIAGNOSTICS-REQUIREMENTS.md) 用只读实测（V1，约 20 万人口）把“看得到数字、看不出原因”拆成六类需求。**t11** 的六条只读 GET 已写入源码并离线编译；**2026-12-22 00:52–00:56 经用户批准，t11 的 850,944 B DLL 已部署到运行中的游戏并重启、只读冒烟**（外部 V1 工作流，§8.6；t13 在 00:14–00:15 记录的 404 是部署前状态）。**t17**（[`V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`](V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md)）对已部署的 t11 端点做了只读采样与 Game.dll 元数据取证，发现 extractor 岗位聚合、铁路 lane 级原因、deathcare 聚合口径三个具体缺口。**t18**（[`V1-FOLLOWUP-IMPLEMENTATION.md`](V1-FOLLOWUP-IMPLEMENTATION.md)）据此在既有处理器里新增字段/参数：只完成源码 + `SkipDeploy` 离线编译（0 警告/0 错误）；**t21 修复 t19 的 3 条 Low 并重建：仓库 bin 产物 1,026,048 B（mtime 2026-12-22 02:05:57，SHA-256 `0FE44C2B…A321D`；t18 初次构建 1,018,368 B 已被取代），仍未部署；运行中仍是 t11 850,944 B；t18/t21 新字段从未在游戏内执行、未实机验证**（§2.6）。t12 的 `doctor` 只用现有 GET；t18/t21 未改 helper/tests。**verifier**：t19 判定 t18 源码+构建可交付（独立重建哈希一致、无 blocker/medium），列 3 条 Low——V1-F1 `railProbe` 的 `one_way_against_route` 原因码分支不可达；V1-F2 `existingCargoTrainLinesInService` 硬编码 0；V1-F3 `excludedNoWorkplace` 不收“有 MaxWorkers 缺 Employee”的边角楼——**t21 已在源码修复这三条**（模型+源码断言 45/45；不是运行时测试），t22 独立复核通过、三条 Low 全部关闭（§8.6 G；独立模型 33/33、重建哈希一致）；仍未部署、未实机验证。Info 残余（运行时从未执行、性能未测、启发式非原生寻路、prefab 基础值不含升级）仍在。**在用户批准部署并实机核实前，t18 新字段不算可用能力；所有诊断/体检数据都只是报告，永不自动触发写。**

| 需求（t10 节） | t10 实测缺口（V1 当时，摘要） | 已实现与当前状态：t11 已部署 / t17 取证 / t18 源码（未部署）/ t12 doctor | 仍缺 / 待部署验证 |
|---|---|---|---|
| **公用事业拓扑**（§2.1） | `/city/services` 只有总量；`road-graph?nets=all` 2000 m 内 4,837 条只回 3,000，几乎全是 Invisible Path；Medium Road 的 `NetData` layers 只有 Road，**不能**据此判道路是否自带管线；需读 `UtilityLane` + 建筑节点/消费组件建模 | **t11 已部署**：`GET /city/utility-topology`（summary + facilities/carriers/alerts；`mode=full&experimental=true` 静态并查集模型给 islands/buildings/unassigned）。部署只读冒烟：summary 0.11 s、full 0.12 s（约 2 MB、`unverified-model`）。外部部署记录读数：扫描 10,172 条边，电力载体 1054（implicit 955 / explicit 99）、水 770、污水 770；14 个静态 islands、3537 栋归属、unassigned 0。t18 未改；t12 doctor `utilities.water/power` | 仍是静态 `unverified-model`、`nativeFlow:false`、无原生潮流/水压/电压、未校准、永不产绿；`deficitEstimate` 只是估计；校准需与人工已知孤岛/实测对照 |
| **服务量化诊断**（§2.2） | V1 有 26×Crematorium01、6×ParkMaintenanceDepot01、16 墓地、5 医院、13 诊所、3 焚烧、1 填埋、32 学校等；`/city/service-budgets.buildings` 12 项全 0（不可信）；`Hearse Notification` 的 target 是市民不是设施；无容量/覆盖/未满足原因 | **t11 已部署**：`GET /city/service-diagnostics` 的逐楼 enabled/employees/maxWorkers/staffedPercent/efficiencyRaw/nativeRaw/notifications、`unmappedIcons`、`budgetCrossCheck`。t17 实机（t11 旧聚合）deathcare 42 栋：workers 676、**maxWorkers null**（2×RuinsOldCemetery01 无岗位组件拖累“全员必须有上限”的口径）、capacity/load/coverage 全 null；其他服务到岗率 100%（部署冒烟）。**t18 源码（未部署）**：岗位聚合改为有岗位数据子集 + `staffCoverage.excludedNoWorkplace[]`（预期 deathcare `workers:676, maxWorkers:676, staffedPercent:100`，Ruins 归 `kind:"ruin"`）；新增 `configuredCapacity`/`runtimeLoad`/`facilityData`/`hearses`/`metrics.native` 与 deathcare flags 解码。t12 doctor 的 `service_budgets.efficiency`、`alerts.*` | **覆盖率与旧容量仍未实现**：逐楼/汇总 `capacity/load/loadPercent/coverageScore` 仍 `null`，`coverageFlags.capacity=false, load=false, coverage=false`（不读 `ServiceCoverageSystem`/`Game.Net.ServiceCoverage`，不伪造）。t18 的 `configuredCapacity`（prefab 基础值，未合并升级）与 `runtimeLoad`（当前仅 deathcare `LongTermStoredCount`）**不是运行时覆盖率**；t18 字段未部署、未实机验证，`676/676` 是 t17 基于逐楼数据的**部署后预期**，以实机响应为准 |
| **交通工程**（§2.3） | flow 39%、体积 131、839 路；723 路<50%、303 路<25%、瓶颈 19 组/20 道、最差 2%；`/city/vehicles` 有 queueHeads/destinations/deadlocks 但无 OD、无逐车道归因；`Route Vehicle Count` 滑杆已返回（min 0 / max 200 / default 100 / step 10，active:false adj 0）但语义未验证；`/build/junction` 只有 lights/nolights/stop/default，无相位/配时 | t12 doctor：`traffic.flow`、`traffic.bottlenecks`、`transit.waste`（只用现有 GET）；t11 的 `/city/diagnostics/snapshot` 可带 `traffic,transit-lines,transit-stops` 域；**t18 未涉及交通** | **仍缺**：车道级归因、车道容量、OD、信号相位/配时；公交车辆数滑杆只读展示、**先人工验证语义**，不得自动调；属 P1/P2 研究 |
| **产业真实指标**（§2.4） | 20 个特化区 `totalExtracted` 全 0.0；6 区 `resourceAmount=0`、4 区 `renters=0`；制造公司 employees 正常、抽取器 renter employees 0（口径失效）；须从公司/WorkProvider 取数，取不到就 null | **t11 已部署**：`GET /city/industry-diagnostics` 的 `reportedTotalExtracted`/`reportedReliable`/flags/workProvider/`companies[]`。t17 实机：20 区/6 零资源/4 无租户/20 区报告 0；1522 家公司中 16 家 extractor **全部 `employees:0, maxWorkers:0`**（真实当前 cap，不是读错层），制造业对照 SawMill 28/28 正常；`Wood production 0` 与 `maxWorkersPerCell` 未读出。**t18 源码（未部署）**：每 area + extractor 条目新增 `extractorDiagnostics`（`fittingWorkers=ceil(m_MaxWorkersPerCell*cells/2)`、`canGrow`、`gateReasons[]`、`assessment`、`predictedNextMaxWorkers`（`predictionOnly`）、`outputStored/storageLimit`、`propertyRenter`/`owner` 链等）、`extractorRaw`、`?includeRawComponents=true`、`?inspect=index:version`。t12 doctor `industry.city_balance`/`industry.extraction_data` | **`0` 是真实当前 cap，但根因未知**：在读到 t18 的 `m_MaxWorkersPerCell / fittingWorkers / canGrow / gateReasons / assessment` 之前，**不得再建议扩围/拆旧重建/新增特化区**（V1 扩围 4.5×、重建全新 L1、跑 1.5 h 仍 0/Wood 0）。**Timber ≠ Wood**：Wood 本地 `production 0`，Timber 是另一资源链（t17 `/city/production`），不能把 Timber 当采掘产出。`totalExtracted=0` 现被证明是真实无产出而非字段失效；`actualExtraction/actualEmployees/companyLedger` 仍 false/null。t18 字段未部署、未实机验证；运行时 `IndustrialProcessData`/`PropertyRenter→Attached→SubArea` 链若读空会进 gateReasons，不伪报 |
| **货运预检**（§2.5） | 70 stops（旧快照）；机场旧货站 inactive、港站/外联 active；CargoCountTrain=0 / Airplane=0 / Ship 6,952,725 / Truck 45,916,427（旧快照）；铁路采样节点物理连通仍 `PathfindFailed` → **静态连通不足以证明可运行** | **t11 已部署**：`GET /city/freight-diagnostics` 静态预检（货站 active/inactive、外联、统计、`rail` 物理分量、issues/repairSuggestions 仅人工审批、`proposal` 静态参数校验）。t17 实机：轨道 185 边 / 3 分量 [115,45,25]；active 货站 `74479:7`（CargoHarbor01 Railway Connection）与唯一同分量外联 `1469709:7`；`existingCargoRoutes` 仅 2 条船线、train 货运量 0；静态 proposal `valid:true` 但 legs `native_pathfind_not_available`；历史人工 `/transit/routes/create` 尝试 409 `PathfindFailed`。**t18 源码（未部署）**：`?probe=1` 新增 `railProbe`（`directed-lane-reachability-v1`、`confidence:"graph-heuristic-not-native-pathfinder"`、`nativePathfind:false`、`applied:false`；`counts/routePrefab/stops/stations/pairs/proposalPairs/blockers/sampleEdges`，`reachable` 可为 null 不猜；`blockers` 只列 observed-ecs / observed-ecs-graph / hypothesis）；默认响应在 t18 DLL 只多 `railProbe:null` 与 `cargoStops[].runtimeStopFlags`（运行中 t11 无 railProbe 字段）。t12 doctor 可选探针 | **原生 `POST /transit/routes/preflight`（`ApplyMode.Clear` 工具帧预览）仍未实现**（P1 安全评审；`nativePathInfo.available:false`）；t18 `railProbe` **只是静态启发式，不是原生寻路**——`reachable:true` 也不保证可运行、不得据此自动建线/拆轨/建站；`proposal/proposalPairs` 只做静态参数校验（`wouldCreate:false, noChanges:true`）；H2 独立 `freight.py` CLI 未交付；t18 字段未部署未实机验证（运行时 `TrackLane/ConnectionLane` 位置、`RouteConnectionData` 组件读取、`probe=1` 额外全量扫描性能未测，预计 <100 ms） |
| **可控实验**（§2.6） | 桥只有 `/build/toggle`（实测可逆）与 dryRun；无事务、无 toggle dryRun、无快照 diff；P0 只做只读影响预测 + 回滚计划文本，真实实验必须人工批准/存档/短时/可重载 | **t11 已部署**：`GET /city/toggle-impact` 只读回显当前状态；默认 `confidence:"insufficient"`（全 null/unknown）；`experimental=true` 仅对 `ElectricityProducer` 给 `unverified-model` 预测；`rollbackPlan` 只是数据（`executed:false`）；从不调用 `/build/toggle`。部署冒烟：旧实体 `415215:1` → 404（重载后实体失效），当时东燃气厂 `1398642:1&enabled=true&experimental=true` → 200（预测关停后岛内余量约 82%，只作 unverified 证据，**未执行任何开关**）。t12 doctor 的 `--fail-on`/`--strict-paused` 是体检门（t15 已修 D-F1、t16 独立复核关闭） | t18 未改；影响预测默认不可用（insufficient），不做水/污水/服务预测；**没有任何自动 toggle / 自动实验**；P1 的 `compare`/前后 diff、`advice`、实验模板未实现；`doctor` 无 `--save-snapshot`；真实实验必须人工批准、先 `/game/save`、短时、可重载检查点 |

**t18/t21 部署与只读冒烟（待用户批准；详见 [`V1-FOLLOWUP-IMPLEMENTATION.md`](V1-FOLLOWUP-IMPLEMENTATION.md) §5 与 `evidence/v1-followup-t18-verification-2026-12-22.md` §5）**：备份当前 t11 DLL → 关闭游戏到桌面 → 仅复制仓库 `bridge\CS2MCP.Bridge\bin\Release\CS2MCP.dll`（**t21 重建的 1,026,048 B 产物，SHA-256 `0FE44C2B…A321D`**；可选 pdb）覆盖模组目录 → 启动并载入存档 → `GET /ping` 确认 `CS2MCP 0.9.0` → 逐条只读 GET 冒烟：`/city/service-diagnostics?service=deathcare&limit=50`（预期 `workers=676,maxWorkers=676,staffedPercent=100`、`staffCoverage.excludedNoWorkplace` 列 ruins、`metrics.native` 与逐楼 `hearses/configuredCapacity/runtimeLoad` 非空、旧 `capacity/load` 仍 null）；`/city/industry-diagnostics?scope=areas&limit=50&includeRawComponents=true`（每 area 有 `extractorDiagnostics`：`queriesPresent` 9 项、`missingCompanyComponents`、`propertyRenter`、`area.cells`、`workforce.{employees,currentMaxWorkers,maxWorkersPerCell,fittingWorkers,outputStored,storageLimit,canGrow,gateReasons,assessment,predictedNextMaxWorkers}`）；`/city/industry-diagnostics?inspect=<当前 extractor 公司或建筑 index:version>`；`/city/freight-diagnostics?probe=1`（核对 `counts.trackLanes>0`、`stops[].stationChain/railAccessSource/startLanes`、`pairs[].reachable/reasonCodes`、`blockers[].confidence`、`routePrefab.routeConnectionData`），再 `...?probe=1&type=train&cargo=true&stops=<当前 active 货站>:<ver>&<当前 active 外联>:<ver>` 看 `proposalPairs`（t21 复查点：反向单向 pair 应为 `reachable:false` + `["one_way_against_route","native_unknown"]`；`existingCargoTrainLinesInService` 为真实计数或 `null`+`existingCargoTrainLinesUnavailableReason`，并与 `/transit/lines` 的 `isCargo && train` 行数对账；`staffCoverage.excludedStaffSubset` 应列出全部子集外楼及三种 reason）；**全程只读、不会建线**。任何 500/字段异常/超时 → 立即回滚 t11 备份 DLL 并重启，把响应原文带回。**ID/version 是 reload-volatile 的**：t10/t17 的样本（如 1321174:5、808688:3、74479:7、1427666:7、1398642:1）都不能硬编码，重载后从当前响应动态取 `index:version` 并处理 `entity_not_found_or_stale_version`。**helpers 不会部署、重启或覆盖 DLL。**

### 7.2 仍缺的桥能力（helpers 因此做不到）

- 运行中的 t11 桥已有上面六条诊断端点，但 **t18 的新字段不在运行中的 DLL 里**；`grow`/`autopilot`/`mapscan` **不消费**任何诊断端点（t18 也未改 helper）；服务需求仍只能从通知名 + `service-budgets` 效率推断；水务点位仍必须人在 profile 给出已核实候选点。
- **即便部署 t18，仍没有**：原生潮流/水压/电压（`utility-topology` 是静态 `unverified-model`）；原生服务覆盖率/容量（`service-diagnostics` 的 `capacity/load/loadPercent/coverageScore` 恒 `null`、`coverageFlags.capacity/load/coverage=false`；t18 的 `configuredCapacity`/`runtimeLoad`/`facilityData`/`hearses` 是 prefab 基础值与局部运行计数，**不是覆盖率**，且未合并升级）；公司级投入/产出/库存与实际抽取量（`industry-diagnostics` 的 `actualExtraction/actualEmployees/inputs/outputStored/shortages/companyLedger` 仍 `null`/false）；extractor `maxWorkers=0` 的根因（待 t18 的 `maxWorkersPerCell/fittingWorkers/canGrow/gateReasons/assessment` 实机读出后才能判断）；车道级交通归因/OD/信号配时；原生货运路径预览（`POST /transit/routes/preflight` 未实现；`railProbe` 只是静态启发式，`nativePathfind:false`）；`/find/building-sites`、`/get_operation`、`maxCost`、水流方向/流速。
- 没有 `/get_operation` / 异步建造操作 id / `maxCost`：写的结果未知只能人工只读核对；单次写可能超储备（只能事前查、事后复核）。大批量/长路超 10 s 时 503 风险更高（拆段与 grid 轮询已缓解）。
- 没有幸福因子级诊断：健康/幸福/教育/邮递等覆盖仍看 `/city/statistics` 或通知；`grow` 不会按因子排序补服务。
- 没有 `/find/building-sites` 或放置报价：服务/泵/排口选址候选只能人给；`/prefabs/info` 的 `placement.constructionCost` 可参考但不含全部实际费用。
- `/city/buildings`、`/city/roads` 上限 500 且无 offset/分页；`/prefabs` 上限 200、无 zone 类别；`/city/zoning/cells` 无过滤/分页：大城市会截断（`mapscan` 警告；`doctor` 把 `city.buildings` 转黄并设 `data_truncated`/`truncation[]`）。诊断端点自带的 `limit/offset` 只作用于它们自己的返回列表（如 utility `limit` 1–5000、service/industry `limit` 1–500、`offset`），不改变旧端点上限。
- 没有列表级的建造队列/批量执行/连通追踪/区域 atlas/搬迁；我们的 `/build/grid` 覆盖规则网格批量。

### 7.3 helpers 自身的边界

- `grow --apply` / `autopilot --apply` **未在实机存档验证**（设计如此：先离线测试）。所有启发式（服务正则映射、需求/jobs 阈值、80% 水务、critical 告警正则、区划 8 m/内缩 8 m/四象限拆分、缺路判定 `<4 个路中点`）都需要在备份存档上 1–2 轮 dry-run 校准；默认值不是“实测最优”。
- `autopilot` 的 tiles 规划在成熟城市上会过度规划（t4 自报的一次只读 dry-run 见到 194 块地 / 1552 路步；未经 verifier 独立复跑，启发式本身未实机校准）——用 `--tiles-every 0` 或只在新城用。
- `autopilot` 的未决不确定写拒绝门与 `--allow-uncertain-replay` 逃生口、`grow` 的 `--zone-max-ops` 硬上限/`partial` 截断语义、`runsteps` 的 `read_failure` 子段续跑：都由 t6/t7 修复并经离线假桥回归测试与 t9 独立复核（§8.5）；**未做真实游戏的故障注入**（真实 503/断连后的落盘时序与重放后果未实机验证）。逃生口只用于人工核对后的有意重放，不是自动恢复——若那条写其实已生效，重放仍可能重复/被校验拒绝。
- `grow` 的 `reduce_imports` 只报告，不调预算；`--speed keep` 不改速；`--rounds` 默认 1；多轮不会自动从上次轮号续。
- `runsteps` 队列版 `sim.run` 不因现金取消；要现金地板用 `sim.py`/`grow`。`runsteps` 遇 popup 不自行 dismiss。
- `doctor` 是**只读提示器，不是修复器**：红/黄/灰的阈值与告警归类正则是启发式（可调）；`/city/buildings` 截断时 `city.buildings` 只给黄并标 `data_truncated`（不会假装修全）；t11 探针 `missing` 不影响 `overall`，t11 数据也不会自动翻转既有检查的颜色；没有逐楼员工抽样、没有公交车辆政策检查、没有 H2 货运 CLI、没有 `--save-snapshot`；它不会替你暂停游戏（读运行中的游戏默认允许 → 帧在动时 `consistency` 黄 + `snapshot_drift`）。`--strict-paused` 要求首尾两次 `/state` 都 `paused:true` 且快照稳定，否则 exit 4（t15 修复了 t13 D-F1 的边角；t16 独立复核关闭，§8.6）。实机只跑过默认全量一次（t13，未带 `--strict-paused`，退出码 0；当时 t11 未部署，四个探针为 `missing`）；`--fail-on`/`--strict-paused`/`--out`/`--checks` 等门控在假桥单测/E2E 中验证；t18 未改 helper/tests。
- **t18/t21 字段（extractorDiagnostics/railProbe/staffCoverage/configuredCapacity/runtimeLoad/hearses 等）只在未部署的源码产物里**（t21 重建后仓库 bin 1,026,048 B，SHA-256 `0FE44C2B…A321D`；t18 初次构建 1,018,368 B 已被取代），只在离线编译/静态审计/独立 Python 规则复算中检查过（t19 验 t18；t21 自检 45/45 模型+源码断言；t22 复核见 §8.6 G），**从未在游戏内执行**；t19 在 01:56:11 的只读 live GET（5 次）确认运行中的 t11 桥不含任何 t18 新字段。t17 的 V1 实机读数全部来自**已部署的 t11 端点**（16 extractor 0/0、deathcare 42 栋 workers676/maxWorkers null、185 轨道边/3 分量等），不代表 t18 新字段已经工作；t18 刻意把缺失的组件/链/字段返回 `null + reason/gateReasons/blockers`（不猜、不伪报 0），但运行时组件假设与 `probe=1` 性能（预计 <100 ms）仍待部署后只读冒烟确认。
- **t21 对 t19 三条 Low 的修复（已在源码；未实机验证；t22 复核见 §8.6 G）**：**V1-F1**——`railProbe.pairs` 的反向可达改为从目标节点集 `tn` 沿 `outArcs` BFS 到源节点集 `sn`（`inArcs` 已移除）；反向单向 pair 现在返回 `reachable:false` + `["one_way_against_route","native_unknown"]`，不再误报 `switch_no_turn_or_direction_conflict`；`reachable:true` 仍仅在有前向有向路径时成立，未知方向仍为 `null + direction_unknown_edges_on_path`。**V1-F2**——`existingCargoTrainLinesInService` 改为取 `cargoRouteCounts["train"]`（`/transit/lines?limit=200` 中 `isCargo==true && type=="train"` 计数）；无 `lines` 数组或缺 `train` 键时为 `null` + `existingCargoTrainLinesUnavailableReason`，并输出 `existingCargoTrainLinesSource`；不再硬编码 0。**V1-F3**——`excludedStaffSubset[]`（兼容别名 `excludedNoWorkplace`）列出**全部** staffed 子集外的楼（缺 `Employee` buffer / 缺 `WorkProvider.m_MaxWorkers` / 两者皆缺），每条带 `hasEmployeeBuffer/employees/hasMaxWorkers/maxWorkers/reason`；聚合数字公式不变（deathcare 仍预期 676/676=100%）。三条修复只经 t21 的 Python 规则模型+源码断言自检（45/45）与 t22 verifier 独立复核（重建 0/0、哈希 `0fe44c2b…a321d` 一致；独立模型 33/33、0 obs；V1-F1/F2/F3 关闭、无 blocker/medium/新 Low），**没有在 C#/Unity 运行时执行过**；部署后需按 §7.1 冒烟清单重点核对这三处，并确认部署的是 1,026,048 B 新产物而不是 t18 的 1,018,368 B 旧产物。
- 所有测试离线跑在假桥（191 条）；**没有**实机写测试。唯一一次早期测试意外对回环发过一次只读 `GET /zones`，已修（先校验 `--zone-ratios` 再建客户端）并在 helpers README 披露；从未有测试向真实桥发过写请求。`doctor` 的只读 live 记录见 §8.5（t13）与 §8.6（t16 为离线复核）。
- 许可/来源：本仓库原创代码与文档为 **MIT + NO CLAUDE License (MITNC-1.0)**（`LICENSE`，源码可用，非 OSI 开源、非限商用）；桥 fork 源自 CS2MCP（Apache-2.0，`bridge/LICENSE-CS2MCP`），仅原创新增适用 MITNC；上游 `cs2-agent-helpers` 仅作设计参考（MIT），未复制其代码；上游 Agent Bridge 无 license、锁 1.6.2f1，不可分发、未使用；第三方声明见 `THIRD_PARTY_NOTICES.md`。

---

## 8. 验收、修订与核对记录（2026-12-21）

> 本节区分证据等级：**A. verifier 独立验收**——t5（初始 helpers，§8.1）、t9（F-1…F-7 修复复核，§8.5）、t13（doctor 与 t11 诊断源码，§8.5），均有留存报告/原始输出，以此为准；**B. t4 自报的实机只读 dry-run**（未被 verifier 独立复跑，仅作历史记录，§8.2）；**C. t8 / t14 修订时的离线核对**（不接触实时桥，§8.3、§8.5）。

### 8.1 t5 verifier 独立验收（以此为准）

- 报告：[`../evidence/helper-verification-2026-12-21.md`](../evidence/helper-verification-2026-12-21.md)；独立验收脚本 [`../evidence/verify_helpers_e2e.py`](../evidence/verify_helpers_e2e.py)（自写假桥 + 真实子进程，只绑定回环临时端口，不访问 8642，约 30 s）；原始输出 [`../evidence/helper-verification-e2e-raw.txt`](../evidence/helper-verification-e2e-raw.txt)（142 条 PASS + 2 条 OBS 全文）。
- 结论：**通过，无 blocker**。`py_compile` 22 个文件 exit 0；`python -m unittest discover -s helpers\tests -v` → `Ran 157 tests in 62.125s` / `OK`（验收当时为 95 核心 + 62 规划/增长；t6/t7 修复后增至 171，见 §8.3；t12 加入 doctor 的 19 条后为 190、t15 加 1 条后为 **191**，见 §8.5）；独立假桥端到端 **142/142 检查通过**（35 个场景，约 29.5 s，0 失败）；`--help` 与文档参数一致性核对通过。
- **实时桥**：t5 只做了 2 次只读 GET（约 22:49）：`/ping` → `{"ok":true,"mod":"CS2MCP","version":"0.9.0","gameMode":"Game","isLoading":false}`；`/state` → 城市「<private-city>」，**`paused:false`、`selectedSpeed:4.0`**。因不满足“已暂停”的 live smoke 前提，t5 **跳过**所有实时工具运行，未读取实时城市数据，**未发送任何 POST，未暂停/改速/存档/拆建**；验收期间对实时 8642 的访问仅上述 2 次 GET。
- 发现项（均不阻断交付；已由 t6/t7 修复，本次 t8 同步文档）：**F-1**（Medium）autopilot 普通重跑会重放不确定写 → 加启动/每 chunk 拒绝门 + `--allow-uncertain-replay`；**F-2**（Low）`grow --zone-max-fields 0` 帮助称 unlimited 但 CLI 拒绝 → 已允许 0–10000，0=不限；**F-3**（Low）本手册 §1.5 对 grow 现金检查的描述不准确 → 本次修订；**F-4**（Low）runsteps 拆分子段中现金预检读失败掉进 INTERNAL → 已改为 blocked `read_failure` + 子段续跑；**F-5**（Low）`grow --zone-max-ops` 未在象限递归内强制 → 已改为硬上限并记录 `partial`/`truncated`/`zone_max_ops_reached`；**F-6**（Info）t4 自报的 live dry-run 无法由留存工件复核 → 本节如实区分；**F-7**（Info）`profiles/example.json` 的 `com_high` 占位名像真实 prefab → 已改为 `CHANGE_ME_commercial_high`。
- 独立验收同样**没有实机写验证**（设计如此）：`runsteps` 真跑、`sim.py`、`grow --apply`、`autopilot --apply` 只在假桥（实现者单测 + 独立 E2E）中验证；未覆盖项见报告 §7（例如真实游戏的 409/503 时序、完整墙钟时长、部分放置分支依赖实现者单测与静态审阅）。

### 8.2 t4 自报的实机只读 dry-run（未被 verifier 独立复跑；仅作历史记录）

上一版手册作者（t4）在 2026-12-21 22:53–23:02 左右对本机实时桥做过只读 dry-run，workdir 用 `%TEMP%\cs2-doccheck\…` 临时目录，后来临时目录被清理，**没有留档工件**；t5 查找该目录未找到。因此下列结果只能算 t4 自报，**不作为验收通过依据**：

| t4 自报执行过的命令（当时版本） | t4 自报结果 |
|---|---|
| `python helpers\cs2.py ping --json` / `state --json` | ping `ok:true, mod:"CS2MCP", version:"0.9.0", gameMode:"Game"`；state `cityLoaded:true, cityName:"<private-city>", simulation.paused:false, selectedSpeed:4.0` |
| `python helpers\mapscan.py --workdir <tmp>\map-dry --json` | exit 0；`map.json` 约 605 KB、`ascii.txt`、`raw/`；`buildings_truncated`（3557→500）；摘要含 `glyph_counts/summary/warnings/outputs` |
| `python helpers\district.py --workdir <tmp>\demo --x0 0 --z0 0 --cols 3 --rows 3 --road "Medium Road" --out …\steps.json --plan …\district.json --json` | exit 0；`schema:"cs2-helpers/district-v1"`；离线、零请求；8 步（3×3 网格 8 条线） |
| `python helpers\runsteps.py --workdir <tmp>\demo --queue <tmp>\demo\plan\steps.json --dry-run --json` | exit 0；`schema:"cs2-helpers/plan-v1"`；`total:8`；只读 `/ping` + `/state` |
| `python helpers\grow.py --workdir <tmp>\growth-dry --profile helpers\profiles\example.json --rounds 1 --json` | exit 0；`dry_run:true`；写出 `rounds\round-0001.json` 等；`gates.cash/budget/imports` 通过、`alerts` 未通过（`Hearse Notification×5`）→ `would_stop:"critical_alerts"` |
| `python helpers\autopilot.py --workdir <tmp>\auto-dry --queue <tmp>\demo\plan\steps.json --max-rounds 1 --json` | exit 0；`state:"done"`；events：`would queue 1552 road step(s) for 194 tile(s)`、`would run 8 build step(s) from queue.pos=0` |
| `python helpers\autopilot.py --workdir <tmp>\auto-dry --queue …\queue.json add …\steps.json --json` | exit 0；`added:8, total:8, queue.pos_touched:false` |

说明：这些是**旧版**（`example.json` 的 `com_high` 还是 `CCP6 Commercial Low`）下的自报结果；现在模板改为 `CHANGE_ME_commercial_high`，照抄模板再跑 grow dry-run 会多一条 `profile_zone_missing`（com_high）警告，其他行为以当前实现为准。t5 报告同时指出：这些 dry-run 的“零 POST”性质已由代码审查与独立假桥 E2E（GR-01、AP-01 等的 0 POST 断言）验证。**本节不声称任何实机写路径曾经运行。** 后续若再做实机只读 dry-run，应把脱敏后的 `status.json`/round 摘要/`map.json` 摘要留档到 `evidence/` 以便审计。

### 8.3 t8 修订时的离线核对（本次；未接触实时桥）

- 修复落地核对（读代码 + 读 `helpers/README.md`，t6/t7 最终版本）：`helpers/cs2_helpers/autopilot.py`（`pending_uncertain_in_build`、启动拒绝、`--allow-uncertain-replay`、`autopilot.uncertain_*` 事件、`replayed_uncertain`、`queue.start_pos`）；`helpers/cs2_helpers/grow.py`（`--zone-max-fields` 0–10000 / 0=不限；`--zone-max-ops` 硬上限在 `attempt()` 每次尝试前检查；`partial`/`truncated`/`zone_max_ops_reached` 警告）；`helpers/cs2_helpers/runsteps.py`（`StepPrecheckAbort`/`read_failure`、`_remember_partial_split`/`_pick_partial_resume`、`partial_split` 写入与续跑）；`helpers/profiles/example.json`（`com_high: "CHANGE_ME_commercial_high"`）；`helpers/tests/test_core.py`、`helpers/tests/test_growth.py`。
- 离线测试（t8 两次重跑均通过）：`python -m unittest discover -s helpers\tests`（仓库根）→ **`Ran 171 tests` / `OK`**（67.464 s 与 69.197 s 两次；`tests/test_core.py` 104 + `tests/test_growth.py` 67，全离线假桥）。t6 报告其模块 `python -m unittest tests.test_growth` → 67 OK；t5 当时的 157 条基线见 §8.1。（t9 复核时为 171；t12 追加 19 条 doctor 测试后全量 190、t13 独立重跑确认；t15 再增 1 条 `--strict-paused` 回归后全量 **191**，见 §8.5。）
- `--help` / 文档参数：PLAYBOOK、README、helpers/README 中出现的 helper 命令（含把 `$W`/`$P`/`<X0>` 替换后的流程命令）都用真实 argparse parser 解析通过（47 条；另 2 条 `python -m cs2_helpers.<module> --help` 实跑 exit 0）；`grow --help` 的 `--zone-max-fields`/`--zone-max-ops` 帮助文本与 `autopilot --help` 的 `--allow-uncertain-replay` 帮助文本已对照当前代码。
- 链接/路径：`docs/PLAYBOOK.md`、`README.md`、`ROADMAP.md`、`helpers/README.md` 的 Markdown 链接与仓库路径引用逐一检查（结果见交付报告）。
- 本次修订**没有**运行任何实时桥命令；上文所有实时观测均来自 §8.1（t5，2 次 GET）与 §8.2（t4 自报）。

### 8.4 对照源码核实（未实机执行写路径）

- 路由表：[`../bridge/CS2MCP.Bridge/RequestHandlers.cs`](../bridge/CS2MCP.Bridge/RequestHandlers.cs) 的 `switch(request.Path)`：**源码现有 99 个 case + `/ping`**——原有 93 条 + t11 新增 6 条只读诊断路由（§2.5，`RequestHandlers.Diagnostics*.cs`；t18 未增删路由）；t13 时运行中的旧 DLL 只有原来的 93 条 + `/ping`；2026-12-22 00:52–00:56 已部署 t11 DLL（§8.6）。本手册 §2.2/§2.3 旧路由参数逐个对照 `RequestHandlers.{Roads,Zoning,Build,Placement,MapTiles,Grid,Meta,Economy,Management,Policies,Perception,ZoneCells,Toggle,TerrainFlatten,Vehicles}.cs` 的 `TryGet*`/`Query.TryGetValue` 核对；§2.5 的 6 条诊断路由参数对照 `RequestHandlers.Diagnostics*.cs` 核对。预算 `totalExpenses` 的符号以基线证据 [`../evidence/before/city_budget.json`](../evidence/before/city_budget.json)（`totalExpenses:-1197437`、`balance:256572`）为准，源码注释里的“positive costs”与基线口径不符，直接读 `balance`。
- 上游 PLAYBOOK 规则与 caveat：BENCHMARK-UPGRADE §3.6–§3.7 及本机副本 `cs2-feasibility\shots\_agent-helpers\PLAYBOOK.md`；V1/V3 教训取自 `cs2-feasibility\docs\V2-500K-LESSONS-AND-PLAN.md`、`V3-HANDOFF-20261221.md`（均在仓库外）。
- **没有在实机执行过的写命令**：`runsteps`（真跑）、`sim.py`、`grow --apply`、`autopilot --apply`、`district --validate/--skip-existing`、`save` 动作、任何 `/build/*`、`/sim/*`、`/game/save` 写。这些只由离线测试与源码/`--help` 核对；第一次实机使用请按 §5 与 §7 的说明由人值守、先备份存档、先 dry-run。

### 8.5 t9 修复复核、t13 诊断验收、t15 修复 D-F1 与 t14 登记（工作日期 2026-12-21；验证窗口跨到 2026-12-22 00:04–00:30）

**A. t9 修复复核（verifier，独立）**

- 报告 [`../evidence/helper-verification-followup-2026-12-21.md`](../evidence/helper-verification-followup-2026-12-21.md)，原始输出 [`../evidence/helper-verification-followup-e2e-raw.txt`](../evidence/helper-verification-followup-e2e-raw.txt)。结论：**通过，无 blocker、无未解决 Medium**。F-1 由独立 E2E 正面验证（普通重跑被拒、0 新 POST；只有 `--allow-uncertain-replay` 重放并留痕）；F-2/F-4/F-5 已修复并独立复现；F-3/F-6/F-7 的文档与模板已同步。另有 2 条 Low/Info 级小观察（不阻断；其中 G-3 指出 t5 的 142/142 是修复前快照，修复后独立 E2E 为 **165/165、39 场景、0 observations**）。当时单测 **171**（104+67；`Ran 171 tests in 73.825s` / `OK`）。本轮 verifier **没有访问实时桥**（0 请求）；t5 报告与原始输出的哈希未变。

**B. t13 诊断验收（verifier，独立；含只读 live）**

- 报告 [`../evidence/diagnostics-verification-2026-12-21.md`](../evidence/diagnostics-verification-2026-12-21.md)，独立 E2E 脚本 [`../evidence/verify_doctor_e2e.py`](../evidence/verify_doctor_e2e.py)，最终原始输出 [`../evidence/diagnostics-doctor-e2e-raw.txt`](../evidence/diagnostics-doctor-e2e-raw.txt)（`checks: 49 total, 49 passed, 0 failed; observations: 1`）。
- 结论：**通过；无 blocker、无 medium**。单测独立重跑 **`Ran 190 tests in 94.963s` / `OK`**（104 core + 67 growth + 19 doctor；0 FAIL/0 ERROR/0 skipped）；doctor 独立假桥 E2E **49/49 通过**（约 14.4 s；40+ 次调用全部只 GET、0 非 GET；只写 workdir 的 4 个文件，`--out` 只多一个）；t11 独立 Release 重建 **0 警告/0 错误**，产物 SHA-256 与 t11 一致（确定性构建），**只刷新仓库 `bin\Release`，未部署**。
- **t11 静态/构建审计**：99 个唯一 case（93 旧 + 6 新）；旧 93 条仅追加未改（`RequestHandlers.cs` 唯一 hunk `@@ -239,0 +240,12 @@`）；6 个入口首句 `DiagGetOnly`（非 GET → 405）；无 ECS/工具/模拟/存档写 API 命中（唯一 `CreateEntityQuery` 是读查询）；`toggle-impact` 的 `manualRollbackRequest` 只是数据；`freight-diagnostics` 未调用任何工具；**原生 `POST /transit/routes/preflight` 未实现**；`docs/DIAGNOSTICS-IMPLEMENTATION.md` 的 6 路由/schema/默认参数与源码一致。运行中旧 DLL 未被覆盖（564,224 B、mtime 2026-12-21 19:14:55、SHA-256 `66de61…`），新 DLL 只在 `bin\Release`（850,944 B、`c85666…`），游戏 PID 20228 未重启。
- **实时只读（t13 执行，t14 仅登记）**：约 00:14:39 `GET /ping` 200（`CS2MCP 0.9.0`、Game）；`/state` → <private-city>，`paused:true`、`selectedSpeed:0.0`、`frameIndex:12057636`。6 条新路由逐一 GET **全部 404** `unknown endpoint`（运行中的是未部署旧 DLL，无半部署；**这是部署前状态**——实际部署发生在 00:52–00:56，见 §8.6）。`python -B helpers\doctor.py --bridge-url http://127.0.0.1:8642 --workdir <临时目录>\wd --json --no-fsync` → **exit 0、约 0.61 s、21 次请求全部 GET / 0 POST、`overall:"red"`、`summary {red:6, yellow:4, green:18, gray:1}`**、`snapshot.stable:true`（首尾同帧、同暂停状态）、`data_truncated:true`（`/city/buildings` limit 500 / returned 500 / total 3569）、`diagnostics.missing` 为 4 条 t11 探针（均 404）；临时 workdir 仅 `diagnose.json`、`status.json`、`events.jsonl`、`run.log` 四个文件。结果与 t12 自报数字完全一致（城市状态略有变化：frame 12057636、paused=true）。非绿项：**red** = `alerts.industry_inputs` 77（No Inputs×77）、`alerts.traffic` 19、`labor.unemployment` 31.06%（employed 63854 / jobs 64873）、`traffic.flow` 40.0%（839 路均值，瓶颈 62 lanes）、`traffic.bottlenecks` 62（最差采样路 2.0%）、`industry.city_balance` 10 个 top deficit + No Inputs 77；**yellow** = `utilities.power`（发电 15,034,964 远大于消费但有 3 个电力图标）、`alerts.electricity` 3（Powerline Not Connected×3）、`alerts.no_road` 2（Dead End×2）、`city.buildings` 500/3569 截断；**gray** = `industry.extraction_data`（20 个专业区 `totalExtracted` 全 0，数据不可信）。verifier 对实时桥合计 8 个探针 GET + doctor 的 21 个 GET = **29 GET / 0 POST**；未暂停/改速/存档/拆建/重启/杀进程。（这些数字是 00:15 左右的瞬时观测，不是对当前状态的承诺。）
- **t13 发现（文档已按此表述）**：**D-F1 Low**——`--strict-paused` 在“两次 `/state` 均 `paused:false` 且 `frameIndex` 未变”时不 exit 4（`stable:true`），与帮助文案“not paused or drifted”不一致（t12 当时的代码；**t15 已修复，见下面 D 段**）。**D-I1 Info（主要残余风险）**——t11 六条端点只经编译与静态审计，**从未在 Unity 运行时执行**；运行时组件行为、全量净边扫描耗时、异常路径待部署后只读冒烟。**D-I2 Info**——告警严重短语只识别特定英文写法（如 `Electricity Not Enough` 不计 severe）。**D-I3 Info**——Release DLL 还包含工作树里先前已有的未提交 linger 补丁，部署前负责人应审阅来源。
- **t13 覆盖边界**：实机 doctor 只跑了默认全量一次（当时 `paused=true`）；`--fail-on`/`--strict-paused`/`--out`/`--checks`/`--color` 等门控与参数只在假桥单测/E2E 验证；完整 live JSON 未入库（临时目录已清理，命令可复现）；t11 运行时行为未测。

**C. t14 本次文档修订的离线核对（未接触实时桥）**

- 对照源码复核：`RequestHandlers.cs`（99 case；240–251 行 6 个新 case）；`RequestHandlers.Diagnostics{,.Utility,.Services,.Industry,.Freight}.cs` 的参数名/默认值/范围（snapshot：`domains` 默认 9 域、可选再加 4 域，`notificationsLimit` 1–500 默认 500，`linesLimit` 1–200 默认 200；utility：`domain/mode/experimental/includeCarriers/includeBuildings/x,z,radius/limit` 1–5000 默认 2000；service：`service` 7 类、`includeBuildings/includeCoverage/x,z,radius/limit` 1–500 默认 200、`offset`；industry：`scope/area/resource/includeCompanies/includeIdle/limit` 1–500 默认 200、`offset`；freight：`type/cargo/stops` 进入 `proposal` 模式；toggle-impact：`index/version/enabled` 必填，`experimental/checkpointName` 可选）；`doctor.py --help` 与 `cs2_helpers/doctor.py` 的 `build_parser`、退出码与 gate 行为。
- 离线测试（t14 重跑）：t15 落盘前 `python -m unittest discover -s helpers\tests` → `Ran 190 tests in 92.695s` / `OK`（104 + 67 + 19）；**t15 落盘后的最终重跑 → `Ran 191 tests in 95.690s` / `OK`（104 + 67 + 20；全离线假桥）**。
- 文档命令/链接：PLAYBOOK、README、helpers/README 的 helper 命令用真实 argparse parser 校验通过（57 条，另 2 条 `--help` 实跑 exit 0）；四份文档（PLAYBOOK/README/ROADMAP/helpers README）的 Markdown 链接与仓库路径引用校验通过；表格/围栏无破损（详见交付报告）。
- 本次修订**没有**运行任何实时桥命令；§8.5 的所有实时观测均来自 t13 报告（上述 29 GET）与 t5/t9 记录。

**D. t15 对 t13 D-F1 的修复（planner-engineer；t14 登记，未实机复跑）**

- **行为**：`--strict-paused` 不再只看 `stable`。`strict_paused_reasons(snapshot)` 要求**开始与结束两次 `/state` 的 `paused` 都是 `true`**（缺失/null 视为未暂停）**且** `snapshot.stable is True`；任一不满足即触发 `strict_paused` 门：exit 4，报告仍写出，`report.gate.reasons[0].detail` 列出每个未满足条件。默认（不带 `--strict-paused`）仍允许读运行中的游戏（`consistency` 黄、`snapshot_drift`）。
- **报告字段**：`report.gate` 新增 `strict_paused_ok`（带该开关时为布尔；否则 null）与 `strict_paused_reasons[]`；`strict_paused` 门 code 不变。`--strict-paused` 的帮助与模块 docstring 已同步为“paused at BOTH start and end /state samples AND snapshot stable”。
- **测试**：`helpers/tests/test_doctor.py` 20 条（新增 1 条 `--strict-paused` 回归）；t14 最终重跑全套 **`Ran 191 tests in 95.690s` / `OK`**（104 core + 67 growth + 20 doctor）。t15 的代码已在 `helpers/cs2_helpers/doctor.py` 与 `helpers/README.md` 落盘（t14 对照源码复核）。
- **未复跑的部分**：t13 的实机 doctor 结果是修复前（未带 `--strict-paused`）的记录，仍然有效；t15 的修复只经单元测试（离线假桥）验证，**没有再次对实时桥运行 `--strict-paused`**。`docs/DIAGNOSTICS-IMPLEMENTATION.md`、t13 报告与 t11 源码未变。

### 8.6 t16 D-F1 复核、t11 部署、t17 取证、t18 后续扩展、t19 验收与 t21 修复登记（2026-12-22 00:34–02:15）

**A. t16 对 D-F1 的独立复核（verifier，纯离线）**

- 报告 [`../evidence/diagnostics-df1-reverification-2026-12-21.md`](../evidence/diagnostics-df1-reverification-2026-12-21.md)；原始输出 [`../evidence/diagnostics-doctor-e2e-raw-t16.txt`](../evidence/diagnostics-doctor-e2e-raw-t16.txt)（55 PASS / 0 FAIL / 0 OBS）；独立 E2E 脚本 [`../evidence/verify_doctor_e2e.py`](../evidence/verify_doctor_e2e.py) 已更新。结论：**D-F1 已修复，复核通过；无 blocker、无 medium、无新发现**。t16 对实时桥 **0 请求**。
- 数字：`python -m unittest tests.test_doctor -v` → `Ran 20 tests in 26.602s` / OK；全套 `Ran 191 tests in 94.710s` / OK（104 core + 67 growth + 20 doctor）；独立 E2E `checks: 55 total, 55 passed, 0 failed; observations: 0`（17.3 s；observations 从 t13 的 1 条降为 0）。行为：`--strict-paused` 对 `paused=false` 即使 `framesElapsed=0` 也 exit 4；`paused=true + stable` exit 0；`paused=true + 漂移` exit 4；混合状态按两端逐项校验；帮助/别名/`helpers/README.md` 与实测一致，`report.gate`/`status.json` 字段与文档一致。t13 的其余 Info/残余风险不在 t16 范围（其中“t11 当时未部署”随后由下面的 B 改变）。

**B. t11 诊断 DLL 的用户批准部署与只读冒烟（外部 V1 工作流；非 t14/t20 执行）**

- 记录在仓库外：`cs2-feasibility/docs/V1-DIAGNOSTICS-DEPLOYMENT-20261222.md`。用户回复“批准1”；2026-12-22 00:52–00:56：旧 DLL（564,224 B，SHA-256 `66DE61…A30B`）备份到 `cs2-feasibility/backups/mods-CS2MCP-before-diagnostics-20261222/`；部署 **t11 构建 850,944 B**（mtime 00:08:41，SHA-256 `C85666…1162`，与仓库 bin 一致）并附带 PDB；重启 Cities2（新 PID 7460），载入 `<private-save>`（人口 236,517，游戏内 2028-01-05 23:15，暂停）。首次重启发现缓存自动启用 Road Builder/Citizen Cleaner，已移出备份并重启回 V1 模组集。
- 只读冒烟（全 GET；原始响应在 `cs2-feasibility/v1work/diag_after_deploy/`）：`/city/diagnostics/snapshot` 200（0.06 s，missing=[]，stable，frame 12057644 首尾相同）；`/city/industry-diagnostics?scope=areas&limit=50` 200（0.15 s）；`/city/freight-diagnostics` 200（0.05 s）；`/city/service-diagnostics?service=all&limit=50` 200（0.05 s）；`/city/utility-topology?domain=all&mode=summary` 200（0.11 s）；`...?mode=full&experimental=true&includeBuildings=true&limit=5000` 200（0.12 s，2,017,728 B，标 `unverified-model`）；`/city/toggle-impact` 旧实体 `415215:1` → 404（重载后实体变化，非端点故障），`1398642:1&enabled=true&experimental=true` → 200（`readOnly:true, writesPerformed:false, confidence:"unverified-model"`）。
- 首轮读数（均为 t11 字段，外部流程瞬时读数，不是 t20 的测量）：产业 20 区、6 零资源、4 无租户、20 区 `reportedTotalExtracted=0`、`reportedReliable=false`、`actualExtraction:null`；16 家有租户采掘企业 `enabled:true` 但 `workers:0/maxWorkers:0`；到岗率 healthcare 950/950、garbage 1050/1050、education 1525/1525、fire 116/116、police 160/160、parks 72/72 均 100%，deathcare 42 栋 workers 676、maxWorkers null；rail 185 边 / 3 分量 [115,45,25]、train cargo 0 / ship 7,042,725 / airplane 0 / truck 47,740,691、2 条船线；utility summary 电产 15,034,964 / 用 2,700,336 / 出口 5,000,000，水 2,701,938 / 1,021,139（37.8%），污 3,324,000 / 1,021,139（30.7%）；full 静态模型扫描 10,172 边、islands 14、建筑归属 3537、unassigned 0；东燃气厂 `toggle-impact` 实验模型预测关停后岛内余量约 82%、覆盖 3529 栋（**未执行任何开关**）。t17 后来修正了其中两点解释：`maxWorkers=0` 是真实当前 cap（原因待查）而非“没有岗位”；`totalExtracted=0` 是真实无产出而非字段失效。

**C. t17 取证（researcher，只读 GET + Game.dll 元数据）**

- 文档 [`V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md`](V1-FOLLOWUP-WORKPROVIDER-FREIGHT.md)（304 行）。采样窗口 01:29–01:40；只发 GET（含对已部署 t11 端点 `/city/industry-diagnostics`、`/city/service-diagnostics`、`/city/freight-diagnostics` 的采样）；期间外部流程同时推进游戏（`paused`→speed4、版本 5→7、停靠站集合变化）——这些变化不是 t17 所为。
- 关键结论：**A** extractor `maxWorkers=0` 是租户公司实体 `WorkProvider.m_MaxWorkers` 原值（真实 cap，不是读错层）；IL 规则 `fittingWorkers=ceil(m_MaxWorkersPerCell*areaCells/2)`，cap 增长需 `employees==cap && fitting-cap>1 && outputStored<storageLimit`；V1 已做扩围 4.5×、重建全新 L1、跑 1.5 h 仍 `workers0/maxWorkers0`、Wood 0 → **在 t18 输出新字段前不再建议扩围/重建/新增特化区**；`Wood production 0 / maxProduction 0 / consumption 2,462,729 / balance -2,462,729 / stored 834,961` 与 `Timber production 2,027,850 / consumption 995,321 / balance +1,032,529 / maxProduction 2,027,850` 是两条资源链。**B** 现有 `rail.connectedPairs` 只是“最近 Train 边中点 ≤250 m”的无向近似；历史人工 `/transit/routes/create` 在 active 站/外联、静态校验通过下仍 409 `PathfindFailed` → 需 lane 级只读 probe，原生预览仍 P1。**C** deathcare `maxWorkers=null` 是“所有楼都必须有上限”的聚合口径被 2×`RuinsOldCemetery01` 拖累；40 栋有数据（26×Crematorium01 20/20、12×Cemetery02 10/10、2×Cemetery01 18/18）合计 676/676=100%。**ID 随时变**：同一存档同一帧，旧记录 `1321174:5/808688:3` 与 01:29 的 `74479:5/1469708:5`、01:36 的 `:7` 不同；旧 ID 404/stale，禁止硬编码。

**D. t18 后续诊断扩展（platform-engineer；仅源码 + 离线构建，未部署、未实机验证）**

- 文档 [`V1-FOLLOWUP-IMPLEMENTATION.md`](V1-FOLLOWUP-IMPLEMENTATION.md)（97 行）+ 构建日志 `evidence/t18-followup-build.log`（本地归档，已被 `.gitignore` 排除，未随仓库分发）。只改 `RequestHandlers.Diagnostics.Industry.cs`、`.Services.cs`、`.Freight.cs`，新增 `RequestHandlers.Diagnostics.FreightProbe.cs`；未改路由表（仍 99 case）、未改 t11 的 snapshot/utility-topology/toggle-impact 与既有路由默认语义（只新增字段/参数）、未改 helper/tests、未覆盖运行中 DLL、未重启。
- `dotnet build … -c Release -p:SkipDeploy=true --nologo --no-incremental` → **0 警告 / 0 错误**（4.99 s）；仓库 `bin\Release\CS2MCP.dll` **1,018,368 B**（mtime 2026-12-22 01:50:09）；已部署运行中 DLL 保持 **850,944 B**（mtime 00:08:41）。字段/参数/语义见 §2.6 与本条文档；t18 期间只对已部署的 t11 端点做过少量只读 GET，**新字段从未在游戏内执行**。t18 文档 §5 给出待用户批准的部署与只读冒烟清单。

**E. t19 对 t18 的独立验收（verifier，2026-12-22 01:52–02:00）**

- 报告 [`../evidence/v1-followup-t18-verification-2026-12-22.md`](../evidence/v1-followup-t18-verification-2026-12-22.md)；独立规则复算脚本 [`../evidence/verify_t18_model.py`](../evidence/verify_t18_model.py)（纯标准库，无网络/live）与输出 [`../evidence/verify_t18_model_output.txt`](../evidence/verify_t18_model_output.txt)（20 PASS / 0 FAIL / 2 OBS）。
- 结论：**源码 + Release 构建可交付；无 blocker、无 medium**。独立 Release 重建（`SkipDeploy=true`）exit 0、0 警告/0 错误；产物与 t18 交付字节一致：**1,018,368 B，SHA-256 `e9d3731d…799c3`**（独立重建后 mtime 01:53:19，哈希不变）。运行中 `Mods\CS2MCP\CS2MCP.dll` 保持 **850,944 B / mtime 00:08:41 / SHA-256 `c8566620…1162`**（t11 构建，未改），`Cities2` 仍 PID 7460 / 启动 00:52:59，未部署、未重启；t18 只改声明的 4 个 C# 文件（Industry/Services/Freight + 新 FreightProbe），路由表、t11 的 snapshot/utility/toggle-impact、helper/tests 未动；静态只读审计未发现写操作/工具激活/原生寻路调用；默认响应向后兼容（无 `probe` 时 `railProbe:null`、旧字段保留 + 新增 `runtimeStopFlags`；Services 旧 capacity/load/coverageScore 仍 null / coverageFlags false；Industry 旧字段保留）。
- **只读 live GET（01:56:11，5 次请求，0 非 GET）**：`/ping` 200（CS2MCP 0.9.0/Game）；`/state` → <private-city>、`paused:true`、`frameIndex:12287019`；`/city/industry-diagnostics?limit=2` 200（areas 20 个，**均无 `extractorDiagnostics`**）；`/city/service-diagnostics?service=deathcare&limit=1` 200（deathcare `workers:676, maxWorkers:null, staffedPercent:null`，无 `staffCoverage/configuredCapacity/runtimeLoad/native`）；`/city/freight-diagnostics?probe=1` 200（**无顶层 `railProbe`**，`probe=1` 被旧构建忽略，cargoStops 无 `runtimeStopFlags`）。→ 运行中的仍是 t11 构建，**不含任何 t18 新字段**；t18 新字段运行时行为仍属未验证。
- **3 条 Low（t19 §4；均不阻断交付；**随后已由 t21 在源码修复，见下面 G**；t19 的原始记录保留作历史）**：**V1-F1** `FreightProbe.cs` 的反向可达探测（从目标沿 `inArcs`）与已返回的前向失败是同一可达关系，`one_way_against_route` 分支不可达——反向单边场景 `reachable` 仍为 `false`（不产生假 `true`），但 `reasonCodes` 落到 `switch_no_turn_or_direction_conflict`（+`native_unknown`）；模型复算 600 组小图命中 0 次。**V1-F2** `railProbe.existingCargoTrainLinesInService` 硬编码 `0`，未从现有货运线统计（当前基线恰为 0，日后有货运列车线会失真）——不要当实况计数，用 `/transit/lines` 或 `existingCargoRoutes`。**V1-F3** `staffCoverage.excludedNoWorkplace` 只在缺 `WorkProvider` 时追加；“有 MaxWorkers 但缺 Employee buffer”的边角楼不会列入 excluded、也不计入 workers，但由 `staffCoverage` 计数（`staffMatchedBuildings` 等）暴露、不按 0 计入（当前 deathcare 楼不受影响）。
- **Info / 残余风险（t19 §4）**：t18 新字段从未在 Unity 运行时执行（组件位置/字段假设待部署冒烟）；性能未 benchmark（`?probe=1` 全量扫描、industry 每 extractor 重复读、service prefab 读取）；`railProbe` 是启发式而非原生寻路（`nativePathfind:false`、`applied:false`，`reachable:true` 不证明可通车，绝不可自动建线/创建车辆）；prefab 基础值不合并升级；文档小遗漏（`probe=yes` 未列入 t18 说明——本手册 §2.6 已列出；internal 1,000,000 fitting 上限等）。t19 §5 给出部署前必须验证项与逐项只读冒烟要求；**不得在部署/冒烟前宣称 t18 实机可用**。

**F. t20 本次文档修订的离线核对（未接触实时桥）**

- 对照源码复核：`RequestHandlers.cs` 仍 99 case；t18 参数 `includeRawComponents`、`inspect`（Industry.cs）、`probe`（FreightProbe.cs `DiagProbeRequested`：空、`1`、`true`、`yes`、`reason`、`rail`）；字段 `extractorDiagnostics/extractorRaw/staffCoverage/configuredCapacity/runtimeLoad/hearses/railProbe/railProbeNativePathfind/runtimeStopFlags` 在源码中存在；`t18-followup-build.log` 的 0/0、1,018,368 B 与 850,944 B 未动记录；`diagnostics-df1-reverification-2026-12-21.md` 的 t16 结论。
- 文档：PLAYBOOK/README/ROADMAP/helpers README 更新；文档中的 helper 命令用真实 argparse parser 校验；四份文档链接/仓库路径与表格/围栏校验（结果见交付报告）。t20 **没有**向实时桥发送请求，也没有部署/重启任何东西；实时事实全部来自上面的外部部署记录（仓库外）、t17 文档与 verifier 报告（t13/t16/t19）。t19 的 V1-F1/F2/F3 三条 Low 已写入 §2.6、§7.1、§7.3 与本节 E（其修复见 G）。

**G. t21 修复 t19 三条 Low 与 t22 独立复核（2026-12-22 02:02–02:13）**

- **t21（platform-engineer，仅源码；未部署、未重启、零实时请求、未改 helper/tests/路由表/既有路由语义；只改 `RequestHandlers.Diagnostics.FreightProbe.cs`、`.Freight.cs`、`.Services.cs`）**：
  - **V1-F1**：删除 `inArcs` 构造/参数；反向可达改为从目标节点集 `tn` 沿 `outArcs` 做 BFS，若能到达源节点集 `sn`（等价于 target→source 有向路径）→ `reachable:false` + `reasonCodes:["one_way_against_route","native_unknown"]`；不再误报 `switch_no_turn_or_direction_conflict`。未知方向回退顺序不变（反向不可达时才 `null + direction_unknown_edges_on_path`）；真正两向都不通的 sink 结构仍是 `switch_no_turn_or_direction_conflict`；`confidence:"graph-heuristic-not-native-pathfinder"`/`nativePathfind:false`/`applied:false` 不变；仅前向有向路径存在才 `reachable:true` 的语义不变。
  - **V1-F2**：`existingCargoTrainLinesInService` 不再硬编码 0——`Freight.cs` 仅当 `/transit/lines` 响应带可解析 `lines` 数组时，用已解析的 `cargoRouteCounts["train"]`（`isCargo==true && type=="train"`，同时输出于 `existingCargoRoutes.counts.train`）得到 `int?`，否则 `null`；`railProbe` 输出 `existingCargoTrainLinesInService`（真实值或 null）、`existingCargoTrainLinesSource`、`existingCargoTrainLinesUnavailableReason`；`nativePathInfo.reason` 随真实计数动态说明（0 / 有 N 条但本 probe 不读其原生路径 / 计数不可得）。真实值仍需部署后与 `/transit/lines` 对账。
  - **V1-F3**：`Services.cs` 聚合循环改为凡 `!(Employees.HasValue && MaxWorkers.HasValue)` 即列入 `staffExcluded`，并区分三种 reason：`missing_Employee_buffer`（有 MaxWorkers、缺 Employee buffer：进 maxWorkers 分母、不贡献 workers、不按 0 填充）/ `missing_WorkProvider_m_MaxWorkers`（有 Employee buffer、缺 maxWorkers：员工计入 workers，不在 staffed 子集）/ `missing_Employee_buffer_and_WorkProvider_m_MaxWorkers`（两者皆缺）。条目含 `entity/prefab/kind, hasEmployeeBuffer, employees, hasMaxWorkers, maxWorkers, reason`。`staffCoverage` 增 `excludedStaffSubset`（兼容别名 `excludedNoWorkplace` 同内容）、`excludedNoWorkplaceNote`、`buildingsWithEmployeesOnly`、`buildingsWithMaxWorkersOnly`、`buildingsWithoutAnyStaffData`；聚合公式不变（t17 deathcare fixture 仍 676/676=100%，40 匹配、2 ruins 排除；边界例 maxOnly 10 + full 5/5 → workers 5、maxWorkers 15、staffedPercent 33.33、staffMatched 1、staffSubsetComplete false）。
  - **构建与产物**：`dotnet build … -c Release -p:SkipDeploy=true --nologo --no-incremental` → **0 警告 / 0 错误**；仓库 `bin\Release\CS2MCP.dll` **1,026,048 B**（mtime 2026-12-22 02:05:57，SHA-256 `0FE44C2BB870BAA16E5227DB16EC9AE9ADFC0494C0935DEF4C987912615A321D`；t18 初次构建 1,018,368 B / `e9d3731d…799c3` 已被取代）；运行中已部署的 t11 DLL 保持 850,944 B / 00:08:41 / `c8566620…1162`，未覆盖、未重启；**新产物未部署、t21 修复未实机验证**。
  - **自检证据**：[`../evidence/t21_regression_check.py`](../evidence/t21_regression_check.py) → [`../evidence/t21-regression-check-output.txt`](../evidence/t21-regression-check-output.txt)，**45 checks / 45 passed / 0 failed，exit 0；observations 1**（穷举 4 节点链 576 组方向配置：`true` 512、`one_way_against_route` 32、`direction_unknown_edges_on_path` 32、`line_break_gap` 0、`switch_no_turn_or_direction_conflict` 0；D1–D5：0 条→0、1 条→1、3 条→3、无 lines 数组→null+原因、缺 train 键→null+原因；C1–C5：deathcare 42 栋 676/676/100、maxOnly 边界、纯 Employee 楼、三类混合、全无数据）。该自检是**独立 Python 规则模型 + 源码形状断言，不是 C#/Unity 运行时测试**。构建与哈希/部署对比（本地归档 `evidence/t18-followup-build.log`，未随仓库分发）追加在末尾 t21 小节。
- **t22（verifier 对 t21 的针对性复核，2026-12-22 02:08–02:13；纯离线，未向实时桥发请求）**：报告 [`../evidence/v1-followup-t21-reverification-2026-12-22.md`](../evidence/v1-followup-t21-reverification-2026-12-22.md)；独立模型脚本 [`../evidence/verify_t18_model_t22.py`](../evidence/verify_t18_model_t22.py) 与输出 [`../evidence/t22_model_output.txt`](../evidence/t22_model_output.txt)。**结论：V1-F1、V1-F2、V1-F3 均已修复并经独立验证关闭；无 blocker、无 medium、无新 Low。** 独立 `SkipDeploy=true` Release 重建 exit 0、0 警告/0 错误，产物 1,026,048 B、SHA-256 `0fe44c2b…a321d` 与 t21 交付字节一致（重建后 mtime 02:09:24、哈希不变）；运行中 `Mods\CS2MCP\CS2MCP.dll` 仍 t11 850,944 B / 00:08:41 / `c8566620…1162`，Cities2 仍 PID 7460 / 启动 00:52:59，未部署、未重启。独立模型 **33/33 通过、0 failed、0 observations**（V1-F3 5 项、extractor 回归 11 项、rail 有向可达 10 项、existingCargoTrainLines 7 项；rail 穷举 1,368 例中 `one_way_against_route` 命中 262、不变量违约 0——t19 旧模型同一规则下命中 0）；交叉复跑 t21 自检 45/45（1 observation）。静态复核确认 `inArcs` 已移除、无字面量 0 硬编码、`excludedStaffSubset/excludedNoWorkplace` 与三种 reason 正确；`Industry.cs`、路由表（99 case）、t11 其它处理器、默认响应、helper/tests 未改；只读围栏未变。**修复仍只在源码/仓库构建/离线规则模型中，从未在 Unity 运行时执行；未部署、未实机验证；部署需用户另行批准**（t22 报告 §6：务必确认 DLL 为 1,026,048 B / `0fe44c2b…a321d`，不要用 t18 的 1,018,368 B 旧产物；部署后按 §7.1 冒烟重点对账 V1-F1/F2/F3）。两点 Info（非缺陷）：`Freight.cs` 的 `cargoRouteCounts` 总带 `train` 键，故“缺 train 键 → null”仅是防御分支；`/transit/lines?limit=200` 超过 200 条线时同源截断，对账请用同一 limit。
