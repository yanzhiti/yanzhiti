# -*- coding: utf-8 -*-
"""世界模型 / 想象规划（World Model / Latent Imagination）—— 蓝图 P1-D。

理论来源（2025 前沿）：
  * DreamerV3 / 模型基 RL：智能体在"学到的世界模型"中做想象推演，
    先在内部模拟"如果执行 A 会怎样"，再决定真实动作，显著降低试错成本。
  * 对 YANZHITI：在执行**高风险/不可逆工具**（write/edit/exec/send/delete）
    前，用 LLM 无关的规则式 if-then 模拟推演，把"预期后果"写入黑板
    ``HYPOTHESIS`` 槽，让模型在真实执行前先看到推演，减少盲目操作。

实现：纯规则（基于工具类型 + 参数风险），不调用额外 LLM（零成本、无延迟）。
若未来要接 LLM 模拟推演，可在 ``simulate`` 内扩展 model_fn 分支。

零依赖、默认关闭（``YANZHITI_WORLD_MODEL_ENABLED=1``）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)

_WM_LOG_PATH = os.path.join(
    os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti")),
    "experience", "world_model_simulations.jsonl",
)


@dataclass
class SimulationResult:
    """一次 if-then 想象推演的结构化结果。"""

    tool_name: str = ""
    risk_level: int = 0          # 0 无 / 1 低可逆 / 2 高不可逆 / 3 危险信号
    prediction: str = ""         # 预期后果文本
    alternative: str = ""        # 建议的更稳妥替代动作
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "tool_name": self.tool_name,
            "risk_level": self.risk_level,
            "prediction": self.prediction,
            "alternative": self.alternative,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SimulationResult":
        return cls(
            tool_name=d.get("tool_name", ""),
            risk_level=int(d.get("risk_level", 0)),
            prediction=d.get("prediction", ""),
            alternative=d.get("alternative", ""),
            created_at=float(d.get("created_at", 0.0)),
        )


def risk_label(level: int) -> str:
    return {0: "无", 1: "低/可逆", 2: "高/不可逆", 3: "危险信号"}.get(level, "未知")

# 高风险/不可逆工具（执行前值得想象推演）
_HIGH_RISK = ("write", "edit", "exec", "run", "send", "post", "delete", "create", "rm", "mv")
# 可逆/只读工具（无需推演）
_LOW_RISK = ("read", "search", "fetch", "get", "list", "view")

# 参数中出现的危险信号（命中则推演强度升级）
_DANGER_SIGNALS = (
    r"rm\s+-rf", r"sudo", r"drop\s+table", r"delete\s+from",
    r"format", r"--force", r":\s*(){}\s*", r"shutdown", r"rmdir",
)


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_WORLD_MODEL_ENABLED", False)


def risk_level(tool_name: str, params: str = "") -> int:
    """返回风险等级 0(无)/1(低可逆)/2(高不可逆)/3(危险信号)。"""
    name = (tool_name or "").lower()
    if any(k in name for k in _LOW_RISK):
        return 1
    if any(k in name for k in _HIGH_RISK):
        lvl = 2
        if re.search("|".join(_DANGER_SIGNALS), params or "", re.I):
            lvl = 3
        return lvl
    return 1


def simulate(*, tool_name: str, params: str = "") -> Optional[str]:
    """对即将执行的工具做 if-then 想象推演（兼容旧签名，返回推演文本）。

    低/无风险返回 None；高/不可逆返回推演文本；危险信号返回高危提示。
    新代码建议用 :func:`simulate_struct` 拿结构化结果。
    """
    res = simulate_struct(tool_name=tool_name, params=params)
    return res.prediction or None


def simulate_struct(*, tool_name: str, params: str = "") -> SimulationResult:
    """返回结构化的世界模型推演结果（始终返回 SimulationResult，风险<=1 时 prediction 空）。"""
    lvl = risk_level(tool_name, params)
    name = tool_name or "unknown"
    if lvl <= 1:
        return SimulationResult(tool_name=name, risk_level=lvl)
    if lvl == 3:
        return SimulationResult(
            tool_name=name,
            risk_level=lvl,
            prediction=(
                f"[世界模型推演·高危] 即将执行 '{name}'，参数含危险信号。"
                f"若执行：可能产生不可逆后果（数据丢失/权限变更）。"
            ),
            alternative=(
                "建议先确认备份 / dry-run / 收窄影响范围（如先 --dry-run、限定路径、"
                "在非生产环境验证）后再执行。"
            ),
        )
    return SimulationResult(
        tool_name=name,
        risk_level=lvl,
        prediction=(
            f"[世界模型推演] 即将执行 '{name}'（高风险/不可逆）。"
            f"若执行：会改变外部状态，出错需回滚。"
        ),
        alternative=(
            "建议先验证输入、保留回滚路径（如先写临时副本 / 用事务包裹 / 确认幂等）。"
        ),
    )


def load_world_model_log(limit: int = 50) -> list:
    """读取世界模型推演记录（最近 limit 条，按时间倒序）；文件不存在返回 []。"""
    try:
        if not os.path.isfile(_WM_LOG_PATH):
            return []
        with open(_WM_LOG_PATH, "r", encoding="utf-8") as f:
            rows = [json.loads(l) for l in f.read().splitlines() if l.strip()]
        rows.sort(key=lambda r: r.get("created_at", 0), reverse=True)
        return rows[:limit]
    except Exception:
        return []


__all__ = [
    "enabled",
    "risk_level",
    "risk_label",
    "simulate",
    "simulate_struct",
    "SimulationResult",
    "load_world_model_log",
]
