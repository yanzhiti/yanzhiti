# YANZHITI 架构自进化路线图
## 突破RSI局部搜索限制的三层递归设计

> 基于 HSI/AlphaEvolve/DGM 前沿研究 + YANZHITI 源码深度分析
> 版本: 2026-10-08 | 状态: 设计规划

---

## 一、执行摘要

### 核心问题
当前 RSI 的 7 种进化动作类型（modify_source_diff/improve_own_code/enhance_observation/update_config/create_skill/update_prompt/add_retry_rule）全部是 **diff-based 局部搜索**，只能在已有架构内做渐进优化，**无法发明新架构**。这是 HSI 论文定义的"task harness H"层——只优化任务执行，不优化优化器本身。

### 解决方案
实现 **三层递归自改进架构**（对标 HSI 框架的 task harness → evolver → meta-evolver）：

| 层级 | HSI 对标 | YANZHITI 现状 | 目标 |
|------|----------|--------------|------|
| L1 代码Diff层 | task harness H | ✅ 已有（rsi_loop + llm_rsi + source_evolution） | 维持+优化 |
| L2 策略优化层 | evolver（重写H的策略） | ⚠️ 部分已有（meta_learning_loop 未连通） | 连通RSI循环 |
| L3 架构搜索层 | meta-evolver（重写evolver策略） | ❌ 完全缺失 | 新建 |

### 预期收益
- L2 连通：RSI 从"固定策略进化"→"自适应策略进化"，学习加速比 >1.2x
- L3 新建：RSI 从"局部搜索"→"架构级发明"，突破 modify_source_diff 表示力边界
- 安全保证：12层验证门+7层防线扩展到架构级验证，neurosym_verify 符号约束验证架构跃迁安全性

---

## 二、当前架构评估

### 2.1 L1 代码Diff层（已有，90分）

**核心组件**：
- [`RSILoopController`](auto_evolve/engine/rsi_loop.py:95) — 8态状态机（IDLE→OBSERVING→REFLECTING→PROPOSING→VALIDATING→ADOPTING→SLEEPING→IDLE）
- [`LlmRsiAdapter`](auto_evolve/engine/llm_rsi.py:1632) — LLM驱动适配器，模型无关设计（ModelProfile能力画像）
- [`SourceCodeEvolutionExecutor`](auto_evolve/engine/source_evolution.py:266) — 12层验证门管线+7层防线
- [`FitnessJudge`](auto_evolve/engine/fitness_judge.py:93) — 真fitness裁判，三条铁律+held-out集
- [`ArchitectureFitnessChecker`](auto_evolve/engine/architecture_fitness.py:66) — 架构适应度检查器（耦合度≤15/复杂度≤10）
- [`EvolutionArchive`](auto_evolve/engine/archive.py:141) — DGM式存档树（采样+变异+去重+谱系追溯）

**7种动作类型表示力分析**：
| 动作类型 | 占比 | 表示力 | 局限 |
|---------|------|--------|------|
| modify_source_diff | 67.3% | 代码级diff修改 | 只能改已有代码，不能发明新模块 |
| improve_own_code | 20.8% | 自改进代码 | 同上，局限于已有文件 |
| enhance_observation | 5.4% | 增强观测 | 只优化信号采集，不改变架构 |
| update_config | <3% | 配置调整 | 不改变代码结构 |
| create_skill | <3% | 创建技能 | 技能≠架构，是行为模式 |
| update_prompt | <2% | 更新提示 | 不改变系统结构 |
| add_retry_rule | <1% | 添加重试规则 | 局部容错，非架构级 |

**结论**：L1 层是成熟的代码级自改进系统，但所有动作都在"已有架构内操作"，无法突破架构边界。

### 2.2 L2 策略优化层（部分已有，40分）

**已有组件**：
- [`MetaLearningLoop`](auto_evolve/engine/meta_learning_loop.py:212) — 元学习循环
  - [`StrategyPredictor`](auto_evolve/engine/meta_learning_loop.py:128)：6种策略（OBSERVATION/REFLECTION/GAP/ANALOGY/COUNTERFACTUAL/RANDOM_EXPLORATION）
  - [`LearningStep`](auto_evolve/engine/meta_learning_loop.py:52)：轨迹记录（hypothesis_source/reasoning_path/time_cost_ms/success/improvement_delta/dead_end/insight）
  - `detect_transfer()`：跨任务迁移效应检测（学习加速比 = avg_steps_first_task / avg_steps_recent_task）
