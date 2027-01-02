# -*- coding: utf-8 -*-
"""合成数据飞轮 — 世界模型/虚拟实验室。

核心理念：真实世界验证太慢，用内部模拟器跑1000次"思维实验"，
只有模拟器验证通过的假设才提交给真实验证层。
用算力换时间，将进化速度从"天/周"级提升到"分钟/秒"级。

关键组件：
1. WorldModel: 内部模拟器——预测行动后果
2. ThoughtExperiment: 思维实验——快速验证假设
3. AdversarialGenerator: 对抗生成——自己出题考自己
4. SyntheticDataFlywheel: 飞轮闭环——模拟→验证→改进模型

灵感来源：
- DreamArena(2025): 世界模拟器
- Autocurriculum(2026): 自动课程生成
- The AI Scientist(2026/Nature): 虚拟实验
- Simulacra(2026): 自生成模拟

向后兼容：WorldModel为可选组件，不影响现有模块。
"""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.world_model")


# ─── 数据类 ──────────────────────────────────────────────────


@dataclass
class SimulationResult:
    """模拟结果。"""
    hypothesis_id: str
    predicted_outcome: str           # 预测结果
    actual_outcome: Optional[str] = None  # 实际结果（如果有真实验证）
    prediction_error: float = 0.0    # 预测误差
    confidence: float = 0.0          # 模拟置信度
    iterations: int = 1              # 模拟迭代次数
    passed: bool = False             # 是否通过模拟验证
    evidence: List[Dict[str, Any]] = field(default_factory=list)
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "predicted_outcome": self.predicted_outcome,
            "actual_outcome": self.actual_outcome,
            "prediction_error": self.prediction_error,
            "confidence": self.confidence,
            "iterations": self.iterations,
            "passed": self.passed,
            "evidence": self.evidence,
            "ts": self.ts,
        }


@dataclass
class ThoughtExperiment:
    """思维实验——快速验证假设。"""
    experiment_id: str
    hypothesis: str
    perturbation: str                # 扰动/输入
    expected_result: str             # 预期结果
    simulated_result: str            # 模拟结果
    consistency_score: float = 0.0   # 一致性分数
    passes: bool = False             # 是否通过
    ts: str = field(default_factory=utc_now_iso)


@dataclass
class AdversarialChallenge:
    """对抗性挑战——自己出题考自己。"""
    challenge_id: str
    domain: str                      # 挑战领域
    difficulty: float                # 难度 [0, 1]
    question: str                    # 挑战问题
    expected_answer: str             # 预期答案
    system_answer: Optional[str]     # 系统答案
    system_correct: Optional[bool]   # 系统是否答对
    ts: str = field(default_factory=utc_now_iso)


# ─── WorldModel ──────────────────────────────────────────────


