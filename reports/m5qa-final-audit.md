# M5-QA 最终只读复核报告（MERGED）

- 复核时间：2026-12-27 03:10 起（本地时间）
- 范围：`D:\GIT\YANZHITI\MERGED` 只读复核；仅写入本报告；未改任何业务/配置/测试文件；未 commit；未启停任何服务；未跑会写盘的生产探针；未触碰源 `YANZHITI07` / `YANZHITIDESK10`
- 对照：`reports/m5-final-iteration.md`、`README.md`、`reports/m5-qa-iteration.md`

## 1. git 基线、tag 与工作树

```
> git -C D:\GIT\YANZHITI\MERGED log --oneline -5
c16aa4a docs(m5): final iteration report and green baseline
00452f6 feat(m5): clear remaining test failures, fix backup tar corruption and hardcodes
4dfca4c wip(m4): M4 merge iteration fixes and tests
ec38862 wip(m3): close M3 P0/P1 items in merged workspace
2d453a0 chore(m3): baseline merged workspace after M1

> git tag --list
merged-m5-green
> git rev-list -n 1 merged-m5-green
c16aa4a09fc60bdddd646616133344dd0fca7796
> git rev-parse HEAD
c16aa4a09fc60bdddd646616133344dd0fca7796
> git status --porcelain
（空，0 行）
```

结论：**通过**。tag `merged-m5-green` 指向 HEAD `c16aa4a`；工作树干净。TAP 目录下被 ignore 的构建/缓存产物（`desktop/apps/.bin/`、`desktop/apps/studio/dist/`）存在但不影响工作树。

## 2. M5 报告关键数字独立复跑

只读约束：使用测试自带临时数据根 / `test-preload` 隔离；`PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`；未运行会覆盖 `reports/m1-e2e-probe.json` 的探针；未复跑 7 分钟级全量桌面与 4.5 分钟级全量 auto_evolve（超出本轮抽检范围，仅核对相关子集与静态证据）。

### 2.1 Desktop 受影响测试抽检
```
> Set-Location D:\GIT\YANZHITI\MERGED\desktop\apps\studio
> $env:NO_PROXY="127.0.0.1,localhost,[::1],::1"; $env:no_proxy=$env:NO_PROXY
> bun test --isolate --timeout 60000 `
    src/bun/command-center/stream/screen-stream.test.ts `
    src/bun/agent-clipboard.test.ts `
    src/bun/agent-codemode.test.ts `
    src/bun/agent-doom-loop-2a.test.ts `
    src/bun/backup/index.test.ts
 67 pass
 6 skip
 0 fail
Ran 73 tests across 5 files. [23.77s]
```
- 与 M5 报告「受影响 6 文件 72 pass / 7 skip / 0 fail」一致：本轮刻意未运行 `scripts/metadata-check.test.ts`，因该用例会在 `apps/studio/scripts/build/_test-metadata-check` 写入临时 PE 夹具（非临时目录），为保持严格只读未执行；其修复内容经 `git show 00452f6` 为 `it.skipIf(hasWorkingPwsh)` 能力探测，不删断言。
- `backup/index.test.ts` 12 项中所有恢复/归档用例通过（包含 M5 修复的 tar buffer 复用损坏问题回归）。
- QA 运行前后 `git status --porcelain` 均为 0 行，测试临时文件已清理。

### 2.2 Backend 小集合
```
> Set-Location D:\GIT\YANZHITI\MERGED\backend
> $env:PYTHONPATH="D:\GIT\YANZHITI\MERGED\backend\src"; $env:PYTHONDONTWRITEBYTECODE="1"
> $env:YANZHITI_WORKING_DIR="C:\Users\LML\AppData\Local\Temp\deveco\m5qa-data"
> $env:YANZHITI_SECRET_DIR="C:\Users\LML\AppData\Local\Temp\deveco\m5qa-secret"; $env:YANZHITI_AUTH_ENABLED="false"
> python -m pytest tests/unit/app -q -p no:cacheprovider --tb=line
118 passed, 4 skipped, 1 warning in 12.63s

> python -m pytest `
    tests/unit/auto_evolve/test_dead_code_guard.py `
    tests/unit/auto_evolve/test_m_no_op_gate.py `
    tests/unit/auto_evolve/test_evolution_smoke_contracts.py `
    tests/unit/auto_evolve/test_fallback_endpoint_health.py `
    tests/unit/auto_evolve/test_feature_foundry.py `
    tests/unit/auto_evolve/test_fitness_judge_degraded.py `
    -q -p no:cacheprovider --tb=line
106 passed, 1 skipped in 12.08s
```
- `tests/unit/app` 与 M5 报告 118 passed / 4 skipped 完全一致。
- auto_evolve 抽检（含 M5 改写的 4 个自包含夹具文件 + 原 README 小集 2 文件）106 passed / 1 skipped / 0 fail；M5 报告中全量 1215 passed / 22 skipped 未在本轮独立重跑，但与上轮全量 1161+/66 fail 的修复方向及本轮子集一致。
- 跨栈 e2e 探针未重跑（会启动本地 app 并覆写 `reports/m1-e2e-probe.json`，违反只读约束）；核对现有 `reports/m1-e2e-probe.json`：`healthz.status=200`、`health_ok=true`、`health_legacy.status=404`、`rsi_status.status=200`、`elapsed_ms=913.5`，与 M5 报告一致（`no_business_writes=true` 字段来自脚本逻辑与 M5 输出）。

## 3. 源仓 HEAD / dirty 与未写入证据

