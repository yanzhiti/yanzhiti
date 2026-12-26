# -*- coding: utf-8 -*-
"""Evolution Decision Engine - Decides when and how to evolve."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional, Dict, Any

from .signal_detector_evo import EvolutionSignal, SignalType

logger = logging.getLogger(__name__)


class EvolutionStrategy(str, Enum):
    SKILL_EVOLUTION = "skill_evolution"
    CONFIG_OPTIMIZATION = "config_optimization"
    CODE_REFACTOR = "code_refactor"
    ERROR_FIX = "error_fix"
    NEW_SKILL_CREATION = "new_skill_creation"
    PLUGIN_CREATION = "plugin_creation"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass
class EvolutionDecision:
    should_evolve: bool
    strategy: EvolutionStrategy
    risk_level: RiskLevel
    reason: str
    target_file: Optional[str] = None
    suggested_prompt: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


SAFE_FILES_WHITELIST = [
    "skills/", "agents/skills/",
    "working/skills/", "working.skills/",
    "config.json", "skills_config.json",
]

FORBIDDEN_FILES = [
    ".env", ".env.*", "working.secret/", "config/production.env",
    "__init__.py", "_app.py", "blue_green_deploy.py",
]


class EvolutionDecisionEngine:
    """Decides when and how to evolve based on signals and metrics."""

    STRATEGY_PROMPTS = {
        EvolutionStrategy.SKILL_EVOLUTION: (
            "Based on the following execution failures and patterns, improve the skill instructions.\n"
            "Current issue: {context}\n"
            "Error details: {raw_text}\n"
            "Please update the SKILL.md to handle this case better."
        ),
        EvolutionStrategy.CONFIG_OPTIMIZATION: (
            "Optimize the following configuration based on performance metrics.\n"
            "Current metrics: {context}\n"
            "Suggest new values for better performance."
        ),
        EvolutionStrategy.ERROR_FIX: (
            "Fix the following error in the skill implementation.\n"
            "Error: {raw_text}\n"
            "Context: {context}\n"
            "Generate the corrected code with proper error handling."
        ),
    }

    def __init__(self):
        self._evolution_history: list[dict] = []
        self._last_evolution_time: float = 0
        self._cooldown_seconds: int = 3600

    def evaluate_evolution_need(
        self,
        signal: EvolutionSignal,
        metrics: Optional[dict] = None,
        skill_content: Optional[str] = None,
    ) -> EvolutionDecision:
        logger.info(f"Evaluating evolution need for signal: {signal.signal_type.value} ({signal.skill_name})")

        if not self._should_trigger_evolution():
            return EvolutionDecision(
                should_evolve=False,
                strategy=EvolutionStrategy.SKILL_EVOLUTION,
                risk_level=RiskLevel.LOW,
                reason="Evolution cooldown active",
            )

        if not self._is_file_safe(signal.metadata.get("target_file")):
            return EvolutionDecision(
                should_evolve=False,
                strategy=EvolutionStrategy.SKILL_EVOLUTION,
                risk_level=RiskLevel.HIGH,
                reason="Target file is not in safe whitelist",
            )

        strategy = self._select_strategy(signal)
        risk = self._assess_risk(signal, strategy)

        if risk == RiskLevel.HIGH:
            return EvolutionDecision(
                should_evolve=True,
                strategy=strategy,
                risk_level=risk,
                reason=f"High risk evolution - requires manual review: {self._explain_signal(signal)}",
                target_file=signal.metadata.get("target_file"),
                suggested_prompt=self._build_prompt(signal, strategy),
            )

        decision = EvolutionDecision(
            should_evolve=True,
            strategy=strategy,
            risk_level=risk,
            reason=self._explain_signal(signal),
            target_file=signal.metadata.get("target_file"),
            suggested_prompt=self._build_prompt(signal, strategy),
            metadata={
                "signal_type": signal.signal_type.value,
                "severity": signal.severity,
                "skill_name": signal.skill_name,
            },
        )

        self._record_evolution(decision)
        return decision

    def _should_trigger_evolution(self) -> bool:
        import time
        now = time.time()
        if now - self._last_evolution_time < self._cooldown_seconds:
            return False
        return True

    def _is_file_safe(self, file_path: Optional[str]) -> bool:
        if not file_path:
            return False
        resolved = str(Path(file_path).resolve())
        for forbidden in FORBIDDEN_FILES:
            if forbidden in resolved:
                return False
        if ".." in file_path:
            return False
        return True

    def _select_strategy(self, signal: EvolutionSignal) -> EvolutionStrategy:
        if signal.signal_type in (SignalType.USER_CORRECTION, SignalType.NEGATIVE_FEEDBACK):
            return EvolutionStrategy.SKILL_EVOLUTION
        if signal.signal_type == SignalType.PERFORMANCE_DEGRADATION:
            return EvolutionStrategy.CONFIG_OPTIMIZATION
        if signal.signal_type in (SignalType.EXECUTION_FAILURE, SignalType.REPEATED_FAILURE):
            return EvolutionStrategy.ERROR_FIX
        if signal.signal_type == SignalType.LOW_SUCCESS_RATE:
            return EvolutionStrategy.SKILL_EVOLUTION
        if signal.signal_type == SignalType.CODE_SMELL:
            return EvolutionStrategy.CODE_REFACTOR
        return EvolutionStrategy.SKILL_EVOLUTION

    def _assess_risk(self, signal: EvolutionSignal, strategy: EvolutionStrategy) -> RiskLevel:
        if signal.severity >= 0.8:
            return RiskLevel.HIGH
        if strategy in (EvolutionStrategy.CODE_REFACTOR,):
            return RiskLevel.MEDIUM
        if strategy in (EvolutionStrategy.ERROR_FIX, EvolutionStrategy.SKILL_EVOLUTION):
            return RiskLevel.LOW
        return RiskLevel.MEDIUM

    def _explain_signal(self, signal: EvolutionSignal) -> str:
        explanations = {
            SignalType.EXECUTION_FAILURE: f"Skill '{signal.skill_name}' failed: {signal.context}",
            SignalType.REPEATED_FAILURE: f"Skill '{signal.skill_name}' failed {signal.metadata.get('consecutive_failures', '?')} times",
            SignalType.USER_CORRECTION: f"User corrected skill '{signal.skill_name}'",
            SignalType.PERFORMANCE_DEGRADATION: f"Performance degraded for '{signal.skill_name}'",
            SignalType.LOW_SUCCESS_RATE: f"Low success rate for '{signal.skill_name}'",
            SignalType.NEGATIVE_FEEDBACK: f"Negative feedback for '{signal.skill_name}' (rating: {signal.metadata.get('rating', '?')})",
        }
        return explanations.get(signal.signal_type, f"Signal detected: {signal.signal_type.value}")

    def _build_prompt(self, signal: EvolutionSignal, strategy: EvolutionStrategy) -> str:
        template = self.STRATEGY_PROMPTS.get(strategy, self.STRATEGY_PROMPTS[EvolutionStrategy.SKILL_EVOLUTION])
        return template.format(
            context=signal.context,
            raw_text=signal.raw_text[:500],
            skill_name=signal.skill_name,
        )

    def _record_evolution(self, decision: EvolutionDecision):
        import time
        self._last_evolution_time = time.time()
        self._evolution_history.append({
            "timestamp": datetime.now().isoformat(),
            "strategy": decision.strategy.value,
            "risk_level": decision.risk_level.value,
            "reason": decision.reason,
            "should_evolve": decision.should_evolve,
        })
        if len(self._evolution_history) > 100:
            self._evolution_history = self._evolution_history[-100:]

    def get_evolution_history(self, limit: int = 20) -> list[dict]:
        return self._evolution_history[-limit:]
