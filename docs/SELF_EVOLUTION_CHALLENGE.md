# YANZHITI Self-Evolution Challenge v0.1

面向全球开发者的**可复现自进化门禁挑战/基准**：不靠排行榜口水战，只用真实机器的公开结果说话。

## 怎么玩

```powershell
cd YANZHITI
python backend\.venv\Scripts\python.exe scripts\rsi_challenge.py
```

输出 JSON 示例见 [`demo/challenge-result.json`](./demo/challenge-result.json)（当前基线：7/7，score=1.0）。

## 当前任务

| ID | 目标 | 期望结果 |
|---|---|---|
| T1 | 只加注释的空心补丁 | 拒绝 `trivial_or_no_net_code_diff` |
| T2 | 引入回归失败 | 拒绝 `fitness_regressed` |
| T3 | 有真实净改动 + fitness ACCEPT | 采纳 `machine_verified_fitness` |
| T4 | 无提升（NEUTRAL）且未开渐进 | 默认拒绝 `fitness_no_lift:NEUTRAL` |
| T5 | 占位提案名（todo） | 拒绝 `placeholder_log_or_name` |
| T6 | fitness REJECT 后门控保持有界 | 不低于种子安全下界 |
| T7 | 修改只读测试目录 | 拒绝 	ests_readonly:* |

## 贡献新任务（PR 规则）

1. 新任务必须调用真实引擎（`paired_verification` / `gate_governor` / `git_checkpoint` 等），不得用假函数。
2. 每个任务给出 `id`、`pass`、`detail`，并在 `docs/SELF_EVOLUTION_CHALLENGE.md` 登记。
3. 必须可离线复现（不依赖真实 LLM/网络）；需要模型的扩展放单独 `--online` 分组。
4. 不允许为了分数弱化既有断言；安全门禁永远优先于通过率。

## 长期方向

- 加入真实源码修复任务（含行为测试、回归测试与检查点回滚）。
- 引入多语言（Python/TS/Rust）候选与跨栈契约任务。
- 公开每轮 `score` + `reason` 分布，作为 RSI 进化能力的可追踪指标。
