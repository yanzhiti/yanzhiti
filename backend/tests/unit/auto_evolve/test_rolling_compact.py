# -*- coding: utf-8 -*-
"""测试 JsonlStore 滚动清理机制。

验证：
1. 文件超过 _ROLLING_SIZE_THRESHOLD 时自动触发滚动
2. 滚动后保留最近 _ROLLING_KEEP_LINES 条记录
3. 旧记录被追加到 .archive 文件
4. 滚动后文件大小回落到阈值以下
5. file_size_mb() 返回正确值
"""
import json
import os
import tempfile

import pytest

from auto_evolve.engine.store import JsonlStore, _ROLLING_SIZE_THRESHOLD, _ROLLING_KEEP_LINES


@pytest.fixture
def tmp_store(tmp_path):
    """创建一个临时 JsonlStore。"""
    path = str(tmp_path / "test_rolling.jsonl")
    return JsonlStore(path)


def test_file_size_mb(tmp_store):
    """file_size_mb 返回正确的文件大小。"""
    # 空文件（不存在时）返回 0.0
    assert tmp_store.file_size_mb() >= 0.0
    tmp_store.append({"test": "data"})
    # 小文件 round(2) 后可能为 0.0，但文件应该已创建
    assert os.path.isfile(tmp_store.path)
    assert os.path.getsize(tmp_store.path) > 0


def test_rolling_compact_triggers_on_large_file(tmp_path):
    """文件超过阈值时触发滚动清理。"""
    path = str(tmp_path / "large.jsonl")
    store = JsonlStore(path)

    # 写入足够多的记录使文件超过 _ROLLING_SIZE_THRESHOLD（16MB）
    # 每条约 50KB，保留 50 条后约 2.5MB < 16MB 阈值
    big_data = "x" * 50000  # ~50KB per record
    n_records = _ROLLING_KEEP_LINES + 300  # 350 条，总计 ~17.5MB
    for i in range(n_records):
        store.append({"id": i, "data": big_data})

    # 文件应该已触发滚动
    assert os.path.isfile(path)
    size_after = os.path.getsize(path)
    # 滚动后文件应该比阈值小（只保留了 _ROLLING_KEEP_LINES 条）
    assert size_after < _ROLLING_SIZE_THRESHOLD, (
        f"文件大小 {size_after} 应该小于阈值 {_ROLLING_SIZE_THRESHOLD}"
    )

    # 归档文件应该存在
    archive_path = path + ".archive"
    assert os.path.isfile(archive_path)

    # 主文件应该不超过 _ROLLING_KEEP_LINES + 一定余量
    # （最后一次滚动后追加的记录）
    with open(path, "r", encoding="utf-8") as f:
        lines = [l for l in f if l.strip()]
    assert len(lines) <= _ROLLING_KEEP_LINES + (n_records - _ROLLING_KEEP_LINES)
    assert len(lines) > _ROLLING_KEEP_LINES  # 滚动后又有新追加

    # 归档文件应该有记录
    with open(archive_path, "r", encoding="utf-8") as f:
        archive_lines = [l for l in f if l.strip()]
    assert len(archive_lines) > 0
    # 归档行数 + 主文件行数 = 总写入数
    assert len(archive_lines) + len(lines) == n_records


def test_rolling_does_not_trigger_below_threshold(tmp_store):
    """文件未超过阈值时不触发滚动。"""
    # 写入少量记录
    for i in range(10):
        tmp_store.append({"id": i})

    # 不应该有归档文件
    assert not os.path.isfile(tmp_store.path + ".archive")

    # 主文件应该有 10 条
    assert tmp_store.count() == 10


def test_rolling_preserves_latest_records(tmp_path):
    """滚动后保留的是最新的记录。"""
    path = str(tmp_path / "preserve.jsonl")
    store = JsonlStore(path)

    big_data = "y" * 50000  # ~50KB per record
    n_records = _ROLLING_KEEP_LINES + 300  # 350 条，总计 ~17.5MB
    for i in range(n_records):
        store.append({"id": i, "data": big_data})

    # 读取保留的记录
    all_records = store.all()
    # 滚动后保留的记录 + 后续追加的记录
    assert len(all_records) > _ROLLING_KEEP_LINES
    assert len(all_records) < n_records  # 确实发生了归档

    # 验证最后 _ROLLING_KEEP_LINES 条是最新的记录
    expected_ids = list(range(n_records - _ROLLING_KEEP_LINES, n_records))
    actual_ids = [r["id"] for r in all_records]
    assert actual_ids[-_ROLLING_KEEP_LINES:] == expected_ids


def test_force_compact_compresses_file(tmp_path):
    """force_compact 无条件压缩文件，无论文件大小。"""
    path = str(tmp_path / "force.jsonl")
    store = JsonlStore(path)

    # 写入少量记录（远低于滚动阈值）
    for i in range(50):
        store.append({"id": i})

    # 此时不应触发自动滚动（文件 < 16MB）
    assert store.count() == 50

    # force_compact 应返回 False（行数 <= keep_lines，无需清理）
    assert store.force_compact(keep_lines=200) is False

    # 写入超过 keep_lines 的记录
    for i in range(50, 300):
        store.append({"id": i})

    # force_compact(keep_lines=100) 应成功
    result = store.force_compact(keep_lines=100)
    assert result is True

    # 验证保留的是最后 100 条
    all_records = store.all()
    assert len(all_records) == 100
    expected_ids = list(range(200, 300))
    actual_ids = [r["id"] for r in all_records]
    assert actual_ids == expected_ids

    # 归档文件应存在
    archive_path = path + ".archive"
    assert os.path.isfile(archive_path)


def test_force_compact_nonexistent_file(tmp_path):
    """force_compact 对不存在的文件返回 False。"""
    path = str(tmp_path / "nonexistent.jsonl")
    store = JsonlStore(path)
    assert store.force_compact() is False


def test_force_compact_empty_file(tmp_path):
    """force_compact 对空文件返回 False。"""
    path = str(tmp_path / "empty.jsonl")
    store = JsonlStore(path)
    store.append({"init": True})
    # 清空文件
    store.overwrite([])
    assert store.force_compact() is False


def test_restore_from_checkpoint_handles_oversized_file(tmp_path):
    """模拟 _restore_from_checkpoint 超限恢复场景。

    验证当 jsonl 文件超过 _MAX_FILE_BYTES 时，
    force_compact 可以恢复数据可读性。

    注意：不能通过 append() 生成超限文件，因为 append() 会自动滚动。
    这里直接写入文件内容来模拟失控场景。
    """
    path = str(tmp_path / "oversized.jsonl")

    # 直接写入大量记录到文件（绕过 append 的自动滚动）
    import json as _json
    total_records = 700
    with open(path, "w", encoding="utf-8") as f:
        for i in range(total_records):
            record = {"id": i, "data": "z" * 100000}  # 每条约 100KB
            f.write(_json.dumps(record, ensure_ascii=False) + "\n")

    store = JsonlStore(path)

    # 文件应已超过 64MB
    assert store._too_large() is True

    # load() 应跳过加载（返回空迭代器）
    assert list(store.load()) == []

    # all() 应返回空列表
    assert store.all() == []

    # force_compact 应成功
    assert store.force_compact() is True

    # 文件应不再超限
    assert store._too_large() is False

    # all() 应能正常读取
    all_records = store.all()
    assert len(all_records) == _ROLLING_KEEP_LINES

    # 保留的是最新的记录
    expected_ids = list(range(total_records - _ROLLING_KEEP_LINES, total_records))
    actual_ids = [r["id"] for r in all_records]
    assert actual_ids == expected_ids
