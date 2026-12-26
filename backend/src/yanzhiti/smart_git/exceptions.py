# -*- coding: utf-8 -*-
"""smart_git 异常定义。"""
from __future__ import annotations


class SmartGitError(Exception):
    """smart_git 子项目所有异常的基类。"""

    def __init__(self, message: str = "") -> None:
        super().__init__(message)
        self.message = message
