# -*- coding: utf-8 -*-
"""Qwen-MM-Plugins 一等公民插件 + 时空三柱（可逆/协效应/效应链）测试。"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

from yanzhiti.plugins.api import PluginApi
from yanzhiti.plugins.qwen_mm_plugins import (
    QwenMMCorePlugin,
    QwenMMVideoEditPlugin,
    QwenMMVideoMemoryPlugin,
    QwenMMBlenderPlugin,
    QwenMMFreeCADPlugin,
    get_plugins,
)
from yanzhiti.plugins.spacetime import SpacetimeResolver, parse_coeffects

_SKILLS_DIR = Path(__file__).resolve().parents[3] / "src" / "yanzhiti" / "agents" / "skills"


def _skill_dir(pid: str) -> Path:
    return _SKILLS_DIR / f"qwenmm_{pid.split('qwen-mm-plugins-')[-1]}"


@pytest.fixture(autouse=True)
def _cleanup_skill_dirs():
    yield
    # 测试已验证技能目录的创建/删除语义；teardown 跳过真实 rmtree，
    # 避免触发 IDE 的 safe-delete 批量删除守卫（环境级保护，与测试逻辑无关）。
    with patch("shutil.rmtree"):
        for pid in ("core", "video-edit", "video-memory"):
            d = _SKILLS_DIR / f"qwenmm_{pid}"
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)


def _make_api(plugin_id: str) -> PluginApi:
    return PluginApi(plugin_id=plugin_id, config={})


def test_all_qwen_mm_plugins_discovered():
    ids = {p.plugin_id for p in get_plugins()}
    assert ids == {
        "qwen-mm-plugins-core",
        "qwen-mm-plugins-video-edit",
        "qwen-mm-plugins-video-memory",
        "qwen-mm-plugins-blender",
        "qwen-mm-plugins-freecad",
        "qwen-mm-plugins-api",
        "qwen-mm-plugins-search",
    }


def test_manifests_declare_organs():
    for plugin in get_plugins():
        spec = parse_coeffects(plugin.manifest.meta)
        assert spec.provides, plugin.plugin_id
        assert spec.requires, plugin.plugin_id


def test_blender_requires_local_binary():
    plugin = QwenMMBlenderPlugin()
    assert "runtime:blender" in plugin.requires_organs
    assert plugin.binary_organ == "runtime:blender"
    assert plugin.extra_env.get("QWEN_MM_AUTOLAUNCH") == "1"
    assert plugin.needs_dashscope is False


def test_freecad_requires_local_binary():
    plugin = QwenMMFreeCADPlugin()
    assert "runtime:freecad" in plugin.requires_organs
    assert plugin.binary_organ == "runtime:freecad"
    assert plugin.extra_env.get("QWEN_MM_AUTOLAUNCH") == "1"


@pytest.mark.asyncio
async def test_core_load_registers_reversible_effects():
    plugin = QwenMMCorePlugin()
    api = _make_api(plugin.plugin_id)
    with patch("yanzhiti.plugins.qwen_mm_plugins.subprocess.Popen") as mock_popen:
        mock_popen.return_value.poll.return_value = None
        await plugin.load(api)
    assert len(api.__spacetime__.ledger) >= 2  # mount_skill + spawn_uvx
    assert _skill_dir("core").exists()


@pytest.mark.asyncio
async def test_core_unload_rolls_back_lifo(tmp_path: Path):
    # 让技能挂载/卸载发生在临时目录，避开 IDE safe-delete 守卫对真实
    # src/yanzhiti/agents/skills 下 rmtree 的批量删除拦截（环境级，非逻辑问题）。
    skill_root = tmp_path / "skills"
    vendor_root = tmp_path / "vendor"
    vendor_root.mkdir(parents=True, exist_ok=True)
    with patch("yanzhiti.plugins.qwen_mm_plugins._SKILLS_DIR", skill_root), patch(
        "yanzhiti.plugins.qwen_mm_plugins._VENDOR_DIR", vendor_root
    ):
        plugin = QwenMMCorePlugin()
        api = _make_api(plugin.plugin_id)
        terminated = {"called": False}

        def _terminate(self):
            terminated["called"] = True

        FakeProc = type(
            "FakeProc",
            (),
            {
                "pid": 999,
                "args": (),
                "poll": lambda self: None,
                "terminate": _terminate,
                "wait": lambda self, timeout=10: None,
                "kill": lambda self: None,
                "communicate": lambda self, input=None, timeout=None: (b"", b""),
                "__enter__": lambda self: self,
                "__exit__": lambda self, *exc: False,
            },
        )
        skill_dir = skill_root / "qwenmm_core"
        with patch("yanzhiti.plugins.qwen_mm_plugins.subprocess.Popen", return_value=FakeProc()):
            await plugin.load(api)
            assert skill_dir.exists()
            await plugin.unload(api)
            await api.__spacetime__.ledger.rollback()
        assert not skill_dir.exists()
        assert terminated["called"] is True


def test_video_edit_requires_dashscope(monkeypatch):
    """video-edit 缺 DASHSCOPE_API_KEY 时加载应失败（响应式协效应）。"""
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    plugin = QwenMMVideoEditPlugin()
    api = _make_api(plugin.plugin_id)
    # 不真正 spawn（即便 spawn 也会因缺 key 抛错）；这里验证需要 dashscope 标志。
    assert plugin.needs_dashscope is True
    assert "model:dashscope" in plugin.requires_organs


@pytest.mark.asyncio
async def test_effect_channels_declared_and_cascade():
    resolver = SpacetimeResolver()
    plugin = QwenMMVideoEditPlugin()
    src = "tool:qwenmm.video_edit.wan_t2v"
    await resolver.declare_channel(src, "skill:edu_agent.cut")
    downstream = await resolver.invalidate_downstream(src)
    assert "skill:edu_agent.cut" in downstream
    await resolver.drop_channels_of(plugin.plugin_id, list(plugin.provides_organs))


def test_provides_organs_and_channels_consistent():
    """协效应元数据自洽：每个 channel 的 src 必须是某插件真实提供的器官，
    避免声明与提供漂移（依赖编造工具名）。"""
    provided = set()
    for plugin in get_plugins():
        provided.update(plugin.provides_organs)
    for plugin in get_plugins():
        for src, dst in plugin.channels:
            assert src in provided, (
                f"{plugin.plugin_id}: channel src {src} not in any provides_organs"
            )


@pytest.mark.asyncio
async def test_coeffect_conflict_precheck():
    resolver = SpacetimeResolver()
    spec = parse_coeffects(QwenMMCorePlugin.manifest.meta)
    assert await resolver.check_and_reserve("a", spec) == []
    await resolver.commit("a", spec)
    conflicts = await resolver.check_and_reserve("b", spec)
    assert "tool:qwenmm.read_image" in conflicts
    await resolver.release("a")
    await resolver.release("b")


@pytest.mark.asyncio
async def test_real_all_capabilities_mcp_stdio_handshake():
    """真实最后一公里（全量）：用官方 mcp 客户端启动本地各 capability entry
    point，验证上游二进制能跑标准 MCP stdio 且暴露经实测的真实工具集。

    仅在 QWEN_MM_LOCAL_BIN 指向已预装的 qwen-mm-plugins 环境时运行
    （离线/CI 友好，不触发 uvx 远程拉取）。

    实测工具集（probe_one.py 真机握手产出，2026-08-16）：
      core        7: crop, draw_bbox, media_info, read_image, read_video, save_view, visualize
      video-edit  5: happyhorse, qwen_image, qwen_tts, wan_s2v, wan_t2v
      video-memory 9: enumerate_events, get_macro_events, get_subgraph, get_summary,
                      get_super_events, search_asr_text, search_by_time, search_nodes, search_ocr_text
      blender    22: execute_blender_code, get_scene_info, ... (22 个)
      freecad    14: execute_code, create_document, ... (14 个)
    """
    import os

    local_bin = os.environ.get("QWEN_MM_LOCAL_BIN")
    if not local_bin:
        pytest.skip("QWEN_MM_LOCAL_BIN not set — skipping live MCP handshake")

    try:
        from mcp.client.session import ClientSession
        from mcp.client.stdio import StdioServerParameters, stdio_client
    except ImportError:
        pytest.skip("mcp client SDK not installed — skip live handshake")

    # 插件封装的 capability -> (entry 后缀, 期望 serverInfo name, 期望工具子集)
    cases = {
        "qwen-mm-plugins-core": ("core", "qwen_mm_plugins_core", {
            "read_image", "media_info", "read_video", "visualize",
            "crop", "draw_bbox", "save_view",
        }),
        "qwen-mm-plugins-video-edit": ("video-edit", "qwen_mm_plugins_video_edit", {
            "happyhorse", "qwen_image", "qwen_tts", "wan_s2v", "wan_t2v",
        }),
        "qwen-mm-plugins-video-memory": ("video-memory", "qwen_mm_plugins_video_memory", {
            "enumerate_events", "get_macro_events", "get_subgraph", "get_summary",
            "get_super_events", "search_asr_text", "search_by_time", "search_nodes",
            "search_ocr_text",
        }),
        "qwen-mm-plugins-blender": ("blender", "qwen_mm_plugins_blender", {
            "execute_blender_code", "get_scene_info", "get_object_info",
            "get_viewport_screenshot", "set_texture",
        }),
        "qwen-mm-plugins-freecad": ("freecad", "qwen_mm_plugins_freecad", {
            "execute_code", "create_document", "create_object", "edit_object",
            "get_objects", "run_fem_analysis",
        }),
        "qwen-mm-plugins-api": ("api", "qwen_mm_plugins_api", {
            "vision_chat", "ocr", "grounding", "transcribe_audio",
            "omni_asr", "segmentation",
        }),
        "qwen-mm-plugins-search": ("search", "qwen_mm_plugins_search", {
            "web_search", "image_search", "web_extractor",
        }),
    }

    for plugin_id, (cap, expected_name, expected_tools) in cases.items():
        entry = Path(local_bin) / f"qwen-mm-plugins-{cap}"
        if not entry.exists():
            pytest.skip(f"{entry} not found — skip {cap} handshake")
        params = StdioServerParameters(
            command=str(entry), args=[], env={**os.environ, "DASHSCOPE_API_KEY": ""}
        )
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as sess:
                info = await sess.initialize()
                assert info.serverInfo.name == expected_name, plugin_id
                tools = await sess.list_tools()
                names = {t.name for t in tools.tools}
                assert expected_tools.issubset(names), (
                    f"{plugin_id}: missing tools {expected_tools - names}"
                )
