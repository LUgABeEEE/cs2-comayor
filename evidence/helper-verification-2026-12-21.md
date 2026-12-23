# helpers 独立验收证据 · 2026-12-21（t5 / verifier）

> 独立于实现者（t2 `platform-engineer`、t3 `planner-growth-engineer`、t4 `docs-playbook`）的验收记录。
> 本任务**没有修改任何实现代码或文档**；只新增本证据文档、独立端到端验收脚本 [`verify_helpers_e2e.py`](verify_helpers_e2e.py) 与其原始输出 [`helper-verification-e2e-raw.txt`](helper-verification-e2e-raw.txt)。
> 结论：**通过，无 blocker**。离线单测 157/157 通过；独立假桥端到端 142/142 检查通过；未向实时游戏发送任何写请求（实时桥只做了 2 次只读 GET 来判定是否满足 live smoke 条件）。另记录 1 项 Medium 安全缺口（autopilot 对不确定写的普通重跑会重放）与若干 Low/Info 观察项，均不阻断交付，详见 §6。

---

## 1. 环境与版本锚点

| 项 | 值 |
|---|---|
| 日期 / 时区 | 2026-12-21，Asia/Shanghai（UTC+08:00）；验收窗口约 22:48–23:12 |
| 工作目录 | `<repo>` |
| OS | Microsoft Windows 11 专业版（`Microsoft Windows NT 10.0.26300.0`） |
| Python | `python --version` → **Python 3.13.9**（`<user-home>\AppData\Local\Programs\Python\Python313\python.exe`；代码声明 3.10+，无第三方依赖） |
| Git | 基线提交 `688e49d`；验收时工作树已有 t2/t3/t4 的改动（见下），verifier 未改 `helpers/`、`docs/`、`bridge/` |
| 实时桥（仅探测时读取） | `GET /ping` → CS2MCP 0.9.0，`gameMode:"Game"`；`/state` → 城市「<private-city>」，`cityLoaded:true`，`paused:false`，`selectedSpeed:4.0`，`frameIndex:11860168`，`forcedPause:null`；游戏进程 `Cities2`（PID 20228），监听 `127.0.0.1:8642` |
| 实时判定 | **不满足 live smoke 的前置条件（要求已暂停，实际 `paused:false`）→ 按任务说明跳过 live smoke，并在此记录**（详见 §5） |

**被验收文件的 SHA-256（验收结束时）**

| 文件 | SHA-256 |
|---|---|
| `docs/PLAYBOOK.md`（814 行，t4 完成于 23:02:05） | `ec34695899a09e4aad16b5da8c80f2d98f6747c1b7b13a9024cc1490d8059cd3` |
| `README.md` | `728ea9113c5baf5ac22d09b4d1f82829c50c74818718f5483a2a2755d3a258a0` |
| `ROADMAP.md` | `d1dace541423a304d72740a51f275305634d75633800e3cbfd51d699815bdc43` |
| `helpers/README.md` | `56951d974e8b1804afe594540b177be9941509d5352c18ee238b24342ef76132` |
| `helpers/cs2_helpers/bridge.py` | `ee9f20639e31f491c94afb25cf869ce9286675bc274159a2db1a96991e3ff4b1` |
| `helpers/cs2_helpers/store.py` | `168b54fbd4aca1962d9bebad1c982170aa65a10fa718746874f882c6bd493c06` |
| `helpers/cs2_helpers/runsteps.py` | `16f4191acdc1bac3b3cad9508361e96f34dff933c77182a3730ce519481519ca` |
| `helpers/cs2_helpers/simstep.py` | `77bdc0effbb7a765dc9f4b0ca0d7c9213d274f8a4cf086cca36ee71b7967417d` |
| `helpers/cs2_helpers/mapscan.py` | `fd23b534eb1eb581636fbb63175982d0062f4783ad8d006e8addc957b3df3567` |
| `helpers/cs2_helpers/district.py` | `a2567987af4981822cb7871c8654ee64986d0a67c3663b20314b91a0982d0792` |
| `helpers/cs2_helpers/grow.py` | `582562bb738d61e992aac227e590d1fd15029ee72e330357b1beb6cad98ef229` |
| `helpers/cs2_helpers/autopilot.py` | `69614bbcbb52fb7a9121ff4b73ee80318dd7d9f5140b3eb641f1e60455e05cb8` |
| `evidence/verify_helpers_e2e.py`（本任务新增） | `b81245c9dfbf9d3793142b7b4614c5e7a5a2a03ee11596a81fa9cf053625a1cd` |
| `evidence/helper-verification-e2e-raw.txt`（本次最终运行原始输出） | `adbb4dbe2ae9955733527254efc48610027d10962555321fef6927c938ac1361` |

---

## 2. 验收方法与独立性

1. **静态审查**：逐段阅读 `bridge.py`、`store.py`、`cli.py`、`cs2.py`、`runsteps.py`、`simstep.py`、`mapscan.py`、`district.py`、`grow.py`、`autopilot.py`、全部 wrapper 与 `profiles/example.json`；用代码搜索核对 HTTP 写入口（`client.post` / `subprocess` / 文件写入点）与只读模块的请求面。
2. **实现者自带离线测试**：执行 `python -m py_compile` 与 `python -m unittest discover -s helpers\tests -v`（未改测试、未改实现）。
3. **独立端到端验收**（本任务新写）：[`verify_helpers_e2e.py`](verify_helpers_e2e.py) **不导入 `helpers/tests` 或 `cs2_helpers` 的任何代码**，自带一个独立实现的脚本化回环假桥（`ThreadingHTTPServer` 绑定 `127.0.0.1:0`，逐请求记录 method/path/query/headers/body 长度，可回放状态码、丢弃连接、畸形 200），把 `helpers/*.py` 当作真实子进程启动并设置 `--bridge-url http://127.0.0.1:<ephemeral>`，检查退出码、stdout/stderr、HTTP 流量、`status.json`/`events.jsonl`/`run.log`/`.queue.pos`/文件树。共 35 个场景（RS/SS/MS/DS/GR/AP）。
4. **只读 live 探测**：只用 Python `http.client` 对 `127.0.0.1:8642` 发 `GET /ping`、`GET /state` 判定状态；因 `paused:false` 未执行任何 live 工具运行（未运行 live mapscan / runsteps / grow / autopilot）。
5. **文档核对**：用真实 argparse 解析器导出 8 个 CLI + `simstep` 模块的全部选项与默认值，程序化比对 `docs/PLAYBOOK.md`、`README.md`、`ROADMAP.md`、`helpers/README.md` 中出现的 CLI 参数；人工逐节比对默认值、语义与示例命令；对 PLAYBOOK §2 的桥端点参数做了抽样对照源码（非逐条重做 t1 的 93 路由表）。

> 复现：`python evidence\verify_helpers_e2e.py`（约 30 秒，退出码 0 = 全部检查通过；`--keep` 保留临时 workdir；`--only RS-06` 只跑某场景）。脚本不含任何对 `127.0.0.1:8642` 的访问。

---

## 3. 执行命令与结果

### 3.1 语法编译

```powershell
cd "<repo>"
python -m py_compile helpers\cs2.py helpers\cs2_helpers\__init__.py helpers\cs2_helpers\bridge.py helpers\cs2_helpers\store.py helpers\cs2_helpers\cli.py helpers\cs2_helpers\runsteps.py helpers\cs2_helpers\simstep.py helpers\cs2_helpers\gridplan.py helpers\cs2_helpers\mapscan.py helpers\cs2_helpers\district.py helpers\cs2_helpers\grow.py helpers\cs2_helpers\autopilot.py helpers\runsteps.py helpers\sim.py helpers\mapscan.py helpers\district.py helpers\gridplan.py helpers\grow.py helpers\autopilot.py helpers\tests\fake_bridge.py helpers\tests\test_core.py helpers\tests\test_growth.py
```

