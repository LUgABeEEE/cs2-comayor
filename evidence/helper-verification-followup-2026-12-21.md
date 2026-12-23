# helpers 修复复核（t9 / verifier）· 2026-12-21

> 对象：t6（planner-engineer：autopilot/grow）、t7（platform-engineer：runsteps）、t8（docs-playbook：文档）对 t5 验收发现项 F-1…F-7 的修复。
> 方式：verifier 独立复跑实现者单测 + 自己维护的独立假桥 E2E（未导入实现者测试或 `cs2_helpers` 代码）；只读审阅修复代码与最终文档；**本轮没有访问实时桥**（0 请求），只读 live 限制同前。
> 结论：**通过，无 blocker、无未解决的 Medium**。F-1（Medium 安全缺口）已修复并由独立 E2E 正面验证；F-2/F-4/F-5 已修复并独立复现；F-3/F-6/F-7 文档与模板已同步。新增 2 条 Low/Info 级小观察（见 §6），不影响本次通过。
> 本文件为 t5 报告 [`helper-verification-2026-12-21.md`](helper-verification-2026-12-21.md) 的追补，**不改写** t5 报告与其原始输出（哈希仍与 t5 记录一致）。

---

## 1. 验证快照与版本锚点

| 项 | 值 |
|---|---|
| 时间窗口 | 2026-12-21 23:33–23:49（Asia/Shanghai）；t6 完成于 23:31 左右、t7 完成于 23:34 左右、t8 完成于 23:45:47；最终单测与最终 E2E 均在 t8 完成之后运行（单测约 23:42–23:43:31，最终 E2E 结束于 23:48:51） |
| 环境 | 同 t5：Windows 11 专业版（NT 10.0.26300.0）、Python 3.13.9、工作目录 `<repo>`、纯标准库、无第三方依赖 |
| 实时桥 | **t9 全程 0 次请求**（未 ping/state，未跑 live smoke，未 POST/暂停/改速/存档/拆建）；所有 E2E 流量仍只到 `127.0.0.1:0` 的独立假桥；t8 报告也只做离线核对。最后一次实时桥观测仍是 t5 的 2 次只读 GET（当时 `paused:false`，live smoke 已按条件跳过） |
| 并发说明 | 本快照只覆盖 t6/t7/t8 的修复。t10–t12 的只读诊断工作从 23:48:53 起才在 `helpers/` 落盘新文件（`cs2_helpers/doctor.py`、`diagnose.py`、`docs/DIAGNOSTICS-REQUIREMENTS.md` 等），发生在最终 E2E 之后，**不属于 t9 范围**，也未计入下面的 171 测试 / 165 检查数字 |

**被复核文件（修复后）SHA-256**

| 文件 | SHA-256 | 备注 |
|---|---|---|
| `helpers/cs2_helpers/autopilot.py` | `ec33869661e655e5c5985c634117d46263da99cfa82b57027918df9a22402e72` | t6：F-1 拒绝门 + `--allow-uncertain-replay` |
| `helpers/cs2_helpers/grow.py` | `796394260b8f89bbf346103b25cf01e431420f90b2fed5c6d61db723592bb955` | t6：F-2 / F-5 |
| `helpers/cs2_helpers/runsteps.py` | `64c336071e3c22be6bcb7f311c68db9942d15ee4e7a882816d4424602f74a7ec` | t7：F-4 + 子段续跑 |
| `helpers/cs2_helpers/store.py` | `38a582810809ee360f270492f3d35464cdec9c8975e3c8637cbf2a6ed478c7be` | t7：`BLOCKED_KINDS` 增 `read_failure` |
| `helpers/profiles/example.json` | `c194fae10738c8f0a52a0d2d626c85e14378e9d9a4b8424da323b436f11272ac` | t6：F-7 |
| `helpers/tests/test_core.py` | `5f03583d5664faaf0ae68bead9ce00c96577a02824e11be6b4e8c53f37332628` | +9 测试（95→104） |
| `helpers/tests/test_growth.py` | `261ae3fb256455b7aabf86570a460472d3dd08d3521fe672d1bd62071af2cfa7` | +5 测试（62→67） |
| `helpers/README.md` | `437f95034b71df592990200607ab2d232c64d12ff97a3be8eaee88285ab6f164` | t6/t7/t8 |
| `docs/PLAYBOOK.md`（851 行） | `4d0f3ca4291e0054083d02273c904c4244378f393a5220a231c410c34c31dee5` | t8 |
| `README.md` | `e5a756ffb52e21cc3885c60f19810c941249c4d8e00328a80e22f7cef826b2f9` | t8 |
| `ROADMAP.md` | `76dce3ceed3a862b99fde31f5a95449db86d5b9183d63c4b676858e47bd7deb3` | t8 |
| `evidence/verify_helpers_e2e.py`（本轮更新） | `3d935c7e2807cf5c908771d646af91f791915815f281c49585dc20bad30b1e21` | 新增 RS-14/GR-10/GR-11/AP-04 重写/AP-05 |
| `evidence/helper-verification-followup-e2e-raw.txt`（本轮新增） | `96d6f8405d513798acece533e4e426577bbeec44c3758c4d58716a447c9910b0` | 最终 E2E 原始输出 |
| t5 报告 / t5 原始输出（未改） | `5b04a707…e9693c` / `adbb4dbe…1361` | 与 t5 验收记录中的哈希一致 |

