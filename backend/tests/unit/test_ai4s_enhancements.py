# -*- coding: utf-8 -*-
"""Tests for AI4S enhancements: P0 literature+plot, P1 units, P2 real loop, P3 quantum/hpc.

Run:
    PYTHONPATH=src python -m pytest tests/unit/test_ai4s_enhancements.py -q
"""

import asyncio
import base64
import math

import pytest

from yanzhiti.ai4s.solver_router import SolverRouter, SolverType
from yanzhiti.ai4s.science_agent import ScienceAgent
from yanzhiti.ai4s.units import (
    parse_quantity,
    check_equation_sides,
    verify_conservation,
    are_dimensionally_consistent,
)
from yanzhiti.ai4s.scientific_tools import (
    literature_search,
    analyze_data,
    plan_experiment,
)


# ---------------------------------------------------------------------------
# P0: literature_search (real path requires network; test offline cache too)
# ---------------------------------------------------------------------------

def test_literature_search_offline_cache():
    res = literature_search("quantum physics", max_results=3, use_arxiv=False)
    assert res["success"] is True
    assert res["source"] == "local-cache"
    assert res["count"] >= 1
    assert "arxiv" in res["results"][0]["url"]


def test_literature_search_respects_max_results():
    res = literature_search("neural network", max_results=2, use_arxiv=False)
    assert len(res["results"]) <= 2


# ---------------------------------------------------------------------------
# P0: analyze_data fit + plot
# ---------------------------------------------------------------------------

def test_analyze_data_fit_and_plot():
    # y = 2x + 1 + noise
    x = list(range(10))
    y = [2 * i + 1 + 0.01 * i for i in x]
    res = analyze_data(y, x, fit_degree=1)
    assert res["success"] is True
    assert "fit" in res
    assert res["fit"]["r_squared"] > 0.99
    assert "plot_png_base64" in res
    # valid base64 PNG header
    raw = base64.b64decode(res["plot_png_base64"])
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"


# ---------------------------------------------------------------------------
# P1: dimensional / unit analysis
# ---------------------------------------------------------------------------

def test_parse_quantity_dimensions():
    q = parse_quantity("9.8 m/s^2")
    assert q.value == 9.8
    # L T^-2
    assert q.dims == [1, 0, -2, 0, 0, 0, 0]


def test_equation_dimension_consistency():
    ok, msg = check_equation_sides("9.8 m/s^2", "9.8 m/s^2")
    assert ok is True
    ok2, _ = check_equation_sides("3 m", "5 s")
    assert ok2 is False


def test_conservation_energy():
    ok, msg = verify_conservation("energy", {"a": 10.0}, {"b": 10.0})
    assert ok is True
    ok_bad, _ = verify_conservation("energy", {"a": 10.0}, {"b": 8.0})
    assert ok_bad is False


# ---------------------------------------------------------------------------
# P2: real experiment loop driven by solver sweep
# ---------------------------------------------------------------------------

def test_experiment_loop_real_sweep():
    agent = ScienceAgent()
    # minimize (x-2)^2 with x in [0,4]
    hyp = "minimize (x-2)^2 where x in [0, 4]"
    result = asyncio.run(agent.run_experiment(hypothesis=hyp, experiment_id="t1"))
    assert result.success is True
    assert result.final_params is not None
    assert abs(result.final_params["x"] - 2.0) < 1.0  # within coarse grid


# ---------------------------------------------------------------------------
# P3: quantum + hpc real backends (no external dependency)
# ---------------------------------------------------------------------------

def test_quantum_state_vector_sim():
    router = SolverRouter()
    res = router.solve("prepare bell state", params={"qubits": 2, "circuit": "bell"},
                       solver=SolverType.QUANTUM)
    assert res.success is True
    assert res.value["entanglement_entropy"] == 1.0


def test_hpc_grid_sweep():
    router = SolverRouter()
    res = router.solve(
        "minimize x^2 + y^2",
        params={"objective": "x**2 + y**2",
                "bounds": [("x", -3, 3), ("y", -3, 3)],
                "grid_points": 11},
        solver=SolverType.HPC,
    )
    assert res.success is True
    pt = res.value["point"]
    assert abs(pt[0]) < 1.0 and abs(pt[1]) < 1.0


# ---------------------------------------------------------------------------
# Integration: ScienceAgent end-to-end
# ---------------------------------------------------------------------------

def test_science_agent_compute_analytic():
    agent = ScienceAgent()
    res = agent.compute("compute kinetic energy m=2 v=3")
    assert res.success is True
    assert res.value == 9.0  # 0.5*2*9


def test_science_agent_tools_listed():
    agent = ScienceAgent()
    tools = agent.get_available_tools()
    assert "run_experiment" in tools
    assert "literature_search" in tools
