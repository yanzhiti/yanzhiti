# M9 CI 门禁报告

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED`；源仓 `YANZHITI07` / `YANZHITIDESK10` 只读未改；未启停任何 daemon/后台进程；未调用真模型；未写入密钥或生产数据。
- 起始基线：HEAD `b846bba259e0edfbc2f36a8c2766c95afe532969`（M8 收口，工作树干净）。

## 1. 改动

| 文件 | 说明 |
|---|---|
| `scripts/ci-gate.py` | 新增 M9 可选重复门禁：setup → verify 默认模式 → 断言 `OVERALL: PASS` → 写 `reports/ci-gate-latest.json`；任一步失败非零退出 |
| `docs/ci-gate.md` | 简短运行说明、依赖、覆盖范围与边界 |
| `reports/ci-gate-latest.json` | 第二次实跑生成的摘要（2026-12-27T05:41:01+08:00，pass=true） |
| `reports/m9-ci-gate.md` | 本报告 |

### 关键实现位置（`file:line`）

- `scripts/ci-gate.py:47-76` `run_cmd`：子进程带超时，超时（124）/spawn 异常不吞错，输出完整回显。
- `scripts/ci-gate.py:79-90` `git_head`：记录运行前 git HEAD。
- `scripts/ci-gate.py:93-111` `parse_overall` / `extract_verify_summary`：按行正则锚定 `OVERALL: PASS|FAIL`，并提取各步骤 PASS/FAIL、退出码、耗时、内嵌 verify JSON。
- `scripts/ci-gate.py:142-160` 依赖 `setup-merged-runtime.py`（exit 0 才继续 verify；失败记录错误并跳过 verify）。
- `scripts/ci-gate.py:161-192` 运行 `verify-merged.py` 默认模式，断言 `verify exit==0` 且 `overall=="PASS"`，缺失/不符均写入 `errors`。
- `scripts/ci-gate.py:196-200` 汇总 `pass` 并写出 JSON 摘要；`217-222` 打印摘要，`0 if pass else 1` 退出。
- `scripts/verify-merged.py:401` 被解析的 `OVERALL: PASS` 输出行；`scripts/verify-merged.py:384-409` 被复用的 verify 摘要。
- `scripts/setup-merged-runtime.py:218-230` 复用已有健康 venv（本次两轮均 `reused: true`）。

## 2. 命令

```powershell
python scripts/ci-gate.py
```

无密钥、无环境变量注入；使用当前 `python`（Python 3.13.13）驱动，verify 内部自动解析 `backend/.venv` 隔离运行时，bun 来自 `D:\GIT\Orca\node_modules\bun\bin\bun.exe`。

## 3. 两次实跑摘要

### 第 1 轮（exit 0）
- setup：exit 0，reused=true，import_origin=`D:\GIT\YANZHITI\MERGED\backend\src\yanzhiti\__init__.py`，3.32s
- verify（214.14s）：
  - PASS desktop-affected-bun-test 127.43s（119 pass / 6 skip / 0 fail）
  - PASS studio-typecheck 10.5s
  - PASS studio-vite-build 15.04s
  - PASS backend-unit-app 18.02s（120 passed, 4 skipped）
  - PASS backend-auto-evolve-subset 28.47s（101 passed, 1 skipped）
  - PASS cross-stack-e2e-probe 13.68s（healthz/health/rsi 200，no_business_writes=true，reaped/port released）
  - `OVERALL: PASS`
- gate：PASS，exit 0，摘要写入 `reports/ci-gate-latest.json`

### 第 2 轮（exit 0，保留的 latest 摘要）
- setup：exit 0，reused=true，2.75s
- verify（134.14s）：
  - PASS desktop-affected-bun-test 76.74s（119 pass / 6 skip / 0 fail）
  - PASS studio-typecheck 6.51s
  - PASS studio-vite-build 4.35s
  - PASS backend-unit-app 15.68s（120 passed, 4 skipped）
  - PASS backend-auto-evolve-subset 15.54s（101 passed, 1 skipped）
  - PASS cross-stack-e2e-probe 14.31s
  - `OVERALL: PASS`
- gate：PASS，exit 0；`reports/ci-gate-latest.json`：`git_head=b846bba259e0edfbc2f36a8c2766c95afe532969`、`pass=true`、`errors=[]`、`started_at=2026-12-27T05:41:01.898681+08:00`、`finished_at=2026-12-27T05:43:18.807901+08:00`。

两轮均未出现既有无关失败。

## 4. 未覆盖项与说明

1. 门禁默认模式等价于 `verify-merged.py` 默认模式（桌面受影响 14 文件 + 后端 app + auto_evolve 子集 + e2e）；**不含** `--full` 全量桌面 bun test / 全量 auto_evolve，也不单独跑 `verify-merged.py --full`。
2. 失败路径（setup 失败、verify 非零、缺少 `OVERALL: PASS`）仅通过代码静态审阅保证非零退出与 `errors` 落盘，本轮未人为注入故障实跑；后续可补一个负向单测。
3. `reports/ci-gate-latest.json` 中 `setup.summary_line` 取 setup 输出末行（缩进 JSON 末行为 `}`），无功能性影响，setup 状态以 `setup.exit/ok` 为准。
4. 门禁依赖本机 Python 3.11–3.13（含 fastapi/uvicorn/pytest）、`backend/.venv`（首次需 `setup-merged-runtime.py` 或联网补依赖）、bun 及已安装的 `desktop/apps/studio` node_modules；换机需按 `docs/ci-gate.md` 准备。
5. 本报告与 `ci-gate-latest.json` 记录的 git HEAD 为提交前基线 `b846bba`（生成摘要时新改动尚未提交）；提交本波改动后 HEAD 会前进，下一次门禁运行会刷新 `git_head`。
6. 未修改源仓、未启停 daemon/后台进程、未包含任何密钥或生产数据。
