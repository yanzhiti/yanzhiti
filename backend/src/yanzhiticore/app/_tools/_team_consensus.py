# -*- coding: utf-8 -*-
"""TeamConsensus tool — structured consensus among team members.

Inspired by Avernet's "对不齐" (can't align) solution:
- Leader sends a structured proposition to multiple members
- Members respond with [agree / disagree / conflict] labels
- Responses are automatically aggregated with conflict marking
- Learning from PPIO Fusion's "conflict marking" concept at the agent layer
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import Field

from ._team_tool_base import _TeamToolBase
from ...message import HintBlock, TextBlock, ToolResultState
from ...tool import ToolChunk, ParamsBase


class _TeamConsensusParams(ParamsBase):
    """Parameters for :class:`TeamConsensus`."""

    proposition: str = Field(
        description=(
            "The proposition or decision you want team members to "
            "evaluate. Be specific — e.g. 'Layer 3 power traces must "
            "be >= 0.5mm width' rather than 'about trace width'."
        ),
    )
    context: str = Field(
        default="",
        description=(
            "Optional context explaining why this proposition matters "
            "— constraints, requirements, or previous decisions."
        ),
    )
    to_members: list[str] = Field(
        default_factory=list,
        description=(
            "List of member names to consult. If empty, broadcast to "
            "ALL team members. Each member must respond with agree, "
            "disagree, or conflict (with reasons)."
        ),
    )
    require_reason: bool = Field(
        default=True,
        description=(
            "Whether members must provide a reason for their stance. "
            "Strongly recommended for auditability."
        ),
    )


_DESCRIPTION = """Ask team members to reach consensus on a proposition.

## When to Use This Tool
- Before making a critical design decision that affects multiple domains.
- When different members might have conflicting constraints.
- To validate an interpretation of requirements against domain expertise.
- As a lightweight alternative to a full team-wide debate.

## When NOT to Use
- For simple information passing — use ``TeamSay`` instead.
- When only one member can answer — address them directly.
- For brainstorming — this tool expects structured agree/disagree responses.

## How It Works
1. Your proposition is sent to each specified member (or all members).
2. Each member responds: AGREE / DISAGREE / CONFLICT + reason.
3. Results are automatically aggregated — you get a summary of:
   - Who agreed and why
   - Who disagreed and why
   - Where conflicts exist (potential issues)
   - Overall consensus verdict (all agree / majority / deadlock)
