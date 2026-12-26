"""种子能力契约测试（新增能力测试统一放在 tests/unit/auto_evolve/evolved_features/）。"""
from auto_evolve.engine import feature_registry


def test_rejection_digest_seed_capability_is_discoverable_and_callable():
    names = {e["name"] for e in feature_registry.describe_features()}
    assert "rejection_digest" in names
    out = feature_registry.call("rejection_digest", window=10)
    assert out["window"] <= 10
    assert 0.0 <= out["adopt_rate"] <= 1.0
    assert isinstance(out["top_reasons"], list)
