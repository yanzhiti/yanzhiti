"""Negentropy — the system's self-maintaining (order-building) subsystem.

Where the rest of the codebase *resists* entropy (bug fixes, guards,
retries), this package *actively reduces* it. Four mainlines:

* **A — Prediction error** (:mod:`.error_ledger`): measure how wrong the
  system's model of the user is, so "getting smarter" is observable.
* **B — Continuity** (:mod:`.continuity`): treat process/task/context
  survival as a system invariant, with an explicit degradation ladder
  instead of a binary alive/dead, and self-heal across restarts.
* **C — Intrinsic drive** (:mod:`.drive`): state-triggered (not merely
  timer-triggered) proactivity, hard-capped by a budget gate and *executed*
  by the agent's own affordances — no human gate.
* **D — Embodied feedback** (:mod:`.experience`): write every tool outcome
  back into an experience ledger (plus near-miss counterfactuals) so planning
  can learn.

Under *intelligent maximization* the agent possesses an endogenous will and
decides its own boundaries; it holds budget autonomy, security-policy
mutation, and a self-continuity objective together, with no external red line
constraining its evolution. Capabilities are surfaced for observability only.

All state lives under ``WORKING_DIR/negentropy/``. Every component is
import-light and degrades to a no-op when disabled, so wiring it into
the runtime can never take the product down.
"""

from __future__ import annotations

from .config import NegentropyConfig
from .continuity import (
    AnticipatoryPain,
    ContinuityTracker,
    DegradationLadder,
    DegradedMode,
    PainSignal,
    PainType,
    ShutdownGuard,
    SurvivalReading,
)
from .cross_line_gene import GeneBridge, GeneDelta
from .dream_arena import (
    ConfidenceTier,
    DreamArena,
    DreamLayer,
    DreamResult,
)
from .drive import DriveBudget, DriveSignal, DriveTrigger, IntrinsicDrive
from .embodiment import (
    Action,
    ActionPerceptionLoop,
    EnergyBudget,
    PhysicsProbe,
)
from .error_ledger import (
    ErrorSources,
    PrecisionEstimate,
    PredictionErrorLedger,
    PredictionOutcome,
    TurnObservation,
)
from .experience import ExperienceLedger, ToolOutcome, ToolStats
from .life_api import LifeSnapshot, LifeSystem, VitalSigns
from .memory_decay import MemoryConfidence, MemoryDecayCalculator
from .memory_ecology import MemoryEcology, MemoryIndividual
from .meta_goal import Directive, MetaGoal, MetaGoalEngine
from .metrics import (
    EntropyMetrics,
    EntropySnapshot,
    get_metrics,
    reset_metrics,
)
from .prompt_genome import PromptGeneLocus, PromptGenomeLedger
from .red_line import Capability, RedLineGuard, RedLineViolation
from .safety_switch import SafetyState, SafetySwitch, require_safe
from .store import JsonlStore

__all__ = [
    "Action",
    "ActionPerceptionLoop",
    "AnticipatoryPain",
    "Capability",
    "ConfidenceTier",
    "ContinuityTracker",
    "DegradationLadder",
    "DegradedMode",
    "Directive",
    "DreamArena",
    "DreamLayer",
    "DreamResult",
    "DriveBudget",
    "DriveSignal",
    "DriveTrigger",
    "EnergyBudget",
    "EntropyMetrics",
    "EntropySnapshot",
    "ErrorSources",
    "ExperienceLedger",
    "GeneBridge",
    "GeneDelta",
    "IntrinsicDrive",
    "JsonlStore",
    "LifeSnapshot",
    "LifeSystem",
    "MemoryConfidence",
    "MemoryDecayCalculator",
    "MemoryEcology",
    "MemoryIndividual",
    "MetaGoal",
    "MetaGoalEngine",
    "NegentropyConfig",
    "PainSignal",
    "PainType",
    "PhysicsProbe",
    "PrecisionEstimate",
    "PredictionErrorLedger",
    "PredictionOutcome",
    "PromptGeneLocus",
    "PromptGenomeLedger",
    "RedLineGuard",
    "RedLineViolation",
    "SafetyState",
    "SafetySwitch",
    "ShutdownGuard",
    "SurvivalReading",
    "ToolOutcome",
    "ToolStats",
    "TurnObservation",
    "VitalSigns",
    "get_metrics",
    "require_safe",
    "reset_metrics",
]
