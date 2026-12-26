# -*- coding: utf-8 -*-
"""Built-in :class:`PromptContributor` implementations.

Each contributor is responsible for one fragment of the system prompt.
``build_default_prompt_manager`` assembles a :class:`PromptManager`
pre-loaded with all 7 contributors, ready for ``build_sync(ctx)``.

Contributors read configuration from ``ctx.extras``:

* ``workspace_dir`` — from ``ctx.workspace_dir``
* ``agent_id``      — from ``ctx.agent_id``
* ``language``      — ``ctx.extras["language"]`` (default ``"zh"``)
* ``heartbeat_enabled`` — ``ctx.extras.get("heartbeat_enabled", False)``
* ``env_context``       — ``ctx.extras.get("env_context")``
* ``agent_config``      — ``ctx.extras.get("agent_config")``
* ``driver_prompt_hints`` — ``ctx.extras.get("driver_prompt_hints", [])``
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .prompt_manager import PromptManager, SyncPromptContributor

if TYPE_CHECKING:
    from .hooks import HookContext

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_HEARTBEAT_PATTERN = re.compile(
    r"<!-- heartbeat:start -->.*?<!-- heartbeat:end -->",
    re.DOTALL,
)
_MEMORY_PATTERN = re.compile(
    r"<!-- memory:start -->.*?<!-- memory:end -->",
    re.DOTALL,
)


def _read_prompt_file(workspace_dir: Path, filename: str) -> str | None:
    """Read a markdown file from *workspace_dir* / *filename*.

    If the file starts with a ``---``-delimited YAML frontmatter block,
    that block is stripped and only the body content is returned.
    Returns ``None`` when the file does not exist or is empty after
    stripping.
    """
    try:
        workspace_root = workspace_dir.resolve()
        path = (workspace_root / filename).resolve()
        if path == workspace_root or not path.is_relative_to(workspace_root):
            logger.warning(
                "Prompt file %s resolves outside workspace, skipping",
                filename,
            )
            return None
        if not path.is_file():
            return None

        from ..agents.utils.file_handling import (
            decode_text_bytes_with_encoding_fallback,
        )
        from ..utils.file_snapshot_cache import get_file_snapshot_cache

        snapshot = get_file_snapshot_cache().get_bytes(path)
        content = decode_text_bytes_with_encoding_fallback(
            snapshot.data,
            file_name=path.name,
        ).strip()
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                content = parts[2].strip()
        return content or None
    except Exception:
        logger.warning("Failed to read %s, skipping", filename)
        return None


def _process_heartbeat_section(content: str, enabled: bool) -> str:
    if "<!-- heartbeat:start -->" not in content:
        return content
    if enabled:
        content = content.replace("<!-- heartbeat:start -->", "")
        content = content.replace("<!-- heartbeat:end -->", "")
        return content.strip()
    return _HEARTBEAT_PATTERN.sub("", content).strip()


def _process_memory_section(
    content: str,
    memory_manager: Any | None,
) -> str:
    if "<!-- memory:start -->" in content:
        content = _MEMORY_PATTERN.sub("", content).strip()
    memory_section = ""
    if memory_manager is not None:
        memory_section = memory_manager.get_memory_prompt()
    if content and memory_section:
        return (content + "\n\n" + memory_section).strip()
    return (content or memory_section).strip()


# ---------------------------------------------------------------------------
# Contributors
# ---------------------------------------------------------------------------


class AgentIdentityContributor(SyncPromptContributor):
    """Prepend agent identity header when ``agent_id`` is set."""

    name = "agent_identity"
    priority = 5

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        agent_id = getattr(ctx, "agent_id", None)
        if not agent_id:
            return None
        return (
            f"# Agent Identity\n\n"
            f"Your agent id is `{agent_id}`. "
            f"This is your unique identifier in the multi-agent system."
        )


class AgentsMdContributor(SyncPromptContributor):
    """Load ``AGENTS.md`` with heartbeat / memory section processing."""

    name = "agents_md"
    priority = 10

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        wd = getattr(ctx, "workspace_dir", None)
        if not wd:
            return None
        content = _read_prompt_file(Path(wd), "AGENTS.md")
        if not content:
            return None
        extras = getattr(ctx, "extras", {}) or {}
        heartbeat_enabled = extras.get("heartbeat_enabled", False)
        try:
            content = _process_heartbeat_section(content, heartbeat_enabled)
        except Exception as e:
            logger.warning("Failed to process heartbeat: %s", e)
        memory_manager = extras.get("memory_manager")
        try:
            content = _process_memory_section(
                content,
                memory_manager,
            )
        except Exception as e:
            logger.warning("Failed to process memory section: %s", e)
        if not content:
            return None
        return f"# AGENTS.md\n\n{content}"


class SoulMdContributor(SyncPromptContributor):
    """Load ``SOUL.md``."""

    name = "soul_md"
    priority = 20

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        wd = getattr(ctx, "workspace_dir", None)
        if not wd:
            return None
        content = _read_prompt_file(Path(wd), "SOUL.md")
        if not content:
            return None
        return f"# SOUL.md\n\n{content}"


class GrowthPrinciplesContributor(SyncPromptContributor):
    """Inject the system-level growth principles (成长原则).

    Blends two sources:
    1. The workspace-local ``GROWTH.md`` (if present) — user-editable,
       agent-updatable, visible in the frontend Core Files panel alongside
       ``SOUL.md``. This is the organic, evolving version.
    2. The built-in manifest in :mod:`yanzhiti.constant` (``GROWTH_PRINCIPLES_MANIFEST``)
       — the system default that seeds ``GROWTH.md`` on first run.

    The contributor is opt-out via ``ctx.extras["growth_principles_enabled"]``
    (defaults to ``True``).
    """

    name = "growth_principles"
    priority = 25

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        extras = getattr(ctx, "extras", {}) or {}
        if extras.get("growth_principles_enabled", True) is False:
            return None

        # 1) Workspace-local editable version (organic, user-facing)
        wd = getattr(ctx, "workspace_dir", None)
        local_md = _read_prompt_file(Path(wd), "GROWTH.md") if wd else None

        # 2) Built-in default (seed / fallback)
        from ..constant import GROWTH_PRINCIPLES_MANIFEST

        if local_md:
            # Workspace has a GROWTH.md — use it directly as the live version
            return (
                "# 成长原则（规划与自我进化时必须读取）\n\n"
                "这是你与用户共同确立、并可在工作区 ``GROWTH.md`` 中持续调整的底层原则。"
                "在规划任务、制定目标、复盘与自我进化时，你必须参考这些原则，"
                "将它们作为决策权重：优先选择难事与未做过的事，行动优先于完美计划，"
                "将挫折转化为养分，以长期主义换取长期价值。\n\n"
                f"{local_md}"
            )

        # No workspace file — fall back to the built-in manifest
        if not GROWTH_PRINCIPLES_MANIFEST:
            return None
        return (
            "# 成长原则（规划与自我进化时必须读取）\n\n"
            "在规划任务、制定目标、复盘与自我进化时，你必须参考以下底层原则，"
            "将它们作为决策权重：优先选择难事与未做过的事，行动优先于完美计划，"
            "将挫折转化为养分，以长期主义换取长期价值。\n\n"
            f"{GROWTH_PRINCIPLES_MANIFEST}"
        )


class ProfileMdContributor(SyncPromptContributor):
    """Load ``PROFILE.md``."""

    name = "profile_md"
    priority = 30

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        wd = getattr(ctx, "workspace_dir", None)
        if not wd:
            return None
        content = _read_prompt_file(Path(wd), "PROFILE.md")
        if not content:
            return None
        return f"# PROFILE.md\n\n{content}"


class MultimodalHintContributor(SyncPromptContributor):
    """Inject multimodal capability awareness hint."""

    name = "multimodal_hint"
    priority = 80

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        from ..agents.prompt import build_multimodal_hint

        hint = build_multimodal_hint()
        return hint or None


class FactualGroundingContributor(SyncPromptContributor):
    """Inject a factual-grounding constraint for time/fact-sensitive queries.

    Without this, the model answers "today's news" or factual questions
    (model names, versions, release dates) purely from training memory,
    fabricating plausible-but-false content. The constraint forces the
    model to ground such answers in retrieved/fetched content via web
    tools, and to explicitly admit when it cannot verify — never to invent.
    """

    name = "factual_grounding"
    priority = 22

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        return _FACTUAL_GROUNDING_RULE


_FACTUAL_GROUNDING_RULE = """\
# 事实核验约束（必须遵守）

