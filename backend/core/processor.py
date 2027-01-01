"""Core processor module handling the main processing loop logic."""

import dataclasses
import logging
import os
from collections import deque, defaultdict
from typing import Any, Callable, Dict, List, Optional, Tuple
import heapq
from enum import Enum, auto

logger = logging.getLogger("yzt.core.processor")

_CONTRACT_GUARD = None
_REPAIR_PLANNER = None
_ANOMALY_EXPLAINER = None


def _contract_guard_ready() -> bool:
    """Lazily check the evolved payload contract guard once (cheap hot path)."""
    global _CONTRACT_GUARD
    if _CONTRACT_GUARD is None:
        try:
            from auto_evolve.engine import feature_registry
            _CONTRACT_GUARD = feature_registry.get_feature("processor_payload_contract_guard") is not None
        except Exception:  # noqa: BLE001
            _CONTRACT_GUARD = False
    return bool(_CONTRACT_GUARD)


def _repair_planner_ready() -> bool:
    """Lazily check the evolved payload repair planner once (cheap hot path)."""
    global _REPAIR_PLANNER
    if _REPAIR_PLANNER is None:
        try:
            from auto_evolve.engine import feature_registry
            _REPAIR_PLANNER = feature_registry.get_feature("processor_payload_repair_planner") is not None
        except Exception:  # noqa: BLE001
            _REPAIR_PLANNER = False
    return bool(_REPAIR_PLANNER)


def _anomaly_explainer_ready() -> bool:
    """Lazily check the evolved payload anomaly explainer once (cheap hot path)."""
    global _ANOMALY_EXPLAINER
    if _ANOMALY_EXPLAINER is None:
        try:
            from auto_evolve.engine import feature_registry
            _ANOMALY_EXPLAINER = (
                feature_registry.get_feature("processor_payload_anomaly_explainer") is not None
            )
        except Exception:  # noqa: BLE001
            _ANOMALY_EXPLAINER = False
    return bool(_ANOMALY_EXPLAINER)


_REPLAY_ADMISSION_DECISION_ACTIONS = {
    "allow": "process",
    "process": "process",
    "reject": "reject",
    "replay": "replay_repaired",
    "pending_upstream": "pending_upstream",
    "hold": "pending_upstream",
    "quarantine": "reject",
}


def _coerce_record_id(item: Any, index: int) -> Any:
    if isinstance(item, dict):
        for key in ("id", "record_id", "key"):
            if item.get(key) is not None:
                return item[key]
    return index


def _adapt_contract_reports(raw_reports: Any, payloads: List[Any]) -> List[Dict[str, Any]]:
    reports = raw_reports if isinstance(raw_reports, list) else []
    if not reports or not payloads:
        return []
    if len(reports) == 1 and len(payloads) > 1:
        reports = reports * len(payloads)
    adapted: List[Dict[str, Any]] = []
    for idx, report in enumerate(reports):
        if not isinstance(report, dict):
            continue
        entry = dict(report)
        if entry.get("id") is None and idx < len(payloads):
            entry["id"] = _coerce_record_id(payloads[idx], idx)
        if "valid" not in entry:
            ok = entry.get("ok")
            entry["valid"] = bool(ok) if isinstance(ok, bool) else False
        if "repairable" not in entry:
            entry["repairable"] = bool(entry.get("suggestions")) or bool(entry.get("valid"))
        adapted.append(entry)
    return adapted


def _adapt_repair_plans(raw_plans: Any, payloads: List[Any]) -> List[Dict[str, Any]]:
    plans = raw_plans if isinstance(raw_plans, list) else []
    if not plans or not payloads:
        return []
    if len(plans) == 1 and len(payloads) > 1:
        plans = plans * len(payloads)
    adapted: List[Dict[str, Any]] = []
    for idx, plan in enumerate(plans):
        if not isinstance(plan, dict):
            continue
        entry = dict(plan)
        if entry.get("id") is None and idx < len(payloads):
            entry["id"] = _coerce_record_id(payloads[idx], idx)
        disposition = str(entry.get("disposition") or "").strip().lower()
        if "needed" not in entry:
            if disposition == "accept":
                entry["needed"] = bool(entry.get("actions"))
            else:
                entry["needed"] = bool(disposition) or bool(entry.get("actions"))
        if "replayable" not in entry:
            entry["replayable"] = (disposition == "accept") if disposition else True
        if "repaired_payload" not in entry:
            entry["repaired_payload"] = entry.get("normalized_payload")
        adapted.append(entry)
    return adapted


def _adapt_anomaly_explanations(raw_explanations: Any, payloads: List[Any]) -> List[Dict[str, Any]]:
    explanations = raw_explanations if isinstance(raw_explanations, list) else []
    if not explanations or not payloads:
        return []
    if len(explanations) == 1 and len(payloads) > 1:
        explanations = explanations * len(payloads)
    adapted: List[Dict[str, Any]] = []
    for idx, explanation in enumerate(explanations):
        if not isinstance(explanation, dict):
            continue
        entry = dict(explanation)
        if entry.get("id") is None and idx < len(payloads):
            entry["id"] = _coerce_record_id(payloads[idx], idx)
        if "action" not in entry:
            decision = str(entry.get("decision") or "").strip().lower()
            entry["action"] = (
                _REPLAY_ADMISSION_DECISION_ACTIONS.get(decision, decision)
                if decision
                else None
            )
        adapted.append(entry)
    return adapted


