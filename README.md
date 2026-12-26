# YANZHITI MERGED（M1→M5 合并基线）

本目录是 YANZHITI07（Python 后端）与 YANZHITIDESK10（TS 桌面）的**隔离合并工作副本**；源仓 `D:/GIT/YANZHITI/YANZHITI07` 与 `D:/GIT/YANZHITI/YANZHITIDESK10` 全程只读、未回写。M5 收口后基线 tag：`merged-m5-green`（见 `git log --oneline -5`）。

## 目录结构

```
MERGED/
├─ backend/                 # 来自 YANZHITI07（Python/FastAPI，排除 .git、_backup_*、logs、models、__pycache__、大账本、敏感 .env）
│  ├─ src/yanzhiti/         # FastAPI 应用、routers、agents、providers、channels 等
│  ├─ auto_evolve/          # 自进化引擎（engine/data 仅小体积配置/契约样本，不含生产账本）
│  ├─ dual_model_gateway/   # 模型网关（M1–M5 不启动）
│  ├─ core/ console/src/    # Frontend Foundry / core.processor 依赖源码
│  ├─ tests/                # unit/app、unit/auto_evolve 等（缺账本测试显式 skipif 保留护栏）
│  ├─ scripts/m1_cross_stack_probe.py   # 跨栈只读 e2e 探针（OS 临时端口 + mkdtemp 数据根）
│  ├─ run_backend.py / launch_backend.py / Makefile / conftest.py
│  └─ .env.example          # 非敏感环境模板
├─ desktop/                 # 来自 YANZHITIDESK10（apps/studio + 根配置 + .hutch devkit + docs/scripts/CHANGELOG）
│  ├─ node_modules/         # junction → C:\Users\LML\AppData\Local\yanzhiti-merged-desktop-node_modules（独立安装，不指源仓）
│  └─ apps/studio/src/bun/
│     ├─ yanzhiti07-sidecar.ts / yanzhiti07-sidecar.test.ts / yanzhiti07-sidecar-degrade.test.ts
│     ├─ yanzhiti07-rpc-probe.ts / yanzhiti07-probe-integration.test.ts
│     ├─ db/settings.ts     # 5 个 device 域 YANZHITI07_* 键（token 为加密项）
│     ├─ index.ts           # enabled 时异步拉起；close/before-quit/信号挂接 stop
│     ├─ control-server.ts  # yanzhiti07Probe / yanzhiti07Status
│     ├─ rpc/index.ts       # yanzhiti07Probe / getYanzhiti07SidecarStatus / setYanzhiti07SidecarEnabled
│     ├─ mainview/app/yanzhiti07-sidecar-card.tsx  # 设置页「本地 API 网关」内的 sidecar 状态/开关卡
│     └─ contracts/merged-config-map.md  # 双栈配置唯一真源与映射
├─ scripts/verify-merged.py   # M7 一键验证/CI 冒烟（默认受影响集；--full 全量；退出码反映成败）
├─ scripts/setup-merged-runtime.py  # M8 一键准备隔离 Python venv（最省磁盘；D 满时落 C 并 junction）
├─ contracts/cross-stack-api-contract.md
├─ contracts/merged-config-map.md
├─ reports/                 # m1/m2/m3/m4/m5 各波报告 + m1-e2e-probe.json
├─ README.md
└─ .gitignore
```

## 启动与回滚

### Backend（MERGED/backend）
```powershell
Set-Location D:\GIT\YANZHITI\MERGED\backend
# 方式一：CLI（run_backend.py 自动把 MERGED/backend/src 前置 sys.path）
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" run_backend.py app --host 127.0.0.1 --port 8655
# 方式二：后台 detached（相对本目录，python -m yanzhiti，PYTHONPATH 强制 MERGED/backend/src）
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" launch_backend.py --port 8655
```
- 不设 `PYTHONPATH` 时也必须经 `run_backend.py`/`launch_backend.py`/pytest root `conftest.py` 进入；Python313 系统环境存在指向原 07 的 editable install，裸 `import yanzhiti` 会命中 07。
- 健康探针：`GET http://127.0.0.1:8655/api/healthz`（主，公开）；`/api/health` 为 M7 兼容别名，返回同一聚合语义（200）。
- 只读跨栈：`GET http://127.0.0.1:8655/api/rsi/status`。

### Desktop（MERGED/desktop/apps/studio）
```powershell
Set-Location D:\GIT\YANZHITI\MERGED\desktop\apps\studio
bun x tsc --noEmit          # 0 错误
bun x vite build            # 构建前端产物（dist/ 已 ignore）
# 完整应用壳走 electrobun dev/build（需桌面会话）：
bun run dev
```

