# M3 合并迭代结果报告

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED` 内文件与独立 git 仓库；源仓 `YANZHITI07` / `YANZHITIDESK10` 全程只读，未写入、未提交、未启停其进程；未调真模型。
- 依据：`MERGED/reports/m2-qa-baseline.md` 的 P0/P1 逐项收口。

## 1. 改动清单

### P0-4 独立 git 基线
- `MERGED/.gitignore` 新增（排除 node_modules、`__pycache__`、`.pytest_cache`、logs、`.env`、`*.db/*.pt/*.safetensors/*.zip`、`venv_cpu`、`*.bak_p*`、测试/临时残留等）。
- `MERGED` 根 `git init -b main`，基线提交：`2d453a0 chore(m3): baseline merged workspace after M1`（初始 `git status --porcelain` 为 0 行）。
- `backend/.gitignore` 末尾追加 `!/run_backend.py`、`!/launch_backend.py`，避免 launcher 被源仓规则忽略而无法审计（已 `git add -N` 以便 `git diff` 展示）。
- 后续改动未提交，保留在工作区便于 `git diff 2d453a0` 审计。

### P0-1 路径自包含
- `backend/run_backend.py`：去掉硬编码 `D:\GIT\YANZHITI\YANZHITI07\src`，改为 `Path(__file__).resolve().parent / "src"` 前置 `sys.path`。
- `backend/launch_backend.py`：改为 `sys.executable -m yanzhiti app --host 127.0.0.1 --port <n>`，`cwd=MERGED/backend`，`PYTHONPATH=MERGED/backend/src`，提供 `build_launch(port)` 可测；不再引用 `yanzhiti.exe` 或原 07 路径。
- 新增 `backend/conftest.py`（pytest root bootstrap）：强制把 `MERGED/backend/src` 前置到 `sys.path[0]`，并清除任何已导入且 `__file__` 不在该 src 下的 `yanzhiti*` 模块，屏蔽 Python313 editable install 指向原 07 的干扰。

### P0-3 依赖自给
- 移除 `MERGED/desktop/node_modules` 与 `MERGED/desktop/apps/studio/node_modules` 指向源仓的 junction。
- 首次 `bun install --frozen-lockfile` 因 **D: 盘空间不足**（FreeGB 0）报 `ENOSPC ... (copyfile)` 失败（318 packages installed / 744 failed）；如实保留失败记录。
- 清理 D 盘残余后，将独立安装目标放到 C 盘持久路径 `C:\Users\LML\AppData\Local\yanzhiti-merged-desktop-node_modules`，`MERGED/desktop/node_modules` 以 junction 指向该独立目录（**不再指向源仓 DESK10**），再次执行 `bun install --frozen-lockfile` 成功：`1061 packages installed [19.38s]`。独立目标约 894 MB / 80353 文件；`apps/studio/node_modules` 为本地真实目录（22 文件）。
- 验证内部链接仅指向 `D:\GIT\YANZHITI\MERGED\desktop\node_modules\.bun\...`，无一条指向源仓 DESK10。

### P1-5 backend 失败/报错测试修复（保留护栏语义）
- `backend/src/yanzhiti/app/_app.py`：`_ensure_secure_dirs()` 改为调用时从 `yanzhiti.constant` 读取 `SECRET_DIR`/`PAYMENT_QR_DIR`（仍对两者调用 `ensure_secure_dir`，OSError 仍吞掉并告警），消除与导入时旧默认值的耦合。
- `backend/tests/conftest.py`：`isolated_secret_dir` 同步 monkeypatch `constant.PAYMENT_QR_DIR = secret_dir / "payment_qr"`。
- `backend/tests/unit/app/test_secure_dirs_startup.py`：改用 `yanzhiti.constant` 运行时属性断言（语义仍要求 SECRET_DIR 与 PAYMENT_QR_DIR 都被硬化）。
- `backend/src/yanzhiti/app/channels/wecom/weekly_push.py`：`stop_weekly_push()` 对已关闭事件循环的 `task.cancel()` 捕获 `RuntimeError` 并丢弃引用（保留取消与幂等语义，不再抛 `Event loop is closed`）。
- auto_evolve 小集合无需改动（`test_feature_foundry.py` + `test_fitness_judge_degraded.py` 直接通过）。

### P1-8 / 任务 5 契约与探针
- `contracts/cross-stack-api-contract.md`：明确 `/api/healthz` 为主探活（当前快照 200），`/api/health` 仅为兼容说明（实测 404，sidecar 自动回退）；补记 M3 探活超时调整（请求 15s、总上限 45s、`YANZHITI07_PROBE_DEADLINE_MS` 可覆盖）与控制通道/RPC 集成测试已验证。
- `desktop/apps/studio/src/bun/yanzhiti07-sidecar.ts`：
  - `probeRequestTimeoutMs` 默认 2s → 15s（根因见 §3，Windows uvicorn `WinError 64 Accept failed`）；
  - `probeDeadlineMs` 默认 15s → 45s（冷启动实测 10–35s），支持 `YANZHITI07_PROBE_DEADLINE_MS` 覆盖；
  - 捕获并脱敏写 `engines/yanzhiti07/logs/sidecar-stderr.log` 尾部（仅 4096 字符，便于失败定位，不落环境变量/密钥）。
- `desktop/apps/studio/src/bun/control-server.ts`：导出 `handleControlRequest`（原内部 `handle`），保留 `yanzhiti07Probe` / `yanzhiti07Status` 命令。
- 新增 `desktop/apps/studio/src/bun/yanzhiti07-rpc-probe.ts`：导出 `rpcYanzhiti07Probe()`；`rpc/index.ts` 改为导入它并在 handler 中 `yanzhiti07Probe: async () => rpcYanzhiti07Probe()`（避免测试直接 import `rpc/index.ts` 时拉起 electrobun 占位模块）。
- 新增 `desktop/apps/studio/src/bun/yanzhiti07-probe-integration.test.ts`：mock electrobun 后真实导入 control-server，默认 disabled 降级断言；以 env `enabled` + `YANZHITI07_REPO_DIR=MERGED/backend` + Python313 真实拉起 MERGED backend，经 control-server `yanzhiti07Probe` 与 RPC helper 双路径调用只读 `/api/rsi/status`，并断言停止后 pid 清空、探针回落 `ok:false`；另有 `rpc/index.ts` 接线静态门禁。
- `backend/scripts/m1_cross_stack_probe.py`：轮询超时 3s → 15s，避免冷启动事件循环阻塞时客户端提前断开触发 Windows `WinError 64`。

## 2. 最终命令与真实输出

### 2.1 Python 导入来源证据（不设 PYTHONPATH）

```
Set-Location D:\GIT\YANZHITI\MERGED\backend; $env:PYTHONPATH=""

# 裸 import（未加载任何 MERGED 入口，仍受 Python313 editable install 影响，指向原 07）
> python -c "import yanzhiti; print(yanzhiti.__file__)"
D:\GIT\YANZHITI\YANZHITI07\src\yanzhiti\__init__.py

# run_backend launcher 入口
> python -c "import sys; sys.path.insert(0, r'D:\GIT\YANZHITI\MERGED\backend'); import run_backend, yanzhiti; print(yanzhiti.__file__)"
D:\GIT\YANZHITI\MERGED\backend\src\yanzhiti\__init__.py

# pytest root conftest 入口
> python -c "import sys; sys.path.insert(0, r'D:\GIT\YANZHITI\MERGED\backend'); import conftest, yanzhiti; print(yanzhiti.__file__)"
D:\GIT\YANZHITI\MERGED\backend\src\yanzhiti\__init__.py

# launch_backend 参数
argv/cwd: ['C:\...\Python313\python.exe', '-m', 'yanzhiti', 'app', '--host', '127.0.0.1', '--port', '8655'] D:\GIT\YANZHITI\MERGED\backend
env PYTHONPATH: D:\GIT\YANZHITI\MERGED\backend\src
```

### 2.2 backend `tests/unit/app`（不设 PYTHONPATH，隔离根由 conftest 强制）

```
> python -m pytest tests/unit/app -q -p no:cacheprovider --tb=short
118 passed, 4 skipped, 1 warning in 15.69s
```
（M2-QA 基线为 117 passed, 4 skipped, 1 failed, 2 errors；`test_secure_dirs_startup` 与 `test_weekly_push` 已修复，4 skipped 为原有显式跳过。）

### 2.3 backend auto_evolve 小集合

```
> python -m pytest tests/unit/auto_evolve/test_feature_foundry.py tests/unit/auto_evolve/test_fitness_judge_degraded.py -q -p no:cacheprovider
11 passed in 1.17s
```

### 2.4 跨栈只读 e2e 探针

```
> python scripts/m1_cross_stack_probe.py
{"ok": true, "port": 8610, "startup_seconds": 13.99, "steps": {"healthz": {"status": 200, "body_keys": ["components", "platform", "python", "service", "status", "uptime_seconds", "version"]}, "health_ok": true, "health_legacy": {"status": 404, "ok": false}, "rsi_status": {"status": 200, "ok": true, "elapsed_ms": 473.1}}, "no_business_writes": true, "report": "D:\\GIT\\YANZHITI\\MERGED\\reports\\m1-e2e-probe.json"}
```

### 2.5 desktop 单测 + control/RPC 集成（独立 node_modules）

```
> bun test --isolate --timeout 200000 src/bun/yanzhiti07-sidecar.test.ts src/bun/db/settings-scope.test.ts src/bun/proc-gate.test.ts src/bun/yanzhiti07-probe-integration.test.ts
 24 pass
 0 fail
 118 expect() calls
Ran 24 tests across 4 files. [16.98s]
```

集成测试单独复跑两次：`3 pass / 0 fail`（21.79s、12.23s），覆盖默认 disabled 降级、真实 MERGED backend 拉起 + control-server `yanzhiti07Probe` + RPC helper 只读探针 + stop 回收、rpc 接线门禁。

## 3. 迭代记录（失败 → 修复 → 复跑）

1. **backend 基线失败**：`test_secure_dirs_startup`（SECRET_DIR 默认绑定耦合）与 `test_weekly_push`（`Event loop is closed`）。按 §1 修复后，`tests/unit/app` 从 117 passed/1 failed/2 errors 变为 118 passed/4 skipped/0 failed。
2. **bun install 失败**：首次 D 盘安装 `ENOSPC`（318 installed / 744 failed）。清理残余后改用 C 盘独立目标 + junction，`1061 packages installed` 成功，脱离源仓依赖。
3. **集成测试第 1 轮失败**：直接 import `rpc/index.ts` 触发 `electrobun/lib/moved.cjs` 抛错（Hutch devkit 不在 node_modules）。拆出 `yanzhiti07-rpc-probe.ts` 并 mock electrobun 后用动态 import；仍失败于真实 backend 拉起超时。
4. **集成测试第 2 轮失败（根因定位）**：开启 stderr 尾部捕获后发现 `OSError: [WinError 64] 指定的网络名不再可用 / Accept failed on a socket`。根因：冷启动期 uvicorn 事件循环被插件加载阻塞，sidecar 2s 单次探活超时提前断开连接；Windows Proactor 对已断连接 accept 失败导致监听端口消失。修复：单次探活请求超时 2s → 15s、总探活上限 15s → 45s（测试可 env 覆盖 120s），e2e 探针轮询 3s → 15s。
5. **复跑**：集成测试连续通过（21.79s、12.23s），合并运行 24 pass / 0 fail；e2e 探针 `ok=true` 且 `backend_changed_files=[]`。

## 4. 源仓 HEAD / dirty 前后对比

| 仓库 | M3 开始 HEAD | 开始 dirty_lines | M3 结束 HEAD | 结束 dirty_lines | 说明 |
|---|---|---|---|---|---|
| YANZHITI07 | `9dd0f6a2719ad364dfc950cc8b82e49f30f58ff4` | 261 | `9dd0f6a2719ad364dfc950cc8b82e49f30f58ff4` | 263 | HEAD 未变；porcelain 比开始多 2 行：` M auto_evolve/engine/paired_verification.py`、`?? reports/daemon-death-watchdog-blind-2026-12-27.md`（外部进程/他人改动，非 M3 写入；M3 对 07 仅只读复制/读取/在自己的 MERGED 副本中运行探针） |
| YANZHITIDESK10 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` | 54 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` | 54 | 完全一致（HEAD 与 porcelain 逐行相同） |

DESK10 的 `node_modules` 移除了 MERGED 侧 junction 目标后未被修改；bun install 全部写入 MERGED/C 盘独立目录。07 e2e 探针在 MERGED/backend 内前后快照 `backend_changed_files=[]`。

## 5. MERGED git 审计

- 基线提交：`2d453a0 chore(m3): baseline merged workspace after M1`。
- 当前 `git status --porcelain`：
```
 M backend/.gitignore
 A backend/launch_backend.py
 A backend/run_backend.py
 M backend/scripts/m1_cross_stack_probe.py
 M backend/src/yanzhiti/app/_app.py
 M backend/src/yanzhiti/app/channels/wecom/weekly_push.py
 M backend/tests/conftest.py
 M backend/tests/unit/app/test_secure_dirs_startup.py
 M contracts/cross-stack-api-contract.md
 M desktop/apps/studio/src/bun/control-server.ts
 M desktop/apps/studio/src/bun/rpc/index.ts
 M desktop/apps/studio/src/bun/yanzhiti07-sidecar.ts
 M reports/m1-e2e-probe.json
?? backend/conftest.py
?? desktop/apps/studio/src/bun/yanzhiti07-probe-integration.test.ts
?? desktop/apps/studio/src/bun/yanzhiti07-rpc-probe.ts
?? reports/m3-merge-iteration.md
```

## 6. 剩余限制

1. D: 盘在 M3 期间已接近/达到 0 空闲（首次 bun install ENOSPC），独立 node_modules 物理位于 `C:\Users\LML\AppData\Local\yanzhiti-merged-desktop-node_modules`，通过 `MERGED/desktop/node_modules` junction 使用；非自包含在 D 盘，但已不依赖源仓。
2. Python313 仍存在指向原 07 的 editable install；裸 `python -c "import yanzhiti"`（不加载 MERGED 入口）仍会命中 07，必须经 `run_backend.py`/`launch_backend.py`/pytest（root conftest）或显式 `PYTHONPATH=MERGED/backend/src` 进入。
3. `/api/health` 当前快照仍为 404，契约以 `/api/healthz` 为主、`/api/health` 兼容回退；若要求 `/api/health` 也返回 200，需后续在 07 app 路由补充。
4. `backend/console/dist` 静态控制台产物未纳入合并副本（沿用 M1 裁剪范围）；`auto_evolve/engine/data` 账本未复制，`foundry_health.py` 需外部 `--ledger`。
5. 合并副本 `tsc --noEmit` 仍有基线环境类报错（electrobun 类型、未复制的 docs fixture 等），未全量清零；本次改动文件由 bun test 与集成测试覆盖。
6. 源仓 07 仍受外部流程修改（M3 期间 dirty 261 → 263，多出 `paired_verification.py` 脏行与 `reports/daemon-death-watchdog-blind-2026-12-27.md`），后续如需可复现基线建议冻结 tag 后重新导出 MERGED/backend。
