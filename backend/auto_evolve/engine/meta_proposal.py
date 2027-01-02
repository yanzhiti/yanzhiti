# -*- coding: utf-8 -*-
"""元提案（MetaProposal）—— 把二阶自审发现转成可审批的改造建议。

定位：
- 一阶提案改业务/引擎代码；元提案改的是「验证与进化的机制本身」
  （复盘集扩容、门禁前置、目标过滤、测试补齐、能力消费约束）。
- 检测器（``self_audit``）产出 :class:`MetaFinding` 后，本模块用确定性模板
  生成结构化提案，落盘到 ``meta_proposals.jsonl``（只增、按 proposal_id 去重）
  与 ``meta_proposals_latest.json`` 快照，并用 ``meta_proposal_decisions.jsonl``
  记录人工审批。

边界（重要）：
- 元提案**绝不自动应用**。它们的目标常常是裁判/冻结测试/门禁（受保护对象），
  自动改等于让模型给自己放水。审批动作只改状态，不含代码写入。
- 审批权只属于人：``decide()`` 写入 decision 记录，供后续人工实施与审计。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .meta_finding_ledger import MetaFinding, MetaFindingLedger

SEVERITIES = ("high", "medium", "low")
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
VALID_DECISIONS = ("approved", "rejected")


@dataclass
class MetaProposal:
    """一条待人工审批的元提案：改验证/进化机制，而非改业务逻辑。"""

    finding_id: str
    rule_id: str
    title: str
    kind: str
    summary: str
    severity: str = "medium"
    target_files: list[str] = field(default_factory=list)
    proposed_actions: list[dict[str, Any]] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    evidence_excerpt: dict[str, Any] = field(default_factory=dict)
    requires_human: bool = True
    auto_applicable: bool = False
    status: str = "pending"
    proposal_id: str = ""
    dedupe_key: str = ""
    created_at: str = ""
    round: int = 0
    run_id: str = ""

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            self.severity = "medium"
        # 元提案一律不自动应用，构造期强制兜底，避免模板误设。
        self.auto_applicable = False
        self.requires_human = True
        if not self.proposal_id:
            basis = self.dedupe_key or (
                f"{self.rule_id}|{self.finding_id}|{'|'.join(self.target_files)}"
            )
            self.proposal_id = "mp-" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MetaProposal":
        if not isinstance(data, dict):
            data = {}
        return cls(
            finding_id=str(data.get("finding_id", "")),
            rule_id=str(data.get("rule_id", "")),
            title=str(data.get("title", "")),
            kind=str(data.get("kind", "")),
            summary=str(data.get("summary", "")),
            severity=str(data.get("severity", "medium")),
            target_files=[str(t) for t in (data.get("target_files") or [])],
            proposed_actions=list(data.get("proposed_actions") or []),
            acceptance=[str(a) for a in (data.get("acceptance") or [])],
            evidence_excerpt=dict(data.get("evidence_excerpt") or {}),
            requires_human=True,
            auto_applicable=False,
            status=str(data.get("status", "pending")),
            proposal_id=str(data.get("proposal_id", "")),
            dedupe_key=str(data.get("dedupe_key", "")),
            created_at=str(data.get("created_at", "")),
            round=int(data.get("round", 0) or 0),
            run_id=str(data.get("run_id", "")),
        )


def _excerpt(evidence: dict[str, Any], keys: Sequence[str] | None = None) -> dict[str, Any]:
    """从 finding.evidence 抽取精简证据，避免快照/提示过长。"""
    out: dict[str, Any] = {}
    if not isinstance(evidence, dict):
        return out
    items = list(evidence.items())
    if keys:
        picked = [(k, evidence[k]) for k in keys if k in evidence]
        items = picked + [(k, v) for k, v in items if k not in keys]
    for k, v in items:
        if len(out) >= 8:
            break
        if isinstance(v, (str, int, float, bool)) or v is None:
            text = str(v)
            out[str(k)] = v if len(text) <= 300 else text[:300] + "…"
        elif isinstance(v, list):
            out[str(k)] = v[:6]
        elif isinstance(v, dict):
            out[str(k)] = {
                str(kk): vv
                for kk, vv in list(v.items())[:4]
                if isinstance(vv, (str, int, float, bool)) or vv is None
            }
        else:
            out[str(k)] = str(v)[:160]
    return out


def _action(step: int, atype: str, target: str, detail: str) -> dict[str, Any]:
    return {"step": step, "type": atype, "target": target, "detail": detail}


def build_meta_proposal(
    finding: MetaFinding,
    *,
    round_num: int = 0,
    run_id: str = "",
) -> MetaProposal:
    """按规则模板把一条元发现转成一条结构化元提案（确定性、可审计）。"""
    rule = finding.rule_id
    ev = dict(finding.evidence or {})
    targets = list(finding.targets or [])
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    if rule == "A-FROZEN-UNDERPOWERED":
        files = ev.get("frozen_files", "?")
        tests = ev.get("frozen_test_functions", "?")
        kind = "verifier_expansion"
        summary = (
            f"frozen 复核集仅 {files} 个文件 / {tests} 条用例，判别力不足；"
            "建议人工扩容并做历史回放标定，使复核门能真正拒绝伪改进。"
        )
        actions = [
            _action(
                1, "expand-frozen",
                "backend/tests/unit/frozen_holdout/",
                "新增 ≥4 个契约测试文件，覆盖 fitness_judge 合并裁决/回滚语义、"
                "failure_ledger、feature_registry、feature_foundry 孤儿清扫等不变量，"
                "使总契约数 ≥50。",
            ),
            _action(
                2, "replay-calibrate",
                "backend/tests/unit/frozen_holdout/",
                "用历史样本回放标定：Cascade 伪改进 diff 必须 REJECT；三个真采纳"
                "（cost_tracker / meta_learning_loop / vulkan_server）必须 ACCEPT，零误杀。",
            ),
            _action(
                3, "keep-immutable",
                "backend/auto_evolve/engine/fitness_judge.py",
                "冻结集保持人工维护，不加入自进化的可写目标；裁决逻辑变更须走人工审批。",
            ),
        ]
        acceptance = [
            "frozen_holdout ≥5 个测试文件且 ≥50 条契约用例",
            "回放标定：至少 1 次正确拒绝且 0 误杀真采纳",
            "frozen 复核不再对全部外科编辑恒返 NEUTRAL",
        ]
        excerpt_keys = ["frozen_files", "frozen_test_functions", "required_files",
                        "required_contracts", "recent_verdicts", "neutral_ratio"]
    elif rule == "A-TRANSIENT-GATE-WASTE":
        rejects = ev.get("transient_rejects", "?")
        attempts = ev.get("attempts", "?")
        ratio = ev.get("ratio", 0)
        kind = "gate_precheck"
        summary = (
            f"瞬态门（如 M-RATE-LIMIT）拒绝 {rejects}/{attempts} 次（{ratio}），"
            "拒绝发生在整轮 LLM 生成之后；建议加只读预检前置短路并免记失败账本。"
        )
        actions = [
            _action(
                1, "add-precheck",
                "backend/auto_evolve/engine/meta_evolution_gate.py",
                "新增只读 precheck()：不写账本、不阻塞主流程，返回 ok/rule/wait_sec；"
                "覆盖最小修改间隔、每日上限、黑名单、饱和目标。",
            ),
            _action(
                2, "wire-precheck",
                "backend/auto_evolve/engine/rsi_loop.py",
                "在反思/提议 LLM 调用前调用 precheck；命中瞬态门则跳过本轮或换目标，"
                "避免白烧整轮算力。",
            ),
            _action(
                3, "stop-ledger-pollution",
                "backend/auto_evolve/engine/failure_ledger.py",
                "瞬态门拒绝不写失败账本（或单独标注 transient），避免把目标误标记为反复失败。",
            ),
        ]
        acceptance = [
            "预检在 LLM 生成之前拦截瞬态门，瞬态门到达 LLM 的比例降为 0",
            "瞬态拒绝不改变目标失败计数/饱和状态",
        ]
        excerpt_keys = ["attempts", "transient_rejects", "ratio", "by_rule", "sample_targets"]
    elif rule == "A-PROTECTED-TARGET-WASTE":
        rejects = ev.get("protected_rejects", "?")
        attempts = ev.get("attempts", "?")
        kind = "target_filter"
        summary = (
            f"宪法保护目标被选中 {rejects}/{attempts} 次并将注定被拒；"
            "建议在目标选择/生成前过滤受保护路径与测试文件。"
        )
        actions = [
            _action(
                1, "filter-targets",
                "backend/auto_evolve/engine/target_localization.py",
                "候选目标过滤 _SELF_MODIFY_BLOCKLIST、宪法保护路径与 tests/ 文件；"
                "被过滤目标换下一个真实代码目标，全被过滤则跳过本轮。",
            ),
            _action(
                2, "prompt-guard",
                "backend/auto_evolve/engine/llm_rsi.py",
                "在反思/提议提示词中显式列明不可修改的受保护文件，减少生成注定失败的候选。",
            ),
        ]
        acceptance = [
            "选中受保护目标导致的宪法守卫拒绝次数显著下降（目标占比 <5%）",
            "不改变宪法守卫本身的拦截规则（只改目标选择前置过滤）",
        ]
        excerpt_keys = ["attempts", "protected_rejects", "ratio", "top_targets"]
    elif rule == "A-UNTESTED-CRITICAL-PATH":
        mods = ev.get("offending_modules") or []
        kind = "test_coverage"
        summary = (
            f"关键模块 {len(mods)} 个（{', '.join(str(m) for m in mods[:4])}）存在大量"
            "从不出现在测试里的函数；建议补行为测试并加入变异充分性检查。"
        )
        actions = [
            _action(
                1, "add-behavior-tests",
                "backend/tests/unit/auto_evolve/",
                "按模块补行为测试：优先覆盖被生产调用却零测试引用的函数，断言真实语义"
                "（返回值/状态变化/副作用），而非仅导入或调通。",
            ),
            _action(
                2, "add-adequacy-gate",
                "backend/tests/unit/auto_evolve/",
                "为新增测试做变异充分性检查：对关键条件/返回做语义变异，测试应能检出。",
            ),
        ]
        acceptance = [
            "列出的关键模块不再有从未被测试提及的生产函数（或给出豁免清单）",
            "新增测试能杀死至少半数语义变异（kill rate ≥0.5）",
        ]
        excerpt_keys = ["offending_modules", "min_untested", "modules"]
    elif rule == "A-UNCONSUMED-CAPABILITIES":
        feats = ev.get("features", "?")
        consumed = ev.get("consumed_in_engine", "?")
        ratio = ev.get("consumed_ratio")
        kind = "capability_consumer"
        summary = (
            f"{feats} 个结晶能力仅 {consumed} 个被引擎引用（{ratio}）；"
            "产出未形成消费闭环。建议把 consumer 清单与复用率纳入结晶门与评分卡。"
        )
        actions = [
            _action(
                1, "consumer-required",
                "backend/auto_evolve/engine/feature_foundry.py",
                "结晶前强制附带 consumer 调用点（真实引擎引用）与回归测试；"
                "无 consumer 的能力不进入可采纳能力集。",
            ),
            _action(
                2, "registry-audit",
                "backend/auto_evolve/engine/feature_registry.py",
                "注册表增加 last_referenced_at / family / consumer 字段，"
                "按 family 归档并把长期无引用能力标 dormant/退役。",
            ),
            _action(
                3, "reuse-scorecard",
                "backend/auto_evolve/engine/",
                "统计复用率（被引用能力/总能力）并纳入进化评分卡，避免只增不用。",
            ),
        ]
        acceptance = [
            "新增能力必须带 consumer 与测试才可结晶/采纳",
            "复用率可从注册表统计且不低于 30%（或给出休眠/退役清单）",
        ]
        excerpt_keys = ["features", "consumed_in_engine", "consumed_ratio", "untested_features"]
    elif rule == "A-QUARANTINE-PILEUP":
        files = ev.get("quarantine_files", "?")
        tests = ev.get("quarantine_tests", "?")
        kind = "quarantine_policy"
        summary = (
            f"隔离区堆积 {files} 个能力文件 / {tests} 个测试；"
            "建议孤儿清扫默认 dry-run 输出审计清单，显式 --apply 才移动，并按 family 归档。"
        )
        actions = [
            _action(
                1, "sweep-dry-run",
                "backend/auto_evolve/engine/feature_foundry.py",
                "孤儿清扫默认 dry-run，只产出待隔离清单与原因；显式 apply 参数才执行移动。",
            ),
            _action(
                2, "family-archive",
                "backend/auto_evolve/engine/features/_quarantine",
                "按 family/生成时间归档隔离区并抽样复核，提供可回滚的恢复清单。",
            ),
        ]
        acceptance = [
            "清扫 dry-run 不再产生移动副作用；apply 需显式开关",
            "隔离区有审计清单与恢复路径，单次批量移动有上限",
        ]
        excerpt_keys = ["quarantine_files", "quarantine_tests", "features", "consumed_ratio"]
    elif rule == "A-METHODOLOGY-STAGNATION":
        kind = "methodology_research"
        success_rate = ev.get("success_rate", 0)
        summary = (
            f"进化吞吐坍缩（成功率 {success_rate}），继续在旧策略上刷轮次无效；"
            "按 research_questions 检索学习外部可验证方法论并形成新机制提案。"
        )
        questions = ev.get("research_questions") or []
        actions = [
            _action(
                1, "research-and-compare",
                "backend/auto_evolve/engine/meta_research.py",
                "按 research_questions 的 search_terms 检索前沿开源实践与论文，"
                "逐项对照 check 判定本地缺口，产出带 acceptance 的可验证改造方案。",
            ),
            _action(
                2, "propose-verified-mechanism",
                "backend/auto_evolve/engine/rsi_loop.py",
                "将学到的机制写成前置约束或持久化知识复用，经确定性验证器验收后"
                "再进入主循环；禁止仅放宽门禁阈值来掩盖零采纳。",
            ),
        ]
        for idx, q in enumerate(questions[:4], start=3):
            if isinstance(q, dict):
                actions.append(_action(
                    idx, "research-question", str(q.get("id", "")),
                    f"{q.get('check', '')} | 验收: {q.get('acceptance', '')} | "
                    f"检索词: {q.get('search_terms', '')}",
                ))
        acceptance = [
            "研究简报写入 meta_research_brief.json 并注入反思上下文",
            "至少 1 条研究问题转成带确定性验收判据的可验证提案",
            "连续零采纳不再通过单调放宽门禁参数处理",
        ]
        excerpt_keys = [
            "attempts_total", "success", "success_rate", "posthoc_ratio",
            "distinct_reject_rules", "by_rule",
        ]
    elif rule == "A-VERIFIER-POSTHOC-DOMINANCE":
        kind = "verifier_precheck"
        ratio = ev.get("posthoc_ratio", 0)
        summary = (
            f"事后拒绝占比 {ratio}：验证器位于 LLM 生成之后，空烧整轮算力；"
            "把确定性门禁前置到生成前（RLVR 验证器前置原则）。"
        )
        actions = [
            _action(
                1, "precheck-before-llm",
                "backend/auto_evolve/engine/rsi_loop.py",
                "在反思/提议 LLM 调用前完成目标过滤、限速预检与饱和目标短路；"
                "瞬态拒绝不写失败账本、不消耗目标冷却配额。",
            ),
            _action(
                2, "verify-precheck-invariants",
                "backend/auto_evolve/engine/meta_research.py",
                "用确定性验证器检查 precheck 与 filter_protected_targets 覆盖率，"
                "输出 applied 证据，不修改裁判/冻结/宪法文件。",
            ),
        ]
        acceptance = [
            "受保护目标与瞬态门到达 LLM 的比例降为 0",
            "事后拒绝占比下降，且宪法守卫拦截规则本身未改动",
        ]
        excerpt_keys = ["attempts_total", "posthoc_rejects", "posthoc_ratio", "by_rule"]
    else:
        kind = "generic"
        summary = finding.suggested_fix or finding.title
        actions = [
            _action(
                1, "review-and-fix",
                targets[0] if targets else "backend/auto_evolve/engine",
                finding.suggested_fix or "人工复核该元发现并按建议修复。",
            )
        ]
        acceptance = ["该元发现对应条件不再被自审检测到"]
        excerpt_keys = None

    return MetaProposal(
        finding_id=finding.finding_id,
        rule_id=rule,
        title=f"[元提案] {finding.title}",
        kind=kind,
        summary=summary,
        severity=finding.severity,
        target_files=targets,
        proposed_actions=actions,
        acceptance=acceptance,
        evidence_excerpt=_excerpt(ev, excerpt_keys),
        dedupe_key=f"{rule}|{finding.dedupe_key or finding.finding_id}",
        created_at=now,
        round=round_num,
        run_id=run_id,
    )


def build_meta_proposals(
    findings: Iterable[MetaFinding],
    *,
    round_num: int = 0,
    run_id: str = "",
) -> list[MetaProposal]:
    """把一组元发现转成元提案；同一 rule 只取第一条，避免同义重复。"""
    seen_rules: set[str] = set()
    out: list[MetaProposal] = []
    items = [f for f in findings if isinstance(f, MetaFinding)]
    items.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 1), f.rule_id))
    for f in items:
        if f.rule_id in seen_rules:
            continue
        seen_rules.add(f.rule_id)
        out.append(build_meta_proposal(f, round_num=round_num, run_id=run_id))
    return out


class MetaProposalStore:
    """元提案的只增账本、人工决策账本与最新快照。"""

    def __init__(self, data_dir: str | os.PathLike[str]) -> None:
        self.data_dir = Path(data_dir)
        self.ledger_path = self.data_dir / "meta_proposals.jsonl"
        self.decisions_path = self.data_dir / "meta_proposal_decisions.jsonl"
        self.latest_path = self.data_dir / "meta_proposals_latest.json"
        self._lock = threading.Lock()

    def _load_jsonl(self, path: Path) -> list[dict[str, Any]]:
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
        rows: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(obj, dict):
                rows.append(obj)
        return rows

    def _write_latest(self, proposals: list[dict[str, Any]]) -> None:
        payload = {
            "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "total": len(proposals),
            "pending": sum(1 for p in proposals if p.get("status") == "pending"),
            "approved": sum(1 for p in proposals if p.get("status") == "approved"),
            "rejected": sum(1 for p in proposals if p.get("status") == "rejected"),
            "proposals": proposals,
        }
        try:
            tmp = self.latest_path.with_name(self.latest_path.name + ".tmp")
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            os.replace(tmp, self.latest_path)
        except OSError:
            pass

    def record(
        self,
        proposals: Iterable[MetaProposal],
        *,
        run_id: str = "",
        round_num: int = 0,
    ) -> dict[str, Any]:
        """记录一批元提案；按 proposal_id 去重，返回新增数/总数。"""
        items = [p for p in proposals if isinstance(p, MetaProposal)]
        with self._lock:
            try:
                self.data_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            existing = self._load_jsonl(self.ledger_path)
            known = {str(e.get("proposal_id", "")) for e in existing if e.get("proposal_id")}
            new: list[dict[str, Any]] = []
            seen: set[str] = set()
            now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            for p in items:
                pid = p.proposal_id
                if not pid or pid in known or pid in seen:
                    continue
                seen.add(pid)
                rec = p.to_dict()
                rec.update({
                    "proposal_id": pid,
                    "created_at": rec.get("created_at") or now,
                    "run_id": run_id or rec.get("run_id", ""),
                    "round": int(round_num or rec.get("round", 0) or 0),
                    "status": "pending",
                })
                new.append(rec)
            if new:
                try:
                    with self.ledger_path.open("a", encoding="utf-8", newline="\n") as fh:
                        for rec in new:
                            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
                except OSError:
                    pass
            all_items = existing + new
            self._write_latest(self._apply_decisions(all_items))
            return {
                "new_count": len(new),
                "new_ids": [r["proposal_id"] for r in new],
                "total": len(all_items),
            }

    def _apply_decisions(self, proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        decisions = self._load_jsonl(self.decisions_path)
        latest: dict[str, dict[str, Any]] = {}
        for d in decisions:
            pid = str(d.get("proposal_id", ""))
            if pid and d.get("decision") in VALID_DECISIONS:
                latest[pid] = d
        out: list[dict[str, Any]] = []
        for rec in proposals:
            r = dict(rec)
            d = latest.get(str(r.get("proposal_id", "")))
            if d:
                r["status"] = d["decision"]
                r["decided_at"] = d.get("decided_at", "")
                r["decision_note"] = d.get("note", "")
            out.append(r)
        return out

    def all_proposals(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._apply_decisions(self._load_jsonl(self.ledger_path))

    def pending(self) -> list[dict[str, Any]]:
        return [p for p in self.all_proposals() if p.get("status") == "pending"]

    def decide(self, proposal_id: str, decision: str, note: str = "") -> dict[str, Any]:
        """记录人工审批（approved/rejected）；不执行任何代码修改。"""
        if decision not in VALID_DECISIONS:
            raise ValueError(f"invalid decision: {decision}")
        known = {str(p.get("proposal_id", "")) for p in self.all_proposals()}
        if proposal_id not in known:
            raise KeyError(f"unknown proposal_id: {proposal_id}")
        rec = {
            "proposal_id": proposal_id,
            "decision": decision,
            "note": str(note or "")[:500],
            "decided_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "applied": False,
        }
        with self._lock:
            try:
                self.data_dir.mkdir(parents=True, exist_ok=True)
                with self.decisions_path.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
            except OSError:
                pass
            merged = self._apply_decisions(self._load_jsonl(self.ledger_path))
            self._write_latest(merged)
        return rec


def generate_meta_proposals_from_ledger(
    data_dir: str | os.PathLike[str],
    *,
    round_num: int = 0,
    run_id: str = "",
) -> dict[str, Any]:
    """从元发现账本最新快照生成提案并落盘。"""
    findings_raw = MetaFindingLedger(data_dir).open_findings()
    findings = [MetaFinding.from_dict(d) for d in findings_raw]
    proposals = build_meta_proposals(findings, round_num=round_num, run_id=run_id)
    return MetaProposalStore(data_dir).record(proposals, run_id=run_id, round_num=round_num)


def main(argv: Sequence[str] | None = None) -> int:
    try:  # Windows 控制台编码兜底
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="YANZHITI 元提案：查看/生成/人工审批")
    ap.add_argument(
        "--data-dir",
        default=None,
        help="元发现与元提案目录（默认 backend/auto_evolve/engine/data）",
    )
    ap.add_argument("--generate", action="store_true", help="从元发现账本最新快照生成提案")
    ap.add_argument("--list", action="store_true", help="列出提案")
    ap.add_argument("--pending", action="store_true", help="只列 pending 提案")
    ap.add_argument("--approve", default=None, metavar="PROPOSAL_ID", help="人工批准一条提案")
    ap.add_argument("--reject", default=None, metavar="PROPOSAL_ID", help="人工拒绝一条提案")
    ap.add_argument("--note", default="", help="审批备注")
    args = ap.parse_args(argv)

    backend_root = Path(__file__).resolve().parents[2]
    data_dir = Path(args.data_dir) if args.data_dir else backend_root / "auto_evolve" / "engine" / "data"
    store = MetaProposalStore(data_dir)

    if args.generate:
        res = generate_meta_proposals_from_ledger(data_dir)
        print(f"[generate] new={res['new_count']} total={res['total']}")
    if args.approve:
        print(json.dumps(store.decide(args.approve, "approved", args.note), ensure_ascii=False))
    if args.reject:
        print(json.dumps(store.decide(args.reject, "rejected", args.note), ensure_ascii=False))
    if args.list or args.pending or not (args.generate or args.approve or args.reject):
        items = store.pending() if args.pending else store.all_proposals()
        for p in items:
            print(
                f"- {p.get('proposal_id')} [{p.get('status', 'pending')}] "
                f"<{p.get('severity', 'medium')}> {p.get('rule_id')} :: {p.get('title')}"
            )
        print(f"[total] {len(items)}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
