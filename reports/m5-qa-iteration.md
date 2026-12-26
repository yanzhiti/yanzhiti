# M5-QA 迭代波独立复核报告（MERGED）

- 复核时间：2026-12-27 01:24 ~ 01:35（本地时间）；期间 M4 在 MERGED 内有在途改动（见 §1.4）
- 范围：`D:\GIT\YANZHITI\MERGED` 只读复核；仅写入本报告；未改业务代码、未 commit、未重启任何服务、未触碰源 `YANZHITI07`/`YANZHITIDESK10`
- 对照：`reports/m1-merge-result.md`、`reports/m2-qa-baseline.md`、`reports/m3-merge-iteration.md`

## 1. 自包含与独立性复核

### 1.1 路径与启动脚本
- `backend/run_backend.py`：已改为 `Path(__file__).resolve().parent / "src"` 前置 `sys.path`，不再硬编码原 07；实测导入来源为 `D:\GIT\YANZHITI\MERGED\backend\src\yanzhiti\__init__.py`。
- `backend/launch_backend.py`：`build_launch()` 生成 `[sys.executable, -m, yanzhiti, app, --host 127.0.0.1, --port N]`，`cwd=MERGED/backend`，`PYTHONPATH=MERGED/backend/src`；无原 07 路径、无 `yanzhiti.exe`。
- Python 导入：`PYTHONPATH=MERGED/backend/src` 下 `import yanzhiti` → `D:\GIT\YANZHITI\MERGED\backend\src\yanzhiti\__init__.py`（符合）。
- grep 残留硬编码（排除 reports/、node_modules、venv_cpu、历史 README 溯源说明）仍命中 5 处（均为遗留运维/开发/测试耦合，非运行时主链路）：
  - `backend/auto_evolve/engine/local_backend_cli.py:165` 读取 `D:\GIT\YANZHITI\YANZHITI07\auto_evolve\engine\llm_rsi.py`（P1）
  - `backend/tests/unit/auto_evolve/test_evolution_credit.py:29` `REPO_DATA = r"D:\GIT\YANZHITI\YANZHITI07\auto_evolve\engine\data"`（P1，单测耦合原目录数据）
  - `backend/scripts/rsi_daemon_service.cmd:36`、`backend/scripts/rsi_supervisor.ps1:13` 仍指向原 07（P2，旧运维脚本）
  - `backend/dual_model_gateway/venv_cpu/*` 残留原路径（见 §1.4，忽略未删）

### 1.2 desktop 依赖
- `MERGED/desktop/node_modules`：Junction → `C:\Users\LML\AppData\Local\yanzhiti-merged-desktop-node_modules`（独立目录，**不再指向源 DESK10**）。
- `MERGED/desktop/apps/studio/node_modules`：本地真实目录（非链接）。
- 结论：desktop 依赖已脱离源 DESK10，仅物理位置在 C 盘（非 D 盘自包含，见 M3 已知限制）。

### 1.3 密钥/生产数据/sidecar 隔离
- 明文密钥扫描：命中均为测试夹具/占位（如 `sk-abcdef...`、`sk-secretleak123`、`api_key=""`、`not-needed`、`EMPTY`），**未发现真实 ark-/sk-/api_key 或私钥**；仅 `.env.example` 与 agentscope `.env.example`，无 `.env`。
- 生产数据：`backend` 下无 `.yanzhiti-data/`、`models/`、`logs`（仅 1 个空日志）、无 `feature_foundry.jsonl` 大账本；`auto_evolve/engine/data` 仅小样本。**未带入生产数据**。
- sidecar 默认：`desktop/apps/studio/src/bun/db/settings.ts:1674` `YANZHITI07_SIDECAR_MODE: "disabled"`（`YANZHITI07_PORT: "8655"`，token 加密项）。
- 数据根隔离：`yanzhiti07-sidecar.ts:246-272` `buildSidecarEnv` 将 `YANZHITI_WORKING_DIR=<dataRoot>/data`、`YANZHITI_SECRET_DIR=<dataRoot>/secret`、`YANZHITI_AUTH_ENABLED=false`，env 白名单；`repo_env_not_allowed` 拒绝含 `.env` 仓库。
- 但测试/冒烟在 `desktop/.rsi/`（`rsi-events.jsonl`、`veto-audit.jsonl`，01:22 生成）留下未忽略运行时产物（P2，建议加入 `.gitignore` 并清理）。

