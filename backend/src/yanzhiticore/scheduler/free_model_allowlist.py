# -*- coding: utf-8 -*-
"""Ranked allowlist of built-in free models.

Only the models listed here may participate in Auto Mode scheduling and
auxiliary LLM features (e.g. input optimization). The order reflects the
capability ranking, strongest first; callers that need "the best available
free model" should iterate the list in order.

Each entry is a ``(provider_id, model_id)`` pair.
"""

from __future__ import annotations

from typing import FrozenSet, Tuple

# NOTE: `kilo/nvidia/nemotron-3-ultra-550b-a55b:free` and
# `kilo/poolside/laguna-m.1:free` were removed — they 404 ("model does not
# exist") at the gateway, and a dead first pick (or same-provider fallback)
# would abort the whole Auto Mode stream. Surviving fallbacks now rely on the
# cross-provider top-up in `_auto_mode.py` plus the other listed models.
FREE_MODEL_ALLOWLIST: Tuple[Tuple[str, str], ...] = (
    # Default free model is now Kilo's keyless auto-router: it is reachable
    # and genuinely free (cost=0) from any client, verified end-to-end. This
    # replaces OpenCode as the first pick, which 403s with FreeTierError for
    # every external call (OpenCode's free tier is only usable in-OpenCode).
    ("kilo", "kilo-auto/free"),
    # GitHub Models is free but needs a GH token (ghp_); kept as fallback for
    # users who configured one.
    ("github-models", "Meta-Llama-3.1-405B-Instruct"),
    ("kilo", "nvidia/nemotron-3-super-120b-a12b:free"),
    # NOTE: `opencode/deepseek-v4-flash-free` is rate-limited (FreeUsageLimitError
    # 429) and `opencode/nemotron-3-ultra-free` 403s with FreeTierError from any
    # external client. They are demoted to last-resort so Auto Mode only tries
    # them after every reachable provider fails; the cross-provider top-up in
    # `_auto_mode.py` handles the fallback.
    ("opencode", "nemotron-3-ultra-free"),
    ("opencode", "nemotron-3-super-free"),
)

FREE_MODEL_ALLOWLIST_SET: FrozenSet[Tuple[str, str]] = frozenset(
    FREE_MODEL_ALLOWLIST,
)


def is_allowed_free_model(provider_id: str, model_id: str) -> bool:
    """Return ``True`` when the model belongs to the ranked allowlist."""
    return (str(provider_id), str(model_id)) in FREE_MODEL_ALLOWLIST_SET
