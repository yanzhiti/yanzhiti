# -*- coding: utf-8 -*-
"""P4-F: 冻结契约 schema prompt + selfcheck 键级 expected/actual 差异 + <=3 轮预算门控。"""

import json

from auto_evolve.engine import feature_foundry as ff


class _Res:
    verdict = "ACCEPT"
    reason = "fake"
    new_failures = []
    added_capability = []
    ok = True
    pass_count = 10
    total_count = 12


class _AlwaysFailLLM:
    def __init__(self, name):
        self.name = name
        self.impl_prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({
                "name": self.name,
                "capability": "把整数翻倍的能力",
                "rationale": "t", "signature": "run(x: int) -> int",
                "acceptance": "run(3)==6", "consumer": "unit test",
            })
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [
                {"args": [3], "expect": 6},
                {"args": [0], "expect": 0},
            ]})
        if "实现一个全新的独立能力模块" in prompt:
            self.impl_prompts.append(prompt)
            return ("```python\n"
                    "NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(x: int) -> int:\n    return x * 3\n```" % self.name)
        return ""


def test_impl_prompt_lists_frozen_contract_expect_schema_prominently():
    cases = [
        {"args": [{"candidates": []}], "expect": {
            "selected": ["a"],
            "filtered": [{"channel": "b", "reason": "over_budget"}],
            "demoted": [],
            "retry_limit": 0,
        }},
    ]
    prompt = ff._gen_impl_prompt(
        {"name": "p4f_schema", "capability": "demo", "signature": "run(x: dict) -> dict"},
        "", cases=cases)
    assert "冻结契约 expect 字段 Schema" in prompt
    schema_pos = prompt.index("冻结契约 expect 字段 Schema")
    assert schema_pos < prompt.index("完整冻结 cases JSON")
    header = prompt[schema_pos:]
    for field in ("selected", "filtered", "demoted", "retry_limit", "channel", "reason"):
        assert field in header, field
    assert "list[{" in header
    assert "不得少键、多键" in header
    # 重写路径（带 feedback）同样携带 schema
    rewrite = ff._gen_impl_prompt(
        {"name": "p4f_schema", "capability": "demo"},
        "差异路径: $.retry_limit expected=0 actual=1", cases=cases)
    assert "冻结契约 expect 字段 Schema" in rewrite
    assert "retry_limit" in rewrite
    assert "expected=0 actual=1" in rewrite


def test_selfcheck_feedback_reports_key_level_expected_vs_actual_diff():
    fb = ff._selfcheck_feedback({
        "total": 1, "failed": 1,
        "failures": [{
            "index": 0, "args": [1],
            "expect": {"a": 1, "items": [1, 2], "nested": {"x": 2, "missing_key": 3},
                       "bad_type": {"k": 1}, "only_expected": 5},
            "got": {"a": 9, "items": [1], "nested": {"x": 2, "extra_key": 4},
                    "bad_type": "not-a-dict", "only_actual": 7},
            "error": "",
        }],
    })
    assert "expected vs actual 键级差异" in fb
    lines = fb.splitlines()
    def line_with(text):
        return [l for l in lines if text in l][0]
    assert "expected=1 actual=9" in line_with("值差异: $.a")
    assert "缺失键: $.nested.missing_key" in fb
    assert "expected=3" in line_with("缺失键: $.nested.missing_key")
    assert "多余键: $.nested.extra_key" in fb
    assert "actual=4" in line_with("多余键: $.nested.extra_key")
    assert "expected_len=2 actual_len=1" in line_with("长度差异: $.items")
    assert line_with("类型差异: $.bad_type").index("expected_type=object") >= 0
    assert "actual_type=str" in line_with("类型差异: $.bad_type")


def test_selfcheck_rewrite_capped_at_three_rounds_and_budget_guarded(tmp_path, monkeypatch):
    assert ff._MAX_SELFCHECK_REWRITE_ROUNDS == 3
    name = "p4f_rewrite_cap"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})
    import auto_evolve.engine.fitness_judge as fj
    monkeypatch.setattr(fj, "FitnessJudge", lambda *a, **k: type(
        "J", (), {"evaluate": lambda self, mode=None, baseline_fails=None: _Res()})())
    calls = {"n": 0}

    def fake_selfcheck(name_, code, cases, timeout=90):
        calls["n"] += 1
        return {
            "total": len(cases), "failed": 1,
            "failures": [{"index": 0, "args": [3], "expect": 6, "got": 9,
                          "error": ""}],
        }

    monkeypatch.setattr(ff, "_selfcheck_contract", fake_selfcheck)
    llm = _AlwaysFailLLM(name)
    try:
        entry = ff.run_once(llm, round_num=1)
    finally:
        for p in (ff.FEATURE_DIR / f"feat_{name}.py",
                  ff.TEST_DIR / f"test_feat_{name}.py",
                  ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
            if p.exists():
                p.unlink()
        import sys
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
    assert entry["status"] == "rejected"
    assert entry["reason"].startswith("selfcheck_failed")
    # P6-F：第 2 轮失败签名与第 1 轮完全相同 -> 提前收敛，不再盲目重写第 3 轮
    assert entry["selfcheck_failures"] == [1, 1]
    assert calls["n"] == 2
    assert len(llm.impl_prompts) == 2
    # 第二次重写 prompt 带回键级 diff（expected=6 actual=9）
    assert "expected=6 actual=9" in llm.impl_prompts[1]
    assert "重复失败点" in entry["reason"]

    # 预算耗尽时提前停止，不再跑满 3 轮
    calls["n"] = 0
    monkeypatch.setenv("YZT_FOUNDRY_BUDGET_SEC", "0")
    try:
        entry2 = ff.run_once(_AlwaysFailLLM(name), round_num=2)
    finally:
        for p in (ff.FEATURE_DIR / f"feat_{name}.py",
                  ff.TEST_DIR / f"test_feat_{name}.py",
                  ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
            if p.exists():
                p.unlink()
        import sys
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
    assert entry2["status"] == "rejected"
    assert "budget_exceeded" in entry2["reason"]
    assert calls["n"] == 0