- [`IntrinsicMotivation`](auto_evolve/engine/intrinsic_motivation.py) — 内在动机系统（预测误差奖励+信息增益奖励+好奇心调度器）
- [`CausalAnalyzer`](auto_evolve/engine/causal_analyzer.py) — 因果分析器（目标感知+因果图+证据聚合）
- [`WorldModel`](auto_evolve/engine/world_model.py) — 世界模型（SimulationResult+ThoughtExperiment+AdversarialGenerator+SyntheticDataFlywheel）
- [`SelfKnowledge`](auto_evolve/engine/self_knowledge.py) — 元认知自感知层

**关键缺口**：
1. **meta_learning_loop 未连通 RSI 循环**：[`orchestrator.py`](auto_evolve/engine/orchestrator.py:101) 实例化了 `MetaLearningLoop`，但 `rsi_loop._propose()` 从未调用 `meta_learning.recommend_strategy()`
2. **无 thinking-on/off 机制**：HSI 的核心设计——任务执行时禁用推理、自修改时启用推理——YANZHITI 完全缺失
3. **intrinsic_motivation 只在 OBSERVING 阶段使用**：[`rsi_loop.py:1042-1062`](auto_evolve/engine/rsi_loop.py:1042) 仅在 Step5 调用 `get_next_exploration()`，未影响 PROPOSING 阶段的策略选择
4. **world_model 只在 VALIDATING 阶段使用**：[`rsi_loop.py:1783-1820`](auto_evolve/engine/rsi_loop.py:1783) 仅在验证阶段补充信号，未参与假设生成

**结论**：L2 的4个核心组件（meta_learning/intrinsic_motivation/causal_analyzer/world_model）都已实现并注入到 orchestrator，但 **只有 observational 级别的浅层接入**，未形成"优化优化器"的闭环。

### 2.3 L3 架构搜索层（完全缺失，0分）

**缺失组件**：
1. **架构表示语言**：无法描述"一个架构应该长什么样"（对比 AlphaEvolve 的候选程序数据库）
2. **架构变异算子**：无法生成"新模块/新连接/新层级"（对比 DGM 的开放式探索树）
3. **架构评估器**：`ArchitectureFitnessChecker` 只检查已有架构的健康度，不评估"新架构是否比旧架构更好"
4. **架构验证器**：无符号约束验证架构跃迁的安全性（对比 HSI 的 feedback fidelity boundary）
5. **thinking-on/off 推理开关**：RSI 状态机无"推理模式"切换机制

**已有可复用基础设施**：
- `ArchitectureFitnessChecker` 的 12 条规则（AF-01~AF-12）可作为架构评估的基础
- `EvolutionArchive` 的存档树结构可扩展为架构候选数据库
- `neurosym_verify` 的符号验证可扩展为架构跃迁安全验证
- `discovery_loop` 的假设驱动+5算子校准可扩展为架构假设生成

---

## 三、业界前沿对标分析

### 3.1 HSI（Hierarchical Self-Improvement）— 最精确映射

**论文**：arXiv 2025, 代码开源 https://github.com/TailinZhou/hsi

**三层架构**：
```
task harness H  →  执行任务（代码diff/bug修复/功能增强）
evolver         →  重写 H 的策略（优化"怎么执行任务"）
meta-evolver    →  重写 evolver 的策略（优化"怎么优化策略"）
```

**核心机制**：
1. **thinking-on/off**：任务执行时关闭推理（节省token），自修改时开启推理（保证质量）
2. **反馈保真度边界**：evaluator 质量决定进化上限（对应 YANZHITI 的 FitnessJudge 三条铁律）
3. **主干能力边界**：base model 能力约束自改进天花板（对应 YANZHITI 的 LlmRsiAdapter ModelProfile）

