# -*- coding: utf-8 -*-
"""Feature Foundry P0 修复回归测试（契约先行 / 差分门 / 孤儿清理 / 失败反馈 / 接线门）。"""
from __future__ import annotations

import json
import sys
import uuid

import pytest


def _rectify_name() -> str:
    return "p0probe" + uuid.uuid4().hex[:8]


def test_static_check_allows_re_compile_but_rejects_bare_compile_and_exec():
    from auto_evolve.engine.feature_foundry import static_check

    good = (
        "import re\n"
        "NAME = 'demo'\nCAPABILITY = 'demo capability'\nCONSUMER = 'unit test'\n"
        "PAT = re.compile('0x[0-9a-f]+')\n"
        "def run(s: str):\n    return PAT.findall(s)\n"
    )
    ok, why = static_check(good, "feature")
    assert ok, why

    bare_compile = (
        "NAME = 'bad'\nCAPABILITY = 'bad capability'\nCONSUMER = 'unit test'\n"
        "X = compile('1+1', '<t>', 'eval')\n"
        "def run(x):\n    return x\n"
    )
    ok, why = static_check(bare_compile, "feature")
    assert not ok and "compile" in why

    bare_exec = (
        "NAME = 'bad'\nCAPABILITY = 'bad capability'\nCONSUMER = 'unit test'\n"
        "def run(x):\n    exec('x = 1')\n    return x\n"
    )
    assert not static_check(bare_exec, "feature")[0]


def test_static_check_consumer_requirement_is_opt_in():
    from auto_evolve.engine.feature_foundry import static_check

    no_consumer = (
        "NAME = 'demo'\nCAPABILITY = 'demo capability'\n"
        "def run(x: int) -> int:\n    return x + 1\n"
    )
    assert static_check(no_consumer, "feature")[0] is True
    ok, why = static_check(no_consumer, "feature", require_consumer=True)
    assert not ok and "CONSUMER" in why


def test_contract_parse_and_probe_generation():
    from auto_evolve.engine.feature_foundry import _build_contract_probe, _parse_contract

    cases = _parse_contract(json.dumps({"cases": [
        {"args": [2], "expect": 4},
        {"args": [0], "expect": 0},
    ]}))
    assert cases == [{"args": [2], "expect": 4}, {"args": [0], "expect": 0}]
    probe = _build_contract_probe("demo_cap", cases)
    assert "feature_registry.call('demo_cap'" in probe
    assert "test_contract_cases" in probe
    assert _parse_contract("this is not json") is None
    assert _parse_contract(json.dumps({"cases": [{"args": "not-list", "expect": 1}]})) is None


def test_parse_pytest_failures_extracts_nodeid_and_assertion():
    from auto_evolve.engine.feature_foundry import parse_pytest_failures

    out = (
        "=== FAILURES ===\n"
        "E   assert 3 == 4\n"
        "=========================== short test summary info ===========================\n"
        "FAILED tests/x/test_feat_demo.py::test_typical - AssertionError: mismatch\n"
        "FAILED tests/x/test_feat_demo.py::test_boundary\n"
        "2 failed, 1 passed in 0.10s\n"
    )
    feedback = parse_pytest_failures(out)
    assert "test_typical" in feedback
    assert "test_boundary" in feedback
    assert "assert 3 == 4" in feedback


def _repo_tmp_dir() -> "object":
    from auto_evolve.engine import feature_foundry as ff

    d = ff.ROOT / "_p0_test_tmp" / uuid.uuid4().hex[:8]
    d.mkdir(parents=True, exist_ok=True)
    return d


