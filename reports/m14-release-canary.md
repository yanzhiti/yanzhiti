# M14 小波：产物/文档收口、无签名 canary 评估、密钥复核

- 日期：2026-12-27
- 范围：仅改 `D:\GIT\YANZHITI\MERGED`；原仓 `YANZHITI07` / `YANZHITIDESK10` 只读，未写入、未重启其进程、未提交其仓库；未联网；未安装任何工具或系统服务。
- 起始/验证 HEAD：`6f2eee6df3ef8f16b346d9eb4bd24aa36aadde30`（`merged-m12`）。

## 1. 产物与文档刷新

### 1.1 CI 门禁重跑（真实输出）
命令：`cd D:\GIT\YANZHITI\MERGED; python scripts/ci-gate.py --report reports/ci-gate-latest.json`

- setup-merged-runtime：PASS，2.68s，复用 `backend/.venv`
- verify-merged：PASS，154.01s，`OVERALL: PASS`
  - desktop-affected-bun-test：PASS 94.44s，`119 pass / 6 skip / 0 fail / 1094 expect() calls`（125 tests / 14 files）
  - studio-typecheck：PASS 6.37s
  - studio-vite-build：PASS 4.42s
  - backend-unit-app：PASS 18.1s，`120 passed, 4 skipped`
  - backend-auto-evolve-subset：PASS 15.39s，`101 passed, 1 skipped`
  - cross-stack-e2e-probe：PASS 14.27s，临时端口 `60914`，healthz/health/rsi 均 200，`no_business_writes: true`，子进程回收与端口释放通过
- gate：PASS，exit=0；`reports/ci-gate-latest.json` 更新为 `git_head=6f2eee6df3ef8f16b346d9eb4bd24aa36aadde30`（与运行时的 HEAD 一致），`started_at=2026-12-27T13:07:21+08:00`，`finished_at=2026-12-27T13:09:58+08:00`。
- 说明：本报告及 M14 修订会形成后续 docs 提交，届时 `git_head` 相对新 HEAD 会滞后一个提交（符合 `docs/ci-gate.md` 新增的快照语义说明）；代码改动另行验证见 1.4。

### 1.2 陈旧产物 `reports/m1-e2e-probe.json` 刷新
命令：
```powershell
cd D:\GIT\YANZHITI\MERGED\backend
$env:M1_PYTHON="D:\GIT\YANZHITI\MERGED\backend\.venv\Scripts\python.exe"
$env:PYTHONDONTWRITEBYTECODE="1"
& $env:M1_PYTHON scripts/m1_cross_stack_probe.py --report D:\GIT\YANZHITI\MERGED\reports\m1-e2e-probe.json
```
真实输出：`ok: true`，临时端口 `61403`，`startup_seconds: 15.91`，`healthz.status=200`、`health_ok=true`、`health_legacy.status=200/ok=true`、`rsi_status.status=200`（1097.0ms），`no_business_writes: true`，exit=0。该文件不再含 M1 历史 `health_legacy=404` 的陈旧口径。

### 1.3 `.hutch` 路径与过时引用修正
- `reports/m12-final-convergence.md:20`：`desktop/.hutch/` → `desktop/apps/studio/.hutch/`（实际 tracked 218 文件）。
- `reports/m12-final-convergence.md:83`：遗留项中的 `.hutch/` 补全为 `desktop/apps/studio/.hutch/`。
- `docs/ci-gate.md:37`：`.hutch` 后补充实际路径 `desktop/apps/studio/.hutch`（218 文件）。
- `docs/ci-gate.md:9`：补充 `ci-gate-latest.json` 的 `git_head` 为运行时 HEAD 的快照语义，滞后需重跑刷新。
- `reports/m13-qa-convergence.md` 作为 QA 历史复核证据随本次提交入库（未改动其结论）。

