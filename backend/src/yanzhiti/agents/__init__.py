# -*- coding: utf-8 -*-
"""YanZhiTi Agents Module.

This module provides the main agent implementation and supporting utilities
for building AI agents with tools, skills, and memory management.

Public API:
- YanZhiTiAgent: Main agent class
- create_model_and_formatter: Factory for creating models and formatters

Example:
    >>> from yanzhiti.agents import YanZhiTiAgent, create_model_and_formatter
    >>> agent = YanZhiTiAgent()
    >>> # Or with custom model
    >>> model, formatter = create_model_and_formatter()
"""

# YanZhiTiAgent is lazy-loaded so that importing agents.skill_system (e.g.
# from CLI init_cmd/skills_cmd) does not pull react_agent, YanZhiTi, tools.
# pylint: disable=undefined-all-variable
__all__ = ["YanZhiTiAgent", "create_model_and_formatter"]


def __getattr__(name: str):
    """Lazy load heavy imports."""
    if name == "YanZhiTiAgent":
        from .react_agent import YanZhiTiAgent

        return YanZhiTiAgent
    if name == "create_model_and_formatter":
        from .model_factory import create_model_and_formatter

        return create_model_and_formatter
    if name == "cognitive_boundary":
        import importlib

        return importlib.import_module(".cognitive_boundary", __name__)
    if name == "falsification":
        import importlib

        return importlib.import_module(".falsification", __name__)
    if name == "epistemic_audit":
        import importlib

        return importlib.import_module(".epistemic_audit", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