"""


class TeamConsensus(_TeamToolBase):
    """Tool for reaching structured team consensus on a proposition.

    Builds on the existing team message bus (same mechanism as TeamSay)
    but adds a structured protocol: each member must label their stance
    and (optionally) give a reason, and responses are auto-aggregated.

    Aligned with:
    - Avernet's "对不齐" → "形成共识" mechanism
    - PPIO Fusion's "conflict marking" at the agent layer (not model layer)
    """

    params_class = _TeamConsensusParams
    id: str = "team_consensus"
    name: str = "TeamConsensus"
    description: str = _DESCRIPTION

    async def _execute_tool(self, params: _TeamConsensusParams) -> Any:
        """Execute the consensus protocol.

        1. Validate team membership
        2. Resolve recipient list
        3. Send structured consensus request to each member
        4. Collect and aggregate responses
        5. Return consensus verdict with conflict markers
        """
        storage = self._get_storage()
        hint_block = self._get_hint_block()
        bus = self._get_message_bus()

        if hint_block is None:
            return ToolChunk(
                state=ToolResultState.ERROR,
                result="No hint block available — cannot determine team context.",
            )

        team_id = hint_block.team_id
        session_id = hint_block.session_id
        if not team_id:
            return ToolChunk(
                state=ToolResultState.ERROR,
                result="This session is not part of a team. Create one with TeamCreate first.",
            )

        # Resolve recipients
        user_id = self._user_id()
        member_ids = await self._resolve_members(
            storage=storage,
            user_id=user_id,
            team_id=team_id,
            target_names=params.to_members,
        )

        if not member_ids:
            return ToolChunk(
                state=ToolResultState.ERROR,
                result="No team members found to consult. Add members with AgentCreate first.",
            )

        # Build the consensus prompt
        consensus_request = self._build_consensus_request(
            proposition=params.proposition,
            context=params.context,
            require_reason=params.require_reason,
        )

        # Send to each member and collect verdicts
        verdicts: list[dict] = []
        for member_id, member_name, member_session_id in member_ids:
            # Build the message as if it's from the leader
            bus_msg = HintBlock(
                content=consensus_request,
                team_id=team_id,
                session_id=session_id,
                from_session_id=session_id,
                to_session_ids=[member_session_id],
            )
            # Queue message via bus
            await bus.put(hint_block=bus_msg)

            # Note: In the current architecture, the member will process
            # this in its next turn. We cannot wait for a synchronous
            # response here — the tool returns immediately with a
            # "consensus requested" status, and the actual aggregation
            # happens when members respond via TeamSay.
            verdicts.append({
                "member_id": member_id,
                "member_name": member_name,
                "session_id": member_session_id,
                "status": "pending",
            })

        # Auto-aggregate immediately available results (from cache / recent messages)
        aggregation = await self._try_aggregate_responses(
            storage=storage,
            user_id=user_id,
            team_id=team_id,
            member_ids=[m[0] for m in member_ids],
            proposition=params.proposition,
        )

        summary = self._format_summary(
            proposition=params.proposition,
            members_count=len(member_ids),
            aggregation=aggregation,
        )

        return ToolChunk(
            state=ToolResultState.SUCCESS,
            result=summary,
            metadata={
                "proposition": params.proposition,
                "members_consulted": len(member_ids),
                "responses": aggregation,
            },
        )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _build_consensus_request(
        self,
        proposition: str,
        context: str,
        require_reason: bool,
    ) -> str:
        """Build the structured request that members receive."""
        parts = [
            "⚠️ **CONSENSUS REQUEST** — Please evaluate this proposition",
            "",
            f"**Proposition:** {proposition}",
        ]
        if context:
            parts.append(f"**Context:** {context}")

        reason_line = (
            "Provide a brief reason explaining WHY." if require_reason
            else "A reason is optional but appreciated."
        )
        parts.extend([
            "",
            "**Your response MUST start with ONE of these labels:**",
            "- `AGREE` — you support this proposition fully.",
            "- `DISAGREE` — you oppose this proposition. " + reason_line,
            "- `CONFLICT` — this proposition conflicts with a constraint "
            "or previous decision in your domain. Explain the conflict.",
            "",
            "Then respond with your rationale and, if applicable, "
            "how the proposition should be modified to resolve the issue.",
        ])
        return "\n".join(parts)

    async def _resolve_members(
        self,
        storage,
        user_id: str,
        team_id: str,
        target_names: list[str],
    ) -> list[tuple[str, str, str]]:
        """Resolve member names to (agent_id, name, session_id) tuples.

        If target_names is empty, returns ALL members except the caller.
        """
        team = await storage.get_team(user_id, team_id)
        if team is None:
            return []

        member_agent_ids = team.data.member_ids

        result: list[tuple[str, str, str]] = []
        for agent_id in member_agent_ids:
            agent_record = await storage.get_agent(user_id, agent_id)
            if agent_record is None:
                continue

            agent_name = agent_record.data.name
            # Filter by target_names if specified
            if target_names and agent_name not in target_names:
                continue

            # Get the member's session
            sessions = await storage.list_sessions(user_id, agent_id)
            if not sessions:
                continue

            member_session = sessions[0]  # Workers have exactly 1 session
            result.append((agent_id, agent_name, member_session.id))

        return result

    async def _try_aggregate_responses(
        self,
        storage,
        user_id: str,
        team_id: str,
        member_ids: list[str],
        proposition: str,
    ) -> dict:
        """Check recent messages for consensus responses and aggregate them.

        Since the current architecture is async (members respond in later
        turns), this method checks message history for recent responses.
        In a future enhancement, we could add a wait with timeout for
        active members.
        """
        agree_count = 0
        disagree_count = 0
        conflict_count = 0
        pending_count = 0
        details: list[dict] = []

        for agent_id in member_ids:
            agent_record = await storage.get_agent(user_id, agent_id)
            if agent_record is None:
                continue

            sessions = await storage.list_sessions(user_id, agent_id)
            if not sessions:
                continue

            session = sessions[0]
            recent_messages = await storage.list_messages(
                user_id, session.id, offset=0, limit=10,
            )

            # Look for consensus response to THIS proposition
            found = False
            for msg in reversed(recent_messages):
                for block in msg.get_content_blocks():
                    if isinstance(block, TextBlock):
                        text = block.text.lower()
                        if proposition.lower()[:30] not in text and (
                            "consensus request" not in text
                        ):
                            continue
                        # Found a response
                        stance = self._parse_stance(text)
                        if stance == "agree":
                            agree_count += 1
                        elif stance == "disagree":
                            disagree_count += 1
                        elif stance == "conflict":
                            conflict_count += 1
                        else:
                            pending_count += 1
                        details.append({
                            "agent_id": agent_id,
                            "agent_name": agent_record.data.name,
                            "stance": stance,
                            "response_snippet": block.text[:150],
                        })
                        found = True
                        break
                if found:
                    break

            if not found:
                pending_count += 1
                details.append({
                    "agent_id": agent_id,
                    "agent_name": agent_record.data.name,
                    "stance": "pending",
                })

        # Determine verdict
        total = agree_count + disagree_count + conflict_count
        if total == 0:
            verdict = "pending"
        elif agree_count > disagree_count + conflict_count:
            verdict = "consensus_reached"
        elif agree_count == disagree_count + conflict_count and total > 0:
            verdict = "deadlock"
        else:
            verdict = "no_consensus"

        return {
            "verdict": verdict,
            "agree": agree_count,
            "disagree": disagree_count,
            "conflict": conflict_count,
            "pending": pending_count,
            "details": details,
        }

    @staticmethod
    def _parse_stance(text: str) -> str:
        """Extract stance from response text."""
        text_upper = text.strip().upper()
        if text_upper.startswith("AGREE"):
            return "agree"
        elif text_upper.startswith("CONFLICT"):
            return "conflict"
        elif text_upper.startswith("DISAGREE"):
            return "disagree"
        return "pending"

    def _format_summary(
        self,
        proposition: str,
        members_count: int,
        aggregation: dict,
    ) -> str:
        """Format consensus results for the leader."""
        verdict_emoji = {
            "consensus_reached": "✅",
            "no_consensus": "⚠️",
            "deadlock": "⚖️",
            "pending": "⏳",
        }
        emoji = verdict_emoji.get(aggregation["verdict"], "❓")

        lines = [
            f"{emoji} **Consensus Verdict:** {aggregation['verdict']}",
            "",
            f"**Proposition:** {proposition}",
            "",
            f"| Stance | Count |",
            f"|--------|-------|",
            f"| AGREE | {aggregation['agree']} |",
            f"| DISAGREE | {aggregation['disagree']} |",
            f"| CONFLICT | {aggregation['conflict']} |",
            f"| PENDING | {aggregation['pending']} |",
            "",
            f"Consulted **{members_count}** member(s).",
            "",
        ]

        if aggregation["details"]:
            lines.append("### Detailed Responses")
            for d in aggregation["details"]:
                stance_emoji = {"agree": "✅", "disagree": "❌",
                                 "conflict": "⚠️", "pending": "⏳"}
                se = stance_emoji.get(d.get("stance", "pending"), "⏳")
                snippet = d.get("response_snippet", "")
                lines.append(
                    f"- {se} **{d['agent_name']}** ({d['stance']})"
                )
                if snippet:
                    lines.append(f"  > {snippet[:200]}")

        return "\n".join(lines)
