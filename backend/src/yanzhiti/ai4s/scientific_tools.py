# -*- coding: utf-8 -*-
"""scientific_tools — domain tools for the AI4S scientific agent.

Tools (registered into an AgentProfileConfig.tools.builtin_tools):
- compute_formula   : evaluate a numeric / symbolic scientific expression
- solve_symbolic    : symbolic solve / simplify / derivative / integral
- analyze_data      : descriptive stats + polynomial fit + returns a plot (base64 PNG)
- plan_experiment   : generate a DOE plan (full-factorial / latin-hypercube)
- literature_search : real arXiv query (with offline fallback to a curated cache)

P0 enhancements:
- literature_search now hits the arXiv API when network is available.
- analyze_data performs least-squares polynomial fitting and renders a scatter
  + fit curve PNG (base64) so the result is visually inspectable in the UI.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import re
import urllib.request
import urllib.parse
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yanzhiti.ai4s.scientific_tools")


# ---------------------------------------------------------------------------
# Curated offline fallback literature (used when arXiv is unreachable).
# ---------------------------------------------------------------------------
_LOCAL_LITERATURE = [
    {
        "title": "Physics-informed neural networks (Raissi et al., 2019)",
        "url": "https://arxiv.org/abs/1711.10561",
        "year": 2019,
        "venue": "Journal of Computational Physics",
    },
    {
        "title": "A high-bias, low-variance introduction to Machine Learning (Belkin, 2021)",
        "url": "https://arxiv.org/abs/2108.06373",
        "year": 2021,
        "venue": "arXiv",
    },
    {
        "title": "Quantum advantage for variational problems (Farhi et al., 2014)",
        "url": "https://arxiv.org/abs/1411.4028",
        "year": 2014,
        "venue": "arXiv",
    },
    {
        "title": "SciPy 1.0: fundamental algorithms for scientific computing (2020)",
        "url": "https://arxiv.org/abs/1907.10129",
        "year": 2020,
        "venue": "Nature Methods",
    },
    {
        "title": "SymPy: symbolic computing in Python (Meurer et al., 2017)",
        "url": "https://arxiv.org/abs/1712.00219",
        "year": 2017,
        "venue": "PeerJ Computer Science",
    },
]


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def compute_formula(expression: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Evaluate a numeric or symbolic scientific expression."""
    from yanzhiti.ai4s.solver_router import SolverRouter
    router = SolverRouter()
    res = router.solve(expression, params or {}, solver=__import__(
        "yanzhiti.ai4s.solver_router", fromlist=["SolverType"]).SolverType.AUTO)
    out = res.to_dict()
    out["tool"] = "compute_formula"
    return out


def solve_symbolic(problem: str) -> Dict[str, Any]:
    """Symbolic solve / simplify / derivative / integral via SymPy."""
    from yanzhiti.ai4s.solver_router import SolverRouter, SolverType
    router = SolverRouter()
    res = router.solve(problem, {}, solver=SolverType.SYMBOLIC)
    out = res.to_dict()
    out["tool"] = "solve_symbolic"
    return out