---

## 2. 执行命令与结果

### 2.1 实现者离线单测（修复后）

```powershell
cd "<repo>"
python -m unittest discover -s helpers\tests -v
```

**exit 0；`Ran 171 tests in 73.825s` / `OK`**；逐条 `... ok` = **171**（`test_core.py` **104** + `test_growth.py` **67**；0 FAIL / 0 ERROR / 0 skipped）。相比 t5 时的 157（95 + 62）新增 **14** 条：核心 +9、规划/增长 +5，全部离线假桥。日志中可见的新回归用例包括（节选）：

- `test_core.RunstepsSplitPrecheckTests`：`test_overview_read_failure_mid_split_is_blocked_read_failure_and_resume_skips_built`、`test_overview_read_failure_variants_block_cleanly`、`test_overview_no_city_mid_split_records_prefix_and_resumes`、`test_precheck_read_failure_before_first_subsegment_records_no_partial_split`、`test_split_reserve_pause_resumes_only_remaining_subsegments`、`test_split_stop_mid_split_then_resume_skips_built_prefix`、`test_split_subsegment_busy_timeout_then_resume_skips_built_prefix`、`test_partial_split_descriptor_ignored_when_queue_changed`、`test_crash_mid_split_resumes_from_recorded_prefix_only_after_explicit_from`。
- `test_growth.AutopilotTests`：`test_uncertain_chunk_refused_on_plain_rerun_and_only_replayed_with_flag`、`test_uncertain_gate_covers_interrupted_in_flight_and_malformed_build_status`；`GrowApplyTests`/`GrowPureTests` 增加 zone ops 上限 / partial/truncated 与 `zone-max-fields 0` 相关回归。

（运行产生的 `__pycache__` 已由 verifier 清理；未改任何实现或测试文件。）

### 2.2 独立假桥端到端验收（本轮扩展后）

```powershell
python -B evidence\verify_helpers_e2e.py
```

**exit 0；`checks: 165 total, 165 passed, 0 failed`；`observations: 0`**；耗时 **34.9 s**；39 个场景检查段（RS-01…14、SS-01…07、MS-01、DS-01、GR-01…11、AP-01…05）。原始输出：[`helper-verification-followup-e2e-raw.txt`](helper-verification-followup-e2e-raw.txt)。

- 保留 t5 的全部 142 条既有断言（含 AP-04 的每次检查），修复后仍全部通过；新增/重写的 23 条断言覆盖本轮修复：
  - **RS-14**（t7/F-4）：6 条；
  - **GR-10**（t6/F-2）：4 条；**GR-11**（t6/F-5）：4 条；
  - **AP-04**（t6/F-1，重写为“普通重跑被拒 + 零新请求 + 显式逃生口重放并留痕”）：6 条；**AP-05**（F-1 fail-closed + dry-run + interrupted-in-flight）：4 条（原 AP-04 的 1 条包含在 AP-04a 中）。
