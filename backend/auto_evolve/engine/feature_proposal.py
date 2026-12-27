# -*- coding: utf-8 -*-
"""DGM 式「下一项新功能」诊断提案器。

DGM（ICLR 2026, Sakana AI）的核心发现：自进化 agent 不是从「修某个弱点」里
长出新能力，而是**读自己的评估日志 → 诊断下一步该发明什么工具/工作流 →
把它作为独立问题交给 coding agent 实现 → 用 benchmark 验收集体归档**。
本模块把这条链移植到 YANZHITI07：
  - 输入：真实归档门拒画像（消费 `rejection_digest` 能力）、自适应门控状态、
    失败签名账本、现有能力目录；
  - 输出：结构化 `FeatureSpec`（新能力名、描述、公开 API、验收断言、消费点）。
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yzt.engine.feature_proposal")

ROOT = Path(__file__).resolve().parents[2]

__all__ = ["build_feature_proposal_prompt", "parse_feature_spec", "propose_feature",
           "last_proposal_error"]

_LAST_PROPOSAL_ERROR = ""


def last_proposal_error() -> str:
    """返回最近一次 propose_feature 失败原因（供 no_spec 记账附带诊断）。"""
    return _LAST_PROPOSAL_ERROR


def _reply_excerpt(reply: Any, limit: int = 500) -> str:
    """截断的原始回复摘要，并抹掉疑似密钥片段。"""
    text = "" if reply is None else str(reply)
    text = re.sub(r"sk-[A-Za-z0-9_\-]{6,}", "sk-***", text)
    text = re.sub(r"(?i)(api[_-]?key|token|secret)\s*[:=]\s*\S+", r"\1=***", text)
    return text[:limit]


def _safe(fn, default=None):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureProposal] 上下文采集降级: %s", exc)
        return default


def _failure_signatures() -> List[Dict[str, Any]]:
    """把失败签名账本转成 triage 能力要的 list[dict]（blocked 记录）。"""
    try:
        from .failure_signature import get_failure_ledger

        out: List[Dict[str, Any]] = []
        for rec in get_failure_ledger().blocked()[:40]:
            out.append({
                "signature": f"{rec.intent}|{rec.target_symbol}|{rec.failure_gate}",
                "target": rec.target_symbol,
                "blocked": True,
                "count": rec.count,
            })
        return out
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureProposal] 失败签名采集降级: %s", exc)
        return []


def _digest_rejections(digest: Any) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if isinstance(digest, dict):
        for item in digest.get("top_reasons") or []:
            if isinstance(item, (list, tuple)) and item:
                reason = str(item[0])
                rows.append({"reason": reason, "blocked": "blocked" in reason.lower()})
    return rows


def _fitness_feedback(digest: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if isinstance(digest, dict):
        for item in digest.get("top_reasons") or []:
            if isinstance(item, (list, tuple)) and item:
                reason = str(item[0])
                low = reason.lower()
                if "neutral" in low or "no_lift" in low or "no lift" in low:
                    out.append({"result": reason})
    return out


def _task_target(task: Any) -> str:
    if isinstance(task, dict):
        return str(task.get("target") or task.get("file") or task.get("path") or "")
    return ""


def _source_contexts(targets: List[str]) -> Dict[str, str]:
    contexts: Dict[str, str] = {}
    for rel in targets[:8]:
        try:
            text = (ROOT / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        contexts[rel] = text[:8000]
    return contexts


def _apply_consumer_capabilities(tasks: List[Dict[str, Any]], digest: Any,
                                 targets: List[str]) -> List[Dict[str, Any]]:
    """消费 3 个已采纳能力过滤/重排候选意图；任一失败都降级为不接线、不报错。"""
    from . import feature_registry as _fr

    triage: Dict[str, Any] = {}
    triage_fn = _fr.get_feature("failure_signature_triage")
    if triage_fn is not None:
        triage = _safe(
            lambda: triage_fn(_failure_signatures(), _digest_rejections(digest), targets),
            {},
        ) or {}
        avoid = {str(a.get("target")) for a in triage.get("avoid_targets") or []
                 if isinstance(a, dict)}
        if avoid:
            kept = [t for t in tasks if _task_target(t) not in avoid]
            logger.info("[FeatureProposal] failure_signature_triage 规避 %d 个目标，意图 %d→%d",
                        len(avoid), len(tasks), len(kept))
            tasks = kept

    diversity_fn = _fr.get_feature("intent_target_diversity_planner")
    if diversity_fn is not None:
        planned = _safe(
            lambda: diversity_fn(tasks, rejection_digest=digest, failure_ledger=triage),
            {},
        ) or {}
        recommended = planned.get("recommended")
        if isinstance(recommended, list) and recommended:
            logger.info("[FeatureProposal] intent_target_diversity_planner 重排 %d→%d (shortfall=%s)",
                        len(tasks), len(recommended), planned.get("shortfall"))
            tasks = [t for t in recommended if isinstance(t, dict)]

    neutral_fn = _fr.get_feature("fitness_neutral_escape_planner")
    if neutral_fn is not None:
        escape = _safe(
            lambda: neutral_fn(digest, tasks, _source_contexts(targets),
                               _fitness_feedback(digest)),
            {},
        ) or {}
        suppressed = {(str(s.get("target") or ""), str(s.get("function") or ""))
                      for s in escape.get("suppressed_intents") or [] if isinstance(s, dict)}
        if suppressed:
            before = len(tasks)
            tasks = [t for t in tasks
                     if (_task_target(t), str(t.get("function") or "")) not in suppressed]
            logger.info("[FeatureProposal] fitness_neutral_escape_planner 降权重复模板 %d 条，意图 %d→%d",
                        len(suppressed), before, len(tasks))
        elif escape.get("status") == "unplannable":
            logger.debug("[FeatureProposal] fitness_neutral_escape_planner 不可规划: %s",
                         escape.get("reason"))

    audit_fn = _fr.get_feature("evidence_targetability_auditor")
    if audit_fn is not None and tasks:
        audited_input = []
        for task in tasks:
            if not isinstance(task, dict):
                continue
            item = dict(task)
            item.setdefault("target_file", _task_target(task))
            sig = str(task.get("signature") or "")
            if ":" in sig and not item.get("function"):
                item["function"] = sig.rsplit(":", 1)[-1]
            audited_input.append(item)
        audit = _safe(
            lambda: _fr.call("evidence_targetability_auditor", audited_input,
                             _source_contexts(targets), digest, {}),
            {},
        ) or {}
        by_id = {}
        for result in audit.get("results") or []:
            if isinstance(result, dict):
                try:
                    by_id[int(result.get("intent_id"))] = result
                except (TypeError, ValueError):
                    continue
        hard_reasons = {"init_py_pseudo_target", "missing_target_snapshot",
                        "missing_expected_diff"}
        kept = []
        for idx, task in enumerate(tasks):
            if not isinstance(task, dict):
                continue
            result = by_id.get(idx) or {}
            reasons = set(str(r) for r in (result.get("reasons") or []))
            if reasons & hard_reasons:
                continue
            annotated = dict(task)
            annotated["targetability"] = {
                "decision": result.get("decision"),
                "executable": result.get("executable"),
                "reasons": sorted(reasons),
                "alternative_targets": result.get("alternative_targets") or [],
            }
            kept.append(annotated)
        if len(kept) != len(tasks):
            logger.info("[FeatureProposal] evidence_targetability_auditor 过滤 %d 条不可落地意图 %d→%d",
                        len(tasks) - len(kept), len(tasks), len(kept))
        tasks = kept
    return tasks


def _synthesized_intents() -> List[Dict[str, Any]]:
    """消费自进化发明的能力链，给提案器提供非平凡变更意图。

    diff_intent_synthesizer 产意图 → failure_signature_triage 规避封锁目标 →
    intent_target_diversity_planner 按目标/类型去重配额 → fitness_neutral_escape_planner
    抑制重复中性模板。任一环节异常都静默降级，不影响提案。
    """
    try:
        from . import feature_registry as _fr
        from .llm_rsi import _self_modifiable_files_for_prompt

        digest = _safe(lambda: _fr.call("rejection_digest", window=120), {})
        sig_stats = _safe(lambda: __import__(
            "auto_evolve.engine.failure_signature", fromlist=["get_failure_ledger"]
        ).get_failure_ledger().stats(), {})
        targets = [p for p in _self_modifiable_files_for_prompt()
                   if "features/" not in p][:8]

        tasks: List[Dict[str, Any]] = []
        synth_fn = _fr.get_feature("diff_intent_synthesizer")
        if synth_fn is not None:
            raw = _safe(lambda: synth_fn(digest, sig_stats, targets, max_tasks=6), []) or []
            tasks = [t for t in raw if isinstance(t, dict)] if isinstance(raw, list) else []

        tasks = _apply_consumer_capabilities(tasks, digest, targets)
        return tasks[:6]
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureProposal] 合成意图降级: %s", exc)
        return []


def build_feature_proposal_prompt(required_domain: str = "",
                                  sample_entry: Optional[Dict[str, Any]] = None) -> str:
    from . import feature_registry as _fr

    digest = _safe(lambda: _fr.call("rejection_digest", window=120), {})
    intents = _synthesized_intents()
    catalog = _safe(_fr.describe_features, [])
    gov = _safe(lambda: __import__("auto_evolve.engine.gate_governor", fromlist=["_current"])._current().snapshot(), {})
    failure = _safe(lambda: __import__("auto_evolve.engine.failure_signature", fromlist=["get_failure_ledger"]).get_failure_ledger().stats(), {})

    quota_section = ""
    if required_domain == "product":
        try:
            from .feature_archive import PRODUCT_MODULES
            product_files = sorted(PRODUCT_MODULES)
        except Exception:  # noqa: BLE001
            product_files = []
        hint = ""
        if isinstance(sample_entry, dict) and sample_entry.get("target_module"):
            hint = f"\n本轮优先参考产品岛样本：{sample_entry.get('target_module')}"
        quota_section = f"""
