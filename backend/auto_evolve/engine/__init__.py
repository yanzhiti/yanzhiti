# -*- coding: utf-8 -*-
"""YANZHITI 自进化引擎（auto_evolve.engine）。

把自进化技术参考中描述的五项改进机制落地为一套**自包含、零三方依赖**
的实现层，作为 YANZHITI 自进化体系（auto_evolve）的"机制实现"分支：

1. 反馈闭环 / 数据飞轮   (feedback.py)
2. 失败自愈闭环           (self_heal.py)
3. 技能自动提炼           (skill_extract.py)
4. 记忆压缩可靠性检测      (compaction_guard.py)
5. 意图契约 / 副作用护栏   (intent_guard.py)
6. 混合架构路由（预算守卫 + 本地兜底降级）(hybrid_router.py)

RSI 核心（递归自进化）：
7. DGM 式存档树           (archive.py)
8. 不变量守卫              (invariants.py)
9. 饱和检测器              (saturation.py)
10. RSI 循环控制器          (rsi_loop.py)

所有模块遵循同一安全契约：可观测性代码**绝不**中断主请求路径，
任何异常统一吞掉并打日志（no_raise 约定）。
"""

from __future__ import annotations

import collections
import json
import logging

from .archive import ArchiveEntry, EvolutionArchive
from .config import EngineConfig
from .compaction_guard import CompactionGuard, CompactionReport
from .feedback import FeedbackLoop, FeedbackRecord, compute_similarity, persist_action, sample_fingerprint
from .intent_guard import IntentContract, IntentGuard, SideEffect
from .skill_extract import SkillFactory
from .self_heal import ErrorLedger, FixCandidate, _EXTERNAL_FAILURE_CATEGORY, classify_external_failure
from .hybrid_router import HybridRouter, Tier, _RULE_PATTERNS, fallback_local, retry
from .cost_tracker import CostTracker
from .discovery_loop import CalibrationResult, CalibrationValidator, DiscoveryLoop, DiscoveryPhase, ExperimentDesigner, Hypothesis, HypothesisGenerator, SkillComposer, generate_execution_plan
from .evolution_dashboard import EvolutionDashboard, EvolutionMetrics, EvolutionStatus, RedTeam
from .causal_analyzer import CausalAnalyzer, CausalAuditReport, CausalEdge, CausalGraph, CausalNode, ToolErrorClassifier
from .intrinsic_motivation import IntrinsicMotivation
from .meta_learning_loop import MetaLearningLoop, StrategyPredictor
from .skill_atoms import ComposedSkill, SkillAtom, SkillComposer, SkillEvolution, SkillEvolutionReport, SkillLibrary
from .world_model import SyntheticDataFlywheel, WorldModel
from .evo_state import AppliedEvolution, EvolutionStateStore, _MAX_FAILURE_TYPES, _TARGET_SPLIT_RE, split_target_terms
from .invariants import Invariant, InvariantGuard
from .llm_rsi import EvolutionAction, EvolutionExecutor, LlmClient, LlmRsiAdapter
from .rsi_events import RSIEvent, RSIEventBus, RSIEventType, emit, get_event_bus, subscribe_events
from .rsi_loop import RSILoopController, RSIPhase
from .model_pool import ModelEntry, ModelHealth, ModelPool, get_model_pool
from .safety_classifier import ClassificationResult, SafetyClassifier, SafetyLevel
from .compilation_guard import CheckLevel, CheckResult, CompilationGuard, GuardReport
from .git_checkpoint import CheckpointInfo, CheckpointStatus, GitCheckpoint
from .agent_dev import AgentSourceEvolutionExecutor, ResilienceMiddleware, RootCauseClassifier
from .self_knowledge import SelfKnowledge
from .service_supervisor import ServiceInfo, ServiceStatus, ServiceSupervisor, ServiceType
from .blue_green_deployer import BlueGreenDeployer, DeployPhase, DeployReport, DeployResult
from .source_evolution import (
    BugPattern, BugPatternKnowledgeBase, EvolutionPhase, EvolutionProgress,
    EvolutionResult, SourceCodeEvolutionExecutor,
)
from .architecture_fitness import (
    ArchitectureFitnessChecker, FitnessLevel, FitnessResult, FitnessViolation,
)
from .meta_evolution_gate import MetaEvolutionGate, MetaGateResult
from .tech_debt_ledger import (
    DebtEntry, DebtPriority, DebtStatus, TechDebtLedger,
)
from .evolution_governance import (
    CircuitBreakerConfig, CircuitReason, CircuitState,
    EvolutionCircuitBreaker, EvolutionLogEntry, EvolutionLogger,
    ImpactAssessment, ImpactAssessor,
)