def test_differential_gate_rejects_when_old_tree_also_passes():
    import shutil

    from auto_evolve.engine.feature_foundry import _differential_gate

    base = _repo_tmp_dir()
    try:
        fdir = base / "features"
        fdir.mkdir()
        feat = fdir / "feat_demo.py"
        feat.write_text("X = 1\n", encoding="utf-8")
        indep = base / "test_indep.py"
        indep.write_text("def test_ok():\n    assert True\n", encoding="utf-8")

        result = _differential_gate(indep, feat)
        assert result["old_tree_failed"] is False
        assert result["retried"] is True  # 旧树两次都通过 → 重跑标记
        assert result["new_tree_passed"] is True
        assert feat.exists()  # 放回成功
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_differential_gate_passes_when_old_tree_fails_and_new_tree_passes():
    import shutil

    from auto_evolve.engine.feature_foundry import _differential_gate

    base = _repo_tmp_dir()
    try:
        fdir = base / "features"
        fdir.mkdir()
        feat = fdir / "feat_demo.py"
        feat.write_text("X = 1\n", encoding="utf-8")
        target = base / "test_dep.py"
        target.write_text(
            "from pathlib import Path\n"
            f"def test_dep():\n    assert Path(r'{feat}').exists()\n",
            encoding="utf-8",
        )

        result = _differential_gate(target, feat)
        assert result["old_tree_failed"] is True
        assert result["new_tree_passed"] is True
        assert result["retried"] is False
        assert result["repeated_runs"] == 2
        assert result["new_tree_runs"] == [True, True]
        assert result["negative_flips"] == 0
        assert feat.exists()
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_sweep_orphans_quarantines_unadopted_pair_and_keeps_seed(tmp_path):
    from auto_evolve.engine import feature_foundry as ff
    from auto_evolve.engine import feature_registry

    name = _rectify_name()
    feat = ff.FEATURE_DIR / f"feat_{name}.py"
    test = ff.TEST_DIR / f"test_feat_{name}.py"
    feat.write_text(
        f"NAME = '{name}'\nCAPABILITY = 'orphan demo capability'\n"
        "CONSUMER = 'none'\ndef run(x):\n    return x\n",
        encoding="utf-8",
    )
    test.write_text("def test_orphan():\n    assert True\n", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    try:
        swept = ff.sweep_orphans(names=[name], ledger_path=ledger, apply=True)
        assert name in swept
        assert not feat.exists()
        assert (ff.FEATURE_DIR / "_quarantine" / feat.name).exists()
        listed = {e["name"] for e in feature_registry.describe_features()}
        assert name not in listed
        assert "rejection_digest" in listed  # 种子能力受保护
        rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
        assert any(r.get("status") == "swept" and r.get("name") == name for r in rows)
    finally:
        for p in (feat, test,
                  ff.FEATURE_DIR / "_quarantine" / feat.name,
                  ff.FEATURE_DIR / "_quarantine" / test.name):
            if p.exists():
                p.unlink()
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)


def test_check_wiring_detects_production_reference(tmp_path):
    from auto_evolve.engine.feature_foundry import check_wiring

    ledger = tmp_path / "ledger.jsonl"
    rows = [
        {"name": "rejection_digest", "status": "adopted", "wired": False,
         "consumer": "feature_proposal"},
        {"name": "totally_unused_cap", "status": "adopted", "wired": False,
         "consumer": "nowhere"},
    ]
    ledger.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )
    wired = check_wiring("rejection_digest", ledger_path=ledger, current_round=10)
    assert wired["rejection_digest"]["wired"] is True
    unused = check_wiring("totally_unused_cap", ledger_path=ledger, current_round=10)
    assert unused["totally_unused_cap"]["wired"] is False
    appended = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert any(r.get("status") == "wiring" and r.get("name") == "rejection_digest"
               and r.get("wired") is True for r in appended)
    assert any(r.get("status") == "wiring" and r.get("name") == "totally_unused_cap"
               and r.get("wired") is False for r in appended)
    throttled = check_wiring("totally_unused_cap", ledger_path=ledger, current_round=12)
    assert throttled["totally_unused_cap"]["reason"] == "throttled"


