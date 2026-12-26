# -*- coding: utf-8 -*-
"""S1: optional_dep — 可选依赖装饰器

缺失时抛出友好ImportError（含安装提示），而非原始ModuleNotFoundError。

用法：
    @requires("torch", "local inference")
    def run_local_inference(model, prompt):
        import torch
        ...
"""
from __future__ import annotations

import functools
import importlib.util
from typing import Callable


def requires(package: str, feature: str = "") -> Callable:
    """可选依赖装饰器，缺失时抛出友好ImportError。

    Args:
        package: 依赖包名
        feature: 功能描述(可选)

    Returns:
        装饰器函数
    """

    def decorator(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if importlib.util.find_spec(package) is None:
                feature_desc = f" for {feature}" if feature else ""
                raise ImportError(
                    f"Package '{package}' is required{feature_desc}. "
                    f"Install with: pip install yanzhiti[{package}]"
                )
            return func(*args, **kwargs)

        wrapper._requires = package
        return wrapper

    return decorator