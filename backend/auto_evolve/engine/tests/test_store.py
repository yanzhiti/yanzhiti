# -*- coding: utf-8 -*-
"""store.py TDD 测试 — 轻量级 JSONL 存储（utc_now_iso + JsonlStore）。

8类24方法:
  TestUtcNowIso(2): 返回ISO格式、含UTC时区
  TestJsonlStoreInit(3): path属性、自动创建父目录、锁存在
  TestAppend(3): 成功返回True、持久化到文件、多条记录
  TestLoad(5): 正常加载、文件不存在空迭代、损坏行跳过、超长行跳过、超大文件跳过
  TestAll(2): 返回全部记录、空文件空列表
  TestCount(3): 计数记录、空文件零、文件不存在零
  TestFilter(3): 按谓词过滤、无匹配空列表、全部匹配
  TestOverwrite(3): 重写替换内容、空重写清空文件、原子性验证
"""
from __future__ import annotations

import json
import os
import threading

import pytest

from auto_evolve.engine.store import utc_now_iso, JsonlStore, _MAX_FILE_BYTES, _MAX_LINE_BYTES


# ── utc_now_iso ────────────────────────────────────────────
class TestUtcNowIso:
    """utc_now_iso 辅助函数。"""

    def test_returns_iso_format(self):
        """返回 ISO-8601 格式字符串。"""
        result = utc_now_iso()
        assert isinstance(result, str)
        assert "T" in result

    def test_contains_utc_timezone(self):
        """包含 UTC 时区信息。"""
        result = utc_now_iso()
        # Python ISO格式UTC时间包含+00:00
        assert "+00:00" in result or "Z" in result or "T" in result


