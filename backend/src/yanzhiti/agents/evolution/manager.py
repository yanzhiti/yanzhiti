# -*- coding: utf-8 -*-
"""Skill Evolution Manager - Orchestrates skill evolution lifecycle."""

import json
import logging
import shutil
import time
from pathlib import Path
from typing import Optional, List, Dict, Any

from .schema import EvolutionRecord
from .signal_detector_evo import SignalDetector, EvolutionSignal
from .evolver import SkillEvolver
from .decision_engine import EvolutionDecisionEngine, EvolutionDecision, EvolutionStrategy, RiskLevel

logger = logging.getLogger(__name__)


# ---- Pruning thresholds (NeSy-Spatial inspired) ----
#: Minimum calls before a skill is eligible for pruning evaluation.
PRUNE_MIN_CALLS = 5
#: Base error rate threshold for pruning (skills above this are candidates).
PRUNE_ERROR_RATE_THRESHOLD = 0.4
#: Inactivity threshold in episodes (skills inactive for this long are candidates).
PRUNE_INACTIVITY_EPISODES = 100
#: Longevity protection factor for long-standing skills.
PRUNE_LONGEVITY_FACTOR = 0.5


class SkillEvolutionManager:
    def __init__(
        self,
        skills_dir: str,
        signal_detector: Optional[SignalDetector] = None,
        evolver: Optional[SkillEvolver] = None,
        workspace_dir: Optional[str] = None,
    ):
        self.skills_dir = Path(skills_dir)
        self.workspace_dir = Path(workspace_dir) if workspace_dir else self.skills_dir.parent
        self.signal_detector = signal_detector or SignalDetector()
        # BUGFIX 2026-06-03: SkillSelfEvolution.__init__ requires workspace_dir
        self.evolver = evolver or SkillEvolver(workspace_dir=self.workspace_dir)
        self.decision_engine = EvolutionDecisionEngine()
        self._skill_reload_callbacks: list = []

    def register_reload_callback(self, callback):
        """Register a callback to be called when a skill is updated."""
        self._skill_reload_callbacks.append(callback)

    def get_evolutions_path(self, skill_name: str) -> Path:
        skill_path = self.skills_dir / skill_name
        return skill_path / "evolutions.json"

    def load_evolutions(self, skill_name: str) -> EvolutionRecord:
        evolutions_path = self.get_evolutions_path(skill_name)
        if evolutions_path.exists():
            try:
                with open(evolutions_path, "r", encoding="utf-8") as f:
                    return EvolutionRecord.from_json(f.read())
            except Exception as e:
                logger.warning(f"Failed to load evolutions for {skill_name}: {e}")
        return EvolutionRecord(skill_id=skill_name)

    def save_evolutions(self, skill_name: str, record: EvolutionRecord) -> None:
        evolutions_path = self.get_evolutions_path(skill_name)
        evolutions_path.parent.mkdir(parents=True, exist_ok=True)
        with open(evolutions_path, "w", encoding="utf-8") as f:
            f.write(record.to_json())

    def scan_and_process(
        self,
        skill_name: str,
        tool_name: Optional[str] = None,
        tool_result: Optional[str] = None,
        user_message: Optional[str] = None,
    ) -> bool:
        signal: Optional[EvolutionSignal] = None

        if tool_result:
            signal = self.signal_detector.detect_from_tool_result(
                tool_name or "unknown",
                tool_result,
                skill_name,
            )

        if not signal and user_message:
            signal = self.signal_detector.detect_from_user_message(
                user_message,
                skill_name,
            )

        if signal:
            decision = self.decision_engine.evaluate_evolution_need(signal)
            if not decision.should_evolve:
                logger.debug(f"Evolution skipped for '{skill_name}': {decision.reason}")
                return False

            if decision.risk_level == RiskLevel.HIGH:
                logger.warning(f"High-risk evolution pending for '{skill_name}': {decision.reason}")
                return False

            entry = self.evolver.generate_evolution(signal)
            if entry:
                record = self.load_evolutions(skill_name)
                record.add_entry(entry)
                self.save_evolutions(skill_name, record)
                logger.info(f"Evolution recorded for skill '{skill_name}': {entry.id}")

                if decision.strategy == EvolutionStrategy.SKILL_EVOLUTION:
                    self.solidify_skill(skill_name)

                return True

        return False

    def process_performance_signal(
        self, skill_name: str, execution_time: float, success_rate: float
    ) -> bool:
        signal = self.signal_detector.detect_performance_degradation(skill_name, execution_time)
        if not signal:
            signal = self.signal_detector.detect_low_success_rate(skill_name, success_rate)
        if not signal:
            return False

        decision = self.decision_engine.evaluate_evolution_need(signal)
        if not decision.should_evolve:
            return False

        if decision.strategy == EvolutionStrategy.CONFIG_OPTIMIZATION:
            return self._optimize_skill_config(skill_name, decision)

        return False

    def process_feedback_signal(
        self, skill_name: str, rating: int, feedback: Optional[str] = None
    ) -> bool:
        signal = self.signal_detector.detect_negative_feedback(skill_name, rating, feedback)
        if not signal:
            return False

        decision = self.decision_engine.evaluate_evolution_need(signal)
        if not decision.should_evolve:
            return False

        entry = self.evolver.generate_evolution(signal)
        if entry:
            record = self.load_evolutions(skill_name)
            record.add_entry(entry)
            self.save_evolutions(skill_name, record)
            self.solidify_skill(skill_name)
            return True

        return False

    def solidify_skill(self, skill_name: str) -> bool:
        skill_md_path = self.skills_dir / skill_name / "SKILL.md"
        if not skill_md_path.exists():
            logger.warning(f"SKILL.md not found for skill '{skill_name}'")
            return False

        try:
            with open(skill_md_path, "r", encoding="utf-8") as f:
                skill_content = f.read()

            record = self.load_evolutions(skill_name)
            unapplied = [e for e in record.entries if not e.applied]

            if not unapplied:
                logger.info(f"No unapplied evolutions for skill '{skill_name}'")
                return True

            new_content = skill_content
            for entry in unapplied:
                new_content = self.evolver.apply_evolution_to_skill(new_content, entry)
                entry.applied = True

            backup_path = skill_md_path.with_suffix(f".md.bak.{int(time.time())}")
            shutil.copy2(skill_md_path, backup_path)

            with open(skill_md_path, "w", encoding="utf-8") as f:
                f.write(new_content)

            self.save_evolutions(skill_name, record)
            logger.info(f"Solidified {len(unapplied)} evolutions into SKILL.md for '{skill_name}'")

            self._trigger_skill_reload(skill_name)

            return True

        except Exception as e:
            logger.error(f"Failed to solidify skill '{skill_name}': {e}")
            return False

    def _trigger_skill_reload(self, skill_name: str):
        for callback in self._skill_reload_callbacks:
            try:
                callback(skill_name)
            except Exception as e:
                logger.error(f"Reload callback failed for '{skill_name}': {e}")

    def _optimize_skill_config(self, skill_name: str, decision: EvolutionDecision) -> bool:
        config_path = self.workspace_dir / "config.json"
        if not config_path.exists():
            logger.warning(f"Config file not found: {config_path}")
            return False

        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)

            skill_config = config.get("skills", {}).get(skill_name, {})
            current_timeout = skill_config.get("timeout", 30)
            current_retries = skill_config.get("max_retries", 3)

            if "timeout" in decision.reason.lower() or "performance" in decision.reason.lower():
                skill_config["timeout"] = min(current_timeout * 1.5, 120)
            if "retry" in decision.reason.lower():
                skill_config["max_retries"] = min(current_retries + 1, 5)

            if "skills" not in config:
                config["skills"] = {}
            config["skills"][skill_name] = skill_config

            backup_path = config_path.with_suffix(f".json.bak.{int(time.time())}")
            shutil.copy2(config_path, backup_path)

            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2, ensure_ascii=False)

            logger.info(f"Optimized config for skill '{skill_name}'")
            return True

        except Exception as e:
            logger.error(f"Failed to optimize config for '{skill_name}': {e}")
            return False

    def list_pending_evolutions(self, skill_name: str) -> List[dict]:
        record = self.load_evolutions(skill_name)
        return [
            {
                "id": e.id,
                "source": e.source,
                "timestamp": e.timestamp,
                "context": e.context,
                "change": e.change,
                "applied": e.applied,
            }
            for e in record.entries
            if not e.applied
        ]

    def get_all_skills_with_evolutions(self) -> List[str]:
        if not self.skills_dir.exists():
            return []
        return [d.name for d in self.skills_dir.iterdir() if d.is_dir() and (d / "evolutions.json").exists()]

    def get_evolution_summary(self, skill_name: Optional[str] = None) -> Dict[str, Any]:
        if skill_name:
            pending = self.list_pending_evolutions(skill_name)
            return {
                "skill_name": skill_name,
                "pending_evolutions": len(pending),
                "pending": pending,
            }

        all_skills = self.get_all_skills_with_evolutions()
        summary = {}
        for skill in all_skills:
            pending = self.list_pending_evolutions(skill)
            summary[skill] = len(pending)

        return {
            "total_skills_with_evolutions": len(all_skills),
            "skills": summary,
            "recent_decisions": self.decision_engine.get_evolution_history(),
        }

    # ---------------------------------------------------------------------------
    # Skill Pruning (NeSy-Spatial inspired)
    # ---------------------------------------------------------------------------

    def prune(
        self,
        min_calls: int = PRUNE_MIN_CALLS,
        error_rate_threshold: float = PRUNE_ERROR_RATE_THRESHOLD,
        inactivity_episodes: int = PRUNE_INACTIVITY_EPISODES,
        longevity_factor: float = PRUNE_LONGEVITY_FACTOR,
    ) -> Dict[str, Any]:
        """Evaluate and prune unreliable or inactive skills.

        NeSy-Spatial pruning criteria (all must be met for pruning):
        1. Called at least ``min_calls`` times.
        2. Error rate > ``error_rate_threshold`` (adjusted by longevity).
        3. Inactive for more than ``inactivity_episodes`` episodes.

        Long-standing skills get a ``longevity_factor`` discount on the
        error rate threshold, giving them limited protection.

        Returns a summary of pruning actions taken.
        """
        pruned: list[str] = []
        kept: list[dict[str, Any]] = []
        skipped: list[str] = []

        if not self.skills_dir.exists():
            return {"pruned": pruned, "kept": kept, "skipped": skipped, "total": 0}

        now = time.time()

        for skill_dir in self.skills_dir.iterdir():
            if not skill_dir.is_dir() or not (skill_dir / "SKILL.md").exists():
                continue

            skill_name = skill_dir.name
            metrics = self.evolver.get_metrics(skill_name)

            # Not enough data to evaluate
            if metrics.total_executions < min_calls:
                skipped.append(skill_name)
                continue

            # Compute effective error rate
            error_rate = 1.0 - metrics.success_rate

            # Longevity protection: skills with many improvement records
            # get a discounted threshold
            improvement_count = len(metrics.improvement_history)
            effective_threshold = error_rate_threshold * (
                1.0 - longevity_factor * min(improvement_count / 20.0, 1.0)
            )

            # Check inactivity
            last_activity = max(
                metrics.last_execution_time,
                metrics.last_success_time,
                metrics.last_failure_time,
            )
            inactive_seconds = now - last_activity if last_activity > 0 else float("inf")
            # Convert episode count to approximate seconds (assuming ~60s per episode)
            inactivity_threshold_seconds = inactivity_episodes * 60.0

            should_prune = (
                error_rate > effective_threshold
                and inactive_seconds > inactivity_threshold_seconds
            )

            if should_prune:
                try:
                    # Move to a ``.pruned`` subdirectory rather than deleting
                    pruned_dir = self.skills_dir / ".pruned"
                    pruned_dir.mkdir(exist_ok=True)
                    target = pruned_dir / f"{skill_name}_{int(now)}"
                    shutil.move(str(skill_dir), str(target))
                    pruned.append(skill_name)
                    logger.info(
                        "Pruned skill '%s' (error_rate=%.2f, threshold=%.2f, "
                        "inactive=%.0fs)",
                        skill_name, error_rate, effective_threshold,
                        inactive_seconds,
                    )
                except Exception as e:
                    logger.error(f"Failed to prune skill '{skill_name}': {e}")
                    kept.append({
                        "name": skill_name,
                        "error_rate": round(error_rate, 3),
                        "total_calls": metrics.total_executions,
                        "status": "prune_failed",
                    })
            else:
                kept.append({
                    "name": skill_name,
                    "error_rate": round(error_rate, 3),
                    "total_calls": metrics.total_executions,
                    "status": metrics.evolution_status.value,
                })

        logger.info(
            "Pruning complete: %d pruned, %d kept, %d skipped (insufficient data)",
            len(pruned), len(kept), len(skipped),
        )
        return {
            "pruned": pruned,
            "kept": kept,
            "skipped": skipped,
            "total": len(pruned) + len(kept) + len(skipped),
        }
