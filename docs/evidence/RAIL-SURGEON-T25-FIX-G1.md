<!-- Public-release copy for cs2-comayor docs/evidence. Original: cs2-feasibility/evidence/RAIL-SURGEON-T25-FIX-G1.md (internal workspace; raw evidence bundle and binaries are not included in this repository). -->

> **Public-release copy.** Source: original internal evidence report `RAIL-SURGEON-T25-FIX-G1.md` (raw evidence bundle: `<original-evidence-root>/evidence/`; not included in this repository). This working-tree copy was redacted in t27 following the t24 audit: personal workspace paths, local save IDs/names, the private custom city name and the SteamID64 account-directory identifier were replaced with stable placeholders (such as `<user-home>`, `<workspace>`, `<private-city>`, `<private-save>`, `<steam-user>`, `<redacted-save-id>`); technical results, hashes and error codes are unchanged. Independent re-audit (t28) passed on the cleaned worktree. This public repository is a fresh single-root-commit snapshot built only from audited files; the earlier private history is archived separately and is not reachable here.

# t25 — 修复 G1：FiscalOverhaul requiredTypes 补全 `Logic` 命名空间

- 任务：t25（repair；t21 阻断 finding G1）
- 执行者：bridge-mod-engineer
- attempt_id：8c943aab-6bfe-4668-ae9b-6f50769636b5
- 日期：2026-12-23（Asia/Shanghai）
- 结论：G1 已修复。只更正 `mod-adapter-manifest-v1.json` 中 Fiscal requiredTypes 的两个类型全名（并重编内嵌资源）；**未改 evaluator/任何源码逻辑**。以真实 DLL 独立元数据枚举出的类型列表重跑纯函数契约评估：`supported=0, unverified=2 (TTE,Fiscal), incompatible=0, disabled=3, writesEnabled=[]`。`SkipDeploy` 构建 exit 0 / 0 warning / 0 error。**未部署、未重启、未改 live/游戏/Mod/存档；待 verifier 部署新字节实机复验。**

## 1. 根因与修复

- t20 manifest `adapters[fiscal].testedMods[0].assemblyContract.requiredTypes` 错写为：
  - `FiscalOverhaul.TaxRateTable`（不存在）
  - `FiscalOverhaul.TaxLimits`（不存在）
- 真实 `FiscalOverhaul.dll` 元数据中这两个类型位于 `FiscalOverhaul.Logic`：
  - **`FiscalOverhaul.Logic.TaxRateTable`**（class）
  - **`FiscalOverhaul.Logic.TaxLimits`**（class）
  - 顶层 `FiscalOverhaul.TaxRateTable` / `FiscalOverhaul.TaxLimits` **不存在**。
- 修复仅两处字符串（同一条 JSON 内）：
  ```text
  FiscalOverhaul.TaxRateTable  -> FiscalOverhaul.Logic.TaxRateTable
  FiscalOverhaul.TaxLimits     -> FiscalOverhaul.Logic.TaxLimits
  ```
  其余 8 项 Fiscal requiredTypes、5 项 TTE requiredTypes、全部精确版本/哈希/依赖/端点/verification/fingerprint 字段均未改；未新增 force/放宽任何校验；未改 `RequestHandlers.ModContracts.cs`（SHA-256 仍 `A87EC370FF1C9841259B2FC9D00F83357CECBA2EB953F5304FEB87FABAFD988E`，与 t20 相同）或其它源码逻辑。
- t20 selftest 的缺陷（吸取）：其 `selftest.ps1` 把 `typeNames` 直接从 manifest 自己的 `requiredTypes` 复制（`$tteTypes=@($tteReq); $fisTypes=@($fisReq)`），因此错误命名被循环掩盖。本轮新建 `evidence/rail-surgeon-t25/selftest.ps1`：用已安装的 `ilspycmd` 元数据读取器对**真实盘上 DLL** 独立枚举全部类型名（c/i/s/e/d 五类），保存 `real-types-tte.txt` / `real-types-fiscal.txt`，再注入 probe.loadedAssemblies.typeNames；**不再从 manifest 推导任何实际类型**。

| 文件 | 变更 | 最终大小 / SHA-256 |
|---|---|---|
| `cs2-comayor/bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json` | 仅更正 Fiscal 两个 requiredTypes 全名；JSON 仍合法 | 11,009 B（旧 10,997 B）/ **`B3703764E016DDA801B998E8D0DB46C74280CA2A3AD4E23DF242E67BA2C310A7`**（旧 `13C156FB…B5DB`） |
| `cs2-comayor/bridge/CS2MCP.Bridge/RequestHandlers.ModContracts.cs` | **未改**（evaluator fail-closed 逻辑正确） | 90,895 B / `A87EC370FF1C9841259B2FC9D00F83357CECBA2EB953F5304FEB87FABAFD988E` |

唯一被重编变化的源数据是嵌入 DLL 的 manifest 资源；未修改 `CS2MCP.Bridge.csproj`、`RequestHandlers.cs`、`HttpBridgeServer.cs` 或其它文件。

