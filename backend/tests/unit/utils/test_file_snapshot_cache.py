# -*- coding: utf-8 -*-
"""FileSnapshotCache 单元测试 + prompt_contributors 缓存接入验证。

对照上游 QwenPaw：``utils/file_snapshot_cache.py``（有界进程级不可变
文件字节快照缓存，按 stat 签名廉价判变）。
"""
# pylint: disable=protected-access
import time

import pytest

from yanzhiti.utils.file_snapshot_cache import (
    FileSnapshotCache,
    get_file_snapshot_cache,
)


def _write(path, text):
    path.write_text(text, encoding="utf-8")
    return path


def test_get_bytes_returns_content(tmp_path):
    f = _write(tmp_path / "a.md", "hello")
    cache = FileSnapshotCache()

    snapshot = cache.get_bytes(f)

    assert snapshot.data == b"hello"
    assert snapshot.stable is True


def test_second_read_is_cache_hit(tmp_path):
    f = _write(tmp_path / "a.md", "hello")
    cache = FileSnapshotCache()

    first = cache.get_bytes(f)
    second = cache.get_bytes(f)

    assert first is second
    stats = cache.stats()
    assert stats.hits == 1
    assert stats.misses == 1


def test_content_change_invalidates_entry(tmp_path):
    f = _write(tmp_path / "a.md", "v1")
    cache = FileSnapshotCache()
    assert cache.get_bytes(f).data == b"v1"

    # mtime_ns 粒度足够时同秒内改写也能被判变；保险起见再触碰一次
    time.sleep(0.01)
    _write(f, "v2")

    assert cache.get_bytes(f).data == b"v2"


def test_missing_file_raises_and_records_error(tmp_path):
    cache = FileSnapshotCache()

    with pytest.raises(OSError):
        cache.get_bytes(tmp_path / "missing.md")

    assert cache.stats().load_errors == 1


def test_invalidate_and_clear(tmp_path):
    f = _write(tmp_path / "a.md", "data")
    cache = FileSnapshotCache()
    cache.get_bytes(f)

    assert cache.invalidate(f) is True
    assert cache.invalidate(f) is False

    cache.get_bytes(f)
    cache.clear()
    assert cache.stats().entries == 0


def test_lru_eviction_by_entries(tmp_path):
    cache = FileSnapshotCache(max_entries=2, max_bytes=64 * 1024 * 1024)
    files = [_write(tmp_path / f"f{i}.txt", str(i)) for i in range(3)]

    for f in files:
        cache.get_bytes(f)

    stats = cache.stats()
    assert stats.entries <= 2
    assert stats.evictions >= 1


def test_oversized_file_not_cached(tmp_path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (128 * 1024))
    cache = FileSnapshotCache(max_entries=8, max_bytes=64 * 1024)

    snapshot = cache.get_bytes(big)

    assert snapshot.data == b"x" * (128 * 1024)
    assert cache.stats().entries == 0


def test_process_wide_singleton():
    assert get_file_snapshot_cache() is get_file_snapshot_cache()


def test_read_prompt_file_uses_snapshot_cache(tmp_path, monkeypatch):
    from yanzhiti.runtime import prompt_contributors as pc
    from yanzhiti.utils import file_snapshot_cache as fsc_module

    cache = FileSnapshotCache()
    monkeypatch.setattr(fsc_module, "get_file_snapshot_cache", lambda: cache)

    ws = tmp_path / "ws"
    ws.mkdir()
    _write(ws / "AGENTS.md", "# agents\n\nbody")

    assert pc._read_prompt_file(ws, "AGENTS.md") == "# agents\n\nbody"
    assert pc._read_prompt_file(ws, "AGENTS.md") == "# agents\n\nbody"
    assert cache.stats().hits == 1

    time.sleep(0.01)
    _write(ws / "AGENTS.md", "# agents\n\nupdated")
    assert pc._read_prompt_file(ws, "AGENTS.md").endswith("updated")
    assert cache.stats().misses >= 2


def test_read_prompt_file_rejects_escape_path(tmp_path):
    from yanzhiti.runtime import prompt_contributors as pc

    outside = _write(tmp_path / "evil.md", "secret")
    ws = tmp_path / "ws"
    ws.mkdir()

    assert pc._read_prompt_file(ws, "../evil.md") is None
    assert outside.exists()


def test_decode_text_bytes_fallback_gbk():
    from yanzhiti.agents.utils.file_handling import (
        decode_text_bytes_with_encoding_fallback,
    )

    raw = "中文内容".encode("gbk")
    assert decode_text_bytes_with_encoding_fallback(raw) == "中文内容"