| 仓库 | 当前 HEAD | 当前 dirty | 复核结论 |
|---|---|---|---|
| YANZHITI07 | `9dd0f6a2719ad364dfc950cc8b82e49f30f58ff4` | 271 | HEAD 自 M2 起未变（近 3 提交仍为 12-27 00:08 及之前）；dirty 在 M3→M5 期间由外部自进化/人工进程在 261–273 间波动（含 `failure_classifier.py`、`core/processor.py`、`*.bak_p6*`、报告/新测试等）。M5 期间未在本会话对 07 执行任何写命令；所有 07 访问为只读读取/复制。 |
| YANZHITIDESK10 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` | 54 | HEAD 与 dirty 54 自 M1 起逐波保持一致，未发生写入。 |

补充证据：本 QA 会话内 MERGED 工作树始终 0 行；无本任务残留后端进程（仅有外部既有 PID 84192 占用 8665，早于合并轮次存在）；07 的 dirty 文件集合跨轮变化来自外部进程，非 MERGED 操作。

## 4. README.md 覆盖检查

| 要求项 | 结果 | 证据位置 |
|---|---|---|
| 目录结构 | 通过 | README §目录结构（backend/desktop/contracts/reports/README/.gitignore 及 sidecar/RPC/探针说明） |
| 构建/测试命令 | 通过 | README §测试命令（desktop 全量 bun test、sidecar/集成/降级、backend app/auto_evolve、e2e 探针）与 §Desktop（`bun x tsc --noEmit`、`bun x vite build`） |
| 启动命令 | 通过 | README §Backend（`run_backend.py`、`launch_backend.py`）与 §Desktop（`bun run dev`） |
| 回滚命令 | 通过 | README §Sidecar 开关与回滚（默认 disabled、改回 disabled 重启、revert 接线、kill-orphan 开关、退出回收） |
| 已知限制：D: 盘满依赖落 C: | 通过 | README §已知限制 第 1 条（junction → `C:\Users\LML\AppData\Local\yanzhiti-merged-desktop-node_modules`） |
| `/api/healthz` 为主、`/api/health` 404 | 通过 | README §Backend 健康探针、§已知限制 第 3 条；契约文档同步 |
| 其他已知限制 | 通过 | Python editable install、缺账本/console dist、未做产品化集成、无头/PowerShell skip、源仓 07 外部可变 |

## 5. 仍未合并 / 未覆盖的真实缺口与下一步建议

### P1（下一阶段前置）
1. **UI 产品化集成未做**：sidecar 仅通过 control-server `yanzhiti07Probe` / RPC `yanzhiti07Probe` 暴露只读探针；没有设置页开关/状态 UI、无 07 能力屏、无打包后的 Electrobun 运行时实机验证（现有验证仅在 bun test + 脚本层）。
2. **双网关 / 双 RSI / 双配置真源未统一**：07 网关 8000 与 DESK10 网关 10000 并存未互联；两套 RSI/Foundry 仍独立；settings 只新增 5 个 device 键，无模型/配置映射；端口预检仅 fail-closed 防护，未做端口统一。
3. **Python 运行时未自包含**：未建独立 venv、未打入安装器；系统 Python313 的 editable install 仍指向原 07（裸 `import yanzhiti` 会命中源），必须经 launcher/conftest/PYTHONPATH 进入；换机需重装依赖。`desktop/node_modules` 依赖物理落 C 盘（D 盘满），非 D 盘自包含。
4. **07 源仓不可复现**：源 `YANZHITI07` 持续被外部 daemon/人工修改（dirty 波动）；合并结论以 MERGED 独立 git tag 为准，但若需从 07 再导入/同步需先冻结只读 tag。

### P2（卫生与验证增强）
5. **测试跳过面需在真实环境补跑**：desktop 51 skip 中无头截屏/推流、Windows PowerShell 可用时的 fail-closed 用例，需在真实桌面会话/无 powershell 环境补跑；backend 22 skip 中缺生产账本用例需外部提供账本后执行；M5 对 MERGED 内 `tests/unit/auto_evolve` 的 5 个旧上游历史用例改为自包含夹具、账本用例显式 skipif，护栏断言保留但未在源仓同步。
6. **端点兼容**：`/api/health` 仍为 404（契约以 `/api/healthz` 为主）；若外部探针/旧客户端只认 `/api/health`，需在 07 路由补兼容。
7. **磁盘遗留**：`backend/dual_model_gateway/venv_cpu/`（约 4.7MB）、大量 `*.bak_p*`、`desktop/apps/studio/dist/`、`desktop/apps/.bin/` 仍占盘（均 ignored/构建物）；D 盘空间接近 0，建议清理并在文档记录 C 盘依赖迁移方案。
8. **自动化冒烟/CI 未固化**：README 已列命令但无单一 QA 冒烟脚本/CI；建议新增只读 `scripts/qa-smoke` 汇总 backend app、auto_evolve 小集、desktop 5 文件、tsc，并在 CI 记录数值基线。
9. **M5 报告全量数字复核范围**：本轮仅独立复跑了受影响 desktop 5 文件与 backend app/auto_evolve 子集（结论一致），全量 desktop 6413/51/0 与全量 auto_evolve 1215/22/0 未在本轮只读复核中重跑，建议在 CI/独立机器上再跑一次留档。

## 6. 结论

- MERGED git 基线、tag `merged-m5-green`（`c16aa4a`）、干净工作树：**通过**。
- M5 报告抽检数字（desktop 受影响测试、backend `tests/unit/app`、auto_evolve 子集、e2e 报告产物）：**一致**；未发现虚报。
- README 要求的目录/构建/测试/启动/回滚/已知限制：**全部覆盖**。
- 源仓 DESK10 未变；07 HEAD 未变、dirty 波动为外部进程行为；无证据显示合并流程写入源仓。
- 未发现阻塞性错误；剩余缺口集中在产品化 UI、双真源统一、Python 运行时打包/独立 venv、真实桌面/账本环境补测与 CI 固化（见 §5）。
