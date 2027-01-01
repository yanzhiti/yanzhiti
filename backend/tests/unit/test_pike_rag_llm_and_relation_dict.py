# -*- coding: utf-8 -*-
"""Regression tests for PIKE-RAG LLM calls and ``Relation`` serialisation.

2027-01-01 bugs (``agents/xingzierai_port/rag/pike``):

1. All seven LLM call sites passed ``comessages=`` instead of ``messages=``.
   The resulting TypeError was swallowed by the broad ``except Exception``
   guard, so every LLM-backed path was dead and silently degraded to the
   rule-based fallback.
2. ``Relation.to_dict()`` wrote the ``"source"`` key twice — first the subject
   entity, then the provenance metadata — so the later literal overwrote the
   entity and the subject was lost on serialisation.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

_PKG = "yanzhiti.agents.xingzierai_port"


def _import_pike(module: str):
    """Import a pike submodule.

    The vendored ``xingzierai_port`` package ``__init__`` currently fails on
    unrelated optional deps, so fall back to a minimal stub parent package
    that still points at the real directory.
    """
    try:
        return importlib.import_module(f"{_PKG}.rag.pike.{module}")
    except Exception:  # noqa: BLE001 - 见 docstring
        root = (
            Path(__file__).resolve().parents[2]
            / "src" / "yanzhiti" / "agents" / "xingzierai_port"
        )
        if _PKG not in sys.modules:
            stub = types.ModuleType(_PKG)
            stub.__path__ = [str(root)]  # type: ignore[attr-defined]
            sys.modules[_PKG] = stub
        return importlib.import_module(f"{_PKG}.rag.pike.{module}")


def test_relation_to_dict_keeps_source_entity_and_provenance():
    ke = _import_pike("knowledge_extractor")
    relation = ke.Relation(
        source_entity="Alice",
        target_entity="Bob",
        relation_type=ke.RelationType.IS_A,
        source="doc.md",
    )
    data = relation.to_dict()
    assert data["source"] == "Alice", "主语实体被来源字段覆盖了"
    assert data["source_document"] == "doc.md"
    assert data["target"] == "Bob"


def test_llm_entity_extraction_uses_messages_kwarg():
    ke = _import_pike("knowledge_extractor")

    class FakeLLM:
        def __init__(self):
            self.calls = []

        def chat(self, messages=None, **kwargs):
            self.calls.append(messages)
            return '[{"name": "Alice", "type": "person"}]'

    llm = FakeLLM()
    extractor = ke.KnowledgeExtractor(use_llm=True, llm_client=llm)
    entities = extractor.extract_entities("Alice is here", source="doc.md")

    assert [e.name for e in entities] == ["Alice"]
    assert len(llm.calls) == 1, "LLM 路径没有真的调到 client.chat(messages=...)"
