# -*- coding: utf-8 -*-
"""Signal Detector - Monitors for error patterns, user corrections, and performance degradation."""

import re
import time
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict, List


class SignalType(Enum):
    EXECUTION_FAILURE = "execution_failure"
    USER_CORRECTION = "user_correction"
    PERFORMANCE_DEGRADATION = "performance_degradation"
    LOW_SUCCESS_RATE = "low_success_rate"
    REPEATED_FAILURE = "repeated_failure"
    NEGATIVE_FEEDBACK = "negative_feedback"
    CODE_SMELL = "code_smell"
    TIMED_EVOLUTION = "timed_evolution"


@dataclass
class EvolutionSignal:
    signal_type: SignalType
    skill_name: str
    context: str
    raw_text: str
    timestamp: str = ""
    severity: float = 0.5
    metadata: Dict = field(default_factory=dict)


class SignalDetector:
    FAILURE_KEYWORDS = [
        "error", "exception", "failed", "failure", "timeout",
        "connection error", "econnrefused", "enoent", "permission denied",
        "command not found", "not found", "invalid", "refused",
        "timed out", "failed to", "could not", "unable to",
    ]

    CORRECTION_PATTERNS = [
        r"(?i)(wrong|incorrect|not right)",
        r"(?i)(should be|ought to be|must be)",
        r"(?i)(actually|no|wait)",
        r"(?i)(I meant|I wanted|I was trying)",
        r"(?i)(that's? not|never mind|forget it)",
        r"(?i)(different from|different than)",
        r"(?i)(not that|not what|that's? not)",
        r"(?i)(retry|try again|do it again)",
        r"(?i)(fix this|fix it|correct this)",
    ]

    PERFORMANCE_THRESHOLDS = {
        "slow_execution_seconds": 5.0,
        "very_slow_execution_seconds": 15.0,
        "consecutive_failures": 3,
        "low_success_rate_threshold": 0.5,
        "success_rate_drop_percent": 20,
        "negative_feedback_threshold": 2,
    }

    def __init__(self):
        self.logger = logging.getLogger(__name__)
        self.failure_pattern = re.compile(
            "|".join(rf"\b{kw}\b" for kw in self.FAILURE_KEYWORDS),
            re.IGNORECASE,
        )
        self.correction_patterns = [re.compile(p) for p in self.CORRECTION_PATTERNS]
        self._failure_counts: Dict[str, List[float]] = defaultdict(list)
        self._success_rates: Dict[str, List[float]] = defaultdict(list)
        self._execution_times: Dict[str, List[float]] = defaultdict(list)

    def detect_failure(self, text: str, skill_name: str, context: str = "") -> Optional[EvolutionSignal]:
        if self.failure_pattern.search(text):
            self._record_failure(skill_name)
            self.logger.debug(f"Failure detected in skill '{skill_name}': {text[:100]}")
            return EvolutionSignal(
                signal_type=SignalType.EXECUTION_FAILURE,
                skill_name=skill_name,
                context=context,
                raw_text=text,
                severity=0.3,
            )
        return None

    def detect_correction(self, text: str, skill_name: str) -> Optional[EvolutionSignal]:
        for pattern in self.correction_patterns:
            if pattern.search(text):
                return EvolutionSignal(
                    signal_type=SignalType.USER_CORRECTION,
                    skill_name=skill_name,
                    context="",
                    raw_text=text,
                    severity=0.7,
                )
        return None

    def detect_from_tool_result(
        self, tool_name: str, result: str, skill_name: str
    ) -> Optional[EvolutionSignal]:
        signal = self.detect_failure(result, skill_name, context=f"Tool: {tool_name}")
        if signal:
            signal.metadata["tool_name"] = tool_name
            repeated = self._check_repeated_failures(skill_name)
            if repeated:
                return EvolutionSignal(
                    signal_type=SignalType.REPEATED_FAILURE,
                    skill_name=skill_name,
                    context=f"Tool: {tool_name}, failures: {repeated}",
                    raw_text=result,
                    severity=min(0.9, 0.5 + repeated * 0.1),
                    metadata={"tool_name": tool_name, "consecutive_failures": repeated},
                )
        return signal

    def detect_from_user_message(
        self, message: str, skill_name: str
    ) -> Optional[EvolutionSignal]:
        return self.detect_correction(message, skill_name)

    def detect_performance_degradation(
        self, skill_name: str, execution_time: float
    ) -> Optional[EvolutionSignal]:
        self._execution_times[skill_name].append(execution_time)
        times = self._execution_times[skill_name][-20:]

        if len(times) < 5:
            return None

        avg = sum(times) / len(times)
        recent = times[-3:]
        recent_avg = sum(recent) / len(recent)

        if execution_time > self.PERFORMANCE_THRESHOLDS["very_slow_execution_seconds"]:
            return EvolutionSignal(
                signal_type=SignalType.PERFORMANCE_DEGRADATION,
                skill_name=skill_name,
                context=f"Execution time {execution_time:.2f}s (avg: {avg:.2f}s)",
                raw_text=f"Slow execution: {execution_time:.2f}s",
                severity=0.8,
                metadata={"execution_time": execution_time, "average": avg},
            )

        if recent_avg > avg * 1.5 and avg > self.PERFORMANCE_THRESHOLDS["slow_execution_seconds"]:
            return EvolutionSignal(
                signal_type=SignalType.PERFORMANCE_DEGRADATION,
                skill_name=skill_name,
                context=f"Recent avg {recent_avg:.2f}s vs overall avg {avg:.2f}s",
                raw_text="Performance trending down",
                severity=0.6,
                metadata={"recent_avg": recent_avg, "overall_avg": avg},
            )

        return None

    def detect_low_success_rate(
        self, skill_name: str, recent_success_rate: float
    ) -> Optional[EvolutionSignal]:
        self._success_rates[skill_name].append(recent_success_rate)
        rates = self._success_rates[skill_name][-10:]

        threshold = self.PERFORMANCE_THRESHOLDS["low_success_rate_threshold"]
        if recent_success_rate < threshold:
            return EvolutionSignal(
                signal_type=SignalType.LOW_SUCCESS_RATE,
                skill_name=skill_name,
                context=f"Success rate: {recent_success_rate:.1%} (threshold: {threshold:.1%})",
                raw_text=f"Low success rate: {recent_success_rate:.1%}",
                severity=0.9,
                metadata={"success_rate": recent_success_rate, "history": rates},
            )

        if len(rates) >= 3:
            drop = rates[0] - rates[-1]
            if drop > self.PERFORMANCE_THRESHOLDS["success_rate_drop_percent"] / 100:
                return EvolutionSignal(
                    signal_type=SignalType.LOW_SUCCESS_RATE,
                    skill_name=skill_name,
                    context=f"Rate dropped from {rates[0]:.1%} to {rates[-1]:.1%}",
                    raw_text="Success rate dropping",
                    severity=0.7,
                    metadata={"drop_percent": drop * 100},
                )

        return None

    def detect_negative_feedback(
        self, skill_name: str, rating: int, feedback: Optional[str] = None
    ) -> Optional[EvolutionSignal]:
        threshold = self.PERFORMANCE_THRESHOLDS["negative_feedback_threshold"]
        if rating <= threshold:
            return EvolutionSignal(
                signal_type=SignalType.NEGATIVE_FEEDBACK,
                skill_name=skill_name,
                context=f"Rating: {rating}/5",
                raw_text=feedback or f"Low rating: {rating}",
                severity=0.6 if rating == 2 else 0.8,
                metadata={"rating": rating, "feedback": feedback},
            )
        return None

    def record_success(self, skill_name: str):
        if skill_name in self._failure_counts:
            self._failure_counts[skill_name] = []

    def _record_failure(self, skill_name: str):
        self._failure_counts[skill_name].append(time.time())

    def _check_repeated_failures(self, skill_name: str) -> int:
        failures = self._failure_counts.get(skill_name, [])
        now = time.time()
        window_start = now - 3600
        recent = [f for f in failures if f > window_start]
        self._failure_counts[skill_name] = recent
        if len(recent) >= self.PERFORMANCE_THRESHOLDS["consecutive_failures"]:
            return len(recent)
        return 0
