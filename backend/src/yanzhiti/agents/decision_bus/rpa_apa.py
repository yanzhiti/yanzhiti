# -*- coding: utf-8 -*-
"""P1b RPA→APA 跃迁模块。

核心组件：
  - RiskLevel: 风险等级枚举 (LOW / MEDIUM / HIGH / CRITICAL)
  - RPAAction: RPA 动作定义（含安全元数据）
  - RPAActionRegistry: RPA 动作注册表（安全分类+审批流）
  - RPAExecutor: RPA 动作执行体（MCP 工具封装+安全护栏）
  - APASupervisor: APA 适配器（自愈重试+感知记录+自适应路由）
"""
from __future__ import annotations

import asyncio
import enum
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


# =========================================================================
# RiskLevel —— 风险等级枚举
# =========================================================================
class RiskLevel(enum.Enum):
    """RPA 动作风险等级。

    LOW:      无副作用（如浏览网页、截图）
    MEDIUM:   轻微副作用（如填写表单、点击按钮）
    HIGH:     显著副作用（如执行终端命令、删除文件）
    CRITICAL: 不可逆操作（如部署上线、数据库迁移）
    """

    LOW = 0
    MEDIUM = 1
    HIGH = 2
    CRITICAL = 3

    def __lt__(self, other: "RiskLevel") -> bool:
        if not isinstance(other, RiskLevel):
            return NotImplemented
        return self.value < other.value

    def __le__(self, other: "RiskLevel") -> bool:
        if not isinstance(other, RiskLevel):
            return NotImplemented
        return self.value <= other.value

    def __gt__(self, other: "RiskLevel") -> bool:
        if not isinstance(other, RiskLevel):
            return NotImplemented
        return self.value > other.value

    def __ge__(self, other: "RiskLevel") -> bool:
        if not isinstance(other, RiskLevel):
            return NotImplemented
        return self.value >= other.value


# 风险等级 → 审批阈值的映射
_APPROVAL_THRESHOLD = RiskLevel.HIGH


# =========================================================================
# RPAAction —— RPA 动作定义
# =========================================================================
@dataclass
class RPAAction:
    """RPA 动作定义。

    Attributes:
        name: 动作名称（唯一标识）
        category: 动作类别（browser/terminal/file/deploy 等）
        risk_level: 风险等级
        description: 动作描述
        parameters: 参数定义（可选，JSON Schema 风格）
        requires_approval: 是否需要人工审批（None 表示按 risk_level 自动判定）
    """

    name: str
    category: str
    risk_level: RiskLevel
    description: str = ""
    parameters: Optional[Dict[str, Any]] = None
    requires_approval: Optional[bool] = None

    @property
    def needs_approval(self) -> bool:
        """判断是否需要审批：优先使用显式 requires_approval，否则按风险等级。"""
        if self.requires_approval is not None:
            return self.requires_approval
        return self.risk_level >= _APPROVAL_THRESHOLD

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RPAAction":
        """从字典创建 RPAAction（risk_level 支持字符串）。"""
        risk = data.get("risk_level", "low")
        if isinstance(risk, str):
            risk = RiskLevel[risk.upper()]
        return cls(
            name=data["name"],
            category=data["category"],
            risk_level=risk,
            description=data.get("description", ""),
            parameters=data.get("parameters"),
            requires_approval=data.get("requires_approval"),
        )


# =========================================================================
# RPAActionRegistry —— RPA 动作注册表
# =========================================================================
class RPAActionRegistryError(Exception):
    """RPA 动作注册表错误。"""
    pass


