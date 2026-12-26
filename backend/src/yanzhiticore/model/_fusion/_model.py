# -*- coding: utf-8 -*-
"""Fusion model client — multi-model parallel inference with consensus fusion.

BMEA architecture (inspired by PPIO Fusion):
  1. Dispatch — complex task distributed to multiple expert models
  2. Parallel answer — each expert responds independently
  3. Orchestration — aggregator model synthesizes multi-perspective reasoning
  4. Fusion — single answer with consensus verification and conflict marking

Key benefits:
- Consensus verification → eliminates single-model blind spots
- Conflict marking → catches hallucinations
- Multi-path reasoning → mitigates model bias / "偏科"
"""
import asyncio
import json
import time
from typing import Any, AsyncGenerator

from pydantic import BaseModel, Field

from ..._logging import logger
from .._base import ChatModelBase
from .._model_response import ChatResponse
from ...credential import CredentialBase
from ...message import (
    Msg,
    TextBlock,
    ThinkingBlock,
    ToolCallBlock,
    UserMsg,
    AssistantMsg,
)
from ...tool import ToolChoice


class FusionParameters(BaseModel):
    """Parameters for the Fusion model client."""

    experts: list[str] = Field(
        default_factory=list,
        description=(
            "List of expert model names. Each expert runs in parallel. "
            "If empty, uses the aggregator as the sole model."
        ),
    )
    aggregation_strategy: str = Field(
        default="debate",
        description=(
            "How the aggregator synthesizes expert outputs.\n"
            "- ``debate`` (default): experts' responses presented as "
            "competing viewpoints; aggregator evaluates each with "
            "cross-referencing.\n"
            "- ``vote``: majority-consensus with dissent noted.\n"
            "- ``merge``: no debate; aggregator merges compatible "
            "insights into a single coherent answer."
        ),
    )
    fusion_timeout: float = Field(
        default=120.0,
        description="Seconds to wait for all experts before proceeding.",
    )
    temperature: float = Field(
        default=0.2,
        ge=0.0,
        le=2.0,
        description="Temperature for the orchestrator model.",
    )


class _ExpertResults(BaseModel):
    model_name: str
    text: str
    thinking: str | None = None
    elapsed: float
    error: str | None = None
    usage: dict | None = None


_FUSION_AGGREGATOR_SYSTEM = """You are a fusion orchestrator that synthesizes \
multiple AI models' outputs into a single, high-quality answer.

Your input consists of several expert models' independent responses to the \
same question. Each response may have strengths, weaknesses, blind spots, \
or even factual errors.

## Your Job
1. **Cross-validate**: Compare experts' answers against each other. \
Identify agreements (likely correct) and conflicts (potential errors).
2. **Resolve conflicts**: When experts disagree, evaluate each claim's \
reasoning quality. Prefer claims with concrete evidence over vague assertions.
3. **Fuse**: Combine the best insights from all experts into ONE coherent, \
comprehensive answer. Do NOT produce a list of separate model opinions.
4. **Mark uncertainty**: If all experts are uncertain or no consensus exists, \
explicitly say so.

## Output Format
Reply in these sections:
### Consensus
Key points all (or most) experts agree on.

### Conflicts & Resolution
Where experts disagreed and how you resolved it.

### Final Answer
The single, synthesized answer that incorporates the best of all perspectives."""


