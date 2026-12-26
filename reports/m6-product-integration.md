# M6 产品级最小集成报告（YANZHITI07 sidecar 状态卡 + RPC + 配置映射）

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED`；源仓 `YANZHITI07` / `YANZHITIDESK10` 只读、未写入、未提交、未启停其进程；未调真模型。
- 起始状态：工作树干净、HEAD `0be43e3`（已收 M5-QA 报告）；M6 代码提交 `9febedf feat(m6): add YANZHITI07 sidecar status card, RPC status/toggle and config map`。

## 1. 改动清单

### 1.1 桌面 UI 集成
- 新增 `desktop/apps/studio/src/mainview/app/yanzhiti07-sidecar-card.tsx`：
  - 挂载在现有设置 → 「本地 API 网关」(`gateway-screen.tsx`) 内，复用现有 `@ui/button`、lucide 图标、`useT`、Tailwind 风格与轮询 Query 模式；
  - 展示 sidecar 状态（disabled/stopped/starting/running/stopping/failed/unavailable 彩色胶囊）、模式/端口/PID/仓库目录、运行中时的健康探针与 `/api/rsi/status` 摘要（阶段/轮次）、失败/不可用时的降级提示与脱敏原因；
  - 「启用后端：开/关」开关调用 RPC `setYanzhiti07SidecarEnabled({enabled})`，刷新按钮重新拉取；所有数据经 `@lib/rpc` 主进程架构，不直接访问文件系统/DB/HTTP。
  - 对 mock/异常返回做形态归一（未知状态回落 disabled、缺失字段不渲染 `undefined/NaN`），保持 1000 轮 UI 回归通过。
- 修改 `desktop/apps/studio/src/mainview/app/gateway-screen.tsx`：引入并渲染 `<Yanzhiti07SidecarCard />`。
- 修改 `desktop/apps/studio/src/shared/i18n.ts`：中英词典同步新增 26 个 `settings.yanzhiti07.*` key（保持 `i18n-parity.test.ts` 对齐）。
- 新增 `desktop/apps/studio/src/mainview/app/yanzhiti07-sidecar-card.test.tsx`：5 个 UI/逻辑测试（默认关闭+点击启用、运行中健康/RSI 摘要、失败降级、启用失败错误、异常形态数据不崩不漏脏值）。

### 1.2 控制面 / RPC 贯通
- 扩展 `desktop/apps/studio/src/bun/yanzhiti07-rpc-probe.ts`：
  - `getYanzhiti07SidecarView()`：聚合 `sidecar.getYanzhiti07Status()` + `readSidecarConfig()`（仅 mode/port/repoDir/pythonConfigured，**不回传 token**）+ 运行中时调用既有只读健康/RSI 探针，返回脱敏 `error`；
  - `setYanzhiti07SidecarEnabled(enabled)`：先 `updateSettings({ YANZHITI07_SIDECAR_MODE })`（device 域唯一真源），再调用 `startYanzhiti07()` / `stopYanzhiti07()`；失败不抛异常，返回 `{ok,status,error}`。
- 修改 `desktop/apps/studio/src/bun/rpc/index.ts`：AppRPC 类型与 handler 新增 `getYanzhiti07SidecarStatus` 与 `setYanzhiti07SidecarEnabled`，委托上述 helper；保留既有 `yanzhiti07Probe`。
- 扩展 `desktop/apps/studio/src/bun/yanzhiti07-probe-integration.test.ts`：覆盖默认 disabled 的 view、经 helper 真实启用/禁用 MERGED backend、view 的 health/rsi 摘要与非运行态置空、RPC 类型 + handler 接线静态门禁（含三方法正则断言）。

### 1.3 配置统一契约
- 新增 `contracts/merged-config-map.md`：唯一真源矩阵（DESK10 网关端口 10000、sidecar 端口 8655/8600–8699、sidecar 开关、数据根隔离、鉴权/token 加密项、Python/仓库目录、07 网关/模型目录/账本独立）、device 键清单、UI→RPC→settings→sidecar 数据流、冲突/漂移防线与长期收敛 backlog。
- 更新 `contracts/cross-stack-api-contract.md` 补充 `getYanzhiti07SidecarStatus` / `setYanzhiti07SidecarEnabled` 说明与配置映射引用。
- 更新 `README.md` 补充 UI 卡片入口、新增 RPC 方法和配置映射文件位置。

## 2. 测试命令与真实输出

工作目录 `D:\GIT\YANZHITI\MERGED\desktop\apps\studio`；`NO_PROXY=127.0.0.1,localhost,[::1],::1`；`bun test --isolate --timeout 60000`。

### 2.1 第 1 轮
- `bun x tsc --noEmit` → `tsc_exit=0 lines=0`（0 错误）
- `bun test src/shared/i18n-parity.test.ts src/mainview/app/yanzhiti07-sidecar-card.test.tsx` →
```
 10 pass
 0 fail
 638 expect() calls
