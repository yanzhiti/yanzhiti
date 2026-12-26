"""Feature Foundry（自我造功能闭环）回归测试。"""
from __future__ import annotations

import json

import pytest


def test_feature_registry_discovers_seed_capability():
    from auto_evolve.engine import feature_registry

    names = {e["name"] for e in feature_registry.describe_features()}
    assert "rejection_digest" in names
    out = feature_registry.call("rejection_digest", window=5)
    assert "adopt_rate" in out and "top_reasons" in out


def test_static_check_blocks_dangerous_code():
    from auto_evolve.engine.feature_foundry import static_check

    good = (
        "NAME = 'demo'\nCAPABILITY = 'demo'\n"
        "def run(x: int) -> int:\n    return x + 1\n"
    )
    assert static_check(good, "feature")[0] is True
    bad = (
        "import subprocess\nNAME = 'bad'\nCAPABILITY = 'bad'\n"
        "def run(x):\n    return subprocess.run(['x'])\n"
    )
    ok, why = static_check(bad, "feature")
    assert not ok and "subprocess" in why
    assert not static_check("x = 1", "feature")[0]


def test_parse_feature_spec():
    from auto_evolve.engine.feature_proposal import parse_feature_spec

    good = json.dumps({
        "name": "error_cluster", "capability": "聚类错误签名",
        "rationale": "证据", "signature": "run(xs: list) -> dict",
        "acceptance": "断言", "consumer": "feature_proposal",
    })
    spec = parse_feature_spec("```json\n" + good + "\n```")
    assert spec and spec["name"] == "error_cluster"
    with pytest.raises(ValueError):
        parse_feature_spec("{}")
    with pytest.raises(ValueError):
        parse_feature_spec(json.dumps({"name": "BadName", "capability": "x"}))


def test_proposal_prompt_consumes_seed_capability():
    from auto_evolve.engine.feature_proposal import build_feature_proposal_prompt

    prompt = build_feature_proposal_prompt()
    assert "rejection_digest" in prompt or "adopt_rate" in prompt
    assert "已拥有的能力" in prompt


def test_static_check_allows_new_test_importing_registry():
    from auto_evolve.engine.feature_foundry import static_check

    code = (
        "from auto_evolve.engine import feature_registry\n"
        "def test_demo():\n"
        "    assert feature_registry.call('rejection_digest', window=3)['window'] <= 3\n"
    )
    assert static_check(code, "test")[0] is True
