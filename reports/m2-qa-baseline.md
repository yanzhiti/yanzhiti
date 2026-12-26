# M2-QA 合并基线只读复核（MERGED）

- 复核时间：2026-12-27 00:12 ~ 00:17（本地时间）
- 范围：`D:\GIT\YANZHITI\MERGED`（只读；仅写入本报告）
- 未修改任何业务代码；未 commit；未重启服务；未联网
- 说明：M1 正在 MERGED 内施工，`desktop/apps/studio/src/bun/yanzhiti07-sidecar*.ts` 及接线文件在 00:13~00:16 持续变化，相关结论按“在途”标注

## 1. 目录与来源盘点

| 项 | 事实 |
|---|---|
| MERGED 顶层 | `backend/`、`desktop/`、`contracts/`（空）、`reports/`（复核前空） |
| git 状态 | **不是独立 git 仓库**（`git -C MERGED rev-parse --is-inside-work-tree` 报 not a git repository），无 `.git`、无提交历史/基线快照 |
| backend | 约 67.6 MB；`YANZHITI07` 的选择性拷贝：含 `src/`、`auto_evolve/`、`dual_model_gateway/`、`scripts/`、`tests/`、`Makefile`、`pyproject.toml`、`README.md`、`run_backend.py`、`launch_backend.py`；**未包含** `console/`、`models/`、`docs/`、`.env`、`.yanzhiti-data/`、`logs/`、`runs/` 等 |
| backend 冗余 | `dual_model_gateway/venv_cpu/` 约 4.7 MB 被一并拷贝；`*.bak_p*` 备份文件大量存在 |
| desktop | 约 27.8 MB；`apps/studio/` 来自 `YANZHITIDESK10/apps/studio`（含 `src/`、`tests/`、`scripts/`、`package.json`、`bunfig.toml`、`test-preload.ts`）；上层 monorepo 配置来自 DESK10 |
| desktop 依赖 | `MERGED/desktop/node_modules` → 符号链接 `D:\GIT\YANZHITI\YANZHITIDESK10\node_modules`；`MERGED/desktop/apps/studio/node_modules` → 符号链接 `D:\GIT\YANZHITI\YANZHITIDESK10\apps\studio\node_modules`（**仍依赖原目录**） |
| 工具版本 | bun 1.5.0（package.json 声明 bun@1.4.2）；Python `C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe` 3.13.15（自带 fastapi 0.136.0 / pytest 8.3.4） |

### 关键脚本问题（已核实）

- `backend/run_backend.py:3`：`sys.path.insert(0, r"D:\GIT\YANZHITI\YANZHITI07\src")` —— **硬编码原 07 源码路径**，直接运行会加载原目录而非 MERGED。
- `backend/launch_backend.py`：`cwd=r"D:\GIT\YANZHITI\YANZHITI07"` 且调用原环境 `Scripts\yanzhiti.exe` —— 同样指向原 07。
- 当前 Python313 环境存在指向 `YANZHITI07\src` 的可编辑安装。实测未设 `PYTHONPATH` 跑 `pytest tests/unit/app` 时，失败栈和日志路径显示实际导入的是 `D:\GIT\YANZHITI\YANZHITI07\src\yanzhiti\...`（**测的不是 MERGED 代码**）；设置 `PYTHONPATH=D:\GIT\YANZHITI\MERGED\backend\src` 后确认 `yanzhiti.__file__` 指向 MERGED。

## 2. 基线测试（真实输出）

统一只读参数：`PYTHONDONTWRITEBYTECODE=1`、`pytest -p no:cacheprovider`。未跑全量长测。

### 2.1 backend

