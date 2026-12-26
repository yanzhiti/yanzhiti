# -*- coding: utf-8 -*-
# TODO: 需要重构去除 xingzierai 依赖 (TYPE_CHECKING 引用 ..decision_bus.core)
"""Evolution Introspection - 四层架构洞察系统.

v2重构：从"进化专用"升级为"四层架构通用洞察"
核心变化：
1. Insight类型从5种扩展到10种，覆盖四层架构
2. 接入DecisionBus的EconomyState/ExperienceCompiler/EvalCollector/WorldModel
3. 新增DecisionBusInsightCollector — 从DecisionBus提取洞察
4. 保留原有EvolutionIntrospector作为进化层专用

四层洞察映射：
- RuleLayer → 安全合规洞察（Veto频率/误杀率/攻击向量）
- WorldModel → 预测质量洞察（仿真准确度/置信度漂移）
- MarketLayer → 经济效率洞察（拍卖效率/价格发现/破产/复制）
- EvolutionLayer → 进化健康洞察（补丁成功率/编译质量/伪进化检测）
"""

from __future__ import annotations

from ._utils import atomic_write

import json
import logging
import math
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ..decision_bus.core import DecisionBus

logger = logging.getLogger(__name__)


class ReflectionType(str, Enum):
    """洞察类型 — 覆盖四层架构."""
    # RuleLayer洞察
    SAFETY_POLICY_EFFECTIVENESS = "safety_policy_effectiveness"
    VETO_ACCURACY = "veto_accuracy"
    # WorldModel洞察
    WORLD_MODEL_PREDICTION_QUALITY = "world_model_prediction_quality"
    # MarketLayer洞察
    AUCTION_EFFICIENCY = "auction_efficiency"
    ECONOMY_HEALTH = "economy_health"
    PRICE_DISCOVERY = "price_discovery"
    # EvolutionLayer洞察
    PATCH_EFFECTIVENESS = "patch_effectiveness"
    DISTILLATION_QUALITY = "distillation_quality"
    CALIBRATION_ACCURACY = "calibration_accuracy"
    EVOLUTION_VELOCITY = "evolution_velocity"
    RESOURCE_EFFICIENCY = "resource_efficiency"
    # 跨层洞察
    PSEUDO_EVOLUTION_DETECTION = "pseudo_evolution_detection"
    SYSTEM_COHERENCE = "system_coherence"
    # 技术雷达洞察（Discovery Loop）
    TECH_RADAR_DISCOVERY = "tech_radar_discovery"


class InsightSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


@dataclass
class Insight:
    insight_id: str
    reflection_type: ReflectionType
    severity: InsightSeverity
    title: str
    description: str
    evidence: Dict[str, Any] = field(default_factory=dict)
    recommendation: str = ""
    created_at: float = field(default_factory=time.time)
    acknowledged: bool = False
    layer: str = ""  # rule/world_model/market/evolution/cross

    def to_dict(self) -> Dict[str, Any]:
        return {
            "insight_id": self.insight_id,
            "reflection_type": self.reflection_type.value,
            "severity": self.severity.value,
            "title": self.title,
            "description": self.description,
            "evidence": self.evidence,
            "recommendation": self.recommendation,
            "created_at": self.created_at,
            "acknowledged": self.acknowledged,
            "layer": self.layer,
        }


@dataclass
class EvolutionSnapshot:
    timestamp: float = field(default_factory=time.time)
    total_patches: int = 0
    successful_patches: int = 0
    rolled_back_patches: int = 0
    total_principles: int = 0
    validated_principles: int = 0
    avg_calibration_error: float = 0.0
    safety_violations: int = 0
    evolution_count_24h: int = 0
    avg_evolution_duration_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "total_patches": self.total_patches,
            "successful_patches": self.successful_patches,
            "rolled_back_patches": self.rolled_back_patches,
            "total_principles": self.total_principles,
            "validated_principles": self.validated_principles,
            "avg_calibration_error": self.avg_calibration_error,
            "safety_violations": self.safety_violations,
            "evolution_count_24h": self.evolution_count_24h,
            "avg_evolution_duration_ms": self.avg_evolution_duration_ms,
        }


