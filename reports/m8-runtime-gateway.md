# M8 最后一公里可用化报告（模型可见性 / 运行时准备 / 仓库卫生）

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED`；源仓 `YANZHITI07` / `YANZHITIDESK10` 只读、未写入、未提交、未启停其进程；未调真模型。
- 起始状态：工作树干净、HEAD `2b9c7be`（M7 收口）；M8 代码提交 `de92baf feat(m8): read-only 07/DESK10 model visibility, runtime setup script and hygiene`，本报告提交后打 tag `merged-m8-green`。

## 1. 改动清单

### 1.1 双网关 / 模型可见性（只读）
- 先探明 07 实际路径（隔离临时数据根启动 07 app 实测）：
  - `GET /v1/models` → **404**（该路径位于独立 `dual_model_gateway`，不在 07 FastAPI app）；
  - `GET /api/local-models/models` → 200，扁平本地模型清单（推荐+已下载，实测 2 项）；
  - `GET /api/models` → 200，39 个 provider 对象（内嵌 `models` 列表）；`/api/models/active` 超时不使用。
- 新增 `desktop/apps/studio/src/bun/yanzhiti07-rpc-probe.ts` 模型可见性聚合：
  - `collect07Models`：sidecar running 时只读 GET `http://127.0.0.1:<port>/api/local-models/models`（10s 超时）；失败或空列表时回退 `/api/models` 拍平 provider.models；记录实际 endpoint 与脱敏 error；
  - `Gateway.listGatewayModelIdsForView()`（`gateway.ts` 新增导出）：只读汇总 DESK10 网关**本地/静态可见**模型（运行中本机推理服务 `/v1/models`、本地 TTS/ASR、`yanzhiti-desk-tts`/`yanzhiti-desk-image` 与文生图模型目录），不调用外部云网络、不改网关转发/路由逻辑；
  - 返回 `models: {from07, fromDesk, diff}`，`diff` 含 onlyIn07 / onlyInDesk / common 与 counts；非 running 时 `models=null`；探测失败仅记录 error 不阻塞状态卡。
- UI `yanzhiti07-sidecar-card.tsx`：运行中新增「07 可用模型」与「与 DESK10 网关模型差异」只读摘要区（模型 chips + 仅 07 有/仅 DESK10 有/共有计数及 07 独有模型示例）；07 模型探测失败显示「模型清单暂不可用」降级提示；新增 6 个中英 i18n key（parity 测试通过）。
- 测试：`yanzhiti07-sidecar-card.test.tsx` 扩展运行中视图（断言 07 模型、差异数量）并新增模型端点失败降级用例；`yanzhiti07-probe-integration.test.ts` 真实 backend 集成断言 `from07.ok`、endpoint=`/api/local-models/models`、`fromDesk.models` 含能力别名、diff counts 自洽、停止后 `models=null`。

### 1.2 运行时打包/准备最小方案
- 新增 `MERGED/scripts/setup-merged-runtime.py`：
  - 读取 `backend/pyproject.toml`（`requires-python: >=3.11,<3.14`、47 个依赖计数、核心依赖清单展示）；
  - 选择基础 Python 3.11–3.13；目标默认 `MERGED/backend/.venv`；
  - 以 `--system-site-packages` 创建 venv 复用本机 fastapi/uvicorn/pytest 等重依赖（最省磁盘、无需联网）；
  - 若目标盘可用空间 < 250MB（实测创建前 D: 仅 30.4MB），自动改在 `C:\Users\LML\AppData\Local\yanzhiti-merged-backend-venv` 创建，并用 junction 链接 `MERGED/backend/.venv -> C:\...`（不提交 git）；
  - 校验 venv 可导入 fastapi/uvicorn/pytest，且 `PYTHONPATH=backend/src` 下 `import yanzhiti` 来源为 `MERGED/backend/src`；输出 JSON 摘要；重复执行幂等复用。
