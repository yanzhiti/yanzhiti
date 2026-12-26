# -*- coding: utf-8 -*-
"""Evolution: AEGIS self-evolving closed-loop driver (借鉴 XINGZIERAI51 aegis).

含 Kappa 经验包与伪进化检测（移植自 xingzierai-evoplatform 的 EvoAgent 进化内核），
以及本次补充移植的 EvoAgent 标准进化内核（engine / governor / patch_lineage /
rollback_cascade / safety_guard / decision_engine / evolver / manager /
introspector / evolution_pipeline / config_evolution / code_generator /
code_validator / schema / _utils），
用于把运行经验提炼为结构化可复用诀窍，并经 AEGIS 门禁落盘。

注：源仓库 signal_detector 导出 EvolutionSignal/SignalType（标准进化信号），
与本项目已有的伪进化检测 signal_detector（PseudoEvolution*）职责不同、符号不冲突，
故标准进化信号单独以 signal_detector_evo 模块保留，避免覆盖既有成果。
"""
from .aegis import AegisLoop, EvolveOutcome, EvolveProposal
from .kappa import (
    ExperienceCategory,
    ExperienceStatus,
    ExperiencePack,
    ReflectionResult,
    KappaEngine,
    KappaDistiller,
)
from .signal_detector import (
    PseudoEvolutionType,
    PseudoEvolutionSignal,
    CompositeSignal,
    SignalDetector,
)
from .self_distillation import (
    PrincipleStatus,
    PrincipleCategory,
    StrategicPrinciple,
    TrajectorySnippet,
    DistillationResult,
    TrajectoryAnalyzer,
    PrincipleRetriever,
    SelfDistillationLoop,
)
# ---- 本次补充移植的 EvoAgent 标准进化内核 ----
from .engine import CodeEvolutionEngine, PatchResult, EngineStatus
from .governor import EvolutionGovernor, PatchStrategy, ModuleTier, create_governor
from .patch_lineage import PatchLineageTracker, PatchRecord
from .rollback_cascade import RollbackCascade
from .safety_guard import ModificationGuard, GuardLevel
from .signal_detector_evo import EvolutionSignal, SignalType
from .introspector import EvolutionIntrospector
from .decision_engine import (
    EvolutionDecisionEngine,
    EvolutionStrategy,
    RiskLevel,
    EvolutionDecision,
)
from .evolver import SkillSelfEvolution, SkillEvolver
from .manager import SkillEvolutionManager
from .config_evolution import ConfigEvolutionEngine
from .code_generator import EvolutionCodeGenerator
from .code_validator import CodeValidationSandbox
from .schema import EvolutionRecord, EvolutionEntry
from ._utils import atomic_write
from .auto_evolver import (
    AutoEvolver,
    Questioner,
    EvolutionArchive,
    AegisBridge,
    AutoEvolutionDaemon,
    start_auto_evolution,
    stop_auto_evolution,
)
from .tech_radar_loop import (
    TechRadarLoop,
    RadarPhase,
    RadarPaper,
    RadarResult,
    TechRadarInsight,
    observe,
    score,
    integrate,
    reflect,
)

__all__ = [
    "AegisLoop",
    "EvolveProposal",
    "EvolveOutcome",
    "ExperienceCategory",
    "ExperienceStatus",
    "ExperiencePack",
    "ReflectionResult",
    "KappaEngine",
    "KappaDistiller",
    "PseudoEvolutionType",
    "PseudoEvolutionSignal",
    "CompositeSignal",
    "SignalDetector",
    "PrincipleStatus",
    "PrincipleCategory",
    "StrategicPrinciple",
    "TrajectorySnippet",
    "DistillationResult",
    "TrajectoryAnalyzer",
    "PrincipleRetriever",
    "SelfDistillationLoop",
    "CodeEvolutionEngine",
    "PatchResult",
    "EngineStatus",
    "EvolutionGovernor",
    "PatchStrategy",
    "ModuleTier",
    "create_governor",
    "PatchLineageTracker",
    "PatchRecord",
    "RollbackCascade",
    "ModificationGuard",
    "GuardLevel",
    "EvolutionSignal",
    "SignalType",
    "EvolutionIntrospector",
    "EvolutionDecisionEngine",
    "EvolutionStrategy",
    "RiskLevel",
    "EvolutionDecision",
    "SkillSelfEvolution",
    "SkillEvolver",
    "SkillEvolutionManager",
    "ConfigEvolutionEngine",
    "EvolutionCodeGenerator",
    "CodeValidationSandbox",
    "EvolutionRecord",
    "EvolutionEntry",
    "atomic_write",
    "AutoEvolver",
    "Questioner",
    "EvolutionArchive",
    "AegisBridge",
    "AutoEvolutionDaemon",
    "start_auto_evolution",
    "stop_auto_evolution",
    # TechRadarLoop — 技术雷达自进化闭环
    "TechRadarLoop",
    "RadarPhase",
    "RadarPaper",
    "RadarResult",
    "TechRadarInsight",
    "observe",
    "score",
    "integrate",
    "reflect",
]
