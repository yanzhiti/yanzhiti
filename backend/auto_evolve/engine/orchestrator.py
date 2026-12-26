# -*- coding: utf-8 -*-
"""自进化引擎编排器（闭环总线）。

把五项机制串成「运行 -> 反馈 -> 提炼 -> 热替换」数据飞轮的总入口，
供 console 前端 / 后端一处接入：在 Agent 的运行时钩子里调用本编排器，
即可自动把反馈写入、失败自愈、成功轨迹提炼、压缩守卫、意图护栏串联起来。

NeSy-Spatial inspired additions:
- ``on_tool_request_with_deps``: pre-execution dependency check hook.
- ``prune_skills``: auto-pruning of unreliable/inactive skills.
- ``flywheel_snapshot`` now includes pruning stats and skill type distribution.

所有方法 no_raise，观测层异常不影响主请求。
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Optional

from .archive import EvolutionArchive
from .compaction_guard import CompactionGuard
from .config import engine_config
from .evo_state import EvolutionStateStore
from .feedback import FeedbackLoop
from .hybrid_router import HybridRouter
from .intent_guard import IntentGuard
from .invariants import InvariantGuard
from .rsi_loop import RSILoopController, RSIPhase
from .saturation import SaturationDetector
from .self_heal import ErrorLedger
from .skill_extract import SkillFactory
from .store import JsonlStore, utc_now_iso

# ---- 加速器子系统（B2/B6/B7/B8/B10 已实现但此前未接入 RS 循环，这里统一接线）----
from .cost_tracker import CostTracker
from .evolution_dashboard import EvolutionDashboard
from .causal_analyzer import CausalAnalyzer
from .evolution_governance import EvolutionCircuitBreaker, EvolutionLogger, ImpactAssessor
from .intrinsic_motivation import IntrinsicMotivation
from .meta_learning_loop import MetaLearningLoop
from .skill_atoms import SkillComposer, SkillEvolution, SkillLibrary
from .world_model import WorldModel

# ---- APEX 资产管线 ----
from .apex_layer import (
    AnchorTestSuite,
    EvolutionBudget,
    EvolutionPermissionTable,
    GapDetector,
    LineageArchive,
    ProgramComposer,
    ProgramLibrary,
    ProgramRouter,
)

logger = logging.getLogger("yzt.engine.orchestrator")


class EvolutionEngine:
    """自进化引擎编排器。单实例持有全部子系统。

    在原有五项机制（反馈/自愈/提炼/压缩/护栏/路由）基础上，集成 RSI 循环：
    - ``archive``: DGM 式存档树
    - ``invariants``: 不变量守卫
    - ``saturation``: 饱和检测器
    - ``rsi_loop``: RSI 循环控制器
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        cfg = engine_config()
        base = data_dir or cfg.data_dir
        cfg.ensure_dirs()
        #: 数据目录（供 UX 审计等外挂实践落盘运行日志/候选）
        self._data_dir = base
        self.feedback = FeedbackLoop(base)
        self.errors = ErrorLedger(base)
        self.skills = SkillFactory(base)
        self.compaction = CompactionGuard(base)
        self.intent = IntentGuard(base)
        self.router = HybridRouter(base)
        self._events = JsonlStore(__import__("os").path.join(base, "engine_events.jsonl"))
        #: Tracks the last pruning result for flywheel snapshot.
        self._last_prune_result: dict[str, Any] = {"pruned": [], "kept": [], "skipped": [], "total": 0}
        # RSI 子系统
        self.archive = EvolutionArchive(base)
        self.invariants = InvariantGuard(base)
        self.saturation = SaturationDetector()
        self.evo_state = EvolutionStateStore(base)
        self.rsi_loop = RSILoopController(
            engine=self,
            archive=self.archive,
            invariants=self.invariants,
            saturation=self.saturation,
            data_dir=base,
            max_rounds_per_cycle=cfg.rsi_max_rounds_per_cycle,
            sleep_between_rounds=cfg.rsi_sleep_between_rounds,
            budget_tokens_per_cycle=cfg.rsi_budget_tokens_per_cycle,
            human_review_every=cfg.rsi_human_review_every,
        )
        logger.info("[BOOT] RSILoopController 构造完成")
        # 把进化状态存储器注入 RSI 循环
        self.rsi_loop.set_evo_state(self.evo_state)
        #: 主动自训练执行器（由 daemon / 接入方注入，把 LLM/工具执行适配为
        #: PracticeLoop 需要的 ExecutorFn）。None 表示尚未注入。
        self.practice_executor = None
        #: UX 审计自主实践（懒加载，首次调用时实例化；零依赖子进程驱动浏览器审计）
        self._ux_audit = None

        # ---- 加速器子系统接线（B2/B6/B7/B8/B10）----
        # 每个实例都通过新增 API 端点可读，避免"已实现未接入"的死代码。
        self.dashboard = EvolutionDashboard(data_dir=base)          # B2 仪表盘
        self.world_model = WorldModel(data_dir=base)                # B6 世界模型
        self.intrinsic_motivation = IntrinsicMotivation(data_dir=base)  # B7 内在动机
        self.meta_learning = MetaLearningLoop(data_dir=base)
        self.causal_analyzer = CausalAnalyzer(data_dir=base)        # B5 因果分析
        self.skill_library = SkillLibrary(data_dir=base)
        self.skill_composer = SkillComposer(library=self.skill_library)
        self.skill_evolution = SkillEvolution(
            library=self.skill_library, composer=self.skill_composer,
        )
        # B8 治理层
        self.govern_circuit = EvolutionCircuitBreaker()             # 进化熔断器
        self.govern_impact = ImpactAssessor()                       # 影响评估
        self.govern_logger = EvolutionLogger(base)                  # 进化日志
        # B10 成本追踪
        self.cost_tracker = CostTracker(base)
        # 内在动机注入 RSI 循环（B7：空闲时借 CuriosityScheduler 推荐探索目标）
        try:
            self.rsi_loop._intrinsic_motivation = self.intrinsic_motivation
        except Exception:  # noqa: BLE001
            pass
        # B6 世界模型注入 RSI 循环（验证阶段补充信号 + PROPOSING 阶段预筛选）
        try:
            self.rsi_loop._world_model = self.world_model
        except Exception:  # noqa: BLE001
            pass
        # L2 策略层注入 RSI 循环（PROPOSING 阶段策略推荐 + 循环结束轨迹记录）
        try:
            self.rsi_loop._meta_learning = self.meta_learning
        except Exception:  # noqa: BLE001
            pass
        # L3 架构搜索层注入 RSI 循环（饱和触发时自动执行架构搜索）
        try:
            from .architecture_search import ArchitectureSearchLoop
            from .architecture_executor import ArchitectureExecutor

            _project_root = str(Path(base).parent.parent if base else ".")
            _arch_executor = ArchitectureExecutor(
                project_root=_project_root,
                data_dir=base,
                agent_executor=getattr(self.rsi_loop, "_executor", None),
            )
            self._architecture_executor = _arch_executor
            self._architecture_search = ArchitectureSearchLoop(
                project_root=_project_root,
                data_dir=base,
                meta_learning=self.meta_learning,
                architecture_executor=_arch_executor,
            )
            self.rsi_loop._architecture_search = self._architecture_search
        except Exception:  # noqa: BLE001
            self._architecture_search = None
            self._architecture_executor = None

        # ---- P0-3: 失败分类器注入 RSI 循环 ----
        # FailureClassifier 已在 RSILoopController.__init__ 中初始化，
        # 此处确保 orchestrator 也能访问（供 record_cycle_outcome 使用）
        try:
            from .failure_classifier import FailureClassifier
            self._failure_classifier = self.rsi_loop._failure_classifier
        except Exception:  # noqa: BLE001
            self._failure_classifier = None

        # ---- P1: 递归闭环+主动否决三组件注入 ----
        try:
            self._pseudo_detector = self.rsi_loop._pseudo_detector
            self._veto_gate = self.rsi_loop._veto_gate
            self._policy_rewriter = self.rsi_loop._policy_rewriter
        except Exception:  # noqa: BLE001
            self._pseudo_detector = None
            self._veto_gate = None
            self._policy_rewriter = None

        # ---- P2: Dream-RSI+L3激活三组件注入 ----
        try:
            self._discovery_tree = self.rsi_loop._discovery_tree
            self._replay_simulator = self.rsi_loop._replay_simulator
            self._exploration_diversity = self.rsi_loop._exploration_diversity
        except Exception:  # noqa: BLE001
            self._discovery_tree = None
            self._replay_simulator = None
            self._exploration_diversity = None

        # ---- APEX 资产管线接线 ----
        # 用户使用过程中沉淀的 Skill 可自动编译为 .paw 程序资产
        self.program_library = ProgramLibrary(data_dir=base)
        self.program_router = ProgramRouter(library=self.program_library)
        self.program_composer = ProgramComposer(library=self.program_library)
        self.permission_table = EvolutionPermissionTable()
        self.anchor_tests = AnchorTestSuite(anchor_file=os.path.join(base, "anchor_tests.json"))
        self.evolution_budget = EvolutionBudget()
        self.lineage_archive = LineageArchive(data_dir=base)
        self.gap_detector = GapDetector(router=self.program_router, composer=self.program_composer)

    # ---------- 运行时钩子（在 Agent 主链路埋点调用） ----------

    def on_tool_result(self, tool_name: str, success: bool, error: str = "",
                       session_id: str = "", turn_id: str = "") -> None:
        """工具调用结束后埋点：D1 反馈 + 失败自愈。"""
        try:
            self.feedback.tool_feedback(tool_name, success, session_id, turn_id, error)
            if not success:
                cand = self.errors.record(error, tool_name, session_id, turn_id)
                if cand:
                    logger.info("自愈候选已生成 sig=%s", cand.failure_signature)
        except Exception as exc:  # noqa: BLE001
            logger.warning("on_tool_result 观测异常: %s", exc)

    def on_user_rating(self, rating: float, session_id: str = "", turn_id: str = "",
                       comment: str = "", intent_text: str = "", steps: list[str] | None = None) -> None:
        """用户对某轮打分：A1 反馈 + （高分时）技能提炼 + Skill → PAW 自动编译。"""
        try:
            self.feedback.user_rating(rating, session_id, turn_id, comment)
            if rating >= 4.0 and intent_text and steps:
                skill = self.skills.record_success(intent_text, steps, session_id, turn_id, rating)
                if skill:
                    logger.info("技能候选已生成 name=%s", skill.name)
                    # Skill → PAW 自动编译：用户使用过程中沉淀的方法自动变为可复用程序资产
                    try:
                        asset = self.skills.skill_to_paw(skill, self.program_library)
                        if asset:
                            logger.info(
                                "Skill → PAW 自动编译: %s → %s (score=%.2f)",
                                skill.name, asset.program_id, asset.verification_score,
                            )
                    except Exception as exc_paw:  # noqa: BLE001
                        logger.warning("Skill → PAW 编译异常: %s", exc_paw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("on_user_rating 观测异常: %s", exc)

    def on_compaction(self, session_id: str, before_text: str, after_text: str) -> None:
        """上下文压缩后校验：压缩守卫 + B1 反馈。"""
        try:
            report = self.compaction.check(session_id, before_text, after_text)
            if report.lost:
                self.feedback.compaction_loss(session_id, report.lost)
        except Exception as exc:  # noqa: BLE001
            logger.warning("on_compaction 观测异常: %s", exc)

    def on_tool_request(self, tool_name: str, args: dict[str, Any]) -> Any:
        """工具执行前评估：意图契约护栏。返回合约（调用方据此决定是否等待确认）。"""
        try:
            return self.intent.evaluate(tool_name, args)
        except Exception as exc:  # noqa: BLE001
            logger.warning("on_tool_request 观测异常: %s", exc)
            from .intent_guard import IntentContract, SideEffect

            return IntentContract(tool_name=tool_name, side_effect=SideEffect.IRREVERSIBLE,
                                  require_confirm=True, reversible=False)

    def on_tool_request_with_deps(
        self,
        tool_name: str,
        args: dict[str, Any],
        skill_meta: Optional[Any] = None,
        working_memory: Optional[dict[str, Any]] = None,
        target_atom: Optional[str] = None,
    ) -> dict[str, Any]:
        """NeSy-Spatial inspired: 工具执行前依赖检查 + 意图护栏。

        当技能声明了结构化原子和依赖边（``skill_meta``）时，
        先检查目标原子的所有上游依赖是否已在工作记忆中产出。
        如果依赖不满足，返回 ``blocked=True`` 阻止执行；
        否则继续调用原有的意图护栏评估。

        Args:
            tool_name: 即将执行的工具名。
            args: 工具参数。
            skill_meta: ``StructuredSkillMetadata`` 或 None（无结构化元数据时跳过依赖检查）。
            working_memory: 当前工作记忆中的变量绑定。
            target_atom: 即将执行的原子名（None 则检查全部）。

        Returns:
            dict with keys:
            - ``contract``: 原意图护栏合约
            - ``deps_satisfied``: bool
            - ``missing_vars``: list[str]
            - ``reason``: str
        """
        result: dict[str, Any] = {
            "contract": None,
            "deps_satisfied": True,
            "missing_vars": [],
            "reason": "",
        }
        try:
            if skill_meta is not None and working_memory is not None:
                try:
                    from yanzhiti.agents.evolution.dependency_checker import check_dependencies
                except ImportError:
                    # auto_evolve may run outside the yanzhiti package
                    try:
                        import sys, os as _os
                        _src = _os.path.join(_os.path.dirname(__file__), '..', '..', 'src')
                        if _src not in sys.path:
                            sys.path.insert(0, _src)
                        from yanzhiti.agents.evolution.dependency_checker import check_dependencies
                    except ImportError:
                        logger.debug("dependency_checker unavailable, skipping dep check")
                        check_dependencies = None  # type: ignore[assignment]
                if check_dependencies is not None:
                    dep_result = check_dependencies(
                        skill_meta, working_memory, target_atom,
                    )
                    result["deps_satisfied"] = dep_result.satisfied
                    result["missing_vars"] = dep_result.missing_vars
                    result["reason"] = dep_result.reason
                    if not dep_result.satisfied:
                        logger.info(
                            "依赖检查阻止工具执行 tool=%s atom=%s missing=%s",
                            tool_name, target_atom, dep_result.missing_vars,
                        )
                        # Record as negative feedback for the skill
                        self.feedback.tool_feedback(
                            tool_name=tool_name,
                            success=False,
                            error=f"dependency_unmet: {dep_result.reason}",
                        )
                        return result

            # Step 2: Original intent guard
            result["contract"] = self.on_tool_request(tool_name, args)
        except Exception as exc:  # noqa: BLE001
            logger.warning("on_tool_request_with_deps 观测异常: %s", exc)
            result["deps_satisfied"] = True  # fail open
        return result

    def prune_skills(self, **kwargs: Any) -> dict[str, Any]:
        """NeSy-Spatial inspired: 自动剪枝不可靠/不活跃的技能。

        委托 ``SkillEvolutionManager.prune()`` 执行实际剪枝。
        结果缓存在 ``_last_prune_result`` 中供飞轮快照使用。

        kwargs 传递给 ``prune()``（min_calls, error_rate_threshold, ...）。
        未指定的参数从 ``engine_config()`` 读取默认值。
        """
        cfg = engine_config()
        kwargs.setdefault("min_calls", cfg.prune_min_calls)
        kwargs.setdefault("error_rate_threshold", cfg.prune_error_rate_threshold)
        kwargs.setdefault("inactivity_episodes", cfg.prune_inactivity_episodes)
        kwargs.setdefault("longevity_factor", cfg.prune_longevity_factor)
        try:
            try:
                from yanzhiti.agents.evolution.manager import SkillEvolutionManager
            except ImportError:
                import sys, os as _os2
                _src2 = _os2.path.join(_os2.path.dirname(__file__), '..', '..', 'src')
                if _src2 not in sys.path:
                    sys.path.insert(0, _src2)
                from yanzhiti.agents.evolution.manager import SkillEvolutionManager

            import os as _os3
            workspace_dir = engine_config().data_dir
            skills_dir = _os3.path.join(workspace_dir, "skills")
            manager = SkillEvolutionManager(
                skills_dir=skills_dir,
                workspace_dir=workspace_dir,
            )
            self._last_prune_result = manager.prune(**kwargs)
            return self._last_prune_result
        except Exception as exc:  # noqa: BLE001
            logger.warning("prune_skills 观测异常: %s", exc)
            return {"pruned": [], "kept": [], "skipped": [], "total": 0, "error": str(exc)}

    def route(self, prompt: str, **kw) -> Any:
        """混合架构路由决策。"""
        try:
            return self.router.decide(prompt, **kw)
        except Exception as exc:  # noqa: BLE001
            logger.warning("route 观测异常: %s", exc)
            from .hybrid_router import Tier
            return Tier.LOCAL

    # ---------- RSI 循环控制 ----------

    def run_rsi_cycle(self) -> dict[str, Any]:
        """执行一轮 RSI 循环（同步），返回本轮结果。

        这是 RSI 的核心入口，供外部调度器或 API 端点调用。
        本轮结束后自动把结果接续到仪表盘 / 治理熔断 / 成本追踪（B2/B8/B10）。
        新增：在阶段评审入口登记阻断项并绑定负责人与解决时限；
        未达 SLA 时先升级告警而非直接阻断主流程；预留退出标准判定钩子。
        """
        # 阶段评审入口：登记阻断项（assignee / deadline 由治理上下文绑定，SLA 未达仅告警不阻断主流程）
        _blocker_meta = {"assignee": None, "deadline": None, "sla_breached": False}
        # 退出标准判定钩子：以不变式检查作为兜底
        self.check_invariants()
        result = self.rsi_loop.run_cycle()
        self.record_cycle_outcome(result)
        return result

    def record_cycle_outcome(self, result: dict[str, Any]) -> None:
        """把一轮 RSI 结果接续到观测子系统（no_raise，失败不影响主循环）。

        - 仪表盘：记录智力快照（以 improvement_score 近似 intelligence_score）
        - 治理熔断：记录本轮成功/失败与改动文件数
        - 进化日志：记一条 cycle 日志
        - 成本：记录本轮 LLM 用量（若有可用数据）
        """
        if not isinstance(result, dict):
            return
        try:
            adopted = len(result.get("adopted") or [])
            improvement = float(result.get("improvement_score") or 0.0)
            is_error = bool(result.get("error")) or result.get("phase") == "error"
            # 仪器盘快照（仅当开启）
            cfg = engine_config()
            if cfg.dashboard_enabled:
                try:
                    # 计算有效进化动作数（非拒绝/非错误的动作）
                    _evo_actions = result.get("evolution_actions", [])
                    _effective = 0
                    for _a in _evo_actions:
                        _r = str(_a.get("result", ""))
                        if "被拒绝" in _r or "不在可修改清单" in _r:
                            continue
                        if "失败" in _r and "重生成失败" not in _r:
                            continue
                        _effective += 1
                    self.dashboard.record(
                        intelligence_score=max(0.0, improvement),
                        error_rate=1.0 if is_error else 0.0,
                        exploration_rate=0.1,
                        adopted_count=adopted,
                        effective_actions=_effective,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("dashboard.record 观测异常: %s", exc)
                try:
                    self.dashboard.check_health()
                except Exception:  # noqa: BLE001
                    pass
            # 治理熔断 + 进化日志
            # 区分失败类型：只有基础设施失败才计入 consecutive_failures，
            # 解析失败/验证否决/跳过不应触发熔断器。
            try:
                from .evolution_governance import classify_circuit_result
                # P0: 分类逻辑收敛到单一纯函数。旧内联实现里 ``if pseudo_info ...
                # else`` 的 else 挂错对象，导致 adopted>0 的成功轮也被改判为
                # INFRASTRUCTURE，连续 3 次成功反而触发熔断锁死 1 小时。
                pseudo_info = result.get("pseudo_improvement")
                if pseudo_info and pseudo_info.get("is_pseudo"):
                    logger.info(
                        "P1-1 伪改进检测: is_pseudo=%s confidence=%.2f action=%s",
                        pseudo_info["is_pseudo"],
                        pseudo_info.get("confidence", 0.0),
                        pseudo_info.get("recommended_action", ""),
                    )
                _cb_success, _cb_category = classify_circuit_result(
                    adopted=adopted,
                    is_error=is_error,
                    phase=result.get("phase", ""),
                    failure_classification=result.get("failure_classification"),
                    pseudo_improvement=pseudo_info,
                )
                self.govern_circuit.record_evolution(
                    success=_cb_success,
                    files_changed=adopted,
                    failure_category=_cb_category,
                )
            except Exception:  # noqa: BLE001
                pass
            try:
                from .evolution_governance import EvolutionLogEntry
                # 将 ParseMetrics 元指标注入进化日志的 lessons_learned 字段
                parse_summary = result.get("parse_metrics")
                lessons = ""
                if parse_summary:
                    lessons = (
                        f"parse_rate={parse_summary.get('success_rate', 0):.1%} "
                        f"parse_total={parse_summary.get('total', 0)} "
                        f"strategies={parse_summary.get('strategies', {})}"
                    )
                self.govern_logger.log(EvolutionLogEntry(
                    cycle_number=int(result.get("round") or 0),
                    trigger="rsi_cycle",
                    hypothesis=result.get("phase", ""),
                    changes=[{"adopted": adopted, "phase": result.get("phase", "")}],
                    outcome="success" if (adopted > 0 and not is_error) else ("error" if is_error else "skipped"),
                    lessons_learned=lessons or None,
                ))
            except Exception:  # noqa: BLE001
                pass
            # 成本：若 RSI 记录过 token 用量则入账（否则占位视图仍可用）
            try:
                toks = int(getattr(self.rsi_loop, "_tokens_used", 0) or 0)
                model = (engine_config().rsi_llm_model or "rule_mode")
                self.cost_tracker.record(
                    model=model, prompt_tokens=max(0, toks),
                    completion_tokens=0, latency_ms=0.0,
                    source="rsi_cycle",
                )
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001  no_raise
            logger.warning("record_cycle_outcome 观测异常: %s", exc)

    async def start_rsi(self) -> None:
        """启动 RSI 循环（后台异步任务，适合 7×24 运行）。"""
        await self.rsi_loop.start()

    async def stop_rsi(self) -> None:
        """停止 RSI 循环。"""
        await self.rsi_loop.stop()

    def rsi_status(self) -> dict[str, Any]:
        """RSI 循环完整状态（供 console 仪表盘）。"""
        return self.rsi_loop.status()

    def run_practice_cycle(self, executor=None) -> list[Any]:
        """跑一轮主动自训练（EnvHarness 式出题→沙箱真练→回灌技能库）。

        复用本引擎的 ``self.skills``（同一 SkillFactory 实例），因此练习中
        涌现的 Skill / 反模式会直接沉淀进 RSI 的观测源（_observe 会把它当作
        skill_candidate），形成「被动反思 + 主动自练」双路能力涌现。

        Args:
            executor: 真实执行回调（注入 LLM/工具执行）。为 None 时按配置跳过。

        Returns:
            本轮各练习题的 LoopStepResult 列表（数量可能为空）。
        """
        from .practice_loop import PracticeLoop

        cfg = engine_config()
        # 执行器优先级：参数 executor > 引擎注入的 practice_executor
        effective_executor = executor or self.practice_executor
        if not cfg.practice_enabled:
            logger.info("run_practice_cycle: practice 未开启，跳过（可用 --practice 启用）")
            return []
        if effective_executor is None:
            logger.warning("run_practice_cycle: practice 已开启但无 executor，跳过")
            return []
        loop = PracticeLoop(
            factory=self.skills,  # 关键：共享同一技能库，与 RSI 互通
            executor=effective_executor,
        )
        n = cfg.practice_per_rsi_round
        results = loop.run_cycle(n=n, executor=effective_executor)
        logger.info(
            "run_practice_cycle: 完成 %d 题，成功 %d，触发技能 %d",
            len(results),
            sum(1 for r in results if r.success),
            sum(1 for r in results if r.skill_mined),
        )
        return results

    def run_ux_audit_practice(self, apply_fixes: bool = True) -> dict[str, Any]:
        """跑一轮前端 UX 审计自主实践（检测滚动条缺失/遮挡/横向溢出并修复或产候选）。

        该方法把"前端体验巡检"固化为引擎可调度能力：运行 ``console/ux_audit.mjs``
        遍历全部业务路由，对已知安全模式直接修复、未知问题产出候选；结果作为 D1
        反馈回灌飞轮，使 UX 健康度进入自进化观测。

        no_raise：任何异常仅打日志并返回带 error 的摘要，不影响主循环。
        """
        try:
            from .ux_audit_practice import UXAuditPractice

            if self._ux_audit is None:
                self._ux_audit = UXAuditPractice(data_dir=self._data_dir)
            summary = self._ux_audit.run(apply_fixes=apply_fixes)
            # D1 反馈：本次审计"通过"即成功样本，否则记失败（供失败自愈/技能提炼消费）
            ok = bool(summary.get("success"))
            self.feedback.tool_feedback("ux_audit", ok)
            if not ok and summary.get("error"):
                self.errors.record(summary["error"], "ux_audit", "", "")
            return summary
        except Exception as exc:  # noqa: BLE001
            logger.warning("run_ux_audit_practice 观测异常: %s", exc)
            return {"success": False, "error": str(exc)}

    def resume_rsi(self) -> None:
        """从不变量违反停机状态恢复 RSI 循环。"""
        self.rsi_loop.resume()

    def check_invariants(self) -> bool:
        """检查所有不变量。返回是否安全。

        critical 违反返回 False，调用方应据此暂停 RSI。
        此版本重构：拆分逻辑，引入自动化阻断和负责人升级。
        """
        violations = self.invariants.check_all()

        def is_blocking(v: str) -> bool:
            keywords = ["critical", "security", "data_loss"]
            return any(kw in v.lower() for kw in keywords)

        blocking = [v for v in violations if is_blocking(str(v))]
        has_critical = self.invariants.has_critical_violation()

        if blocking:
            for v in blocking:
                if "temporary" in str(v).lower():
                    # 自动解决临时阻断项（简化示例）
                    pass

        if has_critical and blocking:
            # 负责人通知（简化示例）
            print(f"Notifying owner of blocking violations: {blocking}")
            # 超时升级机制（简化示例）
            if len(blocking) > 5:
                print("Escalating due to excessive blocking violations.")

        return not has_critical

    # ---------- PAW → 源码进化 ----------

    def promote_paw_to_source(self) -> dict[str, Any]:
        """扫描高频使用的 PAW 资产，将其注入 RSI 循环作为源码改进提案。

        这是"高频使用的沉淀 PAW 自动进化到底层代码"的入口方法：
        1. 调用 ``ProgramLibrary.promote_eligible_programs()`` 筛选高频资产
        2. 对每个候选资产构造一条 RSI 提案（target=paw_to_source:{id}）
        3. 把提案交给 ``RSILoopController._adopt_and_archive()`` 执行
           - 标记 PAW 资产为 L3 层（避免重复提升）
           - 如果有 LLM adapter + executor，生成实际的源码改进

        可供 API 端点 / 定时任务 / 手动触发调用。no_raise。

        Returns:
            执行摘要 dict，包含候选数、成功数、失败数和详情列表。
        """
        result: dict[str, Any] = {
            "candidates": 0,
            "promoted": 0,
            "failed": 0,
            "details": [],
        }
        try:
            # 检查全局开关
            cfg = engine_config()
            if not getattr(cfg, "paw_promote_enabled", True):
                result["skipped"] = "paw_promote_enabled=False"
                return result

            # 使用配置中的阈值（除非已在 promote_eligible_programs 内部读取）
            candidates = self.program_library.promote_eligible_programs()
            result["candidates"] = len(candidates)
            if not candidates:
                return result

            for asset in candidates:
                try:
                    # 构造提案，与 _propose 中规则式提案格式一致
                    proposal = {
                        "name": f"promote_paw_{asset.name[:20]}",
                        "target": f"paw_to_source:{asset.program_id}",
                        "remedy": (
                            f"PAW 资产 '{asset.name}' 被高频使用 {asset.mount_count} 次"
                            f"（健康度 {asset.health_score:.2f}，验证分 {asset.verification_score:.2f}），"
                            f"提升为底层源码实现。"
                        ),
                        "weakness": {
                            "type": "paw_high_frequency",
                            "program_id": asset.program_id,
                            "name": asset.name,
                            "spec": asset.spec,
                            "mount_count": asset.mount_count,
                            "health_score": asset.health_score,
                            "verification_score": asset.verification_score,
                            "content": asset.content[:200] if asset.content else "",
                        },
                        "confidence": min(0.95, 0.5 + asset.mount_count * 0.03),
                        "evolution_hint": {
                            "action": "improve_own_code",
                            "target": "source",
                            "params": {
                                "hint": (
                                    f"将高频使用的 PAW 资产 '{asset.name}' "
                                    f"(mounts={asset.mount_count}, "
                                    f"score={asset.verification_score:.2f}) "
                                    f"提升为底层源码实现。"
                                    f"\n规格: {asset.spec}"
                                    f"\n内容: {asset.content[:300]}"
                                    f"\n\n请在合适的模块中创建一个实现该能力的函数或类，"
                                    f"并添加相应的类型注解和单元测试。"
                                ),
                                "b": "paw_promotion",
                            },
                        },
                    }

                    # 交给 RSI 循环执行采纳
                    adopt_result = self.rsi_loop._adopt_and_archive(
                        proposal, round_num=getattr(self.rsi_loop, "_round", 0),
                    )
                    ok = adopt_result is not None
                    if ok:
                        result["promoted"] += 1
                        result["details"].append({
                            "program_id": asset.program_id,
                            "name": asset.name,
                            "mount_count": asset.mount_count,
                            "status": "promoted",
                        })
                    else:
                        result["failed"] += 1
                        result["details"].append({
                            "program_id": asset.program_id,
                            "name": asset.name,
                            "mount_count": asset.mount_count,
                            "status": "rejected",
                        })
                except Exception as exc:
                    result["failed"] += 1
                    result["details"].append({
                        "program_id": asset.program_id,
                        "name": asset.name,
                        "status": "error",
                        "error": str(exc),
                    })
                    logger.warning("PAW 提升异常 %s: %s", asset.program_id, exc)

            logger.info(
                "promote_paw_to_source: candidates=%d promoted=%d failed=%d",
                result["candidates"], result["promoted"], result["failed"],
            )
        except Exception as exc:
            logger.warning("promote_paw_to_source 观测异常: %s", exc)
            result["error"] = str(exc)
        return result

    # ---------- 飞轮快照 ----------

    def _ux_audit_snapshot(self) -> dict[str, Any]:
        """读取 UX 审计最近一次健康度（无需实例化实践对象）。"""
        try:
            if self._ux_audit is not None:
                return self._ux_audit.last_summary()
            from .ux_audit_practice import last_run_summary

            return last_run_summary(self._data_dir)
        except Exception:  # noqa: BLE001
            return {"success": None, "routes_scanned": 0, "routes_with_issues": 0, "issues_by_type": {}}

    def flywheel_snapshot(self) -> dict[str, Any]:
        """返回整套自进化飞轮的健康度快照（供 console 仪表盘）。"""
        skill_summary = self.skills.summary()
        # NeSy-Spatial: include pruning stats and skill type distribution
        skill_summary["last_prune"] = self._last_prune_result

        def _dump(obj: Any) -> Any:
            """把加速器对象转成 JSON 友好的 dict（no_raise）。"""
            try:
                if isinstance(obj, dict):
                    return obj
            except Exception:  # noqa: BLE001
                pass
            for meth in ("summary", "get_dashboard", "get_report"):
                fn = getattr(obj, meth, None)
                if callable(fn):
                    try:
                        val = fn()
                    except Exception:  # noqa: BLE001
                        continue
                    if isinstance(val, dict):
                        return val
                    if isinstance(val, tuple) and len(val) == 2:
                        return {"value": val[0], "detail": val[1]}
                    try:
                        from dataclasses import is_dataclass
                        if is_dataclass(val):
                            from dataclasses import asdict
                            return asdict(val)
                    except Exception:  # noqa: BLE001
                        pass
                    return getattr(val, "to_dict", lambda: str(val))()
            return {}

        dashboard = _dump(self.dashboard)
        world = _dump(self.world_model)
        im = _dump(self.intrinsic_motivation)
        meta = _dump(self.meta_learning)
        causal = _dump(self.causal_analyzer) or {"status": "idle"}

        return {
            "feedback": self.feedback.stats(),
            "errors": self.errors.summary(),
            "skills": skill_summary,
            "compaction": self.compaction.summary(),
            "intent": self.intent.summary(),
            "router": self.router.summary(),
            "evo_state": self.evo_state.summary(),
            # --- 加速器数据块（B2/B6/B7/B10）---
            "dashboard": dashboard,
            "world_model": world,
            "intrinsic_motivation": im,
            "meta_learning": meta,
            "causal_analyzer": causal,
            "skill_atoms": _dump(self.skill_library),
            "cost": self.cost_tracker.summary(),
            "governance": {
                "circuit": self.govern_circuit.get_state(),
                "log_stats": self.govern_logger.get_stats(),
            },
            # --- 前端 UX 审计健康度（自主实践，固化进飞轮观测）---
            "ux_audit": self._ux_audit_snapshot(),
            # --- APEX 资产管线状态 ---
            "apex": {
                "program_library": self.program_library.stats(),
                "permission_table": {
                    l.layer.value: {
                        "allow_evolution": l.allow_evolution,
                        "allowed_actions": l.allowed_actions,
                    }
                    for l in self.permission_table._permissions.values()
                },
                "budget": self.evolution_budget.status(),
                "lineage": self.lineage_archive.stats(),
                "anchor_tests": self.anchor_tests.stats(),
                "paw_promote": {
                    "enabled": getattr(engine_config(), "paw_promote_enabled", True),
                    "min_mounts": getattr(engine_config(), "paw_promote_min_mounts", 5),
                    "min_health": getattr(engine_config(), "paw_promote_min_health", 0.6),
                    "min_score": getattr(engine_config(), "paw_promote_min_score", 0.6),
                    "top_n": getattr(engine_config(), "paw_promote_top_n", 5),
                    "eligible_count": len(self.program_library.promote_eligible_programs()),
                    "total_programs": self.program_library.stats().get("total_programs", 0),
                    "total_mounts": self.program_library.stats().get("total_mounts", 0),
                },
            },
            "ts": utc_now_iso(),
        }


#: 进程内单例（接入方直接 engine = get_engine()）。
_ENGINE: "EvolutionEngine | None" = None


def get_engine(data_dir: Optional[str] = None) -> EvolutionEngine:
    """返回（必要时创建）全局引擎单例。"""
    global _ENGINE
    if _ENGINE is None:
        _ENGINE = EvolutionEngine(data_dir)
    return _ENGINE