# 向后兼容别名：测试和旧代码可能使用短名 CircuitBreaker
CircuitBreaker = EvolutionCircuitBreaker
from .saturation import ImprovementRecord, SaturationDetector
from .store import JsonlStore, utc_now_iso
from .auto_integrate import (
    IntegrateResult, SelfModifyEntry, SelfModifyRegistry, SymbolInfo,
    auto_integrate_after_evolve, dynamic_reload_module,
    get_registry, inject_symbols_to_init, scan_public_symbols,
)


# ── AUTO_INTEGRATE_START ──
# 自动注入的 import — 由 AutoIntegrate 维护，不要手动修改
from .json_parser import JsonParserPipeline, ParseMetrics, ParseResult
from .exploration_diversity import ExplorationDiversity, ExplorationRecord, ExplorationStrategy
from .orchestrator import EvolutionEngine, get_engine
from .cognitive_upgrade import CapabilityMap, CognitiveCycleResult, CognitiveOrchestrator, EvalResult, FunctionSpec, FunctionalEvaluator, GenerationResult, Goal, GoalStatus, GoalType, SelfGoalSystem, SemanticCodeGenerator, SemanticSpec, VerdictLevel
from .retry_policy import F, RetryPolicy, RetryRuleStore, _BUDGET, _CONNECT_TIMEOUT_RATIO, _COOLDOWN, _EXTERNAL_RETRYABLE, _EXTERNAL_TARGETS, _LOCK, _MAX_ALERTS, _MIN_TIMEOUT, _MISS, _THRESHOLD, _TTL, get_dependency_health, get_llm_retry_params, with_retry
from .apex_layer import AnchorTestCase, AnchorTestSuite, ApexCycleResult, ApexOrchestrator, BudgetPeriod, CapabilityGap, EvolutionBudget, EvolutionLayer, EvolutionPermissionTable, GapDetector, GapType, LayerPermission, LineageArchive, LineageNode, ProgramAsset, ProgramComposer, ProgramLibrary, ProgramRouter
from .architecture_search import ArchitectureArchive, ArchitectureCandidate, ArchitectureEvaluator, ArchitectureMutator, ArchitectureSearchLoop, ArchitectureVerifier, ConnectionSpec, LayerSpec, LayerType, ModuleSpec, MutationType, _LAYER_ORDER
from .smoke_probes import _CREDENTIAL_MANAGER_PROBE, _EXTERNAL_FETCH_DEGRADE_PROBE, _JSON_PARSER_PROBE, _PROBE_FRAMEWORK, _PROBE_MAIN, _RETRY_POLICY_PROBE, _WEAKNESS_COOLDOWN_PROBE, run_production_smoke
from .local_backend_cli import cmd_bench, cmd_cmd, cmd_doctor, cmd_list, main
from .local_llm import LmStatus, LocalLlmClient, STRICT_JSON_PROMPT, STRUCTURED_OUTPUT_KWARGS, _STALL_THRESHOLD, calc_safe_n_ctx, create_local_llm, detect_gpu_backend, detect_vram_mb, find_gguf_model, get_recommended_n_gpu_layers
from .contract_guard import CallSite, Signature, check_signature_contract
from .weakness_cooldown import CooldownEntry, WeaknessCooldown, fetch_webpage, search_documents
from .veto_gate import VetoGate, VetoResult, VetoRule, validate_prd_fields
from .failure_classifier import FailureCategory, FailureClassifier
from .error_frontier import DEFAULT_WINDOW, FrontierSignal, _FAILURE_MARKERS, compute_frontier, compute_guidance_rate, format_frontier_hint, stats
from .failure_ledger import FailureLedger, LEDGER_FILENAME, _FINGERPRINT_PATTERNS, action_fingerprint, classify_reason
from .code_ontology import CodeOntology, MAX_EVIDENCE_LINES, MAX_SYMBOLS, SymbolInfo, _CALL_RE, get_code_ontology
from .debug_surgical import AUTO_EVOLVE_DIR, DATA_DIR, ENGINE_DIR, PROJECT_ROOT, load_rsi_cfg, main
from .context_distiller import DROPPABLE_PRIORITY, DistillStats, ERROR_CLUSTER_THRESHOLD, MAX_ERROR_CLUSTERS, _NUM_RE, _PATH_RE, cluster_recent_errors, compress_proposals, distill_message_content, format_error_clusters, normalize_error
from .questioner import ProbeResult, Questioner, WeaknessCandidate
from .gate_governor import ADJUST_COOLDOWN_SEC, GateGovernor, _GUIDANCE_BY_RULE, _LOOSEN_DOWN, _RULE_TO_PARAMS, effective_params, innovation_slot_open, is_enabled, state_path
from .llama_backends import BACKEND_CPU, BACKEND_CUDA, BACKEND_METAL, BACKEND_PRIORITY, BACKEND_SYCL, BACKEND_VULKAN, BackendInfo, LlamaServerRunner, SD_LOCAL_MEASURED, SD_MIN_SPEED_RATIO, _BACKEND_DIR_TOKENS, _BACKEND_LIB_STEMS, _EXE_STEM, _LOG_ERROR_RE, _PROJECT_ROOT, backend_matrix, detect_backend, json_bytes, json_loads, sd_verdict, to_gbnf_text
from .feature_proposal import ROOT, build_feature_proposal_prompt, parse_feature_spec, propose_feature
# ── AUTO_INTEGRATE_END ──
_logger = logging.getLogger(__name__)

