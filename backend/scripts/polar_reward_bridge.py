# -*- coding: utf-8 -*-
"""Polar Reward Bridge —— 把 YANZHITI 现有 reward 资产桥接为 Polar 轨迹 reward。

背景
----
NVIDIA Polar 在 Gateway 层透明捕获 Agent 的 token 级 rollout 轨迹，
但**轨迹的最终 reward 由用户在 task.yaml 里定义的脚本给出**。
本项目已经有两套成熟的 reward 资产：

  * ``yanzhiti.agents.experience.reward``  —— 过程奖励 PRM
      （步骤级可验证奖励，RLVR 思路，见 reward.py）
  * ``yanzhiti.agents.evolution.graded_reward`` —— 结果奖励
      （业务 KPI -> [-1,1] reward，见 graded_reward.py）

本脚本把这两套资产组合成一个 **Polar 兼容的 reward 函数**，输入一条 rollout
的轨迹（reasoning_trace + 业务 KPI），输出 Polar 期望的标量 score。
这样阶段 2（reward 桥接）几乎零新开发量，直接复用项目已有逻辑。

用法（作为 Polar task 的 reward 脚本入口）
----------------------------------------
    python scripts/polar_reward_bridge.py --trace trace.json --kpis kpis.json

其中 trace.json 形如：
    {
      "reasoning_trace": [
        {"phase": "think", "text": "...", "outcome_correct": true},
        {"phase": "tool",  "text": "...", "outcome_correct": false}
      ],
      "domain": "fintech"
    }
kpis.json 形如：
    {"approval_rate": 0.42, "profit": 1200}

score 计算（组合公式）
---------------------
    score = w_process * genuine_ratio      # 过程奖励（真推理占比）
          + w_outcome * graded_reward       # 结果奖励（业务 KPI 合成）
两者均裁剪到 [-1, 1]，默认权重 w_process=0.6, w_outcome=0.4。

注意：本脚本只负责"计算 reward 标量"，真正把轨迹喂给 trainer 做权重级 GRPO
更新由 Polar（Slime / NeMoRL / VERL）完成；详见
docs/polar_integration_assessment.md 阶段 3。
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from typing import Any

# 复用项目现成 reward 资产（保持与 yanzhiticore / yanzhiti 同构）
# 若 yanzhiti 包未安装，提供空实现避免 ImportError
try:
    from yanzhiti.agents.experience.reward import aggregate_reward
    from yanzhiti.agents.evolution.graded_reward import GradedReward
except ImportError:
    def aggregate_reward(*args, **kwargs):
        logger.warning("yanzhiti reward 模块不可用，使用空实现")
        return 0.0

    class GradedReward:
        def __init__(self, *args, **kwargs):
            pass
        def observe_outcome(self, rule_ids=None, kpis=None):
            return 0.0

logger = logging.getLogger(__name__)

# reward 组合权重（过程奖励 vs 结果奖励）
_W_PROCESS = 0.6
_W_OUTCOME = 0.4


def compute_reward(
    *,
    reasoning_trace: list[dict] | None = None,
    kpis: dict[str, float] | None = None,
    domain: str = "generic",
) -> float:
    """组合过程奖励与结果奖励，输出 Polar 期望的标量 score ∈ [-1, 1]。

    Args:
        reasoning_trace: 推理链逐步记录（含 outcome_correct 字段）。
        kpis: 业务 KPI 字典（如 approval_rate / profit）。
        domain: 业务域，决定 GradedReward 的 KPI 权重。

    Returns:
        float: 裁剪到 [-1, 1] 的组合 reward。
    """
    # 1) 过程奖励：真推理占比（genuine_ratio ∈ [0,1]）
    process_score = 0.0
    if reasoning_trace:
        agg = aggregate_reward(reasoning_trace)
        # genuine_ratio ∈ [0,1]，映射到 [-1,1]（0.5 中性）
        process_score = (agg["genuine_ratio"] - 0.5) * 2.0

    # 2) 结果奖励：业务 KPI 合成（已裁剪到 [-1,1]）
    outcome_score = 0.0
    if kpis:
        rw = GradedReward(domain=domain)
        outcome_score = rw.observe_outcome(rule_ids=[], kpis=kpis)

    # 3) 加权组合并裁剪
    combined = _W_PROCESS * process_score + _W_OUTCOME * outcome_score
    return max(-1.0, min(1.0, combined))


def _load_json(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Polar reward bridge")
    parser.add_argument("--trace", required=True, help="rollout 轨迹 JSON 路径")
    parser.add_argument("--kpis", default=None, help="业务 KPI JSON 路径（可选）")
    parser.add_argument(
        "--domain", default="generic",
        help="业务域（决定 GradedReward KPI 权重）",
    )
    args = parser.parse_args(argv)

    trace_doc = _load_json(args.trace)
    reasoning_trace = trace_doc.get("reasoning_trace")
    domain = trace_doc.get("domain", args.domain)

    kpis: dict[str, float] = {}
    if args.kpis:
        kpis = _load_json(args.kpis)

    score = compute_reward(
        reasoning_trace=reasoning_trace,
        kpis=kpis,
        domain=domain,
    )
    # Polar task 通常以 JSON 读取 reward 脚本的 stdout
    print(json.dumps({"reward": score}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    sys.exit(main())
