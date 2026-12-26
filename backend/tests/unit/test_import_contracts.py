# -*- coding: utf-8 -*-
"""Cross-module import contract guard.

Why this exists (real incident, 2026-09-14)
-------------------------------------------
Three functions were removed from their modules while callers kept
importing them. Nothing caught it:

* ``embodiment.describe.chat_text``      -> ``cognition.compute_surprise()`` raised ImportError **in production**
* ``scene_memory.append_record(extra=)`` -> ``cognition.reflect()`` raised TypeError
* ``kb_import.extractor.norm_question``  -> ``dedup`` + ``llm_extract`` dead; **2 test files failed collection**

The collection failures were the sneaky part: pytest reported
``ERROR`` for the broken files, but *silently skipped every test in the
same directory*, so the suite looked "mostly green" while a whole
feature area was dark. An AST-only scan of the repo claimed 396 broken
imports; a real-import scan showed the true count of
``cannot import name`` errors was **zero once these three were fixed**.

This guard pins the *public symbol contract* of modules that other
modules import from. If a symbol disappears or is renamed, the test
fails with a clear message instead of letting a downstream module rot.

Maintenance
-----------
Adding a symbol here is cheap and is the intended workflow. Removing one
requires proving no caller uses it — that is the point of the guard.
"""

from __future__ import annotations

import importlib

import pytest

# ---------------------------------------------------------------------
# module -> symbols other modules depend on
# ---------------------------------------------------------------------
# Keep this list *evidence-driven*: every entry below was added because a
# real caller imports it. Do not bulk-dump whole modules — that turns the
# guard into noise and makes deletions look like ordinary churn.
IMPORT_CONTRACTS: dict[str, list[str]] = {
    # --- the modules involved in the 2026-09-14 incident ---------------
    "yanzhiti.embodiment.describe": ["chat_text", "describe_image"],
    "yanzhiti.embodiment.scene_memory": ["append_record"],
    "yanzhiti.kb_import.extractor": [
        "CandidateQA",
        "extract_candidates",
        "looks_like_question",
        "norm_question",
    ],
    "yanzhiti.kb_import.dedup": ["find_merge_candidates", "MergeSuggestion"],
    "yanzhiti.kb_import.llm_extract": [
        "extract_with_llm",
        "merge_candidates",
        "llm_available",
        "LlmExtractError",
    ],
}


@pytest.mark.parametrize(("module_name", "symbols"), sorted(IMPORT_CONTRACTS.items()))
def test_module_importable(module_name: str, symbols: list[str]) -> None:
    """The module itself must import cleanly.

    A module that raises on import is worse than a missing symbol: it
    takes down every caller *and* any test module that imports it.
    """
    try:
        importlib.import_module(module_name)
    except Exception as exc:  # noqa: BLE001 - report whatever went wrong
        pytest.fail(
            f"{module_name} failed to import: {type(exc).__name__}: {exc}\n"
            "If this module was intentionally removed, delete its entry "
            "from IMPORT_CONTRACTS *and* migrate its callers."
        )


@pytest.mark.parametrize(("module_name", "symbols"), sorted(IMPORT_CONTRACTS.items()))
def test_public_symbols_exist(module_name: str, symbols: list[str]) -> None:
    """Every contracted symbol must still be exported by the module."""
    module = importlib.import_module(module_name)
    missing = [name for name in symbols if not hasattr(module, name)]
    assert not missing, (
        f"{module_name} no longer exports {missing}. "
        "Callers import these symbols directly — removing/renaming one "
        "breaks them at import time (and silently skips sibling tests). "
        "Either restore the symbol or migrate every caller."
    )