## 本轮配额（必须优先满足）
本轮必须产出一个 **domain=product** 的能力：它服务于真实产品模块，而不是自进化引擎自身。
`target_module` 必须原样取自以下真实存在的产品文件之一（一字不差）：
{chr(10).join('- ' + p for p in product_files)}
{hint}
这正是「从只给自己治病 → 给产品长能力」的关键一步。仍只允许新建独立纯函数模块，
**禁止直接修改任何产品源码**（接线由后续任务完成）。
"""

    return f"""你是 YANZHITI 自进化系统的「能力发明家」。请阅读本系统自己的运行证据，
**诊断并发明一项全新的、可复用的能力**（不是修现有函数的 bug，也不是调阈值），
让系统今后能更好地自进化。

## 本机运行证据
- 最近归档门拒画像：{json.dumps(digest, ensure_ascii=False)}
- 自适应门控状态：{json.dumps(gov.get("params", {}), ensure_ascii=False)}，定向引导：{gov.get("guidance", "")}
- 失败签名账本：{json.dumps(failure, ensure_ascii=False)}
- 已拥有的能力（不要重复发明）：{json.dumps(catalog, ensure_ascii=False)}
- 由已进化能力 `diff_intent_synthesizer` 合成的非平凡变更意图（请优先参考）：
  {json.dumps(intents, ensure_ascii=False)[:1200]}
{quota_section}
## 发明约束
1. 新能力必须是一个**独立的新模块** `auto_evolve/engine/features/feat_<snake_name>.py`，
   不得修改任何既有引擎或产品源码；不得重复已有能力。若服务于产品模块，
   在 `target_module` 里填真实产品文件路径，但模块本身仍落在 features/ 下。
