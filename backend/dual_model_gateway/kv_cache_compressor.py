"""
KVCacheCompressor - KV缓存压缩器

灵感来源: FlashAccel论文 + KIVI/GearKV等KV缓存压缩研究
支持三种压缩策略:
1. 量化(Quantization): float32→float16/int8
2. 剪枝(Pruning): 基于注意力权重移除低重要性token
3. 合并(Merge): 相邻相似token的KV合并

设计原则:
- 无状态压缩器：每次调用独立，统计信息累积
- 压缩/解压对称：quantize↔dequantize
- 统计追踪：压缩次数、原始/压缩字节数、平均压缩率
"""

import struct
import numpy as np
import logging
import os
from typing import Optional

logger = logging.getLogger("yzt.dual_model_gateway.kv_cache_compressor")

_ROUTER = None
_BUDGET = None


def _pressure_router_ready() -> bool:
    """Lazily check the evolved KV-cache pressure router once (cheap hot path)."""
    global _ROUTER
    if _ROUTER is None:
        try:
            from auto_evolve.engine import feature_registry
            _ROUTER = feature_registry.get_feature("kv_cache_pressure_router") is not None
        except Exception:  # noqa: BLE001
            _ROUTER = False
    return bool(_ROUTER)


def _budget_planner_ready() -> bool:
    """Lazily check the evolved KV-cache budget planner once (cheap hot path)."""
    global _BUDGET
    if _BUDGET is None:
        try:
            from auto_evolve.engine import feature_registry
            _BUDGET = feature_registry.get_feature("kv_cache_budget_planner") is not None
        except Exception:  # noqa: BLE001
            _BUDGET = False
    return bool(_BUDGET)


