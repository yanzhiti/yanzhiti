# -*- coding: utf-8 -*-
"""Edu-Agent 一等公民插件 —— 闭合 Qwen-MM 效应链终端。

本插件提供两个教学器官：
  * ``skill:edu_agent.cut``    —— 将视频/多模态素材切片成讲解单元
  * ``skill:edu_agent.ingest`` —— 摄入并检索外部内容（视频记忆/ API 理解/搜索）

它与 Qwen-MM-Plugins 各 capability 通过 spacetime 效应链形成**响应式协效应闭环**：
  * qwen_mm video-edit 的 ``tool:qwenmm.video_edit.wan_t2v`` → ``skill:edu_agent.cut``
  * qwen_mm video-memory 的 ``tool:qwenmm.video_memory.get_summary`` → ``skill:edu_agent.ingest``
  * qwen_mm api 的 ``tool:qwenmm.api.vision_chat`` → ``skill:edu_agent.ingest``
  * qwen_mm search 的 ``tool:qwenmm.search.web_search`` → ``skill:edu_agent.ingest``

当任一上游工具被卸载/失效，``invalidate_downstream`` 会级联失效对应 edu_agent 器官，
系统据此可提示/暂停依赖该器官的教学流程（可逆、可感知）。

与 Qwen-MM 的薄客户端不同，edu-agent 是纯逻辑技能（无需外部二进制），其
``load`` 仅挂载技能目录并登记协效应器官；``unload`` 逆序回滚并级联失效下游。
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import List

from .architecture import PluginEntryPoints, PluginManifest, PluginType
from .spacetime import CoEffectSpec, parse_coeffects

logger = logging.getLogger("yanzhiti.plugins.edu_agent")

_THIS_DIR = Path(__file__).resolve().parent
_VENDOR_SKILL = _THIS_DIR / "vendor_qwenmm" / "edu_agent" / "skill"
_MOUNT_TARGET = (
    Path(__file__).resolve().parent.parent
    / "agents"
    / "skills"
    / "edu_agent"
)


class EduAgentPlugin:
    """Edu-Agent 一等公民插件。"""

    plugin_id = "edu-agent"
    version = "1.0.0"
    requires_organs = (
        # 数据流上游：至少一条 Qwen-MM 链路存在即可启课（语义依赖）。
        "tool:qwenmm.video_edit.wan_t2v",
        "tool:qwenmm.video_memory.get_summary",
        "tool:qwenmm.api.vision_chat",
        "tool:qwenmm.search.web_search",
        "tool:qwenmm.read_video",
    )
    provides_organs = (
        "skill:edu_agent.cut",
        "skill:edu_agent.ingest",
    )

    manifest = PluginManifest(
        id=plugin_id,
        name="Edu-Agent",
        version=version,
        type=PluginType.TOOL,
        description=(
            "教学智能体 —— 闭合 Qwen-MM 多模态效应链的终端器官。"
            "提供视频切片讲解(cut)与内容摄入检索(ingest)两项技能，"
            "响应式依赖 Qwen-MM 的视频生成/记忆/API/搜索能力。"
        ),
        author="YANZHITI04",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )

    async def load(self, api) -> None:
        st = api.__spacetime__
        mounted = []

        # 效应 1：挂载技能目录（可逆：卸载时移除软链/副本）。
        async def _effect_mount_skill(s):
            _MOUNT_TARGET.parent.mkdir(parents=True, exist_ok=True)
            if _MOUNT_TARGET.exists() or _MOUNT_TARGET.is_symlink():
                if _MOUNT_TARGET.is_symlink() or _MOUNT_TARGET.is_dir():
                    # 仅当本插件挂载的才清理；这里简单幂等处理。
                    pass
            if _VENDOR_SKILL.exists():
                if _MOUNT_TARGET.is_symlink():
                    _MOUNT_TARGET.unlink()
                elif _MOUNT_TARGET.exists():
                    shutil.rmtree(_MOUNT_TARGET)
                try:
                    os.symlink(str(_VENDOR_SKILL.resolve()), str(_MOUNT_TARGET))
                except (OSError, NotImplementedError):
                    shutil.copytree(_VENDOR_SKILL, _MOUNT_TARGET)
                mounted.append(str(_MOUNT_TARGET))
                logger.info("[EduAgent] mounted skill -> %s", _MOUNT_TARGET)
            return mounted

        async def _undo_mount_skill(s):
            for p in mounted:
                tp = Path(p)
                try:
                    if tp.is_symlink():
                        tp.unlink()
                    elif tp.exists():
                        shutil.rmtree(tp)
                except OSError as exc:  # pragma: no cover - best effort cleanup
                    logger.warning("[EduAgent] undo mount failed: %s", exc)

        st.effect(
            "mount:skill:edu_agent",
            _effect_mount_skill,
            _undo_mount_skill,
        )

        # 效应 2：登记器官协效应（provides/requires）。
        spec = parse_coeffects(self.manifest.meta.get("spacetime", {}))
        await st.reserve(spec)
        await st.commit_coeffects(spec)
        logger.info(
            "[EduAgent] loaded provides=%s requires=%s",
            list(self.provides_organs),
            list(self.requires_organs),
        )

    async def unload(self, api) -> None:
        st = api.__spacetime__
        ledger = getattr(st, "ledger", None)
        resolver = getattr(st, "resolver", None)
        if resolver is not None:
            # 卸载 edu_agent 器官 → 级联失效依赖它的下游（若有）。
            for organ in self.provides_organs:
                ds = await resolver.invalidate_downstream(organ)
                if ds:
                    logger.warning(
                        "[EduAgent] organ=%s invalidated downstream=%s", organ, ds
                    )
            await resolver.drop_channels_of(self.plugin_id, list(self.provides_organs))
        if ledger is not None:
            await ledger.rollback()
        logger.info("[EduAgent] unloaded")


def get_plugins() -> List[EduAgentPlugin]:
    return [EduAgentPlugin()]