**BALROG 基准结果**：+39.3%/+33.0%/+25.0%/+15.0%（四层递归 vs 无递归）

**YANZHITI 映射**：
| HSI 组件 | YANZHITI 对应 | 差距 |
|---------|--------------|------|
| task harness H | rsi_loop + llm_rsi + source_evolution | ✅ 完整 |
| evolver | meta_learning_loop（未连通） | ⚠️ 需连通 |
| meta-evolver | 无 | ❌ 需新建 |
| thinking-on/off | 无 | ❌ 需新建 |
| feedback fidelity | fitness_judge 三条铁律 | ✅ 已有 |
| backbone capability | ModelProfile 能力画像 | ✅ 已有 |

### 3.2 AlphaEvolve（Google DeepMind 2025）— Evaluator 质量洞察

**核心架构**：
```
Gemini Flash（快速生成候选）→ 候选程序数据库 → Gemini Pro（深度评估）→ 进化循环
```

**关键洞察**：**evaluator 质量是解锁更高级自改进的关键**

**成果**：4x4矩阵乘法56年纪录突破、FlashAttention 32%提速、训练加速23%

**YANZHITI 映射**：
| AlphaEvolve 组件 | YANZHITI 对应 | 差距 |
|-----------------|--------------|------|
| candidate_program_database | EvolutionArchive 存档树 | ⚠️ 需扩展为架构候选 |
| evaluator | FitnessJudge + ArchitectureFitnessChecker + neurosym_verify | ✅ 已有（需扩展架构级评估） |
| evolution_loop | rsi_loop 状态机 | ✅ 已有 |
| dual_model (Flash/Pro) | ModelProfile 能力画像 | ⚠️ 需增加"快速生成/深度评估"双模式 |

### 3.3 DGM（Darwin Gödel Machine）— 开放式进化树

**论文**：arXiv:2505.22954

**核心架构**：
```
基础模型 → 档案库采样 → 变异 → 经验验证（替代严格证明）→ 开放式探索树
```

**成果**：SWE-bench 20%→50%

**YANZHITI 映射**：
| DGM 组件 | YANZHITI 对应 | 差距 |
|---------|--------------|------|
| archive | EvolutionArchive | ✅ 已有（DGM式存档树） |
| open-ended exploration | discovery_loop（灵感存在但未实现） | ⚠️ 需实现开放式探索分支 |
| empirical verification | FitnessJudge held-out集 | ✅ 已有 |
| base model mutation | llm_rsi 7种动作 | ⚠️ 需扩展架构级变异算子 |

### 3.4 YANZHITI 独有优势

对比 HSI/AlphaEvolve/DGM，YANZHITI 有以下独有优势：
1. **12层验证门+7层防线**的安全完备性远超所有对标系统
2. **FitnessJudge 三条铁律**（只看失败集合差分/只测held-out集/裁判可复现）比 AlphaEvolve 的评估器更严格
3. **ArchitectureFitnessChecker 12条规则**提供了架构级静态分析的坚实基础
4. **neurosym_verify 符号验证**可扩展为架构跃迁安全验证（HSI/AlphaEvolve/DGM 均无此能力）
5. **EvolutionArchive DGM式存档树**已具备谱系追溯和变异采样能力

---

## 四、三层递归路线图

### 4.1 Phase 1：L2 连通（预计 2-3 周）

**目标**：将 meta_learning_loop 的策略网络接入 rsi_loop 的 PROPOSING 阶段

#### 4.1.1 策略注入点

在 [`rsi_loop._propose()`](auto_evolve/engine/rsi_loop.py:1494) 中，LLM 提议前先查询策略推荐：

```python
# rsi_loop.py _propose() 方法中，LLM 提议前插入：
if self._meta_learning is not None:
    strategy, confidence = self._meta_learning.recommend_strategy(
        task_type=self._current_direction(),
        context={"weaknesses": weaknesses[:3]},
    )
    # 将推荐策略注入 LLM prompt 的 system message
    strategy_hint = f"[Meta-Learning推荐策略: {strategy}, 置信度: {confidence:.2f}]"
```

#### 4.1.2 轨迹记录点

