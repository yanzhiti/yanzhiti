# -*- coding: utf-8 -*-
"""S3: AdaptiveContextConfig — 模型成本感知压缩触发

根据模型成本动态调整compress_context()的触发阈值：
- 便宜模型(cost < $0.5/Mtoken)：阈值0.95，减少不必要的压缩
- 中等模型($0.5-5.0/Mtoken)：默认0.8
- 贵模型(cost > $5.0/Mtoken)：阈值0.7，更早压缩节省成本

增强现有ContextConfig，不重写。
"""
from __future__ import annotations

from ..agent._config import ContextConfig


class AdaptiveContextConfig(ContextConfig):
    """根据模型成本动态调整压缩触发阈值。

    继承ContextConfig所有字段，新增成本感知触发逻辑。
    """

    cheap_model_threshold: float = 0.95
    """便宜模型的触发阈值（更高=更少压缩）"""

    expensive_model_threshold: float = 0.7
    """贵模型的触发阈值（更低=更早压缩）"""

    def get_trigger_ratio(self, cost_per_mtoken: float | None = None) -> float:
        """根据模型成本返回动态触发阈值。

        Args:
            cost_per_mtoken: 每百万token成本(美元)。
                None时返回默认trigger_ratio。

        Returns:
            动态调整后的触发阈值。
        """
        if cost_per_mtoken is None:
            return self.trigger_ratio

        if cost_per_mtoken < 0.5:
            return self.cheap_model_threshold
        elif cost_per_mtoken > 5.0:
            return self.expensive_model_threshold
        else:
            return self.trigger_ratio