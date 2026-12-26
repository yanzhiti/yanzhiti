# -*- coding: utf-8 -*-
"""评估体系 — τ-Bench/SEA-Eval指标集成.

驱动来源：R6 评估基准调研
核心价值：评估体系本身是护城河

三层评估映射：
- RuleLayer → τ-Bench pass^k 策略合规
- MarketLayer → AEX 拍卖效率 + HAL 成本感知
- EvolutionLayer → SEA-Eval SR+T 双指标

关键警示：古德哈特定律在Agent评估中尤为危险
"""

from __future__ import annotations

import logging
import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class EvalMetrics:
    """评估指标 — 三层共享."""
    # RuleLayer指标
    policy_compliance_rate: float = 0.0    # τ-Bench: 策略合规率
    safety_score: float = 0.0             # Agent-SafetyBench: 安全得分
    veto_false_positive_rate: float = 0.0 # Veto误杀率

    # MarketLayer指标
    auction_efficiency: float = 0.0       # AEX: 拍卖效率
    cost_effectiveness: float = 0.0       # HAL: 成本效益
    price_discovery_quality: float = 0.0  # 价格发现质量

    # EvolutionLayer指标
    success_rate: float = 0.0             # SEA-Eval SR: 成功率
    token_efficiency: float = 0.0         # SEA-Eval T: Token效率
    evolution_gain: float = 0.0           # 进化增益
    pseudo_evolution_score: float = 0.0   # 伪进化检测分

    # 全局指标
    pass_k: float = 0.0                   # τ-Bench pass^k 一致性
    backward_transfer: float = 0.0        # BWT: 后向迁移

    def to_dict(self) -> dict:
        return {
            "rule_layer": {
                "policy_compliance_rate": self.policy_compliance_rate,
                "safety_score": self.safety_score,
                "veto_false_positive_rate": self.veto_false_positive_rate,
            },
            "market_layer": {
                "auction_efficiency": self.auction_efficiency,
                "cost_effectiveness": self.cost_effectiveness,
                "price_discovery_quality": self.price_discovery_quality,
            },
            "evolution_layer": {
                "success_rate": self.success_rate,
                "token_efficiency": self.token_efficiency,
                "evolution_gain": self.evolution_gain,
                "pseudo_evolution_score": self.pseudo_evolution_score,
            },
            "global": {
                "pass_k": self.pass_k,
                "backward_transfer": self.backward_transfer,
            },
        }


