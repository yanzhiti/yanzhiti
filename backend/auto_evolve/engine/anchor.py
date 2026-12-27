# -*- coding: utf-8 -*-
"""held-out 锚点回归集（SPEC-S5-M2）。

防 reward hacking：锚点路径只读、进化不可写；回归不过则阻断采纳。
"""
from __future__ import annotations

from typing import Any


class AnchorRegistry:
    """锚点登记处：登记的路径不可被进化写入。"""

    def __init__(self) -> None:
        self._paths: set[str] = set()

    @staticmethod
    def _norm(path: str) -> str:
        return str(path or "").replace("\\", "/").strip()

    def register(self, path: str) -> None:
        self._paths.add(self._norm(path))

    def is_immutable(self, path: str) -> bool:
        return self._norm(path) in self._paths

    def try_write(self, path: str, content: Any) -> bool:
        """进化写入锚点路径一律拒绝。返回是否写入成功。"""
        if self.is_immutable(path):
            return False
        return True

    def paths(self) -> list[str]:
        return sorted(self._paths)


def should_adopt_with_anchors(result: dict[str, Any]) -> bool:
    """锚点回归通过且零回归项，才允许采纳。"""
    result = result or {}
    return bool(result.get("anchor_passed")) and not result.get("regressions")
