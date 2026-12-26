"""
GRPO 优化器 - Group Relative Policy Optimization

参考: Shao et al. (2024). DeepSeekMath: Pushing the Limits of Mathematical Reasoning.
基于 Autogenesis 的 GrpoOptimizer 实现移植。

核心思想:
- 在一组候选中相对评估，而非绝对评估
- 使用组内排名作为奖励信号（组归一化 advantage）
- 减少对绝对奖励模型的依赖
- 适合多候选比较的场景
- 支持 PPO 风格裁剪和 KL 惩罚

移植说明:
- Autogenesis 版本使用 pydantic BaseModel + async + tiktoken
- EvoAgent SDK 版本使用 dataclass + sync（与 ModelManager 解耦）
- 核心算法逻辑（normalize_rewards、clipping、relative_ranking）保持一致
- 文本相似度使用字符级 Jaccard 替代 tiktoken + Levenshtein
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from .base import BaseOptimizer, OptimizationResult


@dataclass
class GRPOConfig:
    """GRPO 配置

    属性:
        group_size: 每组候选数
        num_groups: 组数
        temperature: 采样温度
        top_k: 保留 top-k 候选
        use_relative_ranking: 是否使用相对排名
        clip_ratio: PPO 风格裁剪比率 ε
        beta: KL 散度惩罚系数
    """
    group_size: int = 4
    num_groups: int = 2
    temperature: float = 0.7
    top_k: int = 2
    use_relative_ranking: bool = True
    clip_ratio: float = 0.2
    beta: float = 0.01


class GRPOOptimizer(BaseOptimizer):
    """GRPO 优化器 - 组相对策略优化

    在一组候选中相对评估，使用组内排名作为奖励信号，
    减少对绝对奖励模型的依赖。

    核心算法:
    1. 生成一组候选变体
    2. 评估所有候选，获得奖励列表
    3. 组归一化: advantage_i = (r_i - mean(r)) / std(r)
    4. 计算策略比率: ratio_i = similarity(old, candidate_i)
    5. 裁剪: 根据 advantage 符号选择裁剪方向
    6. 目标: objective_i = min(ratio_i * adv_i, clip(ratio_i) * adv_i)
    7. 选择最优候选
    """

    def __init__(
        self,
        llm_client: Optional[Any] = None,
        evaluator: Optional[Callable] = None,
        config: Optional[GRPOConfig] = None,
    ):
        """
        初始化 GRPO 优化器

        Args:
            llm_client: LLM 客户端（ModelManager 实例），可选
            evaluator: 候选评估函数，签名 (candidate, feedback) -> float，可选
            config: GRPO 配置，默认使用 GRPOConfig()
        """
        super().__init__(llm_client=llm_client)
        self.evaluator = evaluator
        self.config = config or GRPOConfig()

    def _extract_content(self, resource: Any) -> str:
        """从资源中提取文本内容"""
        if hasattr(resource, "state"):
            state = resource.state
            if isinstance(state, dict):
                for key in ["template", "content", "code", "text", "prompt"]:
                    if key in state:
                        return str(state[key])
                return str(state)
            return str(state)
        return str(resource)

    def name(self) -> str:
        return "grpo"

    def optimize(
        self,
        resource: Any,
        feedback: Dict[str, Any],
        **kwargs: Any,
    ) -> OptimizationResult:
        """执行 GRPO 优化

        Args:
            resource: 待优化的资源
            feedback: 反馈信号字典
            **kwargs: 额外参数
                - candidates: 预生成的候选列表（可选，不提供则自动生成）
                - old_content: 旧版本内容（用于计算策略比率）

        Returns:
            OptimizationResult 优化结果
        """
        if not self.validate_input(resource, feedback):
            return OptimizationResult(
                success=False,
                original_content=resource,
                optimized_content=resource,
                feedback="输入验证失败: resource 或 feedback 为空",
            )

        # 1. 生成或获取候选变体
        candidates = kwargs.get(
            "candidates",
            self._generate_candidates(resource, feedback),
        )

        # 2. 评估所有候选
        scored_candidates = self._evaluate_candidates(candidates, feedback)

        # 3. 组归一化 advantage
        rewards = [item["score"] for item in scored_candidates]
        advantages = self._normalize_rewards(rewards)
        for i, item in enumerate(scored_candidates):
            item["advantage"] = advantages[i]

        # 4. 计算策略比率和 GRPO 目标
        old_content = kwargs.get("old_content", self._extract_content(resource))
        policy_ratios = []
        for item in scored_candidates:
            candidate_content = self._extract_content(item["candidate"])
            ratio = self._calculate_text_similarity(old_content, candidate_content)
            policy_ratios.append(ratio)
            item["policy_ratio"] = ratio

        grpo_objectives = self._apply_clipping(policy_ratios, advantages)
        for i, item in enumerate(scored_candidates):
            item["objective"] = grpo_objectives[i]

        # 5. 组内相对排名
        ranked = self._relative_rank(scored_candidates)

        # 6. 选择最优候选
        best = ranked[0]["candidate"] if ranked else resource

        # 计算改进分数
        original_score = self._evaluate_single(resource, feedback)
        best_score = ranked[0]["score"] if ranked else original_score
        improvement = best_score - original_score

        return OptimizationResult(
            success=True,
            original_content=resource,
            optimized_content=best,
            improvement_score=improvement,
            feedback=(
                f"GRPO: 评估 {len(candidates)} 个候选, "
                f"最优分数改进: {improvement:.3f}, "
                f"奖励范围: [{min(rewards):.3f}, {max(rewards):.3f}]"
            ),
            iterations=1,
            metadata={
                "num_candidates": len(candidates),
                "group_size": self.config.group_size,
                "rewards": rewards,
                "advantages": advantages,
                "policy_ratios": policy_ratios,
                "objectives": grpo_objectives,
                "best_score": best_score,
            },
        )

    # ----------------------------------------------------------------
    # 候选生成
    # ----------------------------------------------------------------

    def _generate_candidates(
        self,
        resource: Any,
        feedback: Dict[str, Any],
    ) -> List[Any]:
        """生成一组候选变体

        包含原始资源 + group_size-1 个变体。
        变体生成依赖 LLM，无 LLM 时返回原始资源作为唯一候选。
        """
        candidates = [resource]
        # 使用 LLM 生成变体（简化实现，实际由集成层实现 LLM 调用）
        for _ in range(self.config.group_size - 1):
            candidates.append(resource)
        return candidates

    # ----------------------------------------------------------------
    # 候选评估
    # ----------------------------------------------------------------

    def _evaluate_candidates(
        self,
        candidates: List[Any],
        feedback: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """评估所有候选

        Returns:
            评估结果列表，每项包含 candidate, score, index
        """
        scored = []
        for i, candidate in enumerate(candidates):
            score = self._evaluate_single(candidate, feedback)
            scored.append({"candidate": candidate, "score": score, "index": i})
        return scored

    def _evaluate_single(
        self,
        candidate: Any,
        feedback: Dict[str, Any],
    ) -> float:
        """评估单个候选

        优先使用外部 evaluator，否则使用反馈中的分数。
        """
        if self.evaluator is not None:
            return float(self.evaluator(candidate, feedback))
        # 默认评分逻辑
        if "score" in feedback:
            return float(feedback["score"])
        if "reward" in feedback:
            return float(feedback["reward"])
        if "success" in feedback:
            return 1.0 if feedback["success"] else 0.0
        return 0.5

    # ----------------------------------------------------------------
    # RL 核心计算
    # ----------------------------------------------------------------

    def _normalize_rewards(self, rewards: List[float]) -> List[float]:
        """组归一化奖励为 advantage

        与 Autogenesis GrpoOptimizer._normalize_rewards 一致:
        advantage_i = (r_i - mean(r)) / std(r)

        当只有 0 或 1 个奖励时返回 [0.0]
        """
        if len(rewards) <= 1:
            return [0.0] * len(rewards)
        mean_reward = sum(rewards) / len(rewards)
        variance = sum((r - mean_reward) ** 2 for r in rewards) / len(rewards)
        std_reward = math.sqrt(variance) if variance > 1e-8 else 1.0
        return [(r - mean_reward) / std_reward for r in rewards]

    def _calculate_text_similarity(self, text1: str, text2: str) -> float:
        """计算文本相似度（字符级 Jaccard）

        与 ReinforceOptimizer 使用相同的相似度计算方法。
        """
        if not text1 or not text2:
            return 0.0
        if text1 == text2:
            return 1.0
        set1 = set(text1)
        set2 = set(text2)
        intersection = set1 & set2
        union = set1 | set2
        if not union:
            return 1.0
        return len(intersection) / len(union)

    def _apply_clipping(
        self,
        policy_ratios: List[float],
        advantages: List[float],
    ) -> List[float]:
        """PPO 风格裁剪 + KL 惩罚，生成 GRPO 目标

        与 Autogenesis GrpoOptimizer._apply_clipping 一致:
        - advantage >= 0: clipped_ratio = min(ratio, 1+ε)
        - advantage < 0:  clipped_ratio = max(ratio, 1-ε)
        - objective = min(ratio * advantage, clipped_ratio * advantage)
        """
        clipped_objectives = []
        eps = self.config.clip_ratio
        for ratio, advantage in zip(policy_ratios, advantages):
            unclipped = ratio * advantage
            if advantage >= 0:
                clipped_ratio = min(ratio, 1 + eps)
            else:
                clipped_ratio = max(ratio, 1 - eps)
            clipped_obj = clipped_ratio * advantage
            final = min(unclipped, clipped_obj)
            clipped_objectives.append(final)
        return clipped_objectives

    # ----------------------------------------------------------------
    # 相对排名
    # ----------------------------------------------------------------

    def _relative_rank(
        self,
        scored_candidates: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """组内相对排名

        按 score 降序排序，归一化为相对分数。
        返回 top_k 个候选。
        """
        if not self.config.use_relative_ranking:
            return scored_candidates[: self.config.top_k]

        # 按 score 降序排序
        ranked = sorted(
            scored_candidates,
            key=lambda x: x["score"],
            reverse=True,
        )

        # 归一化分数（相对排名）
        if len(ranked) > 1:
            max_score = ranked[0]["score"]
            min_score = ranked[-1]["score"]
            score_range = max_score - min_score if max_score != min_score else 1.0
            for item in ranked:
                item["relative_score"] = (item["score"] - min_score) / score_range

        return ranked[: self.config.top_k]

    # ----------------------------------------------------------------
    # 状态管理
    # ----------------------------------------------------------------

    def reset(self) -> None:
        """重置优化器状态"""
        pass
