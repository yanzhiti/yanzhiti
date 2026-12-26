# -*- coding: utf-8 -*-
"""进化程序数据库（Evolution Program Database）。

借鉴 OpenEvolve 的 Program Database 和 Darwin Gödel Machine 的 Agent Archive，
为 YANZHITI 的进化循环提供三大核心能力：

1. **多策略采样**（Multi-Strategy Sampling）：
   - Elite：从最近采纳的高分条目采样（利用已知成功）
   - Diverse：从不同 target/方向类型的采纳条目采样（保持多样性）
   - Exploratory：从低频/未尝试的方向采样（探索新空间）

2. **灵感注入**（Inspiration Injection）：
   将历史成功的进化动作（含具体 diff/参数）作为"灵感种子"注入
   下一代进化提示，使 LLM 变异不是从零开始，而是站在成功肩膀上。
   这是 AlphaEvolve 式 "程序数据库→提示采样器" 机制的核心。

3. **工件反馈侧信道**（Artifact Side-Channel）：
   收集最近 N 轮的失败工件（执行错误、被拒绝的提议及原因），
   直接注入下一代提示，使 LLM 从失败中学习、避免重复犯错。

设计原则：
- 与 EvolutionArchive 互补而非替代：Archive 负责"记录与归档"，
  ProgramDatabase 负责"采样与灵感提取"。
- 轻量持久化：JSON 文件存储，崩溃安全（原子写）。
- 无外部依赖：纯标准库实现。

引用：
- OpenEvolve (github.com/codelion/openevolve): MAP-Elites + LLMs
- Darwin Gödel Machine (arXiv:2505.22954): Agent Archive + open-ended exploration
- AlphaEvolve (Google DeepMind): Program Database + Prompt Sampler
"""
from __future__ import annotations

import json
import logging
import os
import random
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.program_db")

# ── 数据结构 ──────────────────────────────────────────────────


@dataclass
class InspirationSeed:
    """一个可注入进化提示的灵感种子（来自历史成功进化）。"""

    seed_id: str = ""
    target: str = ""           # 进化目标（工具/模块名）
    action: str = ""           # 动作类型（modify_source_diff / improve_own_code 等）
    pattern: str = ""          # 成功模式的一句话描述
    params_snapshot: str = ""  # 成功参数摘要（截断，避免提示过长）
    diff_summary: str = ""     # 成功 diff 摘要（old→new 的关键变更）
    improvement: float = 0.0   # 采纳时的改进分数
    generation: int = 0        # 第几轮采纳
    ts: str = ""               # 时间戳
    # ── MAP-Elites 双选择压力字段（P4 创新引擎）──
    fitness: float = 0.0       # 可量化质量分数（来自 evolution_fitness）
    novelty: float = 0.0       # 语义新颖性分数（来自 evolution_novelty）
    adoption_score: float = 0.0  # 综合采纳分 = fitness×0.6 + novelty×0.4
    niche: str = ""            # MAP-Elites 生态位键 "target:action"


@dataclass
class FailureArtifact:
    """一个失败工件（来自最近执行失败或验证拒绝）。"""

    round_num: int = 0
    target: str = ""
    action: str = ""
    error_message: str = ""    # 执行错误信息（截断）
    reject_reason: str = ""    # 验证拒绝原因
    ts: str = ""


@dataclass
class _DBState:
    """程序数据库的持久化状态。"""

    seeds: list[dict] = field(default_factory=list)        # InspirationSeed dict 列表
    failures: list[dict] = field(default_factory=list)     # FailureArtifact dict 列表
    target_stats: dict = field(default_factory=dict)       # {target: {"success": n, "fail": n}}
    last_sample_strategy: str = ""                         # 上次采样策略（轮换用）
    # ── MAP-Elites 生态位网格（P4 创新引擎）──
    # niche_key = "target:action" → 该生态位中 adoption_score 最高的种子
    niches: dict = field(default_factory=dict)


