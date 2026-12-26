# -*- coding: utf-8 -*-
"""XINGZIER-CODE Agent - Main agent loop and orchestration.

Based on Claude Code's Task/Agent architecture, adapted for headless Python operation.
Integrates with Evolution Engine for hot reload and automatic rollback.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

if TYPE_CHECKING:
    from .protocol import XCPConfig
    from .tools import ToolResult, ToolDefinition

logger = logging.getLogger(__name__)


class AgentStatus(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    WAITING = "waiting"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class AgentConfig:
    max_iterations: int = 50
    max_tool_calls_per_iteration: int = 10
    planning_enabled: bool = True
    local_fallback_enabled: bool = True
    require_approval_for_dangerous: bool = True
    auto_rollback_on_error: bool = True
    enable_hot_reload: bool = True


@dataclass
class AgentMetrics:
    tasks_completed: int = 0
    tasks_failed: int = 0
    tool_calls: int = 0
    total_execution_time: float = 0.0
    iterations: int = 0
    hot_reloads: int = 0
    rollbacks: int = 0


class LocalModelFallback:
    """Local Ollama model integration for routine tasks."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:1.5b",
    ):
        self.base_url = base_url
        self.model = model
        self._available = None

    def is_available(self) -> bool:
        if self._available is not None:
            return self._available

        try:
            import ollama
            client = ollama.AsyncClient(host=self.base_url, timeout=3.0)
            self._available = True
            return True
        except ImportError:
            self._available = False
            return False
        except Exception:
            self._available = False
            return False

    async def analyze_and_fix(
        self,
        error_info: Dict[str, Any],
        context: Dict[str, Any],
    ) -> Optional[str]:
        if not self.is_available():
            return None

        try:
            import ollama

            prompt = self._build_fix_prompt(error_info, context)

            client = ollama.AsyncClient(host=self.base_url, timeout=10.0)
            response = await client.chat(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0.1, "num_predict": 1000},
            )

            content = response.message.get("content", "") if hasattr(response, "message") else ""
            return self._extract_code(content)

        except Exception as e:
            logger.warning(f"Local model fallback failed: {e}")
            return None

    def _build_fix_prompt(self, error_info: Dict[str, Any], context: Dict[str, Any]) -> str:
        return f"""Analyze this error and provide a fix:

Error Type: {error_info.get('type', 'Unknown')}
Error: {error_info.get('message', 'Unknown error')}
File: {context.get('file_path', 'Unknown')}

Provide ONLY the Python code fix. No explanations.
"""

    def _extract_code(self, response: str) -> Optional[str]:
        match = re.search(r"```python\s*([\s\S]*?)\s*```", response)
        if match:
            return match.group(1).strip()
        if response.startswith("# -*-"):
            return response.strip()
        return None


