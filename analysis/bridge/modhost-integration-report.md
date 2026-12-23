# CS2MCP × 外部 mod（TTE / Fiscal Overhaul）桥接集成报告

> 状态：**已完成**。ModHost/路由/HTTP 方法门禁已实现；`RequestHandlers.ModFiscal.cs`（fiscal-reverse）与 `RequestHandlers.ModTte.cs`（tte-reverse）已落盘并完成最终全量候选构建：**exit 0、0 警告 / 0 错误**，产物在 `cs2-comayor\build-candidates\mods-integration-v1\`，**未 commit、未部署、未触碰已加载 DLL 或游戏进程**。
> 约束：本报告与草稿仅写入 `cs2-comayor\analysis\bridge\`；未修改任何外部 mod DLL、未部署、未触碰运行中的游戏进程。

## 1. 现有桥接模型（源码证据）

| 主题 | 证据 | 结论 |
|---|---|---|
| 路由总表 | `bridge/CS2MCP.Bridge/RequestHandlers.cs:50-259`（原始） | `Handle(BridgeRequest)` 是唯一 `switch`；未知路径 404 `{"error":...}`。 |
| 查询参数 | `RequestHandlers.cs`；`HttpBridgeServer.cs:303-331`；`BridgeRequest.cs:19-46` | HTTP URL query 在监听线程被 URL-decode 后存入大小写不敏感的 `Dictionary<string,string> Query`；`TryGetInt/TryGetFloat/TryGetBool` 是唯一 helper；没有 JSON body 解析 helper（`Body` 原样保存但现有 handler 未用）。 |
| 错误返回 | `BridgeRequest.cs:60-84` | `BridgeResponse.Error(status, message)` = JSON `{"error": message}`；`BridgeResponse.Json(payload, 200)`；`Png`。`BridgeSystem.OnUpdate` 捕获 handler 异常并转 500 `"{TypeName}: {message}"`（`BridgeSystem.cs:126-144`）。 |
| 线程模型 | `BridgeSystem.cs:10-15, 56-82, 93-145`；`HttpBridgeServer.cs:47-56, 72-149` | `TcpListener(IPAddress.Loopback, port)` 只绑 127.0.0.1；Accept 线程 + ThreadPool 处理连接；`Dispatch` 把请求入队 `m_Pending`（`ConcurrentQueue`），监听线程 `WaitForResponse(10000)`；`BridgeSystem.OnUpdate`（注册于 `UIUpdate`，暂停时也运行）在主线程逐个 dequeue 并调用 `RequestHandlers.Handle`。因此所有 handler 都在主线程执行，可直接调用 ECS 和外部 mod 代码；监听线程不得触碰 ECS 或外部 mod。 |
| 鉴权与 HTTP 方法 | `HttpBridgeServer.cs:37-47, 114-149, 179-195` | Host 必须是 `127.0.0.1:<port>` 或 `localhost:<port>`；带 `Origin` 一律 403（防跨站）；`CS2MCP_TOKEN` 可选，设置后除 `/ping` 外都要 `X-CS2MCP-Token`；`IsMutatingPath(path)` 为 true 时强制 POST，否则 405。`/ping` 在主线程之外应答且不受 token 保护（`HttpBridgeServer.cs:128-139, 197-222`）。 |
| 现有写入口 | `HttpBridgeServer.cs:179-195`；`RequestHandlers.Traffic.cs:12-19, 128-284`；`RequestHandlers.Economy.cs:107-138, 180-221`；`RequestHandlers.ResourceTax.cs:11-66`；`RequestHandlers.Toggle.cs:85-164`；`RequestHandlers.Junctions.cs:20-85` | `/build/*`、`/sim/*`、`*/set`、`/city/taxes/resource`、`/game/save|new|load`、`/transit/*` 写端点全部 POST 强制。但 `/city/taxes/resource` 没有 rate 时是读、带 rate 时是写，仍归类为 mutating（必须 POST）；`/fiscal/*` 同理可一刀切要求 POST。 |
| dryRun / experimental 惯例 | `RequestHandlers.Grid.cs:170, 309-316`；`RequestHandlers.Roads.cs:101-105`；`RequestHandlers.SpecializedArea.cs:398-402`；`RequestHandlers.Diagnostics.Utility.cs:667, 682-685`；`RequestHandlers.Diagnostics.cs:91-101, 233-355` | `dryRun=true` 已在 `/build/grid`、`/build/road/connect`、`/build/specialized-area` 等写路径使用：只做校验与计划、不建实体，响应标 `dryRun:true` 与说明；`experimental=true` 在 `/city/utility-topology`、`/city/toggle-impact` 等只读诊断中开启未验证静态模型，默认关闭并带 warning。只读诊断用 `DiagGetOnly` 对非 GET 返回 405。外部 mod 写端点应沿用：默认 dryRun/只读、`dryRun=false` 才写，只读端点 GET-only。 |
| 现有外部 mod 相关 | 全项目 `grep` 无 `Assembly.Load`/`Activator.CreateInstance` 业务调用（只有 `Popups.cs`/`Session.cs`/`BridgeToolWatchdogSystem.cs` 对自身/BCL 的 `System.Reflection`） | 本次新增 `ModHost` 是桥内第一处外部 mod 反射层；不存在既有硬依赖。 |

## 2. 已实现的基础设施

### 2.1 文件与职责

| 文件 | 改动 |
|---|---|
| `bridge/CS2MCP.Bridge/RequestHandlers.ModHost.cs`（新） | `GetModsStatus`、`DispatchExternalMod`、`ResolveModHandler`；`ModRoutePolicy`（只读路由白名单与方法判定）；`ModReflection`（只反射、不加载/不构造外部 mod 的状态探针）。 |
| `bridge/CS2MCP.Bridge/RequestHandlers.cs` | 在 `switch` 新增 `case "/mods/status"`；`default` 前对 `/tte`、`/tte/*`、`/fiscal`、`/fiscal/*` 前缀分流到 `DispatchExternalMod`。 |
| `bridge/CS2MCP.Bridge/HttpBridgeServer.cs` | `IsMutatingPath` 在原有 `/build/` 等判断前增加：外部 mod 路径若不在精确只读白名单内即视为 mutating → 必须 POST。 |
| `bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj` | **未修改**。`net472` / `LangVersion 9.0` / `AssemblyName CS2MCP` / `AfterBuild` 部署目标均保持原样（`CS2MCP.Bridge.csproj:4-8, 104-112`）。 |

### 2.2 反射隔离与线程安全设计

- `ModHost` 编译期只引用 `Game.Modding.IMod`（本桥已引用 Game.dll，`Private=false`）与 Newtonsoft.Json.Linq；不 `using` 任何 `C2VM.*` / `FiscalOverhaul.*` 命名空间，不引用外部 mod DLL。
- `ModReflection.DescribeMod` 每次调用重新 `AppDomain.CurrentDomain.GetAssemblies()`，按归一化程序集名 token 匹配：TTE `traffictoolessentials`/`c2vm`（实际程序集 `C2VM.TrafficToolEssentials`），Fiscal `fiscaloverhaul`（实际 `FiscalOverhaul`）；可用环境变量 `CS2MCP_MOD_TTE_ASSEMBLY_TOKENS`、`CS2MCP_MOD_FISCAL_ASSEMBLY_TOKENS` 追加 token。只对命中的程序集调用 `GetTypes()`（捕获 `ReflectionTypeLoadException`），只读 `IMod` 实现类型的静态成员；不加载磁盘文件、不 `Activator.CreateInstance`、不缓存外部 `Assembly`/`Type`/实例引用。
- 所有反射调用都包在 try/catch；`DispatchExternalMod` 捕获 `TargetInvocationException` 并解包内层异常，返回 500 JSON；handler 缺失/签名不符返回 503 JSON；处理过程不修改基础桥状态，不因外部 mod 异常中断 `BridgeSystem.OnUpdate`。
- `ResolveModHandler` 按方法名 `HandleTte` / `HandleFiscal` 解析 `RequestHandlers` 自身 partial 方法（`BindingFlags.Instance | Public | NonPublic`，参数 `BridgeRequest`）。因此本构建即使没有那两位的 partial 文件也能编译/加载；等文件落盘重新构建后自动接线，无需改 `ModHost`。
- 外部 mod 调用发生在 `BridgeSystem.OnUpdate` 主线程（handler 由主线程 dequeue 调用）。`/mods/status` 也不访问 ECS，可在主菜单/加载中安全调用（但与其他 handler 一样走主线程队列，最多等待 10s）。

### 2.3 路由与 HTTP 方法策略

- `GET /mods/status`（只读，非 GET 返回 405）：返回 `schema:"cs2mcp/mods-status-v1"`、`bridgeVersion`（`Mod.Version`=0.9.0）、`bridgeAssemblyVersion`（csproj `<Version>` 当前 0.4.0→程序集 0.4.0.0，状态内 `warnings` 明示不一致）、`server`（loopback、Host/Origin 检查、`authTokenConfigured`，不回显 token）、`handlers.{tte,fiscal}.available`、`mods.{tte,fiscal}`（detected、匹配程序集名/版本/路径、IMod 类型、静态 Instance 可用性、scan 计数）、`modRoutePolicy.readOnlyRoutes`、`warnings`。
- `/tte/*` → `DispatchExternalMod(..., "HandleTte", ...)`；`/fiscal/*` → `HandleFiscal`。缺失返回 503。
- `ModRoutePolicy` 只读白名单按**精确路径**（`OrdinalIgnoreCase`）匹配；其余 `/tte`、`/tte/*`、`/fiscal`、`/fiscal/*` 一律要求 POST（fail closed）。
  - 已确认 Fiscal 只读 GET：`/fiscal/status`、`/fiscal/summary`、`/fiscal/tax-rates`、`/fiscal/district`、`/fiscal/service-budgets`、`/fiscal/history`。
  - Fiscal 写（必须 POST）：`/fiscal/district-tax/set`、`/fiscal/district-tax/clear`、`/fiscal/district-tax/restore`、`/fiscal/district-service-budget/set`、`/fiscal/district-service-budget/restore`。写端点默认 `dryRun=true`，实际写入需 `dryRun=false&confirm=true`（由 `ModFiscal.cs` handler 执行）。
  - TTE 只读（已由 tte-reverse 确认并写入白名单）：`/tte/status`、`/tte/diagnostics`（别名）、`/tte/intersections`、`/tte/intersection`、`/tte/inspect`。TTE 写（必须 POST）：`/tte/phases/set`、`/tte/pattern/set`、`/tte/rollback`。其余 `/tte/*` 默认要求 POST。

### 2.4 安全性边界说明

- 整个桥只监听 `127.0.0.1`（`BridgeSystem.cs:64-75`、`HttpBridgeServer.cs:47`），外部 mod 控制端点沿用同一监听，不额外开放网卡；Host/Origin 校验对所有请求生效（`HttpBridgeServer.cs:114-126`）。
- `CS2MCP_TOKEN` 为可选；未设置时本机任意进程可访问（含新 mod 端点）。状态端点明确报告 `authTokenConfigured=false` 并给 warning。**部署到生产/多用户本机时建议设置 token**。
- 写端点方法门禁只在 HTTP 层统一执行（`IsMutatingPath` 在 token 校验之后、入队之前，`HttpBridgeServer.cs:135-146`），mod handler 无需重复检查方法即可拒绝 GET 写入；建议 handler 内部仍做参数/范围校验和 `dryRun/confirm` 门控（如 Fiscal 已设计）。
- 反射调用同步运行在主线程；若外部 mod 调用耗时/死循环，会阻塞主线程及后续桥请求（HTTP 调用者 10s 后收到 503，但主线程调用无法抢占）。控制端点应短小、无长阻塞，必要时只入队由 mod 自己的 system 处理。

## 3. 构建、验证与回滚

### 3.1 工具链发现

- 初始资料给的 `C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\MSBuild\Current\Bin\MSBuild.exe`（17.14.60.43110）**无法直接构建 SDK 风格 csproj**：该 BuildTools 安装目录下没有 `MSBuild\Sdks\Microsoft.NET.Sdk`，实测报 `MSB4236 找不到指定的 SDK "Microsoft.NET.Sdk"`。
- 本机可用 SDK：`<user-home>\.dotnet\dotnet.exe`，SDK 8.0.428（`<user-home>\.dotnet\sdk\8.0.428`）；`C:\Program Files\dotnet\dotnet.exe` 虽在 PATH 但**没有 SDK**（`dotnet --info` 报 No SDKs were found），不要用。
- 游戏 Managed 目录：`D:\SteamLibrary\steamapps\common\Cities Skylines II\Cities2_Data\Managed\Game.dll`（存在）。

### 3.2 实际构建命令（离线候选，不部署）

```powershell
$repo = '<repo>'
$out  = Join-Path $repo 'build-candidates\mods-integration-v1'
& '<user-home>\.dotnet\dotnet.exe' build `
  (Join-Path $repo 'bridge\CS2MCP.Bridge\CS2MCP.Bridge.csproj') `
  -c Release -p:SkipDeploy=true `
  '-p:GamePath=D:\SteamLibrary\steamapps\common\Cities Skylines II' `
  -o $out --nologo --no-incremental
```

- `-o` 把 DLL/PDB 输出到 `build-candidates\mods-integration-v1`；`-p:SkipDeploy=true` 使 `DeployToLocalMods`（`CS2MCP.Bridge.csproj:104`）跳过复制，**不会**写 `%LOCALAPPDATA%Low\...\Mods\CS2MCP`。
- 若一定用 VS BuildTools 的 MSBuild，需要安装 .NET SDK 工作负载或设置 `MSBuildSDKsPath`/`DOTNET_ROOT` 指向含 SDK 的位置；本机当前不满足，直接用上述 `dotnet.exe`。

### 3.3 首次构建（仅 ModHost，无 TTE/Fiscal handler 文件时）

- 构建结果：exit 0，**0 个警告 / 0 个错误**（日志 `build-candidates\mods-integration-v1\build.log`）。
- 产物：`CS2MCP.dll` 1,039,360 B，SHA-256 `21C442A2C7D3C64FFF52F8DD7F3EC846BE32DAB3673F46C582FDED906877EB39`；`CS2MCP.pdb` 155,444 B。
- 运行中已部署 DLL：`<user-home>\AppData\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP\CS2MCP.dll`，SHA-256 `0FE44C2BB870BAA16E5227DB16EC9AE9ADFC0494C0935DEF4C987912615A321D`，mtime 2026-12-22 02:09:24 → 与 `cs2-feasibility\backups\mods-CS2MCP-t21-deployed-smoke-20261222\CS2MCP.dll` 完全一致，**未覆盖**。游戏进程 PID 26792（`Cities2.exe`，启动于 10:33:00）未被干扰。
- **最终全量构建（含 ModHost + ModFiscal + ModTte）**：
  - 命令同上；日志 `build-candidates\mods-integration-v1\build-full.log`。
  - 结果：**exit 0，0 个警告 / 0 个错误**（1.14 s）。
  - 产物：`build-candidates\mods-integration-v1\CS2MCP.dll` **1,139,200 B**，SHA-256 `8EB783406DA506B79199F3F2AFBB82B7C1DDEC975C94894BE08F08D67A691A2C`，mtime 2026-12-22 10:49:12；`CS2MCP.pdb` 179,060 B。
  - 构建过程记录：仅含 ModHost 时首次成功（SHA `21C442A2…EB39`）；Fiscal 首次落盘时 9 个编译错误全在其独占文件（Version 歧义、Game.SceneFlow.GameMode、缺 Game.Tools/Game.Prefabs/Game.Simulation using），由 fiscal-reverse 修复；TTE 首次落盘时 1 个错误 `NativeArray<Entity>.AsArray()`（ModTte.cs:555），由 tte-reverse 修复。我未编辑这两个独占文件。

### 3.4 版本号说明

- `Mod.cs:10`：`public const string Version = "0.9.0"`，`/ping`（`HttpBridgeServer.cs:214-221`）与诊断 `bridgeVersion`（`RequestHandlers.Diagnostics.cs:80`）用它。
- `CS2MCP.Bridge.csproj:8`：`<Version>0.4.0</Version>` → 程序集版本 0.4.0.0。两者当前不一致；本轮未改版本。若要改：`Mod.Version` 与 csproj `<Version>` 需同步更新，并同步 `/mods/status` warnings 与部署清单。

### 3.5 备份与回滚（t21）

- 现有 t21 备份（只读校验）：`<external-evidence>\backups\mods-CS2MCP-t21-deployed-smoke-20261222\` 内 `CS2MCP.dll`（SHA-256 `0FE44C2B…5A321D`）、`CS2MCP.pdb`（`FFFAB5E5…8D50`），与当前已部署 DLL 一致。**不要改动/删除该备份目录。**
- 本次源码修改前备份：`analysis\bridge\pre-modhost-20261222\`：`RequestHandlers.cs`、`HttpBridgeServer.cs`、`CS2MCP.Bridge.csproj` 原件，`git-diff-before.patch`、`git-status-before.txt`（修改前三个文件均与 HEAD 一致、无本地 diff）。
- 未部署；用户明确要求且**关闭游戏后**才可部署。部署/回滚步骤见下方（待最终构建结果补齐）。

### 3.6 部署/回滚步骤（需用户另行授权，游戏必须已退出）

```powershell
$mods = '<user-home>\AppData\LocalLow\Colossal Order\Cities Skylines II\Mods\CS2MCP'
# 回滚到 t21（游戏退出状态）
Copy-Item '<external-evidence>\backups\mods-CS2MCP-t21-deployed-smoke-20261222\CS2MCP.dll' $mods -Force
Copy-Item '<external-evidence>\backups\mods-CS2MCP-t21-deployed-smoke-20261222\CS2MCP.pdb' $mods -Force
# 校验回滚
(Get-FileHash (Join-Path $mods 'CS2MCP.dll') -Algorithm SHA256).Hash  # 应为 0FE44C2B…5A321D
```

- 注意：`AfterBuild` 的 `DeployToLocalMods` 目标默认在每次普通 Build 后覆盖游戏 Mods 目录（`CS2MCP.Bridge.csproj:104-112`）；在游戏运行或未获授权时，构建必须带 `-p:SkipDeploy=true` 或 `-o` 到候选目录。`-p:SkipDeploy=true` 只跳过复制，不改变 csproj。
- 重新加载 DLL 需要重启游戏；不能对运行中的游戏覆盖已加载的 `CS2MCP.dll`。

## 4. 外部 mod 控制接口约定（给 TTE/Fiscal handler）

- `RequestHandlers.ModTte.cs`：`private BridgeResponse HandleTte(BridgeRequest request)`，按 `request.Path` 路由；只读 GET：直接返回 JSON 并拒绝非 GET（可复用 `DiagGetOnly` 思路）；写：只接受 POST（已由 `IsMutatingPath` 挡 GET），默认 `dryRun=true`，无实际写入除非 `dryRun=false`（建议再要求 `confirm=true`），返回 `dryRun:true, applied:false, would...` 等可审计字段；异常/缺失 mod 返回 503 JSON `{"error":...}`，不要抛出。
- `RequestHandlers.ModFiscal.cs`：`private BridgeResponse HandleFiscal(BridgeRequest request)`；已确认路由见 2.3；只读 GET 与写 POST 白名单须与 `ModRoutePolicy.s_ReadOnlyExternalModRoutes` 一致；缺失 mod 返回 503 JSON；写默认只读。
- 反射访问外部 mod 每次从 `World.Systems`/`AppDomain` 现查，不缓存外部 `SystemBase` 引用；不要静态构造里触发外部类型初始化；所有调用 try/catch。
- `/mods/status` 可作为只读 smoke 的入口；若 `handlers.tte.available=false` 或 `mods.tte.detected=false`，脚本应分别给出 503/未加载结论而不是断言业务字段。

## 5. 只读 smoke 脚本（待实机部署后）

- 已附 `analysis\bridge\smoke_mods_host.py`（仅标准库、仅 GET、超时 10s、不修改状态、不依赖 token 明文；若设置 `CS2MCP_TOKEN` 环境变量则附带 `X-CS2MCP-Token`）。用法：`python analysis\bridge\smoke_mods_host.py --base http://127.0.0.1:8642`。
- 检查项：`GET /ping` 200 且 ok；`GET /mods/status` 200、`schema=cs2mcp/mods-status-v1`、`readOnly=true`；打印 `handlers.*.available` 与 `mods.*.detected`；对每个只读白名单路由做 GET（允许 200/404/503 并记录，不将缺失端点误报为失败）；不对任何写端点发请求。
- 离线可重复验证（不依赖游戏运行）：构建命令 + SHA-256 对比 + t21 备份/已部署 DLL 哈希比对；实机 smoke 需用户授权部署并重启后执行。

## 6. 待补/风险

1. TTE 只读端点已确认：`/tte/status`、`/tte/diagnostics`、`/tte/intersections`、`/tte/intersection`、`/tte/inspect`；白名单已精确同步（旧的暂定 diagnose/snapshot/read/probe/config 已删除）。
2. `RequestHandlers.ModTte.cs`（含 `private BridgeResponse HandleTte`）与 `RequestHandlers.ModFiscal.cs`（含 `private BridgeResponse HandleFiscal`）均已落盘并全量编译通过；`/mods/status` 的 `handlers.*.available` 将在运行期由方法名反射判定为 true。
3. 尚未实机验证：反射能否在运行中的游戏 AppDomain 找到 `C2VM.TrafficToolEssentials`、`FiscalOverhaul` 及 handler 逻辑是否可调用外部 mod（部署前不可知）。
4. `/mods/status` 会把已加载 mod 的程序集本地路径暴露给本机已授权/未设 token 的调用者；仅本机 loopback，无远程暴露。
5. `ModReflection.DescribeMod` 读取候选 mod IMod 类型静态 `Instance`/`Version` 等成员可能触发其静态构造（仅限名称命中的程序集，全部 try/catch）；如担心副作用可将 Instance 探测改为只检查成员存在性不读取值。
