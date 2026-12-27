# YANZHITI_DESK 配置映射与唯一真源契约（M6）

- 日期：2026-12-27
- 目标：明确 YANZHITIDESK10（桌面，`merged/desktop`）与 YANZHITI07（后端，`merged/backend`）在合并态下的关键配置归属，避免双真源漂移；本波只做最小接线与兼容，不做双向同步。
- 适用范围：`YANZHITI_DESK/desktop`、`YANZHITI_DESK/backend`；不改变源仓 `YANZHITIDESK10` / `YANZHITI07`。

## 1. 唯一真源矩阵

| 配置域 | 唯一真源（写方） | 读取/消费方 | 07 侧对应项 | 合并态规则 |
|---|---|---|---|---|
| 桌面网关端口（OpenAI/Anthropic/Responses 聚合） | DESK10 `settings` device 域 `GATEWAY_PORT`（默认 `10000`，`GATEWAY_ENABLED` 默认 `1`） | DESK10 `gateway.ts`、`gateway-screen.tsx`、sidecar 端口预检 | `dual_model_gateway/config.yaml` `server.port: 8000`（独立进程，不同时启动） | **唯一真源 = DESK10**；07 gateway 不自动启动、不接入 PoC；sidecar 预检 `07_port != GATEWAY_PORT` 且排除 `8000/10000/18080/19782` |
| 07 sidecar 应用端口 | DESK10 `settings` device 域 `YANZHITI07_PORT`（默认 `8655`，范围 `8600–8699`）；环境变量 `YANZHITI07_PORT` 仅测试/运维覆盖 | DESK10 `yanzhiti07-sidecar.ts`、`rpc-probe`、UI 状态卡、契约探针 | 07 `cli/app_cmd.py --port`（源码默认 `8655`） | **唯一真源 = DESK10 settings**（env 为显式覆盖）；sidecar 启动 argv 显式传入，07 自身不持久化端口到共享配置；契约说明“任务所述 8665 以源码 8655 为准” |
| 07 sidecar 开关 | DESK10 `settings` device 域 `YANZHITI07_SIDECAR_MODE`（默认 `disabled`） | DESK10 `index.ts` 启动链、控制面 `yanzhiti07Status`、RPC `getYanzhiti07SidecarStatus` + `setYanzhiti07SidecarEnabled`、UI 网关设置页状态卡 | 无（07 不感知） | **唯一真源 = DESK10 settings**；UI 开关先持久化 settings 再调用 sidecar 状态机；env `YANZHITI07_SIDECAR_MODE` 仅测试覆盖 |
| 07 后端数据根 | DESK10 `getDataDir()/engines/yanzhiti07/`（`data/`、`secret/`、`logs/`、`node_modules` 无关） | sidecar `buildSidecarEnv` 注入；07 `constant.py` 的 `WORKING_DIR`/`SECRET_DIR` | 07 默认 `~/.yanzhiti` / `~/.yanzhiti.secret`（合并态禁止触达） | **唯一真源 = DESK10 数据目录子树**；通过 `YANZHITI_WORKING_DIR`/`YANZHITI_SECRET_DIR` 隔离；07 仓库根 `.env` 禁止随副本携带（`repo_env_not_allowed`） |
| 桌面数据根 / 账号库 | DESK10 `YANZHITI_DATA_DIR ?? getUserDataDir()`（`desktop/apps/studio/src/bun/paths.ts`） | DESK10 SQLite（device/account）、backup、sidecar、control socket | 07 不直接读写 DESK10 SQLite | **唯一真源 = DESK10**；sidecar 只落在其 `engines/yanzhiti07/` 子树；不写 07 生产 `reports/`/账本 |
| 07 后端鉴权 | 07 进程内 `YANZHITI_AUTH_ENABLED`（sidecar 固定注入 `false`，单机仅回环 `127.0.0.1`）；需开启时 token 存 DESK10 device 域加密项 `YANZHITI07_API_TOKEN` | sidecar `buildSidecarEnv`、`probeYanzhiti07RsiStatus`（Bearer 头） | 07 `app/auth.py`（`YANZHITI_AUTH_ENABLED`、JWT/多租户） | **默认唯一口径 = 回环单用户免鉴权**；如需鉴权，凭据唯一存放在 DESK10 加密 settings（`ENCRYPTED_KEYS`），不写 07 `.env`/不进日志/不进 RPC 回传 |
| 07 Python 解释器 | DESK10 `settings` device 域 `YANZHITI07_PYTHON`（显式指定优先）；未指定时由 sidecar 按隔离副本优先级解析：`<repo>/.venv` → `<repo>/runtime/python` → `<YANZHITI_DESK>/runtime/python`（即 repo 同级 runtime）→ `<dataDir>/engines/yanzhiti07/.venv` → 系统 3.11–3.13 探测；env `YANZHITI07_PYTHON` 测试覆盖 | sidecar `resolve07Launch` | 07 `pyproject.toml requires-python 3.11–3.13` | **唯一真源 = DESK10 settings（显式）/检出目录（隔离 venv/runtime）**；`scripts/setup-merged-runtime.py` 可一键生成 `backend/.venv`（默认 `--system-site-packages` 省盘，D 盘不足自动落 C 盘 junction，不进 git）；不写系统 PATH、不建全局 venv；本机回退 `C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe`；启动时始终注入 `PYTHONPATH=<repo>/src` 覆盖系统 editable install |
| 07 只读副本目录 | DESK10 `settings` device 域 `YANZHITI07_REPO_DIR`（测试环境变量 `YANZHITI07_REPO_DIR` 覆盖） | sidecar `resolve07Launch`（要求 `src/yanzhiti/app/_app.py`、拒绝 `.env`） | 07 仓库自身 | **唯一真源 = DESK10 settings**；合并态指向 `YANZHITI_DESK/backend` 或冻结只读副本 |
| 07 模型可见性（只读） | DESK10 `getYanzhiti07SidecarView()`（运行中只读 GET 07 `/api/local-models/models`，失败回退 `/api/models`） | Desktop UI `Yanzhiti07SidecarCard`、`Gateway.listGatewayModelIdsForView()`（本地/静态可见模型） | 07 `app/routers/local_models.py`、`providers.py` | **只读展示，不合并模型目录/不改网关转发**；`/v1/models` 在 07 app 为 404；失败只降级提示 |
| 07 模型网关上游/模型目录 | 07 `dual_model_gateway/config.yaml` / `providers/provider_manager.py`（独立配置文件） | 仅 07 gateway 进程 | 同左 | **合并态不合并模型目录**；不把 DESK10 `/v1/models` 与 07 `/v1/models` 并集、不 fallback；长期收敛到 backlog（见 §4） |
| 07 RSI/Foundry 账本 | 07 `auto_evolve/engine/data/*`（生产账本不随 YANZHITI_DESK 携带；仅小体积配置/契约样本） | 07 `/api/rsi/status` 只读、`foundry_health.py --ledger` | 同左 | **DESK10 不写 07 账本**；sidecar 仅只读 `/api/rsi/status`；YANZHITI_DESK 的 `auto_evolve/engine/data` 不是生产真源，需外部传入账本 |
| 遥测/健康端点 | 07 FastAPI 公开端点 `/api/healthz`（主）；`/api/health` 为 M7 新增兼容别名（同一语义，200） | sidecar 探活、e2e 探针、契约文档 | 07 `app/routers/healthz.py`（`router` + `health_alias_router`） | **唯一主探活 = `/api/healthz`**；sidecar 优先 `/api/healthz`、回退 `/api/health`；别名仅在 YANZHITI_DESK/backend 新增 |