- 脚本仍是独立实现：不导入 `helpers/tests` 或 `cs2_helpers`；自带回环假桥（绑定 `127.0.0.1:0`）、真实子进程启动各 CLI、逐请求记录 method/path/query/headers/body；本轮没有对 `127.0.0.1:8642` 发出任何请求。

### 2.3 文档一致性复核（真实 parser + 链接检查）

- 8 个 wrapper（`cs2.py`、`mapscan.py`、`district.py`、`gridplan.py`、`runsteps.py`、`sim.py`、`grow.py`、`autopilot.py`）与 `cs2_helpers.simstep` 的 parser：`--help` 全部 exit 0。选项数：`cs2` 4、`mapscan` 11、`district` 30、`runsteps` 18、`simstep` 17、`grow` 36、`autopilot` **39**（新增 `--allow-uncertain-replay`，`store_true`，默认 `False`）。
- 文档中出现的 `--flag`：`docs/PLAYBOOK.md` 80 个、`README.md` 17 个、`ROADMAP.md` 18 个、`helpers/README.md` 78 个；**不存在于任何 helper parser 的仅 `--save-confirm-`（README 的通配写法 `--save-confirm-*`）**，其余全部命中。PLAYBOOK §3.2–3.8 分节归属核对：cs2 1、mapscan 8、district 24、runsteps 15、sim 14、grow 27、autopilot 21 个 flag，**0 个错归属**。
- 默认值对照（parser 实际值 vs 文档）：`grow --zone-max-fields` 默认 10（范围改为 0–10000，0=不限）、`--zone-max-ops` 默认 400、`--zone-max-consecutive-fails` 20、`--min-free-cells` 12、`--rounds` 1、`--bins-m` 150；`autopilot --allow-uncertain-replay` 默认 `False`；其余默认值未变并与 PLAYBOOK/README 一致。
- 文档帮助文本核对：`grow --help` 含 `Max 150 m bins zoned per round, 0-10000; 0 = unlimited (default 10)` 与 `Hard cap on POST /build/zone operations per round, 1-100000, enforced inside quadrant recursion (default 400); a busy retry of the same request is not counted again`；`autopilot --help` 有 `--allow-uncertain-replay` 及其 ESCAPE HATCH 说明。
- Markdown 链接：`docs/PLAYBOOK.md`、`README.md`、`ROADMAP.md`、`helpers/README.md` 的相对链接/文件引用 **0 个缺失**（指向 `evidence/helper-verification-2026-12-21.md`、`helper-verification-e2e-raw.txt`、`verify_helpers_e2e.py` 等均存在）。
- `helpers/profiles/example.json`：合法 JSON，`grow.load_profile` 可加载；`zones.com_high == "CHANGE_ME_commercial_high"`，`_comment` 明确说明它不是真实 prefab 名；zones/services 内无数字 prefab ID。
- 文档中“171 项离线测试（104 核心 + 67 规划/增长）”（PLAYBOOK §0、§6、§8.3；README；ROADMAP；helpers README）与实际运行一致。

---

## 3. 重点修复项逐条复核

### F-1（Medium）autopilot `outcome_uncertain` 后普通重跑重放不确定写 —— **已修复，通过**

实现（`helpers/cs2_helpers/autopilot.py`）：`pending_uncertain_in_build()`（`:154-206`）检查 `<workdir>/build/status.json`；`--allow-uncertain-replay`（`:426/436/480/640`）；`run_cli` 启动门（`:686-715`，取锁与读 `queue.pos` 之后、任何桥请求之前）；build chunk 前二次检查（`:834-871`）。被拒判定：`state=="blocked" && blocked.kind=="outcome_uncertain"`；`state=="running" && cursor.in_flight_index != null`；`last_result.outcome=="unverified"`；或文件存在但不可读/非 JSON 对象（fail closed）。

独立 E2E 证据（`verify_helpers_e2e.py` AP-04 / AP-05，raw log 中均有 `[PASS]`）：