2. 模块必须导出 `NAME = "<snake_name>"`、`CAPABILITY = "<一句话描述>"`、`run(...) -> ...`，
   以及 `CONSUMER = "<哪个现有模块会调用它>"`（接线门会据此核验真实引用）。
3. 能力应是**纯 Python、无外部网络/子进程/文件写入副作用**的可复用工具，
   例如：错误模式聚类、提示词预算分配、门拒根因归类、指标聚合、重试决策、文本规范化、
   变更影响摘要、回归风险评分等。
4. 必须能被系统真实消费（给出 `consumer` 字段说明哪个现有模块会调用它），
   禁止造无人使用的死代码。
5. 必须能写出**可执行的验收测试**：输入 → 明确输出/行为，且旧系统（无此模块）必然失败。
   注意：`acceptance` 只描述**行为契约与不变量**（如「相同根因的签名归入同一簇、
   被封锁目标不进入 retryable」），**不要规定具体字段名或精确数值**，
   留给实现与测试阶段自行对齐。
6. 提交评审前自检 PRD 完整性：若提案已含评审字段（目标/边界/非目标/验收标准/依赖/风险），
   不得缺项；缺失项须写入现有阻断或问题字段后再提交。
7. 提案提交评审前将执行最小范围完整性预检：PRD 文本或字典必须包含目标、边界、非目标、
   验收标准四类信息；缺失时返回字典会写入 `prd_review_blockers`（含缺失字段、默认模板提示、
   澄清问题、关闭条件）并标记 `review_ready=False`，齐全时不改动原返回结构。

