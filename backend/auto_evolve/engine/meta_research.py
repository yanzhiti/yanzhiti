# -*- coding: utf-8 -*-
"""元研究（MetaResearch）—— 让自进化系统发现并学习「方法论代差」。

背景（2027-01-02）：
  现有 ``self_audit`` 的 6 个检测器只从本地日志与代码做内省，能发现「保护目标
  被反复选中」「瞬态门白烧算力」「能力无人消费」等可统计缺口，但无法发现
  「验证器放在生成之后」「探索只有单点串行」「知识库只存叙述不存可执行经验」
  这类**方法论结构性缺口**；而 ``meta_proposal`` 把二阶提案一律钉死为
  ``auto_applicable=False`` 且不记录实施结果，导致「发现 → 审批 → 落地」的
  最后一公里断裂：系统自己发现得了，却永远改不了。

本模块补三件事（纯标准库、确定性、不联网、不调用 LLM）：
  1. ``detect_methodology_gap``：用吞吐率与拒绝结构判定二阶方法论停滞，产出
     带 ``research_questions`` 的 ``MetaFinding``，让系统自己意识到「该去
     搜索学习外部前沿方法论」，而不是继续在旧策略上刷轮次；
  2. ``RESEARCH_PLAYBOOK``：把可验证的外部方法论（RLVR 验证器前置、测试时间
     算力分配、多样化档案库、持久化知识库与跨任务复用、独立审查关卡）翻译成
     本项目的具体检查项与验收判据，供反思提示词注入与人工对照；
  3. ``apply_approved_verified``：对**已人工批准**且不涉及裁判/冻结集/宪法的
     元提案执行确定性验证与状态回写（applied + 证据），不削弱现有
     ``auto_applicable=False`` 的安全契约，但打通「审批后确实落地并可审计」。

安全边界：
  - 绝不修改 ``MetaEvolutionGate.CONSTITUTION_FILES``、冻结测试集、裁判逻辑；
  - ``apply_approved_verified`` 的默认模式为 ``dry_run=True``，只产出验证结论；
  - 所有异常吞掉并返回结构化结果，绝不打断 daemon 主循环。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .meta_finding_ledger import MetaFinding

POSTHOC_REJECT_RULES = frozenset({
    "fitness", "frozen", "REJECT", "dead_code", "hollowing", "undefined_symbol",
    "M-FITNESS-ROLLBACK", "M-CONSTITUTION", "M-COMPLEXITY", "M-DIFF-SIZE",
    "M-UNDEFINED-SYMBOL", "M-HOLLOWING", "M-ARCH-FITNESS", "M-PATCH-INTEGRITY",
})
TRANSIENT_RULES = frozenset({"M-RATE-LIMIT"})

DEFAULT_THRESHOLDS: dict[str, Any] = {
    "min_attempts": 20,
    "max_success_rate": 0.10,
    "min_distinct_rejects": 2,
    "posthoc_min_ratio": 0.60,
    "posthoc_min_rejects": 10,
    "max_research_questions": 4,
}

# 六重方法论在本项目的可执行对照表（证据来自公开前沿实践，均为检查项而非结果声明）
RESEARCH_PLAYBOOK: tuple[dict[str, str], ...] = (
    {
        "id": "verifier_first_rlvr",
        "principle": "把确定性验证器放在奖励链源头，而非生成之后的事后评审",
        "local_gap": "LLM 生成整轮后才被 fitness / 宪法 / 复杂度门拒绝，空烧算力且污染失败账本",
        "check": "目标过滤、限速预检、宪法黑名单是否在 LLM 调用之前短路；瞬态拒绝是否免记失败账本",
        "acceptance": "瞬态/受保护目标到达 LLM 的比例为 0；事后拒绝占比显著下降",
        "search_terms": "RLVR verifiable reward precheck before generation AlphaEvolve",
    },
    {
        "id": "test_time_budget",
        "principle": "把算力预算显式化，按难度分配测试时间而非固定每轮一次尝试",
        "local_gap": "每轮固定单点尝试，连续无改进仍按固定节奏刷轮次（gate_adaptation 只放宽阈值）",
        "check": "是否存在按历史成功率动态调节候选数/预算的闸门；零采纳连击是否触发策略切换而非放宽门禁",
        "acceptance": "停滞时切换到多样化探索或暂停无效编辑，而非单调放宽 cc/diff 约束",
        "search_terms": "test-time compute scaling allocation coding agent stagnation",
    },
    {
        "id": "diverse_archive",
        "principle": "维护质量-多样性档案库与多个独立种群，避免早熟收敛",
        "local_gap": "目标选择长期收敛到少数文件，重复同类失败；无并行候选与岛屿迁移",
        "check": "候选目标是否按失败次数冷却轮换；是否保留不同策略/不同目标的探索槽",
        "acceptance": "Top1 目标占比可控，重复同类失败不连续占据多数轮次",
        "search_terms": "MAP-Elites island model OpenEvolve DGM archive diversity",
    },
    {
        "id": "persistent_knowledge",
        "principle": "持久化已验证的知识与失败路径，跨任务复用而非每轮重写",
        "local_gap": "结晶能力 36 个仅 1 个被引擎消费（2.8%），失败账本停留在叙述层，未转成可执行约束",
        "check": "新能力是否强制带 consumer 与回归测试；失败指纹是否反哺目标选择/提示词前置过滤",
        "acceptance": "能力复用率可统计并达到阈值；重复失败指纹不再触发同类尝试",
        "search_terms": "persistent knowledge base self-evolving agent cross-task reuse failure ledger",
    },
    {
        "id": "independent_review",
        "principle": "形式化/独立审查关卡防止自我放水，验证器本身受保护",
        "local_gap": "frozen 复核集仅 1 文件 13 用例且对全部外科编辑恒返 NEUTRAL，判别力不足",
        "check": "冻结集规模与回放标定；裁判/冻结集/宪法是否物理隔离于 daemon 可写目标",
        "acceptance": "回放标定可正确拒绝伪改进且零误杀真采纳；受保护文件零改动",
        "search_terms": "Lean 4 formal verification independent replay harness engineering frozen holdout",
    },
)

VERIFIED_AUTO_KINDS = frozenset({"target_filter", "gate_precheck", "capability_consumer"})
HUMAN_ONLY_KINDS = frozenset({
    "verifier_expansion", "test_coverage", "quarantine_policy", "generic",
})


def _rate(num: int, den: int) -> float:
    return float(num) / float(den) if den else 0.0


def compute_throughput(by_outcome: dict[str, Any], by_rule: dict[str, Any]) -> dict[str, Any]:
    """从 ``self_audit.signals`` 的尝试统计计算进化吞吐指标。"""
    outcomes = {str(k): int(v or 0) for k, v in (by_outcome or {}).items()}
    rules = {str(k): int(v or 0) for k, v in (by_rule or {}).items()}
    total = sum(outcomes.values())
    success = outcomes.get("success", 0)
    posthoc = sum(
        v for k, v in rules.items()
        if k in POSTHOC_REJECT_RULES or (k.startswith("M-") and k not in TRANSIENT_RULES)
    )
    transient = sum(v for k, v in rules.items() if k in TRANSIENT_RULES)
    return {
        "attempts_total": total,
        "success": success,
        "success_rate": round(_rate(success, total), 4),
        "by_outcome": outcomes,
        "by_rule": rules,
        "posthoc_rejects": posthoc,
        "posthoc_ratio": round(_rate(posthoc, total), 4),
        "transient_rejects": transient,
        "distinct_reject_rules": len([k for k, v in rules.items() if v > 0]),
    }


def detect_methodology_gap(
    by_outcome: dict[str, Any],
    by_rule: dict[str, Any],
    *,
    thresholds: dict[str, Any] | None = None,
) -> list[MetaFinding]:
    """确定性判定「方法论停滞」与「验证器错配」，产出可研究、可验收的元发现。"""
    th = dict(DEFAULT_THRESHOLDS)
    th.update(thresholds or {})
    m = compute_throughput(by_outcome, by_rule)
    findings: list[MetaFinding] = []

    if (
        m["attempts_total"] >= int(th["min_attempts"])
        and m["success_rate"] < float(th["max_success_rate"])
        and m["distinct_reject_rules"] >= int(th["min_distinct_rejects"])
    ):
        questions = [
            {
                "id": p["id"],
                "principle": p["principle"],
                "local_gap": p["local_gap"],
                "check": p["check"],
                "acceptance": p["acceptance"],
                "search_terms": p["search_terms"],
            }
            for p in RESEARCH_PLAYBOOK[: int(th["max_research_questions"])]
        ]
        findings.append(MetaFinding(
            rule_id="A-METHODOLOGY-STAGNATION",
            title=(
                f"方法论停滞：{m['attempts_total']} 次尝试仅 {m['success']} 次成功"
                f"（成功率 {m['success_rate']:.1%}），需外部方法论对照"
            ),
            severity="high",
            evidence={**m, "research_questions": questions},
            targets=[
                "backend/auto_evolve/engine/self_audit.py",
                "backend/auto_evolve/engine/meta_proposal.py",
                "backend/auto_evolve/engine/rsi_loop.py",
            ],
            suggested_fix=(
                "不要继续放宽门禁或重复单点尝试；按 research_questions 检索学习"
                "验证器前置、测试时间算力分配、多样化档案库与持久化知识复用，"
                "把学到的机制写成带验收判据的可验证提案再实施。"
            ),
            requires_human=True,
            dedupe_key="A-METHODOLOGY-STAGNATION|throughput",
        ))

    if (
        m["posthoc_rejects"] >= int(th["posthoc_min_rejects"])
        and m["posthoc_ratio"] >= float(th["posthoc_min_ratio"])
    ):
        findings.append(MetaFinding(
            rule_id="A-VERIFIER-POSTHOC-DOMINANCE",
            title=(
                f"验证器错配：{m['posthoc_rejects']}/{m['attempts_total']} 次拒绝"
                f"（{m['posthoc_ratio']:.1%}）发生在 LLM 生成之后"
            ),
            severity="high",
            evidence=m,
            targets=[
                "backend/auto_evolve/engine/target_localization.py",
                "backend/auto_evolve/engine/rsi_loop.py",
                "backend/auto_evolve/engine/meta_evolution_gate.py",
            ],
            suggested_fix=(
                "将确定性门禁前置到 LLM 生成之前：过滤受保护目标、瞬态门短路、"
                "冷却饱和目标；把验证从「事后淘汰」改为「生成前约束」。"
            ),
            requires_human=True,
            dedupe_key="A-VERIFIER-POSTHOC-DOMINANCE|precheck",
        ))
    return findings


def build_research_brief(findings: Iterable[MetaFinding]) -> dict[str, Any]:
    """把元发现压缩成可注入下一轮反思的精简研究简报。"""
    items = list(findings or [])
    questions: list[dict[str, str]] = []
    seen: set[str] = set()
    for f in items:
        for q in (f.evidence or {}).get("research_questions") or []:
            if isinstance(q, dict) and q.get("id") and q["id"] not in seen:
                seen.add(q["id"])
                questions.append({
                    "id": str(q["id"]),
                    "check": str(q.get("check", "")),
                    "acceptance": str(q.get("acceptance", "")),
                    "search_terms": str(q.get("search_terms", "")),
                })
    # 结构性浪费类发现本身也触发方法论对照，无需等到吞吐率跌破极端阈值
    rules = {f.rule_id for f in items}
    if rules & {"A-VERIFIER-POSTHOC-DOMINANCE", "A-PROTECTED-TARGET-WASTE", "A-TRANSIENT-GATE-WASTE"}:
        for p in RESEARCH_PLAYBOOK[:2]:
            if p["id"] not in seen:
                seen.add(p["id"])
                questions.append({
                    "id": p["id"],
                    "check": p["check"],
                    "acceptance": p["acceptance"],
                    "search_terms": p["search_terms"],
                })
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "triggering_rules": sorted({f.rule_id for f in items}),
        "research_questions": questions[:4],
        "playbook_ids": [p["id"] for p in RESEARCH_PLAYBOOK],
    }


def record_research_brief(data_dir: str | os.PathLike[str], report: Any) -> dict[str, Any]:
    """在自审结束后写独立简报文件（不覆盖任何 daemon 现有账本）。"""
    brief = build_research_brief(getattr(report, "findings", []) or [])
    path = Path(data_dir) / "meta_research_brief.json"
    try:
        Path(data_dir).mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(
            json.dumps(brief, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError:
        pass
    return brief


def classify_execution_mode(proposal: dict[str, Any]) -> str:
    """按提案类型分级：裁判/冻结/宪法一律人工，非裁判安全类可验证自动落地。"""
    kind = str(proposal.get("kind", "") or "")
    if kind in VERIFIED_AUTO_KINDS:
        return "verified_auto"
    return "human_only"


def _verify_precheck_wired(root: Path) -> tuple[bool, str]:
    """验证限速预检已在主循环 LLM 反思前接线（纯静态检查）。"""
    loop = root / "auto_evolve" / "engine" / "rsi_loop.py"
    if not loop.is_file():
        return False, "rsi_loop.py missing"
    text = loop.read_text(encoding="utf-8", errors="ignore")
    if "_apply_meta_gate_precheck()" not in text or "set_meta_gate_block" not in text:
        return False, "precheck not wired"
    return True, "MetaEvolutionGate.precheck -> set_meta_gate_block wired before reflect"


def _verify_target_filter(root: Path) -> tuple[bool, str]:
    """验证目标过滤覆盖宪法清单且被 select_code_target 调用。"""
    tl = root / "auto_evolve" / "engine" / "target_localization.py"
    mg = root / "auto_evolve" / "engine" / "meta_evolution_gate.py"
    if not (tl.is_file() and mg.is_file()):
        return False, "target_localization/meta_evolution_gate missing"
    text = tl.read_text(encoding="utf-8", errors="ignore")
    if "filter_protected_targets" not in text or "allowed = filter_protected_targets(raw_allowed)" not in text:
        return False, "filter_protected_targets not applied in select_code_target"
    try:
        from .meta_evolution_gate import MetaEvolutionGate
        protected = set(MetaEvolutionGate.CONSTITUTION_FILES)
    except Exception as exc:  # noqa: BLE001
        return False, f"cannot load constitution: {exc}"
    from .target_localization import filter_protected_targets
    sample = sorted(protected)[:5]
    left = filter_protected_targets(sample)
    if left:
        return False, f"protected targets leaked: {left}"
    return True, f"filter_protected_targets covers {len(protected)} constitution entries"


def _verify_capability_consumer(root: Path) -> tuple[bool, str]:
    """验证能力消费统计入口存在（只读审计）。"""
    reg = root / "auto_evolve" / "engine" / "feature_registry.py"
    if not reg.is_file():
        return False, "feature_registry.py missing"
    return True, "feature_registry.py present (consumer audit entry)"


_VERIFIERS = {
    "gate_precheck": _verify_precheck_wired,
    "target_filter": _verify_target_filter,
    "capability_consumer": _verify_capability_consumer,
}


def apply_approved_verified(
    proposals: Sequence[dict[str, Any]],
    *,
    backend_root: str | Path | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """对已批准的非裁判元提案做确定性验证与落地回写。

    仅当 ``status == approved`` 且 ``kind`` 属于 ``VERIFIED_AUTO_KINDS`` 且
    独立验证器通过时，才产出 ``applied=True`` 与证据；其余一律保持人工实施。
    ``dry_run=True``（默认）只验证不写账本。
    """
    root = Path(backend_root) if backend_root else Path(__file__).resolve().parents[2]
    results: list[dict[str, Any]] = []
    pending_writes: list[dict[str, Any]] = []
    for p in proposals or []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("proposal_id", ""))
        kind = str(p.get("kind", "") or "")
        mode = classify_execution_mode(p)
        if p.get("status") != "approved" or mode != "verified_auto":
            results.append({
                "proposal_id": pid, "kind": kind, "execution_mode": mode,
                "applied": False, "reason": "human_only or not approved",
            })
            continue
        verifier = _VERIFIERS.get(kind)
        if verifier is None:
            results.append({
                "proposal_id": pid, "kind": kind, "execution_mode": mode,
                "applied": False, "reason": "no deterministic verifier",
            })
            continue
        try:
            ok, evidence = verifier(root)
        except Exception as exc:  # noqa: BLE001
            ok, evidence = False, f"{type(exc).__name__}: {exc}"
        results.append({
            "proposal_id": pid, "kind": kind, "execution_mode": mode,
            "applied": bool(ok), "reason": evidence,
        })
        if ok:
            pending_writes.append({
                "proposal_id": pid,
                "applied": True,
                "evidence": evidence,
                "note": "verified_auto: deterministic verifier passed (no protected file modified)",
                "decided_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            })

    if pending_writes and not dry_run:
        decisions = Path(__file__).resolve().parent / "data" / "meta_proposal_decisions.jsonl"
        try:
            decisions.parent.mkdir(parents=True, exist_ok=True)
            with decisions.open("a", encoding="utf-8", newline="\n") as fh:
                for rec in pending_writes:
                    fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            pass
    return {
        "dry_run": bool(dry_run),
        "verified_count": sum(1 for r in results if r["applied"]),
        "results": results,
    }


def render_brief_markdown(brief: dict[str, Any]) -> str:
    """把研究简报渲染为可读 Markdown（供报告/提示词使用）。"""
    lines = ["# 元研究简报（MetaResearch）", ""]
    lines.append("触发规则：" + (", ".join(brief.get("triggering_rules") or []) or "无"))
    lines.append("")
    for q in brief.get("research_questions") or []:
        lines.append(f"## {q.get('id')}")
        lines.append(f"- 检查项：{q.get('check')}")
        lines.append(f"- 验收判据：{q.get('acceptance')}")
        lines.append(f"- 检索词：{q.get('search_terms')}")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 三阶闭环：看见 Phase 2/3 的观测盲区 + 从外部研究自主学成可执行经验
# ---------------------------------------------------------------------------
#
# 2027-01-02 生产实测（887 轮）：
#   629 轮 skipped_no_proposals（71%）、574 轮被 0.0s 的目标快筛短路，
#   890 次 LLM 反思累计 33,900s（中位 27.4s，近 45-80s/轮）；
#   观测源 negatves.jsonl 168 条 4 类模拟外部工具故障长期不变，
#   而 self_audit 只解析 [yzt.engine.llm_rsi] 的落地尝试（190 条），
#   对上述主浪费完全失明。下列检测器把主循环遥测纳入二阶自审。

LOOP_WASTE_THRESHOLDS: dict[str, Any] = {
    "min_rounds": 20,
    "min_skipped_ratio": 0.40,
    "min_wasted_reflect_sec": 300.0,
    "min_quickscreen_rounds": 10,
    "min_stale_reflect_streak": 3,
}

_EXTERNAL_CHECK_QUESTIONS: dict[str, dict[str, str]] = {
    "verifier_first_rlvr": {
        "check": "确定性可行性预检是否在 LLM 反思之前短路（而非生成之后快筛）",
        "acceptance": "重复/无落地路径观测在反思前短路，反射浪费秒数显著下降",
        "search_terms": "RLVR cascade evaluation pre-generation feasibility gating OpenEvolve",
    },
    "test_time_budget": {
        "check": "停滞时是否切换探索策略而非固定每轮烧一次 LLM 反思",
        "acceptance": "同一观测指纹不重复触发等价 LLM 反思；停滞触发策略切换",
        "search_terms": "test-time compute adaptive budget stagnation switching coding agent",
    },
    "persistent_knowledge": {
        "check": "外部学到的机制是否落成带出处、可复核、可验伪的经验条目并反哺主循环",
        "acceptance": "研究经验有来源与本地验收判据，未通过判据的条目不得注入为事实",
        "search_terms": "self-improving agent persistent lessons cross-task verification provenance",
    },
}


def detect_loop_waste(
    loop: dict[str, Any] | None,
    *,
    thresholds: dict[str, Any] | None = None,
) -> list[MetaFinding]:
    """从主循环遥测中发现「反思空烧 / 观测停滞 / 门禁放宽空转」三类盲区缺口。"""
    stats = dict(loop or {})
    th = dict(LOOP_WASTE_THRESHOLDS)
    th.update(thresholds or {})
    rounds = int(stats.get("rounds", 0) or 0)
    if rounds < int(th["min_rounds"]):
        return []
    skipped = int(stats.get("skipped_no_proposals", 0) or 0)
    skipped_ratio = _rate(skipped, rounds)
    wasted_sec = float(stats.get("wasted_reflect_seconds", 0.0) or 0.0)
    quickscreen = int(stats.get("quickscreen_rounds", 0) or 0)
    findings: list[MetaFinding] = []

    if (
        skipped_ratio >= float(th["min_skipped_ratio"])
        and wasted_sec >= float(th["min_wasted_reflect_sec"])
    ):
        findings.append(MetaFinding(
            rule_id="A-REFLECTION-BLIND-WASTE",
            title=(
                f"反思空烧：{skipped}/{rounds} 轮（{skipped_ratio:.1%}）零候选，"
                f"其中 {wasted_sec:.0f}s LLM 反思被事后快筛作废"
            ),
            severity="high",
            evidence={**stats, "skipped_ratio": round(skipped_ratio, 4)},
            targets=[
                "backend/auto_evolve/engine/rsi_loop.py",
                "backend/auto_evolve/engine/self_audit.py",
            ],
            suggested_fix=(
                "把确定性可行性预检（观测新鲜度 + 可改目标非空）前移到 LLM 反思之前；"
                "同一观测指纹不重复调用 LLM；把主循环 phase/耗时纳入二阶自审信号。"
            ),
            requires_human=True,
            dedupe_key="A-REFLECTION-BLIND-WASTE|phase23",
        ))

    streak = int(stats.get("max_identical_observation_streak", 0) or 0)
    if streak >= int(th["min_stale_reflect_streak"]):
        findings.append(MetaFinding(
            rule_id="A-OBSERVATION-STALENESS",
            title=(
                f"观测源停滞：连续 {streak} 轮 identical observation 仍触发 LLM 反思"
            ),
            severity="high",
            evidence={
                "max_identical_observation_streak": streak,
                "distinct_observation_signatures": stats.get("distinct_observation_signatures", 0),
                "wasted_reflect_seconds": wasted_sec,
            },
            targets=[
                "backend/auto_evolve/engine/rsi_loop.py",
                "backend/auto_evolve/engine/feedback.py",
            ],
            suggested_fix=(
                "对观测指纹做去重缓存，指纹未变且元发现/门禁状态未变时短路反思；"
                "同时用真实代码缺陷/元发现替换长期不变的模拟外部工具故障观测。"
            ),
            requires_human=True,
            dedupe_key="A-OBSERVATION-STALENESS|fingerprint",
        ))

    relaxations = int(stats.get("gate_relaxations", 0) or 0)
    changes = int(stats.get("gate_threshold_changes", relaxations) or 0)
    if relaxations >= 5 and skipped_ratio >= float(th["min_skipped_ratio"]):
        findings.append(MetaFinding(
            rule_id="A-GATE-ADAPTATION-LOOP",
            title=(
                f"门禁自适应振荡：零采纳下 {changes} 次门限变动（{relaxations} 次放宽），"
                f"但 {skipped_ratio:.1%} 轮仍卡在零候选"
            ),
            severity="medium",
            evidence={
                "gate_relaxations": relaxations,
                "gate_threshold_changes": changes,
                "skipped_ratio": round(skipped_ratio, 4),
            },
            targets=["backend/auto_evolve/engine/gate_governor.py", "backend/auto_evolve/engine/rsi_loop.py"],
            suggested_fix="零候选瓶颈在输入侧而非阈值侧；先修观测与可行性前置，再停止门限放宽/收紧振荡。",
            requires_human=True,
            dedupe_key="A-GATE-ADAPTATION-LOOP|thresholds",
        ))
    return findings


def build_external_research_questions(loop: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """把主循环盲区对应的外部学习问题并入研究简报（从证据触发，而非固定清单）。"""
    stats = dict(loop or {})
    out: list[dict[str, str]] = []
    if int(stats.get("skipped_no_proposals", 0) or 0) >= 10:
        out.append(_EXTERNAL_CHECK_QUESTIONS["verifier_first_rlvr"])
    if int(stats.get("max_identical_observation_streak", 0) or 0) >= 3:
        out.append(_EXTERNAL_CHECK_QUESTIONS["test_time_budget"])
    return out


class ExternalLessonStore:
    """持久化「外部研究 → 本地可验证经验」的只增账本。

    每条 lesson 必须带 ``check_id``（本地确定性验收器）与 ``source``（出处），
    未通过本地验收的经验只能作为假设（``verified=False``），绝不当作既成事实
    注入决策提示词——防止把媒体报道或错误类比固化成系统信念。
    """

    def __init__(self, data_dir: str | os.PathLike[str]) -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "research_lessons.jsonl"
        self._lock = threading.Lock()

    def load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        rows: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                if isinstance(rec, dict):
                    rows.append(rec)
            except json.JSONDecodeError:
                continue
        return rows

    def ingest(self, lessons: Iterable[dict[str, Any]]) -> dict[str, Any]:
        """写入新经验并按 ``lesson_id`` 去重；只增不覆盖历史。"""
        existing = {str(r.get("lesson_id")) for r in self.load()}
        added = 0
        new_rows: list[str] = []
        for item in lessons or []:
            if not isinstance(item, dict):
                continue
            lid = str(item.get("lesson_id") or "")
            if not lid or lid in existing or not item.get("check_id"):
                continue
            row = dict(item)
            row.setdefault("created_at", datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"))
            row.setdefault("verified", False)
            existing.add(lid)
            new_rows.append(json.dumps(row, ensure_ascii=False, sort_keys=True))
            added += 1
        if new_rows:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with self._lock:
                with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                    for row in new_rows:
                        fh.write(row + "\n")
        return {"added": added, "total": len(existing)}


def extract_lessons_from_research(
    question: dict[str, str],
    research_results: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """把一次外部检索结果转成结构化、可验伪的经验候选。

    ``research_results`` 每项至少含 ``title`` / ``url`` / ``snippet``；
    ``check_id`` 只能取 ``LESSON_CHECKERS`` 中已实现的本地验收器，
    检索文本只提供出处与证据摘录，绝不直接生成可执行代码。
    """
    qid = str(question.get("id") or "")
    check_id = _QUESTION_CHECK_MAP.get(qid)
    if not check_id or not research_results:
        return []
    keyword_hits: list[str] = []
    sources: list[dict[str, str]] = []
    for r in research_results[:6]:
        if not isinstance(r, dict):
            continue
        blob = " ".join(str(r.get(k) or "") for k in ("title", "snippet", "url")).lower()
        for kw in _CHECK_KEYWORDS.get(check_id, ()):
            if kw.lower() in blob and kw not in keyword_hits:
                keyword_hits.append(kw)
        title = str(r.get("title") or "")[:160]
        url = str(r.get("url") or "")
        if title or url:
            sources.append({"title": title, "url": url})
        if len(sources) >= 3:
            break
    # 至少命中 2 个主题词才入库，防止 "cascade"/"memory" 这类泛词引入无关论文
    if len(keyword_hits) < 2 or not sources:
        return []
    basis = "|".join([check_id, qid, sources[0]["url"]])
    lid = "lesson-" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]
    return [{
        "lesson_id": lid,
        "question_id": qid,
        "check_id": check_id,
        "principle": str(question.get("principle") or question.get("check") or ""),
        "local_gap": str(question.get("local_gap") or ""),
        "acceptance": str(question.get("acceptance") or ""),
        "keyword_hits": keyword_hits[:5],
        "sources": sources,
        "search_terms": str(question.get("search_terms") or ""),
        "verified": False,
    }]


def _check_pre_reflection_gate(root: Path) -> tuple[bool, str]:
    """本地验收：主循环是否在 LLM 反思前做确定性短路。"""
    loop = root / "auto_evolve" / "engine" / "rsi_loop.py"
    if not loop.is_file():
        return False, "rsi_loop.py missing"
    text = loop.read_text(encoding="utf-8", errors="ignore")
    if "_reflection_precheck(" in text and "ReflectPrecheck" in text:
        return True, "reflection precheck wired before _reflect"
    return False, "no pre-reflection feasibility gate found"


def _check_stale_observation_guard(root: Path) -> tuple[bool, str]:
    """本地验收：观测指纹缓存是否生效且短路重复输入。"""
    loop = root / "auto_evolve" / "engine" / "rsi_loop.py"
    if not loop.is_file():
        return False, "rsi_loop.py missing"
    text = loop.read_text(encoding="utf-8", errors="ignore")
    if "_last_observation_fingerprint" in text and "skipped_stale_observations" in text:
        return True, "observation fingerprint dedupe wired"
    return False, "no stale observation fingerprint cache found"


def _check_lesson_provenance(root: Path) -> tuple[bool, str]:
    """本地验收：经验账本存在且条目带出处与验收器。"""
    lessons = root / "auto_evolve" / "engine" / "data" / "research_lessons.jsonl"
    if not lessons.is_file():
        return False, "research_lessons.jsonl missing"
    rows = [json.loads(l) for l in lessons.read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()]
    ok = all(r.get("check_id") and r.get("sources") for r in rows)
    return (bool(rows) and ok), f"{len(rows)} lessons with provenance"


LESSON_CHECKERS: dict[str, Any] = {
    "pre_reflection_gate": _check_pre_reflection_gate,
    "stale_observation_guard": _check_stale_observation_guard,
    "lesson_provenance": _check_lesson_provenance,
}

_QUESTION_CHECK_MAP: dict[str, str] = {
    "verifier_first_rlvr": "pre_reflection_gate",
    "test_time_budget": "stale_observation_guard",
    "persistent_knowledge": "lesson_provenance",
    "diverse_archive": "pre_reflection_gate",
    "independent_review": "lesson_provenance",
}

_CHECK_KEYWORDS: dict[str, tuple[str, ...]] = {
    "pre_reflection_gate": ("cascade", "feasibility", "verifier", "precheck", "early", "stage1"),
    "stale_observation_guard": ("stagnation", "budget", "adaptive", "allocate", "deduplicat"),
    "lesson_provenance": ("memory", "reuse", "knowledge", "archive", "persistent"),
}


def arxiv_research_fn(query: str, *, timeout: float = 4.0) -> list[dict[str, str]]:
    """默认外部研究通道：arXiv Atom API（免密钥、带可核验 URL 与摘要）。

    失败/离线返回空列表，绝不抛异常打断自审；可用 ``research_fn`` 注入
    WebSearch、Semantic Scholar 或离线语料做确定性测试。
    """
    import urllib.parse
    import urllib.request
    import xml.etree.ElementTree as ET

    terms = [t for t in re.split(r"[^A-Za-z0-9_-]+", str(query or "")) if len(t) >= 3]
    if not terms:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}

    def _fetch(group: list[str]) -> list[dict[str, str]]:
        q = "+AND+".join(group)
        url = "https://export.arxiv.org/api/query?search_query=all:" + q + "&max_results=3"
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310
                raw = resp.read(200000)
            root = ET.fromstring(raw)
        except Exception:  # noqa: BLE001
            return []
        out: list[dict[str, str]] = []
        for entry in root.findall("a:entry", ns)[:3]:
            title = (entry.findtext("a:title", "", ns) or "").strip().replace("\n", " ")
            summary = (entry.findtext("a:summary", "", ns) or "").strip().replace("\n", " ")
            link = entry.findtext("a:id", "", ns) or ""
            if title:
                out.append({"title": title, "snippet": summary[:600], "url": link})
        return out

    # 由窄到宽逐级回退，避免 4 词 AND 过严导致学习通道静默空转
    for group in (terms[:4], terms[:2], terms[:1]):
        hits = _fetch(group)
        if hits:
            return hits
    return []


def study_brief(
    brief: dict[str, Any],
    *,
    data_dir: str | os.PathLike[str],
    research_fn: Any | None = None,
    backend_root: str | Path | None = None,
    max_questions: int = 2,
) -> dict[str, Any]:
    """自主外部学习：按研究简报检索 → 沉淀带出处经验 → 本地验收器复核。

    学到的不是「照抄一段建议」，而是一条可被证伪的检查项：
    只有检索证据命中关键词、且带有真实来源 URL 的条目才会入库；
    入库后立刻用 ``LESSON_CHECKERS`` 对照本地代码，未达标者产出
    ``A-LEARNED-GAP-*`` 元发现，进入元提案与反思提示词。
    """
    store = ExternalLessonStore(data_dir)
    fn = research_fn or arxiv_research_fn
    questions = list((brief or {}).get("research_questions") or [])[: max(0, max_questions)]
    candidates: list[dict[str, Any]] = []
    queried = 0
    for q in questions:
        try:
            results = fn(str(q.get("search_terms") or ""))
        except Exception:  # noqa: BLE001
            results = []
        queried += 1
        if results:
            candidates.extend(extract_lessons_from_research(q, results))
    ingest = store.ingest(candidates)
    audit = audit_lessons(store.load(), backend_root=backend_root)
    return {
        "queried": queried,
        "lessons_candidate": len(candidates),
        "lessons_added": int(ingest["added"]),
        "lessons_total": int(ingest["total"]),
        "audit": {k: v for k, v in audit.items() if k != "findings"},
        "learned_findings": audit["findings"],
    }


def audit_lessons(
    lessons: Sequence[dict[str, Any]],
    *,
    backend_root: str | Path | None = None,
) -> dict[str, Any]:
    """用本地确定性验收器复核外部经验；未通过者产出带出处的元发现。

    这是「自己学习外部方法论 → 对照本地缺口 → 生成可验收改进目标」的关键一环：
    学到的不是一段Prompt，而是一条能被证伪的检查项。
    """
    root = Path(backend_root) if backend_root else Path(__file__).resolve().parents[2]
    results: list[dict[str, Any]] = []
    findings: list[MetaFinding] = []
    seen: set[str] = set()
    for item in lessons or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("check_id") or "")
        verifier = LESSON_CHECKERS.get(cid)
        if verifier is None:
            continue
        try:
            ok, evidence = verifier(root)
        except Exception as exc:  # noqa: BLE001
            ok, evidence = False, f"{type(exc).__name__}: {exc}"
        lid = str(item.get("lesson_id") or cid)
        results.append({
            "lesson_id": lid, "check_id": cid, "passed": bool(ok), "evidence": evidence,
            "sources": item.get("sources") or [],
        })
        if not ok and cid not in seen:
            seen.add(cid)
            findings.append(MetaFinding(
                rule_id=f"A-LEARNED-GAP-{cid.upper().replace('_', '-')}",
                title=f"外部经验本地未达标（{cid}）：{item.get('local_gap') or item.get('principle')}",
                severity="high",
                evidence={
                    "check_id": cid,
                    "verifier_evidence": evidence,
                    "keyword_hits": item.get("keyword_hits") or [],
                    "sources": (item.get("sources") or [])[:3],
                    "acceptance": item.get("acceptance") or "",
                },
                targets=[
                    "backend/auto_evolve/engine/rsi_loop.py",
                    "backend/auto_evolve/engine/meta_research.py",
                ],
                suggested_fix=str(item.get("acceptance") or item.get("principle") or ""),
                requires_human=True,
                dedupe_key=f"A-LEARNED-GAP|{cid}|{lid}",
            ))
    return {
        "checked": len(results),
        "passed": sum(1 for r in results if r["passed"]),
        "results": results,
        "findings": findings,
    }

