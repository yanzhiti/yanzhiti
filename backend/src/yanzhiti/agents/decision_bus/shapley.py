# -*- coding: utf-8 -*-
"""Shapley归因 — 团队协作后的收益分配.

驱动来源：R1 NeurIPS 2025 Shapley-Coop + R1 ICLR 2026 AEX
核心问题：多个Bidder协作完成一个任务后，如何分配收益？
解决方案：Shapley值 — 边际贡献的公平分配

当前实现为简化版：基于bidder对任务成功的边际贡献.
"""

from __future__ import annotations

import logging
from itertools import combinations

logger = logging.getLogger(__name__)


class ShapleyAttributor:
    """Shapley值归因 — 团队协作收益分配.

    使用场景：
    1. 多个Bidder协作完成一个复杂任务
    2. 需要公平分配收益
    3. 鼓励bidder做出真实贡献

    简化实现：基于顺序边际贡献的蒙特卡洛采样.
    """

    def __init__(self, sample_count: int = 100):
        self._sample_count = sample_count

    def attribute(
        self,
        bidder_ids: list[str],
        coalition_value_fn: callable,
    ) -> dict[str, float]:
        """计算各bidder的Shapley值.

        Args:
            bidder_ids: 参与协作的bidder列表
            coalition_value_fn: 函数，接受bidder_id子集，返回该联盟的价值

        Returns:
            {bidder_id: shapley_value} 字典
        """
        if not bidder_ids:
            return {}

        if len(bidder_ids) == 1:
            return {bidder_ids[0]: coalition_value_fn(bidder_ids)}

        # 精确计算（小规模）
        if len(bidder_ids) <= 5:
            return self._exact_shapley(bidder_ids, coalition_value_fn)

        # 蒙特卡洛采样（大规模）
        return self._monte_carlo_shapley(bidder_ids, coalition_value_fn)

    def _exact_shapley(
        self,
        bidder_ids: list[str],
        coalition_value_fn: callable,
    ) -> dict[str, float]:
        """精确Shapley值计算 — 遍历所有排列."""
        import math
        n = len(bidder_ids)
        shapley_values = {bidder_id: 0.0 for bidder_id in bidder_ids}

        # 遍历所有子集
        for size in range(n):
            for coalition in combinations(bidder_ids, size):
                coalition_set = set(coalition)
                coalition_value = coalition_value_fn(list(coalition))

                for bidder_id in bidder_ids:
                    if bidder_id in coalition_set:
                        continue
                    marginal = coalition_value_fn(list(coalition) + [bidder_id]) - coalition_value
                    # Shapley权重
                    weight = math.factorial(size) * math.factorial(n - size - 1) / math.factorial(n)
                    shapley_values[bidder_id] += weight * marginal

        return shapley_values

    def _monte_carlo_shapley(
        self,
        bidder_ids: list[str],
        coalition_value_fn: callable,
    ) -> dict[str, float]:
        """蒙特卡洛Shapley值 — 随机采样排列."""
        import random
        shapley_values = {bidder_id: 0.0 for bidder_id in bidder_ids}

        for _ in range(self._sample_count):
            perm = list(bidder_ids)
            random.shuffle(perm)
            prev_value = 0.0

            for i, bidder_id in enumerate(perm):
                current_value = coalition_value_fn(perm[: i + 1])
                marginal = current_value - prev_value
                shapley_values[bidder_id] += marginal
                prev_value = current_value

        # 取平均
        for bidder_id in shapley_values:
            shapley_values[bidder_id] /= self._sample_count

        return shapley_values