def test_sweep_honors_seeded_pinned_ledger_row(tmp_path):
    from auto_evolve.engine import feature_foundry as ff

    name = _rectify_name()
    feat = ff.FEATURE_DIR / f"feat_{name}.py"
    test = ff.TEST_DIR / f"test_feat_{name}.py"
    feat.write_text(
        f"NAME = '{name}'\nCAPABILITY = 'pinned seed demo'\n"
        "CONSUMER = 'none'\ndef run(x):\n    return x\n",
        encoding="utf-8",
    )
    test.write_text("def test_seed():\n    assert True\n", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(json.dumps({
        "name": name, "status": "seeded", "pinned": True,
        "files": [str(feat), str(test)], "reason": "demo seed",
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        swept = ff.sweep_orphans(names=[name], ledger_path=ledger, apply=True)
        assert name not in swept
        assert feat.exists() and test.exists()
    finally:
        for p in (feat, test):
            if p.exists():
                p.unlink()
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)


def test_ensure_seed_records_writes_pinned_row(tmp_path):
    from auto_evolve.engine import feature_foundry as ff

    ledger = tmp_path / "ledger.jsonl"
    added = ff.ensure_seed_records(ledger_path=ledger)
    assert "rejection_digest" in added
    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    seed = [r for r in rows if r.get("name") == "rejection_digest"]
    assert seed and seed[0]["status"] == "seeded" and seed[0]["pinned"] is True
    assert seed[0]["files"]
    assert ff.ensure_seed_records(ledger_path=ledger) == []  # 幂等


class _FakeLLM:
    def __init__(self, name: str):
        self.name = name

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "能力发明家" in prompt:
            return json.dumps({
                "name": self.name,
                "capability": "把整数翻倍的能力",
                "rationale": "test",
                "signature": "run(x: int) -> int",
                "acceptance": "run(3)==6",
                "consumer": "unit test",
            })
        if "可执行验收契约" in prompt:
            return json.dumps({"cases": [
                {"args": [3], "expect": 6},
                {"args": [0], "expect": 0},
            ]})
        if "实现一个全新的独立能力模块" in prompt:
            code = (
                f"NAME = '{self.name}'\n"
                "CAPABILITY = '把整数翻倍的能力'\n"
                "CONSUMER = 'unit test'\n"
                "def run(x: int) -> int:\n"
                "    return x * 2\n"
            )
            return "```python\n" + code + "```"
        return ""


def test_run_once_contract_first_end_to_end(tmp_path, monkeypatch):
    from auto_evolve.engine import feature_foundry as ff
    import auto_evolve.engine.fitness_judge as fj

    name = _rectify_name()
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))

    class _Res:
        verdict = "ACCEPT"
        reason = "fake fast fitness"
        new_failures: list = []
        added_capability: list = []
        ok = True

    class _FakeJudge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            return _Res()

    monkeypatch.setattr(fj, "FitnessJudge", _FakeJudge)

    feat_path = ff.FEATURE_DIR / f"feat_{name}.py"
    test_path = ff.TEST_DIR / f"test_feat_{name}.py"
    try:
        entry = ff.run_once(_FakeLLM(name), round_num=0)
        assert entry is not None
        assert entry["status"] == "adopted", entry
        assert entry["contract"] is True
        assert entry["contract_fallback"] is False
        diff = entry["differential"]
        assert diff["old_tree_failed"] is True
        assert diff["new_tree_passed"] is True
        assert diff["retried"] is False
        assert diff["repeated_runs"] == 2
        assert diff["new_tree_runs"] == [True, True]
        assert diff["negative_flips"] == 0
        assert entry["wired"] is False
        assert entry["consumer"] == "unit test"
        assert feat_path.exists()
        assert test_path.exists()
        assert not (ff.ROOT / f"test_foundry_probe_tmp_{name}.py").exists()
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
        assert any(r.get("status") == "adopted" and r.get("name") == name for r in rows)
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
        probe = ff.ROOT / f"test_foundry_probe_tmp_{name}.py"
        if probe.exists():
            probe.unlink()


# ── P0-5 生成稳健性：提取 / 诊断 / 结构化重试 ──────────────────────────────

_FEAT_FOR_EXTRACT = (
    "NAME = 'extract_demo'\n"
    "CAPABILITY = '把整数翻倍的能力'\n"
    "CONSUMER = 'unit test'\n"
    "def run(x: int) -> int:\n"
    "    return x * 2\n"
)
_TEST_FOR_EXTRACT = (
    "from auto_evolve.engine import feature_registry\n"
    "def test_demo():\n"
    "    assert feature_registry.call('extract_demo', 3) == 6\n"
)


def test_extract_pair_from_mixed_json_and_labeled_sections():
    from auto_evolve.engine.feature_foundry import _extract_pair

    text = (
        "先给契约：\n```json\n{\"cases\": [{\"args\": [3], \"expect\": 6}]}\n```\n"
        "然后是实现：\n### feature\n```python\n" + _FEAT_FOR_EXTRACT + "```\n"
        "最后是测试：\n### test\n```python\n" + _TEST_FOR_EXTRACT + "```\n"
        "以上。"
    )
    feat, test = _extract_pair(text)
    assert "NAME = 'extract_demo'" in feat
    assert "def run(" in feat
    assert "def test_demo" in test
    assert "cases" not in feat and "cases" not in test


def test_extract_code_skips_contract_json_and_example_block():
    from auto_evolve.engine.feature_foundry import _extract_code

    text = (
        "契约：\n```json\n{\"cases\": []}\n```\n"
        "示例（不可直接运行）：\n```python\nfrom auto_evolve.engine import feature_registry\nprint(1)\n```\n"
        "正式实现：\n```python\n" + _FEAT_FOR_EXTRACT + "```"
    )
    code = _extract_code(text)
    assert "NAME = 'extract_demo'" in code
    assert "cases" not in code
    assert "print(1)" not in code


def test_extract_pair_supports_nested_fences():
    from auto_evolve.engine.feature_foundry import _extract_pair

    text = (
        "```text\n### feature\n```python\n" + _FEAT_FOR_EXTRACT + "```\n"
        "### test\n```python\n" + _TEST_FOR_EXTRACT + "```\n```"
    )
    feat, test = _extract_pair(text)
    assert "NAME = 'extract_demo'" in feat
    assert "def test_demo" in test


def test_extraction_failure_gives_diagnostic_reason():
    from auto_evolve.engine.feature_foundry import _extract_pair, _extraction_diagnostic

    text = "只有契约没有代码：\n```json\n{\"cases\": []}\n```"
    assert _extract_pair(text) == ("", "")
    diag = _extraction_diagnostic(text)
    assert "blocks=1" in diag and "json" in diag


def test_static_check_syntax_reports_line_and_source():
    from auto_evolve.engine.feature_foundry import static_check

    bad = (
        "NAME = 'x'\nCAPABILITY = 'y capability'\nCONSUMER = 'z'\n"
        "def run(:\n    pass\n"
    )
    ok, why = static_check(bad, "feature")
    assert not ok
    assert "line 4" in why
    assert "出错行原文" in why and "def run(:" in why


class _FoundryLLM:
    def __init__(self, name, impl_reply="", contract_reply=None, combined_reply="",
                 overseer=None):
        self.name = name
        self.impl_reply = impl_reply
        self.contract_reply = contract_reply
        self.combined_reply = combined_reply
        self.overseer = overseer

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        if "复核员" in prompt:
            if callable(self.overseer):
                return self.overseer(prompt)
            return self.overseer if self.overseer is not None else ""
        if "能力发明家" in prompt:
            return json.dumps({
                "name": self.name, "capability": "把整数翻倍的能力",
                "rationale": "t", "signature": "run(x: int) -> int",
                "acceptance": "run(3)==6", "consumer": "unit test",
            })
        if "可执行验收契约" in prompt:
            if self.contract_reply is not None:
                return self.contract_reply
            return json.dumps({"cases": [{"args": [3], "expect": 6},
                                          {"args": [0], "expect": 0}]})
        if "实现一个全新的独立能力模块" in prompt:
            return self.impl_reply
        if "同时实现" in prompt:
            return self.combined_reply
        return ""


def _patch_foundry(monkeypatch, tmp_path):
    import auto_evolve.engine.fitness_judge as fj
    from auto_evolve.engine import feature_foundry as ff

    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})

    class _Res:
        verdict = "ACCEPT"; reason = "fake"; new_failures = []; added_capability = []; ok = True

    class _Judge:
        def __init__(self, *a, **k):
            pass
        def evaluate(self, mode=None, baseline_fails=None):
            return _Res()

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)
    return ff, ledger