工作目录 `D:\GIT\YANZHITI\MERGED\backend`：

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH='D:\GIT\YANZHITI\MERGED\backend\src'
& 'C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe' -m pytest tests/unit/app -q -p no:cacheprovider --tb=line
```

结果（耗时 12.86s，含启动 14.9s）：**117 passed, 4 skipped, 1 failed, 2 errors**

- 收集：`tests/unit/app` 收集 118 tests（7.87s）
- FAILED `tests/unit/app/test_secure_dirs_startup.py::test_ensure_secure_dirs_calls_helper_for_secret_and_payment`
  - `assert WindowsPath('C:/Users/LML/.yanzhiti.secret') in calls`，实际 calls 含临时测试路径与 `.yanzhiti.secret/payment_qr`，属测试期望与 `SECRET_DIR` 默认绑定耦合
- ERROR `tests/unit/app/channels/test_weekly_push.py::test_start_creates_task_when_valid` / `test_start_is_idempotent`
  - `RuntimeError: Event loop is closed`（fixture reset 时 `_task.cancel()`）

补充小集合（`PYTHONPATH` 设为 MERGED src+backend，耗时 1.66s）：

```powershell
python -m pytest tests/unit/auto_evolve/test_feature_foundry.py tests/unit/auto_evolve/test_fitness_judge_degraded.py -q -p no:cacheprovider
```

结果：**11 passed**。

`foundry_health.py`：未执行。`scripts/foundry_health.py` 默认账本 `auto_evolve/engine/data/feature_foundry.jsonl` 在 MERGED 中**不存在**（选择性拷贝未带账本/数据），不接线账本无法反映合并基线。

### 2.2 desktop

工作目录 `D:\GIT\YANZHITI\MERGED\desktop\apps\studio`（`bunfig.toml` 预加载 `test-preload.ts`，已把 `YANZHITI_DATA_DIR`/`DB_PATH`/HF cache 隔离到临时目录）：

```powershell
bun test --isolate src/bun/secrets.test.ts tests/installed-file-names.test.ts
```

结果（0.6s）：**7 pass, 0 fail, 32 expect() calls, 2 files**。
未跑全量（`src` 下共 584 个 `*.test.ts`）；`node_modules` 为指向 DESK10 的符号链接，本次只读运行可用，但属于原目录依赖。

### 2.3 跨栈（07 sidecar）—— 在途（pending，不判失败）

- 新增文件（M1 在途，最后变化 00:16）：
  - `desktop/apps/studio/src/bun/yanzhiti07-sidecar.ts`（00:13:12→00:16:26）
  - `desktop/apps/studio/src/bun/yanzhiti07-sidecar.test.ts`（00:16:28，正在写入）
- 已看到接线：
  - `desktop/apps/studio/src/bun/index.ts:119,690`（启动时 `autoStartYanzhiti07()`）
  - `desktop/apps/studio/src/bun/control-server.ts:12,310-319`（`yanzhiti07Probe` / status）
  - `desktop/apps/studio/src/bun/rpc/index.ts:181,6368`（`yanzhiti07Probe`）
  - `desktop/apps/studio/src/bun/db/settings.ts:1674-1675`（默认 `YANZHITI07_SIDECAR_MODE="disabled"`、端口 `"8655"`）
- 设计核对（尚未跑 sidecar 测试）：
  - 默认 disabled；`autoStartYanzhiti07()` 在非 enabled 时不产生副作用
  - 端口限制 8600~8699，保留端口排除 8000/10000/18080/19782
  - `buildSidecarEnv` 将 `YANZHITI_WORKING_DIR`/`YANZHITI_SECRET_DIR` 指向 `<desktopDataDir>/engines/yanzhiti07/{data,secret}`，白名单继承环境变量，未透传外部密钥
  - `resolve07Launch` 检测到 `repoDir/.env` 存在则拒绝启动（`repo_env_not_allowed`），并要求 `repoDir/src/yanzhiti/app/_app.py` 存在
  - 日志脱敏 `redactSecrets`；pidfile 位于数据根内，退出钩子清理
- 待 M1 完成后复核：sidecar 单测结果、`/api/rsi/status` 与 `X-Yanzhiti07-Bridge` 在 MERGED backend 的落地路由（目前仅见 `src/yanzhiti/app/routers/rsi.py` 定义与 `auto_evolve/engine/poll_rsi.py` 客户端，尚未确认合并后挂载/鉴权闭环）、contracts 产物。

## 3. 隔离与护栏检查

| 检查项 | 结论 |
|---|---|
| 明文 key / secrets | MERGED 内未见 `.env`；仅 `src/yanzhiti/agents/xingzierai_port/agentscope_runtime/sandbox/manager/server/.env.example`（示例）；`dual_model_gateway/config.yaml` 中 `api_key` 均为 `"not-needed"` 占位；未发现 `sk-` 真实 key（抽样 rg 核查） |
| 07 生产数据/账本 | MERGED/backend 未包含 `.yanzhiti-data/`、`models/`、`logs/`、`runs/`、`feature_foundry.jsonl`（未拷贝生产数据，**利好**；但也导致 foundry_health 无法直接跑） |
| 桌面残留物 | `desktop/apps/studio/scripts/tmp-durable-crash.sqlite-shm` / `-wal` 残留测试数据库碎片 |
| 数据根独立 | sidecar 代码将数据根指向 desktop dataDir 下 `engines/yanzhiti07`；desktop 测试 preload 隔离临时目录（已验证测试通过且未指向真实数据根）。但 `run_backend.py`/`launch_backend.py` 仍指向原 07，**不满足独立** |
| sidecar 默认开关 | `disabled`（settings.ts 默认值 + `readSidecarConfig` fallback `disabled`），已核实 |
| 是否触碰原两目录 | 本次 QA 只读未写入。基线时 `YANZHITI07` git status 有 2 个已修改文件（`rsi_daemon_launch_spec.py`、`start_rsi_local.cmd`）及大量未跟踪项；`YANZHITIDESK10` 有多个已修改文件（`agent-context.ts`、`rpc/index.ts`、`rsi/*` 等）。这些可能是此前工作或 M1 之前遗留，单凭 git status 无法判定归属；需 M1 自行保证不写原目录 |
| 依赖隔离 | `MERGED/desktop/(apps/studio/)node_modules` 均为指向 DESK10 的符号链接，未做到彻底独立 |

## 4. 阻塞问题与建议

### P0（合并基线可用性，必须修）

1. `backend/run_backend.py`、`backend/launch_backend.py` 硬编码 `D:\GIT\YANZHITI\YANZHITI07`；改为相对 MERGED backend 根目录/参数注入，并禁止引用原 07 路径。
2. Python 运行环境未隔离：系统 Python313 的 editable install 指向 `YANZHITI07\src`，不设 `PYTHONPATH` 时测试实际跑的是原 07 代码。建议在 MERGED 内建独立 venv（或统一 README/Makefile 强制 `PYTHONPATH=src`），并在测试/启动前断言 `yanzhiti.__file__` 位于 MERGED。
3. desktop `node_modules` 符号链接指向 `YANZHITIDESK10`；需在 MERGED 内独立安装依赖（至少 `bun install --frozen-lockfile` 到本地）或明确只读红线，防止任何安装/清理动作写坏原 DESK10。
4. MERGED 不是 git 仓库且无基线快照/提交；建议 `git init` + 首次基线 commit（或记录清单哈希），否则无法审计 M1 改动范围和回滚。

### P1（基线健康与数据完整性）

5. backend `tests/unit/app` 存在 1 failed + 2 errors（`SECRET_DIR` 默认路径耦合、weekly_push 事件循环关闭）；需在合并基线里修复或在 QA 门禁中显式标注已知失败，不应伪装全绿。
6. 缺失 `console/dist` 静态资源：`src/yanzhiti/console` 与 `backend/console` 均不存在，后端启动后 Web Console 可能 404；需确认合并范围是否要求带入构建产物或文档化。
7. `foundry_health.py` 在 MERGED 无默认账本（`auto_evolve/engine/data/feature_foundry.jsonl` 缺失）；要么补入脱敏/样本账本，要么文档化需外部传入 `--ledger`。
8. sidecar 在途项待收口：待 `yanzhiti07-sidecar.test.ts` 写入完成后跑通单测；确认 MERGED backend 实际挂载 `/api/rsi/status`（含 `X-Yanzhiti07-Bridge` 校验）并完成最小联调探针；`contracts/` 目前为空。

### P2（清理与卫生）

9. 清理拷贝带入的 `dual_model_gateway/venv_cpu/`（4.7 MB 异机虚拟环境残余）及大量 `*.bak_p*` 备份文件。
10. 清理 `desktop/apps/studio/scripts/tmp-durable-crash.sqlite-shm/-wal` 等测试残留物；`backend/.gitignore` 需覆盖 venv/备份/缓存。
11. 建议把本次基线命令固化为 `MERGED` 的 QA 快速冒烟脚本（backend unit/app + auto_evolve 小集 + desktop 指定 2 文件），便于后续轮次对比通过数与耗时。

## 5. 可复跑命令汇总

```powershell
# backend（确保跑的是 MERGED 代码）
$env:PYTHONDONTWRITEBYTECODE='1'
$env:PYTHONPATH='D:\GIT\YANZHITI\MERGED\backend\src'
Set-Location D:\GIT\YANZHITI\MERGED\backend
& 'C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe' -c "import yanzhiti; print(yanzhiti.__file__)"
& 'C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe' -m pytest tests/unit/app -q -p no:cacheprovider --tb=line
& 'C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe' -m pytest tests/unit/auto_evolve/test_feature_foundry.py tests/unit/auto_evolve/test_fitness_judge_degraded.py -q -p no:cacheprovider

# desktop 冒烟
Set-Location D:\GIT\YANZHITI\MERGED\desktop\apps\studio
bun test --isolate src/bun/secrets.test.ts tests/installed-file-names.test.ts
```