结果：**exit 0，无输出**（22 个文件：包 12 + wrapper 7 + 测试 3；`helpers/__init__.py` 仅版本/docstring，不在此次显式列表，但 unittest 导入时已解析）。验收结束已清理 `py_compile`/unittest 产生的 `__pycache__`，未留下生成物。

### 3.2 实现者离线测试（fake bridge）

```powershell
python -m unittest discover -s helpers\tests -v
```

结果：**exit 0；`Ran 157 tests in 62.125s` / `OK`**；逐条统计 `... ok` = **157** 条（`test_core.py` 95 条 + `test_growth.py` 62 条），0 FAIL / 0 ERROR / 0 skip。
离线性核对：`grep` 测试源码确认只有：对 `http://127.0.0.1:8642` 的 URL 规范化字符串断言（不发请求）、一个“死端口”子进程测试（`bind(("127.0.0.1", 0))` 取端口后关闭）、一个非法主机 `http://192.168.1.9:8642` 应在建客户端前被拒（exit 2）；所有真实请求都打向 `fake_bridge.FakeBridge` 的临时端口。测试进程没有访问实时桥。

### 3.3 独立端到端验收（自写假桥 + 真实子进程）

```powershell
python -B evidence\verify_helpers_e2e.py
```

结果（最终一次运行，原始输出见 [`helper-verification-e2e-raw.txt`](helper-verification-e2e-raw.txt)）：**exit 0；`checks: 142 total, 142 passed, 0 failed`；`observations: 2`**；耗时 29.5 s。这是独立假桥的第二次完整运行（首次 142/142 亦全绿；期间只修正了验收脚本自身的几处错误预期和一行输出路径脱敏，随后重复全绿）。

| 场景前缀 | 主题 | 检查数（通过/失败） |
|---|---|---|
| RS-01…RS-13 | `runsteps`（校验、dry-run、全动作、现金、忙等、拆段、不确定、续跑、STOP/信号、锁） | 73 / 0 |
| SS-01…SS-07 | `sim.py` / `simstep`（成功+摘要、现金地板、弹窗、超时、STOP、503、参数校验） | 16 / 0 |
| MS-01…MS-02 | `mapscan` 只读/输出/图例/警告路径/用法 | 9 / 0 |
| DS-01…DS-02 | `district` / `gridplan` 离线规划 → runsteps 接受并执行；只读 | 7 / 0 |
| GR-01…GR-09 | `grow` 默认 dry-run、安全门、`--apply` 写闸门、区划/买地、不确定写、CLI 校验探针 | 24 / 0 |
| AP-01…AP-04 | `autopilot` 默认 dry-run、`--apply` 分块推进与续跑、`add`、参数校验、不确定写重跑探针 | 13 / 0 |
| **合计** | 35 个场景 | **142 / 0** |

**各场景关键证据（均为脚本断言、假桥记录的真实 HTTP 流量）**

- **RS-01 schema 拒绝**：未知参数键 → exit 2，假桥收到 **0** 个请求，未建 workdir/lock/status，stderr 指名 `bogus`。
- **RS-02 `--dry-run`**：exit 0；假桥只收到 `GET /ping`、`GET /state`；`plan-v1` 两步映射到 `POST /build/road/connect`、`POST /build/zone`；传入的 workdir 路径**根本没有被创建**。
- **RS-03 12 个 action 中的 10 个全链路**（road.connect、zone.rect、tile.buy、toggle、place.building、demolish、place.roadside、grid.build、sim.run、save；共 10 步一顿跑完；余下 `road.build` 在 RS-09 覆盖，`place.shoreline` 未在独立 E2E 下发写请求、仅由实现者单测与静态审阅覆盖）：exit 0；`stdout(--json) == status.json`；`state=done`，`counts={complete:10,failed:0,...}`；POST 序列与 10 条期望路径完全一致；**每个 POST 的 body 长度均为 0**，query 参数逐个断言（含 `overwrite=false`、`tiles=3:1;4:1`、`enabled=false`、grid/sim 的 runner-only 参数 `poll_s/timeout_s` 未泄漏到 query、`snap/e1/e2` 等）；`grid.build` 轮询 `running→done`、`sim.run` 轮询到 `paused && frame>=target`、`save` 确认 `save_confirmed`；`events.jsonl` 27 行全部合法 JSON 且含 `ts/run_id/tool/event`，事件覆盖 `lock.acquired/run.start/preflight/step.start/step.end/job.submitted/run.end`；`run.log` 行首 `HH:MM:SS`；`queue.pos=10`；`/city/overview` 至少每步一次（≥10）；无 `*.tmp` 残留、`.lock` 已释放；**token 只出现在 `X-CS2MCP-Token` 头**（`/ping` 不带，其余全带），未出现在 stdout/stderr/status/events/run.log；无 `Origin/Referer`；写路由集合与预期完全一致（未碰 `/game/load`、`/sim/control`、`/ui/popups/dismiss`）。
- **RS-04 现金预检 + 续跑**：money 200000 < reserve 250000 → exit 5、`state=paused_for_reserve`、**0 POST**、`cash{money:200000,reserve:250000,floor_ok:false}`、`cursor.next_index=0`、`queue.pos=0`、事件 `cash.pause`；只 GET 了 ping/state/overview。补到 400000 后普通重跑 → exit 0、complete=2、POST 依次 `tile.buy → road.connect`。`--cash-reserve` 别名生效（大额阈值 → exit 5 且无 POST）。
- **RS-05 tile.buy 的 `moneyAfter`**：tile.buy 返回 `moneyAfter=240000 < 250000` → 该步完成并记录 `cash.money=240000, floor_ok=false`，**下一步**预检暂停 exit 5；唯一 POST 是 `/city/tiles/buy`，后续道路未发，`cursor.next_index=1`、`queue.pos=1`、`counts.complete=1`。
- **RS-06 忙等重试**：首个 POST 收到真实桥措辞 `409 another build operation is in progress, retry shortly` → 解析 `busy.wait/waiting_busy`；轮询 `/build/tools/status` 两次（先 `Busy` 后 `Idle`）→ **同一请求同 query 重发**成功；exit 0、complete=1、`step.retry_busy` 事件在 `step.end` 之前、最终 `blocked=null`。
- **RS-07 忙等超时与退避**：工具持续 Busy，`--busy-timeout-s 0.5 --busy-poll-s 0.05` → 0.5 s 量级内 exit 4、`state=blocked`、`blocked.kind=tool_busy`、cursor/queue.pos 不动（0）、complete=0；工具恢复后**普通重跑**从 0 续跑完成。`--busy-timeout-s 0` → 单次 POST 后立即 exit 4，**不轮询** `/build/tools/status`。
- **RS-08 长路拆段成功**：400 m `road.connect` 被校验拒绝后拆 `ceil(400/150)=3` 段，子段长 133.333/133.334/133.333 m 均 ≤150 且首尾相接覆盖 0→400；保留 `prefab/snap/e1/e2/force`、丢弃 `cx/cz`；POST 数 4（1 次父 + 3 子）；`detail="split:3"`、`counts.complete=1`、`counts.failed=0`、事件 `step.split(parts=3)` 与 `long1.s1..s3` 子步事件。
- **RS-09 部分拆段/边界**：`road.build` 500 m → 4 段；前两段成功、第 3 段被拒即停（**不发第 4 段**），父步 `outcome=split, detail="2/4"`、`counts.failed+=1`、exit 6；子步事件 outcomes `["complete","complete","failed"]`；非 critical 时游标前进、后续短步照常执行一次并成功（最终 complete=1 failed=1）。`critical:true` 时第一段子段被拒即中止（exit 6、只发父+1 子、second step 从未发送、cursor=1）。`split_on_fail:false` 与长度恰为 150 m（不 >150）都不拆段、各只发一次并被判 failed。
- **RS-10 不确定写与拒绝重放**：`POST /build/zone` 返回 503 → exit 4、`state=blocked`、`blocked.kind=outcome_uncertain`、`last_result.outcome=unverified`、`counts.unverified=1`、zone 只发 1 次、下一步未发、cursor/queue.pos=0。**普通重跑**：exit 4、**新增 HTTP 请求 0 个**、`status.json` 逐字节不变、stderr 含 “refusing to resume automatically”。`--from 1` 跳过 → exit 0 只跑道路；`--from 0`（人工核对后决定重放）→ 两步完成、POST 总数 4。另：tile.buy 的 **连接被丢弃（DROP）** 与 toggle 的 **200 但 body 非 JSON** 同样分别 → exit 4 `outcome_uncertain`/`unverified`，各只发 1 次 POST，普通重跑被拒且 0 新 POST。
- **RS-11 队列变更与崩溃在途**：改队列文件后普通重跑 → exit 2、`sha256 mismatch`、0 新请求、旧 `status.json` 未动；`--from 1` 显式续跑成功并记 `queue.changed` warn 事件。伪造 `tool=runsteps,state=running,in_flight_index=1` 的崩溃状态 → 普通重跑 exit 4（0 请求，消息指明 in-flight 步 id `r2`）；`--from 1` 后才执行该步。
- **RS-12 STOP / 信号**：预置 `STOP` 文件 → exit 7、`state=cancelled`、0 POST、cursor/queue.pos=0、事件序列 `stop.requested → run.cancel → run.end(cancelled)`、未开始任何 step；删 `STOP` 后普通重跑 exit 0。**忙等中写 STOP** → 约 1 s 内 exit 7、`last_result.detail=stop_during_busy_wait`、只发过最初 1 个 POST、`.lock` 释放。**sim.run 轮询中写 STOP** → exit 7、`detail=sim_cancelled`、恰好 1 个 `POST /sim/run?cancel=true`、`last_result.sim.end_frame=1040`。**Windows `CTRL_BREAK_EVENT`**（新进程组）在忙等中 → exit 7、state cancelled、detail `stop_during_busy_wait`。
- **RS-13 单写者锁**：`.lock` 的 PID 为存活进程（验收脚本自身）→ exit 4、`blocked.kind=lock_held`、0 HTTP 请求、持有者 `status.json` 与 `.lock` 原样未动。死 PID 的旧锁 → 正常接管（事件 `lock.stale_taken`、旧 pid 一致）、exit 0、结束后 `.lock` 删除。真实双写者：第一个 runsteps 正在忙等持锁时启动第二个 → 第二个 exit 4、无新增 POST；第一个收 STOP 后 exit 7。