| 检查 | 场景 | 独立观测结果 |
|---|---|---|
| AP-04a | 队列 1 步 `road.connect`；假桥对 POST 首次回 503 | exit **4**；`state="blocked"`；`blocked.kind="outcome_uncertain"`；POST 1 次（仅 `/build/road/connect`）；`queue.pos="0"` |
| AP-04b | **完全相同的 `autopilot --apply` 普通重跑（无 `--from`/无逃生口）** | exit **4**；`state="blocked"`；`blocked.kind="outcome_uncertain"`；**新增 HTTP 请求 0 个（连 GET 都没有）**；POST 总数仍为 **1**；`queue.pos` 仍 `"0"` |
| AP-04c | 拒绝记录 | `tool_specific.uncertain_gate.refused=true`、`replay_allowed=false`、`pending.kind="outcome_uncertain"`；无 chunk 执行（`last_chunk=None, chunks_done=0`）；message 含 `--allow-uncertain-replay` 与 `No request was sent`；新增事件 `autopilot.uncertain_refused`（warn）+ `run.end`，该次无 `autopilot.build.result` |
| AP-04d | 显式 `--apply --allow-uncertain-replay` | exit **0**；POST 总数变为 **2**（同一步 q1 被有意重发，`x1=0,x2=100`）；`queue.pos="1"`；`state="done"`；`tool_specific.last_chunk.replayed_uncertain=true` |
| AP-04e | 重放留痕 | `uncertain_gate{replay_allowed:true, replayed:true, refused:false}`；新增事件 `autopilot.uncertain_replay_allowed`、`autopilot.uncertain_replay`（`start_pos=0`）、`autopilot.build.result`（`replayed_uncertain=true`，message 含 `[REPLAY --allow-uncertain-replay]`） |
| AP-04f | 重放成功后再次普通重跑 | exit 0、`state="done"`；无新 POST（仍 2）；`queue.pos="1"`；`uncertain_gate` 已清除（不再拒绝） |
| AP-05a | `build/status.json` 为非法 JSON | exit **4**；**0 请求**；`blocked.kind="outcome_uncertain"`；`pending.kind="unreadable_build_status"`；`gate.refused=true`；未创建 `queue.pos`（fail closed） |
| AP-05b | 手工构造 `tool=runsteps,state=running,cursor.in_flight_index=0`（模拟写进行中进程死亡） | exit **4**；**0 请求**；`pending.kind="interrupted_in_flight"`；`gate.refused=true` |
| AP-05d | 上述未决状态下运行 `autopilot`（不带 `--apply`，dry-run） | exit **0**、`state="done"`；`gate{refused:false, replay_allowed:false, replayed:false, pending.kind:"interrupted_in_flight"}`；`warnings` 含 `uncertain_build_pending`；事件 `autopilot.uncertain_pending`；**0 POST**；`build/status.json` 逐字节未变；未创建 `queue.pos`（与 PLAYBOOK §3.8/§5.4、helpers README 的 dry-run 描述一致） |
| AP-05c | 在 interrupted-in-flight 状态下显式 `--allow-uncertain-replay` | exit **0**；POST 1 次；`queue.pos="1"`；`gate.replayed=true`；事件 `autopilot.uncertain_replay` 的 `kind="interrupted_in_flight"` |

结论：t5 观察到的“普通重跑重发同一不确定写”已消失；默认零新请求拒绝，只有显式 per-run 开关才重放且在各处留痕；重放以已解决状态结束后门清除。**通过**。

### F-2（Low）`grow --zone-max-fields 0` 与帮助不一致 —— **已修复，通过**

实现（`helpers/cs2_helpers/grow.py`）：帮助 `:1658` 改为 `Max 150 m bins zoned per round, 0-10000; 0 = unlimited (default 10)`；校验 `:1706-1707` 接受 0–10000；`plan_zone_rects` `:717-718` 原有 `max_fields <= 0 → 全部` 语义生效。

独立 E2E（GR-10）：

- GR-10a：`grow --help` 规范化空白后含 `0-10000` 与 `0 = unlimited`。
- GR-10b：`--zone-max-fields 0` **exit 0**，`state="done"`，`status.params.zone_max_fields == 0`，dry-run **0 POST**；在独立构造的 12 个 150 m 分箱（每箱 16 个空闲格）夹具上：`round.zones.fields_considered=12`、`rects_planned=12`。
- GR-10c：同一夹具默认值 10 → `fields_considered=10`、`rects_planned=10`（exit 0），证明 0=不限、默认仍截断。
- GR-10d：`--zone-max-fields 10001` 与 `-1` → exit 2，**0 请求**。
- 文档：PLAYBOOK `:388-389, :402`、helpers README `:160`、README 均写 0–10000 / 0=不限。**通过**。

