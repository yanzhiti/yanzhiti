# Code Review Graph — Agent 审查工作流

当 Agent 被要求审查一次代码改动时，**不要**扫描整个代码库，而是走下面的
"图谱 + 爆炸半径"流程，把 Token 用量降到传统的 ~1/65。

## 触发

用户说"审查这次改动 / review 这个 PR / 这次改动影响哪些地方"时，
调用本 skill 背后的 Python 能力（或等价的 MCP tool）。

## 步骤

1. **定位改动文件**
   从 git diff / PR 拿到本次改动的文件清单 `CHANGED`。

2. **确保图谱是最新的**（仅增量解析改动文件）
   ```bash
   yanzhiti crg build /repo --files CHANGED...
   ```
   或在 Python 中：
   ```python
   from yanzhiti.code_review_graph import parse_project, GraphStore
   store = GraphStore.get_instance(Path("/repo/.yanzhiti_code_graph.db"))
   parse_project(store, Path("/repo"), only_files=[Path("/repo")/f for f in CHANGED])
   ```

3. **（可选）用 LSP 精化边**，提升影响分析准确率（F1 0.69→更高）
   ```bash
   yanzhiti crg refine /repo --files CHANGED...
   ```

4. **取审查上下文（关键一步：只回传受影响符号）**
   ```bash
   yanzhiti crg impact /repo --files CHANGED...
   ```
   或在 Python 中调用 `analyze_impact`，其返回：
   - `changed_symbols` 本次改动的符号
   - `affected_symbols` / `affected_files` 爆炸半径
   - `test_gap` 缺少覆盖的测试文件
   - `risk_score` 0-100 风险评分

   若经 MCP 消费，直接调 `get_review_context(root, CHANGED, max_symbols=40)`，
   它返回 `impact` + 受影响符号的紧凑代码片段（snippets），**这就是喂给
   你的唯一上下文**，不要再去读全库。

5. **撰写审查意见**
   基于第 4 步拿到的 `snippets` + `affected_files` 给出：
   - 改动是否破坏了爆炸半径内的调用方
   - 是否有 `test_gap`（建议补哪些测试）
   - 按 `risk_score` 给出审查优先级

6. **（可选）可视化交付**
   ```bash
   yanzhiti crg viz /repo /tmp/graph.html --files CHANGED...
   ```
   生成 D3.js 交互式图谱（爆炸半径高亮），可作为审查附件交给用户。

## 原则

- **只审查受影响代码**，绝不一字不差地重读整库。
- **本地优先**：图谱存 SQLite，代码不上传云端。
- **增量**：文件哈希未变则跳过解析，2 文件改动约 2.5s。