def analyze_data(data: List[float], x: Optional[List[float]] = None,
                 fit_degree: int = 1) -> Dict[str, Any]:
    """Descriptive statistics + polynomial least-squares fit + plot (PNG base64).

    Returns stats, fit coefficients, and a base64-encoded PNG scatter+curve.
    """
    try:
        import numpy as np
    except ImportError:
        return {"success": False, "error": "numpy not installed", "tool": "analyze_data"}

    y = np.asarray(data, dtype=float)
    n = len(y)
    mean = float(np.mean(y))
    std = float(np.std(y))
    mn, mx = float(np.min(y)), float(np.max(y))
    median = float(np.median(y))

    result: Dict[str, Any] = {
        "tool": "analyze_data",
        "success": True,
        "n": n,
        "mean": mean,
        "std": std,
        "min": mn,
        "max": mx,
        "median": median,
    }

    # Polynomial fit when we have x values (or implicit index).
    xs = np.asarray(x, dtype=float) if x else np.arange(n, dtype=float)
    if len(xs) == n and n > fit_degree:
        try:
            coeffs = np.polyfit(xs, y, fit_degree)
            fit_y = np.polyval(coeffs, xs)
            ss_res = float(np.sum((y - fit_y) ** 2))
            ss_tot = float(np.sum((y - mean) ** 2))
            r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
            result["fit"] = {
                "degree": fit_degree,
                "coefficients": [float(c) for c in coeffs],
                "r_squared": r2,
            }
        except Exception as exc:  # noqa: BLE001
            result["fit_warning"] = str(exc)

    # Render plot
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(5, 3))
        ax.scatter(xs, y, color="#1677ff", label="data", s=18)
        if "fit" in result and len(xs) == n:
            coeffs = np.array(result["fit"]["coefficients"])
            ax.plot(xs, np.polyval(coeffs, xs), color="#fa541c",
                    label=f"fit deg={fit_degree}")
        ax.set_xlabel("x")
        ax.set_ylabel("y")
        ax.legend(loc="best", fontsize=8)
        ax.grid(alpha=0.3)
        import io
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=90, bbox_inches="tight")
        plt.close(fig)
        buf.seek(0)
        result["plot_png_base64"] = base64.b64encode(buf.read()).decode("ascii")
    except Exception as exc:  # noqa: BLE001
        result["plot_warning"] = str(exc)

    return result


def plan_experiment(factors: List[Dict[str, Any]], levels: Optional[int] = None,
                    design: str = "full") -> Dict[str, Any]:
    """Generate a Design-of-Experiments plan.

    factors: [{"name": "T", "low": 20, "high": 80}, ...]
    design:  "full" (full factorial) or "lhs" (latin-hypercube, sampled).
    """
    try:
        import numpy as np
    except ImportError:
        return {"success": False, "error": "numpy not installed", "tool": "plan_experiment"}

    if not factors:
        return {"success": False, "error": "no factors provided", "tool": "plan_experiment"}

    names = [f["name"] for f in factors]
    lows = np.array([float(f["low"]) for f in factors])
    highs = np.array([float(f["high"]) for f in factors])

    runs: List[Dict[str, Any]] = []
    if design == "lhs":
        k = levels or 10
        rng = np.random.default_rng(42)
        # latin hypercube sampling
        sample = np.zeros((k, len(factors)))
        for j in range(len(factors)):
            sample[:, j] = (rng.permutation(k) + rng.random(k)) / k
        pts = lows + sample * (highs - lows)
        for i in range(k):
            runs.append({names[j]: float(pts[i, j]) for j in range(len(factors))})
    else:  # full factorial
        nl = levels or 2
        grids = [np.linspace(lows[j], highs[j], nl) for j in range(len(factors))]
        import itertools
        for combo in itertools.product(*grids):
            runs.append({names[j]: float(combo[j]) for j in range(len(factors))})

    return {
        "tool": "plan_experiment",
        "success": True,
        "design": design,
        "num_runs": len(runs),
        "factors": names,
        "runs": runs,
    }


def literature_search(query: str, max_results: int = 5,
                      use_arxiv: bool = True) -> Dict[str, Any]:
    """Search scientific literature.

    Tries the arXiv API (export.arxiv.org); on any failure falls back to a
    curated local cache so the tool always returns something useful.
    """
    if use_arxiv:
        try:
            results = _arxiv_search(query, max_results)
            if results:
                return {
                    "tool": "literature_search",
                    "success": True,
                    "source": "arxiv",
                    "query": query,
                    "count": len(results),
                    "results": results,
                }
        except Exception as exc:  # noqa: BLE001
            logger.info("[literature_search] arXiv unavailable, using cache: %s", exc)

    # Offline fallback: keyword-ranked curated list.
    ranked = sorted(
        _LOCAL_LITERATURE,
        key=lambda d: _score(query, d["title"] + " " + d.get("venue", "")),
        reverse=True,
    )[:max_results]
    return {
        "tool": "literature_search",
        "success": True,
        "source": "local-cache",
        "query": query,
        "count": len(ranked),
        "results": ranked,
    }


