# 对标升级研究：CS2MCP 桥 + Python 助手层 vs Cities II Agent Bridge / cs2-agent-helpers

> 任务：t1（只读研究，不改业务代码、不动游戏）。日期：2026-12-21。
> 交付物：本文件。任何实现代码都应新建在 `cs2-comayor/helpers/`，不要把上游脚本直接拷进来。

## 0. 研究范围与证据口径

| 对象 | 版本 / 位置 | 本研究读到的证据 |
|---|---|---|
| 我们：cs2-comayor | `<repo>`，git `HEAD=688e49d`；工作区另有 4 个未提交改动的桥文件（`BridgeToolSystem.cs`、`BridgeRoadToolSystem.cs`、`BridgeAreaToolSystem.cs`、`BridgeAreaToolSystem.Placement.cs`），本研究未触碰 | `README.md`、`ROADMAP.md`、`docs/*.md`、`evidence/README.md`、`evidence/before/*.json`、`tools/*`、`bridge/CS2MCP.Bridge/*.cs` |
| 上游助手参考副本 | `<external-evidence>\shots\_agent-helpers\`：`README.md`、`BRIDGE-README.md`、`PLAYBOOK.md`、`grow.py`、`autopilot.py`、`mapscan.py`、`runsteps.py`、`zoneall.py` | 用 `git hash-object` 算出的 blob SHA 与 GitHub `Zedas030/cs2-agent-helpers` `main@c741eaee55a2c8a97a617e7fe3ce4fbe2588a93b` 逐一一致（见 §2） |
| 上游助手仓库 | `Zedas030/cs2-agent-helpers`（公开，MIT） | GitHub API 元数据、根目录树、`docs/PLAYBOOK.md`、`LICENSE`、`examples/steps.example.json`、`b.py`、`district.py`（经 raw 抓取） |
| 上游桥仓库 | `FTPAiYT/cities2-agent-bridge-ndc`（公开，**无 license**） | GitHub API 元数据、`releases/latest`、`README.md`（= 参考副本 `BRIDGE-README.md`）、`COMMANDS.md`（经 jsDelivr 抓取，SHA `06c6741d…`）、`docs/PLAYBOOK.md` 引用 |

口径说明：

- “**已实测**”只用于仓库内文档明确写了实机验证的接口（`docs/interface-test-2026-12-21.md`、`README.md` 状态表）；其余为“**源码核实**”（读 `RequestHandlers*.cs` 路由与处理器得到），实现前应按 §5.8 做只读/干跑冒烟。
- 我们桥的路由总数：`RequestHandlers.cs:50-247` 的 `switch` 共 **93** 条，另加 `HttpBridgeServer.cs:130` 的 `/ping`，共 **94** 条。不要把 404 默认消息里列举的那一小串（`RequestHandlers.cs:241-245`，明显滞后）当接口清单。
- 上游 Agent Bridge 自述“52 条核心命令”，`COMMANDS.md` 另列大量 Added commands（诊断、批量、模拟步进、邻域规划、找址、预览、撤销批次、district atlas 等）；做能力矩阵时不能只看 52 这个数字。
- 本文不安装、不运行任何上游二进制，也不复制其代码。所有“照抄风险”判断基于上述公开元数据与文本。

---

## 1. 能力矩阵

### 1.1 桥：我们的 CS2MCP fork vs Cities II Agent Bridge 0.5.0-community

| 维度 | 我们（`cs2-comayor/bridge`，`Mod.Version="0.9.0"`） | Cities II Agent Bridge 0.5.0-community | 对我们的含义 |
|---|---|---|---|
| 形态 / 传输 | 游戏内 C# DLL：`HttpBridgeServer` 是 `TcpListener(IPAddress.Loopback, 8642)`（可用 `CS2MCP_PORT` 改端口），HTTP/1.1，`Connection: close`，请求排到 UIUpdate 主线程（`BridgeSystem.cs:57-145`、`HttpBridgeServer.cs:41-149`）。`/ping` 在监听线程直接应答，加载中也能回 | 游戏内 DLL + PowerShell 客户端（`bridge-local.ps1` / `advance-local.ps1`），通过 `%LOCALAPPDATA%\CitiesIIAgentBridge` 与 `%USERPROFILE%\CitiesIIAgentBridge` 文件邮箱；**不开网络端口**；客户端只在安装包里 | 我们更易脚本化（任何语言、任何工具可调）；代价是必须守好自己的回环鉴权与超时模型 |
| 鉴权 / 安全 | Host 必须 `127.0.0.1:<port>` 或 `localhost:<port>`；带 `Origin` 头直接 403（防 DNS rebinding / 浏览器跨站）；`CS2MCP_TOKEN` 环境变量设置后须带 `X-CS2MCP-Token`（`/ping` 除外）；变更路由强制 POST（`HttpBridgeServer.cs:114-195`） | 靠游戏内 “Allow local bridge controls” 开关；该开关**每次载入城市重置为关**；同 Windows 账号的其他进程可访问邮箱，官方 README 明说“不是给不可信 agent 的沙箱” | 我们已有更好的默认面；但默认不设 token，本机任何进程仍可调用，helper 不得把端口暴露到非回环 |
| 版本 / 兼容 | 仓库声明在 **1.7.0f1**（Windows/Steam）与 CS2MCP 0.9.0 上验证；fork 扩展地形平整/建筑开关在 1.7.0f1 实测（`README.md:39-73`、`docs/interface-test-2026-12-21.md`） | 预览 0.5.0，针对 Steam **1.6.2f1**；安装器校验实际 `Game.dll` 指纹并拒绝不匹配；发布说明写明这个社区编译 DLL **没有在游戏里加载过**，共享开发逻辑通过的是开发期运行检查（`BRIDGE-README.md:23,50-56`、release body） | 版本差一个 minor（1.6.2 → 1.7.0），不能把对方 DLL/脚本当插件直接装；我们的扩展依赖游戏内部符号，每个补丁都要回归 |
| 写操作管线 | 走游戏原生工具管线：`BridgeToolSystem` 三阶段 CreateDefinitions→Apply→Finish（`BridgeToolSystem.cs:19-36,264-351`）；道路/区域/公交各有工具系统；`/build/grid` 是**服务端网格构建任务**（`RequestHandlers.Grid.cs:20-27`） | 同样强调原生预览/应用/校验；有显式 operation id（`queued/validating/applying/complete/failed/interrupted`）、`batch_execute`（1–64 步、reserve、600 s 总时限）、`plan_neighborhood/execute_neighborhood`、`simulate_step`（帧预算+墙钟+现金底线+条件停止） | 对方强在“操作生命周期 + 批量/规划的契约”；我们强在 HTTP 直连与服务端网格/交通/地形扩展，但**缺统一操作 id、成本上限/报价、条件停止** |
| 写操作返回模型 | 建路/放置/区划/拆除/改名等：HTTP 请求**同步阻塞**到工具帧完成（监听层等主线程最多 10 s，`HttpBridgeServer.cs:22,145-148`；超时返回 503，但操作可能已入队并稍后生效）。`/build/grid` 与 `/build/terrain/flatten` 是长任务：前者立即回 `jobId` 再轮询；后者用同一 HTTP 连接悬挂到完成 | 所有写命令返回 operation id，统一 `get_operation` 轮询；批量有 `get_batch`/`cancel_batch` | helper **不要假设我们存在 `/get_operation`**（不存在，见 §4.2）；503/断连必须按“结果未知”处理，禁止盲目重放 |
| 成本 / 预览 | 无 `maxCost` 概念（`grep maxCost` 在桥源码 0 命中）；部分端点支持 `dryRun=true`：`/build/road/connect`、`/build/net/replace`、`/build/place/roadside`、`/build/place/shoreline`、`/build/specialized-area`、`/build/grid`（`/build/road`、`/build/place`、`/build/road/replace` 没有）；`/prefabs/info` 给 `constructionCost` | 每个建造命令带 `maxCost`；`place_building` 支持最多 16 个候选重试；`preview_building` 原生预览返回成本；预算上限与 reserve 内置于 batch/plan；`spendUpperBound` 只是上限不是精确报价 | 现金底线、分段、失败不重放必须由 helper 用 `/city/overview.money` 自己兜；单步超支只能靠“扣后复核 + 预留”缓解 |
| 读：城市/财政 | `/city/overview`、`/city/demand`、`/city/labor`、`/city/services`、`/city/budget`、`/city/taxes`、`/city/policies`、`/city/service-budgets`、`/city/loan`、`/city/fees`、`/city/statistics`、`/city/production`、`/city/resources` | `get_city_state`、`get_city_management`、`get_city_diagnostics`（幸福度因子/需求因子/劳动力/服务容量与占用/持续短缺）、`get_services`（含 partial `complete/errors`）、`inspect_entity`、`get_selected` | **我们没有聚合诊断与幸福度因子**；grow 的“按幸福度因子补服务”不能原样照搬，必须用 notifications/service 容量替代或补桥端点 |
| 读：建筑/设施 | `/city/buildings`（按 prefab 名子串、`limit` 1–500、**无 offset**）、`/city/buildings/near`（半径 1–1000、limit 1–300、带 `kind` 与 `lotMeters/facingDegrees`）、`/entity/inspect`、`/prefabs`（类别 building/road/net/tree，limit≤200，无 offset）、`/prefabs/info`、`/city/notifications`（带 target） | `get_buildings`（分页 offset/nextOffset，limit 默认 512/最大 4096，可按 filter/problemsOnly/空间过滤）、`diagnose_connections`、`get_water_facilities`、`get_build_prefabs`（kind 含 zone/service、分页、`bridgePlacementSupported`）、`get_prefab_details`、`find_building_sites`、`get_city_map`、`get_district_atlas` | 我们的大城市枚举会截断（500/200 上限、无翻页）；没有 `find_building_sites`/`get_water_facilities`/连接诊断。P1 需补读端点或做客户端候选搜索 |
| 读：路网/交通 | `/city/roads`（limit≤500，按中点半径过滤）、`/city/road-graph`（必须 x/z，半径≤2000，limit≤3000，`nets=all` 可含管网/轨道；返回 edge + junction + flowPercent/volume）、`/city/traffic`、`/city/vehicles`（队列头部/死锁） | `get_network`（半径≤1000）、`get_network_edges`（半径≤2000，曲线/端点/原始流量计数）、`trace_network`（物理连通路径，不证明可通行） | 各有千秋：我们路图+车辆队列/死锁更强；对方有任意两点物理连通追踪。`mapscan` 用 `/city/road-graph` 采样即可 |
| 读：区划/地块 | `/zones`（name/areaType/office/locked）、`/city/zoning`（聚合）、`/city/zoning/cells`（**全量** `[x,z,zone,occupied]`，zone=-1 未划分；无分页/无 bbox/无 Blocked 标记）、`/city/tiles`（仅汇总）、`/city/tiles/list`（entity、bounds、owned、features；limit≤1000、可按 owned 过滤）、`/city/tiles/buy` | `get_zone_cells`（x/z/radius≤500、offset/limit 稳定分页、total/truncated/nextOffset、blockIndex、flags 含 Blocked/Occupied）、`get_tiles`（含多边形与剩余购买许可）、`purchase_tiles`（index/version 列表 + maxCost） | 我们的 cells 足够做免费格分区，但结构不同：没有 blockIndex、分块需按 8 m 坐标自己聚；`/city/zoning/cells` 无过滤，需缓存 |
| 读：地形/地图 | `/city/terrain?resolution=16..256`（全图 ±7168 m 栅格，`heights`+`waterDepths`，行主序）、`/city/gridmap?layer=landValue\|groundPollution\|airPollution\|noisePollution\|groundWater\|groundWaterPollution`、`/city/mapdata`、`/infoviews`、`/screenshot?width=&clean=&view=`、`/camera`、`/camera/set` | `sample_terrain`（最多 1024 点：高度/法线/水深/流速/水污染/地面空气噪声污染/地下水/自然资源；0.5.0 加 district census/map export、atlas） | **我们没有流速/流向读取**，水深只有栅格；自动化“泵站上游、排污口下游且 ≥1 km”缺数据支撑。污染/地下水有单独栅格层可查 |
| 写：建造/区划/拆除/升级 | `/build/place`（精确点，按 prefab 名）、`/build/place/roadside`、`/build/place/shoreline`（dryRun 给 `computed.roadAccess`）、`/build/road`（直线/可选控制点；8–1500 m）、`/build/road/connect`（端点吸附路口/线段，可 dryRun）、`/build/road/replace`、`/build/net/replace`、`/build/upgrade`、`/build/demolish`、`/build/junction`、`/build/zone`（`zone=` 名称，`overwrite` **默认 true**）、`/build/district`(+reshape/rename/delete)、`/build/area` 专用区、`/build/grid`(+status/cancel)、`/build/toggle`(+state)、`/build/terrain/flatten`、`/districts/detail` | `build_road`/`build_network`/`upgrade_network`（prefabIndex/Version、maxCost、elevation、control）、`zone_rectangle`（不覆盖已有区划）/`clear_zoning`、`place_building`（候选重试/预览/允许拆除）、`relocate_building`、`demolish`、`purchase_tiles`、`create_district`/`edit_district`/`set_service_districts` | 我们的写面很宽（网格、地形、开关、交通、管网替换都是上游没有的）；但参数是**prefab 名字**不是数字 ID，且区划覆盖语义相反，移植时必须重写 |
| 写：交通/运营 | 公交/轨道/地铁/火车线路创建删除、站点放置、线路政策/车辆模型、线路路由、交通站点/线路列表；税率/资源税、政策、服务预算、费用、贷款、存档/读档/新游戏/地图/主题、弹窗关闭/自动关闭、游戏时间 `/sim/run`、`/sim/control` | 无我们这么宽的公交/运营写面（其强项是 district/批量/规划/模拟步进） | 这部分是差异化优势，保留并补文档；helper 第一版不碰 |
| 模拟推进 | `/sim/control?speed=0..8&paused=`；`/sim/run?hours=0.1..96&speed=0.5..8&dismissPopups=true` 立即返回目标帧，桥在 `frameIndex>=targetFrame` 时自动暂停；`?cancel=true` 取消；`forcedPause` 可区分 popup / unfocused（`Popups.cs:56-84`、`Meta.cs:107-150`）；`/ui/popups/dismiss` | `set_simulation_speed`（0/1/2/4）、`advance.ps1` 有界推进、`simulate_step`（frames 1–262144、wallSeconds≤60、cashFloor、populationChange、stopOnConstructionComplete、stopOnDemandChange、stopOnNewShortage；带 get/cancel） | 我们有自动暂停但**没有条件停止**；helper 需用短 `/sim/run` 分块 + 轮询 `/state` 与 `/city/overview` 实现现金底线与人工可中断 |
| 风险/已知缺口 | 无 `/get_operation`；构造类请求可能 10 s 超时返回 503 而操作仍生效；无成本上限；`/build/zone` 默认可覆盖；地形平整无撤销、不清理物体；toggle 仅限带 Policy+Efficiency 的市政建筑/服务升级；地形/开关之外的新增 fork 路由多为源码核实而非本文档化的实测；csproj `Version` 是 0.4.0 而 `Mod.Version` 是 0.9.0（元数据漂移）；`docs/bridge-api-notes.md:1-4` 仍写“未实现未测试”与 README/实测记录矛盾 | license 缺失；1.6.2f1 指纹；社区 DLL 未实测；district 命名创建/编辑可能已生效却报 ECB naming error（不可盲目重试）；`get_services` 成功也可能 partial；对外部二进制和游戏补丁极敏感 | 见 §4.4 缺口清单与 §6 风险登记 |

### 1.2 辅助层：我们 vs cs2-agent-helpers

我们现状（`cs2-comayor` 根目录）：`tools/camshot.mjs`（相机钉住截图）、`tools/cdp.mjs`（Gameface CDP）、`tools/launch_hidden.ps1`（隐藏桌面启动）、`docs/`、`evidence/`。**没有任何 Python 助手、没有队列/地图扫描/增长循环**（`ROADMAP.md:29-33` 只写了“给桥调用套个 CLI”的愿望）。所以第二张矩阵里“我们”列的是**待建目标**，不是既成事实。

| 维度 | cs2-agent-helpers（main@c741eaee，2026-11-10 最后推送） | 我们的待建 helpers/（本文件 §5 契约） |
|---|---|---|
| 规模与运行环境 | ~23 个 `.py`，Python 3.10+ 标准库 + PowerShell 7；`b.py` 每次调用 `pwsh -NoProfile -File <CS2_BRIDGE_DIR>\bridge-local.ps1 …`，失败时返回 `{"raw","err"}` 静默降级 | Python 3.10+ 标准库，无 pwsh 依赖，直接 HTTP 调 `127.0.0.1:8642`；结构化异常与退出码，任何不确定结果显式落盘 |
| 侦察 | `mapscan.py`：`get_tiles`→每 2000 m 调 `get_network_edges(radius 1500)` 去重→`mapgen.py` 出 ASCII（`.`/`#`/`+`/`H`/`~`）；`scanzones.py`、`refedges.py`、`sim.py`/`step.py` 读数 | `mapscan.py`（`/city/tiles/list`、`/city/terrain`、`/city/road-graph` 采样、`/city/zoning/cells`、overview/demand/services）→ `map.json` + 确定性 ASCII；`doctor.py` 预检 |
| 网格规划 | `district.py`：150 m 网格（+x、−z），E-W 整行、N-S 每 6 块（900 m）一段；`gen(x0,z0,nc,nr,skip_top,zt,road=16075,pipe=16141,pipes=False)`；默认贴边 3 m 的 2×2 块 zone 棋盘（79/82、82/77）；`filt.py` 去掉已有路 | `gridplan.py`：同向 150 m 网格、`road.connect` 步骤、`--max-segment 600` 预切；路名运行时校验；分区交给 `zoneall` 或后续扩展；另有服务端 `/build/grid` 快速路径（P1） |
| 队列/续跑 | `runsteps.py steps.json log [reserve]`：步骤是 `(cmd,args)` 元组；list 下标即游标（靠日志 `RESUME k`）；无状态 JSON；写 `autopilot.stop` 检查；钱每 15 步查一次；工具阻塞一次就 `ABORT tool blocked RESUME k`；长路失败按 150 m 拆 | `runsteps.py`（模块 `cs2_helpers.runsteps`）：带 `id/action/params` 的 JSON；`status.json`+`queue.pos` 原子写；每步前后查现金；`waiting_busy` 有界等待 `/build/tools/status`；长路失败拆段并记录父子；明确退出码；`outcome_uncertain` 禁止自动重放 |
| 分区 | `zoneall.py`：分块 `(int(x//147),int(z//147))`，字段按空闲格数排序，取整块或按 `blockIndex` 小矩形；`no_zone_cells` 大矩形拆四象限；连续 20 个失败即 ABORT；`ZMED`/`ZTYPES`/`zmincells` 环境变量；默认其实含 83 工业（`zoneall.py:52-55`，与 README 的“low/medium checkerboard”不完全一致） | `zoneall.py`（模块 `cs2_helpers.zoneall`）：从 `/city/zoning/cells` 取 `zone==-1 && occupied==0`；150 m bin；按连续空闲行段生成矩形；始终显式 `overwrite=false`；忙等有界、失败有熔断；逻辑类型名由 profile 映射 |
| 增长/健康 | `grow.py [rounds] [reserve] [light] [sleep]`：诊断→修水/服务→按需求分区（含失业 >10% 的 jobs mode）→买相邻地块→每 3 轮存档；**PLAYBOOK 明说未实战验证**；硬编码 prefab 数字，且与 PLAYBOOK 不一致（见 §3.7） | `grow.py` P1：诊断快照→容量/通知驱动的健康建议或动作→需求→zoneall→买地→存档；profile 名称映射；`--dry-run` 零 POST；首版不盲建水厂/服务（缺因子/候选端点） |
| 自动驾驶 | `autopilot.py [threshold] [reserve]`：单进程交替 grow 轮与 20 步 build chunk、PAUSE 150 s、每 8 轮存档、新地块自动插网格、可选 svcqueue；`queue.pos` 纯文本；AP_* 环境变量 | `autopilot.py` P1：单写者锁、同一 workdir 下 `queue.json`/`queue.pos`/`status.json`、grow 与 build chunk 交替、冷却、每 N 轮存档、新地块排队网格；与 runsteps 同一套步骤 schema |
| 文档/测试 | README、docs/PLAYBOOK.md、examples；**仓库根无 tests 目录**（GitHub 树与 API 均未见自动化测试） | `helpers/README.md`、`docs/PLAYBOOK-CS2MCP.md`（另立，不覆盖上游翻译）、`helpers/tests/` 使用 `unittest` + 假桥 HTTP 服务器，P0 必须离线可跑 |

