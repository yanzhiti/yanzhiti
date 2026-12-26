"""User-level shared memory store (MindMemOS portable memory).

This implements MindMemOS' *portable / cross-agent memory* idea on top of the
existing ReMe backend: each ``user_id`` gets a dedicated ReMe vault (a
``ReMeLightMemoryManager`` instance rooted at ``<shared_memory_dir>/<user_id>``)
that is shared across all agents belonging to the same user, while each agent
keeps its own private vault.

No external dependency (Qdrant/Neo4j/Kafka) is introduced; we simply reuse the
already-vendored :class:`ReMeLightMemoryManager`.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Optional

from .reme_light_memory_manager import ReMeLightMemoryManager


class SharedMemoryStore:
    """A per-user shared memory pool backed by ``ReMeLightMemoryManager``.

    Instances are created lazily and cached per ``user_id`` so that repeated
    calls within the same process reuse the same underlying ReMe launcher
    (and therefore the same in-memory index).
    """

    def __init__(
        self,
        shared_memory_dir: str | Path,
        config: Optional[Any] = None,
        default_user_id: str = "default",
    ) -> None:
        self._root = Path(shared_memory_dir).expanduser().resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._config = config
        self._default_user_id = default_user_id
        self._lock = threading.RLock()
        self._managers: dict[str, ReMeLightMemoryManager] = {}

    # -- manager lifecycle -------------------------------------------------
    def get_manager(self, user_id: Optional[str] = None) -> ReMeLightMemoryManager:
        uid = (user_id or self._default_user_id).strip() or self._default_user_id
        with self._lock:
            mgr = self._managers.get(uid)
            if mgr is None:
                working_dir = self._root / uid
                working_dir.mkdir(parents=True, exist_ok=True)
                mgr = ReMeLightMemoryManager(
                    working_dir=str(working_dir),
                    agent_id=f"shared-{uid}",
                    user_id=uid,
                    auto_start=False,
                )
                self._managers[uid] = mgr
            return mgr

    # -- retrieval ---------------------------------------------------------
    def search(
        self,
        query: str,
        user_id: Optional[str] = None,
        top_k: int = 3,
        use_llm: bool = False,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """Search the shared pool; results are tagged ``shared=True``."""
        try:
            results = self.get_manager(user_id).search(
                query, top_k=top_k, use_llm=use_llm, **kwargs
            )
        except Exception as exc:  # never let shared-pool failure break a query
            import logging

            logging.getLogger(__name__).warning(
                "SharedMemoryStore.search failed for user=%s: %s",
                user_id,
                exc,
            )
            return []
        for r in results:
            r.setdefault("metadata", {})
            r["metadata"]["shared"] = True
        return results

    def add(
        self,
        memory: str,
        user_id: Optional[str] = None,
        memory_type: str = "working",
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Add a memory to the shared pool (used for explicit cross-agent sharing)."""
        return self.get_manager(user_id).add(
            memory, memory_type=memory_type, **kwargs
        )

    def correct_memory(
        self,
        memory_id: str,
        corrected_content: Optional[str] = None,
        feedback: Optional[str] = None,
        user_id: Optional[str] = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        return self.get_manager(user_id).correct_memory(
            memory_id,
            corrected_content=corrected_content,
            feedback=feedback,
            **kwargs,
        )

    def dream(self, user_id: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
        """Run dream consolidation on the shared pool (schema learning too)."""
        return self.get_manager(user_id).dream(**kwargs)
