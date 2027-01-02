# -*- coding: utf-8 -*-
"""API routers."""

from fastapi import APIRouter

from .agents import router as agents_router
from .config import router as config_router
from .local_models import router as local_models_router
from .providers import router as providers_router
from .market import router as market_router
from .skills import router as skills_router
from .skills_stream import router as skills_stream_router
from .workspace import router as workspace_router
from .envs import router as envs_router
from .mcp import router as mcp_router
from .mcp_oauth import router as mcp_oauth_router
from .tools import router as tools_router
from ..crons.api import router as cron_router
from ..chats.api import router as runner_router
from .console import router as console_router
from .token_usage import router as token_usage_router
from .agent_stats import router as agent_stats_router
from .stats import router as reply_stats_api_router
from .kb_import import router as kb_import_router
from .auth import router as auth_router
from .messages import router as messages_router
from .files import router as files_router
from .settings import router as settings_router
from .plugins import router as plugins_router
from .frontend_plugin import router as frontend_plugin_router
from .backup import router as backup_router
from .git import router as git_router
from .coding_project import router as coding_project_router
from .access_control import router as access_control_router
from .identity_map import router as identity_map_router
# Ported from YANZHITI02 so the YANZHITI02 frontend's plan/
# preview/terminal pages keep working against the upgraded YanZhiTi backend.
from .plan import router as plan_router
from .preview import router as preview_router
from .terminal import router as terminal_router
from .memos import router as memos_router
from .auto_mode import router as auto_mode_router
from .code_review_graph import router as code_review_graph_router
from .memory import router as memory_router
from .skills_evolution import router as skills_evolution_router
from .cognitive_state import router as cognitive_state_router
from .skill_recorder import router as skill_recorder_router
from .anc import router as anc_router
from .workspace_checkpoint import router as workspace_checkpoint_router
from .healthz import router as healthz_router, health_alias_router
from .vision import router as vision_router
from .tts import router as tts_router
from .vidu_avatar import router as vidu_avatar_router
from .vidu_live import router as vidu_live_router
from .embodiment import router as embodiment_router
from .sustainability import router as sustainability_router
from .rsi import router as rsi_router
from .rsi_extensions import router as rsi_ext_router
from .pseudo_program_api import router as pseudo_program_router
from ...agents.loops.api import router as loops_router
from .recipes import router as recipes_router
from .mobile_takeover import router as mobile_takeover_router
from .resume_timeline import router as resume_timeline_router
from .laya import router as laya_router
from .jevharness import router as jevharness_router

router = APIRouter()

router.include_router(agents_router)
router.include_router(config_router)
router.include_router(console_router)
router.include_router(cron_router)
router.include_router(local_models_router)
router.include_router(mcp_oauth_router)
router.include_router(mcp_router)
router.include_router(messages_router)
router.include_router(providers_router)
router.include_router(runner_router)
router.include_router(market_router)
router.include_router(recipes_router)
router.include_router(skills_router)
router.include_router(skills_stream_router)
router.include_router(tools_router)
router.include_router(workspace_router)
router.include_router(envs_router)
router.include_router(token_usage_router)
router.include_router(agent_stats_router)
router.include_router(reply_stats_api_router)
router.include_router(kb_import_router)
router.include_router(auth_router)
router.include_router(files_router)
router.include_router(settings_router)
router.include_router(plugins_router)
router.include_router(frontend_plugin_router)
router.include_router(backup_router)
router.include_router(git_router)
router.include_router(coding_project_router)
router.include_router(access_control_router)
router.include_router(identity_map_router)
# Ported from YANZHITI02
router.include_router(plan_router)
router.include_router(preview_router)
router.include_router(terminal_router)
router.include_router(memos_router)
router.include_router(auto_mode_router)
router.include_router(code_review_graph_router)
router.include_router(memory_router)
router.include_router(skills_evolution_router)
router.include_router(cognitive_state_router)
router.include_router(skill_recorder_router)
router.include_router(anc_router)
router.include_router(workspace_checkpoint_router)
router.include_router(healthz_router)
router.include_router(health_alias_router)
router.include_router(vision_router)
router.include_router(tts_router)
router.include_router(vidu_avatar_router)
router.include_router(vidu_live_router)
router.include_router(embodiment_router)
router.include_router(sustainability_router)
router.include_router(rsi_router)
router.include_router(rsi_ext_router)
router.include_router(pseudo_program_router)
router.include_router(loops_router)
router.include_router(mobile_takeover_router)
router.include_router(resume_timeline_router)
router.include_router(laya_router)
router.include_router(jevharness_router)


def create_agent_scoped_router() -> APIRouter:
    """Create agent-scoped router that wraps existing routers.

    Returns:
        APIRouter with all routers mounted under /agents/{agentId}/
    """
    from .agent_scoped import create_agent_scoped_router as _create

    return _create()


__all__ = ["router", "create_agent_scoped_router"]
