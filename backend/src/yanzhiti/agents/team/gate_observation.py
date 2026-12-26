"""P3 观察期：门控行为的结构化采集与汇报（千问裁定授权）。

P3-任务 1 把 P2-2 协议接上了第一个真实消费者（经验提示注入门控），但"接上了"
不等于"知道它在真实分布下表现如何"。千问裁定：

> 先让门控在真实会话里跑一段观察期，采集每次触发时的五元组
> ``(reliability, proxy_polluted, available, playbook_id, action_taken)``，
> 再据此判断 P3-任务 2 是否必要——**不为了统一而统一**。

本模块提供这条"采样—汇报"链路的工程化基础设施，刻意保持**零业务耦合**：

- :class:`GateObservationSink` 把每次门控触发写成一行 JSONL（默认落盘
  ``.yanzhiti-data/gate_observations.jsonl``，已被 ``.gitignore`` 覆盖，不进仓库）。
- :func:`compose_event` 把门控裁决 + 候选 playbook 合成千问要的五元组事件。
- :func:`summarize_observations` 读回记录，回答千问的三个问题
  （灰色地带拦截次数 / 误拦回溯候选 / ``available=False`` 的警示是否可操作）。
- ``retrieve_hint`` 仅在被**显式传入** ``emit`` 时才写盘；不传则逐位兼容 P3-1 行为。

观测是旁路：``record`` / ``compose_event`` / ``summarize`` 都**永不抛异常**——
它们自己出错绝不能影响提示注入主流程（与门控本身的 fail-open 同源）。

门控语义的统一（AgentSight 计数阈值 ↔ confidence 浮点阈值）属 P3-任务 2；本模块
只采集，不做任何归一化。待 P3-任务 2 启动时，sink 的路径可直接桥接进 AgentSight
的 ledger，无需改调用方。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

_ENV_LOG = "YANZHITI_GATE_OBSERVATIONS_LOG"
_ENV_ENABLED = "YANZHITI_GATE_OBSERVATIONS_ENABLED"

#: 默认落盘位置。``.yanzhiti-data/`` 已在 ``.gitignore`` 中（第 8 行），不进仓库。
_DEFAULT_LOG = ".yanzhiti-data/gate_observations.jsonl"

#: 千问关注的"灰色地带"：门控最该犹豫、最易误判的区间。
_GRAY_LO = 0.25
_GRAY_HI = 0.35


def observation_log_path() -> str | None:
    """观测日志落盘路径（按环境解析）。

    - 显式设 ``YANZHITI_GATE_OBSERVATIONS_LOG`` → 用之（便于测试/部署指定）。
    - 否则默认 :data:`_DEFAULT_LOG`（已 git-ignore）。
    - 设 ``YANZHITI_GATE_OBSERVATIONS_ENABLED=0`` → 关闭观测，返回 ``None``。

    返回 ``None`` 时调用方不应传 ``emit``，门控回到纯 P3-1 行为。
    """
    if os.environ.get(_ENV_ENABLED, "").strip().lower() in ("0", "false", "no", "off"):
        return None
    explicit = os.environ.get(_ENV_LOG, "").strip()
    return explicit or _DEFAULT_LOG


class GateObservationSink:
    """把门控触发事件追加成 JSONL 一行。

    设计取舍：每次写都 ``open → append → close``（行级原子），不在进程内长期持有
    文件句柄——观测进程可能随时被信号杀死，句柄泄漏不如"每条独立落盘"稳健。

    ``record`` 永不抛异常：观测是旁路，它自己出错绝不能影响提示注入主流程。
    """

    def __init__(self, path: str):
        self.path = path

    def record(self, event: dict[str, Any]) -> None:
        try:
            parent = os.path.dirname(self.path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            line = json.dumps(event, ensure_ascii=False, sort_keys=False)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line)
                fh.write("\n")
        except Exception:
            logger.debug("gate_observation: sink write failed", exc_info=True)


def make_default_sink() -> GateObservationSink | None:
    """按环境解析路径并造一个 sink；观测关闭时返回 ``None``。"""
    path = observation_log_path()
    if path is None:
        return None
    return GateObservationSink(path)


def compose_event(
    *,
    verdict: Any,
    metrics: dict[str, Any] | None,
    playbook_id: str,
) -> dict[str, Any] | None:
    """把门控裁决 + 候选 playbook 合成千问要的五元组事件。

    三种情形：

    - ``metrics`` 非空 → 真实的 ``block`` / ``allow`` / ``allow_with_warning`` 事件
      （门控有裁决依据）。
    - ``metrics`` 为 ``None`` 但 ``verdict`` 非空 → ``action_taken="no_signal"`` 事件：
      门控被调用却无置信度报告可判（单 agent 不发布 / 协同未产生报告）。**刻意记录**，
      用于证明管道活着、并暴露"当下部署无信号可判"——这是 P3-2 语义统一的关键输入；
      但它**不是**一条"放行事件"，与 ``allow`` 严格区分。
    - ``verdict`` 为 ``None``（门控未接 / 返回 ``None``）→ 返回 ``None``，不记任何事件。

    Args:
        verdict: 门控裁决（鸭子类型读 ``status`` / ``allow`` / ``offenders`` / ``reason``）。
        metrics: :func:`~yanzhiti.agents.team.playbook_gate.evaluate` 附在裁决上的
            原始读数摘要（``min_reliability`` / ``any_polluted`` / ``silent_count`` /
            ``n_reports`` / ``threshold``）。
        playbook_id: 本会被注入（或被拦截）的 playbook / 伪程序 id；用于误拦回溯。
    """
    if metrics is None:
        # 无信号：门控被调用但无置信度报告可判（单 agent 不发布 / 协同未产生报告）。
        # 观测期需记录这类事实——证明管道活着、并暴露"门控在当下部署无信号可判"，
        # 这是 P3-2 语义统一的关键输入；但它不是一条"放行事件"，与 allowed 区分。
        if verdict is None:
            return None
        return {
            "ts": datetime.now(UTC).isoformat(),
            "reliability": None,
            "proxy_polluted": False,
            "available": None,
            "playbook_id": playbook_id or "",
            "action_taken": "no_signal",
            "status": str(getattr(verdict, "status", "") or "no_signal"),
            "threshold": None,
            "n_reports": 0,
            "silent_members": None,
            "offenders": list(getattr(verdict, "offenders", ())),
            "note": str(getattr(verdict, "reason", "") or "gate invoked but no confidence reports (single-agent / collab off)"),
        }
    status = str(getattr(verdict, "status", "") or "healthy")
    blocked = not bool(getattr(verdict, "allow", True))
    if blocked:
        action = "block"
    elif status == "degraded":
        action = "allow_with_warning"
    else:
        action = "allow"
    return {
        "ts": datetime.now(UTC).isoformat(),
        # ── 千问五元组 ──
        "reliability": metrics.get("min_reliability"),
        "proxy_polluted": bool(metrics.get("any_polluted", False)),
        "available": metrics.get("silent_count", 0) == 0,
        "playbook_id": playbook_id or "",
        "action_taken": action,
        # ── 诊断上下文（不进模型提示，仅供人类回溯）──
        "status": status,
        "threshold": metrics.get("threshold"),
        "n_reports": metrics.get("n_reports", 0),
        "silent_members": metrics.get("silent_count", 0),
        "offenders": list(getattr(verdict, "offenders", ())),
        "note": str(getattr(verdict, "reason", "") or ""),
    }


def summarize_observations(path: str) -> dict[str, Any]:
    """读回 JSONL，回答千问的三个问题。

    返回结构同时服务 CLI 报告与单元测试，便于"设计意图可执行"（见技能手法）。

    Returns:
        dict 含 ``total`` / ``by_action`` / ``no_signal`` / ``gray_zone`` /
        ``overblock_candidates`` / ``degraded_warnings``。``gray_zone.count`` 是
        Q1 的答案，``overblock_candidates`` 是 Q2 的待人工回溯清单，
        ``degraded_warnings`` 给出 Q3 的"放行+警示"是否产生了可操作提示；
        ``no_signal`` 是"门控被调用但无置信度报告可判"的事件数（单 agent 部署特征）。
    """
    events: list[dict[str, Any]] = []
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    total = len(events)
    by_action: dict[str, int] = {}
    for e in events:
        a = e.get("action_taken", "allow")
        by_action[a] = by_action.get(a, 0) + 1

    # Q1: 灰色地带 (reliability ∈ [0.25, 0.35]) 的拦截次数
    gray_blocks = [
        e
        for e in events
        if e.get("action_taken") == "block"
        and isinstance(e.get("reliability"), (int, float))
        and _GRAY_LO <= e["reliability"] <= _GRAY_HI
    ]

    # Q2: 误拦回溯候选 = 所有被 block 且带有 playbook_id 的事件（人工判断"该不该拦"）
    overblock_candidates = [
        {
            "ts": e.get("ts"),
            "reliability": e.get("reliability"),
            "proxy_polluted": e.get("proxy_polluted"),
            "playbook_id": e.get("playbook_id"),
            "offenders": e.get("offenders"),
            "note": e.get("note"),
        }
        for e in events
        if e.get("action_taken") == "block" and e.get("playbook_id")
    ]

    # Q3: available=False 的放行+警示是否产生可操作提示
    #     可操作 = 有 note 且确实 silent_members>0（即"冷启动但仍在给成功路径"）。
    degraded = [e for e in events if e.get("action_taken") == "allow_with_warning"]
    actionable = [
        e
        for e in degraded
        if e.get("note") and (e.get("silent_members") or 0) > 0
    ]

    return {
        "total": total,
        "by_action": by_action,
        # P3 观察期：门控被调用但无置信度报告可判的事件数（单 agent 不发布 /
        # 协同未产生报告）。供 :func:`_render_report` 输出提示行；与 allow 区分。
        "no_signal": by_action.get("no_signal", 0),
        "gray_zone": {
            "lo": _GRAY_LO,
            "hi": _GRAY_HI,
            "count": len(gray_blocks),
            "events": gray_blocks,
        },
        "overblock_candidates": overblock_candidates,
        "degraded_warnings": {
            "count": len(degraded),
            "actionable": len(actionable),
            "events": degraded,
        },
    }


def _render_report(summary: dict[str, Any]) -> str:
    """把 :func:`summarize_observations` 的产物渲染成可读报告（CLI 用）。"""
    lines = []
    lines.append("=" * 64)
    lines.append("P3 观察期 · 门控行为报告 (Channel Confidence Gate — Observation)")
    lines.append("=" * 64)
    lines.append(f"采集事件总数: {summary['total']}")
    by = summary["by_action"]
    lines.append(
        "动作分布: "
        + ", ".join(f"{k}={v}" for k, v in sorted(by.items()))
        or "（无）"
    )
    if summary.get("no_signal"):
        lines.append(
            f"[注] 无信号事件 {summary['no_signal']} 条：门控被调用但无置信度报告"
            f"（单 agent 不发布 / 协同未产生报告）——管道活着，但门控无信号可判。"
        )

    gz = summary["gray_zone"]
    lines.append("")
    lines.append(f"[Q1] 灰色地带拦截 (reliability ∈ [{gz['lo']}, {gz['hi']}])")
    lines.append(f"     次数: {gz['count']}")
    if gz["count"]:
        lines.append("     明细:")
        for e in gz["events"][:10]:
            lines.append(
                f"       - {e.get('ts')}  reliability={e.get('reliability')}  "
                f"playbook={e.get('playbook_id')}  offenders={e.get('offenders')}"
            )

    ob = summary["overblock_candidates"]
    lines.append("")
    lines.append(f"[Q2] 误拦回溯候选 (被拦截且记录到 playbook_id): {len(ob)} 条")
    lines.append("     需人工判断'本不该拦却被拦'；以下为待回溯清单（节选 10）:")
    for e in ob[:10]:
        lines.append(
            f"       - {e.get('ts')}  reliability={e.get('reliability')}  "
            f"polluted={e.get('proxy_polluted')}  playbook={e.get('playbook_id')}"
        )

    dw = summary["degraded_warnings"]
    lines.append("")
    lines.append(
        f"[Q3] 冷启动放行+警示 (available=False, allow_with_warning): "
        f"{dw['count']} 次, 其中可操作提示 {dw['actionable']} 次"
    )
    lines.append(
        "     判定: 可操作提示数 == 放行数 即表示警示稳定产出（设计意图达成）；"
        if dw["count"] and dw["actionable"] == dw["count"]
        else "     判定: 存在未产出可操作提示的放行，需检查 notice 渲染。"
        if dw["count"]
        else "     （观察期内无冷启动放行事件）"
    )
    lines.append("=" * 64)
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    import argparse

    ap = argparse.ArgumentParser(description="汇总 P3 门控观察期 JSONL 日志")
    ap.add_argument(
        "--path",
        default=observation_log_path() or _DEFAULT_LOG,
        help="观测 JSONL 路径（默认 .yanzhiti-data/gate_observations.jsonl）",
    )
    args = ap.parse_args()
    print(_render_report(summarize_observations(args.path)))