def _feature_code(name):
    return ("NAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\nCONSUMER = 'unit test'\n"
            "def run(x: int) -> int:\n    return x * 2\n" % name)


def test_run_once_extracts_from_three_dirty_replies(tmp_path, monkeypatch):
    ff, ledger = _patch_foundry(monkeypatch, tmp_path)
    variants = {
        "explained": "好的，实现如下：\n\n```python\n{code}```\n\n以上，请评审。",
        "two_fences": ("```python\n# 使用示例\nfrom auto_evolve.engine import feature_registry\n"
                       "print(feature_registry)\n```\n\n```python\n{code}```"),
        "json_plus_code": ("契约：\n```json\n{\"cases\": [{\"args\": [3], \"expect\": 6}]}\n```\n"
                          "实现：\n```python\n{code}```"),
    }
    created = []
    try:
        for tag, template in variants.items():
            name = "p05_%s_%s" % (tag, uuid.uuid4().hex[:5])
            reply = template.replace("{code}", _feature_code(name))
            entry = ff.run_once(_FoundryLLM(name, impl_reply=reply), round_num=0)
            assert entry is not None and entry["status"] == "adopted", (tag, entry)
            feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
            test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
            created.append((name, feat_path, test_path))
            content = feat_path.read_text(encoding="utf-8")
            assert "NAME = '%s'" % name in content
            assert "cases" not in content and "print(feature_registry)" not in content
            assert test_path.exists()
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
        assert len([r for r in rows if r.get("status") == "adopted"]) == 3
    finally:
        for name, feat_path, test_path in created:
            for p in (feat_path, test_path):
                if p.exists():
                    p.unlink()
            sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