class WorldModel:
    """内部模拟器——预测行动后果。

    降级策略：无LLM时做规则式预测（基于历史统计）。
    有LLM时做语义级模拟（"如果做X，会发生什么？"）。
    """

    def __init__(self, llm_client: Any = None, data_dir: Optional[str] = None):
        self.llm_client = llm_client
        self._prediction_history: List[SimulationResult] = []
        self._model_accuracy: float = 0.5  # 初始50%准确率
        self._total_predictions: int = 0
        self._correct_predictions: int = 0

        # 持久化
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "world_model_predictions.jsonl")
            )
        except Exception:
            self._store = None

    async def simulate(
        self, hypothesis: str, context: Dict[str, Any] = None, iterations: int = 10,
    ) -> SimulationResult:
        """模拟假设的后果。

        在内部模拟器中跑iterations次"思维实验"，
        统计通过率作为模拟置信度。
        """
        context = context or {}
        passed_count = 0
        evidence: List[Dict[str, Any]] = []

        for i in range(iterations):
            result = await self._single_simulation(hypothesis, context, i)
            if result.get("passed", False):
                passed_count += 1
            evidence.append(result)

        confidence = passed_count / max(iterations, 1)
        passed = confidence >= 0.6  # 60%通过率阈值

        sim_result = SimulationResult(
            hypothesis_id=context.get("hypothesis_id", "unknown"),
            predicted_outcome=evidence[0].get("prediction", "unknown") if evidence else "unknown",
            prediction_error=0.0,
            confidence=round(confidence, 3),
            iterations=iterations,
            passed=passed,
            evidence=evidence,
        )

        self._prediction_history.append(sim_result)
        if self._store is not None:
            try:
                self._store.append(sim_result.to_dict())
            except Exception as exc:
                logger.warning("世界模型预测持久化失败: %s", exc)

        return sim_result

    def simulate_sync(
        self, hypothesis: str, context: Dict[str, Any] = None, iterations: int = 5,
    ) -> SimulationResult:
        """同步版模拟（规则式降级，无需LLM）。"""
        context = context or {}
        evidence: List[Dict[str, Any]] = []

        for i in range(iterations):
            try:
                result = self._rule_simulate(hypothesis, context, i)
            except Exception as e:
                logger.debug('WorldModel: _rule_simulate failed at iteration %d: %s', i, e, exc_info=True)
                result = {"passed": False, "prediction": "error"}
            evidence.append(result)

        passed_count = sum(1 for e in evidence if e.get("passed", False))
        confidence = passed_count / max(iterations, 1)
        passed = confidence >= 0.6

        return SimulationResult(
            hypothesis_id=context.get("hypothesis_id", "unknown"),
            predicted_outcome=evidence[0].get("prediction", "unknown") if evidence else "unknown",
            confidence=round(confidence, 3),
            iterations=iterations,
            passed=passed,
            evidence=evidence,
        )

    async def _single_simulation(
        self, hypothesis: str, context: Dict[str, Any], iteration: int,
    ) -> Dict[str, Any]:
        """单次模拟。"""
        if self.llm_client is not None:
            try:
                prompt = (
                    f"模拟第{iteration+1}次：如果执行以下假设，会发生什么？\n"
                    f"假设：{hypothesis}\n"
                    f"上下文：{context}\n"
                    f"输出格式：预测结果 | 是否可行(是/否) | 置信度(0-1)\n"
                )
                resp = await self.llm_client.chat(prompt)
                passed = "是" in resp or "yes" in resp.lower()
                conf_match = re.search(r"(\d+\.?\d*)", resp)
                conf = float(conf_match.group(1)) if conf_match else 0.5
                return {
                    "prediction": resp[:200],
                    "passed": passed,
                    "confidence": conf,
                    "method": "llm",
                    "iteration": iteration,
                }
            except Exception as exc:
                logger.warning("WorldModel: LLM simulation failed, falling back to rule-based: %s", exc, exc_info=True)

        return self._rule_simulate(hypothesis, context, iteration)

    def _rule_simulate(
        self, hypothesis: str, context: Dict[str, Any], iteration: int,
    ) -> Dict[str, Any]:
        """规则式模拟——基于关键词和统计。"""
        # 启发式：包含量化指标的假设更可能通过
        quant_keywords = ["提升", "降低", "增加", "减少", "优化", "改善", "%"]
        has_quant = any(kw in hypothesis for kw in quant_keywords)

        # 启发式：包含否定词的假设更可能失败
        neg_keywords = ["不可能", "无法", "不能", "禁止"]
        has_neg = any(kw in hypothesis for kw in neg_keywords)

        # 基于历史准确率的概率
        base_prob = self._model_accuracy
        if has_quant:
            base_prob += 0.1
        if has_neg:
            base_prob -= 0.2

        # 添加随机扰动（模拟不同迭代）
        import random
        prob = max(0.1, min(0.9, base_prob + (random.random() - 0.5) * 0.2))
        passed = random.random() < prob

        return {
            "prediction": f"规则式模拟: 量化={has_quant}, 否定={has_neg}, 概率={prob:.2f}",
            "passed": passed,
            "confidence": round(prob, 3),
            "method": "rule",
            "iteration": iteration,
        }

    def update_accuracy(self, predicted: bool, actual: bool) -> None:
        """根据真实验证结果更新模型准确率。"""
        self._total_predictions += 1
        if predicted == actual:
            self._correct_predictions += 1
        self._model_accuracy = self._correct_predictions / max(self._total_predictions, 1)

    @property
    def accuracy(self) -> float:
        return self._model_accuracy


# ─── AdversarialGenerator ────────────────────────────────────


class AdversarialGenerator:
    """对抗生成器——自己出题考自己。

    不是被动等待用户提问，而是主动生成"刁钻难题"。
    这迫使系统在更多边界条件下验证自身能力。
    """

    def __init__(self, llm_client: Any = None):
        self.llm_client = llm_client
        self._challenges: List[AdversarialChallenge] = []
        self._counter = 0

    async def generate_challenge(
        self, domain: str, difficulty: float = 0.5,
    ) -> AdversarialChallenge:
        """生成一个对抗性挑战。"""
        self._counter += 1

        if self.llm_client is not None:
            try:
                prompt = (
                    f"在领域'{domain}'中，生成一个难度为{difficulty:.1f}的刁钻问题，"
                    "用来测试AI系统的推理能力。\n"
                    "要求：问题应该有明确的正确答案，但需要多步推理才能得出。\n"
                    "输出格式：问题 | 正确答案\n"
                )
                resp = await self.llm_client.chat(prompt)
                parts = resp.split("|")
                question = parts[0].strip() if len(parts) >= 1 else resp[:200]
                answer = parts[1].strip() if len(parts) >= 2 else "unknown"
            except Exception as exc:
                logger.warning("LLM对抗生成失败: %s", exc, exc_info=True)
                question, answer = self._rule_generate_challenge(domain, difficulty)
        else:
            question, answer = self._rule_generate_challenge(domain, difficulty)

        challenge = AdversarialChallenge(
            challenge_id=f"adv-{self._counter:04d}",
            domain=domain,
            difficulty=difficulty,
            question=question,
            expected_answer=answer,
        )
        self._challenges.append(challenge)
        return challenge

    @staticmethod
    def _rule_generate_challenge(domain: str, difficulty: float) -> Tuple[str, str]:
        """规则式对抗生成。"""
        templates = [
            ("如果{domain}中的关键假设被否定，结论如何改变？", "需要重新推导"),
            ("{domain}中存在哪些未被验证的隐含前提？", "至少3个隐含前提"),
            ("如果{domain}的输入数据有10%噪声，结果如何变化？", "结果偏差在可接受范围内"),
            ("{domain}的最坏情况场景是什么？", "系统应能优雅降级"),
            ("{domain}中哪些因果链可能是虚假相关？", "需要反事实验证"),
        ]
        import random
        template = random.choice(templates)
        question = template[0].format(domain=domain)
        answer = template[1]
        return question, answer

    async def evaluate_answer(
        self, challenge: AdversarialChallenge, system_answer: str,
    ) -> bool:
        """评估系统答案是否正确。"""
        if self.llm_client is not None:
            try:
                prompt = (
                    f"问题：{challenge.question}\n"
                    f"正确答案：{challenge.expected_answer}\n"
                    f"系统答案：{system_answer}\n"
                    f"系统答案是否正确？（是/否）\n"
                )
                resp = await self.llm_client.chat(prompt)
                return "是" in resp or "yes" in resp.lower()
            except Exception:
                pass

        # 规则式：关键词匹配
        return any(
            kw in system_answer
            for kw in challenge.expected_answer.split()
        )


