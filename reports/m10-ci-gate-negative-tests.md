# M10 CI 门禁负向单测报告

## 结论

已完成并可重复离线运行：新增 5 条 `unittest` 用例，覆盖 M9 未覆盖的三条失败路径（setup 失败跳过 verify、verify 非零退出记录退出码、verify 缺少 `OVERALL: PASS` 两种子情形），另加一条假成功路径对照。负向单测 5/5 全绿、0.567s；随后实跑真实 `python scripts/ci-gate.py` 仍 `exit 0`、`pass=true`、`errors=[]`。未改动 `scripts/ci-gate.py` 或任何 MERGED 业务代码：`SETUP`/`VERIFY`/`DEFAULT_REPORT` 本身是模块级常量，单测通过 `importlib` 加载后用 `unittest.mock.patch` 注入临时假脚本，无需生产代码改缝。

- 日期：2026-12-27
- 范围：仅 `D:\GIT\YANZHITI\MERGED`；源仓 `YANZHITI07` / `YANZHITIDESK10` 只读未改；未启停 daemon/后台进程；未联网、未调真模型、未写密钥。

## 改动文件

| 文件 | 说明 |
|---|---|
| `tests/test_ci_gate_negative.py` | 新增离线负向单测（标准库 `unittest`，无第三方依赖） |
| `docs/ci-gate.md` | 新增「负向单测（M10）」命令与说明 |
| `reports/m10-ci-gate-negative-tests.md` | 本报告 |
| `reports/ci-gate-latest.json` | 本次真实门禁实跑刷新的摘要（`pass=true`） |

`scripts/ci-gate.py`、`scripts/verify-merged.py` 未改动。

## 覆盖的失败路径

| 用例 | 注入方式 | 断言 |
|---|---|---|
| `test_setup_failure_skips_verify` | 假 setup 输出 stderr、exit 3；假 verify 若被执行会写 marker | gate 返回非零；`setup.ok=false`、`setup.exit=3`；`errors` 含 `setup-merged-runtime exited 3` 与 `verify skipped because setup failed`；marker 不存在（verify 确实未运行） |
| `test_verify_nonzero_exit_records_code` | 假 setup exit 0；假 verify 输出 `OVERALL: PASS` 但 exit 7 | gate 返回非零；`verify.exit=7`；`errors` 含 `verify-merged exited 7` |
| `test_verify_missing_overall_pass_fails` | 假 verify exit 0，仅输出 `OVERALL: FAIL` | gate 返回非零；`verify.overall="FAIL"`；`errors` 含断言失败信息 |
| `test_verify_empty_output_fails` | 假 verify exit 0，空输出 | gate 返回非零；`verify.overall=None`；`errors` 含断言失败与 `verify exited 0 without OVERALL: PASS` |
| `test_fake_success_path_passes` | 假 setup/verify 均 exit 0，verify 输出 `OVERALL: PASS` | gate 返回 0；`pass=true`；`errors=[]` |

隔离性：所有报告写入 `tempfile.TemporaryDirectory` 并通过 `--report` 指定；不读写真实生产账本/数据，不触碰 `reports/ci-gate-latest.json`。

## 命令与输出摘要

### 负向单测

```powershell
python tests/test_ci_gate_negative.py
```

- 结果：`Ran 5 tests in 0.567s` → `OK`；PowerShell 计时墙钟约 1.15s。
- 使用系统 Python 3.13.13（无 pytest 依赖，纯标准库，离线、快速）。

### 真实门禁复跑

```powershell
python scripts/ci-gate.py
```

- setup：exit 0，`reused: true`，3.2s
- verify：exit 0，231.63s，六步均 PASS（desktop-affected-bun-test、studio-typecheck、studio-vite-build、backend-unit-app、backend-auto-evolve-subset、cross-stack-e2e-probe），输出 `OVERALL: PASS`
- gate：PASS，exit 0；`reports/ci-gate-latest.json`：`pass=true`、`errors=[]`、`git_head=f5da9b052fde1f0c24584c83f8bd82497ca9c105`

## 已知限制

1. 单测通过临时假脚本验证门禁编排与判定逻辑，不替代真实 `verify-merged.py` 的业务覆盖；真实链路以本次实跑为准。
2. 未新增超时路径（exit 124）与 `git` HEAD 获取失败（`unknown`）用例；本次范围按任务要求覆盖三条主失败路径。
3. 单测直接调用 `main()` 并断言返回值（等价于 `sys.exit(main())` 的退出码），未额外起一层子进程；如后续把 `main()` 改为不返回退出码需同步调整。
4. `tests/test_ci_gate_negative.py` 为新建未跟踪目录，未提交 git；`docs/ci-gate.md` 与 `reports/ci-gate-latest.json` 为已跟踪文件的工作树修改。
