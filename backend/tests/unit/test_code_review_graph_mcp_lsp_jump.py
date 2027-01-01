# -*- coding: utf-8 -*-
"""Regression: the ``lsp_jump`` MCP tool must not call itself.

2027-01-01 bug: ``mcp_server.lsp_jump`` (the ``@mcp.tool()`` wrapper) shadowed
the ``lsp_jump`` imported from ``.lsp_refine``, and its body called
``lsp_jump(root_p, target, line, character, max_hops=max_hops)`` — i.e. itself.
Every invocation ended in ``RecursionError``.

The module also imported ``mcp.server.fastmcp.FastMCP``, which mcp>=2 renamed
to ``mcp.server.mcpserver.MCPServer``; the import shim keeps the module
importable on both major versions.
"""

from __future__ import annotations

import importlib
import json

import pytest


def _module():
    try:
        return importlib.import_module("yanzhiti.code_review_graph.mcp_server")
    except ImportError as exc:  # pragma: no cover - 依赖缺失时跳过
        pytest.skip(f"code_review_graph mcp_server 不可导入: {exc}")


def test_lsp_jump_tool_delegates_to_impl(tmp_path, monkeypatch):
    mod = _module()
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    calls = {}

    def fake_impl(root, file, line, character, max_hops=3):
        calls["args"] = (root, file, line, character, max_hops)
        return {"definition": {"file": "a.py"}, "callers": [], "callees": [], "hops": 0}

    monkeypatch.setattr(mod, "_lsp_jump_impl", fake_impl)

    out = json.loads(mod.lsp_jump(root=str(tmp_path), file="a.py", line=1, character=5))
    assert out["definition"] == {"file": "a.py"}
    root_arg, file_arg, line, character, max_hops = calls["args"]
    assert root_arg == tmp_path.resolve()
    assert file_arg == (tmp_path / "a.py").resolve()
    assert (line, character, max_hops) == (1, 5, 3)


def test_lsp_jump_tool_returns_json_without_recursion(tmp_path):
    mod = _module()
    (tmp_path / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")

    raw = mod.lsp_jump(root=str(tmp_path), file="a.py", line=1, character=5)
    data = json.loads(raw)
    assert isinstance(data, dict)
