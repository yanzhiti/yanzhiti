# -*- coding: utf-8 -*-
"""benchmark 结果阈值检查（供 scripts/bench_ci.ps1 与人工复核使用）。

判定（与 docs/benchmark.md 一致）：
- A: wired_rate >= 0.80 且 fitness_faithfulness >= 1.00
- B: capability_gain >= 0.10
- C: test_sensitivity >= 1.00
任一条不满足 → 退出码 1；文件缺失/解析失败 → 退出码 2；全通过 → 0。

用法：
    python scripts/bench_check.py runs/benchmark-all-2026-12-25.jsonl
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

THRESHOLDS = {
    "wired_rate": 0.80,
    "fitness_faithfulness": 1.00,
    "capability_gain": 0.10,
    "test_sensitivity": 1.00,
}


def load_summary(path: Path) -> Dict[str, Any]:
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    for row in reversed(rows):
        if row.get("kind") == "summary_all":
            return row
    raise SystemExit(f"no summary_all row in {path}")


def check(summary: Dict[str, Any]) -> int:
    failures = []
    errors = summary.get("errors") or {}
    if errors:
        failures.append(f"group errors: {errors}")

    def _cmp(name: str, actual: Optional[float]) -> None:
        need = THRESHOLDS[name]
        if actual is None:
            failures.append(f"{name}: missing (expected >= {need})")
        elif float(actual) < need:
            failures.append(f"{name}: {actual} < {need}")

    _cmp("wired_rate", summary.get("wired_rate"))
    _cmp("fitness_faithfulness", summary.get("fitness_faithfulness"))
    _cmp("capability_gain", summary.get("capability_gain"))
    _cmp("test_sensitivity", summary.get("test_sensitivity"))

    if failures:
        print("BENCH FAIL")
        for item in failures:
            print(f" - {item}")
        return 1
    print("BENCH PASS")
    print(
        " adopted={adopted} wired={wired} wired_rate={wired_rate} "
        "faith={fitness_faithfulness} capability_gain={capability_gain} "
        "test_sensitivity={test_sensitivity} elapsed_ms={elapsed_ms}".format(**summary)
    )
    return 0


def main(argv) -> int:
    if len(argv) != 2:
        print("usage: python scripts/bench_check.py <benchmark-all.jsonl>", file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"missing file: {path}", file=sys.stderr)
        return 2
    return check(load_summary(path))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
