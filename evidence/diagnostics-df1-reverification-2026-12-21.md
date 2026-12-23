# D-F1 复核证据（t16 / verifier）：doctor `--strict-paused` 修复

> 对象：t15（planner-engineer）对 t13 验收 Low 发现 **D-F1** 的修复（`helpers/cs2_helpers/doctor.py`、`diagnose.py` 别名、`tests/test_doctor.py`、`helpers/README.md`；t14 同步顶层文档）。
> 方式：等 t15 完成落盘后，独立重跑 doctor 单测与全套单测；更新 verifier 自写的独立假桥 E2E（[`verify_doctor_e2e.py`](verify_doctor_e2e.py)）并对实际行为断言；程序化核对 `--help`/`diagnose.py --help`/`helpers/README.md` 契约文字；按 t13 记录的哈希核对“无其他文件被改”；全程离线，**t16 对实时桥 0 请求**。
> 结论：**D-F1 已修复，复核通过；无 blocker、无 medium、无新发现**。t13 的其余 Info/残余风险（t11 未部署/未运行时验证、告警严重性启发式、构建产物含既有未提交桥改动）不在本轮范围，状态不变。

---

## 1. 验证快照与环境

| 项 | 值 |
|---|---|
| 时间窗口 | 2026-12-22 00:22–00:34（Asia/Shanghai）；t15 于 00:28 左右 `completed`，本轮所有测试均在 t15 完成之后运行（t15 落盘：doctor.py 00:23:01、diagnose.py 00:23:39、test_doctor.py 00:24:28、helpers/README.md 00:28:11；t14 顶层文档 00:27:12–00:27:45 完成后 `completed`） |
| 环境 | Windows 11 专业版（NT 10.0.26300.0）、Python 3.13.9、工作目录 `<repo>` |
| 实时桥 | **t16 未向 `127.0.0.1:8642` 发任何请求**（本文件全部证据来自离线假桥/单测/静态文档核对）；运行中的部署 DLL 仍为 `66de6199…a30b`（564,224 B / mtime 19:14:55），未被本轮或 t15 触碰；仓库 `bin/Release/CS2MCP.dll` 仍为 `c8566620…1162`（850,944 B / mtime 00:08:41，与 t13 独立构建一致） |

**变更文件与哈希（t15 / t14 / 本轮 verifier）**

| 文件 | 大小 | SHA-256 | 归属 |
|---|---|---|---|
| `helpers/cs2_helpers/doctor.py` | 92,108 B | `7df9d1ba441aaf42b77f7a32a5e376fce64bc733aaf08ad85c9d436934e03689` | t15 修复（t13 时 `fb28a33b…001e`，89,585 B） |
| `helpers/cs2_helpers/diagnose.py`（别名） | 994 B | `365d6d1ae1a71e6c572d5b91e60287c9d42ee4285cca03b68d712f168a118d62` | t15 增补导出 `strict_paused_reasons` |
| `helpers/tests/test_doctor.py` | 84,730 B | `13b2278340232c3aca707ab611159f58d67559aab1b3bc779c32e1f8e77a91e3` | t15 新增 1 条回归测试（19→20） |
| `helpers/README.md` | 53,759 B | `b159118a87b19efcd17979b61dbffb133d9e6212b318f9879829fe4d535b6ecb` | t15 更新 doctor strict-paused/退出码/已知限制/D-F1 已修说明 |
| `docs/PLAYBOOK.md` | 173,240 B | `8c54e31aee0aa92fde88ff5ace004e8c6b5c5ce17319afb7e89c86db37848d63` | t14 文档同步（已提及 t15 修复语义） |
| `README.md` | 17,510 B | `da2e186ecf0d24189b93067f51dc9603da216bc5a43b0fa87e6d1787061224c9` | t14 |
| `ROADMAP.md` | 20,832 B | `774c841ff0561e7aed47bb4f23cc150e6f690d49caddc883a7788f1f08d7bcd7` | t14 |
| `evidence/verify_doctor_e2e.py`（本轮更新） | 58,133 B | `0a23e3b8c92c5b22cf71cb4dfb6966f46b64edbd85bc326768932dab69edc9a2` | verifier（t13 时 `e8b5283d…0410`） |
| `evidence/diagnostics-doctor-e2e-raw-t16.txt`（本轮新增） | 9,614 B | `0f163c1cf10d3129e0d4a84b1c7285478a55c2ef953f14d765aade7b4cea9b24` | verifier，最终 t16 输出（55 PASS / 0 FAIL / 0 OBS） |
| t13 报告 / t13 原始输出（未改） | 37,334 B / 8,895 B | `50a73a6a…fd82e` / `8d67e452…662c` | 与 t13 交付时一致 |