---

## 2. 许可证、版本与来源事实（取证记录）

### 2.1 事实表

| 事实 | 证据 | 结论 |
|---|---|---|
| Agent Bridge 仓库没有开源许可证 | GitHub API `GET /repos/FTPAiYT/cities2-agent-bridge-ndc` 返回 `"license": null`；`BRIDGE-README.md` 没有任何许可授予；助手 README 第 14–15 行明说 “The bridge itself is not part of this repo. It comes from FTPAiYT, has no open source license and is therefore neither copied nor redistributed in modified form here.” | 默认著作权保留。**不得**复制/改写/再分发其 DLL、脚本、文档原文；我们可以读它来学习行为与设计思想，自己实现 |
| Agent Bridge 最新发布 | `releases/latest` → `tag_name: v0.5.0-community`，`target_commitish: 8c78da5e1ff4f160a032b4bdeb1d7f112af4ff64`，published `2026-09-27T01:49:03Z`；zip `CitiesIIAgentBridge-0.5.0-community.zip` 202,889 bytes，digest `sha256:78d661d87b10719dcfdf82c8f07ef7c22bad19f98b29b16ba8ae2d1cb762d161`；仓库 created `2026-09-06`、pushed `2026-09-27T01:49:03Z`、19 stars、11 forks、7 open issues | 截至研究日已约 3 个月无推送；社区预览性质；release body 自己写明 “this neutral DLL and a fresh-machine installation remain untested”，且 named district creation/edit 有“已应用后报命名通知错误”的已知问题 |
| Agent Bridge 目标版本 | `BRIDGE-README.md:23-24`：Windows、Steam build **1.6.2f1**，校验实际游戏程序集指纹；`:50-56`：共享 0.4.3 逻辑 2026-09-16 通过开发期运行检查，本社区 DLL 未在游戏加载；仅贡献者报告过在某更早源码构建上用于 Game Pass 1.6.2.0（外部证据，非本二进制验证）；`:56` 另一句列出当时仍存在的采样/支持缺口；`COMMANDS.md` 的 0.4.4/0.5.0 段落新增资源/地下水采样与 atlas | 对方版本线停在 1.6.2f1；我们 README/实测在 1.7.0f1。**不能把对方 DLL 装到我们的 1.7 游戏上，也不要指望拿它当测试预言机**；我们自己的桥才是运行时唯一依赖 |
| cs2-agent-helpers 许可证 | GitHub API `"license": {"key":"mit","spdx_id":"MIT"}`；`LICENSE` 原文：`MIT License / Copyright (c) 2026 Zedas030` + 标准 MIT 条款（允许使用、复制、修改、合并、发布、再许可、销售，须保留版权与许可声明；软件按原样提供） | **法律上**可在保留 `Copyright (c) 2026 Zedas030` 与 MIT 声明的前提下复用代码；我们仓库主许可证也是 MIT（`LICENSE`：MIT，Copyright (c) 2026 lugabe）。若最终任何文件抄了/实质改编了对方代码，必须在该文件头与 `helpers/THIRD_PARTY_NOTICES.md` 保留对方 MIT 声明；这是底线不是推荐 |
| 上游助手版本/成熟度 | API：created `2026-11-04T18:05:05Z`，pushed `2026-11-10T11:59:11Z`，0 stars、0 forks、0 open issues、size 48 KB、default `main`；commit `c741eaee55a2c8a97a617e7fe3ce4fbe2588a93b`；根树无 tests，文档只有 README 与 docs/PLAYBOOK.md（+assets） | 新鲜、单作者、无自动化测试、无 issue 历史可查；**抄代码等于继承它的全部缺陷**（硬编码 ID、CWD 全局文件、无 schema、未验证的 grow）。只学设计，重写实现 |
| 本地参考副本来源 | 参考副本 `git hash-object` 结果：`README.md 24e98b1a…`、`BRIDGE-README.md cb391c94…`、`PLAYBOOK.md 13e7fa9b…`、`grow.py 38aeec43…`、`autopilot.py 5917e806…`、`mapscan.py bc73baca…`、`runsteps.py 21feae45…`、`zoneall.py 92163a83…`，与上游同路径文件 blob SHA 一致；`PLAYBOOK.md` 在上游位于 `docs/PLAYBOOK.md`，本地副本平铺在 `_agent-helpers/` | 本地副本是上游 main 的快照；引用行号对应当前上游 main。上游后续若变动，实现前重新 fetch 核对 |
| 我们仓库许可 | `cs2-comayor/LICENSE` MIT（lugabe）；`bridge/LICENSE-CS2MCP` Apache-2.0（上游 CS2MCP `LancerComet/cities-skylines-2-mcp`，桥是 fork；README 第 55–58、91–99 行） | 助手层是我们自己的 MIT 新代码；桥 fork 继续 Apache-2.0 并保留 notices；不要把 Apache 代码改标 MIT，也不要把任何 FTPAiYT 内容放进两个许可证覆盖的目录。**2026-12-22 更新**：仓库原创代码/文档现已改用 MIT + NO CLAUDE License (MITNC-1.0)（见 `LICENSE`）；桥 fork 仍为 Apache-2.0（`bridge/LICENSE-CS2MCP`）；本表其余 MIT 字样是研究时点的历史记录 |

### 2.2 只能学设计、不能抄的东西

- **FTPAiYT/cities2-agent-bridge-ndc 的一切**：DLL、PowerShell 客户端、命令参考原文、release notes、atlas 导出代码、install/verify 脚本、`plan_neighborhood` 等实现。可学的是接口形状（operation id + 轮询、maxCost、候选重试、reserve、条件停止、batch/plan 分层）与踩坑记录（命名 district 不可盲目重试、service 列表要查 `complete/errors`、暂停时做一致性读取）。
- **cs2-agent-helpers 的脚本正文**：虽 MIT，但直接拷贝会带入 §3.7 的问题，且所有命令名/参数/返回结构都绑定 Agent Bridge（`get_network_edges`、`build_road {prefabIndex, start, end, maxCost}`、`get_operation`、`get_city_diagnostics`、`get_tiles {purchased,polygon}`、`zone_rectangle {prefabIndex, start, end}` 等），与我们的 HTTP 名称制接口**不兼容**。正确做法：按 §5 重写为我们的模块；若确实复用某段 MIT 代码，逐文件保留版权声明并在 `helpers/THIRD_PARTY_NOTICES.md` 登记来源 commit、文件、修改说明。
- **PLAYBOOK 原文**：是对方实战经验总结，属于 MIT 内容，可引用事实与数字（注明来源），但我们的玩法手册应独立写 `docs/PLAYBOOK-CS2MCP.md`，以我们的 prefab 名称、我们的桥规则、我们的实测为准；不要整篇翻译搬运。

### 2.3 版本与文档漂移（我们自己的坑，先记）

- 桥 README 说 “validated on 1.7.0f1 with CS2MCP 0.9.0”，`Mod.cs:10` 也是 `Version = "0.9.0"`，但 `CS2MCP.Bridge.csproj` 的 `<Version>` 仍是 `0.4.0`；`/ping` 回的是 `Mod.Version`，helper 判定兼容性以 `/ping.version` 为准，并记录到 `status.json.bridge.mod_version`。
- `docs/bridge-api-notes.md:1-4` 仍写地形/开关 “not implemented or tested yet”，而 `README.md:60-73` 与 `docs/interface-test-2026-12-21.md` 已有实测记录（toggle 观测到 `inactive` 翻转与通知消失；flatten 从 249.63 m 到 252.63 m）。实现者以代码+interface-test 为准，顺手更新该过期说明不在本任务范围。
- `RequestHandlers.cs:241-245` 的 404 文案只列了 20 来个旧端点；实现者不要据此判断能力。
- 上游：`PLAYBOOK.md` 的 prefab 列表与 `grow.py` 的 `P`/`Z` 字典不一致（§3.7）；`zoneall.py` 顶部注释与默认 `ztype()` 行为不完全一致（默认含 83 工业）；`README.md` 说 “52 single commands” 但 `COMMANDS.md` 已扩展很多命令。两边文档都只能当线索，不能当契约。

---

## 3. 最值得学的模式（做法、为何有效、如何落到我们、别照搬的点）

### 3.1 mapscan：一次抓图，ASCII 侦察

- 上游做法（`mapscan.py:8-27`）：`get_tiles` 存 `tiles.json`，取已购地块多边形求外接框并外扩 200 m；每 2000 m 调 `get_network_edges(x,z,radius 1500)` 合并去重写 `edges.json`；找出名字含 `Highway` 的边计数；把速度设 4；调用 `mapgen.py x0 x1 z0 z1` 输出 ASCII，再设速度 4。PLAYBOOK 图例：`.` 空地、`#` 建筑、`+` 道路、`H` 公路、`~` 水（`PLAYBOOK.md:27`）。开局先找立交入口、水道、平坦区域与水流方向（`:36-38`）。
- 为什么有效：agent 上下文里一张粗粒度字符图比几万个实体便宜；先看全局再定点，避免盲建（上游教训：Galesburg 水泵与排污口仅相距 250 m 导致健康惩罚，`PLAYBOOK.md:41,52`）。
- 落到我们：`mapscan` 用只读端点组合同样产 `map.json` + `ascii.txt`（§5.6.2）。把“水流方向”标成**当前不可判定**：`/city/terrain` 只有 `heights` 与 `waterDepths`（`Perception.cs:123-165`），没有流速向量；可以用海拔趋势给“上游候选”提示，但不得据此自动建水厂。
- 别照搬：上游在只读侦察里也调用 `set_simulation_speed` 改游戏状态；我们的 mapscan 必须**零写操作**。上游 `mapgen.py` 不在参考副本中，我们的栅格算法自行定义（§5.6.2）。

### 3.2 district：150 m 网格 = 可重放的步骤列表

- 上游做法：
  - `district.py`（raw 抓取）：`X=[x0+150*i]`、`Z=[z0-150*j]`，即 +x 向东、−z 向南；每条 E-W 线整行一条 `build_road`（`maxCost 40000`），每条 N-S 线按 6 块（900 m）一串短段；默认 `road=16075`、`pipe=16141` 但 `pipes=False` 不铺管（PLAYBOOK：“No water pipes via script. Roads bring power and water with them.”）；默认再按 2×2 块一组发 `zone_rectangle`（`zt=[[79,82],[82,77]]`，内缩 3 m）。`filt.py` 过滤已有路避免重复。
  - `autopilot.py:38-51` 的另一套：全局对齐网格 `x = -2160 + 150k, z = -904 + 150k`，每 450 m 一条 XL（15911），中间 +225 m 一条 Medium（15905）矩形块；仅对“还没有路的新地块”追加，按到城市中心距离排序并插到队列最前（`autopilot.py:77-90`）。
- 为什么有效：规划期一次生成、执行期零决策；每步短（≤900 m）降低被校验拒绝/超时概率；`filt`+地形检查避免重复与拆改；步骤可续跑（`runsteps.RESUME k`）。
- 落到我们：
  - 我们的 `/build/road` 是直线（可选控制点），单段硬限 8–1500 m（`RequestHandlers.Build.cs:341-349`），`/build/road/connect` 还会吸附并把长度校到 4–1500 m（`RequestHandlers.Roads.cs:69-77`）。因此 `gridplan` 预先把每段切到 `--max-segment`（默认 600 m，远低于 1500 上限，也为端点吸附留余量）。
  - 我们用 **prefab 名字**（如运行时从 `/prefabs?category=road&query=` 解析出的 “Medium Road”），绝不写 15911/15905/16075 这类数字；`/build/road/connect?prefab=…&x1=&z1=&x2=&z2=&snap=8` 是我们对应 `build_road` 的吸附建路。
  - 区划不在 `gridplan` 里顺手画棋盘：我们的 zone 工具 `overwrite` 默认 true（`Zoning.cs:195-207`），盲画矩形会覆盖已有区划。交给 `zoneall` 只对未划分空闲格发 `overwrite=false` 的矩形。
  - 服务端还有 `/build/grid`：一次 POST 给 x0/z0/x1/z1 + dx/dz 或 xs/zs + major/medium/minor 名称，桥在游戏内自己逐段建、可 `skipExisting`、`water=bridge|skip`、`exclude=x,z,r;…`、可选 `zone` JSON、`dryRun=true` 预览；返回 `jobId`，用 `/build/grid/status?id=` 轮询（终态 done/cancelled/failed），`/build/grid/cancel?id=` 取消（`Grid.cs:64-330,508-599`、`BridgeGridBuilderSystem.cs:42`）。这是上游没有的；P1 用 `grid.build` 步骤暴露，P0 先离线 `gridplan` 步骤表。
- 别照搬：硬编码 prefab 数字、固定 `maxCost`（我们端点无此参数）、在 zone 步骤里带 `start/end`（我们的 `zone.rect` 用 `x1,z1,x2,z2`）、把管网默认铺上（我们的规则仍是先只建路，管网/公用由游戏道路附带或显式工具处理）。

### 3.3 runsteps：队列 + 断点续跑 + 阻塞等待 + 长路拆段 + 现金底线 + 日志状态

逐条拆解上游（`runsteps.py`）：