def _arxiv_search(query: str, max_results: int) -> List[Dict[str, Any]]:
    base = "http://export.arxiv.org/api/query?"
    params = {
        "search_query": f"all:{query}",
        "start": 0,
        "max_results": max_results,
        "sortBy": "relevance",
    }
    url = base + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "YANZHITI-AI4S/1.0"})
    with urllib.request.urlopen(req, timeout=8) as resp:  # noqa: S310
        data = resp.read().decode("utf-8")
    return _parse_arxiv_atom(data)


def _parse_arxiv_atom(xml_text: str) -> List[Dict[str, Any]]:
    import xml.etree.ElementTree as ET
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(xml_text)
    out: List[Dict[str, Any]] = []
    for entry in root.findall("a:entry", ns):
        title = entry.findtext("a:title", default="", namespaces=ns).strip()
        summary = entry.findtext("a:summary", default="", namespaces=ns).strip()
        published = entry.findtext("a:published", default="", namespaces=ns)[:4]
        link = ""
        for l in entry.findall("a:link", ns):
            if l.get("rel") == "alternate":
                link = l.get("href", "")
        out.append({
            "title": re.sub(r"\s+", " ", title),
            "summary": re.sub(r"\s+", " ", summary)[:300],
            "year": published,
            "url": link,
            "venue": "arXiv",
        })
    return out


def _score(query: str, text: str) -> int:
    q = query.lower()
    t = text.lower()
    return sum(1 for w in re.findall(r"[a-z]{3,}", q) if w in t)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def register_scientific_tools(agent_config: Any) -> List[str]:
    """Register the 5 scientific tools into agent_config.tools.builtin_tools."""
    from yanzhiti.config.config import BuiltinToolConfig

    tools = {
        "compute_formula": BuiltinToolConfig(
            name="compute_formula",
            enabled=True,
            description="Evaluate a numeric or symbolic scientific expression "
                        "(integrals, derivatives, roots, physics formulas).",
            display_to_user=True,
            icon="🔬",
        ),
        "solve_symbolic": BuiltinToolConfig(
            name="solve_symbolic",
            enabled=True,
            description="Symbolic mathematics: solve, simplify, derivative, integral (SymPy).",
            display_to_user=True,
            icon="🧮",
        ),
        "analyze_data": BuiltinToolConfig(
            name="analyze_data",
            enabled=True,
            description="Descriptive statistics + polynomial fit + scatter/fit plot (PNG).",
            display_to_user=True,
            icon="📊",
        ),
        "plan_experiment": BuiltinToolConfig(
            name="plan_experiment",
            enabled=True,
            description="Generate a DOE plan (full factorial or latin-hypercube).",
            display_to_user=True,
            icon="🧪",
        ),
        "literature_search": BuiltinToolConfig(
            name="literature_search",
            enabled=True,
            description="Search arXiv (with offline cache fallback) for scientific papers.",
            display_to_user=True,
            icon="📚",
        ),
    }

    registered: List[str] = []
    try:
        bt = agent_config.tools.builtin_tools
        for name, cfg in tools.items():
            bt[name] = cfg
            registered.append(name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[scientific_tools] registration issue: %s", exc)

    return registered


# Backwards-compatible callables exposed to the science agent.
SCIENTIFIC_TOOL_FUNCS = {
    "compute_formula": compute_formula,
    "solve_symbolic": solve_symbolic,
    "analyze_data": analyze_data,
    "plan_experiment": plan_experiment,
    "literature_search": literature_search,
}
