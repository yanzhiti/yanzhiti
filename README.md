# YANZHITI MERGED（M1 新目录波）

本目录是 YANZHITI07（Python 后端）与 YANZHITIDESK10（TS 桌面）的**隔离合并工作副本**，源仓 `D:/GIT/YANZHITI/YANZHITI07` 与 `D:/GIT/YANZHITI/YANZHITIDESK10` 全程只读、未回写。

## 目录布局

```
MERGED/
├─ backend/                 # 来自 YANZHITI07 的源码/测试/配置（已排除 .git、_backup_*、logs、.yanzhiti-data、models、__pycache__、大二进制、.env）
│  ├─ src/                  # yanzhiti FastAPI 应用与核心库
│  ├─ auto_evolve/          # 自进化引擎（不含 engine/data 大账本/模型权重）
│  ├─ dual_model_gateway/   # 模型网关（M1 不启动）
│  ├─ tests/                # 单测/集成测试（选定子集可跑）
│  ├─ scripts/m1_cross_stack_probe.py   # 跨栈只读 e2e 探针
│  ├─ pyproject.toml / setup.py / run_backend.py / launch_backend.py / Makefile
│  └─ .env.example          # 最小非敏感环境模板
├─ desktop/                 # 来自 YANZHITIDESK10（apps/studio 源码/测试/配置；node_modules 以只读 junction 复用源仓）
│  └─ apps/studio/src/bun/
│     ├─ yanzhiti07-sidecar.ts        # 方案 B 最小 PoC 侧车
│     ├─ yanzhiti07-sidecar.test.ts   # 侧车单测（mock spawn/probe）
│     ├─ db/settings.ts               # 新增 5 个 device 域 YANZHITI07_* 键
│     ├─ index.ts                     # enabled 时异步拉起；退出/信号挂接 stop
│     ├─ control-server.ts            # yanzhiti07Probe / yanzhiti07Status
│     └─ rpc/index.ts                 # yanzhiti07Probe RPC
├─ contracts/cross-stack-api-contract.md
├─ reports/m1-merge-result.md
├─ reports/m1-e2e-probe.json          # e2e 探针最近一次输出
└─ README.md
```

## 如何运行与测试

> 本机可用 Python：`C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe`（已装 fastapi/uvicorn/pytest/httpx/click/dotenv）。Bun 使用本机 `bun`。

### 1) Desktop 侧车/设置/子进程门禁单测

```powershell
Set-Location D:\GIT\YANZHITI\MERGED\desktop\apps\studio
$env:NO_PROXY="127.0.0.1,localhost,[::1],::1"; $env:no_proxy=$env:NO_PROXY
bun test --isolate --timeout 60000 src/bun/yanzhiti07-sidecar.test.ts src/bun/db/settings-scope.test.ts src/bun/proc-gate.test.ts
```

### 2) Backend 关键单测子集

```powershell
Set-Location D:\GIT\YANZHITI\MERGED\backend
$env:PYTHONPATH="D:\GIT\YANZHITI\MERGED\backend\src"
$env:YANZHITI_WORKING_DIR="C:\Users\LML\AppData\Local\Temp\deveco\m1-unit-data"
$env:YANZHITI_SECRET_DIR="C:\Users\LML\AppData\Local\Temp\deveco\m1-unit-secret"
$env:YANZHITI_AUTH_ENABLED="false"
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" -m pytest `
  tests/unit/agents/app_routers/test_healthz.py `
  tests/unit/app/routers/test_healthz_registry_probe.py `
  tests/unit/app/test_agents_ordering.py `
  tests/unit/app/test_backup_route_helpers.py `
  tests/unit/app/routers/test_stats_router.py `
  -q --no-header -p no:cacheprovider --rootdir "D:\GIT\YANZHITI\MERGED\backend"
```

### 3) 跨栈只读 e2e 探针

```powershell
Set-Location D:\GIT\YANZHITI\MERGED\backend
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" scripts\m1_cross_stack_probe.py
```

探针在临时端口（8610–8699 内选空闲）启动本地 07 app，隔离 `YANZHITI_WORKING_DIR`/`YANZHITI_SECRET_DIR` 到临时目录，调用 `/api/healthz` + `/api/rsi/status`，结束回收子进程，并对 `backend/src`、`auto_evolve/engine/data`、`dual_model_gateway` 前后快照比对，确认无业务写入（`backend_changed_files=[]`）。输出写入 `MERGED/reports/m1-e2e-probe.json`。

## 开关与回滚

- 默认 `YANZHITI07_SIDECAR_MODE=disabled`：不 spawn、不探活、不建 pidfile/日志，行为与改前一致。
- 开启：device 域设置 `YANZHITI07_SIDECAR_MODE=enabled`，并配置 `YANZHITI07_REPO_DIR`（应指向不含 `.env` 的 07 副本，如 `D:\GIT\YANZHITI\MERGED\backend`）、可选 `YANZHITI07_PYTHON`/`YANZHITI07_PORT`(8600–8699)。同名环境变量可覆盖设置用于测试。
- 关闭/回滚：改回 `disabled` 重启（或代码层 revert 侧车相关接线），任何 runner 故障只落到 `failed`/`unavailable`，不阻断桌面壳启动。
- 孤儿清理：`YANZHITI07_SIDECAR_KILL_ORPHAN=0` 时只报告 `orphan_running`、不杀进程；默认仅按 pidfile 记录的 pid 杀进程树（Windows `taskkill /PID <pid> /F /T`），绝不按进程名误杀。

## 已知边界

1. 07 当前快照实际注册的公开探活是 `/api/healthz`；`/api/health` 实测 404。sidecar 先探 `/api/healthz`、失败再回退 `/api/health`。
2. 未实现产品化 UI 屏、未统一双网关/双 RSI/双设置真源、未映射模型配置、未调真模型/联网。
3. Python 运行时未打进安装器；PoC 复用本机 Python 或隔离 venv。
4. `desktop/node_modules` 与 `desktop/apps/studio/node_modules` 是指向源仓依赖的只读 junction，未复制依赖；脱离本机时需自行 `bun install`。
5. `tsc --noEmit` 在合并副本中仍有基线环境类报错（electrobun 类型解析、未复制的 `docs/forensics` fixture 等）；本次修改的 `yanzhiti07-sidecar.ts` 无 typecheck 报错。
6. 源仓 07 在 M1 期间被外部操作更新了 HEAD（`ec7d8b71` → `9dd0f6a2`，见 `reports/m1-merge-result.md`），非本任务写入。