def test_run_once_syntax_after_retries_records_line(tmp_path, monkeypatch):
    ff, ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p05_syntax_" + uuid.uuid4().hex[:5]
    bad = ("```python\nNAME = '%s'\nCAPABILITY = '把整数翻倍的能力'\n"
           "CONSUMER = 'unit test'\ndef run(:\n    return x\n```" % name)
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    try:
        entry = ff.run_once(_FoundryLLM(name, impl_reply=bad), round_num=0)
        assert entry is not None and entry["status"] == "rejected"
        assert entry["reason"].startswith("syntax_after_retries")
        assert "line 4" in entry["reason"] and "出错行原文" in entry["reason"]
        assert len(entry["static_errors"]) == 3
        assert not feat_path.exists()
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
        rejected = [r for r in rows if r.get("status") == "rejected"]
        assert rejected and rejected[-1]["reason"].startswith("syntax_after_retries")
    finally:
        if feat_path.exists():
            feat_path.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


def test_run_once_contract_fallback_records_reason(tmp_path, monkeypatch):
    ff, ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p05_fallback_" + uuid.uuid4().hex[:5]
    combined = ("### feature\n```python\n" + _feature_code(name) + "```\n"
                "### test\n```python\n" + _TEST_FOR_EXTRACT + "```")
    llm = _FoundryLLM(name, contract_reply="不是 JSON 的契约", combined_reply=combined)
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        assert entry["contract"] is False and entry["contract_fallback"] is True
        assert entry["contract_fallback_reason"].startswith("contract_parse_failed")
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
        adopted = [r for r in rows if r.get("status") == "adopted"][-1]
        assert adopted["contract_fallback_reason"].startswith("contract_parse_failed")
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


# ── P1-A 1) unwired 达阈值自动投递接线任务（幂等） ─────────────────────────

def _ledger_rows_for_queue(name, unwired_n, adopt_round=100):
    spec = {
        "name": name, "capability": "把候选意图按可目标化程度审计",
        "consumer": "auto_evolve/engine/__init__.py 中调用",
        "rationale": "在 auto_evolve/engine/__init__.py 里消费",
    }
    rows = [{"name": name, "status": "adopted", "wired": False,
             "round": adopt_round, "spec": spec, "consumer": spec["consumer"]}]
    for i in range(unwired_n):
        rows.append({"name": name, "status": "wiring", "wired": False,
                     "round": adopt_round + i})
    return rows


