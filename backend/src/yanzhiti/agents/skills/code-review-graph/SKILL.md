---
name: code-review-graph
description: "基于代码图谱做精准、省 Token 的 AI 代码审查。当用户希望只审查本次改动真正影响的代码（爆炸半径分析）、避免重复扫描整个代码库、或在 CI 生成风险评分/测试缺口报告时触发。触发表达包括「审查这次改动」「code review 这次 PR」「这次改动影响哪些地方」「爆炸半径」「review 一下别扫全库」以及任何 /code-review-graph 调用。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🔍"
---

# Code Review Graph

用代码图谱 + 爆炸半径分析，替代"把整个仓库喂给模型"的传统 AI 审查，平均节省 **65 倍 Token**（实测 36–376 倍）。

## 能力

1. **构建代码图谱**：函数、类、调用/导入/继承/依赖关系，落库本地 SQLite（无需上传代码）。3000 文件项目增量解析（仅重解析哈希变化的文件），2 文件改动约 2.5s。
2. **爆炸半径分析**：改了哪些文件 → 反向可达集算出受影响符号与文件 → 识别测试缺口 → 给出 0-100 风险评分。
3. **LSP 精化**：对 Python/TS/JS 用真实语言服务器 `references` 查询补强跨文件边，提升影响分析准确率（F1 0.69→更高）。
4. **MCP 集成**：经 FastMCP 暴露 `build_graph` / `analyze_impact_radius` / `get_review_context` / `refine_with_language_server` / `export_graph_html`，仅回传关键片段给 Claude/Codex 等。
5. **可视化**：导出 D3.js 交互式力导向图（爆炸半径高亮），展示架构瓶颈与耦合热点；也可在控制台前端 `/code-graph` 页面直接查看（REST 端点 `/workspace/code-review-graph/graph`）。
6. **LSP 双向跳转**：`lsp_jump` 对符号定位做 definition→callers 闭环（定义 + N 跳调用方），供精确定位影响范围，无 LSP 时安全 no-op。

## 使用

### 作为 Agent 审查流程（推荐）

审查改动时**不要**扫全库，按 `references/review_workflow.md` 走
"建图 →（LSP 精化）→ 取 `get_review_context` 紧凑片段 → 给审查意见"。
一键脚本见 `scripts/review.sh <repo> <changed_file>...`。

### 作为内置能力（Python）

```python
from yanzhiti.code_review_graph import (
    GraphStore, parse_project, analyze_impact, refine_with_lsp, export_html,
)

root = Path("/path/to/repo")
store = GraphStore.get_instance(root / ".yanzhiti_code_graph.db")
parse_project(store, root)                       # 增量建图
refine_with_lsp(store, root)                     # 可选 LSP 精化
report = analyze_impact(store, changed_files)    # 爆炸半径
export_html(store, Path("/tmp/g.html"), report)  # D3 可视化
```

### 作为 MCP server（供外部 AI 工具调用）

```bash
python -m yanzhiti.code_review_graph.mcp_server --root /path/to/repo
```

在 MCP client 配置里指向该 server，调用 `get_review_context(root, changed_files)`
即可拿到"只含受影响符号紧凑片段"的审查上下文。

### 作为 CLI

```bash
yanzhiti crg build  /path/to/repo
yanzhiti crg impact /path/to/repo --files src/foo.py src/bar.py
yanzhiti crg refine /path/to/repo --files src/foo.py   # LSP 精化边
yanzhiti crg graph  /path/to/repo --files src/foo.py   # 导出图谱 JSON
yanzhiti crg viz    /path/to/repo /tmp/graph.html --files src/foo.py  # D3 可视化
yanzhiti crg jump   /path/to/repo src/foo.py 12 8      # LSP 定义→调用方闭环
```

## 工程价值

* **CI 集成**：`.github/workflows/code-review-graph.yml` 在 PR 自动跑爆炸半径分析并评论风险评分/测试缺口报告。
* **本地优先**：图谱存 SQLite，不上传代码到云端。
* **覆盖 35+ 语言**：经 ast-grep（Tree-sitter）解析；Python 文件回退标准库 `ast`；Python/TS 经 LSP 精化。
