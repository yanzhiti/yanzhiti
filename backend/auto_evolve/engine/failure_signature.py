# -*- coding: utf-8 -*-
"""失败签名记忆（P1）。

现有无效表粒度是 (action, target)，无法表达「同一个目标被同一种手法否决
N 次」。实证：导师目标要求删除 json_parser.py::_try_llm_repair_layer，
执行器反复用「掏空成 return None」这种手法，硬门每次都正确回滚，但同一条
路被走了 40 次 —— 没有任何机制把「这条路是死路」记下来。

本模块把失败签名粒度升级为三元组：
    (意图 intent, 目标符号 target_symbol, 失败门 failure_gate)

达到阈值后签名进入 blocked 集合，注入 evolve prompt，强制换策略或换目标。
设计依据：EvoOntology 的「失败签名入账避免重复无效尝试」。
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable

DEFAULT_THRESHOLD = 3
MAX_PROMPT_LINES = 6

# 目标级聚合阈值（2026-12-10）：意图名由弱点类型拼成，每轮措辞都不同，
# 三级签名 (意图/目标/门) 永远凑不够 3 次 —— 实测 retry_policy.py 已被拒
# 25 次却只有若干 count=1~2 的碎片签名，换路提示从未命中它。
# 按目标聚合可拦住「换个说法死磕同一文件」。限流是瞬态故障，不算策略失败。
TARGET_FAILURE_THRESHOLD = 5
TRANSIENT_GATES = {"M-RATE-LIMIT"}


@dataclass
class FailureRecord:
    intent: str
    target_symbol: str
    failure_gate: str
    count: int = 0
    last_round: int = 0
    rounds: list[int] = field(default_factory=list)

    def key(self) -> tuple[str, str, str]:
        return (self.intent, self.target_symbol, self.failure_gate)


def extract_failure_gate(result: str) -> str:
    """从执行结果文本里抽出确定性失败门名。

    例：
      '元进化门[M-COMPLEXITY]: 函数 foo 复杂度 8→13' -> 'M-COMPLEXITY'
      '导师删除目标未达成: 符号 [...] 仍存在'          -> '导师删除硬门'
      '源码进化失败: ... 红线文件'                     -> '红线拦截'
    """
    text = str(result or "")
    match = re.search(r"\[([A-Z][A-Z0-9_-]+)\]", text)
    if match:
        return match.group(1)
    rules = (
        ("导师删除", "导师删除硬门"),
        ("幻觉目标", "幻觉目标过滤"),
        ("红线", "红线拦截"),
        ("意图护栏", "意图护栏"),
        ("复杂度", "复杂度门"),
        ("无实质产出", "无实质产出"),
        ("失败", "执行失败"),
    )
    for needle, label in rules:
        if needle in text:
            return label
    return "未知失败门"


def extract_target_symbol(target: str) -> str:
    """从 target 里取文件名/符号名，去掉目录前缀。"""
    text = str(target or "").strip()
    if not text:
        return "unknown"
    base = text.replace("\\", "/").split("/")[-1]
    return base or text[:40]


class FailureSignatureLedger:
    """失败签名账本，落盘 JSONL，进程重启后仍保留历史。"""

    def __init__(self, path: str = "", threshold: int = DEFAULT_THRESHOLD) -> None:
        if not path:
            path = os.path.join(
                "auto_evolve", "engine", "data", "evolution_failure_signatures.jsonl"
            )
        self.path = path
        self.threshold = max(1, int(threshold))
        self._records: dict[tuple[str, str, str], FailureRecord] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                    except (ValueError, TypeError):
                        continue
                    intent = str(d.get("intent", "") or "")
                    symbol = str(d.get("target_symbol", "") or "")
                    gate = str(d.get("failure_gate", "") or "")
                    if not (intent and symbol and gate):
                        continue
                    key = (intent, symbol, gate)
                    rec = self._records.setdefault(
                        key, FailureRecord(intent, symbol, gate)
                    )
                    rec.count = int(d.get("count", rec.count) or rec.count)
                    rec.last_round = int(d.get("last_round", 0) or 0)
                    try:
                        rec.rounds = [int(x) for x in (d.get("rounds") or [])][-10:]
                    except (TypeError, ValueError):
                        rec.rounds = []
        except OSError:
            pass

    def record(
        self,
        intent: str,
        target_symbol: str,
        failure_gate: str,
        round_num: int = 0,
    ) -> int:
        """记录一次失败，返回该签名累计次数。"""
        intent = str(intent or "unknown")[:60]
        symbol = extract_target_symbol(target_symbol)
        gate = str(failure_gate or "未知失败门")[:40]
        key = (intent, symbol, gate)
        rec = self._records.setdefault(key, FailureRecord(intent, symbol, gate))
        rec.count += 1
        rec.last_round = int(round_num or 0)
        rec.rounds = (rec.rounds + [rec.last_round])[-10:]
        entry = {
            "intent": rec.intent,
            "target_symbol": rec.target_symbol,
            "failure_gate": rec.failure_gate,
            "count": rec.count,
            "last_round": rec.last_round,
            "rounds": rec.rounds[-5:],
        }
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return rec.count

    def record_action_results(
        self,
        actions: Iterable[dict[str, Any]],
        intent: str = "",
        round_num: int = 0,
    ) -> list[tuple[str, str, str, int]]:
        """从执行动作结果里批量提取失败签名并记账。

        返回本轮新记录的 (intent, symbol, gate, count) 列表。
        """
        recorded: list[tuple[str, str, str, int]] = []
        for action in actions:
            if not isinstance(action, dict):
                continue
            result = str(action.get("result", "") or "")
            gate = extract_failure_gate(result)
            if not gate or gate == "未知失败门":
                continue
            if "失败" not in result and "未达成" not in result and "拒绝" not in result:
                continue
            target = str(action.get("target", "") or "")
            sym = extract_target_symbol(target)
            _intent = str(intent or action.get("action", "") or "unknown")[:60]
            count = self.record(_intent, sym, gate, round_num)
            recorded.append((_intent, sym, gate, count))
        return recorded

    def blocked(self, threshold: int | None = None) -> list[FailureRecord]:
        """返回达到阈值的失败签名，按次数降序。"""
        limit = self.threshold if threshold is None else max(1, int(threshold))
        items = [r for r in self._records.values() if r.count >= limit]
        items.sort(key=lambda r: (-r.count, r.intent, r.target_symbol))
        return items

    def blocked_targets(self, threshold: int | None = None) -> list[tuple[str, int, list[str]]]:
        """按目标文件聚合确定性失败，返回 [(目标, 累计次数, 失败门)] 降序。

        与三级签名互补：三级签名拦「同一手法重复」，这里拦「换手法但死磕
        同一文件」。M-RATE-LIMIT 属瞬态资源故障，不反映方案质量，排除在外。
        """
        limit = (
            TARGET_FAILURE_THRESHOLD if threshold is None else max(1, int(threshold))
        )
        agg: dict[str, tuple[int, set[str]]] = {}
        for rec in self._records.values():
            if rec.failure_gate in TRANSIENT_GATES:
                continue
            count, gates = agg.get(rec.target_symbol, (0, set()))
            agg[rec.target_symbol] = (count + rec.count, gates | {rec.failure_gate})
        items = [
            (sym, count, sorted(gates))
            for sym, (count, gates) in agg.items()
            if count >= limit
        ]
        items.sort(key=lambda x: (-x[1], x[0]))
        return items

    def format_for_prompt(self, threshold: int | None = None) -> str:
        """渲染成 prompt 区块；无阻塞签名时返回空串。"""
        items = self.blocked(threshold)
        lines: list[str] = []
        for rec in items[:3]:
            lines.append(
                f"- 意图={rec.intent} / 目标={rec.target_symbol} / 失败门={rec.failure_gate}"
                f"：已失败 {rec.count} 次（最近第 {rec.last_round} 轮）"
            )
        # 目标级聚合补位：即便三级签名没凑够，同一文件被反复否决也必须上提示。
        for symbol, count, gates in self.blocked_targets()[:MAX_PROMPT_LINES - len(lines)]:
            gate_text = "/".join(gates[:3])
            lines.append(
                f"- 目标={symbol} 累计确定性失败 {count} 次（门: {gate_text}，跨多种意图）"
                f"：禁止沿用大 diff/高复杂度旧手法；仅 diff≤20 行、只改现有函数体"
                f"且圈复杂度不增的方案例外"
            )
        return "\n".join(lines)

    def stats(self) -> dict[str, Any]:
        return {
            "total_signatures": len(self._records),
            "blocked": len(self.blocked()),
            "blocked_targets": len(self.blocked_targets()),
            "path": self.path,
        }


_LEDGER: FailureSignatureLedger | None = None


def get_failure_ledger() -> FailureSignatureLedger:
    """返回进程内共享的失败签名账本（避免多处实例化读到不同快照）。"""
    global _LEDGER
    if _LEDGER is None:
        _LEDGER = FailureSignatureLedger()
    return _LEDGER