Ran 10 tests across 2 files. [8.55s]
```
- `bun test src/bun/yanzhiti07-probe-integration.test.ts`（真实拉起 MERGED backend，经 helper 启停 + view 摘要）→
```
 3 pass
 0 fail
 38 expect() calls
Ran 3 tests across 1 file. [45.76s]
```
- `bun test src/mainview/app/main-layout/settings.test.tsx src/mainview/app/main-layout/settings-100-rounds.test.tsx src/mainview/app/all-features-1000-rounds.test.tsx src/mainview/app/button-audit.test.tsx` →
```
 21 pass
 0 fail
 79 expect() calls
Ran 21 tests across 4 files. [34.57s]
```
- `bun x vite build` → `vite_exit=0`，`✓ built in 10.98s`
- backend（`PYTHONPATH=MERGED/backend/src`，隔离 WORKING_DIR/SECRET_DIR，AUTH=false）`tests/unit/app` →
```
118 passed, 4 skipped, 1 warning in 20.80s
```

### 2.2 第 2 轮（复跑稳定性）
- UI/i18n/回归 6 文件：
```
 31 pass
 0 fail
Ran 31 tests across 6 files. [41.26s]
```
（含 `yanzhiti07-sidecar-card.test.tsx`、`i18n-parity`、`settings.test`、`settings-100-rounds`、`all-features-1000-rounds`、`button-audit`）
- sidecar/RPC 集成 + sidecar 单测/降级 3 文件：
```
 19 pass
 0 fail
 124 expect() calls
Ran 19 tests across 3 files. [26.59s]
```
（说明：首次与 1000 轮 UI/后端 pytest 并行重负载同时跑时曾出现 1 次集成测试瞬时失败；随后单独复跑 3 pass / 0 fail，并按相同 3 文件组合复跑 19 pass / 0 fail，属冷启动并发负载抖动，记录在限制中。）
- `bun x tsc --noEmit` → `tsc_exit=0 lines=0`；`bun x vite build` → `vite_exit=0`，`✓ built in 10.43s`
- backend `tests/unit/app` 第 2 轮 → `118 passed, 4 skipped`（见上轮；本轮并行再次跑出相同结果）

## 3. 限制与说明

1. **UI 仅嵌入现有网关设置页**：未新增独立 07 产品能力屏/多页面；未在打包后的 Electrobun 应用窗口里做实机人工走查（通过 happy-dom 组件测试 + RPC/真实 sidecar 集成验证）。
2. **双真源未合并**：只建立唯一真源映射与最小接线；07 的 `dual_model_gateway` 8000 与 DESK10 10000 仍并存不互联，07 `.env`/`config.yaml`/`auth.json` 与 DESK10 settings 互不同步；模型/网关配置映射仍在 backlog。
3. **Python 运行时未打包**：仍复用本机 Python313/隔离 venv；系统 editable install 指向原 07，裸 `import yanzhiti` 仍可能命中源仓；cwd/入口约束见 README。
4. **数据/环境依赖**：生产账本、`console/dist`、模型未纳入；缺账本测试显式 skipif；无交互桌面/Windows PowerShell 场景显式 skip；完整 UI 实机验证需真实桌面会话。
5. **集成测试并发抖动**：高并发重负载（多个重型测试同时跑）时后端冷启动+探活可能超出边界导致偶发失败；单跑/组合跑稳定通过，后续可在 CI 中避免同时压测或进一步放宽测试超时。
6. **源仓 07 持续外部变动**：M6 开始 dirty 274 → 结束 277，HEAD `9dd0f6a2` 未变；DESK10 HEAD `30c6e85` / dirty 54 全程一致。源仓均未写入。

## 4. 源仓对照

| 仓库 | M6 开始 HEAD / dirty | M6 结束 HEAD / dirty | 说明 |
|---|---|---|---|
| YANZHITI07 | `9dd0f6a2719ad364dfc950cc8b82e49f30f58ff4` / 274 | 同左 / 277 | HEAD 未变；dirty 波动为外部进程改动，非 M6 写入 |
| YANZHITIDESK10 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` / 54 | 同左 / 54 | 全程未变 |

M6 收口提交（代码 + 本报告）：见 `git log --oneline -3`（代码 `9febedf`）。