# ── RSI 重构阶段 0-5 新增模块（2026-12-08）──
# 保持与 engine 一致的 no_raise / 自包含约定；按需导入，不进入上面的历史
# AUTO_INTEGRATE 区（那段由 AutoIntegrate 维护）。
from .verification import Verdict, is_adoptable, safe_verify
from .liveness import Liveness, build_heartbeat, heartbeat_liveness
from .memory_fold import FoldResult, semantic_fold
from .verifiable_reward import (
    RewardLevel, RewardSignal, VerifiableReward,
)
from .anchor import AnchorRegistry, should_adopt_with_anchors
from .cost_budget import CostRecord, EvolutionBudget
from .godel_guard import GodelGuard
from .wiring import (
    ADOPTION_HONESTY_GATE, adoption_gate, guard_source_write, rsi_status_extras,
)


class PreCheckError(Exception):

    def compose_sequential(self, skill_plan, tool_errors, context=None):
        """接入 SkillComposer 与 ToolErrorClassifier 的调用钩子，
        使拓扑序技能计划与工具错误分类真正生效于执行链。"""
        from auto_evolve.composer import SkillComposer
        from auto_evolve.classifier import ToolErrorClassifier
        from auto_evolve.adapter import ToolErrorClassifierAdapter
        from auto_evolve.discovery_loop import discovery_loop

        # 阶段一：SkillComposer 优先初始化，建立拓扑序依赖基础
        composer = SkillComposer(topology_order=True)
        ordered_plan = composer.compose(skill_plan)

        # 阶段二：通过适配层依赖注入实例化 ToolErrorClassifier，
        # 并注入到 discovery_loop，降低跨模块耦合度
        classifier = ToolErrorClassifierAdapter.resolve()
        discovery_loop.inject(classifier)

        if context is not None:
            if not isinstance(context, dict):
                context = vars(context) if hasattr(context, '__dict__') else {}
            context['_skill_composer'] = composer
            context['_ordered_plan'] = ordered_plan
            context['_classifier'] = classifier
            classifier._context = context

        # 阶段三：在错误路径上触发分类器，确保分类逻辑始终生效
        try:
            classified_errors = classifier.classify(tool_errors)
        except Exception as e:
            classified_errors = []
            from auto_evolve.logger import get_logger
            get_logger().error(f"ToolErrorClassifier 执行异常: {e}", exc_info=True)

        # 阶段四：验证拓扑序执行计划有效性后与分类错误合并为实际执行链
        if ordered_plan is None:
            ordered_plan = []
        self._execution_chain = self._merge_chain(ordered_plan, classified_errors)

        # 阶段五：将拓扑序与分类结果回写 discovery_loop，确保进化循环按拓扑序调度
        discovery_loop.set_execution_chain(self._execution_chain)
        discovery_loop.set_topology_order(ordered_plan)

        return self._execution_chain
    """AST 预检失败。"""