1. **操作等待** `run()`：`call(cmd,args,20)` → `wait(r)` 里取 `result.id`，每 0.6 s 调 `get_operation`，直到 status 不在 `queued/validating/applying`；每次设速 4（`:4-14`）。**我们不存在该模型**：建造类 POST 直接阻塞返回最终结果；`/build/grid` 用 `jobId` 轮询；`/sim/run` 立即返回、轮询 `/state`。helper 的 `bridge.py` 要按动作类型分派等待策略，而不是统一 `wait_op`。
2. **已有路检测** `covered(s,e)`：每 150 m 取段中点，调 `get_network_edges(radius 20)`，只要半径内存在任何名字含 `Road` 的边就算覆盖（`:18-25`）；`run_line` 开建前若整段被覆盖返回 `exists`（`:27-28`）。映射到我们：`/city/road-graph?x=&z=&radius=&limit=` 返回线段起止点，可算“点到线段距离 ≤ 容差（默认 12 m）”；或 `/city/roads`。实现为 `helpers` 内纯函数，便于单测。
3. **长路失败拆段**：`build_road` 失败且长度 n>1 时，把直线等分 n=max(1,round(L/150)) 段，每段带 `maxCost=30000` 重发；期间任何错误含 `current_tool/construction_busy/finish_construction` 立即返回；最后返回 `{"status":"split","error":"ok/n segments"}`（`:31-42`）。对我们：没有 `maxCost`；拆段触发条件是我们的失败形态——HTTP 409 且 error 含 `operation blocked by game validation`（或 400 的长度错误且原始规划长度 >150 m）。子段用直线等分 ≤150 m；任何子段遇忙/不确定立即停并上报；全部子段 complete 才算父步 `complete(detail=split:N)`，否则父步 `split` 记 `ok/n` 并按失败计数。
4. **按地块熔断**：`badtile[(round((sx+ex)/2/623.4), …)]`，同一 623 m 网格失败/全拆失败累计 ≥3 次就 `skipped tile blocked` 并继续（`:45-55`）。注意 `round` 的负坐标分桶边界在 Python 与常识略有出入；我们约定用 `math.floor((cx)/625)` 稳定分桶，阈值 `--max-fails-per-tile 3` 可配。
5. **工具阻塞**：`toolerr` 检查错误字符串是否含 `current_tool/construction_busy/finish_construction`，只要当前步出现一次就 `ABORT tool blocked RESUME k` 退出循环（`:56-58`）。上游注释明确：工具开启时反复重试曾导致永久 `construction_busy` 挂死；README 说等待而不是硬杀（`:38-40`），但 `runsteps` 自身只做一次立即中止，靠上层重跑。**我们**：遇 `409` 且 error 含 `another … operation is in progress, retry shortly`（`Build.cs:318`、`Roads.cs:120`、`Zoning.cs:216`）→ 状态 `waiting_busy`，查询 `/build/tools/status`（`ToolStatus.cs:12-23`，各工具 `stage` 与 `watchdogReactivations`），等全部 `Idle` 再重发**同一请求一次**；超时（默认 120 s）→ 状态 `blocked(kind=tool_busy)` 退出码 4，**不修改游标**，可安全续跑。
6. **现金底线**：每 15 步（`k%15==14`）查 `get_city_state.money`，低于 reserve（默认 300000）即 `ABORT money`（`:59-60`）；结束打印 DONE 和余额（`:62`）。**我们**：每步之前查 `/city/overview.money`（读便宜、最稳），任何花费步骤后立即复核；低于 `--reserve` → `paused_for_reserve` 退出码 5；购买地块后若 `moneyAfter < reserve` 立即在下一次检查暂停。因为桥没有 `maxCost`，这是唯一防线，不能省。
7. **日志与停止**：每步一行 `k cmd prefabIndex start end status error previewCost` 写入日志并 flush；主循环开头检查 `autopilot.stop` 文件，存在就 `ABORT stop RESUME k`（`:50-51`）。**我们**：`events.jsonl`（结构化）+ `status.json`（原子替换，含游标与最近结果）；`<workdir>/STOP` 在步间检查，在途请求一定等完并记录结果再退出；SIGINT/SIGTERM 同样转成优雅取消。
8. **断点续跑**：上游靠人工读日志里的 `RESUME k` 再改脚本/从 k 开始。**我们**：`queue.pos` + `status.json.cursor` 自动续跑；结果不确定（超时/503/断连）时 `blocked.kind=outcome_uncertain`，默认拒绝自动重放该步，必须人工核对后 `--from N` 显式继续。

上游遗留缺陷（我们要修掉）：步骤无 id/schema、全靠位置；错误靠字符串 `in`，且 `wait()` 在 bridge 返回无 `result` 时抛 `KeyError`；`call` 没显式处理异常结构；日志文件占位与状态无原子写；只按 15 步而不是按步检查钱；`ABORT` 后必须靠人改命令续跑。

### 3.4 grow：诊断 → 补瓶颈 → 按需求划区 → 买地 → 存档循环

上游一轮（`grow.py:149-163`）：

1. `get_city_diagnostics`；取 `city.money/population/averageHappiness`、`demand`、`populationDetails.unemploymentRateNative`；写一行日志（`:150-155`）。
2. **水**（`:86-94`）：`utilitiesRaw.water` 若 `capacity<=0` 或 `production < 0.8*capacity` 直接返回（即仅在产能利用率已≥80% 时动作）；拉 `get_water_facilities`，在 `waterProducer.pollution==0` 的 `WaterPumping` 设施原位置附近 `radius 400` 用 `find_building_sites` 找址、`place_building(pump, maxCost 300000)`；对所有 `pollution>0.01` 的泵打 WARNING。踩坑教训：Playbook 规则“Expand water at 80%，Only surface pumps in clean water；泵与排污口 ≥1 km，泵在上游、排口在下游”（`PLAYBOOK.md:41,52`）。
3. **服务/健康**（`:71-84`）：从 `happinessFactors` 的 `effect` 阈值决定要补什么： `Mail < -0.5 → post`；`Healthcare < 1 → clinic`；`Education < 1 → elem, high`；`Entertainment < 0 或 Leisure < 0 → park`；`Crime < -0.3 → police`。对 `wants*3` 与最近 8 个 800 m 网格住宅聚类 `zip`，每个花 `RESERVE+1,200,000` 以上就停；用 `get_build_prefabs(kind=building, limit=20000)` 查锁定，锁了就跳过；否则在聚类中心 400 m 内找候选、`place_building(maxCost 1,000,000)` 取首个候选。教训：Galesburg 缺邮递是最大幸福惩罚（−9）；学校按约每 15,000 居民一所；办公/高密度岗位要早配（26% 失业=52k 高学历 vs 6.1k 岗位，`README.md:85-89`、`PLAYBOOK.md:48-53`）。
4. **按需求划区**（`:96-130`）：失业率 `>10` → jobs 模式：产业需求 >30 加工业，办公 >30 加办公（外加 92 值），商业 >30 加商业高低密，住宅仅在有需求时补少量；否则常规：按住宅高/中/低、办公、商业、工业需求 >30 依次加；若 `zone.types` 文件存在则由用户覆盖；拉 `get_build_prefabs(kind=zone)` 过滤只保留未锁定；把类型列表通过环境变量 `ZTYPES` 传给 `zoneall.py 1`。
5. **买地**（`:132-147`）：`get_tiles`，取 `availablePurchases`；把未购地块按与已购地块的边/角相邻（矩形投影接触且重叠长度 >10 m）筛出，按到固定中心 `(-1600, 600)` 的距离排序，最多 `min(n,8)`；依次尝试 `purchase_tiles(tiles=[{index,version}], maxCost=money-RESERVE)`，批量大小从 len 递减到 1，直到成功或错误不再是 `InsufficientFunds`。
6. **存档**：`rnd % 3 == 2` 时 `save_checkpoint(label=grow-r{n})` 后 `sleep 8`（`:160-161`）。每轮末尾 `sleep 60`（`:162`）。

我们如何落：见 §5.6.6 与 §5.7。核心保留：需求/失业驱动、按瓶颈补服务、留储备、买相邻地、周期存档。必须替换：因子来源（我们没有 `happinessFactors`）、设施列表与找址、名称解析、固定中心、硬编码 ID。

### 3.5 autopilot：队列交替，避免两个进程同时发命令

上游 `autopilot.py` 关键（`:1-6,16-23,66-125`）：

- 单进程，grow 轮与 build chunk 交替；`AP_CHUNK=20` 步一块，`AP_PAUSE=150` 秒在轮间完全不发桥命令（让模拟推进），`AP_GROWEVERY` 控制每几轮 grow 一次，`AP_PRIO_ZMAX` 可让南侧步骤优先。
- 每 8 轮 `save_checkpoint` 再等 8 s。
- 每 3 轮（`rnd%3==1`）检查 `tiles_done.json`：未做过的已购地块用 `grid_for()` 生成整幅内缩网格（XL 每 450 m + 中间 Medium），把新步骤按到中心距离排序插到 `queue.pos` 之后的剩余队列里。`initial_done()` 用“地块 460 m 半径内至少 4 条道路中点落在框内”判断旧地块已有路网。
- 现金 > `BUILD`（默认 400000）才取 chunk：写 `chunk.json` → 子进程 `runsteps.py chunk.json chunk.log [AP_ROADFLOOR]`；读日志数已完成行数，若有 `ABORT … RESUME` 行则用最后一个 token 作为完成数推进 `pos`；把非 `complete/exists/skipped` 的行打到日志。遇 `tool` 类 ABORT 则 2 分钟不发命令。**它的续跑计数有脆弱性**：依赖日志格式，`status=split` 或异常行会算错游标。
- 可选 `svcqueue.json`：每轮在钱够时用 `svc2.py` 放一座服务建筑，成功后弹出队列（`:114-120`）。

我们怎么落：`autopilot` 仍是单进程；但子 runner 返回结构化结果而不是解析日志；`queue.pos` 只由 autopilot 推进；新地块网格用 `gridplan` 产出同样 schema 的步骤；冷却与存档间隔都做成 CLI 参数（§5.6.8）。MANUAL 提示：上游的 `PAUSE` 假设游戏自己在跑；我们不主动设速除非 `--speed` 显式给出。

### 3.6 PLAYBOOK 硬规则 → 我们的规则

| 上游规则/教训（`PLAYBOOK.md`） | 出处 | 我们的适配 |
|---|---|---|
| 游戏保持运行（speed 4），桥每条命令会自动暂停，所以命令后要 `set_simulation_speed 4`；不主动暂停；不转镜头 | :9-10 | 我们的桥**不会自动暂停**；`/sim/control` 才改速度。只有用户显式启动 grow/autopilot 并给 `--speed 4` 时才设速；否则保持玩家当前速度；helper 的读取/建造不要求暂停，不调 `/camera/set` |
| 不通过脚本铺水管（道路自带水电）；只报有证据的水短缺 | :11 | 不提供铺管步骤动作；水/污水只认 `/city/services` 的容量/消耗或通知；无数据就报“未知” |
| 主干宽路：450 m 主轴 XL、其间 Large、开局缺钱用 Medium；不在机场上建；只沿已有路划区 | :12-13 | 我们的干线选项由 `gridplan --road` 指定并在 `/prefabs` 校验；不内置任何数字 prefab ID；`--exclude` 可传禁建圆（`/build/grid` 原生支持，离线步骤则由调用方避开） |
| 钱要舍得花但留 250,000 储备；禁止作弊；未经许可不启动/退出/重载游戏；大改前存档并等 8 s | :14-17 | 默认 `--reserve 250000`；helper 不调用 `/game/new`、`/game/load`，不写任何存档文件；`/game/save?name=` 后等至少 8 s 并尽力用 `/game/saves` 核对 |
| 所有长跑后台启动，轮询日志/状态；复制到短路径 `%TEMP%\cs` 工作（scratchpad 路径过长） | :22 | `--workdir` 用短路径（如 `C:\cs2-run\<name>`），不往仓库目录写运行态；后台运行并轮询 `status.json`/`events.jsonl` |
| 工具一直 active：`finish_or_cancel_current_tool_first`，等 20 s 或用户按 Esc；`construction_busy` 永久挂起只能重载；**永不硬杀正在跑的 runner** | :57-59 | helper 永不 `taskkill` 自身或桥；遇忙按 §3.3 有界等待；只有用户可在游戏内按 Esc/重载；helper 发现 `/build/tools/status` 中某工具非 Idle 持续超阈值就报 blocked 交还控制权 |
| `zone_rectangle` 不覆盖已有区划；`clear_zoning` 会清掉矩形内所有区划包括已建成的 | :60 | 我们的 `/build/zone` 相反：不传 `overwrite` 时**默认覆盖**（`Zoning.cs:197-207`）。helper 的 `zone.rect` 缺省强制 `overwrite=false`，只对 `zone==-1 && occupied==0` 格构造矩形；永不发 `zone=None` 除非步骤显式写 `"zone":"None","overwrite":true`（默认禁止批量清区） |
| prefab 数字清单（road 16075/16079/16080/16081；services 12637/12550/12590/12611/12635/12561/12706/12529；zones 79/81/78/82/76/77/91/83 等） | :62-65 | **全部作废**。我们的桥按名字寻址，且主题不同名字不同（证据里是 `EU Residential Medium`、`CCP6 Commercial Low`、`Industrial Manufacturing` 等）。helper 启动时由 `/zones`、`/prefabs` 校验 profile，缺名即禁用该项并记录，不猜 |
| 每步 `maxCost` 上限 100 万（大医院 188 万放不下，改诊所 12611 等） | :53 | 我们无 `maxCost`；只能按 prefab 名选便宜型号并在 `--dry-run` 报告 `/prefabs/info` 的 `constructionCost` 与当前资金；花费后立即复核余额 |
| 水厂在上游、排口在下游且 ≥1 km；只有干净水面泵 | :41,52 | 需要流速与设施读数，我们目前没有（`/city/terrain` 只有水深）；P1 的 grow 对水只做容量比告警与“建议”，除非用户在 profile 里给出已核实的候选点；`/build/place/shoreline?dryRun=true` 可核对海岸落位与 `computed.roadAccess` |
| 员工/岗位/学历平衡：早且多地划高密度办公；每 ~3 个住宅块配 ~1 个商业/办公块；每 ~15,000 人一所小学/中学，先放学校再划区 | :48-51 | 写入我们的 `PLAYBOOK-CS2MCP.md`；grow 的 jobs 模式按失业率与需求因子选择 `office/industry/commercial` 逻辑类型；教育/邮递等需要 §4.4 的新诊断端点才能自动化，P1 只输出基于通知的建议 |

### 3.7 上游脚本的具体 caveat（不要忽视）

1. **`grow.py` 未实战验证**：`PLAYBOOK.md:31` 原文 “**Not yet tested live**, check with 1–2 rounds on the first run.” README 的 Galesburg 72k→238k 是人工/会话级成果，不能推定 `grow.py` 自动循环已跑通。
2. **硬编码 prefab 数字互相矛盾且依赖版本/主题**：`grow.py:15-17` 用 `post 12483, clinic 12457, elem 12396, high 12436, park 12375, police 12481, fire 12407, pump 12552`；`PLAYBOOK.md:64-66` 写 `post 12637, elem 12550, high 12590, clinic 12611, police 12635, fire 12561, pump 12706, park 12529`。两套完全不同，说明只能运行时从 `get_build_prefabs` 取；我们的主题名更不适用数字。
3. **`fix_services` 的放置逻辑不是覆盖求解**：`for k,(x,z,cnt) in zip(wants*3, clusters)` 把 `wants` 重复三遍依次配给最多 8 个聚类；每轮都会重复尝试同类服务，没有“城市里已有几座/覆盖率多少”的去重，可能叠建；`find_building_sites` 的候选只是几何建议，`place_building` 成功也不代表有员工、有路可达或已服务。
4. **`fix_water` 触发条件与副作用**：仅在 `production >= 0.8*capacity` 时动作，每轮都在干净泵原位置附近再放最多 2 台，不看是否刚放过或下一个里程碑容量；`find_building_sites` 以旧泵为圆心 400 m，可能把新泵放到污染羽流边缘；WARNING 只打日志不处置。
5. **`zone_free` 的 jobs 模式**：`office` 需求同时加 `Z["office"]=91` 与裸数字 `92`；92 不在 `Z` 字典里、也没在 PLAYBOOK 的区划清单出现，属未验证的魔法数字；需求阈值统一 30，与我们的 0–255 刻度未必匹配，需 profile 可调。
6. **`buy_tiles` 的固定城市中心** `(-1600, 600)` 是 Galesburg 值；批量递减重试只对 `InsufficientFunds` 特殊处理，其他错误直接 `break`，且只买“与已购地块正交相邻且重叠 >10 m”，角落接触不买；对多边形是轴对齐矩形做投影，未处理旋转/不规则地块。
7. **`runsteps` 的阻塞与续跑语义脆弱**：`wait(r)` 假定 `r["result"]["id"]` 存在；工具忙一次就 ABORT（它不敢再试，因为上游重试会永久挂）；`RESUME k` 只是日志文本，不是机器状态；现金每 15 步才查；`status="split"` 的父步在 `autopilot` 里会被当作“非 complete/exists/skipped”的坏行，但游标只按数字开头的行数推进，拆分成功/失败与子段数量对游标的影响没有严格定义。
8. **全部脚本依赖 CWD 相对路径**：`tiles.json`、`edges.json`、`grid.json`、`queue.json`、`queue.pos`、`*.log`、`*.status`、`zone.types`、`zoneall.stop` 都写在当前目录；两份同时跑或从仓库目录跑就互相踩。我们一律用 `--workdir` 的绝对路径。
9. **`zoneall.py` 注释与默认行为不一致**：README/头注释说是 low/medium 棋盘，但默认 `ztype()` 在 `((i//3)+(j//3))%3==0` 时返回 `83`（工业），`81` 仅当 `ZMED=1`；实际由调用方 `ZTYPES` 环境变量覆盖。我们文档与代码以明确参数为准，不复制这种隐式默认。
10. **许可/分发**：上游助手 MIT 只覆盖其脚本；它调用且不包含的 Agent Bridge 无许可、只针对 1.6.2f1。任何“把上游助手装来用”的想法在 1.7.0f1 上都缺桥，且不能分发对方桥。