### F-4（Low）runsteps 拆分子段 cash-precheck 读失败 → INTERNAL 且续跑重放已建子段 —— **已修复，通过**

实现（`helpers/cs2_helpers/runsteps.py`、`store.py`）：`StepPrecheckAbort`（`:593-611`）；`_remember_partial_split` / `_pick_partial_resume`（`:923-992`）；`_on_precheck_abort`（`:1618-1690`：`state="blocked"`、`blocked.kind="read_failure"`、exit 4、`last_result.outcome="pending"`、`detail="split_cash_precheck_failed"`、`substeps`/`split_progress`、`tool_specific.partial_split`、cursor/queue.pos 留父步）；`_exec_split` 在子段循环捕获 `_ReadFailure`/`NoCity` 并每建成一个子段即持久化进度（`:1884-2040`）；`_exec_road` resume 路径（`:1862-1868`）；`store.py:34` `BLOCKED_KINDS` 增 `read_failure`。

独立 E2E（RS-14；假桥在**第 3 次** `GET /city/overview` 注入 HTTP 500，对应 300 m 路被拆成 2 段后、第 2 个子段预检前；前两次 overview 正常用于顶层预检与第 1 子段预检）：

| 检查 | 独立观测结果 |
|---|---|
| RS-14a | 第 1 次运行 exit **4**（不是 1/INTERNAL）；`state="blocked"`；`blocked.kind="read_failure"`；stderr 无 Traceback；`events.jsonl` 无 `internal.error` |
| RS-14b | POST 共 **2** 次：父路 300 m（0→300，被校验拒绝）+ 子段 1（0→150，成功）；子段 2 **从未发送**；`counts={complete:0,exists:0,skipped:0,failed:0,unverified:0}`；`last_result.outcome="pending"`、`detail="split_cash_precheck_failed"`、`split_progress={completed:1,total:2}`、`substeps=[{step_id:"long3.s1",outcome:"complete",...}]` |
| RS-14c | `cursor.next_index=0`；`queue.pos="0"`；`tool_specific.partial_split={index:0, step_id:"long3", total:2, ok:1, …}`；事件含 `step.precheck_failed`、`step.end(outcome=pending)`、`blocked(kind=read_failure)`、`run.end(exit_code=4)` |
| RS-14d | overview 恢复后**普通重跑**（无 `--from`）：exit **0**、`state="done"`、`counts.complete=1, failed=0`；新增 POST **恰好 1 次**：`x1=150 → x2=300`（子段 2）。父路 0→300 与子段 1（0→150）**均未被重发** |
| RS-14e | 事件 `split.resume_available(already_complete=1,total=2,step_id=long3)`、`step.split(resumed_from=2, already_complete=1, step_id=long3)`、`step.end(long3.s2, complete)`；最终 `last_result.detail="split:2"`、substeps 2 条、`partial_split` 已清除 |
| RS-14f | 两次运行合计 `x2` 序列 **`["300","150","300"]`**（被拒父路 + 已建 s1 + 续跑 s2），每个已完成子段只发送一次；无额外 tile.buy 等请求 |

结论：不再 INTERNAL；读失败被记为清晰的 blocked `read_failure`（不是 `outcome_uncertain`，`unverified=0`）；普通重跑只发未完成子段。**通过**。

### F-5（Low）`--zone-max-ops` 未在象限递归内强制 —— **已修复，通过**

实现（`helpers/cs2_helpers/grow.py`）：`execute_zone_plan`（`:1081-1182`）新增 `cap`/`at_cap()`，在 `attempt()` **每次**尝试前（`:1105-1106`）与递归展开子象限前（`:1128-1131`）检查；被截断矩形记 `partial=true`、结果 `truncated=true`，汇总 `partial`；`run_round`（`:1495-1506`）在截断时追加 `zone_max_ops_reached` 警告并让本轮正常完成（不当作失败退出）。帮助 `:1661` 准确描述“hard cap … enforced inside quadrant recursion；同一请求的忙重试不重复计数”。

