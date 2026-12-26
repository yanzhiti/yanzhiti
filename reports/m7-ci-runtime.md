# M7 一键验证 / 运行时发现 / /api/health 兼容 最终可用化报告

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED`；源仓 `YANZHITI07` / `YANZHITIDESK10` 只读、未写入、未提交、未启停其进程；未调真模型、未联网。
- 起始状态：工作树干净、HEAD `e09d78e`（M6 收口）；M7 代码提交 `2e7159a feat(m7): add verify sql/ci script, runtime python discovery, health alias and tests`，本报告提交后打 tag `merged-m7-green`。

## 1. 改动清单

### 1.1 一键验证 / CI 冒烟脚本
- 新增 `MERGED/scripts/verify-merged.py`：
  - 默认流程：desktop 受影响 14 文件测试（i18n parity、sidecar UI 卡、settings 回归、sidecar 单测/降级/真实 RPC 集成、backup、screen-stream、clipboard/codemode/doom-loop）→ `bun x tsc --noEmit` → `bun x vite build` → backend `tests/unit/app` → `tests/unit/auto_evolve` 关键子集 → 跨栈 e2e 探针（`probe --report <临时目录>`，断言 `healthz`/`health`/`rsi_status` 均 200、无业务写入、`child_reaped`、`port_released`）。
  - `--full`：第 1 步换桌面全量 `bun test --isolate --timeout 60000`，第 5 步换全量 `tests/unit/auto_evolve`；步骤顺序/退出码不变。
  - 环境自检：自动定位可用 bun.exe（ORCA/常见位置）与带 fastapi/uvicorn/pytest 的 Python（可用 `MERGED_PYTHON`/`MERGED_BUN` 覆盖）；backend 隔离 `PYTHONPATH=MERGED/backend/src`、临时 `WORKING_DIR`/`SECRET_DIR`、`YANZHITI_AUTH_ENABLED=false`、`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`。
  - 退出码 0 仅当全部步骤 + 探针断言通过；输出每步 exit/耗时 + SUMMARY JSON；临时目录自动清理，不污染 MERGED 工作树。
- `backend/scripts/m1_cross_stack_probe.py`：新增 `--report` 可选覆盖输出路径（默认仍为 `reports/m1-e2e-probe.json`）；报告新增 `child_pid`/`child_reaped` 供 CI 断言无残留进程。

### 1.2 Python 运行时发现与打包/部署说明
- `desktop/apps/studio/src/bun/yanzhiti07-sidecar.ts` 新增 `bundledPythonCandidates()`，`resolve07Launch` 解析优先级：
  1. 显式 `YANZHITI07_PYTHON`（settings/env，缺失时返回 `python_not_found`）；
  2. 检出自带 `<repoDir>/.venv`；
  3. 检出内 `<repoDir>/runtime/python`；
  4. `<MERGED>/runtime/python`（`repoDir/../runtime/python`）；
  5. sidecar 数据根 `<dataDir>/engines/yanzhiti07/.venv`；
  6. 系统探测 Python 3.11–3.13。
  - Windows 候选 `Scripts/python.exe` / `python.exe`，POSIX 候选 `bin/python` / `python`。
  - 启动仍始终注入 `PYTHONPATH=<repoDir>/src`、隔离 `YANZHITI_WORKING_DIR`/`SECRET_DIR`、仅 `127.0.0.1`。
- 新增 sidecar 单测：验证 `backend/.venv` 优先、删除后落到 `MERGED/runtime/python`、再删除后回退系统探测且探测次数正确。
- 新增 `backend/tests/unit/app/test_runtime_import_source.py`：
  - 不设 `PYTHONPATH` 经 root `conftest` 导入 `yanzhiti.__file__` 必须位于 `MERGED/backend/src`；
  - `launch_backend.build_launch(8655)` 的 argv=`python -m yanzhiti app --host 127.0.0.1 --port 8655`、cwd=`MERGED/backend`、`PYTHONPATH=MERGED/backend/src`。
  - 实测导入来源：`D:\GIT\YANZHITI\MERGED\backend\src\yanzhiti\__init__.py`。
- 更新 `contracts/merged-config-map.md`、`contracts/cross-stack-api-contract.md`、`README.md`：写明运行时发现顺序、部署隔离 venv/runtime 的方式、回滚（删除隔离目录即回退系统 Python）及 editable-install 隔离启动方式。

### 1.3 `/api/health` 兼容别名
- `backend/src/yanzhiti/app/routers/healthz.py`：新增独立 `health_alias_router` 与 `GET /health`，直接复用 `healthz(request)`，返回与 `/api/healthz` 相同聚合语义（仅 MERGED/backend，不改源仓）。
- `backend/src/yanzhiti/app/routers/__init__.py`：注册 `health_alias_router`（在既有 `/api` 前缀下即 `/api/health`；`auth.py` 公开路径已包含 `/api/health`）。
- `backend/tests/unit/agents/app_routers/test_healthz.py`：新增别名一致性测试（状态/服务/组件/版本/平台/Python 字段一致且含 uptime）。
- 契约 / README / 探针同步更新：`/api/healthz` 仍为主探活，`/api/health` 别名 200 同语义；sidecar 继续优先 healthz 并保留回退。

## 2. 命令与真实输出

### 2.1 一键验证脚本（默认模式）
```
> Set-Location D:\GIT\YANZHITI\MERGED
> python scripts\verify-merged.py
[第一次运行：探针断言误把 steps.healthz.ok 当判据（探针实际字段为 health_ok + status），
 其余 5 步全 PASS；修正 verify-merged.py parse_probe 后复跑]