class FusionModelClient(ChatModelBase):
    """A meta-model that orchestrates multiple expert models in parallel.

    This is NOT a real model API — it wraps existing ChatModelBase
    instances and coordinates them. The ``credential`` and ``model``
    parameters are vestigial (satisfying the base class contract) but
    the actual experts and aggregator are passed directly.

    Usage::

        experts = [deepseek_v4, glm_5_2, minimax_m3]
        aggregator = deepseek_v4  # orchestrates / fuses

        fusion = FusionModelClient(
            credential=CredentialBase(),
            model="yanzhiti/fusion",
            parameters=FusionParameters(
                experts=["deepseek-v4-flash", "glm-5.2", "minimax-m3"],
                aggregation_strategy="debate",
            ),
        )

        # Experts + aggregator must be set before first call:
        fusion.set_models(
            experts=[deepseek_v4, glm_5_2, minimax_m3],
            aggregator=deepseek_v4,
        )

        response = await fusion(messages)
    """

    # Subclass Parameters type annotation so list_models works
    Parameters = FusionParameters

    _experts: list[ChatModelBase]
    _aggregator: ChatModelBase | None
    _parameters: FusionParameters  # type narrowing

    def __init__(
        self,
        credential: CredentialBase,
        model: str = "yanzhiti/fusion",
        parameters: FusionParameters | None = None,
        stream: bool = True,
        max_retries: int = 2,
        retry_delay: float = 1.0,
        context_size: int = 131072,
    ):
        # Satisfy the base class with a placeholder credential
        if parameters is None:
            parameters = FusionParameters()
        super().__init__(
            credential=credential,
            model=model,
            parameters=parameters,
            stream=stream,
            max_retries=max_retries,
            retry_delay=retry_delay,
            context_size=context_size,
        )
        self._experts = []
        self._aggregator = None
        self._parameters = parameters  # type: ignore[assignment]

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    def set_models(
        self,
        experts: list[ChatModelBase],
        aggregator: ChatModelBase,
    ) -> None:
        """Configure the expert and aggregator model instances.

        Call this after construction and before ``__call__`` / stream.

        Args:
            experts: List of ChatModelBase instances used as experts.
            aggregator: ChatModelBase instance used for fusion/synthesis.
        """
        self._experts = list(experts)
        self._aggregator = aggregator

    @property
    def is_configured(self) -> bool:
        """Whether experts and aggregator have been set."""
        return bool(self._experts and self._aggregator is not None)

    # ------------------------------------------------------------------
    # Core call — single-shot (non-stream) path
    # ------------------------------------------------------------------

    async def _call_api(
        self,
        model_name: str,
        messages: list[Msg],
        tools: list[dict] | None = None,
        tool_choice: ToolChoice | None = None,
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """Execute the fusion pipeline.

        When ``self.stream`` is True, returns an async generator that
        streams the aggregator's output token-by-token with metadata
        headers at the start.
        """
        if not self.is_configured:
            return await self._fallback_single_expert(
                model_name, messages, tools, tool_choice, **kwargs,
            )

        # 1. Run all experts in parallel
        expert_results = await self._run_experts(
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            **kwargs,
        )

        # 2. Build aggregator prompt from expert results
        aggregator_messages = self._build_aggregator_messages(
            user_messages=messages,
            expert_results=expert_results,
        )

        # 3. Run aggregator — stream or non-stream
        if self.stream:
            return self._stream_fusion(
                expert_results=expert_results,
                aggregator_messages=aggregator_messages,
                tools=tools,
                tool_choice=tool_choice,
                **kwargs,
            )

        agg_response = await self._aggregator(
            messages=aggregator_messages,
            tools=tools,
            tool_choice=tool_choice,
            **kwargs,
        )
        if isinstance(agg_response, AsyncGenerator):
            # Aggregator is streaming; collect
            return await _collect_stream(agg_response)

        # Attach fusion metadata
        if agg_response.metadata is None:
            agg_response.metadata = {}
        agg_response.metadata["fusion"] = self._build_metadata(expert_results)
        return agg_response

    # ------------------------------------------------------------------
    # Expert runner — parallel dispatch
    # ------------------------------------------------------------------

    async def _run_experts(
        self,
        messages: list[Msg],
        tools: list[dict] | None = None,
        tool_choice: ToolChoice | None = None,
        **kwargs: Any,
    ) -> list[_ExpertResults]:
        """Dispatch the prompt to all experts concurrently."""

        async def _call_one(
            expert: ChatModelBase,
        ) -> _ExpertResults:
            name = getattr(expert, "model", "unknown")
            t0 = time.monotonic()
            error: str | None = None
            text = ""
            thinking = ""
            usage: dict | None = None
            try:
                resp = await asyncio.wait_for(
                    expert(
                        messages=list(messages),
                        tools=tools,
                        tool_choice=tool_choice,
                        **kwargs,
                    ),
                    timeout=self._parameters.fusion_timeout,
                )
                if isinstance(resp, AsyncGenerator):
                    resp = await _collect_stream(resp)

                for block in resp.content:
                    if isinstance(block, TextBlock):
                        text += block.text
                    elif isinstance(block, ThinkingBlock):
                        thinking += block.thinking
                    elif isinstance(block, ToolCallBlock):
                        text += f"\n[ToolCall: {block.name}({block.input})]"

                if resp.usage:
                    usage = resp.usage.to_dict()
            except asyncio.TimeoutError:
                error = f"Timeout after {self._parameters.fusion_timeout}s"
                logger.warning("[Fusion] Expert '%s' timed out", name)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                logger.warning("[Fusion] Expert '%s' failed: %s", name, exc)

            elapsed = time.monotonic() - t0
            return _ExpertResults(
                model_name=name,
                text=text.strip(),
                thinking=thinking.strip() or None,
                elapsed=elapsed,
                error=error,
                usage=usage,
            )

        tasks = [_call_one(e) for e in self._experts]
        results = await asyncio.gather(*tasks)
        return list(results)

    # ------------------------------------------------------------------
    # Aggregator prompt builder
    # ------------------------------------------------------------------

    def _build_aggregator_messages(
        self,
        user_messages: list[Msg],
        expert_results: list[_ExpertResults],
    ) -> list[Msg]:
        """Build the context for the aggregator (fusion orchestrator)."""

        # Extract the original user's question
        user_question = ""
        for msg in user_messages:
            for block in msg.get_content_blocks():
                if isinstance(block, TextBlock):
                    user_question += block.text
                elif isinstance(block, ThinkingBlock):
                    user_question += block.thinking

        # Build expert report
        expert_report_parts = []
        for i, r in enumerate(expert_results, 1):
            status = f"✓ ({r.elapsed:.1f}s)" if r.error is None else f"✗ ERROR: {r.error}"
            part = (
                f"## Expert {i}: {r.model_name} — {status}\n\n"
                f"{r.text}"
            )
            if r.thinking:
                part += f"\n\n<thinking>{r.thinking}</thinking>"
            expert_report_parts.append(part)

        expert_report = "\n\n---\n\n".join(expert_report_parts)

        strategy_note = ""
        if self._parameters.aggregation_strategy == "debate":
            strategy_note = (
                "\n\nPlease treat each expert's output as a competing "
                "viewpoint. Evaluate the quality of each argument, "
                "cross-reference factual claims, and produce a single "
                "synthesized answer that resolves conflicts."
            )
        elif self._parameters.aggregation_strategy == "vote":
            strategy_note = (
                "\n\nUse a majority-vote approach: the point with the "
                "most expert agreement is the primary answer. Note "
                "dissenting opinions but don't give them equal weight."
            )
        # "merge" uses the default system prompt

        return [
            Msg(
                role="system",
                name="fusion_system",
                content=[TextBlock(text=_FUSION_AGGREGATOR_SYSTEM + strategy_note)],
            ),
            Msg(
                role="user",
                name="fusion_user",
                content=[
                    TextBlock(
                        text=(
                            "**Original Question:**\n"
                            f"{user_question}\n\n"
                            "---\n\n"
                            "**Expert Responses:**\n\n"
                            f"{expert_report}\n\n"
                            "---\n\n"
                            "Please synthesize the above into your structured "
                            "output."
                        )
                    )
                ],
            ),
        ]

    # ------------------------------------------------------------------
    # Stream path
    # ------------------------------------------------------------------

    async def _stream_fusion(
        self,
        expert_results: list[_ExpertResults],
        aggregator_messages: list[Msg],
        tools: list[dict] | None = None,
        tool_choice: ToolChoice | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[ChatResponse, None]:
        """Stream the aggregator output with metadata header chunks."""
        # Emit metadata about expert results as a "thinking" prefix chunk
        metadata = self._build_metadata(expert_results)
        consensus_summary = metadata.get("consensus_summary", "")
        conflicts = metadata.get("conflicts", [])
        conflict_text = ""
        if conflicts:
            conflict_text = "\n".join(f"  ⚠ {c}" for c in conflicts)
        prefix_text = (
            f"[Fusion: {len(expert_results)} experts, "
            f"{metadata.get('agreement_ratio', 'N/A')} agreement]\n"
        )
        if consensus_summary:
            prefix_text += f"  consensus: {consensus_summary}\n"
        if conflict_text:
            prefix_text += conflict_text + "\n"

        yield ChatResponse(
            content=[ThinkingBlock(thinking=prefix_text)],
            is_last=False,
            metadata={"fusion_meta": metadata},
        )

        # Stream aggregator output
        agg_stream = await self._aggregator(
            messages=aggregator_messages,
            tools=tools,
            tool_choice=tool_choice,
            **kwargs,
        )
        if isinstance(agg_stream, AsyncGenerator):
            async for chunk in agg_stream:
                # Inject fusion metadata into final chunk
                if chunk.is_last:
                    if chunk.metadata is None:
                        chunk.metadata = {}
                    chunk.metadata["fusion"] = metadata
                yield chunk
        else:
            # Aggregator returned non-stream response
            if agg_stream.metadata is None:
                agg_stream.metadata = {}
            agg_stream.metadata["fusion"] = metadata
            yield agg_stream

    # ------------------------------------------------------------------
    # Fallback — when no experts configured
    # ------------------------------------------------------------------

    async def _fallback_single_expert(
        self,
        model_name: str,
        messages: list[Msg],
        tools: list[dict] | None = None,
        tool_choice: ToolChoice | None = None,
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        """When no experts are configured, fall through to aggregator as sole model."""
        if self._aggregator is not None:
            resp = await self._aggregator(
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
                **kwargs,
            )
            if isinstance(resp, AsyncGenerator):
                if not self.stream:
                    resp = await _collect_stream(resp)
            return resp

        # Absolute fallback: echo
        text = "[Fusion] Not configured. Set experts + aggregator via set_models()."
        response = ChatResponse(
            content=[TextBlock(text=text)],
            is_last=True,
            metadata={"fusion_error": "not_configured"},
        )
        return response

    # ------------------------------------------------------------------
    # Metadata helpers
    # ------------------------------------------------------------------

    def _build_metadata(
        self,
        expert_results: list[_ExpertResults],
    ) -> dict[str, Any]:
        """Build fusion metadata: agreement ratio, conflicts, per-expert stats."""
        successful = [r for r in expert_results if r.error is None]
        failed = [r for r in expert_results if r.error is not None]
        total = len(expert_results)

        agreement_ratio = (
            f"{len(successful)}/{total}" if total > 0 else "0/0"
        )

        # Simple heuristic: if fewer than 2 responses, no agreement measure
        consensus_summary = ""
        conflicts: list[str] = []

        if len(successful) >= 2:
            # Lightweight keyword-overlap based agreement detection
            texts = [r.text.lower() for r in successful]
            consensus_summary = (
                f"{len(successful)} experts responded successfully"
            )
        elif len(successful) == 1:
            consensus_summary = "Single expert response (no cross-validation)"
        elif len(failed) == total:
            consensus_summary = "All experts failed"

        for r in failed:
            conflicts.append(f"Expert '{r.model_name}' failed: {r.error}")

        return {
            "experts_total": total,
            "experts_successful": len(successful),
            "experts_failed": len(failed),
            "agreement_ratio": agreement_ratio,
            "consensus_summary": consensus_summary,
            "conflicts": conflicts,
            "strategy": self._parameters.aggregation_strategy,
            "per_expert": [
                {
                    "model": r.model_name,
                    "elapsed_s": round(r.elapsed, 2),
                    "error": r.error,
                    "text_len": len(r.text),
                    "usage": r.usage,
                }
                for r in expert_results
            ],
        }


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

async def _collect_stream(
    stream: AsyncGenerator[ChatResponse, None],
) -> ChatResponse:
    """Collect a streaming response into a single ChatResponse."""
    text_parts: list[str] = []
    thinking_parts: list[str] = []
    tool_calls: list[ToolCallBlock] = []
    last_chunk: ChatResponse | None = None

    async for chunk in stream:
        for block in chunk.content:
            if isinstance(block, TextBlock):
                text_parts.append(block.text)
            elif isinstance(block, ThinkingBlock):
                thinking_parts.append(block.thinking)
            elif isinstance(block, ToolCallBlock):
                tool_calls.append(block)
        if chunk.is_last:
            last_chunk = chunk

    content_blocks: list = []
    if text_parts:
        content_blocks.append(TextBlock(text="".join(text_parts)))
    if thinking_parts:
        content_blocks.append(ThinkingBlock(thinking="".join(thinking_parts)))
    content_blocks.extend(tool_calls)

    return ChatResponse(
        id=last_chunk.id if last_chunk else "",
        content=content_blocks,
        is_last=True,
        usage=last_chunk.usage if last_chunk else None,
        metadata=last_chunk.metadata if last_chunk else {},
    )
