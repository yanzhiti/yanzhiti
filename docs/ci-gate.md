# MERGED CI 门禁（M9）

一条命令完成运行时准备 + 默认验证 + `OVERALL: PASS` 断言 + 摘要落盘：

```powershell
python scripts/ci-gate.py
```

结果写入 `reports/ci-gate-latest.json`（时间、git HEAD、setup/verify 摘要、pass/fail）。其中 `git_head` 记录门禁实际运行时的 HEAD；若随后另有文档/报告提交，快照 HEAD 会滞后一个提交，应重新运行门禁刷新，不要把旧快照当作最新代码证据。
成功退出码 0；setup 失败、verify 非零退出或缺少 `OVERALL: PASS` 都会写失败摘要并非零退出。

## 依赖

- Python 3.11–3.13（本机系统 Python 或 `MERGED_PYTHON` 覆盖），需可导入 `fastapi`、`uvicorn`、`pytest`（`setup-merged-runtime.py` 用 `--system-site-packages` 复用；无 `.venv` 时需要联网补装缺失依赖）。
- 隔离运行时：`python scripts/setup-merged-runtime.py` 准备/复用 `backend/.venv`（盘空间不足时自动落 C 盘 junction，见 `reports/m8-runtime-gateway.md`）。
- Bun（`MERGED_BUN` 或 PATH / `D:\GIT\Orca\node_modules\bun\bin\bun.exe`）及 `desktop/apps/studio` 已安装依赖。
- 可选参数：`--report <path>`、`--setup-timeout`、`--verify-timeout`（默认 600s / 1800s）。

## 覆盖范围

门禁默认模式复用 `scripts/verify-merged.py`：桌面受影响测试、studio typecheck、vite build、backend `tests/unit/app`、auto_evolve 子集、跨栈 e2e 探针。全量桌面/auto_evolve 模式（`verify-merged.py --full`）不在门禁默认范围内。

## 负向单测（M10）

离线验证失败路径：setup 非零退出且 verify 被跳过、verify 非零退出（记录退出码）、verify 输出仅有 `OVERALL: FAIL` 或空输出时门禁失败。用临时假脚本替换 setup/verify，报告写入临时目录，不触碰真实账本或生产报告；仅用标准库 `unittest`，约 1 秒内完成：

```powershell
python tests/test_ci_gate_negative.py
```

## 边界

脚本不读取/写入密钥，不修改源仓 `YANZHITI07` / `YANZHITIDESK10`，不启停任何 daemon；测试数据根均隔离在系统临时目录。仓库内不存放任何密钥或生产数据。

## M12 收口记录（2026-12-27）

- 提交：`e411d61` 收口 M10/M11（负向单测 + 只读 RSI/Foundry 面板），`e13b703` 清理一次性 ops 脚本；磁盘 `*.bak_p*`、`venv_cpu`、`desktop/dist`、`desktop/.rsi`、`backend/_patch_*.py` 已清理，`.hutch`（实际路径 `desktop/apps/studio/.hutch`，218 文件）与 `desktop/CHANGELOG.md` 为 typecheck/build 必需依赖保留跟踪。
- 真实门禁实跑：`python scripts/ci-gate.py` → `gate: PASS`，`exit=0`，墙钟约 292s；`reports/ci-gate-latest.json` 为最新摘要。
- 离线负向单测：`python tests/test_ci_gate_negative.py` → 5 tests OK。
- 真实跨栈 live：backend 临时端口 `59742` 启动 `13.87s`，healthz/health/rsi 均 200、无业务写入、进程回收、端口释放；desktop sidecar 真实拉起 pid=143132 port=8670 → running → stopped，退出后 pid 不存在、端口关闭、无 pidfile；降级场景 17 项单测全过。详见 `reports/m12-final-convergence.md`。
