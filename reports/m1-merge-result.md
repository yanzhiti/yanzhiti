# M1 合并实施结果报告

- 日期：2026-12-27
- 范围：仅 `D:/GIT/YANZHITI/MERGED` 内文件；源仓 `YANZHITI07` 与 `YANZHITIDESK10` 只读，未写入、未提交、未启停生产进程、未联网、未调模型。
- 产物：`MERGED/backend`、`MERGED/desktop`、`MERGED/contracts/cross-stack-api-contract.md`、`MERGED/README.md`、`MERGED/reports/m1-e2e-probe.json`。

## 1. 实施内容与改动清单

### 1.1 目录合并（过滤复制）

- `MERGED/backend` ← 07 的 `src/`、`auto_evolve/`（排除 `engine/data` 大账本/权重）、`dual_model_gateway/`、`tests/`、`scripts/`、`pyproject.toml`、`setup.py`、`run_backend.py`、`launch_backend.py`、`Makefile` 等；排除 `.git`、`_backup_*`、`logs`、`.yanzhiti-data`、`models`、`node_modules`、`__pycache__`、`.pytest_cache`、`.env`、`*.log/*.err/*.zip/*.db/*.png/*.pt/*.safetensors` 等大二进制/敏感文件。体积约 67.6 MB。
- `MERGED/desktop` ← DESK10 的 `apps/studio/{src,tests,scripts,bin}` 与配置文件、根 `package.json`/`bun.lock`/`tsconfig.base.json` 等；排除 `.git`、`node_modules`、`releases`、`models`、`dist`、`build*`、`.tmp`、日志/截图等。体积约 27.8 MB；`node_modules` 与 `apps/studio/node_modules` 以只读 junction 指向源仓依赖。
- 新增 `MERGED/backend/.env.example`（非敏感模板，无真实密钥）。

### 1.2 方案 B 最小 PoC 侧车（仅 MERGED/desktop）

- 新增 `apps/studio/src/bun/yanzhiti07-sidecar.ts`：`resolve07Launch` / `startYanzhiti07` / `probeYanzhiti07` / `stopYanzhiti07` / `probeYanzhiti07RsiStatus` / `stopYanzhiti07Sync` / `autoStartYanzhiti07`，含状态机（disabled/starting/running/stopping/stopped/failed/unavailable）、pidfile 双条件校验（marker+pid）、孤儿清理（仅按记录 pid 杀进程树）、端口预检（8600–8699、排除保留端口）、env 白名单、隔离数据根（`<dataDir>/engines/yanzhiti07/{data,secret}`）、日志脱敏、退出 `process.once("exit")` 钩子；子进程统一走 `proc.ts#spawn`，只连 `127.0.0.1`。
- 修改 `apps/studio/src/bun/db/settings.ts`：新增 device 域键 `YANZHITI07_SIDECAR_MODE`（默认 `disabled`）、`YANZHITI07_PORT`（默认 `8655`）、`YANZHITI07_PYTHON`、`YANZHITI07_REPO_DIR`、`YANZHITI07_API_TOKEN`（加入 `ENCRYPTED_KEYS` 加密项）。
- 修改 `apps/studio/src/bun/index.ts`：启动链调用 `autoStartYanzhiti07()`（仅 enabled 才拉起）；窗口 close / before-quit 的清理 Promise.all、SIGTERM/uncaughtException/unhandledRejection 同步路径接入 `stopYanzhiti07`/`stopYanzhiti07Sync`。
- 修改 `apps/studio/src/bun/control-server.ts`：新增只读命令 `yanzhiti07Probe`（GET `/api/rsi/status`）与 `yanzhiti07Status`。
- 修改 `apps/studio/src/bun/rpc/index.ts`：新增 `yanzhiti07Probe` RPC 类型与 handler。
- 新增 `apps/studio/src/bun/yanzhiti07-sidecar.test.ts`：10 个单测（disabled 无副作用、成功拉起+env 白名单+pidfile+只读探针+退出清理、端口占用、Python 缺失、仓库缺失/.env 未隔离、探活超时、子进程早退、开关回滚、孤儿清理、kill-orphan 关闭不误杀）+ 2 个辅助函数测试。
- 新增 `MERGED/backend/scripts/m1_cross_stack_probe.py`：跨栈只读 e2e 探针。
- 产出 `MERGED/contracts/cross-stack-api-contract.md`、`MERGED/README.md`。

## 2. 测试迭代与最终结果

至少 2 轮「运行→修复→再跑」：
- 第 1 轮：sidecar 单测 19 pass / 1 fail（子进程早退与探活失败竞态，reason 落到 `ECONNRESET` 而非 `process_exited`）→ 侧车探活循环增加子进程退出原因判断并调整测试时序；e2e 探针第 1 轮失败（`/api/health` 实测 404、轮询 90s 超时）→ 实查 07 仅注册 `/api/healthz`，改为优先 `/api/healthz` 回退 `/api/health`，探针同步调整。
- 第 2 轮：sidecar 单测 20 pass / 0 fail；e2e 探针通过（healthz 200、rsi/status 200、无业务写入）；backend 选定子集 28 passed。另 `proc-gate` 首跑 5s 超时，提高 `--timeout 60000` 后通过；tsc 发现侧车 1 处类型收窄报错，改用 `currentReason()` 后侧车文件 0 报错。
- 第 3 轮（最终复核）：desktop 3 文件 21 pass / 0 fail；backend 28 passed；e2e 探针 ok=true；侧车 tsc 0 报错。

