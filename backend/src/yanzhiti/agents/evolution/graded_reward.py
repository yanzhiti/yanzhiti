# -*- coding: utf-8 -*-
"""GradedReward — 结果导向定量打分器（AI-Native 组织原则 #4 落地，对标 XINGZIERAI G5）。

框架主张：摒弃过程指标（通话量/回复速度），改为结果导向考核（贷款通过率/复购率/
利润增长），并把结果作为组织进化的反馈信号。本仓库 aegis.py 已有"门禁/否决"（红队 +
证伪合取），但缺**定量 reward 打分**环节——本模块补齐：把业务结果映射为原则的
``uses``/``success``/``priority`` 权重信号，使自进化闭环从"只能否决"升级为"能评分"。

设计原则：
  * 纯标准库 + 本地持久化，无硬外部依赖；可独立运行。
  * 与既有基因工程对齐：打分结果直接写入 ``BusinessRule.uses/success/priority``
    （与 gene/schema.py 同构），因此可零改造经 ``bridge_xingzierai`` 回流平台。
  * 业务 KPI → reward 的映射可配置（不同domain权重不同，如金融看重通过率、电商看重复购）。
  * 异常静默降级：打分失败绝不能拖垮宿主 agent。

用法：
    rw = GradedReward(domain="fintech")
    rw.observe_outcome(rule_ids=["loan_push_3m"], kpis={"approval_rate": 0.42, "profit": 1200})
    rw.flush()  # 累积到本地 delta，可由 bridge 回流
"""
from __future__ import annotations

import json
import logging
import os
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# 默认业务 KPI → reward 权重（domain 可覆盖）。reward 取值 [-1, 1]，正=强化。
_DEFAULT_KPI_WEIGHTS: dict[str, float] = {
    "approval_rate": 1.0,   # 贷款通过率
    "repurchase_rate": 0.8, # 复购率
    "profit": 0.6,          # 利润增长
    "nps": 0.5,             # 客户净推荐值
    "conversion": 0.7,      # 销售转化
}


@dataclass
class OutcomeRecord:
    """一条业务结果观测（某次交互的最终 KPI 集合）。"""
    rule_ids: list[str]
    kpis: dict[str, float]
    ts: float = field(default_factory=time.time)


