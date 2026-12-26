# -*- coding: utf-8 -*-
"""YanZhiTi Experience Self-Learning System —— 本系统的「演进力（Evolution Power）」底座.

战略定位（对齐华为《智能世界2035》命题6）：
    智能体的核心能力 = (协同力 × 执行力 × 记忆力 × 连接力) ^ 演进力
    本包即「演进力」的工程实现——它不是又一个功能，而是作用于记忆/执行之上的乘数。

本包把「数据 → 知识 → 记忆」的蒸馏链做成闭环，并保证记忆**溯源可信**：
  · 数据：每次任务结果（成功/失败）由 ExperienceCollector 落盘为 ExperienceRecord
  · 知识：PlaybookDistiller / PseudoProgramCompiler 把成功轨迹编译成可复用伪程序(PAW)
  · 记忆：PseudoProgramStore 持久化伪程序，下一轮由 ExperienceRetriever 注入 system prompt

三层闭环 + 三道安全闸（对应华为命题3「因果准确、溯源可信的记忆」）：
  ── 差距① 演进力闭环   practice.py   —— 失败后主动「反思→修订→验证→快照」(maybe_practice，接 react_agent 失败分支)；环境恢复后「重新学习→恢复能力」(maybe_relearn，接 react_agent 成功分支)，而非只回避
  ── 差距② 溯源可信记忆 versioning.py —— 每次变更写带哈希指纹的版本快照，可审计/可回滚
  ── 差距③ 因果准确验证 verifier.py   —— 注入前独立确定性校验，不通过则不注入该成功路径

借鉴 microsoft/agent-lightning（权重级 RL 框架）的**四条可迁移原则**（取其思想，不引其重量：
不引入 GPU/训练栈/多智能体开销）：
  ── 借鉴① 多采样相对比较 practice.py     —— 失败后采样 N 个候选修复策略，用同一 verifier
                                            打分做「组内相对选优」(对齐 GRPO rollout.n)；能力保留优先
  ── 借鉴② 训练就绪精确捕获 schema.py      —— ExperienceRecord 记 model_version/prompt_exact/
    + collector.py                          response_exact(+ 预留 token_ids/logprobs)，避免再分词漂移
  ── 借鉴③ 两级经验粒度   schema.py        —— transition(每工具步一行/细粒度证据) ↔ trajectory
    + store.transitions()                   (整任务一行/可复用)；transition 由派生得到，无需重复落盘
  ── 借鉴④ 防刷分+在线离线解耦              —— reward_source 由真实工具轨迹佐证(corroborate_outcome)；
    schema.py + distiller.py                distiller 拒绝被轨迹反驳的「成功」；maintenance.
    + maintenance.py + versioning.py        run_offline_maintenance 把记忆巩固/版本 GC 移出请求路径

原有四层架构：
  1. ExperienceStore    – JSONL persistence (analogous to capability_cache)
  2. ExperienceCollector – hooks into react_agent after each task
  3. ExperienceRetriever – feeds past successes into system prompts
  4. PlaybookDistiller   – produces reusable playbooks from successful runs

PAW prompt-level extension:
  5. PseudoProgramCompiler – compiles large-model runs into structured
     JSON pseudo-programs (PAW "LoRA Compiler" equivalent at prompt level)
  6. PseudoProgramStore    – persists and retrieves compiled programs
  7. format_program_as_hint – formats program as injectable system hint

All layers are optional via ``YANZHITI_EXP_ENABLED`` (default True).
PAW pseudo-program layer is controlled by
``YANZHITI_PSEUDO_PROGRAM_ENABLED`` (default True).
"""

from .schema import (
    ExperienceRecord,
    TaskOutcome,
    Granularity,
    RewardSource,
    corroborate_outcome,
    is_externally_corroborated,
)
from .store import ExperienceStore, get_experience_store
from .collector import ExperienceCollector
from .retriever import ExperienceRetriever
from .distiller import PlaybookDistiller
from .maintenance import (
    run_decay_cycle,
    run_consolidation_cycle,
    run_offline_maintenance,
    run_version_gc,
)
from .reward import verify_step, aggregate_reward, enabled as process_reward_enabled
from .schema_miner import mine_schemas, enabled as schema_miner_enabled
from .task_router import get_router, enabled as task_router_enabled

# Gap②: 记忆版本化 + 回滚
from .versioning import ProgramVersionStore, VersionEntry

# Gap③: 注入前独立轻量验证
from .verifier import ProgramVerifier, VerificationReport

# Gap①: 失败触发主动练习闭环
from .practice import PracticeLoop, PracticeResult

# Gap① 配套：真实工具健康探针（替代静态注册表代理，防 relearn 抖动）
from .tool_health import ToolHealthTracker