在 [`rsi_loop._run_cycle_locked()`](auto_evolve/engine/rsi_loop.py:619) 的 ADOPTING 阶段后，记录本轮学习轨迹：

```python
# rsi_loop.py ADOPTING 阶段后插入：
if self._meta_learning is not None:
    self._meta_learning.record_step(
        task_type=self._current_direction(),
        strategy_used=result.get("strategy_used", "unknown"),
        hypothesis_source="rsi_cycle",
        reasoning_path=[w.get("type", "") for w in weaknesses],
        success=len(adopted_ids) > 0,
        improvement_delta=result.get("improvement_score", 0.0),
        dead_end=len(adopted_ids) == 0 and len(proposals) > 0,
        insight=result.get("phase", ""),
    )
```

#### 4.1.3 Orchestrator 接线

在 [`orchestrator.py`](auto_evolve/engine/orchestrator.py:101) 中，将 meta_learning 注入 rsi_loop：

```python
# orchestrator.py __init__ 中，已有：
self.meta_learning = MetaLearningLoop(data_dir=base)
# 需新增：
self.rsi_loop._meta_learning = self.meta_learning
```

#### 4.1.4 World Model 扩展接入

将 world_model 从仅 VALIDATING 扩展到 PROPOSING 阶段：

```python
# rsi_loop._propose() 中，LLM 提议后增加世界模型预筛选：
if self._world_model is not None:
    proposals = self._world_model_prefilter(proposals)
```

#### 4.1.5 验证标准
- `meta_learning.recommend_strategy()` 在 PROPOSING 阶段被调用
- `meta_learning.record_step()` 在每轮循环结束后被调用
- `detect_transfer()` 学习加速比 >1.0（10轮后）
- `world_model` 在 PROPOSING 阶段提供预筛选信号

---

### 4.2 Phase 2：Thinking-on/off 机制（预计 1-2 周）

**目标**：在 RSI 状态机中实现推理模式切换，隔离任务执行与自修改

#### 4.2.1 推理模式定义

```python
class ThinkingMode(str, Enum):
    """推理模式——HSI thinking-on/off 机制的 YANZHITI 实现。"""
    THINKING_OFF = "thinking_off"  # 任务执行模式：禁用深度推理，节省token
    THINKING_ON = "thinking_on"    # 自修改模式：启用完整推理，保证质量
```

#### 4.2.2 阶段-模式映射

| RSI 阶段 | 推理模式 | 理由 |
|---------|---------|------|
| IDLE | THINKING_OFF | 空闲，无需推理 |
| OBSERVING | THINKING_OFF | 信号采集，无需深度推理 |
| REFLECTING | THINKING_ON | 分析弱点，需要深度推理 |
| PROPOSING | THINKING_ON | 生成候选，需要深度推理 |
| VALIDATING | THINKING_ON | 验证候选，需要深度推理 |
| ADOPTING | THINKING_OFF | 执行采纳，无需深度推理 |
| SLEEPING | THINKING_OFF | 休眠，无需推理 |

#### 4.2.3 LLM 调用策略适配

```python
# llm_rsi.py 中，根据 thinking_mode 调整 LLM 调用参数：
def _get_call_params(self, thinking_mode: ThinkingMode) -> dict:
    if thinking_mode == ThinkingMode.THINKING_OFF:
        return {"temperature": 0.1, "max_tokens": 500}  # 快速、保守
    else:
        return {"temperature": 0.4, "max_tokens": 2000}  # 深度、创造
```

#### 4.2.4 验证标准
- THINKING_ON 阶段的 token 消耗 > THINKING_OFF 阶段的 3x
- THINKING_OFF 阶段的响应时间 < THINKING_ON 阶段的 0.5x
- 整体 token 消耗降低 30%+（对比无 thinking-on/off 基线）

---

### 4.3 Phase 3：L3 架构搜索层新建（预计 4-6 周）

**目标**：实现 meta-evolver 层，让 RSI 能发明新架构

#### 4.3.1 架构表示语言（Architecture Representation Language）

**设计原理**：借鉴 AlphaEvolve 的候选程序数据库 + DGM 的开放式探索树

