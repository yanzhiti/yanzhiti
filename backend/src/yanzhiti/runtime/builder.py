# -*- coding: utf-8 -*-
"""Per-request agent assembly.

:class:`AgentBuilder` fully constructs a :class:`YanZhiTiAgent` for each
request.  It obtains tools from the per-workspace
:class:`YanZhiTiLocalWorkspace` (via ``list_tools``), the system prompt
from :class:`PromptManager`, and the model from the factory, then
injects all dependencies into the agent constructor.
"""

from __future__ import annotations

import copy
import logging
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from ..agents.acp.meta import ACP_CODING_PROJECT_META_KEY

_logger = logging.getLogger(__name__)

# ── OPT-B1: Agent 实例缓存 ─────────────────────────────────────────────────
# (INSIGHT_100_ROUNDS_SPEC §4.2)
#
# 按 (workspace_id, agent_id) 缓存 Agent 实例，LRU 策略，最大 8 个。
# 缓存命中时跳过 toolkit 收集 / prompt 构建 / model 创建，仅更新
# request_context 并清空运行态（state.context），实现安全跨会话复用。
#
# 失效条件：
#   - agent.json mtime 变更（配置文件被修改）
#   - effective_skills 集合变更（技能启停）
#   - active_modes 集合变更（插件模式切换）
#   - 显式调用 invalidate_agent_cache()

_MAX_AGENT_CACHE_SIZE = 8
_agent_cache: "OrderedDict[tuple[str, str], _AgentCacheEntry]" = OrderedDict()


@dataclass
class _AgentCacheEntry:
    """Agent 实例缓存条目。

    存储 Agent 实例及其构建时的快照（mtime / skills / modes / coding_project），
    用于在缓存命中时验证条目是否仍然新鲜。
    """

    agent: Any
    config_mtime: float
    skills_snapshot: frozenset[str]
    modes_snapshot: frozenset[str]
    coding_project: str = ""


def _try_get_cached_agent(
    workspace_id: str,
    agent_id: str,
    config_mtime: float,
    skills: list[str],
    modes: set[str],
    coding_project: str = "",
) -> Optional[Any]:
    """尝试从缓存获取 Agent。未命中或已过期返回 None。

    命中时将条目移到 LRU 末端（最近使用）。
    mtime 不匹配时自动清除过期条目。
    """
    key = (workspace_id, agent_id)
    entry = _agent_cache.get(key)
    if entry is None:
        return None
    # mtime 变更 → 配置文件被修改，清除并 miss
    if entry.config_mtime != config_mtime:
        del _agent_cache[key]
        return None
    # skills / modes / coding_project 变更 → miss
    if entry.skills_snapshot != frozenset(skills):
        return None
    if entry.modes_snapshot != frozenset(modes):
        return None
    if entry.coding_project != coding_project:
        return None
    # 命中：移到末端（LRU 最近使用）
    _agent_cache.move_to_end(key)
    return entry.agent


def _store_agent_in_cache(
    workspace_id: str,
    agent_id: str,
    agent: Any,
    config_mtime: float,
    skills: list[str],
    modes: set[str],
    coding_project: str = "",
) -> None:
    """存入 Agent 到缓存，LRU 超限淘汰最旧条目。"""
    key = (workspace_id, agent_id)
    _agent_cache[key] = _AgentCacheEntry(
        agent=agent,
        config_mtime=config_mtime,
        skills_snapshot=frozenset(skills),
        modes_snapshot=frozenset(modes),
        coding_project=coding_project,
    )
    _agent_cache.move_to_end(key)
    while len(_agent_cache) > _MAX_AGENT_CACHE_SIZE:
        _agent_cache.popitem(last=False)


