# M12 小波：最终收口、真实跨栈 live 验证与全 CI 门禁

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED`；源仓 `YANZHITI07` / `YANZHITIDESK10` 只读，未写入、未重启其进程、未提交其仓库；未联网；未提交 MERGED 以外仓库。
- 起始 HEAD：`f5da9b0`（M9）；收口提交：`e411d61`（M10/M11）、`e13b703`（清理）、本报告提交后打 annotated tag `merged-m12`。

## 1. 提交与仓库卫生

### 1.1 M10 / M11 收口（`e411d61`）
- `desktop/apps/studio/src/mainview/app/rsi-foundry-status-panel.tsx` / `.test.tsx`（新增只读面板与 5 条单测）
- `desktop/apps/studio/src/mainview/app/rsi-screen.tsx`（挂载面板）
- `desktop/apps/studio/src/shared/i18n.ts`（新增 `rsiFoundry.*` 双语 key）
- `docs/ci-gate.md`、`tests/test_ci_gate_negative.py`（M10 负向单测）
- `reports/m10-ci-gate-negative-tests.md`、`reports/m11-studio-status-screen.md`、`reports/ci-gate-latest.json`

### 1.2 清理（`e13b703`）
- 删除磁盘遗留 `*.bak_p*` 共 115 个（本来就命中 `.gitignore:34`，从未入库）。
- 删除 `backend/dual_model_gateway/venv_cpu/`（约 4.7MB，`.gitignore:11` 已忽略）、`backend/_patch_*.py`（3 个，`backend/.gitignore` 的 `/_*` 规则覆盖）、`backend/.yanzhiti-data/`、`desktop/.rsi/`、`desktop/apps/studio/dist/`（均已被 ignore / 运行产物，可重建）。
- 从 `backend/scripts/` 移除 15 个一次性调试/探针/临时脚本（`tmp_evo_*.py`、`tmp_feedback_debug.py`、`_be_probe.py`、`_bonsai_probe.py`、`_lmstudio_probe.py`、`_round1.py`、`_set_model.py`、`_test_nanojev_*.py`、`_test_laya_nanojev.py`、`_tmp_dump_msgs.py`、`_trace_bonsai.py`）；全仓检索确认无测试/脚本引用，清理后 CI 门禁全绿。
- `desktop/apps/studio/.hutch/`（218 个 Electrobun devkit 文件，M4 补齐）与 `desktop/CHANGELOG.md` 是 `tsc --noEmit`、`vite build` 与打包形态测试的真实依赖（见 `reports/m4-merge-iteration.md`），按“不误删源码/依赖”保留为已跟踪文件，未删除也未新增 ignore。

### 1.3 P1/P2 遗留核对
- M5 报告点名的两处原 07 硬编码路径已在 M5 提交 `00452f6` 修掉，本轮复核当前实现：
  - `backend/auto_evolve/engine/local_backend_cli.py:165` 使用 `Path(__file__).resolve().with_name("llm_rsi.py")`（相对当前模块，无绝对路径）。
  - `backend/tests/unit/auto_evolve/test_evolution_credit.py:29-31` 使用 `os.path.dirname(__file__)` 相对拼接 `../../../auto_evolve/engine/data`。
- 全仓 tracked 源文件扫描：`backend/src`、`backend/tests` 无 `YANZHITI07` 绝对路径硬编码（仅注释/文档措辞与若干历史启动脚本/脚本参数，非 CI 主链路）。
- 密钥/数据审计：tracked 文件仅命中示例/测试夹具（`sk-123...`、`AKIAIOSFODNN7EXAMPLE`、`hardcoded_secrets.yaml` 规则样例等），无真实明文密钥；`engine/data`、`.yanzhiti-data`、`*.bak_p*`、`venv_cpu` 均未入库（tracked 仅保留 `backend/auto_evolve/benchmark/datasets/group_a_tasks.jsonl` 公开基准夹具）。

## 2. 真实跨栈 live 验证（隔离端口 + 隔离临时数据根）

### 2.1 MERGED backend 直起（`backend/scripts/m1_cross_stack_probe.py`）
命令（临时数据根与临时端口由脚本自建，`YANZHITI_AUTH_ENABLED=false`）：
```powershell
cd D:\GIT\YANZHITI\MERGED\backend
$env:M1_PYTHON="D:\GIT\YANZHITI\MERGED\backend\.venv\Scripts\python.exe"
$env:PYTHONDONTWRITEBYTECODE="1"
& $env:M1_PYTHON scripts/m1_cross_stack_probe.py --report <temp>\m12-backend-probe.json
```
真实输出：
- `ok: true`，临时端口 `59742`，启动耗时 `13.87s`（含 FastAPI/插件冷启动），探针墙钟 `15.58s`
- `GET /api/healthz` → `200`（keys: components/platform/python/service/status/uptime_seconds/version）
- `GET /api/health` → `200`（兼容别名）
- `GET /api/rsi/status` → `200`，耗时 `505.7ms`（只读）
- `no_business_writes: true`（backed 文件快照 2955 项，`backend_changed_files: []`），`child_reaped: true`，`port_released: true`
- 日志尾部仅有 websockets/uvicorn DeprecationWarning 与 SMTP 自检缺失提示，无启动错误。

### 2.2 Desktop sidecar 模块真实链路（拉起→探活→只读 RSI/模型→停止回收）
命令（`test-preload.ts` 自动隔离 `YANZHITI_DATA_DIR` 到 `%TEMP%\yanzhiti-test-*`，`NO_PROXY` 仅本地）：
```powershell
cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio
bun test --isolate --timeout 180000 src/bun/yanzhiti07-probe-integration.test.ts
bun test --isolate --timeout 90000 src/bun/yanzhiti07-sidecar.test.ts src/bun/yanzhiti07-sidecar-degrade.test.ts
```
真实输出：
- 集成测试：`3 pass / 0 fail / 49 expect() calls`，墙钟 `47.31s`（测试内 `46.41s`）
- 隔离数据根 sidecar 日志：
  ```
  spawned pid=143132 port=8670
  running pid=143132 port=8670
  stopped
  stopped
  ```
- 事后核验：`pid_143132_alive=false`、`port_8670_open=false`、`sidecar.pid.json` 不存在 → 无残留进程/端口/pidfile。
- 失败降级：`17 pass / 0 fail / 95 expect() calls`，`2.51s`，覆盖端口占用 `port_in_use`（不 spawn）、Python 缺失 `python_not_found`、仓库缺失 `repo_dir_not_found`、子进程早退 `process_exited`、探活超时回收、孤儿 pidfile 清理等。

## 3. 全 CI 门禁

命令：`cd D:\GIT\YANZHITI\MERGED; python scripts/ci-gate.py`
- 墙钟：`292.46s`，`gate_exit=0`
- setup：PASS（`backend/.venv` 复用，`2.76s`）
- verify：PASS（`289.34s`，`OVERALL: PASS`）
  - desktop-affected-bun-test `80.71s`：119 pass / 6 skip / 0 fail / 1094 expect() calls（14 files / 125 tests）
  - studio-typecheck `8.57s`：exit 0
  - studio-vite-build `15.64s`：exit 0
  - backend-unit-app `18.28s`：120 passed, 4 skipped
  - backend-auto-evolve-subset `150.06s`：101 passed, 1 skipped
  - cross-stack-e2e-probe `15.09s`：healthz/health/rsi 200、无业务写入、子进程回收、端口释放
- gate：PASS；`reports/ci-gate-latest.json`：`pass=true`、`errors=[]`、`git_head=e13b7031d8fa7203d8f56ba9d33a5e948002c5a0`
- 离线负向单测：`python tests/test_ci_gate_negative.py` → `Ran 5 tests in 0.631s / OK`

## 4. 遗留与风险

1. `desktop/apps/studio/.hutch/`（约 1.4MB，218 文件）与 `desktop/CHANGELOG.md` 仍作为已跟踪依赖保留在 git；若未来改为构建时安装 devkit，需要同步调整 `vite.config.ts`/测试 fixture 后再移出。
2. `m1_cross_stack_probe.py:26` 与 `test_evolution_credit` 之外仍有历史启动/调试脚本带本机用户名路径（如 `backend/scripts/rsi_daemon_launch.cmd`、`desktop/apps/studio/scripts/simul-*.py` 等），不在 CI/主链路内，本轮未动；如需产品化应另行收敛。
3. 未做打包后 Electrobun 窗口实机走查与真实模型调用；live 验证覆盖 FastAPI 直起 + sidecar 模块真实拉起/探活/停止与降级，未联网、未调模型。
4. 源仓 `YANZHITI07` / `YANZHITIDESK10` 未写入、未重启进程；后续如需回写需在源仓单独评审。

## 5. 复跑命令摘要
```powershell
# 离线负向门禁单测
cd D:\GIT\YANZHITI\MERGED; python tests/test_ci_gate_negative.py
# 全 CI 门禁
cd D:\GIT\YANZHITI\MERGED; python scripts/ci-gate.py
# backend 跨栈探针
cd D:\GIT\YANZHITI\MERGED\backend; $env:M1_PYTHON="...\backend\.venv\Scripts\python.exe"; & $env:M1_PYTHON scripts/m1_cross_stack_probe.py --report <temp>\probe.json
# desktop sidecar 真实 live + 降级
cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio; $env:NO_PROXY="127.0.0.1,localhost,[::1],::1"; bun test --isolate --timeout 180000 src/bun/yanzhiti07-probe-integration.test.ts src/bun/yanzhiti07-sidecar.test.ts src/bun/yanzhiti07-sidecar-degrade.test.ts
```
