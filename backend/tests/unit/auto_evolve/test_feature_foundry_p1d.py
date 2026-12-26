# -*- coding: utf-8 -*-
"""P1-D: product-domain capability wiring must be detected outside auto_evolve/."""

from pathlib import Path

from auto_evolve.engine.feature_foundry import _is_production_referenced
from auto_evolve.engine import feature_registry


def test_product_domain_reference_detected(tmp_path):
    root = Path(tmp_path)
    (root / "auto_evolve" / "engine").mkdir(parents=True)
    (root / "core").mkdir()
    (root / "core" / "processor.py").write_text(
        'from auto_evolve.engine import feature_registry\n'
        'fn = feature_registry.get_feature("cap_behind_product")\n',
        encoding="utf-8")
    assert _is_production_referenced("cap_behind_product", root) is True


def test_engine_scope_still_works(tmp_path):
    root = Path(tmp_path)
    (root / "auto_evolve" / "engine").mkdir(parents=True)
    (root / "auto_evolve" / "engine" / "x.py").write_text(
        'feature_registry.call("cap_in_engine")\n', encoding="utf-8")
    assert _is_production_referenced("cap_in_engine", root) is True


def test_p1d_capabilities_registered_and_consumed():
    for name in ("processor_payload_contract_guard", "kv_cache_pressure_router"):
        assert callable(feature_registry.get_feature(name))


def test_real_product_call_paths_smoke():
    import struct

    from core.processor import Processor
    from dual_model_gateway.kv_cache_compressor import KVCacheCompressor

    proc = Processor()
    assert proc({"a": 1}) == {"a": 1}
    assert proc.last_contract_report["ok"] is True

    comp = KVCacheCompressor()
    data = b"".join(struct.pack("f", float(i)) for i in range(4))
    assert len(comp.prune(data, [0.1, 0.2, 0.3, 0.4], token_size=4,
                          prune_ratio=0.5)) == 8
    plan = comp.plan_pressure(
        [{"id": "x", "context_tokens": 10, "cache_tokens": 10}],
        100, {"default": 200})
    assert plan["decisions"][0]["action"] == "allow"