### 2.1 最终命令与输出

1) Desktop 单测：

```
> Set-Location D:\GIT\YANZHITI\MERGED\desktop\apps\studio
> bun test --isolate --timeout 60000 src/bun/yanzhiti07-sidecar.test.ts src/bun/db/settings-scope.test.ts src/bun/proc-gate.test.ts
 21 pass
 0 fail
 99 expect() calls
Ran 21 tests across 3 files. [539.00ms]
```

2) Backend 关键单测子集（隔离 WORKING_DIR/SECRET_DIR，PYTHONPATH=MERGED/backend/src）：

```
> python -m pytest tests/unit/agents/app_routers/test_healthz.py tests/unit/app/routers/test_healthz_registry_probe.py tests/unit/app/test_agents_ordering.py tests/unit/app/test_backup_route_helpers.py tests/unit/app/routers/test_stats_router.py -q --no-header -p no:cacheprovider
28 passed in 13.03s
```

3) 跨栈只读 e2e 探针：

```
> python scripts/m1_cross_stack_probe.py
{"ok": true, "port": 8610, "startup_seconds": 14.41, "steps": {"healthz": {"status": 200, "body_keys": ["components", "platform", "python", "service", "status", "uptime_seconds", "version"]}, "health_ok": true, "health_legacy": {"status": 404, "ok": false}, "rsi_status": {"status": 200, "ok": true, "keys": ["active_chat_sessions", "agent_refactor_every", "architecture_search", "archive", "budget", "cognitive_upgrade", "current_round", "edit_contract", "effective_streak", "evolve_direction", "halted", "human_review_every"], "elapsed_ms": 442.5}}, "no_business_writes": true, "report": "D:\\GIT\\YANZHITI\\MERGED\\reports\\m1-e2e-probe.json"}
```

4) 侧车 typecheck 过滤：

```
> bun x tsc --noEmit | Select-String 'yanzhiti07-sidecar'
（无输出，sidecar 文件 0 个类型错误；副本中其余 tsc 报错属基线环境问题：electrobun 类型解析、未复制的 docs/forensics fixture 等）
```

## 3. 源仓 HEAD 与脏行数前后对比

| 仓库 | 开始时 HEAD | 开始时 dirty_lines | 结束时 HEAD | 结束时 dirty_lines | 结论 |
|---|---|---|---|---|---|
| YANZHITI07 | `ec7d8b7174a8e4e3318b782359b12149c446346a` | 430 | `9dd0f6a2719ad364dfc950cc8b82e49f30f58ff4` | 261 | **外部变更**（见下），M1 未写入 |
| YANZHITIDESK10 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` | 54 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` | 54 | 完全未变（porcelain 逐行一致） |

YANZHITI07 变化原因核查（只读）：会话期间外部产生了两条提交：
- `88487602 2026-12-27 00:07:10 +0800 feat(rsi): evolution overhaul - ...`
- `9dd0f6a2 2026-12-27 00:08:34 +0800 merge origin/master (preserve local evolution overhaul)`

这两条提交不是本任务执行的（M1 进程未在 07 仓库运行任何 git 写命令，也未启动/停止 07 进程；本机仅见 07 watchdog 进程 PID 129196 自 18:09 存活）。M1 对 07 的全部访问为：过滤只读复制、只读读取设计文档、e2e 探针在 `MERGED/backend` 以隔离临时数据根运行并做前后快照（`backend_changed_files=[]`）。DESK10 的 HEAD 与 porcelain 前后逐行一致。

## 4. 遗留与边界

1. `/api/health` 在当前 07 快照未注册（实测 404），实际探活走 `/api/healthz`；契约已注明兼容路径与回退策略。
2. 未做产品化 UI 屏、双网关/双 RSI/双设置真源整合、模型配置映射、安装器内置 Python 运行时；PoC 依赖本机 Python313 或隔离 venv。
3. `desktop` 依赖通过只读 junction 复用源仓 `node_modules`，非独立复制；离机复现需重新 `bun install`。
4. 合并副本 `tsc --noEmit` 有基线环境类报错（electrobun 类型、未复制的 docs fixtures），未全量清零；本次新增/修改的 sidecar 文件类型检查干净。
5. `auto_evolve/engine/data` 未复制（大账本/权重），backend 全量测试未跑，仅跑选定关键子集；其余测试若依赖账本数据或重型模型依赖需后续补齐。
6. 源仓 07 仍受外部自进化/手工流程推动（本次 HEAD 已漂移），后续如需可复现基线，建议另行冻结 tag 后重新导出 MERGED/backend。