## 2. 桌面 settings device 域键（合并态唯一真源）

| 键 | 默认 | 作用域 | 加密 | 备注 |
|---|---|---|---|---|
| `GATEWAY_PORT` | `10000` | device | 否 | DESK10 既有键，sidecar 预检冲突 |
| `GATEWAY_ENABLED` | `1` | device | 否 | DESK10 既有键 |
| `GATEWAY_API_KEY` | `""` | device | 是 | DESK10 既有键 |
| `YANZHITI07_SIDECAR_MODE` | `disabled` | device | 否 | M3 新增；UI 启停写此键 |
| `YANZHITI07_PORT` | `8655` | device | 否 | M3 新增 |
| `YANZHITI07_PYTHON` | `""` | device | 否 | M3 新增 |
| `YANZHITI07_REPO_DIR` | `""` | device | 否 | M3 新增 |
| `YANZHITI07_API_TOKEN` | `""` | device | 是（`ENCRYPTED_KEYS`） | M3 新增；RPC 不回传 |

## 3. 控制面 / RPC 数据流（不经绕过架构的旁路）

```
Desktop 设置页「本地 API 网关」→ Yanzhiti07SidecarCard
  ├─ 读：rpcClient.getYanzhiti07SidecarStatus()
  │        → bun/rpc/index.ts handler → getYanzhiti07SidecarView()
  │        → sidecar.getYanzhiti07Status() + readSidecarConfig()
  │        → running 时只读 GET /api/healthz + GET /api/rsi/status（经 probe*）
  ├─ 写：rpcClient.setYanzhiti07SidecarEnabled({enabled})
  │        → bun/rpc/index.ts handler → setYanzhiti07SidecarEnabled()
  │        → updateSettings(YANZHITI07_SIDECAR_MODE) [唯一真源]
  │        → sidecar.startYanzhiti07()/stopYanzhiti07()（状态机/pidfile/清理）
  └─ 兼容：control-server `yanzhiti07Status`/`yanzhiti07Probe` 直接读 sidecar 模块（CLI/外部脚本）
```
- 渲染层不直接访问文件系统/settings DB/HTTP；全部经既有 RPC 到主进程。
- RPC 回传字段仅：`status{state,port,pid,reason,repoDir,startedAt,lastProbeAt}`、`config{mode,port,repoDir,pythonConfigured}`、`health`/`rsi` 摘要、脱敏 `error`；**不回传 `apiToken`**。
- 开关持久化语义：`setYanzhiti07SidecarEnabled` 先写 settings 再调状态机；即使启动失败，下一次启动仍按用户持久化意图尝试并降级，不静默回滚开关值。