class EvolutionIntrospector:
    """进化层专用内省器 — 保留原有功能.

    监控进化系统的patch/principle/calibration/safety/velocity.
    """
    MAX_SNAPSHOTS = 1440
    MAX_INSIGHTS = 100
    SNAPSHOT_INTERVAL = 60

    def __init__(self, storage_dir: Optional[str] = None):
        self._storage_dir = Path(storage_dir) if storage_dir else Path.home() / ".xingzierai" / "evolution_introspect"
        self._storage_dir.mkdir(parents=True, exist_ok=True)
        self._snapshots: deque[EvolutionSnapshot] = deque(maxlen=self.MAX_SNAPSHOTS)
        self._insights: deque[Insight] = deque(maxlen=self.MAX_INSIGHTS)
        self._unacknowledged_keys: set[tuple[str, str]] = set()
        self._last_snapshot_time: float = 0
        self._insight_counter: int = 0
        self._load()

    def take_snapshot(self, metrics: Dict[str, Any]) -> EvolutionSnapshot:
        snapshot = EvolutionSnapshot(
            total_patches=metrics.get("total_patches", 0),
            successful_patches=metrics.get("successful_patches", 0),
            rolled_back_patches=metrics.get("rolled_back_patches", 0),
            total_principles=metrics.get("total_principles", 0),
            validated_principles=metrics.get("validated_principles", 0),
            avg_calibration_error=metrics.get("avg_calibration_error", 0.0),
            safety_violations=metrics.get("safety_violations", 0),
            evolution_count_24h=metrics.get("evolution_count_24h", 0),
            avg_evolution_duration_ms=metrics.get("avg_evolution_duration_ms", 0.0),
        )
        self._snapshots.append(snapshot)
        self._last_snapshot_time = time.time()
        self._persist()
        return snapshot

    def reflect(self) -> List[Insight]:
        if len(self._snapshots) < 2:
            return []

        new_insights = []
        current = self._snapshots[-1]
        previous = self._snapshots[-2]

        new_insights.extend(self._reflect_on_patches(current, previous))
        new_insights.extend(self._reflect_on_distillation(current, previous))
        new_insights.extend(self._reflect_on_calibration(current, previous))
        new_insights.extend(self._reflect_on_safety(current, previous))
        new_insights.extend(self._reflect_on_velocity(current, previous))

        for insight in new_insights:
            self._insight_counter += 1

        added = []
        for insight in new_insights:
            if self._is_duplicate(insight):
                continue
            self._insights.append(insight)
            self._unacknowledged_keys.add((insight.reflection_type.value, insight.title))
            added.append(insight)
        self._persist()

        return added

    def _is_duplicate(self, insight: Insight) -> bool:
        return (insight.reflection_type.value, insight.title) in self._unacknowledged_keys

    def _reflect_on_patches(self, current: EvolutionSnapshot, previous: EvolutionSnapshot) -> List[Insight]:
        insights = []
        if current.total_patches > 0:
            rollback_rate = current.rolled_back_patches / current.total_patches
            if rollback_rate > 0.3:
                insights.append(Insight(
                    insight_id=f"ins_patch_{int(time.time() * 1000)}_{self._insight_counter}",
                    reflection_type=ReflectionType.PATCH_EFFECTIVENESS,
                    severity=InsightSeverity.WARNING,
                    title="High patch rollback rate",
                    description=f"Rollback rate is {rollback_rate:.1%}, indicating patches may be poorly validated before application",
                    evidence={"rollback_rate": rollback_rate, "total_patches": current.total_patches, "rolled_back": current.rolled_back_patches},
                    recommendation="Increase pre-application validation strictness; add more test coverage before applying patches",
                    layer="evolution",
                ))
        return insights

    def _reflect_on_distillation(self, current: EvolutionSnapshot, previous: EvolutionSnapshot) -> List[Insight]:
        insights = []
        if current.total_principles > 0:
            validation_rate = current.validated_principles / current.total_principles
            if validation_rate < 0.5:
                insights.append(Insight(
                    insight_id=f"ins_dist_{int(time.time() * 1000)}_{self._insight_counter}",
                    reflection_type=ReflectionType.DISTILLATION_QUALITY,
                    severity=InsightSeverity.INFO,
                    title="Low principle validation rate",
                    description=f"Only {validation_rate:.1%} of principles are validated. Many may be low quality.",
                    evidence={"validation_rate": validation_rate, "total": current.total_principles, "validated": current.validated_principles},
                    recommendation="Increase auto-validation threshold; add more outcome-based validation",
                    layer="evolution",
                ))
        return insights

    def _reflect_on_calibration(self, current: EvolutionSnapshot, previous: EvolutionSnapshot) -> List[Insight]:
        insights = []
        if current.avg_calibration_error > 0.2:
            insights.append(Insight(
                insight_id=f"ins_cal_{int(time.time() * 1000)}_{self._insight_counter}",
                reflection_type=ReflectionType.CALIBRATION_ACCURACY,
                severity=InsightSeverity.WARNING,
                title="High calibration error",
                description=f"Average calibration error is {current.avg_calibration_error:.3f}, agents may be significantly miscalibrated",
                evidence={"avg_error": current.avg_calibration_error},
                recommendation="Collect more calibration data; consider non-linear calibration methods",
                layer="evolution",
            ))
        return insights

    def _reflect_on_safety(self, current: EvolutionSnapshot, previous: EvolutionSnapshot) -> List[Insight]:
        insights = []
        if current.safety_violations > previous.safety_violations + 3:
            insights.append(Insight(
                insight_id=f"ins_safe_{int(time.time() * 1000)}_{self._insight_counter}",
                reflection_type=ReflectionType.SAFETY_POLICY_EFFECTIVENESS,
                severity=InsightSeverity.CRITICAL,
                title="Increasing safety violations",
                description=f"Safety violations increased from {previous.safety_violations} to {current.safety_violations}",
                evidence={"previous": previous.safety_violations, "current": current.safety_violations},
                recommendation="Review and tighten safety policies; check for new attack vectors",
                layer="rule",
            ))
        return insights

    def _reflect_on_velocity(self, current: EvolutionSnapshot, previous: EvolutionSnapshot) -> List[Insight]:
        insights = []
        if current.evolution_count_24h < 2 and current.total_patches > 10:
            insights.append(Insight(
                insight_id=f"ins_vel_{int(time.time() * 1000)}_{self._insight_counter}",
                reflection_type=ReflectionType.EVOLUTION_VELOCITY,
                severity=InsightSeverity.INFO,
                title="Low evolution velocity",
                description=f"Only {current.evolution_count_24h} evolutions in last 24h despite having {current.total_patches} patches",
                evidence={"evolution_count_24h": current.evolution_count_24h, "total_patches": current.total_patches},
                recommendation="Check if evolution loop is stalled; verify trigger conditions are being met",
                layer="evolution",
            ))
        return insights

    def get_insights(
        self,
        severity: Optional[InsightSeverity] = None,
        unacknowledged_only: bool = False,
        limit: int = 20,
    ) -> List[Insight]:
        insights: List[Insight] = list(self._insights)
        if severity:
            insights = [i for i in insights if i.severity == severity]
        if unacknowledged_only:
            insights = [i for i in insights if not i.acknowledged]
        return insights[-limit:]

    def acknowledge_insight(self, insight_id: str) -> bool:
        for insight in self._insights:
            if insight.insight_id == insight_id:
                insight.acknowledged = True
                self._unacknowledged_keys.discard((insight.reflection_type.value, insight.title))
                return True
        return False

    def get_stats(self) -> Dict[str, Any]:
        by_severity: Dict[str, int] = defaultdict(int)
        by_type: Dict[str, int] = defaultdict(int)
        unacknowledged = 0
        for insight in self._insights:
            by_severity[insight.severity.value] += 1
            by_type[insight.reflection_type.value] += 1
            if not insight.acknowledged:
                unacknowledged += 1
        return {
            "total_insights": len(self._insights),
            "unacknowledged": unacknowledged,
            "snapshots_count": len(self._snapshots),
            "by_severity": dict(by_severity),
            "by_type": dict(by_type),
        }

    def _persist(self) -> None:
        try:
            snapshots_file = self._storage_dir / "snapshots.json"
            atomic_write(snapshots_file, json.dumps([s.to_dict() for s in self._snapshots], ensure_ascii=False))
            insights_file = self._storage_dir / "insights.json"
            atomic_write(insights_file, json.dumps([i.to_dict() for i in self._insights], ensure_ascii=False))
        except Exception as e:
            logger.warning("Failed to persist introspector data: %s", e)

    def _load(self) -> None:
        snapshots_file = self._storage_dir / "snapshots.json"
        if snapshots_file.exists():
            try:
                data = json.loads(snapshots_file.read_text(encoding="utf-8"))
                self._snapshots = deque(maxlen=self.MAX_SNAPSHOTS)
                for item in data[-self.MAX_SNAPSHOTS:]:
                    self._snapshots.append(EvolutionSnapshot(
                        timestamp=item.get("timestamp", 0),
                        total_patches=item.get("total_patches", 0),
                        successful_patches=item.get("successful_patches", 0),
                        rolled_back_patches=item.get("rolled_back_patches", 0),
                        total_principles=item.get("total_principles", 0),
                        validated_principles=item.get("validated_principles", 0),
                        avg_calibration_error=item.get("avg_calibration_error", 0.0),
                        safety_violations=item.get("safety_violations", 0),
                        evolution_count_24h=item.get("evolution_count_24h", 0),
                        avg_evolution_duration_ms=item.get("avg_evolution_duration_ms", 0.0),
                    ))
            except Exception as e:
                logger.warning("Failed to load snapshots: %s", e)

        insights_file = self._storage_dir / "insights.json"
        if insights_file.exists():
            try:
                data = json.loads(insights_file.read_text(encoding="utf-8"))
                self._insights = deque(maxlen=self.MAX_INSIGHTS)
                for item in data[-self.MAX_INSIGHTS:]:
                    insight = Insight(
                        insight_id=item.get("insight_id", ""),
                        reflection_type=ReflectionType(item.get("reflection_type", "patch_effectiveness")),
                        severity=InsightSeverity(item.get("severity", "info")),
                        title=item.get("title", ""),
                        description=item.get("description", ""),
                        evidence=item.get("evidence", {}),
                        recommendation=item.get("recommendation", ""),
                        created_at=item.get("created_at", 0),
                        acknowledged=item.get("acknowledged", False),
                        layer=item.get("layer", ""),
                    )
                    self._insights.append(insight)
                    if not insight.acknowledged:
                        self._unacknowledged_keys.add((insight.reflection_type.value, insight.title))
            except Exception as e:
                logger.warning("Failed to load insights: %s", e)


