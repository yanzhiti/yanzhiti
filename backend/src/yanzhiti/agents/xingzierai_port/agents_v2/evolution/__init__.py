# -*- coding: utf-8 -*-
"""Skill Evolution Module."""

from .schema import EvolutionRecord, EvolutionEntry, EvolutionAction, EvolutionChange
from .signal_detector import SignalDetector, SignalType, EvolutionSignal
from .evolver import (
    SkillSelfEvolution,
    SkillEvolver,
    EvolutionStatus,
    ImprovementType,
    ExecutionRecord,
    SkillEvolutionMetrics,
    SkillEvolutionConfig,
)
from .manager import SkillEvolutionManager
from .engine import (
    CodeEvolutionEngine,
    PatchResult,
    EngineStatus,
    apply_patch,
    record_change,
)
from .autonomous_hook import (
    AutonomousWorkerMixin,
    AutonomousTaskRegistry,
    TaskContext,
    TaskStatus,
    RetryConfig,
    RetryStrategy,
    create_autonomous_worker,
)
from .local_fallback import (
    LocalFallbackMixin,
    FallbackResult,
    FallbackStatus,
    LocalFallbackConfig,
    create_local_fallback_mixin,
)
from .rca import (
    RootCauseAnalyzer,
    RootCauseAnalysis,
    RCA,
    RCACategory,
    RCAConfidence,
    RootCauseResult,
    ErrorPattern,
    RCAExecution,
    RCAConfig,
    RCAPatternMatcher,
    RCASolutionGenerator,
    RCARepository,
)

__all__ = [
    "EvolutionRecord",
    "EvolutionEntry",
    "EvolutionAction",
    "EvolutionChange",
    "SignalDetector",
    "SignalType",
    "EvolutionSignal",
    "SkillSelfEvolution",
    "SkillEvolver",
    "EvolutionStatus",
    "ImprovementType",
    "ExecutionRecord",
    "SkillEvolutionMetrics",
    "SkillEvolutionConfig",
    "SkillEvolutionManager",
    "CodeEvolutionEngine",
    "PatchResult",
    "EngineStatus",
    "apply_patch",
    "record_change",
    "AutonomousWorkerMixin",
    "AutonomousTaskRegistry",
    "TaskContext",
    "TaskStatus",
    "RetryConfig",
    "RetryStrategy",
    "create_autonomous_worker",
    "LocalFallbackMixin",
    "FallbackResult",
    "FallbackStatus",
    "LocalFallbackConfig",
    "create_local_fallback_mixin",
    "RootCauseAnalyzer",
    "RootCauseAnalysis",
    "RCA",
    "RCACategory",
    "RCAConfidence",
    "RootCauseResult",
    "ErrorPattern",
    "RCAExecution",
    "RCAConfig",
]