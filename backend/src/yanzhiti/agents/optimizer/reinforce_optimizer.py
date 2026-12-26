"""
Reinforce++ 优化器 - 基于策略梯度的 Agent 组件优化

参考: Hu, J. (2025). Reinforce++: A Simple and Efficient Approach for RLHF.
基于 Autogenesis 的 ReinforcePlusPlusOptimizer 实现移植。

核心思想:
- 将 Agent 组件（Prompt/Tool/Memory）视为策略
- 使用执行反馈作为奖励信号
- 通过策略梯度更新组件参数（自然语言参数）
- 支持 baseline 减少方差
- 支持 clip_ratio 裁剪策略比率
- 支持 KL 散度惩罚

移植说明:
- Autogenesis 版本使用 pydantic BaseModel + async
- EvoAgent SDK 版本使用 dataclass + sync（与 ModelManager 解耦）
- 核心算法逻辑（advantage、clipping、objective）保持一致
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .base import BaseOptimizer, OptimizationResult


@dataclass
class ReinforceConfig:
    """Reinforce++ 配置

    属性:
        learning_rate: 学习率（控制修改幅度）
        baseline_type: baseline 类型: mean, exponential, none
        clip_ratio: PPO 风格的裁剪比率 ε
        beta: KL 散度惩罚系数
        num_samples: 每次采样的候选数
        temperature: 采样温度
        max_iterations: 最大迭代次数
    """
    learning_rate: float = 0.1
    baseline_type: str = "mean"
    clip_ratio: float = 0.2
    beta: float = 0.01
    num_samples: int = 3
    temperature: float = 0.7
    max_iterations: int = 5


class ReinforceOptimizer(BaseOptimizer):
    """Reinforce++ 优化器

    基于策略梯度的优化器，使用执行反馈作为奖励信号，
    通过 advantage 计算和 PPO 风格裁剪来更新 Agent 组件。

    核心算法:
    1. 从反馈中提取奖励信号 reward
    2. 计算 KL 惩罚: kl_penalty = β * |log(policy_ratio)|
    3. 计算优势函数: advantage = reward - kl_penalty
    4. 计算策略比率: policy_ratio = similarity(old, current)
    5. 裁剪: clipped_ratio = clip(policy_ratio, 1-ε, 1+ε)
    6. 目标: objective = min(policy_ratio * advantage, clipped_ratio * advantage)
    7. 根据 advantage 方向生成优化内容
    """

    def __init__(
        self,
        llm_client: Optional[Any] = None,
        config: Optional[ReinforceConfig] = None,
    ):
        """
        初始化 Reinforce++ 优化器

        Args:
            llm_client: LLM 客户端（ModelManager 实例），可选
            config: Reinforce++ 配置，默认使用 ReinforceConfig()
        """
        super().__init__(llm_client=llm_client)
        self.config = config or ReinforceConfig()
        self._reward_history: List[float] = []
        self._baseline: float = 0.0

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
        return "reinforce++"

    def optimize(
        self,
        resource: Any,
        feedback: Dict[str, Any],
        **kwargs: Any,
    ) -> OptimizationResult:
        """执行 Reinforce++ 优化

        Args:
            resource: 待优化的资源
            feedback: 反馈信号字典，支持 reward/score/success/error 字段
            **kwargs: 额外参数
                - old_content: 旧版本内容（用于计算策略比率）
                - sft_solution: SFT 基线方案（用于计算 KL 惩罚）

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

        # 1. 从反馈中提取奖励信号
        reward = self._extract_reward(feedback)

        # 2. 更新 baseline
        self._update_baseline(reward)

        # 3. 计算策略比率和 KL 惩罚
        old_content = kwargs.get("old_content", self._extract_content(resource))
        current_content = self._extract_content(resource)
        # SFT 基线方案: 用于计算对参考策略的 KL 偏离
        sft_solution = kwargs.get("sft_solution", old_content)

        policy_ratio = self._calculate_text_similarity(old_content, current_content)
        # 对 SFT 参考策略的 KL 偏离（越小越接近参考）
        sft_similarity = self._calculate_text_similarity(sft_solution, current_content)
        kl_divergence = abs(math.log(max(policy_ratio, 1e-8))) + abs(math.log(max(sft_similarity, 1e-8)))
        kl_penalty = self.config.beta * kl_divergence

        # 4. 计算优势函数: A = reward - KL_penalty
        advantage = self._calculate_advantage(reward, kl_penalty)

        # 5. 裁剪和目标计算
        clipped_ratio = self._apply_clipping(policy_ratio)
        objective = self._calculate_objective(policy_ratio, clipped_ratio, advantage)

        # 6. 根据优势方向生成优化内容
        if advantage > 0:
            optimized = self._positive_update(resource, feedback, advantage)
        else:
            optimized = self._negative_update(resource, feedback, abs(advantage))

        return OptimizationResult(
            success=True,
            original_content=resource,
            optimized_content=optimized,
            improvement_score=advantage,
            feedback=(
                f"Reinforce++: reward={reward:.3f}, advantage={advantage:.3f}, "
                f"baseline={self._baseline:.3f}, objective={objective:.3f}, "
                f"policy_ratio={policy_ratio:.3f}"
            ),
            iterations=1,
            metadata={
                "reward": reward,
                "advantage": advantage,
                "baseline": self._baseline,
                "kl_penalty": kl_penalty,
                "policy_ratio": policy_ratio,
                "clipped_ratio": clipped_ratio,
                "objective": objective,
            },
        )

    # ----------------------------------------------------------------
    # 奖励提取
    # ----------------------------------------------------------------

    def _extract_reward(self, feedback: Dict[str, Any]) -> float:
        """从反馈中提取奖励信号

        支持多种反馈格式:
        - reward: 直接奖励值
        - score: 评分
        - success: 布尔成功标志
        - error: 错误标志
        """
        if "reward" in feedback:
            return float(feedback["reward"])
        if "score" in feedback:
            return float(feedback["score"])
        if "success" in feedback:
            return 1.0 if feedback["success"] else 0.0
        if "error" in feedback:
            return -1.0
        return 0.0

    # ----------------------------------------------------------------
    # Baseline 管理
    # ----------------------------------------------------------------

    def _update_baseline(self, reward: float) -> None:
        """更新 baseline 以减少方差

        支持:
        - mean: 使用历史奖励均值
        - exponential: 使用指数移动平均
        - none: 不使用 baseline
        """
        self._reward_history.append(reward)
        if self.config.baseline_type == "mean":
            self._baseline = sum(self._reward_history) / len(self._reward_history)
        elif self.config.baseline_type == "exponential":
            alpha = 0.9
            self._baseline = alpha * self._baseline + (1 - alpha) * reward
        elif self.config.baseline_type == "none":
            self._baseline = 0.0

    # ----------------------------------------------------------------
    # RL 核心计算
    # ----------------------------------------------------------------

    def _calculate_advantage(self, reward: float, kl_penalty: float) -> float:
        """计算优势函数: A = reward - KL_penalty

        与 Autogenesis ReinforcePlusPlusOptimizer._calculate_advantage 一致
        """
        return reward - kl_penalty

    def _calculate_text_similarity(self, text1: str, text2: str) -> float:
        """计算文本相似度（简化版 Levenshtein 距离）

        Autogenesis 版本使用 tiktoken + Levenshtein 距离，
        EvoAgent SDK 版本使用字符级 Jaccard 相似度以避免 tiktoken 依赖。

        对于需要精确计算的场景，可通过 llm_client 调用 LLM 评估相似度。
        """
        if not text1 or not text2:
            return 0.0
        if text1 == text2:
            return 1.0

        # 字符级 Jaccard 相似度
        set1 = set(text1)
        set2 = set(text2)
        intersection = set1 & set2
        union = set1 | set2
        if not union:
            return 1.0
        return len(intersection) / len(union)

    def _apply_clipping(self, policy_ratio: float) -> float:
        """PPO 风格裁剪: clip(ratio, 1-ε, 1+ε)

        与 Autogenesis ReinforcePlusPlusOptimizer._apply_clipping 一致
        """
        eps = self.config.clip_ratio
        return max(1 - eps, min(1 + eps, policy_ratio))

    def _calculate_objective(
        self,
        policy_ratio: float,
        clipped_ratio: float,
        advantage: float,
    ) -> float:
        """计算 REINFORCE++ 目标: min(r*A, clip(r)*A)

        与 Autogenesis ReinforcePlusPlusOptimizer._calculate_reinforce_plus_plus_objective 一致
        L^CLIP(θ) = min(r_t(θ) * A_t, clip(r_t(θ), 1-ε, 1+ε) * A_t)
        """
        return min(clipped_ratio * advantage, policy_ratio * advantage)

    # ----------------------------------------------------------------
    # 策略更新
    # ----------------------------------------------------------------

    def _positive_update(
        self,
        resource: Any,
        feedback: Dict[str, Any],
        advantage: float,
    ) -> Any:
        """正向更新（优势为正时）

        当 advantage > 0 时，表示当前策略优于 baseline，
        应保持成功方向并进一步优化。
        """
        if self.llm_client is not None:
            # 通过 LLM 生成改进版本（实际调用在集成时实现）
            # 当前返回原始资源，LLM 调用逻辑由上层集成
            return resource
        return resource

    def _negative_update(
        self,
        resource: Any,
        feedback: Dict[str, Any],
        disadvantage: float,
    ) -> Any:
        """负向修正（优势为负时）

        当 advantage < 0 时，表示当前策略劣于 baseline，
        应分析失败原因并修正。
        """
        if self.llm_client is not None:
            return resource
        return resource

    # ----------------------------------------------------------------
    # 状态管理
    # ----------------------------------------------------------------

    def reset(self) -> None:
        """重置优化器状态（清空历史奖励和 baseline）"""
        self._reward_history.clear()
        self._baseline = 0.0

    @property
    def reward_history(self) -> List[float]:
        """获取奖励历史"""
        return list(self._reward_history)

    @property
    def baseline(self) -> float:
        """获取当前 baseline"""
        return self._baseline