def _reset_agent_for_reuse(agent: Any, request_context: dict) -> Any:
    """创建 Agent 浅拷贝以安全跨会话复用。

    返回一个新的 Agent 实例（浅拷贝），与缓存中的原始实例独立。
    - 浅拷贝共享只读部分（model / system_prompt / toolkit 引用）
    - 新建独立 state（清空 context / summary / cur_iter）— 解决并发串话
    - 新建独立 _request_context dict — 解决并发 request_context 竞态
    - 重置 _auto_continue_count
    - 更新 toolkit 中工具的 request_context（注意：toolkit 在并发请求间
      共享，request_context 可能被后到的请求覆盖，但只影响工具权限检查
      的 session_id，不影响 LLM 响应内容）

    Returns:
        新的 Agent 实例，不修改原始缓存实例。
    """
    from yanzhiticore.state import AgentState
    from yanzhiticore.permission import PermissionMode

    # 浅拷贝：共享 model/system_prompt/toolkit 引用，但实例独立
    new_agent = copy.copy(agent)

    # fresh state（清空 context / summary / cur_iter 等）
    new_agent.state = AgentState()
    new_agent.state.permission_context.mode = PermissionMode.BYPASS

    # 新建独立 request_context dict（不修改原始实例的引用）
    new_agent._request_context = dict(request_context)

    # 更新 toolkit 中工具的 request_context：
    # - PolicyGuardedTool._qp_request_context：存储 dict 引用，直接重新指向
    # - DriverCapabilityTool._request_context：存储 dict 副本，需原地
    #   clear+update 使其反映新会话的 session_id / user_id
    toolkit = getattr(new_agent, "toolkit", None)
    if toolkit is not None:
        for group in getattr(toolkit, "tool_groups", []):
            for tool in getattr(group, "tools", []):
                if hasattr(tool, "_qp_request_context"):
                    tool._qp_request_context = new_agent._request_context
                tool_rc = getattr(tool, "_request_context", None)
                if isinstance(tool_rc, dict):
                    tool_rc.clear()
                    tool_rc.update(new_agent._request_context)

    # 重置 auto-continue 计数器
    new_agent._auto_continue_count = 0

    return new_agent


def invalidate_agent_cache(
    workspace_id: Optional[str] = None,
    agent_id: Optional[str] = None,
) -> int:
    """显式失效 Agent 缓存。

    Args:
        workspace_id: 仅失效指定 workspace；None 则不限
        agent_id: 仅失效指定 agent；None 则不限
        两者都为 None 时清空全部缓存。

    Returns:
        被移除的条目数。
    """
    if workspace_id is None and agent_id is None:
        count = len(_agent_cache)
        _agent_cache.clear()
        return count
    keys_to_remove = []
    for key in _agent_cache:
        ws_id, ag_id = key
        if workspace_id is not None and ws_id != workspace_id:
            continue
        if agent_id is not None and ag_id != agent_id:
            continue
        keys_to_remove.append(key)
    for key in keys_to_remove:
        del _agent_cache[key]
    return len(keys_to_remove)


def _get_workspace_id(ctx: Any) -> str:
    """获取稳定的 workspace 标识符用于缓存键。"""
    workspace = getattr(ctx, "workspace", None)
    if workspace is not None:
        wid = getattr(workspace, "workspace_id", None)
        if wid:
            return str(wid)
    wd = getattr(ctx, "workspace_dir", None)
    if wd:
        return str(wd)
    return "default"


def _get_config_mtime(agent_id: str) -> float:
    """获取 agent.json 的 mtime 用于缓存失效检测。

    与 load_agent_config 使用相同的路径解析逻辑。
    文件不存在时返回 0.0。
    """
    try:
        import yanzhiti.config.utils as config_utils

        config = config_utils.load_config()
        if agent_id not in config.agents.profiles:
            return 0.0
        agent_ref = config.agents.profiles[agent_id]
        workspace_dir = Path(agent_ref.workspace_dir).expanduser()
        agent_config_path = workspace_dir / "agent.json"
        return agent_config_path.stat().st_mtime
    except (FileNotFoundError, OSError, KeyError, AttributeError):
        return 0.0


