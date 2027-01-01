# -*- coding: utf-8 -*-
"""P4-A: 评估器硬化（配对重复评估 / negative_flip / behavior_rubric / 拒绝分类修正）。"""

import importlib.util
import json
from pathlib import Path

import pytest

from auto_evolve.engine import feature_foundry as ff

_REPO = Path(__file__).resolve().parents[3]


def _load_health():
    spec = importlib.util.spec_from_file_location(
        "foundry_health_p4a", _REPO / "scripts" / "foundry_health.py")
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


class _RubricLLM:
    def __init__(self, name, contract_payload=None):
        self.name = name
        self.contract_payload = contract_payload or {
            "cases": [{"args": [3], "expect": 6}, {"args": [0], "expect": 0}],
            "behavior_rubric": ["务必是确定性的纯函数", "输入 0 返回 0"],
        }
        self.impl_prompts = []

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({"name": self.name, "capability": "把整数翻倍的能力",
                               "rationale": "t", "signature": "run(x: int) -> int",
                               "acceptance": "run(3)==6", "consumer": "unit test"})
        if "可执行验收契约" in prompt:
            return json.dumps(self.contract_payload, ensure_ascii=False)
        if "独立的代码复核员" in prompt:
            return json.dumps({"verdict": "pass", "reasons": [],
                               "flags": {"assert_weakened": False,
                                         "out_of_scope": False,
                                         "spec_unmet": False}})
        if "实现一个全新的独立能力模块" in prompt:
            self.impl_prompts.append(prompt)
            body = ("NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\nCONSUMER = 'unit test'\n"
                    "def run(x: int) -> int:\n    return x * 2\n" % self.name)
            return "```python\n" + body + "\n```"
        return ""


def _setup(tmp_path, monkeypatch, selfcheck_seq=None, new_failures=None):
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False,
        "repeated_runs": 2, "negative_flips": 0})
    import auto_evolve.engine.fitness_judge as fj

    class _Judge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            res = _Res()
            res.new_failures = list(new_failures or [])
            if res.new_failures:
                res.ok = False
                res.verdict = "REJECT"
                res.reason = "本次改动引入 %d 个新失败" % len(res.new_failures)
            return res

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)
    seq = list(selfcheck_seq or [])

    def fake_selfcheck(name, code, cases, timeout=90):
        failed = seq.pop(0) if seq else 0
        if failed <= 0:
            return {"total": len(cases), "failed": 0, "failures": []}
        return {"total": len(cases), "failed": failed,
                "failures": [{"index": 0, "args": [3], "expect": 6, "got": 8,
                              "error": "AssertionError", "trace": "ValueError"}]}

    monkeypatch.setattr(ff, "_selfcheck_contract", fake_selfcheck)
    return ledger


def _cleanup(name):
    import sys
    for p in (ff.FEATURE_DIR / f"feat_{name}.py",
              ff.TEST_DIR / f"test_feat_{name}.py",
              ff.ROOT / f"test_foundry_probe_tmp_{name}.py"):
        if p.exists():
            p.unlink()
    sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)


