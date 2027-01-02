# -*- coding: utf-8 -*-
"""自审（SelfAudit）—— 让自进化系统自己发现"验证系统自身的缺口"。

背景（2027-01-02）：
  现有自进化的一阶循环只从 ``failure_ledger`` 里选目标，验证器漏检时它看到
  的是"全绿成功"，于是一阶进化在结构上发现不了自己的缺口（例如 frozen 只用
  13 个用例、限速门在 LLM 生成之后才拦截、关键路径无测试覆盖、结晶能力无人
  消费）。这些属于**二阶缺口**，需要对验证器自身做审计才能暴露。

本模块做三件事（第一版，纯只读、确定性、不调用 LLM）：
  1. 解析 daemon 日志里的一阶尝试事件与 frozen 裁决；
  2. 跑 5 个通用检测器，产出 ``MetaFinding``（验证系统缺口）；
  3. 把发现写入 ``MetaFindingLedger`` 并可导出 Markdown / JSON 报告。

检测器（均带阈值、可配置、可单测）：
  - A-FROZEN-UNDERPOWERED      frozen 复核集规模不足 / 裁决无判别力
  - A-TRANSIENT-GATE-WASTE     瞬态门（M-RATE-LIMIT）在 LLM 生成后才拒绝
  - A-PROTECTED-TARGET-WASTE    反复尝试修改宪法保护文件（注定被拒）
  - A-UNTESTED-CRITICAL-PATH   关键验证/裁决模块有函数从未出现在测试中
  - A-UNCONSUMED-CAPABILITIES / A-QUARANTINE-PILEUP
                               结晶能力无人消费 / 隔离区堆积

CLI::
    python -m auto_evolve.engine.self_audit \\
        --backend-root <backend> --log <daemon_stdout.log> \\
        --since 11:22:08 --data-dir D:/tmp/rsi-meta

注意：本模块只读仓库文件，不修改源码、测试或数据；只有 --data-dir 下会写入
元发现账本与快照。所有异常在检测器级别被吞掉并记入 ``signals.detector_errors``。
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .meta_finding_ledger import MetaFinding, MetaFindingLedger

TRANSIENT_RULES = frozenset({"M-RATE-LIMIT"})
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

DEFAULT_CRITICAL_MODULES = (
    "feature_proposal.py",
    "feature_foundry.py",
    "fitness_judge.py",
    "contract_guard.py",
    "feature_registry.py",
    "skill_memory.py",
)

DEFAULT_THRESHOLDS: dict[str, Any] = {
    "frozen_min_files": 5,
    "frozen_min_contracts": 50,
    "transient_min_rejects": 3,
    "transient_min_ratio": 0.05,
    "protected_min_rejects": 3,
    "protected_min_ratio": 0.10,
    "untested_min_symbols": 5,
    "unconsumed_min_features": 10,
    "unconsumed_max_ratio": 0.5,
    "quarantine_min_files": 100,
    "methodology_min_attempts": 20,
    "methodology_max_success_rate": 0.10,
    "methodology_min_distinct_rejects": 2,
    "posthoc_min_rejects": 10,
    "posthoc_min_ratio": 0.60,
}

_ATTEMPT_RE = re.compile(r"落地: (\S+) → (.*)$")
_TS_RE = re.compile(r"^\d{2}:\d{2}:\d{2}")
_FROZEN_RE = re.compile(r"真fitness\[frozen 复核\]:\s*(ACCEPT|NEUTRAL|REJECT)")
_FROZEN_COV_RE = re.compile(r"覆盖的\s*(\d+)\s*个用例")
_META_GATE_RE = re.compile(r"元进化门\[([A-Za-z0-9_-]+)\]")


@dataclass
class AttemptEvent:
    """一条一阶进化尝试的解析结果。"""

    timestamp: str
    target: str
    outcome: str  # success | rollback | failed
    rule: str = ""


@dataclass
class AuditReport:
    """一次自审运行的完整结果（只读，可序列化）。"""

    run_id: str
    generated_at: str
    backend_root: str
    findings: list[MetaFinding] = field(default_factory=list)
    signals: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "generated_at": self.generated_at,
            "backend_root": self.backend_root,
            "findings": [f.to_dict() for f in self.findings],
            "signals": self.signals,
        }


# ---------------------------------------------------------------------------
# 日志解析
# ---------------------------------------------------------------------------


def _classify_gate_reason(msg: str) -> str:
    m = _META_GATE_RE.search(msg)
    if m:
        return m.group(1).upper()
    if "宪法守卫" in msg:
        return "M-CONSTITUTION"
    if "契约漂移" in msg:
        return "M-CONTRACT-DRIFT"
    if "未定义符号" in msg:
        return "M-UNDEFINED-SYMBOL"
    if "架构适应度" in msg:
        return "M-ARCH-FITNESS"
    if "能力空心化" in msg:
        return "M-HOLLOWING"
    if "补丁完整性" in msg:
        return "M-PATCH-INTEGRITY"
    if "真fitness" in msg:
        return "M-FITNESS-ROLLBACK"
    return "OTHER"


def parse_attempt_events(lines: Sequence[str]) -> list[AttemptEvent]:
    """只解析 ``[yzt.engine.llm_rsi]`` 的落地日志，避免与 rsi_loop 重复计数。"""
    events: list[AttemptEvent] = []
    for line in lines:
        if "[yzt.engine.llm_rsi]" not in line:
            continue
        if "自改进" not in line:
            continue
        m = _ATTEMPT_RE.search(line)
        if not m:
            continue
        target, msg = m.group(1), m.group(2)
        ts_m = _TS_RE.match(line)
        ts = ts_m.group(0) if ts_m else ""
        if "源码进化成功" in msg:
            events.append(AttemptEvent(ts, target, "success", ""))
        elif "已回滚" in msg or "真fitness 裁决拒绝" in msg:
            events.append(AttemptEvent(ts, target, "rollback", "M-FITNESS-ROLLBACK"))
        else:
            events.append(AttemptEvent(ts, target, "failed", _classify_gate_reason(msg)))
    return events


def parse_frozen_verdicts(lines: Sequence[str]) -> dict[str, Any]:
    counts = {"ACCEPT": 0, "NEUTRAL": 0, "REJECT": 0}
    coverages: list[int] = []
    for line in lines:
        m = _FROZEN_RE.search(line)
        if not m:
            continue
        counts[m.group(1)] += 1
        c = _FROZEN_COV_RE.search(line)
        if c:
            try:
                coverages.append(int(c.group(1)))
            except ValueError:
                pass
    total = sum(counts.values())
    return {
        "counts": counts,
        "total": total,
        "neutral_ratio": round(counts["NEUTRAL"] / total, 3) if total else None,
        "coverage_min": min(coverages) if coverages else None,
        "coverage_max": max(coverages) if coverages else None,
    }


_LOOP_END_RE = re.compile(
    r"RSI 循环第 (\d+) 轮结束: phase=(\S+) adopted=(\d+) improvement=([0-9.]+)"
)
_REFLECT_DONE_RE = re.compile(r"reflect\[([0-9.]+)s\] LLM反思完成")
_QUICKSCREEN_RE = re.compile(r"\[目标快筛\] round=(\d+) 短路 (\d+) 条")
_GATE_ADAPT_RE = re.compile(r"\[GateGovernor\] 自适应门限:")
_OBS_STEP1_RE = re.compile(r"observe\[[0-9.]+s\] Step1 完成: (\d+) 条观测")
_PRECHECK_SKIP_RE = re.compile(r"\[ReflectPrecheck\].*skipped=1")


def parse_loop_events(lines: Sequence[str]) -> dict[str, Any]:
    """解析主循环 Phase 1-5 遥测，补上 self_audit 对 `skipped_no_proposals` 的盲区。

    旧版 ``parse_attempt_events`` 只解析 ``[yzt.engine.llm_rsi]`` 的落地尝试；
    2027-01-02 生产 887 轮中 629 轮（71%）在 Phase 2/3 被短路、从未产生落地尝试，
    导致二阶自审对最主要的算力浪费完全失明。本函数把 phase 分布、反思耗时、
    快筛短路、观测停滞与门禁放宽全部纳入可审计信号（纯只读、确定性）。
    """
    phases: Counter[str] = Counter()
    round_ends: list[tuple[int, str, int]] = []
    reflect_by_round: dict[int, float] = {}
    quickscreen_rounds = 0
    quickscreen_proposals = 0
    obs_counts: list[int] = []
    gate_relaxations = 0
    gate_threshold_changes = 0
    prev_gate_params: dict[str, float] | None = None
    precheck_skips = 0
    cur_round: int | None = 1

    for line in lines or []:
        m = _LOOP_END_RE.search(line)
        if m:
            rnd, phase, adopted = int(m[1]), str(m[2]), int(m[3])
            phases[phase] += 1
            round_ends.append((rnd, phase, adopted))
            # reflect[...] 日志不带轮号，轮结束后进入的是下一轮
            cur_round = rnd + 1
            continue
        rm = _REFLECT_DONE_RE.search(line)
        if rm:
            try:
                sec = float(rm[1])
            except ValueError:
                sec = 0.0
            if cur_round is None:
                # 反思日志先于轮结束；用最近一个轮次号或行内 round= 推断
                rmd = re.search(r"round=(\d+)", line)
                if rmd:
                    cur_round = int(rmd[1])
            if cur_round is not None:
                reflect_by_round[cur_round] = reflect_by_round.get(cur_round, 0.0) + sec
            continue
        qm = _QUICKSCREEN_RE.search(line)
        if qm:
            quickscreen_rounds += 1
            try:
                quickscreen_proposals += int(qm[2])
            except ValueError:
                pass
            continue
        if "RSI 循环第" in line and "轮" in line:
            rmd = re.search(r"RSI 循环第 (\d+) 轮", line)
            if rmd:
                cur_round = int(rmd[1])
        if _GATE_ADAPT_RE.search(line):
            params_m = re.search(r"\{([^{}]+)\}", line)
            if params_m:
                params: dict[str, float] = {}
                for k, v in re.findall(r"'([a-z_]+)':\s*([0-9.]+)", params_m.group(1)):
                    try:
                        params[k] = float(v)
                    except ValueError:
                        pass
                if params and prev_gate_params is not None and params != prev_gate_params:
                    gate_threshold_changes += 1
                    relaxed = any(
                        params.get(k, prev_gate_params.get(k, 0.0)) > prev_gate_params.get(k, 0.0)
                        for k in ("cc_tolerance", "cc_ratio", "arch_max_cc", "max_diff_lines")
                    ) or any(
                        params.get(k, prev_gate_params.get(k, 0.0)) < prev_gate_params.get(k, 0.0)
                        for k in ("min_interval_sec", "max_per_day")
                    )
                    if relaxed:
                        gate_relaxations += 1
                if params:
                    prev_gate_params = params
        om = _OBS_STEP1_RE.search(line)
        if om:
            try:
                obs_counts.append(int(om[1]))
            except ValueError:
                pass
        if _PRECHECK_SKIP_RE.search(line):
            precheck_skips += 1

    # 统计连续相同的 Step1 观测条数（观测源停滞的代理指纹）
    max_streak = 0
    streak = 1
    for i in range(1, len(obs_counts)):
        if obs_counts[i] == obs_counts[i - 1]:
            streak += 1
        else:
            streak = 1
        if streak > max_streak:
            max_streak = streak
    if obs_counts:
        max_streak = max(max_streak, 1)

    # 日志截断时最后一轮的反思（映射为 last_rnd+1）尚无对应轮结束行，归入最后一轮
    if round_ends and reflect_by_round:
        last_rnd = round_ends[-1][0]
        for key in [k for k in reflect_by_round if k > last_rnd]:
            reflect_by_round[last_rnd] = reflect_by_round.get(last_rnd, 0.0) + reflect_by_round.pop(key)

    # 被事后快筛作废的反思秒数：该轮 had quickscreen 且 phase=skipped_no_proposals
    quickscreen_set = {int(m[1]) for m in _QUICKSCREEN_RE.finditer("\n".join(lines or []))}
    wasted = 0.0
    total_reflect = 0.0
    for rnd, phase, _adopted in round_ends:
        sec = float(reflect_by_round.get(rnd, 0.0))
        total_reflect += sec
        if rnd in quickscreen_set and phase == "skipped_no_proposals":
            wasted += sec

    rounds = len(round_ends)
    return {
        "rounds": rounds,
        "phases": dict(phases),
        "adopted_rounds": sum(1 for _r, _p, a in round_ends if a > 0),
        "skipped_no_proposals": int(phases.get("skipped_no_proposals", 0)),
        "skipped_no_weaknesses": int(phases.get("skipped_no_weaknesses", 0)),
        "reflect_seconds_total": round(total_reflect, 1),
        "wasted_reflect_seconds": round(wasted, 1),
        "quickscreen_rounds": quickscreen_rounds,
        "quickscreen_proposals": quickscreen_proposals,
        "gate_relaxations": gate_relaxations,
        "gate_threshold_changes": gate_threshold_changes,
        "precheck_skips": precheck_skips,
        "max_identical_observation_streak": max_streak,
        "distinct_observation_signatures": len(set(obs_counts)),
    }


def _counter_to_dict(counter: Counter[str]) -> dict[str, int]:
    return {str(k): int(v) for k, v in sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0])))}


# ---------------------------------------------------------------------------
# 仓库只读扫描辅助
# ---------------------------------------------------------------------------


def _count_test_functions(path: Path) -> int:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, SyntaxError):
        return 0
    return sum(
        1
        for n in ast.walk(tree)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name.startswith("test")
    )


def collect_frozen_stats(backend_root: str | Path) -> dict[str, Any]:
    fdir = Path(backend_root) / "tests" / "unit" / "frozen_holdout"
    files = sorted(fdir.glob("test_*.py")) if fdir.is_dir() else []
    per_file = {p.name: _count_test_functions(p) for p in files}
    return {
        "dir": str(fdir),
        "files": [p.name for p in files],
        "file_count": len(files),
        "test_functions": sum(per_file.values()),
        "per_file": per_file,
    }


def _iter_test_sources(backend_root: str | Path) -> Iterable[str]:
    tdir = Path(backend_root) / "tests"
    if not tdir.is_dir():
        return
    for p in sorted(tdir.rglob("test_*.py")):
        try:
            yield p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue


def collect_untested_critical_stats(
    backend_root: str | Path,
    critical_modules: Sequence[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """统计关键模块的模块级函数有多少从未出现在测试源码里（静态名字覆盖）。"""
    root = Path(backend_root)
    test_src = "\n".join(_iter_test_sources(root))
    engine_dir = root / "auto_evolve" / "engine"
    stats: dict[str, dict[str, Any]] = {}
    for name in (critical_modules or DEFAULT_CRITICAL_MODULES):
        p = engine_dir / name
        if not p.is_file():
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, SyntaxError):
            continue
        funcs = [
            n.name
            for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not n.name.startswith("__")
        ]
        if not funcs:
            continue
        missing = [f for f in funcs if f not in test_src]
        stats[name] = {
            "functions": len(funcs),
            "untested": len(missing),
            "untested_ratio": round(len(missing) / len(funcs), 3),
            "untested_sample": missing[:6],
        }
    return stats


def collect_capability_stats(backend_root: str | Path) -> dict[str, Any]:
    root = Path(backend_root)
    engine_dir = root / "auto_evolve" / "engine"
    feat_dir = engine_dir / "features"
    tests_dir = root / "tests" / "unit" / "evolved_features"
    feats = (
        sorted(p for p in feat_dir.glob("*.py") if p.name != "__init__.py")
        if feat_dir.is_dir()
        else []
    )
    eng_texts: dict[str, str] = {}
    if engine_dir.is_dir():
        for p in sorted(engine_dir.glob("*.py")):
            try:
                eng_texts[p.name] = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
    test_src = ""
    if tests_dir.is_dir():
        parts: list[str] = []
        for p in sorted(tests_dir.rglob("*.py")):
            try:
                parts.append(p.read_text(encoding="utf-8", errors="ignore"))
            except OSError:
                continue
        test_src = "\n".join(parts)

    consumed = 0
    untested = 0
    for p in feats:
        stem = p.stem
        if any(stem in s for name, s in eng_texts.items() if name != p.name):
            consumed += 1
        if stem not in test_src and not (tests_dir / f"test_{stem}.py").exists():
            untested += 1

    q_dir = feat_dir / "_quarantine"
    q_tests = tests_dir / "_quarantine_tests"
    q_count = sum(1 for x in q_dir.rglob("*") if x.is_file()) if q_dir.is_dir() else 0
    qt_count = sum(1 for x in q_tests.rglob("*") if x.is_file()) if q_tests.is_dir() else 0
    return {
        "features": len(feats),
        "consumed_in_engine": consumed,
        "consumed_ratio": round(consumed / len(feats), 3) if feats else None,
        "untested_features": untested,
        "quarantine_files": q_count,
        "quarantine_tests": qt_count,
    }


# ---------------------------------------------------------------------------
# 检测器
# ---------------------------------------------------------------------------


def detect_frozen_underpowered(
    backend_root: str | Path,
    frozen_verdicts: dict[str, Any] | None = None,
    *,
    min_files: int = 5,
    min_contracts: int = 50,
) -> list[MetaFinding]:
    stats = collect_frozen_stats(backend_root)
    if stats["file_count"] >= min_files and stats["test_functions"] >= min_contracts:
        return []
    evidence: dict[str, Any] = {
        "frozen_files": stats["file_count"],
        "frozen_test_functions": stats["test_functions"],
        "required_files": min_files,
        "required_contracts": min_contracts,
        "per_file": stats["per_file"],
    }
    if frozen_verdicts and frozen_verdicts.get("total"):
        evidence["recent_verdicts"] = frozen_verdicts.get("counts")
        evidence["recent_verdict_total"] = frozen_verdicts.get("total")
        evidence["neutral_ratio"] = frozen_verdicts.get("neutral_ratio")
        evidence["coverage_min"] = frozen_verdicts.get("coverage_min")
        evidence["coverage_max"] = frozen_verdicts.get("coverage_max")
    return [
        MetaFinding(
            rule_id="A-FROZEN-UNDERPOWERED",
            title=(
                "frozen 复核集规模不足："
                f"{stats['file_count']} 个文件 / {stats['test_functions']} 个用例"
                f"（要求 ≥{min_files} 文件 / ≥{min_contracts} 契约）"
            ),
            severity="high",
            evidence=evidence,
            targets=[
                "backend/tests/unit/frozen_holdout",
                "backend/auto_evolve/engine/fitness_judge.py",
            ],
            suggested_fix=(
                "把 frozen 复核集扩到 ≥5 文件 / ≥50 条行为契约，覆盖 fitness 合并裁决、"
                "回滚语义、failure_ledger、feature_registry 等不变量；用历史伪改进与真采纳"
                "回放标定判别力（至少 1 次正确拒绝、0 误杀）；冻结集本身保持不可自改。"
            ),
            requires_human=True,
            dedupe_key="A-FROZEN-UNDERPOWERED|frozen_holdout",
        )
    ]


def detect_transient_gate_waste(
    events: Sequence[AttemptEvent],
    *,
    min_rejects: int = 3,
    min_ratio: float = 0.05,
    transient_rules: Iterable[str] = TRANSIENT_RULES,
) -> list[MetaFinding]:
    total = len(events)
    if not total:
        return []
    rules = {str(r) for r in transient_rules}
    hits = [e for e in events if e.outcome == "failed" and e.rule in rules]
    ratio = len(hits) / total
    if len(hits) < min_rejects or ratio < min_ratio:
        return []
    by_rule = _counter_to_dict(Counter(e.rule for e in hits))
    targets = [e.target for e in hits]
    return [
        MetaFinding(
            rule_id="A-TRANSIENT-GATE-WASTE",
            title=(
                f"瞬态门拒绝 {len(hits)}/{total} 次尝试（{ratio:.0%}），"
                "拒绝发生在 LLM 生成之后"
            ),
            severity="high" if ratio >= 0.2 else "medium",
            evidence={
                "attempts": total,
                "transient_rejects": len(hits),
                "ratio": round(ratio, 3),
                "by_rule": by_rule,
                "sample_targets": targets[:8],
                "min_rejects": min_rejects,
                "min_ratio": min_ratio,
            },
            targets=[
                "backend/auto_evolve/engine/llm_rsi.py",
                "backend/auto_evolve/engine/meta_evolution_gate.py",
                "backend/auto_evolve/engine/source_evolution.py",
            ],
            suggested_fix=(
                "在调用 LLM/生成候选前用 MetaEvolutionGate.precheck 做只读预检"
                "（最小间隔/每日上限/黑名单/饱和）；瞬态门拒绝不写失败账本，"
                "改为带 wait_sec 的跳过或换目标。"
            ),
            requires_human=False,
            dedupe_key="A-TRANSIENT-GATE-WASTE|precheck",
        )
    ]


def detect_protected_target_waste(
    events: Sequence[AttemptEvent],
    *,
    min_rejects: int = 3,
    min_ratio: float = 0.10,
) -> list[MetaFinding]:
    total = len(events)
    if not total:
        return []
    hits = [
        e
        for e in events
        if e.outcome == "failed" and e.rule == "M-CONSTITUTION"
    ]
    ratio = len(hits) / total
    if len(hits) < min_rejects or ratio < min_ratio:
        return []
    top = Counter(e.target for e in hits).most_common(5)
    return [
        MetaFinding(
            rule_id="A-PROTECTED-TARGET-WASTE",
            title=(
                f"宪法保护目标被反复选中：{len(hits)}/{total} 次尝试（{ratio:.0%}）"
                "注定被拒"
            ),
            severity="medium",
            evidence={
                "attempts": total,
                "protected_rejects": len(hits),
                "ratio": round(ratio, 3),
                "top_targets": [{"target": t, "count": c} for t, c in top],
            },
            targets=[
                "backend/auto_evolve/engine/llm_rsi.py",
                "backend/auto_evolve/engine/target_localization.py",
                "backend/auto_evolve/engine/meta_evolution_gate.py",
            ],
            suggested_fix=(
                "在目标选择/候选生成前过滤 _SELF_MODIFY_BLOCKLIST、宪法保护路径与"
                "测试文件，避免把整轮算力投向注定被拒的目标。"
            ),
            requires_human=False,
            dedupe_key="A-PROTECTED-TARGET-WASTE|target-filter",
        )
    ]


def detect_untested_critical_symbols(
    backend_root: str | Path,
    *,
    critical_modules: Sequence[str] | None = None,
    min_untested: int = 5,
) -> list[MetaFinding]:
    stats = collect_untested_critical_stats(backend_root, critical_modules)
    bad = {m: s for m, s in stats.items() if s["untested"] >= min_untested}
    if not bad:
        return []
    total_untested = sum(s["untested"] for s in bad.values())
    ordered = sorted(
        bad.items(), key=lambda kv: (-kv[1]["untested_ratio"], -kv[1]["untested"])
    )
    top_names = [m for m, _ in ordered[:5]]
    return [
        MetaFinding(
            rule_id="A-UNTESTED-CRITICAL-PATH",
            title=f"关键路径测试空白：{len(bad)} 个模块共 {total_untested} 个函数从未出现在测试中",
            severity="high",
            evidence={
                "modules": stats,
                "offending_modules": top_names,
                "min_untested": min_untested,
            },
            targets=[f"backend/auto_evolve/engine/{m}" for m in top_names],
            suggested_fix=(
                "为未覆盖的关键路径补行为测试（尤其被生产调用但零测试引用的函数），"
                "并在采纳前运行变异充分性门，验证测试确实能杀死语义变异。"
            ),
            requires_human=False,
            dedupe_key="A-UNTESTED-CRITICAL-PATH|critical-modules",
        )
    ]


def detect_orphan_capabilities(
    backend_root: str | Path,
    *,
    min_features: int = 10,
    max_consumed_ratio: float = 0.5,
    quarantine_min_files: int = 100,
) -> list[MetaFinding]:
    stats = collect_capability_stats(backend_root)
    out: list[MetaFinding] = []
    ratio = stats.get("consumed_ratio")
    if (
        stats["features"] >= min_features
        and ratio is not None
        and ratio <= max_consumed_ratio
    ):
        out.append(
            MetaFinding(
                rule_id="A-UNCONSUMED-CAPABILITIES",
                title=(
                    f"结晶能力无人消费：{stats['features']} 个能力中仅 "
                    f"{stats['consumed_in_engine']} 个被引擎引用（{ratio:.1%}）"
                ),
                severity="high" if ratio < 0.2 else "medium",
                evidence={
                    **stats,
                    "max_consumed_ratio": max_consumed_ratio,
                    "min_features": min_features,
                },
                targets=[
                    "backend/auto_evolve/engine/features",
                    "backend/auto_evolve/engine/feature_foundry.py",
                    "backend/auto_evolve/engine/feature_registry.py",
                ],
                suggested_fix=(
                    "能力产出强制带 consumer 清单与测试；按 family 归档并把长期无引用"
                    "能力标记 dormant/退役；把复用率纳入评分卡，避免只增不用。"
                ),
                requires_human=True,
                dedupe_key="A-UNCONSUMED-CAPABILITIES|feature-registry",
            )
        )
    if stats["quarantine_files"] >= quarantine_min_files:
        out.append(
            MetaFinding(
                rule_id="A-QUARANTINE-PILEUP",
                title=f"隔离区堆积：{stats['quarantine_files']} 个能力文件 / {stats['quarantine_tests']} 个测试",
                severity="medium",
                evidence=dict(stats),
                targets=[
                    "backend/auto_evolve/engine/feature_foundry.py",
                    "backend/auto_evolve/engine/features/_quarantine",
                ],
                suggested_fix=(
                    "孤儿清扫默认 dry-run 并输出审计清单，显式 --apply 才移动；"
                    "批量隔离前按 family 归档并抽样复核，避免一次清空大量历史能力。"
                ),
                requires_human=True,
                dedupe_key="A-QUARANTINE-PILEUP|orphan-sweep",
            )
        )
    return out


# ---------------------------------------------------------------------------
# 运行与渲染
# ---------------------------------------------------------------------------


def run_self_audit(
    backend_root: str | Path,
    *,
    log_path: str | Path | None = None,
    since: str | None = None,
    since_occurrence: str = "first",
    critical_modules: Sequence[str] | None = None,
    thresholds: dict[str, Any] | None = None,
    log_lines: Sequence[str] | None = None,
    max_log_lines: int | None = None,
) -> AuditReport:
    """执行一次只读自审，返回发现与信号。任何检测器异常都不外抛。

    ``since_occurrence="last"`` 时取日志中最后一次出现 ``since`` 的位置。
    注意：daemon 续跑时该标记会重复出现，用 ``"last"`` 会把窗口反复截成
    几行（实测只剩 4 条尝试），导致二阶自审对 865 轮吞吐坍缩失明；应优先
    用 ``since_occurrence="first"`` 配合 ``max_log_lines`` 取有界尾部窗口。
    """
    th = dict(DEFAULT_THRESHOLDS)
    th.update(thresholds or {})
    root = Path(backend_root)
    lines: list[str] = []
    log_info: dict[str, Any] = {
        "path": str(log_path) if log_path else None,
        "since": since,
        "lines_total": 0,
        "lines_used": 0,
        "since_found": None,
    }
    if log_lines is not None:
        lines = list(log_lines)
        log_info["lines_total"] = len(lines)
    elif log_path:
        p = Path(log_path)
        if p.is_file():
            try:
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                lines = []
            log_info["lines_total"] = len(lines)
    if since and lines:
        if since_occurrence == "last":
            idx = next(
                (i for i in range(len(lines) - 1, -1, -1) if since in lines[i]),
                None,
            )
        else:
            idx = next((i for i, l in enumerate(lines) if since in l), None)
        if idx is not None:
            lines = lines[idx:]
            log_info["since_found"] = True
        else:
            log_info["since_found"] = False
    if max_log_lines is not None and max_log_lines > 0 and len(lines) > max_log_lines:
        lines = lines[-int(max_log_lines):]
        log_info["truncated_tail"] = True
    log_info["lines_used"] = len(lines)

    events = parse_attempt_events(lines)
    frozen_verdicts = parse_frozen_verdicts(lines)
    loop_events = parse_loop_events(lines)

    findings: list[MetaFinding] = []
    errors: dict[str, str] = {}
    detectors = [
        (
            "frozen_underpowered",
            lambda: detect_frozen_underpowered(
                root,
                frozen_verdicts,
                min_files=int(th["frozen_min_files"]),
                min_contracts=int(th["frozen_min_contracts"]),
            ),
        ),
        (
            "transient_gate_waste",
            lambda: detect_transient_gate_waste(
                events,
                min_rejects=int(th["transient_min_rejects"]),
                min_ratio=float(th["transient_min_ratio"]),
            ),
        ),
        (
            "protected_target_waste",
            lambda: detect_protected_target_waste(
                events,
                min_rejects=int(th["protected_min_rejects"]),
                min_ratio=float(th["protected_min_ratio"]),
            ),
        ),
        (
            "untested_critical_symbols",
            lambda: detect_untested_critical_symbols(
                root,
                critical_modules=critical_modules,
                min_untested=int(th["untested_min_symbols"]),
            ),
        ),
        (
            "orphan_capabilities",
            lambda: detect_orphan_capabilities(
                root,
                min_features=int(th["unconsumed_min_features"]),
                max_consumed_ratio=float(th["unconsumed_max_ratio"]),
                quarantine_min_files=int(th["quarantine_min_files"]),
            ),
        ),
    ]
    # 三阶检测器：从吞吐率与拒绝结构发现「方法论代差 / 验证器错配」
    by_outcome = dict(Counter(e.outcome for e in events))
    by_rule = _counter_to_dict(Counter(e.rule for e in events if e.rule))
    try:
        from . import meta_research as _mr
        detectors.append((
            "methodology_gap",
            lambda: _mr.detect_methodology_gap(
                by_outcome, by_rule,
                thresholds={
                    "min_attempts": int(th["methodology_min_attempts"]),
                    "max_success_rate": float(th["methodology_max_success_rate"]),
                    "min_distinct_rejects": int(th["methodology_min_distinct_rejects"]),
                    "posthoc_min_rejects": int(th["posthoc_min_rejects"]),
                    "posthoc_min_ratio": float(th["posthoc_min_ratio"]),
                },
            ),
        ))
    except Exception as exc:  # noqa: BLE001
        errors["methodology_gap_import"] = f"{type(exc).__name__}: {exc}"
    # 三阶检测器（主循环盲区）：Phase 2/3 的反思空烧与观测停滞
    try:
        from . import meta_research as _mr2
        detectors.append((
            "loop_waste",
            lambda: _mr2.detect_loop_waste(loop_events, thresholds=th),
        ))
    except Exception as exc:  # noqa: BLE001
        errors["loop_waste_import"] = f"{type(exc).__name__}: {exc}"
    for name, fn in detectors:
        try:
            findings.extend(fn())
        except Exception as exc:  # noqa: BLE001 - 自审不得打断调用方
            errors[name] = f"{type(exc).__name__}: {exc}"

    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 1), f.rule_id, f.title))
    signals = {
        "log": log_info,
        "attempts": {
            "total": len(events),
            "by_outcome": by_outcome,
            "by_rule": by_rule,
        },
        "throughput": (
            _mr.compute_throughput(by_outcome, by_rule)
            if "methodology_gap_import" not in errors else {}
        ),
        "frozen_verdicts": frozen_verdicts,
        "loop": loop_events,
        "detector_errors": errors,
    }
    now = datetime.now(timezone.utc).astimezone()
    run_id = now.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    return AuditReport(
        run_id=run_id,
        generated_at=now.isoformat(timespec="seconds"),
        backend_root=str(root),
        findings=findings,
        signals=signals,
    )


def render_markdown(report: AuditReport) -> str:
    """把一次自审结果渲染为可读的 Markdown 报告。"""
    lines: list[str] = []
    lines.append("# 自审报告（SelfAudit）")
    lines.append("")
    lines.append(f"- run_id: `{report.run_id}`")
    lines.append(f"- generated_at: `{report.generated_at}`")
    lines.append(f"- backend_root: `{report.backend_root}`")
    log = report.signals.get("log", {})
    if log.get("path"):
        lines.append(
            f"- log: `{log.get('path')}`（since={log.get('since')}, "
            f"lines_used={log.get('lines_used')}, since_found={log.get('since_found')}）"
        )
    attempts = report.signals.get("attempts", {})
    if attempts:
        lines.append(
            f"- 一阶尝试: {attempts.get('total', 0)} 次；"
            f"outcome={attempts.get('by_outcome')}；rule={attempts.get('by_rule')}"
        )
    fz = report.signals.get("frozen_verdicts", {})
    if fz.get("total"):
        lines.append(
            f"- frozen 裁决: {fz.get('counts')}（NEUTRAL 占比 {fz.get('neutral_ratio')}，"
            f"覆盖用例 {fz.get('coverage_min')}~{fz.get('coverage_max')}）"
        )
    errs = report.signals.get("detector_errors") or {}
    if errs:
        lines.append(f"- 检测器异常: {errs}")
    lines.append("")
    lines.append(f"## 发现（{len(report.findings)} 条）")
    lines.append("")
    if not report.findings:
        lines.append("本轮未产生元发现。")
        lines.append("")
    for i, f in enumerate(report.findings, 1):
        lines.append(f"### {i}. [{f.severity}] {f.rule_id} — {f.title}")
        lines.append("")
        lines.append(f"- finding_id: `{f.finding_id}`")
        if f.targets:
            lines.append("- 涉及目标: " + "、".join(f"`{t}`" for t in f.targets))
        lines.append(f"- 需人工审批: {'是' if f.requires_human else '否'}")
        if f.suggested_fix:
            lines.append(f"- 建议: {f.suggested_fix}")
        lines.append("")
        lines.append("```json")
        lines.append(json.dumps(f.evidence, ensure_ascii=False, indent=2, sort_keys=True))
        lines.append("```")
        lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    try:  # Windows 控制台默认编码可能不是 UTF-8
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    parser = argparse.ArgumentParser(description="YANZHITI 自审：只读检测验证系统自身的缺口")
    parser.add_argument(
        "--backend-root",
        default=str(Path(__file__).resolve().parents[2]),
        help="backend 目录（默认按本文件位置推断）",
    )
    parser.add_argument("--log", default=None, help="daemon stdout 日志路径（可选）")
    parser.add_argument("--since", default=None, help="从首个包含该子串的日志行开始统计")
    parser.add_argument(
        "--since-occurrence",
        choices=("first", "last"),
        default="first",
        help="since 命中多行时取第一处还是最后一处（daemon 续跑用 last）",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="元发现账本目录（默认 backend/auto_evolve/engine/data）",
    )
    parser.add_argument("--json-out", default=None, help="写 JSON 报告路径")
    parser.add_argument("--md-out", default=None, help="写 Markdown 报告路径")
    parser.add_argument("--no-record", action="store_true", help="只出报告，不写元发现账本")
    parser.add_argument(
        "--no-proposals",
        action="store_true",
        help="不把元发现转成待审批元提案",
    )
    args = parser.parse_args(argv)

    backend_root = Path(args.backend_root)
    data_dir = (
        Path(args.data_dir)
        if args.data_dir
        else backend_root / "auto_evolve" / "engine" / "data"
    )
    report = run_self_audit(
        backend_root,
        log_path=args.log,
        since=args.since,
        since_occurrence=args.since_occurrence,
    )
    markdown = render_markdown(report)
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
    if args.md_out:
        out = Path(args.md_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(markdown, encoding="utf-8")
    ledger_result: dict[str, Any] | None = None
    proposal_result: dict[str, Any] | None = None
    if not args.no_record:
        ledger = MetaFindingLedger(data_dir)
        ledger_result = ledger.record_run(
            report.findings,
            report.run_id,
            meta={
                "backend_root": str(backend_root),
                "log": report.signals.get("log"),
            },
        )
        if not args.no_proposals:
            try:
                from .meta_proposal import build_meta_proposals, MetaProposalStore
                proposals = build_meta_proposals(report.findings, run_id=report.run_id)
                proposal_result = MetaProposalStore(data_dir).record(
                    proposals, run_id=report.run_id
                )
            except Exception as exc:  # noqa: BLE001 - 提议失败不影响自审报告
                proposal_result = {"error": f"{type(exc).__name__}: {exc}"}
    print(markdown)
    if ledger_result is not None:
        print(
            f"\n[ledger] run_id={ledger_result.get('run_id')} "
            f"new={ledger_result.get('new_count')} total={ledger_result.get('total')} "
            f"dir={data_dir}"
        )
    if proposal_result is not None:
        if "error" in proposal_result:
            print(f"\n[proposals] error={proposal_result['error']}")
        else:
            print(
                f"[proposals] new={proposal_result.get('new_count')} "
                f"total={proposal_result.get('total')} pending={len(MetaProposalStore(data_dir).pending())}"
            )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
