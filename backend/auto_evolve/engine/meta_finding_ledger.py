# -*- coding: utf-8 -*-
"""元发现账本（MetaFindingLedger）—— 二阶自进化的发现沉淀层。

定位：一阶的 ``FailureLedger`` 记录的是"业务代码哪里失败了"；本账本记录
的是"验证系统自身哪里失效了"（如 frozen 复核无判别力、瞬态门白烧算力、
关键路径无测试覆盖、能力无人消费）。它是元发现（meta-finding）的只增不改
存储，后续可被反思提示注入、被元提案通道消费。

设计约束：
- 只追加 JSONL（``meta_findings.jsonl``），同 ``finding_id`` 不重复落盘；
- 每次运行写一份最新快照 ``meta_findings_latest.json``（含本次全量发现，
  便于前端/提示词/报告直接读，不会因去重丢失当轮证据）；
- 纯标准库、线程锁保护、读写异常不打断调用方（no_raise 语义，读失败当空）。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SEVERITIES = ("high", "medium", "low")


@dataclass
class MetaFinding:
    """一条元发现：验证/进化机制自身的缺口，而非单个业务缺陷。"""

    rule_id: str
    title: str
    severity: str = "medium"
    evidence: dict[str, Any] = field(default_factory=dict)
    targets: list[str] = field(default_factory=list)
    suggested_fix: str = ""
    requires_human: bool = True
    dedupe_key: str = ""
    finding_id: str = ""

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            self.severity = "medium"
        if not self.finding_id:
            basis = self.dedupe_key or (
                self.rule_id + "|" + ",".join(sorted(str(t) for t in self.targets))
            )
            self.finding_id = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MetaFinding":
        if not isinstance(data, dict):
            data = {}
        return cls(
            rule_id=str(data.get("rule_id", "")),
            title=str(data.get("title", "")),
            severity=str(data.get("severity", "medium")),
            evidence=dict(data.get("evidence") or {}),
            targets=[str(t) for t in (data.get("targets") or [])],
            suggested_fix=str(data.get("suggested_fix", "")),
            requires_human=bool(data.get("requires_human", True)),
            dedupe_key=str(data.get("dedupe_key", "")),
            finding_id=str(data.get("finding_id", "")),
        )


class MetaFindingLedger:
    """元发现的 JSONL 账本与最新快照。"""

    def __init__(self, data_dir: str | os.PathLike[str]) -> None:
        self.data_dir = Path(data_dir)
        self.ledger_path = self.data_dir / "meta_findings.jsonl"
        self.latest_path = self.data_dir / "meta_findings_latest.json"
        self._lock = threading.Lock()

    def load(self) -> list[dict[str, Any]]:
        """读取账本全部条目；坏行跳过，不抛异常。"""
        try:
            raw = self.ledger_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
        out: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(obj, dict):
                out.append(obj)
        return out

    def latest_snapshot(self) -> dict[str, Any]:
        """读取最近一次运行写下的快照；缺失或损坏返回空 dict。"""
        try:
            obj = json.loads(self.latest_path.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError, TypeError):
            return {}
        return obj if isinstance(obj, dict) else {}

    def record_run(
        self,
        findings: Iterable[MetaFinding],
        run_id: str,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """记录一次自审运行的发现。

        - 新 finding_id 追加到 JSONL；已存在的跳过（只增不改）；
        - 无论新旧，最新快照都包含本次全部发现与证据；
        - 返回 ``new_ids`` / ``new_count`` / ``total`` / ``run_id``。
        """
        items = [f for f in findings if isinstance(f, MetaFinding)]
        now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        with self._lock:
            try:
                self.data_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            existing = self.load()
            known = {str(e.get("finding_id", "")) for e in existing if e.get("finding_id")}
            new_entries: list[dict[str, Any]] = []
            seen: set[str] = set()
            for f in items:
                fid = f.finding_id
                if not fid or fid in known or fid in seen:
                    continue
                seen.add(fid)
                rec = f.to_dict()
                rec.update(
                    {
                        "finding_id": fid,
                        "run_id": run_id,
                        "first_seen": now,
                        "last_seen": now,
                        "seen_runs": 1,
                    }
                )
                new_entries.append(rec)
            if new_entries:
                try:
                    with self.ledger_path.open("a", encoding="utf-8", newline="\n") as fh:
                        for rec in new_entries:
                            fh.write(
                                json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n"
                            )
                except OSError:
                    pass
            snapshot = {
                "run_id": run_id,
                "generated_at": now,
                "meta": dict(meta or {}),
                "finding_count": len(items),
                "new_ids": [e["finding_id"] for e in new_entries],
                "new_count": len(new_entries),
                "findings": [f.to_dict() for f in items],
                "summary": self._summarize([f.to_dict() for f in items]),
            }
            try:
                tmp = self.latest_path.with_name(self.latest_path.name + ".tmp")
                tmp.write_text(
                    json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True),
                    encoding="utf-8",
                )
                os.replace(tmp, self.latest_path)
            except OSError:
                pass
            return {
                "run_id": run_id,
                "new_ids": [e["finding_id"] for e in new_entries],
                "new_count": len(new_entries),
                "total": len(existing) + len(new_entries),
            }

    @staticmethod
    def _summarize(findings: list[dict[str, Any]]) -> dict[str, Any]:
        by_rule: dict[str, int] = {}
        by_severity: dict[str, int] = {}
        for f in findings:
            rid = str(f.get("rule_id", ""))
            sev = str(f.get("severity", "medium"))
            by_rule[rid] = by_rule.get(rid, 0) + 1
            by_severity[sev] = by_severity.get(sev, 0) + 1
        return {
            "by_rule": by_rule,
            "by_severity": by_severity,
            "high": by_severity.get("high", 0),
        }

    def open_findings(self) -> list[dict[str, Any]]:
        """最近一次运行的未关闭发现（来自快照；缺失时回退账本）。"""
        snap = self.latest_snapshot()
        fs = snap.get("findings")
        if isinstance(fs, list):
            return [f for f in fs if isinstance(f, dict)]
        return self.load()


# ---------------------------------------------------------------------------
# 提示词注入辅助
# ---------------------------------------------------------------------------

_PROMPT_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def load_open_meta_findings(
    data_dir: str | os.PathLike[str] | None = None,
    *,
    max_items: int = 6,
) -> list[dict[str, Any]]:
    """读取最近一次自审的元发现（按严重度排序、截断）。

    ``data_dir=None`` 时按引擎配置定位（默认 ``auto_evolve/engine/data``）。
    任何读取失败都返回空列表，绝不打断反思/提议主流程。
    """
    try:
        if data_dir is None:
            from .config import engine_config
            data_dir = engine_config().data_dir
        items = MetaFindingLedger(data_dir).open_findings()
        items = [f for f in items if isinstance(f, dict) and f.get("rule_id")]
        items.sort(
            key=lambda f: (
                _PROMPT_SEVERITY_ORDER.get(str(f.get("severity", "medium")), 1),
                str(f.get("rule_id", "")),
            )
        )
        return items[: max(0, int(max_items))]
    except Exception:  # noqa: BLE001 - 只读提示注入，失败即不注入
        return []


def format_meta_findings_for_prompt(
    findings: Iterable[dict[str, Any]] | None,
    *,
    max_items: int = 6,
    max_fix_chars: int = 160,
) -> str:
    """把元发现渲染为提示词片段；返回空串表示无可注入内容。"""
    if not findings:
        return ""
    items = [f for f in findings if isinstance(f, dict) and f.get("rule_id")]
    items.sort(
        key=lambda f: (
            _PROMPT_SEVERITY_ORDER.get(str(f.get("severity", "medium")), 1),
            str(f.get("rule_id", "")),
        )
    )
    lines: list[str] = []
    for f in items[: max(0, int(max_items))]:
        sev = str(f.get("severity", "medium"))
        rid = str(f.get("rule_id", ""))
        title = str(f.get("title", ""))[:120]
        lines.append(f"- [{sev}] {rid}：{title}")
        targets = [str(t) for t in (f.get("targets") or [])][:3]
        if targets:
            lines.append("  目标: " + "、".join(targets))
        fix = str(f.get("suggested_fix", "") or "").strip()
        if fix:
            if len(fix) > max_fix_chars:
                fix = fix[:max_fix_chars] + "…"
            lines.append(f"  建议: {fix}")
    return "\n".join(lines)