---

## 4. 映射到我们 HTTP 桥：P0/P1/P2 与端点核实

### 4.1 我们桥的调用契约（来自源码，helper 必须遵守）

- **基址**：`http://127.0.0.1:8642`；端口可被游戏进程的 `CS2MCP_PORT` 覆盖，helper 用 `CS2_BRIDGE_URL` 显式配置。Host 头由 HTTP 库自动设置，必须写 `127.0.0.1:<port>`，不要用自定义域名。
- **鉴权**：不设 `Referer`/`Origin`；若游戏进程设了 `CS2MCP_TOKEN`，每个非 `/ping` 请求带 `X-CS2MCP-Token`（helper 从同名环境变量读取，不落盘、不进日志、不放命令行参数）。
- **方法**：读用 GET；变更路由必须 POST，且**参数全部走查询串**（`HttpBridgeRequest.Query` 按 `&`/`=` 手工解析，值做 URL 解码且 `+` 视为空格；`HttpBridgeServer.cs:303-331`）。`/build/grid` 的 `zone` 参数也可以放请求体（`Grid.cs:174-178`），helper 用查询串即可。GET 带 body、POST 用 JSON body 都不被读取。
- **响应**：成功 HTTP 200 JSON；失败 HTTP 4xx/5xx，body 为 `{"error":"…"}`。URL 非法、请求格式错误也走该形态；`/screenshot` 成功返回 PNG 二进制（helper P0 不封装）。
- **超时**：监听层等主线程 10 s（`MainThreadTimeoutMs=10000`）；客户端 helper 的 socket 超时应显著大于 10 s（默认 30 s），否则会在桥自己回 503 之前先断连，更难判断。每个长任务轮询接口用独立短超时。
- **10 s 规则与“结果未知”**：任何会改变游戏状态的请求，如果 helper 得到 `503 simulation thread did not respond within 10s…`、连接重置、读超时，**都可能已被桥接收并最终生效**。helper 必须记为 `outcome_uncertain`、落盘、停止；不得自动重放。随后用只读端点（`/build/tools/status`、`/city/buildings`、`/city/roads`、`/city/overview`、`/state` 等）人工/agent 核对。
- **忙/验证错误**：其他工具占用时返回 `409 another build operation is in progress, retry shortly`（或 `another road/area/transit operation is in progress`）；游戏校验拒绝返回 `409 operation blocked by game validation (overlap, water, steep terrain, protected entity...)`；参数/未知 prefab 为 400/404；无城市为 `409 no city loaded (in main menu or editor); load a save first`。helper 按 HTTP 状态 + 有限关键字分类，**不**按模糊子串把验证失败当“忙”。
- **异步**：`/build/grid` → `jobId`（get `/build/grid/status?id=`）；`POST /game/save` → `saving:true`（无 job id）；`POST /sim/run` → 目标帧（轮询 `/state`）；`/build/terrain/flatten` 在**同一连接**上悬挂到完成（需客户端超时 ≥ 其帧数耗时，默认 24 帧；helper 不在自动队列里用它）。其余建造写调用阻塞到工具完成。
- **只读状态接口**：`/build/grid/status`、`/build/tools/status`、`/build/specialized-area/list`、`/build/toggle/state` 虽然带 `/build/` 前缀，但 `IsMutatingPath` 第 181 行显式把它们列为非变更（白名单在通用 `/build/` 判断之前 return false）；**在 `/build/` 前缀下只有这四条可用 GET**，其它 `/build/*` 以及 `/sim/*`、`*/set`、`/game/save`、`/game/new`、`/game/load`、`/ui/popups/dismiss`、`/city/taxes/resource`、`/transit/routes/create`、`/city/tiles/buy`、`/transit/stops/place`、`/transit/lines/create|delete` 都必须 POST（`HttpBridgeServer.cs:179-195`）。

### 4.2 助手所需端点核实表（均来自 `RequestHandlers.cs:50-247` 与对应处理器）

| 能力 | 端点（方法） | 关键参数 / 返回（摘要） | 状态 |
|---|---|---|---|
| 连通/版本 | `GET /ping` | `{ok,mod:"CS2MCP",version:"0.9.0",gameMode,isLoading}`；不需要 token | 源码核实（`HttpBridgeServer.cs:197-222`） |
| 会话/帧 | `GET /state` | `gameMode,isLoading,cityLoaded,cityName,simulation{paused,selectedSpeed,effectiveSpeed,frameIndex,gameDateTime,forcedPause}` | 源码核实（`RequestHandlers.cs:249-281`） |
| 城市总览/现金 | `GET /city/overview` | `population,averageHappiness,averageHealth,money,xp,gameYear,gameDateTime,simulationPaused,simulationSpeed` | 源码核实；`evidence/before/` 有同类基线 |
| 需求 | `GET /city/demand` | `residential.buildingDemand.{lowDensity,mediumDensity,highDensity}`、`commercial/industrial/office.buildingDemand`（0–255）、各 `companyDemand` 与 `factors` | 源码核实；`evidence/before/city_demand.json` 实测样例 |
| 劳动力/失业 | `GET /city/labor` | `employed,unemploymentRate`（百分数，如 55.0057）,`jobs.total/free/byEducation,ageStructure` | 源码核实 + 基线证据 |
| 公用事业 | `GET /city/services` | `electricity{production,consumption,fulfilledConsumption,batteryCharge,batteryCapacity,import,export}`、`water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption,freshImport,freshExport,sewageExport}`、`garbage.accumulationRate`；**无医疗/教育/邮递覆盖** | 源码核实 + 基线证据 |
| 财政 | `GET /city/budget` | `totalIncome,totalExpenses,totalTaxIncome,balance,moneyDelta,income{…},expenses{…}`；**基线实测 `totalExpenses` 为负数**（-1197437），`balance=totalIncome+totalExpenses` | 源码核实 + `evidence/before/city_budget.json` |
| 通知/告警 | `GET /city/notifications?limit=1..500` | `total,returned,countsByType,notifications[{type,priority,location{x,y,z},target{index,version,prefab}?}]` | 源码核实 + 基线证据 |
| 区划聚合 | `GET /city/zoning[?x=&z=&radius=]` | `zonableCells,zonedCells,byZone{name:{cells,occupied,empty}}` | 源码核实 + 基线证据 |
| 区划全量格 | `GET /city/zoning/cells` | `{cellSize:8,zones:[name…],count,cells:[[x,z,zone,occupied]…]}`；无参数/无分页；`zone=-1`=可划未划，`occupied=1`=有建筑 | 源码核实（`ZoneCells.cs:17-90`） |
| 区划类型 | `GET /zones` | `zones[{name,areaType,office,locked}]`（名字即 `/build/zone` 的 `zone`） | 源码核实 |
| 路网（含流量） | `GET /city/road-graph?x=&z=&radius=1..2000&limit=1..3000[&query=&nets=all]` | `roadsMatched,roads[{road{index,version},prefab,startNode,endNode,start{x,y,z},end{…},length,partOfBuilding,flowPercent,volume}],junctions[{node,position,roadsConnected,segmentsConnected,trafficLights,roundabout,outsideConnection,…}]`；按**线段中点**半径过滤 | 源码核实（`Vehicles.cs:377-492`） |
| 路网（简表） | `GET /city/roads[?query=&limit=1..500&x=&z=&radius=]` | `totalMatches,returned,roads[{entity{index,version},prefab,start{x,z},end{x,z},length}]`；按中点过滤、无分页 | 源码核实（`Build.cs:144-200`） |
| 建筑列表 | `GET /city/buildings[?query=&limit=1..500]` | `totalMatches,returned,buildings[{entity{index,version},prefab,isSubBuilding,position{x,y,z}}]`；**无 offset/无类别过滤** | 源码核实（`Build.cs:461-513`） |
| 建筑近邻 | `GET /city/buildings/near?x=&z=[&radius=1..1000][&limit=1..300][&query=]` | `area,matched,buildings[{entity,prefab,kind,position,distance,facingDegrees,lotMeters}]`；`kind` ∈ residential/commercial/office/industrial/park/service/other | 源码核实（`Placement.cs:207-282`） |
| 预制件搜索 | `GET /prefabs?category=road\|net\|building\|tree&query=&limit=1..200` | `{category,totalMatches,returned,prefabs[{name,type,locked}],stalenessWarning}`；**没有 zone 类别、无分页**；区划用 `/zones` | 源码核实（`Build.cs:202-273`） |
| 预制件详情 | `GET /prefabs/info?name=` | `{name,type,locked,building{lotCells,lotMeters,flags},geometry,placement{flags,offset,constructionCost},network{…}}` | 源码核实（`Placement.cs:24-113`） |
| 地形栅格 | `GET /city/terrain[?resolution=16..256]` | 全图 ±7168 m；`cellSize=14336/resolution`；`heights[]`（m）、`waterDepths[]`（>0 表示水）；行主序 `index=row*res+col`，x 由列、z 由行；默认 64 | 源码核实（`Perception.cs:123-166`） |
| 专题栅格 | `GET /city/gridmap?layer=landValue\|groundPollution\|airPollution\|noisePollution\|groundWater\|groundWaterPollution` | `textureSize,worldMin,worldMax,cellSize,values[]` 行主序（row=z） | 源码核实（`Perception.cs:168-255`） |
| 地块汇总/清单/购买 | `GET /city/tiles`；`GET /city/tiles/list[?owned=all\|owned\|unowned][&x=&z=&radius=&limit=1..1000][&features=false]`；`POST /city/tiles/buy?tiles=index:version;…`（或 `x,z`；≤50 个） | list：`tiles[{entity{index,version},center,bounds{minX,minZ,maxX,maxZ},owned,features?}],permitsRemaining,moreMilestonesGrantPermits,money,totalTiles,ownedTiles`；buy：`purchased,tiles,cost,moneyAfter,permitsRemaining`；界面选择工具打开时 409 | 源码核实（`MapTiles.cs:65-311`、`Meta.cs:182-210`） |
| 建路/吸附建路 | `POST /build/road?prefab=&x1=&z1=&x2=&z2=[&cx=&cz=&e1=&e2=&force=]`；`POST /build/road/connect`（另有 `snap=0..50`、`dryRun`） | 成功 `{placed:true,prefab,start,end,note}`；road 长 8–1500 m；connect 吸附后 4–1500 m；忙 409；校验拒绝 409 `operation blocked by game validation…`；锁定 prefab 409 除非 `force=true` | 源码核实（`Build.cs:324-385`、`Roads.cs:25-124`） |
| 区划矩形 | `POST /build/zone?zone=<name\|None>&x1=&z1=&x2=&z2=[&overwrite=true\|false]`（或 `x=&z=&radius=8..200`，默认 32） | 成功 `{zoned:true,zone,dezone,corners,note}`；最小 8 m；**`overwrite` 缺省 true**；`None` 为 dezone | 源码核实（`Zoning.cs:125-219`） |
| 放置建筑 | `POST /build/place?prefab=&x=&z=[&rotation=度][&y=][&force=true]` | 成功 `{placed:true,prefab,position,note}`；校验拒绝 409；不需要数字 ID；`rotation` 默认 0 | 源码核实（`Build.cs:275-322`、`BridgeToolSystem.cs:418-430`） |
| 贴路放置 | `POST /build/place/roadside?prefab=&road=index:version&side=left\|right[&t=0..1][&gap=][&dryRun=true]` | 成功同 place；`t` 默认 0.5；`gap` 建筑与路缘附加间距；shoreline 必需建筑会拒绝并提示用 shoreline | 源码核实（`Placement.cs:121-204`） |
| 岸线放置 | `POST /build/place/shoreline?prefab=&x=&z[&dryRun=true]` | `dryRun` 返回 `{dryRun,prefab,computed{position,rotationDegrees,facesLandToward,waterSurfaceHeight,snapRadius,shorelinePlacement,roadAccess}}`；否则放置并返回 place 形状；无岸线 409 | 源码核实（`Placement.cs:284-404`） |
| 拆除/开关 | `POST /build/demolish?index=&version=`；`GET /build/toggle/state?index=&version=`；`POST /build/toggle?index=&version=&enabled=true\|false` | demolish：`{demolished:true,…}`；toggle state：`{inactive,enabled,optionMask}`；toggle：翻转原生 Out of Service；仅带 Policy+Efficiency 的市政建筑/服务升级可用，否则 400；**实测通过**（station off→on 通知消失） | 源码核实；toggle 已实测（`interface-test-2026-12-21.md`） |
| 服务端网格 | `POST /build/grid?x0=&z0=&x1=&z1=&dx=&dz=[…]`（或 `xs=`,`zs=`；`major=`,`medium=`,`minor=` 名称；`majorX=`,`majorZ=`,`mediumEvery=`,`exclude=`,`skipExisting=`,`water=skip\|bridge`,`snap=`,`gapMs=`,`zone=`,`force=`,`dryRun=`） | dryRun：`{dryRun:true,plan,pieces[]}`；否则 `{jobId,state,plan}`；`GET /build/grid/status[?id=&pieces=all\|none\|failed\|problems&offset=&limit=]`：`{id,state,error,summary,counts{total,done,ok,failed,skipped,pending,cancelled},zoning,pieces[]}`；`state` ∈ queued/running/zoning/done/cancelled/failed；取消 `POST /build/grid/cancel?id=` | 源码核实（`Grid.cs`、`BridgeGridBuilderSystem.cs`）；**未见于仓库实测记录，首次用 `dryRun=true`** |
| 模拟推进 | `POST /sim/control?speed=0..8&paused=true\|false`；`POST /sim/run?hours=0.1..96&speed=0.5..8&dismissPopups=true`；`POST /sim/run?cancel=true` | sim/run：`{running,inGameHours,speed,startFrame,targetFrame,dismissPopups,dismissedNow,forcedPause,note}`；到达目标帧桥自动置暂停；cancel 即刻暂停；`forcedPause` popup/unfocused/null | 源码核实（`Meta.cs:107-150`、`RequestHandlers.cs:381-419`） |
| 弹窗 | `GET /ui/popups`；`POST /ui/popups/dismiss`；`POST /ui/popups/set?blocking=true\|false&autoDismiss=true\|false` | `blockingPopupsEnabled,autoDismissDuringRuns,pendingMilestonePopup,pendingSignaturePopups,forcedPause`；dismiss 返回 `dismissed` | 源码核实（`Popups.cs:120-185`） |
| 存档/存档列表 | `POST /game/save?name=`；`GET /game/saves` | save：`{saving:true,name,note}` 异步；saves：`{count,saves[{id,name,cityName,mapName,population,money,lastModified,autoSave,gameMode,locked,options}]}` | 源码核实（`Meta.cs:152-180`、`Session.cs:80-111`）；save 确认语义弱，见 §5.4 的 `save` 动作 |
| 工具状态 | `GET /build/tools/status` | `{activeTool,tools[{tool,stage,active,stuckSeconds}],watchdogReactivations,lastReactivated}` | 源码核实 + `evidence/before/build_tools_status.json` |
| 地形平整 | `POST /build/terrain/flatten?x=&z=&radius=2..400[&height=][&strength=0.5..20][&frames=1..120]` | 同一请求悬挂返回 `{flattened:true,x,z,radius,targetHeight,startHeight,endHeight,probeHeightHalfRadiusAway,frames,strength,note}`；无撤销、不清理物体 | **已实测**（`interface-test-2026-12-21.md`）；helper 默认不自动调用 |

### 4.3 上游有、我们没有或不等价的端点（缺口）