# ─── SyntheticDataFlywheel ───────────────────────────────────


class SyntheticDataFlywheel:
    """合成数据飞轮——模拟→验证→改进模型 的闭环。

    核心流程：
    1. 假设生成 → 内部模拟1000次 → 只有通过模拟的假设进入真实验证
    2. 真实验证结果 → 更新世界模型准确率
    3. 对抗生成 → 自己出题考自己 → 发现盲区
    4. 盲区反馈 → 改进世界模型 → 更准确的模拟

    效果：将进化速度从"天/周"级提升到"分钟/秒"级。
    """

    def __init__(
        self,
        llm_client: Any = None,
        data_dir: Optional[str] = None,
        simulation_iterations: int = 10,
        pass_threshold: float = 0.6,
    ):
        self.world_model = WorldModel(llm_client=llm_client, data_dir=data_dir)
        self.adversarial = AdversarialGenerator(llm_client=llm_client)
        self._simulation_iterations = simulation_iterations
        self._pass_threshold = pass_threshold
        self._flywheel_count: int = 0
        self._hypotheses_passed_sim: int = 0
        self._hypotheses_passed_real: int = 0

    async def pre_validate(
        self, hypothesis: str, context: Dict[str, Any] = None,
    ) -> Tuple[bool, SimulationResult]:
        """预验证——在内部模拟器中验证假设。

        只有通过模拟验证的假设才提交给真实验证层。
        这是"用算力换时间"的核心。
        """
        result = await self.world_model.simulate(
            hypothesis, context, self._simulation_iterations,
        )

        self._flywheel_count += 1
        if result.passed:
            self._hypotheses_passed_sim += 1

        logger.info(
            "合成数据飞轮: 假设预验证 %s (置信度=%.2f, 通过=%s)",
            hypothesis[:50], result.confidence, result.passed,
        )

        return result.passed, result

    def update_with_real_validation(
        self, hypothesis_id: str, predicted_pass: bool, actual_pass: bool,
    ) -> None:
        """用真实验证结果更新世界模型。

        这是飞轮的关键：真实反馈→模型改进→更准确的模拟。
        """
        self.world_model.update_accuracy(predicted_pass, actual_pass)
        if actual_pass:
            self._hypotheses_passed_real += 1

        logger.info(
            "合成数据飞轮: 真实验证反馈 hypothesis=%s predicted=%s actual=%s accuracy=%.2f",
            hypothesis_id, predicted_pass, actual_pass, self.world_model.accuracy,
        )

    async def generate_self_test(
        self, domain: str, difficulty: float = 0.5,
    ) -> AdversarialChallenge:
        """生成自我测试——对抗性挑战。"""
        return await self.adversarial.generate_challenge(domain, difficulty)

    def summary(self) -> Dict[str, Any]:
        """飞轮状态摘要。"""
        sim_pass_rate = (
            self._hypotheses_passed_sim / max(self._flywheel_count, 1)
        )
        real_pass_rate = (
            self._hypotheses_passed_real / max(self._hypotheses_passed_sim, 1)
        )
        return {
            "total_pre_validations": self._flywheel_count,
            "passed_simulation": self._hypotheses_passed_sim,
            "passed_real_validation": self._hypotheses_passed_real,
            "simulation_pass_rate": round(sim_pass_rate, 3),
            "real_pass_rate": round(real_pass_rate, 3),
            "world_model_accuracy": round(self.world_model.accuracy, 3),
            "adversarial_challenges": len(self.adversarial._challenges),
        }