## 4. 冲突与漂移防线

1. **端口冲突 fail-closed**：sidecar 启动前校验 `YANZHITI07_PORT` 属于 `8600–8699`、不等于保留端口 `8000/10000/18080/19782`、不等于 DESK10 `GATEWAY_PORT`；被占 → `failed(port_in_use)`，不抢占、不自动换端口。
2. **数据根隔离**：sidecar env 白名单，仅注入隔离 `WORKING_DIR`/`SECRET_DIR`；拒绝含 `.env` 的 repo；不继承宿主密钥环境；日志脱敏。
3. **默认关闭回滚**：`YANZHITI07_SIDECAR_MODE=disabled` 时不 spawn/不探活/不建 pidfile/日志；UI 只展示「已关闭」，任何故障只展示降级信息，不影响桌面其他功能。
4. **不做双向同步**：DESK10 settings 与 07 `.env`/`config.yaml`/`auth.json`/`~/.yanzhiti` 互不写入；07 模型/网关配置保持独立；需要跨栈读取的能力优先走只读 API 契约（`contracts/cross-stack-api-contract.md`）。
5. **长期收敛 backlog（不在本波实现）**：双网关二选一（建议 07 仅保留 `route_plan`/`experience_router` 经只读接口被 DESK10 调用，网关统一到 DESK10 `10000`；若 07 走服务端部署则 DESK10 作客户端只连远端 07）；双 RSI 归属与双设置真源合并需在基线冻结后单独立项。

## 5. 版本与证据索引

- sidecar 开关/键定义：`desktop/apps/studio/src/bun/db/settings.ts`（`SETTINGS_SCOPE`/`DEFAULTS`/`ENCRYPTED_KEYS`）
- sidecar 状态机/隔离/端口预检：`desktop/apps/studio/src/bun/yanzhiti07-sidecar.ts`
- RPC 聚合与开关：`desktop/apps/studio/src/bun/yanzhiti07-rpc-probe.ts`、`rpc/index.ts`
- UI：`desktop/apps/studio/src/mainview/app/yanzhiti07-sidecar-card.tsx`、`gateway-screen.tsx`
- 契约：`contracts/cross-stack-api-contract.md`
- 07 入口/探活/配置：`backend/src/yanzhiti/cli/app_cmd.py`、`backend/src/yanzhiti/app/routers/healthz.py`、`backend/src/yanzhiti/constant.py`
