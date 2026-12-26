# -*- coding: utf-8 -*-
"""Sustainability probe — 补齐"效率-智能-可持续协同演进"中的绿色维度.

《数智觉醒》把"自学习、自调节与绿色发展"纳入同一框架。本系统原有治理层
(cost_guardrails / policy) 只管成本与合规，缺能耗/碳排视角。本模块提供:

  * ``SustainabilityProbe``: 在 agent 运行期采集耗时、估算 token 能耗与碳排，
    供 dashboard/治理门禁使用。估算基于公开经验系数（可经环境变量覆盖），
    非精确计量，定位"可持续可观测"，不引入重依赖。
  * ``CarbonEstimate``: 轻量数据结构（kWh、kgCO2e、时长、token 估算）。

设计原则：零第三方依赖、失败静默降级、不阻塞主流程。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass

logger = logging.getLogger(__name__)


@dataclass
class CarbonEstimate:
    """一次 agent 运行的可持续度量（估算值）。"""

    duration_s: float = 0.0
    token_estimate: int = 0
    kwh_estimate: float = 0.0
    kg_co2e: float = 0.0
    grid_carbon_intensity: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


class SustainabilityProbe:
    """运行期可持续探针：计时 + 能耗/碳排估算。

    用法（与 AgentExecutor 衔接）：::

        probe = SustainabilityProbe()
        probe.start()
        ...run agent...
        estimate = probe.stop(token_estimate=n)
    """

    # 经验系数（缺省值，可由环境变量覆盖）：
    #  - 每 1k token 推理能耗约 0.0001 kWh（含 GPU 折算，粗略值）
    #  - 电网碳强度默认 0.5 kgCO2e/kWh（全球均值偏保守，可由 NGRID 配置覆盖）
    _KWH_PER_1K_TOKENS = 0.0001
    _GRID_CARBON_INTENSITY = 0.5

    def __init__(self) -> None:
        self._kwh_per_1k = _env_float(
            "YZT_SUS_KWH_PER_1K_TOKENS", self._KWH_PER_1K_TOKENS
        )
        self._carbon_intensity = _env_float(
            "YZT_SUS_GRID_CARBON", self._GRID_CARBON_INTENSITY
        )
        self._start = 0.0
        self._running = False

    def start(self) -> None:
        self._start = time.time()
        self._running = True

    def stop(self, token_estimate: int = 0) -> CarbonEstimate:
        if not self._running:
            return CarbonEstimate()
        duration = max(time.time() - self._start, 0.0)
        kwh = (token_estimate / 1000.0) * self._kwh_per_1k
        kg = kwh * self._carbon_intensity
        est = CarbonEstimate(
            duration_s=round(duration, 3),
            token_estimate=token_estimate,
            kwh_estimate=round(kwh, 8),
            kg_co2e=round(kg, 8),
            grid_carbon_intensity=self._carbon_intensity,
        )
        self._running = False
        logger.info(
            "sustainability: dur=%.1fs tokens=%d kwh=%.6f kgCO2e=%.6f",
            est.duration_s,
            est.token_estimate,
            est.kwh_estimate,
            est.kg_co2e,
        )
        return est

    @staticmethod
    def estimate(tokens: int, duration_s: float = 0.0) -> CarbonEstimate:
        """无状态快速估算（不需要 start/stop）。"""
        probe = SustainabilityProbe()
        probe._start = time.time() - duration_s
        probe._running = True
        return probe.stop(token_estimate=tokens)


# ---- 进程内环形缓冲：收集每次运行的可持续度量，供 dashboard 聚合 --------
_MAX_SAMPLES = 500
_samples: "deque[CarbonEstimate]" = deque(maxlen=_MAX_SAMPLES)
_lock = threading.Lock()


def record(estimate: CarbonEstimate) -> None:
    """把一次运行度量写入环形缓冲（线程安全，失败静默）。"""
    try:
        with _lock:
            _samples.append(estimate)
    except Exception:  # noqa: BLE001
        pass


def aggregate() -> dict:
    """聚合最近窗口的可持续度量（kWh、kgCO2e、时长、token 求和 + 均值）。"""
    with _lock:
        samples = list(_samples)
    if not samples:
        return {
            "count": 0,
            "total_kwh": 0.0,
            "total_kg_co2e": 0.0,
            "total_duration_s": 0.0,
            "total_tokens": 0,
            "grid_carbon_intensity": SustainabilityProbe()._carbon_intensity,
            "supported": True,
        }
    return {
        "count": len(samples),
        "total_kwh": round(sum(s.kwh_estimate for s in samples), 6),
        "total_kg_co2e": round(sum(s.kg_co2e for s in samples), 6),
        "total_duration_s": round(sum(s.duration_s for s in samples), 2),
        "total_tokens": sum(s.token_estimate for s in samples),
        "grid_carbon_intensity": samples[-1].grid_carbon_intensity,
        "supported": True,
    }


__all__ = ["SustainabilityProbe", "CarbonEstimate", "record", "aggregate"]