PASS  desktop-affected-bun-test  exit=0  82.28s
  （118 pass / 6 skip / 0 fail，Ran 124 tests across 14 files）
PASS  studio-typecheck  exit=0  6.77s      （tsc exit 0, 0 行错误）
PASS  studio-vite-build  exit=0  3.79s     （vite exit 0）
PASS  backend-unit-app  exit=0  16.22s     （120 passed, 4 skipped）
PASS  backend-auto-evolve-subset  exit=0  13.79s  （101 passed, 1 skipped）
PASS  cross-stack-e2e-probe  exit=0  11.89s
  （ok=true, port=51659, healthz 200, health_legacy 200 ok=true, rsi_status 200 521.0ms,
   no_business_writes=true, child_reaped/port_released 断言通过）
OVERALL: PASS
exit=0
```
> 首次修正前的默认运行中 `backend-unit-app` 已为 `120 passed, 4 skipped`（新增 2 个 M7 测试后由 118→120），desktop affected 118 pass/6 skip。

### 2.2 全量回归（`verify-merged.py --full`，脚本自身干净环境全流程）
```
> python scripts\verify-merged.py --full
PASS  desktop-full-bun-test  exit=0  421.26s
  （6419 pass / 51 skip / 0 fail；Ran 6470 tests across 665 files. [420.59s]）
PASS  studio-typecheck  exit=0  8.8s        （tsc exit 0, 0 行错误）
PASS  studio-vite-build  exit=0  15.29s     （✓ built in 15.29s）
PASS  backend-unit-app  exit=0  29.46s      （120 passed, 4 skipped, 1 warning in 26.28s）
PASS  backend-auto-evolve-full  exit=0  275.47s  （1215 passed, 22 skipped in 274.31s）
PASS  cross-stack-e2e-probe  exit=0  19.04s
  （ok=true, port=52097, startup_seconds=16.89,
   healthz.status=200 / health_ok=true, health_legacy.status=200 / ok=true,
   rsi_status.status=200 / ok=true / elapsed_ms=777.0, no_business_writes=true,
   child_reaped=true, port_released=true, backend_changed_files=[]）
OVERALL: PASS
verify_full_exit=0
```

### 2.3 导入来源证据（不设 PYTHONPATH）
```
> python -c "import sys; sys.path.insert(0, r'D:\GIT\YANZHITI\MERGED\backend'); import conftest, yanzhiti; print(yanzhiti.__file__)"
D:\GIT\YANZHITI\MERGED\backend\src\yanzhiti\__init__.py
```
（由 `test_runtime_import_source.py` 持续守护；`launch_backend` cwd/PYTHONPATH/argv 同测。）

## 3. 限制与说明

1. 运行 `verify-merged.py --full` 约 12 分钟（桌面全量 7 分钟 + auto_evolve 全量 4.6 分钟）；CI 可按需用默认模式（约 2 分钟）或 `--full` 夜间跑。
2. 未构建独立打包运行时；运行时发现只解决“目录存在即优先使用”，部署时需人工把隔离 venv 放到 `MERGED/backend/.venv`（或 `MERGED/runtime/python`）；删除即回滚系统 Python。
3. 本机系统 Python313 的 editable install 仍指向原 07；必须经 `run_backend.py`/`launch_backend.py`/pytest root conftest/`PYTHONPATH=MERGED/backend/src` 进入，裸 `import yanzhiti` 仍可能命中源仓。
4. `/api/health` 别名只在 MERGED/backend 添加，未回写源仓 YANZHITI07；后续合并源仓更新需同步。
5. 无交互桌面会话下 screen-stream 真截屏 3 用例、Windows PowerShell 可用时 metadata fail-closed 1 用例仍显式 skip；缺生产账本 auto_evolve 用例显式 skipif（合计 22 skip）；未在本轮改变。
6. 源仓 07 仍受外部进程持续修改（M7 开始 dirty 276，结束时以最终核对为准）；DESK10 未变。

## 4. 源仓对照

| 仓库 | M7 开始 HEAD / dirty | M7 结束 HEAD / dirty | 说明 |
|---|---|---|---|
| YANZHITI07 | `9dd0f6a2719ad364dfc950cc8b82e49f30f58ff4` / 276 | 同左 / 283 | HEAD 未变；dirty 波动为外部进程改动，非 M7 写入 |
| YANZHITIDESK10 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` / 54 | 同左 / 54 | 全程未变 |