def _ledger_rows(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_repeated_contract_selfcheck_runs_at_least_twice(tmp_path, monkeypatch):
    name = "p4a_repeat_ok"
    ledger = _setup(tmp_path, monkeypatch, selfcheck_seq=[])
    calls = []
    real = ff._selfcheck_contract

    def counting(name_, code, cases, timeout=90):
        calls.append(1)
        return real(name_, code, cases, timeout=timeout)

    monkeypatch.setattr(ff, "_selfcheck_contract", counting)
    try:
        entry = ff.run_once(_RubricLLM(name), round_num=1)
        assert entry["status"] == "adopted", entry
        assert len(calls) == 2
        assert entry["repeated_runs"] == 2
        assert entry["negative_flips"] == 0
        row = _ledger_rows(ledger)[-1]
        assert row["repeated_runs"] == 2 and row["negative_flips"] == 0
    finally:
        _cleanup(name)


def test_negative_flip_rejects_flaky_candidate(tmp_path, monkeypatch):
    name = "p4a_flaky"
    ledger = _setup(tmp_path, monkeypatch,
                    selfcheck_seq=[0, 1, 0, 1, 0, 1])
    try:
        entry = ff.run_once(_RubricLLM(name), round_num=2)
        assert entry["status"] == "rejected", entry
        assert entry["reason"].startswith("negative_flip"), entry["reason"]
        assert entry["negative_flips"] >= 1
        assert entry["repeated_runs"] == 2
        row = _ledger_rows(ledger)[-1]
        assert row["status"] == "rejected"
        assert row["repeated_runs"] == 2 and row["negative_flips"] >= 1
    finally:
        _cleanup(name)


def test_fitness_new_failures_recorded_as_negative_flip(tmp_path, monkeypatch):
    name = "p4a_fitflip"
    ledger = _setup(tmp_path, monkeypatch,
                    new_failures=["tests/x.py::test_existing_passed_before"])
    try:
        entry = ff.run_once(_RubricLLM(name), round_num=3)
        assert entry["status"] == "rejected", entry
        assert "真 fitness 拒绝" in entry["reason"]
        assert entry["negative_flips"] == 1
        assert entry["fitness"]["negative_flips"] == 1
        row = _ledger_rows(ledger)[-1]
        assert row["repeated_runs"] == 2
        assert row["negative_flips"] == 1
    finally:
        _cleanup(name)


def test_differential_gate_repeats_and_detects_flip(monkeypatch):
    monkeypatch.setattr(ff, "_repeat_runs", lambda: 2)
    feat = ff.TEST_DIR / "_p4a_diff_probe_feat.py"
    test = ff.TEST_DIR / "_p4a_diff_probe_test.py"
    feat.parent.mkdir(parents=True, exist_ok=True)
    feat.write_text("x = 1\n", encoding="utf-8")
    test.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    new_results = [True, False]

    def fake_pytest(target, timeout=120):
        if not feat.exists():
            return False, "old tree fails as expected"
        val = new_results.pop(0) if new_results else True
        return val, ""

    monkeypatch.setattr(ff, "_run_pytest", fake_pytest)
    try:
        diff = ff._differential_gate(test, feat)
        assert diff["old_tree_failed"] is True
        assert diff["new_tree_passed"] is False
        assert diff["repeated_runs"] == 2
        assert diff["new_tree_runs"] == [True, False]
        assert diff["negative_flips"] == 1
    finally:
        for p in (feat, test):
            if p.exists():
                p.unlink()
        quar = feat.parent / "_diff_quarantine"
        if quar.is_dir() and not any(quar.iterdir()):
            quar.rmdir()


def test_behavior_rubric_parsed_and_passed_to_impl_and_probe():
    payload = json.dumps({
        "cases": [{"args": [3], "expect": 6}, {"args": [0], "expect": 0}],
        "behavior_rubric": ["确定性纯函数", "0 映射到 0", "不修改入参"],
    }, ensure_ascii=False)
    cases, rubric = ff._parse_contract_bundle(payload)
    assert cases == [{"args": [3], "expect": 6}, {"args": [0], "expect": 0}]
    assert rubric == ["确定性纯函数", "0 映射到 0", "不修改入参"]

    spec = {"name": "cap", "capability": "demo"}
    impl_prompt = ff._gen_impl_prompt(spec, "", cases=cases, rubric=rubric)
    assert "behavior_rubric" in impl_prompt
    assert "确定性纯函数" in impl_prompt
    combined = ff._gen_combined_prompt(spec, "", rubric=rubric)
    assert "behavior_rubric" in combined and "0 映射到 0" in combined
    probe = ff._build_contract_probe("cap", cases, rubric)
    assert "BEHAVIOR_RUBRIC" in probe and "确定性纯函数" in probe
    # 冻结 cases 不因 rubric 改变
    assert json.loads(json.dumps(cases)) == [{"args": [3], "expect": 6},
                                             {"args": [0], "expect": 0}]


def test_behavior_rubric_compat_when_old_contract_has_none():
    old_payload = json.dumps({"cases": [{"args": [3], "expect": 6},
                                        {"args": [0], "expect": 0}]})
    cases, rubric = ff._parse_contract_bundle(old_payload)
    assert cases is not None and rubric == []
    spec = {"name": "cap", "capability": "demo"}
    old_prompt = ff._gen_impl_prompt(spec, "", cases=cases)
    assert "behavior_rubric" not in old_prompt
    old_probe = ff._build_contract_probe("cap", cases)
    assert "BEHAVIOR_RUBRIC" not in old_probe
    assert "test_contract_cases" in old_probe


def test_run_once_records_behavior_rubric_in_ledger(tmp_path, monkeypatch):
    name = "p4a_rubric"
    ledger = _setup(tmp_path, monkeypatch)
    llm = _RubricLLM(name)
    try:
        entry = ff.run_once(llm, round_num=4)
        assert entry["status"] == "adopted", entry
        assert entry["behavior_rubric"] == ["务必是确定性的纯函数", "输入 0 返回 0"]
        assert any("behavior_rubric" in p and "务必是确定性的纯函数" in p
                   for p in llm.impl_prompts)
        row = _ledger_rows(ledger)[-1]
        assert row["behavior_rubric"] == ["务必是确定性的纯函数", "输入 0 返回 0"]
    finally:
        _cleanup(name)


def test_rejection_class_separates_root_causes():
    fh = _load_health()
    reasons = {
        "assertion_mismatch": "contract_mismatch: expect != got",
        "import_error": "contract_mismatch: - 断言/错误: ImportError: cannot import name 'x'",
        "spec_unmet": "overser_reject:flags=spec_unmet; reasons=测试源码与实现输出结构严重不匹配",
        "structure_mismatch": "test_impl_structure_mismatch: 测试访问 result['channels']",
        "negative_flip": "真 fitness 拒绝: 本次改动引入 2 个新失败（如 ['a']）",
        "syntax_error": "语法错误: invalid syntax",
        "registry_missing": "新能力未被 feature_registry 发现",
        "static_scan": "能力代码静态检查失败: 禁止危险调用",
        "other": "some other failure",
    }
    for expected, reason in reasons.items():
        assert fh.classify_rejection(reason) == expected, (expected, reason)
    # 兼容旧 5 类口径：只有真断言不匹配计入「断言不匹配」
    assert fh.categorize(reasons["assertion_mismatch"]) == "断言不匹配"
    for key in ("import_error", "spec_unmet", "structure_mismatch", "negative_flip"):
        assert fh.categorize(reasons[key]) == "其他"
    rows = [
        {"round": i + 1, "name": c, "status": "rejected", "reason": r}
        for i, (c, r) in enumerate(reasons.items())
    ]
    result = fh.analyze(rows, 20)
    assert result["rejection_counts"]["断言不匹配"] == 1
    counts = result["rejection_class_counts"]
    for key in reasons:
        assert counts[key] == 1, (key, counts)
    assert all("rejection_class" in item for item in result["rejections"])
    text = fh.format_text(result)
    assert "拒绝分类明细(rejection_class):" in text
    assert "ImportError" in text and "真断言不匹配" in text


def test_replay_real_ledger_five_rows_read_only(tmp_path):
    """离线重放真实账本 5 条 raw：只读取真实账本，输出写入临时目录。"""
    ledger = _REPO / "auto_evolve" / "engine" / "data" / "feature_foundry.jsonl"
    if not ledger.exists():
        return
    fh = _load_health()
    want = {7836, 7848, 7512, 7524, 7764}
    picked = []
    for line in ledger.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("round") in want and row.get("status") in ("adopted", "rejected"):
            picked.append(row)
    missing = want - {r["round"] for r in picked}
    if missing:
        pytest.skip(f"真实账本已轮转，缺少样本轮次 {sorted(missing)}")
    assert {r["round"] for r in picked} >= want
    tmp_ledger = tmp_path / "replay.jsonl"
    tmp_ledger.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in picked) + "\n",
        encoding="utf-8")
    result = fh.analyze(fh.load_rows(str(tmp_ledger)), 20)
    by_round = {i["round"]: i["rejection_class"] for i in result["rejections"]}
    assert by_round[7512] == "import_error"
    assert by_round[7524] == "import_error"
    assert by_round[7836] == "spec_unmet"
    assert by_round[7848] == "assertion_mismatch"
    assert by_round[7764] == "negative_flip"
    assert result["rejection_class_counts"]["assertion_mismatch"] == 1
    assert result["rejection_class_counts"]["import_error"] == 2
