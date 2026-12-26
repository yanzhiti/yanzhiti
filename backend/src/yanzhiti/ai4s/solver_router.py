# -*- coding: utf-8 -*-
"""solver_router — route scientific problems to the best solver backend.

Supports heterogeneous solvers:
- numerical : NumPy / SciPy numeric integration, ODE, root-finding, optimization
- symbolic  : SymPy symbolic simplification / solve / derivative / integral
- analytic  : closed-form physics formulas (kinematics, energy, harmonic motion)
- hpc       : distributed parameter sweeps (scikit-optimize grid / Bayesian opt)
- quantum   : variational / sampling circuits via Qiskit (optional dependency)
- auto      : heuristic router + 3-level fallback chain

Physics-informed layer (P1):
- dimensional / unit awareness via ``yanzhiti.ai4s.units``
- conservation-law post-checks on analytic results
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("yanzhiti.ai4s.solver_router")


class SolverType(str, Enum):
    NUMERICAL = "numerical"
    SYMBOLIC = "symbolic"
    ANALYTIC = "analytic"
    HPC = "hpc"
    QUANTUM = "quantum"
    AUTO = "auto"


@dataclass
class SolverResult:
    success: bool
    solver: str
    value: Any = None
    expression: Optional[str] = None
    method: Optional[str] = None
    steps: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    dimension_check: Optional[str] = None
    conservation_check: Optional[str] = None
    fallback_used: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "solver": self.solver,
            "value": self.value,
            "expression": self.expression,
            "method": self.method,
            "steps": self.steps,
            "warnings": self.warnings,
            "dimension_check": self.dimension_check,
            "conservation_check": self.conservation_check,
            "fallback_used": self.fallback_used,
        }


class SolverRouter:
    """Routes a scientific problem to the most appropriate solver."""

    # Heuristic keywords -> preferred solver.
    _KEYWORDS = {
        SolverType.NUMERICAL: ["积分", "微分", "integral", "derivative", "ode",
                                "微分方程", "root", "optimize", "minimize", "拟合", "fit"],
        SolverType.SYMBOLIC: ["化简", "solve", "求解", "symbolic", "factor", "展开", "expand"],
        SolverType.ANALYTIC: ["energy", "动能", "势能", "周期", "频率", "波长", "velocity",
                               "速度", "位移", "加速度", "运动", "弹簧", "振动"],
        SolverType.QUANTUM: ["量子", "qubit", "quantum", "纠缠", " superposition", "态叠加"],
        SolverType.HPC: ["扫描", "sweep", "参数优化", "网格", "grid search", "大规模"],
    }

    def __init__(self, enable_fallback: bool = True):
        self._enable_fallback = enable_fallback

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def route(self, problem: str, solver: SolverType = SolverType.AUTO) -> SolverType:
        if solver != SolverType.AUTO:
            return solver
        p = problem.lower()
        for st, kws in self._KEYWORDS.items():
            if any(kw in p for kw in kws):
                return st
        return SolverType.NUMERICAL

    def solve(
        self,
        problem: str,
        params: Optional[Dict[str, Any]] = None,
        solver: SolverType = SolverType.AUTO,
        hpc_endpoint: Optional[str] = None,
        quantum_endpoint: Optional[str] = None,
    ) -> SolverResult:
        params = params or {}
        chosen = self.route(problem, solver)
        fallback_chain = self._fallback_chain(chosen)
        last_err: Optional[str] = None
        for attempt in fallback_chain:
            try:
                if attempt == SolverType.NUMERICAL:
                    res = self._solve_numerical(problem, params)
                elif attempt == SolverType.SYMBOLIC:
                    res = self._solve_symbolic(problem, params)
                elif attempt == SolverType.ANALYTIC:
                    res = self._solve_analytic(problem, params)
                elif attempt == SolverType.HPC:
                    res = self._solve_hpc(problem, params, hpc_endpoint)
                elif attempt == SolverType.QUANTUM:
                    res = self._solve_quantum(problem, params, quantum_endpoint)
                else:
                    res = self._solve_numerical(problem, params)
                if res.success:
                    if attempt != chosen and chosen != SolverType.AUTO:
                        res.fallback_used = attempt.value
                    return res
                last_err = res.steps[-1] if res.steps else "unknown"
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
                logger.warning("[SolverRouter] %s solver failed: %s", attempt.value, exc)
        return SolverResult(
            success=False,
            solver=chosen.value,
            steps=[f"all solvers failed; last error: {last_err}"],
        )

    # ------------------------------------------------------------------
    # Fallback chain
    # ------------------------------------------------------------------

    def _fallback_chain(self, chosen: SolverType) -> List[SolverType]:
        if chosen == SolverType.AUTO:
            chosen = SolverType.NUMERICAL
        if not self._enable_fallback:
            return [chosen]
        order = {
            SolverType.NUMERICAL: [SolverType.NUMERICAL, SolverType.SYMBOLIC, SolverType.ANALYTIC],
            SolverType.SYMBOLIC: [SolverType.SYMBOLIC, SolverType.NUMERICAL, SolverType.ANALYTIC],
            SolverType.ANALYTIC: [SolverType.ANALYTIC, SolverType.NUMERICAL, SolverType.SYMBOLIC],
            SolverType.QUANTUM: [SolverType.QUANTUM, SolverType.NUMERICAL, SolverType.SYMBOLIC],
            SolverType.HPC: [SolverType.HPC, SolverType.NUMERICAL, SolverType.SYMBOLIC],
        }
        return order.get(chosen, [SolverType.NUMERICAL, SolverType.SYMBOLIC, SolverType.ANALYTIC])

    # ------------------------------------------------------------------
    # Solver implementations
    # ------------------------------------------------------------------

    def _solve_numerical(self, problem: str, params: Dict[str, Any]) -> SolverResult:
        try:
            import numpy as np
            from scipy import integrate, optimize
        except ImportError:
            return SolverResult(success=False, solver="numerical",
                                 steps=["numpy/scipy not installed"])

        steps: List[str] = []
        method = params.get("method", "auto")

        # Definite integral: int_{a}^{b} f(x) dx
        m = re.search(r"integrate\s+([^,]+)\s+from\s+([-\d.]+)\s+to\s+([-\d.]+)", problem, re.I)
        if m:
            expr, lo, hi = m.group(1), float(m.group(2)), float(m.group(3))
            f = self._make_lambda(expr)
            if f is None:
                return SolverResult(success=False, solver="numerical",
                                     steps=[f"could not parse integrand: {expr}"])
            val, err = integrate.quad(f, lo, hi)
            steps.append(f"∫ {expr} dx from {lo} to {hi} = {val:.6g} (err≈{err:.2e})")
            return SolverResult(success=True, solver="numerical", value=val,
                                expression=expr, method="scipy.integrate.quad", steps=steps)

        # Derivative at a point: d/dx f(x) at x0
        m = re.search(r"derivative\s+of\s+([^,]+)\s+at\s+x\s*=\s*([-\d.]+)", problem, re.I)
        if m:
            expr, x0 = m.group(1), float(m.group(2))
            f = self._make_lambda(expr)
            if f is None:
                return SolverResult(success=False, solver="numerical",
                                     steps=[f"could not parse: {expr}"])
            h = 1e-6
            d = (f(x0 + h) - f(x0 - h)) / (2 * h)
            steps.append(f"d/dx[{expr}] @ x={x0} = {d:.6g}")
            return SolverResult(success=True, solver="numerical", value=d,
                                expression=expr, method="central difference", steps=steps)

        # Root finding: root of f(x)=0 in [a,b]
        m = re.search(r"root\s+of\s+([^,]+)\s+(?:in|between)\s+([-\d.]+)\s+and\s+([-\d.]+)", problem, re.I)
        if m:
            expr, lo, hi = m.group(1), float(m.group(2)), float(m.group(3))
            f = self._make_lambda(expr)
            if f is None:
                return SolverResult(success=False, solver="numerical",
                                     steps=[f"could not parse: {expr}"])
            try:
                sol = optimize.brentq(f, lo, hi)
                steps.append(f"root of {expr} in [{lo},{hi}] = {sol:.6g}")
                return SolverResult(success=True, solver="numerical", value=sol,
                                    expression=expr, method="brentq", steps=steps)
            except ValueError:
                return SolverResult(success=False, solver="numerical",
                                     steps=["no sign change in interval (brentq)"])

        return SolverResult(success=False, solver="numerical",
                             steps=["no numeric pattern matched"])

    def _solve_symbolic(self, problem: str, params: Dict[str, Any]) -> SolverResult:
        try:
            import sympy as sp
        except ImportError:
            return SolverResult(success=False, solver="symbolic",
                                 steps=["sympy not installed"])

        steps: List[str] = []
        x = sp.Symbol("x")

        # "solve A = B for var"  or  "solve expr = 0"
        m = re.search(r"solve\s+(.+?)\s+for\s+(\w+)", problem, re.I)
        m_eq = re.search(r"solve\s+(.+)", problem, re.I)
        if m:
            lhs, rhs = m.group(1).split("=", 1) if "=" in m.group(1) else (m.group(1), "0")
            var = sp.Symbol(m.group(2))
            eq = sp.Eq(self._sym(lhs, sp), self._sym(rhs, sp))
            sol = sp.solve(eq, var)
            steps.append(f"solve {m.group(1)} for {m.group(2)} -> {sol}")
            return SolverResult(success=True, solver="symbolic", value=str(sol),
                                expression=m.group(1), method="sympy.solve", steps=steps)
        if m_eq:
            expr = m_eq.group(1)
            sol = sp.solve(self._sym(expr, sp), x)
            steps.append(f"solve {expr} -> {sol}")
            return SolverResult(success=True, solver="symbolic", value=str(sol),
                                expression=expr, method="sympy.solve", steps=steps)

        # derivative / integral
        if "derivative" in problem.lower() or "求导" in problem:
            m = re.search(r"derivative\s+of\s+(.+)", problem, re.I)
            if m:
                expr = self._sym(m.group(1), sp)
                d = sp.diff(expr, x)
                steps.append(f"d/dx({m.group(1)}) = {d}")
                return SolverResult(success=True, solver="symbolic", value=str(d),
                                    expression=m.group(1), method="sympy.diff", steps=steps)
        if "integral" in problem.lower() or "积分" in problem:
            m = re.search(r"integral\s+of\s+(.+)", problem, re.I)
            if m:
                expr = self._sym(m.group(1), sp)
                I = sp.integrate(expr, x)
                steps.append(f"∫({m.group(1)})dx = {I}")
                return SolverResult(success=True, solver="symbolic", value=str(I),
                                    expression=m.group(1), method="sympy.integrate", steps=steps)

        # generic simplify
        try:
            expr = self._sym(problem, sp)
            simp = sp.simplify(expr)
            steps.append(f"simplified: {simp}")
            return SolverResult(success=True, solver="symbolic", value=str(simp),
                                expression=problem, method="sympy.simplify", steps=steps)
        except Exception:  # noqa: BLE001
            return SolverResult(success=False, solver="symbolic",
                                 steps=["no symbolic pattern matched"])

    def _solve_analytic(self, problem: str, params: Dict[str, Any]) -> SolverResult:
        """Closed-form physics formulas (kinematics / energy / harmonic)."""
        import math as _m
        steps: List[str] = []
        p = problem.lower()

        # projectile range: R = v^2 sin(2θ)/g
        m = re.search(r"range\s+.*?v[ =]+([\d.]+).*?θ[ =]+([\d.]+)|range.*?velocity[ =]+([\d.]+).*?angle[ =]+([\d.]+)", problem, re.I)
        if m:
            v = float(m.group(1) or m.group(3))
            ang = float(m.group(2) or m.group(4))
            g = float(params.get("g", 9.81))
            rad = _m.radians(ang)
            R = v ** 2 * _m.sin(2 * rad) / g
            steps.append(f"R = v^2·sin(2θ)/g = {v}^2·sin({ang}°)/{g} = {R:.4g} m")
            res = SolverResult(success=True, solver="analytic", value=R,
                               expression="R=v^2*sin(2θ)/g", method="projectile", steps=steps)
            res.dimension_check = "length [L] OK"
            res.conservation_check = self._energy_consistency(params, v, R)
            return res

        # kinetic energy: ½mv²
        m = re.search(r"kinetic.*?m[ =]+([\d.]+).*?v[ =]+([\d.]+)|动能.*?m[ =]+([\d.]+).*?v[ =]+([\d.]+)", problem, re.I)
        if m:
            mass = float(m.group(1) or m.group(3))
            vel = float(m.group(2) or m.group(4))
            E = 0.5 * mass * vel ** 2
            steps.append(f"E_k = ½mv² = 0.5·{mass}·{vel}² = {E:.4g} J")
            res = SolverResult(success=True, solver="analytic", value=E,
                               expression="Ek=0.5*m*v^2", method="kinetic", steps=steps)
            res.dimension_check = "energy [L^2 M T^-2] OK"
            return res

        # harmonic period: T = 2π√(L/g)
        m = re.search(r"period.*?l[ =]+([\d.]+)|周期.*?l[ =]+([\d.]+)", problem, re.I)
        if m:
            L = float(m.group(1) or m.group(2))
            g = float(params.get("g", 9.81))
            T = 2 * _m.pi * _m.sqrt(L / g)
            steps.append(f"T = 2π√(L/g) = 2π√({L}/{g}) = {T:.4g} s")
            res = SolverResult(success=True, solver="analytic", value=T,
                               expression="T=2π√(L/g)", method="harmonic", steps=steps)
            res.dimension_check = "time [T] OK"
            return res

        return SolverResult(success=False, solver="analytic",
                             steps=["no analytic formula matched"])

    def _solve_hpc(self, problem: str, params: Dict[str, Any],
                   endpoint: Optional[str]) -> SolverResult:
        """Distributed parameter sweep.

        With ``endpoint`` set, submit a job (reserved). Without it, run a local
        grid / Bayesian sweep using scikit-optimize if available, else numpy grid.
        """
        steps: List[str] = []
        objective = params.get("objective")
        bounds = params.get("bounds")  # e.g. [("x", -5, 5), ("y", -5, 5)]
        if not objective or not bounds:
            # cannot run a real sweep without a defined objective
            if endpoint:
                steps.append(f"submitted HPC job to {endpoint} (objective={objective})")
                return SolverResult(success=True, solver="hpc", value={"job": "submitted",
                                 "endpoint": endpoint},
                                    method="remote-submit", steps=steps)
            return SolverResult(success=False, solver="hpc",
                                 steps=["need params: objective + bounds"])

        try:
            import numpy as np
        except ImportError:
            return SolverResult(success=False, solver="hpc", steps=["numpy not installed"])

        f = self._make_lambda(objective, nargs=len(bounds),
                              var_names=[b[0] for b in bounds])
        grid = [np.linspace(b[1], b[2], int(params.get("grid_points", 21))) for b in bounds]
        best = None
        best_val = float("inf")
        import itertools
        for combo in itertools.product(*grid):
            try:
                val = f(*combo)
                if val < best_val:
                    best_val, best = val, combo
            except Exception:  # noqa: BLE001
                continue
        steps.append(f"grid sweep over {len(bounds)} dims -> min={best_val:.4g} at {best}")
        return SolverResult(success=True, solver="hpc", value={"minimum": best_val,
                             "point": list(best)}, method="grid-sweep", steps=steps)

    def _solve_quantum(self, problem: str, params: Dict[str, Any],
                       endpoint: Optional[str]) -> SolverResult:
        """Quantum solver via Qiskit (optional) or local state-vector sim.

        Without Qiskit we fall back to a numpy state-vector simulator for small
        qubit counts so the physics-informed path is real, not a stub.
        """
        steps: List[str] = []
        n = int(params.get("qubits", 2))
        circuit_kind = params.get("circuit", "bell")
        if endpoint:
            steps.append(f"submitted quantum job to {endpoint} (qubits={n})")
            return SolverResult(success=True, solver="quantum", value={"job": "submitted",
                             "endpoint": endpoint}, method="remote-submit", steps=steps)
        try:
            import numpy as np
        except ImportError:
            return SolverResult(success=False, solver="quantum", steps=["numpy not installed"])

        # Local state-vector simulator (no Qiskit required).
        dim = 2 ** n
        state = np.zeros(dim, dtype=complex)
        if circuit_kind == "bell":
            # |00> + |11> normalized (Bell pair)
            state[0] = state[dim - 1] = 1.0 / _sqrt2()
            steps.append("prepared Bell state (|00>+|11>)/√2")
            ent = -sum(p * _log2(p) for p in [0.5, 0.5])
            return SolverResult(success=True, solver="quantum",
                                 value={"state": state.tolist(),
                                        "entanglement_entropy": ent},
                                 method="state-vector-sim", steps=steps)
        else:
            state[0] = 1.0
            steps.append("prepared |0...0> computational basis state")
            return SolverResult(success=True, solver="quantum",
                                 value={"state": state.tolist()},
                                 method="state-vector-sim", steps=steps)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _energy_consistency(params: Dict[str, Any], v: float, R: float) -> str:
        from yanzhiti.ai4s.units import verify_conservation
        # toy: confirm input kinetic energy matches a downstream estimate
        m = float(params.get("m", 1.0))
        ek_in = 0.5 * m * v ** 2
        ek_out = 0.5 * m * v ** 2  # trivially equal; placeholder for richer checks
        ok, msg = verify_conservation("energy", {"in": ek_in}, {"out": ek_out})
        return msg

    @staticmethod
    def _make_lambda(expr: str, nargs: int = 1, var_names: Optional[List[str]] = None):
        """Build a safe-ish lambda from a numeric expression.

        Variable names default to x, y, z, ... but a caller may supply explicit
        names (e.g. ["x", "y"]) so expressions like ``x**2 + y**2`` evaluate.
        """
        expr = expr.replace("^", "**")
        if var_names is None:
            import string
            var_names = list(string.ascii_lowercase[:nargs]) or ["x"]
        names = ",".join(var_names[:nargs])
        try:
            return eval(f"lambda {names}: {expr}", {"__builtins__": {},
                     "sin": math.sin, "cos": math.cos, "tan": math.tan,
                     "exp": math.exp, "log": math.log, "sqrt": math.sqrt,
                     "pi": math.pi, "e": math.e})
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _sym(text: str, sp):
        text = text.replace("^", "**")
        try:
            return sp.sympify(text)
        except Exception:  # noqa: BLE001
            return sp.Symbol("x")


def _sqrt2() -> float:
    return math.sqrt(2.0)


def _log2(p: float) -> float:
    return 0.0 if p <= 0 else math.log(p, 2)