### Sidecar 开关与回滚
- 默认 `YANZHITI07_SIDECAR_MODE=disabled`：不 spawn、不探活、不建 pidfile/日志，行为与改前一致。
- UI 入口：设置 → 本地 API 网关 → 「YANZHITI07 后端（Sidecar）」卡片，展示状态/端口/pid/健康探针、`/api/rsi/status` 摘要、运行中时只读拉取的 07 模型清单（`/api/local-models/models`，回退 `/api/models`）与 DESK10 网关模型差异摘要（仅 07 有 / 仅 DESK10 有 / 共有），以及失败降级原因；全部通过 `getYanzhiti07SidecarStatus` / `setYanzhiti07SidecarEnabled` RPC 走既有主进程架构；配置真源见 `contracts/merged-config-map.md`。
- 开启：device 域设置 `YANZHITI07_SIDECAR_MODE=enabled`，配置 `YANZHITI07_REPO_DIR=D:\GIT\YANZHITI\MERGED\backend`（不含 `.env`），可选 `YANZHITI07_PYTHON` / `YANZHITI07_PORT`(8600–8699) / `YANZHITI07_API_TOKEN`(加密项)。同名环境变量可覆盖设置用于测试；`YANZHITI07_PROBE_DEADLINE_MS` 可覆盖探活总时限（默认 45s，单次请求 15s）。
- 回滚：改回 `disabled` 重启，或 revert sidecar 相关接线；任何 runner 故障只落到 `failed`/`unavailable`，不阻断壳启动。退出/信号路径与 `process.once("exit")` 会停止仅由本 sidecar 拉起的进程树（Windows `taskkill /PID <pid> /F /T`）。
- 孤儿清理：`YANZHITI07_SIDECAR_KILL_ORPHAN=0` 时只报告 `orphan_running`，不按进程名误杀。

## 测试命令（M5 实测全绿）

统一环境：Bun 1.5.0；Python = `C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe`。

### 1) Desktop 全量 bun test
```powershell
Set-Location D:\GIT\YANZHITI\MERGED\desktop\apps\studio
$env:NO_PROXY="127.0.0.1,localhost,[::1],::1"; $env:no_proxy=$env:NO_PROXY
bun test --isolate --timeout 60000
```
M5 最终：**6413 pass / 51 skip / 0 fail**，6464 tests / 664 files（445.23s）。
无交互桌面时 screen-stream 真截屏用例通过一次性能力探测显式 skip；Windows PowerShell 可用时 metadata fail-closed 用例如实 skip；均保留断言，可在有桌面/无 powershell 环境恢复执行。

### 2) Desktop 侧车 / 集成 / 降级
```powershell
bun test --isolate --timeout 200000 `
  src/bun/yanzhiti07-sidecar.test.ts src/bun/db/settings-scope.test.ts src/bun/proc-gate.test.ts `
  src/bun/yanzhiti07-probe-integration.test.ts src/bun/yanzhiti07-sidecar-degrade.test.ts
```
M5 实测：**28 pass / 0 fail**。覆盖默认 disabled、真实 MERGED backend 拉起 + `/api/rsi/status` 只读探针、退出回收、Python 缺失/早退/探活超时降级且无残留进程。

### 3) Backend 测试（强制 MERGED src，隔离数据根）
```powershell
Set-Location D:\GIT\YANZHITI\MERGED\backend
$env:PYTHONPATH="D:\GIT\YANZHITI\MERGED\backend\src"
$env:PYTHONDONTWRITEBYTECODE="1"
$env:YANZHITI_WORKING_DIR="C:\Users\LML\AppData\Local\Temp\deveco\m5-backend-data"
$env:YANZHITI_SECRET_DIR="C:\Users\LML\AppData\Local\Temp\deveco\m5-backend-secret"
$env:YANZHITI_AUTH_ENABLED="false"
$py="C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"
& $py -m pytest tests/unit/app -q -p no:cacheprovider --tb=short
& $py -m pytest tests/unit/auto_evolve -q -p no:cacheprovider --tb=line
```
M5 最终：
- `tests/unit/app`：**118 passed / 4 skipped / 0 failed**（37.19s）。
- `tests/unit/auto_evolve` 全量：**1215 passed / 22 skipped / 0 failed**（269.39s）。
- 缺生产账本类用例以显式 `skipif(reason=...)` 隔离（不删断言）；原依赖上游 07 git 历史的用例改为 MERGED 自包含夹具；`HarnessEvolution` 契约对齐当前函数式 API。