- `verify-merged.py`：Python 解析优先 `backend/.venv` → `backend/runtime/python` → `MERGED/runtime/python` → `MERGED_PYTHON` env → 系统 Python；开头与 SUMMARY JSON 明确输出实际 Python 路径及来源（实测 `python: D:\GIT\YANZHITI\MERGED\backend\.venv\Scripts\python.exe [backend/.venv (isolated runtime)]`）。
- 文档更新：README、`contracts/merged-config-map.md` 写明运行时发现顺序、准备脚本、部署/回滚步骤；`.gitignore` 增加 `backend/.venv/`、`runtime/`、`**/runtime/python/`、`*.egg-info/`、`.mypy_cache/`、`.bin/`、`reports/verify-*.json`（venv 未被跟踪）。

### 1.3 磁盘与仓库卫生
- 审计 `git ls-files`（7473 个跟踪文件）：无 `__pycache__`/`*.pyc`/`node_modules`/`.venv`/`dist`/`.bin`/`*.bak`/`*.log`/`*.db` 等可疑跟踪项（suspicious=0）；最大跟踪文件为必要资源 `tokenizer.json` 7.0MB、`video-prompts.json` 3.9MB 等，无大二进制垃圾。
- 清理 MERGED 内非 venv/node_modules 的 `__pycache__`；`backend/.venv` 为 junction（ReparsePoint → C 盘独立 venv），`git ls-files backend/.venv` 为空、`git check-ignore` 命中；最终 `git status --porcelain` 0 行。
- 顺带修复 M8 回归中暴露的 backup 估算 flake：`backup/index.ts` `walkRoot` 的 `readdir`/`stat` 对 Windows 瞬时 EBUSY/EPERM 做最多 3 次短暂重试，避免 `estimateBackup` 静默漏算文件（typecheck 0 错误，backup 单测 2 轮 23 pass/0 fail）。

## 2. 命令与真实输出

### 2.1 运行时准备脚本（首次 + 幂等）
```
> python scripts\setup-merged-runtime.py
{
  "ok": true,
  "target": "D:\\GIT\\YANZHITI\\MERGED\\backend\\.venv",
  "physical_target": "C:\\Users\\LML\\AppData\\Local\\yanzhiti-merged-backend-venv",
  "link": "D:\\GIT\\YANZHITI\\MERGED\\backend\\.venv -> C:\\Users\\LML\\AppData\\Local\\yanzhiti-merged-backend-venv",
  "base_python": "C:\\Users\\LML\\AppData\\Local\\Programs\\Python\\Python313\\python.exe",
  "venv_python": "D:\\GIT\\YANZHITI\\MERGED\\backend\\.venv\\Scripts\\python.exe",
  "system_site_packages": true,
  "pyproject": {"requires_python": ">=3.11,<3.14", "dependencies_count": 47},
  "disk_free_mb_before": 30.4,
  "disk_free_mb_physical_before": 6315.3,
  "used_c_fallback": true,
  "import_origin": "D:\\GIT\\YANZHITI\\MERGED\\backend\\src\\yanzhiti\\__init__.py",
  "elapsed_s": 9.05
}
> python scripts\setup-merged-runtime.py   # 二次幂等
{"ok": true, "reused": true, "import_origin": "D:\\GIT\\YANZHITI\\MERGED\\backend\\src\\yanzhiti\\__init__.py", "elapsed_s": 2.49}
```

### 2.2 新增/受影响测试（聚焦轮）
```
> bun test --isolate --timeout 60000 src/shared/i18n-parity.test.ts src/mainview/app/yanzhiti07-sidecar-card.test.tsx src/bun/yanzhiti07-sidecar.test.ts
 24 pass / 0 fail / 727 expect() calls
Ran 24 tests across 3 files. [6.37s]

> bun test --isolate --timeout 200000 src/bun/yanzhiti07-probe-integration.test.ts
 3 pass / 0 fail / 49 expect() calls
Ran 3 tests across 1 file. [41.60s]

> bun test --isolate --timeout 60000 src/bun/backup/index.test.ts   （连续 2 轮）
run1: 23 pass / 0 fail
run2: 23 pass / 0 fail
```