| 缺口 | 上游对应 | 影响 | 处置优先级 |
|---|---|---|---|
| 统一操作 id / `get_operation` | 所有写命令返回 id + `get_operation` | 我们的建造同步阻塞，10 s 边缘会 503；helper 无法区分“未接收”与“已接收稍后完成” | P2（helper 先用“不确定即停”兜底） |
| `get_city_diagnostics` / happinessFactors | 有（每类幸福因子的 effect） | grow 无法按 Mail/Healthcare/Education/Entertainment/Leisure/Crime 因子排序补服务；只能看通知与 aggregate services | **P1** 新增只读 `/city/diagnostics`（至少返回各 happinessFactors 的 effect、无家可归/失业、各部门容量与缺口） |
| 水务设施清单与读数 | `get_water_facilities`（产能/污染/位置） | 无法知道哪台泵污染、哪台空闲、当前产能与负载；`/city/services` 只有总量 | **P1** 新增只读 `/city/water-facilities`（泵/排口 entity、prefab、position、容量、负载、污染读数），或扩展 `/city/buildings/near` |
| 找址候选 / 预览成本 | `find_building_sites`、`preview_building`、`place_building.candidates[]` | 服务/泵的建筑落位需客户端猜坐标，一次 409 只能换点重试；没有精确报价 | P1 helper 用 `/city/zoning/cells` 空闲格 + `/city/buildings/near` + `/build/place/roadside`/`shoreline(dryRun)` 近似；若不够，P2 桥加 `/find/building-sites?prefab=&x=&z=&radius=` 返回候选位置/旋转（原生校验仍由 place 做） |
| 列表分页/过滤 | `get_buildings` offset/nextOffset/limit 4096；`get_build_prefabs` 分页、kind=zone/service；`get_network_edges` 半径 2000 | 我们的 `/city/buildings` 限 500、`/prefabs` 限 200、`/city/roads` 限 500，均无 offset；`/prefabs` 无 zone/service 类别；大城市会漏 | **P1** 给 `/city/buildings` 加 `offset`、`limit`≤5000、`kind`/`service` 过滤与 `nextOffset`；给 `/prefabs` 加 offset/limit（或 category=all）与 zone 类别；给 `/city/roads` 加 offset 或提高上限。P0 用 query 窄化 + 分片采样规避 |
| `/city/zoning/cells` 过滤/分页 | `get_zone_cells` x/z/radius/offset/limit | 全量 payload 随城市变大；无法只取空闲格 | P2 加 `freeOnly=true`/bbox/offset；P0/P1 调用一次缓存 |
| 水流速度/方向、点采样污染 | `sample_terrain` 多点含 velocity/pollution/normal | 无法自动判断上下游与 ≥1 km 的排口位置；只有水深栅格 | P2 新增 `/city/water-flow?resolution=`（方向/速度场）或 `/city/sample-terrain?points=`；P1 水策略只告警/需人工候选坐标 |
| 写操作 `maxCost`/成本报价 | 全部建造命令带 maxCost，batch 内置 reserve | 单步可能超预算，只能扣后复核 | P2 桥支持 `maxCost`（超限拒绝，不改变工具管线）；helper 侧始终预留并在超限后停 |
| `simulate_step` 条件停止 | cashFloor/人口变化/短缺/施工完成停止 | 只能短分块 `/sim/run` + 轮询现金，粒度较粗 | P2 给 `/sim/run` 加 `cashFloor`/`stopOnShortage`；helper `simstep` 先轮询实现 |
| 批量执行/规划/连通追踪/district atlas/搬迁 | `batch_execute`、`plan_neighborhood`、`trace_network`、atlas、`relocate_building` | 非助手层 P0/P1 必需；我们的 `/build/grid` 已覆盖规则网格批量，others P2 再评估 | P2 |

### 4.4 落地优先级（P0 / P1 / P2）

**P0 —— 离线可开发、零桥改动、只依赖已核实存在的读写端点**

| 编号 | 交付 | 端点 | 完成标准 |
|---|---|---|---|
| P0-1 | `helpers/` 骨架：`cs2_helpers/{__init__,bridge,store,doctor}.py`、`pyproject.toml`、`README.md`、`THIRD_PARTY_NOTICES.md` | `/ping`、`/state`、`/build/tools/status`、`/ui/popups` | 能探测桥/城市/工具占用；异常与退出码符合 §5.2/§5.3；python3.10 标准库运行 |
| P0-2 | `mapscan` | `/city/tiles/list`、`/city/terrain`、`/city/road-graph`、`/city/zoning/cells`、`/city/zoning`、`/city/overview`、`/city/demand`、`/city/services` | 只读（测试断言零 POST）；产出 `map.json`、`ascii.txt`；200 m 单元图例与覆盖率/警告字段完整 |
| P0-3 | `gridplan` | `/prefabs?category=road&query=`、`/prefabs/info`（仅 `--validate`） | 150 m 网格步骤表合法、方向 +x/−z、默认 ≤600 m 预切、步骤 id 唯一、无数字 prefab ID |
| P0-4 | `runsteps`（含 `queue.pos`、`status.json`、`events.jsonl`、忙碌等待、拆段、现金底线、STOP、优雅取消） | `/state`、`/city/overview`、`/build/tools/status`、`/build/road`、`/build/road/connect`、`/build/zone`、`/build/place`、`/build/place/roadside`、`/build/place/shoreline`、`/city/tiles/buy`、`/build/demolish`、`/build/toggle`、`/build/grid`、`/build/grid/status`、`/build/grid/cancel`、`/sim/run`、`/game/save`、`/game/saves` | 假桥单测覆盖 §5.8 的 1–12 项；中断后能从 `queue.pos` 续跑；不确定结果不自动重放 |
| P0-5 | `simstep`（`/sim/run` 包装：有界轮询、现金底线、取消）与 `docs/PLAYBOOK-CS2MCP.md`、examples | `/sim/run`、`/state`、`/city/overview`、`/city/labor`、`/city/demand`、`/city/services`、`/city/budget` | 现金底线触发时发 `/sim/run?cancel=true` 并退出 5；手册写明命令、名称解析、储备、禁用自动重载等规则 |

**P1 —— 自动增长/健康循环（需实机小步验证；先 `--dry-run` 再 1–2 轮）**

| 编号 | 交付 | 端点 | 完成标准 |
|---|---|---|---|
| P1-1 | `prefabs.py` + profile（`profiles/example.json`）：逻辑名→本城实际区划/道路/服务 prefab 名，运行时校验未锁定 | `/zones`、`/prefabs`、`/prefabs/info` | 缺失/锁定逻辑名被禁用并记入输出；全代码无硬编码数字 prefab ID；主题名来自证据样例（`EU Residential Medium`、`CCP6 Commercial Low`、`Industrial Manufacturing`…） |
| P1-2 | `zoneall`：未划分空闲格→150 m bin→矩形→`overwrite=false`→失败拆四象限/熔断 | `/city/zoning/cells`、`/zones`、`/build/zone`、`/build/tools/status` | 不触碰 occupied 或已划分格；单测验证矩形只含空闲格；连续失败熔断；忙→等待/退出 4 而不刷请求 |
| P1-3 | `grow`：快照→健康/水建议或安全动作→需求/jobs 模式→zoneall→买地→周期存档 | P0 全部 + `/city/demand`、`/city/labor`、`/city/services`、`/city/notifications`、`/city/budget`、`/city/service-budgets`、`/city/tiles/list`、`/city/tiles/buy`、`/ui/popups`、`/ui/popups/dismiss`、`/game/save` | `--dry-run` 零 POST；首版自动动作限于分区、买地、存档；服务/水仅在有 profile 指定并 dryRun 验证过的候选位且预算充足时动作，否则写建议；每轮写 `rounds/round-NNNN.json` 证据 |
| P1-4 | `autopilot`：单进程交替 grow 与 build chunk、新地块自动排网格、冷却、周期存档、单写者锁 | grow+runsteps 端点 | 假桥测试交替顺序、游标推进、STOP；与另一写进程互斥；不解析人类日志 |
| P1-5 | 桥读端点小补丁（单独任务，不混入 helper PR）：`/city/diagnostics`、`/city/water-facilities`、`/city/buildings` 分页/kind、`/prefabs` 分页+zone 类别、`/city/roads` offset | 桥 C# | 字段与上游对标但用我们命名；实机只读验证；有了它 grow 才能做因子驱动的服务补齐 |
| P1-6 | 实机冒烟脚本/记录（人工值守）：`doctor`、`mapscan` 只读；`gridplan` 3×3 小块 + `dryRun`；`runsteps` 3 步（含一次保存）在备份存档上跑；grow 1 轮 `--dry-run` 后再 1 轮真实 | 全部 | 每步有 before/after 证据（money、buildings/roads 计数、存档名）；未通过项保持 default-off |

**P2 —— 完整度与体验（非自动循环必需）**

- `filltiles`/autopilot 新地块自动网格（P1-4 已含最小版）；`jobsites`/服务候选求解（基于新诊断与 `/city/buildings/near`）；`office` 专项；`tile` 中心自适应与购买批量调优。
- 桥：`/get_operation` 或异步 build id、`maxCost`、`/sim/run` 条件停止、水流/点采样、`/find/building-sites`、`/city/zoning/cells` 过滤、整体 atelier（地图 HTML/atlas 导出）。
- 文档：把 `docs/bridge-api-notes.md` 的过期段更新；`ROADMAP.md` 勾掉“small CLI”。

---

## 5. 给实现者的具体契约（可直接开工）

> 以下全部是**新建** `cs2-comayor/helpers/` 的规格；不改桥源码即可完成 P0。P1 的桥补丁另开分支/任务。命名空间 `cs2_helpers`，CLI 通过 `python -m cs2_helpers.<module>` 调用（在 `helpers/` 目录下或 `PYTHONPATH=helpers`）。

### 5.1 目录与模块

```text
cs2-comayor/helpers/
  README.md                  # 安装/快速开始/安全规则/退出码表（≤150 行）
  THIRD_PARTY_NOTICES.md     # MIT（本项目 + 如复用了 Zedas030 片段则登记 commit/文件/修改）
  pyproject.toml             # [project] name="cs2-comayor-helpers", requires-python=">=3.10", 无第三方依赖
  cs2_helpers/
    __init__.py              # __version__
    bridge.py                # HTTP 客户端、异常分类、重试/超时策略（唯一发请求的模块）
    store.py                 # Workdir、原子 JSON 写、EventLog、StatusFile、RunLock、STOP
    doctor.py                # 预检 CLI
    mapscan.py               # 只读侦察 CLI
    gridplan.py              # 离线网格规划 CLI
    runsteps.py              # 队列执行器 CLI
    simstep.py               # 有界推进 + 现金底线 CLI
    prefabs.py               # 运行时目录/profile 解析（P1）
    zoneall.py               # 空闲格分区 CLI（P1）
    grow.py                  # 增长轮/循环 CLI（P1）
    autopilot.py             # 交替调度 CLI（P1）
  profiles/example.json      # 逻辑名→prefab 名示例（占位名，必须运行时校验）
  examples/steps.example.json
  tests/                     # unittest；fake_bridge.py 起本地 http.server
```

分层规则：只有 `bridge.py` 直接碰 HTTP；`runsteps.py` 只接受 §5.4 的步骤对象并调用 `bridge.py`；`grow.py` 决策函数（需求→逻辑类型、水比、相邻地块）写成纯函数，便于无桥单测；`autopilot.py` 进程内调用 `runsteps.run_chunk()` 与 `grow.run_round()`，不解析文本日志。

### 5.2 全局约定

| 项 | 约定 |
|---|---|
| 桥地址 | `--bridge-url` > 环境 `CS2_BRIDGE_URL` > `http://127.0.0.1:8642`；只允许 `http://127.0.0.1:<port>` 或 `http://localhost:<port>`，其他直接退出 2 |
| 令牌 | 只从环境 `CS2MCP_TOKEN` 读；存在则每个非 `/ping` 请求加 `X-CS2MCP-Token`；绝不写入 status/events/日志/命令行 |
| 工作目录 | `--workdir DIR`（必须显式或环境 `CS2_HELPER_WORKDIR`）；不存在则创建；所有文件写在该目录下，不写 CWD/仓库；状态目录建议短路径如 `C:\cs2-run\<name>` |
| 超时 | 默认请求 socket 超时 30 s（> 桥 10 s 等待）；轮询请求 10 s；`runsteps --http-timeout-s` 可调；只对连接建立失败（桥没起）自动重试 1 次，间隔 1 s；不对写请求自动重试 |
| 单写者锁 | 所有会发 POST 的 CLI（`runsteps`、`zoneall`、`grow`、`autopilot`、`simstep`）启动即获取 `<workdir>/.lock`（`O_CREAT\|O_EXCL`，写 `{pid, tool, run_id, started_at}`）；存在且 PID 存活则退出 4（`blocked.kind="lock_held"`）；PID 不存在视为陈旧锁并接管（记录事件 `lock.stale_taken`）；正常退出/异常退出在 `finally` 删除自己持有的锁 |
| 只读工具 | `doctor`、`mapscan` 不发任何 POST；不取写锁；仍可用 `--workdir` 写快照 |
| 停止 | 仅通过 `<workdir>/STOP` 文件或 SIGINT/SIGTERM 请求；只在**步骤之间**或轮询间隙生效；在途写请求一定等响应（最多 `http-timeout`），记录结果后再退出 7；绝不 `SIGKILL` 自己/游戏/桥，绝不 `taskkill Cities2` |
| 原子写 | `status.json`、`queue.pos`、`queue.json`、`rounds/*.json` 一律写 `*.tmp` 后 `os.replace`；`events.jsonl` 每事件一行 `flush+fsync`（可关 fsync 用 `--no-fsync`） |
| 时间 | ISO-8601 带本地时区偏移（`datetime.now().astimezone().isoformat(timespec="seconds")`）；`run_id` = `YYYYMMDDTHHMMSS-<4 hex>` |
| 必需请求头 | 仅默认 `Host`（库自动）；不发 `Origin`、`Referer` |
| 输出 | 进度/人类日志走 stderr；`--json` 时 stdout 只输出最终 `status.json` 同构 JSON；测试用 `--json` 断言 |

**退出码（所有 CLI 统一）**

| code | 名称 | 含义 |
|---|---|---|
| 0 | OK | 完成：runsteps 所有步骤 `complete/exists/skipped`；grow 跑完指定轮数；mapscan/gridplan/doctor 成功 |
| 1 | INTERNAL | 未捕获内部异常（同时尽量把 `status.state="failed"` 落盘） |
| 2 | USAGE | 参数错误、步骤/状态 schema 非法、未知 action、缺必填参数、非法 bridge-url、profile 非法（argparse 默认也退出 2） |
| 3 | PREFLIGHT | `/ping` 失败或 mod 不是 `CS2MCP`；`/state.cityLoaded=false`；`/state.gameMode!="Game"`；后续收到 `no city loaded`/`city entity not initialized` |
| 4 | BLOCKED | `blocked.kind` ∈ `tool_busy`（等待超时）、`outcome_uncertain`（写请求 5xx/503/超时/断连/响应不可解析）、`lock_held`、`sim_timeout`、`popup`（未允许 dismiss 且弹窗卡住模拟） |
| 5 | RESERVE | `paused_for_reserve`：现金低于 `--reserve`（或购地后 `moneyAfter < reserve`） |
| 6 | FAILED | 至少一个步骤 `failed` 或父步 `split` 只完成部分子段；或 `critical=true` 步骤失败；或 zoneall 熔断；或 grow 轮内动作失败 |
| 7 | CANCELLED | 因 STOP 文件或 SIGINT/SIGTERM 优雅取消 |

### 5.3 `bridge.py` 契约

```python
class BridgeError(Exception): ...        # 结构化桥错误：.status(int|None), .error(str), .path, .method
class BridgeUnreachable(Exception): ...   # 连接被拒/DNS/超时（建立连接前）
class BridgeUncertain(Exception): ...     # 写请求发出后结果未知：读超时、连接重置、503 "simulation thread did not respond"
class BridgeClient:
    def __init__(self, base_url: str, token: str | None = None, timeout_s: float = 30.0): ...
    def get(self, path: str, params: dict | None = None, *, timeout_s: float | None = None) -> dict: ...
    def post(self, path: str, params: dict | None = None, *, timeout_s: float | None = None,
             mutation: bool = True) -> dict: ...
    def ping(self) -> dict: ...
```

- 参数编码：`urllib.parse.urlencode(params, doseq=True)`；布尔转 `true`/`false`（小写）；`None` 的键省略；列表按动作约定用 `;` 拼接后传入（`tiles`、`exclude`、`nodes` 不是重复键）。
- `GET` 非 200：解析 `{"error"}` 抛 `BridgeError(status,error)`；连接层失败抛 `BridgeUnreachable`。
- `POST`：连接建立阶段被拒（请求尚未写出）→ 间隔 1 s 重试 1 次，仍失败抛 `BridgeUnreachable`；请求一旦已写出，任何传输层异常（连接重置、读超时、响应体非 JSON）抛 `BridgeUncertain`。只有 4xx 且 body 为 `{"error": str}` → `BridgeError`；**5xx（含 503 `simulation thread did not respond within 10s`）→ `BridgeUncertain`**。503 也可能是桥启动竞态，但写请求一律按结果未知处理。
- 错误分类辅助（放 `bridge.py` 供 runner 用，避免散落字符串）：
  - `is_busy(err)`：`err.status==409` 且 error 含 `operation is in progress`（覆盖 build/road/area/transit/zone 各文案）→ 可等待重试。
  - `is_validation_rejected(err)`：`err.status==409` 且 `error.startswith("operation blocked by game validation")` → 永久几何失败，可触发一次拆段。
  - `is_no_city(err)`：409 且含 `no city loaded` 或 `city entity not initialized` → 退出 3。
  - `is_locked(err)`：409 且含 `is locked (milestone not reached)` → 失败，不重试（不带 `force`）。
  - `is_selection_busy(err)`：409 且含 `game's own selection tool is open`（tile.buy）→ 视为工具忙，可等待。
- `ping()` 返回 `{ok,mod,version,gameMode,isLoading}`；preflight 要求 `ok is True and mod=="CS2MCP"`，否则退出 3。

### 5.4 步骤 JSON 契约

文件：顶层为 JSON 数组；每项一个步骤对象：

```json
{
  "id": "r-0001",                       // 可选；缺省 "s" + 4 位序号（s0000）
  "action": "road.connect",             // 必填，枚举见下表
  "params": { "prefab": "Medium Road", "x1": -348, "z1": -1141, "x2": -348, "z2": -1291, "snap": 8 },
  "critical": false,                    // 可选，默认 false；true 时该步失败立即中止整个 run（退出 6）
  "split_on_fail": true,                // 可选，仅 road.* 有效，默认 true
  "note": "west avenue"                 // 可选，仅日志
}
```

