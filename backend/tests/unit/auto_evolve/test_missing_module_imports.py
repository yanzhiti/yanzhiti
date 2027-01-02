# -*- coding: utf-8 -*-
"""Regression: missing module imports that turned into runtime NameErrors.

2027-01-02:
  * ``agent_dev.py`` used ``re`` (``_infer_parent_class``) and ``time``
    (``_record_credential_audit`` / credential alert helpers) without ever
    importing them → NameError as soon as those helpers were reached.
  * ``discovery_loop.py`` used ``json`` / ``hashlib`` in
    ``CalibrationValidator.search_documents`` (cache key) and
    ``_suggest_auth_fix`` without module-level imports → NameError.
  * ``json_parser._repair_and_validate_json`` passed an undefined
    ``expected_type`` to the repair helpers; the NameError was swallowed by
    the surrounding ``except Exception``, so the common-fix / truncated
    repair fallbacks silently never ran.
"""
from __future__ import annotations

from auto_evolve.engine import agent_dev, discovery_loop, json_parser


def test_agent_dev_infer_parent_class_works():
    got = agent_dev._infer_parent_class(
        "def foo():\n    pass\n",
        "class Alpha:\n    def foo\n",
    )
    assert got == "Alpha"


def test_agent_dev_exposes_time_module():
    # _record_credential_audit / _trigger_credential_alert / _mark_credential_for_rotation
    # all call time.time().
    assert callable(getattr(agent_dev.time, "time", None))


def test_discovery_loop_search_documents_uses_json_and_hashlib(monkeypatch):
    validator = discovery_loop.CalibrationValidator()
    monkeypatch.setattr(validator, "_try_search_backends", lambda *a, **k: [])
    assert validator.search_documents("hello world") == []


def test_json_parser_repair_path_returns_dict():
    pipe = json_parser.JsonParserPipeline()
    out = pipe._repair_and_validate_json('{"a": 1,}')
    assert isinstance(out, dict)
    assert out.get("a") == 1


def test_workspace_utils_agentscope_version_uses_yanzhiticore():
    """_agentscope_version() 曾引用未导入的 ``agentscope``（包已改名 yanzhiticore）。"""
    from yanzhiticore.workspace._utils import _agentscope_version

    version = _agentscope_version()
    assert isinstance(version, str) and version