# 自进化架构：FailureModeLearner 四层闭环
# P0: 失败模式识别
from .failure_mode import (
    FailureMode,
    FailureModeRecognizer,
    FailurePatternDef,
    get_failure_mode_recognizer,
    enabled as failure_mode_enabled,
)
# P1-P3: 修正规则挖掘/注入/验证
from .correction import (
    CorrectionRule,
    CorrectionRuleMiner,
    CorrectionInjector,
    CorrectionVerifier,
    CorrectionRuleStore,
    Correction,
    RuleStatus,
    RuleType,
    get_correction_rule_store,
    get_correction_rule_miner,
    get_correction_injector,
    get_correction_verifier,
    enabled as correction_enabled,
)
from .thrash import (
    ThrashMonitor,
    churn_from_series,
    DEFAULT_WINDOW as THRASH_DEFAULT_WINDOW,
    DEFAULT_CHURN_WARN as THRASH_DEFAULT_CHURN_WARN,
    DEFAULT_PEAK_WARN as THRASH_DEFAULT_PEAK_WARN,
)

# PAW prompt-level: pseudo-program compilation
from .pseudo_program import (
    PseudoProgram,
    ProgramInstruction,
    PseudoProgramCompiler,
    PseudoProgramStore,
    PseudoProgramRepairer,
    RepairResult,
    get_pseudo_program_store,
    format_program_as_hint,
    canonical_tool_name,
    capability_match,
    filter_instructions_to_registered,
    REASON_ONLY_TOOL,
    live_registered_tools,
)

# P2-1: semantic search
from .semantic_search import SemanticSearcher, get_semantic_searcher

# P2-2: injection decider
from .injection_decider import (
    InjectionDecider,
    InjectDecision,
    InjectAction,
    get_injection_decider,
)

# P3-2: causal analyzer
from .causal_analyzer import (
    ProgramCausalAnalyzer,
    CausalAnalysisResult,
    FailureRootCause,
    get_causal_analyzer,
)

# P3-3: meta pattern miner
from .meta_pattern import (
    MetaPattern,
    MetaPatternMiner,
    get_meta_pattern_miner,
)

# P5-1: preference pair collector
from .preference_pair import (
    PreferencePair,
    PreferencePairCollector,
    get_preference_pair_collector,
)

# P5-2: task transfer miner
from .task_transfer import (
    TaskTransferMiner,
    get_task_transfer_miner,
)

# P5-3: prompt optimizer
from .prompt_optimizer import (
    PromptOptimizer,
    get_prompt_optimizer,
)

__all__ = [
    "ExperienceRecord",
    "TaskOutcome",
    "Granularity",
    "RewardSource",
    "corroborate_outcome",
    "is_externally_corroborated",
    "ExperienceStore",
    "get_experience_store",
    "ExperienceCollector",
    "ExperienceRetriever",
    "PlaybookDistiller",
    "run_decay_cycle",
    "run_consolidation_cycle",
    "run_offline_maintenance",
    "run_version_gc",
    "verify_step",
    "aggregate_reward",
    "mine_schemas",
    "get_router",
    # PAW prompt-level
    "PseudoProgram",
    "ProgramInstruction",
    "PseudoProgramCompiler",
    "PseudoProgramStore",
    "PseudoProgramRepairer",
    "RepairResult",
    "get_pseudo_program_store",
    "format_program_as_hint",
    "canonical_tool_name",
    "live_registered_tools",
    "capability_match",
    "filter_instructions_to_registered",
    "REASON_ONLY_TOOL",
    # P2-1
    "SemanticSearcher",
    "get_semantic_searcher",
    # P2-2
    "InjectionDecider",
    "InjectDecision",
    "InjectAction",
    "get_injection_decider",
    # P3-2
    "ProgramCausalAnalyzer",
    "CausalAnalysisResult",
    "FailureRootCause",
    "get_causal_analyzer",
    # P3-3
    "MetaPattern",
    "MetaPatternMiner",
    "get_meta_pattern_miner",
    # P5-1
    "PreferencePair",
    "PreferencePairCollector",
    "get_preference_pair_collector",
    # P5-2
    "TaskTransferMiner",
    "get_task_transfer_miner",
    # P5-3
    "PromptOptimizer",
    "get_prompt_optimizer",
    # Gap②
    "ProgramVersionStore",
    "VersionEntry",
    # Gap③
    "ProgramVerifier",
    "VerificationReport",
    # Gap①
    "PracticeLoop",
    "PracticeResult",
    "ToolHealthTracker",
    # ① 抖动告警（重新基线化）
    "ThrashMonitor",
    "churn_from_series",
    "THRASH_DEFAULT_WINDOW",
    "THRASH_DEFAULT_CHURN_WARN",
    "THRASH_DEFAULT_PEAK_WARN",
    # 自进化架构：FailureModeLearner
    "FailureMode",
    "FailureModeRecognizer",
    "FailurePatternDef",
    "get_failure_mode_recognizer",
    "failure_mode_enabled",
    "CorrectionRule",
    "CorrectionRuleMiner",
    "CorrectionInjector",
    "CorrectionVerifier",
    "CorrectionRuleStore",
    "Correction",
    "RuleStatus",
    "RuleType",
    "get_correction_rule_store",
    "get_correction_rule_miner",
    "get_correction_injector",
    "get_correction_verifier",
    "correction_enabled",
]

