# -*- coding: utf-8 -*-
"""Experience-aware model upgrade router for dual_model_gateway.

When the small model fails at a task (tool loop errors / exceeded max iters /
watchdog timeout), this module elects whether to:
  1. Retry with the large model immediately, OR
  2. Check if a playbook already exists (in which case stay on small model),
  3. Record the outcome for future runs.

Integration point: modify ``dual_model_gateway/gateway.py`` to call
``ExperienceRouter.decide_upgrade()`` before retrying a failed task.
"""

from __future__ import annotations

import logging
import os
import sys
from typing import Optional

logger = logging.getLogger("yzt.dual_model_gateway.experience_router")

_AFFINITY = None


def _affinity_ready() -> bool:
    """Lazily check the evolved route-affinity planner once (cheap hot path)."""
    global _AFFINITY
    if _AFFINITY is None:
        try:
            from auto_evolve.engine import feature_registry
            _AFFINITY = feature_registry.get_feature("experience_route_affinity_planner") is not None
        except Exception:  # noqa: BLE001
            _AFFINITY = False
    return bool(_AFFINITY)

# Allow import from YANZHITI04 src so experience module is reachable
_YANZHITI_SRC = os.environ.get(
    "YANZHITI_SRC",
    os.path.join(os.path.dirname(__file__), "..", "src"),
)
if _YANZHITI_SRC not in sys.path:
    sys.path.insert(0, os.path.abspath(_YANZHITI_SRC))