- **SS-01 `sim.py` 正常推进**：唯一 POST 为 `/sim/run?hours=0.1&speed=4.0`（未携带 `dismissPopups`）；`/state` 轮询到 `paused && frame>=1100`；exit 0、`tool=simstep`、`reason=paused_at_target`、`counts.complete=1`、`end_frame=1100`；`status.json.tool_specific.summary` 与 stdout 均含 `POP 11321  MONEY 3000000  HAPPY 76.5  UNEMP 7.5%`、`DEMAND res(l/m/h)=100/40/0  com=55  ind=12  off=7`、`WATER fresh 50000/100000  sewage 50000/100000  POWER 171920/425117`、`BUDGET balance 256572 (income 1454009, expenses -1197437)`、`ALERTS total=3: Mail Not Enough=2, Traffic Jam=1`；除 1 个 POST 外全部是允许列表内的只读 GET；事件含 run.start/preflight/sim.start/sim.end/run.end。
- **SS-02 现金地板**：money 100000 < floor 250000 → 立即查一次即触发：POST `/sim/run?cancel=true`、等 `/state` paused → exit 5、`state=paused_for_reserve`、`reason=cash_floor`、`last_result.detail=cash_floor`、`cash.floor_ok=false`、summary 跳过（未加 `--snapshot`）；POST 序列 = 启动（hours/speed）+ cancel。`--cash-floor 0` 关闭地板：同样低现金仍跑完 exit 0、只发启动 1 个 POST、摘要生成。
- **SS-03 弹窗**：轮询发现 `forcedPause=popup` → 取消一次 → exit 4、`blocked.kind=popup`、`reason=popup`；启动 POST 不含 `dismissPopups`（不擅自关弹窗），`blocked(kind=popup)` 事件存在。
- **SS-04 超时**：`--timeout-s 0.4` → 取消一次、exit 4、`blocked.kind=sim_timeout`、耗时 <8 s。
- **SS-05 STOP 文件**：轮询期间落 `STOP` → exit 7、state cancelled、`reason=stop_requested`、cancel POST 恰一次、`last_result.outcome=cancelled`。
- **SS-06 启动不确定**：POST `/sim/run` 503 → exit 4、`blocked.kind=outcome_uncertain`、`unverified=1`、全程仅 1 个 POST（不重试、不取消）、`reason=outcome_uncertain` 且消息提示模拟可能仍在运行。
- **SS-07 参数校验**：`--hours 0`、`--hours 97`、`--speed 0.4`、`--speed 9` 全部 exit 2 且 **0 请求**。

- **MS-01 `mapscan`**：exit 0；**假桥收到 0 个 POST**（全部 GET）；stdout 摘要 `ok:true, schema=cs2-helpers/map-v1`；4×4 网格 ASCII 与独立构造的期望图完全一致（`[".H.*","..+.", "##..","...~"]`，水/高速/普通路/建筑+已占区划/资源各按其规则落格）；只写 `<workdir>/map/{map.json,ascii.txt,raw/*.json}`（`raw/terrain.json`、`raw/overview.json`、`raw/tiles_list.json` 等存在）；`ascii.txt` 与 `map.json.ascii.rows` 一致；workdir 根下**没有** `.lock`/`status.json`/`events.jsonl`；`/city/terrain` 带 `resolution=16`，`/city/road-graph` 被采样；无警告的干净数据 warnings 为空。**MS-02**：无 `--workdir/--out` → exit 2 且 0 新请求；`--terrain-res 8` → exit 2。
- **DS-01 `district` / `gridplan`**：给 `--x0 100 --z0 -50 --cols 2 --rows 2 --block 150 --road "Medium Road"` 纯离线 → exit 0、**假桥 0 请求**；写出 `plan/steps.json` + `plan/district.json`；2×2 网格 = 6 步（3 条东西线 + 3 条南北线各 300 m，总长 1800 m），全部 `road.connect`、`snap 8`、steps 键仅 `id/action/params/note`、plan `schema=cs2-helpers/district-v1`、`dry_run=true`；把该 steps 交给 `runsteps --dry-run --json` → exit 0、`plan-v1`、6 条 `POST /build/road/connect`、全程只读 ping+state；再把同一队列交给 `runsteps`（带 `--workdir`、`--reserve 250000`）对假桥**真实执行** → exit 0、complete=6、新增 6 个 POST 全部 `/build/road/connect`（端到端打通 planner → runner）。**DS-02**：`--zone-ratios` 无 `--zone-types` → exit 2 且 0 请求（早期意外 GET 的修复有效）；`gridplan.py --help` exit 0 且展示 `gridplan` 与 `--x0/--zone-types/--validate`。