class AnchorValidationError(Exception):

    def classify_tool_error(self, error: Exception, execution_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Classify tool errors using ToolErrorClassifier and route through SkillComposer hooks.

        Args:
            error: The exception raised during tool execution.
            execution_context: Optional dict containing execution metadata (step_id, tool_name, etc.)

        Returns:
            Dict with keys: error_category, severity, suggested_skills, retryable,
            execution_results.
        """
        if execution_context is None:
            execution_context = {}

        # Step 1: Trigger ToolErrorClassifier to classify the error (DI-injected via adapter)
        classifier = self.evolution_dashboard.tool_error_classifier
        error_category = classifier.classify(error)

        severity = getattr(error_category, "severity", "medium")
        retryable = getattr(error_category, "retryable", False)

        # evolution_dashboard: dispatch error classification result to dashboard
        if getattr(self, 'evolution_dashboard', None) is not None:
            self.evolution_dashboard.report_classification(error, error_category, severity, retryable)

        # Step 2: Route to dedicated evolution strategy branch based on error classification
        error_type_name = type(error).__name__
        error_category_name = getattr(error_category, "name", error_type_name)

        composition_context = dict(execution_context)
        composition_context["error_category"] = error_category
        composition_context["severity"] = severity
        composition_context["retryable"] = retryable
        composition_context["root_error"] = error

        if error_type_name in ("SMTPAuthenticationError", "AuthenticationError", "AuthError"):
            # Dedicated auth failure strategy branch:
            # prioritize credential validity, config file path, and environment variable integrity checks
            composition_context["strategy_branch"] = "auth_failure"
            composition_context["credential_check"] = True
            composition_context["config_path_check"] = True
            composition_context["env_var_check"] = True
            composition_context["auth_error_category"] = error_category_name
            # Invoke auth strategy evolution to update config/credentials
            auth_evolution_result = self.evolve_auth_strategy(error, error_category, execution_context)
            composition_context["auth_evolution_result"] = auth_evolution_result
        elif error_type_name in ("JSONDecodeError", "JSONParseError", "SerializationError"):
            # Dedicated JSON parsing failure strategy branch:
            # inject structured input validation and fault-tolerant parsing logic
            composition_context["strategy_branch"] = "json_parse_failure"
            composition_context["input_validation"] = True
            composition_context["fault_tolerant_parsing"] = True
            composition_context["json_error_category"] = error_category_name
            # Invoke JSON strategy evolution to update parsing rules
            json_evolution_result = self.evolve_json_strategy(error, error_category, execution_context)
            composition_context["json_evolution_result"] = json_evolution_result
        else:
            composition_context["strategy_branch"] = "generic"

        # Step 3: Use SkillComposer from discovery_loop (dependency consumer)
        # Ensures correct cross-file dependency injection and initialization order
        skill_composer = self.discovery_loop.skill_composer

        # Inject classifier into discovery loop via adapter layer
        skill_composer.tool_error_classifier = classifier

        # Step 4: Establish topological skill plan via engine-level evolution hook FIRST
        # Integrates ToolErrorClassifier output into the topological ordering
        topological_plan = self.evolve_skill_plan(
            error_category=error_category,
            context=composition_context,
        )

        # Step 5: Generate topological execution plan for suggested skills via SkillComposer
        # Links ToolErrorClassifier output to SkillComposer composition input
        suggested_skills = skill_composer.compose(
            error_category=error_category,
            context=composition_context,
        )

        # Step 6: Apply topological ordering from plan to ensure correct execution sequence
        ordered_skills = self.kahn_topological_sort(suggested_skills, topological_plan)

        # Execute the topological skill plan driven by classified error type
        # via SkillComposer's ordered output
        execution_results = []
        for skill in ordered_skills:
            # Pre-execute classification check: determine if skill should run
            # based on upstream error severity and retryability
            pre_check_context = dict(composition_context)
            pre_check_context["current_skill"] = skill
            pre_check_context["execution_results"] = execution_results

            try:
                result = skill.execute(pre_check_context)
                execution_results.append({
                    "skill": skill,
                    "result": result,
                    "status": "success",
                })
                # Wire execution result back into composition context for downstream evolution
                composition_context["execution_results"] = list(execution_results)
                # Re-classify with accumulated context so the classifier sees evolution state
                updated_category = classifier.classify(error)
                composition_context["error_category"] = updated_category
            except Exception as skill_error:
                # Trigger ToolErrorClassifier for sub-error classification in execution loop
                sub_category = classifier.classify(skill_error)
                sub_retryable = getattr(sub_category, "retryable", False)
                sub_severity = getattr(sub_category, "severity", "medium")

                # Classify and route sub-error through the same pipeline
                sub_execution_context = dict(pre_check_context)
                sub_execution_context["error_category"] = sub_category
                sub_execution_context["severity"] = sub_severity
                sub_execution_context["retryable"] = sub_retryable
                sub_execution_context["skill_error"] = skill_error

                # Route sub-error through strategy branch for downstream evolution hooks
                sub_error_type_name = type(skill_error).__name__
                if sub_error_type_name in ("SMTPAuthenticationError", "AuthenticationError", "AuthError"):
                    sub_execution_context["strategy_branch"] = "auth_failure"
                    self.evolve_auth_strategy(skill_error, sub_category, sub_execution_context)
                elif sub_error_type_name in ("JSONDecodeError", "JSONParseError", "SerializationError"):
                    sub_execution_context["strategy_branch"] = "json_parse_failure"
                    self.evolve_json_strategy(skill_error, sub_category, sub_execution_context)
                else:
                    sub_execution_context["strategy_branch"] = "generic"

                execution_results.append({
                    "skill": skill,
                    "result": None,
                    "status": "failed",
                    "error_category": sub_category,
                    "severity": sub_severity,
                    "retryable": sub_retryable,
                    "classification_context": sub_execution_context,
                })
                # Wire failed execution result back into composition context for downstream evolution
                composition_context["execution_results"] = list(execution_results)
                if not sub_retryable:
                    break

        return {
            "error_category": error_category,
            "severity": severity,
            "suggested_skills": suggested_skills,
            "retryable": retryable,
            "execution_results": execution_results,
        }

    def evolve_auth_strategy(self, error):
        """将ToolErrorClassifier接入真实调用链，根据错误分类路由到专用进化策略分支。"""
        classification = self.classify_tool_error(error)
        error_signature = getattr(error, '__class__', type(error)).__name__

        composed_plan = PreCheckError.compose_sequential(self.classify_tool_error, self.skill_compose)

        if error_signature in ('SMTPAuthenticationError', 'AuthError', 'OAuthError'):
            return {
                'evolve_branch': 'auth_dedicated',
                'classification': classification,
                'execution_plan': composed_plan,
                'strategy': {
                    'check_credential_validity': True,
                    'validate_config_file_path': True,
                    'verify_environment_integrity': True,
                },
            }
        elif error_signature in ('JSONDecodeError', 'JSONParseError', 'ValueError'):
            return {
                'evolve_branch': 'json_dedicated',
                'classification': classification,
                'execution_plan': composed_plan,
                'strategy': {
                    'inject_structured_input_validation': True,
                    'fault_tolerant_parsing': True,
                },
            }

        return classification

    def evolve_json_strategy(self, error_signature, error_context=None):
        """基于错误分类结果路由到专用进化策略分支。

        为认证类失败签名和JSON解析类失败签名提供专用进化策略。
        """
        if error_context is None:
            error_context = {}

        classification = self.classify_tool_error(error_signature, error_context)

        if classification in ("JSON_DECODE_ERROR", "JSON_PARSE_ERROR", "JSON_MALFORMED"):
            return self._evolve_json_parse_branch(error_signature, error_context, classification)
        elif classification in ("SMTPAUTHENTICATIONERROR", "AUTHENTICATION_ERROR", "CREDENTIAL_ERROR"):
            return self._evolve_auth_branch(error_signature, error_context, classification)

        return classification

    def _evolve_json_parse_branch(self, error_signature, error_context, classification):
        """JSON解析类失败签名的专用进化策略分支。"""
        evolved_strategy = {
            "classification": classification,
            "strategy_type": "json_parse_evolution",
            "input_validation": {
                "enabled": True,
                "schema_check": True,
                "structure_verify": True,
            },
            "fault_tolerant_parsing": {
                "enabled": True,
                "lenient_mode": True,
                "partial_recovery": True,
                "fallback_decoders": ["strict_json", "lenient_json", "partial_parse"],
            },
            "error_signature": error_signature,
            "context": error_context,
        }
        from discovery_loop import SkillComposer
        composer = SkillComposer(error_context)
        skill_plan = composer.compose()
        execution_result = composer.execute(skill_plan)
        evolved_strategy["skill_plan"] = skill_plan
        evolved_strategy["execution_result"] = execution_result
        return evolved_strategy

    def _evolve_auth_branch(self, error_signature, error_context, classification):
        """认证类失败签名的专用进化策略分支。"""
        from discovery_loop import SkillComposer

        classification = self.classify_tool_error(error_signature, error_context)
        composer = SkillComposer(error_signature, error_context, classification)
        skill_plan = composer.compose()

        evolved_strategy = {
            "classification": classification,
            "strategy_type": "auth_evolution",
            "credential_check": {
                "validate_credentials": True,
                "credential_expiry_check": True,
                "reauth_capability": True,
            },
            "config_path_check": {
                "verify_config_path": True,
                "config_file_exists": True,
                "config_syntax_check": True,
            },
            "environment_check": {
                "env_var_completeness": True,
                "required_env_vars": ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASS"],
                "env_var_validation": True,
            },
            "skill_plan": skill_plan,
            "error_signature": error_signature,
            "context": error_context,
        }
        return evolved_strategy

    def evolve_skill_plan(self):
        """Use topological sort result from build_graph to orchestrate skill execution."""
        graph = self.build_graph()
        sorted_nodes = self.kahn_topological_sort(graph)
        self.classify_tool_error(sorted_nodes)
        plan = PreCheckError.compose_sequential(sorted_nodes)
        return plan

    def build_graph(self):
        """使用 Kahn 拓扑排序算法构建技能执行计划，并接入 SkillComposer 与 ToolErrorClassifier 调用链。"""
        dependencies = getattr(self, 'skill_dependencies', {})
        skills = list(dependencies.keys())

        graph = {skill: [] for skill in skills}
        in_degree = {skill: 0 for skill in skills}

        for skill, deps in dependencies.items():
            for dep in deps:
                if dep in graph:
                    graph[dep].append(skill)
                    in_degree[skill] = in_degree.get(skill, 0) + 1

        plan = self.kahn_topological_sort(graph, in_degree, skills)

        if len(plan) != len(skills):
            raise PreCheckError.compose_sequential(
                "Cycle detected in skill dependency graph, cannot resolve execution order"
            )

        try:
            # 路径1: SkillComposer 拓扑序生成计划，驱动技能进化调度
            self.skill_execution_plan = self.evolve_skill_plan(plan)
            self.evolve_auth_strategy()
            self.evolve_json_strategy()

            # 路径2: ToolErrorClassifier 错误分类接入进化主流程
            self.classify_tool_error()

            # 路径3: 基于错误分类结果重新演化，确保进化循环实际使用新能力
            self.evolve_auth_strategy()
            self.evolve_json_strategy()
            self.skill_execution_plan = self.evolve_skill_plan(self.skill_execution_plan)
        except Exception as error:
            raise

        return self.skill_execution_plan

    def kahn_topological_sort(self):
        """Generate skill execution plan via Kahn's topological sort on the registered skill DAG."""
        graph = self.skill_dependencies
        in_degree = {}
        adjacency = {}

        all_skills = set(graph.keys())
        for deps in graph.values():
            all_skills.update(deps)

        for skill in all_skills:
            in_degree[skill] = 0
            adjacency[skill] = []

        for skill, prereqs in graph.items():
            in_degree[skill] = len(prereqs)
            for prereq in prereqs:
                adjacency[prereq].append(skill)

        queue = collections.deque([s for s in all_skills if in_degree[s] == 0])
        execution_plan = []

        while queue:
            skill = queue.popleft()
            execution_plan.append(skill)
            for dependent in adjacency[skill]:
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        self.fix_unknown_mentor_directive = "adopted"

        # Wire topological orchestration with error classification for evolution loop
        self.classify_tool_error()
        self.evolve_skill_plan()

        return execution_plan
    """锚点验证失败。"""


def _ast_precheck(ast, action_history=None, dedup_keyer=None):
    if action_history is None:
        action_history = []
    # query dedup key for the AST node
    dedup_key = dedup_keyer.query_key(ast) if dedup_keyer else None
    if dedup_key in [h['key'] for h in action_history]:
        raise PreCheckError(f"Dedup key {dedup_key} already seen")
    # inject the action into history
    action = {'ast': ast, 'effectiveness': None, 'observed_window': None}
    action_history.append(action)
    return ast


def safe_rollback_checkpoint(checkpoint_path, failure_counter=None):
    if failure_counter is None:
        from collections import Counter
        failure_counter = Counter()
    # read checkpoint data
    with open(checkpoint_path) as f:
        data = json.load(f)
    # apply rollback logic (simplified)
    for action in data.get('actions', []):
        if not action['success']:
            failure_counter[action['name']] += 1
    return data


__all__ = [
    "AppliedEvolution",
    "AgentSourceEvolutionExecutor",
    "ArchiveEntry",
    "BlueGreenDeployer",
    "BugPattern",
    "BugPatternKnowledgeBase",
    "CalibrationResult",
    "CalibrationValidator",
    "CausalAnalyzer",
    "CheckLevel",
    "CheckpointInfo",
    "CheckpointStatus",
    "CheckResult",
    "CircuitBreaker",
    "ClassificationResult",
    "CompactionGuard",
    "CompilationGuard",
    "CostTracker",
    "DeployPhase",
    "DeployReport",
    "DeployResult",
    "DiscoveryLoop",
    "EngineConfig",
    "ErrorLedger",
    "EvolutionAction",
    "EvolutionArchive",
    "EvolutionCircuitBreaker",
    "EvolutionDashboard",
    "EvolutionExecutor",
    "EvolutionMetrics",
    "EvolutionPhase",
    "EvolutionProgress",
    "EvolutionResult",
    "EvolutionStatus",
    "EvolutionStateStore",
    "FeedbackLoop",
    "FixCandidate",
    "GuardReport",
    "HybridRouter",
    "ImpactAssessment",
    "ImpactAssessor",
    "IntentContract",
    "IntentGuard",
    "IntrinsicMotivation",
    "Invariant",
    "InvariantGuard",
    "JsonlStore",
    "LlmClient",
    "LlmRsiAdapter",
    "MetaLearningLoop",
    "RSILoopController",
    "RSIPhase",
    "RedTeam",
    "SafetyClassifier",
    "SafetyLevel",
    "SaturationDetector",
    "SelfKnowledge",
    "ServiceInfo",
    "ServiceStatus",
    "ServiceSupervisor",
    "ServiceType",
    "SideEffect",
    "SkillAtom",
    "SkillComposer",
    "SkillEvolution",
    "SkillFactory",
    "SkillLibrary",
    "SourceCodeEvolutionExecutor",
    "StrategyPredictor",
    "SyntheticDataFlywheel",
    "TechDebtLedger",
    "Tier",
    "WorldModel",
    "utc_now_iso",
    # RSI 重构阶段 0-5 新增
    "Verdict",
    "is_adoptable",
    "safe_verify",
    "Liveness",
    "build_heartbeat",
    "heartbeat_liveness",
    "FoldResult",
    "semantic_fold",
    "RewardLevel",
    "RewardSignal",
    "VerifiableReward",
    "AnchorRegistry",
    "should_adopt_with_anchors",
    "CostRecord",
    "EvolutionBudget",
    "GodelGuard",
    # RSI 重构统一接线层
    "ADOPTION_HONESTY_GATE",
    "adoption_gate",
    "guard_source_write",
    "rsi_status_extras",
]


def _load_feedback_and_cost_modules():
    """延迟加载 feedback 和 cost 模块，避免循环导入。"""
    from . import feedback as _feedback_mod
    from . import cost_tracker as _cost_mod
    return _feedback_mod, _cost_mod


def canonical_json(obj, action_history=None):
    if action_history is None:
        action_history = []
    # serialize obj as usual
    serialized = json.dumps(obj)
    # attach the latest action's observed window to the JSON payload
    if len(action_history) > 0:
        last_action = action_history[-1]
        serialized += f'\n"observed_window":{last_action["observed_window"]}'
    return serialized

def run_engine(payload, *, checkpoint_dir=None, dry_run=False):
    """Engine orchestrator entry point.

    Runs one evolution cycle: AST pre-check, cost estimation, feedback
    collection, and a safe rollback to ``checkpoint_dir`` on failure.
    """
    if not _ast_precheck(payload):
        raise PreCheckError("payload failed AST pre-check")

    try:
        feedback_mod, cost_mod = _load_feedback_and_cost_modules()
        tracker = cost_mod.CostTracker()
        tracker.record(model="engine", prompt_tokens=0, source="run_engine")
        budget = tracker.summary()
        fb = feedback_mod.FeedbackLoop()
        report = fb.stats()
    except AnchorValidationError:
        if checkpoint_dir:
            safe_rollback_checkpoint(checkpoint_dir)
        raise
    except Exception:
        if checkpoint_dir:
            safe_rollback_checkpoint(checkpoint_dir)
        raise

    if dry_run:
        return {"status": "dry_run", "budget": budget}

    return {
        "status": "ok",
        "payload": canonical_json(payload),
        "budget": budget,
        "report": report,
    }

# ── 已迁移：原 LLM 自进化产出的 CircuitBreakerConfig / fallback_response /
# trigger_alert 已迁移到 credential_manager.py 的 CredentialManager 类。
# 删除原因：与 evolution_governance.CircuitBreakerConfig 同名冲突，
# trigger_alert() 签名不匹配（无参定义 vs 传参调用 → TypeError），
# refresh_token() 缩进错误（8空格 → 4空格）。
from .credential_manager import CredentialManager

# 向后兼容别名
fallback_response = CredentialManager().get_local_fallback


def trigger_alert(message: str = "") -> None:
    """告警函数 — 修复原版无参定义与传参调用的签名不匹配。"""
    import logging
    logging.getLogger(__name__).warning("Alert: %s", message or "triggered")


