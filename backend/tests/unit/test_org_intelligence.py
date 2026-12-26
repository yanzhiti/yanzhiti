# -*- coding: utf-8 -*-
"""Unit tests for org-intelligence aggregation (principles #1 / #4 run-time view)."""
from __future__ import annotations

import json
from pathlib import Path

from yanzhiti.app.chats.api import aggregate_org_intelligence


def _write_notif(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def test_empty_dir_returns_zero_shape():
    root = Path("/nonexistent/path/org-intel-x")  # rglob on missing dir -> []
    res = aggregate_org_intelligence(root)
    assert res["total"] == 0
    assert res["ok"] == 0
    assert res["success_rate"] is None
    assert res["bound_customers"] == 0
    assert res["by_tool"] == {}
    assert res["recent"] == []


def test_aggregates_across_nested_files(tmp_path: Path):
    # 扁平 + 子目录各一个 notifications.jsonl
    _write_notif(
        tmp_path / "notifications.jsonl",
        [
            {"ts": 3, "tool": "search", "ok": True, "customer_id": "c1"},
            {"ts": 1, "tool": "search", "ok": False, "customer_id": "c1"},
        ],
    )
    _write_notif(
        tmp_path / "sub" / "notifications.jsonl",
        [
            {"ts": 2, "tool": "write", "ok": True, "customer_id": "c2"},
            {"ts": 0, "tool": "unknown", "ok": False},  # 无 customer_id
        ],
    )
    res = aggregate_org_intelligence(tmp_path)
    assert res["total"] == 4
    assert res["ok"] == 2
    assert res["success_rate"] == 0.5
    assert res["bound_customers"] == 2  # c1, c2
    # 按工具分布
    assert res["by_tool"]["search"] == {"ok": 1, "total": 2}
    assert res["by_tool"]["write"] == {"ok": 1, "total": 1}
    assert res["by_tool"]["unknown"] == {"ok": 0, "total": 1}
    # 最近活动按 ts 倒序，最多 50 条
    assert len(res["recent"]) == 4
    assert res["recent"][0]["ts"] == 3
    assert res["recent"][-1]["ts"] == 0


def test_malformed_lines_ignored(tmp_path: Path):
    p = tmp_path / "notifications.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        '{"ts": 1, "tool": "t", "ok": true}\nnot-json\n\n{"ts":2,"tool":"t","ok":false}\n',
        encoding="utf-8",
    )
    res = aggregate_org_intelligence(tmp_path)
    assert res["total"] == 2
    assert res["ok"] == 1
    assert res["by_tool"]["t"] == {"ok": 1, "total": 2}
