# -*- coding: utf-8 -*-
"""ReMe-backed memory manager for agents.

The public class and registry key keep the historical ``ReMeLight`` naming so
existing agent configs continue to work, but the implementation delegates to
ReMe's application/job framework.
"""

import json
import logging
import uuid
from contextlib import suppress
from typing import Any, TYPE_CHECKING

from yanzhiticore.message import Msg, TextBlock
from yanzhiticore.message import ToolCallBlock, ToolCallState
from yanzhiticore.message import ToolResultBlock, ToolResultState
from yanzhiticore.tool import ToolChunk

from .base_memory_manager import BaseMemoryManager, memory_registry
from .prompts import build_memory_guidance_prompt
from .reme_config import get_reme_app_config
from ..model_factory import create_model_and_formatter
from ...app.inbox_store import append_event as append_inbox_event
from ...config import load_config
from ...constant import (
    AUTO_MEMORY_SEARCH_MESSAGE_TAG,
    AUTO_MEMORY_SEARCH_TEXT,
    YANZHITI_MESSAGE_TAG_KEY,
)
from ...config.config import load_agent_config, AgentProfileConfig

if TYPE_CHECKING:
    from reme import ReMe
    from reme.application import Response

logger = logging.getLogger(__name__)

MAX_QUERY_CHARS = 50
NO_MEMORY_RESULTS = "(no memory results)"
INBOX_RESULT_JOB_NAMES = {"auto_memory", "auto_dream", "auto_resource"}
INBOX_RESULT_HOOK_KEY = "yanzhiti_memory_result_hook"
INBOX_EMITTED_METADATA_KEY = "_yanzhiti_inbox_emitted"
MAX_INBOX_BODY_CHARS = 4000


def _tool_chunk(text: str, *, ok: bool = True) -> ToolChunk:
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS if ok else ToolResultState.ERROR,
        content=[TextBlock(type="text", text=text)],
    )


