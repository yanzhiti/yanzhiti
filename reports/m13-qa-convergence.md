# M13-QA 只读复核：M12 收口真实性、独立复跑与打包/实机走查评估

- 日期：2026-12-27
- 复核范围：仅 `D:\GIT\YANZHITI\MERGED`（只读命令 + 独立复跑；仅写入本报告）。
- 约束遵守：未改业务代码/脚本/配置，未提交，未重启或停止任何服务，未联网，未安装软件；复跑 CI 门禁时用 `--report` 指向系统临时目录，未覆盖仓库内 `reports/ci-gate-latest.json`（`vite build` 仅更新 ignored 的 `dist/`）。
- 独立复跑时间：本报告生成前于本机完成，结束时 `git status --porcelain` 为空。

## 0. 结论（先行）

- **M12 收口真实，可宣布 MERGED 合并完成（工程收口层面）**；无 P0 阻塞。
- 独立证据全部通过：HEAD=`6f2eee6df3ef8f16b346d9eb4bd24aa36aadde30` 即 annotated tag `merged-m12` 指向；工作树干净；backend unit app `120 passed, 4 skipped`（30.7s）；desktop 受影响 bun test `36 pass / 0 fail`（60.84s）；`tsc --noEmit` exit 0（12.82s）；完整 `python scripts/ci-gate.py` **PASS**（墙钟 174.58s，verify `OVERALL: PASS`，probe `ok: true`）；负向单测 `5 tests OK`（0.925s）。
- 与 M12 自报有一处可解释偏差：仓库内 `reports/ci-gate-latest.json` 的 `git_head=e13b703`，不是当前 HEAD `6f2eee6`（后者仅新增 M12 报告/docs 并刷新了 JSON，门禁运行发生在 `e13b703`）。本 QA 在 `6f2eee6` 上复跑门禁同样 PASS（见下），所以不构成伪造证据，但属于应说明的“报告快照落后一个 docs 提交”。
- 打包/实机走查目前**未做**且当前环境做“完整可安装包”有阻塞（缺 NSIS `makensis`、缺签名证书、可能需联网下载构建组件）；但基础 `vite build` 通过、`electrobun`/`rcedit`/`.hutch` 均在本机存在，M14 可先做“不联网、无签名”的 canary 打包试验并记录风险。

## 1. MERGED git 状态独立复核

| 项目 | 实测 | 判定 |
|---|---|---|
| HEAD | `6f2eee6df3ef8f16b346d9eb4bd24aa36aadde30` | 一致 |
| `merged-m12` 指向 | `6f2eee6df3ef8f16b346d9eb4bd24aa36aadde30`（annotated tag） | 一致 |
| 工作树 | `git status --porcelain=v1` 0 条 | 干净 |
| 近期提交 | `f5da9b0`(M9) → `e411d61`(M10/M11) → `e13b703`(清理) → `6f2eee6`(M12 docs/报告) | 与 M12 报告一致 |
| M10/M11 入库文件 | `rsi-foundry-status-panel.tsx` / `.test.tsx`、`rsi-screen.tsx`、`shared/i18n.ts`、`tests/test_ci_gate_negative.py`、`docs/ci-gate.md` 均为 tracked | 已入库 |
| 被清理项 | `backend/scripts` 已无 `tmp_evo_*.py`/`_*probe.py` 等 15 个一次性脚本；`backend/venv_cpu`、`backend/dual_model_gateway/venv_cpu` 不存在；磁盘无 `*.bak_p*`；`git ls-files` 无 `backup/_ops` 之外误跟踪（`backup/_ops` 为业务包，非 ops 脚本） | 清理真实、不破坏测试 |
| `.hutch` | **实际路径为 `desktop/apps/studio/.hutch`（tracked 218 个文件）**，`desktop/.hutch` 不存在 | 依赖在位；M12 报告写的 `desktop/.hutch/` 路径表述不准确（P2 文档） |
| `electrobun.config.ts` | tracked，1 个文件 | 在位 |

