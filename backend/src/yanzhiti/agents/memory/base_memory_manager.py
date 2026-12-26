# -*- coding: utf-8 -*-
"""Abstract base class for memory managers."""
import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import datetime
from typing import Any

from yanzhiticore.message import Msg
from yanzhiticore.middleware import MiddlewareBase
from yanzhiticore.tool import ToolChunk

from ..utils.registry import Registry

logger = logging.getLogger(__name__)


class BaseMemoryManager(ABC):
    """Abstract base class for memory manager backends.

    Lifecycle:
        1. Instantiate with ``working_dir`` and ``agent_id``.
        2. ``await start()`` – initialize storage backend.
        3. Use ``summarize()``, ``memory_search()``, etc. during session.
        4. ``await close()`` – flush and release resources.

    Attributes:
        working_dir: Root directory for persisting memory files.
        agent_id: Unique identifier of the owning agent.
    """

    def __init__(
        self,
        working_dir: str,
        agent_id: str,
        user_id: str | None = None,
        shared_store: Any | None = None,
    ):
        self.working_dir: str = working_dir
        self.agent_id: str = agent_id
        # MindMemOS-style portable memory: same user_id shares one pool across
        # agents. Falls back to agent_id when no user_id is supplied.
        self.user_id: str = (user_id or agent_id).strip() or agent_id
        self._shared_store = shared_store
        self._reranker: Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]] | None = None
        self._summary_task_info: dict[str, dict[str, Any]] = {}
        self._task_counter: int = 0
        self._task_queue: asyncio.Queue[
            tuple[str, list[Msg], dict]
        ] = asyncio.Queue()
        self._worker_task: asyncio.Task | None = None

        # OpenViking-inspired layered memory (L0/L1/L2)
        self._layered_store: Any = None  # LayeredMemoryStore, lazily init
        self._layered_enabled: bool = False

    @abstractmethod
    async def start(self) -> None:
        """Initialize the storage backend. Called once after instantiation."""

    @abstractmethod
    async def close(self) -> bool:
        """Flush pending state and release resources.

        Returns:
            ``True`` if shutdown completed cleanly.
        """

    @abstractmethod
    def get_memory_prompt(self) -> str:
        """Return the memory guidance prompt for inclusion
        in the system prompt.

        Returns:
            Formatted memory guidance string.
        """

    @abstractmethod
    def list_memory_tools(self) -> list[Callable[..., ToolChunk]]:
        """Return tool functions exposed to the agent for memory access.

        Each returned callable may have any signature but must return a
        ``ToolChunk``.  Implementations register whatever memory-related
        tools make sense for the backend (e.g. semantic search, listing).

        Returns:
            Ordered list of tool functions to register with the agent toolkit.
        """

    def build_middlewares(self) -> list[MiddlewareBase]:
        """Return AgentScope middlewares contributed by this manager.

        Tool registration remains a toolkit construction concern.  This hook
        is only for prompt/model-call/reply lifecycle behavior.
        """
        from ..middlewares import MemoryMiddleware

        return [MemoryMiddleware(memory_manager=self)]

    def get_auto_memory_interval(self) -> int:
        """Return the lifecycle auto-memory interval for this backend.

        ``0`` disables middleware-driven periodic auto-memory. Backends that
        support automatic persistence should override this with their own
        configuration or fixed cadence.
        """
        return 0

    # pylint: disable=unused-argument
    async def summarize(self, messages: list[Msg], **kwargs) -> str:
        """Summarize conversation messages and persist to memory.

        NOTE: This method is optional. Subclasses may override this method
        to implement actual summarization. Base implementation returns empty
        string, indicating no summarization support.

        Args:
            messages: Ordered conversation messages to summarize.
            **kwargs: Implementation-specific options.

        Returns:
            Summary string, or empty string if not implemented.
        """
        return ""

    # pylint: disable=unused-argument
    async def dream(self, **kwargs) -> None:
        """Optimize memory files via a background agent pass.

        NOTE: This method is optional. Subclasses may override this method
        to implement actual memory optimization. Base implementation does
        nothing, indicating no dream support.

        Runs a lightweight ReAct agent with file-editing tools to
        consolidate redundant or outdated memory entries.
        """
        return None

    # ------------------------------------------------------------------
    # MindMemOS-inspired capability hooks (optional, overridable)
    # ------------------------------------------------------------------
    async def correct_memory(
        self,
        memory_id: str,
        corrected_content: str | None = None,
        feedback: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Correct or annotate an existing memory (feedback loop).

        Default no-op; ReMe-backed managers override this to edit the
        underlying memory file and record user feedback.
        """
        return {
            "status": "unsupported",
            "memory_id": memory_id,
            "message": "This memory backend does not support correction.",
        }

    async def feedback(
        self,
        query: str,
        memory_id: str | None = None,
        rating: float | None = None,
        comment: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Record explicit/implicit feedback about a retrieval or memory.

        Used by the dream phase to up/down-weight memories. Default no-op.
        """
        return {"status": "unsupported", "message": "feedback not supported"}

    def set_reranker(
        self,
        reranker: Callable[[str, list[dict[str, Any]]], list[dict[str, Any]]] | None,
    ) -> None:
        """Install an optional post-fusion reranker (QwenPaw ReMe parity).

        The reranker is a callable ``(query, fused_results) -> results`` that
        re-orders the de-duplicated, score-sorted candidates from
        :meth:`search_combined`.  Use it to plug in a cross-encoder / LLM
        judge without touching retrieval internals.  ``None`` disables.
        """
        self._reranker = reranker

    def _apply_reranker(
        self,
        query: str,
        merged: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        reranker = getattr(self, "_reranker", None)
        if reranker is None:
            return merged
        try:
            return reranker(query, merged)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("reranker failed, falling back to fused order: %s", exc)
            return merged

    def search_schema(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        """Search learned MindSchema patterns (override for real support)."""
        return []

    def search_filesystem(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """Search the workspace file system (override for real support)."""
        return []

    # ------------------------------------------------------------------
    # OpenViking-inspired layered memory (L0/L1/L2)
    # ------------------------------------------------------------------

    def init_layered_store(self) -> None:
        """Initialize the LayeredMemoryStore for this manager.

        Subclasses should call this in their ``start()`` method if
        layered loading is desired.  The store is rooted at
        ``<working_dir>/layered_memory``.
        """
        if self._layered_store is not None:
            return
        try:
            from pathlib import Path
            from .layered_store import LayeredMemoryStore
            layered_dir = str(Path(self.working_dir) / "layered_memory")
            self._layered_store = LayeredMemoryStore(layered_dir)
            self._layered_enabled = True
            logger.info(
                "LayeredMemoryStore initialized at %s for agent %s",
                layered_dir, self.agent_id,
            )
        except Exception as exc:
            logger.warning("LayeredMemoryStore init failed: %s", exc)
            self._layered_enabled = False

    def ingest_memory_to_layers(
        self,
        source_path: str,
        topic: str | None = None,
        content: str | None = None,
        **metadata: Any,
    ) -> dict[str, Any] | None:
        """Ingest a memory file into the layered store (L0/L1/L2).

        Can be called during Dream or auto-memory to populate layers.
        Returns the entry dict, or ``None`` if layered store is disabled.
        """
        if not self._layered_enabled or self._layered_store is None:
            return None
        try:
            entry = self._layered_store.ingest(
                source_path=source_path,
                topic=topic,
                content=content,
                **metadata,
            )
            return entry.to_index_dict()
        except Exception as exc:
            logger.warning("Layered ingest failed for %s: %s", source_path, exc)
            return None

    def ingest_memory_dir_to_layers(
        self,
        source_dir: str,
        pattern: str = "**/*.md",
    ) -> int:
        """Batch-ingest a directory of memory files into layers.

        Returns number of entries processed.
        """
        if not self._layered_enabled or self._layered_store is None:
            return 0
        return self._layered_store.ingest_directory(source_dir, pattern)

    def get_layered_l0(self, topic: str) -> str | None:
        """Return the L0 one-sentence summary for *topic*."""
        if not self._layered_enabled or self._layered_store is None:
            return None
        return self._layered_store.get_l0(topic)

    def get_layered_l1(self, topic: str) -> str | None:
        """Return the L1 overview for *topic*."""
        if not self._layered_enabled or self._layered_store is None:
            return None
        return self._layered_store.get_l1(topic)

    def get_layered_l2(self, topic: str) -> str | None:
        """Return the full content (L2) for *topic*."""
        if not self._layered_enabled or self._layered_store is None:
            return None
        return self._layered_store.get_l2(topic)

    def expand_memory(
        self,
        topic: str,
        to_layer: str = "l1",
    ) -> dict[str, Any]:
        """Expand a memory topic from its current layer to a deeper one.

        This is the core of OpenViking-style **on-demand loading**:
        the agent first sees L0 summaries, then calls this to get L1
        or L2 for specific topics.

        Args:
            topic: Topic key to expand.
            to_layer: Target layer — "l1" or "l2".

        Returns:
            Dict with ``topic``, ``layer``, ``content``, ``expanded``.
        """
        if not self._layered_enabled or self._layered_store is None:
            return {
                "topic": topic,
                "layer": to_layer,
                "content": "",
                "expanded": False,
                "error": "layered memory not enabled",
            }
        return self._layered_store.expand(topic, to_layer=to_layer)

    def list_layered_topics(self) -> list[dict[str, Any]]:
        """List all layered memory topics with their L0 summaries."""
        if not self._layered_enabled or self._layered_store is None:
            return []
        return self._layered_store.list_topics()

    def search_layered(
        self,
        query: str,
        top_k: int = 5,
        search_layer: str = "l0",
    ) -> list[dict[str, Any]]:
        """Search the layered memory store (over L0 or L1, never L2).

        Results include ``topic``, ``score``, ``l0``, and ``source_path``.
        The agent can then call :meth:`expand_memory` to drill deeper.
        """
        if not self._layered_enabled or self._layered_store is None:
            return []
        return self._layered_store.search(
            query, top_k=top_k, search_layer=search_layer,
        )

    def layered_tree(self) -> dict[str, Any]:
        """Return the memory directory tree (OpenViking-style)."""
        if not self._layered_enabled or self._layered_store is None:
            return {}
        return self._layered_store.tree()

    async def search_combined(
        self,
        query: str,
        top_k: int = 3,
        use_llm: bool = False,
        include_shared: bool = True,
        include_schema: bool = True,
        include_filesystem: bool = False,
        include_layered: bool = True,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """Combined retrieval across private + shared + schema + filesystem + layered.

        MindMemOS-style fusion: the agent's private episodic memory is merged
        with the user-level shared pool, the learned schema index, and
        (optionally) the workspace file system and OpenViking-style layered
        memory (L0 summaries). Shared/schema hits are tagged so the frontend
        can show provenance.

        Each result includes a ``retrieval_path`` field for traceability —
        the agent and frontend can see *which source* produced each hit and
        *what path* the retrieval took.
        """
        results: list[dict[str, Any]] = []

        # 1) private episodic memory
        try:
            private_hits = await self.search(query, top_k=top_k, use_llm=use_llm, **kwargs)
            for r in private_hits:
                r.setdefault("retrieval_path", "private")
            results.extend(private_hits)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("private memory search failed: %s", exc)

        # 2) user-level shared pool (portable memory)
        if include_shared and self._shared_store is not None:
            try:
                shared_hits = self._shared_store.search(
                    query,
                    user_id=self.user_id,
                    top_k=top_k,
                    use_llm=use_llm,
                    **kwargs,
                )
                for r in shared_hits:
                    r.setdefault("retrieval_path", "shared")
                results.extend(shared_hits)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("shared memory search failed: %s", exc)

        # 3) learned schema patterns (preferred, boosted score)
        if include_schema:
            for r in self.search_schema(query, top_k=top_k):
                r["score"] = r.get("score", 0.0) + 0.15  # boost structured
                r.setdefault("retrieval_path", "schema")
                results.append(r)

        # 4) workspace file system
        if include_filesystem:
            fs_hits = self.search_filesystem(query, top_k=top_k)
            for r in fs_hits:
                r.setdefault("retrieval_path", "filesystem")
            results.extend(fs_hits)

        # 5) OpenViking-style layered memory (L0 summaries)
        if include_layered:
            layered_hits = self.search_layered(query, top_k=top_k)
            for r in layered_hits:
                r.setdefault("retrieval_path", "layered_l0")
                r.setdefault("layer", "l0")
                results.append(r)

        # de-dup by content/path, keep highest score
        seen: dict[str, dict[str, Any]] = {}
        for r in results:
            key = r.get("memory") or r.get("path") or r.get("pattern") or r.get("topic") or str(r)
            prev = seen.get(key)
            if prev is None or r.get("score", 0.0) > prev.get("score", 0.0):
                seen[key] = r
        merged = list(seen.values())
        merged.sort(key=lambda x: x.get("score", 0.0), reverse=True)
        # Optional post-fusion rerank (QwenPaw ReMe reranker parity).
        if kwargs.get("rerank") is not False:
            merged = self._apply_reranker(query, merged)
        return merged[: max(top_k * 3, 10)]

    async def auto_memory_search(
        self,
        messages: list[Msg] | Msg,
        agent_name: str = "",
        **kwargs,
    ) -> dict | None:
        """Auto-search memory before replying (pre_reply phase).

        Implementations should check internal config to decide whether
        auto search is enabled, and if so, retrieve relevant memory context.

        Args:
            messages: The incoming user message(s).
            agent_name: Name of the owning agent.

        Returns:
            None if auto-search is disabled or no relevant memory found.
            dict with updated kwargs if memory context should be merged.
        """
        return None

    async def auto_memory(
        self,
        all_messages: list[Msg],
        **kwargs,
    ) -> None:
        """Periodically auto-extract memory from conversation.

        Called during post_reply. Implementations should check internal
        config (e.g. auto_memory_interval) and trigger memory extraction
        at the configured cadence.

        Args:
            all_messages: All conversation messages.
        """
        return None

    async def _summarize_worker(self) -> None:
        """Background worker that processes summarize tasks serially."""
        while True:
            task_id, messages, kwargs = await self._task_queue.get()
            info = self._summary_task_info.get(task_id)
            if info is None:
                continue

            info["status"] = "running"
            logger.info(f"Summary task {task_id} started")
            try:
                result = await self.summarize(messages=messages, **kwargs)
                info["status"] = "completed"
                info["result"] = result
                logger.info(f"Summary task {task_id} completed")
            except asyncio.CancelledError:
                info["status"] = "cancelled"
                logger.info(f"Summary task {task_id} cancelled")
                raise
            except BaseException as e:
                info["status"] = "failed"
                info["error"] = str(e)
                logger.error(f"Summary task {task_id} failed: {e}")

    def add_summarize_task(self, messages: list[Msg], **kwargs):
        """Schedule a background summarization task without blocking.

        Tasks are executed serially in FIFO order. If no task is running,
        execution starts immediately; otherwise the task queues.

        Args:
            messages: Messages to pass to ``summarize()``.
            **kwargs: Forwarded to ``summarize()``.
        """
        # Ensure worker is running
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._summarize_worker())

        self._task_counter += 1
        task_id = f"task_{self._task_counter}"

        self._summary_task_info[task_id] = {
            "task_id": task_id,
            "task": self._worker_task,  # Reference to the worker task
            "start_time": datetime.now(),
            "status": "pending",
            "result": None,
            "error": None,
        }

        # Enqueue for serial execution
        self._task_queue.put_nowait((task_id, messages, kwargs))

    def _update_task_statuses(self) -> None:
        """Update status for pending/running tasks if worker was cancelled."""
        if self._worker_task is None:
            return
        if not self._worker_task.done():
            return

        # Worker finished - update any running tasks
        for task_id, info in self._summary_task_info.items():
            if info["status"] == "running":
                if self._worker_task.cancelled():
                    info["status"] = "cancelled"
                    logger.info(
                        f"Summary task {task_id} cancelled (worker stopped)",
                    )
                else:
                    exc = self._worker_task.exception()
                    if exc is not None:
                        info["status"] = "failed"
                        info["error"] = str(exc)
                        logger.error(f"Summary task {task_id} failed: {exc}")

    def list_summarize_status(self) -> list[dict]:
        """Return status of all summary tasks as list of dicts.

        Each dict contains:
            - task_id: Unique identifier
            - start_time: When the task was enqueued
            - status: "pending", "running", "completed",
                "failed", or "cancelled"
            - result: Summary result (if completed)
            - error: Error message (if failed)

        Returns:
            List of task status dicts.
        """
        self._update_task_statuses()

        result = []
        for _task_id, info in self._summary_task_info.items():
            result.append(
                {
                    "task_id": info["task_id"],
                    "start_time": info["start_time"].isoformat(),
                    "status": info["status"],
                    "result": info["result"],
                    "error": info["error"],
                },
            )
        return result


# ---------------------------------------------------------------------------
# Registry and factory
# ---------------------------------------------------------------------------

memory_registry: Registry[BaseMemoryManager] = Registry()


def get_memory_manager_backend(backend: str) -> type[BaseMemoryManager]:
    """Return the memory manager class for the given backend name.

    If the backend is not registered, falls back to the first registered
    backend.

    Args:
        backend: Backend name to resolve.

    Returns:
        The memory manager class.

    Raises:
        ValueError: When no memory manager backends are registered.
    """
    cls = memory_registry.get(backend)
    if cls is None:
        registered = memory_registry.list_registered()
        if not registered:
            raise ValueError(
                f"No memory manager backends registered. "
                f"Requested: '{backend}'",
            )
        fallback = registered[0]
        logger.warning(
            f"Unsupported memory manager backend: '{backend}'. "
            f"Falling back to '{fallback}'. "
            f"Registered: {registered}",
        )
        cls = memory_registry.get(fallback)
        if cls is None:
            raise ValueError(
                f"Fallback backend '{fallback}' not found in registry. "
                f"This should not happen.",
            )
    return cls