- **GR-01 `grow` 默认 dry-run**：不传 `--apply`、带 profile、`--rounds` 默认 1（快照含 85% 供水利用率、Mail/Healthcare 通知、3 张可买地、空闲区划格）→ exit 0、`tool=grow`、`state=done`、`params.dry_run=true/apply=false`、**POST=0**；仅 GET 快照/profile 白名单路径（`/ping /state /city/{overview,demand,labor,services,budget,notifications,service-budgets,loan,tiles/list,zoning/cells} /ui/popups /zones /prefabs /prefabs/info`）；`rounds/round-0001.json` 写入（`schema=cs2-helpers/grow-round-v1`、`dry_run:true, apply:false, state:done`，四门 `gates.cash/budget/alerts/imports` 齐全）；`actions` 以 `planned` 形式列出 services（clinic/post）、zones、tiles 计划（且没有任何 `ok:true` 动作）；`recommendations` 含 `add_pump` 与 clinic/post；`stdout(--json)==status.json`。
- **GR-02 dry-run 遇低现金**：money 100000 < reserve → 仍 exit 0、0 POST，round `would_pause_reserve:true, would_stop:"reserve"`、`gates.cash.ok=false`、有一条 `gate/stop(planned)` 动作、`status.cash.floor_ok=false`。
- **GR-03 `--apply` 遇低现金**：exit 5、`state=paused_for_reserve`、**0 POST**；round `dry_run:false/apply:true`、`gates.cash.ok=false`、`actions=[]`、`detail=cash_below_reserve`。
- **GR-04 `--apply` 阻塞弹窗**：`forcedPause=popup`（`/state` 与 `/ui/popups` 均报）→ **恰好一次** `POST /ui/popups/dismiss`，再读仍阻塞 → exit 4、`state=blocked`、`blocked.kind=popup`；`round.popup{blocking:true,dismissed:1,still_blocking:true}`、dismiss 动作 `ok:true`、无其他写请求。
- **GR-05 `--apply` 进口费软门**：预算明细 `ImportPoliceService: 50000`（默认 `--max-import-fees 0`）→ exit 4、`state=blocked`、`blocked.kind=import_fees`、**POST=0**；`gates.imports{ok:false,import_total:50000}`、`recommendations` 含 `reduce_imports`；未进入区划/买地。
- **GR-06 `--apply` 只划空闲格的写闸门**：健康快照（无公用事业/服务建议、无进口费）、profile 解析出区划名 → **唯一 POST `/build/zone`**，query `{zone:"Res Med", overwrite:"false", x1:"996", z1:"996", x2:"1028", z2:"1028"}`；20 个读到的格中 16 个空闲格被合并成 1 个矩形（`free_cells_in_rect=16`，边界 1000..1024 外扩 pad 4），带污染/已占的负坐标格不在矩形内；round `zones{executed:true, ok:1, failed:0, ops:1, rects_planned:1}`、`tiles.planned=false`、`counts.complete=1`、exit 0、state done。
- **GR-07 `--mode light --apply`**：只做快照+建议+买地；permits=2 → 唯一 POST `/city/tiles/buy?tiles=1:1;3:1`（按到 owned 质心距离排序取前 2 个相邻未拥有地块，一批购买）；假桥返回 `purchased:2,cost:30000,moneyAfter:2970000`；exit 0、`round.tiles{done:true,bought:2,cost:30000,moneyAfter:2970000}`；没有 zones/services/utilities 动作；`zones=null`。
- **GR-08 `--apply` 不确定写**：`POST /build/zone` 503 → exit 4、state blocked、`blocked.kind=outcome_uncertain`、zone 只发 1 次（不重试）；round blocked outcome_uncertain、`zones.executed` 不为 true、事件含 blocked outcome_uncertain。
- **GR-09 CLI**：`--apply --dry-run` 互斥 → exit 2、0 请求；`--zone-max-fields 0` 探针见 §6 F-2（观测，不计入 142 项通过/失败）。

- **AP-01 `autopilot` 默认 dry-run**：`--max-rounds 2 --grow-every 1 --tiles-every 0 --checkpoint-every 0 --pause 0` + profile + 3 步队列 → exit 0、`tool=autopilot`、`state=done`、`dry_run=true/apply=false`、**POST=0**（全部 GET）；`grow_rounds_done=2`、`planned_chunks` 两条 `{pos:0,size:3}`、无 `last_chunk`；`rounds/auto-r1.json` 与 `auto-r2.json` 写入且 `dry_run:true/apply:false`；无 checkpoint 动作；**`queue.json` 逐字节不变**，且未创建 `queue.pos` / `tiles_done.json` / `build/` / `checkpoint/`；stdout JSON == status.json。
- **AP-02 `--apply` 分块执行与续跑**：3 步队列，`--chunk 2 --max-rounds 1 --grow-every 2 --tiles-every 0 --checkpoint-every 0` → 第 1 次调用只执行前 2 步（POST z1=0 与 z1=200 两条 `/build/road/connect`），exit 0；`queue.pos="2"`；`build/status.json` 为 runsteps 的 `state=done, counts.complete=2`；autopilot `status` 记 `build_steps_done=2, chunks_done=1, counts.complete=2, last_chunk{pos:0,consumed:2,exit_code:0}, queue_pos=2, queue_total=3`；第 1 轮没有 grow（round 1 % 2 ≠ 0）、没有存档、没有 tiles_done。第 2 次调用同一命令从 `queue.pos=2` 续跑，**只发第 3 步**（z1=400），exit 0、`queue.pos="3"`、`counts.complete=1`。
- **AP-03 校验与 `add`**：`--max-rounds 0` 无 `--apply` → exit 2、0 请求。`autopilot --workdir W --queue q add extra.json` → exit 0、queue.json 变为 `["road.connect","zone.rect"]`（原 1 步 + 追加 1 步）、未创建 `queue.pos`、**0 桥请求**；重复 id 的追加 → exit 2、queue.json 字节不变。`--json` 摘要 schema `cs2-helpers/autopilot-add-v1`（t3 测试与 README 声明，本脚本未单独断言 schema 字段，AP-03b/c 已断言行为）。
- **AP-04 探针（不计入通过项）**：见 §6 F-1。

**独立验收覆盖但实现者测试未强调的点**：真实子进程+真实 loopback socket 的端到端（非进程内调用）；带 `CS2MCP_TOKEN` 时 token 只出现在 `X-CS2MCP-Token` 且不泄漏到任何落盘/输出；mock 503/DROP/非 JSON-200 三类不确定写在真实 HTTP 客户端-服务端往返下的分类；STOP 文件与 `CTRL_BREAK_EVENT` 的跨进程退出码；Windows 真实存活 PID 的锁冲突与死 PID 接管。

### 3.4 `--help` 与文档一致性核对（程序化 + 人工）

```powershell
foreach ($t in 'cs2','mapscan','district','gridplan','runsteps','sim','grow','autopilot') { python "helpers\$t.py" --help }
python -c "import sys; sys.path.insert(0,'helpers'); from cs2_helpers import simstep; print(simstep.build_parser().format_help())"
```

