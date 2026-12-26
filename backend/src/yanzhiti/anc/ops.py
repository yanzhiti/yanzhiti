# -*- coding: utf-8 -*-
"""从本机 negentropy 资产构建上行 op。

这里集中回答"到底把什么送出去"——唯一的答案永远是**语义增量**：

* ``ExperienceAdded`` ← :class:`..negentropy.experience.ExperienceLedger`
  的聚合 :class:`ToolStats`（成功率、平均耗时），不含任何参数值或返回值。
* ``PrincipleClaimed`` ← :class:`..negentropy.prompt_genome.PromptGenomeLedger`
  的 ``to_gene_delta()``。这个方法本来就是为拉马克式回流设计的，只导出
  证据充分（trials≥3）且成功率≥0.7 的 locus——天然就是高质量的语义增量，
  正好也是联邦需要的粒度。

**绝不** 发送轨迹原文、会话内容、文件内容。脱敏在 :mod:`.privacy` 完成，
本模块只负责"选什么"，隐私层负责"怎么清洗"。
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any, Optional

from ..negentropy.config import NegentropyConfig
from .privacy import sanitize_payload

logger = logging.getLogger(__name__)


def _stable_op_id(prefix: str, *parts: Any) -> str:
    """内容寻址的 op_id。

    同一条知识在多次同步中生成相同 ID，配合服务端的 ``INSERT OR IGNORE``
    实现天然幂等——重复上行不会在组织日志里堆出一堆重复项。
    """
    raw = "|".join(str(p) for p in parts)
    return f"{prefix}_{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]}"


def build_experience_ops(
    config: Optional[NegentropyConfig] = None,
    min_calls: int = 3,
) -> list[dict[str, Any]]:
    """工具可靠性画像 → ``ExperienceAdded``。

    ``min_calls`` 过滤掉样本太少的工具：一两次调用的成功率没有统计意义，
    传出去只是给同伴增加噪音。
    """
    ops: list[dict[str, Any]] = []
    try:
        from ..negentropy.experience import ExperienceLedger

        ledger = ExperienceLedger(config=config)
        for stats in ledger.tool_stats().values():
            if stats.calls < min_calls:
                continue
            payload = sanitize_payload(
                "ExperienceAdded",
                {
                    "tool": stats.tool_name,
                    "calls": int(stats.calls),
                    "successes": int(stats.successes),
                    "success_rate": round(float(stats.success_rate), 4),
                    "avg_ms": int(stats.avg_duration_ms),
                    # 只发错误的"类别"（异常类名），不发错误全文
                    "error_kind": (stats.last_error or "").split(":")[0][:60],
                },
            )
            if not payload:
                continue
            ops.append(
                {
                    "op_id": _stable_op_id(
                        "exp", stats.tool_name, stats.calls, stats.successes
                    ),
                    "op_type": "ExperienceAdded",
                    "namespace": "tooling",
                    "subject": stats.tool_name,
                    "predicate": "reliability",
                    "payload": payload,
                    "reward": round(float(stats.success_rate), 4),
                    "retracts": "",
                    "lamport": 0,
                }
            )
    except Exception:  # noqa: BLE001 - 同步失败绝不能拖垮主流程
        logger.exception("anc: build experience ops failed")
    return ops


def build_principle_ops(
    config: Optional[NegentropyConfig] = None,
    genome: Any = None,
) -> list[dict[str, Any]]:
    """已验证的 prompt 基因位点 → ``PrincipleClaimed``。

    直接复用 ``to_gene_delta()``：它已经替我们做完了质量筛选，
    导出的每一条都是本机实测有效的知识。
    """
    ops: list[dict[str, Any]] = []
    try:
        if genome is None:
            return ops  # 没有活的 genome 实例时不猜测，静默跳过
        deltas = genome.to_gene_delta()
        for delta in deltas or []:
            if delta.get("kind") != "prompt_gene":
                continue
            payload_in = delta.get("payload") or {}
            text = str(payload_in.get("text") or "").strip()
            if not text:
                continue
            tags = [str(t) for t in (payload_in.get("tags") or [])]
            scope = next(
                (t.split(":", 1)[1] for t in tags if t.startswith("domain:")),
                "general",
            )
            confidence = float(delta.get("confidence", 0.7))
            payload = sanitize_payload(
                "PrincipleClaimed",
                {
                    "value": text,
                    "statement": text,
                    "scope": scope,
                    "confidence": round(confidence, 4),
                    "evidence_count": int(payload_in.get("generation", 0)),
                },
            )
            if not payload:
                continue
            locus_id = str(payload_in.get("locus_id") or text[:40])
            ops.append(
                {
                    "op_id": _stable_op_id("prn", locus_id, text),
                    "op_type": "PrincipleClaimed",
                    "namespace": scope,
                    "subject": locus_id,
                    "predicate": "prefer",
                    "payload": payload,
                    "reward": round(confidence, 4),
                    "retracts": "",
                    "lamport": 0,
                }
            )
    except Exception:  # noqa: BLE001
        logger.exception("anc: build principle ops failed")
    return ops


def build_outbox_ops(
    config: Optional[NegentropyConfig] = None,
    genome: Any = None,
) -> list[dict[str, Any]]:
    """汇总本机所有可上行 op。"""
    ops: list[dict[str, Any]] = []
    ops.extend(build_experience_ops(config))
    ops.extend(build_principle_ops(config, genome))
    return ops


def patch_to_gene_delta(patch: dict[str, Any]) -> Optional[dict[str, Any]]:
    """把云端下发的合并补丁翻译成本机 ``inherit()`` 能吃的 gene delta。

    这是下行的最后一公里：同伴的知识经过这一步才变成本机 prompt 基因，
    而且必须先通过本地门禁（见 :mod:`.client`）。
    """
    payload = patch.get("payload") or {}
    text = str(payload.get("statement") or payload.get("value") or "").strip()
    if not text:
        return None
    return {
        "kind": "prompt_gene",
        "payload": {
            # 前缀标明外来血统，便于本地排查"这条哪来的"
            "locus_id": f"anc:{patch.get('merge_id', 'unknown')}",
            "text": text,
            "tags": ["source:anc", f"action:{patch.get('action', 'absorb')}"],
            "success_rate": float(patch.get("score", 0.0)),
            "generation": 0,
        },
        "confidence": float(patch.get("score", 0.5)),
        "source": "anc.merge",
    }