class RPAActionRegistry:
    """RPA 动作注册表 —— 安全元数据+审批流。

    - register / unregister / get: 动作 CRUD
    - list_by_category / list_by_risk_level / list_all: 查询
    - check_approval_required: 审批检查
    - with_defaults: 内置默认动作集（browser/terminal/file）
    """

    def __init__(self) -> None:
        self._actions: Dict[str, RPAAction] = {}

    def register(self, action: RPAAction) -> None:
        """注册 RPA 动作。"""
        self._actions[action.name] = action

    def unregister(self, name: str) -> None:
        """取消注册动作。"""
        if name not in self._actions:
            raise RPAActionRegistryError(f"Action '{name}' not found")
        del self._actions[name]

    def get(self, name: str) -> RPAAction:
        """获取已注册动作，不存在则抛出 RPAActionRegistryError。"""
        if name not in self._actions:
            raise RPAActionRegistryError(f"Action '{name}' not found")
        return self._actions[name]

    def list_by_category(self, category: str) -> List[RPAAction]:
        """按类别列出动作。"""
        return [a for a in self._actions.values() if a.category == category]

    def list_by_risk_level(self, risk_level: RiskLevel) -> List[RPAAction]:
        """按风险等级列出动作。"""
        return [a for a in self._actions.values() if a.risk_level == risk_level]

    def list_all(self) -> List[RPAAction]:
        """列出所有已注册动作。"""
        return list(self._actions.values())

    def check_approval_required(self, name: str) -> bool:
        """检查指定动作是否需要审批。"""
        action = self.get(name)
        return action.needs_approval

    @classmethod
    def with_defaults(cls) -> "RPAActionRegistry":
        """创建包含默认 RPA 动作集的注册表。

        默认动作基于 MCP 预置体系：
          - BrowserMCP: navigate/click/fill/screenshot/extract
          - TerminalMCP: execute/read_file/write_file
          - DeployMCP: deploy/status/rollback
        """
        registry = cls()
        # Browser 动作（LOW/MEDIUM 风险）
        registry.register(RPAAction("browser_navigate", "browser", RiskLevel.LOW, "Navigate to URL"))
        registry.register(RPAAction("browser_click", "browser", RiskLevel.MEDIUM, "Click element"))
        registry.register(RPAAction("browser_fill", "browser", RiskLevel.MEDIUM, "Fill form field"))
        registry.register(RPAAction("browser_screenshot", "browser", RiskLevel.LOW, "Take screenshot"))
        registry.register(RPAAction("browser_extract", "browser", RiskLevel.LOW, "Extract page content"))
        # Terminal 动作（HIGH 风险）
        registry.register(RPAAction("terminal_execute", "terminal", RiskLevel.HIGH, "Execute terminal command"))
        registry.register(RPAAction("terminal_read_file", "terminal", RiskLevel.LOW, "Read file content"))
        registry.register(RPAAction("terminal_write_file", "terminal", RiskLevel.HIGH, "Write file content"))
        # Deploy 动作（CRITICAL 风险）
        registry.register(RPAAction("deploy_deploy", "deploy", RiskLevel.CRITICAL, "Deploy application"))
        registry.register(RPAAction("deploy_status", "deploy", RiskLevel.LOW, "Check deployment status"))
        registry.register(RPAAction("deploy_rollback", "deploy", RiskLevel.CRITICAL, "Rollback deployment"))
        return registry


# =========================================================================
# RPAExecutor —— RPA 动作执行体
# =========================================================================
class RPAExecutorError(Exception):
    """RPA 执行体错误。"""
    pass


class RPAExecutor:
    """RPA 动作执行体 —— 封装 MCP 工具为 DAG 节点执行体。

    与 MCPToolExecutor 的区别：
      1. 安全护栏：高风险动作需审批（approved=True）才能执行
      2. 动作注册表：通过 action_registry 校验动作合法性
      3. 审计追踪：每次执行记录到 observations

    Attributes:
        mcp_client: MCP 客户端实例
        action_registry: RPA 动作注册表
        action_name: 动作名称
        tool_name: MCP 工具名称
        approved: 是否已通过审批
    """

    def __init__(
        self,
        mcp_client: Any,
        action_registry: RPAActionRegistry,
        action_name: str,
        tool_name: str,
        approved: bool = False,
    ) -> None:
        self._client = mcp_client
        self._registry = action_registry
        self._action_name = action_name
        self._tool_name = tool_name
        self._approved = approved

    async def __call__(self, task: Dict[str, Any]) -> Any:
        """执行 RPA 动作。

        Args:
            task: 任务参数（字典形式，如 {"url": "..."} 或 {"args": {"url": "..."}}）

        Returns:
            MCP 工具执行结果

        Raises:
            RPAExecutorError: 动作未注册 / 需要审批 / MCP 调用失败
        """
        # 1. 校验动作已注册
        try:
            action = self._registry.get(self._action_name)
        except RPAActionRegistryError as e:
            raise RPAExecutorError(f"Action '{self._action_name}' not registered: {e}") from e

        # 2. 安全护栏：高风险动作需审批
        if action.needs_approval and not self._approved:
            raise RPAExecutorError(
                f"Action '{self._action_name}' requires approval (risk_level={action.risk_level.name}). "
                f"Set approved=True to execute."
            )

        # 3. 获取 MCP 工具并执行
        try:
            tool = await self._client.get_tool(self._tool_name)
        except Exception as e:
            raise RPAExecutorError(f"Failed to get MCP tool '{self._tool_name}': {e}") from e

        # 4. 提取参数（支持 args 嵌套和扁平两种格式）
        kwargs = task.get("args", task) if isinstance(task, dict) else {}

        try:
            result = await tool(**kwargs)
        except Exception as e:
            raise RPAExecutorError(f"MCP tool '{self._tool_name}' execution failed: {e}") from e

        return result

    def __repr__(self) -> str:
        client_name = getattr(self._client, "name", "unknown")
        return f"RPAExecutor(action={self._action_name!r}, client={client_name!r}, tool={self._tool_name!r})"