- 8 个 wrapper `--help` 全部 **exit 0**；`python -m cs2_helpers.simstep --help`（经同 parser）exit 0。
- 从真实 parser 导出选项数：`cs2` 4、`mapscan` 11、`district` 30（`gridplan` 同 parser）、`runsteps` 18、`simstep` 17、`grow` 36、`autopilot` 38。
- **文档中出现的所有 `--flag`**：`docs/PLAYBOOK.md` 80 个、`README.md` 14 个、`ROADMAP.md` 15 个、`helpers/README.md` 77 个；不属于任何 helper parser 的仅有 PLAYBOOK 的 `--version`（上下文是 `python --version`，第 790 行）与 `helpers/README.md` 的 `--save-confirm-`（`--save-confirm-*` 通配写法）——无未知/拼错参数。
- **按 PLAYBOOK §3.2–§3.8 分节归属核对**（每节内出现的 `--flag` 必须属于该工具的 parser ∪ 公共 `--bridge-url/--workdir/--json/--http-timeout-s`）：cs2 1 个、mapscan 8、district 24、runsteps 15、sim 14、grow 27、autopilot 20 —— **全部命中，0 个错归属**。
- **默认值逐项对照（parser 实际值 vs PLAYBOOK §3 / helpers README）全部一致**：
  - `runsteps`：`--reserve/--cash-reserve 250000`、`--from None`、`--busy-timeout-s 120`、`--busy-poll-s 2`、`--max-fails-per-tile 3`、`--http-timeout-s 30`、`--save-confirm-wait-s/timeout-s/interval-s 8/12/2`、`--dry-run/--no-fsync` 默认 False。
  - `simstep`：`--hours` 必填（0.1–96）、`--speed 4`（0.5–8）、`--reserve 250000`、`--cash-floor None→reserve`、`--poll-s 1`、`--timeout-s 300`、`--http-timeout-s 30`、`--cash-check-interval-s 5`、`--cancel-wait-s 10`、`--dismiss-popups/--snapshot/--no-fsync` False。
  - `mapscan`：`--cell-m 200`、`--terrain-res 64`、`--graph-step 1000`、`--http-timeout-s 30`、`--all` False；`--out` 默认 `<workdir>/map`。
  - `district`：`--cols 3 --rows 3 --block 150 --road "Medium Road" --axis-mode connect --max-segment 600 --snap 8 --zone-inset 8 --existing-tolerance 15 --coverage-threshold 0.8 --max-angle 25 --graph-step 1000 --http-timeout-s 30`，`--dry-run/--no-fsync` False。
  - `grow`：`--rounds 1 --reserve 250000 --mode full --sleep 60 --speed keep --checkpoint-every 3 --demand-threshold 30 --jobs-unemployment 10 --zone-max-fields 10 --bins-m 150 --min-free-cells 12 --zone-max-ops 400 --zone-max-consecutive-fails 20 --tiles-batch 4 --allow-water-actions False --min-build-budget 1500000 --max-import-fees 0 --min-monthly-balance 0 --max-critical-alerts 0 --max-placements-per-key 1 --max-site-attempts 3 --busy-timeout-s 120 --busy-poll-s 2 --http-timeout-s 30 --save-confirm-* 8/12/2 --apply/--dry-run/--no-fsync False`。
  - `autopilot`：`--queue None→<workdir>/queue.json --build-threshold 400000 --reserve 250000 --chunk 20 --pause 150 --grow-every 2 --grow-mode full --tiles-every 3 --checkpoint-every 8 --busy-cooldown-s 120 --busy-timeout-s 120 --busy-poll-s 2 --http-timeout-s 30 --speed keep --road None --max-rounds 1 --demand-threshold 30 --jobs-unemployment 10 --tiles-batch 4 --allow-water-actions False --min-build-budget 1500000 --max-import-fees 0 --min-monthly-balance 0 --max-critical-alerts 0 --max-placements-per-key 1 --max-site-attempts 3 --save-confirm-* 8/12/2 --apply/--dry-run/--no-fsync False`。
- **文档示例命令**：README §Python helpers 的 5 条示例、ROADMAP §Next 的 `grow --apply --rounds 1` / `--speed 2 --reserve 250000` / `--tiles-every` / `--allow-water-actions`、PLAYBOOK §3.10 的 Step 1–10 命令与 §3 的示例（含 `--mode full`、`--max-rounds 1`、`autopilot add`、`--cash-reserve` 等）逐个用真实 parser 解析通过（t4 报告 33/33；本任务复核了同一批 flag 全部存在且默认值/位置一致，未发现不存在的参数或错误取值）。
- **只读/写语义对照**：`mapscan`、`district` 在代码中只调用 `client.get`（`grep` 全包仅 `runsteps.py`、`simstep.py`、`grow.py` 出现 `.post(`；`grow` 的 POST 全部位于 `options.apply` 分支或仅由 `--apply` 到达的路径；`autopilot` 自身不直接 POST，写全部经 `run_chunk`→`QueueRunner`/`grow.run_round`/`run_save_step` 且受 `options.apply` 控制）——与 PLAYBOOK/README “mapscan/district 零 POST、grow/autopilot 默认 dry-run、只有显式 `--apply` 才写” 一致，并有 GR-01/AP-01 的 0-POST 断言佐证。
- **PLAYBOOK §2 桥端点参数抽样对照源码**（非全表复核）：`/city/notifications` `limit 1..500` 默认 100（`RequestHandlers.Build.cs:469`）；`/city/terrain` `resolution` clamp 16..256（`RequestHandlers.Perception.cs:130-131`）；`/build/grid` `snap` 默认 12、`gapMs` 默认 200 ms、`dx/dz >= 8`、`dryRun`（`RequestHandlers.Grid.cs:88,105,168-170`）；`/build/zone` `overwrite` 默认 true、`zone` 必填、`radius` 分支（`RequestHandlers.Zoning.cs:132,180-204`）；`/sim/run` `cancel/hours/speed/dismissPopups` 与返回 `startFrame/targetFrame/forcedPause`（`RequestHandlers.Meta.cs:107-150`）；`/sim/run?cancel=true` 返回 `{cancelled:true,paused:true}`（同文件 115-120）；`/game/save` 异步 `{saving:true,...}` 与 `/game/saves` 的 `name` 字段（`RequestHandlers.Meta.cs:152-180`、`RequestHandlers.Session.cs:87-110`）；`/city/tiles/buy` 返回 `purchased,tiles,cost,moneyAfter,permitsRemaining`（`RequestHandlers.MapTiles.cs:298-309`）；`/city/overview` 返回 `money` 等（`RequestHandlers.cs:298-310`）；`/build/road/connect` 成功 `built:true`（`BridgeRoadToolSystem.cs:412-418`）。**抽样的均一致**；93 路由全表由 t1/t4 核对，本任务未逐条重做。
- **一致性结论**：PLAYBOOK / README / ROADMAP / helpers README 的命令参数与代码一致；仅发现表 §6 所列低严重度措辞/帮助文本偏差，无会误导用户写出错误命令或误判写闸门的矛盾。

---

## 4. 逐项验收结论（对应任务 1)–4)）

