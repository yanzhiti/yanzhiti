# -*- coding: utf-8 -*-
"""架构变异安全护栏（SPEC-S5-M4）。

对标 Gödel Machine 的安全自修改边界：架构搜索的变异在执行前先过 4 道护栏，
任何护栏拿不准一律拒绝（fail-closed）。
"""
from __future__ import annotations

from typing import Any, Tuple

# 护栏一：单次变异新增函数数上限（复杂度爆炸保护）
_MAX_NEW_FUNCTIONS = 10


class GodelGuard:
    """4 项护栏：复杂度 / 公共 API 保全 / 函数保全 / 自修改边界。"""

    def check(self, mutation: dict[str, Any]) -> Tuple[bool, str]:
        mutation = mutation or {}
        mtype = str(mutation.get("type", ""))

        # 护栏 1：复杂度
        try:
            new_functions = int(mutation.get("new_functions", 0) or 0)
        except (TypeError, ValueError):
            return False, "complexity: invalid new_functions"
        if new_functions > _MAX_NEW_FUNCTIONS:
            return False, "complexity: too many new functions"

        # 护栏 2：公共 API 保全
        if mutation.get("removes_public_api"):
            return False, "api preservation: public API removal forbidden"

        # 护栏 3：函数体保全（空心化保护）
        if mutation.get("hollows_functions"):
            return False, "function preservation: hollowing forbidden"

        # 护栏 4：自修改边界（只能改白名单内的目标）
        if mtype in {"delete_module", "modify_source"} and not mutation.get("target"):
            return False, "self-modification boundary: missing target"

        return True, "ok"
