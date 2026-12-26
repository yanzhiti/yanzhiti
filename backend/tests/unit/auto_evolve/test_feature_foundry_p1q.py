# -*- coding: utf-8 -*-
"""P1-Q: overseer prompt truncation false-reject fix + reason history + health metric."""

import importlib.util
import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff


def _load_health():
    spec = importlib.util.spec_from_file_location(
        "foundry_health", Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Res:
    verdict = "ACCEPT"
    reason = "fake"
    new_failures = []
    added_capability = []
    ok = True
    pass_count = 10
    total_count = 12


def _long_impl(name: str, pad_chars: int, end_marker: str = "") -> str:
    head = ("NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\nCONSUMER = 'unit test'\n"
            % name)
    pad = "# " + ("p" * (pad_chars - 2)) + "\n"
    tail = "def run(x: int) -> int:\n    return x * 2\n"
    if end_marker:
        tail += "# %s\n" % end_marker
    return head + pad + tail


class _P1QLLM:
    def __init__(self, name, impl, overseer_modes):
        self.name = name
        self.impl = impl
        self.overseer_modes = list(overseer_modes)
        self.overseer_prompts = []
        self.impl_prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({"name": self.name, "capability": "把整数翻倍的能力",
                               "rationale": "t", "signature": "run(x: int) -> int",
                               "acceptance": "run(3)==6", "consumer": "unit test"})
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [{"args": [3], "expect": 6},
                                         {"args": [0], "expect": 0}]})
        if "独立的代码复核员" in prompt:
            self.overseer_prompts.append(prompt)
            mode = self.overseer_modes.pop(0) if self.overseer_modes else "pass"
            if mode == "pass":
                return json.dumps({"verdict": "pass", "reasons": [],
                                   "flags": {"assert_weakened": False,
                                             "out_of_scope": False,
                                             "spec_unmet": False}})
            return json.dumps({"verdict": "reject", "reasons": [mode],
                               "flags": {"assert_weakened": False,
                                         "out_of_scope": False,
                                         "spec_unmet": True}})
        if "实现一个全新的独立能力模块" in prompt:
            self.impl_prompts.append(prompt)
            return "```python\n" + self.impl + "\n```"
        return ""


def _setup(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})
    monkeypatch.setattr(ff, "_selfcheck_contract", lambda *a, **k: {
        "total": 2, "failed": 0, "failures": []})
    import auto_evolve.engine.fitness_judge as fj
    monkeypatch.setattr(fj, "FitnessJudge", lambda *a, **k: type(
        "J", (), {"evaluate": lambda self, mode=None, baseline_fails=None: _Res()})())
    return ledger


def _cleanup(name):
    import sys
    for p in (ff.FEATURE_DIR / f"feat_{name}.py",
              ff.TEST_DIR / f"test_feat_{name}.py",
              ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
        if p.exists():
            p.unlink()
    sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)


def test_overseer_sees_full_impl_over_6000_and_not_misjudged(tmp_path, monkeypatch):
    name = "p1q_long_ok"
    _setup(tmp_path, monkeypatch)
    impl = _long_impl(name, 7000, end_marker="END_P1Q_MARKER")
    assert len(impl) > 6000

    class _LLM(_P1QLLM):
        def chat(self, messages, **kwargs):
            prompt = messages[0]["content"]
            if "独立的代码复核员" in prompt:
                self.overseer_prompts.append(prompt)
                if "END_P1Q_MARKER" not in prompt:
                    return json.dumps({
                        "verdict": "reject",
                        "reasons": ["实现源码不完整：在注释处被截断，缺少 return 语句及函数收尾"],
                        "flags": {"assert_weakened": False, "out_of_scope": False,
                                  "spec_unmet": True}})
                return json.dumps({"verdict": "pass", "reasons": [],
                                   "flags": {"assert_weakened": False,
                                             "out_of_scope": False,
                                             "spec_unmet": False}})
            return super().chat(messages, **kwargs)

    llm = _LLM(name, impl, [])
    try:
        entry = ff.run_once(llm, round_num=1)
        assert entry["status"] == "adopted", entry
        assert entry["overseer"] == "pass"
        assert "END_P1Q_MARKER" in llm.overseer_prompts[0]
        assert entry["impl_max_tokens_used"] == [6000]
    finally:
        _cleanup(name)


def test_overseer_truncation_rejection_ignored_when_full_impl_verified(tmp_path, monkeypatch):
    name = "p1q_huge_ignore"
    _setup(tmp_path, monkeypatch)
    impl = _long_impl(name, 25000)
    assert len(impl) > ff._OVERSEER_FEAT_CHAR_LIMIT
    reason = "实现源码不完整：在 '# comment' 处被截断，缺少 return 语句及函数收尾"
    llm = _P1QLLM(name, impl, [reason, reason])
    try:
        entry = ff.run_once(llm, round_num=2)
        assert entry["status"] == "adopted", entry
        assert entry["overseer"] == "reject"
        assert entry["overseer_truncation_ignored"] is True
        assert entry["impl_max_tokens_used"] == [6000]
        assert entry["overseer_reasons"][0]["stage"] == "primary"
        assert "展示已被截断" in llm.overseer_prompts[0]
    finally:
        _cleanup(name)


def test_overseer_reasons_preserve_first_and_keep_last_compat(tmp_path, monkeypatch):
    name = "p1q_reasons"
    _setup(tmp_path, monkeypatch)
    impl = (
        "NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\nCONSUMER = 'unit test'\n"
        "def run(x: int) -> int:\n    return x * 2\n" % name
    )
    llm = _P1QLLM(name, impl, [
        "spec_unmet: 第一轮逻辑未满足 case1",
        "spec_unmet: 第二轮逻辑仍错误",
    ])
    try:
        entry = ff.run_once(llm, round_num=3)
        assert entry["status"] == "rejected"
        assert entry["reason"].startswith("overser_reject:")
        reasons = entry["overseer_reasons"]
        assert len(reasons) == 2
        assert reasons[0]["stage"] == "primary"
        assert "第一轮" in reasons[0]["reason"]
        assert reasons[1]["stage"] == "rewrite"
        assert "第二轮" in reasons[1]["reason"]
        assert "第二轮" in entry["overseer_reason"]
    finally:
        _cleanup(name)


def test_health_impl_metrics_include_selfcheck_failed_rows(tmp_path, capsys):
    health = _load_health()
    rows = [
        {"round": 1, "name": "a", "status": "adopted",
         "attempts_impl": 1, "selfcheck_failures": [0]},
        {"round": 2, "name": "b", "status": "rejected",
         "reason": "selfcheck_failed: 2 failures",
         "attempts_impl": None, "selfcheck_failures": [2, 2, 2]},
        {"round": 3, "name": "c", "status": "rejected",
         "reason": "selfcheck_failed: 1 failures",
         "attempts_impl": None, "selfcheck_failures": [1, 1, 1]},
    ]
    metrics = health.analyze(rows, 20)["impl_metrics"]
    assert metrics["samples"] == 3
    assert metrics["avg_impl_rounds"] == round(7 / 3, 2)
    assert metrics["first_pass_rate"] == round(1 / 3, 4)

    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                      encoding="utf-8")
    assert health.main(["--ledger", str(ledger), "--limit", "20"]) == 0
    assert "样本 3" in capsys.readouterr().out