| 任务项 | 结论 | 依据 |
|---|---|---|
| 1) `py_compile` + `unittest discover -s helpers\tests` | **通过** | §3.1 exit 0；§3.2 157/157 OK（95+62，62.125 s） |
| 2a) runsteps 现金底线 | **通过** | RS-04/05/08/09：步前与每个拆分子段前预检、`moneyAfter` 低于 reserve 后下一步暂停、`--cash-reserve` 别名、`cash.floor_ok` 记录；注意设计限制：无 `maxCost`，单笔已接受的写仍可能把现金压穿（文档已声明，见 helpers README 行 53/113） |
| 2b) 工具忙等待 | **通过** | RS-06/07/13：409 busy → `waiting_busy` → 轮询 `/build/tools/status`（全 Idle 且 activeTool 不含 Bridge）→ 同请求同 query 重发；有界超时 exit 4 游标不动、普通重跑续跑；`--busy-timeout-s 0` 不轮询即退；重试仍忙退避 `--busy-poll-s`（代码审阅：runsteps.py:1060-1114；grow guarded_post:826-852 同规则） |
| 2c) 长路拆段 | **通过** | RS-08/09：仅 validation 拒绝且 >150 m 且 `split_on_fail` 才拆；`ceil(L/150)` 等分、≤150 m、保参丢 `cx/cz`、不二次拆；首个子段被拒即停；全成 complete/`split:<n>`；部分成功 `split`/`<ok>/<n>`/failed+1/exit 6；critical 立即中止；短/禁用不拆 |
| 2d) 断点续跑 | **通过**（附 F-1 观察） | RS-04d、RS-07c、RS-10c/d/e、RS-11、RS-12c、AP-02d：`--from` 最高优先；`cursor`+`queue.pos` 较小值续跑；队列 sha 变化无 `--from` exit 2 零请求且旧状态不动；`running+in_flight` 与 `outcome_uncertain` 普通重跑被拒（exit 4、零新请求）；tool_busy/reserve/cancelled 普通重跑续跑。autopilot 对不确定块的普通重跑会重放 → F-1 |
| 2e) 日志/状态 | **通过** | RS-03：`status.json` schema/字段齐全、`--json` stdout 等于状态文件、`events.jsonl` 全行可解析且 fsync 追加、`run.log` 带时间戳、`queue.pos` 原子写、无 `*.tmp` 残留、`.lock` 释放；token 不落盘不入日志 |
| 2f) 异常退出 | **通过**（附 F-4 观察） | RS-10（503/DROP/坏 200 → exit 4 `outcome_uncertain` 不重放）、RS-12（STOP 文件在步骤前/忙等中/sim 轮询中；CTRL_BREAK_EVENT → exit 7 且取消在途任务）、RS-13（锁冲突 exit 4、陈旧锁接管）、SS-02/03/04/05/06、GR-03/04/05/08；exit code 语义与 README 表一致。`_ReadFailure` 在拆分子段预检的边角 → F-4 |
| 2g) grow `--dry-run` 默认与写闸门 | **通过**（附 F-2/F-5 观察） | GR-01/02：无 `--apply` 时 POST=0（含 profile 解析、公用事业/服务/区划/买地计划），仍写本地 status/rounds/events/run.log；GR-03 低现金 `--apply` exit 5 零 POST；GR-04 popup 仅一次 dismiss 后仍阻塞 exit 4；GR-05 import 门 exit 4 零 POST；GR-06 唯一 `/build/zone` 只覆盖空闲格且 `overwrite=false`；GR-07 light 模式唯一 `/city/tiles/buy`；GR-08 503 不重试 exit 4；代码审阅确认所有 POST 均在 `options.apply` 为真时才可达（grow.py:1294-1309、1326-1347、982-1002、1391-1475、1502-1559、1563-1578） |
| 2h) autopilot 默认与写闸门 | **通过**（附 F-1 Medium） | AP-01 dry-run 零 POST、不写 queue/queue.pos/tiles_done/build/checkpoint、不睡 pause；AP-02 `--apply` 仅执行 chunk 并按结构化 cursor 推进 `queue.pos`；AP-03 校验/add 不碰 queue.pos 且零请求；AP-04 揭示不确定块普通重跑重放（F-1） |
| 2i) mapscan/district 只读与输出路径 | **通过** | MS-01/MS-02、DS-01/DS-02；静态 grep：两模块只有 `client.get`，没有 `.post`；mapscan 不取锁、输出只在 `<out或workdir/map>`；district 输出只在 `--out/--plan` 或 `<workdir>/plan`；mapscan 不创建 status/lock；DS 生成的步骤文件可被 runsteps 实际执行 |
| 2j) 本地 fake HTTP server 端到端 | **通过** | §3.3：自写独立假桥（回环临时端口）+ 真实子进程，35 场景 142/142 检查通过，0 失败；原始日志留档 |
| 3) 可选只读 live smoke | **按条件跳过并记录** | 见 §5：状态 `paused:false`，不满足“先确认已暂停”；未执行 live mapscan 或其他 live 工具；只发了 2 个只读 GET 作判定。**无任何未授权 live 写操作** |
| 4) 文档命令参数与代码一致性 | **通过**（附 F-3/F-5/F-6/F-7 低严重度观察） | §3.4：全部文档 `--flag` 均存在且归属正确；默认值逐项一致；示例命令解析通过；§2 桥端点参数抽样一致；PLAYBOOK §0/§3.7/§3.8/§5.4 对 dry-run、默认值、退出码、恢复规则的描述与代码/测试相符 |

---

## 5. 实时桥只读探测与 live smoke 跳过记录

**探测时间**：约 2026-12-21 22:49（Asia/Shanghai），验收开始阶段。**方式**：Python `http.client.HTTPConnection("127.0.0.1", 8642, timeout=6)` 仅 `GET`。

```
GET /ping -> 200 {"ok":true,"mod":"CS2MCP","version":"0.9.0","gameMode":"Game","isLoading":false}
GET /state -> 200 {"gameMode":"Game","isLoading":false,"cityLoaded":true,"cityName":"<private-city>",
  "simulation":{"paused":false,"selectedSpeed":4.0,"effectiveSpeed":3.98447442,"frameIndex":11860168,
  "gameDateTime":"2028-01-05 05:10","forcedPause":null}}
```

进程侧只读检查：`Get-Process` 见 `Cities2`（PID 20228，Cities: Skylines II，21:47:50 启动）；`Get-NetTCPConnection -LocalPort 8642 -State Listen` 显示 `127.0.0.1:8642` 由 PID 20228 监听。

**判定**：任务要求 live smoke 先确认“已暂停”；实际 `paused=false`（且 `selectedSpeed=4.0`，游戏在实时运行，符合“用户可能正在实时玩”的情形）。因此：
- **跳过** live mapscan、runsteps `--dry-run`、grow/autopilot dry-run 等所有实时工具运行；未读取 `/city/overview`、`/city/terrain`、`/city/roads` 等实时城市数据。
- **未发送任何 POST**；未暂停/取消暂停、未改变模拟速度、未拆建、未改档、未存档、未杀进程；未创建临时目录以外的文件。
- 验收期间 verifier 对实时 `127.0.0.1:8642` 的全部访问 = 上述 **2 个 GET**（外加 OS 进程/端口只读查询）。
- 独立 E2E 与单测的流量全部指向临时/进程内假桥：自写假桥绑定 `127.0.0.1:0`，每个子进程显式传 `--bridge-url http://127.0.0.1:<ephemeral>` 且清空 `CS2_BRIDGE_URL/CS2_HELPER_WORKDIR/CS2MCP_TOKEN` 环境变量；单测假桥绑定 `127.0.0.1:0`。
- **未被 verifier 独立复现的 live 声明（归属 t4）**：PLAYBOOK §8（第 788–814 行）与 README 第 139–144 行声称 docs-playbook 在 22:59–23:02 期间对本机实时桥执行过只读的 `cs2 ping/state`、`mapscan`、`district`（离线）、`runsteps --dry-run`、`grow` 默认 dry-run、`autopilot` 默认 dry-run 与 `autopilot add`；t4 的任务记录给出了结果数字（如 map.json 604589 字节、Hearse Notification×5、194 地块/1552 路步、157 tests 62.072 s）。verifier 查找 `%TEMP%\cs2-doccheck` 未找到留存工件（t4 已清理临时目录），故这些“实机只读跑通”的陈述**只能归于 t4 的自报证据，未由 verifier 独立复跑证实**。不过：这些 dry-run 的“零 POST”性质已由代码审查（仅 `client.get` / dry-run 分支）与本次独立假桥 E2E（GR-01、AP-01 等 0 POST 断言）验证；且本验收没有把上述 live 运行当作本任务的通过前提。建议后续类似核对把 dry-run 的 `status.json`/`round-*.json`/`map.json` 摘要脱敏后留档到 `evidence/`，便于审计。

---

## 6. 缺陷 / 观察清单