### 1.4 git 状态与在途变化
- 仓库：MERGED 已是独立 git 仓库；HEAD `ec38862012e6b40151f5d7c1a1f320de7af8c667`（`wip(m3): close M3 P0/P1 items in merged workspace`），基线 `2d453a0`；对象 26.62MiB，无垃圾对象。
- 我到达时（01:25）`git status`：仅 `?? desktop/.rsi/`。
- 复核结束时（01:34）`git status`：` M desktop/apps/studio/src/bun/yanzhiti07-sidecar.test.ts`（01:28:13 被 M4 改动，rmSync→rmTree），新增未跟踪 `desktop/CHANGELOG.md`(13.4MB)、`desktop/docs/`、`desktop/scripts/`、`desktop/apps/studio/dist/`(32.7MB)、`desktop/apps/studio/.hutch/`(1.4MB，electrobun devkit)、`desktop/.rsi/` —— 为 M4 为补齐 typecheck/fixture 的在途工作，**未提交**。
- 已跟踪大文件：`backend/.../tokenizer.json` 7.0MB、`vocab.json` 2.6MB、`video-prompts.json` 3.9MB（均属必要资源，合理）；无 tracked `.bak_p`/venv/db/log/node_modules。
- 未跟踪磁盘垃圾：`backend/dual_model_gateway/venv_cpu/`（已 ignore 但仍在盘）、112 个 `*.bak_p*`（已 ignore、在盘）、`desktop/.rsi/`；M4 新增 `dist/`、`.hutch/`、13MB `CHANGELOG.md` 未被 ignore（将与 M4 归并决策）。

## 2. 独立复跑测试（真实输出与耗时）

统一只读环境：`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`。注：测试可能生成临时日志/残留（如 `backend/logs/` 空日志、`desktop/.rsi/`）。

### 2.1 backend `tests/unit/app`（01:27:18 → 01:27:45）
```powershell
$env:PYTHONDONTWRITEBYTECODE='1'; $env:PYTHONPATH='D:\GIT\YANZHITI\MERGED\backend\src'
python -m pytest tests/unit/app -q -p no:cacheprovider --tb=line
```
结果：**118 passed, 4 skipped, 1 warning in 21.85s**（0 failed, 0 errors）。
- M2 报告的 `test_secure_dirs_startup`（1 failed）与 `test_weekly_push`（2 errors）**均已修复并复跑通过**。

### 2.2 backend auto_evolve 小集合（01:27:23 起）
```powershell
$env:PYTHONPATH='D:\GIT\YANZHITI\MERGED\backend\src;D:\GIT\YANZHITI\MERGED\backend'
python -m pytest tests/unit/auto_evolve/test_feature_foundry.py tests/unit/auto_evolve/test_fitness_judge_degraded.py -q -p no:cacheprovider
```
结果：**11 passed in 1.31s**。

### 2.3 backend README 关键小集合（隔离 WORKING_DIR/SECRET_DIR）
```powershell
python -m pytest tests/unit/agents/app_routers/test_healthz.py tests/unit/app/routers/test_healthz_registry_probe.py tests/unit/app/test_agents_ordering.py tests/unit/app/test_backup_route_helpers.py tests/unit/app/routers/test_stats_router.py -q --no-header -p no:cacheprovider
```
结果：**28 passed in 13.54s**。

### 2.4 desktop sidecar/设置/门禁/跨栈集成（01:27:25 → 01:28:03）
```powershell
Set-Location D:\GIT\YANZHITI\MERGED\desktop\apps\studio
$env:NO_PROXY='127.0.0.1,localhost,[::1],::1'; $env:no_proxy=$env:NO_PROXY
bun test --isolate --timeout 200000 src/bun/yanzhiti07-sidecar.test.ts src/bun/db/settings-scope.test.ts src/bun/proc-gate.test.ts src/bun/yanzhiti07-probe-integration.test.ts
```
结果：**24 pass, 0 fail, 118 expect() calls, 4 files, 37.33s**（含真实拉起 MERGED backend、`/api/rsi/status` 只读探针、退出回收、disabled 降级、rpc 接线门禁；无真实业务写入）。
- 注明：运行后 01:28:13 M4 修改了 `yanzhiti07-sidecar.test.ts`（仅 rmSync→rmTree 清理改动），该改动未复跑，属在途。

### 2.5 desktop typecheck（01:31:36 → 01:31:56）
```powershell
bun x tsc --noEmit
```
结果：**exit=0，0 行输出（19.55s）**——M1/M3 遗留的 electrobun 类型/fixture 报错已清零（M4 补齐 `.hutch` devkit 等）。

