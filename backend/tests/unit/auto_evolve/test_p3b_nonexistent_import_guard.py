# -*- coding: utf-8 -*-
"""P3-B: 本地导入符号存在性校验（防止凭空假设 self_heal 等不存在的导出）。"""

import json
import sys
import uuid

from auto_evolve.engine import feature_foundry as ff


def test_static_check_rejects_nonexistent_local_symbol():
    bad = (
        "NAME = 'demo'\nCAPABILITY = 'demo capability'\nCONSUMER = 'unit test'\n"
        "from auto_evolve.engine.self_heal import degraded_external_result\n"
        "def run(x: int) -> int:\n    return x * 2\n"
    )
    ok, why = ff.static_check(bad, "feature")
    assert not ok
    assert "导入符号不存在" in why
    assert "auto_evolve.engine.self_heal" in why
    assert "degraded_external_result" in why


def test_static_check_rejects_nonexistent_local_module():
    bad = (
        "from auto_evolve.engine.no_such_module_p3b import helper\n"
        "def test_demo():\n    assert helper() == 1\n"
    )
    ok, why = ff.static_check(bad, "test")
    assert not ok
    assert "导入模块不存在" in why
    assert "no_such_module_p3b" in why


def test_static_check_allows_real_local_symbols():
    good_feature = (
        "NAME = 'demo'\nCAPABILITY = 'demo capability'\nCONSUMER = 'unit test'\n"
        "from auto_evolve.engine import feature_registry\n"
        "from auto_evolve.engine.self_heal import _EXTERNAL_FAILURE_CATEGORY\n"
        "def run(x: int) -> int:\n    return x * 2\n"
    )
    ok, why = ff.static_check(good_feature, "feature")
    assert ok, why

    good_test = (
        "from auto_evolve.engine import feature_registry\n"
        "from auto_evolve.engine.feature_foundry import check_local_import_symbols\n"
        "def test_demo():\n"
        "    assert feature_registry.get_feature('rejection_digest') is not None\n"
    )
    ok, why = ff.static_check(good_test, "test")
    assert ok, why

    ok, why = ff.check_local_import_symbols(good_feature)
    assert ok, why


class _HallucinatingLLM:
    """第一次实现凭空 import 不存在的符号，第二次按回灌反馈改对。"""

    def __init__(self, name):
        self.name = name
        self.impl_prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({
                "name": self.name,
                "capability": "把整数翻倍的能力",
                "rationale": "t",
                "signature": "run(x: int) -> int",
                "acceptance": "run(3)==6",
                "consumer": "unit test",
            })
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [{"args": [3], "expect": 6},
                                         {"args": [0], "expect": 0}]})
        if "实现一个全新的独立能力模块" in prompt:
            self.impl_prompts.append(prompt)
            if len(self.impl_prompts) == 1:
                code = (
                    f"NAME = '{self.name}'\nCAPABILITY = '把整数翻倍的能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "from auto_evolve.engine.self_heal import degraded_external_result\n"
                    "def run(x: int) -> int:\n    return x * 2\n"
                )
            else:
                code = (
                    f"NAME = '{self.name}'\nCAPABILITY = '把整数翻倍的能力'\n"
                    "CONSUMER = 'unit test'\n"
                    "def run(x: int) -> int:\n    return x * 2\n"
                )
            return "```python\n" + code + "```"
        return ""


def test_run_once_feeds_missing_symbol_back_and_recovers(tmp_path, monkeypatch):
    import auto_evolve.engine.fitness_judge as fj

    from auto_evolve.engine import feature_registry as fr
    import auto_evolve.engine.features as features_pkg

    name = "p3b_import_guard_" + uuid.uuid4().hex[:6]
    ledger = tmp_path / "ledger.jsonl"
    iso_features = tmp_path / "features"
    iso_tests = tmp_path / "evolved_features"
    iso_features.mkdir(parents=True, exist_ok=True)
    iso_tests.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(ff, "FEATURE_DIR", iso_features)
    monkeypatch.setattr(ff, "TEST_DIR", iso_tests)
    monkeypatch.setattr(ff, "QUARANTINE_DIR", iso_features / "_quarantine")
    monkeypatch.setattr(ff, "PROBE_DIR", tmp_path)
    monkeypatch.setattr(fr, "FEATURE_DIR", iso_features)
    monkeypatch.setattr(
        features_pkg, "__path__", [str(iso_features), *features_pkg.__path__])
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

    llm = _HallucinatingLLM(name)
    feat_path = ff.FEATURE_DIR / f"feat_{name}.py"
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        # 第 2 次实现请求应包含回灌的静态检查原因
        assert len(llm.impl_prompts) == 2
        assert "导入符号不存在" in llm.impl_prompts[1]
        assert "degraded_external_result" in llm.impl_prompts[1]
        assert any("导入符号不存在" in e for e in entry.get("static_errors", []))
        assert feat_path.exists()
    finally:
        if feat_path.exists():
            feat_path.unlink()
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