独立 E2E（GR-11；假桥对每个 `POST /build/zone` 回 409 `operation blocked by game validation (...)`；单个规划矩形 32 m，旧代码会父 1 + 象限 4 = 5 次 POST）：

- GR-11a：`--apply --zone-max-ops 3` → `/build/zone` POST **恰好 3 次**（旧代码会发 5 次）；`zones.ops=3`、`zones.executed=true`、`split_parents=1`。
- GR-11b：`zones.truncated=true`、`partial=1`、`ok=0`、`failed=0`；`round.warnings` 含 `zone_max_ops_reached`；exit 0、`state="done"`。
- GR-11c：`zones.execute` 动作 `counts{partial:1, ops:3, split_parents:1}`；`grow.zones` 事件消息含 `stopped at --zone-max-ops 3`；`grow --help` 含 `enforced inside quadrant recursion`。
- GR-11d：`--zone-max-ops 5` 恰好容纳父 + 4 象限 → POST **5 次**，`ops=5`、`failed=1`、`truncated=false`，exit **6**（矩形完整尝试后失败）——边界语义自洽。

结论：上限实际生效且记录准确。**通过**（附 §6 的小观察 G-1）。

### F-7（Info）`example.json` 的 `com_high` 占位名像真实名 —— **已修复，通过**

- `helpers/profiles/example.json`：`"com_high": "CHANGE_ME_commercial_high"`；`_comment` 明说它不是真实 prefab 名、照抄会在运行时得到 `profile_zone_missing` 并禁用该键直到替换；其余项仍标明为示意占位（`grow.load_profile` 可加载、无数字 prefab ID）。
- 文档同步：PLAYBOOK `:439, :444, :455`（模板不是可用配置；`com_high` 故意写成 `CHANGE_ME_commercial_high`）；helpers README `:18, :137`；ROADMAP `:50-52`；README 行 118 注释 “template placeholders -> warnings”。

### F-3（Low）PLAYBOOK 对 grow 现金检查的描述 —— **已修订，通过**

- `docs/PLAYBOOK.md:77-83` 现按工具分开：`runsteps` 每步/每个拆分子段前读 `/city/overview.money`（`tile.buy` 看响应 `moneyAfter`，由下一步预检暂停）；`grow` 每轮开头快照读一次作为 `money`（`gates.cash` 硬门），每次放置成功后 `_refresh_money` 重读，utilities 之后与每次 service 之后检查 `money < reserve`，`tile.buy` 用响应 `moneyAfter`（缺失才重读），区划等不花钱步骤不逐次读现金；`sim` 的 `--cash-floor` 单独说明。
- 对照代码：`runsteps._cash_precheck` 被顶层循环与 `_exec_split` 每个子段调用（`runsteps.py:1049-1050, 1957-1958`）；`grow.fetch_snapshot` 的 REQUIRED_READS 仅一次 `/city/overview`，`_refresh_money` 仅在放置成功后与 `tile.buy` 缺 `moneyAfter` 时调用，reserve 检查在 utilities 后与每个 service 后（`grow.py:1038-1041, 1446, 1459, 1576-1580`）；`simstep` 独立现金地板。与实现一致。

### F-6（Info）t4 自报的实机只读 dry-run 可追溯性 —— **已按证据分级改写，通过**

- `docs/PLAYBOOK.md` §8（`:811-851`）重组为：§8.1 t5 verifier 独立验收（以此为准；2 次只读 GET、live smoke 跳过、F-1…F-7 处理）；§8.2 t4 自报的实机只读 dry-run（明确“未被 verifier 独立复跑、仅历史记录、临时工件已清理”，并说明旧版 `com_high` 结果与现模板不同）；§8.3 t8 离线核对（未接触实时桥）；§8.4 源码对照。
- 全文其他位置涉及 t4 实机结果的句子均标注“t4 自报/未经 verifier 独立复跑”（如 `:365, :397, :428, :621, :752, :802, :837`）；README `:151-158`、ROADMAP `:64-70` 同样把 t4 声明限定为 self-reported/unconfirmed，并写“No helper write path has ever been run against a live save”。未再发现把 t4 自报当独立事实的表述。