> 无 **blocker**。以下按严重度排列；F-1 为已用独立 E2E 复现的 Medium 安全缺口（不阻断本次交付：autopilot `--apply` 尚未在实机使用且文档要求先校准；但建议在实机 `--apply` 前修复或至少写入文档/告警）。F-2 已复现；F-3/F-5/F-7 为代码/文档审阅所得；F-4 为静态代码审阅所得（未执行该故障注入路径，已标明）；F-6 为可追溯性信息项。

| ID | 严重度 | 位置 (`file:line`) | 问题 | 证据 | 建议 |
|---|---|---|---|---|---|
| **F-1** | **Medium**（安全不变量缺口；非 blocker） | `helpers/cs2_helpers/autopilot.py:178`（`from_index=0`）、`:181`（构建 `QueueRunner`）、`:746-755`（调用 `run_chunk` 并只按 cursor 推进 `queue.pos`）；对照 `runsteps.py:761-797` 与 `:819-820`；文档 `helpers/README.md:50,165-166`、`docs/PLAYBOOK.md:683` | autopilot 的一个 build chunk 若因 `outcome_uncertain` 退出 4，**随后原样普通重跑 `autopilot --apply` 会把同一条不确定写再次发出**（没有 runsteps 的“普通重跑被拒”保护）。原因是 `run_chunk` 总以显式 `from_index=0` 构造 `QueueRunner`，绕过 `_decide_start` 的拒绝分支，且 autopilot 不读取 `build/status.json` 的 blocked 状态。README 的通用安全规则写的是“outcome_uncertain … never replayed; a plain rerun is refused (exit 4, zero requests)”，PLAYBOOK §5.4 只提示人工决定 `queue.pos`，未明说普通重跑会重放；对 `autopilot --apply` 操作者构成实际风险（例如一次 503 实际已建路，重跑再发一次） | 独立 E2E **AP-04**（[`helper-verification-e2e-raw.txt`](helper-verification-e2e-raw.txt)）：队列 1 步 `road.connect`；第 1 次 `autopilot --apply` 收到 503 → exit 4、state blocked、`blocked.kind=outcome_uncertain`、1 个 POST、`queue.pos="0"`；随后**原样第二次运行同一命令**（无 `--from`/无任何确认开关）→ 再次 `POST /build/road/connect`（POST 总数 2），因脚本第二次回 200 而 exit 0、`queue.pos="1"`、state done。OBS-AP-01 | **代码**：在 `run_chunk` 调用前读取 `<workdir>/build/status.json`：若 `tool=="runsteps"` 且 `state=="blocked"` 且 `blocked.kind=="outcome_uncertain"`（且该 chunk 的队列 sha/起始 pos 匹配），直接 exit 4 并提示先只读核对、用显式开关（如 `--allow-replay-uncertain` 或人工改 `queue.pos`/移走 build/status.json）才允许继续；或者让 autopilot 为每个 chunk 持有稳定的队列 sha 并改以 `from_index=None` 调用，使 runsteps 自身的拒绝逻辑生效。**文档**：在 helpers README 行 165-166 与 PLAYBOOK §5.4/§5.5 明确写“autopilot 普通重跑会重放不确定块，必须先用只读端点核对并向人确认；在修复前不要直接重跑 `autopilot --apply`”。**测试**：补一条 AP-04 式回归（503 后二次调用必须 0 新 POST、exit 4） |
| **F-2** | **Low**（CLI 帮助/校验不一致） | `helpers/cs2_helpers/grow.py:1630`（help: “0 = unlimited”）vs `grow.py:1678-1679`（`if not (1 <= args.zone_max_fields <= 10000): parser.error(...)`）；底层 `plan_zone_rects` 在 `grow.py:717-718` 实际支持 `0/≤0 = all` | `grow --zone-max-fields 0` 被帮助文本与规划函数声明为“无限制”，但 CLI 校验直接以 exit 2 拒绝，用户按 `--help` 写会失败 | 独立 E2E **GR-09 / OBS-GROW-01**：`grow --help` 输出含 `--zone-max-fields N  Max 150 m bins zoned per round, 0 = unlimited (default 10)`；`grow --zone-max-fields 0 --json` → exit 2，stderr `grow: error: --zone-max-fields must be between 1 and 10000`，零请求 | 二选一：允许 0（改为 `0 <= x <= 10000` 并在帮助中写默认 10、0=unlimited），或把帮助改为 `1-10000` 并在 `plan_zone_rects` 文档/README 不再宣传 0；补一条 CLI 边界测试 |
| **F-3** | **Low**（文档措辞精确性） | `docs/PLAYBOOK.md:77`；对照 `runsteps.py:997-1016,1702-1707` 与 `grow.py:944-949,1038-1041,1312,1420,1433` | PLAYBOOK 写“`runsteps`/`grow` 在**每一步、每个拆分子段之前**读 `/city/overview.money`”。对 `runsteps` 成立；对 `grow` 不准确：`grow` 每轮快照时读一次 overview 作为 `money`，在每笔放置**成功后**重读 overview（`_refresh_money`），并在 utilities 之后/每次 service 之后检查 `money < reserve`；区划步骤本身不逐次读现金，也没有“子段”。语义（现金底线被强制、每笔花费后复核）没错，但“每一步/子段前读”会让读者高估 grow 对区划等零成本动作的逐次现金检查 | 静态代码审阅（`fetch_snapshot` 的 REQUIRED_READS 只含一次 `/city/overview`，grow.py:859-867；`_refresh_money` 仅在放置成功后与 tile.buy 缺 `moneyAfter` 时调用，`:1038-1041,1548`）+ 独立 E2E GR-01/GR-06 通过且 grow 的请求集仅限白名单 GET（无逐次 overview 断言）；runsteps 每步一次由 RS-03 断言（≥10 次）。文档已有下一句“`grow` 每笔花费后重新读 `/city/overview`”可合并 | 改为：“`runsteps` 在每一步、每个拆分子段之前读 `/city/overview.money`；`grow` 在每轮开头的快照与每笔放置后重读余额（`money < reserve` 即暂停），`tile.buy` 用响应的 `moneyAfter`” |
| **F-4** | **Low**（边角健壮性；**静态代码审阅，未执行故障注入**） | `runsteps.py:1702-1707`（`_exec_split` 内 `self._cash_precheck(idx, step)` 只捕获 `ReserveHit`）、`:1004-1008`（`_cash_precheck` 对 GET 失败抛 `_ReadFailure`）、`:929-930`（`run()` 只在顶层步前预检捕获 `_ReadFailure`）、`:2303-2319`（`run_cli` 的 `except BaseException` 记为 internal error、exit 1，清 `in_flight`，但不更新 `next_index`/`parent_split_of`） | 在拆分子段循环中，若 `GET /city/overview` 或 `/state` 之后的现金读取临时失败，`_ReadFailure` 会穿透 `_exec_split`/`_exec_road`/`_execute` 到 `run_cli` 的兜底：状态写成 `failed`、exit 1（INTERNAL），消息为内部错误而非清晰的前置读失败；`cursor.next_index` 仍停在父步索引，所以普通重跑会**从父步重新开始**——先重发整条已确定被 validation 拒绝的长路，再重放已经建成的子段（helpers README 行 115/50 的“不确定不重放”针对写结果未知；这里是读失败场景，但重复发写仍有副作用风险） | 代码路径审阅（`_exec_split` 第四节；`run()` 的 except 列表不含 `_ReadFailure`；`run_cli` 兜底）。未被本次 E2E 触发；现有单测也未覆盖此路径（`_ReadFailure` 仅在顶层预检被覆盖） | 在 `_exec_split` 内把 `_cash_precheck` 的 `_ReadFailure` 转为 `StepBlocked("outcome_uncertain"/"cash_read_failed", ...)` 或专门的 clean stop，并在 `status.last_result.substeps` 记录已完成子段；至少让退出码/消息表明“读失败、部分子段已建，重跑前先只读核对”；补一条单测 |
| **F-5** | **Low**（帮助文本与实际上限不符；静态审阅） | `grow.py:1633`（help: “Max POST /build/zone operations per round including quadrant retries (default 400)”）；实际 `plan_zone_rects` 的 `max_ops` 截断的是计划矩形数（`grow.py:752-754`），`execute_zone_plan` 只在外层循环开始新矩形前检查 `stats["ops"] >= zone_max_ops`（`:1131-1133`），四象限递归 `attempt()` 内不检查上限（`:1109-1116`） | 一次顶层矩形的递归重试最多可产生 `1+4+16+64+256=341` 次 POST；若在 `ops=399` 时开始一个矩形，理论上一轮可超过 `--zone-max-ops`（例如达 700+ 次）。熔断（连续失败 ≥20 或 20 次后成功率 <0.5）仍会限制失控，但帮助文本宣称的“每轮 POST 上限（含重试）”并不严格成立 | 静态代码阅算（`attempt` 递归与 `ops` 计数位置）；t3 测试与本次 E2E 未覆盖大量重试场景 | 要么在 `attempt()` 开头也检查 `zone_max_ops` 并在达到时停止（返回 truncated/aborted），要么把帮助/README 改为“计划矩形数上限；象限重试可使实际 POST 次数更高（由熔断器约束）” |
| **F-6** | **Info**（可追溯性） | `docs/PLAYBOOK.md:788-814`、`README.md:139-144` | PLAYBOOK §8/README 声称的“实机只读跑通”由 t4 自报，verifier 未独立复跑（live 条件不满足）；`%TEMP%\cs2-doccheck` 工件已被清理，无法从留存物复核这些具体数字 | §5 所述；t4 任务记录有命令/结果摘要；这些运行本身按代码与独立 E2E 属零 POST | 后续 live dry-run 可把脱敏后的 `status.json`/round/摘要存 `evidence/`；文档中把“由 t4 于 22:59–23:02 实测”与“verifier 复核”区分标注（当前文本对 t4 运行结果表述清楚，无虚假 apply 声明） |
| **F-7** | **Info**（模板占位名易混淆） | `helpers/profiles/example.json:10`（`"com_high": "CCP6 Commercial Low"`） | example 其余占位名（`EU Residential Low` 等）是成体系的示意名，唯独 `CCP6 Commercial Low` 看起来像真实主题 prefab 名的笔误/混搭；虽然注释与文档明确“必须替换为真实名字”，仍可能诱导用户直接照抄 | 静态阅读 + `helpers/profiles/example.json` 全文；t3 `test_example_profile_is_loadable_and_has_no_numeric_prefab_ids` 只保证可加载且无数字 ID | 换成明显的占位形式（如 `"<your high-density commercial zone name>"`）或与示例其它项一致的命名；同步检查 README/PLAYBOOK 示例未把它当真实名 |

