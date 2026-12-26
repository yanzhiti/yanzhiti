# -*- coding: utf-8 -*-
"""P4-B auto-generated consumer wiring test for router_channel_outcome_replay_planner."""

import importlib.util
import json
import os
import uuid
from pathlib import Path

from auto_evolve.engine import feature_registry

ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_TARGETS = ["dual_model_gateway/experience_router.py"]
_OVERRIDE = os.environ.get("YZT_WIRING_TARGET_PATHS", "").strip()
TARGETS = ([Path(p) for p in json.loads(_OVERRIDE)] if _OVERRIDE
           else [ROOT / rel for rel in _DEFAULT_TARGETS])


def _load_target(path: Path, tag: str):
    modname = "_wired_consumer_%s_%s" % (tag, uuid.uuid4().hex[:8])
    spec = importlib.util.spec_from_file_location(modname, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_wiring_calls_feature_registry(monkeypatch):
    calls = []

    def fake_call(cap_name, *args, **kwargs):
        calls.append((cap_name, args, kwargs))
        return {"wired": True}

    monkeypatch.setattr(feature_registry, "call", fake_call)
    for idx, target in enumerate(TARGETS):
        calls.clear()
        mod = _load_target(target, "call_%d" % idx)
        fn = getattr(mod, "_call_evolved_router_channel_outcome_replay_planner")
        out = fn({"probe": True})
        assert calls, "wiring helper in %s did not call feature_registry.call" % target
        assert calls[0][0] == "router_channel_outcome_replay_planner"
        assert calls[0][1] == ({"probe": True},)
        assert out == {"wired": True}


def test_wiring_fail_open(monkeypatch):
    def boom(cap_name, *args, **kwargs):
        raise RuntimeError("wired capability failed")

    monkeypatch.setattr(feature_registry, "call", boom)
    mod = _load_target(TARGETS[0], "fail_open")
    fn = getattr(mod, "_call_evolved_router_channel_outcome_replay_planner")
    assert fn({"probe": True}) is None



def test_wiring_semantic_entry_invokes_registry(monkeypatch):
    calls = []

    def fake_call(cap_name, *args, **kwargs):
        calls.append((cap_name, args, kwargs))
        return {"wired": True}

    monkeypatch.setattr(feature_registry, "call", fake_call)
    mod = _load_target(TARGETS[0], "semantic_0")
    owner = mod
    if "":
        owner = getattr(mod, "")()
    fn = getattr(owner, "get_experience_router")
    import inspect
    params = list(inspect.signature(fn).parameters.values())
    pos = [p for p in params if p.kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    ) and p.default is inspect.Parameter.empty]
    kw = {p.name: None for p in params if p.kind == inspect.Parameter.KEYWORD_ONLY
           and p.default is inspect.Parameter.empty}
    try:
        fn(*([None] * len(pos)), **kw)
    except Exception:
        pass
    assert calls, "entry get_experience_router in %s did not call feature_registry.call" % TARGETS[0]
    assert calls[0][0] == "router_channel_outcome_replay_planner"
