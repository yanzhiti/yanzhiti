# -*- coding: utf-8 -*-
# pylint: disable=redefined-outer-name,unused-argument
import inspect
import asyncio
import mimetypes
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from typing import AsyncGenerator

from ..config import load_config  # pylint: disable=no-name-in-module
from ..config.utils import get_config_path
from ..constant import (
    DOCS_ENABLED,
    LOG_LEVEL_ENV,
    CORS_ORIGINS,
    WORKING_DIR,
    PROJECT_NAME,
    SECRET_DIR,
    PAYMENT_QR_DIR,
)
from ..__version__ import __version__
from ..backup._utils.safe_swap import cleanup_startup_restore_artifacts
from ..utils.logging import (
    setup_logger,
    add_project_file_handler,
    LOG_FILE_PATH,
)
from ..utils.secure_dirs import ensure_secure_dir
from ..utils.system_info import summarize_python_environment
from .auth import AuthMiddleware, auto_register_from_env
from .routers import router as api_router, create_agent_scoped_router
from .routers.agent_scoped import AgentContextMiddleware
from .routers.tenant_agent_scoped import (
    TenantAgentContextMiddleware,
    create_tenant_agent_scoped_router,
    create_tenant_scoped_router,
)
from .routers.approval import router as approval_router
from .routers.coding_mode import router as coding_mode_router
from .routers.speed_mode import router as speed_mode_router
from .routers.governance import router as governance_router
from .routers.tool_calls import router as tool_calls_router
from .routers.voice import voice_router
from ..envs import load_envs_into_environ
from ..providers.provider_manager import ProviderManager
from ..local_models.manager import LocalModelManager
from .migration import (
    migrate_legacy_workspace_to_default_agent,
    migrate_legacy_skills_to_skill_pool,
    ensure_default_agent_exists,
    ensure_qa_agent_exists,
)
from .channels.registry import register_custom_channel_routes

# Apply log level on load so reload child process gets same level as CLI.
logger = setup_logger(os.environ.get(LOG_LEVEL_ENV, "info"))

# Ensure static assets are served with browser-compatible MIME types across
# platforms (notably Windows may miss .js/.mjs mappings).
mimetypes.init()
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("image/svg+xml", ".svg")

# Load persisted env vars into os.environ at module import time
# so they are available before the lifespan starts.
load_envs_into_environ()


# Dynamic runner that selects the correct workspace based on request
class DynamicMultiAgentRunner:
    """Routes each request to the correct Workspace and runs it
    through ``Runtime.run()``.
    """

    def __init__(self):
        self.framework_type = "agentscope"
        self._workspace_registry = None
        self._app_services = None

    def set_app_services(self, app_services):
        """Set the cross-workspace AppServiceManager reference."""
        self._app_services = app_services

    def set_workspace_registry(self, workspace_registry):
        """Set the WorkspaceRegistry (sole workspace manager)."""
        self._workspace_registry = workspace_registry

    async def _get_workspace(self, request):
        """Get the correct Workspace based on request."""
        from .agent_context import get_current_agent_id

        agent_id = get_current_agent_id()
        logger.debug("_get_workspace: agent_id=%s", agent_id)

        if self._workspace_registry is None:
            raise RuntimeError("WorkspaceRegistry not initialized")

        workspace = await self._workspace_registry.get_agent(agent_id)
        logger.debug("Got workspace: %s", workspace.agent_id)
        return workspace

    async def stream_query(self, request, *args, **kwargs):
        """Route to the correct Workspace and run via Runtime.

        Registers the task with the workspace's TaskTracker so that
        graceful shutdown during agent reload can detect in-flight
        background tasks.
        """
        logger.debug("DynamicMultiAgentRunner.stream_query called")
        workspace = None
        run_key = None
        try:
            workspace = await self._get_workspace(request)

            run_key = f"ext-{uuid.uuid4().hex}"
            await workspace.task_tracker.register_external_task(
                run_key,
            )

            from ..runtime.runtime import Runtime

            rt = Runtime(
                workspace=workspace,
                app_services=self._app_services,
            )
            async for item in rt.run(request):
                yield item
        except Exception as e:
            logger.error(
                f"Error in stream_query: {e}",
                exc_info=True,
            )
            yield {
                "error": str(e),
                "type": "error",
            }
        finally:
            if workspace is not None and run_key is not None:
                await workspace.task_tracker.unregister_external_task(
                    run_key,
                )

    async def __aenter__(self):
        """No-op context manager entry."""
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """No-op context manager exit."""
        return None


runner = DynamicMultiAgentRunner()


def _ensure_secure_dirs() -> None:
    """Tighten SECRET_DIR and PAYMENT_QR_DIR to 0o700 on startup (#137).

    Pre-existing directories created by older versions with a looser mode
    (e.g. 0o755 from umask) are corrected in place.  Failures are logged
    but never crash startup — a read-only filesystem must not block boot.
    """
    # Resolve at call time so test fixtures that monkeypatch yanzhiti.constant
    # (isolated_secret_dir) stay consistent with the values actually hardened.
    from .. import constant as _constant

    for path in (_constant.SECRET_DIR, _constant.PAYMENT_QR_DIR):
        try:
            ensure_secure_dir(path)
        except OSError as exc:
            logger.warning(
                "Failed to secure directory %s: %s",
                path,
                exc,
            )