### 1.4 密钥清理后的回归验证
因 1.5 清除了启动规格中的明文 key，追加针对性验证：
- `backend/.venv/Scripts/python.exe -m pytest tests/unit/auto_evolve/test_gate_governor.py tests/unit/auto_evolve/test_patch_granularity_and_watchdog.py tests/unit/auto_evolve/test_fallback_endpoint_health.py tests/unit/auto_evolve/test_unblock_evolution_pipeline.py -q -p no:cacheprovider --tb=line` → `59 passed, 1 skipped in 2.22s`，exit=0。
- `desktop/apps/studio` `bun x tsc --noEmit` → exit=0。

## 2. 无签名 canary 打包与窗口走查

### 2.1 实际尝试命令与真实失败原因
1) 按 `package.json` 脚本：
```powershell
cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio
$env:ELECTROBUN_NO_SIGN="1"; $env:NO_PROXY="127.0.0.1,localhost,[::1],::1"
bun run build:canary
```
真实输出：`error: Module not found "stamp-brand.mjs"`、`script "build:canary" exited with code 1`。
- 当前工作树 `desktop/apps/studio/stamp-brand.mjs` 不存在且不在 git 索引/历史中（`git log --all -- .../stamp-brand.mjs` 无输出）；`build:canary`/`build:dev`/`build:stable`/`start`/`dev` 脚本首步都依赖它。

2) 绕过品牌脚本直接调用 Electrobun（先无离线标志，240s 超时；后加 `DASH_RELEASE_OFFLINE=1` 捕获日志）：
```powershell
$env:ELECTROBUN_NO_SIGN="1"; $env:DASH_RELEASE_OFFLINE="1"
bun x electrobun build --env=canary
```
真实 stderr：`hutch electrobun: bun 1.4.4 is not installed; offline mode cannot download it` / `error: ToolchainNotInstalledOffline`。
- 本机 `electrobun 2.0.6` 的 Hutch 编排要求精确的 Bun `1.4.4`；本机仅有 `D:\GIT\Orca\node_modules\bun\bin\bun.exe`（1.5.0），离线模式无法下载。
- 首次未加 `DASH_RELEASE_OFFLINE=1` 的尝试长时间无输出并在 240s 超时终止，期间对 tracked `desktop/apps/studio/.hutch/**` 产生了同步改写/新增（`.changelog/`、`.cottontail-tmp/`）；已全部 `git checkout` / `git clean` / 删除临时目录还原，工作树仅保留本节声明的有意改动，无构建产物残留。
- 未安装 NSIS `makensis`、未签名、未安装系统服务、未打开 GUI 窗口；未伪造任何安装包或窗口走查截图。

### 2.2 最小补齐步骤（后续可执行）
1. 恢复 `desktop/apps/studio/stamp-brand.mjs`（或从发布分支取回；`build:canary` 首步）。
2. 在本机准备 Bun `1.4.4`（Hutch 期望的精确版本）或允许联网让 Hutch 下载工具链；若保留离线模式，需预置 `1.4.4` 与其投影缓存。
3. 执行：`$env:ELECTROBUN_NO_SIGN="1"; $env:DASH_RELEASE_OFFLINE="1"; bun run build:canary`，随后 `bun scripts/verify-island-build.mjs`。
4. 窗口走查：`bun run dev`（或运行产出的无签名 canary 包），在 System→RSI 屏核对只读状态面板与 sidecar 未配置降级，退出后检查 5199/8660–8670 无残留进程/端口。
5. 完整 installer 另需 NSIS `makensis` + 签名材料，属更后续波次。

### 2.3 可提供的替代证据
- CI 内 `yanzhiti07-probe-integration` / sidecar 测试与 `rsi-foundry-status-panel` 组件测试均通过（见 1.1），说明面板渲染与 sidecar/降级逻辑在模块级可验证；真实窗口走查因上述工具链缺失未能执行。

## 3. 明文密钥复核（重要发现与处置）

原假设“MERGED tracked 无真实明文 API key”**不成立**，`git grep` 在 tracked 文件中发现真实生产形态密钥，已在本波清除：