# ── 程序数据库 ────────────────────────────────────────────────


class ProgramDatabase:
    """进化程序数据库：多策略采样 + 灵感注入 + 工件反馈。

    用法（在 rsi_loop._adopt_and_archive 成功后）::

        pdb = ProgramDatabase(data_dir)
        pdb.record_success(proposal, evolution_actions, improvement, round_num)

    用法（在 rsi_loop._adopt_and_archive 执行失败后）::

        pdb.record_failure(target, action, error_message, round_num)

    用法（在 llm_rsi._build_evolve_prompt 中注入灵感）::

        pdb = ProgramDatabase(data_dir)
        context = pdb.build_inspiration_context(target, max_seeds=3, max_failures=3)
        # context 是拼好的 markdown 文本，直接插入 prompt
    """

    MAX_SEEDS = 200        # 最多保留 200 个灵感种子（FIFO 淘汰）
    MAX_FAILURES = 50      # 最多保留 50 个失败工件
    MAX_TARGET_STATS = 100 # target 统计上限

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._data_dir = data_dir or os.path.join(
            os.path.dirname(__file__), "data"
        )
        self._db_path = os.path.join(self._data_dir, "program_database.json")
        self._state = _DBState()
        self._load()

    # ── 持久化 ──

    def _load(self) -> None:
        """从磁盘加载状态（文件不存在或损坏时初始化为空）。"""
        try:
            if os.path.exists(self._db_path):
                with open(self._db_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                self._state.seeds = raw.get("seeds", [])
                self._state.failures = raw.get("failures", [])
                self._state.target_stats = raw.get("target_stats", {})
                self._state.last_sample_strategy = raw.get("last_sample_strategy", "")
                self._state.niches = raw.get("niches", {})
        except Exception as exc:
            logger.debug("ProgramDatabase load failed (start fresh): %s", exc)
            self._state = _DBState()

    def _save(self) -> None:
        """原子写持久化（先写临时文件再 rename，防半写损坏）。"""
        try:
            os.makedirs(self._data_dir, exist_ok=True)
            tmp = self._db_path + ".tmp"
            payload = {
                "seeds": self._state.seeds,
                "failures": self._state.failures,
                "target_stats": self._state.target_stats,
                "last_sample_strategy": self._state.last_sample_strategy,
                "niches": self._state.niches,
            }
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, self._db_path)
        except Exception as exc:
            logger.warning("ProgramDatabase save failed: %s", exc)

    # ── 记录接口 ──

    def record_success(
        self,
        proposal: dict[str, Any],
        evolution_actions: list[dict[str, Any]],
        improvement: float,
        round_num: int,
        fitness: float = 0.0,
        novelty: float = 0.0,
    ) -> None:
        """采纳成功后记录灵感种子。

        Args:
            proposal: 被采纳的提议（含 target/name/weakness 等）。
            evolution_actions: 实际执行的进化动作列表。
            improvement: 本轮改进分数。
            round_num: 轮次号。
            fitness: 可量化质量分数（来自 evolution_fitness，[0,1]）。
            novelty: 语义新颖性分数（来自 evolution_novelty，[0,1]）。
        """
        target = proposal.get("target", "")
        if not target:
            return
        # 从进化动作中提取最关键的一个作为种子
        best_action = None
        for act in evolution_actions:
            if isinstance(act, dict) and act.get("action"):
                best_action = act
                break
        if best_action is None:
            return

        # MAP-Elites 双选择压力：adoption_score = fitness×0.6 + novelty×0.4
        adoption_score = round(fitness * 0.6 + novelty * 0.4, 4)
        niche_key = f"{target}:{best_action.get('action', '')}"

        seed = InspirationSeed(
            seed_id=f"seed_r{round_num}_{target[:20]}",
            target=target,
            action=best_action.get("action", ""),
            pattern=proposal.get("name", "")[:120],
            params_snapshot=self._summarize_params(best_action.get("params", {})),
            diff_summary=self._summarize_diff(best_action),
            improvement=round(improvement, 4),
            generation=round_num,
            ts=str(int(time.time())),
            fitness=round(fitness, 4),
            novelty=round(novelty, 4),
            adoption_score=adoption_score,
            niche=niche_key,
        )
        self._state.seeds.append(seed.__dict__)
        # FIFO 淘汰
        if len(self._state.seeds) > self.MAX_SEEDS:
            self._state.seeds = self._state.seeds[-self.MAX_SEEDS:]
        # MAP-Elites 生态位更新：同 niche 只保留 adoption_score 最高的
        existing = self._state.niches.get(niche_key)
        if existing is None or adoption_score > existing.get("adoption_score", 0):
            self._state.niches[niche_key] = seed.__dict__
            logger.info(
                "[ProgramDB] MAP-Elites 生态位更新: niche=%s adoption_score=%.4f"
                " (fitness=%.3f novelty=%.3f)",
                niche_key, adoption_score, fitness, novelty,
            )
        # 更新 target 统计
        self._bump_target_stat(target, success=True)
        self._save()
        logger.info(
            "[ProgramDB] 灵感种子已记录: target=%s action=%s improvement=%.4f"
            " fitness=%.3f novelty=%.3f adoption=%.4f",
            target, seed.action, improvement, fitness, novelty, adoption_score,
        )

    def record_failure(
        self,
        target: str,
        action: str,
        error_message: str = "",
        reject_reason: str = "",
        round_num: int = 0,
    ) -> None:
        """执行失败或验证拒绝后记录失败工件。

        Args:
            target: 进化目标。
            action: 动作类型。
            error_message: 执行错误信息（会截断到 300 字符）。
            reject_reason: 验证拒绝原因（会截断到 200 字符）。
            round_num: 轮次号。
        """
        if not target and not action:
            return
        artifact = FailureArtifact(
            round_num=round_num,
            target=target or "",
            action=action or "",
            error_message=(error_message or "")[:300],
            reject_reason=(reject_reason or "")[:200],
            ts=str(int(time.time())),
        )
        self._state.failures.append(artifact.__dict__)
        # FIFO 淘汰
        if len(self._state.failures) > self.MAX_FAILURES:
            self._state.failures = self._state.failures[-self.MAX_FAILURES:]
        # 更新 target 统计
        if target:
            self._bump_target_stat(target, success=False)
        self._save()
        logger.info(
            "[ProgramDB] 失败工件已记录: target=%s action=%s err=%.60s",
            target, action, error_message,
        )

    def _bump_target_stat(self, target: str, success: bool) -> None:
        stats = self._state.target_stats.setdefault(
            target, {"success": 0, "fail": 0}
        )
        stats["success" if success else "fail"] += 1
        # 上限淘汰（保留最近添加的）
        if len(self._state.target_stats) > self.MAX_TARGET_STATS:
            keys = list(self._state.target_stats.keys())
            for k in keys[: len(keys) - self.MAX_TARGET_STATS]:
                del self._state.target_stats[k]

    # ── 采样接口（OpenEvolve 式多策略采样）──

    def sample(
        self,
        strategy: str = "auto",
        target_hint: str = "",
        max_seeds: int = 3,
    ) -> list[InspirationSeed]:
        """多策略采样灵感种子。

        Args:
            strategy: "elite" / "diverse" / "exploratory" / "auto"（轮换）。
            target_hint: 当前进化目标（同 target 的种子优先）。
            max_seeds: 最多返回几个种子。

        Returns:
            灵感种子列表（可能为空）。
        """
        if not self._state.seeds:
            return []
        if strategy == "auto":
            strategy = self._next_strategy()
        self._state.last_sample_strategy = strategy

        if strategy == "elite":
            seeds = self._sample_elite(target_hint, max_seeds)
        elif strategy == "diverse":
            seeds = self._sample_diverse(target_hint, max_seeds)
        elif strategy == "exploratory":
            seeds = self._sample_exploratory(target_hint, max_seeds)
        elif strategy == "map_elites":
            seeds = self._sample_map_elites(target_hint, max_seeds)
        else:
            seeds = self._sample_elite(target_hint, max_seeds)

        return [InspirationSeed(**s) for s in seeds if isinstance(s, dict)]

    def _next_strategy(self) -> str:
        """轮换采样策略：elite → diverse → map_elites → exploratory → elite ..."""
        order = ["elite", "diverse", "map_elites", "exploratory"]
        last = self._state.last_sample_strategy
        if last in order:
            idx = order.index(last)
            return order[(idx + 1) % len(order)]
        return order[0]

    def _sample_elite(self, target_hint: str, max_seeds: int) -> list[dict]:
        """精英采样：取最近采纳的高分种子（同 target 优先）。"""
        candidates = list(self._state.seeds)
        # 同 target 优先
        if target_hint:
            same = [s for s in candidates if s.get("target") == target_hint]
            others = [s for s in candidates if s.get("target") != target_hint]
            candidates = same + others
        # 按 improvement 降序 + generation 降序（同等分数取最近的）
        candidates.sort(
            key=lambda s: (s.get("improvement", 0), s.get("generation", 0)),
            reverse=True,
        )
        return candidates[:max_seeds]

    def _sample_diverse(self, target_hint: str, max_seeds: int) -> list[dict]:
        """多样性采样：取不同 target 的种子（最大化覆盖面）。"""
        by_target: dict[str, list[dict]] = defaultdict(list)
        for s in self._state.seeds:
            by_target[s.get("target", "?")].append(s)
        # 每个 target 取最高分的一个
        top_per_target = []
        for tgt, seeds in by_target.items():
            seeds.sort(key=lambda s: s.get("improvement", 0), reverse=True)
            top_per_target.append(seeds[0])
        # target_hint 优先
        if target_hint:
            top_per_target.sort(
                key=lambda s: (s.get("target") != target_hint, -s.get("improvement", 0))
            )
        else:
            random.shuffle(top_per_target)
        return top_per_target[:max_seeds]

    def _sample_exploratory(self, target_hint: str, max_seeds: int) -> list[dict]:
        """探索性采样：取低成功率 target 的种子（探索新方向）。"""
        # 找成功率低（但至少有过成功）的 target
        low_rate_targets: list[tuple[float, str]] = []
        for tgt, stats in self._state.target_stats.items():
            total = stats.get("success", 0) + stats.get("fail", 0)
            if total < 2:
                continue
            rate = stats.get("success", 0) / total
            if rate < 0.5:
                low_rate_targets.append((rate, tgt))
        low_rate_targets.sort()
        # 从低成功率 target 的种子中采样
        candidates = []
        for _, tgt in low_rate_targets:
            for s in self._state.seeds:
                if s.get("target") == tgt:
                    candidates.append(s)
        if not candidates:
            # 兜底：随机采样
            candidates = list(self._state.seeds)
            random.shuffle(candidates)
        return candidates[:max_seeds]

    def _sample_map_elites(self, target_hint: str, max_seeds: int) -> list[dict]:
        """MAP-Elites 采样：从不同生态位采样各 niche 的冠军（创新名人堂）。

        每个生态位（target:action）只保留 adoption_score 最高的种子。
        采样时从随机非空生态位取冠军，保证行为多样性。
        """
        niches = self._state.niches
        if not niches:
            # 兜底：退化为 diverse 采样
            return self._sample_diverse(target_hint, max_seeds)
        champions = list(niches.values())
        # target_hint 优先
        if target_hint:
            same = [c for c in champions if c.get("target") == target_hint]
            others = [c for c in champions if c.get("target") != target_hint]
            random.shuffle(others)
            champions = same + others
        else:
            random.shuffle(champions)
        # 按 adoption_score 降序，取前 max_seeds
        champions.sort(key=lambda c: c.get("adoption_score", 0), reverse=True)
        return champions[:max_seeds]

    # ── 灵感上下文构建（注入进化提示）──

    def build_inspiration_context(
        self,
        target_hint: str = "",
        max_seeds: int = 3,
        max_failures: int = 3,
        strategy: str = "auto",
        high_cc_funcs: Optional[dict[str, int]] = None,
    ) -> str:
        """构建可直接插入进化提示的灵感上下文（markdown 文本）。

        OpenEvolve PromptSampler 移植——包含六个区块：
        1. 「性能范例」：按 fitness 排序的最优程序（double selection）
        2. 「历史成功灵感」：多策略采样的种子（模式+diff摘要）
        3. 「近期失败教训」：最近失败工件（错误+原因）
        4. 「fitness轨迹指导」：改进分数趋势 → 定向指导
        5. 「前次尝试outcome分类」：all_improved/all_regressed/mixed → 战略建议
        6. 「代码简化指导」：高CC目标函数 → 简化提示

        Args:
            target_hint: 当前进化目标。
            max_seeds: 最多注入几个成功种子。
            max_failures: 最多注入几个失败工件。
            strategy: 采样策略。
            high_cc_funcs: 高圈复杂度函数映射 {函数名: CC}，
                提供时注入代码简化指导区块。

        Returns:
            拼好的 markdown 文本；数据库为空时返回空字符串。
        """
        sections: list[str] = []

        all_seeds = [InspirationSeed(**s) for s in self._state.seeds]

        # 0. 性能范例（OpenEvolve double selection：按 fitness 排序的最优程序）
        perf_seeds = [s for s in all_seeds if s.fitness > 0]
        if perf_seeds:
            perf_seeds.sort(key=lambda s: s.fitness, reverse=True)
            top_perf = perf_seeds[:3]
            lines = []
            for s in top_perf:
                line = f"- **{s.pattern or s.seed_id}** (fitness={s.fitness:.3f}"
                if s.improvement > 0:
                    line += f", improvement={s.improvement:.3f}"
                line += f", target={s.target})"
                if s.diff_summary:
                    line += f"\n  变更摘要: {s.diff_summary}"
                lines.append(line)
            sections.append(
                "## 性能范例（当前最优程序，朝这个方向继续优化）\n"
                "以下按 fitness 排序的历史最优进化。这些是已验证的高质量方案，"
                "新进化应在此基础上做增量改进：\n"
                + "\n".join(lines)
            )

        # 1. 历史成功灵感
        seeds = self.sample(strategy=strategy, target_hint=target_hint, max_seeds=max_seeds)
        if seeds:
            lines = []
            for seed in seeds:
                line = f"- **{seed.pattern or seed.seed_id}** (target={seed.target}, action={seed.action}"
                if seed.improvement > 0:
                    line += f", improvement={seed.improvement:.3f}"
                line += ")"
                if seed.diff_summary:
                    line += f"\n  变更摘要: {seed.diff_summary}"
                if seed.params_snapshot:
                    line += f"\n  参数: {seed.params_snapshot}"
                lines.append(line)
            sections.append(
                "## 历史成功灵感（站在成功肩膀上变异）\n"
                "以下是从程序数据库采样的历史成功进化。请参考它们的模式来生成新的进化动作，"
                "但不要简单复制——要针对当前弱点做适应性变异：\n"
                + "\n".join(lines)
            )

        # 2. 近期失败教训
        recent_failures = self._recent_failures(max_failures, target_hint)
        if recent_failures:
            lines = []
            for f in recent_failures:
                line = f"- target={f.get('target', '?')}, action={f.get('action', '?')}"
                err = f.get("error_message", "")
                reason = f.get("reject_reason", "")
                if err:
                    line += f"\n  执行错误: {err}"
                if reason:
                    line += f"\n  拒绝原因: {reason}"
                lines.append(line)
            sections.append(
                "## 近期失败教训（从失败中学习，避免重复犯错）\n"
                "以下是最近进化尝试的失败记录。生成新动作时务必避开这些已知陷阱：\n"
                + "\n".join(lines)
            )

        # 3. fitness轨迹指导（OpenEvolve _identify_improvement_areas 移植）
        trajectory = self._identify_fitness_trajectory(all_seeds)
        if trajectory:
            sections.append(trajectory)

        # 4. 前次尝试outcome分类（OpenEvolve _format_evolution_history 移植）
        outcome = self._classify_recent_outcome(all_seeds, recent_failures)
        if outcome:
            sections.append(outcome)

        # 5. 代码简化指导
        if high_cc_funcs:
            simplify_lines = []
            for fname, cc in sorted(high_cc_funcs.items(), key=lambda x: x[1], reverse=True):
                simplify_lines.append(f"- `{fname}`: 圈复杂度 {cc}（阈值10）")
            sections.append(
                "## 代码简化指导（降低复杂度债务）\n"
                "以下函数圈复杂度超标，是技术债热点。生成进化动作时优先考虑"
                "简化/拆分这些函数——提取子函数、消除嵌套条件、用查表替代长if链：\n"
                + "\n".join(simplify_lines)
            )

        if not sections:
            return ""
        return "\n\n".join(sections)

    @staticmethod
    def _identify_fitness_trajectory(seeds: list[InspirationSeed]) -> str:
        """OpenEvolve _identify_improvement_areas 移植：分析fitness趋势注入定向指导。

        - 上升（近期improvement > 早期）→ 鼓励继续当前方向
        - 下降（近期improvement < 早期）→ 建议换方向
        - 停滞（波动 < 10%）→ 提示跳出局部最优
        - 种子不足3个 → 无法判断，不注入
        """
        if len(seeds) < 3:
            return ""
        # 按时间排序（seeds列表顺序即插入顺序=时间顺序）
        improvements = [s.improvement for s in seeds]
        n = len(improvements)
        early_avg = sum(improvements[: n // 2]) / max(1, n // 2)
        late_avg = sum(improvements[n // 2:]) / max(1, n - n // 2)
        if late_avg <= 0 and early_avg <= 0:
            return ""
        delta = late_avg - early_avg
        baseline = max(abs(early_avg), abs(late_avg), 1e-9)
        ratio = delta / baseline
        if ratio > 0.1:
            return (
                "## fitness轨迹指导\n"
                f"改进分数呈上升趋势（早期均值{early_avg:.3f} → 近期均值{late_avg:.3f}）。"
                "趋势向好，继续当前方向的优化，可尝试加大变异幅度。"
            )
        if ratio < -0.1:
            return (
                "## fitness轨迹指导\n"
                f"改进分数呈下降趋势（早期均值{early_avg:.3f} → 近期均值{late_avg:.3f}）。"
                "近期改进在退化，建议换一个优化方向或重新审视问题根因。"
            )
        return (
            "## fitness轨迹指导\n"
            f"改进分数停滞（早期均值{early_avg:.3f} ≈ 近期均值{late_avg:.3f}）。"
            "当前策略可能陷入局部最优，尝试跳出：换用截然不同的方法或探索新方向。"
        )

    @staticmethod
    def _classify_recent_outcome(
        seeds: list[InspirationSeed],
        failures: list[dict],
    ) -> str:
        """OpenEvolve _format_evolution_history 移植：分类近期尝试结果注入战略建议。

        - all_improved（有成功无失败）→ 势头良好
        - all_regressed（有失败无成功）→ 需要根本性改变
        - mixed（有成功有失败）→ 分析失败原因避开陷阱
        """
        has_success = len(seeds) > 0
        has_failure = len(failures) > 0
        if has_success and not has_failure:
            return (
                "## 前次尝试outcome分析\n"
                "近期尝试全部成功，势头良好。可以适度提高进化目标的挑战性，"
                "或探索当前成功方案在相邻问题上的适用性。"
            )
        if has_failure and not has_success:
            return (
                "## 前次尝试outcome分析\n"
                "近期尝试全部失败。当前策略可能存在根本性问题，"
                "需要改变策略：重新分析弱点根因，或尝试完全不同的进化动作类型。"
            )
        if has_success and has_failure:
            return (
                "## 前次尝试outcome分析\n"
                "近期尝试有成功有失败（混合结果）。分析失败案例的具体原因，"
                "在成功方向上继续深化，同时避开失败案例中的已知陷阱。"
            )
        return ""

    def _recent_failures(self, max_n: int, target_hint: str = "") -> list[dict]:
        """取最近 N 个失败工件（同 target 优先）。"""
        failures = list(self._state.failures)
        if target_hint:
            same = [f for f in failures if f.get("target") == target_hint]
            others = [f for f in failures if f.get("target") != target_hint]
            failures = same + others
        return failures[-max_n:]

    # ── 统计 ──

    def stats(self) -> dict[str, Any]:
        """数据库统计摘要。"""
        seeds = self._state.seeds
        failures = self._state.failures
        targets = self._state.target_stats
        # 计算各 target 成功率
        rates = {}
        for tgt, s in targets.items():
            total = s.get("success", 0) + s.get("fail", 0)
            if total > 0:
                rates[tgt] = round(s.get("success", 0) / total, 2)
        return {
            "total_seeds": len(seeds),
            "total_failures": len(failures),
            "tracked_targets": len(targets),
            "target_success_rates": rates,
            "last_strategy": self._state.last_sample_strategy,
            # MAP-Elites 统计
            "map_elites_niches": len(self._state.niches),
            "avg_adoption_score": round(
                sum(s.get("adoption_score", 0) for s in seeds) / len(seeds), 4
            ) if seeds else 0.0,
            "avg_fitness": round(
                sum(s.get("fitness", 0) for s in seeds) / len(seeds), 4
            ) if seeds else 0.0,
            "avg_novelty": round(
                sum(s.get("novelty", 0) for s in seeds) / len(seeds), 4
            ) if seeds else 0.0,
        }

    # ── 内部工具 ──

    @staticmethod
    def _summarize_params(params: Any) -> str:
        """将动作参数摘要为短文本（截断到 200 字符）。"""
        try:
            if isinstance(params, dict):
                # 只保留关键键
                keys = ("hint", "file_path", "old_text", "new_text", "name", "key", "value")
                filtered = {k: str(v)[:80] for k, v in params.items() if k in keys}
                return json.dumps(filtered, ensure_ascii=False)[:200]
            return str(params)[:200]
        except Exception:
            return ""

    @staticmethod
    def _summarize_diff(action: dict) -> str:
        """从动作中提取 diff 摘要（old→new 的关键变更）。"""
        try:
            params = action.get("params", {})
            if not isinstance(params, dict):
                return ""
            old = str(params.get("old_text", ""))[:60]
            new = str(params.get("new_text", ""))[:60]
            hint = str(params.get("hint", ""))[:80]
            if old and new:
                return f"`{old}` → `{new}`"
            if hint:
                return hint
            return ""
        except Exception:
            return ""


# ── 模块级单例 ────────────────────────────────────────────────

_DB_INSTANCE: Optional[ProgramDatabase] = None


def get_program_database(data_dir: Optional[str] = None) -> ProgramDatabase:
    """获取模块级 ProgramDatabase 单例。

    Args:
        data_dir: 数据目录（仅首次调用生效）。

    Returns:
        ProgramDatabase 实例。
    """
    global _DB_INSTANCE
    if _DB_INSTANCE is None:
        _DB_INSTANCE = ProgramDatabase(data_dir)
    return _DB_INSTANCE


def reset_program_database() -> None:
    """重置单例（测试用）。"""
    global _DB_INSTANCE
    _DB_INSTANCE = None