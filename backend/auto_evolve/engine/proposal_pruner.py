# -*- coding: utf-8 -*-
"""提案剪枝器——在验证前移除低价值提案。

来源: Google RRSI (arXiv:2609.24972) Section 3.3
差距: 当前 _validate() 阶段缺少变更大小/成本/效用过滤
目标: 在预筛后、LLM验证前，剪枝太小/太贵/无用的变更

三维剪枝标准:
1. 变更太小（cosmetic changes）：仅docstring/注释/空行变更
2. 变更太贵（costly changes）：token消耗超过预算的提案
3. 变更无用（useless changes）：已知无效的action+target组合

RRSI论文结果: 剪枝减少30%策略Token，OOD提升4.3pt
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.proposal_pruner")


# 已知无效的action+target模式（从ErrorLedger历史提取）
# 格式: (action_prefix, target_substring)
DEFAULT_USELESS_PATTERNS: list[tuple[str, str]] = [
    ("improve_own_code", "config"),       # 配置文件不需要自改进
    ("add_logging", "test_"),             # 测试文件不需要加日志
    ("refactor", "__init__"),             # __init__不需要重构
    ("modify", ".json"),                  # JSON配置不需要代码修改
    ("improve", "conftest"),              # pytest conftest不需要自改进
]

# 表面变更关键词（仅docstring/注释/格式变更）
COSMETIC_KEYWORDS: list[str] = [
    "docstring", "注释", "comment", "格式化", "format",
    "空行", "blank line", "typo", "拼写", "whitespace",
    "indentation", "缩进", "naming", "命名规范",
    "import order", "导入排序",
]


@dataclass
class PrunerConfig:
    """剪枝器配置。"""

    max_cost_ratio: float = 0.3        # 单个提案最大token占比
    min_confidence: float = 0.1        # 最低置信度
    enable_cosmetic_prune: bool = True  # 是否启用表面变更剪枝
    enable_cost_prune: bool = True      # 是否启用成本剪枝
    enable_useless_prune: bool = True   # 是否启用无效模式剪枝
    useless_patterns: list[tuple[str, str]] = field(
        default_factory=lambda: list(DEFAULT_USELESS_PATTERNS)
    )


class ProposalPruner:
    """提案剪枝器——在验证前移除低价值提案。

    在 _prefilter_proposals() 后、规则验证前插入，
    减少进入 LLM 验证的提案数量，节省 token 消耗。

    使用方式:
        pruner = ProposalPruner()
        kept = pruner.prune(
            proposals=filtered_proposals,
            budget_remaining=1000,
            ineffective_pairs={("improve_own_code", "config")},
        )
        # kept 为保留的高质量提案
    """

    def __init__(self, config: Optional[PrunerConfig] = None) -> None:
        self._config = config or PrunerConfig()
        self._pruned_stats: dict[str, int] = {
            "too_small": 0,
            "too_costly": 0,
            "useless": 0,
            "total_input": 0,
            "total_kept": 0,
        }
        self._pruned_log: list[dict] = []  # 审计日志

    def prune(
        self,
        proposals: list[dict],
        budget_remaining: int = 0,
        ineffective_pairs: Optional[set[tuple[str, str]]] = None,
    ) -> list[dict]:
        """剪枝低价值提案，返回保留的提案列表。

        Args:
            proposals: 待剪枝的提案列表
            budget_remaining: 剩余token预算（0表示不限制）
            ineffective_pairs: 已知无效的(action, target)组合

        Returns:
            保留的高质量提案列表
        """
        if not proposals:
            return proposals

        self._pruned_stats["total_input"] += len(proposals)
        kept: list[dict] = []
        ineffective = ineffective_pairs or set()

        for p in proposals:
            try:
                reason = self._evaluate(p, budget_remaining, ineffective)
            except Exception:
                reason = "evaluation_error"
            
            if reason:
                self._pruned_stats[reason] = self._pruned_stats.get(reason, 0) + 1
                # 标记剪枝原因（不删除，供审计）
                p["_prune_reason"] = reason
                self._pruned_log.append({
                    "target": p.get("target", ""),
                    "action": p.get("evolution_hint", {}).get("action", ""),
                    "reason": reason,
                    "confidence": p.get("confidence", 0.0),
                })
                logger.debug(
                    "提案被剪枝: target=%s action=%s reason=%s",
                    p.get("target", ""), p.get("evolution_hint", {}).get("action", ""),
                    reason,
                )
            else:
                kept.append(p)

        self._pruned_stats["total_kept"] += len(kept)
        pruned_count = len(proposals) - len(kept)
        if pruned_count > 0:
            logger.info(
                "提案剪枝: 输入=%d 保留=%d 剪枝=%d (%.0f%%)",
                len(proposals), len(kept), pruned_count,
                pruned_count / len(proposals) * 100 if proposals else 0,
            )

        return kept

    def _evaluate(
        self,
        proposal: dict,
        budget_remaining: int,
        ineffective_pairs: set[tuple[str, str]],
    ) -> Optional[str]:
        """评估单个提案，返回剪枝原因或None（保留）。

        Returns:
            剪枝原因字符串，或None表示保留
        """
        target = proposal.get("target", "")
        hint = proposal.get("evolution_hint", {})
        action = hint.get("action", "")
        remedy = proposal.get("remedy", "")

        # 1. 变更太小检测（表面变更）
        if self._config.enable_cosmetic_prune and self._is_cosmetic(remedy, target):
            return "too_small"

        # 2. 置信度过低
        confidence = proposal.get("confidence", 0.0)
        if confidence < self._config.min_confidence:
            return "too_small"

        # 3. 变更太贵检测
        if self._config.enable_cost_prune and budget_remaining > 0:
            estimated_cost = proposal.get("_estimated_tokens", 0)
            if estimated_cost > 0:
                if estimated_cost / budget_remaining > self._config.max_cost_ratio:
                    return "too_costly"

        # 4. 已知无效模式
        if self._config.enable_useless_prune:
            pair = (action, target)
            if pair in ineffective_pairs:
                return "useless"
            for pattern_action, pattern_target in self._config.useless_patterns:
                if action.startswith(pattern_action) and pattern_target in target:
                    return "useless"

        return None

    def _is_cosmetic(self, remedy: str, target: str) -> bool:
        """检测纯表面变更（仅docstring/注释/格式）。

        Args:
            remedy: 提案的remedy描述
            target: 提案的目标文件/模块

        Returns:
            True 表示是表面变更
        """
        if not remedy:
            return False
        remedy_lower = remedy.lower()
        return any(kw in remedy_lower for kw in COSMETIC_KEYWORDS)

    def register_useless_pattern(self, action_prefix: str, target_substring: str) -> None:
        """注册新的无效模式（供运行时动态添加）。

        Args:
            action_prefix: action前缀
            target_substring: target中包含的子串
        """
        pattern = (action_prefix, target_substring)
        if pattern not in self._config.useless_patterns:
            self._config.useless_patterns.append(pattern)
            logger.info("注册无效模式: action=%s target_contains=%s", action_prefix, target_substring)

    def register_ineffective_pair(self, action: str, target: str) -> None:
        """注册已知无效的(action, target)组合（供ErrorLedger回流）。

        Args:
            action: 进化动作
            target: 目标文件/模块
        """
        # 这个方法供外部调用，实际剪枝时通过ineffective_pairs参数传入
        pass  # ineffective_pairs由调用方维护

    @property
    def stats(self) -> dict[str, Any]:
        """返回剪枝统计。"""
        total_input = self._pruned_stats["total_input"]
        total_kept = self._pruned_stats["total_kept"]
        return {
            "total_input": total_input,
            "total_kept": total_kept,
            "total_pruned": total_input - total_kept,
            "prune_rate": (total_input - total_kept) / total_input if total_input > 0 else 0.0,
            "by_reason": {
                k: v for k, v in self._pruned_stats.items()
                if k not in ("total_input", "total_kept")
            },
        }

    @property
    def pruned_log(self) -> list[dict]:
        """返回剪枝审计日志。"""
        return self._pruned_log.copy()

    def reset_stats(self) -> None:
        """重置统计（每轮开始时调用）。"""
        self._pruned_stats = {
            "too_small": 0,
            "too_costly": 0,
            "useless": 0,
            "total_input": 0,
            "total_kept": 0,
        }
        self._pruned_log.clear()


def create_pruner_from_env() -> ProposalPruner:
    """从环境变量创建 ProposalPruner。

    环境变量:
        YZT_RSI_PRUNER_COST_RATIO: 最大成本占比（默认0.3）
        YZT_RSI_PRUNER_MIN_CONFIDENCE: 最低置信度（默认0.1）
        YZT_RSI_PRUNER_COSMETIC: 启用表面变更剪枝（默认1）
        YZT_RSI_PRUNER_COST: 启用成本剪枝（默认1）
        YZT_RSI_PRUNER_USELESS: 启用无效模式剪枝（默认1）
    """
    def _env_float(key: str, default: float) -> float:
        try:
            return float(os.environ.get(key, default))
        except (ValueError, TypeError):
            return default

    def _env_bool(key: str, default: bool) -> bool:
        val = os.environ.get(key, "1" if default else "0")
        return val in ("1", "true", "True", "yes")

    config = PrunerConfig(
        max_cost_ratio=_env_float("YZT_RSI_PRUNER_COST_RATIO", 0.3),
        min_confidence=_env_float("YZT_RSI_PRUNER_MIN_CONFIDENCE", 0.1),
        enable_cosmetic_prune=_env_bool("YZT_RSI_PRUNER_COSMETIC", True),
        enable_cost_prune=_env_bool("YZT_RSI_PRUNER_COST", True),
        enable_useless_prune=_env_bool("YZT_RSI_PRUNER_USELESS", True),
    )
    return ProposalPruner(config)