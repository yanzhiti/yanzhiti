# 5 分钟快速上手并成为共建者

> 无需模型、无需联网、无需第三方 Python 依赖。只需要 Python 3.10+ 和 git。

## 第 1 步（1 分钟）：克隆
```bash
git clone https://github.com/yanzhiti/yanzhiti.git
cd yanzhiti
```

## 第 2 步（2 分钟）：一键验证自进化
```bash
python scripts/onboard.py
```
它会自动运行：
1. **90 秒自进化 Demo**（`scripts/demo_self_evolution.py`）：在临时 git 仓库中真实演示
   - 空心注释补丁 → 机器门拒绝
   - 真实净改动 + fitness ACCEPT → 采纳
   - 引入回归 → 拒绝并通过 `GitCheckpoint` 回滚
2. **自进化挑战基线**（`scripts/rsi_challenge.py`）：7 项任务，预期 `score=1.0`

期望看到：
```text
[PASS] Self-evolution 90s demo (machine gate + rollback)
[PASS] Self-evolution challenge baseline (6 tasks)
DEMO_RESULT={... "adopted": true, "regression_rejected": true, "rollback_restored": true ...}
```

Windows / macOS / Linux 命令一致；若失败请附 `python scripts/onboard.py --json` 输出开 Issue。

## 第 3 步（1 分钟）：选一个 Issue 认领
- 打开 GitHub Issues，筛选 `good first issue`，或查看 [`GOOD_FIRST_ISSUES.md`](./GOOD_FIRST_ISSUES.md)。
- 在 Issue 下评论「I'd like to take this」，说明你的计划即可开始。
- 新贡献者推荐从：文档/翻译、模型预设、MCP 连接器、测试补齐、UI 小改善入手。

## 第 4 步（1 分钟）：提交第一份贡献
```bash
git checkout -b feat/my-first-contribution
# 修改文件 / 补一个挑战任务
git commit -m "feat: add my first contribution"
git push origin feat/my-first-contribution
```
在 GitHub 发起 PR，使用模板说明改动、验证命令与结果。CI 会自动运行 Demo、挑战基线与前端门禁。

## 挑战赛（可选但有署名）
编辑 `scripts/rsi_challenge.py`，新增一个调用真实 `auto_evolve` 引擎的任务（禁止假函数/弱化安全门），附上测试并通过 `python scripts/rsi_challenge.py`。优秀任务会被列入挑战榜和 Release 致谢。

## 常见问题
- **Python 版本**：需要 Python 3.10+；`python` 不可用时可试 `python3`。
- **桌面端开发**：需要 Bun；`cd desktop/apps/studio && bun install --frozen-lockfile && bun run dev`（可选，不影响第 2 步）。
- **网络**：第 2 步完全离线；桌面端安装依赖时需要联网。
- **安全**：不要提交真实 API Key、Token、用户数据或日志。

## 链接
- 主 README：[`../README.md`](../README.md) · English: [`../README.en.md`](../README.en.md)
- 贡献指南：[`../CONTRIBUTING.md`](../CONTRIBUTING.md)
- 自进化挑战：[`SELF_EVOLUTION_CHALLENGE.md`](./SELF_EVOLUTION_CHALLENGE.md)
- 路线图：[`../ROADMAP.md`](../ROADMAP.md)