# =========================================================================
# APASupervisor —— APA 适配器
# =========================================================================
class APASupervisorError(Exception):
    """APA 监督器错误。"""
    pass


@dataclass
class _Observation:
    """APA 感知记录。"""
    action: str
    tool: str
    success: bool
    result: Optional[Any] = None
    error: Optional[str] = None
    timestamp: float = field(default_factory=time.time)
    retries: int = 0
    fallback_used: bool = False


class APASupervisor:
    """APA (Agentic Process Automation) 监督器。

    RPA → APA 跃迁的核心适配器：
      1. 自愈重试：动作失败时自动重试（max_retries 控制）
      2. 自适应路由：失败后切换到备选动作（fallback）
      3. 感知记录：每次执行的结果/错误/重试次数都记录
      4. 安全护栏：高风险动作审批控制（auto_approve_high_risk）

    Attributes:
        mcp_client: MCP 客户端实例
        action_registry: RPA 动作注册表
        max_retries: 最大重试次数（默认 3）
        auto_approve_high_risk: 是否自动审批高风险动作（默认 False）
    """

    def __init__(
        self,
        mcp_client: Any,
        action_registry: RPAActionRegistry,
        max_retries: int = 3,
        auto_approve_high_risk: bool = False,
    ) -> None:
        self._client = mcp_client
        self._registry = action_registry
        self._max_retries = max_retries
        self._auto_approve_high_risk = auto_approve_high_risk
        self._observations: List[_Observation] = []

    async def execute(
        self,
        action_name: str,
        tool_name: str,
        task: Dict[str, Any],
        fallback_action: Optional[str] = None,
        fallback_tool: Optional[str] = None,
    ) -> Any:
        """执行 RPA 动作（含 APA 自愈+自适应路由）。

        Args:
            action_name: 主动作名称
            tool_name: 主 MCP 工具名称
            task: 任务参数
            fallback_action: 备选动作名称（可选）
            fallback_tool: 备选 MCP 工具名称（可选）

        Returns:
            执行结果

        Raises:
            APASupervisorError: 重试耗尽且无可用 fallback
        """
        # 检查审批
        action = self._registry.get(action_name)
        approved = self._auto_approve_high_risk or not action.needs_approval

        # 构建执行器
        executor = RPAExecutor(
            mcp_client=self._client,
            action_registry=self._registry,
            action_name=action_name,
            tool_name=tool_name,
            approved=approved,
        )

        # 自愈重试
        last_error: Optional[Exception] = None
        for attempt in range(self._max_retries + 1):
            try:
                result = await executor(task)
                # 成功 → 记录感知
                self._observations.append(_Observation(
                    action=action_name,
                    tool=tool_name,
                    success=True,
                    result=result,
                    retries=attempt,
                    fallback_used=False,
                ))
                return result
            except RPAExecutorError as e:
                last_error = e
                # 审批错误不重试（重试也不会通过）
                if "approval" in str(e).lower():
                    raise

        # 重试耗尽 → 尝试 fallback
        if fallback_action and fallback_tool:
            fallback_action_def = self._registry.get(fallback_action)
            fallback_approved = self._auto_approve_high_risk or not fallback_action_def.needs_approval

            fallback_executor = RPAExecutor(
                mcp_client=self._client,
                action_registry=self._registry,
                action_name=fallback_action,
                tool_name=fallback_tool,
                approved=fallback_approved,
            )
            try:
                result = await fallback_executor(task)
                self._observations.append(_Observation(
                    action=fallback_action,
                    tool=fallback_tool,
                    success=True,
                    result=result,
                    retries=self._max_retries,
                    fallback_used=True,
                ))
                return result
            except RPAExecutorError as e:
                last_error = e

        # 全部失败 → 记录感知并抛出
        self._observations.append(_Observation(
            action=action_name,
            tool=tool_name,
            success=False,
            error=str(last_error),
            retries=self._max_retries,
            fallback_used=fallback_action is not None,
        ))
        raise APASupervisorError(str(last_error)) from last_error

    def get_observations(self) -> List[Dict[str, Any]]:
        """获取感知记录列表。"""
        return [
            {
                "action": obs.action,
                "tool": obs.tool,
                "success": obs.success,
                "result": obs.result,
                "error": obs.error,
                "timestamp": obs.timestamp,
                "retries": obs.retries,
                "fallback_used": obs.fallback_used,
            }
            for obs in self._observations
        ]

    def clear_observations(self) -> None:
        """清空感知记录。"""
        self._observations.clear()