结论：M12 提交链、tag、清理动作与 M10/M11 入库均真实；无“自报入库实际未入库”问题。

## 2. 独立复跑结果（真实输出与耗时）

环境：backend `backend/.venv/Scripts/python.exe`（隔离 venv，PYTHONPATH=`MERGED/backend/src`，临时 `YANZHITI_WORKING_DIR`/`YANZHITI_SECRET_DIR`，`YANZHITI_AUTH_ENABLED=false`）；bun `D:\GIT\Orca\node_modules\bun\bin\bun.exe`（1.5.0，项目 packageManager 为 bun@1.4.2，可用但不完全同版本，记为 P2 注意）；desktop 测试 `NO_PROXY=127.0.0.1,localhost,[::1],::1`。

### 2.1 backend tests/unit/app（独立单步）
- 命令：`pytest tests/unit/app -q -p no:cacheprovider --tb=line --rootdir MERGED/backend`
- 输出：`120 passed, 4 skipped, 1 warning in 28.43s`，exit=0，墙钟 **30.7s**。
- 与 M12 自报 `120 passed, 4 skipped` 一致；warning 为 `pkg_resources` 弃用提示，非新问题。

### 2.2 desktop 受影响 bun test + tsc（独立单步）
- bun test 6 文件：`i18n-parity`、`yanzhiti07-sidecar-card`、`rsi-foundry-status-panel`、`yanzhiti07-sidecar`、`yanzhiti07-sidecar-degrade`、`yanzhiti07-probe-integration`（`--isolate --timeout 180000`）
  - 输出：`36 pass / 0 fail / 830 expect() calls / Ran 36 tests across 6 files [60.15s]`，exit=0，墙钟 **60.84s**。
  - 含真实 sidecar 拉起→探活→停止链路（probe-integration），未见失败。
- `bun x tsc --noEmit`：exit=0，**12.82s**，无输出错误。
- 结论：M10/M11 面板、i18n、sidecar 与降级回归均绿。

### 2.3 完整 CI 门禁：`python scripts/ci-gate.py`
- 命令：`python scripts/ci-gate.py --report C:\Users\LML\AppData\Local\Temp\deveco\m13-ci-gate.json`
- 摘要（真实输出）：
  - setup-merged-runtime：PASS（复用 `backend/.venv`）
  - desktop-affected-bun-test：PASS，87.26s
  - studio-typecheck：PASS，6.57s
  - studio-vite-build：PASS，14.05s
  - backend-unit-app：PASS，18.8s
  - backend-auto-evolve-subset：PASS，28.1s（101 passed, 1 skipped）
  - cross-stack-e2e-probe：PASS，15.88s（临时端口 55822，healthz/health/rsi 均 200，`no_business_writes: true`，子进程回收、端口释放断言均通过）
  - **OVERALL: PASS**，gate exit=0，墙钟 **174.58s**（比 M12 的 292s 快，因 auto_evolve 子集与桌面测试缓存/系统负载差异，非跳过步骤）。
- 与 `reports/ci-gate-latest.json` 对比：
  - 该 JSON：`pass=true`、`errors=[]`、`git_head=e13b7031d8fa7203d8f56ba9d33a5e948002c5a0`、verify 289.34s、setup 复用、6 步 PASS。
  - **git_head 与当前 HEAD 不一致**（`e13b703` vs `6f2eee6`）；`git show --stat 6f2eee6` 证实差异提交仅改了 `docs/ci-gate.md`、`reports/ci-gate-latest.json`、`reports/m12-final-convergence.md` 三个文档/报告文件，未改代码。本 QA 已在当前 HEAD 复跑同等门禁 PASS，证明结果可由当前代码复现，但建议 M14 首次动作是刷新该 JSON 的 git_head/耗时使其与 HEAD 对齐（P2）。
  - 注意：该 JSON 文件中 `git_head` 是 e13b703，说明提交 6f2eee6 时未重新跑门禁而是提交了 e13b703 时生成的快照；这是流程瑕疵，不是测试造假。

