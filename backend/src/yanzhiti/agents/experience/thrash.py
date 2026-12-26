# -*- coding: utf-8 -*-
"""ThrashMonitor —— ① 抖动告警的重新基线化（判据从「绝对版本数」改为「窗口内增速」）.

**旧判据为什么失效**：``version_peaks[task] > 30`` 是一个**单调不减**的量。
系统活得越久、真实学到越多，它就越大——哪怕完全健康。用它告警，等价于
给「系统运行了多久」报警，而不是给「系统在抖动」报警。第 4 版之前的 soak 正是
陷入这个困境：不抖动的任务迟早撞线（假警），真抖动的任务在早期又撞不到（漏报）。

**新判据 = 窗口内版本增速（churn rate）**：

    在任意宽度 ``window`` 的滑动窗口内，版本号最多增长了多少。

它衡量"短时间内的反复改写"，与运行时长无关，因而是**平稳**的统计量。

**阈值怎么来的（实测，不是拍脑袋）**——10000 轮 soak、5 个种子、每次从校验过的
空状态起跑，同一份非稳态环境：

    乐观闸门（抖动）      churn_200 = 40      绝对峰值 101–361
    证据+退避闸门（健康） churn_200 = 5       绝对峰值   9–27

两者间隔 **8 倍**，中间是宽阔的空白带。取几何中点偏保守 → ``churn_warn = 15``：
健康侧留 3× 余量，抖动侧留 2.7× 余量。

**绝对峰值降级为次要信号**：它随运行时长增长（退避封顶后重试又变成缓慢线性），
所以只能当"安全网"，且**必须按运行时长缩放**——``peak_warn`` 的默认值是按
10000 轮标定的（健康侧 27 → 取 3× ≈ 80）。跑更长的时间请同比放大，或干脆
只看 churn。

设计对照（借鉴 Agent Lightning）：它按 ``rollout_id`` 归组、组内相对比较——
本模块同样是「**窗口内相对**」而不是「全局绝对」，是同一思想在监控层的对应物。
"""

from __future__ import annotations

from collections import deque
from typing import Dict, Optional

# 默认阈值（10000 轮 soak / 5 种子标定，见模块 docstring）
DEFAULT_WINDOW = 200
DEFAULT_CHURN_WARN = 15
DEFAULT_PEAK_WARN = 80


class ThrashMonitor:
    """Sliding-window churn monitor for per-task pseudo-program versions.

    Usage::

        mon = ThrashMonitor()
        verdict = mon.observe(task="search", round_n=1002, version=7)
        if verdict["thrash"]:
            alert(...)
    """

    def __init__(
        self,
        window: int = DEFAULT_WINDOW,
        churn_warn: int = DEFAULT_CHURN_WARN,
        peak_warn: int = DEFAULT_PEAK_WARN,
    ) -> None:
        self.window = max(2, int(window))
        self.churn_warn = max(1, int(churn_warn))
        self.peak_warn = max(1, int(peak_warn))
        # task -> deque[(round, version)]，已按轮次升序、且窗口外的已弹出
        self._hist: Dict[str, deque] = {}
        self._peaks: Dict[str, int] = {}
        self._churn_peaks: Dict[str, int] = {}

    # ── 核心 ────────────────────────────────────────────────────────────
    def observe(self, task: str, round_n: int, version: int) -> dict:
        """Record one observation and return the current verdict for ``task``.

        Returns ``{task, round, version, churn, peak, thrash, reason}``.
        ``churn`` = 当前窗口内版本号的增长量（单调递增，故 = 窗口末 - 窗口首）。
        """
        task = str(task or "")
        try:
            round_n = int(round_n)
            version = int(version)
        except Exception:
            return {
                "task": task, "round": round_n, "version": version,
                "churn": 0, "peak": 0, "thrash": False, "reason": "invalid input",
            }

        hist = self._hist.setdefault(task, deque())
        hist.append((round_n, version))
        # 弹出窗口外的旧样本（保留至少 2 个，否则算不出增量）
        while len(hist) > 2 and round_n - hist[0][0] > self.window:
            hist.popleft()

        churn = hist[-1][1] - hist[0][1]
        peak = max(self._peaks.get(task, 0), version)
        self._peaks[task] = peak
        self._churn_peaks[task] = max(self._churn_peaks.get(task, 0), churn)

        thrash = False
        reason = ""
        if churn > self.churn_warn:
            thrash = True
            reason = (
                f"窗口内版本增速 {churn} > 抖动阈值 {self.churn_warn}"
                f"（{self.window} 轮内改写 {churn} 次）"
            )
        elif peak > self.peak_warn:
            thrash = True
            reason = (
                f"绝对版本峰值 {peak} > 安全网阈值 {self.peak_warn}"
                f"（该阈值随运行时长缩放，仅作兜底）"
            )
        return {
            "task": task, "round": round_n, "version": version,
            "churn": churn, "peak": peak, "thrash": thrash, "reason": reason,
        }

    # ── 查询/汇总 ───────────────────────────────────────────────────────
    def churn_peak(self, task: str = "") -> int:
        """某任务（或全部任务的最大）的历史最大窗口增速。"""
        if task:
            return self._churn_peaks.get(task, 0)
        return max(self._churn_peaks.values()) if self._churn_peaks else 0

    def version_peak(self, task: str = "") -> int:
        if task:
            return self._peaks.get(task, 0)
        return max(self._peaks.values()) if self._peaks else 0

    def summary(self) -> dict:
        return {
            "window": self.window,
            "churn_warn": self.churn_warn,
            "peak_warn": self.peak_warn,
            "churn_peaks": dict(self._churn_peaks),
            "version_peaks": dict(self._peaks),
            "thrash": any(v > self.churn_warn for v in self._churn_peaks.values())
            or any(v > self.peak_warn for v in self._peaks.values()),
        }

    def reset(self) -> None:
        self._hist.clear()
        self._peaks.clear()
        self._churn_peaks.clear()


def churn_from_series(series, window: int = DEFAULT_WINDOW) -> int:
    """离线计算：给定 ``[(round, version)]`` 序列，返回最大窗口内增速。

    供离线分析/回放使用（soak 的 metrics.jsonl 事后分析走这条路径）。
    """
    pts = sorted(series or [], key=lambda s: s[0])
    if len(pts) < 2:
        return 0
    rounds = [p[0] for p in pts]
    vers = [p[1] for p in pts]
    best = 0
    j = 0
    for i in range(len(pts)):
        while j + 1 < len(pts) and rounds[j + 1] - rounds[i] <= window:
            j += 1
        best = max(best, vers[j] - vers[i])
        if j == i:
            j += 1
    return best
