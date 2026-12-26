# -*- coding: utf-8 -*-
"""Yanzhiti Self-Evolution Engine.

This module implements a continuous self-evolution loop for the Yanzhiti system
using local LLM (LM Studio) for reasoning, planning, and code generation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, List, Dict, AsyncIterator

from yanzhiticore.model import LMStudioChatModel
from yanzhiticore.credential import LMStudioCredential
from yanzhiticore.message import UserMsg, AssistantMsg, SystemMsg, TextBlock
from yanzhiticore.tool import ToolChoice, ToolBase
from yanzhiticore.evolution.validation import ValidationExecutor
from yanzhiticore._logging import logger

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

EVOLUTION_LOG_DIR = Path(os.getenv("YANZHITI_EVOLUTION_LOG", "./evolution_logs"))
EVOLUTION_LOG_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_MODEL = "huihui-qwythos-9b-claude-mythos-5-1m-abliterated"
EVOLUTION_INTERVAL = int(os.getenv("YANZHITI_EVOLUTION_INTERVAL", "300"))  # 5 minutes
MAX_ITERATIONS = int(os.getenv("YANZHITI_MAX_ITERATIONS", "0"))  # 0 = infinite

# ---------------------------------------------------------------------------
# Data Classes
# ---------------------------------------------------------------------------


@dataclass
class EvolutionTask:
    """A single evolution task."""

    id: str
    type: str  # "analyze", "plan", "implement", "test", "review"
    description: str
    context: Dict[str, Any] = field(default_factory=dict)
    priority: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = "pending"  # pending, running, completed, failed
    result: Optional[Any] = None
    error: Optional[str] = None


@dataclass
class EvolutionCycle:
    """A complete evolution cycle."""

    id: str
    started_at: datetime
    completed_at: Optional[datetime] = None
    tasks: List[EvolutionTask] = field(default_factory=list)
    summary: str = ""
    success: bool = False
    metrics: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SystemState:
    """Current system state for evolution awareness."""

    codebase_summary: str = ""
    recent_changes: List[str] = field(default_factory=list)
    open_issues: List[str] = field(default_factory=list)
    performance_metrics: Dict[str, Any] = field(default_factory=dict)
    evolution_history: List[EvolutionCycle] = field(default_factory=list)
    last_cycle_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Evolution Prompts
# ---------------------------------------------------------------------------

SYSTEM_PROMPT = """你是衍智体的自我进化引擎。你的任务是持续分析、规划并改进系统。

核心原则：
1. 渐进式改进 - 小步快跑，每次只做一个可验证的改进
2. 可观测性 - 每次变更必须有明确的指标和验证方式
3. 安全第一 - 任何破坏性变更必须有回滚机制
4. 知识累积 - 将学到的模式沉淀为可复用的组件

你拥有的能力：
- 代码分析与重构
- 架构设计与优化
- 测试用例生成
- 性能瓶颈识别
- 文档同步更新

输出格式：JSON，包含 action(动作类型), target(目标), reasoning(推理), code_changes(代码变更列表)"""


ANALYZE_PROMPT = """分析当前系统状态，识别改进机会。

系统状态：
{system_state}

请输出 JSON 格式：
{{
  "improvement_opportunities": [
    {{
      "type": "performance|architecture|code_quality|test_coverage|documentation|feature",
      "title": "简短标题",
      "description": "详细描述",
      "priority": 1-10,
      "estimated_effort": "small|medium|large",
      "affected_files": ["文件路径列表"],
      "success_criteria": "如何验证改进成功"
    }}
  ],
  "summary": "整体分析总结"
}}"""


PLAN_PROMPT = """为选定的改进机会制定详细执行计划。

改进机会：
{opportunity}

当前相关代码上下文：
{code_context}

请输出 JSON 格式：
{{
  "plan": [
    {{
      "step": 1,
      "action": "create_file|modify_file|delete_file|run_test|update_doc",
      "target": "文件路径",
      "description": "步骤描述",
      "code": "如果是代码变更，提供完整的新代码内容",
      "validation": "如何验证此步骤成功"
    }}
  ],
  "rollback_plan": "如果失败如何回滚",
  "risk_level": "low|medium|high"
}}"""


IMPLEMENT_PROMPT = """执行计划中的一个步骤。

步骤详情：
{step}

