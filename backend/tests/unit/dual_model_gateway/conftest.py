# -*- coding: utf-8 -*-
"""Pytest config for dual_model_gateway unit tests.

``dual_model_gateway/`` is NOT a Python package (no ``__init__.py``). Its
modules use top-level imports (``from models import ...``,
``from config import ...``, ``from gateway import ...``). This conftest
inserts the gateway source directory at the front of ``sys.path`` so the
unit tests can import those modules directly — no network access required.
"""
import sys
from pathlib import Path

# tests/unit/dual_model_gateway/conftest.py -> parents[3] = repo root
_GATEWAY_SRC = Path(__file__).resolve().parents[3] / "dual_model_gateway"

if str(_GATEWAY_SRC) not in sys.path:
    sys.path.insert(0, str(_GATEWAY_SRC))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _ensure_gateway_path_priority():
    """Ensure gateway source is at front of sys.path before each test.

    Other test packages may import top-level modules named ``config``,
    ``gateway``, or ``models`` that shadow the dual_model_gateway source.
    This autouse fixture re-asserts path priority and clears stale module
    cache entries before every test in this directory.
    """
    _p = str(_GATEWAY_SRC)
    if _p in sys.path:
        sys.path.remove(_p)
    sys.path.insert(0, _p)
    for mod_name in ("config", "gateway", "models"):
        sys.modules.pop(mod_name, None)
    yield


@pytest.fixture(scope="module")
def gateway():
    """A DualModelGateway wired to the real config.yaml.

    Construction only builds an AsyncOpenAI client + reads config — it does
    NOT open any network connection, so this is safe for unit tests.
    """
    from config import load_config
    from gateway import DualModelGateway

    cfg = load_config(str(_GATEWAY_SRC / "config.yaml"))
    return DualModelGateway(cfg)