| 文件:行 | 处置 |
|---|---|
| `backend/rsi_daemon_launch_spec.py:45` | `PRIMARY_API_KEY = os.environ.get("YZT_RSI_LLM_API_KEY", "")`（原硬编码 `ark-a498...` 已删除） |
| `backend/start_rsi_ark.cmd:34,39,64` | 删除硬编码 `ark-b3b7...`，改为提示从环境变量读取，`--api-key` 用 `%YZT_RSI_LLM_API_KEY%` |
| `backend/start_rsi_local.cmd:28,82` | 删除硬编码 `ark-a498...`，改为提示从环境变量读取，`--api-key` 用 `%YZT_RSI_LLM_API_KEY%` |
| `desktop/apps/studio/src/bun/pixelle-lite/pixelle_video/services/api_services/image_processor.py:21` | 默认参数由硬编码 `sk-bcab...` 改为空串，沿用其构造函数内 `api_key or os.getenv("DASHSCOPE_API_KEY")` 回退 |

- 复核命令：`git grep -nE 'ark-a498dd57|ark-b3b7070d|sk-bcab316d' -- . ':!reports/m12-final-convergence.md' ':!reports/m13-qa-convergence.md'` → 无命中。
- `backend/.env.example` 仅含 `YANZHITI_*` 与注释掉的 `OPENAI_API_BASE`/`OPENAI_API_KEY` 占位；vendored `agentscope_runtime` 的 `.env.example` 均为 `your-*` 占位符，无真实密钥。其余命中为测试夹具/规则样例（`sk-123...`、`AKIAIOSFODNN7EXAMPLE`、`sk-abcdef...` 等）。
- **遗留风险（重要）**：上述明文 key 仍存在于 MERGED 的 git 历史（`6f2eee6` 及更早），本次未重写历史；且本次仅改 MERGED，原仓 `YANZHITI07` 仍保留相同密钥及常驻进程命令行明文（pid 144332 等，QA 已记录），应视为已泄露并在源仓侧轮换/改为环境变量或文件注入。`reports/m12/m13` 中仅保留了脱敏前缀与说明，未含完整 key。

## 4. 外部风险备注（不处理原仓）
- 源仓 `YANZHITI07` 常驻进程仍监听 `8665`（本次检查 `Get-NetTCPConnection` 仅见 `8665` 属于原仓 pid 84192），其 daemon 命令行含明文 `--api-key`；MERGED 复跑后 `8000/8670/5199/61403` 无监听，无属于 MERGED 的残留 python/bun 进程。
- 本机 Bun 1.5.0 与项目 `packageManager` 声明 1.4.2、Hutch 期望 1.4.4 不一致，是 canary 打包阻塞之一。

## 5. 改动文件清单（file:line）
- `backend/rsi_daemon_launch_spec.py:45`
- `backend/start_rsi_ark.cmd:34,39,64`
- `backend/start_rsi_local.cmd:28,82`
- `desktop/apps/studio/src/bun/pixelle-lite/pixelle_video/services/api_services/image_processor.py:21`
- `docs/ci-gate.md:9,37`
- `reports/m12-final-convergence.md:20,83`
- `reports/ci-gate-latest.json`（M14 重跑快照）
- `reports/m1-e2e-probe.json`（M14 探针刷新）
- `reports/m13-qa-convergence.md`（QA 历史证据入库）
- `reports/m14-release-canary.md`（本报告）

## 6. 复跑命令摘要
```powershell
cd D:\GIT\YANZHITI\MERGED; python scripts/ci-gate.py --report reports/ci-gate-latest.json
cd D:\GIT\YANZHITI\MERGED\backend; $env:M1_PYTHON="D:\GIT\YANZHITI\MERGED\backend\.venv\Scripts\python.exe"; & $env:M1_PYTHON scripts/m1_cross_stack_probe.py --report D:\GIT\YANZHITI\MERGED\reports\m1-e2e-probe.json
cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio; $env:ELECTROBUN_NO_SIGN="1"; $env:DASH_RELEASE_OFFLINE="1"; bun x electrobun build --env=canary
```