class KVCacheCompressor:
    """KV缓存压缩器

    提供量化、剪枝、合并三种压缩策略，
    并追踪压缩统计信息。
    """

    SUPPORTED_DTYPES = {"float16", "int8"}

    def __init__(self):
        self._total_compressions = 0
        self._total_original_bytes = 0
        self._total_compressed_bytes = 0

    # ─── 量化(Quantization) ───

    def quantize(self, data: bytes, target_dtype: str = "float16") -> bytes:
        """将float32 KV缓存量化为目标精度

        Args:
            data: 原始float32字节数据
            target_dtype: 目标精度 ("float16" 或 "int8")

        Returns:
            量化后的字节数据

        Raises:
            ValueError: 不支持的target_dtype
        """
        if not data:
            return b""

        if target_dtype not in self.SUPPORTED_DTYPES:
            raise ValueError(
                f"Unsupported target_dtype: {target_dtype}. "
                f"Supported: {self.SUPPORTED_DTYPES}"
            )

        # 解包float32
        n_floats = len(data) // 4
        values = np.frombuffer(data, dtype=np.float32).copy()

        if target_dtype == "float16":
            compressed = values.astype(np.float16).tobytes()
        elif target_dtype == "int8":
            # int8量化: 将[-1,1]范围映射到[-127,127]
            # 先clip到[-1,1]，再缩放
            clipped = np.clip(values, -1.0, 1.0)
            scaled = (clipped * 127).astype(np.int8)
            compressed = scaled.tobytes()

        # 更新统计
        self._total_compressions += 1
        self._total_original_bytes += len(data)
        self._total_compressed_bytes += len(compressed)

        return compressed

    def dequantize(self, data: bytes, source_dtype: str = "float16") -> bytes:
        """将量化数据解压回float32

        Args:
            data: 量化后的字节数据
            source_dtype: 量化时的目标精度

        Returns:
            解压后的float32字节数据
        """
        if not data:
            return b""

        if source_dtype == "float16":
            values = np.frombuffer(data, dtype=np.float16).astype(np.float32)
        elif source_dtype == "int8":
            # int8解量化: 从[-127,127]映射回[-1,1]
            int_values = np.frombuffer(data, dtype=np.int8).astype(np.float32)
            values = int_values / 127.0
        else:
            raise ValueError(
                f"Unsupported source_dtype: {source_dtype}. "
                f"Supported: {self.SUPPORTED_DTYPES}"
            )

        return values.tobytes()

    # ─── 剪枝(Pruning) ───

    def prune(
        self,
        kv_data: bytes,
        attention_weights: list[float],
        token_size: int = 4,
        prune_ratio: float = 0.5,
    ) -> bytes:
        """基于注意力权重的token剪枝

        移除注意力权重最低的token对应的KV数据。

        Args:
            kv_data: KV缓存字节数据
            attention_weights: 每个token的注意力权重
            token_size: 每个token的字节大小
            prune_ratio: 剪枝比例 (0.0=不剪, 1.0=全剪)

        Returns:
            剪枝后的字节数据

        Raises:
            ValueError: token数与权重数不匹配
        """
        if not kv_data:
            return b""

        n_tokens = len(kv_data) // token_size
        if n_tokens != len(attention_weights):
            raise ValueError(
                f"Mismatch: {n_tokens} tokens in kv_data but "
                f"{len(attention_weights)} attention weights"
            )

        if self._pressure_vetoed(n_tokens, token_size):
            return kv_data

        prune_ratio = self._budget_prune_ratio(n_tokens, prune_ratio)

        if prune_ratio <= 0.0:
            return kv_data

        # 按权重排序，保留高权重token
        n_keep = max(1, int(n_tokens * (1.0 - prune_ratio)))
        # 获取权重最高的token索引
        indices_sorted = sorted(
            range(n_tokens), key=lambda i: attention_weights[i], reverse=True
        )
        keep_indices = set(sorted(indices_sorted[:n_keep]))

        # 按原始顺序保留token（保持序列顺序）
        result_parts = []
        for i in range(n_tokens):
            if i in keep_indices:
                start = i * token_size
                end = start + token_size
                result_parts.append(kv_data[start:end])

        result = b"".join(result_parts)

        # 更新统计
        self._total_compressions += 1
        self._total_original_bytes += len(kv_data)
        self._total_compressed_bytes += len(result)

        return result

    # ─── 合并(Merge) ───

    def merge(
        self,
        kv_data: bytes,
        token_size: int = 4,
        similarity_threshold: float = 0.05,
    ) -> bytes:
        """合并相邻相似token

        将相似度高于阈值的相邻token合并为均值token。

        Args:
            kv_data: KV缓存字节数据
            token_size: 每个token的字节大小
            similarity_threshold: 相似度阈值 (0.0-1.0)
                相对差异小于此值的相邻token将被合并

        Returns:
            合并后的字节数据
        """
        if not kv_data:
            return b""

        n_tokens = len(kv_data) // token_size
        if n_tokens <= 1:
            return kv_data

        # 解包token值
        n_floats = token_size // 4
        values = np.frombuffer(kv_data, dtype=np.float32).copy()
        tokens = values.reshape(n_tokens, n_floats)

        # 合并相邻相似token
        merged = [tokens[0]]
        for i in range(1, n_tokens):
            prev = merged[-1]
            curr = tokens[i]

            # 计算相对差异
            diff = np.abs(curr - prev)
            magnitude = np.maximum(np.abs(prev), np.abs(curr))
            # 避免除以0：magnitude为0时，diff也为0→相似
            relative_diff = np.where(magnitude > 0, diff / magnitude, 0.0)
            avg_diff = float(np.mean(relative_diff))

            if avg_diff < similarity_threshold:
                # 合并：取均值
                merged[-1] = (prev + curr) / 2.0
            else:
                merged.append(curr)

        # 重新打包
        result = np.array(merged, dtype=np.float32).tobytes()

        # 更新统计
        if len(result) < len(kv_data):
            self._total_compressions += 1
            self._total_original_bytes += len(kv_data)
            self._total_compressed_bytes += len(result)

        return result

    # ─── 压力路由（进化能力接线） ───

    def plan_pressure(self, requests: list, cache_budget_tokens: int,
                      model_limits: dict) -> Optional[dict]:
        """调用进化能力 kv_cache_pressure_router 做确定性压力路由评估。"""
        if os.environ.get("YZT_KV_PRESSURE_ROUTER", "1").strip().lower() in ("0", "false", "no"):
            return None
        router = _pressure_router_ready()
        if not router:
            return None
        try:
            from auto_evolve.engine import feature_registry
            return feature_registry.call("kv_cache_pressure_router",
                                         requests, cache_budget_tokens, model_limits or {})
        except Exception as exc:  # noqa: BLE001
            logger.debug("[KVCacheCompressor] pressure router skipped: %s", exc)
            return None

    def _pressure_vetoed(self, n_tokens: int, token_size: int) -> bool:
        """剪枝前用压力路由预判；超模型上限时拒绝压缩，异常时降级为不拦截。"""
        budget = max(1, n_tokens * token_size)
        plan = self.plan_pressure(
            [{"id": "prune", "context_tokens": n_tokens, "cache_tokens": n_tokens}],
            budget, {"default": max(budget * 2, n_tokens)},
        )
        if not isinstance(plan, dict):
            return False
        decisions = plan.get("decisions") or []
        if decisions and isinstance(decisions[0], dict):
            return decisions[0].get("action") == "reject"
        return False

    def plan_budget(self, segments: list, token_budget: int,
                    strategy: str = "balanced") -> Optional[dict]:
        """调用进化能力 kv_cache_budget_planner 做片段级 token 预算分配。"""
        if os.environ.get("YZT_KV_BUDGET_PLANNER", "1").strip().lower() in ("0", "false", "no"):
            return None
        if not _budget_planner_ready():
            return None
        try:
            from auto_evolve.engine import feature_registry
            return feature_registry.call("kv_cache_budget_planner",
                                         segments, token_budget, strategy)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[KVCacheCompressor] budget planner skipped: %s", exc)
            return None

    def _budget_prune_ratio(self, n_tokens: int, prune_ratio: float) -> float:
        """按预算方案校正剪枝比例；异常/缺失时保持原比例，不影响主路径。"""
        try:
            target = max(1, int(round(n_tokens * (1.0 - float(prune_ratio)))))
            plan = self.plan_budget(
                [{"id": "kv", "tokens": n_tokens, "priority": 1.0, "recency": 1.0}],
                target)
            if isinstance(plan, dict) and plan.get("decisions"):
                keep = int(plan["decisions"][0].get("keep_tokens") or n_tokens)
                if 0 < keep <= n_tokens:
                    return min(1.0, max(0.0, 1.0 - keep / float(n_tokens)))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[KVCacheCompressor] budget ratio skipped: %s", exc)
        return prune_ratio

    # ─── 统计 ───

    def get_stats(self) -> dict:
        """获取压缩统计信息

        Returns:
            包含压缩统计的字典:
            - total_compressions: 总压缩次数
            - total_original_bytes: 原始总字节数
            - total_compressed_bytes: 压缩后总字节数
            - avg_compression_ratio: 平均压缩率 (compressed/original)
        """
        ratio = 0.0
        if self._total_original_bytes > 0:
            ratio = self._total_compressed_bytes / self._total_original_bytes

        return {
            "total_compressions": self._total_compressions,
            "total_original_bytes": self._total_original_bytes,
            "total_compressed_bytes": self._total_compressed_bytes,
            "avg_compression_ratio": ratio,
        }

    def reset_stats(self):
        """重置压缩统计"""
        self._total_compressions = 0
        self._total_original_bytes = 0
        self._total_compressed_bytes = 0