校验：`action` 未知、`params` 缺失/类型错、必填字段缺失 → 启动时退出 2（不发送任何请求）；`id` 重复 → 退出 2；数值字段必须是有限数（非 NaN/∞）；坐标范围不做假设（桥校验）。所有 `prefab`/`zone` 值按名字原样传（URL 编码由客户端完成）。

**动作表（`action` → 桥端点 → params）**

| action | HTTP | params（必填 / 可选） | 成功判定与备注 |
|---|---|---|---|
| `road.connect` | `POST /build/road/connect` | 必填 `prefab,x1,z1,x2,z2`；可选 `snap(0–50 默认8), e1, e2, cx, cz, force(bool)` | 200 且 `placed==true` → complete；400/409 校验拒绝且 `split_on_fail` 且原长 >150 m → 拆段（§5.4.1）；忙 → 等待 |
| `road.build` | `POST /build/road` | 同上（无 `snap`；`cx/cz` 为二次曲线控制点） | 同上；长度需 8–1500 m（>1500 的规划应由 `gridplan` 避免） |
| `zone.rect` | `POST /build/zone` | 必填 `zone,x1,z1,x2,z2`；可选 `overwrite(bool)` | **`overwrite` 缺省由 runner 强制传 `false`**；仅 `params.overwrite is True` 才传 true；`zone=="None"` 仅允许显式 `overwrite:true`，否则启动校验退出 2。200 且 `zoned==true` → complete |
| `place.building` | `POST /build/place` | 必填 `prefab,x,z`；可选 `rotation,y,force` | 200 且 `placed==true` → complete |
| `place.roadside` | `POST /build/place/roadside` | 必填 `prefab,road("index:version"),side("left"\|"right")`；可选 `t(0–1 默认0.5),gap,force` | 200 且 `placed==true` |
| `place.shoreline` | `POST /build/place/shoreline` | 必填 `prefab,x,z`；可选 `force` | 200 且 `placed==true`；不得把 dryRun 结果当完成 |
| `tile.buy` | `POST /city/tiles/buy` | 必填 `tiles`：1–50 个字符串，每项 `"index:version"`（runner 去重后以 `;` 连接；不做 `x,z` 形式） | 200 且 `purchased` 等于去重后数量 → complete；`cost`、`moneyAfter` 写入结果；404（陈旧 id）或 409（非工具忙/非资金许可拒绝）为失败不重试 |
| `demolish` | `POST /build/demolish` | 必填 `index(int),version(int)` | 200 且 `demolished==true` |
| `toggle` | `POST /build/toggle` | 必填 `index,version`；可选 `enabled(bool)`（省略=翻转） | 200（响应无统一 `placed`，以 200 为准；记录返回体）；400 “no operating-status toggle” 为永久失败 |
| `grid.build` | `POST /build/grid`，随后 `GET /build/grid/status?id=` | 必填 `x0,z0,x1,z1` 与（`dx,dz` 或 `xs,zs`）与至少 `minor`；可选 `major,medium,majorX,majorZ,mediumEvery,exclude("x,z,r;…"),skipExisting(bool),water("skip"\|"bridge"),snap(0–50),gapMs(0–5000),zone(字符串或 JSON),force(bool),poll_s(默认1.0),timeout_s(默认1800)` | POST 不得带 `dryRun`（规划器用）；响应 `jobId` 入 `status.job`；轮询到 `state=="done"` → complete；`failed` → failed（记录 `error`、`summary`、`counts`）；`cancelled` → 视为取消（不自动重放）；STOP 时 POST `/build/grid/cancel?id=`，等终态或超时 → 退出 7；轮询超时 → `blocked.kind=outcome_uncertain`（任务可能仍在跑）。任务只保留最近若干且游戏重启即失，续跑不得假定 jobId 还有效 |
| `sim.run` | `POST /sim/run`，轮询 `GET /state` | 必填 `hours(0.1–96)`；可选 `speed(0.5–8 默认4),dismissPopups(bool 默认false),poll_s(默认1.0),timeout_s(默认 max(120, hours*900))` | 轮询到 `simulation.paused==true` 且 `frameIndex>=targetFrame`（或 startFrame 已过）→ complete；`forcedPause=="popup"` 且未允许 dismiss → `blocked.kind="popup"` 退出 4；超时 → POST `/sim/run?cancel=true` 后 `blocked.kind="sim_timeout"` 退出 4；STOP → cancel 后取消退出 7。`runsteps` 执行 `sim.run` 时只轮询 `/state`，**不做中途现金中止**（避免与 `simstep` 重复实现）；需要现金底线请用 `simstep`，或在 `autopilot` 的 grow 侧每轮检查 |
| `save` | `POST /game/save?name=`，随后 `GET /game/saves` | 必填 `name`（建议 ASCII：`grow-<run_id>-r<round>`；桥允许缺省自动名但 helper 要求显式，便于回查） | 200 且 `saving==true` → 等 8 s，然后最多 12 s 每 2 s 查 `/game/saves` 找 `name`：找到 → complete(`detail=save_confirmed`)；未找到 → complete(`detail=save_unconfirmed`，事件 `save.unconfirmed` 记 warn)。永不由 helper 调 `/game/load` |

不支持的动作：管道/铁路/公交/税率/预算/贷款/地形平整/区域/改名/`/game/new`、`/game/load`。要扩必须先改本节并加单测。上游 `build_network`、`zone_rectangle`、`upgrade_network`、`relocate_building` 等动作名**不要**映射复用。

#### 5.4.1 执行语义（runner）

1. 启动：校验 schema → 写锁 → preflight（`/ping`、`/state`）→ 读已有 `status.json`/`queue.pos` 决定起点 → 写初始状态 `running`。
2. 续跑：`--from N` 指定从 0 基下标 N 开始；否则若 `queue.pos` 存在从其值开始；若上次 `status.state=="blocked" and blocked.kind=="outcome_uncertain"` 且未给 `--from`，拒绝启动（退出 4，不发送写请求），提示人工核对后 `--from <next>`。`blocked.kind=="tool_busy"`、`paused_for_reserve`、`cancelled` 可自动从原游标继续。**进程被强杀/崩溃**后若 `status.state=="running"` 且 `cursor.in_flight_index` 非空，同样按 `outcome_uncertain` 处理（不知道请求是否发出或生效），拒绝自动重放该步，必须 `--from N` 显式确认。
3. 每步：检查 STOP → 读 `/city/overview.money` → 若 `money < reserve` 置 `paused_for_reserve` 退出 5 → 将 `cursor.in_flight_index=idx` 与步骤 id 原子写入 status（state `running`）→ 发请求（按 action 处理轮询）→ 成功：追加事件、`counts` 更新、`cursor.next_index=idx+1`、`in_flight_index=null`、原子写 status 和 `queue.pos` → 失败按分类处理。
4. 忙：`is_busy`（或 `is_selection_busy`）→ state `waiting_busy`，写入 `blocked={kind:"tool_busy",...}`；每 2 s 查 `/build/tools/status`，若 `tools` 全部 `stage=="Idle"` 且 `activeTool` 不含 `Bridge` 则重发同一请求（同一 idx，最多重发直到 `--busy-timeout-s` 默认 120 秒，可 0 表示不等待直接退出 4）。等待超过 `--busy-timeout-s` → state `blocked`，`blocked.kind="tool_busy"`，游标停在 idx，退出 4。不设额外隐含次数上限，严格按该超时。
5. 不确定：`BridgeUncertain` 或响应形态异常 → 状态 `blocked`，`blocked.kind="outcome_uncertain"`，`last_result.outcome="unverified"`，**不推进 cursor**，退出 4；resume 规则见 2。
6. 校验失败/其它 `BridgeError`：
   - `road.*` 且 `is_validation_rejected` 且 `split_on_fail` 且规划长度 >150 m 且尚未拆分过 → 拆段（见下）。
   - 否则该步 `failed`（记录 `http_status,error`）；`critical=true` → 立即中止，state `failed`，退出 6；否则继续后续步骤；结束时 `counts.failed>0` → state `failed` 退出 6。`is_no_city` 立即退出 3。
7. 拆段：设父步直线长 `L = hypot(x2-x1, z2-z1)`，`n = ceil(L / 150)`；子段 `i=0..n-1` 用原参数但 `x1,z1,x2,z2` 取等分点（保留 `prefab/snap/e1/e2/force`；丢弃 `cx/cz`）；子步 id `parent_id + ".s" + (i+1)`。每个子段前查钱；每个子段请求：忙→等待重试同一子段（不放弃、不换段）；不确定→立刻 `blocked(outcome_uncertain)` 退出 4（记录已完成子段）；校验拒绝或其它错误→该子段 failed。全部子段成功→父步 `complete`，`detail="split:<n>"`，`counts.complete+=1`；否则父步 `split`，`detail="<ok>/<n>"`，`counts.failed+=1`，并记录 `substeps[]`。不递归拆分（子段 ≤150 m）。
8. 分地块熔断（仅 road.*）：把失败/部分拆分的父步按其规划中点归桶 `tile=(floor(mid_x/625), floor(mid_z/625))`；同一桶累计失败 ≥`--max-fails-per-tile`（默认 3）后，后续同桶 road 步直接 `skipped`（events 记 `skip_reason:"tile_blocked"`），不请求。
9. 结束：全部处理完 → state `done`（若 failed>0 则 `failed`）退出 0/6；打印摘要（`--json` 输出 status）。
10. `--dry-run`：纯校验 + 打印将要发送的动作，零 HTTP（除 preflight 读取）；退出 0/2。

### 5.5 状态 JSON 契约（`<workdir>/status.json`，原子替换）

```json
{
  "schema": "cs2-helpers/status-v1",
  "tool": "runsteps",
  "run_id": "20261221T223000-a1b2",
  "state": "blocked",
  "message": "tool busy after 120.0s; resume from cursor.next_index=12",
  "pid": 48210,
  "started_at": "2026-12-21T22:30:00+08:00",
  "updated_at": "2026-12-21T22:31:05+08:00",
  "finished_at": null,
  "bridge": {"url": "http://127.0.0.1:8642", "mod": "CS2MCP", "mod_version": "0.9.0"},
  "queue": {"file": "steps.json", "sha256": "…", "total": 40},
  "params": {"reserve": 250000, "busy_timeout_s": 120, "sim_timeout_default": 600},
  "cursor": {"next_index": 12, "in_flight_index": null, "in_flight_step_id": null, "parent_split_of": null},
  "counts": {"complete": 10, "exists": 1, "skipped": 0, "failed": 0, "unverified": 0},
  "cash": {"money": 812345, "reserve": 250000, "floor_ok": true, "checked_at": "…"},
  "blocked": {"kind": "tool_busy", "since": "2026-12-21T22:29:05+08:00", "detail": "BridgeToolSystem stage=CreateDefinitions stuckSeconds=118.4"},
  "last_result": {"index": 11, "step_id": "s0011", "action": "road.connect", "outcome": "complete", "http_status": 200, "money_before": 820000, "money_after": 812345, "detail": "placed"},
  "job": null,
  "tool_specific": {}
}
```

- `state` 枚举：`starting | running | waiting_busy | paused_for_reserve | blocked | done | failed | cancelled`（`mapscan`/`gridplan` 这类纯只读/离线工具可只用 `starting/running/done/failed`；`done` 亦用于“计划已生成”）。
- `counts` 各键恒存在（缺省 0）；`outcome` 枚举：`pending | running | complete | exists | skipped | split | failed | unverified | cancelled`。`exists` 预留给 P1 的道路覆盖检测跳过；P0 的 `runsteps` 不产生 `exists`，但保留该计数键。`tile.buy` 对已购地块不返回 `exists`（桥会 409 拒绝并记为失败）。
- `blocked.kind` 枚举：`tool_busy | outcome_uncertain | lock_held | popup | sim_timeout`；无阻塞时 `blocked` 为 `null`。保存未确认不是阻塞：`save` 仍 `complete`，只是 `detail="save_unconfirmed"` 并写 warn 事件。
- `job` 非空示例：`{"kind":"grid","id":3,"state":"running","submitted_at":"…","polled_at":"…"}` 或 `{"kind":"sim","target_frame":123456,"start_frame":100000}`。
- `tool_specific` 由各工具放自己的汇总（grow：`{"round":2,"rounds":3,"zone_types":["res_of_med",…],"tiles_bought":4}`；autopilot：`{"phase":"build","autopilot_round":5,"grow_rounds_done":2}`）。
- `events.jsonl` 每行至少：`{"ts":"…","run_id":"…","tool":"runsteps","event":"step.end","index":11,"step_id":"s0011","action":"road.connect","outcome":"complete","http_status":200,"money":812345,"error":null}`；事件名建议：`run.start, preflight, step.start, step.end, step.split, step.retry_busy, busy.wait, blocked, resume.refused, cash.pause, lock.acquired, lock.stale_taken, stop.requested, run.cancel, save.unconfirmed, grow.round.start, grow.round.end, autopilot.phase, run.end`。
- 兼容人类查看：同时写 `<workdir>/run.log`（每行 `HH:MM:SS <message>`，非契约）。

### 5.6 CLI 契约

通用：`--bridge-url URL`、`--workdir DIR`、`--json`、`--reserve N`（变更类默认 250000）、`--http-timeout-s 30`。以下只列各自参数。

#### 5.6.1 `python -m cs2_helpers.doctor [--workdir DIR] [--json]`

只读预检。调用 `/ping`、`/state`、`/build/tools/status`、`/ui/popups`、`/city/overview`（若已进城市）。输出人类摘要：桥版本、gameMode、cityLoaded、cityName、paused/forcedPause、money、各工具 stage 与 `watchdogReactivations`、弹窗状态；`--json` 输出 `{"schema":"cs2-helpers/doctor-v1","ok":true,"checks":[…],"warnings":[…]}`。`ok=false`（ping 失败/无城市）退出 3；工具非 Idle/弹窗仅作 warning 与 `blocked_hint`；不写锁。写 `<workdir>` 可选报告 `doctor.json`（只读工具，不改状态文件）。

#### 5.6.2 `python -m cs2_helpers.mapscan [--workdir DIR] [--out DIR] [--all] [--cell-m 200] [--terrain-res 64] [--graph-step 1000] [--json]`

- 纯 GET，零 POST。`--all`：覆盖 `/city/tiles/list` 返回的所有地块外接框（而不是仅 owned）；extent 外扩 200 m 并对齐到 cell 网格。默认只用 owned 地块外接框。
- 步骤：`/state` preflight → `/city/overview`、`/city/demand`、`/city/services` → `/city/tiles/list?limit=1000&features=false`、`/city/tiles` → `/city/terrain?resolution=terrain_res` → `/city/zoning`、`/city/zoning/cells` → 路网采样：在 extent 内每 `graph_step`（默认 1000 m）取中心点调 `/city/road-graph?x=&z=&radius=1500&limit=3000`（`radius = ceil(graph_step*1.42)+40` 保证覆盖），按 `road.index:version` 去重；单次 `roadsMatched>len(roads)` 或 `len(roads)>=limit` 记 `truncated` 警告到 `warnings[]`；把所有道路归入 cell：优先 `prefab` 含 `Highway` → `H`；任何道路中点（`(start+end)/2`）落入 cell → `+`。若 `/city/road-graph` 失败（4xx/5xx）回退 `/city/roads?x=&z=&radius=300&limit=500`，每 400 m 采样并在 `warnings` 记录降级。
- 输出目录默认 `<workdir>/map`：`map.json`（`schema:"cs2-helpers/map-v1"`、`generated_at`、`extent{x0,z0,x1,z1}`、`cell_m`、`origin_cell(i,j)` 约定、`tiles[]`、`roads[]`、`junctions_count`、`zoning{cells,zoned,occupied,by_zone,zone_names}`、`terrain{resolution,cell_size,world_min,world_max,heights,water_depths}`、`summary{population,money,averageHappiness,unemploymentRate,demand{residential:{low,medium,high},commercial,industrial,office},water{freshCapacity,freshConsumption,sewageCapacity,sewageConsumption},electricity{production,consumption}}`、`warnings[]`）、`raw/*.json` 原始响应、`ascii.txt`（外层行 `j` 按 z 从 **minZ 递增到 maxZ**，每行内 `i` 按 x 从 minX 递增到 maxX；即第 1 行是西侧起点、最上方为最小 z；每格取中心点定值）。**图例**：`~` 地形栅格最近点 `waterDepth>0.05`；否则 `H` 有 Highway 道路中点；`+` 有其他道路中点；`#` 该格内有 ≥1 个 `occupied==1` 的区划格或建筑（`/city/buildings/near` 不用于全图，仅用 cells）；否则 `.`。格内若同时有陆地与水面按格中心采样定。stdout 默认打印 ASCII 与摘要（`--json` 时只打印 map 摘要 JSON）；退出 0，preflight 失败 3。

#### 5.6.3 `python -m cs2_helpers.gridplan --workdir DIR --x0 X --z0 Z --cols NC --rows NR [--block 150] [--road "Medium Road"] [--axis-mode connect|build] [--max-segment 600] [--validate] [--json]`