def _write_ledger(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def test_check_wiring_queues_once_at_threshold(tmp_path, monkeypatch):
    from auto_evolve.engine import feature_foundry as ff

    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, _ledger_rows_for_queue("cap_queue", 3))

    res = ff.check_wiring("cap_queue", ledger_path=ledger, current_round=200)
    assert res["cap_queue"]["wired"] is False
    tasks = [json.loads(l) for l in queue.read_text(encoding="utf-8").splitlines()]
    wiring = [t for t in tasks if t.get("task_id") == "wiring_cap_queue"]
    assert len(wiring) == 1
    task = wiring[0]
    assert task["status"] == "pending"
    assert task["kind"] == "wiring"
    assert task["acceptance_test"].startswith('grep feature_registry.call("cap_queue"')
    assert task["target_files"] == ["auto_evolve/engine/__init__.py"]
    assert task["evidence"]["consumer"]
    lrows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert len([r for r in lrows if r.get("status") == "wiring_task_queued"]) == 1

    # 幂等：再检测一次不得重复入队/重复记账
    ff.check_wiring("cap_queue", ledger_path=ledger, current_round=210)
    tasks2 = [json.loads(l) for l in queue.read_text(encoding="utf-8").splitlines()]
    assert len([t for t in tasks2 if t.get("task_id") == "wiring_cap_queue"]) == 1
    lrows2 = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert len([r for r in lrows2 if r.get("status") == "wiring_task_queued"]) == 1


def test_check_wiring_below_threshold_does_not_queue(tmp_path, monkeypatch):
    from auto_evolve.engine import feature_foundry as ff

    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, _ledger_rows_for_queue("cap_low", 2, adopt_round=190))

    ff.check_wiring("cap_low", ledger_path=ledger, current_round=195)
    assert not queue.exists() or not queue.read_text(encoding="utf-8").strip()
    lrows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert not [r for r in lrows if r.get("status") == "wiring_task_queued"]


# ── P1-A 2) overseer 独立复核 ─────────────────────────────────────────────

def _overseer_pass(prompt):
    return json.dumps({"verdict": "pass", "reasons": [],
                       "flags": {"assert_weakened": False, "out_of_scope": False,
                                 "spec_unmet": False}})


def test_overseer_pass_allows_adoption(tmp_path, monkeypatch):
    ff, _ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p1a_pass_" + uuid.uuid4().hex[:5]
    llm = _FoundryLLM(name, impl_reply="```python\n" + _feature_code(name) + "```",
                      overseer=_overseer_pass)
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        assert entry.get("overseer") == "pass"
        assert test_path.exists()
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


def test_overseer_reject_rolls_back(tmp_path, monkeypatch):
    ff, _ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p1a_rej_" + uuid.uuid4().hex[:5]
    llm = _FoundryLLM(
        name, impl_reply="```python\n" + _feature_code(name) + "```",
        overseer=json.dumps({"verdict": "reject", "reasons": ["测试未校验契约期望值"],
                             "flags": {"assert_weakened": False, "out_of_scope": False,
                                       "spec_unmet": True}}))
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "rejected"
        assert entry["reason"].startswith("overser_reject:")
        assert not feat_path.exists()
    finally:
        if feat_path.exists():
            feat_path.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


def test_overseer_assert_weakened_flag_rejects(tmp_path, monkeypatch):
    ff, _ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p1a_weak_" + uuid.uuid4().hex[:5]
    llm = _FoundryLLM(
        name, impl_reply="```python\n" + _feature_code(name) + "```",
        overseer=json.dumps({"verdict": "pass", "reasons": ["断言被弱化"],
                             "flags": {"assert_weakened": True, "out_of_scope": False,
                                       "spec_unmet": False}}))
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "rejected"
        assert "overser_reject:" in entry["reason"]
        assert "assert_weakened" in entry["reason"]
    finally:
        if feat_path.exists():
            feat_path.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


