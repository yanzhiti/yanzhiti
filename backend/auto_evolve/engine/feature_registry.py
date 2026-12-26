# -*- coding: utf-8 -*-
"""可执行能力注册表（Voyager 式 skill library 的工程化落地）。

自进化新造的功能统一落在 ``auto_evolve/engine/features/feat_*.py``，由本模块
自动发现、校验并暴露给系统其它组件调用。这样「新功能」不是写完之后就变成
死代码，而是进入一个可检索、可复用、可组合的能力库。

安全约定：
  - 只加载 features/ 下白名单命名的模块（feat_[a-z0-9_]*.py）；
  - 每个模块必须导出 ``CAPABILITY``（能力描述）与 ``run``（可调用入口）；
  - 加载失败/违规模块只记录告警，绝不让主循环崩溃。
"""
from __future__ import annotations

import importlib
import logging
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("yzt.engine.feature_registry")

FEATURE_DIR = Path(__file__).resolve().parent / "features"
FEATURE_FILE_RE = re.compile(r"^feat_[a-z0-9_]+\.py$")

__all__ = ["discover_features", "get_feature", "call", "describe_features", "FEATURE_DIR"]


def _module_name(path: Path) -> str:
    return f"auto_evolve.engine.features.{path.stem}"


def discover_features() -> Dict[str, Dict[str, Any]]:
    """扫描 features/ 目录，返回 {能力名: {module, capability, run, path}}。"""
    out: Dict[str, Dict[str, Any]] = {}
    if not FEATURE_DIR.is_dir():
        return out
    for path in sorted(FEATURE_DIR.glob("*.py")):  # 仅在 features/ 顶层发现，跳过 _quarantine/
        if path.parent.name == "_quarantine" or path.name.startswith("_"):
            continue
        if not FEATURE_FILE_RE.match(path.name):
            continue
        name = path.stem[5:]  # 去掉 feat_ 前缀
        try:
            mod = importlib.import_module(_module_name(path))
            fn = getattr(mod, "run", None)
            cap = getattr(mod, "CAPABILITY", "")
            if not callable(fn) or not isinstance(cap, str) or not cap.strip():
                logger.warning("[FeatureRegistry] 跳过不合格能力模块: %s", path.name)
                continue
            # 能力名以模块声明为准，但必须落在受控命名空间内（防冒名）
            declared = getattr(mod, "NAME", name)
            if declared != name:
                logger.warning("[FeatureRegistry] NAME 与文件名不一致: %s != %s", declared, name)
                continue
            out[name] = {
                "name": name,
                "module": _module_name(path),
                "capability": cap.strip(),
                "consumer": str(getattr(mod, "CONSUMER", "") or "").strip(),
                "run": fn,
                "path": str(path),
            }
        except Exception as exc:  # noqa: BLE001
            logger.warning("[FeatureRegistry] 加载能力失败 %s: %s", path.name, exc)
    return out


def get_feature(name: str) -> Optional[Callable[..., Any]]:
    entry = discover_features().get(name)
    return entry["run"] if entry else None


def call(name: str, *args: Any, **kwargs: Any) -> Any:
    """按名称调用已注册能力；不存在时抛 KeyError（调用方自行降级）。"""
    fn = get_feature(name)
    if fn is None:
        raise KeyError(f"未注册能力: {name}")
    return fn(*args, **kwargs)


def describe_features() -> List[Dict[str, str]]:
    """供 prompt 注入的能力目录（名字 + 描述）。"""
    return [
        {"name": e["name"], "capability": e["capability"]}
        for e in discover_features().values()
    ]
