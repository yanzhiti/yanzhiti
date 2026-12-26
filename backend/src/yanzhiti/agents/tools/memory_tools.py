# -*- coding: utf-8 -*-
"""OpenViking-style memory browsing tools.

These tools give the AI agent the ability to **browse its own memory**
like a file system — listing topics, viewing the memory tree, and
expanding entries from L0 (summary) → L1 (overview) → L2 (full text).

This implements the OpenViking principle: "AI's memory should not be
a black box; it should be a folder the AI can browse."

Tools provided:
* ``memory_ls`` — list all memory topics with L0 summaries
* ``memory_tree`` — show the full memory directory tree
* ``memory_expand`` — expand a topic from L0 to L1 or L2

These are registered via ``@tool_descriptor`` and auto-collected by
the tool registry on import.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from yanzhiticore.message import TextBlock, ToolResultState
from yanzhiticore.tool import ToolChunk

from ...runtime.tool_registry import tool_descriptor
from ...config.context import get_current_workspace_dir, get_current_memory_manager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_memory_manager() -> Any:
    """Get the current session's memory manager from context."""
    mgr = get_current_memory_manager()
    if mgr is not None:
        return mgr
    # Fallback: try workspace-based lookup
    return None


def _tool_error(text: str) -> ToolChunk:
    return ToolChunk(
        is_last=True,
        state=ToolResultState.ERROR,
        content=[TextBlock(type="text", text=text)],
    )


def _tool_success(text: str) -> ToolChunk:
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[TextBlock(type="text", text=text)],
    )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@tool_descriptor(
    requires_sandbox=(),
    async_execution=False,
    description="List all memory topics with one-sentence summaries (L0 layer).",
)
def memory_ls(max_topics: int = 50) -> ToolChunk:
    """List all memory topics with their L0 one-sentence summaries.

    This is the lightweight "directory listing" of your memory. Each
    topic shows a one-line summary (~100 tokens) so you can quickly
    decide which memories are relevant before loading more detail.

    Use ``memory_expand`` to drill deeper into a specific topic.

    Args:
        max_topics (`int`, optional):
            Maximum number of topics to return. Defaults to 50.

    Returns:
        `ToolResponse`: A formatted list of topics with L0 summaries.
    """
    mgr = _get_memory_manager()
    if mgr is None:
        return _tool_error(
            "Memory manager not available. Layered memory requires "
            "an active session with a memory backend.",
        )

    if not getattr(mgr, "_layered_enabled", False):
        return _tool_error(
            "Layered memory is not enabled. Initialize it first.",
        )

    topics = mgr.list_layered_topics()
    if not topics:
        return _tool_success(
            "No layered memory entries yet. Memory entries are created "
            "during auto-memory or dream cycles.",
        )

    lines = [f"## Memory Topics ({len(topics)} total)\n"]
    for i, t in enumerate(topics[:max_topics]):
        l0 = t.get("l0", "(no summary)")
        topic = t.get("topic", "?")
        lines.append(f"{i + 1}. **{topic}**: {l0}")

    if len(topics) > max_topics:
        lines.append(f"\n... and {len(topics) - max_topics} more (increase max_topics to see all)")

    lines.append("\n---")
    lines.append(
        "Use `memory_expand(topic='<name>', to_layer='l1')` "
        "to get more detail on a specific topic.",
    )
    return _tool_success("\n".join(lines))


@tool_descriptor(
    requires_sandbox=(),
    async_execution=False,
    description="Show the full memory directory tree (all layers).",
)
def memory_tree() -> ToolChunk:
    """Display the full memory directory tree.

    Shows the hierarchical structure of your memory: topics as folders,
    L0/L1/L2 as files within each topic. This is the OpenViking-style
    "browsable file system" view of your memory.

    Returns:
        `ToolResponse`: A tree-formatted view of the memory directory.
    """
    mgr = _get_memory_manager()
    if mgr is None:
        return _tool_error("Memory manager not available.")

    if not getattr(mgr, "_layered_enabled", False):
        return _tool_error("Layered memory is not enabled.")

    tree = mgr.layered_tree()
    if not tree:
        return _tool_success("Memory tree is empty.")

    lines = ["## Memory Directory Tree\n"]
    lines.append("```")
    lines.append("layered_memory/")
    for topic, info in sorted(tree.items()):
        l0 = info.get("_l0", "") if isinstance(info, dict) else ""
        lines.append(f"├── {topic}/")
        lines.append(f"│   ├── L0.md  # {l0[:60]}")
        lines.append(f"│   ├── L1.md  (overview)")
        lines.append(f"│   └── L2.md  (full content)")
    lines.append("```")
    lines.append(
        f"\nTotal: {len(tree)} topics. "
        "Use `memory_ls` for a compact list or `memory_expand` to read content.",
    )
    return _tool_success("\n".join(lines))


@tool_descriptor(
    requires_sandbox=(),
    async_execution=False,
    description="Expand a memory topic from L0 summary to L1 overview or L2 full content.",
)
def memory_expand(
    topic: str,
    to_layer: str = "l1",
) -> ToolChunk:
    """Expand a memory topic to a deeper layer (L0 → L1 → L2).

    This implements **on-demand loading**: you first see cheap L0
    summaries via ``memory_ls``, then call this tool to get more
    detail only for the topics you need.

    Loading sequence (like reading a book):
    * L0 = title (one sentence, ~100 tokens) — see via ``memory_ls``
    * L1 = table of contents / overview (~2000 tokens) — ``to_layer='l1'``
    * L2 = full text (complete content) — ``to_layer='l2'``

    Args:
        topic (`str`):
            The topic name to expand (from ``memory_ls`` listing).
        to_layer (`str`, optional):
            Target layer to expand to: "l1" for overview or "l2" for
            full content. Defaults to "l1".

    Returns:
        `ToolResponse`: The expanded memory content at the requested layer.
    """
    mgr = _get_memory_manager()
    if mgr is None:
        return _tool_error("Memory manager not available.")

    if not getattr(mgr, "_layered_enabled", False):
        return _tool_error("Layered memory is not enabled.")

    to_layer = to_layer.lower().strip()
    if to_layer not in ("l0", "l1", "l2"):
        return _tool_error(
            f"Invalid to_layer '{to_layer}'. Use 'l0', 'l1', or 'l2'.",
        )

    result = mgr.expand_memory(topic=topic, to_layer=to_layer)
    if not result.get("expanded"):
        error = result.get("error", "unknown error")
        return _tool_error(
            f"Failed to expand topic '{topic}' to layer '{to_layer}': {error}",
        )

    content = result.get("content", "")
    if not content:
        return _tool_success(
            f"Topic '{topic}' at layer '{to_layer}' is empty.",
        )

    # Format with header
    layer_desc = {
        "l0": "summary (~100 tokens)",
        "l1": "overview (~2000 tokens)",
        "l2": "full content",
    }.get(to_layer, to_layer)

    header = f"## Memory: {topic} [{to_layer.upper()} — {layer_desc}]\n"
    header += f"Source: {result.get('source_path', 'N/A')}\n\n---\n"
    return _tool_success(header + content)


__all__ = ["memory_ls", "memory_tree", "memory_expand"]