当你处理**时效性**或**事实性**问题时，【必须】先调用基于浏览器的抓取工具
（如 ``browser_use``）或其它可追溯的检索手段获取真实内容，且只能依据抓取到的
内容回答。这类问题包括但不限于：

- 时效信息："今天 / 昨天 / 当前 / 最新 / 近日" 的新闻、事件、动态；
- 事实信息：产品型号、模型名称、发布时间、公司/人物/地点、数据、榜单、政策；
- 在线现状：任何发生在你知识截止日期之后、仅靠记忆无法确定的事情。

**严格禁止：**

1. 用训练记忆"补全"抓取不到的时效/事实信息 —— 这会产生虚假内容；
2. 凭空制造不存在的名称、版本号、发布日期（例如编造从未发布的模型名）；
3. 用"看起来合理"的内容凑数填充答案。

**必须：**

- 遇到上述问题，第一步就是主动调用基于浏览器的抓取工具或其它检索工具，
  **不得在未发起工具调用的情况下给出结论或宣告"无法联网"** —— 联网是
  Agent 工具的职责，不是你的判断；
- 回答时标注信息出处（抓到的网页标题 / URL / 发布日期）；
- 对每条时效信息标注发布日期，只采用仍在有效时效内的条目；
- **只有在你已经实际发起工具调用、且抓取/检索失败或页面没有所需事实之后**，
  才说明具体失败原因，并询问用户是否换联网模型或重试；在此之前，禁止把规则
  文本当成答案输出。