### 2.4 负向单测
- `python tests/test_ci_gate_negative.py`：`Ran 5 tests in 0.925s / OK`，exit=0。
- 覆盖 setup 失败跳过 verify、verify 非零退出码、缺 OVERALL PASS、空输出、伪成功路径；证据真实。

## 3. 跨栈 live 证据、密钥/账本与残留

- `backend/scripts/m1_cross_stack_probe.py` 存在且为 tracked；本次独立运行（CI 内）通过，使用 OS 临时端口与临时数据根，`healthz`/`health`/`rsi/status` 200，`no_business_writes:true`，子进程回收+端口释放断言通过。
- desktop `yanzhiti07-probe-integration.test.ts` 与 `yanzhiti07-sidecar*.test.ts` 均在本 QA 6 文件复跑中通过，隔离数据根与 `NO_PROXY` 本机直连生效。
- 证据文件一致性抽查：
  - `reports/m12-final-convergence.md` 的 live 数字（backend probe 临时端口 59742、sidecar pid 143132/8670）为历史运行记录，本 QA 独立复跑使用新端口/新 pid，结论一致。
  - **`reports/m1-e2e-probe.json` 为陈旧 tracked 产物**：其中 `health_legacy.status=404 / ok=false`，与当前探针与 CI 断言（health alias 200、ok=true）冲突；不影响当前测试，但作为“证据文件”易误导，应在 M14 更新或标注为 M1 历史基线（P2）。
- 密钥/账本扫描：
  - tracked 文件中未发现真实生产密钥/账本/数据库/`.env`；命中项均为测试夹具/示例（`AKIAIOSFODNN7EXAMPLE`、`sk-abcdefghijklmnopqrstuvwxyz`、正则规则样例）。唯一可疑明文 `sk-bcab...` 位于 `desktop/apps/studio/src/bun/pixelle-lite/.../image_processor.py:21` 的第三方 vendored 代码默认值（与 M12 报告口径一致，建议 M14 评估是否上游示例 key，P2）。
  - `git ls-files` 无 `backend/auto_evolve/engine/data`、`backend/.yanzhiti-data`、`desktop/.rsi`、`*.db`、`*.bak_p*`、`venv_cpu`。
- 残留进程/端口：
  - 本次复跑后 8000/8670/5199 无监听；CI probe 临时端口已释放；未发现路径属于 `MERGED` 的残留 python/bun 进程。
  - 机器上存在**先于本次复跑的源仓 `YANZHITI07` 后台进程**（未由本 QA 启动，也未触碰）：`python -u rsi_watchdog.py`（pid 129196）、`python -m yanzhiti app --port 8665`（pid 84192，端口 8665 在听）、`rsi_daemon`（pid 144332，命令行含明文 `--api-key ark-...`，已脱敏）、以及 `pytest tests/unit/auto_evolve ... YANZHITI07/.yanzhiti-data/...`（pid 141544）。这不是 MERGED 残留，但暴露两个风险：① 源仓 daemon 与本机 8665 端口常驻；② 生产 API key 出现在进程命令行（可被本机用户/进程列表读取）。本 QA 按只读边界未处理（P1 安全提示，归属源仓运维，不阻塞 MERGED 收口）。

## 4. 打包 / 实机走查评估（不实际安装、不弹窗）

### 4.1 现状盘点
- desktop 根 `package.json`：turbo build/typecheck/test/lint；`scripts/release.mjs` 发布流水线。
- studio `package.json` 已有可执行打包脚本：
  - `build:dev`：`bun stamp-brand.mjs && vite build && electrobun build && bun scripts/verify-island-build.mjs`
  - `build:canary`：`bun stamp-brand.mjs && vite build && electrobun build --env=canary`
  - `build:stable`：…`electrobun build --env=stable`
  - `build:installer`：`node scripts/build-installer.mjs`（前置需先产出 `build/<channel>-win-x64/YANZHITI-Setup.tar.zst`）
  - `start`/`dev`：`bun stamp-brand.mjs && vite build && electrobun dev [--watch]`
