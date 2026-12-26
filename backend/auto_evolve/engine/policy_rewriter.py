# -*- coding: utf-8 -*-
"""策略可改写层——将RSI策略参数化为可改写的Policy对象。

来源: Lilian Weng Harness "Policy可改写" + Novix "策略优化"
差距: 当前RSI策略硬编码在rsi_loop.py中，无法被L2层优化
目标: 策略参数化 + 策略变异 + 策略验证

核心机制:
1. 策略表示: 将RSI策略参数化为Policy对象（温度、预算、阈值等）
2. 策略变异: 在L2层对策略参数进行微调
3. 策略验证: 在沙盒中验证新策略效果
4. 策略回滚: 验证失败时回滚到上一有效策略
"""
from __future__ import annotations

import copy
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.policy_rewriter")


@dataclass
class PolicyParameter:
    """策略参数定义。"""

    name: str
    current_value: Any
    min_value: Any
    max_value: Any
    step: Any = None  # 变异步长
    description: str = ""
    mutable: bool = True  # 是否可被策略变异修改


@dataclass
class PolicyMutation:
    """策略变异记录。"""

    param_name: str
    old_value: Any
    new_value: Any
    reason: str
    round_num: int
    success: Optional[bool] = None  # None=待验证
    ts: str = ""


class PolicyRewriter:
    """策略可改写层——将RSI策略参数化为可改写的Policy对象。

    使用方式:
        rewriter = PolicyRewriter(data_dir="/path/to/data")
        # 注册可改写参数
        rewriter.register("thinking_temperature", 0.1, 0.0, 1.0, step=0.1,
                          description="思考温度")
        rewriter.register("proposal_budget", 5, 1, 10, step=1,
                          description="提案预算")
        # 获取当前策略
        policy = rewriter.current_policy()
        # 变异策略
        mutations = rewriter.mutate(round_num=42, num_mutations=2)
        # 验证后标记
        rewriter.mark_validation(mutations[0].param_name, success=True)
    """

    # 默认RSI策略参数
    DEFAULT_POLICY: dict[str, dict] = {
        "thinking_temperature": {
            "default": 0.1, "min": 0.0, "max": 1.0, "step": 0.1,
            "description": "THINKING_OFF模式温度",
        },
        "thinking_on_temperature": {
            "default": 0.4, "min": 0.1, "max": 0.9, "step": 0.1,
            "description": "THINKING_ON模式温度",
        },
        "proposal_budget_initial": {
            "default": 5, "min": 1, "max": 10, "step": 1,
            "description": "初始提案预算",
        },
        "prune_confidence_threshold": {
            "default": 0.1, "min": 0.0, "max": 0.5, "step": 0.05,
            "description": "剪枝置信度阈值",
        },
        "veto_severity_threshold": {
            "default": 0.5, "min": 0.0, "max": 1.0, "step": 0.1,
            "description": "否决严重度阈值",
        },
        "pseudo_confidence_threshold": {
            "default": 0.5, "min": 0.0, "max": 1.0, "step": 0.1,
            "description": "伪改进检测阈值",
        },
        "max_consecutive_failures": {
            "default": 3, "min": 1, "max": 10, "step": 1,
            "description": "最大连续失败次数(触发熔断)",
        },
        "reflection_depth": {
            "default": 2, "min": 1, "max": 5, "step": 1,
            "description": "反思深度(迭代次数)",
        },
    }

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._data_dir = data_dir
        self._params: dict[str, PolicyParameter] = {}
        self._mutation_history: list[PolicyMutation] = []
        self._rollback_stack: list[dict[str, Any]] = []  # 策略快照栈
        self._total_mutations: int = 0
        self._successful_mutations: int = 0

        # 注册默认策略参数
        self._register_defaults()

    def _register_defaults(self) -> None:
        """注册默认RSI策略参数。"""
        for name, cfg in self.DEFAULT_POLICY.items():
            self.register(
                name=name,
                default=cfg["default"],
                min_val=cfg["min"],
                max_val=cfg["max"],
                step=cfg.get("step"),
                description=cfg.get("description", ""),
            )

    def register(
        self,
        name: str,
        default: Any,
        min_val: Any,
        max_val: Any,
        step: Any = None,
        description: str = "",
        mutable: bool = True,
    ) -> None:
        """注册可改写策略参数。"""
        self._params[name] = PolicyParameter(
            name=name,
            current_value=default,
            min_value=min_val,
            max_value=max_val,
            step=step or (1 if isinstance(default, int) else 0.1),
            description=description,
            mutable=mutable,
        )
        logger.debug("注册策略参数: %s = %s", name, default)

    def get(self, name: str) -> Any:
        """获取策略参数当前值。"""
        if name not in self._params:
            raise KeyError(f"策略参数 {name} 未注册")
        return self._params[name].current_value

    def set(self, name: str, value: Any) -> None:
        """手动设置策略参数值（受范围约束）。"""
        if name not in self._params:
            raise KeyError(f"策略参数 {name} 未注册")
        param = self._params[name]
        param.current_value = max(param.min_value, min(param.max_value, value))

    def current_policy(self) -> dict[str, Any]:
        """获取当前策略快照。"""
        return {
            name: param.current_value
            for name, param in self._params.items()
        }

    def save_snapshot(self) -> str:
        """保存当前策略快照到回滚栈。"""
        snapshot = self.current_policy()
        self._rollback_stack.append(copy.deepcopy(snapshot))
        logger.info("策略快照已保存(栈深度=%d)", len(self._rollback_stack))
        return json.dumps(snapshot)

    def rollback(self) -> bool:
        """回滚到上一策略快照。"""
        if not self._rollback_stack:
            logger.warning("回滚栈为空，无法回滚")
            return False
        snapshot = self._rollback_stack.pop()
        for name, value in snapshot.items():
            if name in self._params:
                self._params[name].current_value = value
        logger.info("策略已回滚到上一快照")
        return True

    def mutate(
        self,
        round_num: int,
        num_mutations: int = 1,
        strategy: str = "random",
    ) -> list[PolicyMutation]:
        """对策略参数进行变异。

        Args:
            round_num: 当前进化轮次
            num_mutations: 变异参数数量
            strategy: 变异策略("random"/"gradient"/"annealing")

        Returns:
            变异记录列表
        """
        import random

        # 保存快照以便回滚
        self.save_snapshot()

        # 选择可变参数
        mutable_params = [
            (name, p) for name, p in self._params.items() if p.mutable
        ]
        if not mutable_params:
            return []

        # 随机选择要变异的参数
        num_mutations = min(num_mutations, len(mutable_params))
        selected = random.sample(mutable_params, num_mutations)

        mutations: list[PolicyMutation] = []
        for name, param in selected:
            old_value = param.current_value

            if strategy == "random":
                # 随机变异：在步长范围内随机调整
                delta = random.choice([-1, 1]) * param.step
                new_value = old_value + delta
            elif strategy == "annealing":
                # 退火变异：随轮次减小变异幅度
                decay = 0.95 ** round_num
                delta = random.choice([-1, 1]) * param.step * decay
                new_value = old_value + delta
            else:
                # 默认随机
                delta = random.choice([-1, 1]) * param.step
                new_value = old_value + delta

            # 范围约束
            new_value = max(param.min_value, min(param.max_value, new_value))

            # 应用变异
            param.current_value = new_value
            self._total_mutations += 1

            mutation = PolicyMutation(
                param_name=name,
                old_value=old_value,
                new_value=new_value,
                reason=f"{strategy}_mutation_round_{round_num}",
                round_num=round_num,
                ts=utc_now_iso(),
            )
            mutations.append(mutation)
            self._mutation_history.append(mutation)

            logger.info(
                "策略变异: %s %s→%s (%s)",
                name, old_value, new_value, strategy,
            )

        # 持久化
        self._persist_mutations(mutations)

        return mutations

    def mark_validation(
        self,
        param_name: str,
        success: bool,
        round_num: int = 0,
    ) -> None:
        """标记变异验证结果。

        Args:
            param_name: 参数名
            success: 验证是否成功
            round_num: 轮次
        """
        for m in reversed(self._mutation_history):
            if m.param_name == param_name and m.success is None:
                m.success = success
                break

        if success:
            self._successful_mutations += 1
        else:
            # 验证失败，回滚
            self.rollback()
            logger.info("策略变异验证失败，已回滚: %s", param_name)

    @property
    def params_info(self) -> dict[str, dict[str, Any]]:
        """返回所有参数信息。"""
        return {
            name: {
                "current": p.current_value,
                "min": p.min_value,
                "max": p.max_value,
                "step": p.step,
                "description": p.description,
                "mutable": p.mutable,
            }
            for name, p in self._params.items()
        }

    @property
    def stats(self) -> dict[str, Any]:
        """返回策略改写统计。"""
        return {
            "total_params": len(self._params),
            "mutable_params": sum(1 for p in self._params.values() if p.mutable),
            "total_mutations": self._total_mutations,
            "successful_mutations": self._successful_mutations,
            "success_rate": self._successful_mutations / self._total_mutations
                if self._total_mutations > 0 else 0.0,
            "rollback_stack_depth": len(self._rollback_stack),
            "current_policy": self.current_policy(),
        }

    def _persist_mutations(self, mutations: list[PolicyMutation]) -> None:
        """持久化变异记录。"""
        if not self._data_dir:
            return
        try:
            path = os.path.join(self._data_dir, "policy_mutations.jsonl")
            store = JsonlStore(path)
            for m in mutations:
                store.append({
                    "param_name": m.param_name,
                    "old_value": m.old_value,
                    "new_value": m.new_value,
                    "reason": m.reason,
                    "round_num": m.round_num,
                    "ts": m.ts,
                })
        except Exception:
            pass  # no_raise

    def reset(self) -> None:
        """重置策略到默认值。"""
        self._register_defaults()
        self._mutation_history.clear()
        self._rollback_stack.clear()
        self._total_mutations = 0
        self._successful_mutations = 0