---

## 4. 文档同步核对（F-1/F-2/F-5/F-3 相关）

- **PLAYBOOK**：§3.5 `:361`（read_failure + 子段续跑）、§3.7 `:388-390, :402`（zone-max-fields / zone-max-ops 硬上限、partial/truncated/警告、本轮仍 done）、§3.8 `:421, :426, :429-432`（`--allow-uncertain-replay`、拒绝门、重放标记、dry-run 警告）、§5.3 `:688-689`、§5.4 `:694, :699-703`、§5.5 `:711, :723`、§5.8 `:749`、§4.4 `:642`、§8 全部与代码/E2E 行为一致。
- **helpers/README.md**：`:54`（read_failure 细节与“split 外顶层预检仍 exit 3”的边界）、`:68`（exit 4 列表含 read_failure）、`:95-96`（resume 规则、partial_split 字段与幂等/混合工具风险）、`:110`（测试清单 104 条 + 新 split precheck 用例）、`:117`（partial_split 仅存于 status.json 的限制）、`:160/163`（zone-max-fields / ops 语义）、`:169/172-175`（autopilot 默认拒绝、逃生口、dry-run/add、position 规则）与实现一致；`104` 与 `67` 测试数与实跑一致。
- **README.md / ROADMAP.md**：工具表、状态段（171 tests = 104+67；t5 142/142、无 blocker；t4 自报仅作历史）、ROADMAP 的 P0 修复项与后续 live 验证注意事项均同步；链接目标存在。
- **Schema/状态字段**：E2E 观测到的 `blocked.kind="read_failure"`、`tool_specific.partial_split`、`last_result.split_progress/substeps/outcome=pending`、`uncertain_gate{refused,replay_allowed,replayed,pending{kind,…}}`、`last_chunk.replayed_uncertain`、`queue.start_pos`、`zones{partial,truncated,errors,results}`、警告 `zone_max_ops_reached` 均与文档命名一致。

---

## 5. 实时安全与只读约束

- t9 全程**未向实时桥 `127.0.0.1:8642` 发送任何请求**（无 GET、无 POST），未暂停/取消暂停、未改速、未存档/改档、未拆建、未杀进程；没有运行任何 live helper。
- 所有测试/验收流量仍只到回环临时端口假桥（`127.0.0.1:0`）；E2E 子进程环境清空 `CS2_BRIDGE_URL/CS2_HELPER_WORKDIR/CS2MCP_TOKEN` 并显式 `--bridge-url http://127.0.0.1:<ephemeral>`。
- 只读实时限制与前次一致；未做真实游戏故障注入（真实 503/断连后的 `build/status.json` 落盘时序未实测，文档已如实声明）。

---

## 6. 仍存问题 / 观察（均不阻断，无 Medium 及以上）