@memory_registry.register("remelight")
class ReMeLightMemoryManager(BaseMemoryManager):
    """Memory manager backed by ReMe.

    ReMe uses the YanZhiTi workspace root as its vault.  Daily memory,
    digest memory, search, auto-memory, and auto-dream are executed through
    ReMe jobs.
    """

    def __init__(
        self,
        working_dir: str,
        agent_id: str,
        user_id: str | None = None,
        shared_store: Any | None = None,
    ):
        super().__init__(
            working_dir=working_dir,
            agent_id=agent_id,
            user_id=user_id,
            shared_store=shared_store,
        )
        self._reme: "ReMe | None" = None
        # MindMemOS-inspired local capability modules (lazy, no external deps)
        self._schema_learner = None
        self._filesystem_memory = None
        logger.info(
            "ReMeLightMemoryManager init: agent_id=%s user_id=%s working_dir=%s",
            agent_id,
            self.user_id,
            working_dir,
        )

        try:
            from reme import ReMe as ReMeApp  # type: ignore

            agent_config: AgentProfileConfig = load_agent_config(self.agent_id)
            global_config = load_config()
            self._reme = ReMeApp(
                **get_reme_app_config(
                    working_dir=self.working_dir,
                    agent_config=agent_config,
                    user_timezone=getattr(
                        global_config,
                        "user_timezone",
                        None,
                    ),
                ),
            )
            self._install_reme_result_hook()
        except Exception as exc:
            logger.warning("ReMe import failed; memory disabled: %s", exc)

    async def start(self) -> None:
        """Start the embedded ReMe application."""
        if self._reme is None:
            return

        await self._update_yanzhiti_model()
        try:
            await self._reme.start()
            logger.info(
                "ReMe memory manager started for agent '%s'",
                self.agent_id,
            )
        except Exception:
            logger.exception("ReMe start failed")
            return

        agent_config = load_agent_config(self.agent_id)
        cfg = agent_config.running.reme_light_memory_config
        if cfg.rebuild_memory_index_on_start:
            await self._run_reme_job("reindex")
            logger.info(
                "Memory index rebuilt on start for agent '%s'",
                self.agent_id,
            )

        # OpenViking-inspired: initialize layered memory store (L0/L1/L2)
        self.init_layered_store()
        if self._layered_enabled:
            # Ingest existing memory/digest files into layered store
            from pathlib import Path
            memory_dir = Path(self.working_dir) / cfg.daily_dir
            digest_dir = Path(self.working_dir) / cfg.digest_dir
            if memory_dir.exists():
                count = self.ingest_memory_dir_to_layers(str(memory_dir))
                logger.info(
                    "LayeredMemory ingested %d files from %s",
                    count, memory_dir,
                )
            if digest_dir.exists():
                count = self.ingest_memory_dir_to_layers(str(digest_dir))
                logger.info(
                    "LayeredMemory ingested %d files from %s",
                    count, digest_dir,
                )

    async def close(self) -> bool:
        """Close ReMe and cleanup background summary worker state."""
        logger.info(
            "ReMeLightMemoryManager closing: agent_id=%s",
            self.agent_id,
        )

        worker = self._worker_task
        if worker is not None and not worker.done():
            worker.cancel()
            with suppress(BaseException):
                await worker

        if self._reme is not None:
            try:
                await self._reme.close()
            except Exception:
                logger.exception("ReMe close failed")
                return False

        self._reme = None
        return True

    def get_memory_prompt(self) -> str:
        """Return memory guidance for system prompt injection."""
        agent_config = load_agent_config(self.agent_id)
        cfg = agent_config.running.reme_light_memory_config
        return build_memory_guidance_prompt(
            agent_config.language,
            daily_dir=cfg.daily_dir,
        )

    def list_memory_tools(self):
        """Return memory tool functions to register with the agent toolkit."""
        tools = [self.memory_search, self.memory_correct]
        # OpenViking-inspired: register layered memory browsing tools
        if self._layered_enabled:
            from ..tools.memory_tools import memory_ls, memory_tree, memory_expand
            tools.extend([memory_ls, memory_tree, memory_expand])
        return tools

    async def memory_correct(
        self,
        memory_id: str,
        corrected_content: str | None = None,
        feedback: str | None = None,
    ) -> ToolChunk:
        """Correct or annotate an existing memory via feedback (MindMemOS style).

        Use this tool when the user points out that a remembered fact is wrong,
        outdated, or incomplete. Provide ``corrected_content`` to rewrite the
        memory, or ``feedback`` to attach a correction note.

        Args:
            memory_id (`str`):
                Path/identifier of the memory entry to correct.
            corrected_content (`str`, optional):
                New full content replacing the memory entry.
            feedback (`str`, optional):
                Free-text correction note appended to the memory entry.

        Returns:
            `ToolResponse`: confirmation of the correction result.
        """
        result = await self.correct_memory(
            memory_id=memory_id,
            corrected_content=corrected_content,
            feedback=feedback,
        )
        ok = result.get("status") in ("ok",)
        text = (
            f"[memory_correct] status={result.get('status')} "
            f"memory_id={memory_id}\n{result.get('answer', '')}"
        )
        return _tool_chunk(text, ok=ok)

    def get_auto_memory_interval(self) -> int:
        """Return ReMe light auto-memory cadence from agent config."""
        agent_config = load_agent_config(self.agent_id)
        interval = (
            agent_config.running.reme_light_memory_config.auto_memory_interval
        )
        if interval is None:
            return 0
        return int(interval)

    async def _update_yanzhiti_model(self) -> None:
        """Reuse YanZhiTi's active model in ReMe's default LLM component."""
        if self._reme is None:
            return

        model, _formatter = create_model_and_formatter(self.agent_id)
        await self._reme.update_component(
            "as_llm",
            "default",
            model=model,
        )

    async def _run_reme_job(
        self,
        name: str,
        *,
        needs_llm: bool = False,
        **kwargs: Any,
    ) -> "Response | None":
        if self._reme is None or not getattr(self._reme, "is_started", False):
            logger.debug("ReMe job skipped; app not started: %s", name)
            return None
        try:
            if needs_llm:
                await self._update_yanzhiti_model()
            response = await self._reme.run_job(name, **kwargs)
            await self._append_reme_job_result_to_inbox(
                name,
                response=response,
                kwargs=kwargs,
            )
            return response
        except Exception:
            logger.exception("ReMe job failed: %s", name)
            return None

    def _install_reme_result_hook(self) -> None:
        """Expose YanZhiTi inbox delivery to ReMe background steps."""
        if self._reme is None:
            return
        context = getattr(self._reme, "context", None)
        metadata = getattr(context, "metadata", None)
        if not isinstance(metadata, dict):
            logger.debug("ReMe result hook skipped; metadata unavailable")
            return
        metadata[INBOX_RESULT_HOOK_KEY] = self._handle_reme_result_hook

    async def _handle_reme_result_hook(
        self,
        *,
        job_name: str,
        response: "Response",
        kwargs: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Handle result notifications emitted from ReMe background steps."""
        del metadata
        await self._append_reme_job_result_to_inbox(
            job_name,
            response=response,
            kwargs=kwargs or {},
        )

    async def _append_reme_job_result_to_inbox(
        self,
        name: str,
        *,
        response: "Response",
        kwargs: dict[str, Any],
    ) -> bool:
        if name not in INBOX_RESULT_JOB_NAMES:
            return False
        response_metadata = getattr(response, "metadata", None)
        if isinstance(response_metadata, dict) and response_metadata.get(
            INBOX_EMITTED_METADATA_KEY,
        ):
            return False
        if (
            name in {"auto_memory", "auto_resource"}
            and isinstance(response_metadata, dict)
            and response_metadata.get("modified") is False
        ):
            logger.info(
                "ReMe job result inbox push skipped; no memory change: "
                "agent_id=%s job_name=%s modified=False",
                self.agent_id,
                name,
            )
            return False

        answer = str(getattr(response, "answer", "") or "").strip()
        if len(answer) > MAX_INBOX_BODY_CHARS:
            answer = f"{answer[:MAX_INBOX_BODY_CHARS].rstrip()}\n..."
        success = bool(getattr(response, "success", False))
        title = self._inbox_result_title(name)
        body = answer or self._empty_inbox_result_body(name)
        payload: dict[str, Any] = {
            "job_name": name,
            "session_id": str(kwargs.get("session_id") or ""),
            "date": str(kwargs.get("date") or ""),
            "hint": str(
                kwargs.get("memory_hint") or kwargs.get("hint") or "",
            ),
        }
        if name == "auto_resource":
            changes = kwargs.get("changes") or []
            if isinstance(changes, list):
                payload["change_count"] = len(changes)
            if isinstance(response_metadata, dict):
                payload["processed"] = response_metadata.get("processed")

        try:
            event = await append_inbox_event(
                agent_id=self.agent_id,
                source_type="memory",
                source_id=name,
                event_type=f"{name}_result",
                status="success" if success else "error",
                severity="info" if success else "error",
                title=title,
                body=body,
                payload=payload,
            )
            if isinstance(response_metadata, dict):
                response_metadata[INBOX_EMITTED_METADATA_KEY] = True
            logger.info(
                "ReMe job result pushed to inbox: "
                "agent_id=%s job_name=%s event_id=%s status=%s modified=%s",
                self.agent_id,
                name,
                event.get("id"),
                event.get("status"),
                response_metadata.get("modified")
                if isinstance(response_metadata, dict)
                else None,
            )
            return True
        except Exception:  # pylint: disable=broad-except
            logger.exception(
                "failed to push ReMe job result to inbox: "
                "agent_id=%s job_name=%s success=%s",
                self.agent_id,
                name,
                success,
            )
            return False

    @staticmethod
    def _inbox_result_title(name: str) -> str:
        return {
            "auto_memory": "Auto-memory result",
            "auto_dream": "Auto-dream result",
            "auto_resource": "Auto-resource result",
        }.get(name, "Memory job result")

    @staticmethod
    def _empty_inbox_result_body(name: str) -> str:
        return {
            "auto_memory": "Auto-memory completed with no returned content.",
            "auto_dream": "Auto-dream completed with no returned content.",
            "auto_resource": (
                "Auto-resource completed with no returned content."
            ),
        }.get(name, "Memory job completed with no returned content.")

    async def memory_search(
        self,
        query: str,
        max_results: int = 5,
        min_score: float = 0,
    ) -> ToolChunk:
        """Search memory files semantically.

        Use this tool before answering questions about prior work,
        decisions, dates, people, preferences, or todos. Returns top
        relevant snippets with file paths and line numbers.

        Args:
            query (`str`):
                The semantic search query to find relevant memory snippets.
            max_results (`int`, optional):
                Maximum number of search results to return. Defaults to 5.
            min_score (`float`, optional):
                Minimum relevance score for results. Defaults to 0; keep this
                at 0 in normal use because ReMe search may mix BM25 and fused
                scores with different scales, and raising it can hide valid
                keyword matches.

        Returns:
            `ToolResponse`:
                Search results formatted with paths, line numbers, and
                content.
        """
        query = query.strip()
        if not query:
            return _tool_chunk("Error: query cannot be empty", ok=False)

        response = await self._run_reme_job(
            "search",
            query=query,
            limit=max(1, max_results),
            min_score=max(0.0, min_score),
        )
        if response is None:
            return _tool_chunk("ReMe is not started.", ok=False)

        answer = str(response.answer or "").strip()
        if not answer:
            answer = NO_MEMORY_RESULTS
        return _tool_chunk(answer, ok=response.success)

    async def search(
        self,
        query: str,
        top_k: int = 3,
        use_llm: bool = False,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """Structured search used by ``search_combined`` fusion.

        Thin wrapper over the ReMe ``search`` job that returns a list of
        ``{"memory": str, "score": float, "metadata": {...}}`` dicts so the
        base-class fusion logic can merge private/shared/schema results.
        """
        query = query.strip()
        if not query:
            return []
        response = await self._run_reme_job(
            "search",
            query=query,
            limit=max(1, top_k),
            min_score=0,
        )
        if response is None:
            return []
        answer = str(response.answer or "").strip()
        if not answer or answer == NO_MEMORY_RESULTS:
            return []
        # ReMe returns free-text snippets; surface as a single scored block.
        return [
            {
                "memory": answer,
                "score": 1.0 if response.success else 0.3,
                "metadata": {"backend": "reme", "agent_id": self.agent_id},
            }
        ]

    async def retrieve_adaptive(
        self,
        query: str,
        *,
        low_limit: int = 3,
        high_limit: int = 10,
        expand_if_empty: bool = True,
    ) -> ToolChunk:
        """DSEBO-style *coarse-to-fine* memory retrieval.

        Starts with a low-dimensional (small ``low_limit``) coarse probe to
        quickly sketch the relevance landscape; if the coarse pass looks
        unconverged (too few hits or an empty result), it automatically
        *expands the search subspace* to ``high_limit`` and re-queries,
        merging results into a nested (low results preserved) view. This
        keeps cheap queries cheap while still allowing deep retrieval only
        when needed — mirroring DSEBO's "low-dim explore -> convergence
        trigger -> dim expand -> continue" loop for memory search depth.
        """
        query = query.strip()
        if not query:
            return _tool_chunk("Error: query cannot be empty", ok=False)
        if self._reme is None:
            return _tool_chunk("ReMe is not started.", ok=False)

        # ---- Low-dimensional coarse probe --------------------------------
        coarse = await self._run_reme_job(
            "search",
            query=query,
            limit=max(1, low_limit),
            min_score=0,
        )
        coarse_text = (
            str(coarse.answer or "").strip() if coarse is not None else ""
        )
        if not coarse_text or coarse_text == NO_MEMORY_RESULTS:
            if not expand_if_empty:
                return _tool_chunk(NO_MEMORY_RESULTS, ok=True)
            # Empty at low dim -> expand subspace immediately (no flat-line).
            fine = await self._run_reme_job(
                "search",
                query=query,
                limit=max(1, high_limit),
                min_score=0,
            )
            fine_text = (
                str(fine.answer or "").strip() if fine is not None else ""
            )
            merged = fine_text or NO_MEMORY_RESULTS
            return _tool_chunk(
                f"[adaptive: expanded to fine subspace]\n{merged}",
                ok=bool(fine and fine.success),
            )

        # Coarse hit count is our cheap "convergence" signal.
        coarse_lines = [
            ln for ln in coarse_text.splitlines() if ln.strip()
        ]
        if len(coarse_lines) >= low_limit:
            # Looks converged at low dim; return coarse result as-is (cheap).
            return _tool_chunk(coarse_text, ok=bool(coarse and coarse.success))

        # Unconverged -> expand the subspace (nested, low dim preserved).
        fine = await self._run_reme_job(
            "search",
            query=query,
            limit=max(1, high_limit),
            min_score=0,
        )
        fine_text = (
            str(fine.answer or "").strip() if fine is not None else ""
        )
        if not fine_text or fine_text == NO_MEMORY_RESULTS:
            return _tool_chunk(coarse_text, ok=bool(coarse and coarse.success))
        # Merge: coarse lines first (nested low-dim base), then any fine-only.
        fine_lines = [ln for ln in fine_text.splitlines() if ln.strip()]
        extra = [ln for ln in fine_lines if ln not in coarse_lines]
        merged = "\n".join(coarse_lines + extra)
        return _tool_chunk(
            f"[adaptive: expanded {low_limit}->{high_limit}]\n{merged}",
            ok=bool(fine and fine.success),
        )

    # ------------------------------------------------------------------
    # MindMemOS capability implementations
    # ------------------------------------------------------------------
    async def correct_memory(
        self,
        memory_id: str,
        corrected_content: str | None = None,
        feedback: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Correct/annotate a memory via ReMe ``correct`` job.

        ``memory_id`` is the path of the memory file to correct. When
        ``corrected_content`` is provided the file is rewritten; otherwise the
        feedback comment is appended as an annotation.
        """
        if not self._reme:
            return {"status": "disabled", "memory_id": memory_id}
        try:
            response = await self._run_reme_job(
                "correct",
                memory_id=memory_id,
                corrected_memory=corrected_content or "",
                feedback=feedback or "",
            )
        except Exception as exc:
            logger.warning("memory correct failed: %s", exc)
            return {"status": "error", "memory_id": memory_id, "error": str(exc)}
        return {
            "status": "ok" if response and response.success else "failed",
            "memory_id": memory_id,
            "answer": str(response.answer) if response else "",
        }

    async def feedback(
        self,
        query: str,
        memory_id: str | None = None,
        rating: float | None = None,
        comment: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Record retrieval/memory feedback (persisted to feedback.md)."""
        fb_path = Path(self.working_dir) / "feedback.md"
        try:
            line = (
                f"- query={query!r} memory={memory_id!r} "
                f"rating={rating} comment={comment!r}\n"
            )
            with fb_path.open("a", encoding="utf-8") as f:
                f.write(line)
        except Exception as exc:
            logger.warning("feedback persist failed: %s", exc)
            return {"status": "error", "error": str(exc)}
        return {
            "status": "ok",
            "stored": str(fb_path),
            "memory_id": memory_id,
            "rating": rating,
        }

    def search_schema(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        from .schema_learning import SchemaLearner

        if self._schema_learner is None:
            self._schema_learner = SchemaLearner(self.working_dir)
        return self._schema_learner.search(query, top_k=top_k)

    def search_filesystem(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        from .filesystem_memory import FileSystemMemory

        if self._filesystem_memory is None:
            self._filesystem_memory = FileSystemMemory(self.working_dir)
        return self._filesystem_memory.search(query, top_k=top_k)

    async def dream(self, **kwargs: Any) -> None:
        """Dream consolidation + MindSchema learning.

        Runs the base ReMe dream job (if available) and then learns recurring
        patterns from the refreshed memory files via ``SchemaLearner``.
        """
        if self._reme:
            try:
                response = await self._run_reme_job("dream")
                logger.info(
                    "ReMe dream done: %s",
                    response.success if response else None,
                )
            except Exception as exc:
                logger.warning("ReMe dream failed: %s", exc)
        # MindSchema: learn patterns from updated memory markdown.
        from .schema_learning import SchemaLearner

        if self._schema_learner is None:
            self._schema_learner = SchemaLearner(self.working_dir)
        try:
            learned = self._schema_learner.learn(self.working_dir)
            if learned:
                logger.info("SchemaLearner learned %d new patterns", learned)
        except Exception as exc:
            logger.warning("SchemaLearner.learn failed: %s", exc)

        # OpenViking-inspired: re-ingest memory files into layered store
        # after Dream has consolidated them, so L0/L1 layers stay fresh.
        if self._layered_enabled and self._layered_store is not None:
            try:
                from pathlib import Path
                agent_config = load_agent_config(self.agent_id)
                cfg = agent_config.running.reme_light_memory_config
                total_ingested = 0
                for subdir in (cfg.daily_dir, cfg.digest_dir):
                    target_dir = Path(self.working_dir) / subdir
                    if target_dir.exists():
                        total_ingested += self.ingest_memory_dir_to_layers(
                            str(target_dir),
                        )
                if total_ingested:
                    logger.info(
                        "LayeredMemory re-ingested %d files after dream",
                        total_ingested,
                    )
            except Exception as exc:
                logger.warning(
                    "LayeredMemory dream re-ingest failed: %s", exc,
                )

    async def summarize(
        self,
        messages: list[Msg],
        **kwargs: Any,
    ) -> str:
        """Persist conversation messages through ReMe auto-memory."""
        if not messages:
            return ""

        response = await self._run_reme_job(
            "auto_memory",
            needs_llm=True,
            messages=[msg.model_dump(mode="json") for msg in messages],
            session_id=str(kwargs.get("session_id") or ""),
            memory_hint=str(kwargs.get("memory_hint") or ""),
        )
        if response is None:
            return ""
        return str(response.answer or "")

    async def auto_memory_search(
        self,
        messages: list[Msg] | Msg,
        agent_name: str = "",
        **kwargs: Any,
    ) -> dict | None:
        """Auto-search memory and expose it as a completed tool interaction."""
        del kwargs
        agent_config = load_agent_config(self.agent_id)
        memory_cfg = agent_config.running.reme_light_memory_config
        if not memory_cfg.auto_memory_search_config.enabled:
            return None

        msgs = [messages] if isinstance(messages, Msg) else list(messages)
        query = self._build_query(msgs)
        if not query:
            return None

        search_cfg = memory_cfg.auto_memory_search_config

        # DSEBO-style coarse-to-fine retrieval: start with a low-dimensional
        # coarse probe (max_results) and auto-expand the search subspace only
        # when the coarse pass looks unconverged.
        low_limit = max(1, search_cfg.max_results)
        high_limit = max(low_limit * 3, 10)
        chunk = await self.retrieve_adaptive(
            query,
            low_limit=low_limit,
            high_limit=high_limit,
        )
        if chunk is None or chunk.state != ToolResultState.SUCCESS:
            return None

        text = ""
        if chunk.content:
            text = str(chunk.content[0].text or "").strip()
        if not text:
            return None

        tool_call_id = uuid.uuid4().hex
        tool_input = {
            "query": query,
            "max_results": search_cfg.max_results,
            "strategy": "adaptive (DSEBO coarse-to-fine)",
            "low_limit": low_limit,
            "high_limit": high_limit,
        }
        assistant_msg = Msg(
            name=agent_name or self.agent_id,
            role="assistant",
            metadata={
                YANZHITI_MESSAGE_TAG_KEY: AUTO_MEMORY_SEARCH_MESSAGE_TAG,
            },
            content=[
                TextBlock(text=AUTO_MEMORY_SEARCH_TEXT),
                ToolCallBlock(
                    id=tool_call_id,
                    name="memory_search",
                    input=json.dumps(tool_input, ensure_ascii=False),
                    state=ToolCallState.FINISHED,
                ),
            ],
        )
        tool_result_msg = Msg(
            name=agent_name or self.agent_id,
            role="assistant",
            metadata={
                YANZHITI_MESSAGE_TAG_KEY: AUTO_MEMORY_SEARCH_MESSAGE_TAG,
            },
            content=[
                ToolResultBlock(
                    id=tool_call_id,
                    name="memory_search",
                    output=[TextBlock(text=text)],
                    state=ToolResultState.SUCCESS,
                ),
            ],
        )
        return {
            "query": query,
            "text": text,
            "msg": msgs + [assistant_msg, tool_result_msg],
        }

    async def auto_memory(
        self,
        all_messages: list[Msg],
        **kwargs: Any,
    ) -> None:
        """Auto-extract memory for a prepared reply batch."""
        if not all_messages:
            return
        session_id = str(kwargs.get("session_id") or "")
        if not session_id:
            logger.warning(
                "ReMe auto_memory skipped; session_id is empty: "
                "agent_id=%s messages=%s",
                self.agent_id,
                len(all_messages),
            )
            return

        self.add_summarize_task(
            messages=all_messages,
            session_id=session_id,
        )

    async def dream(self, **kwargs: Any) -> None:
        """Run one ReMe auto-dream pass."""
        response = await self._run_reme_job(
            "auto_dream",
            needs_llm=True,
            date=str(kwargs.get("date") or ""),
            hint=str(kwargs.get("hint") or ""),
        )
        if response is not None and not response.success:
            raise RuntimeError(str(response.answer))

    @staticmethod
    def _build_query(messages: list[Msg]) -> str:
        parts = []
        total = 0
        for msg in reversed(messages):
            if msg.role not in {"user", "assistant"}:
                continue
            text = (msg.get_text_content() or "").strip()
            if not text:
                continue
            remaining = MAX_QUERY_CHARS - total - (1 if parts else 0)
            if remaining <= 0:
                break
            parts.insert(0, text[-remaining:])
            total += min(len(text), remaining) + (1 if len(parts) > 1 else 0)
        return " ".join(parts).strip()