- 输出 `<workdir>/plan/steps.json`（§5.4 步骤数组）与 `<workdir>/plan/plan.json`（`schema:"cs2-helpers/gridplan-v1"`、参数、`step_count`、`road_length_m`、`x_lines[]`、`z_lines[]`、`warnings[]`）。
- 几何：`X[i]=x0+block*i (i=0..cols)`，`Z[j]=z0-block*j (j=0..rows)`（+x、−z，与上游 `district.py` 同向）；E-W 线沿每个 `Z[j]` 从 `X[0]` 到 `X[cols]`；N-S 线沿每个 `X[i]` 从 `Z[0]` 到 `Z[rows]`；每条线按 `max_segment`（默认 600，范围 60–1500，且为 block 的整数倍；非整数倍时除最后一段外取整块数）切分。N-S 先还是 E-W 先不影响正确性；约定顺序 E-W 在前（先铺横向边界），`prefab` 统一用 `--road` 给的名字。`--axis-mode connect`（默认）→ `road.connect`（带 `snap:8`）；`build` → `road.build`（不带 snap）。`x1,z1,x2,z2` 可用整数或一位小数。
- `--validate`：`GET /prefabs?category=road&query=<road>&limit=200`，在返回中精确（大小写不敏感）匹配 `name == road` 且 `locked==false`；不通过则退出 3 并打印候选名；同时 `GET /prefabs/info?name=` 取 `network.segmentLength` 若存在且 max < max_segment 则按之收紧并 warning。未加 `--validate` 不联网（纯离线）。
- 不生成 zone 步骤；不调用任何 POST。

#### 5.6.4 `python -m cs2_helpers.runsteps --queue steps.json --workdir DIR [--reserve 250000] [--from N] [--busy-timeout-s 120] [--max-fails-per-tile 3] [--http-timeout-s 30] [--dry-run] [--json] [--no-fsync]`

按 §5.4.1。额外：启动时若已有 `status.json` 且 `queue.sha256` 不同，仍允许 `--from` 续跑但记事件 `queue.changed`；`queue.pos` 与 `status.cursor.next_index` 必须一致，不一致取较小值并告警。`--dry-run` 不发任何写请求。`status.counts.exists` 保留不用。

#### 5.6.5 `python -m cs2_helpers.simstep --workdir DIR --hours H [--speed 4] [--reserve N] [--cash-floor N] [--dismiss-popups] [--poll-s 1.0] [--timeout-s 300] [--snapshot] [--json]`

- `--cash-floor` 缺省等于 `--reserve`；设 `--cash-floor 0` 关闭现金中止。
- 流程：preflight → `POST /sim/run?hours=H&speed=speed[&dismissPopups=true]` → 轮询 `GET /state` 每 `poll_s`：到达暂停且帧 ≥targetFrame → 完成；若 `forcedPause=="popup"` 且未带 `--dismiss-popups` → 置 `blocked(kind="popup")` 退出 4（不自动关弹窗）；若 `--dismiss-popups` 则在启动时已传且 `sim/run` 会关当前弹窗，后续新弹窗若仍出现仍按 blocked 处理；每 ≥5 s 用 `/city/overview` 查 `money < cash_floor` → `POST /sim/run?cancel=true` → 等 `/state.paused==true`（最多 10 s）→ `paused_for_reserve` 退出 5；超过 `timeout_s` → cancel → `blocked(kind="sim_timeout")` 退出 4；STOP/SIGINT → cancel → `cancelled` 退出 7。
- 结束（或 `--snapshot` 时在中止后也）读 `/city/overview`、`/city/labor`、`/city/demand`、`/city/services`、`/city/budget`，stdout 人类摘要：POP/MONEY/HAPPY/失业率/需求/水电容量与消耗/预算结余；`--json` 输出 status（`last_result.sim` 含 `start_frame,target_frame,end_frame,reason,money_before,money_after,summary{…}`）。写锁，状态 schema 同 §5.5（tool="simstep"）。

#### 5.6.6 `python -m cs2_helpers.grow --workdir DIR --rounds 3 [--reserve 250000] [--mode full|light] [--profile profiles/example.json] [--sleep 60] [--speed 4|keep] [--checkpoint-every 3] [--zone-max-fields 10] [--bins-m 150] [--min-free-cells 12] [--demand-threshold 30] [--tiles-batch 4] [--allow-water-actions] [--min-build-budget 1500000] [--dry-run] [--json]`

- `--speed` 默认 `keep`：**不调用 `/sim/control`，不改玩家当前速度**；只有显式传数字（如 `--speed 4`）时，每轮开始前调用一次 `POST /sim/control?speed=<N>`（N∈1..8）并在检查点时保持。不暂停、不转镜头、不改 `/ui/popups/set` 的自动关闭开关；轮内若读 `/ui/popups` 发现 `forcedPause=="popup"` 则调一次 `POST /ui/popups/dismiss` 后重读 `/state`，仍被卡则 `blocked(kind="popup")` 退出 4。
- 轮次：`rounds` 次；每次 `rnd=1..rounds`，写 `<workdir>/rounds/round-%04d.json`（含时间、快照摘要、决策、动作结果、dryRun 标记、错误）。每轮：
  1. **快照**：读 `/state`、`/city/overview`、`/city/demand`、`/city/labor`、`/city/services`、`/city/budget`、`/city/notifications?limit=300`、`/city/service-budgets`、`/ui/popups`。日志一行：`R{n} POP {population} MONEY {money} HAPPY {averageHappiness} UNEMP {unemploymentRate:.1f}% DEMAND res(l/m/h)={…} com={…} ind={…} off={…} WATER {freshConsumption}/{freshCapacity} SEWAGE {sewageConsumption}/{sewageCapacity}`。若 `money < reserve` → `paused_for_reserve` 退出 5（不做事）。
  2. **健康/水（mode=full）**：按 §5.7 产出 `recommendations[]`；仅当 profile 提供 `water` 的候选点（`pump_sites[]` / `outlet_sites[]`，世界坐标）且 `--allow-water-actions` 显式给出时，才先对候选点 `POST /build/place/shoreline?prefab=<pump_name>&x=&z=&dryRun=true` 校验（`dryRun` 不是变更，但桥的 `IsMutatingPath` 把 `/build/place/shoreline` 视为变更 → 必须 POST；它只返回预览不建）→ 检查 `computed.roadAccess` 可用信号并记录 → 预算 ≥ `reserve + min_build_budget`（`--min-build-budget` 默认 1,500,000）才实际放置，最多每轮 `pump` 1 台、`outlet` 1 台。**默认（未给候选点/未给 flag）不建任何公用设施，只写建议与告警**。service 补齐（邮递/医疗/教育/公园/警察/消防/垃圾）在 P1 仅作为 `recommendations[]` 输出，依据：通知 `countsByType` 中相关告警计数、`/city/service-budgets` 中对应服务预算与效率、失业率；真正的自动放置待 P1-5 桥诊断端点上线并完成 live test 后另开开关。`mode=light` 只做快照、建议、存档（若到周期）与买地，不分区不建。
  3. **分区（full）**：按 §5.7 选逻辑类型列表 `types`（profile 解析为实际区划名，仅保留 `/zones` 中 `locked==false` 且 profile 映射存在的）；若 `types` 非空调用 `zoneall` 同进程逻辑（`passes=1,bins_m=150,min_free_cells=12,max_fields=zone_max_fields,types=types,dry_run=dry_run`），把结果写进本轮 JSON。若解析后为空 → 记 warning，不调用桥。
  4. **买地**：`GET /city/tiles/list?owned=all&limit=1000&features=false`；计算已购 bounds 质心（面积加权）作为中心；候选=未购且 bounds 与任一已购 bounds 正交相邻（x 区间重叠 >10 m 且 z 方向间隙 <1 m，或 z 重叠 >10 m 且 x 间隙 <1 m）；按候选 bounds 中心到质心距离升序；取前 `min(permitsRemaining, tiles_batch, 50)`（`tiles_batch` 默认 4）；实际购买用 `POST /city/tiles/buy?tiles=idx:ver;…`（一次批量）；若桥 409 的 error 含 `not enough money`（资金不足）或 `InsufficientPermits`/许可不足（桥文案 `purchase refused by the game: …`），可把本批数量减半重试至 1；其他错误不重试、记为失败。成功后用返回的 `moneyAfter` 更新现金；若 `moneyAfter < reserve` → 本轮结束后下一轮开头/或立即 `paused_for_reserve` 退出 5。`dry_run` 时只记录将购买的列表。
  5. **存档**：`rnd % checkpoint_every == 0`（默认 3）且非 dry-run → 执行 `save` 动作（name `grow-<run_id>-r<rnd>`，§5.4）；若 `save_unconfirmed` 仅 warning。不调用 `/game/load`。
  6. `sleep`（仅当还有下一轮且未 STOP）；STOP/信号在轮间检查 → `cancelled` 退出 7。`--dry-run`：零 POST；快照读取仍做；输出将做动作与推荐；**即使资金低于 reserve 也不中止**（只在输出标记 `would_pause_reserve:true`），退出 0。
- 退出码：全部轮完成 → `done` 0；被阻塞 → 4；reserve → 5；动作失败（关键动作，如 tile.buy 返回非资金类错误或 zoneall 熔断）→ `failed` 6；取消 → 7；dry-run 0。每轮独立证据文件 + `events.jsonl` 记录 `grow.round.start/end`。

#### 5.6.7 `python -m cs2_helpers.zoneall --workdir DIR [--types name1,name2] [--profile FILE] [--passes 1] [--bins-m 150] [--min-free-cells 12] [--max-fields 10] [--max-ops 400] [--max-consecutive-fails 20] [--busy-timeout-s 120] [--overwrite] [--dry-run] [--json]`

- 取 `/city/zoning/cells` 一次/每 pass；`free = [c for c in cells if c[2]==-1 and c[3]==0]`；完全不看 `zone!=-1` 或 `occupied==1` 的格。按 `(floor(x/bins_m), floor(z/bins_m))` 分桶，只保留桶内空闲格 ≥ `min-free-cells` 的桶，按空闲数降序，取前 `max-fields` 个（`0`=不限）。每桶按 z 行分组，把连续 x（步长 8 m）的空闲格并成 run；每个 run 生成矩形 `[min_x-4, max_x+4] × [z-4, z+4]`（相邻行 x 范围相同的 run 可再纵向合并）。边界正好落在空闲格心与非空闲格心的中点：k 个连续格宽 `k*8 m`，单格也是 8 m，满足桥“每边 ≥8 m”的下限（`Zoning.cs:190-193`），又不把别的格心纳入矩形；配合 `overwrite=false` 双保险。矩形数超过 `max-ops` 预算则本 pass 停止（剩余下轮）。`--types` 必填其一或 `--profile` 含 `zones` 映射；类型按桶序号轮转（第 k 个桶用 `types[k % len(types)]`），每个桶只用一种类型；解析后的类型名必须来自 `/zones` 且未锁定，否则启动退出 2/3。**所有步 `overwrite=false`**（除非显式 `--overwrite`，不推荐）。发送 `POST /build/zone?zone=<name>&x1=&z1=&x2=&z2=&overwrite=false`。
- 失败处理：忙→等待（同 runsteps，有界，超时 `blocked(tool_busy)` 退出 4）；400/409 校验失败且矩形任一边 >16 m → 四等分（递归至边长 ≤16 m 或 8 m 单格），子矩形照常 `overwrite=false`；连续失败 ≥20 → 熔断，state `failed` 退出 6；`ops>=20 且 ok/ops<0.5` 亦熔断。每完成 10 个桶或 20 次 ops 写一次中途 `status.json`（`state:"running"`）。`--dry-run` 只出计划（`plan/zoneall-plan.json`）与统计，零 POST，退出 0。未熔断时：`ops==0` 或全部尝试完成且 `failed==0` → `done` 退出 0；有失败矩形（`failed>0`）→ `failed` 退出 6 并列出失败矩形。状态 schema 同 §5.5，`tool_specific={"passes_done":..,"rects_ok":..,"rects_failed":..,"fields_done":..}`。

#### 5.6.8 `python -m cs2_helpers.autopilot --workdir DIR [--queue queue.json] [--build-threshold 400000] [--reserve 250000] [--chunk 20] [--pause 150] [--grow-every 2] [--grow-mode full|light] [--tiles-every 3] [--checkpoint-every 8] [--busy-cooldown-s 120] [--busy-timeout-s 120] [--speed 4|keep] [--profile FILE] [--road "Medium Road"] [--max-rounds 0] [--dry-run] [--json]`
（`--speed` 默认 `keep`；数字才由 autopilot/grow 调 `/sim/control`。）

`add` 子命令：`python -m cs2_helpers.autopilot --workdir DIR --queue queue.json add <file.json>`（校验步骤 schema 后原子追加到 queue.json；不改 `queue.pos`；退出 0/2）。

- 启动：获取 `<workdir>/.lock`；写初始 status（`tool:"autopilot"`, `tool_specific.phase="starting"`）。`queue.json` 不存在则视为空队列 `[]`；`queue.pos` 缺省 0。`--chunk` 1–100；`--pause` ≥0 秒；`--grow-every` ≥1；`--max-rounds 0` 无限直到 STOP。
- 主循环（`round=1..`）：若 STOP → 退出 7。
  1. `checkpoint-every>0 and round%checkpoint-every==0`：`save`（name `auto-r<round>`），等 8 s，记录；`--speed` 数字则之后重新 `POST /sim/control?speed=4`。
  2. `round%grow-every==0`：`phase="grow"` → 调用 `grow.run_round(rounds=1, ...)` 共享 workdir（继承 autopilot 的 `--reserve/--profile/--speed/--dry-run`），写 `rounds/auto-r<round>.json`；若 grow 返回 reserve → 整个 autopilot 以 `paused_for_reserve` 退出 5；blocked → 退出 4；failed → 记事件并继续或退出 6（约定：退出 6）。
  3. `tiles-every>0 and round%tiles-every==1`（即首次为 round 1）：`phase="tiles"` → 读 `/city/tiles/list?owned=owned`；对每个已购且有 `bounds` 的地块，检查是否已有道路中点落在内缩 `bounds` 内（缩 15 m）且数量 ≥4（简化版 `initial_done`）；未做过的地块用 `gridplan` 同逻辑生成内缩 15 m 的 150 m 网格（道路名取 `--road` 或 profile `roads.grid`，默认须提供；若缺失则警告且跳过）；新步骤插入 `queue[pos:]` 之前，按步骤中点距当前已购地块质心距离升序；把已处理地块键 `f"{minX:.0f},{minZ:.0f}"` 存 `<workdir>/tiles_done.json`（原子写）。`--dry-run` 只记计划。
  4. `phase="build"`：读 `/city/overview.money`；若 `money > build-threshold` 且 `pos < len(queue)`：取 `chunk=queue[pos:pos+chunk_size]` 调 `runsteps` 的 chunk 执行器（写 `<workdir>/build/status.json`、`build/events.jsonl`；返回结构化 `{processed, next_pos, counts, blocked}`）。若 blocked: `outcome_uncertain` → autopilot 置 blocked 同 kind 退出 4；`tool_busy` → 置 `waiting_busy`，冷却 `busy_cooldown_s`（每 5 s 检查 STOP）内不发任何桥命令，然后继续下一轮（同一 pos 下次重试）；若 blocked 来自 `tool_busy` 且 autopilot 复测工具仍非 Idle 可退出 4（不无限等）。成功则 `pos = next_pos`，原子写 `queue.pos`，更新 `last_result`；若 chunk 内有 failed：记事件并以 `failed` 退出 6（避免自动驾驶在坏几何上打转）。
  5. `phase="pause"`：若 STOP → 7；`status.message = "pause without bridge commands until <time>"`；睡 `pause` 秒（每 5 s 检查 STOP）；`--dry-run` 不睡（直接下一轮，受 max-rounds 限制）。
  6. `--max-rounds>0` 到数即 `done` 退出 0；无限模式仅 STOP/SIGINT 退出 7。
- 不解析文本日志；build chunk 与 grow 轮以进程内函数调用执行（`runsteps.run_chunk()`、`grow.run_round()`），直接合并返回的结构化结果。`--speed keep` 时 autopilot/grow 都不发 `/sim/control`（用户自己按着速度）；`--speed 4` 时只在每轮 grow 前与 checkpoint 后各发一次，且出现 `forcedPause=="popup"` 时走 grow 的弹窗逻辑。

### 5.7 grow 决策表与 profile

`profiles/example.json`（值必须替换为本存档 `/zones` 返回的真实名字；示例含证据里出现过的名字仅作格式演示，**不得当成默认硬编码**）：

```json
{
  "schema": "cs2-helpers/profile-v1",
  "zones": {
    "res_low": "EU Residential Low",
    "res_med": "EU Residential Medium",
    "res_high": "",
    "mixed": "EU Residential Mixed Old Town",
    "com_low": "EU Commercial Low",
    "com_high": "CCP6 Commercial Low",
    "office": "Office Low",
    "industry": "Industrial Manufacturing"
  },
  "services": {
    "post": "", "clinic": "", "elem": "", "high": "", "park": "", "police": "", "fire": "", "pump": "", "outlet": ""
  },
  "water": { "pump_sites": [], "outlet_sites": [] },
  "roads": { "grid": "Medium Road" }
}
```