### 4) 隔离 Python 运行时准备（M8）
```powershell
Set-Location D:\GIT\YANZHITI\MERGED
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" scripts\setup-merged-runtime.py
# 磁盘不足时自动创建 C:\Users\LML\AppData\Local\yanzhiti-merged-backend-venv 并 junction 到 backend/.venv
```
- venv 使用 `--system-site-packages` 复用本机 fastapi/uvicorn/pytest 等依赖（最省磁盘、无需联网），并校验 `PYTHONPATH=backend/src` 下 `import yanzhiti` 来源为 MERGED；`backend/.venv` 与 `runtime/` 已在 `.gitignore`，不提交 git。
- 回滚：删除 `backend/.venv` junction（`cmd /c rmdir backend\.venv`）并删除 C 盘目标目录，sidecar/verify 自动回退 `backend/runtime/python` → `MERGED/runtime/python` → 系统 Python。

### 5) 一键验证 / CI 冒烟（M7/M8）
```powershell
Set-Location D:\GIT\YANZHITI\MERGED
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" scripts\verify-merged.py          # 默认：受影响 desktop 测试 + tsc + vite build + backend app/auto_evolve 子集 + e2e 探针
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" scripts\verify-merged.py --full   # 全量 desktop bun test + 全量 auto_evolve
```
- 退出码 0 仅当所有步骤通过；探针结果写系统临时目录（不污染工作树），断言 `healthz/health/rsi` 均 200、无业务写入、子进程已回收、端口已释放；脚本开头会打印实际使用的 Python 及其来源（优先 `backend/.venv` 隔离运行时）。

### 6) 跨栈只读 e2e 探针
```powershell
Set-Location D:\GIT\YANZHITI\MERGED\backend
& "C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe" scripts\m1_cross_stack_probe.py
```
M5 实测：`ok=true`，OS 临时端口 55238、隔离临时数据根、`/api/healthz` 200、`/api/rsi/status` 200（913.5ms）、`backend_changed_files=[]`、无残留进程。

## 已知限制

1. **D: 盘空间不足**：独立 `node_modules` 物理位于 `C:\Users\LML\AppData\Local\yanzhiti-merged-desktop-node_modules`，由 `MERGED/desktop/node_modules` junction 接入（已脱离源仓 DESK10）；换机需重新 `bun install --frozen-lockfile`。
2. **Python 环境与运行时发现**：未建内嵌安装包；已提供 `scripts/setup-merged-runtime.py` 一键准备隔离 venv（D 盘空间不足时落 C 盘并 junction 到 `backend/.venv`，不提交 git）；sidecar 解析顺序为显式 `YANZHITI07_PYTHON` → `backend/.venv` → `backend/runtime/python` → `MERGED/runtime/python` → `<dataDir>/engines/yanzhiti07/.venv` → 系统 Python 3.11–3.13；verify 脚本优先使用该隔离 venv 并打印来源。系统 Python313 的 editable install 指向原 07，必须经 `run_backend.py`/`launch_backend.py`/pytest root conftest 或 `PYTHONPATH=MERGED/backend/src` 进入；裸 `import yanzhiti` 仍可能命中源 07。部署隔离运行时：在 `MERGED/backend/.venv`（或 `MERGED/runtime/python`）放入带 fastapi/uvicorn/依赖的 Python 3.11–3.13 解释器，sidecar 会自动优先选用并注入 `PYTHONPATH=<repo>/src`；回滚时删除该目录即回退系统 Python。
3. **探活端点**：`/api/healthz` 为主（200）；`/api/health` 为 MERGED 内 M7 兼容别名（同一聚合语义、200），sidecar 仍优先 healthz 并保留回退。
4. **数据/账本**：`auto_evolve/engine/data` 仅带小体积配置/契约样本，不含生产账本；`foundry_health.py` 需显式 `--ledger`；`backend/console/dist` 未纳入。
5. **范围边界**：未做产品化 UI 屏、双网关/双 RSI/双设置真源整合、模型配置映射、安装器内嵌 Python 运行时；未调真模型/联网。
6. **模型可见性只读摘要**：07 侧 `/v1/models` 实测 404，UI 使用实际只读端点 `/api/local-models/models`（回退 `/api/models`）；DESK10 对比清单来自网关本地/静态可见模型（不调用外部云端、不改网关转发）；该差异仅展示，不合并模型目录。
7. **桌面测试环境**：无交互桌面会话时真实截屏/推流用例显式 skip；Windows PowerShell 环境跳过 fail-closed 无 powershell 用例；这两类在有对应环境补跑即可。
8. **源仓**：07 仍受外部自进化/人工进程持续修改（dirty 波动），DESK10 只读未变；合并基线以 MERGED 独立 git 与 tag `merged-m5-green` 为准。