### 2.3 `verify-merged.py` 默认模式（多轮，真实输出）
- 迭代记录：M8 首次默认验证（改动前/中）曾出现 1 次 `backup/index.test.ts` 估算用例 4864 vs 5888 的瞬时漏算（Windows FS flake）；加 `walkRoot` 重试修复后连续两轮全 PASS。
- 修复后第 1 轮（m8_verify3.log）：
```
python: D:\GIT\YANZHITI\MERGED\backend\.venv\Scripts\python.exe  [backend/.venv (isolated runtime)]
PASS  desktop-affected-bun-test  exit=0  80.75s   （119 pass / 6 skip / 0 fail; Ran 125 tests across 14 files. [80.62s]）
PASS  studio-typecheck  exit=0  5.23s
PASS  studio-vite-build  exit=0  7.88s
PASS  backend-unit-app  exit=0  14.03s           （120 passed, 4 skipped; 11.89s）
PASS  backend-auto-evolve-subset  exit=0  17.34s （101 passed, 1 skipped; 16.72s）
PASS  cross-stack-e2e-probe  exit=0  13.25s      （healthz/health/rsi 200, no writes, reaped, port released）
OVERALL: PASS
round2_exit=0
```
- 修复后第 2 轮（m8_verify4.log）：
```
PASS  desktop-affected-bun-test  exit=0  78.66s   （119 pass / 6 skip / 0 fail; Ran 125 tests across 14 files. [78.54s]）
PASS  studio-typecheck  exit=0  6.1s
PASS  studio-vite-build  exit=0  4.17s
PASS  backend-unit-app  exit=0  22.97s           （120 passed, 4 skipped; 20.14s）
PASS  backend-auto-evolve-subset  exit=0  36.83s （101 passed, 1 skipped; 35.85s）
PASS  cross-stack-e2e-probe  exit=0  20.13s
OVERALL: PASS
round3_exit=0
```
模拟模型端点说明（隔离环境实测）：`/api/local-models/models` 200（2 项，首项 `YanZhiTi/YanZhiTi-Flash-9B-Q4_K_M`）、`/api/models` 200（39 个 provider）、`/v1/models` 404；e2e 探针报告断言 `healthz/health/rsi` 均 200、`no_business_writes=true`、`child_reaped=true`、`port_released=true`。

## 3. 限制与说明

1. 07 模型列表来自 `/api/local-models/models`（默认空数据根下为推荐模型 2 项，不含未下载/未配置 provider 的远端模型）；`/api/models` 仅作回退拍平。DESK10 差异清单为本地/静态可见模型（不调用外部云），因此仅作可见性摘要，**不合并模型目录、不改网关转发逻辑**。
2. `setup-merged-runtime.py` 以 `--system-site-packages` 复用本机依赖（不联网、最省盘）；不是独立可分发运行时，换机仍需系统 Python 3.11–3.13 + 基础依赖或联网补装。venv 物理落 C 盘经 junction 接入（D: 盘仅约 30MB 可用）。
3. 未重跑 M8 全量模式（默认模式已覆盖受影响桌面 + 后端 app/auto_evolve 子集 + e2e）；M7 全量基线仍为 tag `merged-m7-green`（桌面 6419/51/0、auto_evolve 1215/22）。
4. 源仓 07 `dirty` 因外部自进化/人工进程持续波动（M8 开始 283 → 结束见最终汇报）；HEAD 未变；DESK10 未变。
5. M7 遗留的 skip 面（无头截屏 3、Windows PowerShell 1、缺账本 auto_evolve 22 skip）保持不变；未回写源仓 07 的 `/api/health` 别名与运行时改动需后续合并源仓时同步。

## 4. 源仓对照

| 仓库 | M8 开始 HEAD / dirty | M8 结束 HEAD / dirty | 说明 |
|---|---|---|---|
| YANZHITI07 | `9dd0f6a2719ad364dfc950cc8b82e49f30f58ff4` / 283 | 同左 / 288 | HEAD 未变；dirty 波动为外部进程改动，非 M8 写入 |
| YANZHITIDESK10 | `30c6e85fada1f77c039e2933319b27ecc18dcb55` / 54 | 同左 / 54 | 全程未变 |
