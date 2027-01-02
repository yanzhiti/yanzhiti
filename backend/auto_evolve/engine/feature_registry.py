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
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("yzt.engine.feature_registry")

FEATURE_DIR = Path(__file__).resolve().parent / "features"
FEATURE_FILE_RE = re.compile(r"^feat_[a-z0-9_]+\.py$")

__all__ = [
    "discover_features", "get_feature", "call", "describe_features",
    "audit_features", "reuse_scorecard", "FEATURE_DIR",
]


def _module_name(path: Path) -> str:
    return f"auto_evolve.engine.features.{path.stem}"


def _family_of(name: str) -> str:
    """能力家族：取 ``p<数字><字母>_`` 前缀（如 p4a_fitflip → p4a），无前缀归 general。"""
    m = re.match(r"^(p\d+[a-z0-9]*)_", str(name or ""))
    return m.group(1) if m else "general"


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
                "family": _family_of(name),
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


def _consumer_sources(engine_dir: Path) -> List[tuple[str, str, float]]:
    """引擎源码（排除注册表自身）的 (文件名, 文本, mtime) 列表。"""
    sources: List[tuple[str, str, float]] = []
    if not engine_dir.is_dir():
        return sources
    for p in sorted(engine_dir.glob("*.py")):
        if p.name == "feature_registry.py":
            continue
        try:
            sources.append((
                p.name,
                p.read_text(encoding="utf-8", errors="ignore"),
                p.stat().st_mtime,
            ))
        except OSError:
            continue
    return sources


def audit_features(
    feature_dir: Optional[Path] = None,
    engine_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """静态审计能力消费情况（不 import 模块，适合高频记分卡/元自审）。

    返回 {total, consumed, reuse_ratio, unconsumed, consumed_by, families,
    quarantine_files, details}；details 含每个能力的消费文件与最近引用时间。
    """
    fdir = Path(feature_dir) if feature_dir else FEATURE_DIR
    edir = Path(engine_dir) if engine_dir else Path(__file__).resolve().parent
    names: List[str] = []
    if fdir.is_dir():
        for p in sorted(fdir.glob("feat_*.py")):
            if p.parent.name == "_quarantine" or not FEATURE_FILE_RE.match(p.name):
                continue
            names.append(p.stem[5:])
    sources = _consumer_sources(edir)
    details: Dict[str, Dict[str, Any]] = {}
    consumed_by: Dict[str, List[str]] = {}
    for name in names:
        pats = (
            re.compile(r"(?:call|get_feature)\(\s*[\"']" + re.escape(name) + r"[\"']"),
            re.compile(r"\bfeat_" + re.escape(name) + r"\b"),
        )
        hits = [fn for fn, src, _mt in sources if any(pat.search(src) for pat in pats)]
        if hits:
            consumed_by[name] = hits
            last_ts = max(mt for fn, _src, mt in sources if fn in hits)
            last_ref = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(last_ts))
        else:
            last_ref = ""
        details[name] = {
            "family": _family_of(name),
            "consumed_by": hits,
            "last_referenced_at": last_ref,
        }
    families: Dict[str, Dict[str, int]] = {}
    for name in names:
        fam = _family_of(name)
        bucket = families.setdefault(fam, {"total": 0, "consumed": 0})
        bucket["total"] += 1
        if name in consumed_by:
            bucket["consumed"] += 1
    total = len(names)
    consumed = len(consumed_by)
    qdir = fdir / "_quarantine"
    quar_files = (
        sum(1 for p in qdir.glob("feat_*.py") if p.is_file())
        if qdir.is_dir() else 0
    )
    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "total": total,
        "consumed": consumed,
        "reuse_ratio": round(consumed / total, 4) if total else 0.0,
        "unconsumed": sorted(n for n in names if n not in consumed_by),
        "consumed_by": consumed_by,
        "families": families,
        "quarantine_files": quar_files,
        "details": details,
    }


def reuse_scorecard(
    data_dir: Optional[Path] = None,
    feature_dir: Optional[Path] = None,
    engine_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """计算复用率记分卡并落盘（默认 engine/data/feature_reuse_scorecard.json）。"""
    card = audit_features(feature_dir=feature_dir, engine_dir=engine_dir)
    out_dir = Path(data_dir) if data_dir else Path(__file__).resolve().parent / "data"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "feature_reuse_scorecard.json").write_text(
            json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8",
        )
    except OSError as exc:  # noqa: BLE001
        logger.warning("[FeatureRegistry] 复用记分卡落盘失败: %s", exc)
    return card


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="能力注册表 / 复用率审计")
    ap.add_argument("--audit", action="store_true", help="输出复用率审计 JSON")
    ap.add_argument("--data-dir", default=None, help="记分卡输出目录（默认 engine/data）")
    args = ap.parse_args(argv)
    print(json.dumps(reuse_scorecard(data_dir=args.data_dir), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
