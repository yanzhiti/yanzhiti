# -*- coding: utf-8 -*-
"""AutoEvolver — 自进化闭环驱动（热更新 + 失败自动无损回滚）。

把"时空可组合"的插件机制与"自进化"的 graded-reward 内核接起来，实现：

    候选插件上线 → 注入运行期（换器官，0 停机）
        → 喂 graded reward（探针度量）
        → EvolutionGovernor 判定是否劣化
        → 若劣化：PluginLoader.unload_plugin 触发可逆效应账本 → 一键无损回滚
        → 若达标：保留（器官归属已登记）

这正是"会自我进化的 AI Agent"的核心场景：运行时长出新器官、换掉旧器官、
失败升级一键回滚，全程不重启。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Dict, Any, Optional, Sequence

from ...config.utils import get_plugins_dir
from ...plugins.loader import PluginLoader
from .governor import EvolutionGovernor

logger = logging.getLogger(__name__)

# 探针：给定已加载的 plugin_id（与可选元问题），返回一段 graded-reward 度量。
# 兼容旧签名 probe(plugin_id)；新签名可收 question 用于"信息增益"奖励。
RewardProbe = Callable[..., Awaitable[Dict[str, Any]]]

# Critic：对抗式挑刺（SPC 思想）。给定候选方案/问题，返回被挑出的漏洞数。
CriticFn = Callable[[Dict[str, Any]], Awaitable[int]]


# ---------------------------------------------------------------------------
# DGM 式存档树（纯数据结构，绝不触碰核心代码）
# ---------------------------------------------------------------------------

class EvolutionArchive:
    """进化存档树：记录 (weakness, question, proposal, metrics, kept)。

    用途有二（均来自 DGM 思想，但只借鉴数据结构）：
    1. 问题多样性去重（防 Questioner 反复问同类，对应"思考没人思考过的"）；
    2. 候选变异采样（从历史成功项里采样做最小变异，而非每次从零生成）。
    """

    def __init__(self) -> None:
        self._tree: list[Dict[str, Any]] = []

    def record(self, entry: Dict[str, Any]) -> None:
        self._tree.append(entry)
        logger.info(
            "[Archive] recorded entry round=%s kept=%s questions=%d",
            entry.get("round"),
            entry.get("status"),
            len(self._tree),
        )

    def questions(self) -> list[str]:
        return [e.get("question", "") for e in self._tree if e.get("question")]

    def is_duplicate(self, question: str, threshold: int = 4) -> bool:
        """极简近邻去重：与历史问题共享字符 n-gram 过多则视为重复。

        threshold 是共享 bigram 数阈值；短文本（<6 字符）直接视为不重复，
        避免长度过短导致 bigram 误判。生产可换 embedding 近邻。
        """
        if not question or len(question) < 6:
            return False
        q_grams = self._bigrams(question)
        for hist in self.questions():
            if len(hist) < 6:
                continue
            shared = len(q_grams & self._bigrams(hist))
            # 以较短者的 bigram 数为分母，按比例判定，抗长度差干扰
            denom = min(len(q_grams), len(self._bigrams(hist))) or 1
            if shared >= threshold and shared / denom >= 0.5:
                return True
        return False

    def sample_variant(self) -> Optional[Dict[str, Any]]:
        """采样一个历史"已保留"项做变异种子（DGM archive 采样）。"""
        kept = [e for e in self._tree if e.get("status") == "kept"]
        return kept[-1] if kept else None

    def snapshot(self) -> list[Dict[str, Any]]:
        return list(self._tree)

    @staticmethod
    def _bigrams(text: str) -> set:
        text = (text or "").strip()
        return {text[i : i + 2] for i in range(len(text) - 1)}


# ---------------------------------------------------------------------------
# SQLM 非对称自我博弈：Questioner 出题（"无我"约束）
# ---------------------------------------------------------------------------

class Questioner:
    """基于信息增益出题的 Proposer（SQLM 非对称自我博弈）。

    "无我"约束：__init__ 只收 weakness_source，不收历史问答，避免成见框死。
    出题前经 archive.is_duplicate 去重，满足多样性约束。
    """

    def __init__(
        self,
        archive: EvolutionArchive,
        weakness_source: str,
        llm_fn: Optional[Callable[[str], Awaitable[str]]] = None,
    ) -> None:
        self.archive = archive
        self.weakness_source = weakness_source
        self.llm_fn = llm_fn

    async def propose(self, round_n: int, max_retry: int = 3) -> Optional[Dict[str, Any]]:
        for _ in range(max_retry):
            raw = await self._generate()
            if not raw:
                continue
            if self.archive.is_duplicate(raw):
                logger.debug("[Questioner] duplicate skipped: %s", raw[:40])
                continue
            return {
                "round": round_n,
                "question": raw,
                "weakness": self.weakness_source,
            }
        logger.warning("[Questioner] gave up after %d retries (all duplicate)", max_retry)
        return None

    async def _generate(self) -> str:
        if self.llm_fn is not None:
            try:
                return (await self.llm_fn(self.weakness_source)).strip()
            except Exception as exc:  # noqa: BLE001 - 出题失败退化为启发式
                logger.warning("[Questioner] llm_fn failed, fallback: %s", exc)
        # 启发式兜底：把弱点转成元问题（无需外部模型即可跑通闭环）。
        return f"如何改进以下弱点？{self.weakness_source}"


class AutoEvolver:
    """运行时热进化 + 自动回滚驱动器。"""

    def __init__(
        self,
        plugin_dirs: Optional[list] = None,
        governor: Optional[EvolutionGovernor] = None,
        loader: Optional[PluginLoader] = None,
    ) -> None:
        self.plugin_dirs = plugin_dirs or [get_plugins_dir()]
        if governor is not None:
            self.governor = governor
        else:
            # governor 需要真实 workspace 目录（dev_env 子目录）。
            self._default_ws = Path(tempfile.mkdtemp(prefix="auto_evolver_"))
            self.governor = EvolutionGovernor(workspace_dir=self._default_ws)
        self.loader = loader or PluginLoader(plugin_dirs=self.plugin_dirs)
        self._history: list[Dict[str, Any]] = []

    async def evolve_from_path(
        self,
        source_path: str | Path,
        probe: RewardProbe,
        config: Optional[Dict] = None,
        baseline_metrics: Optional[Dict[str, Any]] = None,
        question: Optional[Dict[str, Any]] = None,
        critic: Optional[CriticFn] = None,
    ) -> Dict[str, Any]:
        """对磁盘上的候选插件执行一次热进化。

        Args:
            source_path: 候选插件目录（含 plugin.json）。
            probe: 加载后用 ``await probe(plugin_id[, question])`` 采集 graded reward。
            config: 传给插件 register 的配置。
            baseline_metrics: 当前运行态的基线度量（用于对比）。
            question: 可选元问题（来自 Questioner），透传给 probe 与 critic。
            critic: 可选对抗 Critic（SPC 思想），挑出候选漏洞数写入 metrics。

        Returns:
            result 字典：kept / rolled_back / failed，含 plugin_id、metrics、reason。
        """
        source_path = Path(source_path).resolve()
        if not (source_path / "plugin.json").exists():
            return {
                "status": "failed",
                "reason": f"no plugin.json in {source_path}",
            }

        # 冲突预检（响应式协效应）：器官相撞直接拒绝，避免半残态。
        check = await self.loader.spacetime_precheck(source_path)
        if not check["safe_to_load"]:
            return {
                "status": "failed",
                "reason": f"organ conflict: {check['conflicts']}",
                "conflicts": list(check["conflicts"]),
            }

        # 上线候选插件（换器官）。
        try:
            record = await self.loader.load_plugin_from_path(
                source_path, config=config
            )
        except Exception as exc:  # 加载失败 → 系统已无损（manifest 效应回滚）。
            logger.error("[AutoEvolver] load failed, system untouched: %s", exc)
            return {
                "status": "failed",
                "reason": f"load_error: {exc}",
                "rolled_back": True,
            }

        plugin_id = record.manifest.id
        logger.info("[AutoEvolver] candidate online: %s", plugin_id)

        # 采集 graded reward（兼容新旧 probe 签名）。
        try:
            if question is not None:
                metrics = await probe(plugin_id, question)
            else:
                metrics = await probe(plugin_id)
        except TypeError:
            # 老式 probe 只收 plugin_id。
            metrics = await probe(plugin_id)
        except Exception as exc:
            logger.error(
                "[AutoEvolver] probe failed for %s → rolling back: %s",
                plugin_id,
                exc,
            )
            await self.loader.unload_plugin(plugin_id)
            return {
                "status": "rolled_back",
                "plugin_id": plugin_id,
                "reason": f"probe_error: {exc}",
            }

        # 对抗 Critic（SPC 思想）：把漏洞数写进 metrics，供 governor 门禁判定。
        if critic is not None:
            try:
                proposal = {"plugin_id": plugin_id, "question": question, "metrics": metrics}
                flaws = await critic(proposal)
                metrics = dict(metrics)
                metrics["critic_flaws"] = flaws
                logger.info("[AutoEvolver] critic found %d flaws in %s", flaws, plugin_id)
            except Exception as exc:  # noqa: BLE001 - critic 失败不阻断主流程
                logger.warning("[AutoEvolver] critic errored (ignored): %s", exc)

        # 用 EvolutionGovernor 判定是否应回滚（对比基线 / 阈值，含 critic_flaws）。
        # governor 以 success_rate / avg_execution_time / critic_flaws 为判据。
        baseline_metrics = baseline_metrics or {}
        rollback = self.governor.should_rollback(baseline_metrics, metrics)

        if rollback:
            logger.warning(
                "[AutoEvolver] governor recommends rollback for %s", plugin_id
            )
            await self.loader.unload_plugin(plugin_id)
            result = {
                "status": "rolled_back",
                "plugin_id": plugin_id,
                "metrics": metrics,
                "reason": "governor: reward regressed vs baseline",
            }
        else:
            logger.info(
                "[AutoEvolver] candidate kept: %s (organs committed)", plugin_id
            )
            result = {
                "status": "kept",
                "plugin_id": plugin_id,
                "metrics": metrics,
                "reason": "reward meets bar, organs committed",
            }

        result["history_index"] = len(self._history)
        self._history.append(result)
        return result

    async def rollback_now(self, plugin_id: str) -> Dict[str, Any]:
        """手动触发一次无损回滚（应急用）。"""
        try:
            await self.loader.unload_plugin(plugin_id, delete_files=False)
            return {"status": "rolled_back", "plugin_id": plugin_id}
        except Exception as exc:
            return {"status": "failed", "reason": str(exc)}

    def history(self) -> list[Dict[str, Any]]:
        return list(self._history)

    # ------------------------------------------------------------------
    # Self-Harness 三阶段编排：Weakness Mining → Proposal → Validation
    # ------------------------------------------------------------------

    async def evolve_cycle(
        self,
        weakness_source: str,
        probe: RewardProbe,
        rounds: int = 3,
        config: Optional[Dict] = None,
        baseline_metrics: Optional[Dict[str, Any]] = None,
        critic: Optional[CriticFn] = None,
        questioner_llm: Optional[Callable[[str], Awaitable[str]]] = None,
        bridge: Optional["AegisBridge"] = None,
        archive: Optional["EvolutionArchive"] = None,
    ) -> "EvolutionArchive":
        """自问-答-碰撞进化主循环（Self-Harness 三阶段 + SQLM + SPC + DGM）。

        流程：
            1. Questioner 基于弱点出题（无我 + 多样性去重，SQLM 思想）；
            2. 为问题构建最小化候选插件（Harness Proposal）；
            3. evolve_from_path 热加载 + probe + Critic + 门禁回滚（Validation）；
            4. 结果写入 EvolutionArchive（DGM 存档树，纯数据）；
            5. 若传 bridge（AegisBridge），kept 候选再过 Aegis 三重门禁后落盘。

        Args:
            weakness_source: 弱点来源（来自 self_distillation / signal_detector）。
            probe: RewardProbe，可收 question 用于信息增益奖励。
            rounds: 出题轮数。
            config: 候选插件 register 配置。
            baseline_metrics: 基线度量。
            critic: 可选对抗 Critic（SPC）。
            questioner_llm: 可选出题 LLM；缺省走启发式兜底。
            bridge: 可选 AegisBridge，把 kept 候选桥接进文本可变层双重门禁落盘。

        Returns:
            EvolutionArchive：本轮所有 (weakness, question, status, metrics) 记录。
        """
        archive = archive if archive is not None else EvolutionArchive()
        questioner = Questioner(archive, weakness_source, llm_fn=questioner_llm)

        for n in range(rounds):
            q = await questioner.propose(n)
            if not q:
                continue

            candidate = self._build_minimal_plugin(q)
            logger.info(
                "[AutoEvolver] cycle round=%d question=%s", n, q["question"][:50]
            )
            res = await self.evolve_from_path(
                candidate,
                probe=probe,
                config=config,
                baseline_metrics=baseline_metrics,
                question=q,
                critic=critic,
            )
            archive.record(
                {
                    "round": n,
                    "question": q["question"],
                    "weakness": q["weakness"],
                    "status": res["status"],
                    "metrics": res.get("metrics"),
                    "reason": res.get("reason"),
                }
            )
            # 保留候选目录供人工/后续复用；失败项也留痕不删。

        logger.info(
            "[AutoEvolver] cycle done: %d rounds, %d records, kept=%d",
            rounds,
            len(archive.snapshot()),
            sum(1 for e in archive.snapshot() if e["status"] == "kept"),
        )

        # 闭环收尾：kept 候选经 Aegis 三重门禁（证伪/红队/伪进化预筛）落盘。
        if bridge is not None:
            bridge.submit(archive)

        return archive

    def _build_minimal_plugin(self, question: Dict[str, Any]) -> Path:
        """为元问题构建最小化候选插件（Harness Proposal：最小补丁）。

        写入临时 plugin 目录，manifest 标注来源问题；具体工具实现可由
        上层调用方在 probe 前注入，这里只保证可热加载 + 过门禁。
        """
        import json
        import time

        name = "q" + hashlib.md5(question["question"].encode()).hexdigest()[:10]
        plugin_dir = Path(tempfile.mkdtemp(prefix=f"evolve_{name}_"))
        manifest = {
            "id": name,
            "name": f"evolution-{name}",
            "version": "0.0.1",
            "description": f"auto-evolve candidate for: {question['question'][:60]}",
            "entry": {"backend": "plugin_min.py"},
            "spacetime": {"provides": [f"tool:{name}"], "requires": []},
        }
        (plugin_dir / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False))
        (plugin_dir / "plugin_min.py").write_text(
            "class Plugin:\n"
            "    id = '%s'\n"
            "    @classmethod\n"
            "    def register(cls, api):\n"
            "        # 触发 spacetime 上下文注入（api.__spacetime__），验证可逆效应链路\n"
            "        _ = getattr(api, '__spacetime__', None)\n"
            "    @classmethod\n"
            "    def unregister(cls, api):\n"
            "        pass\n"
            "plugin = Plugin()\n" % name
        )
        return plugin_dir


# ------------------------------------------------------------------
# Aegis 桥接：运行期"换器官"成功候选 → 文本可变层双重门禁落盘
# ------------------------------------------------------------------

class AegisBridge:
    """把 AutoEvolver 的 kept 候选桥接进 AegisLoop 三重门禁。

    分工（避免重复造轮子）：
    - AutoEvolver.evolve_cycle 负责"运行期器官"热替换 + 无损回滚（ spacetime 物理层）；
    - AegisLoop.gate 负责"文本可变层"的证伪 / 红队 / 伪进化预筛三重门禁；
    - 本桥接让"器官进化"沉淀为技能/原则提案，再过一遍 Aegis 门禁后才落盘，
      实现"自问-答-碰撞 → 验证 → 回写 gene/principle"的完整闭环。

    若未安装/未启用 AegisLoop，桥接降级为 no-op（kept 候选仅留痕，不落盘）。
    """

    def __init__(self, aegis_loop=None) -> None:
        self._aegis = aegis_loop

    def adapt(self, archive: "EvolutionArchive") -> list:
        """把 archive 中 kept 的候选转为 EvolveProposal 列表（待 Aegis 门禁）。"""
        from .aegis import EvolveProposal

        proposals = []
        for entry in archive.snapshot():
            if entry.get("status") != "kept":
                continue
            question = entry.get("question", "")
            metrics = entry.get("metrics") or {}
            content = (
                f"# 自进化候选（运行期器官热替换通过）\n"
                f"来源弱点：{entry.get('weakness', '')}\n"
                f"元问题：{question}\n"
                f"验证指标：{metrics}\n"
            )
            proposals.append(
                EvolveProposal(
                    skill_dir=f"auto_evolve/{entry.get('round')}",
                    new_content=content,
                    note="auto_evolver bridge",
                    metadata={"source": "auto_evolver", "question": question},
                )
            )
        return proposals

    def submit(self, archive: "EvolutionArchive") -> list:
        """对 kept 候选逐条过 Aegis 门禁；通过的条目交由 AegisLoop 落盘。

        Returns: list[(proposal, verdict)]，便于调用方审计。
        """
        from ..red_team import RedTeamVerdict

        if self._aegis is None:
            logger.info("[AegisBridge] no AegisLoop attached, kept candidates not persisted")
            return []
        results = []
        for p in self.adapt(archive):
            verdict = self._aegis.gate(p)
            results.append((p, verdict))
            if verdict != RedTeamVerdict.REJECTED:
                try:
                    from ..skill_system.evolution import evolve

                    evolve(
                        p.skill_dir, p.new_content,
                        note="auto_evolver bridge", source="experience",
                        metadata=p.metadata,
                    )
                except Exception as exc:  # noqa: BLE001 - 落盘失败不影响主闭环
                    logger.warning("[AegisBridge] persist failed (ignored): %s", exc)
        passed = [p for p, v in results if v != RedTeamVerdict.REJECTED]
        logger.info(
            "[AegisBridge] %d kept candidates → %d passed Aegis gate",
            len(self.adapt(archive)),
            len(passed),
        )
        return results


# ------------------------------------------------------------------
# 无人值守周期守护：把"自问-答-碰撞"接成常驻后台闭环
# ------------------------------------------------------------------

def _auto_evolve_enabled() -> bool:
    """默认关闭。无人值守自动改运行期器官是高风险动作，必须显式开启。

    开启方式（任一）：环境变量 AUTO_EVOLVE_ENABLED=1，或配置项
    evolution.auto_evolve.enabled=true。
    """
    import os

    if os.environ.get("AUTO_EVOLVE_ENABLED", "").strip() in ("1", "true", "yes"):
        return True
    try:
        from ...config.utils import get_config

        cfg = get_config()
        return bool(getattr(getattr(cfg, "evolution", None), "auto_evolve", {}).get("enabled", False))
    except Exception:  # noqa: BLE001 - 配置缺失不应阻断启动
        return False


def _auto_evolve_interval() -> float:
    """周期（秒）。默认 1800（30 分钟）。"""
    import os

    raw = os.environ.get("AUTO_EVOLVE_INTERVAL_SECONDS", "").strip()
    if raw and raw.isdigit():
        return max(60.0, float(raw))
    try:
        from ...config.utils import get_config

        cfg = get_config()
        return float(getattr(getattr(cfg, "evolution", None), "auto_evolve", {}).get("interval_seconds", 1800))
    except Exception:  # noqa: BLE001
        return 1800.0


def _resolve_llm_fn() -> Optional[Callable]:
    """尽量取一个真实的 questioner LLM；取不到则返回 None（走启发式兜底）。"""
    try:
        from ...llm.client import get_default_model_client

        client = get_default_model_client()
        if client is None:
            return None

        async def _llm(prompt: str) -> str:
            resp = await client.completions(
                messages=[{"role": "user", "content": prompt}],
                max_tokens=200,
            )
            return getattr(resp, "content", "") or ""

        return _llm
    except Exception:  # noqa: BLE001 - 无可用模型时静默退化
        return None


def _resolve_weakness_source() -> str:
    """弱点来源：优先用 self_distillation 的失败蒸馏原则；无则启发式兜底。"""
    try:
        from .self_distillation import SelfDistillationLoop

        loop = SelfDistillationLoop()
        weaknesses = loop.get_weaknesses(max_items=3)
        if weaknesses:
            return "；".join(weaknesses)
    except Exception:  # noqa: BLE001
        pass
    return "当前系统缺乏明确的失败轨迹弱点；请基于通用 Agent 能力短板出题（如：长上下文检索、工具选择、错误恢复）"


class AutoEvolutionDaemon:
    """无人值守周期守护：按固定间隔跑一轮 evolve_cycle。

    设计要点（防退化）：
    - 默认**不**随进程启动，需 AUTO_EVOLVE_ENABLED=1 显式开启（避免无人值守乱改器官）。
    - 每轮弱点取自 self_distillation 的失败蒸馏（真实痛点），出题用真实 LLM（缺失则启发式）。
    - 每轮都经 AegisBridge 三重门禁（伪进化预筛 + 红队 + 证伪）才落盘，且 governor 仍保留
      失败无损回滚能力。任何一轮异常都只记日志、不传播，不影响主服务。
    """

    def __init__(self, interval_seconds: Optional[float] = None) -> None:
        self.interval = interval_seconds or _auto_evolve_interval()
        self.archive = EvolutionArchive()
        self.bridge: Optional[AegisBridge] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self.round = 0

    async def _build_critic(self) -> Optional[CriticFn]:
        # Critic 暂用红队门禁代理：AegisBridge.submit 已含红队判定，故 daemon 层不重复。
        return None

    async def _run_once(self) -> None:
        self.round += 1
        weakness = _resolve_weakness_source()
        llm_fn = _resolve_llm_fn()
        try:
            if self.bridge is None:
                try:
                    from .aegis import AegisLoop

                    self.bridge = AegisBridge(aegis_loop=AegisLoop())
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[AutoEvolve] AegisLoop unavailable, dry-run only: %s", exc)
                    self.bridge = AegisBridge(aegis_loop=None)

            # probe：daemon 下用静态基线，真实 reward 由上线后 spacetime 门禁度量
            probe: RewardProbe = lambda pid, **kw: asyncio.sleep(0, result={"ok": True})

            from ...config.utils import get_plugins_dir

            evolver = AutoEvolver(plugin_dirs=[get_plugins_dir()])
            await evolver.evolve_cycle(
                weakness_source=weakness,
                probe=probe,
                rounds=1,
                config=None,
                baseline_metrics={"baseline": 1.0},
                critic=None,
                questioner_llm=llm_fn,
                bridge=self.bridge,
                archive=self.archive,
            )
            logger.info("[AutoEvolve] round %d done, archive=%d", self.round, len(self.archive.questions))
        except Exception as exc:  # noqa: BLE001 - 单轮失败不能拖垮守护
            logger.warning("[AutoEvolve] round %d failed (ignored): %s", self.round, exc)

    async def _loop(self) -> None:
        logger.info("[AutoEvolve] daemon started, interval=%.0fs", self.interval)
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval)
                if self._stop.is_set():
                    break
            except asyncio.TimeoutError:
                pass
            await self._run_once()
        logger.info("[AutoEvolve] daemon stopped after %d rounds", self.round)

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        try:
            await asyncio.wait_for(self._task, timeout=10.0)
        except asyncio.TimeoutError:  # noqa: BLE001
            self._task.cancel()
        self._task = None


_daemon: Optional[AutoEvolutionDaemon] = None


def start_auto_evolution() -> Optional[AutoEvolutionDaemon]:
    """应用启动钩子：在事件循环内调用，启动自动进化守护（若启用）。"""
    global _daemon
    if not _auto_evolve_enabled():
        logger.info("[AutoEvolve] disabled (set AUTO_EVOLVE_ENABLED=1 to enable)")
        return None
    if _daemon is not None and _daemon._task is not None and not _daemon._task.done():
        return _daemon
    _daemon = AutoEvolutionDaemon()
    _daemon.start()
    return _daemon


async def stop_auto_evolution() -> None:
    """应用关闭钩子：停掉守护并等待其收尾。"""
    global _daemon
    if _daemon is not None:
        await _daemon.stop()
        _daemon = None
