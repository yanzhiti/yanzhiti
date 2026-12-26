# -*- coding: utf-8 -*-
"""P1-G: ITEM2 fitness verdict must be driven by real baseline/candidate counts."""

import json

from auto_evolve.engine.feature_archive import FeatureArchive
from auto_evolve.engine.feature_foundry import (
    build_fitness_record,
    classify_fitness_delta,
    _fitness_snapshot,
    _gen_impl_prompt,
)


class _Res:
    def __init__(self, passed, total, verdict="ACCEPT", ok=True):
        self.pass_count = passed
        self.total_count = total
        self.verdict = verdict
        self.ok = ok
        self.reason = "fake"
        self.new_failures = []
        self.added_capability = []


def test_three_state_mapping():
    assert classify_fitness_delta(10, 12) == "IMPROVED"
    assert classify_fitness_delta(10, 10) == "NEUTRAL"
    assert classify_fitness_delta(10, 9) == "REGRESSED"


def test_accept_verdict_is_not_mapped_to_improved():
    base = _fitness_snapshot(_Res(20, 20, "ACCEPT"))
    cand = _fitness_snapshot(_Res(20, 20, "ACCEPT"))
    rec = build_fitness_record(base, cand)
    assert rec["verdict"] == "NEUTRAL"
    assert rec["baseline_pass"] == 20 and rec["candidate_pass"] == 20
    assert rec["baseline_fitness"] == 1.0 and rec["candidate_fitness"] == 1.0


def test_improved_and_regressed_records_carry_both_numbers():
    imp = build_fitness_record(_fitness_snapshot(_Res(40, 50)),
                               _fitness_snapshot(_Res(44, 54)))
    assert imp["verdict"] == "IMPROVED"
    assert (imp["baseline_fitness"], imp["candidate_fitness"]) == (0.8, round(44 / 54, 6))

    reg = build_fitness_record(_fitness_snapshot(_Res(40, 50)),
                               _fitness_snapshot(_Res(39, 50)))
    assert reg["verdict"] == "REGRESSED"
    assert reg["baseline_pass"] == 40 and reg["candidate_pass"] == 39


def test_missing_baseline_is_unknown_not_improved():
    rec = build_fitness_record(None, _fitness_snapshot(_Res(10, 10)))
    assert rec["verdict"] == "UNKNOWN"
    assert rec["reason"] == "baseline_unavailable"


def test_impl_prompt_includes_frozen_contract_cases():
    """断言不匹配根因修复：实现生成必须看到冻结 cases 的期望结构。"""
    cases = [{"args": [1], "expect": {"level": "low", "kept": [1]}}]
    prompt = _gen_impl_prompt({"name": "cap", "capability": "demo"}, "", cases=cases)
    assert "冻结验收契约" in prompt
    assert '"level": "low"' in prompt
    assert '"kept": [' in prompt
    assert "返回与 expect 完全一致" in prompt


def test_archive_persists_fitness_numbers(tmp_path):
    path = tmp_path / "a.json"
    archive = FeatureArchive(path)
    archive.record("cap", {"name": "cap", "domain": "engine",
                           "mechanism": "filter", "capability": "demo"}, status="adopted")
    rec = build_fitness_record(_fitness_snapshot(_Res(10, 12)),
                               _fitness_snapshot(_Res(13, 15)))
    assert archive.mark_fitness("cap", rec) == "IMPROVED"
    stored = json.loads(path.read_text(encoding="utf-8"))["entries"]["cap"]
    assert stored["fitness_verdict"] == "IMPROVED"
    assert stored["baseline_pass"] == 10 and stored["candidate_pass"] == 13
    assert stored["baseline_fitness"] == round(10 / 12, 6)
    assert stored["candidate_fitness"] == round(13 / 15, 6)


class _DoubleLLM:
    def __init__(self, name):
        self.name = name

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({"name": self.name, "capability": "把整数翻倍的能力",
                               "rationale": "t", "signature": "run(x: int) -> int",
                               "acceptance": "run(3)==6", "consumer": "unit test"})
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [{"args": [3], "expect": 6},
                                         {"args": [0], "expect": 0}]})
        if "实现一个全新的独立能力模块" in prompt:
            code = (f"NAME = '{self.name}'\nCAPABILITY = '把整数翻倍的能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(x: int) -> int:\n    return x * 2\n")
            return "```python\n" + code + "```"
        return ""


def test_run_once_records_baseline_and_candidate(tmp_path, monkeypatch):
    """端到端：落盘前抓 baseline，adoption 时抓 candidate，按通过数判 IMPROVED。"""
    import auto_evolve.engine.fitness_judge as fj
    from auto_evolve.engine import feature_foundry as ff

    name = "p1g_fit_probe_cap"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})

    seq = [_Res(10, 12, "ACCEPT"), _Res(13, 15, "ACCEPT")]

    class _SeqJudge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            return seq.pop(0)

    monkeypatch.setattr(fj, "FitnessJudge", _SeqJudge)
    feat_path = ff.FEATURE_DIR / f"feat_{name}.py"
    test_files = [feat_path, ff.TEST_DIR / f"test_feat_{name}.py"]
    try:
        entry = ff.run_once(_DoubleLLM(name), round_num=0)
        assert entry["status"] == "adopted", entry
        fit = entry["fitness"]
        assert fit["verdict"] == "IMPROVED"
        assert fit["baseline_pass"] == 10 and fit["candidate_pass"] == 13
        assert fit["baseline_fitness"] == round(10 / 12, 6)
        assert fit["candidate_fitness"] == round(13 / 15, 6)
        archived = json.loads((tmp_path / "archive.json").read_text(encoding="utf-8"))
        assert archived["entries"][name]["fitness_verdict"] == "IMPROVED"
    finally:
        import sys
        for p in test_files:
            if p.exists():
                p.unlink()
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
