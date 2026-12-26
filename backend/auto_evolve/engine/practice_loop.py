# -*- coding: utf-8 -*-
"""PracticeLoop — 端到端自训练编排（串联 TaskGenerator + EnvHarness + SkillFactory）。

把 EnvHarness 框架的完整闭环落地为一个可调度单元：

    出题(TaskGenerator) → 路由(route_action) → 沙箱真练(EnvHarness)
        → 回灌(SkillFactory.record_success / record_failure) → 能力画像更新

设计约定（与本项目一致）：
* 不内置 LLM：真实"执行一步意图"由调用方注入的 ``executor`` 回调完成
  （``executor(intent_text) -> (success: bool, steps: list[str], error: str)``）。
  这样编排层零三方依赖、可独立测试，与现实执行解耦。
* harnss/reality 路由来自 negentropy.dream_arena.route_action：
  危险动作强制 reality（人工），高风险可回滚动作进 harness 沙箱。
* 任何异常统一吞掉并打日志（no_raise），绝不影响主流程。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

try:
    from src.yanzhiti.envs.env_harness import EnvHarness, RollbackMode
except ImportError:
    EnvHarness = None  # type: ignore[assignment,misc]
    RollbackMode = None  # type: ignore[assignment,misc]

from .config import engine_config
from .skill_extract import SkillFactory
from .task_generator import TaskGenerator

logger = logging.getLogger("yzt.engine.practice_loop")

#: 执行器签名：把一道题的自然语言描述，执行成 (是否成功, 步骤序列, 错误文本)。
ExecutorFn = Callable[[str], tuple[bool, list[str], str]]


@dataclass
class LoopStepResult:
    """单步自训练的结果记录。"""

    intent: str
    kind: str
    channel: str           # "harness" / "reality"
    success: bool
    skill_mined: bool = False     # 本次是否触发了技能提炼/反模式回填
    error: str = ""
    steps: list[str] = field(default_factory=list)


class PracticeLoop:
    """自训练闭环编排器。

    Args:
        factory: 技能工厂（默认新建）；同时充当能力画像数据源。
        generator: 出题器（默认基于 factory 新建）。
        harness: 沙箱（默认进程内单例，由调用方注入以复用）。
        executor: 真实执行回调；缺省时用内置"纯计算占位"避免空跑抛错。
        ncfg: NegentropyConfig（提供 dream_risk_* / dream_entropy_* 阈值）。
    """

    def __init__(
        self,
        factory: Optional[SkillFactory] = None,
        generator: Optional[TaskGenerator] = None,
        harness=None,
        executor: Optional[ExecutorFn] = None,
        ncfg=None,
    ) -> None:
        self._factory = factory or SkillFactory()
        self._gen = generator or TaskGenerator(factory=self._factory)
        self._harness = harness
        self._executor = executor
        # 延迟导入 negentropy，避免包初始化期循环依赖。
        self._route = None
        if ncfg is None:
            try:
                from src.yanzhiti.negentropy.config import NegentropyConfig
                from src.yanzhiti.negentropy.dream_arena import route_action
                ncfg = NegentropyConfig()
                self._route = lambda risk, entropy, action: route_action(ncfg, risk, entropy, action)
            except ImportError:
                logger.warning("practice_loop: negentropy 模块不可用，沙箱路由将退化为直接执行")
        else:
            try:
                from src.yanzhiti.negentropy.dream_arena import route_action
                self._route = lambda risk, entropy, action: route_action(ncfg, risk, entropy, action)
            except ImportError:
                logger.warning("practice_loop: negentropy.dream_arena 不可用，沙箱路由将退化为直接执行")

    # ── 通道执行 ────────────────────────────────────────────────────────
    def _exec_in_harness(self, task, executor: ExecutorFn) -> LoopStepResult:
        """在沙箱里真练：用 harness 的临时目录隔离副作用，再回灌结果。"""
        if self._harness is None:
            # 尚未注入沙箱：退化为直接执行（仍回灌，仅无物理隔离）。
            logger.warning("practice_loop: 未注入 EnvHarness，跳过沙箱隔离")
            return self._exec_direct(task, executor)
        # 注册一个一次性练习动作：执行 executor，并把 (success, steps, error)
        # 三元组塞进观测字典，供 EnvHarness 安全捕获后回读。
        action_name = f"_practice_{task.intent}"

        def _practice(params):
            ok, steps, err = executor(params["intent_text"])
            return True, {"success": ok, "steps": steps, "error": err}

        # 通过 register 公开接口注册（已存在则覆盖，便于同意图重复演练）。
        self._harness.register(action_name, _practice)
        # 本意是非危险前缀的低风险意图，用 TEMP_DIR 模式演练后整体丢弃。
        rollback_mode = RollbackMode.TEMP_DIR if RollbackMode is not None else None
        res = self._harness.run(
            action_name,
            {"intent_text": task.intent_text},
            rollback_mode=rollback_mode,
        )
        # EnvHarness 已捕获 executor 异常：从观测还原结构化结果。
        success, steps, error = res.success, [], res.error
        if res.success and res.observations:
            obs = res.observations
            success = bool(obs.get("success", success))
            steps = list(obs.get("steps", []))
            error = str(obs.get("error", ""))
        return self._backfill(task, success, steps, error, channel="harness")

    def _exec_direct(self, task, executor: ExecutorFn) -> LoopStepResult:
        """直接执行（reality 通道，或沙箱缺失时的兜底）。"""
        try:
            success, steps, error = executor(task.intent_text)
        except Exception as exc:  # noqa: BLE001
            logger.warning("practice_loop: executor 抛错: %s", exc)
            success, steps, error = False, [], str(exc)
        return self._backfill(task, success, steps, error, channel="reality")

    def _backfill(self, task, success, steps, error, channel) -> LoopStepResult:
        """把演练结果回灌到 SkillFactory，更新能力画像。"""
        skill_mined = False
        try:
            if success:
                logger.debug("practice_loop: recording success for intent=%s, steps=%s",
                             task.intent_text, steps)
                sk = self._factory.record_success(
                    task.intent_text, steps, rating=5.0
                )
                skill_mined = sk is not None
                if skill_mined:
                    logger.info("practice_loop: skill mined for intent=%s -> %s",
                                task.intent_text, sk.name)
                else:
                    logger.debug("practice_loop: no skill mined for intent=%s (success but not enough support)",
                                 task.intent_text)
            else:
                logger.debug("practice_loop: recording failure for intent=%s, error=%s",
                             task.intent_text, error)
                sk = self._factory.record_failure(
                    task.intent_text, steps, rating=1.0, error=error
                )
                skill_mined = sk is not None
        except Exception as exc:  # noqa: BLE001
            logger.warning("practice_loop: 回灌失败: %s", exc)
        return LoopStepResult(
            intent=task.intent,
            kind=task.kind,
            channel=channel,
            success=success,
            skill_mined=skill_mined,
            error=error,
            steps=steps,
        )

    # ── 单步 / 一轮 ─────────────────────────────────────────────────────
    def run_once(self, task, executor: Optional[ExecutorFn] = None) -> LoopStepResult:
        """执行一道题。

        执行器（executor）是「自包含执行单元」：其实现内部已自行完成沙箱隔离
        （如 llm 模式用 EnvHarness 临时目录执行模型生成的代码）。因此这里统一
        走 ``_exec_direct`` 调用执行器并回灌，不再二次包装 harness。

        ``route_action`` 的通道决策仅用于日志/统计（harness 还是 reality）。
        """
        ex = executor or self._executor
        if ex is None:
            logger.warning("practice_loop: 无 executor，跳过 %s", task.intent)
            return LoopStepResult(intent=task.intent, kind=task.kind, channel="skip")
        # risk/entropy 用题目难度近似（难度越高越接近能力边界、越需沙箱校准）。
        action = {"tool": f"_practice_{task.intent}"}
        channel = self._route(task.difficulty, task.difficulty, action)
        result = self._exec_direct(task, ex)
        result.channel = channel  # 用路由决策标注通道（实际执行由 executor 完成）
        return result

    def run_cycle(
        self, n: Optional[int] = None, executor: Optional[ExecutorFn] = None
    ) -> list[LoopStepResult]:
        """自动出题 n 道并执行一轮，返回各步结果。"""
        n = n or engine_config().task_batch_size
        tasks = self._gen.generate(n=n)
        if not tasks:
            logger.info("practice_loop: 无可用题目，跳过本轮")
            return []
        logger.info("practice_loop: generated %d tasks: %s",
                    len(tasks), [t.intent_text[:40] for t in tasks])
        results = []
        for t in tasks:
            results.append(self.run_once(t, executor=executor))
        success_count = sum(1 for r in results if r.success)
        skill_count = sum(1 for r in results if r.skill_mined)
        logger.info(
            "practice_loop: 本轮 %d 题，成功 %d，触发技能 %d",
            len(results),
            success_count,
            skill_count,
        )
        if skill_count == 0 and success_count > 0:
            logger.warning("practice_loop: %d successes but 0 skills mined — check record_success parsing",
                           success_count)
        return results


#: 便捷构造
def get_practice_loop(
    factory: Optional[SkillFactory] = None,
    harness=None,
    executor: Optional[ExecutorFn] = None,
) -> PracticeLoop:
    """返回 PracticeLoop（默认复用进程内 SkillFactory / EnvHarness 单例）。"""
    if harness is None:
        try:
            from src.yanzhiti.envs.env_harness import get_harness
            harness = get_harness()
        except ImportError:
            logger.warning("get_practice_loop: env_harness 不可用，PracticeLoop 将无沙箱隔离")
            harness = None
    return PracticeLoop(factory=factory, harness=harness, executor=executor)