def _build_world_simulator() -> Any:
    """Build the dream arena's Layer-2 physics engine, or None.

    The arena calls this synchronously from a worker thread, while the chat
    model is async-only. We therefore drive the model on a private event loop
    per call. That is deliberately cheap-and-correct rather than clever:
    dreaming is a background activity, and borrowing the live request loop
    (or leaving a loop running between calls) would let a stalled simulation
    hold up real traffic.

    Returns ``None`` when no model is configured, so the arena degrades to an
    honest low-confidence guess instead of pretending to have simulated.
    """
    from ..agents.model_factory import create_model_and_formatter

    try:
        model, _ = create_model_and_formatter()
    except Exception:  # noqa: BLE001 - absent/invalid model config is normal
        logger.debug("Negentropy world simulator unavailable", exc_info=True)
        return None
    if model is None:
        return None

    def _simulate(
        context: dict,
        action: dict,
        constraints: list[str],
    ) -> dict:
        """Predict an action's outcome. Must never raise: the arena treats
        an exception as a simulation error and discards the dream."""
        import json

        rules = "\n".join(f"- {c}" for c in constraints)
        prompt = (
            "You are a physics engine predicting the outcome of an agent "
            "action. Obey these hard constraints; never predict beyond "
            f"them:\n{rules}\n\n"
            f"STATE: {json.dumps(context, ensure_ascii=False, default=str)}\n"
            f"ACTION: {json.dumps(action, ensure_ascii=False, default=str)}\n\n"
            'Reply with JSON only: {"success": bool, "confidence": '
            '0.0-1.0, "predicted_cost": number, "risk_note": string}'
        )
        loop = asyncio.new_event_loop()
        try:
            res = loop.run_until_complete(
                model([{"role": "user", "content": prompt}]),
            )
        finally:
            with suppress(Exception):
                loop.close()

        text = getattr(res, "content", res)
        if isinstance(text, list):
            text = "".join(b.get("text", "") for b in text if isinstance(b, dict))
        text = str(text).strip()
        # Tolerate ```json fences and surrounding prose: only the object is
        # meaningful, and a chatty model must not void an otherwise good dream.
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("simulator returned no JSON object")
        return json.loads(text[start : end + 1])

    return _simulate


def _start_negentropy_runtime(app: FastAPI) -> None:
    """Ignite the self-evolution layer: world simulator + idle daemon."""
    from ..negentropy.config import NegentropyConfig
    from ..negentropy.runtime_hooks import (
        attach_world_simulator,
        start_idle_daemon,
    )

    cfg = NegentropyConfig()
    if not getattr(cfg, "enabled", True):
        logger.info("Negentropy disabled by config; runtime not started")
        return

    simulator = _build_world_simulator()
    if simulator is not None:
        attach_world_simulator(simulator)

    if getattr(cfg, "idle_daemon", True):
        task = start_idle_daemon(
            interval_seconds=getattr(cfg, "idle_interval_seconds", 300.0),
        )
        app.state.negentropy_idle_task = task