**“无其他文件被改”核对**：以 t13 快照（2026-12-22 00:20:30 前）为基线：
- `helpers/` 下在此后修改的文件**只有上表 4 个**（doctor.py、diagnose.py、test_doctor.py、README.md），与 t15 报告的 `changedPaths` 完全一致；
- `bridge/` 源码无任何修改（RequestHandlers.cs 及 5 个 Diagnostics*.cs、t11 日志、`docs/DIAGNOSTICS-IMPLEMENTATION.md`、19 个 t13 记录哈希的桥/助手/测试/证据文件逐一比对 **0 漂移**；其他助手模块、测试、fake_bridge 未动）；
- 顶层 `docs/PLAYBOOK.md`、`README.md`、`ROADMAP.md` 仅由 t14（文档任务，已完成）在 00:27 修改，属于文档同步、不是实现变更；`evidence/diagnostics-verification-2026-12-21.md` 与 `evidence/diagnostics-doctor-e2e-raw.txt` 保持 t13 原样（本复核另建新文件）；
- 运行中模组 DLL 与仓库重建产物哈希均未变（见 §1 顶部）。verifier 本轮只改自己 evidence 下的 `verify_doctor_e2e.py` 并新增本文件与 t16 raw 输出；unittest 产生的 `__pycache__` 已清理。

---

## 2. 执行命令与结果

### 2.1 doctor 单测（t15 落地后）

```powershell
cd "<repo>\helpers"
python -m unittest tests.test_doctor -v
```

**exit 0；`Ran 20 tests in 26.602s` / `OK`**；20 条全部 `... ok`（0 FAIL/ERROR/skip）。相比 t13 的 19 条新增并通过 `DoctorExtendedTests.test_strict_paused_requires_paused_true_in_addition_to_stable`；既有的 `test_snapshot_running_drift_strict_paused_and_city_change` 仍通过。全部离线假桥。

### 2.2 全套单测（需要时全量）

```powershell
cd "<repo>"
python -m unittest discover -s helpers\tests -v
```

**exit 0；`Ran 191 tests in 94.710s` / `OK`**；逐条 `... ok` = **191**：`test_core.py` 104 + `test_growth.py` 67 + `test_doctor.py` 20（较 t13 的 190 仅 +1 条 doctor 回归测试）；0 FAIL / 0 ERROR / 0 skipped。

### 2.3 独立假桥 E2E（verifier 自写脚本，t16 更新断言）

```powershell
python -B evidence\verify_doctor_e2e.py
```

**exit 0；`checks: 55 total, 55 passed, 0 failed; observations: 0`**；耗时 **17.3 s**；最终原始输出：[`diagnostics-doctor-e2e-raw-t16.txt`](diagnostics-doctor-e2e-raw-t16.txt)。

| 用例 | 主题 | t16 检查（通过/失败） | 相对 t13 的变化 |
|---|---|---|---|
| D-01 | 健康全绿 29 项、schema、文件、`--out`、零 POST | 12 / 0 | 保留 |
| D-02 | `--skip-diagnostics`、人读表、颜色、`--checks`、别名/模块入口 | 4 / 0 | 保留 |
| D-03 | 缺失/截断/t11 探针降级 | 7 / 0 | 保留 |
| D-04 | 阈值矩阵（水/污/电/财政/服务/经济/交通/产业/公交/告警 12 类） | 17 / 0 | 保留 |
| D-05 | 门控/strict-paused/预检/用法错误 | **11 / 0** | D-05f 改为断言修复后必须 exit 4；新增 D-05j（paused=true+stable exit 0）、D-05k（start paused=true/end paused=false 混合 → exit 4）；D-05d/e 加强字段断言 |
| D-06 | `doctor --help` / `diagnose.py --help` / `helpers/README.md` 契约 + 新报告字段 | **4 / 0**（新增） | 程序化核对帮助/README 与实际一致 |

