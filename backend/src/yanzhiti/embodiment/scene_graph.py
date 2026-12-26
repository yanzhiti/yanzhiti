# -*- coding: utf-8 -*-
"""Scene graph (空间语义图) for embodied AI.

Persists a structured representation of the latest camera frame:
    {
        "ts": 1733626725.421,
        "summary": "A red cup on the desk",
        "objects": [
            {"name": "cup", "position": "top-left", "state": "present",
             "first_seen": 1733626700.1, "last_seen": 1733626725.4}
        ]
    }

The graph is stored under WORKING_DIR/embodiment/graph.json and merged by
object ``name`` — newer sightings update ``last_seen``/``position``/``state``
and new objects get ``first_seen``.  A tiny in‑memory cache mirrors the file
so that repeated calls do not re‑read the disk.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from yanzhiti.constant import WORKING_DIR

from json_repair import loads as _repair_loads

logger = logging.getLogger(__name__)

GRAPH_PATH = WORKING_DIR / "embodiment" / "graph.json"


def _read_graph() -> Dict[str, Any]:
    if GRAPH_PATH.is_file():
        try:
            return json.loads(GRAPH_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValueError) as exc:
            logger.debug("graph corrupt, starting fresh: %s", exc)
    return {"ts": 0.0, "summary": "", "objects": []}


def _write_graph(graph: Dict[str, Any]) -> None:
    GRAPH_PATH.parent.mkdir(parents=True, exist_ok=True)
    GRAPH_PATH.write_text(
        json.dumps(graph, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


_Obj = Dict[str, Any]


def _merge_object(existing: _Obj, new: _Obj) -> _Obj:
    """Merge a newly sighted object into an existing one (by name).

    Both ``existing`` and ``new`` are expected to already have ``last_seen``
    set (by the caller ``update()``).
    """
    # Update position / state if the new record has them
    for key in ("position", "state"):
        if new.get(key):
            existing[key] = new[key]
    # Keep the earliest first_seen, and the latest last_seen
    prev_seen = existing.get("last_seen", 0.0)
    existing["first_seen"] = min(
        existing.get("first_seen", new["last_seen"]),
        new.get("first_seen", new["last_seen"]),
    )
    existing["last_seen"] = max(prev_seen, new["last_seen"])
    return existing


class SceneGraphStore:
    """Persistent scene-graph store with in‑memory cache."""

    def __init__(self) -> None:
        self._graph: Dict[str, Any] = _read_graph()
        self._dirty = False

    # ── public API ──────────────────────────────────────────────────────

    def update(
        self,
        summary: str,
        objects: List[Dict[str, Any]],
        ts: float,
    ) -> None:
        """Replace/update the whole graph with fresh VLM output.

        * ``summary``  — one‑sentence description.
        * ``objects``  — list of dicts with at least ``name``; each may contain
                         ``position``, ``state``.
        * ``ts``       — capture timestamp (float).
        """
        obj_map: Dict[str, Dict[str, Any]] = {}
        for obj in self._graph.get("objects", []):
            obj_map[obj["name"]] = obj

        new_objects: List[Dict[str, Any]] = []
        for obj in objects:
            name = obj.get("name", "").strip()
            if not name:
                continue
            # Ensure ts fields exist
            obj.setdefault("first_seen", ts)
            obj.setdefault("last_seen", ts)
            if name in obj_map:
                _merge_object(obj_map[name], obj)
                new_objects.append(obj_map[name])
            else:
                obj["first_seen"] = ts
                obj["last_seen"] = ts
                new_objects.append(obj)
            obj_map[name] = new_objects[-1]

        self._graph = {
            "ts": ts,
            "summary": summary or self._graph.get("summary", ""),
            "objects": list(obj_map.values()),
        }
        self._dirty = True

    def save(self) -> None:
        if self._dirty:
            _write_graph(self._graph)
            self._dirty = False

    def get_graph(self) -> Dict[str, Any]:
        """Return the current graph dict (always reads from cache)."""
        return self._graph

    def query(self, substr: str = "") -> Dict[str, Any]:
        """Return a filtered view.

        * ``substr`` — if non‑empty, only objects whose ``name``
          contains this substring (case‑insensitive) are returned.
        * The returned dict has the same shape as ``get_graph()``
          but with ``objects`` limited to the match.
        """
        graph = self.get_graph()
        if not substr:
            return graph
        needle = substr.lower()
        filt = [
            o
            for o in graph.get("objects", [])
            if needle in str(o.get("name", "")).lower()
        ]
        return {
            "ts": graph["ts"],
            "summary": graph["summary"],
            "objects": filt,
        }


# singleton for the whole process
_graph_store = SceneGraphStore()


# ── module‑level helpers ────────────────────────────────────────────────


def update_from_summary(
    summary: str,
    objects: List[Dict[str, Any]],
    ts: float,
) -> None:
    """Convenience wrapper that merges new VLM output into the singleton."""
    _graph_store.update(summary, objects, ts)
    _graph_store.save()


def get_graph() -> Dict[str, Any]:
    """Return the current scene graph."""
    return _graph_store.get_graph()


def query_graph(substr: str = "") -> Dict[str, Any]:
    """Return a filtered scene‑graph view.

    Parameters
    ----------
    substr: str
        If non‑empty, only objects whose ``name`` contains this substring
        (case‑insensitive) are returned.
    """
    return _graph_store.query(substr)
