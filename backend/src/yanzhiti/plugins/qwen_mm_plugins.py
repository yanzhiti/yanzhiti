# -*- coding: utf-8 -*-
"""Qwen-MM-Plugins 的一等公民封装（时空可组合插件）。

本模块把阿里通义开源的 Qwen-MM-Plugins 各 capability 接入 YANZHITI04 的
插件系统，使其享有完整的**时空可组合性**：

1. 可逆效应（Reversible Effects）
   - 技能目录落地 / uvx MCP 进程拉起 / 凭据绑定，每一步都经
     ``api.__spacetime__.effect(on_undo=...)`` 登记回滚函数。
   - 卸载或加载失败时按"后进先出"逆序无损回滚，绝不留半残状态。

2. 响应式协效应（Reactive Co-effects）
   - 经 ``meta.spacetime`` 声明 ``provides``（长出的器官）与 ``requires``
     （依赖的器官，缺失则预检拒绝，避免半残）。
   - ``core`` 无外部密钥依赖，最适合优先联调。

3. 效应链（Effect Channels）
   - 除静态 ``provides``/``requires`` 外，支持**数据流级协效应**：某器官
     产出被另一器官消费（如 ``video-edit`` 渲染产物喂给 ``edu-agent``）。
     上游器官失效时，下游消费方经 ``invalidate_downstream`` 收到级联失效。

设计原则：零侵入上游。Qwen-MM-Plugins 仍由其自身 ``.mcp.json`` 经 ``uvx``
拉起，本插件只负责把它包装成 YANZHITI04 内可组合、可热替换、可回滚的器官。
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from .api import PluginApi
from .architecture import PluginEntryPoints, PluginManifest, PluginType
from .spacetime import get_resolver, parse_coeffects

logger = logging.getLogger("yanzhiti.plugins.qwen_mm")

_QWEN_MM_GIT = "git+https://github.com/QwenLM/Qwen-MM-Plugins.git"
_SKILLS_DIR = Path(__file__).resolve().parent.parent / "agents" / "skills"
_VENDOR_DIR = Path(__file__).resolve().parent / "vendor_qwenmm"


class QwenMMPluginBase:
    """Qwen-MM-Plugins capability 通用封装。

    子类只需声明类属性：``plugin_id`` / ``manifest`` / ``capability``
    （vendor 子目录名）/ ``uvx_pkg_spec`` / ``uvx_launch`` /
    ``provides_organs`` / ``requires_organs`` / ``channels``（效应链）。
    """

    plugin_id: str = ""
    manifest: PluginManifest
    capability: str = ""          # vendor_qwenmm/<capability>/skill/SKILL.md
    uvx_pkg_spec: str = ""        # 如 "qwen-mm-plugins[core] @ <git>@<tag>"
    uvx_launch: str = ""          # 如 "qwen-mm-plugins-core"
    provides_organs: Sequence[str] = ()
    requires_organs: Sequence[str] = ()
    channels: Sequence[Sequence[str]] = ()  # ((src_organ, dst_organ), ...)
    needs_dashscope: bool = False
    extra_env: Dict[str, str] = {}     # 如 {"QWEN_MM_AUTOLAUNCH": "1"}
    binary_organ: Optional[str] = None  # 本地二进制器官（blender/freecad 薄客户端）
    binary_env_key: Optional[str] = None  # 如 "BLENDER_PATH"
    binary_search_names: Sequence[str] = ()  # 如 ("blender",)

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen] = None

    async def _noop_command(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"plugin": self.plugin_id, "status": "loaded"}

    def register(self, api: PluginApi) -> None:
        if hasattr(api, "register_control_command"):
            api.register_control_command(
                command_name=f"qwenmm-{self.plugin_id}",
                handler=self._noop_command,
            )

    # -- 时空三柱装载 -----------------------------------------------------

    async def load(self, api: PluginApi) -> None:
        st = api.__spacetime__

        # 效应 1：技能落地（可读能力以 SKILL.md 暴露给智能体）。
        await self._effect_mount_skill(st)

        # 效应 2：uvx MCP server 进程拉起（实际工具进程）。
        await self._effect_spawn_uvx_mcp(st)

        # 效应 3：凭据绑定（仅 DashScope 类需要）。
        if self.needs_dashscope:
            await self._effect_bind_dashscope(st)

        # 效应链：声明数据流级协效应（扩展点）。
        await self._declare_effect_channels()

        # 提交协效应：器官归属登记到全局解析器。
        spec = parse_coeffects(self.manifest.meta)
        await st.commit_coeffects(spec)
        logger.info("[QwenMM:%s] loaded provides=%s", self.plugin_id, list(spec.provides))

    async def unload(self, api: PluginApi) -> None:
        # 级联失效：本插件提供的器官若被下游消费，通知下游。
        resolver = get_resolver()
        for organ in self.provides_organs:
            downstream = await resolver.invalidate_downstream(organ)
            if downstream:
                logger.warning(
                    "[QwenMM:%s] organ=%s invalidated downstream=%s",
                    self.plugin_id,
                    organ,
                    downstream,
                )
        await resolver.drop_channels_of(self.plugin_id, list(self.provides_organs))
        logger.info("[QwenMM:%s] unload requested; effects roll back LIFO", self.plugin_id)

    # -- 可逆效应构造 -----------------------------------------------------

    async def _effect_mount_skill(self, st) -> None:
        skill_src = _VENDOR_DIR / self.capability / "skill" / "SKILL.md"
        skill_dir = _SKILLS_DIR / f"qwenmm_{self.capability}"
        skill_dir.mkdir(parents=True, exist_ok=True)
        dest = skill_dir / "SKILL.md"
        if skill_src.exists():
            shutil.copyfile(skill_src, dest)
        else:
            dest.write_text(
                f"# Qwen-MM {self.capability}\n\n"
                "Use the corresponding qwen-mm-plugins MCP tools.\n",
                encoding="utf-8",
            )

        def _undo() -> None:
            if skill_dir.exists():
                shutil.rmtree(skill_dir, ignore_errors=True)
            logger.info("[QwenMM:%s] skill dir removed: %s", self.plugin_id, skill_dir)

        st.effect(f"mount_skill_{self.plugin_id}", on_undo=_undo)
        logger.info("[QwenMM:%s] skill mounted at %s", self.plugin_id, skill_dir)

    async def _effect_spawn_uvx_mcp(self, st) -> None:
        # 离线/CI 友好：若设置 QWEN_MM_LOCAL_BIN=<dir>，直接用该目录下的
        # <uvx_launch> entry point（无需每次 uvx 远程拉取）。便于已预装环境
        # 的真实 stdio MCP 握手联调。
        local_bin = os.environ.get("QWEN_MM_LOCAL_BIN")
        if local_bin:
            candidate = Path(local_bin) / self.uvx_launch
            cmd = [str(candidate)]
        else:
            cmd = ["uvx", "--from", self.uvx_pkg_spec, self.uvx_launch]
        env = dict(os.environ)
        if self.needs_dashscope:
            env["DASHSCOPE_API_KEY"] = os.environ.get("DASHSCOPE_API_KEY", "")
        # 薄客户端：把本地二进制路径与自动拉起开关注入子进程环境。
        if self.binary_env_key and self.binary_organ:
            binary = os.environ.get(self.binary_env_key) or shutil.which(
                self.binary_search_names[0] if self.binary_search_names else ""
            )
            if binary:
                env[self.binary_env_key] = binary
        env.update(self.extra_env)

        def _undo() -> None:
            proc = self._proc
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                logger.info("[QwenMM:%s] uvx mcp terminated pid=%s", self.plugin_id, proc.pid)

        async def _spawn() -> None:
            if not shutil.which("uvx"):
                logger.error("[QwenMM:%s] uvx missing — 'runtime:uvx' organ absent", self.plugin_id)
                raise FileNotFoundError("uvx not found on PATH")
            if self.needs_dashscope and not env.get("DASHSCOPE_API_KEY"):
                logger.error("[QwenMM:%s] DASHSCOPE_API_KEY absent — 'model:dashscope' organ absent", self.plugin_id)
                raise RuntimeError("DASHSCOPE_API_KEY not configured")
            if self.binary_organ and not (
                env.get(self.binary_env_key or "")
                or any(shutil.which(n) for n in self.binary_search_names)
            ):
                logger.error(
                    "[QwenMM:%s] %s absent — local binary organ missing",
                    self.plugin_id,
                    self.binary_organ,
                )
                raise RuntimeError(f"{self.binary_organ} not found on system")
            self._proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=env,
            )
            logger.info("[QwenMM:%s] uvx mcp spawned pid=%s", self.plugin_id, self._proc.pid)

        st.effect(f"spawn_uvx_mcp_{self.plugin_id}", on_undo=_undo)
        await _spawn()

    async def _effect_bind_dashscope(self, st) -> None:
        # 凭据以 env 形式注入进程；此处登记"凭据已绑定"效应以便审计回滚。
        cred_id = f"dashscope:{self.plugin_id}"

        def _undo() -> None:
            logger.info("[QwenMM:%s] dashscope credential released: %s", self.plugin_id, cred_id)

        st.effect(f"bind_dashscope_{self.plugin_id}", on_undo=_undo)
        logger.info("[QwenMM:%s] dashscope credential attached: %s", self.plugin_id, cred_id)

    async def _declare_effect_channels(self) -> None:
        resolver = get_resolver()
        for src, dst in self.channels:
            await resolver.declare_channel(src, dst)
        if self.channels:
            logger.info(
                "[QwenMM:%s] declared %d effect channels", self.plugin_id, len(self.channels)
            )


# -- 具体 capability 插件 -------------------------------------------------


class QwenMMCorePlugin(QwenMMPluginBase):
    plugin_id = "qwen-mm-plugins-core"
    capability = "core"
    uvx_pkg_spec = f"qwen-mm-plugins[core] @ {_QWEN_MM_GIT}@qwen-mm-plugins-core-v1.0.2"
    uvx_launch = "qwen-mm-plugins-core"
    # 经实测 stdio MCP 握手，core capability 实际暴露 7 个工具
    # （read_image/media_info/read_video/visualize/crop/draw_bbox/save_view）；
    # 上游明确 core 为 local file I/O only，PDF/3D 为 visualize 渲染能力而非
    # 独立工具名，故 provides_organs 以真实工具为准，避免协效应误导。
    provides_organs = (
        "tool:qwenmm.read_image",
        "tool:qwenmm.read_video",
        "tool:qwenmm.media_info",
        "tool:qwenmm.visualize",
        "tool:qwenmm.crop",
        "tool:qwenmm.draw_bbox",
        "tool:qwenmm.save_view",
        "skill:qwenmm.core",
    )
    requires_organs = ("runtime:uvx", "model:base")
    # 核心产出的视频读取器官，可作为下游（edu-agent 等）消费的源头。
    channels = (("tool:qwenmm.read_video", "skill:edu_agent.ingest"),)

    manifest = PluginManifest(
        id=plugin_id,
        name="Qwen-MM-Plugins: Core",
        version="1.0.2",
        type=PluginType.TOOL,
        description=(
            "Qwen-MM-Plugins core capability — 动态分辨率多模态媒体读取"
            "（图像/视频/PDF/3D），为纯文本智能体注入原生视觉能力。"
        ),
        author="QwenLM (packaged by YANZHITI04)",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )


class QwenMMVideoEditPlugin(QwenMMPluginBase):
    plugin_id = "qwen-mm-plugins-video-edit"
    capability = "video_edit"
    uvx_pkg_spec = f"qwen-mm-plugins[video-edit] @ {_QWEN_MM_GIT}@qwen-mm-plugins-video-edit-v1.0.1"
    uvx_launch = "qwen-mm-plugins-video-edit"
    # 经实测 stdio MCP 握手，video-edit 实际暴露 5 个工具（见 probe_one.py）：
    # happyhorse / qwen_image / qwen_tts / wan_s2v / wan_t2v。
    provides_organs = (
        "tool:qwenmm.video_edit.qwen_image",
        "tool:qwenmm.video_edit.qwen_tts",
        "tool:qwenmm.video_edit.wan_t2v",
        "tool:qwenmm.video_edit.wan_s2v",
        "tool:qwenmm.video_edit.happyhorse",
        "skill:qwenmm.video_edit",
    )
    requires_organs = ("runtime:uvx", "model:dashscope")
    needs_dashscope = True
    # 效应链：渲染产物被 edu-agent 切片消费；编辑依赖 core 的媒体读取。
    channels = (
        ("tool:qwenmm.video_edit.wan_t2v", "skill:edu_agent.cut"),
        ("tool:qwenmm.read_video", "tool:qwenmm.video_edit.wan_s2v"),
    )

    manifest = PluginManifest(
        id=plugin_id,
        name="Qwen-MM-Plugins: Video Edit",
        version="1.0.1",
        type=PluginType.TOOL,
        description=(
            "Qwen-MM-Plugins video-edit capability — 基于既有素材的专业级"
            "视频剪辑/合成/字幕/配音（HyperFrames 渲染），需 DashScope。"
        ),
        author="QwenLM (packaged by YANZHITI04)",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )


class QwenMMVideoMemoryPlugin(QwenMMPluginBase):
    plugin_id = "qwen-mm-plugins-video-memory"
    capability = "video_memory"
    uvx_pkg_spec = f"qwen-mm-plugins[video-memory] @ {_QWEN_MM_GIT}@qwen-mm-plugins-video-memory-v1.0.1"
    uvx_launch = "qwen-mm-plugins-video-memory"
    # 经实测 stdio MCP 握手，video-memory 实际暴露 9 个工具：
    # enumerate_events / get_macro_events / get_subgraph / get_summary /
    # get_super_events / search_asr_text / search_by_time / search_nodes /
    # search_ocr_text。
    provides_organs = (
        "tool:qwenmm.video_memory.search_ocr_text",
        "tool:qwenmm.video_memory.search_asr_text",
        "tool:qwenmm.video_memory.search_by_time",
        "tool:qwenmm.video_memory.search_nodes",
        "tool:qwenmm.video_memory.get_summary",
        "tool:qwenmm.video_memory.enumerate_events",
        "tool:qwenmm.video_memory.get_macro_events",
        "tool:qwenmm.video_memory.get_super_events",
        "tool:qwenmm.video_memory.get_subgraph",
        "skill:qwenmm.video_memory",
    )
    requires_organs = ("runtime:uvx", "model:dashscope")
    needs_dashscope = True
    # 效应链：记忆检索结果可喂给 edu-agent 做讲解切片。
    channels = (
        ("tool:qwenmm.video_memory.get_summary", "skill:edu_agent.ingest"),
        ("tool:qwenmm.read_video", "tool:qwenmm.video_memory.search_by_time"),
    )

    manifest = PluginManifest(
        id=plugin_id,
        name="Qwen-MM-Plugins: Video Memory",
        version="1.0.1",
        type=PluginType.TOOL,
        description=(
            "Qwen-MM-Plugins video-memory capability — 超长视频分层记忆与"
            "问答/片段检索/事实核验（Qwen-VL 理解），需 DashScope。"
        ),
        author="QwenLM (packaged by YANZHITI04)",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )


class QwenMMBlenderPlugin(QwenMMPluginBase):
    plugin_id = "qwen-mm-plugins-blender"
    capability = "blender"
    uvx_pkg_spec = f"qwen-mm-plugins[blender] @ {_QWEN_MM_GIT}@qwen-mm-plugins-blender-v1.0.1"
    uvx_launch = "qwen-mm-plugins-blender"
    # 经实测 stdio MCP 握手，blender 实际暴露 22 个工具（建模/材质/灯光/渲染/
    # 资产下载/3D 生成等）。代表性列出核心工具保持协效应精确且不过冗长。
    provides_organs = (
        "tool:qwenmm.blender.execute_blender_code",
        "tool:qwenmm.blender.get_scene_info",
        "tool:qwenmm.blender.get_object_info",
        "tool:qwenmm.blender.get_viewport_screenshot",
        "tool:qwenmm.blender.set_texture",
        "tool:qwenmm.blender.generate_hyper3d_model_via_text",
        "tool:qwenmm.blender.download_polyhaven_asset",
        "skill:qwenmm.blender",
    )
    # 薄客户端：依赖本地运行的 Blender 实例（带 blender-mcp addon）。
    requires_organs = ("runtime:uvx", "runtime:blender")
    binary_organ = "runtime:blender"
    binary_env_key = "BLENDER_PATH"
    binary_search_names = ("blender",)
    extra_env = {"QWEN_MM_AUTOLAUNCH": "1"}

    manifest = PluginManifest(
        id=plugin_id,
        name="Qwen-MM-Plugins: Blender",
        version="1.0.1",
        type=PluginType.TOOL,
        description=(
            "Qwen-MM-Plugins blender capability — 以运行 Python 的方式在"
            " Blender 中建模/材质/灯光/渲染（薄客户端，需本地 Blender 实例）。"
        ),
        author="QwenLM (packaged by YANZHITI04)",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )


class QwenMMFreeCADPlugin(QwenMMPluginBase):
    plugin_id = "qwen-mm-plugins-freecad"
    capability = "freecad"
    uvx_pkg_spec = f"qwen-mm-plugins[freecad] @ {_QWEN_MM_GIT}@qwen-mm-plugins-freecad-v1.0.1"
    uvx_launch = "qwen-mm-plugins-freecad"
    # 经实测 stdio MCP 握手，freecad 实际暴露 14 个工具（参数化建模/装配/
    # 工程图/STEP-STL 导入导出/FEM 分析等）。代表性列出核心工具。
    provides_organs = (
        "tool:qwenmm.freecad.execute_code",
        "tool:qwenmm.freecad.create_document",
        "tool:qwenmm.freecad.create_object",
        "tool:qwenmm.freecad.edit_object",
        "tool:qwenmm.freecad.get_objects",
        "tool:qwenmm.freecad.run_fem_analysis",
        "tool:qwenmm.freecad.insert_part_from_library",
        "skill:qwenmm.freecad",
    )
    # 薄客户端：依赖本地运行的 FreeCAD 实例（带 FreeCADMCP addon）。
    requires_organs = ("runtime:uvx", "runtime:freecad")
    binary_organ = "runtime:freecad"
    binary_env_key = "FREECAD_PATH"
    binary_search_names = ("freecad", "FreeCAD")
    extra_env = {"QWEN_MM_AUTOLAUNCH": "1"}

    manifest = PluginManifest(
        id=plugin_id,
        name="Qwen-MM-Plugins: FreeCAD",
        version="1.0.1",
        type=PluginType.TOOL,
        description=(
            "Qwen-MM-Plugins freecad capability — 参数化 CAD 建模/装配/工程图"
            "/STEP-STL 导入导出/FEM 分析（薄客户端，需本地 FreeCAD 实例）。"
        ),
        author="QwenLM (packaged by YANZHITI04)",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )


class QwenMMApiPlugin(QwenMMPluginBase):
    plugin_id = "qwen-mm-plugins-api"
    capability = "api"
    uvx_pkg_spec = f"qwen-mm-plugins[api] @ {_QWEN_MM_GIT}@qwen-mm-plugins-api-v1.0.1"
    uvx_launch = "qwen-mm-plugins-api"
    # 经实测 stdio MCP 握手，api 实际暴露 12 个工具（视觉/语音/多模态理解）。
    # 代表性列出核心工具。
    provides_organs = (
        "tool:qwenmm.api.vision_chat",
        "tool:qwenmm.api.ocr",
        "tool:qwenmm.api.grounding",
        "tool:qwenmm.api.transcribe_audio",
        "tool:qwenmm.api.omni_asr",
        "tool:qwenmm.api.segmentation",
        "skill:qwenmm.api",
    )
    requires_organs = ("runtime:uvx", "model:dashscope")
    needs_dashscope = True
    # 效应链：api 的视觉/语音理解能力可喂给 edu-agent 做内容讲解。
    channels = (
        ("tool:qwenmm.api.vision_chat", "skill:edu_agent.ingest"),
        ("tool:qwenmm.read_image", "tool:qwenmm.api.vision_chat"),
    )

    manifest = PluginManifest(
        id=plugin_id,
        name="Qwen-MM-Plugins: API",
        version="1.0.1",
        type=PluginType.TOOL,
        description=(
            "Qwen-MM-Plugins api capability — 通义多模态云端 API 封装"
            "（视觉理解/ OCR / 语音识别 / 分割 / grounding，需 DASHSCOPE_API_KEY）。"
        ),
        author="QwenLM (packaged by YANZHITI04)",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )


class QwenMMSearchPlugin(QwenMMPluginBase):
    plugin_id = "qwen-mm-plugins-search"
    capability = "search"
    uvx_pkg_spec = f"qwen-mm-plugins[search] @ {_QWEN_MM_GIT}@qwen-mm-plugins-search-v1.0.1"
    uvx_launch = "qwen-mm-plugins-search"
    # 经实测 stdio MCP 握手，search 实际暴露 3 个工具。
    provides_organs = (
        "tool:qwenmm.search.web_search",
        "tool:qwenmm.search.image_search",
        "tool:qwenmm.search.web_extractor",
        "skill:qwenmm.search",
    )
    requires_organs = ("runtime:uvx", "model:dashscope")
    needs_dashscope = True
    # 效应链：搜索结果可喂给 edu-agent 做资料查证/讲解切片。
    channels = (
        ("tool:qwenmm.search.web_search", "skill:edu_agent.ingest"),
    )

    manifest = PluginManifest(
        id=plugin_id,
        name="Qwen-MM-Plugins: Search",
        version="1.0.1",
        type=PluginType.TOOL,
        description=(
            "Qwen-MM-Plugins search capability — 联网搜索/图片搜索/网页抓取"
            "（需 DASHSCOPE_API_KEY）。"
        ),
        author="QwenLM (packaged by YANZHITI04)",
        entry=PluginEntryPoints(),
        meta={
            "spacetime": {
                "provides": list(provides_organs),
                "requires": list(requires_organs),
            }
        },
    )


PLUGINS: List[QwenMMPluginBase] = [
    QwenMMCorePlugin(),
    QwenMMVideoEditPlugin(),
    QwenMMVideoMemoryPlugin(),
    QwenMMBlenderPlugin(),
    QwenMMFreeCADPlugin(),
    QwenMMApiPlugin(),
    QwenMMSearchPlugin(),
]


def get_plugins() -> List[QwenMMPluginBase]:
    """返回本模块导出的所有一等公民插件实例。"""
    return PLUGINS