| ID | 严重度 | 位置 | 问题 | 证据 | 建议 |
|---|---|---|---|---|---|
| G-1 | **Low**（状态/动作标记精度） | `helpers/cs2_helpers/grow.py:1159-1166, 1497` | 当 `--zone-max-ops` 截断发生在某个矩形的象限递归中途（`partial=1, ok=0, failed=0, truncated=true`）时，本轮按约定以 `done`、exit 0 结束，但 `round.actions` 里 `zones.execute` 的 `ok` 仍为 `true`（`ok = failed==0 and not aborted`），`status.counts.complete` 也随之 +1（实跑 GR-11 中为 1），即使实际没有任何矩形完整划成。`zones.partial/truncated`、警告 `zone_max_ops_reached` 与 `zoned` 计数都存在，信息未丢失，但只看 `ok`/`complete` 的粗心消费者可能误读为“本轮区划成功完成”。文档 §3.7/§3.8 已写明截断语义（partial/truncated/warning、round done），不构成文档矛盾 | 独立 E2E GR-11a/b/c：POST 恰 3 次、`zones{ok:0,failed:0,partial:1,ops:3,truncated:true}`、exit 0、`state="done"`、警告 `zone_max_ops_reached`、`grow.zones` 消息 `stopped at --zone-max-ops 3`；动作 `counts.partial=1` 且 `ok:true`（见 raw log GR-11 行） | 可把 `zones.execute` 的 `ok` 改为 `failed==0 and not aborted and partial==0`（或在动作里加 `outcome:"partial"`），或在 `status.counts` 增加 `partial` 计数；不影响安全，仅提升报表精度。可留待后续迭代 |
| G-2 | **Info**（文档措辞归属） | `README.md:128`、`ROADMAP.md:58` | 写成 “findings F-1…F-7 fixed in t6/t7”；实际 F-1/F-2/F-4/F-5/F-7 由 t6/t7 改代码/模板，F-3（措辞）与 F-6（证据分级）是 t8 的文档修订；PLAYBOOK §8.1:820 的表述是准确的 | 文档对照 + 本报告 §3/§4 | 可改为 “F-1/F-2/F-4/F-5/F-7 fixed in t6/t7；F-3/F-6 addressed in docs (t8)”；纯措辞，不影响用户命令 |
| G-3 | **Info**（数字快照） | `README.md:128-129, :149-151`；`ROADMAP.md:55-58`；`docs/PLAYBOOK.md:818` | 文档中的独立 E2E 数字是 t5 快照 142/142、35 场景；本轮 t9 在修复后代码上的复跑为 **165/165、39 场景、0 observations**（记录于本文件与 [`helper-verification-followup-e2e-raw.txt`](helper-verification-followup-e2e-raw.txt)），文档尚未引用该追补结果 | 本文件 §2.2 | 属于时间先后而非错误；如需可在下一次文档同步时引用本追补报告与 165/165 |
| G-4 | **Info**（范围/并发） | `helpers/cs2_helpers/doctor.py`、`diagnose.py`、`docs/DIAGNOSTICS-REQUIREMENTS.md` 等 | t10–t12 的只读诊断工作自 23:48:53 起才落盘，晚于本轮最终 E2E（raw log mtime 23:48:51）；不在 t9 范围，未审阅/未纳入 171 tests 或 165 checks。其新增测试若后续被发现，测试总数会高于 171 | 文件 mtime 与 task 列表（t10 completed；t11/t12 进行中） | 由后续 t13 验收；t9 结论仅对 t6/t7/t8 快照（哈希见 §1）有效 |

**没有仍未解决的 blocker / medium / high。** 既有设计边界（无真实游戏写验证、真实 409/503 时序未实测、`runsteps` 顶层步前预检读失败仍 exit 3、grow 重放无跨运行拒绝门等）与 t5/文档声明一致，非本轮修复范围内新问题。

---

## 7. 交付与复现

- 本追补报告：[`evidence/helper-verification-followup-2026-12-21.md`](helper-verification-followup-2026-12-21.md)
- 更新后的独立验收脚本（纯标准库，不导入实现/测试代码，只绑回环临时端口）：[`evidence/verify_helpers_e2e.py`](verify_helpers_e2e.py)（`python -B evidence\verify_helpers_e2e.py` → exit 0，约 35 s）
- 修复后最终运行原始输出：[`evidence/helper-verification-followup-e2e-raw.txt`](helper-verification-followup-e2e-raw.txt)（165 条 PASS、0 FAIL、0 OBS）
- t5 原始报告与原始输出保持原样未改（[`helper-verification-2026-12-21.md`](helper-verification-2026-12-21.md)、[`helper-verification-e2e-raw.txt`](helper-verification-e2e-raw.txt)）。
- verifier 本轮只改动自己 evidence 下的测试脚本并新增本报告与 follow-up 原始输出；未修改任何实现、模板、测试或文档文件。`__pycache__` 已清理（截至 23:49；之后 t11/t12 的运行可能重新生成缓存，与本轮无关）。
- 复现命令（三项均不接触实时 8642）：

```powershell
cd "<repo>"
python -m unittest discover -s helpers\tests -v      # Ran 171 tests ... OK (104 core + 67 growth)
python -B evidence\verify_helpers_e2e.py             # checks: 165 total, 165 passed, 0 failed; observations: 0
python -B helpers\grow.py --help ; python -B helpers\autopilot.py --help   # 修复后的帮助文本
```