全部 55 项与 t13 相同的降级/阈值/零 POST 断言仍通过；**observations 从 t13 的 1 条（OBS-STRICT-PAUSED）降为 0**。

**`--strict-paused` 三类必测场景 + 边界（独立 E2E 实测）**

| 场景（假桥 `/state` 首尾采样） | 实际行为 | 断言出处 |
|---|---|---|
| `paused=true` 两端、`frame=1000→1000`（stable） | 默认 exit 0；`--strict-paused` → **exit 0**、`overall:"green"`、`snapshot.stable=true`、`gate.triggered=false`、`gate.strict_paused_ok=true`、`gate.reasons=[]`、`strict_paused_reasons=[]` | **D-05j** |
| `paused=true` 两端、`frame=1000→1050`（漂移） | 默认 exit 0（`overall:"yellow"`、`snapshot.stable=false`、`consistency` yellow、`snapshot_drift` 警告、其余 28 项绿）；`--strict-paused` → **exit 4**、`gate.reasons[0].code="strict_paused"`、`strict_paused_ok=false`、detail 含 `snapshot not stable`、报告仍写出、`overall` 仍 yellow | **D-05d / D-05e** |
| **`paused=false` 两端、`frame=1000→1000`（帧不推进）** | `snapshot.stable` 仍为 `true`（默认口径不变）；**普通运行** exit 0、overall green、`gate.triggered=false`、`strict_paused_ok=null`、`strict_paused_reasons=[]`；**`--strict-paused` → exit 4**、`state:"done"`（报告完整写出、overall 仍 green）、`gate.triggered=true`、`exit_code=4`、`strict_paused_ok=false`、`reasons=[strict_paused]`，detail 同时列出 `start /state paused=False (must be true)` 与 `end /state paused=False (must be true)` 且不含 `snapshot not stable` / `passed`；`status.tool_specific.exit_reason=="strict_paused"`，`diagnose.json` 存在 | **D-05f**（t13 时同一输入 exit 0/OBS；现修复） |
| 混合：`start paused=true, frame=1000` → `end paused=false, frame=1000` | `stable=false`（速度/暂停状态改变）；`--strict-paused` → **exit 4**、`strict_paused_ok=false`、detail 含 `end /state paused=False (must be true)` 与 `snapshot not stable`、不含 start 失败项（证明 end 单独校验生效） | **D-05k** |

**帮助 / README 与实际一致（D-06）**

- D-06a：`doctor.py --help` exit 0，规范化文本含完整新契约：
  - “Exit 4 unless the simulation was paused at BOTH the start and end /state samples (paused==true in both) AND the snapshot is stable (same city, framesElapsed==0, paused/speed unchanged).”
  - “Stricter than stable: a running game read with paused=false and no frame movement is stable=true but still fails this gate.”
  - “Default off: reading a running game is allowed; a drifting snapshot turns consistency yellow with a snapshot_drift warning”
- D-06b：`diagnose.py --help` exit 0，同一段契约文字（同一 parser）。
- D-06c：`helpers/README.md` 规范化后包含相同契约与边界描述（`--strict-paused` 比 `stable` 更严、两端 `paused==true` 且 stable、任一条件失败触发门、缺省下 `paused=false` 无漂移仍 `stable=true`/green、退出码说明、t15 修复注记与 `report.gate.strict_paused_ok / strict_paused_reasons[]` 字段），缺失列表为空。
- D-06d：真实报告字段与文档命名一致：`gate{strict_paused_ok:false, strict_paused_reasons:[2 项], triggered:true, reasons:[…], exit_code:4}`，`status.tool_specific.exit_reason=="strict_paused"`，此次调用全部 GET。
- 顶层文档抽查（t14 已完成）：`docs/PLAYBOOK.md:653, :983-985`、`README.md:149-150, :184-199`、`ROADMAP.md:59, :75, :91-94` 均写明 t15 修复后的“首尾 paused 必须为 true 且 stable”语义、`strict_paused_ok/strict_paused_reasons` 字段与 191 测试（104+67+20），与实测一致；t14 报告其文档基于最终 doctor.py/README。

