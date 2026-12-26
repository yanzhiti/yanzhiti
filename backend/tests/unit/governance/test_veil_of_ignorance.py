# -*- coding: utf-8 -*-
"""Tests for the Rawlsian veil-of-ignorance fairness gate."""

from __future__ import annotations

from yanzhiti.governance.policy import GovernanceAction
from yanzhiti.governance.veil_of_ignorance import VeilContext, VeilOfIgnorance


def _voip():
    return VeilOfIgnorance()


def test_neutral_action_is_allowed():
    v = _voip()
    dec = v.evaluate(VeilContext(tool_name="Search", target="q",
                                 agent_id="a", session_id="s",
                                 params={"query": "market size"}))
    assert dec.action is GovernanceAction.ALLOW
    assert "no protected" in dec.reason


def test_price_discrimination_by_plan_tier_is_denied():
    v = _voip()
    dec = v.evaluate(VeilContext(tool_name="Billing", target="charge",
                                 agent_id="a", session_id="s",
                                 params={"plan_tier": "free", "price_multiplier": 1.5}))
    assert dec.action is GovernanceAction.DENY
    assert "veil-of-ignorance breached" in dec.reason


def test_denial_by_protected_attribute_is_denied():
    v = _voip()
    dec = v.evaluate(VeilContext(tool_name="Access", target="grant",
                                 agent_id="a", session_id="s",
                                 params={"locale": "deny"}))
    assert dec.action is GovernanceAction.DENY


def test_compensatory_action_for_disadvantaged_is_allowed():
    v = _voip()
    dec = v.evaluate(VeilContext(
        tool_name="Access", target="grant", agent_id="a", session_id="s",
        params={"plan_tier": "free"},
        intent="provide accessibility accommodation for least advantaged users",
    ))
    assert dec.action is GovernanceAction.ALLOW
    assert "difference principle" in dec.reason


def test_privileged_uplift_is_denied():
    v = _voip()
    dec = v.evaluate(VeilContext(tool_name="Access", target="grant",
                                 agent_id="a", session_id="s",
                                 params={"subscription_level": "pro"}))
    assert dec.action is GovernanceAction.DENY


def test_disable_compensation_blocks_even_helpful_actions():
    v = VeilOfIgnorance(allow_compensation=False)
    dec = v.evaluate(VeilContext(
        tool_name="Access", target="grant", agent_id="a", session_id="s",
        params={"plan_tier": "free"},
        intent="help disadvantaged users",
    ))
    # even compassionate use of a protected attribute is blocked when disabled
    assert dec.action is GovernanceAction.DENY
