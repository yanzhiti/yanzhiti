from auto_evolve.engine import feature_registry
def test_demo():
    assert feature_registry.call('p05_fallback_af492', 3) == 6
