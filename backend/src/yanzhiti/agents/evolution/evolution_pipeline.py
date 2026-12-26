# -*- coding: utf-8 -*-
# TODO: 需要重构去除 xingzierai 依赖 (_deploy_via_blue_green/rollback_last 引用 ..code_bridge)
"""Evolution Pipeline - Orchestrates the full self-evolution cycle (Scenario A).

Complete pipeline:
  Signal → Decision → Code Generation → Validation → Governor Approval
  → Blue-Green Deploy → Health Check → Switch/Rollback
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

from .signal_detector_evo import EvolutionSignal, SignalType, SignalDetector
from .decision_engine import EvolutionDecisionEngine, EvolutionDecision, EvolutionStrategy
from .code_generator import EvolutionCodeGenerator, CodeChange
from .code_validator import CodeValidationSandbox, ValidationResult
from .governor import PatchStrategy, create_governor
from .config_evolution import ConfigEvolutionEngine

logger = logging.getLogger(__name__)


class PipelineStatus(str, Enum):
    IDLE = "idle"
    DETECTING = "detecting"
    DECIDING = "deciding"
    GENERATING = "generating"
    VALIDATING = "validating"
    GOVERNING = "governing"
    DEPLOYING = "deploying"
    HEALTH_CHECKING = "health_checking"
    SWITCHING = "switching"
    COMPLETED = "completed"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"


@dataclass
class PipelineResult:
    status: PipelineStatus
    signal: Optional[EvolutionSignal] = None
    decision: Optional[EvolutionDecision] = None
    code_change: Optional[CodeChange] = None
    validation: Optional[ValidationResult] = None
    patch_strategy: Optional[PatchStrategy] = None
    deploy_result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    started_at: str = ""
    completed_at: str = ""
    duration_seconds: float = 0.0


class EvolutionPipeline:
    """Full self-evolution pipeline orchestrator.

    Ties together all evolution components into a single coherent flow:
    1. Signal Detection → 2. Decision → 3. Code Generation →
    4. Validation → 5. Governor Approval → 6. Blue-Green Deploy →
    7. Health Check → 8. Switch or Rollback
    """

    def __init__(
        self,
        project_root: str,
        llm_client=None,
        llm_model: Optional[str] = None,
        deployer=None,
    ):
        self.project_root = Path(project_root)
        self.src_dir = self.project_root / "src"
        self.workspace_dir = self.project_root / "working"

        self.signal_detector = SignalDetector()
        self.decision_engine = EvolutionDecisionEngine()
        self.code_generator = EvolutionCodeGenerator(
            llm_client=llm_client, llm_model=llm_model
        )
        self.code_validator = CodeValidationSandbox(
            project_root=str(self.project_root)
        )
        self.governor = create_governor(workspace_dir=self.workspace_dir)
        self.config_evolver = ConfigEvolutionEngine(
            config_dir=str(self.workspace_dir)
        )
        self.deployer = deployer

        self._status = PipelineStatus.IDLE
        self._history: List[PipelineResult] = []
        self._current_result: Optional[PipelineResult] = None

    @property
    def status(self) -> PipelineStatus:
        return self._status

    async def evolve_from_signal(
        self,
        signal: EvolutionSignal,
        auto_apply: bool = True,
    ) -> PipelineResult:
        """Execute full evolution pipeline from a signal.

        Args:
            signal: The evolution signal that triggered this pipeline
            auto_apply: If True, automatically apply changes after validation

        Returns:
            PipelineResult with the outcome of the evolution
        """
        result = PipelineResult(
            status=PipelineStatus.IDLE,
            signal=signal,
            started_at=datetime.now().isoformat(),
        )
        start_time = time.time()
        self._current_result = result

        try:
            # Step 1: Decision
            self._status = PipelineStatus.DECIDING
            decision = self.decision_engine.evaluate_evolution_need(signal)
            result.decision = decision

            if not decision.should_evolve:
                result.status = PipelineStatus.FAILED
                result.error = f"Evolution rejected: {decision.reason}"
                return result

            logger.info(
                f"Evolution approved: strategy={decision.strategy.value}, "
                f"risk={decision.risk_level.value}, reason={decision.reason}"
            )

            # Step 2: Route by strategy
            if decision.strategy == EvolutionStrategy.CONFIG_OPTIMIZATION:
                return await self._evolve_config(signal, decision, result, start_time)

            if decision.strategy in (
                EvolutionStrategy.ERROR_FIX,
                EvolutionStrategy.CODE_REFACTOR,
            ):
                return await self._evolve_code(
                    signal, decision, result, start_time, auto_apply
                )

            if decision.strategy == EvolutionStrategy.SKILL_EVOLUTION:
                return await self._evolve_skill(
                    signal, decision, result, start_time
                )

            result.status = PipelineStatus.FAILED
            result.error = f"Unknown strategy: {decision.strategy}"
            return result

        except Exception as e:
            logger.error(f"Evolution pipeline failed: {e}", exc_info=True)
            result.status = PipelineStatus.FAILED
            result.error = str(e)
            return result

        finally:
            result.duration_seconds = time.time() - start_time
            result.completed_at = datetime.now().isoformat()
            self._history.append(result)
            if len(self._history) > 50:
                self._history = self._history[-50:]
            self._status = PipelineStatus.IDLE
            self._current_result = None

    async def evolve_from_prompt(
        self,
        prompt: str,
        file_path: Optional[str] = None,
        auto_apply: bool = True,
    ) -> PipelineResult:
        """Execute evolution from a manual prompt.

        Args:
            prompt: Description of what to improve
            file_path: Optional target file path
            auto_apply: If True, automatically apply changes

        Returns:
            PipelineResult with the outcome
        """
        signal = EvolutionSignal(
            signal_type=SignalType.CODE_SMELL,
            skill_name="manual",
            context=prompt,
            raw_text=prompt,
            severity=0.5,
            metadata={"target_file": file_path} if file_path else {},
        )

        return await self.evolve_from_signal(signal, auto_apply=auto_apply)

    async def _evolve_code(
        self,
        signal: EvolutionSignal,
        decision: EvolutionDecision,
        result: PipelineResult,
        start_time: float,
        auto_apply: bool,
    ) -> PipelineResult:
        """Execute code-level evolution (Scenario A)."""
        # Step 3: Read source code
        target_file = signal.metadata.get("target_file") or decision.target_file
        if not target_file:
            result.status = PipelineStatus.FAILED
            result.error = "No target file specified for code evolution"
            return result

        full_path = self.src_dir / target_file
        if not full_path.exists():
            full_path = self.project_root / target_file

        if not full_path.exists():
            result.status = PipelineStatus.FAILED
            result.error = f"Target file not found: {target_file}"
            return result

        original_code = full_path.read_text(encoding="utf-8")

        # Step 4: Governor check
        self._status = PipelineStatus.GOVERNING
        patch_request = self.governor.determine_patch_strategy(
            file_path=target_file,
        )
        result.patch_strategy = patch_request.strategy

        if patch_request.strategy == PatchStrategy.REJECTED:
            result.status = PipelineStatus.FAILED
            result.error = f"Governor rejected: {patch_request.reason}"
            return result

        if patch_request.strategy == PatchStrategy.REVIEW_REQUIRED:
            if not auto_apply:
                result.status = PipelineStatus.FAILED
                result.error = f"Governor requires review: {patch_request.reason}"
                return result
            logger.warning(
                f"Auto-applying review-required change: {patch_request.reason}"
            )

        # Step 5: Generate code
        self._status = PipelineStatus.GENERATING
        code_change = await self.code_generator.generate_improved_code(
            file_path=target_file,
            original_code=original_code,
            evolution_prompt=decision.suggested_prompt or signal.context,
            context=signal.metadata,
        )

        if not code_change:
            result.status = PipelineStatus.FAILED
            result.error = "Code generation failed or produced no changes"
            return result

        result.code_change = code_change
        logger.info(f"Code generated: {code_change.diff_summary}")

        # Step 6: Validate
        self._status = PipelineStatus.VALIDATING
        validation = await self.code_validator.validate(
            file_path=target_file,
            new_code=code_change.new_code,
            run_tests=True,
        )
        result.validation = validation

        if not validation.passed:
            result.status = PipelineStatus.FAILED
            result.error = f"Validation failed: {'; '.join(validation.errors)}"
            return result

        logger.info("Code validation passed")

        # Step 7: Apply or deploy
        if self.deployer and auto_apply:
            return await self._deploy_via_blue_green(
                target_file, code_change, result, start_time
            )

        # Direct file write (no blue-green)
        if auto_apply:
            backup_path = full_path.with_suffix(
                f".py.bak.{int(time.time())}"
            )
            shutil_copy(full_path, backup_path)

            full_path.write_text(code_change.new_code, encoding="utf-8")
            logger.info(f"Code applied to {target_file}")

            result.status = PipelineStatus.COMPLETED
            result.deploy_result = {
                "method": "direct_write",
                "file_path": target_file,
                "backup": str(backup_path),
            }
            return result

        result.status = PipelineStatus.COMPLETED
        result.deploy_result = {
            "method": "pending_approval",
            "file_path": target_file,
            "diff_summary": code_change.diff_summary,
        }
        return result

    async def _deploy_via_blue_green(
        self,
        target_file: str,
        code_change: CodeChange,
        result: PipelineResult,
        start_time: float,
    ) -> PipelineResult:
        """Deploy code change via blue-green deployment."""
        try:
            from ..code_bridge.blue_green_deploy import get_deployer

            deployer = self.deployer or (await get_deployer())

            self._status = PipelineStatus.DEPLOYING
            deploy_result = await deployer.evolve(
                code_changes={target_file: code_change.new_code},
                commit_message=code_change.commit_message,
            )

            result.deploy_result = deploy_result

            if deploy_result.get("success"):
                self._status = PipelineStatus.COMPLETED
                result.status = PipelineStatus.COMPLETED
                logger.info("Blue-green deployment successful")
            else:
                self._status = PipelineStatus.ROLLED_BACK
                result.status = PipelineStatus.ROLLED_BACK
                result.error = deploy_result.get("error", "Deployment failed, rolled back")
                logger.warning(f"Blue-green deployment failed, rolled back: {result.error}")

            return result

        except ImportError:
            logger.warning("Blue-green deployer not available, using direct write")
            full_path = self.src_dir / target_file
            if full_path.exists():
                full_path.write_text(code_change.new_code, encoding="utf-8")
                result.status = PipelineStatus.COMPLETED
                result.deploy_result = {"method": "direct_write_fallback"}
            else:
                result.status = PipelineStatus.FAILED
                result.error = "Neither blue-green deployer nor direct write available"
            return result

    async def _evolve_config(
        self,
        signal: EvolutionSignal,
        decision: EvolutionDecision,
        result: PipelineResult,
        start_time: float,
    ) -> PipelineResult:
        """Execute config-level evolution (Scenario B)."""
        self._status = PipelineStatus.GENERATING

        error_type = signal.metadata.get("error_type", signal.context)
        changes = self.config_evolver.optimize_for_error(
            error_type=error_type,
            context=signal.metadata,
        )

        if not changes:
            feedback = signal.metadata.get("feedback", signal.raw_text)
            rating = signal.metadata.get("rating", 3)
            changes = self.config_evolver.optimize_for_feedback(
                rating=rating, feedback=feedback
            )

        if changes:
            result.status = PipelineStatus.COMPLETED
            result.deploy_result = {
                "method": "config_evolution",
                "changes": [
                    {
                        "key": c.key,
                        "old_value": c.old_value,
                        "new_value": c.new_value,
                        "reason": c.reason,
                    }
                    for c in changes
                ],
            }
        else:
            result.status = PipelineStatus.FAILED
            result.error = "No config changes generated"

        return result

    async def _evolve_skill(
        self,
        signal: EvolutionSignal,
        decision: EvolutionDecision,
        result: PipelineResult,
        start_time: float,
    ) -> PipelineResult:
        """Execute skill-level evolution (Scenario B)."""
        from .manager import SkillEvolutionManager

        skills_dir = self.workspace_dir / "skills"
        skills_dir.mkdir(parents=True, exist_ok=True)

        manager = SkillEvolutionManager(
            skills_dir=str(skills_dir),
            workspace_dir=str(self.workspace_dir),
        )

        evolved = manager.scan_and_process(
            skill_name=signal.skill_name,
            tool_name=signal.metadata.get("tool_name"),
            tool_result=signal.raw_text if signal.signal_type in (
                SignalType.EXECUTION_FAILURE,
                SignalType.REPEATED_FAILURE,
            ) else None,
            user_message=signal.raw_text if signal.signal_type in (
                SignalType.USER_CORRECTION,
                SignalType.NEGATIVE_FEEDBACK,
            ) else None,
        )

        if evolved:
            result.status = PipelineStatus.COMPLETED
            result.deploy_result = {
                "method": "skill_evolution",
                "skill_name": signal.skill_name,
            }
        else:
            result.status = PipelineStatus.FAILED
            result.error = "Skill evolution produced no changes"

        return result

    async def rollback_last(self) -> bool:
        """Rollback the last evolution."""
        if not self._history:
            return False

        last = self._history[-1]
        if not last.code_change or not last.deploy_result:
            return False

        try:
            if self.deployer:
                from ..code_bridge.blue_green_deploy import get_deployer
                deployer = self.deployer or (await get_deployer())
                current = deployer.active_version
                target = "A" if current == "B" else "B"
                await deployer.switch_traffic(target)
                logger.info(f"Rolled back by switching to version {target}")
                return True

            backup_path = last.deploy_result.get("backup")
            if backup_path and Path(backup_path).exists():
                file_path = last.code_change.file_path
                full_path = self.src_dir / file_path
                if full_path.exists():
                    backup_content = Path(backup_path).read_text(encoding="utf-8")
                    full_path.write_text(backup_content, encoding="utf-8")
                    logger.info(f"Rolled back {file_path} from backup")
                    return True

        except Exception as e:
            logger.error(f"Rollback failed: {e}")

        return False

    def get_status(self) -> Dict[str, Any]:
        """Get current pipeline status."""
        return {
            "status": self._status.value,
            "current_evolution": (
                {
                    "signal_type": self._current_result.signal.signal_type.value
                    if self._current_result and self._current_result.signal
                    else None,
                    "started_at": self._current_result.started_at
                    if self._current_result
                    else None,
                }
                if self._current_result
                else None
            ),
            "history_count": len(self._history),
            "recent_evolutions": [
                {
                    "status": r.status.value,
                    "strategy": r.decision.strategy.value if r.decision else None,
                    "duration": r.duration_seconds,
                    "error": r.error,
                    "completed_at": r.completed_at,
                }
                for r in self._history[-5:]
            ],
        }


def shutil_copy(src: Path, dst: Path):
    """Copy file using shutil."""
    import shutil
    shutil.copy2(str(src), str(dst))


_pipeline: Optional[EvolutionPipeline] = None


async def get_evolution_pipeline(
    project_root: Optional[str] = None,
    llm_client=None,
    llm_model: Optional[str] = None,
) -> EvolutionPipeline:
    """Get or create the global evolution pipeline instance."""
    global _pipeline
    if _pipeline is None:
        root = project_root or str(Path.cwd())
        _pipeline = EvolutionPipeline(
            project_root=root,
            llm_client=llm_client,
            llm_model=llm_model,
        )
    return _pipeline
