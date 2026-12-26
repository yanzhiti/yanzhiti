---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: ca6e5d8c-5a0b-4751-9b57-5f40228c9f60:fc946bc7-8ee2-47ad-b5d5-dc82f24dc277
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: ca6e5d8c-5a0b-4751-9b57-5f40228c9f60:fc946bc7-8ee2-47ad-b5d5-dc82f24dc277
  ReservedCode2: ""
---
# 自进化引擎（auto_evolve.engine）

把自进化技术参考文档中描述的 **5 项改进机制 + 三层递归架构 + 认知升级三件套 + APEX 资产管线**
落地为一套**自包含、零三方依赖**的实现层，作为 YANZHITI 自进化体系
（`auto_evolve`）的"机制实现"分支。设计借鉴自早期 EDA 原型项目的
`negentropy`、`skill_recorder`、`security` 子系统架构，但重新实现为
独立可运行版本，不依赖 `yanzhiticore` / 业务层。仅使用 Python 标准库。

> 注：本引擎不修改任何外部项目的代码，仅借鉴架构设计。

---

## 目录

- [已落地机制总览](#已落地机制总览)
- [可信采纳门与决策可观测性（2026-12）](#可信采纳门与决策可观测性2026-12)
- [三层递归自改进架构](#三层递归自改进架构)
- [认知升级三件套](#认知升级三件套)
- [APEX 自主进化资产管线](#apex-自主进化资产管线)
- [架构执行器](#架构执行器architecture_executor)
- [安全契约](#安全契约贯穿所有模块)
- [快速接入](#快速接入后端-agent-运行时)
- [前端对接建议](#前端console-对接建议)
- [已知约束与边界](#已知约束与边界)
- [数据文件](#数据文件运行时生成)
- [测试覆盖](#测试覆盖)

---

## 已落地机制总览

### 基础 6 项机制

| # | 机制 | 对应文档 | 模块 | 核心类 |
|---|---|---|---|---|
| 1 | 反馈闭环 / 数据飞轮 | 文档一「建立反馈闭环」 | `feedback.py` | `FeedbackLoop` |
| 2 | 失败自愈闭环 | 文档一「Fail→反思→提炼→热替换」 | `self_heal.py` | `ErrorLedger` |
| 3 | 技能自动提炼 | 文档三「SkillFactory」 | `skill_extract.py` | `SkillFactory` |
| 4 | 记忆压缩可靠性 | 文档二「压缩丢失防护」 | `compaction_guard.py` | `CompactionGuard` |
| 5 | 意图契约 / 副作用护栏 | 文档一 §2.3 + 早期 EDA 原型 `tool_guard` | `intent_guard.py` | `IntentGuard` |
| 6 | 混合架构路由 | 文档二「AI 混合架构」 | `hybrid_router.py` | `HybridRouter` |

### L1 代码级自改进（已有，90 分）

| 组件 | 模块 | 核心类 | 说明 |
|------|------|--------|------|
| RSI 状态机 | `rsi_loop.py` | `RSILoopController` | 8 态状态机（IDLE→OBSERVING→REFLECTING→PROPOSING→VALIDATING→ADOPTING→SLEEPING→IDLE） |
| LLM 适配器 | `llm_rsi.py` | `LlmRsiAdapter` | LLM 驱动适配器，模型无关设计（ModelProfile 能力画像） |
| 12 层验证门 | `source_evolution.py` | `SourceCodeEvolutionExecutor` | 12 门验证管线 + 7 层防线 |
| 真 fitness 裁判 | `fitness_judge.py` | `FitnessJudge` | 三条铁律 + held-out 集 |
| 架构适应度检查 | `architecture_fitness.py` | `ArchitectureFitnessChecker` | 耦合度≤15 / 复杂度≤10，12 条规则 |
| DGM 存档树 | `archive.py` | `EvolutionArchive` | 采样 + 变异 + 去重 + 谱系追溯 |

### L2 策略优化层（已连通）

| 组件 | 模块 | 核心类 | 说明 |
|------|------|--------|------|
| 元学习循环 | `meta_learning_loop.py` | `MetaLearningLoop` | 6 种策略推荐 + 轨迹记录 + 迁移效应检测 |
| 内在动机 | `intrinsic_motivation.py` | `IntrinsicMotivation` | 预测误差奖励 + 信息增益 + 好奇心调度 |
| 因果分析 | `causal_analyzer.py` | `CausalAnalyzer` | 目标感知 + 因果图 + 证据聚合 |
| 世界模型 | `world_model.py` | `WorldModel` | 思想实验 + 对抗生成 + 合成数据飞轮 |
| 元认知自感知 | `self_knowledge.py` | `SelfKnowledge` | 能力画像 + 弱点识别 |

### L3 架构搜索层（新建）

| 组件 | 模块 | 核心类 | 说明 |
|------|------|--------|------|
| 架构表示语言 | `architecture_search.py` | `ArchitectureCandidate` / `ModuleSpec` / `ConnectionSpec` | 描述架构方案的模块+连接+层级 |
| 架构变异算子 | `architecture_search.py` | `ArchitectureMutator` | 6 种算子：ADD/REMOVE/SPLIT/MERGE/CONNECT/RESTRUCTURE |
| 架构验证器 | `architecture_search.py` | `ArchitectureVerifier` | 层级依赖+模块完整性+接口兼容+不变量守卫 |
| 架构评估器 | `architecture_search.py` | `ArchitectureEvaluator` | 架构适应度 + held-out 测试 |
| 架构候选数据库 | `architecture_search.py` | `ArchitectureArchive` | 扩展 EvolutionArchive 谱系树 |
| 架构搜索循环 | `architecture_search.py` | `ArchitectureSearchLoop` | 对标 HSI meta-evolver |
| 架构执行器 | `architecture_executor.py` | `ArchitectureExecutor` | L3 蓝图→L1 多文件落地 |

### 认知升级三件套（新建）

| 组件 | 模块 | 核心类 | 说明 |
|------|------|--------|------|
| 功能评估器 | `cognitive_upgrade.py` | `FunctionalEvaluator` | AST 自动生成测试 + 行为等价验证 |
| 语义代码生成器 | `cognitive_upgrade.py` | `SemanticCodeGenerator` | 形式化规格约束下的 LLM 代码生成 |
| 自目标系统 | `cognitive_upgrade.py` | `SelfGoalSystem` | AGI 级自主目标生成 + 能力分解 |

### APEX 资产管线（新建）

| 组件 | 模块 | 核心类 | 说明 |
|------|------|--------|------|
| 进化权限表 | `apex_layer.py` | `EvolutionPermissionTable` | L0-L4 分层进化权限 |
| 锚点回归测试集 | `apex_layer.py` | `AnchorTestSuite` | 永不进化的只读测试集 |
| 程序库 | `apex_layer.py` | `ProgramLibrary` | 管理可复用进化成果资产（.paw） |
| 程序路由器 | `apex_layer.py` | `ProgramRouter` | 按任务匹配最佳程序 |
| 程序组合器 | `apex_layer.py` | `ProgramComposer` | P_a 输出→P_b 输入的显式编排 |
| 缺口检测器 | `apex_layer.py` | `GapDetector` | 需求牵引式进化触发（3 种缺口类型） |
| 进化预算 | `apex_layer.py` | `EvolutionBudget` | 防失控雪崩：编译次数 + token + 退化约束 |
| 谱系管理器 | `apex_layer.py` | `LineageArchive` | 失败分支保留 + 定期复活扫描 |

闭环总线：`orchestrator.py` 的 `EvolutionEngine` 把以上子系统串成
「运行 → 反馈 → 反思 → 提炼 → 热替换」的数据飞轮，并提供单实例
`get_engine()` 供一处接入。

---

## 可信采纳门与决策可观测性（2026-12）

RSI 自进化从「LLM 自评通过即采纳」改为「机器裁决 + 谱系隔离 + 决策留痕」：

| 组件 | 模块 | 核心入口 | 说明 |
|------|------|----------|------|
| 配对验证门（P0） | `paired_verification.py` | `evaluate_source_machine_gate()` / `compute_paired_verdict()` / `is_placeholder_log()` | 验证结论与执行结果绑定成单一裁决：执行成功且有实质产出（AST 去掉 docstring/注释后比较）才允许 `should_adopt=True`；识别占位假闭环日志。 |
| 采纳后落地复核 + 独立检查点 | `git_checkpoint.py` / `rsi_loop.py` | `git_checkpoint.create_checkpoint()` / `_land_adopted_source()` | 采纳后核对净代码落地（拦截「空心采纳」），落袋与回滚走独立检查点，`git add -u` 不再卷走他人未提交改动。 |
| 父代状态隔离评估（P1-5A） | `lineage_worktree.py` | `create_candidate_worktree()` / `candidate_worktree()` / `evaluation_root_scope()` / `merge_worktree_changes_to_main()` | 用 `git worktree add --detach` 把父代 commit 检出到 `.yanzhiti-data/worktrees/…`，候选在隔离树评估、主树零改动；主树在父代之后改过同一文件则判 `worktree_merge_conflict:main_diverged`，不覆盖。 |
| champion 合入门（P1-5B） | `champion_gate.py` | `champion_gate_verdict()` | 机器门通过后还要不差于当前 champion（`benchmark_score` 最高、带机器验收证据的已采纳条目）才允许合回主树。容差 `YZT_RSI_CHAMPION_TOLERANCE`（默认 0.02）；两个防死门口：分母可比性（`benchmark_total` 不同则放行不硬比）与过期阀门（`YZT_RSI_CHAMPION_MAX_AGE_DAYS`，默认 7 天）。 |
| 编辑契约账本（AHE 决策可观测） | `edit_contract.py` | `settle_contract()` / `summarize_contracts()` / `EditContractLedger` / `format_calibration_hint()` | 每次归档记下 LLM 自评（`should_adopt` + `confidence`）与机器裁决的结算：confirmed / overclaimed / underclaimed / no_prediction，附 Brier 值；样本 ≥10 条时把校准结论（命中率、平均置信度 vs 实际采纳率、Brier）注入下一轮 evolve prompt。数据落 `edit_contracts.jsonl`。 |
| 无操作 / 注释-only 门（M-NO-OP） | `meta_evolution_gate.py` | `MetaEvolutionGate.evaluate()` | 元进化门新增：AST 去掉注释/docstring 后无实质差异的补丁直接拒绝。 |

---

## 三层递归自改进架构

基于 HSI / AlphaEvolve / DGM 前沿研究，实现了三层递归自改进架构：

```
L3 ArchitectureSearchLoop.run_search_cycle()
  → L2 MetaLearningLoop.recommend_strategy("architecture_search")
    → L1 RSILoopController.run_cycle()
      → L2 MetaLearningLoop.recommend_strategy("code_diff")
        → L1 LlmRsiAdapter.propose()
```

### 三层对标

| 层级 | HSI 对标 | YANZHITI 实现 | 状态 |
|------|----------|--------------|------|
| L1 代码 Diff 层 | task harness H | `rsi_loop` + `llm_rsi` + `source_evolution` | ✅ 成熟 |
| L2 策略优化层 | evolver | `meta_learning_loop` + `intrinsic_motivation` + `causal_analyzer` + `world_model` | ✅ 已连通 |
| L3 架构搜索层 | meta-evolver | `architecture_search` + `architecture_executor` | ✅ 新建 |

### L2 关键连通点

1. **策略注入**：`rsi_loop._propose()` 中调用 `meta_learning.recommend_strategy()` 推荐策略
2. **轨迹记录**：`rsi_loop._run_cycle_locked()` 的 ADOPTING 阶段后调用 `meta_learning.record_step()`
3. **世界模型预筛选**：`rsi_loop._propose()` 中 LLM 提议后调用 `world_model` 预筛选
4. **饱和触发**：L2 策略优化饱和（学习加速比连续 N 轮 ≤1.0）时自动触发 L3 架构搜索

### L3 六种架构变异算子

| 算子 | 描述 | 安全约束 |
|------|------|---------|
| `ADD_MODULE` | 新增模块 | 不违反 MAX_REFERENCES(≤10)，通过 AF-01~AF-12 |
| `REMOVE_MODULE` | 移除模块 | 模块无外部依赖，不移除 core 层模块 |
| `ADD_CONNECTION` | 新增模块间连接 | 不引入循环依赖，符合层级规则 |
| `SPLIT_MODULE` | 拆分模块 | 拆分后每部分 < MAX_FILE_LINES |
| `MERGE_MODULES` | 合并模块 | 合并后行数 < MAX_CLASS_LINES，耦合度≤15 |
| `LAYER_RESTRUCTURE` | 层级重构 | 不破坏 core→service→interface→tool 方向，通过 neurosym_verify |

详细设计见 [架构自进化路线图](ARCHITECTURE_SELF_EVOLUTION_ROADMAP.md)。

---

## 认知升级三件套

突破 RSI 自进化的三个关键能力缺口：

### 1. 功能评估器（FunctionalEvaluator）

**问题**：RSI 改了代码后，怎么知道"功能没变坏"？
**解决**：AST 自动分析函数签名 → 自动生成测试用例 → 差分测试（旧版 vs 新版行为等价验证）。

- 从函数签名 + docstring 提取 `preconditions` / `postconditions` / `invariants`
- 自动生成边界值 + 随机 fuzzing 测试用例
- 对旧版和新版函数执行相同测试集，比较输出（行为等价，不要求代码相同）
- 判定 `ACCEPT` / `REJECT` / `UNKNOWN` / `TIMEOUT` / `ERROR`

### 2. 语义代码生成器（SemanticCodeGenerator）

**问题**：LLM 生成的代码没有形式化约束，容易跑偏。
**解决**：在 LLM prompt 中注入形式化规格（前置条件 / 后置条件 / 不变量），约束生成。

- `FunctionSpec` 定义函数的形式化规格
- `SemanticCodeGenerator.generate(spec)` 在约束下调用 LLM 生成代码
- 生成后自动调用 `FunctionalEvaluator` 验证行为正确性
- 失败则反馈差异，重试生成（最多 N 轮）

### 3. 自目标系统（SelfGoalSystem）

**问题**：RSI 只能被动响应弱点，不能主动设定进化目标。
**解决**：能力地图 + 缺口检测 → 自主生成进化目标 → 分解为可执行子任务。

- 维护 `CapabilityMap`：已知能力 + 能力级别 + 依赖关系
- 从用户反馈 / 运行日志 / 内在动机三个信号源检测能力缺口
- 生成 `Goal`（有目标描述、验收标准、优先级、截止时间）
- 分解为 `SubTask`（有输入输出规格、预估难度、依赖关系）

### 三件套闭环

```
SelfGoalSystem 生成目标
  → SemanticCodeGenerator 约束生成代码
    → FunctionalEvaluator 验证功能
      → 通过则落地，否则反馈给生成器重试
```

---

## APEX 自主进化资产管线

参考 APEX 架构设计，实现"固定基座 + 可进化上层"的安全结构：

### 五层架构

| 层 | 名称 | 可进化 | 验证要求 | 回滚方式 |
|----|------|--------|---------|---------|
| L0 | 固定层 | ❌ 永不 | — | — |
| L1 | 能力层 | ✅ 新增/替换 | LoRA/技能级测试 | 禁用 |
| L2 | 程序层 | ✅ 新增/替换 | 程序级测试 + 存量不退化 | 替换回旧版 |
| L3 | 脚手架层 | ✅ DGM 式自改 | 全量回归 | Git 回滚 |
| L4 | 元层 | ✅ 只调参 | 双评估器 + 人工审核 | 参数还原 |

### 核心组件

1. **进化权限表**（`EvolutionPermissionTable`）：哪些层允许进化、验证要求、回滚能力
2. **锚点回归测试集**（`AnchorTestSuite`）：永不进化的只读测试集，防止 reward hacking
3. **程序库**（`ProgramLibrary`）：管理 `.paw` 格式的可复用进化成果（不只是一次性 diff）
4. **程序路由器**（`ProgramRouter`）：按任务匹配最佳程序（embedding 检索 + 规则匹配）
5. **缺口检测器**（`GapDetector`）：
   - `NEW_CAPABILITY`：检测到全新能力需求
   - `PROGRAM_DEGRADED`：旧程序在新数据上失效
   - `COMPOSITE_MISSING`：复合能力缺失（A+B→C 但 C 不存在）
6. **进化预算**（`EvolutionBudget`）：每周最多 K 次编译、每次最多 M token、锚点退化 ε 硬约束
7. **谱系管理器**（`LineageArchive`）：
   - 保留失败分支作为"垫脚石"
   - 定期复活扫描：用新数据重测归档中的失败分支

### 与现有系统的关系

| APEX 组件 | 包装/扩展的现有组件 |
|-----------|-------------------|
| L0 安全层 | 包装 12 门验证 + `fitness_judge` |
| L2 程序资产层 | 与 `Archive`（archive.py）互补 |
| 缺口检测器 | 与 `Questioner` 互补 |
| 进化预算 | 与 `SaturationDetector` 互补 |
| 谱系管理 | 扩展 `Archive` 的 parent/children 为完整谱系树 |

---

## 架构执行器（ArchitectureExecutor）

`architecture_executor.py` 把 L3 架构蓝图翻译为 L1 多文件落地：

```
Step 0: ArchitectureVerifier.verify(candidate)     ← L3 验证
Step 1: BlueprintTranslator.translate(candidate)   ← 蓝图→编辑列表
Step 2: ImportGraph.build(project_root)            ← import 依赖图
Step 3: _apply_edits(edits)                        ← L1 多文件协调落地
Step 4: ArchitectureEvaluator.evaluate(result)     ← L3 评估
```

**新增组件**：

- `ImportGraph`：扫描项目所有 `.py` 的 import，构建 `{module: [dependents]}` 依赖图
  - 用于架构变异时自动更新依赖方的 import 语句
- `BlueprintTranslator`：6 种 L3 变异 → `[{file_path, code/old_text/new_text}]`
- `ArchitectureExecutor`：编排 Step 0-4，复用 `SourceCodeEvolutionExecutor` 的多文件事务协调模式

**核心洞察**：L1 的 7 种动作不是"不能复用"，而是"缺少协调层"。
`ArchitectureExecutor` 就是协调层，只需加架构感知能力。

---

## 安全契约（贯穿所有模块）

- **no_raise**：所有观测层方法捕获异常仅打日志，绝不中断主请求路径。
- **保守拦截**：护栏判断异常时按"最严"处理（如意图护栏异常即视为需确认 +
  不可回滚），不静默放行。
- **零侵入**：数据落在 `auto_evolve/engine/data/`（可用 `YZT_ENGINE_DATA`
  环境变量覆盖），不触碰仓库其他代码。
- **分层进化权限**：L0 固定层永不进化，L1-L4 按权限表约束进化。
- **锚点回归**：`AnchorTestSuite` 作为永不进化的只读测试集，锚点退化 ε 是硬约束。
- **进化预算**：`EvolutionBudget` 控制编译次数 / token / 退化总量，防失控雪崩。

---

## 快速接入（后端 Agent 运行时）

```python
from auto_evolve.engine.orchestrator import get_engine

engine = get_engine()  # 全局单例

# 工具执行前：意图契约护栏（危险操作需确认）
contract = engine.on_tool_request("delete_file", {"path": "/x"})
if contract.require_confirm and not user_confirmed:
    abort()  # 等待用户显式确认

# 工具执行后：D1 反馈 + 失败自愈
engine.on_tool_result("delete_file", success=True)

# 用户对某轮打分：A1 反馈 + 高分技能提炼
engine.on_user_rating(5.0, session_id="s1", turn_id="t3",
                      intent_text="帮我总结这篇文档",
                      steps=["读取", "分段", "归纳"])

# 上下文压缩后：丢失防护 + B1 反馈
engine.on_compaction(session_id, before_text, after_text)

# 混合路由决策
tier = engine.route(prompt)  # -> Tier.RULE / LIGHT / HEAVY / LOCAL

# 飞轮健康度（供 console 仪表盘）
snapshot = engine.flywheel_snapshot()
```

### 认知升级三件套接入

```python
from auto_evolve.engine.cognitive_upgrade import (
    FunctionalEvaluator, SemanticCodeGenerator, SelfGoalSystem,
)

# 1. 功能评估器：验证被改函数行为正确性
evaluator = FunctionalEvaluator()
result = evaluator.evaluate(old_func, new_func)
# result.verdict -> ACCEPT / REJECT / UNKNOWN

# 2. 语义代码生成器：在形式化规格约束下生成代码
generator = SemanticCodeGenerator(llm_adapter=...)
code = generator.generate(spec)  # spec = FunctionSpec(...)

# 3. 自目标系统：自主生成进化目标
goal_system = SelfGoalSystem()
goals = goal_system.generate_goals(capability_map, feedback_signals)
```

### APEX 资产管线接入

```python
from auto_evolve.engine.apex_layer import (
    EvolutionPermissionTable, ProgramLibrary, GapDetector,
    EvolutionBudget, LineageArchive,
)

# 1. 检查进化权限
perm_table = EvolutionPermissionTable()
allowed = perm_table.check("L2", "add")  # -> True/False

# 2. 程序资产管理
library = ProgramLibrary(data_dir="...")
program = library.retrieve(task_description="...")

# 3. 缺口检测
detector = GapDetector(library=library)
gap = detector.detect(task_input="...", execution_result=...)
# gap.type -> NEW_CAPABILITY / PROGRAM_DEGRADED / COMPOSITE_MISSING

# 4. 进化预算检查
budget = EvolutionBudget(weekly_compile_limit=50)
ok = budget.can_spend(compiles=1, tokens=5000)

# 5. 谱系查询
lineage = LineageArchive(data_dir="...")
tree = lineage.get_lineage_tree(program_id="...")
```

### 架构搜索循环接入

```python
from auto_evolve.engine.architecture_search import ArchitectureSearchLoop

search_loop = ArchitectureSearchLoop(
    archive=arch_archive,
    mutator=mutator,
    evaluator=evaluator,
    verifier=verifier,
    meta_learning=meta_learning,
)
candidate = search_loop.run_search_cycle()
# candidate.fitness_score > parent.fitness_score -> 可采纳
```

---

## 前端（console）对接建议

1. **A1 评分 UI**：在每条助手消息上加「👍/👎/星级」，调用
   `engine.on_user_rating`。当前 `console/src` 不在本仓库（见下方"已知约束"），
   接入点预留于聊天消息组件。
2. **仪表盘**：`engine.flywheel_snapshot()` 返回一个 JSON，可直接渲染为
   「数据飞轮健康度」面板（负样本率、开放自愈候选、已提炼技能数等）。
3. **危险操作确认弹窗**：`engine.on_tool_request().require_confirm == True`
   时弹出二次确认。
4. **APEX 资产面板**：展示程序库中的 `.paw` 资产、谱系树可视化、
   进化预算消耗进度条。
5. **架构搜索监控**：展示 L3 架构候选的适应度变化曲线、变异类型分布。

---

## 已知约束与边界

- 本仓库（YANZHITI07）当前不含 `console/src` 前端源码与核心后端 `.py`
  （被独立仓库编译发布）。引擎作为 `auto_evolve` 下的自包含实现层，可独立
   import、单测、被后端运行时挂载，待源码恢复后零成本接入。
- 引擎产出的是"候选"（修复候选 / 技能候选 / 失守报告），**不直接执行器官热替换
  或回滚**，而是由 `auto_evolve` 既有的热替换机制消费 `adopt()` 标记后的候选，
  保证演化过程受控、可回退。
- L3 架构搜索循环为可选上层封装，不影响现有 RSI 循环的独立运行。
- APEX 程序资产（`.paw`）是序列化 JSON，不包含可执行二进制。

---

## 数据文件（运行时生成，已加入 .gitignore 建议）

```
auto_evolve/engine/data/
├── feedback.jsonl          # 全量反馈（D1/A1/B1）
├── negatives.jsonl         # 负样本（供自愈/提炼消费）
├── errors.jsonl            # 失败账本
├── hotfix_candidates.jsonl # 自愈修复候选
├── success_traces.jsonl    # 成功轨迹
├── skills.jsonl            # 提炼出的技能
├── compaction_reports.jsonl# 压缩可靠性报告
├── intent_contracts.jsonl  # 意图契约评估
├── router_log.jsonl        # 路由决策日志
├── engine_events.jsonl     # 总线事件
├── programs/               # APEX 程序资产库（.paw 文件）
├── lineage.jsonl           # APEX 谱系树
├── anchor_tests/           # 锚点回归测试集（只读）
└── architecture/           # L3 架构候选数据库
```

---

## 测试覆盖

引擎测试位于 `auto_evolve/engine/tests/`，覆盖所有核心模块：

| 测试文件 | 覆盖模块 | 测试数 |
|---------|---------|--------|
| `test_apex_layer.py` | APEX 资产管线（5 组件） | 35 |
| `test_architecture_executor.py` | 架构执行器 | 15 |
| `test_three_layer_recursion.py` | 三层递归闭环 | 12 |
| `test_feedback.py` | 反馈闭环 | 8 |
| `test_self_heal.py` | 失败自愈 | 8 |
| `test_compaction_guard.py` | 压缩防护 | 6 |
| `test_hybrid_router.py` | 混合路由 | 7 |
| `test_invariants.py` | 不变量守卫 | 5 |
| `test_model_pool.py` | 模型池 | 6 |
| `test_safety_classifier.py` | 安全分类 | 8 |
| `test_saturation.py` | 饱和检测 | 5 |
| `test_store.py` | 存储层 | 7 |
| `test_task_generator.py` | 任务生成 | 6 |
| `test_rsi.py` | RSI 循环 | 10 |
| `test_rsi_events.py` | RSI 事件 | 6 |
| `test_self_knowledge.py` | 元认知 | 5 |
| `test_cost_tracker.py` | 成本追踪 | 5 |
| `test_json_parser.py` | JSON 解析 | 8 |
| `test_config.py` | 配置 | 5 |
| `test_retry_policy.py` | 重试策略 | 6 |
| `test_weakness_cooldown.py` | 弱点冷却 | 5 |

运行测试：

```bash
cd auto_evolve/engine
python -m pytest tests/ -v
```