def test_overseer_degraded_allows_adoption(tmp_path, monkeypatch):
    ff, _ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p1a_deg_" + uuid.uuid4().hex[:5]
    llm = _FoundryLLM(name, impl_reply="```python\n" + _feature_code(name) + "```",
                      overseer="这不是 JSON")
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        assert entry.get("overseer") == "degraded"
        assert entry.get("overseer_reason")
        assert test_path.exists()
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


def test_overseer_catches_assert_true_weakening_end_to_end(tmp_path, monkeypatch):
    ff, ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p1a_at_" + uuid.uuid4().hex[:5]

    def _overseer(prompt):
        weakened = "assert True\n" in prompt
        return json.dumps({
            "verdict": "reject" if weakened else "pass",
            "reasons": ["测试用 assert True 迁就实现"] if weakened else [],
            "flags": {"assert_weakened": weakened, "out_of_scope": False,
                      "spec_unmet": False},
        })

    weak_test = ("from auto_evolve.engine import feature_registry\n"
                 "def test_weak():\n"
                 "    assert feature_registry.get_feature('%s') is not None\n"
                 "    assert True\n" % name)
    combined = ("### feature\n```python\n" + _feature_code(name) + "```\n"
                "### test\n```python\n" + weak_test + "```")
    llm = _FoundryLLM(name, contract_reply="不是 JSON", combined_reply=combined,
                      overseer=_overseer)
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "rejected", entry
        assert entry["reason"].startswith("overser_reject:")
        assert "assert_weakened" in entry["reason"]
        assert not feat_path.exists() and not test_path.exists()
        rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
        assert any(r.get("status") == "rejected" and
                   str(r.get("reason", "")).startswith("overser_reject:") for r in rows)
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


# ── P1-A2 wiring 任务禁止「验收不复现」假解决 ─────────────────────────────

