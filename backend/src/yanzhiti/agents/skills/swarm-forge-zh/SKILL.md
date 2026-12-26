---
name: swarm_forge
description: "当希望让多个 AI 像软件开发团队一样协同完成一个编码任务时，使用本 skill。把任务拆成固定角色流水线：程序员(写代码)→代码清理(重构/格式)→架构审查(设计合规)→测试(写测试/跑验证)，每个角色在独立 git worktree 工作避免互相覆盖，按阶段交接代码。适合中大型功能开发、多角色互审、避免单 agent 上下文爆炸。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🏭"
    requires: {}
---

# SwarmForge — 多 Agent 软件工厂流水线

把一个编码任务拆成 **4 个固定角色**，各自在**独立 git worktree** 中工作，按阶段交接代码，避免互相覆盖文件或重复劳动。灵感来源：[unclebob/swarm-forge](https://github.com/unclebob/swarm-forge)。

## 角色定义

| 角色 | 职责 | 产出 |
|------|------|------|
| **coder** | 按需求实现功能代码 | 源码改动 |
| **cleaner** | 重构、格式化、去重复、补注释 | 整洁代码 |
| **architect** | 架构合规审查、接口设计校验 | 审查意见 + 必要调整 |
| **tester** | 写/补单元测试、跑测试、报失败 | 测试用例 + 验证结果 |

---

## 何时使用

- 功能较大，单 agent 上下文容易爆炸
- 用户要求"像团队一样分工开发"
- 需要多角色互审（写代码 ≠ 审架构 ≠ 测测试）
- 想避免多 agent 同时改同一文件互相覆盖

### 不应使用

- 小改动，单 agent 一把梭即可
- 非编码任务（写作、检索、分析）
- 仓库不是 git 仓库（worktree 不可用，会退化为共享 workspace）

---

## 标准流程

### 步骤 1：初始化流水线

用 shell 工具在项目根目录执行：

```bash
python src/yanzhiti/agents/skills/swarm-forge-zh/scripts/swarm_forge.py init --repo .
```

会为每个角色创建独立分支 `swarmforge/<role>` 与独立 worktree `<repo>-sw-<role>`，状态写入 `.swarmforge/state.json`。

### 步骤 2：派发 coder

用 `spawn_subagent` 在独立 worktree 后台执行 coder 角色：

```json
{
  "task": "你是 coder。在当前 worktree 中按以下需求实现功能，只写实现代码，不写测试：<需求描述>。完成后列出改动文件。",
  "fork": true,
  "background": true
}
```

记下返回的 `task_id` 与 `session_id`，写入 state：

```bash
python src/yanzhiti/agents/skills/swarm-forge-zh/scripts/swarm_forge.py status
```

（手动把 task_id 记到 `.swarmforge/state.json` 的 `roles.coder.task_id`，或直接用 `check_agent_task` 轮询。）

### 步骤 3：轮询 + 交接

用 `check_agent_task(task_id)` 轮询 coder 完成。完成后交接给 cleaner：

```bash
python src/yanzhiti/agents/skills/swarm-forge-zh/scripts/swarm_forge.py handoff --from coder --to cleaner
```

这会把 coder 分支合并进 cleaner 的 worktree。然后派发 cleaner：

```json
{
  "task": "你是 cleaner。对当前 worktree 中的代码做重构/格式化/去重复，不改语义，不删测试。完成后列出改动。",
  "fork": true,
  "background": true
}
```

### 步骤 4：架构审查 → 测试

依次 `handoff cleaner→architect`、`handoff architect→tester`，每步派发对应角色任务。architect 关注设计合规与接口；tester 关注补测试与跑验证。

### 步骤 5：合并收尾

测试通过后，把 tester 分支合并回主线：

```bash
python src/yanzhiti/agents/skills/swarm-forge-zh/scripts/swarm_forge.py merge --role tester --target main
```

### 步骤 6：清理

```bash
python src/yanzhiti/agents/skills/swarm-forge-zh/scripts/swarm_forge.py clean
```

移除所有 worktree 与 `swarmforge/*` 分支。

---

## 交接规则

- **严格顺序**：coder → cleaner → architect → tester，不跳步
- **只合并不改写**：handoff 只把上一角色分支 merge 进下一 worktree，下一角色在其 worktree 内继续改
- **失败回退**：若某角色失败，用 `handoff` 把代码退回上一角色重做，不要跨角色直跳
- **并行限制**：同一角色同时只跑一个子任务，避免 worktree 冲突

---

## 与现有能力的关系

| 现有能力 | 本 skill 如何复用 |
|----------|-------------------|
| `spawn_subagent(fork=True)` | 每个角色派发为 fork 子 agent，自动在 worktree 隔离 |
| `check_agent_task` | 轮询各角色完成状态 |
| `code-review-graph` | architect 角色可调用做依赖/影响分析 |
| `code_testing_generator` | tester 角色可调用生成测试 |
| `decision_bus/dag.py` | 流水线状态可进一步接 DAG checkpoint 做断点续跑 |

---

## 注意

- 脚本用 `git worktree`，要求仓库是 git 仓库且无未提交冲突
- worktree 创建在 `<repo>/../<repo>-sw-<role>`，确保父目录可写
- `state.json` 在 `.swarmforge/` 下，建议加入 `.gitignore`
- 各角色子 agent 用 `spawn_subagent` 派发，继承当前 agent 配置；如需不同模型/系统提示，用 `chat_with_agent` 指定专门 agent
- `clean` 会强制删除 worktree 与分支，确认合并后再执行