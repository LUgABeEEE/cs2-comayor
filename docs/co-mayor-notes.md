# 天际线 2 搭档笔记：后台调试法 + 借鉴清单

更新：2026-12-21

## 一、不抢焦点的后台调试法（已实测跑通）

目标：前台 USER 正在玩原神时，把 CS2 放到另一个不可见的 Windows 桌面上跑，只通过本机回环接口调试。

工具都在 `tools/`：

1. `launch_hidden.ps1`：`CreateDesktopW("DSH_CS2_BG")` + `CreateProcessW(lpDesktop=...)`，把进程放到隐藏桌面 `DSH_CS2_BG` 启动，不切桌面、不抢焦点。
   - 先起 Steam（隐藏桌面静默）：`-Exe 'C:\Program Files (x86)\Steam\steam.exe' -ArgLine '-silent -nofriendsui -nochatui'`
   - 再起游戏：默认参数，另加 `-uiDeveloperMode` → 开启 Gameface CDP `127.0.0.1:9444`
2. 桥接 MOD（已部署 `LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll`，v0.9.0，Apache-2.0 编译自 LancerComet/cities-skylines-2-mcp @ d035511）：
   - `GET http://127.0.0.1:8642/ping`（菜单也能响应）
   - `GET /screenshot?width=1280` 直接拿到游戏当前画面 PNG
   - 状态变更用 `POST`，参数走查询串：暂停 `POST /sim/control?paused=true`；恢复/换速 `speed=0..8`
3. `cdp.mjs`（纯 Node 24，内置 WebSocket，无需 npm 包）：`node cdp.mjs list` / `eval "<js>"` / `file expr.js`
   - 借 AIRI Mayor 的做法：Gameface DOM 无 `innerText`、无 `fetch`、不支持 `:not()`；用 `textContent`
   - 点按钮：找 `button` 或带文案的元素，依次 `dispatchEvent` `mousedown/mouseup/click`（`bubbles:true`）
   - 本次实际点过：「确定」（关 Park Adventures 弹窗）→「载入游戏」→ 存档行「<private-city>…」→ 底部「载入游戏」
   - 注意：主菜单「继续游戏」在隐藏会话里是灰的（点不动）；「载入游戏」→ 选存档 →「载入游戏」可用。
4. 跑完后收尾（本次已执行）：`Stop-Process Cities2`、停掉自己起的 steam/steamwebhelper/steamservice、`python C:\opt\elysia-gpu\gpuq.py release --owner dsh-elysia-cs2`。
   - 隐藏实例里只读 + 暂停，**没有调用 /game/save**；实测存档 mtime 未变、前台始终是「原神」。

### 踩过的坑

- 只启动 `Cities2.exe` 而不起 Steam → `SteamAPI.Init() failed`，随后 `GameManager.Update` NullReference，进程退出。必须先有 Steam（可藏在同一隐藏桌面）。
- `-screen-fullscreen 0 -screen-width 1280 -screen-height 720` 被存档/设置覆盖：隐藏桌面仍是 2560×1440 全屏窗口（`Gameface viewport 2560×1440`，桥截图按请求宽 1280）。
- 第一次 `launch_hidden.ps1` 的脚本退出后游戏进程仍会继续（desktop 随进程存活），杀进程用 PID。
- `hdesk.exe`（SendInput 小工具）在隐藏桌面没有前台窗口时打不进去键鼠；不推荐，改用 CDP。
- 用 PowerShell 的 `Add-Type` 读前台窗口标量时注意 `$pid` 是只读自动变量，换变量名。
- 本机 npm 11.21.3 安装依赖报 `minipass-flush` 的 `Class extends value undefined`（Node 24 不兼容），mcp-server 没编成；不需要它，直接 HTTP 调桥即可。

## 二、本次只读基线（隐藏实例 · <private-city> · 游戏内 2026-01-08 11:25 暂停）

原始 JSON 在 `evidence/before/*.json`。

