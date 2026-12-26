# -*- coding: utf-8 -*-
"""PracticeLoop — 失败触发的主动练习闭环（差距① / 「演进力」闭环）。

**战略归属**：本模块就是「演进力（Evolution Power）」的本义——智能体在失败时不只是
回避，而是**主动围绕失败点产生修正候选、独立验证、版本化快照**，使下一轮真实运行成为
一次「练习」并由 record_use 状态机验收。这正是华为《智能世界2035》命题6中作为指数的
「演进力」，也是命题8「智能驾驶自我学习」在经验层的对应物。

对照：
- AIRSIAgent 的 Curriculum Agent ``REVISE`` 阶段（失败 → 出题重练 → 蒸馏新经验）；
- Reflexion 的 trial-and-error（失败后生成反思，下一轮套用修正）。
- 当前 YANZHITI 在失败时**只记录并回避**（门控拦成功路径、保留失败教训），
  不会**主动围绕失败点产生修正候选并校验**。本模块补上这一环。

**借鉴① 多采样相对比较（best-of-N）**（对齐 Agent Lightning 的 GRPO ``rollout.n`` 组内
相对优势）：失败后不再只生成**一个**确定性修订，而是**采样 N 个候选**（不同修复策略），
用同一套确定性 verifier 打分，做**组内相对选优**——优先通过硬校验、其次保留能力最多者。

设计取舍（关键）：不派生第二个完整 Agent（会拖垮首字延迟、且引入重型多智能体
开销）。而是**在经验层做确定性的「反思→(多候选)→独立验证→相对选优→版本化快照」**。
候选策略（确定、可复现）：
  1. ``substitute``：失败工具换成能力等价替补；无替补则**丢弃该步**（保留能力优先）
  2. ``drop``      ：直接丢弃失败步（最小程序）
  3. ``guard_only``：保留原步，仅追加「先核对再行动」护栏（会被 verifier 判自相矛盾而否掉，
                     作为"对照组"防止"暴力删步就能过闸"的假优）
随后用 verifier.py 做**独立轻量验证**，选中最优候选落盘为 ``probation``（下一轮真实运行
即「练习」，由 record_use 的 probation 升级/回退状态机验收）；若**全部**候选不通过则
**回退**到上一个好版本（versioning.py）。整条链路是确定性的、可回滚的、零 LLM 调用。

这才是真正的闭环，而不是「把失败记下来但愿下次别再犯」。
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass, field
from typing import Optional

from .pseudo_program import (
    REASON_ONLY_TOOL,
    ProgramInstruction,
    PseudoProgram,
    _REGISTERED_BUILTIN_TOOLS,
    _TOOL_CAPABILITIES,
    _CAPABILITY_PREFERENCE,
    canonical_tool_name,
)
from .verifier import ProgramVerifier

# 候选修复策略（有序；best-of-N 按此顺序取前 N 个，保证确定性）
_CANDIDATE_STRATEGIES: tuple[str, ...] = ("substitute", "drop", "guard_only")

# 护栏步（practice 注入的"先核对再行动"纯推理步）的识别标记。
# 用于**折叠**重复护栏：否则每次失败修订都追加一条，程序会退化成一串空推理步。
_GUARD_MARK = "先核对前置条件与工具可用性再行动"


def _exec_steps(program) -> int:
    """可执行步（非纯推理步）的数量 —— 能力下限判据的度量口径。"""
    return sum(
        1
        for i in (getattr(program, "instructions", None) or [])
        if (getattr(i, "tool", "") or "") != REASON_ONLY_TOOL
    )


def _max_candidates() -> int:
    """best-of-N 的 N（默认 3，可用 ``YANZHITI_PRACTICE_BEST_OF_N`` 覆盖）。"""
    try:
        return max(1, int(os.environ.get("YANZHITI_PRACTICE_BEST_OF_N", "3")))
    except Exception:
        return 3


@dataclass
class PracticeResult:
    """Outcome of a single practice attempt for a failed run."""

    action: str = ""  # "revised" | "rolled_back" | "skipped"
    reason: str = ""
    revision: Optional[PseudoProgram] = None
    issues: list = field(default_factory=list)
    relearned_tool: str = ""  # Gap① relearn: 被重新加回的工具名（供健康探针 mark_reactivated）
    # 借鉴① best-of-N 可观测性
    strategy: str = ""        # 被选中的候选策略（或 "relearn"）
    n_candidates: int = 0     # 本轮采样的候选数
    candidate_scores: list = field(default_factory=list)  # [{strategy, ok, score, rel, steps}]

    @property
    def changed(self) -> bool:
        return self.action in ("revised", "rolled_back")


def _find_substitute(
    failed_tool: str, avoid: set, candidates: Optional[set] = None
) -> str:
    """Return a registered tool that can stand in for ``failed_tool``.

    两级匹配（第二级是 2026-09-16 压力 soak 的产物——见下方「为什么要部分重叠」）：

    1. **能力覆盖**（原逻辑）：失败工具的能力集必须是候选能力集的**子集**。
    2. **部分重叠**：覆盖不成立时，退到「与失败工具共享能力最多」的候选。

    为什么要第 2 级：1000 轮压力 soak 暴露了「**能力单向流失**」——旧工具死了、
    注册表里其实已经存在能力相近的新工具（如 grep_search → glob_search 共享
    fs_read/search），但因为要求**完全覆盖**，``_find_substitute`` 返回空 →
    只能 drop → 程序每坏一个工具就永久少一份能力，最终被掏空。**严格覆盖把
    「找替身」变成了「放弃能力」**，这是演进力的反向漏洞。

    ``candidates`` 允许把**运行时发现**的工具（live_registered_tools / 健康探针
    给出的当前可用集）纳入候选池；与静态注册表取**并集**（只增不减，避免回退）。

    Deterministic: ties are resolved by ``_CAPABILITY_PREFERENCE`` order, then name.
    Returns "" when nothing qualifies.
    """
    # 传入了运行时可用集就**以它为准**（它已经过注册表 + 健康探针双重过滤）；
    # 没传（老调用方）才回退编译期静态表。取并集会把"已被证据判定不可用"的工具
    # 重新放回候选池，正是 1000 轮 soak 里替补反复选错、抖动翻倍的成因。
    pool = set(candidates) if candidates else set(_REGISTERED_BUILTIN_TOOLS)
    cands = sorted(t for t in pool if t not in avoid and t != failed_tool)
    failed_caps = _TOOL_CAPABILITIES.get(failed_tool, set())
    # 级别 1：能力覆盖
    qualified = [
        t
        for t in cands
        if _TOOL_CAPABILITIES.get(t) and failed_caps <= _TOOL_CAPABILITIES[t]
    ]
    if qualified:
        for pref in _CAPABILITY_PREFERENCE:
            if pref in qualified:
                return pref
        return qualified[0]
    # 级别 2：部分重叠（共享能力数最多者优先）
    if not failed_caps:
        return ""

    def _pref_index(t: str) -> int:
        try:
            return _CAPABILITY_PREFERENCE.index(t)
        except ValueError:
            return len(_CAPABILITY_PREFERENCE)

    def _rank(t: str):
        overlap = len(failed_caps & _TOOL_CAPABILITIES.get(t, set()))
        return (-overlap, _pref_index(t), t)

    # 门槛试过"至少覆盖失败工具一半能力"（(n+1)//2）：更严格，但 8 种子 soak 里
    # 反而拖垮停机恢复（2/8 种子恢复失败）——替补太保守就等于不替补。
    # 实测数据选门槛，不靠直觉：保留"共享 ≥1 个能力标签 + 按重叠数排序"。
    overlapped = sorted(
        (t for t in cands if failed_caps & _TOOL_CAPABILITIES.get(t, set())),
        key=_rank,
    )
    return overlapped[0] if overlapped else ""


def _reject_if_no_baseline(store, program, phase: str) -> Optional[PracticeResult]:
    """③ 演进前基线闸门（对齐 auto_evolve git_checkpoint 的「检查点失败则阻止进化」）。

    没有可回滚基线时的演进是**单向的**——修订一旦落盘就退不回去。这里先尝试
    **当场补救**（建一个基线快照），补救失败才真正拒绝。

    - 存储层不支持基线查询（老接口）→ 返回 None，保持旧行为，绝不阻断。
    - 已有基线 → 返回 None。
    - 无基线但补救成功 → 返回 None（顺手修好了不变式）。
    - 无基线且补救失败（磁盘故障等）→ 返回 ``skipped`` 结果，拒绝本次演进。
    """
    has = getattr(store, "has_baseline", None)
    if has is None:
        return None
    pid = getattr(program, "program_id", "") or ""
    try:
        if has(pid):
            return None
    except Exception:
        return None
    # 补救：当场为该程序建一个基线快照
    vs = getattr(store, "_version_store", None)
    ens = getattr(vs, "ensure_baseline", None)
    if ens is not None and program is not None:
        try:
            if ens(program, note=f"pre-{phase}") is not None:
                return None
        except Exception:
            pass
    return PracticeResult(
        action="skipped",
        reason=(
            f"拒绝{phase}：程序 {pid or '<unknown>'} 无可回滚基线且补救失败，"
            "为避免产生不可回退的演进，本次修订不予应用"
        ),
    )


class PracticeLoop:
    """Close the failure loop: reflect → sample N candidates → verify → best-of-N → checkpoint."""

    def maybe_practice(
        self,
        record,
        program_id: str = "",
        store=None,
        verifier: Optional[ProgramVerifier] = None,
        available_tools: Optional[set] = None,
    ) -> PracticeResult:
        """Given a failed ``ExperienceRecord``, attempt a self-repair of its
        candidate pseudo-program.

        ``available_tools`` 是当前运行时可用工具集（健康探针给出）。它不是硬门槛，
        而是**替补候选池的增量来源**：失败工具找替身时，能看见运行时新出现的工具，
        而不只是编译期那张静态能力表（否则"旧工具死了、新工具在场"时只能放弃能力）。

        Returns a ``PracticeResult`` describing what happened. No exceptions
        escape: on any internal failure we report ``skipped`` so the caller's
        task lifecycle is never broken by the practice loop itself.
        """
        try:
            return self._practice(record, program_id, store, verifier, available_tools)
        except Exception as exc:  # pragma: no cover - defensive
            return PracticeResult(
                action="skipped", reason=f"practice loop internal error: {exc}"
            )

    def _practice(
        self, record, program_id, store, verifier, available_tools=None
    ) -> PracticeResult:
        from .pseudo_program import get_pseudo_program_store

        store = store or get_pseudo_program_store()
        verifier = verifier or ProgramVerifier()

        # ── locate the candidate program ──
        program: Optional[PseudoProgram] = None
        pid = (program_id or "").strip()
        if pid:
            for d in store.list_all():
                if d.get("program_id") == pid:
                    program = PseudoProgram.from_dict(d)
                    break
        if program is None:
            # fall back to "best program for this task type"
            program = store.load(
                getattr(record, "task_type", ""),
                getattr(record, "intent_summary", "")
                or getattr(record, "user_query", ""),
            )
            if program is not None:
                pid = program.program_id
        if program is None:
            return PracticeResult(
                action="skipped", reason="no candidate program for this task type"
            )
        if getattr(program, "status", "") == "rolled_back":
            return PracticeResult(
                action="skipped", reason="candidate already rolled_back"
            )

        pid = getattr(program, "program_id", pid)

        # ── 借鉴① best-of-N：采样候选 → 用同一 verifier 打分 → 组内相对选优 ──
        strategies = _CANDIDATE_STRATEGIES[: _max_candidates()]
        ctx_base = {
            "task_type": getattr(record, "task_type", ""),
            "intent": getattr(record, "intent_summary", ""),
        }
        scored: list[dict] = []
        best = None       # (rel_score, order, name, candidate, report)
        best_exec = None  # 同上，但只收录**仍保留可执行步**的候选（能力保底用）
        for order, name in enumerate(strategies):
            cand = self._revise(program, record, name, available_tools)
            report = verifier.verify(
                cand, {**ctx_base, "avoid_tools": set(cand.avoid_tools or [])}
            )
            rel = self._rel_score(report, cand)
            scored.append({
                "strategy": name,
                "ok": bool(report.ok),
                "score": float(report.score),
                "rel": round(rel, 3),
                "steps": len(getattr(cand, "instructions", []) or []),
                "exec_steps": _exec_steps(cand),
            })
            entry = (rel, order, name, cand, report)
            if best is None or rel > best[0]:
                best = entry
            if _exec_steps(cand) > 0 and (best_exec is None or rel > best_exec[0]):
                best_exec = entry

        # 能力保底**救援**：仅当组内相对选优选出了一个"零可执行步"的候选时，
        # 才改选"通过硬校验且仍保留可执行步"的那个。
        # 注意作用域：**不覆盖**相对选优的正常裁决（(best) 已保留能力时不干涉），
        # 否则 ``_rel_score`` 会被架空（单测的变异对照实测会失效）。
        if _exec_steps(best[3]) == 0 and best_exec is not None and best_exec[4].ok:
            best = best_exec

        _, _, best_name, rev, report = best

        if not report.ok:
            # 全部候选都被独立验证否掉 → 回退到上一好版本
            restored = store.rollback_program(pid)
            return PracticeResult(
                action="rolled_back",
                reason="全部修正候选未通过独立验证 → 回退到上一好版本: "
                + "; ".join(report.issues),
                revision=restored,
                issues=report.issues,
                strategy=best_name,
                n_candidates=len(strategies),
                candidate_scores=scored,
            )

        # ── 能力保底闸门（2026-09-16 压力 soak 抓到的最严重缺陷） ──
        # 现象：程序每失败一次，修订就"丢一条工具步 + 加一条纯推理护栏"，
        # 几百轮后 5 个程序**全部**退化成 100% ``__reason__`` 步。那样的程序
        # **永远不会再失败**（没有工具可失败），窗口成功率虚高到 96.2% ——
        # 这是记忆层的 reward hacking：**用放弃能力换指标**。
        # 判据：修订后的可执行步数为 0、而修订前 > 0 → 拒绝应用，保留上一好版本。
        if _exec_steps(program) > 0 and _exec_steps(rev) == 0:
            return PracticeResult(
                action="skipped",
                reason=(
                    f"能力保底：本次修订（best-of-{len(strategies)} → {best_name}）会把程序"
                    "清空为 0 条可执行步。为避免「删光工具以换取不失败」的能力空心化，"
                    "本次修订不予应用，保留上一个仍具能力的版本"
                ),
                strategy=best_name,
                n_candidates=len(strategies),
                candidate_scores=scored,
            )

        # ③ 基线闸门：拿不到可回滚基线就拒绝这次演进（而不是留下不可回退的修订）。
        # 注意传的是**改前的** ``program``：补救出来的基线必须是"上一个好状态"，
        # 若拿修订后的内容当基线，回滚仍然无路可退。
        blocked = _reject_if_no_baseline(store, program, "practice")
        if blocked is not None:
            return blocked

        # passes → persist as a new versioned checkpoint (probation)
        store.save(rev)
        return PracticeResult(
            action="revised",
            reason=(
                f"失败驱动修订（best-of-{len(strategies)} 相对选优 → 策略={best_name}；"
                "probation，待下一轮真实运行验收）"
            ),
            revision=rev,
            issues=report.issues,
            strategy=best_name,
            n_candidates=len(strategies),
            candidate_scores=scored,
        )

    # ── 候选生成（确定性） ────────────────────────────────────────────
    def _revise(
        self,
        program: PseudoProgram,
        record,
        strategy: str,
        available_tools: Optional[set] = None,
    ) -> PseudoProgram:
        """Build ONE candidate revision under a named repair ``strategy``."""
        rev = PseudoProgram.from_dict(copy.deepcopy(program.to_dict()))
        new_avoid = set(rev.avoid_tools or [])
        failed_set = {
            canonical_tool_name(t) or t
            for t in (getattr(record, "failed_tools", []) or [])
        }
        new_avoid |= failed_set
        rev.avoid_tools = sorted(new_avoid)

        kept = []
        for inst in list(rev.instructions or []):
            t = getattr(inst, "tool", "") or ""
            if t == REASON_ONLY_TOOL:
                kept.append(inst)
                continue
            c = canonical_tool_name(t) or t
            if c not in failed_set:
                kept.append(inst)
                continue

            # this step uses a known-failed tool
            if strategy == "guard_only":
                # 故意保留，交给 verifier 判自相矛盾（防"删步就能过"的假优）
                kept.append(inst)
                continue
            if strategy == "substitute":
                sub = _find_substitute(c, new_avoid, available_tools)
                # 替补必须**不已在程序里**：否则换名之后同一工具出现两步
                # （soak 实测：['browser_use','glob_search','grep_search','grep_search']）。
                if sub and sub not in {getattr(k, "tool", "") for k in kept}:
                    try:
                        inst.tool = sub
                    except Exception:
                        pass
                    kept.append(inst)
                    continue
                # 无替补 / 替补重复 → 丢弃（避免重复失败）
                continue
            # strategy == "drop"
            continue

        # 去重：同一工具只保留第一条（换名替补 / 重加都可能制造重复步）
        seen: set = set()
        deduped = []
        for inst in kept:
            t = getattr(inst, "tool", "") or ""
            if t == REASON_ONLY_TOOL:
                deduped.append(inst)
                continue
            if t in seen:
                continue
            seen.add(t)
            deduped.append(inst)
        rev.instructions = deduped

        # append a "verify-then-act" reasoning guard carrying the failure cause.
        # **先折叠旧护栏**：否则每失败一次就多挂一条 __reason__，程序会被自己的
        # 反思日志撑爆（1000 轮 soak 实测：coding 程序 13 步全是 __reason__）。
        rev.instructions = [
            i
            for i in (rev.instructions or [])
            if not (
                (getattr(i, "tool", "") or "") == REASON_ONLY_TOOL
                and _GUARD_MARK in (getattr(i, "rationale", "") or "")
            )
        ]
        reason = getattr(record, "failure_reason", "") or "未知失败"
        guard = ProgramInstruction(
            step=len(rev.instructions or []) + 1,
            tool=REASON_ONLY_TOOL,
            expect="",
            rationale=f"上次失败: {reason[:120]}；先核对前置条件与工具可用性再行动",
        )
        rev.instructions = list(rev.instructions or []) + [guard]
        # renumber so injected program reads 1..N
        for i, inst in enumerate(rev.instructions, 1):
            try:
                inst.step = i
            except Exception:
                pass

        rev.status = "probation"
        rev.priority = min(getattr(rev, "priority", 2.0), 1.2)
        return rev

    @staticmethod
    def _rel_score(report, candidate) -> float:
        """组内相对评分（对齐 GRPO 的组内相对比较思路）。

        主序 = 是否通过硬校验（0/1，量级压倒其余项）；次序 = verifier 置信度；
        末序 = 保留的指令数（**能力保留优先**，避免"暴力删步"被误判为更优）。
        """
        base = 1000.0 if getattr(report, "ok", False) else 0.0
        steps = len(getattr(candidate, "instructions", []) or [])
        return base + float(getattr(report, "score", 0.0)) * 100.0 + float(steps)

    # ── re-learn：环境恢复后重新启用曾被回避的工具（演进力的另一半） ──
    def maybe_relearn(
        self,
        program_id: str = "",
        available_tools: Optional[set] = None,
        store=None,
        verifier: Optional[ProgramVerifier] = None,
    ) -> PracticeResult:
        """环境恢复后，把曾被回避(avoid)的工具重新加回程序。

        是 ``maybe_practice`` 的对称项：practice 在失败时**丢弃**失败工具（硬化），
        relearn 在工具重新可用时**重新启用**它（恢复能力），使智能体不会因一次
        环境故障而永久降级。同样经 ``ProgramVerifier`` 独立守卫——只有重加后的程序
        通过结构/相关/一致校验才落盘为新版本。

        设计取舍：relearn 只在「该工具当前确实可用（``available_tools`` 给出）」时
        才尝试，且仍过验证器，因此不会把已坏工具重新塞回。``available_tools`` 的
        真相由 ``tool_health.ToolHealthTracker``（证据驱动）提供。
        """
        try:
            return self._relearn(program_id, available_tools, store, verifier)
        except Exception as exc:  # pragma: no cover - defensive
            return PracticeResult(
                action="skipped", reason=f"relearn internal error: {exc}"
            )

    def _relearn(self, program_id, available_tools, store, verifier) -> PracticeResult:
        from .pseudo_program import get_pseudo_program_store

        store = store or get_pseudo_program_store()
        verifier = verifier or ProgramVerifier()
        avail = set(available_tools or set())

        program: Optional[PseudoProgram] = None
        pid = (program_id or "").strip()
        if pid:
            for d in store.list_all():
                if d.get("program_id") == pid:
                    program = PseudoProgram.from_dict(d)
                    break
        if program is None:
            return PracticeResult(action="skipped", reason="no program for relearn")
        avoid = list(program.avoid_tools or [])
        if not avoid:
            return PracticeResult(action="skipped", reason="no avoided tools to relearn")

        # 仅考虑"当前确实可用且已注册"的被回避工具
        readdable = [t for t in avoid if t in avail and canonical_tool_name(t)]
        if not readdable:
            return PracticeResult(
                action="skipped", reason="no avoided tool currently available"
            )

        tool = readdable[0]
        rev = PseudoProgram.from_dict(copy.deepcopy(program.to_dict()))
        rev.avoid_tools = [t for t in avoid if t != tool]
        # 已在程序里就**不要再挂一条**：重复步既浪费 token，又会随"失败→重加"循环
        # 把指令数单调堆高（与 _revise 折叠护栏同源的膨胀防线）。
        already = {
            canonical_tool_name(getattr(i, "tool", "") or "")
            or (getattr(i, "tool", "") or "")
            for i in (rev.instructions or [])
        }
        if canonical_tool_name(tool) not in already:
            new_inst = ProgramInstruction(
                step=len(rev.instructions or []) + 1,
                tool=tool,
                expect=f"环境已恢复，重新启用 {tool}",
                rationale=f"自愈：{tool} 当前可用，恢复其能力",
            )
            rev.instructions = list(rev.instructions or []) + [new_inst]
        for i, inst in enumerate(rev.instructions, 1):
            try:
                inst.step = i
            except Exception:
                pass
        rev.status = "active"
        rev.priority = max(getattr(rev, "priority", 1.0), 1.5)

        report = verifier.verify(
            rev,
            {
                "task_type": getattr(program, "task_type", ""),
                "intent": getattr(program, "spec", ""),
                "avoid_tools": set(rev.avoid_tools),
            },
        )
        if not report.ok:
            return PracticeResult(
                action="skipped",
                strategy="relearn",
                reason="relearn 候选未通过独立验证 → 不重加: " + "; ".join(report.issues),
            )
        # ③ 基线闸门（同 maybe_practice）：relearn 也是一种演进，同样要求可回退。
        # 同样传**改前的** ``program`` 作为补救基线的依据。
        blocked = _reject_if_no_baseline(store, program, "relearn")
        if blocked is not None:
            blocked.strategy = "relearn"
            return blocked

        store.save(rev)
        return PracticeResult(
            action="revised",
            strategy="relearn",
            reason=f"环境恢复，重新启用 {tool}（恢复能力）",
            revision=rev,
            issues=report.issues,
            relearned_tool=tool,
        )