def _admissions_from_plan(plan: Any) -> List[Dict[str, Any]]:
    admissions: List[Dict[str, Any]] = []
    if not isinstance(plan, dict):
        return admissions
    mapping = (
        ("process", "allow", True),
        ("replay", "repair_then_replay", True),
        ("pending_upstream", "hold", True),
        ("rejected", "reject", False),
        ("dedup_skipped", "allow", True),
    )
    for key, action, replayable in mapping:
        items = plan.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            rid = _coerce_record_id(item, len(admissions))
            admissions.append(
                {"record_id": str(rid), "action": action, "replayable": replayable}
            )
    return admissions


def _replay_plan_from_quarantine(
    records: List[Any], quarantine_plan: Any
) -> Dict[str, Any]:
    if not isinstance(quarantine_plan, dict):
        return {}
    id_to_record: Dict[str, Any] = {}
    for idx, record in enumerate(records):
        if isinstance(record, dict):
            id_to_record[str(_coerce_record_id(record, idx))] = record
    allowed: List[Any] = []
    for rid in quarantine_plan.get("released_records", []) or []:
        record = id_to_record.get(str(rid))
        if record is not None:
            allowed.append(record)
    quarantined: List[Any] = []
    for entry in quarantine_plan.get("quarantined_records", []) or []:
        if isinstance(entry, dict):
            record = id_to_record.get(str(entry.get("record_id")))
            if record is not None:
                quarantined.append(record)
    return {"allowed": allowed, "quarantined": quarantined}


def _dead_letter_admissions(
    payload: Dict[str, Any], admission_plan: Any
) -> List[Dict[str, Any]]:
    admissions: List[Dict[str, Any]] = []
    explicit = payload.get("admissions")
    if not isinstance(explicit, list):
        explicit = payload.get("admission_decisions")
    if isinstance(explicit, list):
        for idx, item in enumerate(explicit):
            if not isinstance(item, dict):
                continue
            rid = item.get("record_id")
            if rid is None:
                rid = _coerce_record_id(item, idx)
            status = item.get("status")
            action = str(item.get("action") or "").strip().lower()
            if not isinstance(status, str) or not status:
                if action in ("reject", "quarantine", "hold", "pending_upstream"):
                    status = "rejected"
                elif item.get("replayable") is False:
                    status = "rejected"
                else:
                    status = "admitted"
            entry: Dict[str, Any] = {"record_id": str(rid), "status": status}
            reason = item.get("reason")
            if reason is None and action in ("hold", "pending_upstream"):
                reason = "missing_upstream"
            if reason is not None:
                entry["reason"] = reason
            admissions.append(entry)
        if admissions:
            return admissions
    if not isinstance(admission_plan, dict):
        return admissions
    mapping = (
        ("process", "admitted", None),
        ("dedup_skipped", "admitted", None),
        ("replay", "admitted", None),
        ("rejected", "rejected", None),
        ("pending_upstream", "rejected", "missing_upstream"),
    )
    for key, status, default_reason in mapping:
        items = admission_plan.get(key)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            rid = _coerce_record_id(item, idx)
            entry = {"record_id": str(rid), "status": status}
            reason = item.get("reason") if isinstance(item, dict) else None
            if reason is None:
                reason = default_reason
            if reason is not None:
                entry["reason"] = reason
            admissions.append(entry)
    return admissions


def _dead_letter_quarantine_map(
    quarantine_plan: Any, compensation_plan: Any
) -> Dict[str, Dict[str, Any]]:
    entries: Dict[str, Dict[str, Any]] = {}
    if isinstance(quarantine_plan, dict):
        records = quarantine_plan.get("quarantined_records")
        if isinstance(records, list):
            for idx, item in enumerate(records):
                if not isinstance(item, dict):
                    continue
                rid = item.get("record_id")
                if rid is None:
                    rid = _coerce_record_id(item, idx)
                entry: Dict[str, Any] = {"record_id": str(rid)}
                if item.get("reason") is not None:
                    entry["reason"] = item.get("reason")
                entries[str(rid)] = entry
        else:
            for rid in quarantine_plan.get("quarantined_ids") or []:
                entries.setdefault(str(rid), {"record_id": str(rid), "reason": "quarantined"})
    if isinstance(compensation_plan, dict):
        comp_quarantine = compensation_plan.get("quarantine")
        if isinstance(comp_quarantine, list):
            for idx, item in enumerate(comp_quarantine):
                if not isinstance(item, dict):
                    continue
                rid = item.get("record_id")
                if rid is None:
                    rid = item.get("id")
                if rid is None:
                    rid = _coerce_record_id(item, idx)
                entry = {"record_id": str(rid)}
                if item.get("reason") is not None:
                    entry["reason"] = item.get("reason")
                entries.setdefault(str(rid), entry)
    return entries


def _dead_letter_compensation_map(compensation_plan: Any) -> Dict[str, Dict[str, Any]]:
    entries: Dict[str, Dict[str, Any]] = {}
    if not isinstance(compensation_plan, dict):
        return entries
    compensations = compensation_plan.get("compensations")
    if not isinstance(compensations, list):
        return entries
    for idx, item in enumerate(compensations):
        if not isinstance(item, dict):
            continue
        rid = item.get("record_id")
        if rid is None:
            rid = item.get("id")
        if rid is None:
            rid = _coerce_record_id(item, idx)
        entries[str(rid)] = {"record_id": str(rid), "status": "pending"}
    return entries


def _dead_letter_checkpoint_map(checkpoint_plan: Any) -> Dict[str, Dict[str, Any]]:
    entries: Dict[str, Dict[str, Any]] = {}
    if not isinstance(checkpoint_plan, dict):
        return entries
    decisions = checkpoint_plan.get("decisions")
    if isinstance(decisions, dict):
        for rid, item in decisions.items():
            if isinstance(item, dict):
                entry = dict(item)
                entry.setdefault("record_id", str(rid))
                entries[str(rid)] = entry
        return entries
    isolated = checkpoint_plan.get("isolated_records")
    if isinstance(isolated, list):
        for rid in isolated:
            entries[str(rid)] = {"record_id": str(rid), "status": "isolated"}
    return entries