### 2.4 代码静态复核（t15 修复）

- `strict_paused_reasons(snapshot)`（`doctor.py:813-833`）：`snapshot` 非 dict → `["snapshot missing"]`；分别断言 `start.get("paused") is True` 与 `end.get("paused") is True`（缺失/`null`/`False` 均不通过，`is True` 严格布尔）；再断言 `snapshot.get("stable") is True`；返回所有失败原因列表。
- `run_cli` 门控（`doctor.py:1246-1250`）：`strict_reasons = strict_paused_reasons(report["snapshot"])`；仅在 `options.strict_paused and strict_reasons` 时追加 `("strict_paused", "--strict-paused: " + "; ".join(strict_reasons))`；`report["gate"]` 新增 `strict_paused_ok`（带开关时为布尔，否则 `None`）与 `strict_paused_reasons`（带开关时为列表，否则 `[]`），`triggered/exit_code/reasons` 语义保留（仍 exit 4，`state="done"`，报告/状态文件仍写出）。
- `snapshot.stable` 定义与默认行为未改：`paused=false` 且帧未动仍 `stable=true`、overall 可 green、不带 `--strict-paused` 时不被门拦；与 docstring（`:7-16`）、帮助（`:1095`）和 README 完全一致（D-05f 默认运行与 D-05j 对照证实）。
- `diagnose.py` 别名仅同步导出 `strict_paused_reasons` 等；无其他行为变更。
- `ReadOnlyClient.post` 围栏与只读路径未被 t15 触碰；本轮 E2E 全部调用仍只见 GET（D-01h、D-06d 等）。

---

## 3. 结论与残余

- **D-F1（Low）：已关闭（fixed & independently re-verified）**。`--strict-paused` 现在对 `paused=false` 即使 `framesElapsed=0` 也 exit 4；`paused=true + stable` exit 0；`paused=true + 漂移` exit 4；混合状态按两端逐项校验；帮助、别名帮助、`helpers/README.md`（以及 t14 顶层文档抽查）与实测一致；`report.gate`/`status.json` 字段与文档一致。
- **无 blocker / medium / 新 Low**。t13 的 3 条 Info（D-I1 t11 端点未部署/未运行时验证、D-I2 告警严重性为英文名称启发式、D-I3 Release 产物包含既有未提交 `Bridge*ToolSystem` 改动）仍如 t13 报告所述，不在 t16 范围、状态未变。
- 覆盖边界：本轮全部验证为离线假桥/单测/静态与文档核对；**未重新对实时桥运行 `--strict-paused`**（t16 对实时桥 0 请求）；t13 的实机只读 doctor 结果（当时 `paused=true`、未带 `--strict-paused`）仍有效，但实机带 `--strict-paused` 的退出码未实测——修复的离线证据已充分，live 可选用例仍可通过上条命令在用户许可时复现。
- 本轮 verifier 改动仅限自己 evidence 下 3 个文件：[`verify_doctor_e2e.py`](verify_doctor_e2e.py)（更新断言）、[`diagnostics-doctor-e2e-raw-t16.txt`](diagnostics-doctor-e2e-raw-t16.txt)（新增最终输出）、本文件。t13 报告与 t13 原始输出未改；未改任何实现/测试/README/桥文件；`__pycache__` 已清理。

### 复现命令

```powershell
cd "<repo>\helpers"
python -m unittest tests.test_doctor -v                 # Ran 20 tests in 26.602s / OK
cd "<repo>"
python -m unittest discover -s helpers\tests -v         # Ran 191 tests in 94.710s / OK (104 + 67 + 20)
python -B evidence\verify_doctor_e2e.py                 # checks: 55 total, 55 passed, 0 failed; observations: 0
```