解析（`prefabs.py`）：读 `/zones` 建 `{name: {areaType, office, locked}}`；对 profile 每个非空逻辑名要求精确存在（大小写不敏感匹配一次）且 `locked==false`，否则该逻辑键标记 `disabled` 并写入 `warnings[]`（不猜、不模糊匹配、不 fallback 数值 ID）；`services.*` 对 `/prefabs?category=building&query=<name>&limit=200` 精确匹配 `name` 且 `locked==false` 再 `/prefabs/info` 校验 `type`/`constructionCost`。所有解析结果写入每轮 JSON 的 `profile_resolved`。

**分区选择（纯函数 `choose_zone_types(demand, labor, resolved, thresholds)`）**

- 输入：`res = residential.buildingDemand`（`lowDensity/mediumDensity/highDensity`）、`com = commercial.buildingDemand`、`ind = industrial.buildingDemand`、`off = office.buildingDemand`、`unemp = labor.unemploymentRate`（百分数）。
- 阈值：`T=30`（0–255 刻度；`--demand-threshold` 可调）；`unemp > 10.0` 为 jobs 模式（与上游一致）。
- jobs 模式：`types=[]`；`ind>T → +industry`；`off>T → +office`（若 profile 另有 `office_low` 可选加）；`com>T → +com_high,+com_low`（有则加，缺则跳过）；`res.highDensity>T → +res_high`；`res.mediumDensity>T → +res_med`；`res.lowDensity>T → +mixed`；若为空则回退 `[com_low, res_med]`（存在的键）。
- 正常模式：`types=[]`；`res.highDensity>T → +res_high`；`res.mediumDensity>T → +res_med`；`off>T → +office`；`com>T → +com_high,+com_low`；`ind>T → +industry`；`res.lowDensity>T → +mixed,+res_low`；若为空回退 `[res_med, com_low]`。
- 只保留 `resolved` 中可用（存在、未锁定）的逻辑键；去重保序；输出逻辑键列表；若最终为空 → 不分区并 warning。`companyDemand` 只记录在快照，不参与阈值。
- 说明：该表直接翻译上游 `zone_free`（`grow.py:96-130`）到我们的字段，阈值行为未经实机验证（上游亦未实战验证）；首轮用 `--dry-run` 检查选型后再实跑。

**水/污水（纯函数 `water_advice(services)`）**

- `fresh_cap=freshCapacity, fresh_use=freshConsumption, sew_cap=sewageCapacity, sew_use=sewageConsumption`。
- `fresh_util = fresh_use/fresh_cap if fresh_cap>0 else None`；`sew_util = sew_use/sew_cap if sew_cap>0 else None`。
- `fresh_cap<=0` → 告警 `water_capacity_zero`（建议人工检查，不自动建）；`fresh_util is not None and fresh_util>=0.80` → `recommendation add_pump`；`sew_cap<=0` → 告警 `sewage_capacity_zero`；`sew_util>=0.80` → `recommendation add_outlet`；`fresh_use > fresh_cap` 或 `sew_use > sew_cap` → 告警 `shortage_suspected`。记录比率，不推断污染或流向。自动动作仅按 §5.6.6 第 2 步的严格条件。
- 幸福/服务建议：从 `/city/notifications.countsByType` 映射：类型含 `Mail`/`Post` → 邮递；含 `Healthcare`/`Hospital`/`Clinic`/`Sickness`/`Deathcare` → 医疗；含 `Education`/`School`/`Student` → 教育；含 `Crime`/`Police` → 治安；含 `Fire` → 消防；含 `Garbage`/`Waste` → 垃圾；含 `Park`/`Leisure`/`Entertainment` → 休闲；含 `Water`/`Sewage`/`Pipeline` → 水务；含 `Electricity`/`Power` → 电力；含 `Traffic` → 交通。每类给出计数、涉及目标实体（前 5 个）与对应服务预算（`/city/service-budgets` 名称子串匹配）与效率。仅输出建议，不自动放置。此映射是启发式，字段名/通知类型集合需首轮 live 日志核对后再固化。

### 5.8 测试契约（P0 必须全绿，且不依赖游戏）

`helpers/tests/fake_bridge.py`：`http.server.ThreadingHTTPServer` 监听 `127.0.0.1:0`，记录每个请求 `(method, path, query, headers)`；用脚本化响应表按 `(method, path)` 返回预设的 `(status, json)` 或异常；支持“第一次 409 忙、第二次 200”与“第一次 409 validation、后续 200”的序列；提供 `GET /__requests` 给测试断言。单测用 `unittest`，运行 `python -m unittest discover -s tests -v`（在 `helpers/` 下），不写真实桥地址（可用 `--dry-run` 防误触，但测试一律指向假桥）。

必须覆盖：

1. **schema 校验**：未知 action、缺 params、缺必填、坏坐标（字符串/NaN）、重复 id、`zone.rect` 带 `zone=None` 却无 `overwrite:true` → 进程退出 2 且假桥收到零请求。
2. **方法/编码**：每个动作发出的 HTTP method 与路径符合 §5.4 表；所有变更走 POST；`prefab` 含空格/`&` 正确编码；未设 `CS2MCP_TOKEN` 不带 token 头，设了则带 `X-CS2MCP-Token` 且不出现在 status/events 文本中；不发 Origin。
3. **happy path + 游标**：4 步队列全成功 → exit 0，`status.state=="done"`，`cursor.next_index==4`，`queue.pos=="4"`，`counts.complete==4`；每步后 `status.json` 可被 `json.loads` 解析；`events.jsonl` 每行合法。
4. **续跑**：预置 `queue.pos=2` 与对应 `status.json` → 只发送第 3、4 步请求（假桥请求记录断言前两步 0 次）；`--from 3` 同理。
5. **忙碌等待**：`road.connect` 第一次 409 `{"error":"another build operation is in progress, retry shortly"}`，`/build/tools/status` 第一次返回某工具 `stage:"CreateDefinitions"`、第二次全 `Idle` → 记录 `waiting_busy` 事件、重发同一步成功，exit 0；若 tools 一直非 Idle 超过 `--busy-timeout-s 0.2`（测试允许小数）→ exit 4，`blocked.kind=="tool_busy"`，游标仍指向该步；再次运行（假桥恢复 Idle）自动重试该步成功。
6. **不确定不重放**：`road.connect` 返回 503 `{"error":"simulation thread did not respond…"}`（或 socket 断开）→ exit 4，`last_result.outcome=="unverified"`，`blocked.kind=="outcome_uncertain"`，该写请求仅发出 1 次；直接再运行 → exit 4 且新进程发出 **0** 个请求；`--from 0` 才重发。`tile.buy` 同理。
7. **长路拆段**：规划长 320 m 的 `road.connect`，第一次 409 `operation blocked by game validation (overlap…)` → 发出 3 个等分（约 106.7 m）子请求均 200 → exit 0，父步 `outcome=="complete"`、`detail=="split:3"`，事件含 `step.split`；若第 2 子段 409 validation → 父步 `outcome=="split"`、`detail=="1/3"`、`counts.failed==1`、exit 6；若第 2 子段返回 503 → `blocked(outcome_uncertain)`、exit 4、不继续第 3 子段。
8. **不拆的场景**：长 100 m 路校验失败不拆，直接 failed；`zone.rect` 收到 validation 409（边长 200 m）→ failed，不走道路拆段；`is_locked` 409 → failed 不重试。
9. **现金底线**：overview 返回 `money=200000`，`--reserve 250000` → exit 5、`state=="paused_for_reserve"`、后续步骤零请求；`tile.buy` 成功后 `moneyAfter=240000 < reserve` → 下一步之前暂停 exit 5，`cursor.next_index` 指向尚未执行的下一步；把 reserve 降到 200000 可续跑。
10. **zone.overwrite**：`zone.rect` 缺省时请求查询串含 `overwrite=false`；仅 `overwrite:true` 时才为 true；`zone=None` 且无 `overwrite:true` 的步骤在启动校验即退出 2、零请求。
11. **STOP 与信号**：步骤 1 成功后测试在步骤间 touch `STOP`（可在假桥响应钩子里写）→ 步骤 2 未发出，exit 7，`state=="cancelled"`，游标指向步骤 2；SIGINT 发往子进程后退出 7 而非 130/异常栈。
12. **分地块熔断**：同一 625 m 桶 3 条 road 连续 validation 失败 → 第 4 条同桶被 `skipped` 且假桥无该请求；另一桶不受影响。
13. **`grid.build` 轮询**：POST 返回 `{"jobId":7,"state":"queued"}`；status 依次 `queued→running→zoning→done` → exit 0，`status.job.id==7`，`counts.complete==1`；序列改为 `failed` → 步骤 failed exit 6；轮询期间 touch STOP → 发出 `POST /build/grid/cancel?id=7` → exit 7；status 轮询超时（`timeout_s` 很小）→ exit 4 `blocked.kind=="outcome_uncertain"`。
14. **`sim.run` 步骤**：`/state` 序列 `paused:false targetFrame=100` → `paused:true frameIndex=120` → complete；`forcedPause:"popup"` → exit 4 `blocked.kind=="popup"`。
15. **`save`**：POST 200 `{"saving":true}`；`/game/saves` 第一次不含该名、第二次含 → complete detail `save_confirmed`（用 `--save-confirm-wait-s 0.2` 之类可注入的短等待，避免测试等 8+12 秒；这些等待做成模块常量并允许 CLI/环境覆盖，生产默认 8/12）；不含 → complete detail `save_unconfirmed` 且有 warn 事件。
16. **`simstep`**：假桥模拟 running 数秒后 paused → exit 0 并读到摘要；`/city/overview.money` 低 → 发出 `/sim/run?cancel=true` 并 exit 5；`/state` 永不 paused → 超时发 cancel exit 4 `sim_timeout`。
17. **`zoneall`**：cells 含 `zone=-1,occupied=0`（free）、`zone=-1,occupied=1`、`zone=2,occupied=0` 三类混合；只有 free 参与矩形；发出的 `/build/zone` 全带 `overwrite=false`；某矩形 409 validation 且边长 150 m → 拆四象限子请求（每边 75 m）并在全成功时计入 ok；连续 20 个失败 → exit 6 熔断；`--dry-run` 零请求退出 0。
18. **grow 纯函数/集成**：`choose_zone_types` 表驱动用例（正常/jobs/空需求回退/缺 profile 键/失业率恰好 10.0 不算 jobs）；`water_advice` 阈值 0.80 边界；相邻地块投影与排序；`--dry-run` 全程零 POST 且生成 `rounds/round-0001.json`；全流程假桥下 `tile.buy` 请求的 `tiles` 值正确（`idx:ver;…`）；money 低于 reserve → exit 5。
19. **autopilot**：假桥 + 临时 workdir，`--chunk 2 --pause 0 --grow-every 2 --tiles-every 0 --max-rounds 4 --build-threshold 0 --queue` 4 步 → 断言顺序为 grow→(build 2 步)→grow→(build 2 步)，`queue.pos==4`，最终 exit 0；`add` 子命令追加并通过 schema 校验；第二个写进程启动 → exit 4 且不发送写请求；STOP 在 pause 中生效 → exit 7。
20. **mapscan**：假桥固定小样本（5×5 terrain, 2 条 road 含 1 条 Highway, 3 个 zone cells）→ ASCII 逐字符断言（含 `~ H + # .` 各至少一个）；`--all` 与默认 owned 范围差异；全程仅 GET；`warnings` 含故意触发的 truncation。
21. **gridplan**：3×3、block 150、max-segment 600 → E-W 4 条整段（450 m 各 1 步）+ N-S 4 条各 1 段（450 ≤600）共 8 步；6×6 block 150、max-segment 600 → E-W 7 条（900 m 各拆 2 段=14）+ N-S 7 条（900 各拆 2 段=14）共 28 步；坐标方向与 id 唯一；`--validate` 用假桥 `/prefabs` 返回名字含空格可匹配；未知路名 exit 3。
22. **只读性审计**：整套 P0 单测结束后统计假桥收到的请求：所有 `GET` 工具（doctor/mapscan）零 POST；`gridplan` 默认模式零请求。

**实机冒烟（不进 CI，人工值守，备份存档后）**：`CS2_BRIDGE_URL=http://127.0.0.1:8642 python -m cs2_helpers.doctor`；`mapscan` 只读并人工核对 ASCII 与游戏小地图；在一张一次性备份档上用 `gridplan` 生成 2×2 小块，先逐条手动 `dryRun`（`/build/road/connect?...&dryRun=true`）再 `runsteps` 真实建 3 步并 `save`；检查 `status.json`/`events.jsonl`；异常立即停在 `blocked`，不带病续跑。

---

## 6. 风险登记与待确认项

| # | 风险 / 待确认 | 证据 | 缓解 |
|---|---|---|---|
| R1 | 把上游 helper 代码/命令名直接搬来不可运行且会带入缺陷 | 上游依赖 `bridge-local.ps1` 与 `prefabIndex/start/end/maxCost/get_operation/get_city_diagnostics` 等我们不存在的协议 | 按 §5 重写；MIT 片段若复用必须登记 |
| R2 | 许可证污染 | Agent Bridge `license:null`；助手 MIT；我们 MIT + 桥 Apache-2.0 | 不复制 FTPAiYT 任何内容；助手代码全部原创；`THIRD_PARTY_NOTICES.md` 审计 |
| R3 | 10 s 超时造成“以为失败其实已生效” | `HttpBridgeServer.cs:22,145-148`；写操作由工具帧完成 | `BridgeUncertain` → `outcome_uncertain` 停、不重放；续跑需 `--from`；写后核对只读状态 |
| R4 | 无 `maxCost` 导致单步超支，只靠 reserve 扣后复核 | 桥源码无 `maxCost`；`/city/tiles/buy` 由游戏定价并在资金不足时拒绝 | 每步前查钱、购地后查 `moneyAfter`、默认 reserve 25 万、`tile.buy` 小批量；P2 给桥加 `maxCost` |
| R5 | `/build/zone` 默认覆盖已有区划（与上游相反） | `Zoning.cs:195-207` | runner 默认强制 `overwrite=false`；zoneall 只针对 `zone==-1 && occupied==0`；`zone=None` 需显式 flag |
| R6 | 大城市列表截断：`/city/buildings` 500、`/prefabs` 200、`/city/roads` 500，均无分页；`/city/zoning/cells` 全量 | `Build.cs:152,232,469`、`ZoneCells.cs:17-90` | P1 补分页/过滤；P0 mapscan 用路图分片采样并记录 truncation；grow 住宅聚类在补端点前不得依赖 `/city/buildings` 全量 |
| R7 | 缺 `happinessFactors`、水务设施清单、找址/报价、水流方向 | §4.3 | P1 桥只读补丁；grow 首版保守：默认只分区/买地/存档，水与服务仅建议或需显式配置候选位 + dryRun 验证 |
| R8 | 只有 toggle/flatten 与基线读接口有仓库内实测记录；`/build/grid`、`/city/tiles/buy`、`/city/road-graph`、`/city/terrain`（除 flatten 回读）等新路线在本文档口径下是源码核实 | `README.md:39-73`、`interface-test-2026-12-21.md`、`evidence/before/*` | P0 假桥全覆盖；P1 实机前 dryRun/只读冒烟；实践记录写入 `PLAYBOOK-CS2MCP.md` 与 evidence |
| R9 | 游戏补丁（1.7.x→更高）会破坏依赖内部符号的桥 fork；桥 watchdog 只能做工具层自愈，游戏线程级挂起无解 | `BridgeToolWatchdogSystem` 存在；`interface-test` 记录 1.7.0f1；上游也锁定 1.6.2f1 | 每次游戏更新先跑 `doctor` + 最小写冒烟；helper 任何 `blocked` 都不循环重试；保留原生存档恢复路径 |
| R10 | 文档/元数据漂移误导实现者（csproj Version 0.4.0 vs Mod.Version 0.9.0；bridge-api-notes 过期；404 文案滞后；上游 PLAYBOOK 与 grow.py prefab 不一致） | §2.3、§3.7 | 以代码+`/ping` 为准；本文列出差异；后续文档任务统一修正 |
| R11 | `grow.py` 上游未实战验证，我们的 grow 阈值/通知映射同样是假设 | `PLAYBOOK.md:31`、§5.7 | 默认 `--dry-run` 先看选型；首轮实跑限 `rounds=1 --mode light` 或 `full` 仅分区/买地，有人值守并先存档 |
| R12 | 单写者竞争：grow/zoneall/autopilot 多进程同时发命令会让桥 409 连发，甚至重现上游 `construction_busy` 类挂起 | 上游 autopilot 注释“一个进程所以互不干扰”；其 README 警告永不硬杀 | `<workdir>/.lock` 互斥；autopilot 内部串行调用；跨 workdir 调用同一桥仍是人为约定（可在 README 强调“每座城同时只开一个写 workdir”） |

**最先该做的三件事（给排期者）**：① P0-1/P0-4 的 `bridge.py`+`store.py`+`runsteps.py` 与假桥测试（可靠性地基，全部离线）；② P0-2/P0-3 的 `mapscan`、`gridplan`（立即能用于真实存档只读侦察与规划）；③ P1-5 的桥只读诊断/分页补丁 + P1-1/P1-2 的 profile/`zoneall`，之后 grow 才从“建议”升级到“自动补服务”。
