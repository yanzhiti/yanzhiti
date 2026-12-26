# -*- coding: utf-8 -*-
"""Bidders - 完整Bidder集（M1→M2→M3渐进）.

M1（3个）— 最小可行集：
1. SafetyVetoBidder — 安全是不可妥协的底线
2. CostVetoBidder — 成本控制是用户最关心的
3. ModelBidder — 模型选择是最高频的优化决策

M2（+3个）— 10轮调研驱动升级：
4. AntiCollusionBidder — LLM Agent会自发合谋
5. IntentConsistencyBidder — 防"良性子任务分解"攻击
6. MCPSafetyBidder — MCP工具安全守门人

M3（+1个）— 通信资源：
7. CommunicationBidder — 战略性沉默
"""

from .safety_veto_bidder import SafetyVetoBidder
from .cost_veto_bidder import CostVetoBidder
from .model_bidder import ModelBidder
from .anti_collusion_bidder import AntiCollusionBidder
from .intent_consistency_bidder import IntentConsistencyBidder
from .mcp_safety_bidder import MCPSafetyBidder
from .communication_bidder import CommunicationBidder

__all__ = [
    # M1
    "SafetyVetoBidder",
    "CostVetoBidder",
    "ModelBidder",
    # M2 — 10轮调研驱动
    "AntiCollusionBidder",
    "IntentConsistencyBidder",
    "MCPSafetyBidder",
    # M3 — 通信资源
    "CommunicationBidder",
]
