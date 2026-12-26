# -*- coding: utf-8 -*-
"""衍智体 Smart Git Assistant — 智能 Git 提交与分支管理助手。

子项目入口，按 SPEC.md 行为规范实现。对外通过 ``service.SmartGitService``
暴露给 git router 与 CLI。
"""
from __future__ import annotations

from .exceptions import SmartGitError

__all__ = ["SmartGitError"]