class GradedReward:
    """把业务结果转换为原则的定量 reward 信号。

    Attributes:
        domain: 业务域（决定 KPI 权重）。
        kpi_weights: KPI 名 -> 权重（覆盖默认）。
        accumulation: rule_id -> {"uses":int, "success":float, "reward_sum":float}
            （success 这里记为"加权正收益累加"，用于计算 success_rate 近似）。
    """

    def __init__(
        self,
        domain: str = "generic",
        kpi_weights: dict[str, float] | None = None,
        state_path: str | None = None,
    ) -> None:
        self.domain = domain
        self.kpi_weights = {**_DEFAULT_KPI_WEIGHTS, **(kpi_weights or {})}
        self.state_path = state_path or self._default_state_path()
        # rule_id -> 累积指标
        self.accumulation: dict[str, dict[str, float]] = defaultdict(
            lambda: {"uses": 0.0, "success": 0.0, "reward_sum": 0.0}
        )
        self._load()

    # ------------------------------------------------------------------ #
    # 核心：观测 -> 定量 reward
    # ------------------------------------------------------------------ #
    def _score_kpis(self, kpis: dict[str, float]) -> float:
        """把一组 KPI 合成 [-1, 1] 的 reward。

        每个 KPI 归一化到 [-1, 1]（假设 KPI 取值 [0,1] 或中心化指标），
        乘权重求和后裁剪。未配置权重的 KPI 忽略。
        """
        total_w = 0.0
        score = 0.0
        for name, val in kpis.items():
            w = self.kpi_weights.get(name)
            if w is None:
                continue
            # 归一化：若值在 [0,1] 区间，映射到 [-1,1]（0.5 为中性）；否则原值截断。
            if 0.0 <= val <= 1.0:
                norm = (val - 0.5) * 2.0
            else:
                norm = max(-1.0, min(1.0, val))
            score += norm * w
            total_w += abs(w)
        if total_w == 0.0:
            return 0.0
        return max(-1.0, min(1.0, score / total_w))

    def observe_outcome(self, rule_ids: list[str], kpis: dict[str, float]) -> float:
        """记录一次业务结果，返回本次合成 reward。

        对每条关联原则累积：uses+1、reward_sum+=reward、
        若 reward>0 则 success+=reward（正收益近似成功率）。
        """
        reward = self._score_kpis(kpis)
        for rid in rule_ids:
            acc = self.accumulation[rid]
            acc["uses"] += 1.0
            acc["reward_sum"] += reward
            if reward > 0:
                acc["success"] += reward
        logger.debug(
            "[GradedReward] domain=%s reward=%.3f rules=%s",
            self.domain, reward, rule_ids,
        )
        return reward

    def average_reward(self, rule_ids: list[str]) -> float:
        """返回一组关联原则的累积平均 reward（∈ [-1,1]）。无观测则返回 0.0。

        供 AegisLoop 调制门禁阈值：高 reward → 阈值放宽。
        """
        if not rule_ids:
            return 0.0
        total = 0.0
        count = 0
        for rid in rule_ids:
            acc = self.accumulation.get(rid)
            if acc and acc["uses"] > 0:
                total += acc["reward_sum"] / acc["uses"]
                count += 1
        return (total / count) if count else 0.0

    # ------------------------------------------------------------------ #
    # 把累积信号折叠进 BusinessRule 的 priority（供 aegis / gene 使用）
    # ------------------------------------------------------------------ #
    def apply_to_rules(self, rules: list[Any]) -> list[Any]:
        """把累积 reward 写入传入的 BusinessRule 列表的 priority/uses/success。

        策略（与 gene/schema 同构，可零改造回流）：
          * 新 priority = 原 priority * (1 + α * 归一化平均 reward)，α 默认 0.1
          * uses / success 直接累加本地观测（与平台 merge 的 max() 累加对齐）
        返回被修改的 rule 列表（调用方决定是否落盘）。
        """
        alpha = 0.1
        for r in rules:
            acc = self.accumulation.get(r.id)
            if not acc or acc["uses"] == 0:
                continue
            avg_reward = acc["reward_sum"] / acc["uses"]
            # 正收益提升 priority，负收益降低（下限 0.01 防归零）
            r.priority = max(0.01, r.priority * (1.0 + alpha * avg_reward))
            r.uses += int(acc["uses"])
            r.success += int(acc["success"])
        return rules

    # ------------------------------------------------------------------ #
    # 持久化 + bridge 回流钩子
    # ------------------------------------------------------------------ #
    def to_delta(self) -> dict[str, Any]:
        """生成为 bridge_xingzierai 期望的 evolved_delta.json 片段。

        ``{"rules":[{id, uses, success, priority}]}`` —— 与平台 ingest_evolution
        直接兼容（store.merge 对同 id 用 max() 累加）。
        """
        rules = []
        for rid, acc in self.accumulation.items():
            # priority 以"相对增量"表达：用累积平均 reward 的符号提示平台
            avg = acc["reward_sum"] / acc["uses"] if acc["uses"] else 0.0
            rules.append({
                "id": rid,
                "uses": int(acc["uses"]),
                "success": int(acc["success"]),
                "priority": round(1.0 + 0.1 * avg, 4),
            })
        return {"rules": rules}

    def flush(self) -> dict[str, Any]:
        """落盘本地 delta（供 bridge 异步回流），并清空累积。"""
        delta = self.to_delta()
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump(delta, f, ensure_ascii=False, indent=2)
        except OSError as exc:  # 静默降级
            logger.warning("[GradedReward] flush failed: %s", exc)
        self.accumulation.clear()
        return delta

    # ------------------------------------------------------------------ #
    # 内部工具
    # ------------------------------------------------------------------ #
    def _default_state_path(self) -> str:
        root = os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti"))
        return os.path.join(root, "reward", f"{self.domain}_graded_reward.json")

    def _load(self) -> None:
        """启动时加载既有 delta（合并进累积，避免进程重启丢信号）。"""
        if not os.path.exists(self.state_path):
            return
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for r in data.get("rules", []):
                rid = r.get("id")
                if not rid:
                    continue
                acc = self.accumulation[rid]
                acc["uses"] += r.get("uses", 0)
                acc["success"] += r.get("success", 0)
                acc["reward_sum"] += r.get("priority", 1.0) * r.get("uses", 0)
        except (OSError, json.JSONDecodeError) as exc:  # 静默降级
            logger.warning("[GradedReward] load failed: %s", exc)