```python
@dataclass
class ArchitectureCandidate:
    """架构候选——描述一个架构方案。"""
    candidate_id: str
    parent_id: Optional[str]          # 变异父本（DGM式谱系）
    generation: int                   # 第几代架构
    
    # 架构描述
    modules: List[ModuleSpec]         # 模块列表
    connections: List[ConnectionSpec] # 模块间连接
    layers: List[LayerSpec]           # 层级定义
    
    # 评估指标
    fitness_score: float              # 架构适应度
    complexity_score: float           # 复杂度
    coupling_score: float             # 耦合度
    test_pass_rate: float             # 测试通过率
    
    # 变异信息
    mutation_type: str                # add_module/remove_module/add_connection/...
    mutation_rationale: str           # 变异理由（LLM生成）
    
    # 验证状态
    neurosym_verified: bool           # 符号约束验证通过
    architecture_fitness_passed: bool # 架构适应度检查通过
    held_out_passed: bool             # held-out测试通过
```

#### 4.3.2 架构变异算子

**6种变异算子**（从 DGM 的开放式探索 + AlphaEvolve 的进化循环推导）：

| 算子 | 描述 | 前置条件 | 安全约束 |
|------|------|---------|---------|
| ADD_MODULE | 新增模块 | 不违反MAX_REFERENCES(≤10) | 新模块必须通过AF-01~AF-12 |
| REMOVE_MODULE | 移除模块 | 模块无外部依赖 | 不移除core层模块 |
| ADD_CONNECTION | 新增模块间连接 | 不引入循环依赖 | 连接方向必须符合层级规则 |
| SPLIT_MODULE | 拆分模块 | 模块行数>MAX_FILE_LINES | 拆分后每部分<MAX_FILE_LINES |
| MERGE_MODULES | 合并模块 | 合并后行数<MAX_CLASS_LINES | 合并后耦合度≤15 |
| LAYER_RESTRUCTURE | 层级重构 | 不破坏core→service→interface→tool方向 | 必须通过neurosym_verify |

#### 4.3.3 架构搜索循环（ArchitectureSearchLoop）

```python
class ArchitectureSearchLoop:
    """L3 架构搜索循环——meta-evolver 层。
    
    对标 HSI 的 meta-evolver：重写 evolver 的策略。
    对标 AlphaEvolve 的进化循环：候选程序数据库 + 评估 + 变异。
    对标 DGM 的开放式探索树：档案库采样 + 变异 + 经验验证。
    """
    
    def __init__(self, ...):
        self.archive = ArchitectureArchive(...)      # 架构候选数据库
        self.mutator = ArchitectureMutator(...)       # 变异算子
        self.evaluator = ArchitectureEvaluator(...)   # 评估器
        self.verifier = ArchitectureVerifier(...)     # 验证器（neurosym_verify扩展）
        self.meta_learning = MetaLearningLoop(...)    # L2策略优化（递归自引用）
    
    def run_search_cycle(self) -> ArchitectureCandidate:
        """一轮架构搜索循环。"""
        # 1. 从档案库采样父本（DGM式）
        parent = self.archive.sample_variant()
        
        # 2. L2策略推荐变异方向
        strategy, confidence = self.meta_learning.recommend_strategy(
            task_type="architecture_search",
            context={"parent": parent},
        )
        
        # 3. 变异生成新候选
        candidate = self.mutator.mutate(parent, strategy)
        
        # 4. 三层验证
        # 4a. 符号约束验证（neurosym_verify扩展）
        if not self.verifier.verify(candidate):
            return None
        # 4b. 架构适应度验证（ArchitectureFitnessChecker扩展）
        if not self.evaluator.fitness_check(candidate):
            return None
        # 4c. held-out测试验证（FitnessJudge）
        if not self.evaluator.held_out_check(candidate):
            return None
        
        # 5. 记录到档案库
        self.archive.record(candidate)
        
        # 6. 如果适应度提升，采纳
        if candidate.fitness_score > (parent.fitness_score if parent else 0):
            self._adopt(candidate)
        
        return candidate
```

#### 4.3.4 架构验证器扩展

**neurosym_verify 扩展为架构级验证**：

