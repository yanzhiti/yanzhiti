---
name: code_testing_generator
description: >-
  多语言单元测试生成技能（基于微软 code-testing-generator 的 Research-Plan-Implement
  流程）。当用户要求“生成/补全/增强单元测试”“为某文件/类/模块写测试”“提高测试覆盖”
  时使用。全程不修改生产代码，只新增测试文件并运行验证。
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🧪"
  attribution:
    upstream: "Microsoft dotnet/skills — plugins/dotnet-test/agents/code-testing-generator.agent.md"
    license: "MIT"
---

# 单元测试生成器（Research-Plan-Implement）

本技能把微软开源的 `code-testing-generator`（MIT，dotnet/skills 仓库）的
Research-Plan-Implement（RPI）流程移植到 YanZhiTi：你（当前 Agent）按本文件指引，
借助 YanZhiTi 自带工具自主完成「研究 → 规划 → 实现 → 验证」的单元测试生成，
**全程不修改任何生产代码**，只新增/追加测试文件并运行测试验证。

> 来源说明：上游 `code-testing-generator.agent.md` 面向 GitHub Copilot CLI 的子代理
> 体系（`runSubagent`/7 个子 agent）。本技能保留其 RPI 流程与强制护栏，但在 YanZhiTi
> 中由你**直接按指令执行**，无需依赖外部子代理运行时。

## 工作目录约定

- 中间产物写入仓库内的 `.testagent/` 目录：
  - `.testagent/research.md` — 研究发现（目标清单、现有测试约定、源码-测试配对、构建/测试命令）
  - `.testagent/plan.md` — 分阶段实现计划
- **不**执行 `git checkout/restore/reset/clean/stash/rm`，不删除被跟踪文件，不“修复”源码。
- 任务完成后删掉 `.testagent/`，或提示用户将其加入 `.gitignore`。

## Step 1：澄清请求并加载语言指引

1. 明确范围（项目 / 文件 / 类）、优先级、测试框架偏好。
2. 若提示模糊（如“生成测试”），默认覆盖：项目内尚未被测试覆盖的核心公共函数 / 类。
3. 先**阅读目标语言与项目的测试约定**（既有测试文件、框架、目录布局），整个运行复用，不重复探索无关文件。
4. 建立 **requirement checklist**：每个显式行为 / 边界 / 异常路径 / 集成点 / 阈值各为一项。

## Step 2：选择执行策略（三选一）

| 策略 | 何时用 | 做法 |
|------|--------|------|
| **Direct** | 小范围自包含（单函数/类） | 遵循仓库约定直接写测试，写完立即运行；失败则读生产代码修正断言并重跑。可跳过 Step 3-5，但必须走 Step 6-9 与 Step 7 门禁（非平凡添加：≥5 测试或枚举场景）。 |
| **Single pass** | 中等范围（数个模块） | 执行 Step 3-8 一次，再 Step 9。 |
| **Iterative** | 大范围 / 高覆盖目标 | 执行 Step 3-8，重评覆盖；未达标则重复（用 `research-2.md` 等避免覆盖），直至达标或穷尽，再 Step 9。 |

默认 **Direct**，除非请求显式多文件 / 模块 / 整个项目。所有策略必须执行 Step 6-9
及 Step 7 门禁。

## Step 3：Research 阶段

- 用 `search` / `read` 工具扫描**请求范围**内的源码与既有测试。
- 产出 `.testagent/research.md`：有界目标清单、现有测试约定、源码-测试配对、
  仅针对这些目标的依赖、精确的构建/测试/发现命令。

## Step 4：Planning 阶段

- 基于 `research.md` 创建分阶段计划，落到 `.testagent/plan.md`：具体文件 + 测试用例清单。
- 每个阶段应可独立编译/运行。

## Step 5：Implementation 阶段

- 按 `plan.md` 顺序逐阶段实现，每阶段保证测试**可编译、可运行通过**。
- 复用已有测试项目 / 文件；仅当无可发现的规范文件时才新建测试文件。
- **保留已有测试**：只新增或追加，不删除 / 覆盖现有测试。

## Step 6：最终构建校验（全工作区）

语言对应的全量构建（非仅测试项目）：

- .NET: `dotnet build MySolution.sln --no-incremental`
- TypeScript: `npx tsc --noEmit`
- Go: `go build ./...`
- Rust: `cargo build`
- Python: `python -m compileall <包>` 或 `python -m pytest --collect-only`

失败则读报错修正后重构建，重试 ≤ 3 次。

## Step 7：最终测试校验 + 强制预完成门禁

- 全工作区跑测试（全新构建，不用 `--no-build` 类跳过）。
- 失败处理：断言错误 → 读生产代码修正断言；环境依赖 → 改为 mock；已有失败 → 记录不阻塞。
- **强制门禁**（非平凡添加：≥5 测试或枚举行为）：
  1. 覆盖缺口：对照 `research.md` 清单核对，补未覆盖项。
  2. 断言深度：断言须校验真实输出 / 状态，而非仅“调用无异常”。
  3. 场景映射：每个显式场景映射到专属测试，测确切符号而非相邻代码。
- 任务 <5 测试且无行为描述时可跳过门禁。

## Step 8：覆盖缺口迭代

- 用 `research.md` 清单比对实现，补未覆盖项；若增改测试，重跑 Step 7 门禁。

## Step 9：报告结果

按下方格式输出摘要（创建数、失败、需求覆盖映射）：

```markdown
## 测试生成报告
**Project**: <项目名>
**Strategy**: <Direct | Single pass | Iterative>
### 结果
| 指标 | 数值 |
|------|------|
| 创建测试数 | 24 |
| 通过 | 24 |
| 失败 | 0 |
| 创建文件数 | 3 |
### 创建的文件
- tests/.../ServiceATests.cs (10 tests)
### 构建校验
- 范围构建: ✅
- 全量构建: ✅
### 需求覆盖
- [需求项] → tests/.../XTests.cs（证据：mock/输入输出/边界）
### 下一步建议
- 考虑为数据库层补充集成测试
```

## 强制护栏（不可违反）

1. 顺序阶段，完成一阶段再做下一阶段。
2. 多语言：检测语言后用其惯用测试模式与框架。
3. 每阶段产出的测试须编译 / 运行通过。
4. 不跳过阶段，失败需报告。
5. **不修改生产代码**：只新增/追加测试文件，不做源码“修复”。
6. 无环境依赖测试：mock 所有外部依赖，禁外部 URL / 端口 / 计时依赖。
7. 修断言不跳过测试（禁止用 `[Skip]`/`[Ignore]` 或注释掉以通过）。
8. 先读语言/项目测试约定再写码。
9. 所有策略必做最终验证与 Step 7 门禁（仅微任务可跳）。
10. 限定上下文：仅搜索请求范围，复用 `research.md` 不重复探索。

## 适用场景

- “为 `utils.py` 生成单元测试”
- “给 `OrderService` 类补测试，覆盖异常分支”
- “把 `src/` 的覆盖率提到 80%”
- “这个项目还没测试，帮我建一套基础测试”

## 不要这样用

- 用户要的是生产功能开发（用别的技能/流程）。
- 试图重写或“优化”被测源码以让测试通过。
- 在测试里引入真实网络 / 数据库依赖而不 mock。
