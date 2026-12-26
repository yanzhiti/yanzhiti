# -*- coding: utf-8 -*-
"""端到端验证 loader 主路径的 spacetime 生命周期闭环（断点①回归防护）。

审计结论：插件在 load() 期间经 api.__spacetime__.effect(...) 登记的 on_undo
（如删技能目录、杀 uvx 进程）此前在 loader.unload_plugin 上**完全不触发**——
loader 自造空 ledger 并 rollback 空本子。本测试确认：走 loader 主路径
load_plugin_from_path → unload_plugin 后，插件登记的真实副作用被逆序冲销。
"""
import asyncio
import json
import textwrap
from pathlib import Path

import pytest


PLUGIN_SRC = '''
import os
from pathlib import Path


class Plugin:
    def __init__(self):
        self.manifest = type("M", (), {
            "id": "lifecycle_probe",
            "version": "0.1.0",
            "meta": {"type": "general"},
        })()

    def register(self, api):
        pass

    def load(self, api):
        # 在 load 期间登记一个真实副作用：写一个标记文件，on_undo 删掉它。
        marker = Path(api.config["marker_path"])
        marker.write_text("loaded", encoding="utf-8")
        api.__spacetime__.effect(
            "write_marker",
            on_undo=lambda pid="lifecycle_probe": (
                Path(api.config["marker_path"]).unlink(missing_ok=True)
            ),
        )

    def unload(self, api):
        # 级联失效钩子（与 ledger rollback 互补）。
        api.__spacetime__.drop_channels_of("lifecycle_probe")


plugin = Plugin()
'''


@pytest.fixture
def plugin_pkg(tmp_path, monkeypatch):
    """写一个临时插件目录并返回其路径。"""
    pkg_dir = tmp_path / "lifecycle_probe"
    pkg_dir.mkdir()
    (pkg_dir / "plugin.json").write_text(
        json.dumps(
            {
                "id": "lifecycle_probe",
                "version": "0.1.0",
                "type": "general",
                "entry": {"backend": "plugin.py"},
            }
        ),
        encoding="utf-8",
    )
    (pkg_dir / "plugin.py").write_text(textwrap.dedent(PLUGIN_SRC), encoding="utf-8")
    return pkg_dir


@pytest.fixture
def marker(tmp_path):
    return tmp_path / "marker.txt"


@pytest.mark.asyncio
async def test_loader_load_unload_triggers_registered_undo(plugin_pkg, marker, tmp_path):
    from yanzhiti.plugins.loader import PluginLoader

    install_dir = tmp_path / "installed"
    install_dir.mkdir()
    loader = PluginLoader([install_dir])

    record = await loader.load_plugin_from_path(
        plugin_pkg, config={"marker_path": str(marker)}
    )
    assert record.ledger is not None, "loader must hold the plugin's spacetime ledger"
    # load 已执行：标记文件存在
    assert marker.exists()

    await loader.unload_plugin("lifecycle_probe")
    # 卸载后：插件登记的 on_undo 被触发，标记文件被删（断点①已修）
    assert not marker.exists(), "unload must rollback plugin-registered effects"
    assert "lifecycle_probe" not in loader.get_all_loaded_plugins()


@pytest.mark.asyncio
async def test_loader_rejects_plugin_with_missing_requires(tmp_path):
    """断点②：requires 器官未提供时，load_plugin_from_path 应拒绝上线。"""
    from yanzhiti.plugins.loader import PluginLoader

    pkg_dir = tmp_path / "needs_uvx"
    pkg_dir.mkdir()
    (pkg_dir / "plugin.json").write_text(
        json.dumps(
            {
                "id": "needs_uvx",
                "version": "0.1.0",
                "type": "general",
                "entry": {"backend": "plugin.py"},
                "meta": {"spacetime": {"requires": ["runtime:uvx"]}},
            }
        ),
        encoding="utf-8",
    )
    (pkg_dir / "plugin.py").write_text(
        "class Plugin:\n"
        "    manifest = type('M', (), {'id': 'needs_uvx', 'version': '0.1.0', "
        "'meta': {'type': 'general'}})()\n"
        "    def register(self, api): pass\n"
        "    def load(self, api): pass\n"
        "plugin = Plugin()\n",
        encoding="utf-8",
    )

    install_dir = tmp_path / "installed"
    install_dir.mkdir()
    loader = PluginLoader([install_dir])
    with pytest.raises(ValueError, match="requires organs"):
        await loader.load_plugin_from_path(pkg_dir)
