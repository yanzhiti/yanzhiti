# -*- coding: utf-8 -*-
"""The TeamCreate tool — establishes a new team led by the current session."""
from pydantic import Field

from ._team_tool_base import _TeamToolBase
from ..storage import TeamData, TeamRecord
from ...message import TextBlock, ToolResultState
from ...tool import ToolChunk, ParamsBase


class _TeamCreateParams(ParamsBase):
    """Parameters for :class:`TeamCreate`."""

    name: str = Field(
        description=(
            "Display name of the team. Used by the user to identify the "
            "team and shown in the team UI."
        ),
    )
    description: str = Field(
        description=(
            "What the team is for — its overall goal or shared context. "
            "This becomes the team's charter and is wired into every "
            "member's system prompt so all members share the same "
            "high-level understanding of why the team exists."
        ),
    )
    require_approval_for: list[str] = Field(
        default_factory=list,
        description=(
            "List of tool names (e.g. ['deploy', 'delete', 'write_file']) "
            "that require leader approval before the tool can execute. "
            "This enforces Avernet-style permission boundaries: members "
            "operate within defined limits."
        ),
    )
    member_boundaries: dict[str, dict] = Field(
        default_factory=dict,
        description=(
            "Per-member permission boundaries. Keys are member role names "
            "(e.g. 'coder', 'auditor'). Values are dicts with optional:\n"
            "- ``allowed_tools``: list[str] — only these tools are allowed.\n"
            "- ``denied_tools``: list[str] — these tools are forbidden.\n"
            "- ``data_scope``: str — 'team' / 'session' / 'public'.\n\n"
            "Inspired by Avernet's identity/permission/responsibility "
            "boundary model."
        ),
    )
    data_boundary: str = Field(
        default="team",
        description=(
            "Data access boundary for the team:\n"
            "- ``team`` (default): members can access team-shared data.\n"
            "- ``session``: each member's data is session-scoped.\n"
            "- ``public``: no data boundaries enforced.\n\n"
            "Inspired by Avernet: enterprise data privacy compliance "
            "prevents data concentration in a single 'super-agent'."
        ),
    )


class TeamCreate(_TeamToolBase):
    """Create a new team and become its leader."""

    name: str = "TeamCreate"

    description: str = """Create a new team led by your current session and \
return its team id.

## When to Use This Tool
Use this tool when the task you've been given is best decomposed into \
parallel sub-tasks executed by multiple specialised agents (members) \
under your coordination. After creating the team, use ``AgentCreate`` to \
spawn each member with its own role, prompt, and permission mode. NOTE: \
the ``prompt`` you pass to ``AgentCreate`` is delivered to that member \
automatically, so do **NOT** call ``TeamSay`` right after ``AgentCreate`` — \
just wait for the members to report back.

## When NOT to Use This Tool
- The task is small enough to handle yourself.
- You already lead a team in this session — a session can only lead \
one team at a time.
"""

    input_schema: dict = _TeamCreateParams.model_json_schema()

    async def __call__(
        self,
        name: str,
        description: str,
        require_approval_for: list[str] | None = None,
        member_boundaries: dict[str, dict] | None = None,
        data_boundary: str = "team",
    ) -> ToolChunk:
        """Create the team directly via storage.

        Reads the current session record from storage to enforce the
        precondition: a session can only lead one team at a time.
        This makes the tool safe to attach unconditionally to
        ``source='user'`` agents — calling it when the session
        already leads a team returns a clear error rather than
        silently corrupting state.

        Governance boundaries (inspired by Avernet):
        - ``require_approval_for``: tools requiring leader approval.
        - ``member_boundaries``: per-role allowed/denied tool lists.
        - ``data_boundary``: team / session / public data scope.

        Args:
            name (`str`):
                Display name of the team.
            description (`str`):
                Description / charter of the team.

        Returns:
            `ToolChunk`:
                A success message containing the team id, or an error
                chunk if a precondition fails or creation failed.
        """
        try:
            session = await self._storage.get_session(
                self._user_id,
                self._agent_id,
                self._session_id,
            )
            if session is None:
                return ToolChunk(
                    content=[
                        TextBlock(
                            text=(
                                "TeamCreate: session "
                                f"{self._session_id} not found."
                            ),
                        ),
                    ],
                    state=ToolResultState.ERROR,
                )
            if session.team_id is not None:
                return ToolChunk(
                    content=[
                        TextBlock(
                            text=(
                                "TeamCreate: this session is already "
                                f"part of team {session.team_id}. A "
                                "session can only lead one team at a "
                                "time — dissolve the current one with "
                                "TeamDelete first."
                            ),
                        ),
                    ],
                    state=ToolResultState.ERROR,
                )

            # Build governance rules dict
            governance_rules: dict = {
                "charter": description,
                "data_boundary": data_boundary,
            }
            if require_approval_for:
                governance_rules["require_approval_for"] = require_approval_for
            if member_boundaries:
                governance_rules["member_boundaries"] = member_boundaries

            team = TeamRecord(
                user_id=self._user_id,
                session_id=self._session_id,
                data=TeamData(
                    name=name,
                    description=description,
                    member_ids=[],
                    governance_rules=governance_rules,
                ),
            )
            await self._storage.upsert_team(self._user_id, team)
            await self._storage.set_session_team_id(
                self._user_id,
                self._session_id,
                team.id,
            )

            # Build success message with governance info
            gov_summary = ""
            if require_approval_for:
                gov_summary += (
                    f"\n  🛡 Approval required for: "
                    f"{', '.join(require_approval_for)}"
                )
            if member_boundaries:
                role_list = ", ".join(member_boundaries.keys())
                gov_summary += f"\n  🔐 Per-member boundaries: {role_list}"
            gov_summary += f"\n  📂 Data boundary: {data_boundary}"

            return ToolChunk(
                content=[
                    TextBlock(
                        text=(
                            f"Team {team.id} ({team.data.name}) created. "
                            f"You are the leader. Use AgentCreate to add "
                            f"members, then TeamSay to coordinate them."
                            f"{gov_summary}"
                        ),
                    ),
                ],
            )
        except Exception as e:  # pylint: disable=broad-except
            return ToolChunk(
                content=[TextBlock(text=f"TeamCreate failed: {e}")],
                state=ToolResultState.ERROR,
            )