## 输出格式（严格 JSON 对象，不要任何解释或代码围栏）
{{
  "name": "snake_case_name（必须全小写 snake_case：仅 a-z、0-9、下划线，以字母开头，长度 4-40，合法 Python identifier）",
  "capability": "一句话能力描述",
  "rationale": "基于上面哪条证据 inventions 了它、解决什么瓶颈",
  "signature": "run(arg1: type, ...) -> rettype",
  "acceptance": "一句话说明验收断言（确定性输入与期望输出）",
  "consumer": "哪个现有模块/函数将调用它",
  "domain": "engine | product | infra（能力服务对象所属域）",
  "mechanism": "filter | route | extract | evaluate（run() 的语义归类）",
  "target_module": "真实文件路径，如 core/processor.py 或 auto_evolve/engine/llm_rsi.py"
}}
"""


_EMPTY_REPLY_MARKER = "empty_model_response"
_RETRY_MAX_TOKENS = 4096
_COOLDOWN_WAIT_CAP_S = 20.0


def _is_empty_reply(reply: Any) -> bool:
    return not isinstance(reply, str) or not reply.strip()


def _llm_cooldown_remaining(llm: Any) -> float:
    state = getattr(llm, "_fail_state", None)
    if not isinstance(state, dict):
        return 0.0
    try:
        until = float(state.get("cooldown_until", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, until - time.time())


def parse_feature_spec(text: str) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise ValueError(
            "%s: model returned empty reply "
            "(content=0 / reasoning exhausted / llm cooldown)" % _EMPTY_REPLY_MARKER)
    raw = text.strip()
    candidates: List[str] = [raw]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", raw, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        candidates.append(fenced.group(1).strip())
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start:end + 1])
    data = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            data = parsed
            break
    if not isinstance(data, dict):
        raise ValueError("feature spec must be a JSON object")
    if any(k in data for k in ("scope", "scope_description", "range")):
        scope = data.get("scope") or data.get("scope_description") or data.get("range")
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("feature spec missing non-empty scope")
    name = str(data.get("name") or "").strip()
    name_reasons: List[str] = []
    if not name:
        name_reasons.append("missing name")
    else:
        if not name.isidentifier():
            name_reasons.append("not a valid Python identifier")
        if not name.islower():
            name_reasons.append("not lowercase")
        if len(name) < 4 or len(name) > 40:
            name_reasons.append("length %d not in 4..40" % len(name))
    if name_reasons:
        raise ValueError(
            "feature spec invalid name (%s): raw=%r" % (
                "; ".join(name_reasons), name[:60]))
    capability = str(data.get("capability") or "").strip()
    if len(capability) < 6:
        raise ValueError("feature spec missing valid capability")
    return data


def _archive_safe():
    try:
        from .feature_archive import FeatureArchive

        return FeatureArchive()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureProposal] 能力档案不可用: %s", exc)
        return None


def propose_feature(llm, round_num: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """调用 LLM 产出一项新功能规格；含 product 配额与能力档案记账。"""
    global _LAST_PROPOSAL_ERROR
    _LAST_PROPOSAL_ERROR = ""
    archive = _archive_safe()
    required_domain = ""
    sample_entry = None
    if archive is not None:
        try:
            required_domain = "product" if archive.quota_due() else ""
            sample_entry = archive.sample(
                island="product" if required_domain else None,
                seed=int(archive.stats().get("cells", 0)))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[FeatureProposal] 配额采样降级: %s", exc)
    try:
        prompt = build_feature_proposal_prompt(
            required_domain=required_domain, sample_entry=sample_entry)
        reply = llm.chat(
            [{"role": "user", "content": prompt}],
            temperature=0.3, max_tokens=1500,
        )
        retry_max_tokens = _RETRY_MAX_TOKENS if _is_empty_reply(reply) else 1500
        try:
            spec = parse_feature_spec(reply)
        except ValueError as exc:
            first_reason = str(exc)
            logger.warning(
                "[FeatureProposal] 提案解析失败(第1次): %s | reply摘要=%s",
                first_reason, _reply_excerpt(reply))
            if _is_empty_reply(reply) and _EMPTY_REPLY_MARKER in first_reason:
                remaining = _llm_cooldown_remaining(llm)
                if remaining > _COOLDOWN_WAIT_CAP_S:
                    logger.warning(
                        "[FeatureProposal] 模型空回复且 LLM 冷却中(剩余 %.0fs > 上限 %.0fs)，"
                        "跳过同冷却窗内的必然失败重试",
                        remaining, _COOLDOWN_WAIT_CAP_S)
                    _LAST_PROPOSAL_ERROR = (
                        "%s; retry_skipped: llm cooldown %.0fs remaining"
                        % (first_reason, remaining))
                    return None
                if remaining > 0:
                    time.sleep(min(remaining, _COOLDOWN_WAIT_CAP_S) + 0.5)
            retry_prompt = (
                prompt
                + "\n\n## 上次失败原因\n"
                + "上次返回无法通过解析校验：" + first_reason + "\n"
                + "请只返回一个合法 JSON 对象，不要解释或代码围栏；"
                + "其中 name 必须为全小写 snake_case（仅 a-z、0-9、下划线，"
                + "以字母开头，长度 4-40，合法 Python identifier）。"
            )
            reply2 = llm.chat(
                [{"role": "user", "content": retry_prompt}],
                temperature=0.3, max_tokens=retry_max_tokens,
            )
            try:
                spec = parse_feature_spec(reply2)
            except ValueError as exc2:
                second_reason = str(exc2)
                logger.warning(
                    "[FeatureProposal] 提案解析失败(重试1/1): %s | reply摘要=%s",
                    second_reason, _reply_excerpt(reply2))
                _LAST_PROPOSAL_ERROR = "%s; retry_reason: %s" % (
                    first_reason, second_reason)
                return None
        if not spec:
            return None
        return _finalize_quota(spec, archive, required_domain, round_num)
    except Exception as exc:  # noqa: BLE001
        _LAST_PROPOSAL_ERROR = str(exc)
        logger.warning("[FeatureProposal] 提案失败: %s", exc)
        return None


def _finalize_quota(spec: Dict[str, Any], archive, required_domain: str,
                    round_num: Optional[int] = None) -> Dict[str, Any]:
    """落实 domain/mechanism/island/cell，并做 product 配额核算与补偿记账。"""
    from .feature_archive import DOMAINS, MECHANISMS, PRODUCT_MODULES, classify_domain

    target_module = str(spec.get("target_module") or "")
    valid_product = target_module in PRODUCT_MODULES
    domain = str(spec.get("domain") or "")
    if domain not in DOMAINS or (domain == "product" and not valid_product):
        domain = classify_domain(target_module, str(spec.get("consumer") or ""))
    mechanism = str(spec.get("mechanism") or "")
    if mechanism not in MECHANISMS:
        mechanism = "extract"
    quota_missed = bool(required_domain == "product" and domain != "product")
    spec["domain"] = domain
    spec["mechanism"] = mechanism
    spec["target_module"] = target_module
    spec["island"] = domain
    spec["quota_missed"] = quota_missed
    if archive is not None:
        try:
            cell = archive.record(spec["name"], spec, status="unwired",
                                  round_num=round_num)
            spec["archive_cell"] = cell
            archive.note_proposal(domain, quota_required=required_domain == "product")
            archive.log_stats()
            archive.observe_diversity()
            logger.info("[FeatureArchive] proposal round=%s name=%s domain=%s cell=%s",
                        round_num, spec["name"], domain, cell)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[FeatureProposal] 能力档案记账降级: %s", exc)
    return spec