**非缺陷但值得记录的设计事实（均有文档声明）**：`runsteps` 对现金只有“步前预检 + tile.buy `moneyAfter` 后下一步预检”，单个已接受的写可能超储备（无 `maxCost`）；`runsteps` 队列内 `sim.run` 不因现金取消；`runsteps` 遇 popup 不自动 dismiss；`grid.build` 轮询超时记 `outcome_uncertain` 且不取消任务；`tile.buy` 在 runsteps 不自动减半（grow 才减半）；`grow` 默认 `--max-import-fees 0` 意味着任何正进口费都会在 `--apply` 下拦下 discretionary 增长（E2E GR-05 实际验证），这是保守设计，docs 已明确；`grow` 的 utilities/services/zoning/tiles 启发式均未在实机校准（README/PLAYBOOK 明示）。

---

## 7. 限制与未覆盖

- **没有实机写验证**（设计如此，且本次 live 条件不满足）：`runsteps` 真跑、`sim.py`、`grow --apply`、`autopilot --apply` 仅在独立假桥与实现者假桥单测中验证；真实游戏对 409/503 的时序、保存确认时间、`/build/tools/status` 轮询行为未在本次实测。文档未宣称相反内容。
- **独立 E2E 的部分参数为测试缩短**（`--busy-poll-s 0.05`、`--busy-timeout-s 0.5/5`、`--save-confirm-wait-s 0.05`、grid/sim 的 `poll_s 0.05`、`--poll-s 0.05`、`--timeout-s 0.4/10` 等）；生产默认值已通过 parser 导出与文档对照，但未按 120 s/8+12 s/1 s/300 s 的完整墙钟时长运行（`sim.py` 与 `runsteps` 的轮询逻辑相同、sleep 可中断；实现者单测覆盖了默认值是否被正确读取）。`runsteps` 的 `place.shoreline` 写动作未在独立 E2E 的 RS-03 中下发给假桥（schema/映射由实现者单测 `test_core` 覆盖；grow 的 shoreline dryRun 分支未在独立 E2E 触发，仅代码审阅 + 实现者 `GrowApplyTests`）。
- **grid.build / sim.run 的 STOP 取消路径**：独立 E2E 覆盖了 sim.run STOP→cancel 与忙等 STOP/CTRL_BREAK；`grid.build` 的 STOP→`/build/grid/cancel` 与外部 cancelled 由实现者单测覆盖，独立 E2E 只覆盖 grid done 轮询。
- **`grow --apply` 的 utilities/services 实际放置、shoreline 预览拒绝、inskipped 等**：独立 E2E 覆盖了 popup dismiss、import 门、zone 写入、tile 批量购买、503 不确定写、低现金 exit 5、dry-run 全计划；放置类写路径（`/build/place`、`/build/place/shoreline`）与四象限重试/熔断的独立端到端未逐一复现，依赖静态审阅 + 实现者 `GrowApplyTests`/`GrowDryRunTests`。它们都属于当前文档明确标注“未实机校准”的部分。
- **bridge §2 全表**：仅抽样对照源码（§3.4），未重做 t1 的 93 路由逐条核实。
- **autopilot 的 tiles 规划插入队列**、cooldown/`tool_busy` 分支：代码审阅 + 实现者 `AutopilotTests`；独立 E2E 覆盖了 dry-run、chunk 推进/续跑、`add`、校验、不确定写重放探针。
- **实时游戏状态**在 22:49 探测为未暂停；之后是否被用户/其他 agent 改变，本验收未再探测，也未执行任何 live 写。

---

## 8. 交付与复现

- 本文件：[`evidence/helper-verification-2026-12-21.md`](helper-verification-2026-12-21.md)
- 独立验收脚本（可重复执行，纯标准库）：[`evidence/verify_helpers_e2e.py`](verify_helpers_e2e.py)（约 30 秒；退出码 0；只绑定回环临时端口，不访问 8642）
- 最终运行的原始输出：[`evidence/helper-verification-e2e-raw.txt`](helper-verification-e2e-raw.txt)（含 142 条 PASS 与 2 条 OBS 全文）
- 未改动：`helpers/`（除验证过程中自动生成、已删除的 `__pycache__`）、`docs/`、`bridge/`、`README.md`、`ROADMAP.md`。`git status` 中与 verifier 有关的仅 `evidence/verify_helpers_e2e.py`、`evidence/helper-verification-e2e-raw.txt` 与本文件。
- 若需重跑离线全套：`python -m py_compile <§3.1 列表>` → `python -m unittest discover -s helpers\tests -v` → `python -B evidence\verify_helpers_e2e.py`；三者都不接触 `127.0.0.1:8642`（除不可达/非法 URL 的字符串与本地关闭端口测试外无任何 8642 网络调用；不要在本机实时桥运行时把假桥端口改成 8642）。
