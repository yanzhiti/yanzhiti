# M11 小波：只读「RSI / Foundry 状态」可见面板

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED`；源仓 `YANZHITI07` / `YANZHITIDESK10` 只读，未写入、未启停其进程；未联网、未调真模型、未写密钥、未提交 git。
- 基线 HEAD：`f5da9b052fde1f0c24584c83f8bd82497ca9c105`（M9 CI 门禁提交）。

## 结论（先行）

- **PASS**：desktop studio 已接线 YANZHITI07 侧车（既有只读 RPC `getYanzhiti07SidecarStatus`），无需硬改架构。
- 新增只读面板 `RsiFoundryStatusPanel`，挂载到既有 System 工作区「RSI」屏顶部（`RsiScreen`），展示侧车健康状态与 `/api/rsi/status` 关键字段（phase / running / halted / current_round / total_rounds / tokens_used·budget / ts 心跳），并对未配置/未运行/不可达/异常形态给出明确降级态；**无新增写操作、无外部网络、无新依赖**。
- 新增 5 个桌面单测（正常态、未配置降级、失败不可达、运行中探针不可达、异常形态不崩）。
- 验证全绿：受影响 bun test `16 pass / 0 fail`，`tsc --noEmit` exit 0，`vite build` exit 0，`python scripts/ci-gate.py` **gate: PASS / pass=true / exit 0**。

## 只读盘点结论

- **studio 结构**：`src/mainview/app/main-layout/index.tsx` 按 `activeApp` 渲染屏；System 工作区（`nav-workspace.ts`）已含 `rsi` 应用，渲染 `src/mainview/app/rsi-screen.tsx`。
- **侧车调用方式**：UI 统一经 `src/bun/rpc/index.ts` 的 `getYanzhiti07SidecarStatus` → `yanzhiti07-rpc-probe.ts#getYanzhiti07SidecarView()` 返回 `{status, config, health, rsi, models}`；`rsi` 为对 `/api/rsi/status` 的只读探针结果（`ok/status/error/data`）。现有 `yanzhiti07-sidecar-card.tsx` 挂载在设置→本地 API 网关，且含启用/禁用写操作，不适合直接复用为纯只读屏。
- **backend 只读端点**：`GET /api/healthz`（`routers/healthz.py`，聚合 status/service/version/uptime/components）、`GET /api/rsi/status`（`routers/rsi.py`，返回 `engine.rsi_loop.status()`，实键含 `phase/running/halted/current_round/total_rounds/tokens_used/budget/ts` 等，快照来自 CI e2e probe）。

## 改动文件表

| 文件 | 类型 | 说明 |
|---|---|---|
| `desktop/apps/studio/src/mainview/app/rsi-foundry-status-panel.tsx` | 新增 | 只读面板：复用 `getYanzhiti07SidecarStatus` 轮询 + 形态归一 + 降级态；仅刷新按钮，无写操作 |
| `desktop/apps/studio/src/mainview/app/rsi-foundry-status-panel.test.tsx` | 新增 | 5 个 bun 单测（happy-dom + react-query，仿 M5/M6 侧车卡写法） |
| `desktop/apps/studio/src/mainview/app/rsi-screen.tsx` | 修改 | 在 RSI 屏滚动区顶部渲染 `<RsiFoundryStatusPanel />` |
| `desktop/apps/studio/src/shared/i18n.ts` | 修改 | 中英字典同步新增 `rsiFoundry.*` 15 个 key（保持 `i18n-parity.test.ts` 对齐） |
| `reports/m11-studio-status-screen.md` | 新增 | 本报告 |
| `reports/ci-gate-latest.json` | 修改（运行门禁刷新） | CI gate 最新结果，`pass: true` |

未改动 `scripts/ci-gate.py`、未启停 daemon/Python 服务/watchdog。

## 命令与真实输出数字

工作目录：`D:\GIT\YANZHITI\MERGED\desktop\apps\studio`（bun 测试设 `NO_PROXY=127.0.0.1,localhost,[::1],::1`）。

1. 受影响 bun test（新面板 + 既有侧车卡 + i18n 对齐）：
```
 16 pass
 0 fail
 686 expect() calls
Ran 16 tests across 3 files. [3.06s]
```
（`rsi-foundry-status-panel.test.tsx` 5 个用例全部通过。）

2. `bun x tsc --noEmit` → `tsc_exit=0`（0 错误）
3. `bun x vite build` → `vite_exit=0`，`✓ built in 17.49s`
4. `python scripts/ci-gate.py`（工作目录 `D:\GIT\YANZHITI\MERGED`）：
```
=== SUMMARY ===
PASS  desktop-affected-bun-test  exit=0  116.46s
PASS  studio-typecheck  exit=0  6.81s
PASS  studio-vite-build  exit=0  4.87s
PASS  backend-unit-app  exit=0  18.12s
PASS  backend-auto-evolve-subset  exit=0  29.87s
PASS  cross-stack-e2e-probe  exit=0  14.87s
OVERALL: PASS
=== CI GATE SUMMARY ===
git_head: f5da9b052fde1f0c24584c83f8bd82497ca9c105
setup: PASS
verify: PASS
gate: PASS
gate_exit=0
```
门禁内桌面受影响单测：`119 pass / 6 skip / 0 fail / 1094 expect() calls / 125 tests across 14 files`；backend app：`120 passed, 4 skipped`；auto_evolve subset：`101 passed, 1 skipped`；cross-stack probe：`ok: true`、`no_business_writes: true`、healthz/health/rsi 均 200。

## 已知限制

1. 面板嵌入既有「RSI」屏顶部，未新增独立 app id/侧边栏入口，避免扩大导航与 VIP/工作区结构改动范围。
2. 面板为只读展示；侧车启停仍由设置页既有 `Yanzhiti07SidecarCard` 承担，本次未修改其写行为。
3. 未在打包后的 Electrobun 桌面窗口做实机人工走查；验证为 happy-dom 组件单测 + tsc/vite + CI 门禁。
4. `/api/rsi/status` 可选字段缺失时显示 `-`，心跳取 `data.ts`（或 `heartbeat`/`heartbeat_at`）；未发现字段时不臆造。
5. 若侧车未启用或未运行，面板仅展示降级提示，不会主动拉起后端、不写业务数据。

## 复核用 git status

```
 M desktop/apps/studio/src/mainview/app/rsi-screen.tsx
 M desktop/apps/studio/src/shared/i18n.ts
 M docs/ci-gate.md
 M reports/ci-gate-latest.json
?? desktop/apps/studio/src/mainview/app/rsi-foundry-status-panel.test.tsx
?? desktop/apps/studio/src/mainview/app/rsi-foundry-status-panel.tsx
?? reports/m10-ci-gate-negative-tests.md
?? reports/m11-studio-status-screen.md
?? tests/
```
说明：`docs/ci-gate.md`、`reports/m10-ci-gate-negative-tests.md`、`tests/` 为任务开始前既有脏/未跟踪项，本次未改动；`reports/ci-gate-latest.json` 由本次运行 `ci-gate.py` 刷新。