当前文件内容（如果存在）：
{current_content}

请输出 JSON 格式：
{{
  "success": true|false,
  "new_content": "新的文件完整内容",
  "diff_summary": "变更摘要",
  "error": "如果失败，错误信息"
}}"""


REVIEW_PROMPT = """审查本次进化周期的结果。

本周期任务：
{tasks}

执行结果：
{results}

系统指标变化：
{metrics_before} -> {metrics_after}

请输出 JSON 格式：
{{
  "overall_success": true|false,
  "completed_tasks": ["任务ID列表"],
  "failed_tasks": ["任务ID列表"],
  "lessons_learned": ["学到的经验"],
  "next_cycle_focus": "下一轮重点关注方向",
  "knowledge_extracted": {{
    "patterns": ["可复用的模式"],
    "anti_patterns": ["避免的反模式"],
    "best_practices": ["最佳实践"]
  }}
}}"""

# ---------------------------------------------------------------------------
# Evolution Engine
# ---------------------------------------------------------------------------


class EvolutionEngine:
    """Self-evolution engine for Yanzhiti."""

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        base_url: str = "http://localhost:1234/v1",
        api_key: str = "lm-studio",
        evolution_interval: int = EVOLUTION_INTERVAL,
        max_iterations: int = MAX_ITERATIONS,
        log_dir: Path = EVOLUTION_LOG_DIR,
    ):
        self.model_name = model_name
        self.evolution_interval = evolution_interval
        self.max_iterations = max_iterations
        self.log_dir = log_dir

        # Initialize LM Studio model
        credential = LMStudioCredential(
            base_url=base_url,
            api_key=api_key,
        )
        self.model = LMStudioChatModel(
            credential=credential,
            model=model_name,
            stream=False,
            max_retries=3,
        )

        # State
        self.state = SystemState()
        self.current_cycle: Optional[EvolutionCycle] = None
        self.iteration = 0
        self._running = False
        self._shutdown_event = asyncio.Event()

        # Validation executor
        self.validator = ValidationExecutor(project_root=Path.cwd())

        # Callbacks
        self.on_cycle_start: Optional[Callable[[EvolutionCycle], None]] = None
        self.on_cycle_complete: Optional[Callable[[EvolutionCycle], None]] = None
        self.on_task_complete: Optional[Callable[[EvolutionTask], None]] = None

    async def _call_model(self, messages: List[Any]) -> str:
        """Call the model and return text response."""
        response = await self.model(messages, stream=False)
        # With stream=False, model returns a ChatResponse directly
        if hasattr(response, "content") and response.content:
            for block in response.content:
                if hasattr(block, "text") and block.text:
                    return block.text
        return str(response) if response else ""

    async def _call_model_json(self, messages: List[Any]) -> Dict[str, Any]:
        """Call model and parse JSON response."""
        text = await self._call_model(messages)
        try:
            # Extract JSON from response
            start = text.find("{")
            end = text.rfind("}") + 1
            if start >= 0 and end > start:
                json_text = text[start:end]
                return json.loads(json_text)
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse JSON from model: {e}")
            logger.debug(f"Raw response: {text[:500]}")
        return {}

    async def analyze_system(self) -> Dict[str, Any]:
        """Analyze current system state for improvement opportunities."""
        # Gather system state
        system_state = await self._gather_system_state()

        messages = [
            SystemMsg(name="system", content=[TextBlock(text=SYSTEM_PROMPT)]),
            UserMsg(name="user", content=[TextBlock(text=ANALYZE_PROMPT.format(
                system_state=json.dumps(system_state, ensure_ascii=False, indent=2)
            ))]),
        ]

        return await self._call_model_json(messages)

    async def create_plan(self, opportunity: Dict[str, Any]) -> Dict[str, Any]:
        """Create detailed execution plan for an improvement opportunity."""
        # Get relevant code context
        code_context = await self._get_code_context(opportunity.get("affected_files", []))

        messages = [
            SystemMsg(name="system", content=[TextBlock(text=SYSTEM_PROMPT)]),
            UserMsg(name="user", content=[TextBlock(text=PLAN_PROMPT.format(
                opportunity=json.dumps(opportunity, ensure_ascii=False, indent=2),
                code_context=code_context
            ))]),
        ]

        return await self._call_model_json(messages)

    async def execute_step(self, step: Dict[str, Any], current_content: str = "") -> Dict[str, Any]:
        """Execute a single plan step."""
        messages = [
            SystemMsg(name="system", content=[TextBlock(text=SYSTEM_PROMPT)]),
            UserMsg(name="user", content=[TextBlock(text=IMPLEMENT_PROMPT.format(
                step=json.dumps(step, ensure_ascii=False, indent=2),
                current_content=current_content
            ))]),
        ]

        return await self._call_model_json(messages)

    async def review_cycle(self, cycle: EvolutionCycle) -> Dict[str, Any]:
        """Review a completed evolution cycle."""
        tasks_json = json.dumps([
            {"id": t.id, "type": t.type, "description": t.description, "status": t.status, "result": str(t.result)[:200]}
            for t in cycle.tasks
        ], ensure_ascii=False, indent=2)

        results_json = json.dumps({
            t.id: {"status": t.status, "result": str(t.result)[:500], "error": t.error}
            for t in cycle.tasks
        }, ensure_ascii=False, indent=2)

        messages = [
            SystemMsg(name="system", content=[TextBlock(text=SYSTEM_PROMPT)]),
            UserMsg(name="user", content=[TextBlock(text=REVIEW_PROMPT.format(
                tasks=tasks_json,
                results=results_json,
                metrics_before=json.dumps(cycle.metrics.get("before", {}), ensure_ascii=False),
                metrics_after=json.dumps(cycle.metrics.get("after", {}), ensure_ascii=False),
            ))]),
        ]

        return await self._call_model_json(messages)

    async def _gather_system_state(self) -> Dict[str, Any]:
        """Gather current system state."""
        # This is a simplified version - in production, you'd scan the actual codebase
        return {
            "project_root": str(Path.cwd()),
            "python_files": len(list(Path.cwd().rglob("*.py"))),
            "recent_changes": self.state.recent_changes[-10:],
            "open_issues": self.state.open_issues,
            "performance_metrics": self.state.performance_metrics,
            "last_cycle": self.state.last_cycle_id,
            "evolution_history_count": len(self.state.evolution_history),
        }

    async def _get_code_context(self, file_paths: List[str]) -> str:
        """Get code context for relevant files."""
        context_parts = []
        for path_str in file_paths:
            path = Path(path_str)
            if path.exists() and path.is_file():
                try:
                    content = path.read_text(encoding="utf-8")
                    context_parts.append(f"=== {path_str} ===\n{content[:3000]}")
                except Exception as e:
                    context_parts.append(f"=== {path_str} === (error reading: {e})")
        return "\n\n".join(context_parts) if context_parts else "无相关文件内容"

    def _create_task(self, task_type: str, description: str, context: Dict[str, Any] = None, priority: int = 0) -> EvolutionTask:
        """Create a new evolution task."""
        return EvolutionTask(
            id=str(uuid.uuid4())[:8],
            type=task_type,
            description=description,
            context=context or {},
            priority=priority,
        )

    async def run_cycle(self) -> EvolutionCycle:
        """Run a single evolution cycle."""
        cycle_id = str(uuid.uuid4())[:8]
        cycle = EvolutionCycle(
            id=cycle_id,
            started_at=datetime.now(timezone.utc),
        )
        self.current_cycle = cycle

        logger.info(f"🔄 Starting evolution cycle {cycle_id}")

        if self.on_cycle_start:
            self.on_cycle_start(cycle)

        try:
            # Phase 1: Analyze
            logger.info("📊 Phase 1: Analyzing system...")
            analyze_task = self._create_task("analyze", "Analyze system for improvement opportunities", priority=10)
            cycle.tasks.append(analyze_task)

            analysis = await self.analyze_system()
            analyze_task.status = "completed"
            analyze_task.result = analysis

            opportunities = analysis.get("improvement_opportunities", [])
            logger.info(f"Found {len(opportunities)} improvement opportunities")

            if not opportunities:
                logger.info("No improvement opportunities found, cycle complete")
                cycle.completed_at = datetime.now(timezone.utc)
                cycle.success = True
                cycle.summary = analysis.get("summary", "No improvements needed")
                return cycle

            # Sort by priority
            opportunities.sort(key=lambda x: x.get("priority", 0), reverse=True)

            # Phase 2: Plan & Execute top opportunity
            top_opportunity = opportunities[0]
            logger.info(f"🎯 Selected: {top_opportunity['title']} (priority: {top_opportunity.get('priority', 0)})")

            plan_task = self._create_task("plan", f"Plan for: {top_opportunity['title']}", {"opportunity": top_opportunity}, priority=9)
            cycle.tasks.append(plan_task)

            plan = await self.create_plan(top_opportunity)
            plan_task.status = "completed"
            plan_task.result = plan

            plan_steps = plan.get("plan", [])
            logger.info(f"Plan has {len(plan_steps)} steps")

            # Phase 3: Execute steps
            for i, step in enumerate(plan_steps):
                step_task = self._create_task(
                    "implement",
                    f"Step {step.get('step', i+1)}: {step.get('description', '')}",
                    {"step": step, "opportunity": top_opportunity},
                    priority=8 - i
                )
                cycle.tasks.append(step_task)

                logger.info(f"⚙️ Executing step {step.get('step', i+1)}: {step.get('action')} {step.get('target', '')}")

                # Get current file content
                target_file = step.get("target", "")
                current_content = ""
                if target_file and Path(target_file).exists():
                    current_content = Path(target_file).read_text(encoding="utf-8")

                result = await self.execute_step(step, current_content)
                step_task.status = "completed" if result.get("success") else "failed"
                step_task.result = result

                if not result.get("success"):
                    logger.error(f"Step failed: {result.get('error')}")
                    step_task.error = result.get("error")
                    break

                # Apply the change
                if step.get("action") in ("create_file", "modify_file") and result.get("new_content"):
                    target_path = Path(target_file)
                    target_path.parent.mkdir(parents=True, exist_ok=True)
                    target_path.write_text(result["new_content"], encoding="utf-8")
                    logger.info(f"✅ Applied changes to {target_file}")

                # Run validation if specified
                if step.get("validation"):
                    logger.info(f"🔍 Running validation: {step['validation']}")
                    val_result = await self.validator.run_validation(step["validation"], target_file)
                    step_task.result = step_task.result or {}
                    step_task.result["validation"] = {
                        "success": val_result.success,
                        "command": val_result.command,
                        "stdout": val_result.stdout[:2000] if val_result.stdout else "",
                        "stderr": val_result.stderr[:2000] if val_result.stderr else "",
                        "duration": val_result.duration_seconds,
                    }
                    if not val_result.success:
                        logger.error(f"❌ Validation failed: {val_result.stderr[:500]}")
                        step_task.status = "failed"
                        step_task.error = f"Validation failed: {val_result.stderr[:500]}"
                        break
                    else:
                        logger.info(f"✅ Validation passed ({val_result.duration_seconds:.1f}s)")

                if self.on_task_complete:
                    self.on_task_complete(step_task)

            # Phase 4: Review
            logger.info("📝 Phase 4: Reviewing cycle...")
            review_task = self._create_task("review", "Review cycle results", priority=5)
            cycle.tasks.append(review_task)

            # Capture metrics after
            cycle.metrics["after"] = await self._gather_system_state()

            review = await self.review_cycle(cycle)
            review_task.status = "completed"
            review_task.result = review

            cycle.summary = review.get("next_cycle_focus", "Cycle completed")
            cycle.success = review.get("overall_success", False)

            # Update state
            self.state.evolution_history.append(cycle)
            self.state.last_cycle_id = cycle_id
            if len(self.state.evolution_history) > 100:
                self.state.evolution_history = self.state.evolution_history[-100:]

        except Exception as e:
            logger.exception(f"Evolution cycle {cycle_id} failed")
            cycle.success = False
            cycle.summary = f"Cycle failed: {e}"

        finally:
            cycle.completed_at = datetime.now(timezone.utc)
            self._log_cycle(cycle)

            if self.on_cycle_complete:
                self.on_cycle_complete(cycle)

        return cycle

    def _log_cycle(self, cycle: EvolutionCycle) -> None:
        """Log cycle to file."""
        log_file = self.log_dir / f"evolution_{datetime.now().strftime('%Y%m%d')}.jsonl"
        log_entry = {
            "cycle_id": cycle.id,
            "started_at": cycle.started_at.isoformat(),
            "completed_at": cycle.completed_at.isoformat() if cycle.completed_at else None,
            "success": cycle.success,
            "summary": cycle.summary,
            "task_count": len(cycle.tasks),
            "completed_tasks": sum(1 for t in cycle.tasks if t.status == "completed"),
            "failed_tasks": sum(1 for t in cycle.tasks if t.status == "failed"),
            "metrics": cycle.metrics,
        }
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

    async def run_continuous(self) -> None:
        """Run continuous evolution loop."""
        self._running = True
        logger.info(f"🚀 Starting continuous evolution (interval: {self.evolution_interval}s, max_iterations: {self.max_iterations or '∞'})")

        # Setup signal handlers
        loop = asyncio.get_event_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._shutdown)
            except NotImplementedError:
                pass  # Windows

        while self._running and not self._shutdown_event.is_set():
            self.iteration += 1

            if self.max_iterations > 0 and self.iteration > self.max_iterations:
                logger.info(f"Reached max iterations ({self.max_iterations}), stopping")
                break

            logger.info(f"\n{'='*60}")
            logger.info(f"🧬 Evolution Iteration {self.iteration}")
            logger.info(f"{'='*60}")

            try:
                cycle = await self.run_cycle()
                logger.info(f"✅ Cycle {cycle.id} {'succeeded' if cycle.success else 'failed'}: {cycle.summary}")
            except Exception as e:
                logger.exception(f"❌ Iteration {self.iteration} failed")

            if not self._running or self._shutdown_event.is_set():
                break

            logger.info(f"⏳ Waiting {self.evolution_interval}s until next cycle...")
            try:
                await asyncio.wait_for(self._shutdown_event.wait(), timeout=self.evolution_interval)
            except asyncio.TimeoutError:
                continue  # Normal timeout, continue to next iteration

        logger.info("🛑 Evolution engine stopped")

    def _shutdown(self) -> None:
        """Signal shutdown."""
        logger.info("Shutdown signal received")
        self._running = False
        self._shutdown_event.set()

    def stop(self) -> None:
        """Stop the evolution engine."""
        self._shutdown()


# ---------------------------------------------------------------------------
# Convenience Functions
# ---------------------------------------------------------------------------


async def run_single_evolution(
    model_name: str = DEFAULT_MODEL,
    base_url: str = "http://localhost:1234/v1",
) -> EvolutionCycle:
    """Run a single evolution cycle and return the result."""
    engine = EvolutionEngine(model_name=model_name, base_url=base_url, max_iterations=1)
    return await engine.run_cycle()


async def run_continuous_evolution(
    model_name: str = DEFAULT_MODEL,
    base_url: str = "http://localhost:1234/v1",
    interval: int = EVOLUTION_INTERVAL,
    max_iterations: int = MAX_ITERATIONS,
) -> None:
    """Run continuous evolution until stopped."""
    engine = EvolutionEngine(
        model_name=model_name,
        base_url=base_url,
        evolution_interval=interval,
        max_iterations=max_iterations,
    )
    await engine.run_continuous()


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------


async def main():
    """Main entry point for evolution engine."""
    import argparse

    parser = argparse.ArgumentParser(description="Yanzhiti Self-Evolution Engine")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Model name in LM Studio")
    parser.add_argument("--url", default="http://localhost:1234/v1", help="LM Studio base URL")
    parser.add_argument("--interval", type=int, default=EVOLUTION_INTERVAL, help="Interval between cycles (seconds)")
    parser.add_argument("--max-iterations", type=int, default=MAX_ITERATIONS, help="Max iterations (0 = infinite)")
    parser.add_argument("--single", action="store_true", help="Run single cycle only")
    parser.add_argument("--log-dir", default=str(EVOLUTION_LOG_DIR), help="Log directory")

    args = parser.parse_args()

    if args.single:
        cycle = await run_single_evolution(args.model, args.url)
        print(f"\nCycle {cycle.id}: {'✅ Success' if cycle.success else '❌ Failed'}")
        print(f"Summary: {cycle.summary}")
        print(f"Tasks: {len(cycle.tasks)}")
    else:
        await run_continuous_evolution(
            model_name=args.model,
            base_url=args.url,
            interval=args.interval,
            max_iterations=args.max_iterations,
        )


if __name__ == "__main__":
    asyncio.run(main())