## 2. 真实类型元数据核对（独立于 manifest）

对真实盘上 mod DLL（`%LocalLow%/.cache/Mods/pdx_mods/125342_22/C2VM.TrafficToolEssentials.dll` 与 `166297_9/FiscalOverhaul.dll`，即真实 probe 发现并由 SHA-256 匹配的文件）用 ilspycmd 枚举全部 `Class/Interface/Struct/Enum/Delegate`：

- TTE 真实类型总数 **1,775**；manifest 5 项 requiredTypes 全部命中：`Mod`、`Components.CustomTrafficLights`(struct)、`Components.CustomPhaseData`(struct)、`…PatchedTrafficLightInitializationSystem`、`…SyncGroupSystem`；missing=0。
- Fiscal 真实类型总数 **130**；manifest 10 项 requiredTypes 全部命中：
  - `FiscalOverhaul.TaxRatesSystem`, `FiscalOverhaul.TaxEngineSystem`, `FiscalOverhaul.DistrictBudgetSystem`, `FiscalOverhaul.ServiceUpkeepSystem`, `FiscalOverhaul.DistrictServiceBudgetSystem`, `FiscalOverhaul.DensityTaxState`, `FiscalOverhaul.TaxRateResolver`(struct), `FiscalOverhaul.Logic.TaxRateModel`, **`FiscalOverhaul.Logic.TaxRateTable`**, **`FiscalOverhaul.Logic.TaxLimits`**；missing=0。
- 明确断言：真实 Fiscal 类型集合 **包含** `FiscalOverhaul.Logic.TaxRateTable`、`FiscalOverhaul.Logic.TaxLimits`，且 **不包含** 顶层 `FiscalOverhaul.TaxRateTable`、`FiscalOverhaul.TaxLimits`（旧 G1 名字确实不存在 → 证明 t21 诊断正确，本次修正不是绕过检查）。
- 完整类型清单落盘：`evidence/rail-surgeon-t25/real-types-tte.txt`（1,775 行）、`real-types-fiscal.txt`（130 行）。

## 3. 重编与真实反射夹具自测

### 3.1 构建

```
dotnet build cs2-comayor/bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj -p:SkipDeploy=true
```
- exit 0，**0 个警告，0 个错误**；日志 `rail-surgeon-t25-build.log`。
- 新 `bin/Debug/CS2MCP.dll`：**1,859,072 B**，2026-12-23T14:46:15，SHA-256 **`D0F81E225C8386112C247ECCA5ED18EB394DE41A9C5023CB4E29E0F51C83BF4D`**（旧 t20 构建 `A3966E7F…0244`）。
- 内嵌 resource 读取验证：修正后 manifest 长度 11,009 字符（经 `ModContractsLoadManifest` 从新 DLL 读出），SHA-256 `B3703764…310A7`。

### 3.2 真实数据 + 真实类型列表评估（`rail-surgeon-t25/selftest.log`，**59 passed / 0 failed**）

selftest 加载新 Debug DLL（log 记录 SHA-256 `D0F81E22…BF4D`）；调用真实 `ModContractsLoadManifest` 与 `ModContractsBuildProbe`：

- 真实 probe：game version `1.7.0f1 (1452.d68f) [6384.36357]`；真实盘 TTE/LaneSystem/Fiscal 文件哈希/字节/mod.json/FileVersionInfo/Modding.log 与 t20 一致；真实 loaded 身份用只读 `/mods/status` 观测值（TTE 4.2.0.0/info4.2.0；LaneSystem 0.0.17.0/info0.0.17；Fiscal 1.0.0.0/info `1.0.0+cc34c96a1fc2037718527c7fb3c026640f818761`）；`typeNames` 使用上文独立真实 DLL 类型列表（不是 manifest 列表）。
- **真实 embedded manifest 评估结果**：
  - `summary:{adaptersTotal:5, supported:0, unverified:2, incompatible:0, disabled:3, writesEnabled:[], readsAllowedUnverified:["tte","fiscal"], incompatibleAdapters:[], nativeCoreUnaffected:true, enforcementActive:false}`（自测断言 exact）。
  - **TTE 4.2.0**：`status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED"`；modVersion4.2.0、assembly4.2.0.0、info4.2.0、file4.2.0.0、product4.2.0 全 pass；sha256 `61477c…b3f07` pass；LaneSystem 依赖 version+sha `f5d644…d9d4` pass；game_version pass；**assembly_contract pass=true, requiredTypesFound=5/5, requiredTypesMissing=0, typesReadable=true**；capability_fingerprint pass=null `MOD_CAPABILITY_UNVERIFIED`、expectedDigest/actualDigest null、status not_captured；evidence_verified false actual=pending；ready reads=true allowed_unverified / writes=false。
  - **Fiscal 1.3.3**：`status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED"`（**不再是 incompatible**）；modVersion1.3.3（Modding.log）、assembly1.0.0.0、full infoVersion `1.0.0+cc34…8761` 全 pass；sha256 `ae9884…6ead` pass；game_version pass；**assembly_contract pass=true, requiredTypesFound=10/10（含真实 Logic.TaxRateTable、Logic.TaxLimits），requiredTypesMissing=0, typesReadable=true**；fingerprint expectedDigest/actualDigest null、status not_captured；evidence_verified false actual=pending；ready reads=true allowed_unverified / writes=false。**未 supported。**
  - RoadBuilder/AdvancedLineTool/TreeController：disabled ADAPTER_DISABLED；`enforcement.active=false, writesEnforced=false, readsEnforced=false` 不变。