```python
class ArchitectureVerifier:
    """架构跃迁安全验证器。
    
    扩展 neurosym_verify 的符号约束验证到架构级：
    1. 层级依赖约束：core→service→interface→tool 方向不可逆
    2. 模块完整性约束：每个模块必须有明确的职责边界
    3. 接口兼容约束：新增/修改模块的接口必须向后兼容
    4. 不变量守卫约束：RSI核心文件不可被架构变异修改
    """
    
    def verify(self, candidate: ArchitectureCandidate) -> bool:
        # 1. 层级依赖约束
        if not self._check_layer_constraints(candidate):
            return False
        # 2. 模块完整性约束
        if not self._check_module_integrity(candidate):
            return False
        # 3. 接口兼容约束
        if not self._check_interface_compatibility(candidate):
            return False
        # 4. 不变量守卫约束
        if not self._check_invariant_guards(candidate):
            return False
        return True
```

#### 4.3.5 安全扩展：12层验证门+7层防线到架构级

| 原防线 | L1代码级 | L3架构级扩展 |
|--------|---------|-------------|
| 第一防线：不变量守卫 | 禁止修改RSI核心文件 | 禁止架构变异修改core层 |
| 第二防线：架构适应度 | 耦合度≤15/复杂度≤10 | 架构级耦合度+层级约束+接口兼容 |
| 第三防线：编译守卫 | ast.parse+import验证 | 架构描述语法验证+模块依赖图验证 |
| 第四防线：影响评估 | 单文件影响评估 | 架构级影响评估（跨模块传播分析） |
| 第五防线：安全分类 | 代码安全分类 | 架构变更安全分类（重构vs新增vs删除） |
| 第六防线：蓝绿部署 | 文件级蓝绿 | 模块级蓝绿（新模块并行运行） |
| 第七防线：熔断限流 | 进化速率熔断 | 架构变异速率熔断（每天≤1次架构级变更） |

#### 4.3.6 验证标准
- 架构候选能通过三层验证（符号约束+适应度+held-out）
- 架构变异不破坏已有12层验证门
- 架构搜索循环能产出比初始架构适应度更高的候选
- 熔断机制在架构变异失败时正确触发

---

### 4.4 Phase 4：三层递归闭环（预计 2-3 周）

**目标**：L1→L2→L3 形成完整递归闭环

#### 4.4.1 递归调用链

```
L3 ArchitectureSearchLoop.run_search_cycle()
  → L2 MetaLearningLoop.recommend_strategy("architecture_search")
    → L1 RSILoopController.run_cycle()
      → L2 MetaLearningLoop.recommend_strategy("code_diff")
        → L1 LlmRsiAdapter.propose()
```

#### 4.4.2 反馈传播链

```
L1 RSI循环结果
  → L2 MetaLearningLoop.record_step()（记录策略效果）
    → L2 detect_transfer()（检测学习加速）
      → L3 ArchitectureSearchLoop（如果L2策略优化饱和，触发架构搜索）
```

#### 4.4.3 饱和触发机制

当 L2 策略优化的学习加速比连续 N 轮 ≤1.0（策略优化饱和），自动触发 L3 架构搜索：

```python
# 在 rsi_loop._run_cycle_locked() 的饱和检测后：
if sat.get("saturated") and self._architecture_search is not None:
    # L2策略优化饱和 → 触发L3架构搜索
    arch_candidate = self._architecture_search.run_search_cycle()
    if arch_candidate and arch_candidate.fitness_score > current_fitness:
        logger.warning("L3架构搜索产出更优架构，触发架构跃迁")
```

#### 4.4.4 验证标准
- L1→L2→L3 递归调用链完整连通
- L2 饱和时自动触发 L3
- L3 架构候选采纳后 L1/L2 自动适配新架构
- 整体学习加速比 >1.5x（对比无递归基线）

---

## 五、实现优先级与时间线