### 2.6 跨栈 sidecar
- 已有真实跨栈集成测试通过（见 §2.4，2 次以上一致通过），覆盖 07 FastAPI `/api/healthz` 探活、只读 `/api/rsi/status`、退出回收、失败降级。
- 未单独重跑 `backend/scripts/m1_cross_stack_probe.py`（其会覆写 `reports/m1-e2e-probe.json`，超出本次仅写本报告约束）；M3 已有 `ok=true` 实测与 `m1-e2e-probe.json` 记录。

## 3. 仍开放问题（对照 M1/M2/M3）

### P0（无）
- M2 P0 四项（路径自包含、Python 导入隔离、desktop 依赖脱离、独立 git 基线）已闭合；本轮无新增 P0。

### P1
1. 遗留硬编码原目录：`backend/auto_evolve/engine/local_backend_cli.py:165`、`backend/tests/unit/auto_evolve/test_evolution_credit.py:29`（后者若在脱离源 07 的机器运行将失败/误读源数据）。
2. M4 的在途改动尚未收敛/提交：`yanzhiti07-sidecar.test.ts` 未复跑，新增 13MB `CHANGELOG.md`、32MB `dist/`、`.hutch/` 等未跟踪产物需归类（提交或 ignore）。
3. 未提交工作区状态：HEAD 停在 M3 `ec38862`，M4 当前改动未落 commit，无法用 git diff 审计完整 M4 范围。

### P2
4. 清理磁盘遗留：`backend/dual_model_gateway/venv_cpu/`（仍在盘）、112 个 `*.bak_p*`、`desktop/.rsi/`；补 `.gitignore` 覆盖 `.rsi/`、`.hutch/`、`dist/`（若属生成物）。
5. 旧运维脚本 `backend/scripts/rsi_daemon_service.cmd`、`rsi_supervisor.ps1` 仍指向原 07（建议改成参数化/文档注明不用于 MERGED）。
6. `backend/logs/` 空日志与 `desktop/apps/studio/scripts/tmp-*` 等测试残留需定期清理；`foundry_health.py` 仍缺默认账本（沿用 M3 限制，需 `--ledger`）。
7. `/api/health` 仍 404（契约以 `/api/healthz` 为主，保留兼容回退）；`console/dist` 未纳入；Python313 editable install 仍指向原 07（须经入口/PYTHONPATH 才进入 MERGED）。

## 4. M6 建议
1. 等 M4 收敛后：重新复跑 `tests/unit/app` + desktop 4 文件（尤其 sidecar.test.ts 最新版）+ `tsc --noEmit`，并把 M4 改动提交为一个可审计 commit。
2. 修掉两处 P1 硬编码（`local_backend_cli.py` 改用 `Path(__file__)` 相对定位；`test_evolution_credit.py` 改相对/MERGED 数据或明确 skip），并将 2 个旧运维脚本参数化或移出。
3. 清理/ignore：删除或忽略 `venv_cpu`、`*.bak_p*`、`desktop/.rsi`、`.hutch`、`dist`、`CHANGELOG.md` 大文件纳入决策；给独立 node_modules 留可复现安装脚本（C 盘 junction 记录）。
4. 建立 MERGED 固定 QA 冒烟脚本（backend unit/app + auto_evolve 小集 + README 5 文件 + desktop 4 文件 + tsc），供后续每波一键复跑与通过数/耗时对比。
5. 下一阶段产品化前仍待：产品 UI 屏、模型配置映射、安装器内嵌 Python 运行时（沿用 M1/M3 边界）。

## 5. 结论
- 复跑汇总：backend **118 passed/4 skipped/0 failed**（21.85s）、auto_evolve **11 passed**（1.31s）、README 子集 **28 passed**（13.54s）、desktop **24 pass/0 fail**（37.33s）、desktop `tsc --noEmit` **exit 0**（19.55s）。
- 阻塞项：**无硬性阻塞**。P1 遗留硬编码 2 处与 M4 在途未收敛/未提交需在下一波前收口。
- 是否可进入下一阶段：**可以（有条件）**——独立性、密钥/数据隔离、测试与类型检查均通过；条件为 M4 收敛提交并复跑最新 sidecar 测试、清理残余硬编码与生成物。
- 说明：本次未 commit、未改业务代码、未重启服务。