- 概览：人口 11,321，幸福度 59，健康 63，资金 1,201,919，XP 28,748；已暂停。
- 需求：住宅需求 77/255（高）；商业/工业/办公见 `city_demand.json`。
- 财政：月收入 1,454,009 / 支出 1,197,437 / 结余 256,572；工业税 712,345 是最大头。
- 税率：住宅/商业/工业/办公全 16%。
- 劳动力：已就业 1,973，**失业率 55.0%**；岗位 2,043（空 36）；受高等教育岗位供给少（highlyEducated 44）→ 典型「低学历人口过多 + 高学历岗位不足」结构。
- 交通：全市流量 78%；333 条取样道路，低于 50% 的 44 条、低于 25% 的 10 条；瓶颈 10 处。
- 通知 20 条：缺电/电线未接（Powerline Not Connected 1、Electricity 1、Pipeline Not Connected 1 等）、Turned Off 3、缺未受教育工人 1、缺受教育工人 1、空气污染 1、污水通知 1、交通瓶颈 3、无路可达 1、建筑升级 4、水通知 1。
- 分区：可分区格 28,805，已划分 21,757；工业制造 6,612 格（占用 3,199 / 空 3,413）、商业低密 3,260 格（占用 1,110 / 空 2,150）…空置已划区很多 → 增长靠补岗位/补服务。
- 服务：电力产 425,117 / 耗 171,920（出口 249,557）；供水能力 107,000 / 用水 63,868；污水能力 100,000 / 63,868。
- 弹窗：无待处理阻断弹窗。

## 三、向优秀项目学什么（我们采用/计划采用的）

| 来源 | 借什么 | 我们怎么用 |
|---|---|---|
| **CS2MCP**（LancerComet，Apache-2.0） | 游戏内桥：TcpListener 只绑 127.0.0.1、请求入队到 UIUpdate 主线程、写操作走游戏原生工具管线/校验、看门狗、构建即部署 | 直接复用其 C# 桥（已部署），不再从零写游戏内层 |
| **AIRI Mayor**（proj-airi/airimayor，Apache-2.0） | ① `-uiDeveloperMode` → Gameface CDP :9444 驱动主菜单（本次后台调试就是学它）② 9 组玩家权限开关；③ 玩家掌控时间，AI 只能“推进后恢复”；④ 写操作前/后证据与回放；⑤ 外部 ACP/MCP 入口；⑥ 游戏内聊天面板与中文文案 | 先用于调试；以后自研时照搬权限模型与“只走原生校验”原则 |
| **CityLife**（Crystalhihihi/cs2-citylife） | 单向阀门：LLM 只做意图解析/文本，不直接改模拟数值；schema 校验 + 分档上限的确定性映射；内容必须锚定城市真实状态 | 以后加“AI 自主行动”时的安全铁律；现在先从“人拍板、AI 调参”做起 |
| **Ghostwriter**（williamlang/city-storytelling-mod） | 每座城一个持久工作区：快照、角色、事件、决策记录；游戏内 React 面板 | 我们以 `cs2-feasibility/baseline` 起步，后续为每座城记规划/改动/复盘（城市档案） |
| **cs2-agent-helpers / Agent Bridge**（Zedas030 / FTPAiYT） | 增长循环打法与踩坑：先补水电/服务缺口→按需求划区→买地→存点→推进时间；教训：先管邮件/失业率、供水 80% 就扩、泵与排污口相距 1km、平衡岗位与人口学历、**永远不要中断进行中的建造工具**、留资金储备 | 作为我们的调优检查清单与操作禁忌 |
| **ai_licia × CS2** | 实时读取城市事件、用语音/文字陪玩反应 | 以后可加“事件播报/吐槽”增强陪伴感 |

## 四、下次开玩的节奏（人出想法，AI 调优）

1. USER：提目标（例：把失业率压下去 / 把西北那片做起来 / 钱花在哪了）。
2. AI：先读数据（overview、demand、labor、taxes、budget、traffic、notifications、zoning），用大白话给 2–3 个方案与推荐，标清代价。
3. USER：点头或说“你看着办”。
4. AI：先存档（`/game/save`）→ 小步改（税率/预算/服务/分区/道路）→ 推进 1–2 小时 → 复核指标 → 汇报变化。
5. 每次只动一个变量组，留回滚点。

## 五、参考

- CS2MCP：https://github.com/LancerComet/cities-skylines-2-mcp（克隆于 `repos/cities-skylines-2-mcp`）
- AIRI Mayor：https://github.com/proj-airi/airimayor（克隆于 `repos/airimayor`，CDP 脚本在 `docs/ops/scripts/2026-08-07-gameface-cdp/`，主菜单点击法在 `docs/ops/2026-08-08-windows-mcp-game-debug-loop.md`）
- CityLife：https://github.com/Crystalhihihi/cs2-citylife
- Ghostwriter：https://github.com/williamlang/city-storytelling-mod
- Agent helpers：https://github.com/Zedas030/cs2-agent-helpers
- ai_licia × CS2：https://www.getailicia.com/post/bring-your-city-to-life-the-ailicia-cities-skylines-ii-integration