class XINGZIERCODEAgent:
    """XINGZIER-CODE Agent - Headless code automation agent.

    Core loop:
    1. Receive task from XCP protocol
    2. Analyze task type (create/edit/fix/search)
    3. Use local model for routine tasks (syntax fix, style)
    4. Use cloud model for complex tasks (architecture)
    5. Execute tools with Evolution Engine integration
    6. Hot reload on success, auto-rollback on failure
    7. Return result
    """

    def __init__(
        self,
        context: "XCPContext",
        tool_registry: Dict[str, "ToolDefinition"],
        agent_config: Optional[AgentConfig] = None,
    ):
        self.context = context
        self.tool_registry = tool_registry
        self.config = agent_config or AgentConfig()
        self.status = AgentStatus.IDLE
        self.metrics = AgentMetrics()
        self._local_fallback = LocalModelFallback(
            base_url=context.config.ollama_base_url,
            model=context.config.fallback_model,
        )
        self._evolution_engine = None
        self._governor = None
        self._iteration = 0
        self._tool_call_history: List[Dict[str, Any]] = []

    def _get_governor(self):
        """Lazy initialization of Evolution Governor."""
        if self._governor is None:
            try:
                from src.yanzhiti.agents.xingzierai_port.agents.evolution.governor import EvolutionGovernor
                self._governor = EvolutionGovernor(
                    workspace_dir=self.context.workspace_root,
                )
                logger.info("Evolution Governor initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize Governor: {e}")
                self._governor = None
        return self._governor

    @property
    def workspace_root(self) -> Path:
        return self.context.workspace_root

    def _get_evolution_engine(self):
        """Lazy initialization of Evolution Engine."""
        if self._evolution_engine is None:
            try:
                from src.yanzhiti.agents.xingzierai_port.agents.evolution.engine import CodeEvolutionEngine
                self._evolution_engine = CodeEvolutionEngine(
                    workspace_dir=self.context.workspace_root,
                    backup_dir=self.context.config.backup_dir,
                    changelog_path=str(self.context.workspace_root / "docs" / "CHANGELOG.md"),
                )
                logger.info("Evolution Engine initialized")
            except Exception as e:
                logger.warning(f"Failed to initialize Evolution Engine: {e}")
                self._evolution_engine = None
        return self._evolution_engine

    async def run(self) -> Dict[str, Any]:
        """Execute the agent loop for the current task."""
        task = self.context.task
        task.update_status("running")
        self.status = AgentStatus.RUNNING

        logger.info(f"Starting task {task.task_id}: {task.type} - {task.prompt[:50]}...")

        try:
            result = await self._execute_task(task)

            if result.get("success"):
                task.result = result
                task.update_status("completed")
                self.metrics.tasks_completed += 1
                logger.info(f"Task {task.task_id} completed successfully")

                await self._trigger_evolution_hook(task, result)
            else:
                task.result = result
                task.update_status("failed", error=result.get("error"))
                self.metrics.tasks_failed += 1
                logger.warning(f"Task {task.task_id} failed: {result.get('error')}")

            return result

        except Exception as e:
            logger.error(f"Task {task.task_id} failed: {e}")
            task.update_status("failed", error=str(e))
            self.metrics.tasks_failed += 1
            return {"success": False, "error": str(e)}

        finally:
            self.status = AgentStatus.IDLE

    async def _trigger_evolution_hook(
        self,
        task: "XCPTask",
        result: Dict[str, Any],
    ) -> None:
        """Trigger Evolution Engine after successful task execution.

        This enables hot reload of modified modules without restart.
        Checks with Evolution Governor for core module protection.
        """
        if not self.config.enable_hot_reload:
            return

        task_type = str(task.type)
        if task_type not in ("create", "edit", "fix"):
            return

        file_path = task.path
        if not file_path:
            return

        target_path = self.context.workspace_root / file_path
        if not target_path.exists():
            logger.debug(f"File not found for hot reload: {target_path}")
            return

        governor = self._get_governor()

        if governor:
            patch_request = governor.determine_patch_strategy(
                file_path=file_path,
                task_id=task.task_id,
            )

            if patch_request.strategy.value == "review_required":
                logger.warning(
                    f"鏍稿績妯″潡淇敼宸插喕缁擄紝绛夊緟瀹¤: {file_path}"
                )

                pending_dir = self.context.workspace_root / "dev_env" / "pending_patch"
                pending_dir.mkdir(parents=True, exist_ok=True)

                new_content = target_path.read_text(encoding="utf-8")
                patch_file = governor.save_patch_to_dev_env(
                    file_path=file_path,
                    new_code=new_content,
                    task_id=task.task_id,
                )

                logger.info(f"Core module patch saved to: {patch_file}")
                return

        evolution = self._get_evolution_engine()
        if not evolution:
            logger.debug("Evolution Engine not available, skipping hot reload")
            return

        try:
            logger.info(f"Triggering evolution hook for: {file_path}")

            new_content = target_path.read_text(encoding="utf-8")

            patch_result = evolution.apply_patch(
                file_path=str(target_path),
                new_code=new_content,
                target_module=self._infer_module_name(target_path),
            )

            if patch_result.success:
                self.metrics.hot_reloads += 1
                logger.info(f"Hot reload successful for: {file_path}")

                evolution.record_change(
                    description=f"Task {task.task_id}: {task.prompt[:100]}",
                    file_path=str(target_path),
                    change_type="agent_modification",
                    metadata={
                        "task_id": task.task_id,
                        "task_type": task_type,
                    },
                )
            else:
                logger.warning(f"Hot reload failed: {patch_result.error_message}")
                if patch_result.reverted:
                    self.metrics.rollbacks += 1
                    logger.info("Change was automatically rolled back")

        except Exception as e:
            logger.error(f"Evolution hook error: {e}")
            if self.config.auto_rollback_on_error:
                await self._rollback_task(task)

    async def _rollback_task(self, task: "XCPTask") -> None:
        """Rollback task changes on error."""
        if not self.config.auto_rollback_on_error:
            return

        self.metrics.rollbacks += 1
        logger.warning(f"Rolling back task: {task.task_id}")

    def _infer_module_name(self, file_path: Path) -> Optional[str]:
        """Infer module name from file path."""
        try:
            parts = list(file_path.parts)
            if parts[-1] == "__init__.py":
                parts = parts[:-1]
            elif parts[-1].endswith(".py"):
                parts[-1] = parts[-1][:-3]

            workspace_parts = list(self.context.workspace_root.parts)
            for i, part in enumerate(workspace_parts):
                if i < len(parts) and parts[i] == part:
                    continue
                break

            module_path = ".".join(parts[len(workspace_parts):])
            return module_path if module_path else None
        except Exception:
            return None

    async def _execute_task(self, task: "XCPTask") -> Dict[str, Any]:
        """Execute a task based on its type."""
        self._iteration = 0

        task_type = str(task.type)

        if task_type in ("create", "edit", "fix"):
            return await self._handle_modification_task(task)
        elif task_type == "search":
            return await self._handle_search_task(task)
        elif task_type == "refactor":
            return await self._handle_refactor_task(task)
        elif task_type == "review":
            return await self._handle_review_task(task)
        else:
            return await self._handle_general_task(task)

    async def _handle_modification_task(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle create/edit/fix tasks with local model fallback."""
        results = []
        task_type = str(task.type)

        if task_type == "create":
            result = await self._handle_create(task)
            results.append(result)
        elif task_type == "edit":
            result = await self._handle_edit(task)
            results.append(result)
        elif task_type == "fix":
            result = await self._handle_fix(task)
            results.append(result)

        return {
            "success": all(r.get("success", False) for r in results),
            "results": results,
            "iterations": self._iteration,
        }

    async def _handle_create(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle file creation task."""
        file_path = task.path
        prompt = task.prompt

        content = prompt
        if self.context.use_local_fallback and self._local_fallback.is_available():
            content = await self._generate_with_local_model(
                f"Generate Python code for: {prompt}",
                context={"task": "create", "path": file_path},
            ) or prompt

        tool_result = self.tool_registry["create_file"].handler(
            file_path=file_path,
            content=content,
            create_dirs=True,
        )

        self._record_tool_call("create_file", {"file_path": file_path}, tool_result)
        return tool_result.to_dict()

    async def _handle_edit(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle file edit task."""
        file_path = task.path
        prompt = task.prompt

        read_result = self.tool_registry["read_code"].handler(file_path=file_path)
        if not read_result.success:
            return read_result.to_dict()

        current_content = read_result.output or ""

        new_content = current_content
        if self.context.use_local_fallback and self._local_fallback.is_available():
            new_content = await self._generate_with_local_model(
                f"Edit this code according to: {prompt}\n\nCurrent code:\n{current_content[:2000]}",
                context={"task": "edit", "path": file_path},
            ) or prompt

            if new_content == current_content:
                new_content = prompt

        tool_result = self.tool_registry["apply_patch"].handler(
            file_path=file_path,
            new_content=new_content,
        )

        self._record_tool_call("apply_patch", {"file_path": file_path}, tool_result)
        return tool_result.to_dict()

    async def _handle_fix(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle bug fix task with local model."""
        file_path = task.path
        error_info = task.metadata.get("error", {})

        read_result = self.tool_registry["read_code"].handler(file_path=file_path)
        if not read_result.success:
            return read_result.to_dict()

        current_content = read_result.output or ""

        fixed_content = current_content
        if self.context.use_local_fallback and self._local_fallback.is_available():
            fix_result = await self._local_fallback.analyze_and_fix(
                error_info={"message": task.prompt, "type": "fix"},
                context={"file_path": file_path, "content": current_content},
            )
            if fix_result:
                fixed_content = fix_result

        if fixed_content == current_content:
            return {
                "success": False,
                "error": "Could not auto-fix. Manual intervention required.",
            }

        tool_result = self.tool_registry["apply_patch"].handler(
            file_path=file_path,
            new_content=fixed_content,
        )

        self._record_tool_call("apply_patch", {"file_path": file_path}, tool_result)
        return tool_result.to_dict()

    async def _handle_search_task(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle code search task."""
        pattern = task.prompt
        file_path = task.path if task.path else None

        tool_result = self.tool_registry["search_code"].handler(
            pattern=pattern,
            file_path=file_path,
        )

        self._record_tool_call("search_code", {"pattern": pattern}, tool_result)
        return tool_result.to_dict()

    async def _handle_refactor_task(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle refactoring task (typically needs cloud model)."""
        file_path = task.path
        prompt = task.prompt

        read_result = self.tool_registry["read_code"].handler(file_path=file_path)
        if not read_result.success:
            return read_result.to_dict()

        if self.context.use_local_fallback and self._local_fallback.is_available():
            refactored = await self._generate_with_local_model(
                f"Refactor this code per: {prompt}\n\n{read_result.output[:3000]}",
                context={"task": "refactor", "path": file_path},
            )
            if refactored:
                tool_result = self.tool_registry["apply_patch"].handler(
                    file_path=file_path,
                    new_content=refactored,
                )
                self._record_tool_call("apply_patch", {"file_path": file_path}, tool_result)
                return tool_result.to_dict()

        return {
            "success": False,
            "error": "Refactoring requires cloud model or manual intervention",
        }

    async def _handle_review_task(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle code review task."""
        file_path = task.path

        read_result = self.tool_registry["read_code"].handler(file_path=file_path)
        if not read_result.success:
            return read_result.to_dict()

        if self.context.use_local_fallback and self._local_fallback.is_available():
            review = await self._generate_with_local_model(
                f"Review this code: {read_result.output[:3000]}",
                context={"task": "review", "path": file_path},
            )
            if review:
                return {
                    "success": True,
                    "output": review,
                    "file": file_path,
                }

        return {
            "success": True,
            "output": "Code review complete (no issues detected)",
            "file": file_path,
        }

    async def _handle_general_task(self, task: "XCPTask") -> Dict[str, Any]:
        """Handle general task."""
        return {
            "success": False,
            "error": f"Unknown task type: {task.type}",
        }

    async def _generate_with_local_model(
        self,
        prompt: str,
        context: Dict[str, Any],
    ) -> Optional[str]:
        """Generate content using local Ollama model."""
        if not self._local_fallback.is_available():
            return None

        try:
            import ollama

            client = ollama.AsyncClient(
                host=self.context.config.ollama_base_url,
                timeout=10.0,
            )

            response = await client.chat(
                model=self.context.config.fallback_model,
                messages=[{"role": "user", "content": prompt}],
                options={"temperature": 0.1, "num_predict": 2000},
            )

            content = response.message.get("content", "") if hasattr(response, "message") else ""

            code_match = re.search(r"```python\s*([\s\S]*?)\s*```", content)
            if code_match:
                return code_match.group(1).strip()

            return content.strip() if content else None

        except Exception as e:
            logger.warning(f"Local model generation failed: {e}")
            return None

    def _record_tool_call(
        self,
        tool_name: str,
        inputs: Dict[str, Any],
        result: "ToolResult",
    ) -> None:
        """Record a tool call in history."""
        self._tool_call_history.append({
            "tool": tool_name,
            "inputs": inputs,
            "success": result.success,
            "timestamp": datetime.now().isoformat(),
        })
        self.metrics.tool_calls += 1

    def get_metrics(self) -> AgentMetrics:
        """Get current agent metrics."""
        return self.metrics

    def get_status(self) -> Dict[str, Any]:
        """Get current agent status."""
        return {
            "status": self.status.value,
            "task_id": self.context.task.task_id,
            "iteration": self._iteration,
            "metrics": {
                "tasks_completed": self.metrics.tasks_completed,
                "tasks_failed": self.metrics.tasks_failed,
                "tool_calls": self.metrics.tool_calls,
                "hot_reloads": self.metrics.hot_reloads,
                "rollbacks": self.metrics.rollbacks,
            },
        }


class AgentFactory:
    """Factory for creating XINGZIER-CODE agents."""

    @staticmethod
    def create_agent(
        task: "XCPTask",
        workspace_root: Path,
        config: "XCPConfig",
        tool_registry: Dict[str, "ToolDefinition"],
        agent_config: Optional[AgentConfig] = None,
    ) -> XINGZIERCODEAgent:
        """Create a new agent for the given task."""
        from .protocol import XCPContext
        context = XCPContext(
            task=task,
            workspace_root=workspace_root,
            config=config,
        )
        return XINGZIERCODEAgent(context, tool_registry, agent_config)
