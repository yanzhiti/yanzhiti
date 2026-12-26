# -*- coding: utf-8 -*-
"""蓝图认知架构运行时状态聚合（decoupled 数据源）。

供 ``/api/agents/{agentId}/cognitive-state`` 序列化输出，前端用于「认知偏好可视化」。
设计原则：只读**持久化存储**（机器级全局），不依赖活动 agent 实例，避免与
Workspace/ServiceManager 内部耦合。包含：
- G 稀疏路由：开关 + 最近一次决策（若已落盘）
- H 主动推断/预测编码：长期用户模型意图分布（ExperienceStore 持久化）+ 开关
- P1-D 世界模型：最近推演 + 历史日志
- 启发③ 原则耦合：含跨实例回流的 ``PREF:<cluster>`` 共现簇
- 启发⑤ 演化反思：最近一次快照（若已落盘）
"""

from __future__ import annotations

from typing import Any, Optional

from . import active_inference, sparse_routing, world_model_plan
from .evolution_reflection import enabled as reflection_enabled
from .experience import store as _exp_store
from .growth.principle_coupling import PrincipleCouplingAnalyzer, enabled as coupling_enabled
from .world_model_plan import load_world_model_log


def build_cognitive_state(user_id: str = "default") -> dict:
    """聚合认知架构运行时状态（基于持久化存储，无需活动 agent 实例）。"""
    # H 长期用户模型意图分布（跨会话持久化）
    prior_dist: dict = {}
    try:
        prior = active_inference.get_prior()
        store = _exp_store.ExperienceStore()
        active_inference.load_user_model(store, user_id, prior)
        prior_dist = prior.distribution()
    except Exception:
        prior_dist = {}

    # 启发③ 原则耦合（含跨实例回流的 PREF:<cluster>）
    coupling = None
    if coupling_enabled():
        try:
            analyzer = PrincipleCouplingAnalyzer.load()
            report = analyzer.analyze(min_cooccurrence=1)
            coupling = {
                "clusters": report.clusters,
                "joint_promote": report.joint_promote,
                "joint_prune": report.joint_prune,
            }
        except Exception:
            coupling = None

    return {
        "enabled": {
            "sparse_routing": sparse_routing.enabled(),
            "active_inference": active_inference.enabled(),
            "world_model": world_model_plan.enabled(),
            "principle_coupling": coupling_enabled(),
            "evolution_reflection": reflection_enabled(),
        },
        "sparse_routing": {
            "top_k": sparse_routing.top_k(),
            "min_score": sparse_routing.min_score(),
        },
        "active_inference": {
            "user_model_prior": prior_dist,
            "personalization_hint": active_inference.personalization_hint_from_dist(prior_dist),
        },
        "world_model": {
            "last_simulation": (world_model_plan.load_world_model_log(limit=1) or [None])[0],
            "log": load_world_model_log(limit=20),
        },
        "principle_coupling": coupling,
        "reflection_enabled": reflection_enabled(),
    }
