"""Optimizer 冒烟测试 - 零依赖优化器集合"""
import asyncio

from yanzhiti.agents.optimizer import (
    BaseOptimizer,
    OptimizationResult,
    ReinforceOptimizer,
    GRPOOptimizer,
    ReflectionOptimizer,
    TextGradOptimizer,
    get_optimizer,
    list_optimizers,
    register_optimizer,
)
from yanzhiti.agents.optimizer.base import OptimizationResult as OR


# ----- RL 优化器 (sync) -----

def test_reinforce_optimize_sync():
    opt = ReinforceOptimizer(llm_client=None)
    assert opt.name() == "reinforce++"
    res = opt.optimize("prompt v1", {"reward": 1.0})
    assert isinstance(res, OptimizationResult)
    assert res.success is True
    assert "reward" in res.metadata
    assert res.metadata["advantage"] > 0  # reward 1.0 - kl_penalty(自相似=0)


def test_reinforce_negative_reward():
    opt = ReinforceOptimizer(llm_client=None)
    res = opt.optimize("content", {"reward": -1.0})
    assert res.success is True
    assert res.metadata["advantage"] < 0


def test_grpo_optimize_sync():
    opt = GRPOOptimizer(llm_client=None)
    assert opt.name() == "grpo"
    res = opt.optimize("resource", {"score": 0.9})
    assert isinstance(res, OptimizationResult)
    assert res.success is True
    assert res.metadata["num_candidates"] >= 1
    # 归一化奖励输出是 list
    assert isinstance(res.metadata["advantages"], list)


def test_grpo_with_evaluator():
    def fake_eval(candidate, feedback):
        return 0.8 if "good" in str(candidate) else 0.2
    opt = GRPOOptimizer(llm_client=None, evaluator=fake_eval)
    res = opt.optimize("this is good", {"score": 0.5})
    assert res.metadata["best_score"] >= 0.2


# ----- LLM 优化器 (async, 规则回退) -----

def test_reflection_optimize_async_rule_fallback():
    opt = ReflectionOptimizer(llm_client=None)
    assert opt.name() == "reflection"
    feedback = {"task": "test", "error": "timeout occurred"}
    res = asyncio.run(opt.optimize("prompt", feedback))
    assert isinstance(res, OptimizationResult)
    # 规则回退会追加改进建议 -> 内容变化
    assert res.success is True
    assert "改进建议" in res.optimized_content


def test_textgrad_optimize_async_rule_fallback():
    opt = TextGradOptimizer(llm_client=None)
    assert opt.name() == "textgrad"
    feedback = {"feedback_text": "too verbose", "scores": {"clarity": 0.4}}
    res = asyncio.run(opt.optimize("prompt", feedback))
    assert isinstance(res, OptimizationResult)
    assert res.success is True
    assert "TextGrad 改进建议" in res.optimized_content


# ----- 注册表 -----

def test_registry_list_and_get():
    names = list_optimizers()
    assert "reinforce" in names
    assert "grpo" in names
    assert "reflection" in names
    assert "textgrad" in names

    o1 = get_optimizer("reinforce")
    assert isinstance(o1, ReinforceOptimizer)
    o2 = get_optimizer("grpo")
    assert isinstance(o2, GRPOOptimizer)


def test_registry_unknown_raises():
    try:
        get_optimizer("nonexistent")
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_registry_custom_register():
    class DummyOptimizer(BaseOptimizer):
        def optimize(self, resource, feedback, **kwargs):
            return OR(success=True, original_content=resource, optimized_content=resource)
        def name(self):
            return "dummy"
    register_optimizer("dummy", DummyOptimizer)
    assert "dummy" in list_optimizers()
    assert isinstance(get_optimizer("dummy"), DummyOptimizer)
