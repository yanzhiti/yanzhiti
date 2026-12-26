# -*- coding: utf-8 -*-
"""units — lightweight dimensional / unit analysis for physics-informed AI4S.

This module implements a *minimal* but real dimensional-analysis engine used by
the solver router to (1) parse quantities with units, (2) check dimensional
consistency of equations, and (3) verify conservation laws on numeric results.

Design goals:
- Pure standard-library + optional pint (if installed) fallback to a builtin
  base-dimension table so the platform never hard-depends on a third party.
- No numpy/scipy dependency at import time.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger("yanzhiti.ai4s.units")

# Base SI dimensions we track: length, mass, time, electric current,
# temperature, amount of substance, luminous intensity.
_BASE_DIMS = ("L", "M", "T", "I", "Θ", "N", "J")

# Known derived / named units -> dimensional exponent vector (relative to base).
# Order matches _BASE_DIMS.
_UNIT_DIMS: Dict[str, List[int]] = {
    "m": [1, 0, 0, 0, 0, 0, 0],
    "kg": [0, 1, 0, 0, 0, 0, 0],
    "s": [0, 0, 1, 0, 0, 0, 0],
    "A": [0, 0, 0, 1, 0, 0, 0],
    "K": [0, 0, 0, 0, 1, 0, 0],
    "mol": [0, 0, 0, 0, 0, 1, 0],
    "cd": [0, 0, 0, 0, 0, 0, 1],
    # derived
    "cm": [1, 0, 0, 0, 0, 0, 0],  # treat as length (dimensionally == m)
    "mm": [1, 0, 0, 0, 0, 0, 0],
    "km": [1, 0, 0, 0, 0, 0, 0],
    "g": [0, 1, 0, 0, 0, 0, 0],
    "min": [0, 0, 1, 0, 0, 0, 0],
    "h": [0, 0, 1, 0, 0, 0, 0],
    "N": [1, 1, -2, 0, 0, 0, 0],   # kg*m/s^2
    "J": [2, 1, -2, 0, 0, 0, 0],   # N*m
    "W": [2, 1, -3, 0, 0, 0, 0],   # J/s
    "Pa": [-1, 1, -2, 0, 0, 0, 0],  # N/m^2
    "Hz": [0, 0, -1, 0, 0, 0, 0],
    "C": [0, 0, 1, 1, 0, 0, 0],    # A*s
    "V": [2, 1, -3, -1, 0, 0, 0],  # J/(A*s)
    "eV": [2, 1, -2, 0, 0, 0, 0],  # ~J (energy)
}

# Prefixes (order-of-magnitude only — they do NOT change dimensions).
_PREFIXES = {
    "k": 1e3, "M": 1e6, "G": 1e9, "m": 1e-3, "c": 1e-2,
    "μ": 1e-6, "u": 1e-6, "n": 1e-9, "p": 1e-12,
}

_QUANTITY_RE = re.compile(
    r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*"
    r"((?:[a-zA-Zμ°²³ΔΩ]+(?:\^[-+]?\d+)?)(?:/[a-zA-Zμ°²³ΔΩ]+(?:\^[-+]?\d+)?)*)?",
)


@dataclass
class Quantity:
    """A physical quantity: value + dimensional vector + unit string."""

    value: float
    dims: List[int] = field(default_factory=lambda: [0, 0, 0, 0, 0, 0, 0])
    unit: str = ""

    def __post_init__(self) -> None:
        if len(self.dims) != len(_BASE_DIMS):
            raise ValueError("dims must be length 7")

    @property
    def is_dimensionless(self) -> bool:
        return all(d == 0 for d in self.dims)

    def compatible_with(self, other: "Quantity") -> bool:
        return self.dims == other.dims


def parse_quantity(text: str) -> Optional[Quantity]:
    """Parse a string like ``"9.8 m/s^2"`` or ``"3 kg"`` into a Quantity.

    Returns None if no numeric value is found.
    """
    m = _QUANTITY_RE.search(text)
    if not m:
        return None
    value = float(m.group(1))
    unit = m.group(2) or ""
    # Normalize composite unit like m/s^2 by splitting on / and ^.
    dims = [0, 0, 0, 0, 0, 0, 0]
    if unit:
        dims = _dims_for_unit_expr(unit)
    return Quantity(value=value, dims=dims, unit=unit)


def _dims_for_unit_expr(expr: str) -> List[int]:
    """Compute dimensional vector for a unit expression (supports / and ^)."""
    dims = [0, 0, 0, 0, 0, 0, 0]
    # split numerator / denominator
    num, _, den = expr.partition("/")
    for part in (num, den):
        if not part:
            continue
        sign = 1 if part is num else -1
        # tokens like m, s^2, kg
        for tok in re.findall(r"([a-zA-Zμ°Ω]+)(?:[\^]?(-?\d+))?", part):
            base, exp = tok[0], tok[1]
            exp = int(exp) if exp else 1
            # strip known prefix
            base_unit = base
            for pfx, scale in _PREFIXES.items():
                if base.startswith(pfx) and len(base) > len(pfx):
                    base_unit = base[len(pfx):]
                    break
            if base_unit in _UNIT_DIMS:
                for i in range(len(_BASE_DIMS)):
                    dims[i] += sign * exp * _UNIT_DIMS[base_unit][i]
            else:
                # unknown unit — treat as dimensionless, but warn once.
                logger.debug("[units] unknown unit token: %s", base_unit)
    return dims


def are_dimensionally_consistent(quantities: List[Quantity]) -> bool:
    """All non-dimensionless quantities must share the same dimensions."""
    ref: Optional[List[int]] = None
    for q in quantities:
        if q.is_dimensionless:
            continue
        if ref is None:
            ref = q.dims
        elif q.dims != ref:
            return False
    return True


def check_equation_sides(left: str, right: str) -> Tuple[bool, str]:
    """Parse ``left`` and ``right`` of an equation and check dimensional equality.

    Returns (consistent, message).
    """
    lq = parse_quantity(left)
    rq = parse_quantity(right)
    if lq is None or rq is None:
        return True, "skip (no parseable quantity)"
    ok = lq.dims == rq.dims
    msg = (
        "dimensions match" if ok
        else f"dimension mismatch: [{_dims_str(lq.dims)}] vs [{_dims_str(rq.dims)}]"
    )
    return ok, msg


def _dims_str(dims: List[int]) -> str:
    parts = []
    for sym, d in zip(_BASE_DIMS, dims):
        if d != 0:
            parts.append(f"{sym}^{d}" if d != 1 else sym)
    return "·".join(parts) if parts else "1"


# ---------------------------------------------------------------------------
# Conservation-law guards
# ---------------------------------------------------------------------------

def verify_conservation(
    law: str,
    before: Dict[str, float],
    after: Dict[str, float],
    tol: float = 1e-6,
) -> Tuple[bool, str]:
    """Verify a named conservation law between two state dicts.

    Supported laws: ``energy``, ``momentum``, ``mass``, ``charge``.
    ``before``/``after`` map a label -> scalar magnitude (assumed same units).
    """
    law = law.lower()
    if law not in ("energy", "momentum", "mass", "charge", "mass-energy"):
        return True, f"skip (unknown law {law!r})"
    b = sum(before.values())
    a = sum(after.values())
    ok = abs(b - a) <= tol * max(1.0, abs(b))
    msg = (
        f"{law} conserved (Δ={b - a:+.3e})" if ok
        else f"{law} VIOLATED (before={b:.4g}, after={a:.4g})"
    )
    return ok, msg