class Processor:
    """Main processor that coordinates all pipeline stages."""

    def __init__(self) -> None:
        self.last_contract_report: Optional[Dict[str, Any]] = None
        self.last_repair_plan: Optional[Dict[str, Any]] = None
        self.last_anomaly_report: Optional[Dict[str, Any]] = None
        self.last_determinism_audit: Optional[Dict[str, Any]] = None
        self.last_side_effect_guard: Optional[Dict[str, Any]] = None
        self.last_causality_plan: Optional[Dict[str, Any]] = None
        self.last_replay_execution_order: List[str] = []
        self.last_compensation_plan: Optional[Dict[str, Any]] = None
        self.last_checkpoint_plan: Optional[Dict[str, Any]] = None
        self.last_lineage_report: Optional[Dict[str, Any]] = None
        self.last_replay_admission_plan: Optional[Dict[str, Any]] = None
        self.last_batch_quarantine_plan: Optional[Dict[str, Any]] = None
        self.last_replay_conflict_plan: Optional[Dict[str, Any]] = None
        self.last_batch_rollback_plan: Optional[Dict[str, Any]] = None
        self.last_dead_letter_plan: Optional[Dict[str, Any]] = None

    def __call__(self, data: Dict[str, Any], config: Optional[Dict] = None) -> Dict[str, Any]:
        """Execute the main processing loop on given data with optional configuration."""
        result = {**data}  # shallow copy to preserve references
        self._preflight_payload(result)
        self._audit_replay_determinism(result)
        self._guard_replay_side_effects(result)
        self._plan_replay_causality(result)
        self._plan_replay_compensation(result)
        self._plan_replay_checkpoints(result)
        lineage_report = self._explain_replay_lineage(result)
        if isinstance(lineage_report, dict) and (
            lineage_report.get("records") or lineage_report.get("review")
        ):
            result["replay_lineage_report"] = lineage_report

        self._plan_replay_admission(result)
        self._plan_batch_quarantine(result)
        self._resolve_replay_conflicts(result)
        self._plan_dead_letter_replay(result)
        self._recover_batch_failure(result)

        processed = self._process(result)
        if not processed:
            return result

        # Post-process any staged results that accumulated during execution
        for stage_result in self.pipeline_stages.values():
            if isinstance(stage_result, list) and len(stage_result) > 0:
                result.update(stage_result.pop())

        return result

    def _process_batch_record(self, record: Any) -> Dict[str, Any]:
        """Default per-record batch handler; subclasses may override."""
        rid = record.get("id") if isinstance(record, dict) else None
        if isinstance(record, str):
            rid = record
        return {"id": rid, "status": "completed"}

    def _plan_replay_admission(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Admit payloads for processing or replay after contract/repair/anomaly checks."""
        if os.environ.get("YZT_REPLAY_ADMISSION_PLANNER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return None
        raw_payloads = payload.get("payloads")
        if not isinstance(raw_payloads, list) or not raw_payloads:
            raw_payloads = payload.get("records")
        if not isinstance(raw_payloads, list) or not raw_payloads:
            return None
        try:
            payloads: List[Any] = []
            for idx, item in enumerate(raw_payloads):
                if isinstance(item, dict):
                    copy = dict(item)
                    if copy.get("id") is None:
                        copy["id"] = _coerce_record_id(item, idx)
                    payloads.append(copy)
                else:
                    payloads.append(item)
            raw_contract = payload.get("contract_reports")
            if isinstance(raw_contract, list):
                contract_reports = _adapt_contract_reports(raw_contract, payloads)
            elif isinstance(self.last_contract_report, dict):
                contract_reports = _adapt_contract_reports(
                    [self.last_contract_report], payloads
                )
            else:
                contract_reports = []
            raw_repair = payload.get("repair_plans")
            if isinstance(raw_repair, list):
                repair_plans = _adapt_repair_plans(raw_repair, payloads)
            elif isinstance(self.last_repair_plan, dict):
                repair_plans = _adapt_repair_plans([self.last_repair_plan], payloads)
            else:
                repair_plans = []
            raw_anomaly = payload.get("anomaly_explanations")
            if isinstance(raw_anomaly, list):
                anomaly_explanations = _adapt_anomaly_explanations(raw_anomaly, payloads)
            elif isinstance(self.last_anomaly_report, dict):
                anomaly_explanations = _adapt_anomaly_explanations(
                    [self.last_anomaly_report], payloads
                )
            else:
                anomaly_explanations = []
            raw_history = payload.get("replay_history")
            replay_history = raw_history if isinstance(raw_history, list) else None
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call(
                "processor_replay_admission_planner",
                payloads,
                contract_reports,
                repair_plans,
                anomaly_explanations,
                replay_history,
            )
            if isinstance(plan, dict):
                self.last_replay_admission_plan = plan
                payload["replay_admission_plan"] = plan
                rejected = plan.get("rejected")
                pending = plan.get("pending_upstream")
                if (isinstance(rejected, list) and rejected) or (
                    isinstance(pending, list) and pending
                ):
                    logger.warning(
                        "[Processor] replay admission plan: rejected=%s pending_upstream=%s",
                        len(rejected) if isinstance(rejected, list) else 0,
                        len(pending) if isinstance(pending, list) else 0,
                    )
                return plan
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay admission planner skipped: %s", exc)
        return None

    def _plan_batch_quarantine(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Plan batch release/quarantine/replay after admission planning."""
        if os.environ.get("YZT_BATCH_QUARANTINE_PLANNER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return None
        raw_records = payload.get("records")
        if not isinstance(raw_records, list) or not raw_records:
            raw_records = payload.get("batch_records")
        if not isinstance(raw_records, list) or not raw_records:
            return None
        try:
            records = raw_records
            normalized_records: List[Any] = []
            for idx, item in enumerate(records):
                if isinstance(item, dict):
                    copy = dict(item)
                    if copy.get("id") is None and copy.get("record_id") is None:
                        copy["id"] = _coerce_record_id(item, idx)
                    normalized_records.append(copy)
                else:
                    normalized_records.append(item)
            raw_diagnostics = payload.get("diagnostics")
            if isinstance(raw_diagnostics, list):
                diagnostics = raw_diagnostics
            elif isinstance(self.last_contract_report, dict):
                diagnostics = _adapt_contract_reports(
                    [self.last_contract_report], normalized_records
                )
            else:
                diagnostics = []
            raw_admissions = payload.get("admissions")
            if not isinstance(raw_admissions, list):
                raw_admissions = payload.get("admission_decisions")
            if isinstance(raw_admissions, list):
                admissions = raw_admissions
            else:
                admissions = _admissions_from_plan(payload.get("replay_admission_plan"))
            raw_constraints = payload.get("replay_constraints")
            replay_constraints = raw_constraints if isinstance(raw_constraints, dict) else None
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call(
                "processor_batch_quarantine_planner",
                normalized_records,
                diagnostics,
                admissions,
                replay_constraints,
            )
            if isinstance(plan, dict):
                self.last_batch_quarantine_plan = plan
                payload["batch_quarantine_plan"] = plan
                quarantined_ids = plan.get("quarantined_ids")
                if isinstance(quarantined_ids, list) and quarantined_ids:
                    logger.warning(
                        "[Processor] batch quarantine plan: quarantined_ids=%s replay_order=%s",
                        quarantined_ids[:5],
                        plan.get("replay_order", [])[:5]
                        if isinstance(plan.get("replay_order"), list)
                        else [],
                    )
                return plan
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] batch quarantine planner skipped: %s", exc)
        return None

    def _resolve_replay_conflicts(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Resolve entity conflicts before batch writes and replay scheduling."""
        if os.environ.get("YZT_REPLAY_CONFLICT_RESOLVER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return None
        raw_records = payload.get("records")
        if not isinstance(raw_records, list) or not raw_records:
            raw_records = payload.get("batch_records")
        if not isinstance(raw_records, list) or not raw_records:
            return None
        try:
            records = [record for record in raw_records if isinstance(record, dict)]
            raw_plan = payload.get("replay_plan")
            if isinstance(raw_plan, dict) and raw_plan:
                replay_plan = raw_plan
            else:
                quarantine_plan = payload.get("batch_quarantine_plan")
                if not isinstance(quarantine_plan, dict):
                    quarantine_plan = self.last_batch_quarantine_plan
                replay_plan = _replay_plan_from_quarantine(records, quarantine_plan)
            raw_entity_fields = payload.get("entity_key_fields")
            if isinstance(raw_entity_fields, (list, tuple)) and raw_entity_fields:
                entity_key_fields = tuple(str(x) for x in raw_entity_fields)
            else:
                entity_key_fields = ("id",)
            raw_version_fields = payload.get("version_fields")
            if isinstance(raw_version_fields, (list, tuple)) and raw_version_fields:
                version_fields = tuple(str(x) for x in raw_version_fields)
            else:
                version_fields = ("version", "updated_at")
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call(
                "processor_replay_conflict_resolver",
                records,
                replay_plan,
                entity_key_fields,
                version_fields,
            )
            if isinstance(plan, dict):
                self.last_replay_conflict_plan = plan
                payload["replay_conflict_plan"] = plan
                rejected = plan.get("rejected")
                if isinstance(rejected, list) and rejected:
                    logger.warning(
                        "[Processor] replay conflict resolver rejected=%d",
                        len(rejected),
                    )
                return plan
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay conflict resolver skipped: %s", exc)
        return None

    def _recover_batch_failure(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Execute batch records, capture per-record failure and plan rollback/resume."""
        if os.environ.get("YZT_BATCH_REPLAY_ROLLBACK_PLANNER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return None
        raw_batch = payload.get("batch_records")
        if not isinstance(raw_batch, list) or not raw_batch:
            return None
        try:
            raw_processed = payload.get("processed_results")
            processed_results: List[Any] = (
                list(raw_processed) if isinstance(raw_processed, list) else []
            )
            done_ids = set()
            for item in processed_results:
                item_id = item.get("id") if isinstance(item, dict) else item
                if isinstance(item_id, str):
                    done_ids.add(item_id)
            handler = payload.get("batch_record_handler")
            quarantine_plan = payload.get("batch_quarantine_plan")
            quarantine_ids = set()
            if isinstance(quarantine_plan, dict):
                raw_qids = quarantine_plan.get("quarantined_ids")
                if isinstance(raw_qids, list):
                    quarantine_ids = {str(x) for x in raw_qids}
            failure_record: Optional[Dict[str, Any]] = None
            for record in raw_batch:
                rid = record.get("id") if isinstance(record, dict) else record
                if isinstance(record, str):
                    rid = record
                if isinstance(rid, str) and (rid in done_ids or rid in quarantine_ids):
                    continue
                try:
                    if callable(handler):
                        outcome = handler(record)
                    else:
                        outcome = self._process_batch_record(record)
                    if isinstance(outcome, dict):
                        processed_results.append(outcome)
                    else:
                        processed_results.append({"id": rid, "status": "completed"})
                except Exception as exc:  # noqa: BLE001
                    failure_record = {"id": rid, "error": str(exc)}
                    break
            if failure_record is None:
                payload["batch_processed_results"] = processed_results
                return None
            dependency_edges = payload.get("dependency_edges")
            external_effects = payload.get("external_effects")
            plan = _call_evolved_processor_batch_replay_rollback_planner(
                raw_batch,
                processed_results,
                failure_record,
                dependency_edges,
                external_effects,
            )
            payload["batch_processed_results"] = processed_results
            payload["batch_failure_record"] = failure_record
            if isinstance(plan, dict):
                self.last_batch_rollback_plan = plan
                payload["replay_rollback_plan"] = plan
                rollback_order = plan.get("rollback_order")
                isolated = plan.get("isolated")
                resume = plan.get("resume")
                if (isinstance(rollback_order, list) and rollback_order) or (
                    isinstance(isolated, list) and isolated
                ):
                    logger.warning(
                        "[Processor] batch rollback plan: rollback_order=%s isolated=%s resume=%s",
                        rollback_order if isinstance(rollback_order, list) else [],
                        isolated if isinstance(isolated, list) else [],
                        resume if isinstance(resume, list) else [],
                    )
                return plan
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] batch rollback planner skipped: %s", exc)
        return None

    def _preflight_payload(self, payload: Dict[str, Any]) -> None:
        """Diagnose payload contract before processing; never blocks or mutates input."""
        if os.environ.get("YZT_PAYLOAD_CONTRACT_GUARD", "1").strip().lower() in ("0", "false", "no"):
            return
        guard = _contract_guard_ready()
        if not guard:
            return
        try:
            from auto_evolve.engine import feature_registry
            report = feature_registry.call("processor_payload_contract_guard", payload)
            self.last_contract_report = report
            if isinstance(report, dict) and not report.get("ok", True):
                logger.warning(
                    "[Processor] payload contract violations: %s",
                    report.get("violations", [])[:3],
                )
                self._repair_payload(payload, report)
            self._explain_payload_anomaly(
                payload, report if isinstance(report, dict) else None
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] payload contract guard skipped: %s", exc)
        return None

    def _explain_payload_anomaly(
        self,
        payload: Dict[str, Any],
        contract_report: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Ask the evolved anomaly explainer for a deterministic admission explanation."""
        if os.environ.get("YZT_PAYLOAD_ANOMALY_EXPLAINER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return
        if not _anomaly_explainer_ready():
            return
        try:
            from auto_evolve.engine import feature_registry
            explanation = feature_registry.call("processor_payload_anomaly_explainer", payload, contract_report, self.last_repair_plan)
            self.last_anomaly_report = explanation
            if isinstance(explanation, dict):
                decision = explanation.get("decision")
                if decision in ("reject", "replay"):
                    logger.warning(
                        "[Processor] payload anomaly explanation: decision=%s fields=%s reasons=%s",
                        decision,
                        explanation.get("fields", [])[:5],
                        explanation.get("reasons", [])[:3],
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] payload anomaly explainer skipped: %s", exc)
        return None

    def _audit_replay_determinism(self, payload: Dict[str, Any]) -> None:
        """Audit replay/admission consistency before processing; degrade on any error."""
        if os.environ.get("YZT_REPLAY_DETERMINISM_AUDITOR", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return
        try:
            anomaly = self.last_anomaly_report if isinstance(self.last_anomaly_report, dict) else {}
            anomaly_decision = str(anomaly.get("decision") or "").strip().lower()
            if anomaly_decision in ("reject", "quarantine", "isolate", "deny", "block"):
                admission_decision = "reject"
            elif anomaly_decision in ("replay", "retry"):
                admission_decision = "replay"
            elif anomaly_decision in ("review", "manual_review", "hold"):
                admission_decision = "review"
            else:
                admission_decision = "allow"
            admission_plan: Dict[str, Any] = {"decision": admission_decision}
            from auto_evolve.engine import feature_registry
            audit = feature_registry.call(
                "processor_replay_determinism_auditor",
                payload,
                self.last_contract_report if isinstance(self.last_contract_report, dict) else {},
                self.last_repair_plan if isinstance(self.last_repair_plan, dict) else {},
                anomaly,
                admission_plan,
                None,
            )
            if isinstance(audit, dict):
                self.last_determinism_audit = audit
                audit_decision = str(audit.get("decision") or "").strip().lower()
                if audit_decision in ("review", "quarantine", "reject"):
                    logger.warning(
                        "[Processor] replay determinism audit: decision=%s reasons=%s",
                        audit.get("decision"),
                        audit.get("reasons", [])[:3],
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay determinism auditor skipped: %s", exc)
        return None

    def _guard_replay_side_effects(self, payload: Dict[str, Any]) -> None:
        """Screen replay batches for duplicate external side effects; degrade on any error."""
        if os.environ.get("YZT_REPLAY_SIDE_EFFECT_GUARD", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return
        try:
            records = payload.get("records")
            if not isinstance(records, list):
                records = []
            replay_plan = payload.get("replay_plan")
            if not isinstance(replay_plan, dict):
                replay_plan = {}
            prior_effects = payload.get("prior_effects")
            if not isinstance(prior_effects, list):
                prior_effects = None
            policy = payload.get("policy")
            if not isinstance(policy, dict):
                policy = None
            from auto_evolve.engine import feature_registry
            guard = feature_registry.call(
                "processor_replay_side_effect_guard",
                records,
                replay_plan,
                prior_effects,
                policy,
            )
            if isinstance(guard, dict):
                self.last_side_effect_guard = guard
                isolate = guard.get("isolate")
                confirm = guard.get("confirm")
                if (isinstance(isolate, list) and isolate) or (
                    isinstance(confirm, list) and confirm
                ):
                    logger.warning(
                        "[Processor] replay side-effect guard: isolate=%s confirm=%s",
                        isolate if isinstance(isolate, list) else [],
                        confirm if isinstance(confirm, list) else [],
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay side-effect guard skipped: %s", exc)
        return None

    def _plan_replay_causality(self, payload: Dict[str, Any]) -> None:
        """Plan causal replay waves after side-effect screening; degrade on any error."""
        if os.environ.get("YZT_REPLAY_CAUSALITY_PLANNER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return
        try:
            records = payload.get("records")
            if not isinstance(records, list):
                records = []
            raw_admission = payload.get("admission_decisions")
            if isinstance(raw_admission, (dict, list)):
                admission_decisions = raw_admission
            else:
                admission_decisions = {}
            raw_isolation = payload.get("isolation_plan")
            if isinstance(raw_isolation, dict):
                isolation_plan = raw_isolation
            else:
                isolation_plan = {}
            raw_side_effect = payload.get("side_effect_decisions")
            if isinstance(raw_side_effect, dict):
                side_effect_decisions = raw_side_effect
            elif isinstance(self.last_side_effect_guard, dict):
                side_effect_decisions = self.last_side_effect_guard
            else:
                side_effect_decisions = None
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("processor_replay_causality_planner", records, admission_decisions, isolation_plan, side_effect_decisions)
            if isinstance(plan, dict):
                self.last_causality_plan = plan
                blocked = plan.get("blocked")
                breakpoints = plan.get("breakpoints")
                blocked_ids = set(str(k) for k in blocked.keys()) if isinstance(blocked, dict) else set()
                breakpoint_ids = set(str(x) for x in breakpoints) if isinstance(breakpoints, list) else set()
                waves = plan.get("waves")
                execution_order: List[str] = []
                if isinstance(waves, list):
                    for wave in waves:
                        if not isinstance(wave, list):
                            continue
                        for rid in wave:
                            sid = str(rid)
                            if sid in blocked_ids or sid in breakpoint_ids:
                                continue
                            execution_order.append(sid)
                self.last_replay_execution_order = execution_order
                if blocked_ids or breakpoint_ids:
                    logger.warning(
                        "[Processor] replay causality plan: blocked=%s breakpoints=%s",
                        sorted(blocked_ids),
                        sorted(breakpoint_ids),
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay causality planner skipped: %s", exc)
        return None

    def _plan_replay_compensation(self, payload: Dict[str, Any]) -> None:
        """Plan replay compensations after causality planning; degrade on any error."""
        if os.environ.get("YZT_REPLAY_COMPENSATION_PLANNER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return
        try:
            records = payload.get("records")
            if not isinstance(records, list):
                records = []
            raw_admission = payload.get("admission_decisions")
            if isinstance(raw_admission, (dict, list)):
                admission_results = raw_admission
            else:
                admission_results = []
            raw_side_effect = payload.get("side_effect_decisions")
            if isinstance(raw_side_effect, (dict, list)):
                side_effect_decisions = raw_side_effect
            elif isinstance(self.last_side_effect_guard, dict):
                side_effect_decisions = self.last_side_effect_guard
            else:
                side_effect_decisions = None
            causality_plan = (
                self.last_causality_plan if isinstance(self.last_causality_plan, dict) else None
            )
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call(
                "processor_replay_compensation_planner",
                admission_results,
                side_effect_decisions,
                causality_plan,
                records,
            )
            if isinstance(plan, dict):
                self.last_compensation_plan = plan
                quarantine = plan.get("quarantine")
                if isinstance(quarantine, list) and quarantine:
                    logger.warning(
                        "[Processor] replay compensation plan quarantined=%s",
                        quarantine[:5],
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay compensation planner skipped: %s", exc)
        return None

    def _plan_replay_checkpoints(self, payload: Dict[str, Any]) -> None:
        """Plan replay checkpoint boundaries after compensation planning; degrade on any error."""
        if os.environ.get("YZT_REPLAY_CHECKPOINT_PLANNER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return
        try:
            records = payload.get("records")
            if not isinstance(records, list):
                records = []
            replay_plan = payload.get("replay_plan")
            if not isinstance(replay_plan, dict):
                replay_plan = {}
            raw_completed = payload.get("completed_checkpoints")
            if isinstance(raw_completed, list):
                completed_checkpoints = raw_completed
            else:
                completed_checkpoints = []
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call(
                "processor_replay_checkpoint_planner",
                replay_plan,
                records,
                completed_checkpoints,
            )
            if isinstance(plan, dict):
                self.last_checkpoint_plan = plan
                isolated = plan.get("isolated_records")
                if plan.get("requires_full_replay") or (
                    isinstance(isolated, list) and isolated
                ):
                    logger.warning(
                        "[Processor] replay checkpoint plan: resume_from=%s isolated=%s requires_full_replay=%s",
                        plan.get("resume_from"),
                        isolated[:5] if isinstance(isolated, list) else [],
                        bool(plan.get("requires_full_replay")),
                    )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay checkpoint planner skipped: %s", exc)
        return None

    def _explain_replay_lineage(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Summarize cross-stage replay lineage after checkpoint planning; degrade on any error."""
        if os.environ.get("YZT_REPLAY_LINEAGE_EXPLAINER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return None
        try:
            records = payload.get("records")
            if not isinstance(records, list):
                records = []
            raw_contract = payload.get("contract_reports")
            if isinstance(raw_contract, list):
                contract_reports = raw_contract
            elif isinstance(self.last_contract_report, dict):
                contract_reports = [self.last_contract_report]
            else:
                contract_reports = []
            raw_repair = payload.get("repair_plans")
            if isinstance(raw_repair, list):
                repair_plans = raw_repair
            elif isinstance(self.last_repair_plan, dict):
                repair_plans = [self.last_repair_plan]
            else:
                repair_plans = []
            raw_admission = payload.get("admission_decisions")
            if isinstance(raw_admission, list):
                admission_decisions = raw_admission
            elif isinstance(raw_admission, dict):
                admission_decisions = [raw_admission]
            else:
                admission_decisions = []
            raw_quarantine = payload.get("quarantine_plans")
            if isinstance(raw_quarantine, list):
                quarantine_plans = raw_quarantine
            elif isinstance(raw_quarantine, dict):
                quarantine_plans = [raw_quarantine]
            else:
                raw_isolation = payload.get("isolation_plan")
                quarantine_plans = [raw_isolation] if isinstance(raw_isolation, dict) else []
            raw_compensation = payload.get("compensation_plans")
            if isinstance(raw_compensation, list):
                compensation_plans = raw_compensation
            elif isinstance(self.last_compensation_plan, dict):
                compensation_plans = [self.last_compensation_plan]
            else:
                compensation_plans = None
            raw_checkpoint = payload.get("checkpoint_plans")
            if isinstance(raw_checkpoint, list):
                checkpoint_plans = raw_checkpoint
            elif isinstance(self.last_checkpoint_plan, dict):
                checkpoint_plans = [self.last_checkpoint_plan]
            else:
                checkpoint_plans = None
            from auto_evolve.engine import feature_registry
            report = feature_registry.call("processor_replay_lineage_explainer", records, contract_reports, repair_plans, admission_decisions, quarantine_plans, compensation_plans, checkpoint_plans)
            if isinstance(report, dict):
                self.last_lineage_report = report
                review = report.get("review")
                if isinstance(review, list) and review:
                    logger.warning(
                        "[Processor] replay lineage review required: %s",
                        review[:5],
                    )
                return report
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] replay lineage explainer skipped: %s", exc)
        return None

    def _plan_dead_letter_replay(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Plan dead-letter registration and controlled replay after all upstream plans."""
        if os.environ.get("YZT_DEAD_LETTER_REPLAY_PLANNER", "1").strip().lower() in (
            "0",
            "false",
            "no",
        ):
            return None
        try:
            admission_plan = payload.get("replay_admission_plan")
            if not isinstance(admission_plan, dict):
                admission_plan = self.last_replay_admission_plan
            quarantine_plan = payload.get("batch_quarantine_plan")
            if not isinstance(quarantine_plan, dict):
                quarantine_plan = self.last_batch_quarantine_plan
            compensation_plan = payload.get("compensation_plan")
            if not isinstance(compensation_plan, dict):
                compensation_plan = self.last_compensation_plan
            checkpoint_plan = payload.get("checkpoint_plan")
            if not isinstance(checkpoint_plan, dict):
                checkpoint_plan = self.last_checkpoint_plan
            admissions = _dead_letter_admissions(payload, admission_plan)
            quarantine_map = _dead_letter_quarantine_map(
                quarantine_plan, compensation_plan
            )
            compensation_map = _dead_letter_compensation_map(compensation_plan)
            checkpoint_map = _dead_letter_checkpoint_map(checkpoint_plan)
            raw_history = payload.get("replay_history")
            replay_history = raw_history if isinstance(raw_history, list) else []
            raw_policy = payload.get("recovery_policy")
            if not isinstance(raw_policy, dict):
                raw_policy = payload.get("dead_letter_recovery_policy")
            recovery_policy = raw_policy if isinstance(raw_policy, dict) else None
            if not (
                admissions
                or quarantine_map
                or compensation_map
                or checkpoint_map
                or replay_history
                or recovery_policy
            ):
                # 无任何死信输入：不生成空计划，也不往普通 payload 里注入空键。
                # （`_plan_replay_admission` 等在无 payloads/records 时也是早退；
                #  此处原先缺守卫，导致 `proc({"a": 1})` 被多塞一个
                #  `replay_dead_letter_plan`，破坏「原样返回」契约。）
                return None
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call(
                "processor_dead_letter_replay_planner",
                admissions,
                quarantine_map,
                compensation_map,
                checkpoint_map,
                replay_history,
                recovery_policy,
            )
            if isinstance(plan, dict):
                self.last_dead_letter_plan = plan
                payload["replay_dead_letter_plan"] = plan
                dead_letter = plan.get("dead_letter")
                if isinstance(dead_letter, list) and dead_letter:
                    logger.warning(
                        "[Processor] dead letter replay plan: dead_letter=%s replay=%s suppressed=%s",
                        len(dead_letter),
                        len(plan.get("replay", []))
                        if isinstance(plan.get("replay"), list)
                        else 0,
                        len(plan.get("suppressed", []))
                        if isinstance(plan.get("suppressed"), list)
                        else 0,
                    )
                return plan
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] dead letter replay planner skipped: %s", exc)
        return None

    def _repair_payload(self, payload: Dict[str, Any], report: Dict[str, Any]) -> None:
        """Ask the evolved repair planner for a minimal plan; degrade on any error."""
        if os.environ.get("YZT_PAYLOAD_REPAIR_PLANNER", "1").strip().lower() in ("0", "false", "no"):
            return
        if not _repair_planner_ready():
            return
        try:
            required: List[str] = []
            types: Dict[str, str] = {}
            for violation in report.get("violations", []) or []:
                if not isinstance(violation, dict):
                    continue
                path = str(violation.get("path", "") or "")
                kind = violation.get("kind")
                if kind == "missing_required" and path:
                    required.append(path)
                elif kind == "type_mismatch" and path and "." not in path:
                    detail = str(violation.get("detail", "") or "")
                    marker = detail.find("expected ")
                    if marker >= 0:
                        expected = detail[marker + len("expected "):].split(",", 1)[0].strip()
                        if expected:
                            types[path] = expected
            schema: Dict[str, Any] = {}
            if required:
                schema["required"] = required
            if types:
                schema["types"] = types
            from auto_evolve.engine import feature_registry
            plan = feature_registry.call("processor_payload_repair_planner", payload, schema if schema else None)
            self.last_repair_plan = plan
            if not isinstance(plan, dict):
                return
            if plan.get("disposition") == "accept":
                normalized = plan.get("normalized_payload")
                if isinstance(normalized, dict):
                    payload.clear()
                    payload.update(normalized)
                    logger.info("[Processor] payload repaired by planner: %s", plan.get("actions"))
            else:
                logger.warning(
                    "[Processor] payload repair rejected: %s",
                    plan.get("reject_reasons", [])[:3],
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Processor] payload repair planner skipped: %s", exc)
        return None

    def _process(self, data: Dict[str, Any]) -> bool:
        """Internal processing method that returns True when done.
        
        Subclasses should override this to implement actual processing logic.
        Base implementation returns True to allow the pipeline to continue.
        """
        return True
    
    @property
    def pipeline_stages(self) -> Dict[str, Any]:
        return self.staged_results if hasattr(self, 'staged_results') else {}
    
    @pipeline_stages.setter
    def pipeline_stages(self, value: Dict[str, Any]):
        self.staged_results = value


class EventQueue:
    """Priority queue for ordering events across pipeline stages."""
    
    def __init__(self):
        self._counter: int = 0  # monotonically increasing priority counter
        self._event_map: Dict[str, List] = defaultdict(list)
    
    def enqueue(self, event_name: str, payload: Any):
        """Add an event to the queue with auto-incrementing priority."""
        heapq.heappush(self._event_map[event_name], (self._counter, payload))
        self._counter += 1
    
    def dequeue(self) -> Optional[Tuple[str, Any]]:
        """Remove and return the next highest-priority event (lowest counter value)."""
        # Find the event name with the smallest priority across all queues
        best_name: Optional[str] = None
        best_priority: int = -1
        
        for name, queue in self._event_map.items():
            if queue:
                priority = queue[0][0]  # peek at the top of the heap
                if best_name is None or priority < best_priority:
                    best_name = name
                    best_priority = priority
        
        if best_name is None:
            return None
        
        _, payload = heapq.heappop(self._event_map[best_name])
        
        # Clean up empty queues
        if not self._event_map[best_name]:
            del self._event_map[best_name]
        
        return best_name, payload
    
    def peek(self) -> Optional[Tuple[str, Any]]:
        """Return next event without removing it."""
        best_name: Optional[str] = None
        best_priority: int = -1
        
        for name, queue in self._event_map.items():
            if queue:
                priority = queue[0][0]
                if best_name is None or priority < best_priority:
                    best_name = name
                    best_priority = priority
        
        if best_name is None:
            return None
        
        return best_name, self._event_map[best_name][0][1]


class PipelineState(Enum):
    IDLE = auto()
    RUNNING = auto()
    PAUSED = auto()
    COMPLETED = auto()
    FAILED = auto()


def PipelineStage(name: str) -> Callable:
    """Decorator factory for marking functions as pipeline stages."""
    def decorator(func: Callable) -> Callable:
        func.__stage_name__ = name  # type: ignore
        return func
    return decorator


def StageResult(dataclass_type):
    """Type-safe wrapper for a stage's output datastructure."""
    class Result(dataclass_type):
        pass
    return Result


# evolved-wiring: processor_replay_admission_planner
def _call_evolved_processor_replay_admission_planner(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_admission_planner (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_admission_planner", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_batch_quarantine_planner
def _call_evolved_processor_batch_quarantine_planner(*args, **kwargs):
    """Auto-wired evolved capability processor_batch_quarantine_planner (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_batch_quarantine_planner", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_replay_determinism_auditor
def _call_evolved_processor_replay_determinism_auditor(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_determinism_auditor (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_determinism_auditor", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_replay_conflict_resolver
def _call_evolved_processor_replay_conflict_resolver(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_conflict_resolver (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_conflict_resolver", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_replay_side_effect_guard
def _call_evolved_processor_replay_side_effect_guard(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_side_effect_guard (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_side_effect_guard", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_replay_causality_planner
def _call_evolved_processor_replay_causality_planner(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_causality_planner (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_causality_planner", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_replay_compensation_planner
def _call_evolved_processor_replay_compensation_planner(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_compensation_planner (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_compensation_planner", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_replay_checkpoint_planner
def _call_evolved_processor_replay_checkpoint_planner(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_checkpoint_planner (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_checkpoint_planner", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_replay_lineage_explainer
def _call_evolved_processor_replay_lineage_explainer(*args, **kwargs):
    """Auto-wired evolved capability processor_replay_lineage_explainer (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_replay_lineage_explainer", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None


# evolved-wiring: processor_batch_replay_rollback_planner
def _call_evolved_processor_batch_replay_rollback_planner(*args, **kwargs):
    """Auto-wired evolved capability processor_batch_replay_rollback_planner (exception-isolated, fail-open)."""
    try:
        from auto_evolve.engine import feature_registry
        return feature_registry.call("processor_batch_replay_rollback_planner", *args, **kwargs)
    except Exception:  # noqa: BLE001
        return None

