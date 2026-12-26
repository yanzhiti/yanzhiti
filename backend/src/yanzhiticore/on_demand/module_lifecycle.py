# -*- coding: utf-8 -*-
"""S1: module_lifecycle — 可选模块生命周期管理

加载可选依赖+超时自动卸载，解决懒加载不卸载=内存仍增长的问题。

核心API：
- load_optional(name): 加载可选模块，缺失返回None
- evict_stale(): 驱逐超时模块，释放内存
"""
from __future__ import annotations

import gc
import importlib
import importlib.util
import sys
import time
from typing import Any

# 模块名 → 加载时间戳
_loaded_optional: dict[str, float] = {}


def load_optional(name: str, max_age_seconds: float = 3600) -> Any | None:
    """加载可选模块，缺失返回None。

    首次加载时记录时间戳，超时后可被evict_stale驱逐。

    Args:
        name: 模块名(如"torch", "chromadb")
        max_age_seconds: 最大存活时间(秒)，默认1小时

    Returns:
        模块对象，缺失返回None
    """
    # 已加载：更新时间戳
    if name in sys.modules:
        _loaded_optional[name] = time.time()
        return sys.modules[name]

    # 检查模块是否存在
    spec = importlib.util.find_spec(name)
    if spec is None:
        return None

    # 加载模块
    mod = importlib.import_module(name)
    _loaded_optional[name] = time.time()
    return mod


def evict_stale(max_age_seconds: float = 3600) -> list[str]:
    """驱逐超时的可选模块，释放内存。

    Args:
        max_age_seconds: 超过此时间的模块将被驱逐

    Returns:
        被驱逐的模块名列表
    """
    now = time.time()
    evicted: list[str] = []

    for name in list(_loaded_optional.keys()):
        if now - _loaded_optional[name] > max_age_seconds:
            if name in sys.modules:
                del sys.modules[name]
            del _loaded_optional[name]
            evicted.append(name)

    if evicted:
        gc.collect()

    return evicted