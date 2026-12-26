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


class Processor:
    """Main processor that coordinates all pipeline stages."""

    def __init__(self) -> None:
        self.last_contract_report: Optional[Dict[str, Any]] = None
        self.last_repair_plan: Optional[Dict[str, Any]] = None
        self.last_anomaly_report: Optional[Dict[str, Any]] = None
        self.last_determinism_audit: Optional[Dict[str, Any]] = None

    def __call__(self, data: Dict[str, Any], config: Optional[Dict] = None) -> Dict[str, Any]:
        """Execute the main processing loop on given data with optional configuration."""
        result = {**data}  # shallow copy to preserve references
        self._preflight_payload(result)
        self._audit_replay_determinism(result)

        processed = self._process(result)
        if not processed:
            return result

        # Post-process any staged results that accumulated during execution
        for stage_result in self.pipeline_stages.values():
            if isinstance(stage_result, list) and len(stage_result) > 0:
                result.update(stage_result.pop())

        return result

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

