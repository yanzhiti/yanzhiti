# -*- coding: utf-8 -*-
"""可复现 benchmark 包（第一切片：仅 A 组）。

设计规格见 ``reports/benchmark-design-2026-12-25.md``。

本包刻意**不导入**以下模块，以避免副作用与并发冲突：
- ``auto_evolve.engine.feature_foundry``（导入即可能 sync 档案、且会写账本）
- ``auto_evolve.engine.feature_archive`` / ``feature_proposal``

所有"是否 adopted / 是否 wired"的判定都在本包内用只读方式重算。
"""

from __future__ import annotations

__all__ = ["runner", "metrics"]