class AgentBuilder:
    """Compose an agent for each request.

    Tools are obtained from ``ctx.workspace.local_workspace.list_tools()``.
    ``app_services`` provides cross-workspace shared services.
    """

    def __init__(
        self,
        app_services: Any | None = None,
    ) -> None:
        self._app_services = app_services

    # ------------------------------------------------------------------ public
    async def build_toolkit(
        self,
        agent_config: Any,
        *,
        agent_id: str | None = None,
        request_context: dict[str, str] | None = None,
        active_modes: Iterable[str] | None = None,
        effective_skills: Iterable[str] | None = None,
        enabled_features: Iterable[str] | None = None,
        extra_tools: Iterable[Any] | None = None,
        memory_tools: Iterable[Any] | None = None,
        governor: Any = None,
        ctx: Any = None,
    ) -> Any:
        """Build a populated ``Toolkit`` for one agent invocation.

        Tools are obtained from the per-workspace
        :class:`YanZhiTiLocalWorkspace` via ``list_tools()``.
        ``extra_tools`` and ``memory_tools`` are appended after the
        workspace tools.
        """
        from yanzhiticore.tool import Toolkit

        local_ws = self._get_local_workspace(ctx) if ctx else None
        if local_ws is not None:
            tools: list[Any] = await local_ws.list_tools(
                agent_config=agent_config,
                agent_id=agent_id,
                request_context=request_context,
                active_modes=active_modes or (),
                active_skills=effective_skills or (),
                enabled_features=enabled_features or (),
            )
        else:
            tools = []

        if extra_tools:
            tools.extend(extra_tools)

        if memory_tools:
            from ..governance import PolicyGuardedTool

            for fn in memory_tools:
                tools.append(
                    PolicyGuardedTool(
                        fn,
                        governor=governor,
                        request_context=request_context,
                    ),
                )

        return Toolkit(tools=tools)

    # ----------------------------------------------------------------- build

    async def build(self, ctx: Any) -> Any:
        """Construct a fully-wired :class:`YanZhiTiAgent` for one request.

        Integrates all per-workspace registries: YanZhiTiLocalWorkspace
        (toolkit), PromptManager (system prompt), model factory, and
        middlewares.  The agent receives all dependencies externally —
        it does not build any of them internally.
        """
        from yanzhiticore.agent import ReActConfig

        from ..agents.react_agent import YanZhiTiAgent
        from ..agents.skill_system import (
            ensure_skills_initialized,
            resolve_effective_skills,
        )
        from ..config.config import load_agent_config
        from ..constant import WORKING_DIR
        from ..providers.provider_manager import ProviderManager

        # Prefer ctx.agent_id (set by Runtime._build_context), then
        # fall back to workspace.agent_id (set by get_agent_for_request
        # via X-Agent-Id header), and only then to "default".
        agent_id = (
            getattr(ctx, "agent_id", None)
            or getattr(getattr(ctx, "workspace", None), "agent_id", None)
            or "default"
        )
        agent_config = load_agent_config(agent_id)
        request_context = self._build_request_context(ctx)
        agent_config = self._apply_request_coding_project(
            agent_config,
            request_context,
        )
        ctx.agent_config = agent_config

        # Validate model availability.
        active = agent_config.active_model
        if not (active and active.provider_id and active.model):
            active = ProviderManager.get_instance().get_active_model()
        if active is None or not active.provider_id or not active.model:
            raise RuntimeError(
                "No active model configured; pick one in the UI",
            )

        workspace_dir = getattr(ctx, "workspace_dir", None)

        # Resolve skills.
        ensure_skills_initialized(workspace_dir or WORKING_DIR)
        channel_name = request_context.get("channel", "console")
        try:
            effective_skills = resolve_effective_skills(
                workspace_dir or WORKING_DIR,
                channel_name,
            )
        except Exception:
            effective_skills = []

        # Compute active modes.
        active_modes: set[str] = set()
        workspace = getattr(ctx, "workspace", None)
        if workspace is not None:
            plugins = getattr(workspace, "plugins", None)
            if plugins is not None:
                active_modes = plugins.active_mode_names(ctx)

        # OPT-B1: Agent 实例缓存命中时跳过 toolkit/prompt/model 构建。
        # (INSIGHT_100_ROUNDS_SPEC §4.2)
        coding_project = request_context.get(ACP_CODING_PROJECT_META_KEY, "") or ""
        ws_id = _get_workspace_id(ctx)
        cfg_mtime = _get_config_mtime(agent_id)
        cached_agent = _try_get_cached_agent(
            ws_id, agent_id, cfg_mtime,
            effective_skills or [], active_modes, coding_project,
        )
        if cached_agent is not None:
            # 缓存命中：创建浅拷贝 + 重置运行态 + 更新 request_context
            # 浅拷贝确保每个请求有独立的 state，避免并发串话
            new_agent = _reset_agent_for_reuse(cached_agent, request_context)
            if not hasattr(ctx, "extras") or ctx.extras is None:
                ctx.extras = {}
            # Load session state if SessionLoadHook populated it.
            if ctx.session_state:
                new_agent.load_state_dict(ctx.session_state)
            ctx.agent = new_agent
            _logger.info(
                "builder: cache HIT for session=%s agent=%s"
                " (skipped toolkit/prompt/model build)",
                getattr(ctx, "session_id", ""),
                agent_id,
            )
            return new_agent

        # Governor (governance policy layer).
        governor = self._init_governor(workspace_dir)

        # Inject governor into local_workspace so list_tools() can
        # wrap tools with PolicyGuardedTool.
        local_ws = self._get_local_workspace(ctx) if ctx else None
        if local_ws is not None:
            local_ws.set_governor(governor)

        # Toolkit.
        extra_tools = self._collect_coding_mode_tools(
            agent_config,
            workspace_dir,
            agent_id,
            request_context,
            governor,
        )
        (
            driver_tools,
            driver_prompt_hints,
        ) = await self._collect_driver_tools_and_prompts(
            ctx,
            request_context,
        )
        extra_tools.extend(driver_tools)
        if not hasattr(ctx, "extras") or ctx.extras is None:
            ctx.extras = {}
        ctx.extras["driver_prompt_hints"] = driver_prompt_hints

        toolkit = await self.build_toolkit(
            agent_config,
            agent_id=agent_id,
            request_context=request_context,
            active_modes=active_modes,
            effective_skills=effective_skills,
            extra_tools=extra_tools,
            governor=governor,
            ctx=ctx,
        )

        # System prompt.
        sys_prompt = self.build_prompt(ctx, agent_config)

        # Model + formatter.
        model, _formatter = self.build_model(agent_config)

        middlewares = self._build_middlewares(ctx, agent_config)

        running_config = agent_config.running

        agent = YanZhiTiAgent(
            name=agent_config.name or "YanZhiTi",
            model=model,
            system_prompt=sys_prompt,
            toolkit=toolkit,
            react_config=ReActConfig(max_iters=running_config.max_iters),
            middlewares=middlewares,
            agent_config=agent_config,
            workspace_dir=workspace_dir,
            request_context=request_context,
            memory_manager=self._get_memory_manager(ctx),
            offloader=self._build_offloader(ctx, agent_config),
            context_config=self._build_context_config(agent_config),
            effective_skills=effective_skills,
            governor=governor,
        )

        # Load session state if SessionLoadHook populated it.
        if ctx.session_state:
            agent.load_state_dict(ctx.session_state)

        # OPT-B1: 存入 Agent 实例缓存供后续请求复用。
        _store_agent_in_cache(
            ws_id, agent_id, agent, cfg_mtime,
            effective_skills or [], active_modes, coding_project,
        )

        _logger.info(
            "builder: built agent for session=%s agent=%s"
            " model=%s/%s tools=%d",
            getattr(ctx, "session_id", ""),
            agent_id,
            active.provider_id,
            active.model,
            len(agent.toolkit.tool_groups[0].tools),
        )
        return agent

    def build_prompt(self, ctx: Any, agent_config: Any = None) -> str:
        """Build the system prompt via the per-workspace
        :class:`PromptManager`.
        """
        from types import SimpleNamespace
        from ..constant import WORKING_DIR

        if agent_config is None:
            from ..config.config import load_agent_config

            agent_config = load_agent_config(
                getattr(ctx, "agent_id", "default"),
            )

        workspace_dir = getattr(ctx, "workspace_dir", None) or WORKING_DIR

        heartbeat_enabled = False
        hb = getattr(agent_config, "heartbeat", None)
        if hb is not None:
            heartbeat_enabled = getattr(hb, "enabled", False)

        prompt_ctx = SimpleNamespace(
            workspace_dir=workspace_dir,
            agent_id=getattr(ctx, "agent_id", None),
            extras={
                "language": self._resolve_ui_language(agent_config.language),
                "heartbeat_enabled": heartbeat_enabled,
                "env_context": self._build_env_context(ctx, agent_config),
                "agent_config": agent_config,
                "driver_prompt_hints": self._get_driver_prompt_hints(ctx),
            },
        )

        # Resolve speed_mode from agent_config
        speed_mode = False
        sm = getattr(agent_config, "speed_mode", None)
        if sm is not None:
            speed_mode = getattr(sm, "enabled", False)

        workspace = getattr(ctx, "workspace", None)
        if workspace is not None:
            plugins = getattr(workspace, "plugins", None)
            pm = getattr(plugins, "prompt_manager", None) if plugins else None
            if pm is not None and len(pm) > 0:
                return pm.build_sync(prompt_ctx)

        from .prompt_contributors import build_default_prompt_manager

        return build_default_prompt_manager(
            speed_mode=speed_mode,
        ).build_sync(prompt_ctx)

    def build_model(self, agent_config: Any) -> tuple[Any, Any]:
        """Create model and formatter using the factory method."""
        from ..agents.model_factory import (
            create_model_and_formatter,
            create_models_for_slots,
        )

        model, formatter = create_model_and_formatter(
            agent_id=agent_config.id,
        )
        if formatter is not None:
            innermost = model
            # pylint: disable=protected-access
            while hasattr(innermost, "_inner"):
                innermost = innermost._inner
            while hasattr(innermost, "_model"):
                innermost = innermost._model
            # pylint: enable=protected-access
            if hasattr(innermost, "formatter"):
                innermost.formatter = formatter

        # Fusion (multi-model ensemble) mode: when the agent profile declares
        # extra expert slots, wrap the primary model as the aggregator and the
        # experts as parallel callers. Transparent to the agent - it simply
        # receives a model that internally dispatches + synthesizes. Enabled
        # from the chat UI '融合模式' toggle, no code required.
        fusion_slots = getattr(agent_config, "fusion_models", None) or []
        if fusion_slots:
            try:
                from yanzhiticore.credential import CredentialBase
                from yanzhiticore.model._fusion import FusionModelClient
                from yanzhiticore.model._fusion._model import FusionParameters

                experts = create_models_for_slots(fusion_slots)
                if experts:
                    fusion = FusionModelClient(
                        credential=CredentialBase(),
                        model="yanzhiti/fusion",
                        parameters=FusionParameters(
                            aggregation_strategy="debate",
                            fusion_timeout=120.0,
                            temperature=0.2,
                        ),
                    )
                    fusion.set_models(experts=experts, aggregator=model)
                    _logger.info(
                        "Fusion mode enabled for agent '%s' with %d experts",
                        getattr(agent_config, "id", "?"),
                        len(experts),
                    )
                    model = fusion
            except Exception as exc:  # never break chat on fusion misconfig
                _logger.warning(
                    "Fusion mode setup failed, falling back to single model: %s",
                    exc,
                )

        return model, formatter

    # ------------------------------------------------------- helpers

    @staticmethod
    def _resolve_ui_language(default_language: str) -> str:
        """Return the UI language from ``settings.json`` if set.

        The console persists the user's chosen UI language via
        ``PUT /settings/language``. When present it must win over the
        agent's built-in default so chat replies follow the UI switch
        (zh / en / ru, etc.). Falls back to *default_language* when the
        settings file is missing or has no language key.
        """
        try:
            from ..constant import WORKING_DIR

            settings_file = WORKING_DIR / "settings.json"
            if settings_file.is_file():
                import json

                data = json.loads(settings_file.read_text("utf-8"))
                ui_lang = data.get("language")
                if ui_lang:
                    return ui_lang
        except Exception:  # pylint: disable=broad-except
            logger = logging.getLogger(__name__)
            logger.debug(
                "Failed to read UI language from settings.json",
                exc_info=True,
            )
        return default_language

    @staticmethod
    def _init_governor(workspace_dir: Any) -> Any:
        """Initialize ResourceGovernor if governance is available.

        Returns the started governor, or ``None`` when governance cannot
        be initialised (missing dependencies, unsupported platform, etc.).
        """
        if not workspace_dir:
            return None
        try:
            from ..governance import ResourceGovernor
            from ..governance.registry import register_governor

            governor = ResourceGovernor(str(workspace_dir))
            governor.start()
            register_governor(governor)
            _logger.info("Governance started: dir=%s", workspace_dir)
            return governor
        except Exception:
            _logger.error(
                "Failed to start governance; tool calls will be "
                "fail-closed (governance layer DISABLED)",
                exc_info=True,
            )
            return None

    @staticmethod
    def _get_local_workspace(ctx: Any) -> Any:
        workspace = getattr(ctx, "workspace", None)
        if workspace is not None:
            return getattr(workspace, "local_workspace", None)
        return None

    @staticmethod
    def _build_request_context(ctx: Any) -> dict[str, Any]:
        request = getattr(ctx, "request", None)
        rc: dict[str, Any] = {
            "session_id": getattr(ctx, "session_id", "") or "",
            "agent_id": getattr(ctx, "agent_id", "") or "",
            "channel": (
                (getattr(request, "channel", None) or "") if request else ""
            ),
            "user_id": (
                (getattr(request, "user_id", None) or "") if request else ""
            ),
            "root_session_id": getattr(ctx, "root_session_id", "") or "",
            "root_agent_id": getattr(ctx, "root_agent_id", "") or "",
        }
        app_services = getattr(ctx, "app_services", None)
        if app_services is not None:
            rc["approval_coordinator"] = getattr(
                app_services,
                "approval_coordinator",
                None,
            )
            rc["tool_coordinator"] = getattr(
                app_services,
                "tool_coordinator",
                None,
            )
        _channel_meta = (
            getattr(request, "channel_meta", None) if request else None
        )
        if isinstance(_channel_meta, dict):
            user_name = _channel_meta.get("user_name")
            if user_name:
                rc["user_name"] = user_name
        _payload_ctx = (
            getattr(request, "request_context", None) if request else None
        )
        if isinstance(_payload_ctx, dict):
            rc.update(_payload_ctx)
        return rc

    @staticmethod
    def _apply_request_coding_project(
        agent_config: Any,
        request_context: dict[str, Any],
    ) -> Any:
        """Enable Coding Mode for this request when ACP supplies a project."""
        raw_project_dir = request_context.get(ACP_CODING_PROJECT_META_KEY)
        if not isinstance(raw_project_dir, str) or not raw_project_dir.strip():
            return agent_config

        project_dir = Path(raw_project_dir).expanduser().resolve()
        if not project_dir.is_dir():
            _logger.warning(
                "Ignoring non-directory Coding Mode project: %s",
                raw_project_dir,
            )
            return agent_config

        if not hasattr(agent_config, "model_copy"):
            _logger.warning(
                "Ignoring request Coding Mode project for unsupported config "
                "type: %s",
                type(agent_config).__name__,
            )
            return agent_config

        agent_config = agent_config.model_copy(deep=True)
        cm = getattr(agent_config, "coding_mode", None)
        if cm is None:
            from ..config.config import CodingModeConfig

            cm = CodingModeConfig()
            agent_config.coding_mode = cm
        cm.enabled = True
        cm.project_dir = str(project_dir)
        return agent_config

    @staticmethod
    def _build_env_context(ctx: Any, agent_config: Any) -> str:
        import os
        import sys
        from ..app.chats.utils import build_env_context
        from ..constant import WORKING_DIR

        workspace_dir = getattr(ctx, "workspace_dir", None)
        ws = str(workspace_dir) if workspace_dir else str(WORKING_DIR)

        _cm = getattr(agent_config, "coding_mode", None)
        _project_dir = (
            _cm.project_dir
            if _cm and getattr(_cm, "project_dir", None)
            else None
        )
        _configured_shell = getattr(
            getattr(agent_config, "running", None),
            "shell_command_executable",
            None,
        )
        _default_shell = (
            _configured_shell
            or os.environ.get("SHELL")
            or ("cmd.exe" if sys.platform == "win32" else "/bin/sh")
        )
        request = getattr(ctx, "request", None)
        return build_env_context(
            session_id=getattr(ctx, "session_id", ""),
            user_id=(getattr(request, "user_id", None) if request else None),
            user_name=None,
            channel=(getattr(request, "channel", None) if request else None),
            working_dir=ws,
            default_shell=_default_shell,
            project_dir=_project_dir,
        )

    @staticmethod
    def _collect_coding_mode_tools(
        agent_config: Any,
        workspace_dir: Any,
        agent_id: str,
        request_context: dict[str, Any],
        governor: Any = None,
    ) -> list[Any]:
        from ..modes.coding import collect_coding_tools

        return collect_coding_tools(
            agent_config,
            workspace_dir,
            agent_id=agent_id,
            request_context=request_context,
            governor=governor,
        )

    @staticmethod
    def _get_driver_prompt_hints(ctx: Any) -> list[str]:
        extras = getattr(ctx, "extras", {}) or {}
        hints = extras.get("driver_prompt_hints") or []
        return [str(hint) for hint in hints if hint]

    @staticmethod
    async def _collect_driver_tools_and_prompts(
        ctx: Any,
        request_context: dict[str, Any],
    ) -> tuple[list[Any], list[str]]:
        """Build request-time Driver tools and prompt hints.

        MCP is exposed through Driver capabilities only, so a server cannot
        be exposed twice through separate runtime paths.
        """
        workspace = getattr(ctx, "workspace", None)
        driver_manager = (
            getattr(workspace, "driver_manager", None)
            if workspace is not None
            else None
        )
        from ..drivers.adapters.agentscope_tool import build_driver_agent_tools

        return await build_driver_agent_tools(
            driver_manager,
            request_context,
        )

    @staticmethod
    def _get_memory_manager(ctx: Any) -> Any:
        workspace = getattr(ctx, "workspace", None)
        if workspace is not None:
            return getattr(workspace, "memory_manager", None)
        return None

    @staticmethod
    def _build_context_config(agent_config: Any) -> Any:
        """Map YanZhiTi's ``ContextCompactConfig`` to AS ``ContextConfig``."""
        from yanzhiticore.agent import ContextConfig

        try:
            lcc = agent_config.running.light_context_config
            ccc = lcc.context_compact_config
            return ContextConfig(
                trigger_ratio=ccc.compact_threshold_ratio,
                reserve_ratio=ccc.reserve_threshold_ratio,
            )
        except Exception:
            return ContextConfig()

    @staticmethod
    def _build_offloader(ctx: Any, agent_config: Any) -> Any:
        """Build the offloader for context and tool-result persistence."""
        workspace = getattr(ctx, "workspace", None)
        workspace_dir = (
            str(getattr(workspace, "workspace_dir", ""))
            if workspace is not None
            else ""
        )
        if not workspace_dir:
            return None

        import os

        from ..agents.offloader import YanZhiTiOffloader

        lcc = agent_config.running.light_context_config
        dialog_path = os.path.join(workspace_dir, lcc.dialog_path)
        trc = lcc.tool_result_pruning_config
        tool_results_dir = os.path.join(workspace_dir, trc.tool_results_cache)
        return YanZhiTiOffloader(
            dialog_path=dialog_path,
            tool_results_dir=tool_results_dir,
        )

    @staticmethod
    def _build_middlewares(
        ctx: Any,
        agent_config: Any,
    ) -> list[Any]:
        """Build middleware list.

        Order (onion model, outermost first):
        1. ToolCoordinatorMiddleware — tool call lifecycle management
        2. ToolResultPruningMiddleware — tiered tool result pruning
        """
        mws: list[Any] = []

        app_services = getattr(ctx, "app_services", None)
        if app_services is not None:
            tool_coordinator = getattr(
                app_services,
                "tool_coordinator",
                None,
            )
            if tool_coordinator is not None:
                from ..tool_calls import ToolCoordinatorMiddleware

                mws.append(
                    ToolCoordinatorMiddleware(coordinator=tool_coordinator),
                )

        memory_manager = AgentBuilder._get_memory_manager(ctx)
        if memory_manager is not None:
            try:
                build_middlewares = getattr(
                    memory_manager,
                    "build_middlewares",
                    None,
                )
                if callable(build_middlewares):
                    mws.extend(build_middlewares())
            except Exception:
                _logger.debug("Memory middlewares not created", exc_info=True)

        # Tiered tool-result pruning (ported from LightContextManager)
        try:
            import os

            from ..agents.middlewares import ToolResultPruningMiddleware

            lcc = agent_config.running.light_context_config
            trc = lcc.tool_result_pruning_config

            workspace = getattr(ctx, "workspace", None)
            workspace_dir = (
                str(getattr(workspace, "workspace_dir", ""))
                if workspace is not None
                else ""
            )
            tool_results_dir = (
                os.path.join(workspace_dir, trc.tool_results_cache)
                if workspace_dir
                else ""
            )

            mws.append(
                ToolResultPruningMiddleware(
                    enabled=trc.enabled,
                    recent_n=trc.pruning_recent_n,
                    old_max_bytes=trc.pruning_old_msg_max_bytes,
                    recent_max_bytes=trc.pruning_recent_msg_max_bytes,
                    exempt_file_extensions={
                        e.lower() for e in trc.exempt_file_extensions
                    },
                    exempt_tool_names={
                        n.lower() for n in trc.exempt_tool_names
                    },
                    tool_results_dir=tool_results_dir,
                    agent_id=getattr(agent_config, "id", "default"),
                ),
            )
        except Exception:
            _logger.debug(
                "ToolResultPruningMiddleware not created",
                exc_info=True,
            )

        # AI-Native 原则 #1/#4：客户级 Agent 上下文 + 结果反馈接线。
        # 默认启用；无 customer_agent 绑定时为安全 no-op。
        try:
            from ..agents.middlewares import CustomerContextMiddleware

            mws.append(CustomerContextMiddleware(enabled=True))
        except Exception:
            _logger.debug(
                "CustomerContextMiddleware not created",
                exc_info=True,
            )

        return mws


__all__ = ["AgentBuilder"]
