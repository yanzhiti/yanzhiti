# -*- coding: utf-8 -*-
"""蓝图 P2 闭环：原则耦合分析持久化 + 跨实例回流（test_p2_principle_coupling_persist）。

验证：
1. record_activation → to_dict → from_dict 往返一致；
2. save → load 跨进程恢复（含 PREF:<cluster> 虚拟原则）；
3. merge 把另一实例的共现合并进来（跨实例回流语义）；
4. load 文件不存在/损坏时返回空实例不抛错。
"""

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.growth.principle_coupling import PrincipleCouplingAnalyzer  # noqa: E402


def _analyzer_with_pref():
    a = PrincipleCouplingAnalyzer()
    a.record_activation(["PREF:coding", "growth:verify"])
    a.record_activation(["PREF:coding", "growth:verify", "growth:plan"])
    return a


def test_to_from_dict_roundtrip():
    a = _analyzer_with_pref()
    b = PrincipleCouplingAnalyzer.from_dict(a.to_dict())
    assert b.to_dict() == a.to_dict()
    # PREF 簇保留
    assert "PREF:coding" in b._uses


def test_save_load_roundtrip(tmp_path):
    path = str(tmp_path / "coupling.json")
    a = _analyzer_with_pref()
    assert a.save(path)
    assert os.path.isfile(path)
    b = PrincipleCouplingAnalyzer.load(path)
    assert b.to_dict() == a.to_dict()
    # load 后 analyze 仍能产出耦合簇（PREF:coding + growth:verify 高频共现）
    report = b.analyze(min_cooccurrence=1, promote_threshold=0.5)
    assert any("PREF:coding" in c for c in report.clusters)


def test_merge_folds_other_instance():
    a = PrincipleCouplingAnalyzer()
    a.record_activation(["PREF:coding", "growth:verify"])
    other = PrincipleCouplingAnalyzer()
    other.record_activation(["PREF:analysis", "growth:verify"])
    before = a._uses.get("PREF:analysis", 0)
    a.merge(other)
    # 对方独有原则并入
    assert a._uses.get("PREF:analysis", 0) == before + 1
    # 共有原则共现累加（co 存储方向为 较小键→较大键，这里以 PREF:coding 为键）
    assert a._co.get("PREF:coding", {}).get("growth:verify", 0) >= 1


def test_load_missing_or_corrupt_is_empty(tmp_path):
    # 不存在 → 空实例
    empty = PrincipleCouplingAnalyzer.load(str(tmp_path / "nope.json"))
    assert empty._co == {} and empty._uses == {}
    # 损坏 → 空实例（不抛错）
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    empty2 = PrincipleCouplingAnalyzer.load(str(bad))
    assert empty2._co == {} and empty2._uses == {}