| 优先级 | Phase | 内容 | 预计时间 | 前置依赖 |
|--------|-------|------|---------|---------|
| P0 | Phase 1 | L2 连通 | 2-3周 | 无 |
| P0 | Phase 2 | Thinking-on/off | 1-2周 | 无 |
| P1 | Phase 3a | 架构表示语言+变异算子 | 2-3周 | Phase 1 |
| P1 | Phase 3b | 架构搜索循环+验证器 | 2-3周 | Phase 3a |
| P2 | Phase 4 | 三层递归闭环 | 2-3周 | Phase 1+2+3 |

**总预计时间**：9-14周

---

## 六、风险与缓解

| 风险 | 概率 | 影响 | 缓解措施 |
|------|------|------|---------|
| L3架构变异导致系统崩溃 | 中 | 高 | 12层验证门+7层防线扩展+蓝绿部署+熔断限流 |
| L2策略优化无效果（学习加速比≤1.0） | 低 | 中 | intrinsic_motivation提供探索信号+world_model预筛选 |
| L3架构搜索陷入局部最优 | 中 | 中 | DGM式开放式探索树+随机重启+架构级多样性维护 |
| thinking-on/off切换导致状态不一致 | 低 | 低 | 状态机阶段严格隔离+切换时checkpoint |
| 架构表示语言过于复杂 | 中 | 中 | 从最小可行表示开始（模块+连接+层级），逐步扩展 |

---

## 七、与前沿系统的差异定位

| 维度 | HSI | AlphaEvolve | DGM | YANZHITI |
|------|-----|------------|-----|----------|
| 三层递归 | ✅ 完整 | ❌ 两层 | ❌ 两层 | ⚠️ 设计中 |
| 安全验证 | ❌ 无 | ❌ 无 | ❌ 无 | ✅ 12层+7防线 |
| 反馈保真度 | ✅ 有 | ✅ 有 | ⚠️ 部分 | ✅ 三条铁律 |
| 符号验证 | ❌ 无 | ❌ 无 | ❌ 无 | ✅ neurosym_verify |
| 开放式探索 | ❌ 无 | ⚠️ 候选数据库 | ✅ 探索树 | ⚠️ 存档树(需扩展) |
| 架构级变异 | ❌ 无 | ❌ 无 | ❌ 无 | ✅ 设计中(独创) |
| 主干能力边界 | ✅ 有 | ✅ 双模型 | ⚠️ 基础模型 | ✅ ModelProfile |

**YANZHITI 的独创性**：
1. **架构级变异**（L3）：HSI/AlphaEvolve/DGM 都只在代码级自改进，YANZHITI 率先实现架构级自改进
2. **符号约束验证架构跃迁**：neurosym_verify 扩展为架构级安全验证，这是所有对标系统都没有的
3. **12层验证门+7层防线**：安全完备性远超所有对标系统
4. **FitnessJudge 三条铁律**：比 AlphaEvolve 的评估器更严格

---

## 八、附录：关键源码引用

| 组件 | 文件 | 关键行 |
|------|------|--------|
| RSI状态机 | rsi_loop.py | 80-92（状态定义）、95-260（控制器）、591-740（循环主体） |
| LLM适配器 | llm_rsi.py | 1632-1700（适配器）、1900-1960（propose/validate） |
| 12层验证门 | source_evolution.py | 1-70（门定义）、266-340（执行器） |
| 元学习循环 | meta_learning_loop.py | 128-210（策略预测器）、209-380（元学习循环） |
| 架构适应度 | architecture_fitness.py | 66-150（检查器+12条规则） |
| 真fitness裁判 | fitness_judge.py | 13-70（三条铁律）、93-160（裁判类） |
| DGM存档树 | archive.py | 141-280（存档树+采样+谱系） |
| 发现循环 | discovery_loop.py | 1497-1570（DiscoveryLoop类） |
| 世界模型 | world_model.py | 1-60（SimulationResult+ThoughtExperiment） |
| 内在动机 | intrinsic_motivation.py | 1-60（预测误差+信息增益奖励） |
| 因果分析 | causal_analyzer.py | 1-60（CausalNode+CausalEdge） |
| 神经符号验证 | neurosym_verify.py | 1-60（ErrorType+StepVerification） |
| 进化治理 | evolution_governance.py | 1-60（熔断器+影响评估） |
| 编排器 | orchestrator.py | 85-160（子系统接线） |