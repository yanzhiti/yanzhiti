# -*- coding: utf-8 -*-
"""P3-G: 契约/测试与实现返回结构一致性预检（r7836 根因）。"""

import json
import sys
import uuid

from auto_evolve.engine import feature_foundry as ff


def test_expected_vs_actual_structure_blocks_with_clear_diff():
    expected = {
        "channels": [{"id": "a", "conflicts": [], "noise_indices": [], "confidence": 1.0}],
        "order": ["a"],
    }
    actual = {
        "channel_updates": [{"channel": "a", "direction": "neutral"}],
        "noise_evidence": [],
        "order": ["a"],
    }
    ok, why = ff.check_expected_vs_actual_structure(expected, actual)
    assert not ok
    assert "结果结构不一致" in why
    assert "缺失键: $.channels" in why
    assert "多余键: $.channel_updates" in why
    assert "多余键: $.noise_evidence" in why

    # 嵌套结构差异同样可识别
    ok_nested, why_nested = ff.check_expected_vs_actual_structure(
        {"channels": [{"id": "a", "conflicts": []}]},
        {"channels": [{"id": "a", "conflict_ids": []}]},
    )
    assert not ok_nested
    assert "$.channels[0].conflicts" in why_nested
    assert "$.channels[0].conflict_ids" in why_nested


def test_expected_vs_actual_structure_consistent_not_false_positive():
    expected = {
        "channels": [{"id": "a", "conflicts": [], "noise_indices": [], "confidence": 0.5}],
        "order": ["a"],
        "count": 1,
    }
    actual = {
        "channels": [{"id": "z", "conflicts": ["e1"], "noise_indices": [2], "confidence": 0.9}],
        "order": ["z"],
        "count": 2.0,  # int/float 同属数值结构，不误杀
    }
    ok, why = ff.check_expected_vs_actual_structure(expected, actual)
    assert ok, why
    assert why == ""

    # 输入未被修改
    assert expected["order"] == ["a"]
    assert actual["order"] == ["z"]


def test_static_test_impl_structure_catches_r7836_shape_mismatch():
    feat = (
        "NAME = 'demo'\nCAPABILITY = 'demo cap'\nCONSUMER = 'unit test'\n"
        "def run(route_events, channel_candidates, half_life_events=20.0):\n"
        "    return {\n"
        "        'channel_updates': [],\n"
        "        'noise_evidence': [],\n"
        "        'order': list(channel_candidates),\n"
        "    }\n"
    )
    bad_test = (
        "from auto_evolve.engine import feature_registry\n"
        "def test_demo():\n"
        "    result = feature_registry.call('demo', [], ['a'])\n"
        "    assert result['channels'] == []\n"
        "    assert result['order'] == ['a']\n"
    )
    ok, why = ff.check_test_impl_structure(feat, bad_test)
    assert not ok
    assert "测试访问的返回键" in why
    assert "channels" in why
    assert "channel_updates" in why
    assert "缺失" in why

    good_test = (
        "from auto_evolve.engine import feature_registry\n"
        "def test_demo():\n"
        "    result = feature_registry.call('demo', [], ['a'])\n"
        "    assert result['channel_updates'] == []\n"
        "    assert result.get('noise_evidence') == []\n"
        "    assert result['order'] == ['a']\n"
    )
    ok_good, why_good = ff.check_test_impl_structure(feat, good_test)
    assert ok_good, why_good

    # 实现返回变量（无法静态判定键集合）时不误杀
    opaque = (
        "NAME = 'demo'\nCAPABILITY = 'demo cap'\nCONSUMER = 'unit test'\n"
        "def run(x):\n    out = _build(x)\n    return out\n"
    )
    ok_opaque, _ = ff.check_test_impl_structure(opaque, bad_test)
    assert ok_opaque


class _CombinedLLM:
    def __init__(self, name):
        self.name = name
        self.combined_prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({
                "name": self.name,
                "capability": "演示结构一致能力",
                "rationale": "t",
                "signature": "run(xs: list) -> dict",
                "acceptance": "返回确定性 dict",
                "consumer": "unit test",
            })
        if "可执行验收契约" in prompt:
            return "不是 JSON 的契约"  # 触发合并生成路径（r7836 同路径）
        if "同时实现" in prompt:
            self.combined_prompts.append(prompt)
            if len(self.combined_prompts) == 1:
                feat = (
                    f"NAME = '{self.name}'\nCAPABILITY = '演示结构一致能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(xs):\n"
                    "    return {'channel_updates': [], 'order': list(xs)}\n"
                )
                test = (
                    "from auto_evolve.engine import feature_registry\n"
                    f"def test_demo():\n"
                    f"    result = feature_registry.call('{self.name}', [])\n"
                    "    assert result['channels'] == []\n"
                )
            else:
                feat = (
                    f"NAME = '{self.name}'\nCAPABILITY = '演示结构一致能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(xs):\n"
                    "    return {'channel_updates': [], 'order': list(xs)}\n"
                )
                test = (
                    "from auto_evolve.engine import feature_registry\n"
                    f"def test_demo():\n"
                    f"    result = feature_registry.call('{self.name}', [])\n"
                    "    assert result['channel_updates'] == []\n"
                    "    assert result['order'] == []\n"
                )
            return ("### feature\n```python\n" + feat + "```\n"
                    "### test\n```python\n" + test + "```")
        return ""


def test_run_once_combined_path_intercepts_structure_mismatch_and_feeds_back(
    tmp_path, monkeypatch
):
    import auto_evolve.engine.fitness_judge as fj

    name = "p3g_struct_" + uuid.uuid4().hex[:6]
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})

    class _Res:
        verdict = "ACCEPT"
        reason = "fake"
        new_failures = []
        added_capability = []
        ok = True

    class _Judge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            return _Res()

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)

    llm = _CombinedLLM(name)
    feat_path = ff.FEATURE_DIR / f"feat_{name}.py"
    test_path = ff.TEST_DIR / f"test_feat_{name}.py"
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        assert len(llm.combined_prompts) == 2
        second = llm.combined_prompts[1]
        assert "结构一致性预检拦截" in second
        assert "channels" in second
        assert "channel_updates" in second
        assert any("test_structure" in e for e in entry.get("static_errors", []))
        assert feat_path.exists() and test_path.exists()
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
