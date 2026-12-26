# -*- coding: utf-8 -*-
"""JsonlStore 写入完整性护栏 + BOM 容忍测试。

背景（2026-11-18 真实事故）：evolution_archive.jsonl 出现 500 条坏行，
根因是 UTF-8 字节被 GBK(cp936) 解码产生 mojibake，GBK 解码失败处产生
``?`` 替换并破坏 JSON 引号配对，导致整行不可解析。坏行的存在使
load() 静默跳过数据、count() 虚高，干扰进化决策。

三层防御：
1. load() 用 utf-8-sig 读取——容忍 BOM 头（Windows 工具常加 BOM）；
2. append() 写入完整性校验——json.dumps 后 round-trip 验证 + 禁止原始换行；
3. count_corrupt() 供运维诊断坏行数量。
"""
import json
import os
import tempfile

import pytest

from auto_evolve.engine.store import JsonlStore


@pytest.fixture()
def store_path(tmp_path):
    return str(tmp_path / "test_guard.jsonl")


class TestLoadToleratesBom:
    """防御1：load() 必须容忍 UTF-8 BOM 头。"""

    def test_load_parses_first_line_with_bom(self, store_path):
        # 模拟外部工具（如 Windows 记事本/PowerShell）给文件加了 BOM
        record = {"entry_id": "b1", "round": 1, "note": "带BOM的首行"}
        with open(store_path, "wb") as f:
            f.write(b"\xef\xbb\xbf" + json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n")
        store = JsonlStore(store_path)
        entries = store.all()
        assert len(entries) == 1
        assert entries[0]["entry_id"] == "b1"

    def test_load_parses_all_lines_with_bom(self, store_path):
        r1 = {"entry_id": "b1", "round": 1}
        r2 = {"entry_id": "b2", "round": 2, "note": "第二行中文"}
        with open(store_path, "wb") as f:
            f.write(b"\xef\xbb\xbf" + json.dumps(r1, ensure_ascii=False).encode("utf-8") + b"\n")
            f.write(json.dumps(r2, ensure_ascii=False).encode("utf-8") + b"\n")
        store = JsonlStore(store_path)
        entries = store.all()
        assert len(entries) == 2
        assert entries[1]["note"] == "第二行中文"


class TestAppendWriteIntegrity:
    """防御2：append() 写入完整性校验。"""

    def test_append_normal_record_roundtrip(self, store_path):
        store = JsonlStore(store_path)
        ok = store.append({"entry_id": "ok1", "desc": "正常中文记录"})
        assert ok is True
        # 读回验证 round-trip
        with open(store_path, "r", encoding="utf-8") as f:
            line = f.readline().strip()
        parsed = json.loads(line)
        assert parsed["desc"] == "正常中文记录"

    def test_append_rejects_unserializable(self, store_path):
        """循环引用等不可序列化对象必须被拒绝，不能写半截。"""
        store = JsonlStore(store_path)
        bad = {"entry_id": "bad1"}
        bad["self"] = bad  # 循环引用
        ok = store.append(bad)
        assert ok is False
        # 文件不应有半截写入
        if os.path.exists(store_path):
            with open(store_path, "rb") as f:
                assert f.read().strip() == b""

    def test_written_line_contains_no_raw_newline(self, store_path):
        """字符串值含换行时，写入的行必须仍是单行且可解析。"""
        store = JsonlStore(store_path)
        record = {"entry_id": "nl1", "desc": "第一行\n第二行\r\n第三行"}
        ok = store.append(record)
        assert ok is True
        with open(store_path, "rb") as f:
            content = f.read()
        # 文件中只有末尾一个 \n（行终止符）
        assert content.count(b"\n") == 1
        line = content.decode("utf-8").strip()
        parsed = json.loads(line)
        assert parsed["desc"] == "第一行\n第二行\r\n第三行"


class TestCountCorrupt:
    """防御3：count_corrupt() 诊断坏行数。"""

    def test_count_corrupt_zero_on_clean_file(self, store_path):
        store = JsonlStore(store_path)
        store.append({"entry_id": "c1"})
        store.append({"entry_id": "c2"})
        assert store.count_corrupt() == 0

    def test_count_corrupt_detects_bad_lines(self, store_path):
        store = JsonlStore(store_path)
        store.append({"entry_id": "c1"})
        # 手工写入一条坏行（模拟 mojibake 断裂）
        with open(store_path, "a", encoding="utf-8") as f:
            f.write('{"entry_id": "bad", "goal": "鏀硅繘?, "detail":\n')
        store.append({"entry_id": "c2"})
        assert store.count_corrupt() == 1

    def test_count_corrupt_tolerates_bom(self, store_path):
        record = {"entry_id": "b1"}
        with open(store_path, "wb") as f:
            f.write(b"\xef\xbb\xbf" + json.dumps(record).encode("utf-8") + b"\n")
        store = JsonlStore(store_path)
        assert store.count_corrupt() == 0