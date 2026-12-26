# -*- coding: utf-8 -*-
"""UCB1 策略老虎机 —— 按「真实采纳率」分配改进策略的探索预算。

思想来源（2026-12-13 论文学习落地）：
- AIDE² (arXiv:2609.26457, Weco)：85 号程序在起草阶段给模型多种改法
  （保守地改 / 大幅重写 / 组合已有解法），并用 UCB1 在策略类之间分配
  尝试次数——既看各类历史表现，也给试得少的类优先权；另有按既有最好
  成绩的随机抽取。0 号（固定选最高分分支）则把绝大多数解法都困在最早
  一份草稿的分支上，有潜力的思路第一稿分低就永远等不到机会。

对应本系统的痛点：提案/执行 hint 的「改法类别」完全由 LLM 自由发挥，
没有任何统计分配——同一类保守小改可以被反复选中（哪怕从没被采纳过），
而大幅重写/组合复用从未被探索。本模块把改法类别显式化为 4 个臂，
用 UCB1 选择、以「真实采纳且有实质产出」为 reward 更新，并持久化。

reward 口径（诚实性）：1.0 = 本轮 adopted=True 且动作有实质产出；
0.0 = 未采纳 / no-op / 被拒。与 rsi_loop 的 _corrected_adopted_value
账面诚实性修正同源，不使用 LLM 自报的 should_adopt。
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from typing import Any, Dict, Optional

logger = logging.getLogger("yzt.engine.strategy_bandit")

#: 改法类别臂（对齐 AIDE² §3.5 的策略空间，映射到本系统 hint 语言）
STRATEGIES: Dict[str, str] = {
    "conservative_edit": "最小切片小改：≤20 行 diff、不动公开签名、圈复杂度不增",
    "focused_refactor": "聚焦重构：重排/提取函数内部逻辑，行为面与签名不变",
    "large_rewrite": "大幅重写：重写目标函数/模块的实现，换思路而非修补",
    "combine_existing": "组合已有：复用仓库内已验证的解法/模式拼接新方案",
}

#: UCB1 探测系数（√2 为标准值）
_UCB_C = 1.4142135623730951

#: 采纳率低于该值且尝试次数足够的臂会被 hint 降权提示（仅提示，不硬拦）
_LOW_WIN_RATE = 0.05


class StrategyBandit:
    """UCB1 多臂老虎机，状态持久化到 strategy_bandit.json。"""

    def __init__(self, data_dir: str = "") -> None:
        self._data_dir = data_dir or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "data"
        )
        self._path = os.path.join(self._data_dir, "strategy_bandit.json")
        self._state: Dict[str, Any] = self._load()
        # 选择序号：即使同一轮多次 select（多个提案）也能轮转未试过的臂
        self._select_seq: int = int(self._state.get("total", 0))

    # ------------------------------------------------------------------
    # 选择（UCB1）
    # ------------------------------------------------------------------

    def select(self) -> str:
        """UCB1 选择一个改法类别。未试过的臂无限优先（按总轮次轮转，
        避免首轮多个提案重复拿到同一臂）。"""
        arms = self._state["arms"]
        unseen = [s for s in STRATEGIES if arms.get(s, {}).get("n", 0) == 0]
        if unseen:
            self._select_seq += 1
            idx = (self._select_seq - 1) % len(unseen)
            return unseen[idx]
        total = sum(arms[s]["n"] for s in STRATEGIES if s in arms)
        total = max(1, total)
        best, best_score = "", float("-inf")
        for name in STRATEGIES:
            arm = arms.get(name) or {"n": 0, "wins": 0}
            n = max(1, arm["n"])
            mean = arm["wins"] / n
            score = mean + _UCB_C * math.sqrt(math.log(total) / n)
            if score > best_score:
                best, best_score = name, score
        return best or "conservative_edit"

    # ------------------------------------------------------------------
    # 结算（reward = 真实采纳且有实质产出）
    # ------------------------------------------------------------------

    def record(self, strategy: str, reward: float,
               round_num: int = 0, target: str = "") -> None:
        """记录一次结果并持久化。未知臂忽略（LLM 没跟 hint 走时不记账）。"""
        if strategy not in STRATEGIES:
            return
        arms = self._state["arms"]
        arm = arms.setdefault(strategy, {"n": 0, "wins": 0})
        arm["n"] += 1
        if reward:
            arm["wins"] += 1
        self._state["total"] = self._state.get("total", 0) + 1
        self._state["last_update"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        history = self._state.setdefault("history", [])
        history.append({
            "ts": self._state["last_update"],
            "round": round_num, "strategy": strategy,
            "reward": 1 if reward else 0, "target": target[:80],
        })
        # history 只保留最近 200 条（防膨胀）
        if len(history) > 200:
            self._state["history"] = history[-200:]
        self._save()

    # ------------------------------------------------------------------
    # hint 注入（生产消费点：generate_evolution_actions 的 execution_feedback）
    # ------------------------------------------------------------------

    def as_hint(self, strategy: str) -> str:
        """把选中的改法类别转成注入 LLM 的提示文案。"""
        desc = STRATEGIES.get(strategy, "")
        if not desc:
            return ""
        stats = self.stats()
        arm = stats.get(strategy, {})
        n, wins = arm.get("n", 0), arm.get("wins", 0)
        if n > 0:
            rate = wins / n
            basis = f"历史采纳率 {wins}/{n}"
            if rate < _LOW_WIN_RATE and n >= 5:
                basis += "（该类采纳率很低，本次为 UCB1 探索性再试，若连续无效请换类）"
        else:
            basis = "该类尚未试过（UCB1 探索优先）"
        return (
            f"[改法策略] 本轮建议采用类别「{strategy}」：{desc}。"
            f"依据：{basis}。请在 hint 中按此类别组织改法。"
        )

    # ------------------------------------------------------------------
    # 状态
    # ------------------------------------------------------------------

    def stats(self) -> Dict[str, Any]:
        """各臂统计（供 dashboard/诊断读取）。"""
        out: Dict[str, Any] = {}
        for name in STRATEGIES:
            arm = self._state["arms"].get(name) or {"n": 0, "wins": 0}
            n = arm.get("n", 0)
            out[name] = {
                "n": n,
                "wins": arm.get("wins", 0),
                "win_rate": round(arm.get("wins", 0) / n, 4) if n else None,
            }
        out["total"] = self._state.get("total", 0)
        return out

    # ------------------------------------------------------------------
    # 持久化（tmp + os.replace 原子写）
    # ------------------------------------------------------------------

    def _load(self) -> Dict[str, Any]:
        state: Dict[str, Any] = {"total": 0, "arms": {}, "history": []}
        try:
            with open(self._path, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                state["total"] = int(loaded.get("total", 0))
                arms = loaded.get("arms")
                if isinstance(arms, dict):
                    state["arms"] = {
                        k: v for k, v in arms.items() if k in STRATEGIES
                        and isinstance(v, dict)
                    }
                history = loaded.get("history")
                if isinstance(history, list):
                    state["history"] = history[-200:]
        except FileNotFoundError:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.warning("[策略老虎机] 状态加载失败，从零开始: %s", exc)
        for name in STRATEGIES:
            state["arms"].setdefault(name, {"n": 0, "wins": 0})
        return state

    def _save(self) -> None:
        try:
            os.makedirs(self._data_dir, exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._state, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self._path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[策略老虎机] 持久化失败（忽略）: %s", exc)