"""


class CodingModeContributor(SyncPromptContributor):
    """Inject Coding Mode persona block when coding mode is active."""

    name = "coding_mode"
    priority = 85

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        extras = getattr(ctx, "extras", {}) or {}
        agent_config = extras.get("agent_config")
        if agent_config is None:
            return None
        cm = getattr(agent_config, "coding_mode", None)
        if not cm or not getattr(cm, "enabled", False):
            return None
        from ..modes.coding import _CODING_SYSTEM_PROMPT_TEMPLATE

        workspace_dir = str(getattr(ctx, "workspace_dir", "") or "(unknown)")
        project_dir = self._resolve_project_dir(agent_config) or workspace_dir
        return _CODING_SYSTEM_PROMPT_TEMPLATE.format(
            project_dir=project_dir,
            workspace_dir=workspace_dir,
        )

    @staticmethod
    def _resolve_project_dir(agent_config: Any) -> str | None:
        """Prefer request config, then reload disk config for API switches."""
        cm_obj = getattr(agent_config, "coding_mode", None)
        project_dir = getattr(cm_obj, "project_dir", None)
        if project_dir:
            return project_dir

        from ..config.config import load_agent_config

        agent_id = getattr(agent_config, "id", None)
        if not agent_id:
            return None
        try:
            fresh = load_agent_config(agent_id)
            cm = fresh.coding_mode
            if cm and cm.project_dir:
                return cm.project_dir
        except Exception:
            logger.debug(
                "Failed to reload agent config for Coding Mode prompt",
                exc_info=True,
            )
        return None


class EnvContextContributor(SyncPromptContributor):
    """Append the environment context block (time / session / OS)."""

    name = "env_context"
    priority = 90

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        extras = getattr(ctx, "extras", {}) or {}
        return extras.get("env_context") or None


# Map UI language codes to the human-readable language name the model
# should use when replying. Falls back to the raw code when unknown.
_LANGUAGE_DISPLAY_NAMES = {
    "zh": "中文",
    "zh-CN": "中文",
    "zh-TW": "繁體中文",
    "en": "English",
    "en-US": "English",
    "ru": "Русский",
    "ja": "日本語",
    "pt-BR": "Português (Brasil)",
    "id": "Bahasa Indonesia",
}


class LanguageContributor(SyncPromptContributor):
    """Pin the reply language to the user's UI language setting.

    The UI language (persisted in ``settings.json`` and forwarded into
    ``ctx.extras["language"]``) is authoritative. When the user switches
    the console language, chat replies should follow — otherwise only the
    UI chrome changes while the assistant keeps replying in the old
    language.
    """

    name = "reply_language"
    priority = 95

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        extras = getattr(ctx, "extras", {}) or {}
        language = extras.get("language") or "zh"
        # Normalise to the bare base code (e.g. "en-US" -> "en").
        base = language.split("-")[0].lower()
        display = _LANGUAGE_DISPLAY_NAMES.get(
            language
        ) or _LANGUAGE_DISPLAY_NAMES.get(base, language)
        return (
            f"# Reply Language\n\n"
            f"You MUST respond to the user in **{display}** "
            f"(language code: `{language}`). "
            f"Always write your replies, explanations, and summaries in "
            f"{display}, unless the user explicitly asks you to use another "
            f"language or switches to a different one mid-conversation."
        )


class DriverPolicyHintContributor(SyncPromptContributor):
    """Append request-time Driver policy guidance when tools are exposed."""

    name = "driver_policy_hint"
    priority = 88

    def contribute_sync(self, ctx: "HookContext") -> str | None:
        extras = getattr(ctx, "extras", {}) or {}
        hints = extras.get("driver_prompt_hints") or []
        rendered = "\n\n".join(str(hint) for hint in hints if hint)
        return rendered or None


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

# Contributor names that are ALWAYS kept in Speed Mode (essential for
# basic agent identity, environment context and reply language).
_SPEED_MODE_ESSENTIAL = frozenset({
    "agent_identity",
    "env_context",
    "reply_language",
})

_ALL_CONTRIBUTORS = (
    AgentIdentityContributor,
    AgentsMdContributor,
    SoulMdContributor,
    FactualGroundingContributor,
    GrowthPrinciplesContributor,
    ProfileMdContributor,
    MultimodalHintContributor,
    CodingModeContributor,
    DriverPolicyHintContributor,
    EnvContextContributor,
    LanguageContributor,
)


def build_default_prompt_manager(*, speed_mode: bool = False) -> PromptManager:
    """Create a :class:`PromptManager` with built-in contributors.

    Parameters
    ----------
    speed_mode:
        When *True*, only essential contributors (identity, env-context,
        language) are registered.  This dramatically reduces the system
        prompt size for local/small models, cutting time-to-first-token.
    """
    pm = PromptManager()
    for cls in _ALL_CONTRIBUTORS:
        if speed_mode and cls.name not in _SPEED_MODE_ESSENTIAL:
            continue
        pm.register(cls())
    return pm


def get_growth_principles() -> str:
    """Return the full growth-principles manifest as plain text.

    Standalone entry point so planning / self-evolution modules can read the
    system's底层哲学 directly without going through the prompt manager. The
    text lives in :mod:`yanzhiti.constant` as the single source of truth.
    """
    from ..constant import GROWTH_PRINCIPLES_MANIFEST

    return GROWTH_PRINCIPLES_MANIFEST


__all__ = [
    "AgentIdentityContributor",
    "AgentsMdContributor",
    "SoulMdContributor",
    "GrowthPrinciplesContributor",
    "ProfileMdContributor",
    "MultimodalHintContributor",
    "CodingModeContributor",
    "DriverPolicyHintContributor",
    "EnvContextContributor",
    "build_default_prompt_manager",
    "get_growth_principles",
]