- **故意错名异常夹具（保留在独立合成副本上，不削弱校验）**：
  - 复制修正后的 manifest，将 Fiscal `FiscalOverhaul.Logic.TaxRateTable` 改回顶层 `FiscalOverhaul.TaxRateTable`（probe 仍用真实类型）→ Fiscal `incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH`，assembly_contract pass=false，requiredTypesMissing 仅 1 项 `FiscalOverhaul.TaxRateTable`。
  - 复制修正后 manifest，将两项都改回旧顶层名 → Fiscal `incompatible / MOD_ASSEMBLY_CONTRACT_MISMATCH`，found=8/10, missing=2。
  - 保持正确 manifest，但从真实 Fiscal typeNames 中删掉 `FiscalOverhaul.Logic.TaxLimits` → Fiscal incompatible `MOD_ASSEMBLY_CONTRACT_MISMATCH` missing=1（缺失类型绝不当作通过）。
  - TTE 从真实类型列表删掉 `Components.CustomPhaseData` → incompatible `MOD_ASSEMBLY_CONTRACT_MISMATCH`（原 t20 的“删第一个类型”夹具在真实排序列表上不再必然是必需类型，已改为精确删除真实必需类型）。
- 其余 t20 回归仍全部 PASS：modVersion/assemblyVersion/informationalVersion 不符 → MOD_VERSION_UNSUPPORTED；TTE 哈希不符 → MOD_SHA256_MISMATCH；LaneSystem 版本/哈希不符 → MOD_DEPENDENCY_MISMATCH；缺 loaded 主程序集 → disabled MOD_NOT_LOADED；缺盘上候选 → MOD_SHA256_MISMATCH；同名多哈希歧义 → MOD_PROBE_AMBIGUOUS；坏 JSON/错 schema → MANIFEST_INVALID；expectedDigest 与 actual 不符/actual 缺失 → MOD_FINGERPRINT_MISMATCH；合成 expectedDigest==actualDigest + verification=verified → supported 路径仍可用（仅合成，证明判定链未破坏）；真实 manifest 仍 unverified2/supported0/writesEnabled[]。

## 4. 未做 / 运行时边界

- **未部署**新 Debug DLL/PDB；未重启/重载游戏或 Mod；未改 live/第三方 Mod/存档；本轮未调用 live HTTP（selftest 用真实盘文件/真实 DLL 元数据 + 已观测真实 loaded 身份；新 handler 尚未实机运行）。live 仍为 t20 构建（`A3966E7F…0244`，1,859,072 B，2026-12-23T14:30:50；PDB `0CD70E03…18A6`）——**旧 live 仍带 G1，会报 Fiscal incompatible；修复后的新字节是 `D0F81E22…BF4D`，不能把旧 live 输出当作修复后结果。**
- 需 verifier 在授权部署后只读 `GET /mods/contracts` 实机复验：Fiscal 应 `status:"unverified", reasonCode:"MOD_CAPABILITY_UNVERIFIED"`, assembly_contract pass=true found10/10 missing0；TTE unverified；summary `supported0, unverified2, incompatible0, disabled3, writesEnabled[]`；`enforcement.active=false`；既有 `/tte/*` `/fiscal/*` 写入行为仍未被本阶段强制门禁改变。若实机 `GetTypes()` 返回的 Type.FullName 与 ilspycmd 元数据在嵌套类型上有差异不影响这 10 个顶层类型（均为非嵌套 top-level；TaxRateResolver 是顶层 struct；Logic.* 是顶层 class）。
- 未改变任何指纹/签核状态：Fiscal/TTE expectedDigest 仍 null，actualDigest 仍 null，verification pending；真实支持仍需后续 collector+签核+强制门禁任务。

## 5. 证据文件

- `cs2-feasibility/evidence/RAIL-SURGEON-T25-FIX-G1.md`（本文件）
- `cs2-feasibility/evidence/rail-surgeon-t25-build.log`（最终 SkipDeploy 0 warning/0 error）
- `cs2-feasibility/evidence/rail-surgeon-t25/selftest.ps1`、`selftest.log`（59 passed / 0 failed，独立真实类型元数据）
- `cs2-feasibility/evidence/rail-surgeon-t25/real-types-tte.txt`、`real-types-fiscal.txt`（真实 DLL 类型全名清单）
- 历史对照：`evidence/MOD-CONTRACTS-V1-VERIFY.md` §4.3/§4.4（t21 G1 诊断）、`RAIL-SURGEON-T20-MOD-CONTRACTS.md`（t20 实现；selftest 循环问题已由 t25 真实元数据脚本取代）。
