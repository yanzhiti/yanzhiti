# -*- coding: utf-8 -*-
"""Configuration Evolution Engine - Optimizes system config based on usage patterns."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)


@dataclass
class ConfigChange:
    """Represents a configuration change."""
    key: str
    old_value: Any
    new_value: Any
    reason: str
    timestamp: str = ""


@dataclass
class ModelConfig:
    """Model configuration for optimization."""
    model_name: str
    temperature: float = 0.7
    max_tokens: int = 4096
    timeout: int = 60
    max_retries: int = 3
    top_p: float = 0.9
    frequency_penalty: float = 0.0
    presence_penalty: float = 0.0


class ConfigEvolutionEngine:
    """Evolves system configuration based on execution patterns."""

    DEFAULT_CONFIG_PATHS = [
        "working/config.json",
        "working/config.default.json",
        "config.json",
    ]

    OPTIMIZATION_RULES = {
        "timeout_increase": {
            "trigger": "timeout",
            "action": "multiply",
            "factor": 1.5,
            "max_value": 120,
        },
        "retry_increase": {
            "trigger": "connection_error",
            "action": "add",
            "value": 1,
            "max_value": 5,
        },
        "token_increase": {
            "trigger": "truncated_output",
            "action": "multiply",
            "factor": 1.5,
            "max_value": 16384,
        },
        "temperature_decrease": {
            "trigger": "inconsistent_output",
            "action": "multiply",
            "factor": 0.8,
            "min_value": 0.1,
        },
    }

    def __init__(self, config_dir: str):
        self.config_dir = Path(config_dir)
        self._config_path: Optional[Path] = None
        self._config: Dict[str, Any] = {}
        self._change_history: List[dict] = []
        self._load_config()

    def _load_config(self):
        """Load current configuration."""
        for path in self.DEFAULT_CONFIG_PATHS:
            full_path = self.config_dir / path
            if full_path.exists():
                try:
                    with open(full_path, "r", encoding="utf-8") as f:
                        self._config = json.load(f)
                    self._config_path = full_path
                    logger.info(f"Loaded config from {full_path}")
                    return
                except Exception as e:
                    logger.warning(f"Failed to load config from {full_path}: {e}")
        logger.warning("No config file found, using empty config")
        self._config = {}

    def optimize_for_error(self, error_type: str, context: Dict[str, Any]) -> List[ConfigChange]:
        """Optimize config based on error patterns."""
        changes = []

        if "timeout" in error_type.lower():
            change = self._apply_rule("timeout_increase", context)
            if change:
                changes.append(change)

        if "connection" in error_type.lower() or "refused" in error_type.lower():
            change = self._apply_rule("retry_increase", context)
            if change:
                changes.append(change)

        if "truncat" in error_type.lower() or "max_token" in error_type.lower():
            change = self._apply_rule("token_increase", context)
            if change:
                changes.append(change)

        if changes:
            self._save_changes(changes)

        return changes

    def optimize_for_feedback(self, rating: int, feedback: Optional[str] = None) -> List[ConfigChange]:
        """Optimize config based on user feedback."""
        changes = []

        if rating <= 2:
            if feedback and ("random" in feedback.lower() or "inconsistent" in feedback.lower()):
                change = self._apply_rule("temperature_decrease", {"feedback": feedback})
                if change:
                    changes.append(change)

            if changes:
                self._save_changes(changes)

        return changes

    def optimize_for_performance(self, metrics: Dict[str, Any]) -> List[ConfigChange]:
        """Optimize config based on performance metrics."""
        changes = []

        avg_time = metrics.get("average_execution_time", 0)
        if avg_time > 30:
            change = self._apply_rule("timeout_increase", {"avg_time": avg_time})
            if change:
                changes.append(change)

        success_rate = metrics.get("success_rate", 1.0)
        if success_rate < 0.7:
            change = self._apply_rule("retry_increase", {"success_rate": success_rate})
            if change:
                changes.append(change)

        if changes:
            self._save_changes(changes)

        return changes

    def _apply_rule(self, rule_name: str, context: Dict[str, Any]) -> Optional[ConfigChange]:
        """Apply an optimization rule."""
        rule = self.OPTIMIZATION_RULES.get(rule_name)
        if not rule:
            return None

        config_section = self._config.get("models", {})
        if not config_section:
            return None

        first_model = list(config_section.values())[0] if config_section else {}
        current_value = None
        config_key = None

        if rule_name == "timeout_increase":
            config_key = "timeout"
            current_value = first_model.get("timeout", 60)
        elif rule_name == "retry_increase":
            config_key = "max_retries"
            current_value = first_model.get("max_retries", 3)
        elif rule_name == "token_increase":
            config_key = "max_tokens"
            current_value = first_model.get("max_tokens", 4096)
        elif rule_name == "temperature_decrease":
            config_key = "temperature"
            current_value = first_model.get("temperature", 0.7)

        if current_value is None:
            return None

        if rule["action"] == "multiply":
            new_value = current_value * rule["factor"]
            if "max_value" in rule:
                new_value = min(new_value, rule["max_value"])
            if "min_value" in rule:
                new_value = max(new_value, rule["min_value"])
        elif rule["action"] == "add":
            new_value = current_value + rule.get("value", 1)
            if "max_value" in rule:
                new_value = min(new_value, rule["max_value"])
        else:
            return None

        new_value = round(new_value, 2)
        if new_value == current_value:
            return None

        first_model_key = list(config_section.keys())[0] if config_section else "default"
        config_section[first_model_key][config_key] = new_value

        change = ConfigChange(
            key=f"models.{first_model_key}.{config_key}",
            old_value=current_value,
            new_value=new_value,
            reason=f"Auto-optimized: {rule_name}",
            timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )

        return change

    def _save_changes(self, changes: List[ConfigChange]):
        """Save config changes to file."""
        if not self._config_path:
            logger.warning("No config path available to save changes")
            return

        try:
            backup_path = self._config_path.with_suffix(f".json.bak.{int(time.time())}")
            with open(backup_path, "w", encoding="utf-8") as f:
                json.dump(self._config, f, indent=2, ensure_ascii=False)

            with open(self._config_path, "w", encoding="utf-8") as f:
                json.dump(self._config, f, indent=2, ensure_ascii=False)

            for change in changes:
                self._change_history.append({
                    "timestamp": change.timestamp,
                    "key": change.key,
                    "old_value": change.old_value,
                    "new_value": change.new_value,
                    "reason": change.reason,
                })

            logger.info(f"Saved {len(changes)} config changes to {self._config_path}")

        except Exception as e:
            logger.error(f"Failed to save config changes: {e}")

    def get_change_history(self, limit: int = 20) -> List[dict]:
        """Get recent config changes."""
        return self._change_history[-limit:]

    def get_current_config(self) -> Dict[str, Any]:
        """Get current configuration."""
        return self._config.copy()

    def reset_to_defaults(self) -> bool:
        """Reset config to defaults by reloading."""
        self._load_config()
        return True