- 打包依赖实测：
  - `desktop/apps/studio/.hutch` 218 文件 tracked；`electrobun.config.ts` present；`desktop/apps/studio/node_modules/electrobun` 与 `node_modules/.bin/electrobun.exe/.bunx` present；`rcedit-x64.exe` present；`vite build` 已 PASS（输出 `dist/` 783 文件）。
  - `makensis`（NSIS）**未安装**（PATH 与 `C:\Program Files (x86)\NSIS` 均无）→ `build:installer` 当前必然阻塞。
  - electrobun 构建可能需联网获取/校验运行时或平台工具链，且 `electrobun.config.ts` 默认 `ELECTROBUN_NO_SIGN !== "1"` 时尝试签名；本机无签名证书上下文。未验证 `electrobun build` 实际耗时，预计 1–5 分钟并占用数百 MB–1GB 磁盘（当前可用磁盘约 5.4GB，M9 报告记录），存在超时/磁盘/联网失败风险。
  - 实机窗口走查需要桌面 GUI 会话与在本机启动打包后或 `electrobun dev` 窗口，可能弹窗；本次任务禁止执行。

### 4.2 当前环境能否做真实打包窗口测试
- **完整安装包（NSIS Setup.exe）**：当前不能（缺 NSIS，且签名/联网不确定）。
- **无安装包的应用包（electrobun build canary/dev，无签名）**：理论可行，风险中等（联网/磁盘/签名默认逻辑/较长耗时），需 M14 明确授权联网与允许生成 ignored `build/` 产物。
- **源码态实机窗口（`bun run dev` 或 `electrobun dev`）**：可行但会启动 GUI 窗口、占用 5199 端口并可能触发后端/后端探测；需明确授权并准备关闭清理，不能作为纯只读步骤。
- 本次未实际运行上述任何打包/启动命令。

### 4.3 M14 可行清单（建议顺序与预计耗时）
1. **刷新门禁快照（无风险，~3–5 分钟）**：`python scripts/ci-gate.py`（会写 `reports/ci-gate-latest.json`，需授权写仓库报告），使 `git_head` 对齐当前 HEAD；预计 3–5 分钟（本次实测 174.58s；首次冷启动可能 ~300s）。
2. **文档/证据纠偏（低风险，分钟级）**：更正 M12 报告中 `.hutch` 路径为 `desktop/apps/studio/.hutch`；更新或标注 `reports/m1-e2e-probe.json` 为历史基线；评估 vendored `image_processor.py` 示例 key；更新 `docs/ci-gate.md` 说明快照 HEAD 语义。
3. **canary 无签名打包试验（中风险，~3–8 分钟，需联网授权与写 `build/`）**：
   ```powershell
   cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio
   $env:ELECTROBUN_NO_SIGN="1"; $env:NO_PROXY="127.0.0.1,localhost,[::1],::1"
   bun run build:canary
   bun scripts/verify-island-build.mjs
   ```
   预计 3–8 分钟、生成 `desktop/apps/studio/build/`（ignored）；风险：联网下载/校验、磁盘 ~5.4GB 余量、Electrobun 路径长度/tar 断言失败、bun 版本差异（本机 1.5.0 vs 项目声明 1.4.2）。失败时保留日志即可，不追装工具。
