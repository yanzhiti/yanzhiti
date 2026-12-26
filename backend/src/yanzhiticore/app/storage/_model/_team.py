# -*- coding: utf-8 -*-
"""The team storage class."""
from pydantic import BaseModel, Field

from ._base import _RecordBase


class TeamData(BaseModel):
    """The team data model."""

    name: str = Field(
        description="Display name of the team.",
        title="Name",
    )

    description: str = Field(
        default="",
        description=(
            "What the team is for — its overall goal or shared context. "
            "Wired into every member's system prompt so all members share "
            "the same high-level understanding of why the team exists."
        ),
        title="Description",
    )

    member_ids: list[str] = Field(
        default_factory=list,
        description=(
            "Worker agent ids that belong to this team. Each worker has "
            "``source='team'`` and exactly one session, so the agent id "
            "uniquely identifies the member; the session can be looked up "
            "via :meth:`StorageBase.list_sessions`."
        ),
        title="Member Ids",
    )

    governance_rules: dict = Field(
        default_factory=dict,
        description=(
            "Governance rules for the team — inspired by Avernet's "
            "identity / permission / responsibility boundaries.\n\n"
            "The dict may contain:\n"
            "- ``require_approval_for``: list[str] — tool names that "
            "require leader approval before execution.\n"
            "- ``data_boundary``: str — restrict data access scope "
            "(e.g. team-only, session-only).\n"
            "- ``member_boundaries``: dict[str, dict] — per-member "
            "allowed_tools / denied_tools lists.\n"
            "- ``max_tool_calls_per_turn``: int — rate limit per member turn.\n"
            "- ``charter``: str — the team's mission statement for "
            "context injection into member prompts."
        ),
        title="Governance Rules",
    )


class TeamRecord(_RecordBase):
    """The team ORM model.

    Team membership is session-level: the leader is identified by its
    ``session_id`` (since a user agent can lead multiple teams across
    different sessions). Workers are identified by their agent id in
    :attr:`TeamData.member_ids` (since workers have a 1:1 mapping between
    agent and session).
    """

    user_id: str
    """The user id."""

    session_id: str
    """The leader session id — the session that called ``create_team``."""

    data: TeamData
    """The team data."""