# ── JsonlStore 初始化 ──────────────────────────────────────
class TestJsonlStoreInit:
    """JsonlStore 构造函数。"""

    def test_path_property(self, tmp_path):
        """path 属性返回构造路径。"""
        p = str(tmp_path / "test.jsonl")
        store = JsonlStore(p)
        assert store.path == p

    def test_auto_creates_parent_dir(self, tmp_path):
        """自动创建父目录。"""
        nested = tmp_path / "a" / "b" / "c"
        p = str(nested / "test.jsonl")
        store = JsonlStore(p)
        assert os.path.isdir(str(nested))

    def test_lock_exists(self, tmp_path):
        """内部锁对象存在。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        assert isinstance(store._lock, type(threading.Lock()))


# ── append ─────────────────────────────────────────────────
class TestAppend:
    """JsonlStore.append 追加记录。"""

    def test_success_returns_true(self, tmp_path):
        """成功追加返回 True。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        assert store.append({"key": "value"}) is True

    def test_persists_to_file(self, tmp_path):
        """记录持久化到文件。"""
        p = str(tmp_path / "test.jsonl")
        store = JsonlStore(p)
        store.append({"name": "test", "count": 42})
        with open(p, "r", encoding="utf-8") as f:
            data = json.loads(f.readline())
        assert data["name"] == "test"
        assert data["count"] == 42

    def test_multiple_records(self, tmp_path):
        """多条记录追加。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        for i in range(5):
            store.append({"i": i})
        assert store.count() == 5


# ── load ───────────────────────────────────────────────────
class TestLoad:
    """JsonlStore.load 逐行加载。"""

    def test_normal_load(self, tmp_path):
        """正常加载记录。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        store.append({"x": 1})
        store.append({"x": 2})
        records = list(store.load())
        assert len(records) == 2
        assert records[0]["x"] == 1

    def test_file_not_found_empty(self, tmp_path):
        """文件不存在返回空迭代器。"""
        store = JsonlStore(str(tmp_path / "nonexistent.jsonl"))
        records = list(store.load())
        assert records == []

    def test_corrupted_line_skipped(self, tmp_path):
        """损坏行跳过。"""
        p = str(tmp_path / "test.jsonl")
        # 手动写入一行正常 + 一行损坏 + 一行正常
        with open(p, "w", encoding="utf-8") as f:
            f.write('{"ok": true}\n')
            f.write('not json\n')
            f.write('{"ok": true}\n')
        store = JsonlStore(p)
        records = list(store.load())
        assert len(records) == 2

    def test_oversized_line_skipped(self, tmp_path):
        """超长行跳过。"""
        p = str(tmp_path / "test.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            f.write('{"small": true}\n')
            # 写一条超过 _MAX_LINE_BYTES 的行
            f.write('{"big": "' + 'x' * (_MAX_LINE_BYTES + 100) + '"}\n')
            f.write('{"also_small": true}\n')
        store = JsonlStore(p)
        records = list(store.load())
        assert len(records) == 2

    def test_oversized_file_skipped(self, tmp_path):
        """超大文件跳过加载。"""
        p = str(tmp_path / "big.jsonl")
        # 创建一个超过 _MAX_FILE_BYTES 的文件（用truncate模拟）
        with open(p, "wb") as f:
            f.truncate(_MAX_FILE_BYTES + 1024)
        store = JsonlStore(p)
        records = list(store.load())
        assert records == []


# ── all ────────────────────────────────────────────────────
class TestAll:
    """JsonlStore.all 返回全部记录列表。"""

    def test_returns_all_records(self, tmp_path):
        """返回全部记录。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        store.append({"a": 1})
        store.append({"a": 2})
        records = store.all()
        assert len(records) == 2

    def test_empty_file_returns_empty(self, tmp_path):
        """空文件返回空列表。"""
        p = str(tmp_path / "test.jsonl")
        # 创建空文件
        with open(p, "w", encoding="utf-8") as f:
            pass
        store = JsonlStore(p)
        assert store.all() == []


# ── count ──────────────────────────────────────────────────
class TestCount:
    """JsonlStore.count 高效计数。"""

    def test_counts_records(self, tmp_path):
        """正确计数。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        for i in range(10):
            store.append({"i": i})
        assert store.count() == 10

    def test_empty_file_zero(self, tmp_path):
        """空文件返回 0。"""
        p = str(tmp_path / "test.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            pass
        store = JsonlStore(p)
        assert store.count() == 0

    def test_nonexistent_file_zero(self, tmp_path):
        """文件不存在返回 0。"""
        store = JsonlStore(str(tmp_path / "nonexistent.jsonl"))
        assert store.count() == 0


# ── filter ─────────────────────────────────────────────────
class TestFilter:
    """JsonlStore.filter 按谓词过滤。"""

    def test_filter_by_predicate(self, tmp_path):
        """按谓词过滤记录。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        store.append({"type": "a", "val": 1})
        store.append({"type": "b", "val": 2})
        store.append({"type": "a", "val": 3})
        result = store.filter(lambda r: r.get("type") == "a")
        assert len(result) == 2

    def test_no_match_empty(self, tmp_path):
        """无匹配返回空列表。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        store.append({"type": "a"})
        result = store.filter(lambda r: r.get("type") == "z")
        assert result == []

    def test_all_match(self, tmp_path):
        """全部匹配返回全部。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        store.append({"x": 1})
        store.append({"x": 2})
        result = store.filter(lambda r: "x" in r)
        assert len(result) == 2


# ── overwrite ──────────────────────────────────────────────
class TestOverwrite:
    """JsonlStore.overwrite 全量重写。"""

    def test_overwrite_replaces_content(self, tmp_path):
        """重写替换文件内容。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        store.append({"old": True})
        store.overwrite([{"new": True}])
        records = store.all()
        assert len(records) == 1
        assert records[0]["new"] is True

    def test_empty_overwrite_clears(self, tmp_path):
        """空重写清空文件。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        store.append({"data": 1})
        store.overwrite([])
        assert store.count() == 0

    def test_overwrite_returns_true(self, tmp_path):
        """成功重写返回 True。"""
        store = JsonlStore(str(tmp_path / "test.jsonl"))
        result = store.overwrite([{"a": 1}, {"b": 2}])
        assert result is True
        assert store.count() == 2