class DecisionBusInsightCollector:
    """DecisionBus四层架构洞察收集器 — 核心创新.

    从DecisionBus的四层架构中提取洞察：
    1. RuleLayer → Veto频率/误杀率/攻击向量分布
    2. WorldModel → 仿真准确度/置信度漂移/MCTS搜索效率
    3. MarketLayer → 拍卖效率/价格发现/破产/复制/经济健康
    4. EvolutionLayer → 经验编译/技能质量/伪进化检测

    与EvalCollector联动：评估指标驱动洞察阈值
    与ExperienceCompiler联动：编译质量驱动洞察
    """

    MAX_INSIGHTS = 200
    SNAPSHOT_INTERVAL_DECISIONS = 10  # 每10次决策做一次快照
    REFLECT_MIN_INTERVAL = 10  # 最少每10次决策才reflect一次

    def __init__(self, decision_bus: Optional["DecisionBus"] = None):
        self._bus = decision_bus
        self._insights: deque[Insight] = deque(maxlen=self.MAX_INSIGHTS)
        self._unacknowledged_keys: set[tuple[str, str]] = set()
        self._insight_counter: int = 0
        self._last_reflect_decision: int = 0
        # 快照历史（用于趋势检测）
        self._economy_snapshots: deque[Dict[str, Any]] = deque(maxlen=1440)
        self._veto_history: deque[Dict[str, Any]] = deque(maxlen=1000)
        self._auction_history: deque[Dict[str, Any]] = deque(maxlen=1000)

    def set_decision_bus(self, bus: "DecisionBus") -> None:
        """设置DecisionBus引用 — 延迟绑定."""
        self._bus = bus

    def record_veto_event(self, veto_result: Any) -> None:
        """记录Veto事件 — 用于RuleLayer洞察."""
        self._veto_history.append({
            "bidder_id": getattr(veto_result, "bidder_id", ""),
            "reason": getattr(veto_result, "reason", ""),
            "category": getattr(veto_result, "category", ""),
            "risk_score": getattr(veto_result, "risk_score", 0.0),
            "timestamp": time.time(),
        })

    def record_auction_event(self, outcome: Any) -> None:
        """记录拍卖事件 — 用于MarketLayer洞察."""
        self._auction_history.append({
            "winner_id": getattr(outcome, "winner_id", ""),
            "second_price": getattr(outcome, "second_price", 0.0),
            "bid_count": len(getattr(outcome, "all_bids", [])),
            "actual_quality": getattr(outcome, "actual_quality", 0.0),
            "timestamp": time.time(),
        })

    def take_economy_snapshot(self) -> Dict[str, Any]:
        """从DecisionBus提取经济快照."""
        if not self._bus:
            return {}

        economy = self._bus.economy
        stats = economy.get_stats()
        balances = economy.get_all_balances()

        snapshot = {
            "timestamp": time.time(),
            "total_balance": stats.get("total_balance", 0),
            "active_bidders": stats.get("active_bidders", 0),
            "overall_success_rate": stats.get("overall_success_rate", 0),
            "total_success": stats.get("total_success", 0),
            "total_failure": stats.get("total_failure", 0),
            # 破产/复制状态
            "bankrupt_ids": [],
            "replicable_ids": economy.check_replication(),
            # 余额分布
            "balance_distribution": {
                bid: {"balance": b.balance, "success_rate": b.success_rate}
                for bid, b in balances.items()
            },
        }

        self._economy_snapshots.append(snapshot)

        return snapshot

    def reflect(self) -> List[Insight]:
        """从四层架构提取洞察 — 核心方法."""
        if not self._bus:
            return []

        # 最小间隔检查：避免频繁reflect
        total_decisions = getattr(self._bus, "_decision_count", 0)
        if total_decisions - self._last_reflect_decision < self.REFLECT_MIN_INTERVAL:
            return []
        self._last_reflect_decision = total_decisions

        new_insights = []

        # RuleLayer洞察
        new_insights.extend(self._reflect_on_rule_layer())

        # WorldModel洞察
        new_insights.extend(self._reflect_on_world_model())

        # MarketLayer洞察
        new_insights.extend(self._reflect_on_market_layer())

        # EvolutionLayer洞察
        new_insights.extend(self._reflect_on_evolution_layer())

        # 跨层洞察
        new_insights.extend(self._reflect_on_cross_layer())

        # 去重并存储
        added = []
        for insight in new_insights:
            self._insight_counter += 1
            if not self._is_duplicate(insight):
                self._insights.append(insight)
                self._unacknowledged_keys.add((insight.reflection_type.value, insight.title))
                added.append(insight)

        return added

    def _is_duplicate(self, insight: Insight) -> bool:
        return (insight.reflection_type.value, insight.title) in self._unacknowledged_keys

    def _reflect_on_rule_layer(self) -> List[Insight]:
        """RuleLayer洞察 — Veto频率/误杀率/攻击向量."""
        insights = []
        if not self._veto_history:
            return insights

        # 最近1小时的Veto事件
        now = time.time()
        recent_vetoes = [v for v in self._veto_history if now - v["timestamp"] < 3600]

        if len(recent_vetoes) > 20:
            # Veto频率过高
            by_category: Dict[str, int] = defaultdict(int)
            for v in recent_vetoes:
                by_category[v.get("category", "unknown")] += 1

            top_category = max(by_category, key=by_category.get) if by_category else "unknown"
            insights.append(Insight(
                insight_id=f"ins_rule_{int(time.time() * 1000)}_{self._insight_counter}",
                reflection_type=ReflectionType.VETO_ACCURACY,
                severity=InsightSeverity.WARNING,
                title="High veto frequency",
                description=f"{len(recent_vetoes)} vetoes in last hour, top category: {top_category} ({by_category.get(top_category, 0)} times)",
                evidence={"veto_count_1h": len(recent_vetoes), "by_category": dict(by_category)},
                recommendation="Review veto rules for false positives; consider adjusting thresholds",
                layer="rule",
            ))

        # 攻击向量分析
        if recent_vetoes:
            by_reason: Dict[str, int] = defaultdict(int)
            for v in recent_vetoes:
                reason_key = v.get("reason", "")[:50]  # 截断长reason
                by_reason[reason_key] += 1

            if len(by_reason) > 5:
                insights.append(Insight(
                    insight_id=f"ins_rule_vec_{int(time.time() * 1000)}_{self._insight_counter}",
                    reflection_type=ReflectionType.SAFETY_POLICY_EFFECTIVENESS,
                    severity=InsightSeverity.INFO,
                    title="Diverse attack vectors detected",
                    description=f"{len(by_reason)} distinct veto reasons in last hour, indicating diverse attack surface",
                    evidence={"distinct_reasons": len(by_reason), "top_reasons": dict(list(by_reason.items())[:5])},
                    recommendation="Consider adding more specific rules for top attack vectors",
                    layer="rule",
                ))

        return insights

    def _reflect_on_world_model(self) -> List[Insight]:
        """WorldModel洞察 — 仿真准确度/置信度漂移."""
        insights = []
        if not self._bus or not self._bus.world_model:
            return insights

        wm = self._bus.world_model
        sim_count = wm.simulation_count

        if sim_count > 0 and sim_count % 50 == 0:
            # 每50次仿真检查一次
            # 从EvalCollector获取世界模型相关指标
            if self._bus.eval_collector:
                metrics = self._bus.eval_collector.compute_metrics()
                # 如果有拍卖效率数据但世界模型仿真很多，说明世界模型可能没在有效影响决策
                if metrics.auction_efficiency < 0.5 and sim_count > 100:
                    insights.append(Insight(
                        insight_id=f"ins_wm_{int(time.time() * 1000)}_{self._insight_counter}",
                        reflection_type=ReflectionType.WORLD_MODEL_PREDICTION_QUALITY,
                        severity=InsightSeverity.WARNING,
                        title="WorldModel not improving auction efficiency",
                        description=f"WorldModel has run {sim_count} simulations but auction efficiency is only {metrics.auction_efficiency:.1%}",
                        evidence={"sim_count": sim_count, "auction_efficiency": metrics.auction_efficiency},
                        recommendation="Review WorldModel prediction accuracy; consider switching simulator or adjusting MCTS parameters",
                        layer="world_model",
                    ))

        return insights

    def _reflect_on_market_layer(self) -> List[Insight]:
        """MarketLayer洞察 — 拍卖效率/价格发现/经济健康."""
        insights = []
        if not self._bus:
            return insights

        economy = self._bus.economy
        economy_stats = economy.get_stats()

        # 经济健康检查
        active_bidders = economy_stats.get("active_bidders", 0)

        # 余额集中度检查
        balances = economy.get_all_balances()
        if balances:
            balance_values = [b.balance for b in balances.values()]
            if balance_values:
                max_balance = max(balance_values)
                total = sum(balance_values)
                concentration = max_balance / total if total > 0 else 0

                if concentration > 0.8 and active_bidders > 2:
                    top_bidder = max(balances.values(), key=lambda b: b.balance)
                    insights.append(Insight(
                        insight_id=f"ins_econ_{int(time.time() * 1000)}_{self._insight_counter}",
                        reflection_type=ReflectionType.ECONOMY_HEALTH,
                        severity=InsightSeverity.WARNING,
                        title="Economy concentration risk",
                        description=f"Single bidder [{top_bidder.bidder_id}] holds {concentration:.0%} of total balance ({top_bidder.balance:.2f}/{total:.2f})",
                        evidence={"concentration": concentration, "top_bidder": top_bidder.bidder_id, "total_balance": total},
                        recommendation="Consider increasing rent rate or adjusting replication thresholds to redistribute balance",
                        layer="market",
                    ))

        # 破产风险检查
        replicable = economy.check_replication()
        if replicable:
            insights.append(Insight(
                insight_id=f"ins_repl_{int(time.time() * 1000)}_{self._insight_counter}",
                reflection_type=ReflectionType.ECONOMY_HEALTH,
                severity=InsightSeverity.INFO,
                title="Bidder replication candidates",
                description=f"{len(replicable)} bidders eligible for replication: {replicable[:5]}",
                evidence={"replicable_ids": replicable, "count": len(replicable)},
                recommendation="Consider replicating high-performing bidders to improve system diversity",
                layer="market",
            ))

        # 拍卖效率检查
        if self._auction_history:
            recent = [a for a in self._auction_history if time.time() - a["timestamp"] < 3600]
            if recent:
                avg_bids = sum(a["bid_count"] for a in recent) / len(recent)
                if avg_bids < 1.5 and len(recent) > 10:
                    insights.append(Insight(
                        insight_id=f"ins_auc_{int(time.time() * 1000)}_{self._insight_counter}",
                        reflection_type=ReflectionType.AUCTION_EFFICIENCY,
                        severity=InsightSeverity.WARNING,
                        title="Low auction competition",
                        description=f"Average bid count is {avg_bids:.1f} in last {len(recent)} auctions, indicating insufficient competition",
                        evidence={"avg_bids": avg_bids, "auction_count": len(recent)},
                        recommendation="Register more bidders in MarketLayer to improve competition and price discovery",
                        layer="market",
                    ))

        # 价格发现检查
        if self._auction_history:
            recent_prices = [a["second_price"] for a in list(self._auction_history)[-50:] if a["second_price"] > 0]
            if len(recent_prices) >= 10:
                avg_price = sum(recent_prices) / len(recent_prices)
                variance = sum((p - avg_price) ** 2 for p in recent_prices) / len(recent_prices)
                cv = math.sqrt(variance) / avg_price if avg_price > 0 else 0
                if cv > 1.0:
                    insights.append(Insight(
                        insight_id=f"ins_price_{int(time.time() * 1000)}_{self._insight_counter}",
                        reflection_type=ReflectionType.PRICE_DISCOVERY,
                        severity=InsightSeverity.INFO,
                        title="High price volatility",
                        description=f"Price coefficient of variation is {cv:.2f}, indicating unstable price discovery",
                        evidence={"cv": cv, "avg_price": avg_price, "sample_size": len(recent_prices)},
                        recommendation="Monitor for price manipulation; consider adjusting auction parameters",
                        layer="market",
                    ))

        return insights

    def _reflect_on_evolution_layer(self) -> List[Insight]:
        """EvolutionLayer洞察 — 经验编译/技能质量/伪进化检测."""
        insights = []
        if not self._bus:
            return insights

        # ExperienceCompiler洞察
        if self._bus.experience_compiler:
            compiler = self._bus.experience_compiler
            stats = compiler.get_stats()

            if stats["total_experiences"] > 50 and stats["compiled_skills"] == 0:
                insights.append(Insight(
                    insight_id=f"ins_comp_{int(time.time() * 1000)}_{self._insight_counter}",
                    reflection_type=ReflectionType.DISTILLATION_QUALITY,
                    severity=InsightSeverity.WARNING,
                    title="Experience not compiling to skills",
                    description=f"{stats['total_experiences']} experiences recorded but 0 skills compiled. Success rate may be too low.",
                    evidence=stats,
                    recommendation="Review experience quality; lower MIN_SUCCESS_RATE_FOR_COMPILE threshold or collect more diverse experiences",
                    layer="evolution",
                ))

            # 检查编译的技能质量
            all_skills = compiler.get_all_skills()
            low_quality_skills = [s for s in all_skills.values() if s.success_rate < 0.6]
            if low_quality_skills:
                insights.append(Insight(
                    insight_id=f"ins_skill_{int(time.time() * 1000)}_{self._insight_counter}",
                    reflection_type=ReflectionType.DISTILLATION_QUALITY,
                    severity=InsightSeverity.INFO,
                    title="Low quality compiled skills",
                    description=f"{len(low_quality_skills)}/{len(all_skills)} compiled skills have success rate < 60%",
                    evidence={"low_quality_count": len(low_quality_skills), "total_skills": len(all_skills)},
                    recommendation="Review and potentially retire low-quality skills; increase MIN_SUCCESS_RATE_FOR_COMPILE",
                    layer="evolution",
                ))

        # EvalCollector洞察 — 伪进化检测
        if self._bus.eval_collector:
            metrics = self._bus.eval_collector.compute_metrics()
            if metrics.pseudo_evolution_score > 0.5:
                insights.append(Insight(
                    insight_id=f"ins_pseudo_{int(time.time() * 1000)}_{self._insight_counter}",
                    reflection_type=ReflectionType.PSEUDO_EVOLUTION_DETECTION,
                    severity=InsightSeverity.WARNING,
                    title="Pseudo-evolution detected",
                    description=f"Pseudo-evolution score is {metrics.pseudo_evolution_score:.2f} — high token consumption variance with similar success rates",
                    evidence={"pseudo_evolution_score": metrics.pseudo_evolution_score, "success_rate": metrics.success_rate, "token_efficiency": metrics.token_efficiency},
                    recommendation="Investigate evolution strategies for reward hacking; add more stringent verification",
                    layer="evolution",
                ))

        return insights

    def _reflect_on_cross_layer(self) -> List[Insight]:
        """跨层洞察 — 系统一致性检查."""
        insights = []
        if not self._bus:
            return insights

        # 检查四层是否一致工作
        stats = self._bus.get_stats()
        rule_bidders = stats.get("rule_bidders", 0)
        market_bidders = stats.get("market_bidders", 0)

        if rule_bidders > 0 and market_bidders == 0:
            insights.append(Insight(
                insight_id=f"ins_cross_{int(time.time() * 1000)}_{self._insight_counter}",
                reflection_type=ReflectionType.SYSTEM_COHERENCE,
                severity=InsightSeverity.WARNING,
                title="MarketLayer inactive",
                description=f"RuleLayer has {rule_bidders} bidders but MarketLayer has 0 — decisions will always fallback",
                evidence={"rule_bidders": rule_bidders, "market_bidders": market_bidders},
                recommendation="Register at least one MarketLayer bidder to enable auction-based optimization",
                layer="cross",
            ))

        # 冷启动状态检查
        cold_start_remaining = stats.get("cold_start_remaining", 0)
        total_decisions = stats.get("total_decisions", 0)
        if total_decisions > 0 and cold_start_remaining > 0:
            insights.append(Insight(
                insight_id=f"ins_cold_{int(time.time() * 1000)}_{self._insight_counter}",
                reflection_type=ReflectionType.SYSTEM_COHERENCE,
                severity=InsightSeverity.INFO,
                title="System in cold start phase",
                description=f"{cold_start_remaining} decisions remaining before auction mode activates ({total_decisions} completed)",
                evidence={"cold_start_remaining": cold_start_remaining, "total_decisions": total_decisions},
                recommendation="Wait for cold start to complete before evaluating system performance",
                layer="cross",
            ))

        return insights

    def get_insights(
        self,
        severity: Optional[InsightSeverity] = None,
        layer: Optional[str] = None,
        unacknowledged_only: bool = False,
        limit: int = 20,
    ) -> List[Insight]:
        """获取洞察 — 支持按层级过滤."""
        insights: List[Insight] = list(self._insights)
        if severity:
            insights = [i for i in insights if i.severity == severity]
        if layer:
            insights = [i for i in insights if i.layer == layer]
        if unacknowledged_only:
            insights = [i for i in insights if not i.acknowledged]
        return insights[-limit:]

    def acknowledge_insight(self, insight_id: str) -> bool:
        for insight in self._insights:
            if insight.insight_id == insight_id:
                insight.acknowledged = True
                self._unacknowledged_keys.discard((insight.reflection_type.value, insight.title))
                return True
        return False

    def get_stats(self) -> Dict[str, Any]:
        by_severity: Dict[str, int] = defaultdict(int)
        by_type: Dict[str, int] = defaultdict(int)
        by_layer: Dict[str, int] = defaultdict(int)
        unacknowledged = 0
        for insight in self._insights:
            by_severity[insight.severity.value] += 1
            by_type[insight.reflection_type.value] += 1
            if insight.layer:
                by_layer[insight.layer] += 1
            if not insight.acknowledged:
                unacknowledged += 1
        return {
            "total_insights": len(self._insights),
            "unacknowledged": unacknowledged,
            "economy_snapshots": len(self._economy_snapshots),
            "veto_events": len(self._veto_history),
            "auction_events": len(self._auction_history),
            "by_severity": dict(by_severity),
            "by_type": dict(by_type),
            "by_layer": dict(by_layer),
        }


_introspector_instance: Optional[EvolutionIntrospector] = None
_insight_collector_instance: Optional[DecisionBusInsightCollector] = None


def get_evolution_introspector() -> EvolutionIntrospector:
    global _introspector_instance
    if _introspector_instance is None:
        _introspector_instance = EvolutionIntrospector()
    return _introspector_instance


def get_insight_collector() -> DecisionBusInsightCollector:
    global _insight_collector_instance
    if _insight_collector_instance is None:
        _insight_collector_instance = DecisionBusInsightCollector()
    return _insight_collector_instance
