# -*- coding: utf-8 -*-
"""Signal Detector - Monitors for error patterns and user corrections."""

import re
from dataclasses import dataclass
from enum import Enum
from typing import Optional


class SignalType(Enum):
    EXECUTION_FAILURE = "execution_failure"
    USER_CORRECTION = "user_correction"


@dataclass
class EvolutionSignal:
    signal_type: SignalType
    skill_name: str
    context: str
    raw_text: str
    timestamp: str = ""


class SignalDetector:
    FAILURE_KEYWORDS = [
        "error",
        "exception",
        "failed",
        "failure",
        "timeout",
        "connection error",
        "econnrefused",
        "enoent",
        "permission denied",
        "command not found",
        "not found",
        "invalid",
        "refused",
        "timed out",
        "failed to",
        "could not",
        "unable to",
    ]

    CORRECTION_PATTERNS = [
        r"(?i)(wrong|incorrect|not right)",
        r"(?i)(should be|ought to be|must be)",
        r"(?i)(actually|no—I?",
        r"(?i)(I meant|I wanted|I was trying)",
        r"(?i)(that's? not|Never mind",
        r"(?i)(different from|different than)",
        r"(?i)(not that|that's? it",
    ]

    def __init__(self):
        self.failure_pattern = re.compile(
            "|".join(rf"\b{kw}\b" for kw in self.FAILURE_KEYWORDS),
            re.IGNORECASE,
        )
        self.correction_patterns = [re.compile(p) for p in self.CORRECTION_PATTERNS]

    def detect_failure(self, text: str, skill_name: str, context: str = "") -> Optional[EvolutionSignal]:
        if self.failure_pattern.search(text):
            return EvolutionSignal(
                signal_type=SignalType.EXECUTION_FAILURE,
                skill_name=skill_name,
                context=context,
                raw_text=text,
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
                )
        return None

    def detect_from_tool_result(
        self, tool_name: str, result: str, skill_name: str
    ) -> Optional[EvolutionSignal]:
        return self.detect_failure(result, skill_name, context=f"Tool: {tool_name}")

    def detect_from_user_message(
        self, message: str, skill_name: str
    ) -> Optional[EvolutionSignal]:
        return self.detect_correction(message, skill_name)