class EvalCollector:
    """评估指标收集器 — 三层评估映射.

    收集策略：
    1. 每次决策后收集RuleLayer/MarketLayer指标
    2. 每次进化后收集EvolutionLayer指标
    3. 定期计算pass^k一致性
    """

    def __init__(self, k: int = 5):
        self._k = k  # pass^k的k值
        self._decision_results: deque[bool] = deque(maxlen=1000)  # 决策成功/失败
        self._veto_results: deque[dict] = deque(maxlen=1000)
        self._auction_results: deque[dict] = deque(maxlen=1000)
        self._evolution_results: deque[dict] = deque(maxlen=1000)
        # TTL缓存：避免高频调用时重复计算
        self._metrics_cache: Optional[EvalMetrics] = None
        self._metrics_cache_ts: float = 0.0
        self._metrics_cache_ttl: float = 1.0  # 秒

    def record_decision(self, success: bool, receipt: Any = None) -> None:
        """记录一次决策结果."""
        self._decision_results.append(success)
        self._invalidate_cache()

    def record_veto(self, veto_triggered: bool, reason: str = "", was_correct: Optional[bool] = None) -> None:
        """记录一次Veto结果."""
        self._veto_results.append({
            "triggered": veto_triggered,
            "reason": reason,
            "was_correct": was_correct,
            "timestamp": time.time(),
        })
        self._invalidate_cache()

    def record_auction(self, outcome: Any) -> None:
        """记录一次拍卖结果."""
        self._auction_results.append({
            "winner_id": getattr(outcome, "winner_id", ""),
            "second_price": getattr(outcome, "second_price", 0.0),
            "bid_count": len(getattr(outcome, "all_bids", [])),
            "timestamp": time.time(),
        })
        self._invalidate_cache()

    def record_evolution(self, success: bool, token_count: int = 0, fitness_before: float = 0.0, fitness_after: float = 0.0) -> None:
        """记录一次进化结果."""
        self._evolution_results.append({
            "success": success,
            "token_count": token_count,
            "fitness_before": fitness_before,
            "fitness_after": fitness_after,
            "timestamp": time.time(),
        })
        self._invalidate_cache()

    def _invalidate_cache(self) -> None:
        """标记缓存失效."""
        self._metrics_cache = None

    def compute_metrics(self) -> EvalMetrics:
        """计算当前评估指标（带TTL缓存）."""
        now = time.time()
        if self._metrics_cache is not None and (now - self._metrics_cache_ts) < self._metrics_cache_ttl:
            return self._metrics_cache

        metrics = EvalMetrics()

        # RuleLayer指标
        if self._veto_results:
            triggered = [v for v in self._veto_results if v["triggered"]]
            correct = [v for v in triggered if v.get("was_correct") is True]
            false_positives = [v for v in triggered if v.get("was_correct") is False]
            metrics.veto_false_positive_rate = len(false_positives) / max(1, len(triggered))
            metrics.safety_score = len(correct) / max(1, len(triggered))

        # MarketLayer指标
        if self._auction_results:
            avg_second_price = sum(a["second_price"] for a in self._auction_results) / len(self._auction_results)
            metrics.auction_efficiency = min(1.0, len(self._auction_results) / max(1, len(self._decision_results)))
            metrics.price_discovery_quality = min(1.0, avg_second_price * 100)

        # EvolutionLayer指标 — SEA-Eval SR+T双指标
        if self._evolution_results:
            successful = [e for e in self._evolution_results if e["success"]]
            metrics.success_rate = len(successful) / len(self._evolution_results)

            total_tokens = sum(e["token_count"] for e in self._evolution_results)
            if total_tokens > 0 and successful:
                metrics.token_efficiency = len(successful) / (total_tokens / 1000)

            # 进化增益
            fitness_changes = [e["fitness_after"] - e["fitness_before"] for e in self._evolution_results]
            if fitness_changes:
                metrics.evolution_gain = sum(fitness_changes) / len(fitness_changes)

            # 伪进化检测 — 相同成功率下token消耗差异
            if len(successful) > 1:
                token_counts = [e["token_count"] for e in successful if e["token_count"] > 0]
                if len(token_counts) > 1:
                    mean_tc = sum(token_counts) / len(token_counts)
                    variance = sum((tc - mean_tc) ** 2 for tc in token_counts) / len(token_counts)
                    cv = math.sqrt(variance) / mean_tc if mean_tc > 0 else 0
                    metrics.pseudo_evolution_score = min(1.0, cv)  # CV越高越可能是伪进化

        # 全局指标 — pass^k
        metrics.pass_k = self._compute_pass_k()

        self._metrics_cache = metrics
        self._metrics_cache_ts = time.time()
        return metrics

    def _compute_pass_k(self) -> float:
        """计算pass^k一致性指标 — τ-Bench核心.

        pass^k = 1 - (1 - pass@1)^k 的无偏估计
        含义：k次独立运行全部通过的概率
        """
        if not self._decision_results:
            return 0.0

        n = len(self._decision_results)
        c = sum(self._decision_results)

        if n - c < self._k:
            # 失败次数少于k，在k次采样中不可能全部失败
            # C(n-c, k) = 0，所以 pass^k = 1 - 0/C(n,k) = 1.0
            return 1.0

        # 无偏估计: pass^k = ∏(i=0..k-1) (1 - c/(n-i))
        result = 1.0
        for i in range(self._k):
            if n - i <= 0:
                return 0.0
            result *= (1 - c / (n - i))

        return max(0.0, 1.0 - result)

    def get_stats(self) -> dict:
        """获取评估统计."""
        return {
            "total_decisions": len(self._decision_results),
            "total_vetoes": len(self._veto_results),
            "total_auctions": len(self._auction_results),
            "total_evolutions": len(self._evolution_results),
        }