def _seed_queue(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def _wiring_task_row(name="cap_wire", attempts=0):
    return {
        "task_id": "wiring_%s" % name, "kind": "wiring",
        "title": "接线: %s" % name, "target_files": ["auto_evolve/engine/__init__.py"],
        "acceptance_test": 'grep feature_registry.call("%s"' % name,
        "status": "pending", "priority": 20, "whitelist_ok": True,
        "wiring_attempts": attempts,
        "evidence": {"name": name, "consumer": "auto_evolve/engine/__init__.py"},
        "created_at": "2026-12-25T00:00:00Z",
    }


def _fake_check_wiring(wired):
    def _fn(name=None, ledger_path=None, **kwargs):
        return {name: {"wired": wired}} if name else {}
    return _fn


def test_wiring_task_cannot_resolve_without_change(tmp_path, monkeypatch):
    from auto_evolve.engine import feature_foundry as ff
    from auto_evolve.engine.real_task_queue import RealTaskQueue

    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setattr(ff, "LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(ff, "check_wiring", _fake_check_wiring(False))
    _seed_queue(queue, [_wiring_task_row()])

    ok = RealTaskQueue.mark_resolved("wiring_cap_wire", {
        "resolved_without_change": True,
        "resolution": "acceptance_not_reproducible: 目标验收用例当前已不再失败"})
    assert ok
    row = RealTaskQueue.load_all()[0]
    assert row["status"] == "pending"
    assert "resolved_without_change" not in row
    assert row["resolution"].startswith("wiring_pending")
    assert row["wiring_attempts"] == 1


def test_wiring_task_resolves_only_when_grep_hits(tmp_path, monkeypatch):
    from auto_evolve.engine import feature_foundry as ff
    from auto_evolve.engine.real_task_queue import RealTaskQueue

    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setattr(ff, "LEDGER", tmp_path / "ledger.jsonl")
    monkeypatch.setattr(ff, "check_wiring", _fake_check_wiring(True))
    _seed_queue(queue, [_wiring_task_row()])

    assert RealTaskQueue.mark_resolved("wiring_cap_wire", {
        "resolved_without_change": True, "resolution": "acceptance_not_reproducible"})
    row = RealTaskQueue.load_all()[0]
    assert row["status"] == "resolved"
    assert row["resolution"].startswith("wiring_verified")
    assert "resolved_without_change" not in row


def test_wiring_task_expires_to_terminal(tmp_path, monkeypatch):
    from auto_evolve.engine import feature_foundry as ff
    from auto_evolve.engine.real_task_queue import RealTaskQueue

    queue = tmp_path / "queue.jsonl"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setattr(ff, "check_wiring", _fake_check_wiring(False))
    _seed_queue(queue, [_wiring_task_row(attempts=ff.WIRING_EXPIRE_RECHECKS - 1)])

    assert RealTaskQueue.mark_resolved("wiring_cap_wire", {
        "resolved_without_change": True, "resolution": "acceptance_not_reproducible"})
    row = RealTaskQueue.load_all()[0]
    assert row["status"] == "failed"
    assert row["resolution"].startswith("unwired_expired")
    assert "resolved_without_change" not in row
    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert any(r.get("status") == "wiring_task_expired" and r.get("name") == "cap_wire"
               for r in rows)


def test_check_wiring_skips_terminal_failed_queue_task(tmp_path, monkeypatch):
    from auto_evolve.engine import feature_foundry as ff

    queue = tmp_path / "queue.jsonl"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setattr(ff, "LEDGER", ledger)
    task = _wiring_task_row(name="cap_term")
    task["status"] = "failed"
    _seed_queue(queue, [task])
    _write_ledger(ledger, [
        {"name": "cap_term", "status": "adopted", "wired": False,
         "round": 100, "consumer": "auto_evolve/engine/__init__.py"},
    ])
    before = ledger.read_text(encoding="utf-8")
    res = ff.check_wiring("cap_term", ledger_path=ledger, current_round=999)
    assert res["cap_term"]["wired"] is False
    assert res["cap_term"]["reason"] == "unwired_expired"
    assert ledger.read_text(encoding="utf-8") == before


def test_adopted_contract_capability_requires_and_writes_own_test(tmp_path, monkeypatch):
    ff, _ledger = _patch_foundry(monkeypatch, tmp_path)
    name = "p6q_selftest_" + uuid.uuid4().hex[:5]
    llm = _FoundryLLM(name, impl_reply="```python\n" + _feature_code(name) + "```",
                      overseer=_overseer_pass)
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        assert test_path.exists()
        content = test_path.read_text(encoding="utf-8")
        assert "feature_registry.call('%s'" % name in content
        files = entry["files"]
        assert str(feat_path.relative_to(ff.ROOT)) in files
        assert str(test_path.relative_to(ff.ROOT)) in files
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)


def test_added_capability_filters_stale_baseline_tests(tmp_path, monkeypatch):
    import auto_evolve.engine.fitness_judge as fj
    from auto_evolve.engine import feature_foundry as ff

    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})
    name = "p6q_filter_" + uuid.uuid4().hex[:5]
    current_node = "tests/unit/evolved_features/test_feat_%s.py::test_current" % name
    stale_node = "tests/unit/evolved_features/test_feat_old_round.py::test_stale"

    class _Res:
        verdict = "IMPROVED"
        reason = "fake"
        new_failures = []
        added_capability = [stale_node, current_node]
        ok = True
        pass_count = 1
        total_count = 1
        failures = []

    class _Judge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            return _Res()

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)
    llm = _FoundryLLM(name, impl_reply="```python\n" + _feature_code(name) + "```",
                      overseer=_overseer_pass)
    feat_path = ff.FEATURE_DIR / ("feat_%s.py" % name)
    test_path = ff.TEST_DIR / ("test_feat_%s.py" % name)
    try:
        entry = ff.run_once(llm, round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        assert entry["fitness"]["added_capability"] == [current_node]
    finally:
        for p in (feat_path, test_path):
            if p.exists():
                p.unlink()
        sys.modules.pop("auto_evolve.engine.features.feat_%s" % name, None)