class ExperienceRouter:
    """Experience-aware routing decisions for small→large model upgrade.

    Config (environment variables):
      - ``YANZHITI_EXP_UPGRADE_ENABLED`` (default "1"): master switch
      - ``YANZHITI_EXP_UPGRADE_MAX_FAILURES`` (default 2): consecutive
        failures before upgrade kicks in
      - ``YANZHITI_EXP_LARGE_MODEL``: model name for the "large" tier
      - ``YANZHITI_EXP_SMALL_MODEL``: model name for the "small" tier
    """

    def __init__(self):
        self._enabled = os.environ.get("YANZHITI_EXP_UPGRADE_ENABLED", "1") not in (
            "0", "false", "False"
        )
        self._max_failures = int(
            os.environ.get("YANZHITI_EXP_UPGRADE_MAX_FAILURES", "2")
        )
        self._large_model = os.environ.get("YANZHITI_EXP_LARGE_MODEL", "")
        self._small_model = os.environ.get("YANZHITI_EXP_SMALL_MODEL", "")
        self._failure_counts: dict[str, int] = {}
        self.last_affinity_plan: Optional[dict] = None
        self.last_router_credit_plan: Optional[dict] = None
        self.last_evidence_calibration: Optional[dict] = None
        self.last_diversity_plan: Optional[dict] = None
        self.last_route_evidence_explainer: Optional[dict] = None
        self.last_channel_pressure_guard: Optional[dict] = None
        self.last_route_decision_audit: Optional[dict] = None
        self.last_route_outcome_attribution: Optional[dict] = None
        self.last_route_candidate_risk_guard: Optional[dict] = None
        self._channel_credit_bias: dict[str, float] = {}
        self._demoted_channels: set[str] = set()

    # ── public API ─────────────────────────────────────────────────

    def should_upgrade(
        self,
        task_signature: str,
        model_tier: str = "small",
        failed: bool = False,
        failure_reason: str = "",
    ) -> bool:
        """Return True if we should retry this task with the large model."""
        if not self._enabled:
            return False
        if model_tier != "small":
            return False
        if not failed:
            self._failure_counts[task_signature] = 0
            return False

        count = self._failure_counts.get(task_signature, 0) + 1
        self._failure_counts[task_signature] = count
        plan = self.plan_affinity(task_signature, count)
        if isinstance(plan, dict) and plan.get("ordered"):
            # 经验亲和度只作为可解释排序证据，升级阈值仍由失败次数决定。
            self.last_affinity_plan = plan
        return count >= self._max_failures

    def plan_route_credit(self, route_records: list, candidate_channels: list,
                          context: Optional[dict] = None) -> Optional[dict]:
        """调用进化能力 route_feedback_credit_planner 生成通道信用排序。"""
        if os.environ.get("YZT_EXP_CREDIT_PLANNER", "1").strip().lower() in ("0", "false", "no"):
            return None
        try:
            from auto_evolve.engine import feature_registry
            return feature_registry.call("route_feedback_credit_planner",
                                         route_records, candidate_channels, context)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] credit planner skipped: %s", exc)
            return None

    def plan_router_feedback_credit(self, route_history: list,
                                    channel_features: Optional[dict] = None,
                                    exploration_budget: float = 0.1) -> Optional[dict]:
        """调用进化能力 router_feedback_credit_planner 生成通道信用画像与优先级。"""
        if os.environ.get("YZT_EXP_ROUTER_CREDIT", "1").strip().lower() in ("0", "false", "no"):
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("router_feedback_credit_planner",
                route_history if isinstance(route_history, list) else [],
                channel_features if isinstance(channel_features, dict) else {},
                exploration_budget,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] router credit planner skipped: %s", exc)
            return None
        if not isinstance(plan, dict) or not isinstance(plan.get("order"), list):
            return None
        self.last_router_credit_plan = plan
        return plan

    def attribute_route_outcome(self, decision: dict, outcome: dict,
                               candidates: Optional[list] = None) -> Optional[dict]:
        """调用进化能力 experience_route_outcome_attributor 归因单次路由结果。"""
        if os.environ.get("YZT_EXP_OUTCOME_ATTRIBUTOR", "1").strip().lower() in (
                "0", "false", "no"):
            return None
        if not isinstance(decision, dict) or not isinstance(outcome, dict):
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("experience_route_outcome_attributor",
                decision, outcome,
                candidates if isinstance(candidates, list) else [],
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] outcome attributor skipped: %s", exc)
            return None
        if not isinstance(plan, dict):
            return None
        if not isinstance(plan.get("category"), str):
            return None
        delta = plan.get("credit_delta")
        if isinstance(delta, bool) or not isinstance(delta, (int, float)):
            return None
        if not isinstance(plan.get("retry"), dict):
            return None
        self.last_route_outcome_attribution = plan
        return plan

    def record_route_outcome(self, route_records: list, decision: dict,
                             outcome: dict, candidates: Optional[list] = None) -> dict:
        """把一次路由结果归因后写入反馈记录，并更新通道信用偏置/降级集合。"""
        records = []
        for record in (route_records if isinstance(route_records, list) else []):
            if isinstance(record, dict):
                records.append(dict(record))
        channel = decision.get("channel") if isinstance(decision, dict) else None
        if channel is None and isinstance(outcome, dict):
            channel = outcome.get("channel")
        if not isinstance(channel, str):
            channel = ""
        attribution = self.attribute_route_outcome(decision, outcome, candidates)
        category = ""
        delta = 0.0
        retry: dict = {}
        if isinstance(attribution, dict):
            category = str(attribution.get("category") or "")
            delta = float(attribution.get("credit_delta") or 0.0)
            retry = attribution.get("retry") if isinstance(attribution.get("retry"), dict) else {}
        if channel:
            bias = self._channel_credit_bias.get(channel, 0.0) + delta
            self._channel_credit_bias[channel] = max(-1.0, min(1.0, round(bias, 6)))
            if delta < 0:
                self._demoted_channels.add(channel)
            elif delta > 0:
                self._demoted_channels.discard(channel)
            status = str(outcome.get("status") or "").strip().lower() if isinstance(outcome, dict) else ""
            success = bool(
                (isinstance(outcome, dict) and outcome.get("ok") is True)
                or status in ("ok", "success", "succeeded", "completed", "complete")
            )
            record = {
                "channel": channel,
                "success": success,
                "feedback": delta if attribution is not None else (1.0 if success else -1.0),
                "credit_delta": delta,
                "attribution_category": category,
                "retry": retry,
            }
            records.append(record)
        return {
            "records": records,
            "attribution": attribution,
            "demoted": sorted(self._demoted_channels),
            "credit_bias": dict(self._channel_credit_bias),
        }

    def guard_route_diversity(self, candidates: list,
                              channel_stats: Optional[dict] = None,
                              constraints: Optional[dict] = None) -> Optional[dict]:
        """调用进化能力 route_candidate_diversity_guard 做候选多样性重排护栏。"""
        if os.environ.get("YZT_EXP_DIVERSITY_GUARD", "1").strip().lower() in ("0", "false", "no"):
            return None
        raw_candidates = candidates if isinstance(candidates, list) else []
        allowed = []
        for item in raw_candidates:
            if isinstance(item, dict):
                channel = item.get("channel")
            else:
                channel = item
            if isinstance(channel, str) and channel and channel not in allowed:
                allowed.append(channel)
        if not allowed:
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("route_candidate_diversity_guard",
                raw_candidates,
                channel_stats if isinstance(channel_stats, dict) else {},
                constraints if isinstance(constraints, dict) else {},
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] diversity guard skipped: %s", exc)
            return None
        if not isinstance(plan, dict):
            return None
        ordered = plan.get("ordered_candidates")
        if not isinstance(ordered, list) or set(ordered) != set(allowed):
            return None
        self.last_diversity_plan = plan
        return plan

    def guard_route_candidate_risk(self, task_profile: Optional[dict],
                                   candidates: list,
                                   channel_stats: Optional[dict] = None,
                                   pressure: Optional[dict] = None) -> Optional[dict]:
        """调用进化能力 route_candidate_risk_guard 做候选通道风险过滤与降级。"""
        if os.environ.get("YZT_EXP_ROUTE_CANDIDATE_RISK_GUARD", "1").strip().lower() in (
                "0", "false", "no"):
            return None
        raw_candidates = candidates if isinstance(candidates, list) else []
        allowed = []
        normalized = []
        for idx, item in enumerate(raw_candidates):
            if isinstance(item, dict):
                cid = item.get("id")
                if cid is None:
                    cid = item.get("channel")
                if cid is None:
                    cid = item.get("name")
            else:
                cid = item
            if not isinstance(cid, str) or not cid or cid in allowed:
                continue
            allowed.append(cid)
            entry = {"id": cid, "index": idx}
            if isinstance(item, dict):
                for key in ("channel", "capabilities", "capability", "task_types",
                            "supported_task_types", "incompatible_task_types",
                            "compatible", "enabled", "disabled", "blocked",
                            "consecutive_failures", "failure_signature"):
                    if key in item:
                        entry[key] = item.get(key)
            normalized.append(entry)
        if not allowed:
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("route_candidate_risk_guard",
                task_profile if isinstance(task_profile, dict) else {},
                normalized,
                channel_stats if isinstance(channel_stats, dict) else {},
                pressure if isinstance(pressure, dict) else None,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] candidate risk guard skipped: %s", exc)
            return None
        if not isinstance(plan, dict):
            return None
        keep = plan.get("keep")
        demote = plan.get("demote")
        filtered = plan.get("filter")
        explore = plan.get("explore")
        if not isinstance(keep, list) or not isinstance(demote, list) or not isinstance(
                filtered, list):
            return None
        if explore is not None and not isinstance(explore, str):
            return None
        buckets = [r for bucket in (keep, demote, filtered)
                   for r in bucket if isinstance(r, str)]
        if len(buckets) != len(keep) + len(demote) + len(filtered):
            return None
        if len(set(keep) | set(demote) | set(filtered)) != len(keep) + len(demote) + len(filtered):
            return None
        if set(keep) | set(demote) | set(filtered) != set(allowed):
            return None
        if explore is not None and explore not in set(allowed):
            return None
        self.last_route_candidate_risk_guard = plan
        return plan

    def calibrate_route_evidence(self, candidates: list,
                                 feedback_profiles: Optional[dict] = None,
                                 failure_evidence: Optional[list] = None,
                                 context_signals: Optional[dict] = None) -> Optional[dict]:
        """调用进化能力 experience_route_evidence_calibrator 统一校准通道排序。"""
        if os.environ.get("YZT_EXP_EVIDENCE_CALIBRATOR", "1").strip().lower() in ("0", "false", "no"):
            return None
        raw_candidates = candidates if isinstance(candidates, list) else []
        allowed = []
        for item in raw_candidates:
            if isinstance(item, dict):
                channel = item.get("channel")
            else:
                channel = item
            if isinstance(channel, str) and channel and channel not in allowed:
                allowed.append(channel)
        if not allowed:
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("experience_route_evidence_calibrator",
                raw_candidates,
                feedback_profiles if isinstance(feedback_profiles, dict) else {},
                failure_evidence if isinstance(failure_evidence, list) else [],
                context_signals if isinstance(context_signals, dict) else {},
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] evidence calibrator skipped: %s", exc)
            return None
        if not isinstance(plan, dict):
            return None
        ranking = plan.get("ranking")
        if not isinstance(ranking, list) or set(ranking) != set(allowed):
            return None
        self.last_evidence_calibration = plan
        return plan

    def explain_route_evidence(self, candidates: list,
                               feedback: Optional[dict] = None,
                               failures: Optional[list] = None) -> Optional[dict]:
        """调用进化能力 route_candidate_evidence_explainer 生成排序理由与降级条件。"""
        if os.environ.get("YZT_EXP_ROUTE_EVIDENCE_EXPLAINER", "1").strip().lower() in (
                "0", "false", "no"):
            return None
        raw_candidates = candidates if isinstance(candidates, list) else []
        allowed = []
        for item in raw_candidates:
            if isinstance(item, dict):
                channel = item.get("channel", item.get("id"))
            else:
                channel = item
            if isinstance(channel, str) and channel and channel not in allowed:
                allowed.append(channel)
        if not allowed:
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("route_candidate_evidence_explainer",
                raw_candidates,
                feedback if isinstance(feedback, dict) else {},
                failures if isinstance(failures, list) else [],
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] route evidence explainer skipped: %s", exc)
            return None
        if not isinstance(plan, dict):
            return None
        order = plan.get("order")
        if not isinstance(order, list) or set(order) != set(allowed):
            return None
        if not isinstance(plan.get("reasons"), dict) or not isinstance(plan.get("demote"), dict):
            return None
        self.last_route_evidence_explainer = plan
        return plan

    def guard_route_channel_pressure(self, candidates: list,
                                     context_signals: Optional[dict] = None,
                                     channel_stats: Optional[dict] = None,
                                     policy: Optional[dict] = None) -> Optional[dict]:
        """调用进化能力 route_channel_pressure_guard 做通道承载风险过滤与降级。"""
        if os.environ.get("YZT_EXP_CHANNEL_PRESSURE_GUARD", "1").strip().lower() in (
                "0", "false", "no"):
            return None
        raw_candidates = candidates if isinstance(candidates, list) else []
        allowed = []
        normalized = []
        for idx, item in enumerate(raw_candidates):
            if isinstance(item, dict):
                cid = item.get("id")
                if cid is None:
                    cid = item.get("channel")
                if cid is None:
                    cid = item.get("name")
            else:
                cid = item
            if not isinstance(cid, str) or not cid or cid in allowed:
                continue
            allowed.append(cid)
            entry = {"id": cid, "index": idx}
            if isinstance(item, dict):
                for key in ("pressure", "cache_cost", "failures", "explore"):
                    if key in item:
                        entry[key] = item.get(key)
            normalized.append(entry)
        if not allowed:
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("route_channel_pressure_guard",
                normalized,
                context_signals if isinstance(context_signals, dict) else {},
                channel_stats if isinstance(channel_stats, dict) else {},
                policy if isinstance(policy, dict) else {},
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] channel pressure guard skipped: %s", exc)
            return None
        if not isinstance(plan, dict):
            return None
        executable = plan.get("executable")
        degraded = plan.get("degraded")
        if not isinstance(executable, list) or not isinstance(degraded, list):
            return None
        if set(executable) | set(degraded) != set(allowed):
            return None
        if set(executable) & set(degraded):
            return None
        exploration = plan.get("exploration")
        if exploration is not None and (
                not isinstance(exploration, list)
                or not set(exploration).issubset(set(degraded))):
            return None
        reasons = plan.get("reasons")
        if reasons is not None and not isinstance(reasons, dict):
            return None
        self.last_channel_pressure_guard = plan
        return plan

    def explain_route_decision(self, candidates: list, decision: dict,
                               context: Optional[dict] = None) -> Optional[dict]:
        """调用进化能力 route_decision_audit_explainer 还原路由决策证据链。"""
        if os.environ.get("YZT_EXP_ROUTE_DECISION_AUDIT", "1").strip().lower() in (
                "0", "false", "no"):
            return None
        raw_candidates = candidates if isinstance(candidates, list) else []
        allowed = []
        normalized = []
        for item in raw_candidates:
            if isinstance(item, dict):
                cid = item.get("id")
                if cid is None:
                    cid = item.get("channel")
            else:
                cid = item
            if not isinstance(cid, str) or not cid or cid in allowed:
                continue
            allowed.append(cid)
            entry = {"id": cid}
            if isinstance(item, dict):
                for key in ("credit", "pressure", "explore"):
                    if key in item:
                        entry[key] = item.get(key)
            normalized.append(entry)
        if not allowed or not isinstance(decision, dict):
            return None
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("route_decision_audit_explainer",
                normalized,
                decision,
                context if isinstance(context, dict) else {},
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] route decision audit skipped: %s", exc)
            return None
        if not isinstance(plan, dict):
            return None
        for key in ("selected", "demoted", "filtered", "retry", "explore_kept"):
            if key in plan and not isinstance(plan[key], list):
                return None
        if not isinstance(plan.get("selected"), list) or not isinstance(
                plan.get("demoted"), list) or not isinstance(plan.get("filtered"), list):
            return None
        self.last_route_decision_audit = plan
        return plan

    def _apply_pressure_guard(self, ordered: list, entries_by_channel: dict,
                              context_signals: dict, channel_stats: dict,
                              policy: dict) -> tuple:
        guard_candidates = []
        for ch in ordered:
            entry = entries_by_channel.get(ch, {})
            guard_candidates.append({
                "id": ch,
                "pressure": entry.get("pressure", 0.0),
                "failures": entry.get("failures", 0),
                "cache_cost": entry.get("cache_cost", 0.0),
                "explore": bool(entry.get("explore", False)),
            })
        plan = self.guard_route_channel_pressure(
            guard_candidates, context_signals, channel_stats, policy)
        if not isinstance(plan, dict):
            return ordered, None
        allowed = set(ordered)
        executable = [r for r in plan.get("executable", []) if r in allowed]
        degraded = [r for r in plan.get("degraded", []) if r in allowed]
        exploration = [r for r in (plan.get("exploration") or []) if r in allowed]
        if plan.get("all_high_risk"):
            result = exploration + [r for r in degraded if r not in exploration]
        else:
            result = executable + exploration + [
                r for r in degraded if r not in exploration]
        for r in ordered:
            if r not in result:
                result.append(r)
        if set(result) == allowed:
            ordered = result
        return ordered, plan

    def _apply_decision_audit(self, ordered: list, entries_by_channel: dict,
                              pressure_plan: Optional[dict]) -> Optional[dict]:
        audit_candidates = []
        for ch in ordered:
            entry = entries_by_channel.get(ch, {})
            audit_candidates.append({
                "id": ch,
                "credit": entry.get("credit", 0.5),
                "pressure": entry.get("pressure", 0.0),
                "explore": bool(entry.get("explore", False)),
            })
        min_explore = False
        if isinstance(pressure_plan, dict) and pressure_plan.get("all_high_risk"):
            min_explore = True
        if isinstance(pressure_plan, dict):
            executable = [r for r in pressure_plan.get("executable", []) if r in set(ordered)]
            degraded = [r for r in pressure_plan.get("degraded", []) if r in set(ordered)]
            exploration = [r for r in (pressure_plan.get("exploration") or [])
                           if r in set(ordered)]
            if pressure_plan.get("all_high_risk") and exploration:
                selected = exploration
                demoted = []
                filtered = [r for r in degraded if r not in exploration]
            else:
                selected = executable
                demoted = [r for r in degraded if r not in exploration]
                filtered = [r for r in exploration if r not in executable]
        else:
            selected = list(ordered)
            demoted = []
            filtered = []
        decision = {
            "selected": selected,
            "demoted": demoted,
            "filtered": filtered,
        }
        context = {
            "min_explore": min_explore,
        }
        return self.explain_route_decision(audit_candidates, decision, context)

    def _apply_outcome_credit_bias(self, ordered: list,
                                   feedback_profiles: dict) -> list:
        """把归因得到的通道信用偏置/降级集合应用到下一轮候选排序。"""
        has_bias = any(
            abs(self._channel_credit_bias.get(ch, 0.0)) > 0.0
            or ch in self._demoted_channels for ch in ordered
        )
        if not has_bias:
            return ordered

        def _score(ch: str) -> float:
            profile = feedback_profiles.get(ch, {})
            successes = int(profile.get("successes", 0))
            failures = int(profile.get("failures", 0))
            total = successes + failures
            base = (successes / total) if total else 0.5
            return base + self._channel_credit_bias.get(ch, 0.0)

        return sorted(
            ordered,
            key=lambda ch: (0 if ch in self._demoted_channels else 1, _score(ch)),
            reverse=True,
        )

    def rank_candidates(self, route_records: list, candidate_channels: list,
                        context: Optional[dict] = None) -> dict:
        """按 信用画像 -> 证据校准 -> 多样性护栏 的顺序产出最终候选顺序。"""
        ctx = context if isinstance(context, dict) else {}
        ordered = []
        for ch in (candidate_channels if isinstance(candidate_channels, list) else []):
            if isinstance(ch, str) and ch and ch not in ordered:
                ordered.append(ch)
        feedback_profiles = {}
        failure_evidence = []
        for record in (route_records if isinstance(route_records, list) else []):
            if not isinstance(record, dict):
                continue
            channel = record.get("channel")
            if channel not in ordered:
                continue
            profile = feedback_profiles.setdefault(
                channel, {"successes": 0, "failures": 0})
            if record.get("success"):
                profile["successes"] += 1
            else:
                profile["failures"] += 1
                failure_evidence.append({"channel": channel, "weight": 1.0})
        channel_features = ctx.get("channel_features")
        if not isinstance(channel_features, dict):
            channel_features = {ch: {} for ch in ordered}
        budget = ctx.get("exploration_budget", 0.1)
        credit = self.plan_router_feedback_credit(
            route_records if isinstance(route_records, list) else [],
            channel_features, budget if isinstance(budget, (int, float)) else 0.1,
        )
        if isinstance(credit, dict) and isinstance(credit.get("order"), list):
            allowed = set(ordered)
            reordered = [ch for ch in credit["order"] if ch in allowed]
            for ch in ordered:
                if ch not in reordered:
                    reordered.append(ch)
            if set(reordered) == allowed:
                ordered = reordered
        calibration = None
        if ordered:
            candidates = [
                {"channel": ch, "affinity": 1.0 / (idx + 1)}
                for idx, ch in enumerate(ordered)
            ]
            calibration = self.calibrate_route_evidence(
                candidates, feedback_profiles, failure_evidence,
                ctx.get("context_signals") if isinstance(ctx.get("context_signals"), dict) else {},
            )
            if isinstance(calibration, dict) and isinstance(calibration.get("ranking"), list):
                allowed = set(ordered)
                ranked = [ch for ch in calibration["ranking"] if ch in allowed]
                for ch in ordered:
                    if ch not in ranked:
                        ranked.append(ch)
                if set(ranked) == allowed:
                    ordered = ranked
        diversity = None
        if ordered:
            channel_stats = {}
            for ch in ordered:
                profile = feedback_profiles.get(ch, {})
                channel_stats[ch] = {
                    "successes": int(profile.get("successes", 0)),
                    "consecutive_failures": int(profile.get("failures", 0)),
                    "available": True,
                }
            diversity = self.guard_route_diversity(
                [{"channel": ch} for ch in ordered],
                channel_stats,
                ctx.get("constraints") if isinstance(ctx.get("constraints"), dict) else {},
            )
            if isinstance(diversity, dict) and isinstance(diversity.get("ordered_candidates"), list):
                allowed = set(ordered)
                guarded = [ch for ch in diversity["ordered_candidates"] if ch in allowed]
                for ch in ordered:
                    if ch not in guarded:
                        guarded.append(ch)
                if set(guarded) == allowed:
                    ordered = guarded
        risk_guard = None
        if ordered:
            risk_stats = {}
            risk_candidates = []
            for ch in ordered:
                profile = feedback_profiles.get(ch, {})
                risk_stats[ch] = {
                    "successes": int(profile.get("successes", 0)),
                    "consecutive_failures": int(profile.get("failures", 0)),
                    "available": True,
                }
                risk_candidates.append({"channel": ch})
            task_profile = ctx.get("task_profile")
            if not isinstance(task_profile, dict):
                task_profile = {}
            risk_pressure = ctx.get("pressure")
            if isinstance(risk_pressure, (int, float)) and not isinstance(risk_pressure, bool):
                risk_pressure = {"score": float(risk_pressure)}
            elif not isinstance(risk_pressure, dict):
                ctx_signals = ctx.get("context_signals")
                signals_pressure = ctx_signals.get("pressure") if isinstance(
                    ctx_signals, dict) else None
                if isinstance(signals_pressure, dict):
                    risk_pressure = signals_pressure
                elif isinstance(signals_pressure, (int, float)) and not isinstance(
                        signals_pressure, bool):
                    risk_pressure = {"score": float(signals_pressure)}
                else:
                    risk_pressure = None
            risk_guard = self.guard_route_candidate_risk(
                task_profile, risk_candidates, risk_stats, risk_pressure)
            if isinstance(risk_guard, dict):
                allowed = set(ordered)
                reguarded = [
                    r for r in (list(risk_guard.get("keep", []))
                                + list(risk_guard.get("demote", []))
                                + list(risk_guard.get("filter", []))
                                + ([risk_guard["explore"]]
                                   if risk_guard.get("explore") else []))
                    if r in allowed
                ]
                deduped = []
                for r in reguarded:
                    if r not in deduped:
                        deduped.append(r)
                for r in ordered:
                    if r not in deduped:
                        deduped.append(r)
                if set(deduped) == allowed:
                    ordered = deduped
        explanation = None
        if ordered:
            explain_candidates = []
            explain_feedback = {}
            explain_failures = []
            for idx, ch in enumerate(ordered):
                profile = feedback_profiles.get(ch, {})
                successes = int(profile.get("successes", 0))
                failures_n = int(profile.get("failures", 0))
                total = successes + failures_n
                credit_score = (successes / total) if total else 0.5
                explain_candidates.append({
                    "channel": ch,
                    "affinity": 1.0 / (idx + 1),
                    "credit": credit_score,
                })
                explain_feedback[ch] = {
                    "successes": successes,
                    "failures": failures_n,
                    "credit": credit_score,
                }
                if failures_n > 0:
                    explain_failures.append({"channel": ch, "count": failures_n})
            explanation = self.explain_route_evidence(
                explain_candidates, explain_feedback, explain_failures)
            if isinstance(explanation, dict) and isinstance(explanation.get("order"), list):
                allowed = set(ordered)
                explained = [r for r in explanation["order"] if r in allowed]
                for r in ordered:
                    if r not in explained:
                        explained.append(r)
                if set(explained) == allowed:
                    ordered = explained
        ordered = self._apply_outcome_credit_bias(ordered, feedback_profiles)
        context_signals = ctx.get("context_signals")
        if not isinstance(context_signals, dict):
            context_signals = {}
        if "pressure" not in context_signals and isinstance(
                ctx.get("pressure"), (int, float)):
            context_signals = dict(context_signals)
            context_signals["pressure"] = ctx.get("pressure")
        entries_by_channel = {}
        pressure_stats = {}
        for ch in ordered:
            profile = feedback_profiles.get(ch, {})
            successes = int(profile.get("successes", 0))
            failures_n = int(profile.get("failures", 0))
            total = successes + failures_n
            credit_score = (successes / total) if total else 0.5
            channel_signal = context_signals.get(ch)
            if isinstance(channel_signal, dict):
                pressure = float(channel_signal.get("pressure", 0.0))
                cache_cost = float(channel_signal.get("cache_cost", 0.0))
            else:
                pressure = float(context_signals.get("pressure", 0.0))
                cache_cost = 0.0
            entries_by_channel[ch] = {
                "credit": credit_score,
                "pressure": pressure,
                "failures": failures_n,
                "cache_cost": cache_cost,
                "explore": False,
            }
            pressure_stats[ch] = {
                "successes": successes,
                "failures": failures_n,
                "consecutive_failures": failures_n,
                "available": True,
            }
        pressure_policy = ctx.get("pressure_policy")
        if not isinstance(pressure_policy, dict):
            pressure_policy = {}
        ordered, pressure_guard = self._apply_pressure_guard(
            ordered, entries_by_channel, context_signals, pressure_stats,
            pressure_policy)
        if isinstance(pressure_guard, dict) and pressure_guard.get("exploration"):
            for ch in pressure_guard.get("exploration", []):
                if ch in entries_by_channel:
                    entries_by_channel[ch]["explore"] = True
        audit = self._apply_decision_audit(ordered, entries_by_channel, pressure_guard)
        return {
            "ordered": ordered,
            "credit": credit,
            "calibration": calibration,
            "diversity": diversity,
            "risk_guard": risk_guard,
            "explanation": explanation,
            "pressure_guard": pressure_guard,
            "audit": audit,
            "outcome_bias": dict(self._channel_credit_bias),
            "demoted_channels": sorted(self._demoted_channels),
        }

    def plan_affinity(self, task_signature: str, failures: int = 0) -> Optional[dict]:
        """调用进化能力 experience_route_affinity_planner 排序 small/large 通道。"""
        if os.environ.get("YZT_EXP_AFFINITY_PLANNER", "1").strip().lower() in ("0", "false", "no"):
            return None
        if not _affinity_ready():
            return None
        experiences = [
            {"route": "small", "successes": 0, "failures": max(0, int(failures)),
             "task_tags": [task_signature]},
            {"route": "large", "successes": 0, "failures": 0,
             "task_tags": [task_signature]},
        ]
        try:
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("experience_route_affinity_planner",
                                         experiences, {"tags": [task_signature]},
                                         ["small", "large"], {"disabled": []})
        except Exception as exc:  # noqa: BLE001
            logger.debug("[ExperienceRouter] affinity planner skipped: %s", exc)
            return None
        route_records = []
        for exp in experiences:
            ok = int(exp.get("failures") or 0) == 0
            route_records.append({
                "channel": exp.get("route"),
                "task_features": {"tags": [task_signature]},
                "success": ok,
                "feedback": 1.0 if ok else -1.0,
            })
        credit = self.plan_route_credit(
            route_records, ["small", "large"],
            {"task_features": {"tags": [task_signature]}},
        )
        if isinstance(plan, dict) and isinstance(credit, dict) and credit.get("ranking"):
            ordered = list(plan.get("ordered") or [])
            ranked = [r for r in credit["ranking"] if r in ordered]
            for r in ordered:
                if r not in ranked:
                    ranked.append(r)
            plan["ordered"] = ranked
            plan["fallback_order"] = ranked[1:]
            plan["credit_scores"] = credit.get("scores", {})
            plan["credit_exploration"] = credit.get("exploration", [])
            plan["credit_demotion_order"] = credit.get("demotion_order", [])
        if not isinstance(plan, dict) or not plan.get("ordered"):
            return plan
        current = list(plan.get("ordered") or [])
        channel_features = {
            exp.get("route"): {"available": True} for exp in experiences
        }
        router_credit = self.plan_router_feedback_credit(
            route_records, channel_features, 0.1,
        )
        if isinstance(router_credit, dict):
            allowed = set(current)
            reordered = [r for r in router_credit.get("order", []) if r in allowed]
            for r in current:
                if r not in reordered:
                    reordered.append(r)
            has_signal = bool(router_credit.get("demote")
                              or router_credit.get("exploration")) or failures > 0
            if has_signal and set(reordered) == allowed:
                current = reordered
                plan["router_credit_order"] = reordered
                plan["router_credit_exploration"] = router_credit.get("exploration", [])
                plan["router_credit_demote"] = router_credit.get("demote", [])
        feedback_profiles = {}
        failure_evidence = []
        for exp in experiences:
            channel = exp.get("route")
            failures_n = max(0, int(exp.get("failures") or 0))
            feedback_profiles[channel] = {
                "successes": int(exp.get("successes") or 0),
                "failures": failures_n,
            }
            if failures_n > 0:
                failure_evidence.append({"channel": channel, "weight": float(failures_n)})
        candidates = [
            {"channel": ch, "affinity": 1.0 / (idx + 1)}
            for idx, ch in enumerate(current)
        ]
        calibration = self.calibrate_route_evidence(
            candidates, feedback_profiles, failure_evidence,
            {"pressure": min(1.0, failures / 3.0)},
        )
        if isinstance(calibration, dict):
            allowed = set(current)
            ranked = [r for r in calibration.get("ranking", []) if r in allowed]
            for r in current:
                if r not in ranked:
                    ranked.append(r)
            if set(ranked) == allowed and ranked:
                current = ranked
                plan["calibrated_order"] = ranked
                plan["calibrated_demotion"] = calibration.get("demotion", [])
                plan["calibrated_exploration"] = calibration.get("exploration", [])
        channel_stats = {}
        for exp in experiences:
            channel = exp.get("route")
            channel_stats[channel] = {
                "successes": int(exp.get("successes") or 0),
                "consecutive_failures": max(0, int(exp.get("failures") or 0)),
                "available": True,
            }
        diversity = self.guard_route_diversity(
            [{"channel": ch} for ch in current], channel_stats, {},
        )
        if isinstance(diversity, dict):
            allowed = set(current)
            guarded = [r for r in diversity.get("ordered_candidates", []) if r in allowed]
            for r in current:
                if r not in guarded:
                    guarded.append(r)
            if set(guarded) == allowed and guarded:
                current = guarded
                plan["diversity_reasons"] = diversity.get("reasons", {})
                plan["exploration_channel"] = diversity.get("exploration_channel")
        risk_guard = self.guard_route_candidate_risk(
            {}, [{"channel": ch} for ch in current], channel_stats,
            {"score": min(1.0, max(0, failures) / 3.0)},
        )
        if isinstance(risk_guard, dict):
            allowed = set(current)
            reguarded = [
                r for r in (list(risk_guard.get("keep", []))
                            + list(risk_guard.get("demote", []))
                            + list(risk_guard.get("filter", []))
                            + ([risk_guard["explore"]]
                               if risk_guard.get("explore") else []))
                if r in allowed
            ]
            deduped = []
            for r in reguarded:
                if r not in deduped:
                    deduped.append(r)
            for r in current:
                if r not in deduped:
                    deduped.append(r)
            if set(deduped) == allowed and deduped:
                current = deduped
                plan["risk_guard_keep"] = risk_guard.get("keep", [])
                plan["risk_guard_demote"] = risk_guard.get("demote", [])
                plan["risk_guard_filter"] = risk_guard.get("filter", [])
                plan["risk_guard_explore"] = risk_guard.get("explore")
        explain_candidates = []
        explain_feedback = {}
        explain_failures = []
        for idx, ch in enumerate(current):
            profile = feedback_profiles.get(ch, {})
            successes = int(profile.get("successes", 0))
            failures_n = int(profile.get("failures", 0))
            total = successes + failures_n
            credit_score = (successes / total) if total else 0.5
            explain_candidates.append({
                "channel": ch,
                "affinity": 1.0 / (idx + 1),
                "credit": credit_score,
            })
            explain_feedback[ch] = {
                "successes": successes,
                "failures": failures_n,
                "credit": credit_score,
            }
            if failures_n > 0:
                explain_failures.append({"channel": ch, "count": failures_n})
        explanation = self.explain_route_evidence(
            explain_candidates, explain_feedback, explain_failures)
        if isinstance(explanation, dict):
            allowed = set(current)
            explained = [r for r in explanation.get("order", []) if r in allowed]
            for r in current:
                if r not in explained:
                    explained.append(r)
            if set(explained) == allowed and explained:
                current = explained
                plan["evidence_explainer_reasons"] = explanation.get("reasons", {})
                plan["evidence_explainer_demote"] = explanation.get("demote", {})
        pressure_value = min(1.0, failures / 3.0)
        affinity_entries = {}
        for ch in current:
            profile = feedback_profiles.get(ch, {})
            successes = int(profile.get("successes", 0))
            failures_n = int(profile.get("failures", 0))
            total = successes + failures_n
            affinity_entries[ch] = {
                "credit": (successes / total) if total else 0.5,
                "pressure": pressure_value,
                "failures": failures_n,
                "cache_cost": 0.0,
                "explore": False,
            }
        current, pressure_guard = self._apply_pressure_guard(
            current, affinity_entries,
            {"pressure": pressure_value}, channel_stats, {})
        if isinstance(pressure_guard, dict):
            plan["pressure_guard_executable"] = pressure_guard.get("executable", [])
            plan["pressure_guard_degraded"] = pressure_guard.get("degraded", [])
            plan["pressure_guard_reasons"] = pressure_guard.get("reasons", {})
            if pressure_guard.get("exploration"):
                plan["pressure_guard_exploration"] = pressure_guard.get("exploration", [])
                for ch in pressure_guard.get("exploration", []):
                    if ch in affinity_entries:
                        affinity_entries[ch]["explore"] = True
        audit = self._apply_decision_audit(current, affinity_entries, pressure_guard)
        if isinstance(audit, dict):
            plan["decision_audit"] = audit
        plan["ordered"] = current
        plan["fallback_order"] = current[1:]
        return plan

    def get_large_model(self, default: str = "") -> str:
        """Return the configured large model name, or fallback."""
        return self._large_model or default

    def get_small_model(self, default: str = "") -> str:
        """Return the configured small model name, or fallback."""
        return self._small_model or default

    def on_upgrade_success(self, task_signature: str) -> None:
        """Reset failure count after successful large-model run."""
        self._failure_counts[task_signature] = 0

    def reset(self, task_signature: str = "") -> None:
        """Reset tracked failure counts."""
        if task_signature:
            self._failure_counts.pop(task_signature, None)
        else:
            self._failure_counts.clear()


# ─── singleton ─────────────────────────────────────────────────────
_router: Optional[ExperienceRouter] = None


def get_experience_router() -> ExperienceRouter:
    # P5C-SEMANTIC-WIRING: router_channel_outcome_replay_planner in get_experience_router
    if __import__("os").environ.get("YZT_WIRING_CALL_ROUTER_CHANNEL_OUTCOME_REPLAY_PLANNER", "1").strip().lower() not in ("0", "false", "no", "off"):
        try:
            from auto_evolve.engine import feature_registry
            feature_registry.call("router_channel_outcome_replay_planner")
        except Exception:  # noqa: BLE001
            pass
    global _router
    if _router is None:
        _router = ExperienceRouter()
    return _router


# evolved-wiring: router_channel_outcome_replay_planner
def _call_evolved_router_channel_outcome_replay_planner(*args, **kwargs):
    """Auto-wired evolved capability router_channel_outcome_replay_planner (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("router_channel_outcome_replay_planner", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None