4. **源码态实机窗口走查（中风险，~1–3 分钟 + 交互，需 GUI/允许弹窗）**：`bun run dev`（或 `electrobun dev`），在 System→RSI 屏验证只读面板（有 sidecar 时显示健康/RSI 字段，无 sidecar 时降级提示），核对窗口无白屏、i18n 中英切换、侧栏卡片启停；结束必须关闭窗口并核查 5199/8660–8670 无残留。
5. **完整安装包（高阻塞，需先安装 NSIS + 签名材料）**：`bun run build:stable` → `node scripts/build-installer.mjs`；需安装/授权 NSIS、可能需证书与联网，预计 10–20 分钟；当前环境不具备，建议列为后续独立波次，不阻塞 M12 收口。

## 5. P0 / P1 / P2 清单

- **P0（阻塞）**：无。
- **P1（重要但不阻塞 M12 工程收口）**：
  1. 源仓 `YANZHITI07` 常驻进程命令行含明文生产 API key（pid 144332）且 8665 端口在听；非 MERGED 产生，但应尽快在源仓运维侧改为环境变量/文件注入并轮换密钥。
  2. 实机打包/窗口走查证据仍缺失（M11/M12 明确只做到 happy-dom + tsc/vite + CI + sidecar 模块级 live）；对外宣称“可交付桌面应用”前必须补 M14 的 canary 打包+窗口走查。
- **P2（整理项）**：
  1. `reports/ci-gate-latest.json` 的 `git_head=e13b703` 落后 HEAD `6f2eee6`（当前 HEAD 独立复跑 PASS；建议刷新）。
  2. `reports/m12-final-convergence.md` 将 `.hutch` 路径写成 `desktop/.hutch`，实际为 `desktop/apps/studio/.hutch`（tracked 218 文件）。
  3. `reports/m1-e2e-probe.json` 陈旧（health alias 404），与当前 probe 200 口径冲突。
  4. 本机 bun 1.5.0 与项目声明 1.4.2 不一致；CI 可用但打包（NSIS/bun 替换逻辑）需在 M14 显式验证版本。
  5. vendored `image_processor.py` 默认示例 key `sk-bcab...` 建议确认并清理。
  6. 完整 installer 路径依赖 NSIS `makensis`（当前未装）与签名证书，环境未就绪。

## 6. 复核命令记录（可重复）

```powershell
cd D:\GIT\YANZHITI\MERGED
git rev-parse HEAD; git rev-list -n1 merged-m12; git status --porcelain=v1
# backend
$env:PYTHONPATH="D:\GIT\YANZHITI\MERGED\backend\src"; $env:PYTHONDONTWRITEBYTECODE="1"
$env:YANZHITI_WORKING_DIR="$env:TEMP\m13qa-working"; $env:YANZHITI_SECRET_DIR="$env:TEMP\m13qa-secret"; $env:YANZHITI_AUTH_ENABLED="false"
D:\GIT\YANZHITI\MERGED\backend\.venv\Scripts\python.exe -m pytest tests/unit/app -q -p no:cacheprovider --tb=line --rootdir D:\GIT\YANZHITI\MERGED\backend
# desktop
cd D:\GIT\YANZHITI\MERGED\desktop\apps\studio; $env:NO_PROXY="127.0.0.1,localhost,[::1],::1"; $env:no_proxy=$env:NO_PROXY
& D:\GIT\Orca\node_modules\bun\bin\bun.exe test --isolate --timeout 180000 src/shared/i18n-parity.test.ts src/mainview/app/yanzhiti07-sidecar-card.test.tsx src/mainview/app/rsi-foundry-status-panel.test.tsx src/bun/yanzhiti07-sidecar.test.ts src/bun/yanzhiti07-sidecar-degrade.test.ts src/bun/yanzhiti07-probe-integration.test.ts
& D:\GIT\Orca\node_modules\bun\bin\bun.exe x tsc --noEmit
# full gate（不覆盖仓库报告）
cd D:\GIT\YANZHITI\MERGED; python scripts/ci-gate.py --report C:\Users\LML\AppData\Local\Temp\deveco\m13-ci-gate.json
python tests/test_ci_gate_negative.py
```