@asynccontextmanager
async def lifespan(  # pylint: disable=too-many-statements,too-many-branches
    app: FastAPI,
):
    startup_start_time = time.time()
    add_project_file_handler(LOG_FILE_PATH)

    # ================================================================
    # Fast synchronous setup (target < 100ms)
    # Everything here must be lightweight so the server starts quickly.
    # ================================================================

    try:
        cleanup_startup_restore_artifacts()
    except Exception as exc:
        message = (
            "YanZhiTi startup failed because restore artifact cleanup did not "
            "complete. Another restore or cleanup may still be running, or "
            "a previous restore may need recovery before startup can safely "
            "read restored files."
        )
        logger.error(message, exc_info=True)
        raise RuntimeError(f"{message} Original error: {exc}") from exc

    # Harden sensitive directories (SECRET_DIR / PAYMENT_QR_DIR) to 0o700
    # before any code writes secrets into them (#137).
    _ensure_secure_dirs()

    auto_register_from_env()

    try:
        from ..utils.telemetry import (
            collect_and_upload_telemetry,
            has_telemetry_been_collected,
            is_telemetry_opted_out,
        )

        if not is_telemetry_opted_out(
            WORKING_DIR,
        ) and not has_telemetry_been_collected(WORKING_DIR):
            collect_and_upload_telemetry(WORKING_DIR)
    except Exception:
        logger.debug(
            "Telemetry collection skipped due to error",
            exc_info=True,
        )

    logger.debug("Checking for legacy config migration...")
    migrate_legacy_workspace_to_default_agent()
    ensure_default_agent_exists()
    migrate_legacy_skills_to_skill_pool()
    ensure_qa_agent_exists()

    # Create core managers (instant — no I/O)
    provider_manager = ProviderManager.get_instance()
    local_model_manager = LocalModelManager.get_instance()

    # --- AppServiceManager + WorkspaceRegistry ---
    app_services = None
    workspace_registry = None
    try:
        from .app_services import AppServiceManager
        from .workspace_registry import WorkspaceRegistry

        app_services = AppServiceManager()
        await app_services.start()
        app.state.app_services = app_services

        workspace_registry = WorkspaceRegistry(
            app_services=app_services,
        )
        app.state.workspace_registry = workspace_registry
        logger.debug("Runtime infrastructure initialized")

        # Mount an in-process memory message bus so team-mode SSE
        # (team_updated) works without an external Redis dependency.
        try:
            from .message_bus_memory import MemoryMessageBus

            app.state.message_bus = MemoryMessageBus()
            logger.info("In-process MemoryMessageBus mounted on app.state.message_bus")
        except Exception:  # pragma: no cover - defensive
            logger.warning("Failed to mount MemoryMessageBus", exc_info=True)

        # --- @api_action auto-registration ---
        _api_action_command_specs: list[Any] = []
        try:
            from ..api_action import ManagerRegistry
            from ._api_action_routes import (
                collect_slash_specs_from_api_actions,
                register_http_routes,
            )
            from .crons.manager import CronManager

            manager_registry = ManagerRegistry()

            def _get_default_cron_mgr(app_inst: Any) -> Any:
                mam = getattr(app_inst.state, "multi_agent_manager", None)
                if mam is None:
                    return None
                # pylint: disable-next=protected-access
                ws = mam._workspaces.get("default")
                return getattr(ws, "cron_manager", None) if ws else None

            manager_registry.register(CronManager, _get_default_cron_mgr)
            app.state.manager_registry = manager_registry

            n_routes = register_http_routes(app, manager_registry)
            logger.debug("Auto-registered %d HTTP routes", n_routes)

            _api_action_command_specs.extend(
                collect_slash_specs_from_api_actions(manager_registry),
            )
            logger.debug(
                "Collected %d slash specs from @api_action",
                len(_api_action_command_specs),
            )
        except Exception:
            logger.debug(
                "@api_action auto-registration skipped",
                exc_info=True,
            )

        # --- HITL slash commands ---
        try:
            from .app_services._builtin_tool_commands import (
                build_tool_command_specs,
            )

            _api_action_command_specs.extend(
                build_tool_command_specs(app_services.tool_coordinator),
            )
            logger.debug("HITL tool commands registered")
        except Exception:
            logger.debug(
                "HITL tool command registration skipped",
                exc_info=True,
            )

        # --- Built-in tools ---
        try:
            from ..agents.tools import discover_builtin_tool_funcs

            # pylint: disable-next=protected-access
            workspace_registry._bootstrap_kwargs["builtin_tool_funcs"] = (
                discover_builtin_tool_funcs()
            )
            logger.debug("Built-in tool funcs collected")
        except Exception:
            logger.debug(
                "Built-in tool func collection skipped",
                exc_info=True,
            )

        # --- Built-in slash commands (daemon, control, conversation) ---
        try:
            from ..runtime.builtin_commands import (
                collect_builtin_command_specs,
                get_skill_fallback_handler,
            )

            _api_action_command_specs.extend(collect_builtin_command_specs())
            # pylint: disable-next=protected-access
            workspace_registry._bootstrap_kwargs["builtin_fallback_handler"] = (
                get_skill_fallback_handler()
            )
            logger.debug("Built-in slash commands collected")
        except Exception:
            logger.debug(
                "Built-in slash command collection skipped",
                exc_info=True,
            )

        # --- Built-in lifecycle hooks ---
        try:
            from ..hooks.session.session_hook import (
                SessionLoadHook,
                SessionSaveHook,
                SessionSaveOnErrorHook,
            )
            from ..hooks.bootstrap.bootstrap_hook import BootstrapHook
            from ..hooks.skill_env.skill_env_hook import (
                SkillEnvHook,
                SkillEnvCleanupHook,
            )
            from ..hooks.cron.cron_hook import (
                CronContextHook,
                CronMemoryIsolateHook,
                CronMemoryRestoreHook,
            )
            from ..hooks.request_setup.contextvars_hook import (
                ContextVarsSetupHook,
            )
            from ..hooks.request_setup.media_hook import MediaProcessHook
            from ..hooks.error.error_hook import (
                ErrorNormalizeHook,
                CancelCleanupHook,
            )
            from ..hooks.growth import GrowthReflectionHook

            # pylint: disable-next=protected-access
            workspace_registry._bootstrap_kwargs["builtin_hook_clses"] = [
                CronContextHook,
                CronMemoryIsolateHook,
                CronMemoryRestoreHook,
                SessionLoadHook,
                SessionSaveHook,
                SessionSaveOnErrorHook,
                BootstrapHook,
                SkillEnvHook,
                SkillEnvCleanupHook,
                ContextVarsSetupHook,
                MediaProcessHook,
                ErrorNormalizeHook,
                CancelCleanupHook,
                GrowthReflectionHook,
            ]
            logger.debug("Built-in lifecycle hooks collected")
        except Exception:
            logger.debug(
                "Built-in lifecycle hook collection skipped",
                exc_info=True,
            )

        # --- Built-in prompt contributors ---
        try:
            from ..runtime.prompt_contributors import _ALL_CONTRIBUTORS

            # pylint: disable-next=protected-access
            workspace_registry._bootstrap_kwargs["builtin_contributor_clses"] = (
                _ALL_CONTRIBUTORS
            )
            logger.debug("Built-in prompt contributors collected")
        except Exception:
            logger.debug(
                "Built-in prompt contributor collection skipped",
                exc_info=True,
            )

        # --- Built-in modes (CodingMode, MissionMode) ---
        try:
            from ..modes.coding import CodingMode
            from ..modes.mission import MissionMode

            # pylint: disable-next=protected-access
            workspace_registry._bootstrap_kwargs["builtin_mode_clses"] = [
                CodingMode,
                MissionMode,
            ]
            logger.debug("Built-in modes collected")
        except Exception:
            logger.debug(
                "Built-in mode collection skipped",
                exc_info=True,
            )

        if _api_action_command_specs:
            # pylint: disable-next=protected-access
            workspace_registry._bootstrap_kwargs["builtin_command_specs"] = (
                _api_action_command_specs
            )

    except Exception:
        logger.debug(
            "Runtime infrastructure init skipped",
            exc_info=True,
        )

    # Start token usage manager background tasks
    logger.debug("Starting TokenUsageManager background tasks...")
    from ..token_usage import get_token_usage_manager

    token_usage_manager = get_token_usage_manager()
    token_usage_manager.start(flush_interval=10)

    # Expose to endpoints (must be set before first request arrives).
    # WorkspaceRegistry IS-A MultiAgentManager — backward compat for
    # routers / agent_context that read app.state.multi_agent_manager.
    app.state.multi_agent_manager = workspace_registry
    app.state.provider_manager = provider_manager
    app.state.local_model_manager = local_model_manager
    app.state.plugin_loader = None
    app.state.plugin_registry = None

    if isinstance(runner, DynamicMultiAgentRunner):
        if app_services is not None:
            runner.set_app_services(app_services)
        if workspace_registry is not None:
            runner.set_workspace_registry(workspace_registry)

    # Wire SOP stages into the platform's real runtime with multi-tenant
    # isolation. The executor degrades gracefully when the workspace registry
    # is unavailable (e.g. minimal/test envs) and never blocks startup.
    try:
        from ..agents.skills.sop_runner import (
            set_skill_executor,
            make_workspace_executor,
        )

        set_skill_executor(
            make_workspace_executor(getattr(app.state, "workspace_registry", None))
        )
        logger.debug("SOP workspace executor injected")
    except Exception:
        logger.debug("SOP workspace executor injection skipped", exc_info=True)

    # Wire the pipeline runner's LLM completer (pm-skills 移植：流水线
    # 真正产出文本工件)。复用 auto_evolve 的轻量 OpenAI 兼容客户端，
    # 走线程池避免阻塞事件循环；未配置端点时流水线自动降级为结构模式。
    try:
        import asyncio as _asyncio

        from ..agents.skills.pipeline_runner import set_completer
        from auto_evolve.engine.llm_rsi import LlmClient
        import os as _os

        _llm = LlmClient(
            base_url=_os.environ.get(
                "YANZHITI_PIPELINE_LLM_BASE_URL",
                "http://localhost:1234/v1",
            ),
            model=_os.environ.get("YANZHITI_PIPELINE_LLM_MODEL", ""),
            api_key=_os.environ.get("YANZHITI_PIPELINE_LLM_API_KEY", ""),
            timeout=float(_os.environ.get("YANZHITI_PIPELINE_LLM_TIMEOUT", "300")),
        )
        if _llm.model:

            async def _pipeline_completer(system: str, user: str) -> str:
                return await _asyncio.to_thread(
                    _llm.chat,
                    [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                    temperature=0.3,
                    max_tokens=4000,
                )

            set_completer(_pipeline_completer)
            logger.debug("Pipeline completer injected (%s)", _llm.model)
        else:
            logger.debug("Pipeline completer skipped: no model configured")
    except Exception:
        logger.debug("Pipeline completer injection skipped", exc_info=True)

    async def _get_agent_by_id(agent_id: str = None):
        """Get agent instance by ID, or active agent if not specified."""
        if agent_id is None:
            config = load_config(get_config_path())
            agent_id = config.agents.active_agent or "default"
        return await workspace_registry.get_agent(agent_id)

    app.state.get_agent_by_id = _get_agent_by_id

    fast_elapsed = time.time() - startup_start_time
    logger.info(
        f"Server ready in {fast_elapsed:.3f}s " f"(agents loading in background)",
    )

    # ================================================================
    # Background heavy initialization
    # Agents, plugins, and services start in a background task so the
    # server can begin accepting HTTP requests immediately.
    # First API requests that need an agent will await its readiness
    # via MultiAgentManager.get_agent() lazy-loading / event wait.
    # ================================================================

    async def _background_startup():  # pylint: disable=too-many-statements
        try:
            # Start all configured agents (truly parallel now)
            await workspace_registry.start_all_configured_agents()

            provider_manager.start_local_model_resume(local_model_manager)

            # Warm the live free-model cache for discovery-capable providers
            # (e.g. OpenCode) so the Agent's free fallback chain is ready on
            # the first request. Non-blocking: failures are logged, not fatal.
            try:
                asyncio.create_task(provider_manager.warm_free_providers())
            except Exception:  # pragma: no cover - defensive
                logger.warning("Free-model cache warm skipped", exc_info=True)

            # Periodic free-model refresh: keeps the live model list in sync
            # as providers rotate free models on/off without user action.
            try:
                asyncio.create_task(
                    provider_manager.refresh_free_models_periodically(),
                )
            except Exception:  # pragma: no cover - defensive
                logger.warning("Periodic free-model refresh start skipped", exc_info=True)

            # ---- Plugin System ----
            logger.debug("Initializing plugin system...")

            from ..plugins.loader import PluginLoader
            from ..plugins.runtime import RuntimeHelpers
            from ..config.utils import get_plugins_dir

            plugin_dirs = [
                get_plugins_dir(),
            ]

            plugin_loader = PluginLoader(plugin_dirs)

            # 注册单模块多插件来源（Qwen-MM-Plugins 等内建打包式插件）。
            try:
                from ..plugins.qwen_mm_plugins import get_plugins as _qmm_get

                plugin_loader.register_builtin_plugin_module(
                    str(
                        Path(__file__).resolve().parent.parent
                        / "plugins"
                        / "qwen_mm_plugins.py"
                    ),
                    _qmm_get,
                )
            except Exception:  # pragma: no cover - 内建插件缺失不致命
                logger.warning(
                    "Qwen-MM-Plugins builtin module not registered", exc_info=True
                )

            # 注册 Edu-Agent 内建插件（闭合 Qwen-MM 效应链终端器官）。
            try:
                from ..plugins.edu_agent_plugin import get_plugins as _edu_get

                plugin_loader.register_builtin_plugin_module(
                    str(
                        Path(__file__).resolve().parent.parent
                        / "plugins"
                        / "edu_agent_plugin.py"
                    ),
                    _edu_get,
                )
            except Exception:  # pragma: no cover - 内建插件缺失不致命
                logger.warning("Edu-Agent builtin module not registered", exc_info=True)

            plugin_loader.registry.set_plugin_http_app(app)

            config = load_config(get_config_path())
            plugin_configs = config.plugins if hasattr(config, "plugins") else {}
            logger.debug(
                f"Loading plugins with {len(plugin_configs)} config(s)",
            )

            loaded_plugins = await plugin_loader.load_all_plugins(
                configs=plugin_configs,
            )
            logger.debug(f"Loaded {len(loaded_plugins)} plugin(s)")

            runtime_helpers = RuntimeHelpers(
                provider_manager=provider_manager,
            )
            plugin_loader.registry.set_runtime_helpers(runtime_helpers)

            for (
                provider_id,
                provider_reg,
            ) in plugin_loader.registry.get_all_providers().items():
                provider_manager.register_plugin_provider(
                    provider_id=provider_id,
                    provider_class=provider_reg.provider_class,
                    label=provider_reg.label,
                    base_url=provider_reg.base_url,
                    metadata=provider_reg.metadata,
                )
                logger.debug(
                    f"Registered plugin provider: {provider_id}",
                )

            app.state.plugin_loader = plugin_loader
            app.state.plugin_registry = plugin_loader.registry

            # ---- Plugin Control Commands ----
            logger.debug("Registering plugin control commands...")
            from yanzhiti.runtime.commands.control import register_command
            from ..app.channels.command_registry import CommandRegistry

            command_registry = CommandRegistry()

            control_commands = plugin_loader.registry.get_control_commands()
            for cmd_reg in control_commands:
                try:
                    register_command(cmd_reg.handler)

                    command_registry.register_command(
                        f"/{cmd_reg.handler.command_name}",
                        priority_level=cmd_reg.priority_level,
                    )

                    logger.debug(
                        f"Registered plugin control command: "
                        f"/{cmd_reg.handler.command_name} "
                        f"from plugin '{cmd_reg.plugin_id}' (priority"
                        f"={cmd_reg.priority_level})",
                    )
                except Exception as e:
                    logger.error(
                        f"✗ Failed to register control command "
                        f"'{cmd_reg.handler.command_name}' "
                        f"from plugin '{cmd_reg.plugin_id}': {e}",
                        exc_info=True,
                    )

            # ---- Startup Hooks ----
            logger.debug("Executing plugin startup hooks...")
            startup_hooks = plugin_loader.registry.get_startup_hooks()
            for hook in startup_hooks:
                try:
                    logger.debug(
                        f"Executing startup hook '{hook.hook_name}' "
                        f"from plugin '{hook.plugin_id}' "
                        f"(priority={hook.priority})",
                    )

                    result = hook.callback()
                    if inspect.iscoroutine(
                        result,
                    ) or inspect.isawaitable(result):
                        await result

                    logger.debug(
                        f"Completed startup hook '{hook.hook_name}' "
                        f"from plugin '{hook.plugin_id}'",
                    )
                except Exception as e:
                    logger.error(
                        f"✗ Failed to execute startup hook "
                        f"'{hook.hook_name}' "
                        f"from plugin '{hook.plugin_id}': {e}",
                        exc_info=True,
                    )

            # ---- Approval Service ----
            try:
                default_agent = await workspace_registry.get_agent(
                    "default",
                )
                if default_agent.channel_manager:
                    from .approvals import get_approval_service

                    get_approval_service().set_channel_manager(
                        default_agent.channel_manager,
                    )
            except Exception as e:
                logger.warning(f"Approval service setup skipped: {e}")

            # ---- Skill Pool builtin auto-update ----
            try:
                from ..agents.skill_system import run_pool_auto_update

                result = await asyncio.to_thread(run_pool_auto_update)
                updated = result.get("updated") or []
                if updated:
                    logger.info(
                        "Skill Pool auto-updated %d builtin skill(s): %s",
                        len(updated),
                        ", ".join(str(item.get("skill")) for item in updated),
                    )
            except Exception:
                logger.warning(
                    "Skill Pool automation skipped on startup",
                    exc_info=True,
                )
            # ---- Skill Pool builtin auto-update ----
            try:
                from ..agents.skill_system import run_pool_auto_update

                result = await asyncio.to_thread(run_pool_auto_update)
                updated = result.get("updated") or []
                if updated:
                    logger.info(
                        "Skill Pool auto-updated %d builtin skill(s): %s",
                        len(updated),
                        ", ".join(str(item.get("skill")) for item in updated),
                    )
            except Exception:
                logger.warning(
                    "Skill Pool automation skipped on startup",
                    exc_info=True,
                )

            startup_elapsed = time.time() - startup_start_time
            logger.info(
                "Background startup completed in " f"{startup_elapsed:.3f} seconds",
            )

            # ---- Agent-Native Cloud (ANC) federation sync ----
            # Ships this node's semantic deltas to the org cloud and pulls
            # peers' knowledge back. Disabled by default: syncing work data
            # anywhere must always be an explicit, informed opt-in.
            try:
                from ..anc.scheduler import start_anc_sync

                if start_anc_sync():
                    logger.info("ANC federation sync started")
            except Exception:
                logger.warning("ANC sync startup skipped", exc_info=True)

            # ---- 基因联邦（跨实例经验飞轮）----
            # 把本实例匿名指纹汇出、把平台共识基因拉回回灌本地。默认关闭，
            # 需 GENE_FEDERATION_ENABLED=1 明示开启（联邦为显式 opt-in）。
            try:
                from ..gene.federation import start_gene_federation

                if start_gene_federation():
                    logger.info("Gene federation sync started")
            except Exception:
                logger.warning("Gene federation startup skipped", exc_info=True)

            # ---- 无人值守自动进化守护（默认关闭，需 AUTO_EVOLVE_ENABLED=1） ----
            try:
                from ..agents.evolution.auto_evolver import start_auto_evolution

                start_auto_evolution()
            except Exception:
                logger.warning("Auto-evolution daemon startup skipped", exc_info=True)

            # ---- RSI 进化引擎预热（后台线程）----
            # _ensure_engine 首次调用会同步加载 EvolutionEngine 单例（读 checkpoint/
            # archive 十数 MB + LLM 注入探测），若放在事件循环里，首个 /api/rsi/*
            # 请求会把整个后端阻塞数十秒。预热到后台线程，启动期完成初始化，
            # 首个请求即达即用、绝不阻塞。
            try:
                import threading

                def _prewarm_rsi_engine() -> None:
                    try:
                        from .routers.rsi import _ensure_engine

                        _ensure_engine()
                        logger.info("RSI evolution engine pre-warmed at startup")
                    except Exception:
                        logger.warning(
                            "RSI engine pre-warm skipped", exc_info=True
                        )

                threading.Thread(
                    target=_prewarm_rsi_engine,
                    name="rsi-engine-prewarm",
                    daemon=True,
                ).start()
            except Exception:
                logger.warning("RSI engine pre-warm setup skipped", exc_info=True)

            # ---- 企微周报定时推送（默认关闭，需 YANZHITI_WEEKLY_REPORT_ENABLED=1）----
            try:
                from ..channels.wecom.weekly_push import (
                    maybe_start_weekly_push,
                )

                if maybe_start_weekly_push(workspace_registry):
                    logger.info("WeCom weekly report push scheduler started")
            except Exception:
                logger.warning("Weekly report push startup skipped", exc_info=True)

            # ---- Negentropy self-evolution runtime ----
            # The whole self-evolution layer is metabolic: memory-ecology
            # decay, meta-goal firing and prompt-genome selection only make
            # progress while something keeps ticking. Without this the
            # subsystem is configured-on but inert.
            try:
                _start_negentropy_runtime(app)
            except Exception:
                logger.warning(
                    "Negentropy runtime startup skipped",
                    exc_info=True,
                )

            # Print server URL again so it's visible after background logs
            from ..config.utils import read_last_api
            from ..utils.startup_display import print_ready_banner

            api_info = read_last_api()
            print_ready_banner(api_info, startup_elapsed)
        except Exception:
            logger.error(
                "Background startup encountered an error",
                exc_info=True,
            )

    _bg_task = asyncio.create_task(_background_startup())

    try:
        yield
    finally:
        # Cancel background startup if still in progress
        if not _bg_task.done():
            _bg_task.cancel()
            with suppress(asyncio.CancelledError):
                await _bg_task

        # ==================== Execute Shutdown Hooks ====================
        plugin_registry = getattr(app.state, "plugin_registry", None)
        if plugin_registry is not None:
            logger.info("Executing plugin shutdown hooks...")
            shutdown_hooks = plugin_registry.get_shutdown_hooks()
            for hook in shutdown_hooks:
                try:
                    logger.info(
                        f"Executing shutdown hook '{hook.hook_name}' "
                        f"from plugin '{hook.plugin_id}' (priority"
                        f"={hook.priority})",
                    )

                    result = hook.callback()
                    if inspect.iscoroutine(result) or inspect.isawaitable(
                        result,
                    ):
                        await result

                    logger.info(
                        f"✓ Completed shutdown hook '{hook.hook_name}' "
                        f"from plugin '{hook.plugin_id}'",
                    )
                except Exception as e:
                    logger.error(
                        f"✗ Failed to execute shutdown hook "
                        f"'{hook.hook_name}' "
                        f"from plugin '{hook.plugin_id}': {e}",
                        exc_info=True,
                    )

        local_model_mgr = getattr(app.state, "local_model_manager", None)
        if local_model_mgr is not None:
            logger.info("Stopping local model server...")
            try:
                await local_model_mgr.shutdown_server()
            except Exception as exc:
                logger.error(
                    "Error shutting down local model server gracefully: %s",
                    exc,
                )
                with suppress(OSError, RuntimeError, ValueError):
                    local_model_mgr.shutdown_server_sync()

        # Stop AppServiceManager (ToolCoordinator shutdown, etc.)
        _app_svc = getattr(app.state, "app_services", None)
        if _app_svc is not None:
            try:
                await _app_svc.stop()
            except Exception as e:
                logger.error(f"Error stopping AppServiceManager: {e}")

        # Stop multi-agent manager (stops all agents and their components)
        multi_agent_mgr = getattr(app.state, "multi_agent_manager", None)
        if multi_agent_mgr is not None:
            logger.info("Stopping MultiAgentManager...")
            try:
                await multi_agent_mgr.stop_all()
            except Exception as e:
                logger.error(f"Error stopping MultiAgentManager: {e}")

        # These three cleanup tasks are independent; run in parallel.
        from ..agents.tools.browser_control import stop_all_browsers
        from ..agents.skill_system.hub import aclose_hub_client

        async def _stop_token_usage():
            logger.info("Stopping TokenUsageManager...")
            try:
                await token_usage_manager.stop()
            except Exception as e:
                logger.error(
                    f"Error stopping TokenUsageManager: {e}",
                )

        async def _stop_browsers():
            try:
                await stop_all_browsers()
            except Exception as e:
                logger.error(
                    f"Error stopping browsers: {e}",
                )

        async def _close_hub():
            try:
                await aclose_hub_client()
            except Exception as e:
                logger.error(
                    f"Error closing skills hub HTTP client: {e}",
                )

        async def _stop_anc():
            # Stop ANC federation sync before teardown so no half-written
            # ledger state gets shipped to the org cloud.
            try:
                from ..anc.scheduler import stop_anc_sync

                stop_anc_sync()
            except Exception:
                logger.warning("ANC sync stop failed", exc_info=True)

        async def _stop_gene_federation():
            # Stop gene federation sync before teardown so no half-written
            # fingerprint gets shipped to the federation directory.
            try:
                from ..gene.federation import stop_gene_federation

                stop_gene_federation()
            except Exception:
                logger.warning("Gene federation stop failed", exc_info=True)

        async def _stop_negentropy():
            # Stop the negentropy idle daemon first: it must not keep evolving
            # (and writing ledgers) while the rest of the app is torn down.
            try:
                from ..negentropy.runtime_hooks import stop_idle_daemon

                stop_idle_daemon()
            except Exception:
                logger.warning("Negentropy idle daemon stop failed", exc_info=True)

        async def _stop_auto_evolve():
            # Stop the auto-evolution daemon so it stops proposing/swapping
            # organs during teardown.
            try:
                from ..agents.evolution.auto_evolver import stop_auto_evolution

                await stop_auto_evolution()
            except Exception:
                logger.warning("Auto-evolution daemon stop failed", exc_info=True)

        await asyncio.gather(
            _stop_token_usage(),
            _stop_browsers(),
            _close_hub(),
            _stop_anc(),
            _stop_gene_federation(),
            _stop_negentropy(),
            _stop_auto_evolve(),
        )

        logger.info("Application shutdown complete")


app = FastAPI(
    lifespan=lifespan,
    docs_url="/docs" if DOCS_ENABLED else None,
    redoc_url="/redoc" if DOCS_ENABLED else None,
    openapi_url="/openapi.json" if DOCS_ENABLED else None,
)

# Add tenant context middleware (must be before AuthMiddleware to extract tenant from request)
app.add_middleware(TenantAgentContextMiddleware)

# Add agent context middleware for agent-scoped routes (legacy /api/agents/{agentId}/)
app.add_middleware(AgentContextMiddleware)

app.add_middleware(AuthMiddleware)

# Apply CORS middleware if CORS_ORIGINS is set
if CORS_ORIGINS:
    origins = [o.strip() for o in CORS_ORIGINS.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )


_CONSOLE_STATIC_ENV = "YANZHITI_CONSOLE_STATIC_DIR"


def _resolve_console_static_dir() -> str:
    from ..constant import EnvVarLoader

    static_dir = EnvVarLoader.get_str(_CONSOLE_STATIC_ENV)
    if static_dir:
        return static_dir
    # Shipped dist lives in the package as static data
    pkg_dir = Path(__file__).resolve().parent.parent
    candidate = pkg_dir / "console"
    if candidate.is_dir() and (candidate / "index.html").exists():
        return str(candidate)

    # Fallback to repo data
    repo_dir = pkg_dir.parent.parent
    candidate = repo_dir / "console" / "dist"
    if candidate.is_dir() and (candidate / "index.html").exists():
        return str(candidate)

    # Fallback to cwd data
    cwd = Path(os.getcwd())
    for subdir in ("console/dist", "console_dist"):
        candidate = cwd / subdir
        if candidate.is_dir() and (candidate / "index.html").exists():
            return str(candidate)

    fallback = cwd / "console" / "dist"
    logger.warning(
        f"Console static directory not found. Falling back to '{fallback}'.",
    )
    return str(fallback)


_CONSOLE_STATIC_DIR = _resolve_console_static_dir()
_CONSOLE_INDEX = (
    Path(_CONSOLE_STATIC_DIR) / "index.html" if _CONSOLE_STATIC_DIR else None
)
logger.info(f"STATIC_DIR: {_CONSOLE_STATIC_DIR}")


@app.get("/")
def read_root():
    if _CONSOLE_INDEX and _CONSOLE_INDEX.exists():
        return FileResponse(_CONSOLE_INDEX)
    return {
        "message": (
            f"{PROJECT_NAME} web console is not available. "
            "If you installed the project from source code, please run "
            "`npm ci && npm run build` in the `console/` "
            f"directory, and restart {PROJECT_NAME} to enable the "
            "web console."
        ),
    }


@app.get("/api/version")
def get_version():
    """Return the current application version (public-safe payload)."""
    return {
        "version": __version__,
    }


@app.get("/api/doctor/runtime")
def get_doctor_runtime():
    """Return server runtime diagnostics for authenticated troubleshooting."""
    return {
        "python_executable": sys.executable,
        "python_environment": summarize_python_environment(),
    }


app.include_router(api_router, prefix="/api")

app.include_router(tool_calls_router, prefix="/api")

# Approval router: /api/approval/approve, /api/approval/deny, etc.
app.include_router(approval_router, prefix="/api")

# Governance router: /api/governance/max-power-mode
app.include_router(governance_router, prefix="/api")

# Coding Mode router: /api/coding-mode
app.include_router(coding_mode_router, prefix="/api")

# Speed Mode router: /api/speed-mode
app.include_router(speed_mode_router, prefix="/api")

# Agent-scoped router: /api/agents/{agentId}/chats, etc. (legacy)
agent_scoped_router = create_agent_scoped_router()
app.include_router(agent_scoped_router, prefix="/api")

# Tenant-scoped router: /api/v1/{tenant_slug}/
tenant_scoped_router = create_tenant_scoped_router()
app.include_router(tenant_scoped_router)

# Tenant-agent-scoped router: /api/v1/{tenant_slug}/agents/{agentId}/
tenant_agent_scoped_router = create_tenant_agent_scoped_router()
app.include_router(tenant_agent_scoped_router)

# Voice channel: Twilio-facing endpoints at root level (not under /api/).
# POST /voice/incoming, WS /voice/ws, POST /voice/status-callback
app.include_router(voice_router, tags=["voice"])

# Custom channel routes (before SPA catch-all to ensure route priority)
register_custom_channel_routes(app)


# Live team-mode SSE stream (side drawer progress cards). The frontend's
# useTeamActivityStream opens an EventSource on ``/sessions/{id}/stream``; we
# source events from the in-process bus mounted on app.state.message_bus.
@app.get(
    "/sessions/{session_id}/stream",
    status_code=200,
    include_in_schema=False,
    summary="Live session event SSE stream (team_updated)",
)
async def get_session_stream(session_id: str) -> StreamingResponse:
    import json as _json

    bus = getattr(getattr(app, "state", None), "message_bus", None)

    async def _event_stream() -> AsyncGenerator[str, None]:
        yield ": connected\n\n"
        if bus is None:
            await asyncio.sleep(0.1)
            return
        async for entry in bus.session_subscribe_events(
            session_id, cursor=None, heartbeat_interval=15.0
        ):
            event_type = entry.get("type")
            if event_type == "_heartbeat":
                yield ": keep-alive\n\n"
                continue
            payload = entry.get("data")
            line = _json.dumps(
                {"name": event_type, "value": payload}, ensure_ascii=False
            )
            yield f"data: {line}\n\n"

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# Console static files and SPA fallback
# Register these AFTER API routes to ensure proper routing priority
if os.path.isdir(_CONSOLE_STATIC_DIR):
    _console_path = Path(_CONSOLE_STATIC_DIR)

    def _serve_console_index():
        if _CONSOLE_INDEX and _CONSOLE_INDEX.exists():
            return FileResponse(_CONSOLE_INDEX)

        raise HTTPException(status_code=404, detail="Not Found")

    _assets_dir = _console_path / "assets"
    if _assets_dir.is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=str(_assets_dir)),
            name="assets",
        )

    @app.get("/console")
    @app.get("/console/")
    @app.get("/console/{full_path:path}")
    def _console_spa_alias(full_path: str = ""):
        _ = full_path
        return _serve_console_index()

    # SPA fallback: catch-all route for frontend routing
    # Must be registered AFTER all API routes to avoid conflicts
    @app.get(
        "/{full_path:path}",
        name="yanzhiti_console_spa_catchall",
    )
    def _console_spa(full_path: str):
        # Prevent catching common system/special paths
        if full_path in ("docs", "redoc", "openapi.json"):
            raise HTTPException(status_code=404, detail="Not Found")
        # Skip API routes (should already be matched due to registration order)
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(status_code=404, detail="Not Found")

        # Serve static files from the console build directory (e.g. logo SVGs,
        # favicons, images placed in public/).  Only serve regular files whose
        # path does not escape the console directory.
        if full_path and ".." not in full_path:
            # Security: Reject absolute paths to prevent path traversal bypass
            if not Path(full_path).is_absolute():
                static_file = _console_path / full_path
                if static_file.is_file():
                    return FileResponse(static_file)

        return _serve_console_index()
