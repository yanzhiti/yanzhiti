# -*- coding: utf-8 -*-
"""RSI 循环控制器（RSILoopController）。

这是 YANZHITI 递归自进化（RSI）的核心驱动器，自主驱动
"观测 → 反思 → 提议 → 验证 → 采纳"循环。

核心设计：
1. 状态机驱动：IDLE → OBSERVING → REFLECTING → PROPOSING → VALIDATING → ADOPTING → SLEEPING → IDLE
2. 双模式运行：
   - 同步模式 run_cycle()：执行一轮并返回，方便测试和外部调度
   - 异步模式 start()/stop()：后台 asyncio.Task 持续运行，适合 7×24
3. Checkpoint 持久化：每轮结束后保存状态，崩溃后可恢复
4. 不变量守卫集成：每轮后自动检查，critical 违反立即暂停
5. 预算管理：token 消耗追踪，超限自动休眠
6. 人工审查门禁：每 N 轮暂停等待人工确认
7. 饱和检测集成：自动切换进化方向

安全原则：
- "候选 ≠ 执行"：所有改进候选只是数据记录，不直接执行代码变更
- 每轮后检查不变量
- 定期人工审查
- 饱和检测避免低效迭代

no_raise：循环内异常不传播，记录后进入休眠重试。
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import json
import logging
import os
import re
import time
from collections import Counter
from enum import Enum
from pathlib import Path
from typing import Any, Optional, Tuple

from .archive import ArchiveEntry, EvolutionArchive
from .code_defect_observer import (
    collect_code_defects,
    compare_probes,
    extract_code_window,
    is_simulated_failure,
    run_behavior_probe,
    signature_drift,
    verify_defect,
)
from .config import engine_config
from .dgm_archive import DgmArchive, DgmCandidate
from .fitness_judge import (
    aggregate_fitness_capture,
    get_fitness_capture,
    reset_fitness_capture,
)
from .invariants import InvariantGuard
from .real_task_queue import RealTaskQueue
from .rsi_events import RSIEventType, emit
from .saturation import SaturationDetector
from .store import JsonlStore, utc_now_iso
from .weakness_cooldown import WeaknessCooldown

# ════════════════════════════════════════════════════════════════
# 进化动作结果分类（2026-11-18 采纳账面诚实性修复 v2）
#
# 背景（952 轮整夜运行实测）：LLM 评估器把「无配置变更」「已记录」
# 「被拒绝」等空操作判为 should_adopt=true，旧 _all_failed 修正只查
# 「失败」/「error」字样全部漏网——整夜 31 条采纳中 20 条无实质产出。
# 此处提供统一的特征串分类，供采纳修正 / 冷却判定 / 正信号采集共用。
# ════════════════════════════════════════════════════════════════

#: no-op / 被拒绝结果的特征串（与 llm_rsi 各执行器真实返回文案对齐）
#: 注：「配置已更新」前缀下若含拒绝（如安全黑名单键），实际也未落地任何变更，
#: 同样按 no-op 计，避免「试改安全键被拒」被当成有效产出。
_NOOP_RESULT_MARKS: tuple = (
    "无配置变更",                # _update_config：params 无任何合法 key
    "已记录",                    # enhance_observation / update_prompt / add_retry_rule：仅元数据
    "拒绝",                      # 文件路径被拒绝 / 行号替换被拒绝 / 自改进被拒绝 / 源码进化被拒绝 / 配置写入被拒
    "无可修改的自身源文件",      # _improve_own_code：候选清单为空
    "无实质",                    # 兜底标记
)


def _is_noop_result(result: object) -> bool:
    """结果文案是否为 no-op / 被拒绝（没做成事但不带失败字样）。"""
    text = str(result or "")
    if not text.strip():
        return True
    return any(mark in text for mark in _NOOP_RESULT_MARKS)


def _is_failed_result(result: object) -> bool:
    """结果文案是否为失败（沿用 v1 语义：失败 / error 字样）。"""
    text = str(result or "")
    return "失败" in text or "error" in text.lower()


def _has_substantive_result(result: object) -> bool:
    """结果文案是否代表实质有效产出（非失败、非 no-op、非空）。"""
    text = str(result or "")
    return bool(text.strip()) and not _is_failed_result(text) and not _is_noop_result(text)


def _has_substantive_action(actions) -> bool:
    """任一动作产生了实质有效产出。空列表 / None → False。"""
    if not actions:
        return False

    def _field(item, name, default=""):
        if isinstance(item, dict):
            return item.get(name, default)
        return getattr(item, name, default)

    return any(_has_substantive_result(_field(a, "result")) for a in actions)


#: 写入前被确定性门拦下的失败特征 —— 此时源码尚未落盘，回灌重试无副作用。
#: 与 source_evolution.py 门 3~4 的 error_detail 文案对齐；不含"导入验证失败/
#: 生产路径冒烟失败/系统测试失败"等写入后才触发的失败（那些已走回滚）。
_PREWRITE_FAILURE_MARKS: tuple = (
    "diff行数",
    "架构适应度检查失败",
    "编译检查失败",
    "内容保全检查失败",
    "未定义符号检查失败",
    "函数体完整性检查失败",
    "self 成员存在性检查失败",
    "结构退化检查失败",
    "能力空心化检查失败",
    "契约漂移检查失败",
    "源码进化失败",
    "源码diff进化失败",
    "外科式编辑失败",
    "无有效产出",
    "路径被拒绝",
    "行号替换被拒绝",
    "自改进被拒绝",
)
#: 不该回灌的失败 —— 时间/资源约束类，模型再改 prompt 也改变不了事实。
#: 实测 2026-12-04 生产：8 次重试里 4 次是 M-RATE-LIMIT（距上次引擎修改
#: <1800s），白烧两轮 LLM 调用。这类失败应等冷却窗自然过，不重试。
_NON_RETRYABLE_FAILURES: tuple = (
    "M-RATE-LIMIT",          # 引擎修改频率冷却
    "需等待",                # 冷却等待提示
    "距上次引擎修改",        # 冷却提示文案
    "rate.limit",            # 通用限流（大小写不敏感在下方处理）
)
#: 最多重试次数（总尝试 = 1 + 该值）；弱模型单轮很贵，禁止无限循环。
ACTION_RETRY_MAX = 2


def _retryable_failure_reason(executed) -> str:
    """全部动作都因"写入前确定性门"失败时返回可回灌原因；否则空串。

    返回空串：没有动作 / 已有实质产出 / 含写入后失败或未知文案。
    """
    if not executed:
        return ""

    def _field(item, name, default=""):
        if isinstance(item, dict):
            return item.get(name, default)
        return getattr(item, name, default)

    reasons = []
    for a in executed:
        text = str(_field(a, "result") or "")
        if _has_substantive_result(text):
            return ""  # 有实质产出，无需重试
        if not any(mark in text for mark in _PREWRITE_FAILURE_MARKS):
            return ""  # 不可安全重试（写入后回滚 / 网络 / 未知）
        _lower = text.lower()
        if any(mark.lower() in _lower for mark in _NON_RETRYABLE_FAILURES):
            return ""  # 时间/资源约束：模型改不了，回灌只会白烧 token
        reasons.append(
            f"{_field(a, 'action')}->{_field(a, 'target')}: {text[:300]}"
        )
    return "；".join(reasons[:3])


def _actions_are_duplicates(failed, candidates) -> bool:
    """surrogate verifier：重试候选是否与刚被拒的方案雷同。

    论文依据 reSolve / SBCO —— verifier 用廉价确定性信号筛掉无效候选，
    不必跑完整落地管线。雷同判定用 (action, target, hint) 三元组：
    LLM 常在原方案上只改措辞就重发，执行必然再撞同一道门。
    """
    def _sig(item):
        if isinstance(item, dict):
            action = str(item.get("action", ""))
            target = str(item.get("target", ""))
            params = item.get("params") or {}
        else:
            action = str(getattr(item, "action", ""))
            target = str(getattr(item, "target", ""))
            params = getattr(item, "params", None) or {}
        hint = str(params.get("hint", "")) if isinstance(params, dict) else ""
        return (action, target, hint[:80])

    if not failed or not candidates:
        return False
    failed_sigs = {_sig(a) for a in failed}
    cand_sigs = {_sig(a) for a in candidates}
    return bool(failed_sigs & cand_sigs)


def _mentor_deletion_verified(goal: str, mg_target: str) -> tuple[bool, str]:
    """导师目标含"删除符号"要求时，真正验证符号是否从磁盘消失。

    Veritas 论文的教训：验证器必须检查任务文字之外的真实要求。2026-12-04
    生产实测：导师要求删除 json_parser._try_llm_repair_layer 死代码，RSI
    把方法体改成 return None 保留 def —— "目标文件已修改"的宽松判据直接
    清除目标，但符号仍在（假绿）。本函数只对"删除类"目标生效：
    返回 (是否通过验证, 说明)。无删除要求时返回 (True, "") 放行。
    """
    import re as _re
    # 从目标文本里提取 "删除 xxx.py::<symbol>" 或 "符号已不存在" 的要求
    match = _re.search(r"([A-Za-z_][A-Za-z0-9_]*\.py)::([A-Za-z_][A-Za-z0-9_]*)", goal)
    if not match:
        return True, ""  # 未指定符号：沿用原判据
    # 目标必须同时带删除意图（删除/符号已不存在/死代码）
    if not any(kw in goal for kw in ("删除", "符号已不存在", "死代码")):
        return True, ""
    rel, symbol = match.group(1), match.group(2)
    if not mg_target or mg_target == "rsi_self":
        mg_target = f"auto_evolve/engine/{rel}"
    engine_dir = os.path.dirname(os.path.abspath(__file__))
    full = os.path.join(engine_dir, os.path.basename(rel))
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            content = fh.read()
    except Exception as exc:
        return False, f"删除验证无法读取 {rel}: {exc}"
    if _re.search(r"def\s+" + _re.escape(symbol) + r"\s*\(", content):
        return False, f"符号 {symbol} 仍存在于 {rel}（疑似只掏空方法体而非真删除）"
    return True, f"符号 {symbol} 已从 {rel} 消失"


def _corrected_adopted_value(adopted: bool, builtin_adopted: bool, evolution_actions) -> "tuple[bool, str]":
    """采纳账面修正 v2 决策。返回 (修正后 adopted, 修正原因)。

    - 内置 target（self_heal / skill / 伪程序等内部状态变更）不做源码级修正；
    - 无任何动作进入执行 → 翻转（v1 已有）；
    - 有动作但无任何实质有效产出（全部 失败/被拒/no-op/空）→ 翻转（v2 新增）。
    原因空串表示未修正。
    """
    if not adopted or builtin_adopted:
        return adopted, ""
    if not evolution_actions:
        return False, "no_actions"
    if not _has_substantive_action(evolution_actions):
        return False, "no_substantive_output"
    return adopted, ""


def _dedup_proposals_by_target(proposals) -> "tuple[list, list]":
    """同一 target 的多个采纳提案只保留首个，返回 (保留, 被去重)。

    生产实证（2026-11-23 round 1008）：planner 一轮产出 8 个 should_adopt=True
    的提案，全是同一个 ``pseudo_program:pp_169fd40b4deb``，导致同一伪程序
    单轮被 _adopt_and_archive 调 8 次、ProgramDB 记 8 条失败。
    非采纳提案（should_adopt=False）不参与去重，原样保留。
    """
    kept: list = []
    skipped: list = []
    seen_targets: set = set()
    for p in proposals:
        if not p.get("should_adopt"):
            kept.append(p)
            continue
        target = p.get("target", "")
        if target in seen_targets:
            skipped.append(p)
            continue
        seen_targets.add(target)
        kept.append(p)
    return kept, skipped


def _fast_gate_proposals(proposals: list, allowed_files=None) -> "tuple[list, list, str]":
    """验证前确定性快筛：短路必然过不了源码机器门的外部工具候选。

    2026-12-30 10h 实测根因：341 条归档中 293 条（85.9%）因
    ``--inject-simulated`` 注入的外部工具故障（send_email/parse_json/
    search_documents/fetch_webpage）以 ``no_py_target_files`` 被拒，
    但仍走完整 LLM 验证 + 独立评审 + 归档，烧掉约 7900s 推理预算。
    对齐 AlphaEvolve 的分层校验（便宜的结构预检先短路，昂贵评估只留给
    有真实 .py 落地路径的候选）与 Agentless 的分层定位。

    返回 ``(保留, 被短路, 定位到的真实 .py 文件)``；绝不改变验收门槛。
    """
    try:
        from .target_localization import can_produce_py_diff, localize_code_target
    except Exception:  # noqa: BLE001  定位模块异常时保持原行为，不误杀候选
        return list(proposals or []), [], ""
    kept: list = []
    rejected: list = []
    localized = ""
    for p in proposals or []:
        if not isinstance(p, dict):
            kept.append(p)
            continue
        target = str(p.get("target") or "")
        hint = p.get("evolution_hint") or {}
        acts = []
        if isinstance(hint, dict) and hint.get("action"):
            acts.append(str(hint["action"]))
        for act in (p.get("evolution_actions") or p.get("actions") or []):
            if isinstance(act, dict) and act.get("action"):
                acts.append(str(act["action"]))
            elif isinstance(act, str):
                acts.append(act)
        if not can_produce_py_diff(target, acts, allowed_files):
            rejected.append(p)
            # 2026-12-30 第二轮：模拟外部工具故障不再映射为源码编辑目标。
            # 第一轮复测证明把 search_documents/fetch_webpage 钉死到
            # retry_policy.py 会导致 25/25 外科编辑全部落在已饱和文件上空转。
            # 源码目标改由 select_code_target 从真实缺陷证据 + 冷却名单选取。
            continue
        kept.append(p)
        if not localized and target.endswith(".py"):
            localized = target
    return kept, rejected, localized


#: 冻结留出基准目录（与 fitness_judge.FROZEN_HOLDOUT_TEST_DIR 同步）。
#: 整目录禁止被任何进化动作触碰—— CONSTITUTION_FILES 只能枚举当前文件，
#: 这里用路径前缀覆盖未来新增的基准文件。
_FROZEN_BENCHMARK_PREFIX = "tests/unit/frozen_holdout/"


def _pick_pp_candidate_order(all_programs: list, program_id: str, spec: str = "") -> list:
    """伪程序优化候选排序：spec 精确匹配优先，其余同 ID 条目次之。

    生产实证（2026-12-17）：store 中 10 个不同 spec 的伪程序共享同一
    ``program_id=pp_169fd40b4deb``；旧实现按 ID 取 ``list_all()`` 第一个
    匹配，永远命中 priority 已到 10.0 上限的条目 → priority_delta 被
    clamp 成 no-op → return False → pp_unused 弱点 93 连无效空转。
    修复：优先把调整应用到弱点 spec 指向的那个条目；若其 no-op（如已到
    clamp 上限），继续遍历其余同 ID 条目，任一产出实质变更即采纳。
    """
    matches = [p for p in all_programs if p.get("program_id") == program_id]
    if not matches:
        return []
    preferred: list = []
    if spec:
        spec_l = str(spec).strip().lower()
        preferred = [
            p for p in matches
            if str(p.get("spec", "") or "").strip().lower() == spec_l
        ]
    preferred_ids = {id(p) for p in preferred}
    rest = [p for p in matches if id(p) not in preferred_ids]
    return preferred + rest


# ── P2-8（2026-12-23）：伪程序「玩具 spec」过滤 ──
# 背景：审计实锤 `pp_unused` 弱点被用来反复推 spec 为 "say hi" 的闲置伪程序
# （807 次），每次 priority +1.0 又被 clamp 到 10.0 上限 → 纯 no-op 空转。
_TRIVIAL_PSEUDO_SPEC_RE = re.compile(
    r"^(?:hi|hello|hey|ping|pong|ok|okay|test|testing|"
    r"say\s+(?:hi|hello|ok|test)|test\s*message|"
    r"hello[,!. ]+.*(?:test|message).*|what\s+time\s+is\s+it\??)$",
    re.IGNORECASE,
)


def _is_trivial_pseudo_spec(spec: Any) -> bool:
    """寒暄/连通性测试类 spec——没有真实任务价值，其「未使用」不构成弱点。"""
    s = str(spec or "").strip()
    if not s:
        return True
    return bool(_TRIVIAL_PSEUDO_SPEC_RE.match(s))


def _action_blocklist_hits(action) -> list:
    """返回动作命中的 RSI 红线文件名（basename，小写）。空列表 = 未命中。

    检查 target 与 params.file_path / params.path；红线清单复用
    llm_rsi._SELF_MODIFY_BLOCKLIST 单一真源（懒导入避免模块级循环依赖）。
    """
    from .llm_rsi import _SELF_MODIFY_BLOCKLIST
    from .paired_verification import is_forbidden_self_mod_target
    hits = []
    candidates = [str((action or {}).get("target", "") or "")]
    params = (action or {}).get("params")
    if isinstance(params, dict):
        candidates.append(str(params.get("file_path", "") or ""))
        candidates.append(str(params.get("path", "") or ""))
    for cand in candidates:
        norm = cand.replace("\\", "/").lstrip("./")
        # 目录级保护：冻结基准里的任何文件（含未来新增）都不可被进化动作修改。
        if (
            norm.startswith(_FROZEN_BENCHMARK_PREFIX)
            and "frozen_benchmark" not in hits
        ):
            hits.append("frozen_benchmark")
        base = os.path.basename(norm).strip().lower()
        if base and base in _SELF_MODIFY_BLOCKLIST and base not in hits:
            hits.append(base)
        # 2026-12-23 P0-2：测试文件只读、占位文件名/根目录裸 .py/白名单外路径拦截。
        # 命中后进入本 hits 列表即被 _prefilter_blocklist_actions 执行前丢弃。
        if str(cand).strip().endswith(".py"):
            _bad, _why = is_forbidden_self_mod_target(cand)
            if _bad:
                _tag = f"readonly:{_why}"
                if _tag not in hits:
                    hits.append(_tag)
    return hits


# ── PAW 伪程序模块懒加载缓存（避免线程导入死锁）──
_PP_MODULE_AVAILABLE: Optional[bool] = None
_PP_GET_STORE = None  # type: Any


def _ensure_pseudo_program_import() -> bool:
    """在主线程中预导入 pseudo_program 模块，避免 ThreadPool 内导入死锁。
    Returns True if import succeeded.
    """
    global _PP_MODULE_AVAILABLE, _PP_GET_STORE
    if _PP_MODULE_AVAILABLE is not None:
        return _PP_MODULE_AVAILABLE
    try:
        import sys
        import os as _os
        _src = _os.path.join(
            _os.path.dirname(_os.path.dirname(_os.path.dirname(
                _os.path.abspath(__file__)))), "src",
        )
        if _src not in sys.path:
            sys.path.insert(0, _src)
        from yanzhiti.agents.experience.pseudo_program import get_pseudo_program_store
        _PP_GET_STORE = get_pseudo_program_store
        _PP_MODULE_AVAILABLE = True
        logger.info("PAW pseudo_program 模块预导入成功")
    except Exception as exc:
        _PP_MODULE_AVAILABLE = False
        logger.warning("PAW pseudo_program 模块预导入失败: %s", exc)
    return _PP_MODULE_AVAILABLE


logger = logging.getLogger("yzt.engine.rsi_loop")


def merge_fitness_into_gate(gate: dict[str, Any],
                            judge_results: list[Any]) -> dict[str, Any]:
    """把结构化 FitnessResult 合并进 RegressionGate 判定（step2 承重点）。

    此前真裁决经 evolve() 转字符串逸出，门只看 AST 符号 → gain 恒 0。
    这里让生产消费者第一次读到失败集合差分，并且让 REJECT/new_failures
    **真正翻转 accepted**（不只是塞个 JSON 字段当摆设）。
    """
    fitness = aggregate_fitness_capture(judge_results)
    if fitness is None:
        return gate
    gate["fitness"] = fitness
    # 行为级 gain 与结构级 gain 取更保守者，防止 AST 的 0 掩盖真实退步。
    gate["net_gain"] = min(gate.get("net_gain", 0), fitness["net_gain"])
    if (fitness["new_failures"] or not fitness["ok"]
            or fitness["verdict"] == "REJECT"):
        reason = "; ".join(fitness["reasons"])[:300]
        gate["regressions"].append({
            "file": "",
            "kind": "fitness_new_failure",
            "detail": (f"真fitness verdict={fitness['verdict']} "
                       f"new={len(fitness['new_failures'])} "
                       f"fixed={len(fitness['fixed'])}: {reason}"),
        })
        gate["accepted"] = False
    logger.info(
        "[回归门] 真fitness 上穿: verdict=%s new=%d fixed=%d modes=%s",
        fitness["verdict"], len(fitness["new_failures"]),
        len(fitness["fixed"]), fitness["modes"],
    )
    return gate


def _git_head_sha(root: str) -> str:
    """读取 root 仓库当前 HEAD 的完整 commit SHA（失败返回空串，绝不伪造）。

    2026-12-23 P1-5：ArchiveEntry.code_commit 的真值来源。
    """
    try:
        import subprocess as _sp
        proc = _sp.run(
            ["git", "rev-parse", "HEAD"], cwd=str(root or "."),
            capture_output=True, text=True, timeout=15,
        )
        if proc.returncode == 0:
            return (proc.stdout or "").strip()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[P1-5] git rev-parse HEAD 失败: %s", exc)
    return ""


def _git_paths_clean_vs_head(root: str, files: list[str]) -> bool:
    """这些路径在工作树里是否与 HEAD 无差异（内容已在 HEAD → 无需再提交）。

    用于多采纳同轮落袋时，前一条已把同一文件提交、后一条 commit 因「无新
    差异」返回 commit_failed 的误翻账（P1-5b，2026-12-23）。
    """
    try:
        import subprocess as _sp
        proc = _sp.run(
            ["git", "diff", "--quiet", "HEAD", "--"] + [str(f) for f in (files or [])],
            cwd=str(root), capture_output=True, timeout=15,
        )
        return proc.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _benchmark_score_from_capture(caps: list[Any]) -> float:
    """把本轮 fitness 捕获结果压成 0~1 的基准分（跨档取最保守的通过率）。

    没有捕获结果（本轮未跑机器裁判）返回 0.0 —— 0 表示「未评测」，不是
    「通过率 0」。分母为 0 的条目跳过。
    """
    rates: list[float] = []
    for r in caps or []:
        try:
            total = int(getattr(r, "total_count", 0) or 0)
            if total > 0:
                rates.append(int(getattr(r, "pass_count", 0) or 0) / total)
        except Exception:  # noqa: BLE001
            continue
    return round(min(rates), 4) if rates else 0.0


def _benchmark_total_from_capture(caps: list[Any]) -> int:
    """``_benchmark_score_from_capture`` 那个最小通过率 capture 的**分母**。

    0 = 未评测。同一 score 的分母会随测试集规模变化（fast 档 749→802），
    跨时间不可比 → 存档记下分母，champion 合用门据此判「能不能直接比通过率」。
    """
    best_rate: Optional[float] = None
    best_total = 0
    for r in caps or []:
        try:
            total = int(getattr(r, "total_count", 0) or 0)
            if total <= 0:
                continue
            rate = int(getattr(r, "pass_count", 0) or 0) / total
        except Exception:  # noqa: BLE001
            continue
        if best_rate is None or rate < best_rate:
            best_rate = rate
            best_total = total
    return best_total


def _is_wiring_real_task(task: Any) -> bool:
    """P3-F：识别 wiring 任务（由外部 wiring_worker/人工执行，通用 LLM 执行器不消费）。"""
    if not isinstance(task, dict):
        return False
    return (
        str(task.get("kind") or "") == "wiring"
        or str(task.get("consumer") or "") == "wiring_worker"
        or str(task.get("task_id") or "").startswith("wiring_")
    )


def land_real_task_change(
    *,
    task_id: str,
    title: str,
    files: list[str],
    root: str,
    checkpoint: Any = None,
) -> dict[str, Any]:
    """真实任务 resolved 后的唯一落袋入口（阶段 5）。

    与 ``GitCheckpoint.commit_changes`` 的关系：后者在「暂存区为空」时
    返回 True 却**不产生 commit**（正常跳过语义）。若直接把它的返回值
    当成功，就会出现「验收说落袋了、HEAD 里什么都没有」的假绿。
    所以这里提交前后各取一次 HEAD，只有哈希真的变了才算落袋。

    files 必须显式给出（禁 ``git add -A``），且过滤掉测试文件、路径
    穿越与非现存路径。提交失败或无新 commit 时做**外科回滚**（显式
    files → checkout checkpoint -- files，绝不 reset --hard）。
    """
    result: dict[str, Any] = {
        "status": "not_landed", "files": [], "commit": None, "reason": "",
    }
    clean: list[str] = []
    for raw in dict.fromkeys(files or []):
        rel = str(raw).replace("\\", "/")
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            continue
        base = os.path.basename(rel)
        if base.startswith("test_") or "/test_" in rel:
            continue
        if not os.path.exists(os.path.join(root, rel)):
            continue
        clean.append(rel)
    result["files"] = clean
    if not clean:
        result["status"] = "no_landable_files"
        return result

    def _head() -> Optional[str]:
        try:
            import subprocess
            proc = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=root,
                capture_output=True, text=True, timeout=15,
            )
            if proc.returncode == 0:
                return (proc.stdout or "").strip() or None
        except Exception as exc:  # noqa: BLE001
            logger.warning("[真实任务落袋] 读取 HEAD 失败: %s", exc)
        return None

    if _head() is None:
        result["status"] = "not_a_git_repo"
        return result

    try:
        from .git_checkpoint import GitCheckpoint
        ck = GitCheckpoint(project_root=root)
        ckpt = checkpoint
        if ckpt is None:
            ckpt = ck.create_checkpoint(
                description=f"real_task {task_id}: pre-land", files=clean,
            )
        if ckpt is None:
            result["status"] = "checkpoint_failed"
            return result
        # 关键：create_checkpoint 本身会产生 commit，基线必须在它**之后**取。
        # 实测踩坑：在 checkpoint 前取 HEAD 时，checkpoint commit 会被误判成
        # 「落袋成功」，而 applied commit 根本没产生（commit_changes 因暂存区
        # 空返回 True）——这正是要防的假绿。
        head_before = _head()
        ok = ck.commit_changes(
            checkpoint=ckpt, files=clean,
            description=f"real_task {task_id}: {title}"[:180],
        )
        head_after = _head()
        if not ok or head_after is None or head_after == head_before:
            ck.rollback(ckpt, files=clean)
            result["status"] = "commit_failed"
            result["reason"] = (
                "commit_changes returned False" if not ok
                else "no new HEAD commit (staged diff empty)"
            )
            return result
        result["status"] = "landed"
        result["commit"] = head_after[:12]
        result["head_before"] = head_before[:12]
        logger.info(
            "[真实任务落袋] %s → %s files=%s", task_id, result["commit"], clean,
        )
        return result
    except Exception as exc:  # noqa: BLE001
        result["status"] = "error"
        result["reason"] = str(exc)[:300]
        return result


class RSIPhase(str, Enum):
    """RSI 循环的各阶段。"""

    IDLE = "idle"
    OBSERVING = "observing"
    REFLECTING = "reflecting"
    PROPOSING = "proposing"
    VALIDATING = "validating"
    ADOPTING = "adopting"
    SLEEPING = "sleeping"
    HUMAN_REVIEW = "human_review"
    WAITING_USER = "waiting_user"    # 用户正在聊天，进化本轮暂停让位
    HALTED = "halted"            # 不变量违反后停机


class ThinkingMode(str, Enum):
    """推理模式——HSI thinking-on/off 机制的 YANZHITI 实现。

    HSI 论文核心设计：任务执行时关闭深度推理（节省 token），
    自修改时开启完整推理（保证质量）。

    - THINKING_OFF: 快速、保守（低温度、少 token）——用于观测/采纳/空闲
    - THINKING_ON: 深度、创造（高温度、多 token）——用于反思/提议/验证
    """

    THINKING_OFF = "thinking_off"
    THINKING_ON = "thinking_on"

    @classmethod
    def from_phase(cls, phase: "RSIPhase") -> "ThinkingMode":
        """根据 RSI 阶段推断推理模式。"""
        _ON_PHASES = {RSIPhase.REFLECTING, RSIPhase.PROPOSING, RSIPhase.VALIDATING}
        if phase in _ON_PHASES:
            return cls.THINKING_ON
        return cls.THINKING_OFF

    def get_llm_params(self) -> dict[str, Any]:
        """获取对应推理模式的 LLM 调用参数。"""
        if self == ThinkingMode.THINKING_OFF:
            return {"temperature": 0.1, "max_tokens": 500}
        return {"temperature": 0.4, "max_tokens": 2000}


class RSILoopController:
    """RSI 循环控制器：自主驱动"观测→反思→提议→验证→采纳"循环。

    可作为 EvolutionEngine 的子组件运行，也可独立实例化（传入 engine）。
    """

    #: 导师目标最大活跃轮数——超过此轮数仍未交付则自动过期，
    #: 防止过时目标导致守护进程每轮重复修改同一函数（无效循环）。
    _MENTOR_GOAL_MAX_ROUNDS: int = 60

    def __init__(
        self,
        engine: Optional[Any] = None,
        archive: Optional[EvolutionArchive] = None,
        invariants: Optional[InvariantGuard] = None,
        saturation: Optional[SaturationDetector] = None,
        data_dir: Optional[str] = None,
        max_rounds_per_cycle: int = 10,
        sleep_between_rounds: float = 5.0,
        budget_tokens_per_cycle: int = 50000,
        human_review_every: Optional[int] = None,
        cognitive: Optional[Any] = None,
    ) -> None:
        # 延迟导入避免循环引用
        if engine is not None:
            self.engine = engine
        else:
            from .orchestrator import get_engine
            self.engine = get_engine()

        cfg = engine_config()
        base = data_dir or cfg.data_dir

        self.archive = archive or EvolutionArchive(base)
        self.invariants = invariants or InvariantGuard(base)
        self.saturation = saturation or SaturationDetector()
        self._base_data_dir = str(base)
        # DGM 式全留档案（多候选代码编辑谱系；与 archive 同数据目录）
        self._dgm_archive = DgmArchive(base)
        self._dgm_enabled = os.environ.get("YZT_DGM_MULTI_CANDIDATE", "1").strip().lower() not in (
            "0", "false", "no", "off",
        )

        self.max_rounds = max_rounds_per_cycle
        self.sleep = sleep_between_rounds
        self.budget_tokens = budget_tokens_per_cycle
        # ── RSI 重构 S5-M1/M3：可选可验证奖励 + 成本账（默认 None，纯观测）──
        # 由接入方显式注入；status() 通过 wiring.rsi_status_extras 报告其状态，
        # 不参与采纳决策，不改变主循环行为。
        self._verifiable_reward: Optional[Any] = None
        self._evolution_budget: Optional[Any] = None
        # human_review_every: 优先使用显式传入值，否则从 EngineConfig 读取（单一来源）
        self.human_review_every = (
            human_review_every if human_review_every is not None
            else cfg.rsi_human_review_every
        )
        # 用户聊天期间进化的轮询间隔（秒）：较短，聊天一结束即恢复。
        # 聊天中进化不调 LLM、不改文件，仅短轮询等待。
        self.sleep_when_user_active = float(
            os.environ.get("YZT_RSI_WAIT_USER_POLL", "5.0")
        )

        # 运行状态
        # 预导入 PAW 伪程序模块（避免 ThreadPool 内导入死锁）
        _ensure_pseudo_program_import()
        self._phase: RSIPhase = RSIPhase.IDLE
        self._last_active_phase: RSIPhase = RSIPhase.IDLE
        self._round: int = 0
        self._total_rounds: int = 0
        self._tokens_used: int = 0
        self._running: bool = False
        self._task: Optional[asyncio.Task] = None
        self._halted: bool = False
        self._last_cycle_result: dict[str, Any] = {}
        # 并发保护：daemon 循环与手动 /run-cycle 触发共用 run_cycle，
        # 用非阻塞锁保证同一时刻只有一个循环在执行（防止轮次/checkpoint 竞争）。
        import threading as _threading
        self._cycle_lock: _threading.Lock = _threading.Lock()
        # 因用户聊天而让位暂停的轮询次数（观测进化被聊天挤压多少）
        self._waiting_user_rounds: int = 0

        # ---- 自适应节奏 + 收敛自检（t2/t4）----
        # agent 大改进触发间隔：随采纳/零效动态调（有效→放宽沉淀，零效→收紧催化）。
        try:
            self._agent_refactor_every: int = int(
                getattr(cfg, "source_refactor_every_rounds", 3) or 3
            )
        except Exception:
            self._agent_refactor_every = 3
        # 动态调参上限（防止越调越大导致永不触发）
        self._agent_refactor_every_cap: int = int(
            os.environ.get("YZT_RSI_AGENT_EVERY_CAP", "10")
        )
        # 连续零效轮/连续有效轮计数
        self._zero_effect_streak: int = 0
        self._effective_streak: int = 0
        # 是否已触发过一次收敛自检诊断（避免反复告警刷屏）
        self._selfcheck_claimed: bool = False
        self._last_selfcheck: Optional[dict[str, Any]] = None

        # LLM 适配器（可选）
        self._adapter: Optional[Any] = None
        # 进化动作执行器（可选）
        self._executor: Optional[Any] = None
        # 进化状态存储器（可选）
        self._evo_state: Optional[Any] = None
        # 失败账本（阶段 2，2026-12-07）—— 记录"哪条路走过几次、为什么死的"。
        # 实测事故：导师目标被同一招数（掏空方法体）重复尝试 104 次，
        # 每次都被门 3.13 正确拦下，但系统里查不到任何证据 → 照旧再提。
        # 这个账本提供"连续失败 N 次 → 强制换招"的判据。
        self._failure_ledger: Optional[Any] = None
        try:
            from .failure_ledger import FailureLedger
            from .config import engine_config as _engine_config
            self._failure_ledger = FailureLedger(_engine_config().data_dir)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[FailureLedger] 初始化失败（不影响进化）: %s", exc)
        # 导师目标（可选）
        self._mentor_goal: str = ""
        # 导师目标活跃轮数计数（同一轮多提案只计一次；set_mentor_goal 重置）
        self._mentor_goal_rounds: int = 0
        self._mentor_goal_last_round: int = -1

        # Checkpoint 持久化
        # ── 预初始化 _thinking_mode（_restore_from_checkpoint → _set_phase 会访问）──
        logger.info("[BOOT] RSILoopController: before checkpoint restore")
        self._thinking_mode: ThinkingMode = ThinkingMode.THINKING_OFF
        self._checkpoint = JsonlStore(os.path.join(base, "rsi_checkpoints.jsonl"))
        self._restore_from_checkpoint()
        logger.info("[BOOT] RSILoopController: after checkpoint restore")

        # 弱点冷却机制
        self._weakness_cooldown = WeaknessCooldown(base)

        # AHE 决策可观测性（2026-12-24）：编辑契约结算账本（自评预测 ↔ 机器裁决）。
        # 懒加载；目录跟随 archive 的存储目录（见 _edit_contract_ledger_for_archive），
        # 只读统计供 prompt 回灌与 status() 观测，不参与任何采纳裁决。
        self._edit_contract_ledger: Optional[Any] = None

        # B5: 因果分析器（可选，遵循 no_raise 契约）
        try:
            from .causal_analyzer import CausalAnalyzer
            self._causal_analyzer = CausalAnalyzer(data_dir=base)
        except Exception:
            self._causal_analyzer = None

        # B6: 世界模型（可选，由 orchestrator 注入；此处仅声明占位）
        self._world_model: Optional[Any] = None

        # B7: 内在动机系统（可选，由 orchestrator 注入；此处仅声明占位）
        self._intrinsic_motivation: Optional[Any] = None
        # L2: 元学习循环（可选，由 orchestrator 注入）
        self._meta_learning: Optional[Any] = None
        # L3: 架构搜索循环（可选，由 orchestrator 注入）
        self._architecture_search: Optional[Any] = None
        # 认知升级三件套（可选，由 orchestrator 注入）
        self._functional_evaluator: Optional[Any] = None
        self._semantic_code_generator: Optional[Any] = None
        self._self_goal_system: Optional[Any] = None
        self._cognitive_orchestrator: Optional[Any] = None
        # SPEC-S2-M1: cognitive 参数显式接线（CognitiveUpgrade 门面或 dict）。
        # 遵循 no_raise：注入失败不影响主循环。
        if cognitive is not None:
            try:
                if isinstance(cognitive, dict):
                    self._functional_evaluator = cognitive.get("functional_evaluator")
                    self._semantic_code_generator = cognitive.get("semantic_code_generator")
                    self._self_goal_system = cognitive.get("self_goal_system")
                    self._cognitive_orchestrator = cognitive.get("orchestrator")
                else:
                    self._functional_evaluator = getattr(cognitive, "functional_evaluator", None)
                    self._semantic_code_generator = getattr(cognitive, "semantic_code_generator", None)
                    self._self_goal_system = getattr(cognitive, "self_goal_system", None)
                    self._cognitive_orchestrator = getattr(cognitive, "orchestrator", None)
            except Exception:  # noqa: BLE001
                pass
        # Thinking-on/off 推理模式（HSI 核心机制）——已随 checkpoint 恢复前预初始化
        # Thinking-on/off 推理模式统计（用于验证 thinking-on/off 效果）
        self._thinking_stats: dict[str, dict[str, float]] = {
            "thinking_on": {"tokens": 0.0, "calls": 0.0, "time_ms": 0.0},
            "thinking_off": {"tokens": 0.0, "calls": 0.0, "time_ms": 0.0},
        }

        # ---- RRSI 正则化三组件（P0）----
        # P0-1: 时间退火提案预算——限制每轮提案数量，随轮次退火
        try:
            from .proposal_budget import ProposalBudget, create_budget_from_env
            self._proposal_budget: Optional[ProposalBudget] = create_budget_from_env()
        except Exception:
            self._proposal_budget = None
        # P0-2: 提案剪枝器——在验证前移除低价值提案
        try:
            from .proposal_pruner import ProposalPruner, create_pruner_from_env
            self._proposal_pruner: Optional[ProposalPruner] = create_pruner_from_env()
        except Exception:
            self._proposal_pruner = None
        # P0-3: 失败分类器——精确分类失败类型+映射根因+回流
        try:
            from .failure_classifier import FailureClassifier
            self._failure_classifier: Optional[FailureClassifier] = FailureClassifier(data_dir=base)
        except Exception:
            self._failure_classifier = None

        # ---- P1 递归闭环+主动否决三组件 ----
        # P1-1: 伪改进检测器——检测表面改进和过拟合，验证真实功能提升
        try:
            from .pseudo_improvement_detector import PseudoImprovementDetector
            self._pseudo_detector: Optional[PseudoImprovementDetector] = PseudoImprovementDetector(data_dir=base)
        except Exception:
            self._pseudo_detector = None
        # P1-2: 主动否决门——在Validate阶段检查提案是否触发否决规则
        try:
            from .veto_gate import VetoGate
            self._veto_gate: Optional[VetoGate] = VetoGate(data_dir=base)
        except Exception:
            self._veto_gate = None
        # P1-3: 策略可改写层——将RSI策略参数化为可改写的Policy对象
        try:
            from .policy_rewriter import PolicyRewriter
            self._policy_rewriter: Optional[PolicyRewriter] = PolicyRewriter(data_dir=base)
        except Exception:
            self._policy_rewriter = None

        # ---- P2 Dream-RSI+L3激活三组件 ----
        # P2-1a: 发现树——记录历史进化发现，构建可回溯的发现树结构
        try:
            from .discovery_tree import DiscoveryTree
            self._discovery_tree: Optional[DiscoveryTree] = DiscoveryTree(data_dir=base)
        except Exception:
            self._discovery_tree = None
        # P2-1b: 回放模拟器——利用历史发现树低成本评估新提案
        try:
            from .replay_simulator import ReplaySimulator
            self._replay_simulator: Optional[ReplaySimulator] = ReplaySimulator(
                discovery_tree=self._discovery_tree, data_dir=base,
            )
        except Exception:
            self._replay_simulator = None
        # P2-3: 探索策略多样性——确保RSI探索不陷入局部最优
        try:
            from .exploration_diversity import ExplorationDiversity
            self._exploration_diversity: Optional[ExplorationDiversity] = ExplorationDiversity(data_dir=base)
        except Exception:
            self._exploration_diversity = None

        # ---- GUARD 式防退化回归门（2026-12-13 论文学习落地）----
        # GUARD (arXiv:2611.23476)：执行前逐文件快照、执行后逐项对比，
        # 新引入退步 → 拒绝 + 外科回滚 + 拒绝留档。论文消融：去掉门控
        # 准确率 -10.35pp，门控是防退化主承重墙。
        # 修复死链：旧 BenchmarkGate 从未接入生产采纳路径（无消费者）。
        try:
            from .regression_gate import RegressionGate
            self._regression_gate: Optional[Any] = RegressionGate(data_dir=base)
        except Exception:
            self._regression_gate = None
        self._reg_gate_pre: Optional[dict] = None       # 执行前逐文件结构快照
        self._reg_gate_files: list[str] = []            # 快照覆盖的目标文件
        self._reg_gate_checkpoint: Any = None           # 执行前 GitCheckpoint

        # ---- AIDE² UCB1 策略老虎机（2026-12-13 论文学习落地）----
        # AIDE² (arXiv:2609.26457)：UCB1 在「保守小改/大幅重写/组合已有」
        # 策略类之间分配尝试次数，避免固定策略把搜索困死在单一分支。
        # reward 口径 = 真实采纳且有实质产出（账面诚实性修正后）。
        try:
            from .strategy_bandit import StrategyBandit
            self._strategy_bandit: Optional[Any] = StrategyBandit(data_dir=base)
        except Exception:
            self._strategy_bandit = None

        logger.info("[BOOT] RSILoopController.__init__ 完成")

    def attach_evolution_guards(self, verifiable_reward: Any = None, evolution_budget: Any = None) -> None:
        """注入可选的可验证奖励 / 成本账（S5-M1/M3）。默认不注入 → 行为不变。"""
        if verifiable_reward is not None:
            self._verifiable_reward = verifiable_reward
        if evolution_budget is not None:
            self._evolution_budget = evolution_budget

    # ---------- 属性 ----------

    def _set_phase(self, new_phase: RSIPhase, *, track_active: bool = True) -> None:
        """切换阶段并发射 phase_change 事件。

        Args:
            new_phase: 目标阶段
            track_active: 是否同步更新 _last_active_phase。
                SLEEPING 等过渡阶段设为 False，保留上一个活跃阶段记录。
        """
        old_phase = self._phase
        self._phase = new_phase
        # ── Thinking-on/off 自动切换 ──
        # 根据新阶段自动切换推理模式：反思/提议/验证→ON，其余→OFF
        new_thinking = ThinkingMode.from_phase(new_phase)
        if new_thinking != self._thinking_mode:
            self._thinking_mode = new_thinking
            logger.debug(
                "Thinking模式切换: %s→%s (phase=%s)",
                self._thinking_mode.value if old_phase else "init",
                new_thinking.value,
                new_phase.value,
            )
        if track_active:
            self._last_active_phase = new_phase
        emit(
            RSIEventType.PHASE_CHANGE,
            round=self._total_rounds,
            old_phase=old_phase.value,
            new_phase=new_phase.value,
        )
        # ── LM 状态快照日志 ──
        # 每次阶段切换时记录 LM 端点状态，便于诊断推理型模型卡住/断连问题
        self._log_lm_status(new_phase.value)

    @property
    def phase(self) -> RSIPhase:
        return self._phase

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_halted(self) -> bool:
        return self._halted

    @property
    def total_rounds(self) -> int:
        return self._total_rounds

    @property
    def tokens_used(self) -> int:
        return self._tokens_used

    def set_adapter(self, adapter: Any) -> None:
        """注入 LLM 适配器，把反思/提议/验证升级为 LLM 驱动。

        参数：
            adapter: LlmRsiAdapter 实例或任何具有 reflect/propose/validate 方法的对象
        """
        self._adapter = adapter
        logger.info("RSI 循环已注入 LLM 适配器")

    def set_executor(self, executor: Any) -> None:
        """注入进化动作执行器，让采纳的候选产生实际效果。

        参数：
            executor: EvolutionExecutor 实例或任何具有 execute 方法的问题
        """
        self._executor = executor
        logger.info("RSI 循环已注入进化执行器")

    def set_evo_state(self, evo_state: Any) -> None:
        """注入进化状态存储器，让进化动作的效果可在下一轮观测中被看到。

        参数：
            evo_state: EvolutionStateStore 实例
        """
        self._evo_state = evo_state
        logger.info("RSI 循环已注入进化状态存储器")

    def set_mentor_goal(self, goal: str) -> None:
        """注入导师目标，引导 RSI 进化方向。

        导师目标会被注入到观测数据中，并在 LLM prompt 中作为指引出现，
        让 RSI 的反思和进化方向与导师目标对齐。

        参数：
            goal: 导师指定的进化目标，如"改进RSI自身的代码质量扫描能力"
        """
        self._mentor_goal = goal
        self._mentor_goal_rounds = 0
        self._mentor_goal_last_round = -1
        if self._adapter is not None and hasattr(self._adapter, "mentor_goal"):
            self._adapter.mentor_goal = goal
        logger.info("RSI 导师目标已设置: %s", goal)

    def _clear_mentor_goal(self, reason: str) -> None:
        """清除导师目标（内存 + 磁盘 + adapter），并记录原因。

        交付清除和过期清除共用此方法，确保三处状态（loop 内存、
        adapter.mentor_goal、mentor_goal.json 磁盘文件）一致同步，
        防止守护进程重启后从磁盘重读已过时目标再次注入。
        """
        goal = self._mentor_goal or ""
        if not goal:
            return
        logger.info("[导师目标清除] %s: %s", reason, goal[:80])
        self._mentor_goal = ""
        self._mentor_goal_rounds = 0
        self._mentor_goal_last_round = -1
        if self._adapter is not None and hasattr(self._adapter, "mentor_goal"):
            self._adapter.mentor_goal = ""
        # 同步磁盘 mentor_goal.json：标记完成，防止守护进程重启后重注入
        try:
            import json as _json
            import time as _time
            _cfg = engine_config()
            _mg_path = os.path.join(_cfg.data_dir, "mentor_goal.json")
            if os.path.exists(_mg_path):
                with open(_mg_path, "r", encoding="utf-8") as _mf:
                    _data = _json.load(_mf) or {}
                _data["goal"] = ""
                _data["completed"] = True
                _data["completed_at"] = _time.strftime("%Y-%m-%dT%H:%M:%S")
                _data["completed_goal"] = goal[:200]
                _data["completion_reason"] = reason
                with open(_mg_path, "w", encoding="utf-8") as _mf:
                    _json.dump(_data, _mf, ensure_ascii=False, indent=2)
                logger.info("[导师目标清除] mentor_goal.json 已标记完成")
        except Exception as exc:
            logger.warning("[导师目标清除] 更新 mentor_goal.json 失败(不影响运行): %s", exc)

    def _enforce_mentor_deletion_goal(
        self,
        executed: list,
        mentor_goal: str,
    ) -> list:
        """导师「删除类目标」执行后硬门：删除没真正发生就判失败并回滚。

        事故（fd7b6f1d，2026-12-04 12:23）：导师明确要求「真正删除
        ``json_parser.py::_try_llm_repair_layer``（含 def 与方法体）」，
        执行器把方法体掏空成 ``return None`` 就提交 —— 符号还在，
        能力已移除，测试全绿、门禁全过。

        此前只有**交付时**校验（``_mentor_deletion_verified``，事后才发现
        符号还在、目标不清除），**执行前/执行后没有硬拦**，于是掏空照样
        落进 git 历史（提交信息还宣称"零复杂度增加的删除方案"）。

        本方法在「执行完、提交前」硬校验：
        - 删除类目标且符号仍存在（含被掏空）→ 该动作判失败，
          结果串带「失败/被拒绝」标记（下游的 ``_has_substantive_action``
          与失败记账都会认），并用 git checkpoint 外科式回滚该文件。

        Args:
            executed: 执行器返回的动作列表（会被就地修改 result）。
            mentor_goal: 导师目标文本。

        Returns:
            过滤后的动作列表（未达标的删除类动作被剔除）。
        """
        if not mentor_goal or not executed:
            return executed
        # 只有"删除类"目标才需要硬门
        _delete_kw = ("删除", "移除", "死代码", "符号已不存在")
        if not any(kw in mentor_goal for kw in _delete_kw):
            return executed

        # 逐个动作校验：目标文件里被要求删除的符号是否真的消失了
        from .dead_code_guard import _mentor_symbols_to_delete
        import re as _re
        import os as _os

        wanted = _mentor_symbols_to_delete(mentor_goal)
        if not wanted:
            return executed

        kept: list = []
        for action in executed:
            target = str(getattr(action, "target", "") or "")
            if not target.endswith(".py"):
                kept.append(action)
                continue
            # 该动作是否涉及"要求删除的符号所在文件"
            involved = [
                sym for rel, sym in wanted
                if _os.path.basename(target) == _os.path.basename(rel)
            ]
            if not involved:
                kept.append(action)
                continue
            # 校验符号是否已从磁盘消失
            _repo_root = os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))
            ))
            full = target if os.path.isabs(target) else os.path.join(
                _repo_root, target
            )
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    content = fh.read()
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[导师删除硬门] 无法读取 %s 以校验删除: %s", target, exc,
                )
                kept.append(action)
                continue
            still_there = [
                sym for sym in involved
                if _re.search(r"def\s+" + _re.escape(sym) + r"\s*\(", content)
            ]
            if not still_there:
                logger.info(
                    "[导师删除硬门] %s: 符号 %s 已真正删除，目标达成",
                    target, involved,
                )
                kept.append(action)
                continue
            # 未达成 → 判失败 + 回滚该文件
            logger.error(
                "[导师删除硬门] %s: 要求删除的符号 %s 仍存在"
                "（疑似只掏空方法体而非真删除）→ 本次变更判失败并回滚",
                target, still_there,
            )
            self._rollback_executed_change(target)
            try:
                action.result = (
                    f"导师删除目标未达成: 符号 {still_there} 仍存在于 {target}"
                    "（掏空方法体不等于删除）→ 本次变更已回滚"
                )
            except Exception:  # noqa: BLE001
                pass
            # 不加入 kept —— 该动作不进落地账
        return kept

    def _rollback_executed_change(self, target: str) -> None:
        """把本次进化对 target 的改动外科式回滚（不动其他文件）。

        仓库根推导与 ``dead_code_guard`` 保持一致：``__file__`` 上两级
        （``auto_evolve/engine/rsi_loop.py`` → 仓库根）。
        """
        try:
            from .git_checkpoint import GitCheckpoint
            _repo_root = os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))
            ))
            _ck = GitCheckpoint(project_root=_repo_root)
            _cp = _ck.create_checkpoint(
                description="mentor-deletion-hardgate-rollback",
                files=[target],
            )
            # 修复 CheckpointInfo.rollback：回滚必须走 manager _ck，
            # _cp 只是数据快照（旧代码 getattr 保护使其永远静默跳过回滚）。
            if _cp is not None:
                _ck.rollback(_cp, files=[target])
        except Exception as exc:  # noqa: BLE001
            logger.warning("[导师删除硬门] 回滚 %s 失败: %s", target, exc)

    def _check_mentor_goal_delivered(
        self, evolution_actions: list[dict[str, Any]], round_num: int = 0,
    ) -> None:
        """检测导师目标是否已交付或过期，是则清除。

        背景（2026-11-14）：mentor_goal.json 一旦写入就永不更新——即使
        目标函数早已从"空壳"变为有真实逻辑，守护进程重启后仍重读同一
        目标、每轮重复修改同一函数（_refresh_oauth2_token 被改 6+ 次，
        5 个 applied commit）。根因：导师目标无完成检测/清除机制。

        两层清除策略：
        1. 交付检测：导师目标指向的 target 文件被成功修改（result 无
           失败标记）→ 视为目标已交付，立即清除。
        2. 过期清除：目标活跃超过 _MENTOR_GOAL_MAX_ROUNDS 轮仍未交付
           → 自动过期清除（兜底，防目标过时导致无限循环）。

        参数：
            evolution_actions: 本轮已执行的进化动作列表，每项含
                action/target/result 字段（与 [落地观测] 记录格式一致）
            round_num: 当前轮次号（同一轮多提案只计数一次）
        """
        goal = self._mentor_goal or ""
        if not goal:
            return
        # ── 轮次计数（同一轮多提案只计一次）──
        if self._mentor_goal_last_round != round_num:
            self._mentor_goal_last_round = round_num
            self._mentor_goal_rounds += 1
        # ── 过期清除（兜底）──
        if self._mentor_goal_rounds >= self._MENTOR_GOAL_MAX_ROUNDS:
            self._clear_mentor_goal(
                f"目标活跃达到{self._MENTOR_GOAL_MAX_ROUNDS}轮未交付，自动过期"
            )
            return
        # ── 交付检测 ──
        if not evolution_actions:
            return
        from .llm_rsi import _extract_mentor_target
        mg_target = _extract_mentor_target(goal)
        _SOURCE_MOD_ACTIONS = frozenset({
            "improve_own_code", "modify_source", "modify_source_diff",
        })
        delivered = False
        for a in evolution_actions:
            if not isinstance(a, dict):
                continue
            result_str = str(a.get("result", ""))
            # 失败动作不算交付（含门禁拦截/回归保护拒绝）
            if any(kw in result_str for kw in ("失败", "被拒绝", "拦截")) \
                    or "error" in result_str.lower():
                continue
            a_target = a.get("target", "")
            a_action = a.get("action", "")
            if mg_target != "rsi_self":
                # 目标指向具体文件：动作 target 匹配即交付
                if a_target == mg_target:
                    delivered = True
                    break
            else:
                # 目标无具体文件（rsi_self）：源码修改动作成功即交付
                if a_action in _SOURCE_MOD_ACTIONS:
                    delivered = True
                    break
        if delivered:
            _verified, _note = _mentor_deletion_verified(goal, mg_target)
            if not _verified:
                logger.warning(
                    "[导师目标交付] 删除类目标未真正达成，保持目标活跃: %s", _note,
                )
                return
            if _note:
                logger.info("[导师目标交付] 删除验证通过: %s", _note)
            self._clear_mentor_goal("目标文件已成功修改，目标已交付")

    def _log_lm_status(self, phase: str) -> None:
        """记录 LM 端点状态快照（每个阶段切换时调用）。

        从 adapter → client 逐层获取状态，便于诊断推理型模型卡住/断连问题。
        """
        try:
            client = None
            if self._adapter is not None:
                client = getattr(self._adapter, "_client", None)
                if client is None:
                    client = getattr(self._adapter, "client", None)
                if client is None:
                    client = getattr(self._adapter, "llm", None)
            if client is not None and hasattr(client, "get_status"):
                status = client.get_status()
                logger.info(
                    "LM 状态 [%s]: healthy=%s generating=%s elapsed=%.0fs "
                    "stalled=%.0fs chunks=%d tokens≈%d "
                    "req=%d ok=%d fail=%d (model=%s)",
                    phase,
                    status.get("is_healthy", "?"),
                    status.get("is_generating", "?"),
                    status.get("elapsed_s", 0),
                    status.get("stalled_s", 0),
                    status.get("chunks_received", 0),
                    status.get("tokens_received", 0),
                    status.get("total_requests", 0),
                    status.get("total_successes", 0),
                    status.get("total_failures", 0),
                    status.get("model", "?"),
                )
                # stalled 警告：如果 LM 正在生成且 stalled 超过 120s
                if status.get("is_generating") and status.get("stalled_s", 0) > 120:
                    logger.warning(
                        "LM 可能 stalled: %.0fs 无新 chunk (phase=%s model=%s)",
                        status.get("stalled_s", 0), phase, status.get("model", "?"),
                    )
            elif self._adapter is not None:
                logger.debug("LM 状态 [%s]: adapter 存在但无 get_status 方法", phase)
            else:
                logger.debug("LM 状态 [%s]: 无 adapter（规则模式）", phase)
        except Exception:
            # 状态日志不应影响主流程
            pass

    @property
    def tokens_used(self) -> int:
        return self._tokens_used

    # ---------- Checkpoint 持久化 ----------

    def _save_checkpoint(self) -> None:
        """保存当前状态到 checkpoint。

        精简序列化：只存 last_cycle_result 的摘要字段，不存完整 observations/
        proposals/weakness —— 后者每轮可达数十 KB，438 轮积累后 rsi_checkpoints.jsonl
        膨胀到 70MB 触发 _too_large() 导致 _restore_from_checkpoint 拿到空列表、
        每次重启从 round 0 开始。完整数据已在 evolution_archive.jsonl 中留存。
        """
        lcr = self._last_cycle_result or {}
        # 提取摘要：只存计数和阶段结果，不存完整观测/提案
        lcr_summary = {
            "round": lcr.get("round", self._round),
            "phase": lcr.get("phase", ""),
            "adopted": lcr.get("adopted", 0),
            "rejected": lcr.get("rejected", 0),
            "observations_count": len(lcr.get("observations", [])),
            "proposals_count": len(lcr.get("proposals", [])),
            "weaknesses_count": len(lcr.get("weaknesses", [])),
            "error": lcr.get("error"),
            "ts": lcr.get("ts", ""),
        }
        state = {
            "phase": self._phase.value,
            "round": self._round,
            "total_rounds": self._total_rounds,
            "tokens_used": self._tokens_used,
            "halted": self._halted,
            "last_cycle_summary": lcr_summary,
            "ts": utc_now_iso(),
        }
        self._checkpoint.append(state)

    def _restore_from_checkpoint(self) -> None:
        """从最近一次 checkpoint 恢复状态。

        包含超限文件紧急恢复：当 rsi_checkpoints.jsonl 超过 64MB 强制阈值
        导致 load() 跳过加载时，先调用 force_compact() 压缩文件，
        再重新加载，避免每次重启从 round 0 开始丢失全部进化进度。
        """
        try:
            all_ckpts = self._checkpoint.all()
            if not all_ckpts:
                # ── 超限紧急恢复 ──
                # all() 返回空有两种可能：1) 文件不存在/空；2) 文件超 _MAX_FILE_BYTES。
                # 对情况2，force_compact() 可将 72MB 文件压缩到 <1MB，恢复可读性。
                if self._checkpoint._too_large():
                    logger.warning(
                        "RSI checkpoint 文件超限 (%s)，尝试强制滚动清理恢复可读性",
                        self._checkpoint.path,
                    )
                    if self._checkpoint.force_compact():
                        # 清理成功，重新加载
                        all_ckpts = self._checkpoint.all()
                        if all_ckpts:
                            logger.info(
                                "RSI checkpoint 强制清理成功，恢复 %d 条记录",
                                len(all_ckpts),
                            )
                if not all_ckpts:
                    return
            last = all_ckpts[-1]
            self._round = last.get("round", 0)
            self._total_rounds = last.get("total_rounds", 0)
            self._tokens_used = last.get("tokens_used", 0)
            self._halted = last.get("halted", False)
            self._last_cycle_result = last.get("last_cycle_summary", last.get("last_cycle_result", {}))
            if self._halted:
                self._set_phase(RSIPhase.HALTED)
                logger.warning(
                    "RSI 从 checkpoint 恢复：检测到上次因不变量违反停机 (已完成 %d 轮)",
                    self._total_rounds,
                )
            else:
                self._set_phase(RSIPhase.IDLE)
                logger.info(
                    "RSI 从 checkpoint 恢复：已完成 %d 轮，准备继续",
                    self._total_rounds,
                )
        except Exception as exc:
            logger.warning("Checkpoint 恢复失败，从零开始: %s", exc)

    # ---------- 异步模式（7×24 运行）----------

    async def start(self) -> None:
        """启动 RSI 循环（后台异步任务）。"""
        if self._running:
            logger.warning("RSI 循环已在运行中")
            return
        if self._halted:
            logger.error("RSI 循环已因不变量违反停机，需手动恢复后才能启动")
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        """停止 RSI 循环。"""
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        """异步主循环。"""
        logger.info("RSI 循环启动")
        emit(RSIEventType.STARTED, round=self._total_rounds)
        try:
            while self._running:
                # ---- 用户聊天时优雅暂停 ----
                # 同进程内若有活跃聊天会话，进化本轮不打 LLM、不改文件、不打
                # checkpoint，仅短轮询等待聊天结束再恢复。避免进化靠满 LLM 拖慢聊天。
                from .llm_rsi import ChatActivity  # 局部 import 防循环引用
                if ChatActivity.active():
                    if self._phase != RSIPhase.WAITING_USER:
                        self._set_phase(RSIPhase.WAITING_USER)
                        logger.info(
                            "检测到用户聊天 (%d 会话)，RSI 暂停本轮让位",
                            ChatActivity.count(),
                        )
                    self._waiting_user_rounds += 1
                    await asyncio.sleep(self.sleep_when_user_active)
                    continue

                # 人工审查门禁
                if (
                    self._total_rounds > 0
                    and self._total_rounds % self.human_review_every == 0
                ):
                    self._set_phase(RSIPhase.HUMAN_REVIEW)
                    emit(
                        RSIEventType.HUMAN_REVIEW,
                        round=self._total_rounds,
                        reason="periodic_review",
                        review_every=self.human_review_every,
                    )
                    logger.info(
                        "RSI 循环暂停，等待人工审查 (已运行 %d 轮)",
                        self._total_rounds,
                    )
                    await self._wait_for_human_review()

                # 预算检查
                if self._tokens_used >= self.budget_tokens:
                    self._set_phase(RSIPhase.SLEEPING, track_active=False)
                    emit(
                        RSIEventType.BUDGET_WARNING,
                        round=self._total_rounds,
                        tokens_used=self._tokens_used,
                        budget=self.budget_tokens,
                    )
                    logger.warning("RSI 循环预算耗尽 (%d tokens)，进入休眠", self._tokens_used)
                    await asyncio.sleep(self.sleep * 10)
                    self._tokens_used = 0  # 重置预算

                try:
                    await self._async_run_cycle()
                except Exception as exc:
                    logger.error("RSI 循环异常: %s", exc, exc_info=True)
                    self._set_phase(RSIPhase.SLEEPING, track_active=False)
                    await asyncio.sleep(self.sleep * 5)

                # 轮间休眠
                self._set_phase(RSIPhase.SLEEPING, track_active=False)
                await asyncio.sleep(self.sleep)

        except asyncio.CancelledError:
            logger.info("RSI 循环被取消")
        finally:
            self._running = False
            self._set_phase(RSIPhase.IDLE)
            self._save_checkpoint()
            emit(RSIEventType.STOPPED, round=self._total_rounds)
            logger.info("RSI 循环停止 (共运行 %d 轮)", self._total_rounds)

    async def _async_run_cycle(self) -> None:
        """异步执行一轮 RSI 循环 + 主动自训练。

        使用 asyncio.to_thread 在后台线程中执行同步的 run_cycle，
        避免 LLM 调用阻塞事件循环。
        """
        await asyncio.to_thread(self.run_cycle)
        # 每轮 RSI 后自动跑一轮主动自训练（EnvHarness 式）：出题→沙箱真练→
        # 回灌技能库。由引擎 practice_executor / practice_enabled 控制开关。
        try:
            await asyncio.to_thread(self.engine.run_practice_cycle)
        except Exception as exc:  # noqa: BLE001
            logger.warning("主动自训练异常（不影响 RSI 主循环）: %s", exc)

        # 冷却 tick 已移入 run_cycle()（生产守护直接走该路径），此处不再重复。

    async def _wait_for_human_review(self) -> None:
        """等待人工审查恢复信号。

        通过 flag 文件机制：创建 flag 文件 → 等待其被删除。
        F2: 超时自动拒绝 — 超过 confirm_auto_approve_timeout 秒后自动放行
        （人工审查门禁不阻止 RSI 循环，超时后继续运行并记录 timeout 决策）。
        """
        import os as _os
        import time as _time
        review_flag = _os.environ.get(
            "YZT_RSI_REVIEW_FLAG",
            _os.path.join(
                _os.path.dirname(__file__), "data", "rsi_review_pending.flag"
            ),
        )
        # 创建 flag 文件
        _os.makedirs(_os.path.dirname(review_flag), exist_ok=True)
        with open(review_flag, "w") as f:
            f.write(f"pending_review_at_{utc_now_iso()}\n")

        # F2: 超时自动拒绝（默认 60s，超时后记录 timeout 并继续循环）
        try:
            cfg = engine_config()
            timeout = cfg.confirm_auto_approve_timeout
        except Exception:
            timeout = 60
        start = _time.monotonic()
        # 等待 flag 文件被删除（人工审查完成后删除）
        while _os.path.exists(review_flag) and self._running:
            elapsed = _time.monotonic() - start
            if elapsed >= timeout:
                logger.warning(
                    "人工审查超时 (%ds)，自动继续 RSI 循环", timeout,
                )
                # 记录超时决策到 IntentGuard
                try:
                    self.engine.intent_guard.record_decision(
                        tool_name="rsi_human_review",
                        decision="timeout",
                        comment=f"auto-continue after {timeout}s timeout",
                    )
                except Exception:
                    pass
                # 删除 flag 文件以解除阻塞
                try:
                    _os.remove(review_flag)
                except OSError:
                    pass
                break
            await asyncio.sleep(10)

    # ---------- 同步模式（测试 / 外部调度）----------

    def run_cycle(self) -> dict[str, Any]:
        """执行一轮完整的 RSI 循环（同步），返回本轮结果。

        这是 RSI 的核心方法，包含五个阶段：
        1. Observe：从反馈和错误中收集信号
        2. Reflect：分析弱点
        3. Propose：生成改进候选
        4. Validate：验证候选
        5. Adopt：采纳通过的候选

        每轮结束后自动检查不变量并保存 checkpoint。

        并发保护：daemon 循环（_run_loop）与手动 /run-cycle 触发共用
        本方法。用非阻塞锁保证同一时刻只有一个循环在执行，重复触发
        （如 daemon 运行中又手动单轮）直接返回 skipped，避免轮次计数、
        相位与 checkpoint 相互竞争。
        """
        if self._halted:
            logger.warning("RSI 已停机，跳过本轮")
            return {"skipped": True, "reason": "halted"}
        if not self._cycle_lock.acquire(blocking=False):
            logger.warning("RSI 已有循环在执行，跳过本次触发")
            return {"skipped": True, "reason": "cycle_in_progress"}
        # ── 文章「试得起」门槛：成本熔断（S5-M3，可选注入，默认直通）──
        # 仅当调用方通过 attach_evolution_guards() 注入 evolution_budget 时生效。
        # 未注入时行为与改造前完全一致（_evolution_budget is None → 直接跑）。
        budget = getattr(self, "_evolution_budget", None)
        if budget is not None:
            try:
                if budget.is_exhausted():
                    logger.warning("[成本闸] 预算耗尽，跳过本轮 (used=%s/%s)",
                                   getattr(budget, "tokens_used", "?"),
                                   getattr(budget, "max_tokens", "?"))
                    self._cycle_lock.release()
                    return {"skipped": True, "reason": "budget_exhausted"}
            except Exception:  # noqa: BLE001 — 成本闸异常不得中断主循环
                pass
        # 记账起点：记录 adapter 累计 token，用于后置差分
        _tokens_before = self._adapter_token_total()
        try:
            result = self._run_cycle_locked()
            return result
        finally:
            # 后置记账：把本轮真实消耗写入 EvolutionBudget（no_raise）
            if budget is not None:
                try:
                    from .cost_budget import CostRecord
                    _tokens_after = self._adapter_token_total()
                    delta = max(0, _tokens_after - _tokens_before)
                    budget.record(CostRecord(
                        tokens_in=delta, tokens_out=0,
                        time_ms=0.0, verify_cost=0.0,
                    ))
                except Exception:  # noqa: BLE001
                    pass
            self._cycle_lock.release()

    def _adapter_token_total(self) -> int:
        """读取 adapter 累计 token（输入+输出），供成本账差分。无 adapter 返回 0。"""
        try:
            adapter = getattr(self, "_adapter", None)
            if adapter is None:
                return 0
            summary = adapter.summary() if hasattr(adapter, "summary") else {}
            return int(summary.get("total_tokens_in", 0) or 0) + int(summary.get("total_tokens_out", 0) or 0)
        except Exception:  # noqa: BLE001
            return 0

    def _run_cycle_locked(self) -> dict[str, Any]:
        """run_cycle 主体（须持有 _cycle_lock，仅由 run_cycle 调用）。"""
        if self._halted:
            logger.warning("RSI 已停机，跳过本轮")
            return {"skipped": True, "reason": "halted"}

        # 每轮递减弱点冷却计数。必须放在生产调用路径 run_cycle() 内：
        # 守护进程直接调 engine.run_rsi_cycle() -> run_cycle()，从不进入
        # _run_loop()/_async_run_cycle()，原先写在后者的 tick() 是死代码，
        # 导致 cooldown_remaining 永远停在 10，全部弱点被永久过滤（实测）。
        # 放在轮首而非轮尾：即使本轮后续异常，冷却仍按「轮数」正常到期。
        if self._weakness_cooldown is not None:
            self._weakness_cooldown.tick()

        # 硬保护：Executor 缺失时提示（不阻止运行，规则模式仍有观测价值）
        if self._executor is None and self._round == 0:
            logger.warning("RSI running without EvolutionExecutor — no code changes will be applied")
            logger.critical("Consider using start_rsi.py --daemon for full injection (adapter + executor + evo_state)")

        self._round += 1
        self._total_rounds += 1
        round_num = self._total_rounds
        logger.info("RSI 循环第 %d 轮开始", round_num)

        result: dict[str, Any] = {
            "round": round_num,
            "phase": "",
            "observations": [],
            "weaknesses": [],
            "proposals": [],
            "validated": [],
            "adopted": [],
            "invariant_violations": [],
            "evolution_actions": [],
            "improvement_score": 0.0,
            "ts": utc_now_iso(),
        }

        # Frontend Foundry：放在 try 之前，确保 real_task 等提前分支也不会
        # 绕过前端自进化触发（2026-12-25 实测：real_task 连续占满队列时
        # 前端重构被饿死半小时）。
        try:
            fe_result = self._maybe_trigger_frontend_foundry(round_num)
            if fe_result:
                result["frontend_foundry"] = fe_result
        except Exception as exc:
            logger.warning("Frontend Foundry 触发异常 (round=%d): %s", round_num, exc)

        # P4-B：每轮消费有限的 pending wiring 任务（默认最多 1 条，内部锁 + 异常隔离，
        # 不与主循环/后台 foundry 线程并发抢写；失败自动回滚并保持 wiring_pending）。
        try:
            from . import wiring_executor as _wiring_executor
            if _wiring_executor.enabled():
                we_result = _wiring_executor.run_pending()
                if we_result.get("count"):
                    result["wiring_executor"] = we_result
        except Exception as exc:  # noqa: BLE001
            logger.warning("Wiring Executor 触发异常 (round=%d): %s", round_num, exc)

        # P4-D：每 N 轮（默认 50，YZT_SKILL_MEMORY_DRIFT_EVERY 覆盖）触发环境指纹漂移重验证。
        # 默认后台线程非阻塞、异常隔离；有 busy 标志防重入，不改变主循环语义。
        try:
            drift_result = self._maybe_trigger_drift_revalidation(round_num)
            if drift_result:
                result["drift_revalidation"] = drift_result
        except Exception as exc:  # noqa: BLE001
            logger.warning("Drift Revalidation 触发异常 (round=%d): %s", round_num, exc)

        # P0.5：每 N 轮（默认 10，YZT_SELF_AUDIT_EVERY 覆盖）跑二阶自审：
        # 只读扫描 + 写元发现账本 + 生成待人工审批的元提案；下一轮反思自动注入元发现。
        try:
            sa_result = self._maybe_trigger_self_audit(round_num)
            if sa_result:
                result["self_audit"] = sa_result
        except Exception as exc:  # noqa: BLE001
            logger.warning("SelfAudit 触发异常 (round=%d): %s", round_num, exc)

        try:
            # ── 最小真实闭环：真实任务特权分支（阶段 1）──
            # 真实任务必须绕过 _reflect/_compress_observations：后者的字段白名单
            # 不含 acceptance_test/task_id，塞进 observation 会被静默丢弃。
            # 队列空 / 读取失败时回落原合成遥测路径，原循环缩进不动。
            _real_task = None
            try:
                _real_task = RealTaskQueue.next_pending()
            except Exception as _rt_exc:  # noqa: BLE001
                logger.warning("[真实任务] 队列读取失败，回落合成遥测: %s", _rt_exc)
            # P3-F：wiring 任务只交给外部 wiring_worker/人工执行，通用 LLM 改码
            # 执行器绝不消费（防御性兜底：eligible_pending 已排除 wiring；这里也
            # 不 mark_in_progress、不写 attempts，保留 pending 供 worker 检出）。
            if _real_task and _is_wiring_real_task(_real_task):
                logger.warning(
                    "[真实任务] 跳过 wiring 任务交由外部 wiring worker: %s（awaiting_external_executor）",
                    _real_task.get("task_id"),
                )
                result["wiring_deferred"] = {
                    "task_id": str(_real_task.get("task_id") or ""),
                    "consumer": "wiring_worker",
                    "awaiting_external_executor": True,
                }
                _real_task = None
            # F001/F002：派单门禁（默认 advisory 只记录判定；YZT_DISPATCH_GATE_MODE=enforce
            # 才真正阻断）。只做白名单 + 同通道跨任务重叠，不检查工作树，避免脏树误伤。
            if _real_task:
                try:
                    from .task_dispatch_gate import daemon_dispatch_check
                    _dispatch_gate = daemon_dispatch_check(_real_task)
                    result["dispatch_gate"] = _dispatch_gate
                    if _dispatch_gate.get("blocked"):
                        logger.warning(
                            "[派单门禁] enforce 模式阻断 %s: %s",
                            _real_task.get("task_id"),
                            "; ".join(_dispatch_gate.get("errors") or []),
                        )
                        _real_task = None
                except Exception as _dg_exc:  # noqa: BLE001
                    logger.warning("[派单门禁] 调用异常按放行处理: %s", _dg_exc)
            if _real_task and _real_task.get("whitelist_ok") is True:
                RealTaskQueue.mark_in_progress(str(_real_task["task_id"]))
                # ── 阶段5: 执行前建 checkpoint（作用域=任务目标文件）──
                # create_checkpoint 自身会产生 commit；必须在源码改动之前
                # 建好，否则它会把待提交改动收走，applied commit 永远不产生。
                # 环境变量可覆盖 root，供验收把 checkpoint/回滚隔离到临时仓库。
                _land_root = os.environ.get("YZT_REAL_TASK_PROJECT_ROOT") or (
                    os.path.dirname(os.path.dirname(
                        os.path.dirname(os.path.abspath(__file__))))
                )
                # P0-2：测试文件只读，checkpoint/回滚作用域只含非测试源码 .py
                _land_targets = [
                    str(f).replace("\\", "/") for f in (_real_task.get("target_files") or [])
                    if str(f).endswith(".py")
                    and not str(f).replace("\\", "/").startswith("tests/")
                    and not os.path.basename(str(f)).startswith("test_")
                ]
                _land_files_pre = list(_land_targets)
                _real_ckpt = None
                _real_ck = None
                if _land_targets:
                    try:
                        from .git_checkpoint import GitCheckpoint
                        _real_ck = GitCheckpoint(project_root=_land_root)
                        _real_ckpt = _real_ck.create_checkpoint(
                            description=(
                                f"real_task {_real_task['task_id']}: pre-exec"
                            ),
                            files=_land_targets,
                        )
                    except Exception as _ck_exc:  # noqa: BLE001
                        logger.warning("[真实任务] checkpoint 创建失败: %s", _ck_exc)
                # ── 阶段3: acceptance_test 独立执行（before）──
                # 必须在任务待修状态被证实后才允许改动：before 不含目标
                # node 失败 → not_reproducible，整轮不执行任何源码改动。
                # judge 来自生产执行器 AgentSourceEvolutionExecutor；规则
                # 循环/旧测试未注入时不阻断（not_configured），保持兼容。
                _acc_ids = [
                    str(n).strip() for n in (_real_task.get("acceptance_test") or [])
                    if str(n).strip()
                ]
                _acc_judge = getattr(
                    getattr(self, "_executor", None), "_fitness_judge", None,
                )
                result["acceptance"] = {"status": "not_configured"}
                if _acc_ids and _acc_judge is not None:
                    try:
                        reset_fitness_capture()
                        _before = _acc_judge.evaluate_acceptance(_acc_ids)
                        _want = {n.split("::")[-1].split("[")[0] for n in _acc_ids}
                        _hit = sorted(
                            f for f in (_before.get("failed") or [])
                            if f.split("::")[-1] in _want
                        )
                        result["acceptance"] = {
                            "status": ("reproducible" if _hit else "not_reproducible"),
                            "before": _before,
                            "target_failed": _hit,
                        }
                    except Exception as _acc_exc:  # noqa: BLE001
                        result["acceptance"] = {
                            "status": "error", "reason": str(_acc_exc),
                        }
                    if _before.get("degraded"):
                        # 裁判进程失效（subprocess 秒退），不是任务失败：
                        # 退回 pending 让 daemon 重启后重评，绝不烧任务。
                        logger.error(
                            "[真实任务] acceptance 裁判劣化，任务 %s 退回 pending（不标 failed）",
                            _real_task["task_id"],
                        )
                        RealTaskQueue.requeue_degraded(
                            str(_real_task["task_id"]),
                            str(_before.get("summary", "")),
                        )
                        result["acceptance"]["status"] = "judge_degraded"
                        result["phase"] = "real_task"
                        return result
                    if result["acceptance"]["status"] == "not_reproducible":
                        # 审计 15:19（断流闭环）：対象是「待修」任务队列 ——
                        # 目标验收用例在 before 里**已不再失败** = 失败不复现
                        # = 任务已经被修好了（人工/上一次迭代） ⇒ 等价 resolved，
                        # 而不是 failed。旧实现一律 mark_failed，把 15 条人工修绿
                        # 的任务一次性烧成 failed（22/22 failed``0 pending），
                        # daemon 只能回落合成通测自愈空转。
                        _rt_note = (
                            "acceptance_not_reproducible: 目标验收用例当前已不再失败"
                            "（已修好 / 无需改动）→ 判 resolved"
                        )
                        _mr = RealTaskQueue.mark_resolved(
                            str(_real_task["task_id"]),
                            {"resolution": _rt_note,
                             "resolved_without_change": True},
                        )
                        _after = next(
                            (r for r in RealTaskQueue.load_all()
                             if str(r.get("task_id")) == str(_real_task["task_id"])),
                            None,
                        )
                        if _mr and (_after is None
                                    or _after.get("status") != "pending"):
                            result["acceptance"]["status"] = "already_resolved"
                            result["acceptance"]["note"] = _rt_note
                            logger.info(
                                "[真实任务] 验收失败不再复现 → %s 判已解决（resolved），"
                                "不烧队列、不改源码",
                                _real_task["task_id"],
                            )
                            result["phase"] = "real_task"
                            return result
                        # P1-C：wiring 任务未接线会保持 pending（P1-A2 守卫）。
                        # 旧实现仍在此提前 return，导致 daemon 每轮都被同一批
                        # pending wiring 任务卡死，foundry/能力提案永不推进。
                        # 保持 pending 时不得结束整轮。
                        result["acceptance"]["status"] = "wiring_pending"
                        result["acceptance"]["note"] = str(
                            (_after or {}).get("resolution") or "wiring 待复检")
                        logger.warning(
                            "[真实任务] %s 未接线，保持 pending；本轮继续不提前返回",
                            _real_task["task_id"],
                        )
                    if result["acceptance"]["status"] not in (
                            "reproducible", "wiring_pending"):
                        # 其它非 reproducible（如裁判 error）仍标 failed。
                        RealTaskQueue.mark_failed(
                            str(_real_task["task_id"]),
                            "acceptance_not_reproducible",
                        )
                        result["phase"] = "real_task"
                        return result
                _w = {
                    "type": "real_task",
                    "source": "real_task_queue",
                    "target": str((_land_targets or (_real_task.get("target_files") or [""]))[0]),
                    "description": str(_real_task.get("title", "")),
                    "remedy": str(_real_task.get("evidence", "")),
                    "acceptance_test": list(_real_task.get("acceptance_test") or []),
                    "task_id": str(_real_task["task_id"]),
                    "severity": 1.0,
                    "confidence": 0.9,
                }
                result["observations"] = []
                result["weaknesses"] = [_w]
                result["real_task_id"] = _w["task_id"]
                self._set_phase(RSIPhase.PROPOSING)
                _props = self._propose([_w])
                # 规则提议路径没有 real_task 分支（实测 _props=[]），与
                # _mentor_proposal 兜底同构：从任务弱点直接构造候选，
                # 保留全部任务字段，后续 _validate/_adopt 仍走真实生产路径。
                if not _props:
                    _props = [{
                        "name": f"real_task_{_w['task_id']}",
                        "target": _w["target"],
                        "remedy": _w["remedy"] or _w["description"],
                        "weakness": _w,
                        "confidence": _w["confidence"],
                        "real_task_id": _w["task_id"],
                        "acceptance_test": _w["acceptance_test"],
                        "source": "real_task_queue",
                        # 真实任务可携带人工确认过的精确修复动作；透传给
                        # _adopt_and_archive 的规则降级路径走真执行器。
                        "evolution_hint": _real_task.get("evolution_hint") or {},
                    }]
                result["proposals"] = _props
                result["validated"] = self._validate(_props)
                _validated_sorted = sorted(
                    [p for p in result["validated"] if isinstance(p, dict)],
                    key=lambda p: bool(p.get("should_adopt")), reverse=True,
                )
                # P0-1（2026-12-23）：acceptance after 与机器四件套已前移到
                # _adopt_and_archive 内部、archive.record 之前执行；未过机器门禁
                # 的候选在内部已回滚原始内容并归档 adopted=False。
                # 此处只对机器门禁通过的候选做 master 单次窄提交落袋（先验收后落袋）。
                _tried = 0
                for _p in _validated_sorted:
                    if result["adopted"]:
                        break
                    _p.setdefault("weakness", _w)
                    _p["acceptance_test"] = list(_w["acceptance_test"])
                    _p["real_task_id"] = _w["task_id"]
                    _p["_project_root"] = _land_root
                    if not _p.get("evolution_hint") and _real_task.get("evolution_hint"):
                        _p["evolution_hint"] = _real_task["evolution_hint"]
                    # LLM should_adopt 仅作排序参考，不再作为拒绝执行的一票否决
                    _ret = self._adopt_and_archive(_p, round_num)
                    _tried += 1
                    if _ret:
                        result["adopted"].append(_ret[0])
                    if _tried >= 2:
                        break

                _p_degraded = any(
                    p.get("_acceptance_status") == "judge_degraded"
                    for p in _validated_sorted
                )
                if result["adopted"]:
                    result["acceptance"]["status"] = "resolved"
                    _ok_p = next(
                        (p for p in _validated_sorted
                         if p.get("_acceptance_status") == "resolved"),
                        {},
                    )
                    result["acceptance"]["after"] = _ok_p.get("_acceptance_after")
                    # 只把相对执行前快照真正发生变化的非测试源码文件纳入窄提交
                    _changed_rel = []
                    try:
                        if _real_ckpt is not None and _land_files_pre:
                            import subprocess as _sp_diff
                            _pr = _sp_diff.run(
                                ["git", "diff", "--name-only",
                                 _real_ckpt.commit_hash, "--"] + _land_files_pre,
                                cwd=_land_root, capture_output=True, text=True,
                                timeout=20,
                            )
                            if _pr.returncode == 0:
                                _changed_rel = [
                                    ln.strip() for ln in (_pr.stdout or "").splitlines()
                                    if ln.strip()
                                ]
                    except Exception as _d_exc:  # noqa: BLE001
                        logger.warning("[真实任务] 落袋 diff 计算异常: %s", _d_exc)
                    _land = land_real_task_change(
                        task_id=str(_real_task["task_id"]),
                        title=str(_real_task.get("title", "")),
                        files=_changed_rel,
                        root=_land_root,
                        checkpoint=_real_ckpt,
                    )
                    result["landing"] = _land
                    if _land["status"] == "landed":
                        RealTaskQueue.mark_resolved(
                            str(_real_task["task_id"]),
                            {"commit": _land["commit"], "files": _land["files"]},
                        )
                        # P1-5（2026-12-23）：落袋后把归档条目的 code_commit 指向
                        # 真实落袋 commit（真谱系锚点，而不是一个空字符串）。
                        try:
                            _land_head = _git_head_sha(_land_root) or str(
                                _land.get("commit") or "")
                            for _eid in list(result["adopted"]):
                                _e2 = (self.archive._index.get(_eid)
                                       if hasattr(self.archive, "_index") else None)
                                if isinstance(_e2, dict):
                                    _e2["code_commit"] = _land_head
                                    if hasattr(self.archive, "_persist_entry"):
                                        self.archive._persist_entry(_eid)
                        except Exception as _cc_exc:  # noqa: BLE001
                            logger.warning(
                                "[P1-5] 落袋 code_commit 回写异常: %s", _cc_exc)
                    else:
                        # 落袋失败：清空账面采纳、单条归档标 rolled_back、回滚工作树、不动 master
                        for _eid in list(result["adopted"]):
                            try:
                                _ent = (self.archive._index.get(_eid)
                                        if hasattr(self.archive, "_index") else None)
                                if isinstance(_ent, dict):
                                    _ent["status"] = "rolled_back"
                                    _ent["adopted"] = False
                                    if hasattr(self.archive, "_persist_entry"):
                                        self.archive._persist_entry(_eid)
                            except Exception:  # noqa: BLE001
                                pass
                        result["adopted"].clear()
                        result["acceptance"]["status"] = "landing_" + _land["status"]
                        if _real_ckpt is not None and _real_ck is not None and _land_files_pre:
                            _real_ck.rollback(_real_ckpt, files=_land_files_pre)
                        RealTaskQueue.mark_failed(
                            str(_real_task["task_id"]),
                            "landing_" + _land["status"],
                        )
                else:
                    if (_real_ckpt is not None and _real_ck is not None
                            and _land_files_pre and not _p_degraded):
                        try:
                            _real_ck.rollback(_real_ckpt, files=_land_files_pre)
                            result["acceptance"]["rolled_back"] = True
                        except Exception as _rb_exc:  # noqa: BLE001
                            result["acceptance"]["rollback_error"] = str(_rb_exc)[:200]
                    if _p_degraded:
                        logger.error(
                            "[真实任务] acceptance after 裁判劣化，任务 %s 退回 pending",
                            _real_task["task_id"],
                        )
                        RealTaskQueue.requeue_degraded(
                            str(_real_task["task_id"]),
                            "acceptance after judge degraded",
                        )
                        result["acceptance"]["status"] = "judge_degraded"
                    else:
                        _fail_reason = next(
                            (str(p.get("machine_verdict_reason") or p.get("paired_verdict"))
                             for p in _validated_sorted
                             if p.get("machine_verdict_reason") or p.get("paired_verdict")),
                            "no_machine_verified_proposal",
                        )
                        result["acceptance"]["status"] = "not_resolved"
                        result["acceptance"]["machine_reason"] = _fail_reason
                        RealTaskQueue.mark_failed(
                            str(_real_task["task_id"]),
                            ("acceptance_not_resolved:" + str(_fail_reason))[:300],
                        )
                result["phase"] = "real_task"
                return result

            # Phase 1: Observe
            self._set_phase(RSIPhase.OBSERVING)
            observations = self._observe()
            result["observations"] = observations
            if not observations:
                logger.info("无可观测信号，跳过本轮 (round=%d)", round_num)
                result["phase"] = "skipped_no_observations"
            elif self._run_dgm_multi_candidate(observations, round_num, result):
                # DGM 式档案化多候选分支已处理本轮，跳过原单候选 Reflect→Propose→Adopt
                logger.info("[DGM] 本轮由档案化多候选分支处理 (round=%d)", round_num)
            else:
                emit(RSIEventType.OBSERVATION_MADE, round=round_num, count=len(observations))
                # Phase 2: Reflect（验证器前置：重复观测/无落地目标在 LLM 反思前短路）
                self._apply_meta_gate_precheck()
                _skip_reflect = self._reflection_precheck(observations, round_num)
                self._set_phase(RSIPhase.REFLECTING)
                weaknesses = [] if _skip_reflect else self._reflect(observations)
                result["weaknesses"] = weaknesses
                if not weaknesses:
                    logger.info("无发现的弱点，跳过本轮 (round=%d)", round_num)
                    result["phase"] = "skipped_no_weaknesses"
                else:
                    emit(RSIEventType.REFLECTION_DONE, round=round_num, weaknesses=len(weaknesses))
                    # Phase 3: Propose
                    self._set_phase(RSIPhase.PROPOSING)
                    proposals = self._propose(weaknesses)
                    # 验证前确定性快筛（2026-12-30）：外部工具目标无 .py 落地路径，
                    # 短路昂贵的 LLM 验证/独立评审，并把定位到的真实 .py 交给代码通道。
                    from .llm_rsi import _self_modifiable_files_for_prompt
                    _allowed = _self_modifiable_files_for_prompt()
                    proposals, _fast_rejected, _localized = _fast_gate_proposals(
                        proposals, _allowed,
                    )
                    if _fast_rejected:
                        logger.info(
                            "[目标快筛] round=%d 短路 %d 条无 .py 落地路径候选: %s",
                            round_num, len(_fast_rejected),
                            [str(p.get("target", ""))[:40] for p in _fast_rejected[:3]],
                        )
                    if _localized:
                        self._last_code_target = _localized
                    result["proposals"] = proposals
                    if not proposals:
                        logger.info("无改进候选，跳过本轮 (round=%d)", round_num)
                        result["phase"] = "skipped_no_proposals"
                    else:
                        emit(RSIEventType.PROPOSAL_GENERATED, round=round_num, proposals=len(proposals))
                        # Phase 4: Validate
                        self._set_phase(RSIPhase.VALIDATING)
                        validated = self._validate(proposals)
                        result["validated"] = validated
                        emit(RSIEventType.VALIDATION_RESULT, round=round_num, passed=len([p for p in validated if p.get("should_adopt")]), total=len(validated))

                        # Phase 5: Adopt
                        self._set_phase(RSIPhase.ADOPTING)
                        adopted_ids: list[str] = []
                        all_evo_actions: list[dict] = []
                        # 同 target 去重：planner 可能一轮产出 N 个同 target 的采纳
                        # 提案（实测 pp_unused 单轮 8 次），只让首个进入采纳执行，
                        # 其余跳过，避免刷屏 + 重复写 ProgramDB 失败账本。
                        validated, _dedup_skipped = _dedup_proposals_by_target(validated)
                        if _dedup_skipped:
                            logger.info(
                                "[采纳去重] 本轮跳过 %d 个同 target 重复提案: %s",
                                len(_dedup_skipped),
                                [p.get("target", "") for p in _dedup_skipped[:3]],
                            )
                        for proposal in validated:
                            if proposal.get("should_adopt"):
                                ret = self._adopt_and_archive(proposal, round_num)
                                if ret:
                                    entry_id, evo_actions = ret
                                    adopted_ids.append(entry_id)
                                    all_evo_actions.extend(evo_actions)
                                    emit(
                                        RSIEventType.ADOPTION,
                                        round=round_num,
                                        entry_id=entry_id,
                                        proposal_name=proposal.get("name", ""),
                                        target=proposal.get("target", ""),
                                        confidence=proposal.get("confidence", 0),
                                    )
                        # ── P1-5b（2026-12-23）：采纳后的唯一窄提交合入口 ──
                        # P0 关掉 source_evolution 门11 的「提前 commit master」后，
                        # 通用（非 real_task）路径的采纳候选留在工作区却没人落袋。
                        # 这里只对机器四件套已通过（adopted_ids 非空）的条目做一次窄提交。
                        if adopted_ids:
                            self._land_adopted_source(adopted_ids, round_num, result)
                        result["adopted"] = adopted_ids
                        result["evolution_actions"] = all_evo_actions

                        # 计算改进幅度
                        improvement = self._calculate_improvement(result)
                        result["improvement_score"] = improvement

                        # 饱和检测：记录本轮改进；若该方向已饱和，则切换进化方向并广播事件
                        sat = self.saturation.record(improvement, self._current_direction())
                        result["saturation_check"] = sat
                        if sat.get("saturated"):
                            old_dir = self._current_direction()
                            new_dir = self.saturation.suggest_new_direction()
                            self.saturation.reset(new_dir)  # 已切换，重新计数
                            emit(
                                RSIEventType.SATURATION,
                                round=round_num,
                                old_direction=old_dir,
                                new_direction=new_dir,
                                consecutive_low=sat.get("consecutive_low", 0),
                            )
                            logger.warning(
                                "进化方向从 '%s' 切换至 '%s'（改进饱和）",
                                old_dir, new_dir,
                            )

                            # ── L3 架构搜索触发 ──
                            # L2 策略优化饱和 → 触发 L3 架构搜索
                            # 递归调用链: L3 → L2 → L1
                            if getattr(self, "_architecture_search", None) is not None:
                                try:
                                    arch_candidate = self._architecture_search.run_search_cycle(
                                        current_fitness=improvement,
                                    )
                                    if arch_candidate:
                                        result["architecture_search"] = arch_candidate.to_dict()
                                        logger.warning(
                                            "L3架构搜索产出更优架构: fitness=%.4f mutation=%s gen=%d",
                                            arch_candidate.fitness_score,
                                            arch_candidate.mutation_type,
                                            arch_candidate.generation,
                                        )
                                        emit(
                                            RSIEventType.SATURATION,
                                            round=round_num,
                                            architecture_search="produced_candidate",
                                            fitness=arch_candidate.fitness_score,
                                        )
                                    else:
                                        result["architecture_search"] = {"status": "no_improvement"}
                                except Exception as arch_exc:
                                    logger.warning(
                                        "L3架构搜索异常（不影响主循环）: %s",
                                        arch_exc,
                                    )

                        result["phase"] = "completed"
                        emit(
                            RSIEventType.CYCLE_COMPLETE,
                            round=round_num,
                            adopted=len(adopted_ids),
                            improvement=improvement,
                            observations=len(observations),
                            weaknesses=len(weaknesses),
                            proposals=len(proposals),
                        )

        except Exception as exc:
            logger.error("RSI 循环第 %d 轮异常: %s", round_num, exc, exc_info=True)
            result["phase"] = "error"
            result["error"] = str(exc)
            emit(RSIEventType.CYCLE_ERROR, round=round_num, error=str(exc))

        # Agent 驱动大功能自进化：按周期间歇触发（配置 source_refactor_every_rounds）
        # 让执行器每 N 轮主动做一次多文件大改进，而不是等弱点的被动小修。
        try:
            agent_result = self._maybe_trigger_agent_refactor(round_num)
            if agent_result:
                result["agent_refactor"] = agent_result
        except Exception as exc:
            logger.warning("agent 定期大改进触发异常 (round=%d): %s", round_num, exc)

        # Feature Foundry：按周期自主「发明新能力」（新模块 + 隔离测试 + 真 fitness）
        try:
            foundry_result = self._maybe_trigger_feature_foundry(round_num)
            if foundry_result:
                result["feature_foundry"] = foundry_result
        except Exception as exc:
            logger.warning("Feature Foundry 触发异常 (round=%d): %s", round_num, exc)

        # 更新进化有效性跟踪（如果有进化状态存储器）
        # 铁律：效果信用只能由真实证据发放，详见 _build_credit_evidence 文档。
        if self._evo_state is not None:
            try:
                recent_feedback = self._build_credit_evidence(result)
                evo_update = self._evo_state.update_effectiveness(
                    recent_feedback, round_no=round_num,
                )
                result["evo_state_update"] = evo_update
            except Exception as exc3:
                logger.warning("进化有效性更新异常: %s", exc3)

        # 不变量检查
        violations = self.invariants.check_all()
        result["invariant_violations"] = [v.to_dict() for v in violations]
        if violations:
            emit(
                RSIEventType.INVARIANT_VIOLATION,
                round=round_num,
                violations=[v.to_dict() for v in violations],
                critical=self.invariants.has_critical_violation(),
            )
        if self.invariants.has_critical_violation():
            self._halted = True
            self._set_phase(RSIPhase.HALTED)
            emit(RSIEventType.HALTED, round=round_num, reason="critical_invariant_violation")
            logger.critical(
                "RSI 循环因 critical 不变量违反而停机 (round=%d)",
                round_num,
            )
            result["phase"] = "halted"

        # 保存 checkpoint
        self._last_cycle_result = result

        # 自适应节奏 + 收敛自检（更新 cycle 末尾，作用于下一轮）
        try:
            result["autotune"] = self._autotune(result)
        except Exception as aut_exc:  # noqa: BLE001
            logger.warning("自适应调参异常（不影响本轮）: %s", aut_exc)

        # ── ParseMetrics 元指标注入 ──
        # 将 LLM 解析成功率纳入 RSI 进化评估，供 orchestrator/仪表盘消费
        try:
            if self._adapter is not None and hasattr(self._adapter, "parse_metrics"):
                pm = self._adapter.parse_metrics
                if pm is not None:
                    result["parse_metrics"] = pm.summary()
        except Exception:  # noqa: BLE001
            pass

        # ── L2 策略层：记录学习轨迹 ──
        # 每轮循环结束后，将策略使用情况+结果反馈给 meta_learning，
        # 使策略预测器能学习"哪种策略在什么方向上最有效"。
        if getattr(self, "_meta_learning", None) is not None:
            try:
                _adopted_count = len(result.get("adopted", []))
                _proposals_count = len(result.get("proposals", []))
                _improvement = result.get("improvement_score", 0.0)
                # 从 proposals 中提取本轮使用的策略
                _strategy_used = "unknown"
                _proposals = result.get("proposals", [])
                if _proposals and isinstance(_proposals[0], dict):
                    _strategy_used = _proposals[0].get("meta_strategy", "unknown")
                self._meta_learning.record_step(
                    task_type=self._current_direction(),
                    strategy_used=_strategy_used,
                    hypothesis_source="rsi_cycle",
                    reasoning_path=[
                        w.get("type", "") for w in result.get("weaknesses", [])[:5]
                    ],
                    success=_adopted_count > 0,
                    improvement_delta=_improvement,
                    dead_end=_adopted_count == 0 and _proposals_count > 0,
                    insight=result.get("phase", ""),
                )
                logger.debug(
                    "L2轨迹记录: strategy=%s success=%s delta=%.4f",
                    _strategy_used, _adopted_count > 0, _improvement,
                )
            except Exception as exc:
                logger.debug("L2轨迹记录异常（不影响主循环）: %s", exc)

        self._save_checkpoint()

        # 恢复 IDLE
        if not self._halted:
            self._set_phase(RSIPhase.IDLE)

        # 发射循环完成事件
        emit(
            RSIEventType.CYCLE_COMPLETE,
            round=round_num,
            phase=result.get("phase", ""),
            adopted_count=len(result.get("adopted", [])),
            improvement_score=result.get("improvement_score", 0),
            tokens_used=self._tokens_used,
        )

        logger.info(
            "RSI 循环第 %d 轮结束: phase=%s adopted=%d improvement=%.4f",
            round_num, result["phase"], len(result.get("adopted", [])), result.get("improvement_score", 0),
        )
        return result

    # ---------- 五个阶段的实现 ----------

    def _build_credit_evidence(self, result: dict) -> list:
        """把本轮 cycle 结果翻译成「可归因的效果证据」列表。

        信用发放规则（三条同源自治，根因是旧实现凭空发正信号）：
          1. 负信号 ← 本轮该工具的**真实失败观测**（feedback / error_ledger 观测）
          2. 正信号 ← **恢复差分**：上一轮失败、本轮不再失败（可恢复缺陷减少）
                    / 被采纳提案（经真实 fitness 裁判）
                    / 动作执行成功且有真实 result 文本
          3. 其余一切（尤其是「本轮没看到失败」）一律不产生任何信用

        每条证据都必须带 ``evidence`` 字段标识来源；EvolutionStateStore
        会对无 evidence 的条目拒收（计入 rejected_no_evidence）。

        Returns:
            list[dict]，可直接交给 EvolutionStateStore.update_effectiveness。
        """
        rows: list = []
        failed_tools: set = set()

        # 1. 负信号：本轮真实失败观测
        for obs in result.get("observations", []) or []:
            if not isinstance(obs, dict):
                continue
            src = obs.get("source")
            if src not in ("feedback", "error_ledger"):
                continue
            tool_name = str(obs.get("tool", "") or "")
            if not tool_name:
                continue
            rows.append({
                "tool_name": tool_name,
                "success": False,
                "evidence": "%s_failure" % src,
                "failure_type": str(obs.get("kind", "") or ""),
            })
            failed_tools.add(tool_name)

        # 2. 正信号 A：恢复差分 —— 唯一诚实的「有用」正证据
        prev_failed = getattr(self, "_prev_failed_tools", set()) or set()
        for tool in sorted(prev_failed - failed_tools):
            rows.append({
                "tool_name": tool,
                "success": True,
                "evidence": "recovered_no_longer_failing",
            })
        self._prev_failed_tools = failed_tools

        # 3. 正信号 B：被采纳的提案（经真实 fitness 裁判验证）
        for proposal in result.get("validated", []) or []:
            if isinstance(proposal, dict) and proposal.get("should_adopt"):
                target = str(proposal.get("target", "") or "")
                if target:
                    rows.append({
                        "tool_name": target,
                        "success": True,
                        "evidence": "adopted_proposal",
                    })

        # 4. 正信号 C：进化动作本身执行成功（有真实 result 文本）
        archive = getattr(self, "archive", None)
        for entry_id in result.get("adopted", []) or []:
            entry = archive.get(entry_id) if archive is not None else None
            if not entry:
                continue
            for act in entry.get("proposal", {}).get("evolution_actions", []) or []:
                act_result = str(act.get("result", "") or "")
                target = str(act.get("target", "") or "")
                # v2（2026-11-18）：no-op/被拒文案（无 失败/error 字样）不再计入
                # 工具成功率正信号——旧判断曾把 57 次红线拒绝计为成功。
                if target and act_result and _has_substantive_result(act_result):
                    rows.append({
                        "tool_name": target,
                        "success": True,
                        "evidence": "action_executed",
                    })
        return rows

    def _observe(self) -> list[dict[str, Any]]:
        """Phase 1: 从反馈系统收集观测信号。

        如果注入了进化状态存储器，会把已应用的进化动作信息
        注入到观测数据中，让 LLM 在反思维段能看到"已尝试了什么"。

        PAW 融合：还会从 PseudoProgramStore 读取伪程序使用统计，
        将低效伪程序作为观测信号注入，驱动 RSI 对伪程序进行优化。
        """
        observations: list[dict[str, Any]] = []
        _t0 = time.monotonic()

        def _elapsed() -> float:
            return round(time.monotonic() - _t0, 1)

        # ── 阶段级超时：observing 整体不超过 90 秒 ──
        _OBSERVE_TIMEOUT = 90.0

        # ── Step 1: 反馈/自愈/技能候选（超时保护 15s）──
        logger.info("observe[%.1fs] Step1 开始: feedback/errors/skills", _elapsed())
        _executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            def _load_feedback_errors_skills():
                _obs = []
                negatives = self.engine.feedback.negatives()
                for neg in negatives[-20:]:
                    # 过滤历史 --inject-simulated 残留的外部工具假故障，
                    # 防止污染真实代码缺陷观测流（2027-01-02）
                    if is_simulated_failure(neg):
                        continue
                    _obs.append({
                        "source": "feedback",
                        "kind": neg.get("kind"),
                        "tool": neg.get("tool_name", ""),
                        "error": neg.get("comment", ""),
                        "rating": neg.get("rating", 0),
                        "ts": neg.get("ts", ""),
                    })
                errors_summary = self.engine.errors.summary()
                if errors_summary.get("open_candidates", 0) > 0:
                    for cand in self.engine.errors.candidates(only_unadopted=True)[:5]:
                        _obs.append({
                            "source": "self_heal",
                            "candidate": cand,
                        })
                # 类型化失败信号注入：把真实失败记录（tool_name+签名）带进观测，
                # 既是 LLM 反思的真实素材，也是 update_effectiveness 唯一可用的负证据源。
                try:
                    for rec in self.engine.errors.recent_failures(limit=10):
                        _tool = str(rec.get("tool_name", "") or "")
                        if not _tool:
                            continue
                        _obs.append({
                            "source": "error_ledger",
                            "kind": rec.get("sig", ""),
                            "tool": _tool,
                            "error": rec.get("error", ""),
                            "ts": rec.get("ts", ""),
                        })
                except Exception as _typed_err:
                    logger.warning("observe Step1 类型化失败信号注入失败: %s", _typed_err)

                skills_summary = self.engine.skills.summary()
                if skills_summary.get("open_skills", 0) > 0:
                    for skill in self.engine.skills.skills(only_unadopted=True)[:3]:
                        _obs.append({
                            "source": "skill_candidate",
                            "skill": skill,
                        })
                return _obs

            _future = _executor.submit(_load_feedback_errors_skills)
            fb_obs = _future.result(timeout=15)
            observations.extend(fb_obs)
            logger.info("observe[%.1fs] Step1 完成: %d 条观测", _elapsed(), len(fb_obs))
        except concurrent.futures.TimeoutError:
            logger.warning("observe[%.1fs] Step1 超时(15s)，跳过反馈/自愈/技能", _elapsed())
        except Exception as exc:
            logger.warning("observe[%.1fs] Step1 异常: %s", _elapsed(), exc)
        finally:
            _executor.shutdown(wait=False, cancel_futures=True)

        if _elapsed() > _OBSERVE_TIMEOUT:
            logger.warning("observe[%.1fs] 整体超时(%.0fs)，跳过剩余步骤", _elapsed(), _OBSERVE_TIMEOUT)
            return observations

        # ── Step 2: PAW 伪程序观测（超时保护 15s + 内部 20s deadline）──
        logger.info("observe[%.1fs] Step2 开始: pseudo_programs (module=%s)", _elapsed(), _PP_MODULE_AVAILABLE)
        _step2_start = time.monotonic()
        _executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            _future = _executor.submit(self._observe_pseudo_programs)
            pp_observations = _future.result(timeout=15)
            observations.extend(pp_observations)
            logger.info("observe[%.1fs] Step2 完成: %d 条伪程序观测 (%.1fs)", _elapsed(), len(pp_observations), time.monotonic() - _step2_start)
        except concurrent.futures.TimeoutError:
            logger.warning("observe[%.1fs] Step2 伪程序观测超时(15s)，跳过 (thread_alive=%s)", _elapsed(), _future.running())
        except Exception as exc:
            logger.warning("observe[%.1fs] Step2 伪程序观测异常: %s", _elapsed(), exc, exc_info=True)
        finally:
            _executor.shutdown(wait=False, cancel_futures=True)

        if _elapsed() > _OBSERVE_TIMEOUT:
            logger.warning("observe[%.1fs] 整体超时(%.0fs)，跳过剩余步骤", _elapsed(), _OBSERVE_TIMEOUT)
            return observations

        # ── Step 3: 代码质量扫描（超时保护 10s）──
        logger.info("observe[%.1fs] Step3 开始: code_quality", _elapsed())
        _executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            _future = _executor.submit(self._scan_code_quality)
            code_scan_hits = _future.result(timeout=10)
            for hit in code_scan_hits:
                observations.append(hit)
            logger.info("observe[%.1fs] Step3 完成: %d 条代码质量", _elapsed(), len(code_scan_hits))
        except concurrent.futures.TimeoutError:
            logger.warning("observe[%.1fs] Step3 代码质量扫描超时(10s)，跳过", _elapsed())
        except Exception as exc:
            logger.warning("observe[%.1fs] Step3 代码质量扫描异常: %s", _elapsed(), exc)
        finally:
            _executor.shutdown(wait=False, cancel_futures=True)

        if _elapsed() > _OBSERVE_TIMEOUT:
            logger.warning("observe[%.1fs] 整体超时(%.0fs)，跳过剩余步骤", _elapsed(), _OBSERVE_TIMEOUT)
            return observations

        # ── Step 3.5: 真实代码缺陷观测（替代 --inject-simulated，超时保护 25s）──
        # 每轮从当前源码编译/AST/pytest 收集/未解决元发现中提取可落地、
        # 可确定性复验的真实缺陷；修好一个即从观测流消失，杜绝 306 轮停滞。
        if os.environ.get("YZT_REAL_DEFECTS", "1").strip().lower() not in ("0", "false", "no", "off"):
            logger.info("observe[%.1fs] Step3.5 开始: real_code_defects", _elapsed())
            _executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                _root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                _future = _executor.submit(
                    collect_code_defects,
                    _root,
                    data_dir=getattr(self, "_base_data_dir", None),
                    round_num=self._total_rounds,
                )
                defect_obs = _future.result(timeout=25)
                observations.extend(defect_obs)
                logger.info("observe[%.1fs] Step3.5 完成: %d 条真实代码缺陷", _elapsed(), len(defect_obs))
            except concurrent.futures.TimeoutError:
                logger.warning("observe[%.1fs] Step3.5 真实代码缺陷扫描超时(25s)，跳过", _elapsed())
            except Exception as exc:
                logger.warning("observe[%.1fs] Step3.5 真实代码缺陷扫描异常: %s", _elapsed(), exc)
            finally:
                _executor.shutdown(wait=False, cancel_futures=True)

        if _elapsed() > _OBSERVE_TIMEOUT:
            logger.warning("observe[%.1fs] 整体超时(%.0fs)，跳过剩余步骤", _elapsed(), _OBSERVE_TIMEOUT)
            return observations

        # ── Step 4: 导师目标注入（纯内存，无需超时）──
        logger.info("observe[%.1fs] Step4 开始: mentor_goal", _elapsed())
        try:
            mentor_obs = self._inject_mentor_goal()
            if mentor_obs:
                observations.append(mentor_obs)
            logger.info("observe[%.1fs] Step4 完成", _elapsed())
        except Exception as exc:
            logger.warning("observe[%.1fs] Step4 导师目标注入异常: %s", _elapsed(), exc)

        # ── Step 4.5: P4 创新引擎——探索目标注入（ε-greedy 打破贪心搜索）──
        # 以 ε 概率从代码库机会扫描生成探索目标，注入观察流，
        # 使进化不只盯着运行时弱点，也探索代码库中的结构性改进机会。
        try:
            from .evolution_goal_generator import get_goal_generator
            _goal_gen = get_goal_generator()
            _explore_goal = _goal_gen.maybe_generate_exploration_goal(self._total_rounds)
            if _explore_goal is not None:
                observations.append({
                    "source": "evolution_goal_generator",
                    "kind": "exploration_goal",
                    "goal_type": _explore_goal.goal_type,
                    "target_id": f"explore_{_explore_goal.goal_type}_{self._total_rounds}",
                    "target": _explore_goal.target_module,
                    "description": _explore_goal.description,
                    "priority": 0.8,  # 探索目标高优先级，确保进入 reflect 阶段
                    "is_exploration": True,
                })
                logger.info(
                    "observe[%.1fs] Step4.5 探索目标注入: type=%s module=%s",
                    _elapsed(), _explore_goal.goal_type, _explore_goal.target_module,
                )
        except Exception as exc:
            logger.debug("observe Step4.5 探索目标注入异常: %s", exc)

        # ── Step 5: B7 内在动机探索（超时保护 15s）──
        logger.info("observe[%.1fs] Step5 开始: intrinsic_motivation", _elapsed())
        if self._intrinsic_motivation is not None:
            _executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                _future = _executor.submit(
                    self._intrinsic_motivation.get_next_exploration
                )
                curiosity_target = _future.result(timeout=15)
                if curiosity_target is not None:
                    observations.append({
                        "source": "intrinsic_motivation",
                        "kind": "curiosity_driven",
                        "target_id": curiosity_target.target_id,
                        "domain": curiosity_target.domain,
                        "description": curiosity_target.description,
                        "uncertainty": curiosity_target.uncertainty,
                        "predicted_gain": curiosity_target.predicted_gain,
                        "intrinsic_reward": curiosity_target.intrinsic_reward,
                        "priority": curiosity_target.priority,
                    })
                    self._intrinsic_motivation.scheduler.mark_explored(
                        curiosity_target.target_id
                    )
                    logger.info(
                        "observe[%.1fs] B7 好奇心驱动: domain=%s desc=%s reward=%.2f priority=%.2f",
                        _elapsed(),
                        curiosity_target.domain,
                        curiosity_target.description[:50],
                        curiosity_target.intrinsic_reward,
                        curiosity_target.priority,
                    )
                logger.info("observe[%.1fs] Step5 完成", _elapsed())
            except concurrent.futures.TimeoutError:
                logger.warning("observe[%.1fs] Step5 内在动机超时(15s)，跳过", _elapsed())
            except Exception as exc:
                logger.warning("observe[%.1fs] Step5 内在动机注入异常: %s", _elapsed(), exc)
            finally:
                _executor.shutdown(wait=False, cancel_futures=True)

        if _elapsed() > _OBSERVE_TIMEOUT:
            logger.warning("observe[%.1fs] 整体超时(%.0fs)，跳过剩余步骤", _elapsed(), _OBSERVE_TIMEOUT)
            return observations

        # ── Step 6: 注入进化状态（超时保护 30s）──
        logger.info("observe[%.1fs] Step6 开始: evo_state", _elapsed())
        if self._evo_state is not None and observations:
            _executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            try:
                _future = _executor.submit(
                    self._evo_state.annotate_observations, observations
                )
                observations = _future.result(timeout=30)
                logger.info("observe[%.1fs] Step6 完成", _elapsed())
            except concurrent.futures.TimeoutError:
                logger.warning("observe[%.1fs] Step6 进化状态注入超时(30s)，跳过", _elapsed())
            except Exception as exc:
                logger.warning("observe[%.1fs] Step6 进化状态注入异常: %s", _elapsed(), exc)
            finally:
                _executor.shutdown(wait=False, cancel_futures=True)

        if _elapsed() > _OBSERVE_TIMEOUT:
            logger.warning("observe[%.1fs] 整体超时(%.0fs)，跳过剩余步骤", _elapsed(), _OBSERVE_TIMEOUT)
            return observations

        # ── Step 6.5: 认知升级——自目标系统注入（可选，纯内存） ──
        if self._self_goal_system is not None:
            logger.info("observe[%.1fs] Step6.5 开始: self_goal_system", _elapsed())
            try:
                ctx = {
                    "phase": self._phase.value if self._phase else "",
                    "round": self._round,
                    "weaknesses": [o for o in observations if o.get("source") == "questioner"][:3],
                }
                new_goals = self._self_goal_system.generate_goals(ctx)
                for goal in new_goals[:3]:
                    observations.append({
                        "source": "self_goal_system",
                        "goal_id": goal.goal_id,
                        "goal_type": goal.goal_type.value,
                        "title": goal.title,
                        "description": goal.description,
                        "priority": goal.priority,
                        "target_module": goal.target_module,
                    })
                if new_goals:
                    logger.info(
                        "observe[%.1fs] Step6.5 自目标系统生成 %d 个目标",
                        _elapsed(), len(new_goals),
                    )
            except Exception as exc:
                logger.warning("observe[%.1fs] Step6.5 自目标系统异常: %s", _elapsed(), exc)

        # ── Step 7: 元认知自感知注入（超时保护 30s）──
        logger.info("observe[%.1fs] Step7 开始: self_knowledge", _elapsed())
        _executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            from .self_knowledge import SelfKnowledge
            from .config import engine_config
            sk = SelfKnowledge(data_dir=engine_config().data_dir)
            _future = _executor.submit(sk.inject, observations)
            knowledge = _future.result(timeout=30)
            if knowledge.get("self_knowledge") or knowledge.get("directions") \
                    or knowledge.get("last_evolve"):
                observations.append(knowledge)
            logger.info("observe[%.1fs] Step7 完成", _elapsed())
        except concurrent.futures.TimeoutError:
            logger.warning("observe[%.1fs] Step7 元认知自感知注入超时(30s)，跳过", _elapsed())
        except Exception as exc:
            logger.warning("observe[%.1fs] Step7 元认知自感知注入异常: %s", _elapsed(), exc)
        finally:
            _executor.shutdown(wait=False, cancel_futures=True)

        if _elapsed() > _OBSERVE_TIMEOUT:
            logger.warning("observe[%.1fs] 整体超时(%.0fs)，跳过剩余步骤", _elapsed(), _OBSERVE_TIMEOUT)
            return observations

        # ── Step 8: PAW 资产提升扫描（高频 PAW → 底层源码候选）──
        # 扫描 ProgramLibrary 中高频使用的 PAW 资产，作为"提升为源码"的观测信号。
        # 当一条用户沉淀的 Skill → PAW 被反复挂载使用且验证分 / 健康度良好时，
        # 值得把它固化为底层源码，消除运行时查找开销并让类型检查 / 测试覆盖它。
        logger.info("observe[%.1fs] Step8 开始: paw_promote_scan", _elapsed())
        try:
            paw_obs = self._observe_paw_promotion_candidates()
            observations.extend(paw_obs)
            logger.info("observe[%.1fs] Step8 完成: %d 条 PAW 提升候选", _elapsed(), len(paw_obs))
        except Exception as exc:
            logger.warning("observe[%.1fs] Step8 PAW 提升扫描异常: %s", _elapsed(), exc)

        logger.info("observe[%.1fs] 全部完成: %d 条观测", _elapsed(), len(observations))
        return observations

    def _observe_paw_promotion_candidates(self) -> list[dict[str, Any]]:
        """扫描 ProgramLibrary 中的高频 PAW 资产，生成提升候选观测信号。

        筛选条件由 ProgramLibrary.promote_eligible_programs() 定义：
        - mount_count >= 5（被反复使用）
        - health_score >= 0.6（生产健康度良好）
        - verification_score >= 0.6（验证分数达标）
        - 非 L0/L3 层（L0 不可改，L3 已提升过）

        每条候选产出一条观测信号，source="paw_asset"。
        """
        observations: list[dict[str, Any]] = []
        try:
            library = getattr(self.engine, "program_library", None)
            if library is None:
                return observations
            candidates = library.promote_eligible_programs()
            for asset in candidates:
                observations.append({
                    "source": "paw_asset",
                    "kind": "high_frequency_promotion_candidate",
                    "program_id": asset.program_id,
                    "name": asset.name,
                    "spec": asset.spec,
                    "asset_type": asset.asset_type,
                    "layer": asset.layer.value,
                    "mount_count": asset.mount_count,
                    "health_score": round(asset.health_score, 3),
                    "verification_score": round(asset.verification_score, 3),
                    "content": asset.content[:200] if asset.content else "",
                    "detail": (
                        f"PAW 资产 '{asset.name}' 被高频使用 {asset.mount_count} 次，"
                        f"健康度 {asset.health_score:.2f}，验证分 {asset.verification_score:.2f}，"
                        f"可提升为底层源码实现"
                    ),
                    "severity": min(0.9, 0.5 + asset.mount_count * 0.03),
                })
        except Exception as exc:
            logger.debug("PAW 提升候选扫描异常: %s", exc)
        return observations

    def _observe_pseudo_programs(self) -> list[dict[str, Any]]:
        """PAW 融合：从 PseudoProgramStore 读取使用统计，生成观测信号。

        检测以下情况：
        1. 低成功率伪程序（failures > successes）→ 需要优化
        2. 高使用量但零成功 → 需要重新编译或弃用
        3. 有使用记录但 priority 过低 → 可能被错误降级
        4. 新编译但未使用的伪程序 → 需要推广
        """
        observations: list[dict[str, Any]] = []
        # 遍历超时闸门（必须在这里定义）：
        # 原先 1055 行直接引用从未定义的 `_deadline`，第一次迭代即抛 NameError，
        # 而函数末尾 `except Exception + logger.debug` 把它静默吞掉 ——
        # 于是本观测通道自上线起**恒返回空列表**，且日志里看不见任何线索。
        # 这正是「埋点假死」的标准形态：不是没数据可读，是代码从未走完。
        _deadline = time.monotonic() + 20.0
        try:
            import sys, os as _os
            # 确保能导入 yanzhiti 包
            _src = _os.path.join(
                _os.path.dirname(_os.path.dirname(_os.path.dirname(
                    _os.path.abspath(__file__)))),
                "src",
            )
            if _src not in sys.path:
                sys.path.insert(0, _src)
            from yanzhiti.agents.experience.pseudo_program import get_pseudo_program_store

            store = get_pseudo_program_store()
            all_programs = store.list_all()

            for pp_data in all_programs:
                if time.monotonic() > _deadline:
                    logger.warning("PAW _observe_pseudo_programs: 遍历超时，已处理 %d/%d", len(observations), len(all_programs))
                    break
                uses = pp_data.get("uses", 0)
                successes = pp_data.get("successes", 0)
                failures = pp_data.get("failures", 0)
                priority = pp_data.get("priority", 2.0)
                program_id = pp_data.get("program_id", "")
                spec = pp_data.get("spec", "")
                task_type = pp_data.get("task_type", "")
                version = pp_data.get("version", 1)

                if uses == 0:
                    # P2-8（2026-12-23）：玩具 spec（say hi / ping）不产生「推广」弱点；
                    # priority 已顶到 10.0 上限时推广 clamp 成 no-op（旧代码仍会
                    # 每轮重复提），同样跳过。缺省仍保留真实低优程序的推广信号。
                    if _is_trivial_pseudo_spec(spec):
                        logger.debug("PAW 跳过玩具 spec 的 unused 观测: %s", spec[:40])
                        continue
                    if float(priority or 0) >= 10.0:
                        logger.debug(
                            "PAW 跳过 priority 已封顶的 unused 观测(推广=no-op): %s prio=%.1f",
                            spec[:40], float(priority),
                        )
                        continue
                    # 新编译但从未使用
                    observations.append({
                        "source": "pseudo_program",
                        "kind": "unused_program",
                        "program_id": program_id,
                        "spec": spec,
                        "task_type": task_type,
                        "version": version,
                        "detail": f"伪程序 '{spec[:60]}' 已编译 v{version} 但从未被使用",
                        "severity": 0.3,
                    })
                elif failures > successes and uses >= 2:
                    # 低成功率
                    success_rate = successes / uses if uses > 0 else 0
                    observations.append({
                        "source": "pseudo_program",
                        "kind": "low_success_rate",
                        "program_id": program_id,
                        "spec": spec,
                        "task_type": task_type,
                        "uses": uses,
                        "successes": successes,
                        "failures": failures,
                        "success_rate": round(success_rate, 3),
                        "priority": priority,
                        "detail": (
                            f"伪程序 '{spec[:60]}' 成功率仅 {success_rate:.0%} "
                            f"({successes}/{uses})，需要优化或重新编译"
                        ),
                        "severity": min(1.0, 0.4 + failures * 0.1),
                    })
                elif priority < 1.0 and uses >= 3:
                    # 优先级被过度降级
                    observations.append({
                        "source": "pseudo_program",
                        "kind": "priority_too_low",
                        "program_id": program_id,
                        "spec": spec,
                        "task_type": task_type,
                        "priority": priority,
                        "uses": uses,
                        "detail": (
                            f"伪程序 '{spec[:60]}' 优先级 {priority:.1f} 过低，"
                            f"但仍有 {uses} 次使用，可能被错误降级"
                        ),
                        "severity": 0.4,
                    })

            if observations:
                logger.info(
                    "PAW 观测：从 %d 个伪程序中发现 %d 个信号",
                    len(all_programs), len(observations),
                )
        except Exception as exc:
            logger.debug("伪程序观测异常（可能未初始化）: %s", exc)

        return observations

    def _scan_code_quality(self) -> list[dict[str, Any]]:
        """扫描代码质量问题，作为观测信号。

        当前检测规则：
        - 前端标题缺版本号
        - RSI核心文件缺关键方法
        - 配置文件格式问题
        """
        hits: list[dict[str, Any]] = []
        try:
            import os
            # 检查前端标题是否包含版本号
            index_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                "console", "index.html",
            )
            if os.path.exists(index_path):
                with open(index_path, "r", encoding="utf-8") as f:
                    content = f.read()
                if "<title>" in content:
                    title_start = content.index("<title>") + 7
                    title_end = content.index("</title>")
                    title = content[title_start:title_end].strip()
                    if "v" not in title.lower() and "版本" not in title:
                        hits.append({
                            "source": "code_scan",
                            "kind": "missing_version_in_title",
                            "file": "console/index.html",
                            "detail": f"前端标题缺版本号: '{title}'",
                            "severity": 0.3,
                        })
        except Exception as exc:
            logger.debug("代码质量扫描(标题)异常: %s", exc)

        return hits

    def _inject_mentor_goal(self) -> Optional[dict[str, Any]]:
        """将导师目标注入观测数据，引导 RSI 进化方向。"""
        if not self._mentor_goal:
            return None
        return {
            "source": "mentor",
            "kind": "mentor_goal",
            "goal": self._mentor_goal,
            "detail": f"导师目标: {self._mentor_goal}",
            "severity": 0.8,
        }

    def _filter_cooled_with_innovation_slot(self, weaknesses: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """冷却过滤 + 创新探索槽：零采纳僵局时每 8 轮放行 1 个冷却弱点换招重试。

        只影响「能否进入提案」，不改变任何验收门槛；质量门仍一票否决。
        """
        kept = self._weakness_cooldown.filter_cooled_weaknesses(weaknesses)
        if kept or self._weakness_cooldown is None:
            return kept
        try:
            from . import gate_governor as _gg
            streak = int(getattr(self, "_zero_effect_streak", 0))
            if not _gg.innovation_slot_open(int(getattr(self, "_round", 0)), streak):
                return kept
            cooled = [
                w for w in weaknesses
                if self._weakness_cooldown.is_cooled_down(
                    self._weakness_cooldown.weakness_key(w))
            ]
            if not cooled:
                return kept
            # 取冷却最久的一个（按剩余轮数升序），给它一次探索机会
            def _rem(w):
                e = self._weakness_cooldown._entries.get(
                    self._weakness_cooldown.weakness_key(w))
                return int(getattr(e, "cooldown_remaining", 0)) if e else 0

            pick = min(cooled, key=_rem)
            logger.info("[创新探索槽] round=%d 零效=%d 放行冷却弱点换招: %s",
                        self._round, streak, pick.get("type"))
            return [pick]
        except Exception as exc:  # noqa: BLE001
            logger.debug("[创新探索槽] 判定异常（保持严格过滤）: %s", exc)
            return kept

    @staticmethod
    def _dgm_worktree_can_host(root: str, commit: str, file_rel: str) -> bool:
        """父代 commit 是否同时包含引擎源码树与目标文件，可承载隔离 worktree。

        2027-01-02 实测：历史父代 commit fe768426 尚未包含 auto_evolve/engine/
        源码树，checkout 后 _self_modifiable_files() 为空 → 每个 DGM 候选都
        no-op 空烧一次 LLM。此处做精确检查，不满足即回退 live 主树路径。
        异常一律保守返回 False（降级 live，不阻断编辑）。
        """
        if not commit or not file_rel:
            return False
        try:
            import subprocess as _sp
            for spec in ("auto_evolve/engine/", file_rel):
                rc = _sp.run(
                    ["git", "cat-file", "-e", f"{commit}:{spec}"],
                    cwd=root, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                    timeout=15,
                ).returncode
                if rc != 0:
                    return False
            return True
        except Exception:  # noqa: BLE001
            return False

    def _dgm_windowed_patch_attempt(
        self,
        backend_root: str,
        defect: dict[str, Any],
        parent_ctx: str,
        round_num: int,
    ) -> Optional[dict[str, Any]]:
        """DGM 小补丁窗口通道（2027-01-02）：绕开 worktree/动作重链路。

        背景：连续 20 个候选 no_py_target_files + 20 次 trivial_or_no_net_
        code_diff 全部 score=0.1 —— 根因不是「改得差」而是弱模型在
        proposal→动作→executor 的长链路上根本没产出 diff。本通道把链路
        压到最短：精准上下文（≤30 行函数窗口）→ 模型只吐替换文本 →
        确定性窗口替换落盘 → py_compile → verify_defect。

        返回 dict：
          {"fail_class": no_output|patch_too_big|signature_drift|
                         compile_fail|verifier_fail, ...} —— 通道内确定性失败；
          {"applied": True, "verifier_passed": True, ...} —— 修复已落盘且复验通过；
          None —— 通道不可用（无 LLM/窗口无法定位），调用方回退机器链。
        本方法不做级联验收与打分，由调用方统一执行。
        """
        adapter = getattr(self, "_adapter", None)
        llm = getattr(adapter, "llm", None)
        if llm is None or not callable(getattr(llm, "chat", None)):
            return None
        try:
            if not llm.is_available():
                return None
        except Exception:  # noqa: BLE001
            pass
        file_rel = str(defect.get("file") or "").replace("\\", "/")
        line = int(defect.get("line") or 0)
        root = Path(backend_root)
        try:
            file_text = (root / file_rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        try:
            budget = max(1, int(os.environ.get("YZT_DGM_PATCH_BUDGET", "10")))
        except (TypeError, ValueError):
            budget = 10
        window = extract_code_window(file_text, line)
        if not window:
            return None  # 窗口无法定位 → 回退机器链
        w_start, w_end, w_text = window
        numbered = "\n".join(
            f"{w_start + i}: {ln}" for i, ln in enumerate(w_text.splitlines())
        )
        prompt = (
            f"文件 {file_rel} 第 {w_start}-{w_end} 行是包含缺陷的代码窗口：\n"
            f"{numbered}\n"
            f"缺陷 [{defect.get('kind')}]：{str(defect.get('detail') or '')[:260]}\n"
            f"确定性验收方式：{defect.get('verifier')}。{parent_ctx}\n"
            f"请输出第 {w_start}-{w_end} 行的完整替换文本，要求：\n"
            f"1. 保持原有缩进层级与外部结构一致，净行数变化 ≤ {budget} 行；\n"
            f"2. 不得改变任何函数签名（参数名/默认值/注解）与返回键集；\n"
            f"3. 只做最小必要修复，消除上述缺陷；\n"
            f"4. 只输出替换后的代码文本本身，不要 markdown 围栏、注释说明或空话。"
        )
        messages = [
            {"role": "system", "content": "你是外科手术式代码修复器。只输出替换代码文本。"},
            {"role": "user", "content": prompt},
        ]
        try:
            reply = llm.chat(messages, temperature=0.2, max_tokens=1024)
        except Exception as exc:  # noqa: BLE001
            return {"fail_class": "no_output", "detail": f"llm_error: {str(exc)[:160]}"}
        new_body = self._dgm_strip_fences(str(reply or ""))
        if not new_body.strip():
            return {"fail_class": "no_output", "detail": "empty_reply"}
        # ── Stage 0.5 确定性预检（零成本，先于落盘）──
        old_lines = file_text.splitlines()
        new_lines = new_body.splitlines()
        net = len(new_lines) - (w_end - w_start + 1)
        if abs(net) > budget:
            return {
                "fail_class": "patch_too_big",
                "detail": f"net_lines={net} budget={budget}",
            }
        spliced = old_lines[:w_start - 1] + new_lines + old_lines[w_end:]
        new_full = "\n".join(spliced)
        if file_text.endswith("\n"):
            new_full += "\n"
        # 签名 AST 检查前移：不落盘就能拦 897 式签名黑客
        drift = signature_drift(file_text, new_full)
        if drift:
            return {"fail_class": "signature_drift", "detail": str(drift)[:300]}
        try:
            compile(new_full, file_rel, "exec")
        except SyntaxError as exc:
            return {"fail_class": "compile_fail", "detail": f"line {exc.lineno}: {exc.msg}"}
        except ValueError as exc:
            return {"fail_class": "compile_fail", "detail": str(exc)[:160]}
        # ── 确定性窗口替换落盘 ──
        try:
            (root / file_rel).write_text(new_full, encoding="utf-8")
        except OSError as exc:
            return {"fail_class": "no_output", "detail": f"write_error: {str(exc)[:160]}"}
        still, _reason = verify_defect(backend_root, defect)
        if still:
            try:
                (root / file_rel).write_text(file_text, encoding="utf-8")
            except OSError:
                pass
            return {"fail_class": "verifier_fail", "detail": str(_reason)[:200]}
        return {
            "applied": True,
            "verifier_passed": True,
            "compiled": True,
            "window": [w_start, w_end],
            "net_lines": net,
        }

    @staticmethod
    def _dgm_strip_fences(reply: str) -> str:
        """剥掉 LLM 回复里的 markdown 围栏与引导语，取代码主体。"""
        text = (reply or "").strip()
        if not text:
            return ""
        if "```" in text:
            # 取第一个围栏内内容；无闭合围栏时取开头之后的所有行
            parts = text.split("```")
            body = parts[1] if len(parts) >= 2 else parts[-1]
            body = body.strip()
            # 去掉围栏首行的语言标记（python 等）
            first_nl = body.find("\n")
            if first_nl > 0 and not body[:first_nl].strip().startswith(
                ("def ", "class ", "try", "if", "for", "while", "with", "@", "#"),
            ):
                body = body[first_nl + 1:]
            return body.strip()
        # 无围栏：丢弃明显是解释性散文的首段（以中文/英文句子开头且无代码行）
        lines = text.splitlines()
        code_idx = 0
        for i, ln in enumerate(lines):
            s = ln.strip()
            if s and not s.startswith(("好的", "以下", "这是", "Here", "This ", "Sure")):
                code_idx = i
                break
        return "\n".join(lines[code_idx:]).strip()

    def _run_dgm_multi_candidate(
        self,
        observations: list[dict[str, Any]],
        round_num: int,
        result: dict[str, Any],
    ) -> bool:
        """DGM 式档案化多候选代码编辑（真实代码缺陷驱动）。

        对齐 Darwin Gödel Machine (ICLR 2026)：
        1. 观测只认真实代码缺陷（带 file/verifier/defect_id），不再是模拟工具故障；
        2. 每轮从全留档案按 DGM 权重采样 k 个父代（全员非零概率、惩罚多子代）；
        3. 确定性级联前置（Stage 0）：白名单/红线/缺陷仍存在/缺陷冷却，
           0.x 秒淘汰无效候选，不烧 LLM；
        4. Stage 1 复用现有隔离 worktree + 12 门机器链执行代码编辑；
        5. Stage 2 用只读确定性复验器 verify_defect 发放奖励分数，
           成功与失败分支一律入档（keep_all），供后续血缘复用。
        任一异常保守返回 False，回退原单候选主循环。
        """
        if not getattr(self, "_dgm_enabled", False):
            return False
        if getattr(self, "_executor", None) is None or getattr(self, "_adapter", None) is None:
            return False
        defects = [
            o for o in (observations or [])
            if isinstance(o, dict) and o.get("source") == "code_defect"
            and str(o.get("file") or "").endswith(".py")
        ]
        if not defects:
            return False
        try:
            from .llm_rsi import _self_modifiable_files_for_prompt
            from .target_localization import filter_protected_targets
            allowed = set(filter_protected_targets(_self_modifiable_files_for_prompt()))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DGM] 白名单获取失败，回退原循环: %s", exc)
            return False
        if not allowed:
            return False
        # 后端根可被注入（测试/嵌入式运行），默认从模块位置推导
        _root = getattr(self, "_dgm_backend_root", None) or \
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            k = max(1, min(4, int(os.environ.get("YZT_DGM_K", "2"))))
        except (TypeError, ValueError):
            k = 2
        archive = getattr(self, "_dgm_archive", None)
        if archive is None:
            archive = DgmArchive(getattr(self, "_base_data_dir", _root + "/auto_evolve/engine/data"))
            self._dgm_archive = archive

        # 去重 + 轮次确定性轮换，避免永远钉死同一批缺陷
        seen: set[str] = set()
        unique: list[dict[str, Any]] = []
        for d in defects:
            did = str(d.get("defect_id") or f"{d.get('kind')}:{d.get('file')}:{d.get('line')}")
            if did in seen:
                continue
            seen.add(did)
            unique.append(d)
        start = abs(int(round_num)) % len(unique)
        ordered = unique[start:] + unique[:start]
        # 同 defect_id 连续 2 次未采纳则短暂冷却，避免对不可修缺陷空烧算力
        recent = archive.all_entries()[-40:]
        selected: list[dict[str, Any]] = []
        for d in ordered:
            did = str(d.get("defect_id") or "")
            hist = [e for e in recent if e.get("defect_id") == did]
            if len(hist) >= 2 and not any(e.get("machine_adopted") for e in hist[-2:]):
                continue
            selected.append(d)
            if len(selected) >= k:
                break
        if not selected:
            return False

        parents = archive.sample_parents(len(selected))
        generation = int(archive.stats().get("generations", 0))
        cand_ids: list[str] = []
        adopted_ids: list[str] = []
        channels_used: list[str] = []
        windowed_ok_ids: list[str] = []
        actions_all: list[dict] = []
        stage_counts = Counter()
        emit(RSIEventType.OBSERVATION_MADE, round=round_num, count=len(observations))

        for idx, defect in enumerate(selected):
            parent = parents[idx] if idx < len(parents) else (parents[-1] if parents else {})
            parent_id = str(parent.get("id") or "initial")
            file_rel = str(defect["file"]).replace("\\", "/")
            did = str(defect.get("defect_id") or "")
            # DGM 策略变异：同一缺陷尝试不同编辑通道（论文实证「同一功能
            # 不同实现分数差 17 个点」，不能假设第一次写法就对）。
            strategy = ("improve_own_code" if idx % 2 == 0 else "modify_source_diff")
            base_row = {
                "parent_id": parent_id,
                "defect_id": did,
                "file": file_rel,
                "generation": generation,
                "round": round_num,
                "strategy": f"dgm_{strategy}",
            }
            # ── Stage 0: 确定性验证器前置（零 LLM 成本）──
            if file_rel not in allowed:
                stage_counts["stage0_not_allowed"] += 1
                archive.record(DgmCandidate(**base_row, score=0.0))
                continue
            still_present, _reason = verify_defect(_root, defect)
            if not still_present:
                stage_counts["stage0_already_fixed"] += 1
                continue
            parent_ctx = (
                f"父代 {parent_id} 历史得分={parent.get('score', 0.0)}，"
                f"已展开子代={parent.get('children_count', 0)}。"
                if parent_id != "initial" else "初始父代。"
            )
            hint = (
                f"真实代码缺陷 [{defect.get('kind')}] 位于 {file_rel}:{defect.get('line', 0)}："
                f"{str(defect.get('detail') or '')[:260]}。"
                f"确定性验收方式：{defect.get('verifier')}。"
                f"{parent_ctx}"
                "请仅做最小必要修复（优先 ≤10 行净改动），保留公开签名与既有分支，"
                "不得修改测试文件或验收器。"
            )
            proposal: dict[str, Any] = {
                "name": f"dgm_fix_{defect.get('kind')}_{Path(file_rel).stem}",
                "target": file_rel,
                "confidence": 0.85,
                "should_adopt": True,
                "weakness": {
                    "type": "code_defect",
                    "kind": defect.get("kind"),
                    "file": file_rel,
                    "line": defect.get("line", 0),
                    "detail": defect.get("detail"),
                    "defect_id": did,
                    "verifier": defect.get("verifier"),
                },
                "evolution_hint": {
                    "action": strategy,
                    "file_path": file_rel,
                    "hint": hint,
                },
                "_dgm_parent": parent_id,
                "_dgm_strategy": strategy,
                "_dgm_defect": defect,
            }
            kept, rejected, _localized = _fast_gate_proposals([proposal], allowed)
            if rejected:
                stage_counts["stage0_fast_gate"] += 1
                archive.record(DgmCandidate(**base_row, score=0.0))
                continue

            # 级联验收失败时的回滚基线（Stage 1 落地前的原始文本）
            original_text: Optional[str] = None
            try:
                original_text = (Path(_root) / file_rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                original_text = None
            # 行为探针基线：编辑前真实调用缺陷行所在函数（子进程，秒级），
            # 记录返回键集/异常；级联时与编辑后快照比对（防 897 式语义退化）
            probe_before: Optional[dict[str, Any]] = None
            try:
                probe_before = run_behavior_probe(
                    _root, file_rel, int(defect.get("line") or 0),
                )
            except Exception:  # noqa: BLE001
                probe_before = None
            # 编辑前受影响单测基线：预存失败不能归因于本次改动，否则
            # 所有候选都会被永久回滚（零采纳死锁）。无匹配测试时不跑。
            baseline_failed = False
            _base_tests = self._dgm_affected_tests(_root, file_rel)
            if _base_tests:
                try:
                    _t_base = float(os.environ.get("YZT_DGM_CASCADE_TIMEOUT", "240"))
                except (TypeError, ValueError):
                    _t_base = 240.0
                baseline_failed = not self._dgm_run_pytest(_root, _base_tests, _t_base)[0]
                if baseline_failed:
                    logger.info(
                        "[DGM] round=%d file=%s 受影响单测编辑前已有失败（预存回归，不阻断候选）",
                        round_num, file_rel,
                    )

            # ── Stage 1: 双通道 —— 窗口化小补丁（主）→ 机器链（回退）──
            # 2027-01-02 实测：连续 20 候选 no_py_target_files + 20 次
            # trivial_or_no_net_code_diff，弱模型在 proposal→动作→executor
            # 长链路上根本产不出 diff。窗口通道把链路压到最短（精准上下文
            # →只吐替换文本→确定性落盘→compile→verify），失败细分六类入档。
            windowed: Optional[dict[str, Any]] = None
            try:
                windowed = self._dgm_windowed_patch_attempt(
                    _root, defect, parent_ctx, round_num,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[DGM] 窗口通道异常 file=%s: %s", file_rel, exc)
                windowed = None
            entry_id = ""
            evo_actions: list = []
            windowed_ok = bool(windowed and windowed.get("applied"))
            channels_used.append("windowed" if windowed_ok else "machine_chain")
            if windowed is not None:
                stage_counts["stage1_windowed"] += 1
                base_row["strategy"] = "dgm_windowed"
                fail_class = str(windowed.get("fail_class") or "")
                if fail_class:
                    stage_counts[f"w_{fail_class}"] += 1
                    logger.info(
                        "[DGM] 窗口通道失败 file=%s class=%s detail=%s",
                        file_rel, fail_class, str(windowed.get("detail"))[:160],
                    )
            if not windowed_ok:
                # 回退通道：隔离 worktree + 12 门机器链（原路径）
                stage_counts["stage1_executed"] += 1
                stage_counts["stage1_windowed_fallback"] += 1
                try:
                    try:
                        _wt_parent = self._sample_parent_entry(round_num)
                        _wt_commit = str((_wt_parent or {}).get("code_commit") or "")
                    except Exception:  # noqa: BLE001
                        _wt_commit = ""
                    _can_wt = self._dgm_worktree_can_host(_root, _wt_commit, file_rel)
                    if not _can_wt:
                        stage_counts["stage1_live_fallback"] += 1
                    ret = self._adopt_and_archive(proposal, round_num, skip_worktree=not _can_wt)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[DGM] 候选执行异常 file=%s: %s", file_rel, exc)
                    ret = None
                if ret:
                    entry_id, evo_actions = ret
                    adopted_ids.append(entry_id)
                    actions_all.extend(evo_actions or [])

            # ── Stage 2: 只读确定性复验 → 奖励分数（RLVR）──
            if windowed_ok:
                stage_counts["stage1_windowed_ok"] += 1
                verifier_passed = True
                machine_adopted = True
                compiled = True
            else:
                still_after, _verify_reason = verify_defect(_root, defect)
                verifier_passed = not still_after
                machine_adopted = bool(entry_id)
                try:
                    compile((Path(_root) / file_rel).read_text(encoding="utf-8", errors="replace"), file_rel, "exec")
                    compiled = True
                except Exception:  # noqa: BLE001
                    compiled = False
            # ── Stage 2.5: 确定性级联验收（cascade evaluation）──
            # 对齐 AlphaEvolve/RLVR 级联评估：机器门+复验器通过后，先跑
            # 导入冒烟与受影响单测再计满分；失败即回滚本次落地，
            # 宁可零采纳也不把回归写进主链（不放宽任何最终质量门）。
            cascade: dict[str, Any] = {}
            if machine_adopted and verifier_passed:
                cascade = self._dgm_cascade_accept(
                    _root, file_rel, baseline_failed,
                    original_text=original_text,
                    probe_before=probe_before,
                    defect_line=int(defect.get("line") or 0),
                )
                if cascade.get("passed"):
                    stage_counts["stage2_cascade_passed"] += 1
                    logger.info(
                        "[DGM] 级联验收通过 file=%s stage=%s",
                        file_rel, cascade.get("stage"),
                    )
                else:
                    logger.warning(
                        "[DGM] 级联验收失败 file=%s stage=%s detail=%s → 回滚",
                        file_rel, cascade.get("stage"), str(cascade.get("detail"))[:180],
                    )
                    if windowed_ok:
                        stage_counts["w_gate_fail"] += 1
                    if original_text is not None:
                        try:
                            (Path(_root) / file_rel).write_text(original_text, encoding="utf-8")
                            stage_counts["stage2_cascade_rollback"] += 1
                        except OSError:
                            stage_counts["stage2_rollback_failed"] += 1
                    else:
                        stage_counts["stage2_rollback_no_baseline"] += 1
                    machine_adopted = False
                    if entry_id in adopted_ids:
                        adopted_ids.remove(entry_id)
            if machine_adopted and verifier_passed:
                score = 1.0
            elif machine_adopted:
                score = 0.75
            elif verifier_passed:
                score = 0.35  # 未过机器门不得给高分，防奖励黑客
            elif compiled:
                score = 0.1
            else:
                score = 0.0
            if cascade and not cascade.get("passed"):
                score = 0.05  # 曾落地但级联失败被回滚：入档供谱系参考，不给高分
            cid = archive.record(DgmCandidate(
                **base_row,
                score=score,
                compiled=compiled,
                verifier_passed=verifier_passed,
                machine_adopted=machine_adopted,
                entry_id=entry_id,
            ))
            if cid:
                cand_ids.append(cid)
            # 窗口通道修复已直接落 live 主树，无需 _land_adopted_source；
            # 仅在级联验收通过（machine_adopted 仍为 True）后计为完成
            if windowed_ok and machine_adopted and cid:
                windowed_ok_ids.append(cid)
            logger.info(
                "[DGM] round=%d gen=%d parent=%s file=%s defect=%s "
                "machine_adopted=%s verifier_passed=%s score=%.2f",
                round_num, generation, parent_id, file_rel, did,
                machine_adopted, verifier_passed, score,
            )

        archive.record_generation(generation, round_num, cand_ids, adopted_ids=adopted_ids)
        result["dgm"] = {
            "k": len(selected),
            "generation": generation,
            "parents": [str(p.get("id") or "initial") for p in parents[:len(selected)]],
            "defects": [str(d.get("defect_id") or "") for d in selected],
            "strategies": [
                ("improve_own_code" if i % 2 == 0 else "modify_source_diff")
                for i in range(len(selected))
            ],
            "channels": list(channels_used),
            "adopted": list(adopted_ids) + list(windowed_ok_ids),
            "stage_counts": dict(stage_counts),
            "archive": archive.stats(),
        }
        if adopted_ids:
            self._land_adopted_source(adopted_ids, round_num, result)
            result["adopted"] = list(adopted_ids) + list(windowed_ok_ids)
            result["evolution_actions"] = actions_all
            result["improvement_score"] = self._calculate_improvement(result)
            result["phase"] = "completed"
            emit(
                RSIEventType.CYCLE_COMPLETE,
                round=round_num, adopted=len(adopted_ids),
                improvement=result["improvement_score"],
                observations=len(observations), weaknesses=0, proposals=len(selected),
            )
        elif windowed_ok_ids:
            # 窗口通道修复已直接落盘（无 worktree entry），同样计为完成
            result["adopted"] = list(windowed_ok_ids)
            result["evolution_actions"] = actions_all
            result["improvement_score"] = self._calculate_improvement(result)
            result["phase"] = "completed"
            emit(
                RSIEventType.CYCLE_COMPLETE,
                round=round_num, adopted=len(windowed_ok_ids),
                improvement=result["improvement_score"],
                observations=len(observations), weaknesses=0, proposals=len(selected),
            )
        else:
            result["phase"] = "skipped_no_proposals"
            emit(
                RSIEventType.CYCLE_COMPLETE,
                round=round_num, adopted=0, improvement=0.0,
                observations=len(observations), weaknesses=0, proposals=0,
            )
        return True

    @staticmethod
    def _dgm_affected_tests(backend_root: str, file_rel: str) -> list[Path]:
        """定位文本中引用了目标模块名的单测文件（≤3 个，确定性排序）。

        2027-01-02 扩展：搜索范围从 tests/unit/auto_evolve 扩到整个
        tests/ 树（round 897 实测 world_model 只有弱覆盖的根因之一：
        相关测试分布在 tests/unit/auto_evolve 之外的子目录）。仍然
        词边界正则匹配，避免短 stem 误伤无关文件。
        """
        root = Path(backend_root)
        stem = Path(file_rel).stem
        tests_root = root / "tests"
        out: list[Path] = []
        if not tests_root.is_dir():
            return out
        try:
            pat = re.compile(
                rf"engine[./]{re.escape(stem)}\b"
                rf"|from\s+[\w.]*engine\s+import[^#\n]*\b{re.escape(stem)}\b"
            )
            for p in sorted(tests_root.rglob("test_*.py")):
                try:
                    if pat.search(p.read_text(encoding="utf-8", errors="replace")):
                        out.append(p)
                except OSError:
                    continue
                if len(out) >= 3:
                    break
        except OSError:
            return []
        return out

    def _dgm_run_pytest(
        self,
        backend_root: str,
        test_files: list[Path],
        timeout: float,
    ) -> tuple[bool, str]:
        """运行指定单测文件（有界超时）。返回 (是否全绿, 输出尾部)。"""
        import subprocess as _sp
        import sys as _sys

        root = Path(backend_root)
        venv_py = root / ".venv" / "Scripts" / "python.exe"
        py = str(venv_py) if venv_py.is_file() else _sys.executable
        try:
            proc = _sp.run(
                [py, "-m", "pytest", "-q", *[str(p) for p in test_files]],
                cwd=str(root), capture_output=True, text=True,
                timeout=timeout, encoding="utf-8", errors="replace",
            )
        except (_sp.TimeoutExpired, OSError) as exc:
            return False, str(exc)[:200]
        tail = ((proc.stdout or "") + (proc.stderr or ""))[-300:]
        return proc.returncode == 0, tail

    def _dgm_cascade_accept(
        self,
        backend_root: str,
        file_rel: str,
        baseline_failed: bool,
        original_text: Optional[str] = None,
        probe_before: Optional[dict[str, Any]] = None,
        defect_line: int = 0,
    ) -> dict[str, Any]:
        """确定性级联验收（cascade evaluation）：导入冒烟 → 受影响单测。

        对齐 AlphaEvolve/RLVR 的级联评估：便宜且定向的验证器先行，
        全量 fitness 只留给通过者。本方法只做**判定**，不发放奖励、
        不自改验收器；回滚决策由调用方执行。

        baseline_failed：编辑**前**受影响单测就已失败（预存回归）。
        此时编辑后失败不能归因于本次改动，视为通过（带标注），
        否则预存失败会让所有候选永远被回滚（零采纳死锁）。
        异常/超时一律保守按失败处理（触发回滚）。
        """
        import subprocess as _sp
        import sys as _sys

        root = Path(backend_root)
        venv_py = root / ".venv" / "Scripts" / "python.exe"
        py = str(venv_py) if venv_py.is_file() else _sys.executable
        try:
            timeout = float(os.environ.get("YZT_DGM_CASCADE_TIMEOUT", "240"))
        except (TypeError, ValueError):
            timeout = 240.0
        # 0) 签名漂移探针（防奖励黑客）：候选提示词承诺保留既有签名，
        #    round 897 实测候选改签名+换返回键，骗过 13 门机器链与受影响单测。
        if original_text is not None:
            try:
                _edited = (root / file_rel).read_text(encoding="utf-8", errors="replace")
                _drift = signature_drift(original_text, _edited)
            except OSError:
                _drift = None
            if _drift:
                return {
                    "passed": False, "stage": "signature_drift",
                    "detail": _drift[:300],
                }
        # 0.5) 行为探针（调用点契约）：签名不动也可能语义退化（897 标本
        #     的下半段——返回键集被换掉、运行时静默降级）。编辑前快照
        #     probe_before 已在候选循环抓取，此处取编辑后快照比对。
        if probe_before is not None:
            try:
                probe_after = run_behavior_probe(root, file_rel, int(defect_line or 0))
                stable, why = compare_probes(probe_before, probe_after)
            except Exception:  # noqa: BLE001
                stable, why = True, "probe_error"
            if not stable:
                return {
                    "passed": False, "stage": "behavior_probe",
                    "detail": why[:300],
                }
        # 1) 导入冒烟：落地后的模块必须可导入（编辑前的可导入性由机器门保证）
        try:
            mod = file_rel[:-3].replace("/", ".")
            smoke = _sp.run(
                [py, "-c", f"import {mod}"], cwd=str(root),
                capture_output=True, text=True,
                timeout=max(10.0, min(60.0, timeout)),
                encoding="utf-8", errors="replace",
            )
            if smoke.returncode != 0:
                return {
                    "passed": False, "stage": "import_smoke",
                    "detail": ((smoke.stderr or "") + (smoke.stdout or ""))[-300:],
                }
        except (_sp.TimeoutExpired, OSError) as exc:
            return {"passed": False, "stage": "import_smoke", "detail": str(exc)[:200]}
        # 2) 受影响单测（≤3 个文件，有界超时；无匹配测试视为通过并标注）
        test_files = self._dgm_affected_tests(backend_root, file_rel)
        if not test_files:
            return {"passed": True, "stage": "affected_tests", "detail": "no_tests_matched"}
        ok, tail = self._dgm_run_pytest(backend_root, test_files, timeout)
        return {
            "passed": ok or baseline_failed,
            "stage": "affected_tests",
            "test_files": [p.name for p in test_files],
            "baseline_failed": bool(baseline_failed),
            "detail": tail,
        }

    def _apply_meta_gate_precheck(self) -> Optional[dict]:
        """轮间元进化门只读预检：限速冷却时告知提示词改非引擎目标，避免白烧反思算力。"""
        try:
            from .meta_evolution_gate import MetaEvolutionGate
            from .llm_rsi import set_meta_gate_block
            _root = Path(__file__).resolve().parents[2]
            res = MetaEvolutionGate(str(_root)).precheck()
            wait = 0
            if not res.passed:
                wait = int((res.details or {}).get("wait_sec", 0) or 0)
            set_meta_gate_block(wait)
            if not res.passed:
                logger.info(
                    "[元门预检] 瞬态门 %s: %s（剩余 %ds）→ 提示词降级为非引擎目标",
                    res.rule_id, res.reason, wait,
                )
                return {"rule_id": res.rule_id, "wait_sec": wait, "reason": res.reason}
        except Exception as exc:  # noqa: BLE001
            logger.debug("[元门预检] 异常（忽略，不阻断）: %s", exc)
        return None

    def _reflection_precheck(self, observations: list[dict[str, Any]], round_num: int) -> bool:
        """验证器前置（RLVR 级联评估）：在昂贵的 LLM 反思之前短路必然无效的输入。

        生产实测（2027-01-02，887 轮）：629 轮零候选、574 轮被 0.0s 的目标快筛
        短路，却先烧掉约 50s/轮 LLM 反思；观测源 negatves.jsonl 168 条模拟外部
        工具故障长期不变，同一 prompt 反复得到同一批弱点。

        短路条件（两条，均确定性、可审计、异常保守放行）：
          1. 可自改目标白名单为空（限速门/保护集生效），反思产物无落地路径；
          2. 输入指纹与上轮成功反思完全相同：观测 + 元发现 + 导师目标 + 门禁状态均未变。
        返回 True 表示跳过本轮 LLM 反思（不修改任何产物，只省算力）。
        """
        try:
            from .llm_rsi import _self_modifiable_files_for_prompt
            allowed = _self_modifiable_files_for_prompt()
        except Exception:  # noqa: BLE001 - 无法判定时保守放行
            allowed = ["unknown"]
        if not allowed:
            logger.info(
                "[ReflectPrecheck] round=%d skipped=1 reason=no_modifiable_target", round_num,
            )
            return True

        raw = os.environ.get("YZT_REFLECT_STALE_SKIP", "1").strip().lower()
        if raw in ("0", "false", "no", "off"):
            return False

        meta_fp = ""
        try:
            from .meta_finding_ledger import load_open_meta_findings
            meta_fp = "|".join(
                f"{f.get('finding_id', '')}:{f.get('rule_id', '')}"
                for f in load_open_meta_findings(max_items=6)
            )
        except Exception:  # noqa: BLE001
            meta_fp = ""
        try:
            from .llm_rsi import meta_gate_block_remaining
            gate_wait = int(meta_gate_block_remaining())
        except Exception:  # noqa: BLE001
            gate_wait = 0
        basis = json.dumps(
            {
                "observations": observations or [],
                "meta": meta_fp,
                "mentor": str(getattr(getattr(self, "_adapter", None), "mentor_goal", "") or ""),
                "gate_wait": gate_wait,
                "allowed_n": len(allowed),
            },
            ensure_ascii=False, sort_keys=True, default=str,
        )
        fp = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]
        last_fp = getattr(self, "_last_observation_fingerprint", "")
        self._last_observation_fingerprint = fp
        if last_fp == fp:
            logger.info(
                "[ReflectPrecheck] round=%d skipped=1 skipped_stale_observations=1 "
                "reason=stale_observations fp=%s",
                round_num, fp,
            )
            return True
        return False

    def _reflect(self, observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Phase 2: 从观测中分析弱点。

        如果注入了 LLM 适配器，优先使用 LLM 驱动反思；
        否则使用内置的规则式反思。
        """
        # LLM 驱动反思（同步调用 + 异常降级）
        # 注意：llama.cpp 不支持并发推理，ThreadPoolExecutor 超时会导致
        # 后台推理线程仍在运行时新调用并发访问 → access violation 崩溃。
        # 因此改用同步直接调用 + try/except 异常捕获 + max_tokens 限时长。
        _t0 = time.monotonic()
        def _elapsed() -> float:
            return round(time.monotonic() - _t0, 1)
        if self._adapter is not None:
            logger.info("reflect[%.1fs] LLM反思开始", _elapsed())
            try:
                llm_weaknesses = self._adapter.reflect(observations)
                logger.info("reflect[%.1fs] LLM反思完成: %d 条弱点", _elapsed(), len(llm_weaknesses) if llm_weaknesses else 0)
            except Exception as exc:
                logger.warning("reflect[%.1fs] LLM反思异常: %s，降级为规则反思", _elapsed(), exc)
                llm_weaknesses = []
            if llm_weaknesses:
                # 导师目标弱点必须置顶：LLM 反思常被"最响"的历史故障信号带偏
                # （如连接超时），忽略导师指引，导致对旧 infra 故障反复空转、
                # 被预筛拒绝。确保每轮都朝导师目标推进。
                merged = self._merge_mentor_weakness(observations, llm_weaknesses)
                # 修复：LLM 分支原先在这里提前 return，绕过下方冷却过滤。
                # 结果 LLM 可以反复选中冷却中的弱点，执行失败后 record_result
                # 又把 cooldown_remaining 重置为 10 → 永久冷却（实测 50+ 类型）
                # 注意：导师弱点本身不进 CooldownEntry，不会被过滤。
                merged = self._filter_cooled_with_innovation_slot(merged)
                try:
                    merged = self._weakness_cooldown.rank_by_cmp(
                        merged, round_num=self._round,
                    )
                except Exception as exc:
                    logger.warning("HGM 弱点重排异常(保持原序): %s", exc)
                return merged
            # LLM 返回空则降级为规则

        # 规则式反思
        weaknesses: list[dict[str, Any]] = []

        # P0-3: 失败分类器——查询历史失败模式指导反思方向
        if self._failure_classifier is not None:
            try:
                fc_stats = self._failure_classifier.stats
                if fc_stats.get("total_failures", 0) > 0:
                    # 将高频失败target注入反思弱点
                    for target, count in fc_stats.get("top_failed_targets", [])[:3]:
                        strategy = self._failure_classifier.get_strategy_for_target(target)
                        weaknesses.append({
                            "type": "failure_pattern",
                            "target": target,
                            "failure_count": count,
                            "suggested_strategy": strategy or "",
                            "severity": min(1.0, count / 5.0),
                            "source": "failure_classifier",
                        })
            except Exception as exc:
                logger.debug("失败分类器反思注入异常: %s", exc)

        try:
            # 按工具名聚类统计失败
            tool_fails: Counter = Counter()
            for obs in observations:
                if obs.get("source") == "feedback" and obs.get("tool"):
                    tool_fails[obs["tool"]] += 1

            for tool, count in tool_fails.most_common(5):
                if count >= 2:
                    weaknesses.append({
                        "type": "tool_repeated_failure",
                        "tool": tool,
                        "count": count,
                        "severity": min(1.0, count / 10.0),
                    })

            # 类型化失败账本（error_ledger）此前只喂 LLM 反思；LLM 不可用/
            # 返回空时这 7~10 条真实失败被规则反思完全忽略，直接产出
            # weaknesses=0。按 tool 合并成 tool_repeated_failure，复用已有
            # 规则提议路径，不新增死类型。
            error_tools: Counter = Counter()
            for obs in observations:
                if obs.get("source") == "error_ledger" and obs.get("tool"):
                    error_tools[str(obs["tool"])] += 1
            for tool, count in error_tools.most_common(5):
                weaknesses.append({
                    "type": "tool_repeated_failure",
                    "tool": tool,
                    "count": count,
                    "severity": min(1.0, 0.3 + count * 0.1),
                    "source": "error_ledger",
                })

            # 从自愈候选中提取
            for obs in observations:
                if obs.get("source") == "self_heal":
                    cand = obs.get("candidate", {})
                    weaknesses.append({
                        "type": "open_fix_candidate",
                        "signature": cand.get("failure_signature", ""),
                        "root_cause": cand.get("root_cause", ""),
                        "confidence": cand.get("confidence", 0.0),
                    })

            # 从技能候选中提取
            for obs in observations:
                if obs.get("source") == "skill_candidate":
                    skill = obs.get("skill", {})
                    weaknesses.append({
                        "type": "skill_candidate_ready",
                        "name": skill.get("name", ""),
                        "intent": skill.get("intent", ""),
                        "confidence": skill.get("confidence", 0.0),
                    })

            # 从代码质量扫描中提取
            for obs in observations:
                if obs.get("source") == "code_scan":
                    weaknesses.append({
                        "type": "code_quality",
                        "kind": obs.get("kind", ""),
                        "file": obs.get("file", ""),
                        "detail": obs.get("detail", ""),
                        "severity": obs.get("severity", 0.3),
                    })

            # 从导师目标中提取
            for obs in observations:
                if obs.get("source") == "mentor":
                    weaknesses.append({
                        "type": "mentor_directive",
                        "goal": obs.get("goal", ""),
                        "detail": obs.get("detail", ""),
                        "severity": obs.get("severity", 0.8),
                    })

            # PAW 融合：从伪程序观测信号中提取弱点
            for obs in observations:
                if obs.get("source") != "pseudo_program":
                    continue
                kind = obs.get("kind", "")
                if kind == "low_success_rate":
                    weaknesses.append({
                        "type": "pp_low_success",
                        "program_id": obs.get("program_id", ""),
                        "spec": obs.get("spec", ""),
                        "task_type": obs.get("task_type", ""),
                        "uses": obs.get("uses", 0),
                        "success_rate": obs.get("success_rate", 0),
                        "failures": obs.get("failures", 0),
                        "detail": obs.get("detail", ""),
                        "severity": obs.get("severity", 0.5),
                    })
                elif kind == "unused_program":
                    weaknesses.append({
                        "type": "pp_unused",
                        "program_id": obs.get("program_id", ""),
                        "spec": obs.get("spec", ""),
                        "task_type": obs.get("task_type", ""),
                        "version": obs.get("version", 1),
                        "detail": obs.get("detail", ""),
                        "severity": obs.get("severity", 0.3),
                    })
                elif kind == "priority_too_low":
                    weaknesses.append({
                        "type": "pp_priority_low",
                        "program_id": obs.get("program_id", ""),
                        "spec": obs.get("spec", ""),
                        "task_type": obs.get("task_type", ""),
                        "priority": obs.get("priority", 2.0),
                        "uses": obs.get("uses", 0),
                        "detail": obs.get("detail", ""),
                        "severity": obs.get("severity", 0.4),
                    })

            # PAW 资产提升：高频使用的 PAW → 底层源码
            for obs in observations:
                if obs.get("source") != "paw_asset":
                    continue
                if obs.get("kind") == "high_frequency_promotion_candidate":
                    weaknesses.append({
                        "type": "paw_high_frequency",
                        "program_id": obs.get("program_id", ""),
                        "name": obs.get("name", ""),
                        "spec": obs.get("spec", ""),
                        "asset_type": obs.get("asset_type", ""),
                        "layer": obs.get("layer", ""),
                        "mount_count": obs.get("mount_count", 0),
                        "health_score": obs.get("health_score", 0),
                        "verification_score": obs.get("verification_score", 0),
                        "content": obs.get("content", ""),
                        "detail": obs.get("detail", ""),
                        "severity": obs.get("severity", 0.6),
                    })
        except Exception as exc:
            logger.warning("反思阶段异常: %s", exc)

        # B5: 因果分析增强 — 对失败类弱点进行因果审计
        if self._causal_analyzer is not None:
            try:
                failure_obs = [obs for obs in observations
                               if obs.get("source") in ("feedback", "self_heal", "error")
                               or obs.get("severity", 0) >= 0.5]
                if failure_obs:
                    for w in weaknesses:
                        w_target = w.get("tool", w.get("target", ""))
                        if w_target and w.get("severity", 0) >= 0.3:
                            report = self._causal_analyzer.analyze_sync(failure_obs, w_target)
                            w["causal_report"] = report.to_dict()
                            logger.info("B5 因果分析: target=%s root_causes=%d confidence=%.2f",
                                        w_target, len(report.root_causes), report.confidence)
            except Exception as exc:
                logger.warning("B5 因果分析异常(已吞掉): %s", exc)

        # 应用弱点冷却过滤：跳过冷却中的弱点类型
        weaknesses = self._filter_cooled_with_innovation_slot(weaknesses)
        # HGM 类型级 CMP Thompson 重排（2026-12-03）：历史高产出的弱点类型
        # 优先进入提案上下文（weaknesses[:3] 直接决定 LLM 看到什么），
        # 只排序不丢弃，与冷却硬过滤正交互补
        try:
            weaknesses = self._weakness_cooldown.rank_by_cmp(
                weaknesses, round_num=self._round,
            )
        except Exception as exc:
            logger.warning("HGM 弱点重排异常(保持原序): %s", exc)

        return weaknesses

    def _merge_mentor_weakness(
        self,
        observations: list[dict[str, Any]],
        weaknesses: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """把导师目标弱点注入到 LLM 反思结果最前（导师指引优先）。

        LLM 反思常被历史故障观测带偏（severity 更高），导师目标即使注入
        观测也会被忽略，导致系统反复对旧 infra 故障空转且被预筛拒绝。
        导师弱点 severity 置 1.0，确保 propose/validate 始终优先处理。
        """
        if not self._mentor_goal:
            return weaknesses
        if any(w.get("type") == "mentor_directive" for w in weaknesses):
            return weaknesses
        for obs in observations:
            if obs.get("source") == "mentor":
                mentor_w = {
                    "type": "mentor_directive",
                    "goal": obs.get("goal") or self._mentor_goal,
                    "detail": obs.get("detail") or f"导师目标: {self._mentor_goal}",
                    "severity": 1.0,
                }
                return [mentor_w] + weaknesses
        return weaknesses

    def _mentor_proposal(
        self,
        weaknesses: list[dict[str, Any]],
        existing: list[dict[str, Any]],
    ) -> Optional[dict[str, Any]]:
        """若 LLM 提案遗漏导师目标，返回规则式 mentor_self_improve 提案；否则 None。"""
        from .llm_rsi import _extract_mentor_target
        mentor_w = next((w for w in weaknesses if w.get("type") == "mentor_directive"), None)
        if mentor_w is None:
            return None
        goal = mentor_w.get("goal") or self._mentor_goal or ""
        if not goal:
            return None
        target = _extract_mentor_target(goal)
        # 已有导师提案则不重复附加。注意：LLM 的弱尝试（如空 target /
        # fix_unknown_*）不抑制规则式兜底，避免导师目标被"伪提案"挡掉。
        for p in existing:
            if p.get("name") == "mentor_self_improve" or p.get("target") in (target, "rsi_self"):
                return None
        _hint_params: dict[str, Any] = {"hint": goal}
        if target != "rsi_self":
            _hint_params["file_path"] = target
        return {
            "name": "mentor_self_improve",
            "target": target,
            "remedy": f"按导师目标自改进: {goal}",
            "weakness": mentor_w,
            "confidence": 0.9,
            "evolution_hint": {
                "action": "improve_own_code",
                "target": target,
                "params": _hint_params,
            },
        }

    def _propose(self, weaknesses: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Phase 3: 基于弱点生成改进候选。

        如果注入了 LLM 适配器，优先使用 LLM 驱动提议；
        否则使用内置的规则式提议。

        L2 策略层接入：在提议前查询 meta_learning 推荐策略，
        将策略提示注入到候选中，使提议方向受历史学习轨迹引导。
        """
        # 获取已被标记为无效的 (action_type, target) 集合，用于过滤
        _ineffective_set: set[tuple[str, str]] = set()
        if self._evo_state is not None and hasattr(self._evo_state, "ineffective_targets"):
            _ineffective_set = self._ineffective_pairs_blocking()

        # ── L2 策略层：查询推荐策略 ──
        _strategy_hint = ""
        _strategy_name = ""
        _strategy_confidence = 0.0
        # P3 误差前沿：从真实 archive 的失败分布定位卡点，注入提议上下文。
        # FRONTIERSD 的核心是把教学集中在「当前挡路的那一关」，而非全仓漫撒。
        try:
            from .error_frontier import format_frontier_hint
            _frontier_hint = format_frontier_hint()
            if _frontier_hint:
                _strategy_hint = (_strategy_hint + " " + _frontier_hint).strip()
                logger.info("[误差前沿] %s", _frontier_hint)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[误差前沿] 定位异常: %s", exc)
        if getattr(self, "_meta_learning", None) is not None:
            try:
                _strategy_name, _strategy_confidence = self._meta_learning.recommend_strategy(
                    task_type=self._current_direction(),
                    context={"weaknesses": weaknesses[:3]},
                )
                _strategy_hint = (
                    f"[Meta-Learning推荐策略: {_strategy_name}, "
                    f"置信度: {_strategy_confidence:.2f}]"
                )
                logger.info(
                    "L2策略注入: strategy=%s confidence=%.2f direction=%s",
                    _strategy_name, _strategy_confidence, self._current_direction(),
                )
            except Exception as exc:
                logger.debug("L2策略推荐异常（降级为无策略）: %s", exc)

        # LLM 驱动提议（同步调用 + 异常降级）
        # 注意：llama.cpp 不支持并发推理，不能用 ThreadPoolExecutor 超时。
        _t0 = time.monotonic()
        def _elapsed() -> float:
            return round(time.monotonic() - _t0, 1)
        if self._adapter is not None:
            logger.info("propose[%.1fs] LLM提议开始", _elapsed())
            try:
                llm_proposals = self._adapter.propose(weaknesses)
                logger.info("propose[%.1fs] LLM提议完成: %d 条候选", _elapsed(), len(llm_proposals) if llm_proposals else 0)
            except Exception as exc:
                logger.warning("propose[%.1fs] LLM提议异常: %s，降级为规则提议", _elapsed(), exc)
                llm_proposals = []
            if llm_proposals:
                # 去重检查 + 无效动作过滤
                filtered = []
                for p in llm_proposals:
                    if not self.archive.is_duplicate(
                        p.get("remedy", ""),
                        target=str(p.get("target", "") or ""),
                    ):
                        # 检查是否匹配无效动作
                        _p_type = p.get("action", p.get("name", ""))
                        _p_target = p.get("target", "")
                        # 防御性归一化：LLM 可能把 action/target 输出为列表
                        # （如多目标 target=["a","b"]），列表不可哈希，构造元组查
                        # _ineffective_set（set）时抛 TypeError 致整轮报废
                        # （实测第 1412/1413 轮 crash）。统一强转字符串保证可哈希。
                        if not isinstance(_p_type, str):
                            _p_type = str(_p_type)
                        if not isinstance(_p_target, str):
                            _p_target = str(_p_target)
                        if (_p_type, _p_target) in _ineffective_set:
                            logger.debug("LLM 候选匹配无效动作，跳过: %s -> %s", _p_type, _p_target)
                            continue
                        # ── 阶段 2.3/2.4：策略升级硬拦截 ──
                        # 同一目标 + 同一策略类别连续失败达阈值 → 丢弃本候选。
                        #
                        # **为什么必须硬拦而不是只靠提示**：实测 104 次重试，
                        # 每次的措辞都不同（语义判重一度也拦不住），但**动作
                        # 类别与目标完全相同** —— 这是唯一稳定的判别维度。
                        # 弱模型收到"别再这么改"的提示后会换个说法再提，
                        # 所以必须在代码层丢弃。
                        #
                        # 对应 Corrective Trace 的规则："第二次必须说明改变了
                        # 哪个条件；若观察、动作与结果都没差异，第三次就不该
                        # 只是再次相信自己。"
                        if self._should_drop_for_repetition(_p_type, _p_target):
                            logger.info(
                                "[策略升级] 丢弃重复策略候选: %s -> %s"
                                "（该目标同一策略已连续失败达阈值）",
                                _p_type, _p_target,
                            )
                            continue
                        filtered.append(p)
                    else:
                        logger.debug("LLM 候选与历史重复，跳过: %s", p.get("name"))
                if filtered:
                    # 导师提案兜底：LLM 提议可能又只挑"最响"的旧故障而忽略导师
                    # 指引（被预筛拒绝 → 空转）。若存在导师弱点但 LLM 未产出
                    # 对应提案，则附加规则式 mentor_self_improve（置信度 0.9）。
                    mentor_proposal = self._mentor_proposal(weaknesses, filtered)
                    if mentor_proposal is not None:
                        filtered.append(mentor_proposal)
                    # L2 策略标注：将推荐策略注入每个候选
                    if _strategy_hint:
                        for p in filtered:
                            p.setdefault("meta_strategy", _strategy_name)
                            p.setdefault("meta_strategy_confidence", _strategy_confidence)
                            p.setdefault("strategy_hint", _strategy_hint)
                    # ── World Model 预筛选 ──
                    # 在送入验证前，用世界模型快速模拟每个候选的预期效果，
                    # 过滤掉模拟置信度低于阈值的候选（节省验证阶段成本）。
                    if getattr(self, "_world_model", None) is not None and len(filtered) > 1:
                        filtered = self._world_model_prefilter(filtered)
                    return filtered
            # LLM 返回空则降级为规则

        # 规则式提议
        proposals: list[dict[str, Any]] = []

        for w in weaknesses:
            try:
                if w["type"] == "tool_repeated_failure":
                    remedy = (
                        f"1) 检查 {w['tool']} 的入参 schema 与必填项；\n"
                        f"2) 增加重试/超时与降级路径；\n"
                        f"3) 向 auto_evolve 提交 Skill 候选补齐。"
                    )
                    # 去重检查
                    if self.archive.is_duplicate(
                        remedy, target=str(w.get("target", "") or ""),
                    ):
                        logger.debug("候选与历史重复，跳过: %s", w["tool"])
                        continue
                    proposals.append({
                        "name": f"fix_{w['tool']}_robustness",
                        "target": w["tool"],
                        "remedy": remedy,
                        "weakness": w,
                        "confidence": min(0.95, w["severity"] * 0.8),
                    })

                elif w["type"] == "open_fix_candidate":
                    proposals.append({
                        "name": f"adopt_fix_{w.get('signature', 'unknown')[:20]}",
                        "target": "self_heal_candidate",
                        "remedy": w.get("root_cause", ""),
                        "weakness": w,
                        "confidence": w.get("confidence", 0.0),
                    })

                elif w["type"] == "skill_candidate_ready":
                    proposals.append({
                        "name": f"adopt_skill_{w.get('name', 'unknown')}",
                        "target": "skill",
                        "remedy": f"采纳提炼出的技能: {w.get('name')}",
                        "weakness": w,
                        "confidence": w.get("confidence", 0.0),
                    })

                elif w["type"] == "code_quality":
                    kind = w.get("kind", "")
                    file_path = w.get("file", "")
                    detail = w.get("detail", "")
                    hint = {}
                    if kind == "missing_version_in_title":
                        hint = {
                            "action": "modify_source_diff",
                            "target": file_path,
                            "params": {
                                "file_path": file_path,
                                "old_text": "<title>衍智体</title>",
                                "new_text": "<title>衍智体 v2.5.0</title>",
                            },
                        }
                    proposals.append({
                        "name": f"fix_code_{kind}",
                        "target": file_path,
                        "remedy": f"修复代码质量问题: {detail}",
                        "weakness": w,
                        "confidence": 0.85,
                        "evolution_hint": hint,
                    })

                elif w["type"] == "mentor_directive":
                    goal = w.get("goal", "")
                    from .llm_rsi import _extract_mentor_target
                    target = _extract_mentor_target(goal)
                    _hint_params: dict[str, Any] = {"hint": goal}
                    if target != "rsi_self":
                        _hint_params["file_path"] = target
                    proposals.append({
                        "name": "mentor_self_improve",
                        "target": target,
                        "remedy": f"按导师目标自改进: {goal}",
                        "weakness": w,
                        "confidence": 0.9,
                        "evolution_hint": {
                            "action": "improve_own_code",
                            "target": target,
                            "params": _hint_params,
                        },
                    })

                elif w["type"] == "pp_low_success":
                    program_id = w.get("program_id", "")
                    spec = w.get("spec", "")
                    success_rate = w.get("success_rate", 0)
                    failures = w.get("failures", 0)
                    remedy = (
                        f"1) 分析伪程序 '{spec[:40]}' 的失败模式（{failures} 次失败）；\n"
                        f"2) 为失败率高的步骤增加 on_error 策略（retry_once → fallback_heuristic）；\n"
                        f"3) 将不可靠工具加入 avoid_tools 列表；\n"
                        f"4) 降低 priority 以减少自动调用，等待重新编译。"
                    )
                    if self.archive.is_duplicate(
                        remedy, target=str(w.get("target", "") or ""),
                    ):
                        logger.debug("伪程序优化候选与历史重复，跳过: %s", program_id)
                        continue
                    proposals.append({
                        "name": f"optimize_pp_{program_id[:16]}",
                        "target": f"pseudo_program:{program_id}",
                        "remedy": remedy,
                        "weakness": w,
                        "confidence": min(0.95, 0.6 + failures * 0.05),
                        "evolution_hint": {
                            "action": "optimize_pseudo_program",
                            "target": program_id,
                            "params": {
                                "program_id": program_id,
                                "adjustments": {
                                    "on_error_strategy": "fallback_heuristic",
                                    "priority_delta": -0.5,
                                },
                            },
                        },
                    })

                elif w["type"] == "pp_unused":
                    program_id = w.get("program_id", "")
                    spec = w.get("spec", "")
                    remedy = (
                        f"伪程序 '{spec[:40]}' 已编译但未被使用，"
                        f"检查 retriever 的匹配逻辑或提升 priority。"
                    )
                    proposals.append({
                        "name": f"promote_pp_{program_id[:16]}",
                        "target": f"pseudo_program:{program_id}",
                        "remedy": remedy,
                        "weakness": w,
                        "confidence": 0.6,
                        "evolution_hint": {
                            "action": "optimize_pseudo_program",
                            "target": program_id,
                            "params": {
                                "program_id": program_id,
                                "adjustments": {
                                    "priority_delta": +1.0,
                                },
                            },
                        },
                    })

                elif w["type"] == "pp_priority_low":
                    program_id = w.get("program_id", "")
                    priority = w.get("priority", 2.0)
                    uses = w.get("uses", 0)
                    remedy = (
                        f"伪程序优先级 {priority:.1f} 过低但仍有 {uses} 次使用，"
                        f"重置 priority 到 2.0 以恢复公平竞争。"
                    )
                    proposals.append({
                        "name": f"reset_priority_pp_{program_id[:16]}",
                        "target": f"pseudo_program:{program_id}",
                        "remedy": remedy,
                        "weakness": w,
                        "confidence": 0.7,
                        "evolution_hint": {
                            "action": "optimize_pseudo_program",
                            "target": program_id,
                            "params": {
                                "program_id": program_id,
                                "adjustments": {
                                    "priority_set": 2.0,
                                },
                            },
                        },
                    })

                elif w["type"] == "paw_high_frequency":
                    # 高频 PAW 资产 → 提升为底层源码
                    program_id = w.get("program_id", "")
                    name = w.get("name", "")
                    mount_count = w.get("mount_count", 0)
                    health = w.get("health_score", 0)
                    score = w.get("verification_score", 0)
                    spec = w.get("spec", "")
                    content = w.get("content", "")
                    remedy = (
                        f"PAW 资产 '{name}' 被高频使用 {mount_count} 次"
                        f"（健康度 {health:.2f}，验证分 {score:.2f}），"
                        f"已充分验证其稳定性，提升为底层源码实现以消除运行时开销。"
                        f"\n资产规格: {spec[:200]}"
                        f"\n资产内容: {content[:300]}"
                    )
                    if self.archive.is_duplicate(
                        remedy, target=str(w.get("target", "") or ""),
                    ):
                        logger.debug("PAW 提升候选与历史重复，跳过: %s", program_id)
                        continue
                    proposals.append({
                        "name": f"promote_paw_{name[:20]}",
                        "target": f"paw_to_source:{program_id}",
                        "remedy": remedy,
                        "weakness": w,
                        "confidence": min(0.95, 0.5 + mount_count * 0.03),
                        "evolution_hint": {
                            "action": "improve_own_code",
                            "target": "source",
                            "params": {
                                "hint": (
                                    f"将高频使用的 PAW 资产 '{name}' (mounts={mount_count}, "
                                    f"score={score:.2f}) 提升为底层源码实现。"
                                    f"\n规格: {spec}"
                                    f"\n内容: {content}"
                                    f"\n\n请在合适的模块中创建一个实现该能力的函数或类，"
                                    f"并添加相应的类型注解和单元测试。"
                                ),
                                "b": "paw_promotion",
                            },
                        },
                    })
            except Exception as exc:
                logger.warning("提议阶段异常 (weakness=%s): %s", w.get("type"), exc)

        # ── 规则模式周期性自修改提议 ──
        # 当无 LLM 适配器时，每 N 轮注入一个 improve_own_code 提议，
        # 使规则模式也能通过 _rule_based_self_improve() 进行防御性代码改进。
        if self._adapter is None:
            _self_improve_interval = 5  # 每5轮提议一次自修改
            _propose_count = getattr(self, "_rule_propose_count", 0) + 1
            self._rule_propose_count = _propose_count
            if _propose_count % _self_improve_interval == 0:
                # 从当前弱点提取改进方向hint
                _hint_parts = []
                for w in weaknesses[:3]:
                    wtype = w.get("type", "")
                    if wtype in ("tool_repeated_failure", "code_quality", "pp_low_success"):
                        _hint_parts.append(w.get("tool", w.get("kind", wtype)))
                _hint = "防御性代码改进：增强日志、修复缺陷、添加防御性检查"
                if _hint_parts:
                    _hint = f"防御性代码改进：{', '.join(_hint_parts[:3])}"
                # 使用 total_rounds 确保跨重启唯一，避免archive去重过滤
                _round_id = self._total_rounds
                _remedy = f"规则模式自修改(R{_round_id}): {_hint}"
                if not self.archive.is_duplicate(
                    _remedy, target=str(w.get("target", "") or ""),
                ):
                    proposals.append({
                        "name": "rule_self_improve",
                        "target": "rsi_self",
                        "remedy": _remedy,
                        "weakness": {"type": "rule_self_improve", "hint": _hint},
                        "confidence": 0.7,
                        "evolution_hint": {
                            "action": "improve_own_code",
                            "target": "rsi_self",
                            "params": {"hint": _hint},
                        },
                    })
                    logger.info("规则模式注入自修改提议 (R%d): %s", _round_id, _hint)

        # L2 策略标注：将推荐策略注入规则式候选
        if _strategy_hint and proposals:
            for p in proposals:
                p.setdefault("meta_strategy", _strategy_name)
                p.setdefault("meta_strategy_confidence", _strategy_confidence)
                p.setdefault("strategy_hint", _strategy_hint)

        return proposals

    def _world_model_prefilter(
        self, proposals: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """World Model 预筛选——用模拟器快速评估候选预期效果。

        对每个候选用 world_model.simulate_sync() 运行快速思维实验，
        将模拟置信度低于阈值的候选降序排列并过滤掉最低的。
        保留至少1个候选（避免过度过滤导致空转）。
        """
        if not proposals:
            return proposals
        _WM_THRESHOLD = 0.3  # 模拟置信度阈值：低于此值认为风险较高
        scored: list[tuple[float, dict[str, Any]]] = []
        for p in proposals:
            try:
                remedy = p.get("remedy", p.get("name", ""))
                sim = self._world_model.simulate_sync(
                    hypothesis=remedy,
                    context={"proposal_name": p.get("name", "")},
                    iterations=3,  # 轻量级模拟
                )
                p["world_model_confidence"] = sim.confidence
                scored.append((sim.confidence, p))
            except Exception:
                # 模拟失败不阻塞，给予默认中位分
                p["world_model_confidence"] = 0.5
                scored.append((0.5, p))
        # 按置信度降序
        scored.sort(key=lambda x: x[0], reverse=True)
        # 过滤低置信度候选，但保留至少1个
        filtered = [p for s, p in scored if s >= _WM_THRESHOLD]
        if not filtered:
            filtered = [scored[0][1]]  # 至少保留最高分
        if len(filtered) < len(scored):
            logger.info(
                "World Model 预筛选: %d→%d (阈值=%.2f)",
                len(scored), len(filtered), _WM_THRESHOLD,
            )
        return filtered

    def _validate(self, proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Phase 4: 验证候选。"""
        _t0 = time.monotonic()
        def _elapsed() -> float:
            return round(time.monotonic() - _t0, 1)

        # ── Step 0: 低价值预筛（t3 无产出不烧） ──
        # 把与历史已落地同 target 且置信度低、或置信度过低的"注定不采纳"提案，
        # 直接标记跳过，不送入 LLM 验证/独立评审，压缩零价值轮的 LLM 成本。
        kept, preskipped = self._prefilter_proposals(proposals)

        # ── Step 0.5: P0-2 提案剪枝（RRSI Pruner）──
        # 在预筛后、LLM验证前，剪枝太小/太贵/无用的变更，节省token
        if self._proposal_pruner is not None and kept:
            ineffective_pairs = self._ineffective_pairs_blocking()
            budget_remaining = max(0, self.budget_tokens - self._tokens_used)
            kept = self._proposal_pruner.prune(
                proposals=kept,
                budget_remaining=budget_remaining,
                ineffective_pairs=ineffective_pairs,
            )

        # ── Step 0.6: P1-2 主动否决门（VetoGate）──
        # 在剪枝后、LLM验证前，检查提案是否触发否决规则
        if self._veto_gate is not None and kept:
            vetoed_proposals = []
            passed_proposals = []
            for p in kept:
                result = self._veto_gate.check(p)
                if result.vetoed:
                    vetoed_proposals.append((p, result))
                else:
                    passed_proposals.append(p)
            if vetoed_proposals:
                logger.warning(
                    "VetoGate: %d 条提案被否决 (原因: %s)",
                    len(vetoed_proposals),
                    [r.reasons for _, r in vetoed_proposals],
                )
            kept = passed_proposals

        # ── Step 1: 初始验证（同步调用 + 异常降级） ──
        # 注意：llama.cpp 不支持并发推理，不能用 ThreadPoolExecutor 超时。
        if self._adapter is not None and kept:
            logger.info("validate[%.1fs] LLM验证开始", _elapsed())
            try:
                validated = self._adapter.validate(kept)
                logger.info("validate[%.1fs] LLM验证完成: %d 条结果", _elapsed(), len(validated) if validated else 0)
            except Exception as exc:
                logger.warning("validate[%.1fs] LLM验证异常: %s，降级为规则验证", _elapsed(), exc)
                validated = self._rule_validate(kept)
            if not validated:
                # LLM 返回空则降级为置信度阈值
                validated = self._rule_validate(kept)
        else:
            validated = self._rule_validate(kept)


        # ── Step 2: 独立评审（EvoMap 对齐） ──
        if self._adapter is not None and kept:
            validated = self._apply_independent_review(validated)

        # ── Step 3: B6 世界模型预验证（可选补充信号，不替代 InvariantGuard） ──
        if self._world_model is not None:
            validated = self._world_model_validate(validated)

        # ── Step 4: 认知升级——功能评估器快速否决（可选） ──
        # 对有明确 target + symbol 的提案，用 FunctionalEvaluator 秒级验证
        if self._functional_evaluator is not None:
            validated = self._functional_evaluator_validate(validated)

        # 预筛跳过的低价值项排在末尾（不占用验证/评审 LLM）
        return preskipped + validated

    def _functional_evaluator_validate(self, validated: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """认知升级：功能评估器——秒级否决引入新失败的提案。

        对每个已通过初始验证且 target 指向具体文件的提案，
        用 FunctionalEvaluator 做行为等价检查：
        - REJECT → 直接否决（秒级否决，不浪费后续资源）
        - ACCEPT → 置信度微调（+0.05）
        - UNKNOWN → 不改变（留给最终裁决）
        """
        try:
            fe = self._functional_evaluator
            for p in validated:
                if not p.get("should_adopt"):
                    continue
                target = p.get("target", "")
                if not target or "." not in target:
                    continue
                # 推断文件路径和符号名
                parts = target.replace("\\", "/").split("/")
                if len(parts) < 2:
                    continue
                file_path = "/".join(parts)
                if not file_path.endswith(".py"):
                    file_path += ".py"
                symbol_name = parts[-1].replace(".py", "")
                try:
                    eval_result = fe.evaluate(file_path, symbol_name)
                    p["functional_eval"] = eval_result.to_dict()
                    if eval_result.verdict.value == "reject":
                        p["should_adopt"] = False
                        p["reject_reason"] = f"功能评估否决: {eval_result.reason}"
                        logger.info(
                            "功能评估否决: target=%s reason=%s",
                            target, eval_result.reason,
                        )
                    elif eval_result.verdict.value == "accept":
                        old_conf = p.get("confidence", 0.5)
                        p["confidence"] = min(1.0, old_conf + 0.05)
                        p["functional_eval_signal"] = "pass"
                except Exception as exc:
                    logger.debug("功能评估异常(已吞掉): %s", exc)
        except Exception as exc:
            logger.warning("功能评估器验证异常(已吞掉): %s", exc)
        return validated

    def _world_model_validate(self, validated: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """B6: 世界模型预验证 — 对已通过初始验证的提案做思想实验。

        世界模型模拟仅作为**补充信号**：
        - 模拟通过 → 置信度微调（+0.05），不改变采纳决策
        - 模拟不通过 → 置信度微调（-0.1），附加 world_model_rejected 标记，
          但不直接否决（最终否决权仍在 InvariantGuard）
        """
        try:
            wm = self._world_model
            for p in validated:
                if not p.get("should_adopt"):
                    continue  # 已被否决的不再模拟
                hypothesis = p.get("remedy", "") or p.get("name", "")
                target = p.get("target", "")
                context = {
                    "hypothesis_id": p.get("name", "unknown"),
                    "target": target,
                    "round": self._round,
                }
                sim_result = wm.simulate_sync(hypothesis, context, iterations=3)
                p["world_model_simulation"] = sim_result.to_dict()
                if sim_result.passed:
                    # 模拟通过：微调置信度
                    old_conf = p.get("confidence", 0.5)
                    p["confidence"] = min(1.0, old_conf + 0.05)
                    p["world_model_signal"] = "pass"
                else:
                    # 模拟不通过：降低置信度但不否决
                    old_conf = p.get("confidence", 0.5)
                    p["confidence"] = max(0.0, old_conf - 0.1)
                    p["world_model_signal"] = "reject"
                    logger.info(
                        "B6 世界模型否决: target=%s confidence=%.2f→%.2f sim_conf=%.2f",
                        target, old_conf, p["confidence"], sim_result.confidence,
                    )
        except Exception as exc:
            logger.warning("B6 世界模型验证异常(已吞掉): %s", exc)
        return validated

    def _ineffective_pairs_blocking(self) -> set[tuple[str, str]]:
        """当前起阻断作用的 (action_type, target) 无效组合集合。

        默认行为（fail-closed）：返回进化状态的完整 ineffective 黑名单，
        与改动前一致——被证明无效的动作组合不再重试。

        显式重测通道：设 ``YZT_EVOLVE_RETRY_INEFFECTIVE=1`` 时返回空集。

        为什么需要这条通道（2026-10-07）：黑名单里的判定是在**进化执行链路有缺陷
        的时期**得出的。当时守护从不把 LlmClient 注入进化执行器，于是
        ``_improve_own_code`` 恒命中 ``if not self.llm`` 降级为规则模式，源码层
        从不产出真实 diff；同时第 9 道健康检查门把任意 .py 都判为「影响后端服务」，
        导致任何源码改动必然回滚。

        也就是说，形如 ``('improve_own_code', 'send_email')`` 的 ineffective 结论，
        记录的是「·链路坏掉时尝试失败」，而不是「·这个解法无效」。链路修复后仍拿这份
        结论永久禁止重试，构成因果倒置：缺陷期的失败证据在惩罚修复后的执行。

        开关默认关闭，确保这条通道只能由人显式打开并被审计到。
        """
        if self._evo_state is None or not hasattr(self._evo_state, "ineffective_targets"):
            return set()
        pairs = self._evo_state.ineffective_targets() or set()
        if os.environ.get("YZT_EVOLVE_RETRY_INEFFECTIVE", "") == "1":
            logger.warning(
                "YZT_EVOLVE_RETRY_INEFFECTIVE=1：临时放行 %d 个 ineffective 组合"
                "（这些判定产生于进化链路缺陷期，允许真实重测一次）",
                len(pairs),
            )
            return set()
        return pairs

    # ── 阶段 2.3/2.4：策略升级与差异性要求（2026-12-07）──
    #: 同一目标 + 同一策略类别连续失败多少次后强制换招。
    #:
    #: 取 3 的依据：失败 1~2 次可能是**随机性**（弱模型偶发写错），
    #: 连续 3 次同一策略失败则基本可判定"这条路走不通" —— 再试只是
    #: 重复消耗算力。对应 Corrective Trace 的规则："第一次可以尝试；
    #: 第二次必须说明改变了哪个条件；若观察、动作与结果都没差异，
    #: 第三次就不应只是再次相信自己。"
    REPETITION_DROP_THRESHOLD: int = 3

    def _should_drop_for_repetition(
        self, action: str, target: str, threshold: Optional[int] = None,
    ) -> bool:
        """该候选是否因"同一策略反复失败"而应被丢弃。

        **这是堵住 104 次重试的核心闸门**（实测事故：导师目标
        「真删除 ``_try_llm_repair_layer``」被同一招数尝试 104 次、跨 3 天，
        每次措辞都不同但**动作类别与目标完全相同**）。

        **为什么用"策略类别"而不是"动作类型"**：``improve_own_code`` 与
        ``modify_source_diff`` 都属源码修改，但前者是"让弱模型自己想改法"
        （实测 104 次都用它，失败率极高），后者是"按精确指令执行 diff"
        （实测唯一成功的那次用它）。把两者分开，才能在"自主改"这条路
        死掉之后，放行"外科式修改"这条真正有效的路。

        **为什么不用提示注入代替硬拦**：弱模型收到"别再这么改"会换个说法
        再提（实测每次措辞都不同），提示挡不住，必须在代码层丢弃。

        Args:
            action: 动作类型
            target: 目标
            threshold: 覆盖默认阈值（测试用）

        Returns:
            True → 应丢弃该候选
        """
        if self._failure_ledger is None:
            return False
        thr = threshold if threshold is not None else self.REPETITION_DROP_THRESHOLD
        try:
            return bool(self._failure_ledger.should_escalate(
                target=target, action=action, max_attempts=thr,
            ))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[策略升级] 判据异常（放行候选）: %s", exc)
            return False

    def _repetition_hint(self, target: str) -> str:
        """生成"已试过什么、为什么失败"的提示（阶段 2.3）。

        注入给 LLM，让它**知道**前一招 dead 了，从而主动换路 ——
        硬拦负责"不许再用同一招"，提示负责"告诉你还有哪些招可用"。
        """
        if self._failure_ledger is None:
            return ""
        try:
            strategies = self._failure_ledger.known_strategies(target)
            if not strategies:
                return ""
            counts = self._failure_ledger.strategy_counts(target)
            cats = self._failure_ledger.category_counts(target)
            parts = [f"{s}（失败 {counts.get(s, 0)} 次）" for s in strategies]
            cat_txt = "、".join(f"{k}×{v}" for k, v in sorted(
                cats.items(), key=lambda kv: -kv[1])[:3])
            return (
                f"[已失败策略] 目标 {target} 上这些策略已被尝试并失败："
                f"{'；'.join(parts)}。失败类别分布：{cat_txt}。"
                "本次必须换用**不同类别**的策略，不得重复上述做法。"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[策略升级] 提示生成异常（忽略）: %s", exc)
            return ""

    def _prefilter_proposals(
        self, proposals: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """低价值提案预筛：返回 (保留项, 预筛跳过项)。

        跳过规则（满足任一即跳过，不打 LLM）：
        - 历史已对该 target **成功**落地过、且本次置信度 < 0.6（判定为重复/零价值）；
        - 置信度低于阈值（默认 0.4）且未强制采纳。

        ★ status 感知（2026-10-07 修复）：旧实现只收集 ``e.target``、**完全无视 status**，
        于是「试过但失败（ineffective）」和「真的修好了」被一视同仁地当作已解决，
        凡命中历史的低置信提案一律跳过。

        实测死锁：守护每轮产出 3 个提案（conf 恒 0.50），target 分别为 send_email /
        parse_json / search_documents…，而 evo_state 里 send_email 的 2 条记录与
        parse_json 的 2 条记录**全部是 ineffective**。于是这 3 个已知未解决问题被永久
        判为「重复」直接跳过，一个都进不到 LLM 验证 → adopted 恒为 0，
        且与 LLM 是否可用无关（确定性死锁）。

        修正判据：**只有成功过的 target 才算重复**；只见 failure 未见 success 的
        target 恰恰是该系统最应继续攻的「已知未解决问题」，不但不跳过，还打上
        known_unresolved 标记供后续环节识别。status 缺失时保守按「成功过」处理
        （fail-closed，不放宽护栏）。
        """
        succeeded_targets: set[str] = set()
        failed_targets: set[str] = set()
        if self._evo_state is not None:
            try:
                for e in self._evo_state.all():
                    tgt = getattr(e, "target", None) or ""
                    if not tgt:
                        continue
                    raw_status = getattr(e, "status", None)
                    status = raw_status.value if hasattr(raw_status, "value") else raw_status
                    s = str(status or "").strip().lower()
                    if not s:
                        # status 缺失 → 保守归入成功集，维持旧行为
                        succeeded_targets.add(tgt)
                    elif s.startswith("ineffective") or s.startswith("fail") \
                            or s.startswith("revert") or s.startswith("rollback") \
                            or s.startswith("error"):
                        failed_targets.add(tgt)
                    else:
                        succeeded_targets.add(tgt)
            except Exception:
                pass
        # 只见失败未见成功的 target = 已知未解决问题
        unresolved_targets = failed_targets - succeeded_targets
        low_conf = 0.4
        kept: list[dict] = []
        skipped: list[dict] = []
        # ── 目标预过滤缓存（2026-11-30 修复：采纳率瓶颈根因）──
        # 文件修改类动作的 target 必须是真实文件。KILO 等 LLM 常把 target 写成
        # 运行时工具名（parse_json/send_email/search_documents/fetch_webpage/
        # pipeline_stage 等），这些不是真实源码文件，improve_own_code/
        # modify_source_diff 执行时必然找不到文件而失败（no-op），白烧验证
        # token + 执行管线。在 LLM 验证前预筛掉，实测当前会话 31 次幻觉目标
        # vs 4 次真实文件。仅过滤文件修改类动作，非文件类动作（update_config/
        # create_skill 等用功能名 target）不受影响。
        _file_actions = {"improve_own_code", "modify_source_diff"}
        _real_files: set[str] | None = None

        def _get_real_files() -> set[str]:
            nonlocal _real_files
            if _real_files is None:
                try:
                    from .llm_rsi import _self_modifiable_files_for_prompt
                    _real_files = set(_self_modifiable_files_for_prompt())
                except Exception:
                    _real_files = set()
            return _real_files

        for p in proposals:
            target = p.get("target", "") or ""
            action = p.get("action", "") or ""
            # 目标预过滤：文件修改类动作的 target 必须命中真实文件
            if action in _file_actions:
                real_files = _get_real_files()
                if real_files and target:
                    target_norm = target.replace("\\", "/").strip()
                    basename = target_norm.split("/")[-1] if target_norm else ""
                    is_real = (
                        target_norm in real_files
                        or (basename and any(
                            f.split("/")[-1] == basename for f in real_files
                        ))
                    )
                    if not is_real:
                        p["validation_method"] = "prefiltered_non_file_target"
                        p["should_adopt"] = False
                        p["prefilter_reason"] = f"target_not_real_file: {target}"
                        skipped.append(p)
                        continue
            conf = p.get("confidence", 0.0)
            if self._evo_state is not None and self._evo_state.is_target_cooling(target):
                # 冷却期内一律跳过(即使unresolved)——V11原设计"欠债优先于冷却"
                # 导致无限循环：daemon对刚失败的target反复提议→失败→回滚→设冷却
                # →但unresolved绕过冷却→再提议。修复：冷却提供喘息期，
                # 到期后unresolved目标恢复高优先级。
                p["validation_method"] = "prefiltered_target_cooling"
                p["should_adopt"] = False
                p["prefilter_reason"] = "target_cooling"
                skipped.append(p)
            elif target in unresolved_targets:
                # 历史上对该 target 的所有尝试都失败了 → 不是重复，是欠债
                p["known_unresolved"] = True
                p["prefilter_reason"] = "known_unresolved_history_failed"
                kept.append(p)
            elif target in succeeded_targets and conf < 0.6:
                p["validation_method"] = "prefiltered_history_dup"
                p["should_adopt"] = False
                p["prefilter_reason"] = "history_duplicate_low_confidence"
                skipped.append(p)
            elif conf < low_conf and not p.get("forced_adopt"):
                p["validation_method"] = "prefiltered_low_confidence"
                p["should_adopt"] = False
                p["prefilter_reason"] = "low_confidence"
                skipped.append(p)
            else:
                kept.append(p)
        if unresolved_targets:
            logger.info(
                "历史未解决 target %d 个（仅失败记录，本轮不判重复）: %s",
                len(unresolved_targets), ", ".join(sorted(unresolved_targets)[:5]),
            )
        if skipped and self._adapter is not None:
            logger.info(
                "低价值预筛跳过 %d 个提案（不烧验证/评审 LLM），保留 %d 个",
                len(skipped), len(kept),
            )
        return kept, skipped

    def _rule_validate(self, proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """规则式验证：置信度阈值过滤 + 强制探索率。"""
        confidence_threshold = 0.3  # 降低阈值，鼓励探索
        force_adopt_rate = 0.1      # 10% 强制采纳，打破僵局
        import random
        validated: list[dict[str, Any]] = []
        for p in proposals:
            should_adopt = p.get("confidence", 0.0) >= confidence_threshold
            # 强制采纳：即使置信度不足，也有 force_adopt_rate 概率通过
            if not should_adopt and random.random() < force_adopt_rate:
                should_adopt = True
                p["forced_adopt"] = True
                logger.info("Force-adopt candidate (exploration): %s (confidence=%.2f)",
                            p.get("name", "unknown"), p.get("confidence", 0.0))
            validated.append({
                **p,
                "should_adopt": should_adopt,
                "validation_method": "confidence_threshold",
                "validation_threshold": confidence_threshold,
            })
        return validated

    def _apply_independent_review(
        self, validated: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """对初始通过的候选应用独立评审。

        EvoMap 对齐：不让生成者自评，使用独立评审员二次审查，
        检测确认偏差、识别遗漏风险、提供替代方案建议。

        评审策略：
        - 只对 should_adopt=True 的候选进行独立评审（节省 Token）
        - 优先走适配器的批量评审（independent_review_batch），一次调用审查多个候选，
          大幅减少 LM 往返；批量能力缺失时退回逐候选独立评审。
        - 评审员不同意时：confidence *= 0.7，标记 reviewer_agreement=False
        - 评审员检测到偏差时：额外降低 confidence *= 0.85
        - 评审员同意时：标记 reviewer_agreement=True，可小幅提升 confidence
        """
        adopt_list: list[dict] = []
        adopt_pos: list[int] = []
        for i, p in enumerate(validated):
            if p.get("should_adopt", False):
                adopt_list.append(p)
                adopt_pos.append(i)
            else:
                p["reviewer_agreement"] = None
                p["review_method"] = "skipped"

        # 尝试批量独立评审（单次调用，逐项与下标对齐）；适配器无此能力则逐项回退。
        review_map: list = []
        if adopt_list:
            batch_method = getattr(self._adapter, "independent_review_batch", None)
            if callable(batch_method):
                try:
                    assessments = [
                        {
                            "proposal": p,
                            "initial_assessment": {
                                "should_adopt": p.get("should_adopt"),
                                "confidence": p.get("confidence", 0.5),
                                "risk": p.get("risk", "unknown"),
                                "reasoning": p.get("reasoning", ""),
                            },
                        }
                        for p in adopt_list
                    ]
                    review_map = list(batch_method(assessments) or [])
                except Exception as exc:
                    logger.warning("批量独立评审异常，退回逐项: %s", exc)
                    review_map = []

        for slot, p in enumerate(adopt_list):
            review = (
                review_map[slot]
                if slot < len(review_map) and review_map[slot] is not None
                else None
            )
            if review is None and not review_map:
                # 批量不可用或失败 → 逐项独立评审（保留原有行为）
                initial_assessment = {
                    "should_adopt": p.get("should_adopt"),
                    "confidence": p.get("confidence", 0.5),
                    "risk": p.get("risk", "unknown"),
                    "reasoning": p.get("reasoning", ""),
                }
                try:
                    review = self._adapter.independent_review(p, initial_assessment)
                except Exception as exc:
                    logger.warning("独立评审异常: %s", exc)
                    review = None

            if review is None:
                # 评审不可用，保持初始判断
                p["reviewer_agreement"] = None
                p["review_method"] = "unavailable"
                continue

            # 解析评审结果
            agree = review.get("agree", True)
            bias_detected = review.get("bias_detected", False)
            reviewer_confidence = review.get("reviewer_confidence", 0.5)
            risks = review.get("risks_identified", [])
            alternative = review.get("alternative_suggestion", "")
            review_reasoning = review.get("reasoning", "")

            if not agree:
                # 评审员不同意：降低置信度，可能推翻采纳决策
                current_conf = p.get("confidence", 0.5)
                p["confidence"] = round(current_conf * 0.7, 3)
                p["reviewer_agreement"] = False
                p["review_method"] = "independent_review"
                p["reviewer_risks"] = risks
                p["reviewer_alternative"] = alternative
                p["reviewer_reasoning"] = review_reasoning
                # 如果评审置信度很低，推翻采纳
                if reviewer_confidence < 0.4:
                    p["should_adopt"] = False
                    p["validation_method"] = "overturned_by_reviewer"
                logger.info(
                    "独立评审不同意: confidence %.2f→%.2f risks=%s",
                    current_conf, p["confidence"], risks,
                )
            elif bias_detected:
                # 检测到偏差：额外降低置信度
                current_conf = p.get("confidence", 0.5)
                p["confidence"] = round(current_conf * 0.85, 3)
                p["reviewer_agreement"] = True
                p["review_method"] = "independent_review"
                p["reviewer_bias_detected"] = True
                p["reviewer_risks"] = risks
                p["reviewer_reasoning"] = review_reasoning
                logger.info("独立评审检测到偏差: confidence %.2f→%.2f", current_conf, p["confidence"])
            else:
                # 评审员同意：确认采纳
                p["reviewer_agreement"] = True
                p["review_method"] = "independent_review"
                p["reviewer_confidence"] = reviewer_confidence
                p["reviewer_reasoning"] = review_reasoning

        return validated

    def _sample_parent_entry(self, round_num: int) -> Optional[dict[str, Any]]:
        """采样变异父本：HGM CMP Thompson（2026-12-03）+ 回退均匀采样。

        P1-5（2026-12-23）：从「函数尾部」前移到「执行之前」——同一份 parent
        既要写进归档 parent_id，也要用它的 ``code_commit`` 决定候选在哪个
        代码状态上执行（父代 worktree 隔离 or 现状 live 主树）。
        """
        parent = None
        try:
            parent = self.archive.sample_variant_hgm(round_num=round_num)
        except Exception as exc:  # noqa: BLE001
            logger.warning("HGM 父本采样异常(回退均匀采样): %s", exc)
        if parent is None:
            parent = self.archive.sample_variant(adopted_only=True)
        return parent

    def _adopt_and_archive(
        self, proposal: dict[str, Any], round_num: int,
        *, skip_worktree: bool = False,
    ) -> Optional[Tuple[str, list[dict]]]:
        """Phase 5 入口：父代代码状态隔离评估（P1-5 真分支 / worktree）的生命周期。

        旧实现只在函数尾部采样父本、把 ``parent_id`` 挂到归档条目上，候选的
        diff 永远叠在 live master 工作树上 ——「谱系树」不是代码树。现改为：

        - 执行前先采样父本；若 ``parent.code_commit`` 是「形态合法 + 对象存在 +
          且 != 当前 HEAD」的 commit，就把它 checkout 到隔离 worktree，候选的
          改动 / 验收 / fitness 全在那里跑（**主树一行不动**）；
        - 机器四件套通过 → 把 worktree 里真实改动的目标文件合回主树 → 归档
          adopted=True（后续由 _land_adopted_source / real_task 落袋）；
        - 未通过 / 主树已前进（合并冲突）→ 丢弃 worktree，主树零改动，归档
          adopted=False（子代允许比父代差也入库留种）；
        - 建不出 worktree / 父代不可用 / 内置状态类 target → 回退现状 live
          路径，不阻断进化（不引入第二套语义）。
        """
        from .lineage_worktree import (
            create_candidate_worktree,
            evaluation_root_scope,
            is_usable_parent_commit,
            remove_worktree,
        )
        parent = self._sample_parent_entry(round_num)
        _main_root = str(proposal.get("_project_root") or "") or os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        _parent_commit = str((parent or {}).get("code_commit") or "")
        _target_name = str(proposal.get("target") or "").strip()
        # 内置状态类 target（skill / self_heal / 伪程序参数 / PAW 提升）不走源码
        # 机器四件套，也就不该进 worktree 分支（否则它们顺带产生的源码改动会被
        # 当成未采纳丢掉）。
        _is_builtin_target = (
            _target_name in ("self_heal_candidate", "skill")
            or _target_name.startswith(("pseudo_program:", "paw_to_source:"))
        )
        _wt_path: Optional[Path] = None
        _branch_ctx: Optional[dict[str, Any]] = None
        if (parent is not None and not _is_builtin_target
                and not skip_worktree
                and self._executor is not None
                and is_usable_parent_commit(_main_root, _parent_commit)):
            _wt_path = create_candidate_worktree(
                _main_root, _parent_commit, label=f"r{round_num}",
            )
            if _wt_path is not None:
                _branch_ctx = {
                    "main_root": _main_root,
                    "worktree": str(_wt_path),
                    "parent_commit": _parent_commit,
                }
                logger.info(
                    "[P1-5 worktree] 父代隔离评估: parent=%s commit=%s → %s",
                    (parent or {}).get("entry_id", ""), _parent_commit[:12], _wt_path,
                )
        if _branch_ctx is None:
            return self._adopt_and_archive_body(proposal, round_num, parent=parent)
        _had_root = "_project_root" in proposal
        _orig_root = proposal.get("_project_root")
        try:
            with evaluation_root_scope(
                self._executor, getattr(self, "_regression_gate", None),
                str(_wt_path), _main_root,
            ):
                # 候选的「执行前快照 / 写盘 / 验收 / fitness / 净 diff 对比」
                # 全部跟随 proposal['_project_root'] → worktree 根
                proposal["_project_root"] = str(_wt_path)
                try:
                    return self._adopt_and_archive_body(
                        proposal, round_num, parent=parent, branch_ctx=_branch_ctx,
                    )
                finally:
                    if _had_root:
                        proposal["_project_root"] = _orig_root
                    else:
                        proposal.pop("_project_root", None)
        finally:
            _removed = remove_worktree(_main_root, str(_wt_path))
            logger.info(
                "[P1-5 worktree] 清理隔离工作树 %s (ok=%s)", str(_wt_path), _removed,
            )

    def _edit_contract_ledger_for_archive(self) -> Optional[Any]:
        """返回与当前 archive 同目录的编辑契约账本（懒加载，目录随 archive 走）。

        为什么按 archive 的存储目录而不是构造时的 base：测试会把
        ``controller.archive`` 换到 tmp_path（如 test_noop_cooldown_wiring），
        若账本写死 base（默认 engine data 目录），测试就会往生产 data 目录里
        写假契约记录，污染下一轮 prompt 的「自评校准」区块。目录跟随 archive
        后，生产（archive=base 下）与测试（archive=tmp）都自洽。
        """
        try:
            from .edit_contract import EditContractLedger
            store = getattr(self.archive, "_store", None)
            arch_path = str(getattr(store, "path", "") or "")
            want_dir = os.path.dirname(arch_path) if arch_path else ""
            if not want_dir:
                # 拿不到 archive 的落盘目录（如测试里的假 archive）→ 不记账。
                # 绝不能回落默认 data 目录：那会把测试垃圾写进生产账本，
                # 污染下一轮 prompt 的「自评校准」区块。
                return None
            cur = self._edit_contract_ledger
            if cur is not None and os.path.dirname(
                str(getattr(cur, "path", "") or "")
            ) == want_dir:
                return cur
            ledger = EditContractLedger(want_dir)
            self._edit_contract_ledger = ledger
            return ledger
        except Exception as exc:  # noqa: BLE001
            logger.debug("[EditContract] 账本初始化失败（不影响进化）: %s", exc)
            return None

    def _edit_contract_stats(self) -> Optional[dict]:
        """status() 消费：自评校准账本的窗口统计；异常/无账本返回 None。"""
        try:
            ledger = self._edit_contract_ledger_for_archive()
            return ledger.stats() if ledger is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _adopt_and_archive_body(
        self,
        proposal: dict[str, Any],
        round_num: int,
        *,
        parent: Optional[dict[str, Any]] = None,
        branch_ctx: Optional[dict[str, Any]] = None,
    ) -> Optional[Tuple[str, list[dict]]]:
        """Phase 5: 采纳候选并记录到存档树（由 ``_adopt_and_archive`` 调用）。

        如果注入了 LLM 适配器和进化执行器，会生成并执行具体的进化动作。
        ``branch_ctx`` 非空 = 本轮走父代 worktree 隔离分支（机器门通过才把
        worktree 改动合回主树）；空 = 现状 live 主树路径。
        """
        target = proposal.get("target", "")
        weakness = proposal.get("weakness", {})
        # P1-5(C)：本条候选的墙钟代价计时起点（执行+验收+fitness 全包）。
        _t_body_start = time.monotonic()
        # ── P0 机器门禁上下文（2026-12-23）──
        # LLM 的 should_adopt 仅作审计保留，不再决定源码能否落地；
        # 真实落地由本方法内的「机器四件套」在归档与提交 master 之前裁决。
        _llm_should_adopt = bool(proposal.get("should_adopt", False))
        _pre_content_map: dict[str, str] = {}
        _local_pre_ckpt = None
        _local_target_files: list[str] = []
        _local_reg_ok = True

        # 执行采纳操作（内置逻辑）
        adopted = False
        _builtin_adopted = False  # 标记是否为内置 target 的采纳（内部状态变更，非源码修改）
        if target == "self_heal_candidate":
            sig = weakness.get("signature", "")
            if sig:
                adopted = self.engine.errors.adopt(sig)
                _builtin_adopted = True
        elif target == "skill":
            name = proposal.get("name", "").replace("adopt_skill_", "")
            if name:
                adopted = self.engine.skills.adopt(name)
                _builtin_adopted = True
        elif target.startswith("pseudo_program:"):
            # PAW 融合：执行伪程序优化（内部参数调整，非源码修改）
            program_id = target.split(":", 1)[1] if ":" in target else ""
            hint = proposal.get("evolution_hint", {})
            # spec 粒度定位（2026-12-17）：同 ID 多文件时优先修弱点指向的
            # 那个 spec，避免优先级调整打到已满级的其他同 ID 条目上。
            adopted = self._apply_pseudo_program_optimization(
                program_id, hint,
                spec=str(weakness.get("spec", "") or ""),
            )
            _builtin_adopted = True
        elif target.startswith("paw_to_source:"):
            # PAW → 源码提升：标记 PAW 资产为已提升，实际源码变更由 LLM/executor 路径执行
            program_id = target.split(":", 1)[1] if ":" in target else ""
            library = getattr(self.engine, "program_library", None)
            if library is not None and program_id:
                ok = library.mark_promoted(program_id)
                if ok:
                    logger.info("PAW → 源码提升: %s 已标记为 L3", program_id)
                # 无论 mark_promoted 是否成功，只要 executor 可用就走源码改进路径
                if self._executor is not None:
                    adopted = True
                else:
                    logger.warning(
                        "PAW → 源码提升: 无 executor，仅标记 %s 为 L3，跳过源码生成",
                        program_id,
                    )
                    adopted = True  # 标记已采纳（L3 提升已完成），源码生成等 executor 可用时补
            else:
                logger.warning("PAW → 源码提升: 未找到程序库或 program_id 为空")
                adopted = False
            _builtin_adopted = True
        elif target and target not in ("self_heal_candidate", "skill"):
            # 自定义 target：仅标记 adopted=True，实际执行交由下方 LLM/hint 路径。
            # 历史双跑问题已修复：不再在此直接派发 hint 动作。
            # 执行路径（互斥降级）：
            #   1) LLM 生成并执行（主路径，adapter.generate + executor.execute）；
            #   2) LLM 未产出时，由 hint 规则式降级兜底（仅当路径1无产出时触发）。
            if self._executor is not None:
                adopted = True
            else:
                logger.warning("No executor available, cannot adopt target=%s (will be recorded as rejected)", target)
                adopted = False

        # 进化动作生成与执行（与内置采纳互补：内置采纳改内部状态，此处改源码）
        # 对于内置 target：内置采纳已完成内部状态变更，LLM/hint 路径可额外生成源码改进；
        # 对于自定义 target：完全依赖 LLM/hint 路径执行源码变更。
        evolution_actions = []
        if adopted and self._adapter is not None and self._executor is not None:
            try:
                system_context = json.dumps(self._collect_metrics(), ensure_ascii=False)
                mentor_goal = self._mentor_goal or ""
                # 获取无效动作黑名单，传给 LLM 避免重复生成
                _ineff_targets = set()
                if self._evo_state is not None and hasattr(self._evo_state, "ineffective_targets"):
                    _ineff_targets = self._ineffective_pairs_blocking()
                # ── UCB1 策略选择（AIDE² 思想，2026-12-13）──
                # 按「真实采纳率」在改法类别间分配探索预算，注入 execution_feedback。
                _ucb1_strategy = ""
                _ucb1_hint = ""
                if self._strategy_bandit is not None:
                    try:
                        _ucb1_strategy = self._strategy_bandit.select()
                        if _ucb1_strategy:
                            proposal["_ucb1_strategy"] = _ucb1_strategy
                            _ucb1_hint = self._strategy_bandit.as_hint(_ucb1_strategy)
                    except Exception as _ucb_exc:  # noqa: BLE001
                        logger.debug("[策略老虎机] 选择异常（忽略）: %s", _ucb_exc)
                _exec_feedback = self._repetition_hint(
                    str(proposal.get("target", "") or target)
                )
                if _ucb1_hint:
                    _exec_feedback = (_exec_feedback + "\n" + _ucb1_hint).strip()
                actions_raw = self._adapter.generate_evolution_actions(
                    [proposal], system_context, mentor_goal=mentor_goal,
                    ineffective_targets=_ineff_targets,
                    # ── 阶段 2.3：注入"已失败策略"提示 ──
                    # 硬拦负责"不许再用同一招"，提示负责"告诉 LLM 前一招
                    # dead 了、还有哪些招可用"。两者缺一不可：只有硬拦，
                    # LLM 不知道原因，会在别的措辞里犯同样的错；只有提示，
                    # 弱模型会换个说法再提（实测 104 次就是这么来的）。
                    execution_feedback=_exec_feedback,
                )
                if actions_raw:
                    # 始终过滤非 dict 的异常项（LLM 可能返回字符串等非标准格式）
                    _before = len(actions_raw)
                    actions_raw = [a for a in actions_raw if isinstance(a, dict)]
                    _non_dict = _before - len(actions_raw)
                    if _non_dict:
                        logger.info("跳过 %d 个非 dict 格式的进化动作", _non_dict)
                    # 过滤已被标记为无效的 (action, target) 组合，避免重复执行无效动作
                    if actions_raw and self._evo_state is not None and hasattr(self._evo_state, "ineffective_targets"):
                        _ineff = self._ineffective_pairs_blocking()
                        if _ineff:
                            _before2 = len(actions_raw)
                            actions_raw = [
                                a for a in actions_raw
                                # str() 强转防哈希崩溃：LLM 的 action/target 可能为
                                # 列表（多目标），列表不可哈希，构造元组查 _ineff
                                # （set）会抛 TypeError 致整轮报废（同 _propose 修复）
                                if (str(a.get("action", "")), str(a.get("target", ""))) not in _ineff
                            ]
                            _skipped = _before2 - len(actions_raw)
                            if _skipped:
                                logger.info("跳过 %d 个已标记无效的进化动作", _skipped)
                    # F3: 红线文件预过滤（2026-11-18）——红线目标执行前直接丢弃。
                    # 实测：LLM 连续 4 轮为 llm_rsi.py 生成完整 diff，执行时才被
                    # _modify_source 拒绝，每轮白烧一次 LLM 调用 + 门管线；且
                    # 「文件路径被拒绝」不含 失败/error 字样，曾全部计为 adopted=True。
                    _bl_before = len(actions_raw)
                    actions_raw = self._prefilter_blocklist_actions(actions_raw)
                    if _bl_before != len(actions_raw):
                        logger.warning(
                            "[红线预过滤] target=%s: 执行前丢弃 %d 个瞄准红线文件的动作",
                            target, _bl_before - len(actions_raw),
                        )
                    # 幻觉目标过滤（2026-12-04）：弱模型常编造不存在的文件名
                    # （如 target="test"），执行器会在仓库根凭空创建 target.py 并
                    # 提交 —— 已污染 81 笔提交。此处执行前拦掉，不让幻觉落地。
                    _halluc_before = len(actions_raw)
                    actions_raw = self._prefilter_nonexistent_targets(actions_raw)
                    if _halluc_before != len(actions_raw):
                        logger.warning(
                            "[幻觉目标过滤] target=%s: 执行前丢弃 %d 个指向不存在文件的动作",
                            target, _halluc_before - len(actions_raw),
                        )
                    logger.info(
                        "[落地观测] target=%s: LLM产出 %d 个动作 → 无效表/红线过滤后 %d 个",
                        target, _before, len(actions_raw),
                    )
                    if actions_raw:
                        # F2: 执行前意图护栏检查 — 过滤需确认但未获批准的动作
                        _confirmed_actions = self._filter_by_intent_guard(actions_raw)
                        if _confirmed_actions:
                            # ── GUARD 回归门：执行前逐文件快照 + 检查点 ──
                            # 先留"改之前"的结构状态（语法可编译性 + 符号清单），
                            # 执行后逐文件对比；新引入退步 → 拒绝 + 外科回滚 + 留档。
                            self._reg_gate_pre = None
                            self._reg_gate_files = []
                            self._reg_gate_checkpoint = None
                            # ── step2: 本轮真 fitness 捕获槽复位（必须在执行前）──
                            # 执行链 executor.execute → evolve → FitnessJudge.evaluate
                            # 会写入模块级捕获槽；复位保证门读到的是本轮裁决而非上轮残留。
                            reset_fitness_capture()
                            if self._regression_gate is not None:
                                try:
                                    _reg_files = self._regression_gate.py_targets(
                                        _confirmed_actions
                                    )
                                    if _reg_files:
                                        self._reg_gate_files = _reg_files
                                        self._reg_gate_pre = self._regression_gate.snapshot(
                                            _reg_files
                                        )
                                        self._reg_gate_checkpoint = (
                                            self._regression_gate.pre_checkpoint(_reg_files)
                                        )
                                        logger.info(
                                            "[回归门] 执行前快照 %d 个文件%s",
                                            len(_reg_files),
                                            " + 检查点已建" if self._reg_gate_checkpoint else "（无检查点）",
                                        )
                                except Exception as _reg_exc:  # noqa: BLE001
                                    logger.warning(
                                        "[回归门] 执行前快照失败（跳过门控，不阻断）: %s",
                                        _reg_exc,
                                    )
                            # 机器门禁：记录执行前快照 checkpoint + 原始文件内容。
                            # 文件清单取「回归门快照文件 ∪ 确认动作 target/params.file_path」，
                            # 避免内层额外修改未登记文件逃脱事后净差异检查。
                            _local_pre_ckpt = self._reg_gate_checkpoint
                            _local_target_files = list(self._reg_gate_files or [])
                            _rroot_mg = str(proposal.get("_project_root") or "") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                            for _ca in _confirmed_actions:
                                for _raw_t in (
                                    str((_ca or {}).get("target") or ""),
                                    str(((_ca or {}).get("params") or {}).get("file_path") or "")
                                    if isinstance((_ca or {}).get("params"), dict) else "",
                                ):
                                    if _raw_t.endswith(".py") and _raw_t not in _local_target_files:
                                        _local_target_files.append(_raw_t)
                            for _tf in _local_target_files:
                                _tf_rel = str(_tf).replace("\\", "/")
                                while _tf_rel.startswith("./"):
                                    _tf_rel = _tf_rel[2:]
                                if os.path.isabs(_tf):
                                    try:
                                        _tf_rel = os.path.relpath(_tf, _rroot_mg).replace("\\", "/")
                                    except ValueError:
                                        pass
                                try:
                                    _abs_p = _tf if os.path.isabs(_tf) else os.path.join(_rroot_mg, _tf_rel)
                                    with open(_abs_p, "r", encoding="utf-8", errors="replace") as _fh_pre:
                                        _pre_content_map[_tf_rel] = _fh_pre.read()
                                except OSError:
                                    _pre_content_map.setdefault(_tf_rel, "")
                            executed = self._executor.execute(_confirmed_actions, applied_round=round_num)
                            # ── 导师删除目标硬门（2026-12-04，任务24）──
                            # 事故 fd7b6f1d：导师要求「真正删除 _try_llm_repair_layer」，
                            # 执行器把方法体掏空成 return None 就提交 —— 符号还在，
                            # 能力已移除，测试全绿、门禁全过。
                            # 此前只有「交付时」校验（_mentor_deletion_verified，
                            # 事后才发现符号还在、目标不清除），**执行前没有硬拦**，
                            # 于是掏空照样落进 git 历史。
                            # 此处在「执行完、提交前」硬校验：删除类目标必须达成，
                            # 不达成则把该动作标记为失败（不进提交账），并回滚源码。
                            if mentor_goal and executed:
                                executed = self._enforce_mentor_deletion_goal(
                                    executed, mentor_goal,
                                )
                            # ── 执行纠错环（2026-12-04）──
                            # 旧行为：写入前被门拦下只记账，等 10~30 分钟后下一轮
                            # 由同一弱模型重猜。新行为：把失败原因回灌 prompt，
                            # 最多重试 ACTION_RETRY_MAX 次。只对"写入前被确定性门
                            # 拦下且无实质产出"的失败重试（源码未落盘，无副作用）。
                            _retry_feedback = ""
                            for _attempt in range(ACTION_RETRY_MAX):
                                if _has_substantive_action(executed):
                                    break
                                _retry_reason = _retryable_failure_reason(executed)
                                if not _retry_reason:
                                    break
                                _retry_feedback = _retry_reason
                                logger.warning(
                                    "[执行纠错环] target=%s attempt=%d/%d: 写入前失败，回灌原因重试: %s",
                                    target, _attempt + 1, ACTION_RETRY_MAX,
                                    _retry_feedback[:240],
                                )
                                _retry_actions = self._adapter.generate_evolution_actions(
                                    [proposal], system_context, mentor_goal=mentor_goal,
                                    ineffective_targets=_ineff_targets,
                                    execution_feedback=_retry_feedback,
                                )
                                if not _retry_actions:
                                    break
                                # 重试动作仍要过非 dict / 无效表 / 红线 / 意图护栏
                                _retry_actions = [a for a in _retry_actions if isinstance(a, dict)]
                                if _retry_actions and self._evo_state is not None \
                                        and hasattr(self._evo_state, "ineffective_targets"):
                                    _ineff_now = self._ineffective_pairs_blocking()
                                    _retry_actions = [
                                        a for a in _retry_actions
                                        if (str(a.get("action", "")), str(a.get("target", ""))) not in _ineff_now
                                    ]
                                _retry_actions = self._prefilter_blocklist_actions(_retry_actions)
                                # 幻觉目标过滤：重试同样不得指向不存在的文件
                                _retry_actions = self._prefilter_nonexistent_targets(
                                    _retry_actions
                                )
                                # surrogate verifier：雷同方案直接拒绝，不再执行
                                if _actions_are_duplicates(executed, _retry_actions):
                                    _dup_sig = str(_retry_actions[0].get("target", ""))
                                    logger.info(
                                        "[执行纠错环] 重试方案与刚失败方案雷同(target=%s)，拒绝执行",
                                        _dup_sig,
                                    )
                                    break
                                _retry_confirmed = self._filter_by_intent_guard(_retry_actions)
                                if not _retry_confirmed:
                                    logger.info("[执行纠错环] 重试动作被过滤/护栏拦截，停止重试")
                                    break
                                executed = self._executor.execute(
                                    _retry_confirmed, applied_round=round_num,
                                )
                            if _retry_feedback and _has_substantive_action(executed):
                                logger.info(
                                    "[执行纠错环] target=%s: 第%d次尝试后成功落地（重试生效）",
                                    target, _attempt + 1,
                                )
                        else:
                            executed = []
                            logger.info("所有进化动作被意图护栏拦截（require_confirm=True），跳过执行")
                    else:
                        executed = []
                    # 观测埋点（2026-10-07）：adopted 计数只反映"executor 存在"，
                    # 与是否真有源码改动无关。这里显式记录本轮是否落到实际执行，
                    # 避免把「账面采纳」误读成「真进化」。
                    if executed:
                        logger.info(
                            "[落地观测] target=%s: 实际执行 %d 个动作 → %s",
                            target, len(executed),
                            "; ".join(f"{a.action}->{a.target}: {str(a.result)[:40]}"
                                      for a in executed[:3]),
                        )
                    else:
                        logger.warning(
                            "[落地观测] target=%s: 无任何动作进入执行"
                            "（LLM 未产出 / 被意图护栏拦截 / 被无效表清空）"
                            "—— 本轮 adopted 仅代表 executor 可用，不代表有源码改动",
                            target,
                        )
                    evolution_actions = [
                        {"action": a.action, "target": a.target, "result": a.result}
                        for a in executed
                    ]
                    # P1 失败签名记忆：把本轮的失败门记入三级账本
                    # (意图, 目标符号, 失败门)，达阈值后注入 prompt 强制换路。
                    try:
                        from .failure_signature import get_failure_ledger
                        _new_sigs = get_failure_ledger().record_action_results(
                            evolution_actions,
                            intent=str(proposal.get("name", "") or target),
                            round_num=round_num,
                        )
                        for _sig in _new_sigs:
                            logger.info(
                                "[失败签名] 记账 %s/%s/%s 累计%d次",
                                _sig[0], _sig[1], _sig[2], _sig[3],
                            )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("[失败签名] 记账异常: %s", exc)
            except Exception as exc:
                logger.warning("进化动作生成/执行异常: %s", exc)

        # 规则式降级（互斥兜底）：仅当 LLM 主路径未产出任何进化动作时，才用 hint 构造降级动作。
        # 与上方 LLM 路径互斥——不会对同一 proposal 同时执行 LLM 动作和 hint 动作。
        if adopted and not evolution_actions and self._executor is not None:
            hint = proposal.get("evolution_hint", {})
            if hint and hint.get("action"):
                # 过滤已被标记为无效的规则式降级动作
                # str() 强转防哈希崩溃：hint 来自 LLM，action/target 可能为列表
                _hint_key = (str(hint.get("action", "")), str(hint.get("target", "")))
                if self._evo_state is not None and hasattr(self._evo_state, "ineffective_targets"):
                    if _hint_key in self._ineffective_pairs_blocking():
                        logger.info("规则式降级动作已标记无效，跳过: %s -> %s", _hint_key[0], _hint_key[1])
                        hint = {}  # 清空 hint，跳过执行
                if hint:
                    try:
                        from .llm_rsi import EvolutionAction
                        # F2: 规则式降级动作也需意图护栏检查
                        _hint_action = hint.get("action", "")
                        _hint_target = hint.get("target", "")
                        _hint_bl_hits = _action_blocklist_hits({
                            "action": _hint_action, "target": _hint_target,
                            "params": hint.get("params", {}),
                        })
                        if _hint_bl_hits:
                            logger.info(
                                "规则式降级动作命中红线/只读测试清单，跳过: %s -> %s (%s)",
                                _hint_action, _hint_target, _hint_bl_hits,
                            )
                        elif self._is_action_blocked_by_intent(_hint_action, _hint_target):
                            logger.info(
                                "规则式降级动作被意图护栏拦截: %s -> %s",
                                _hint_action, _hint_target,
                            )
                        else:
                            # ── GUARD 回归门：降级路径执行前同样快照 ──
                            if self._regression_gate is not None and self._reg_gate_pre is None:
                                try:
                                    _reg_files = self._regression_gate.py_targets([_hint_target])
                                    if _reg_files:
                                        self._reg_gate_files = _reg_files
                                        self._reg_gate_pre = self._regression_gate.snapshot(_reg_files)
                                        self._reg_gate_checkpoint = (
                                            self._regression_gate.pre_checkpoint(_reg_files)
                                        )
                                except Exception as _reg_exc:  # noqa: BLE001
                                    logger.warning("[回归门] 降级路径快照失败: %s", _reg_exc)
                            # 机器门禁：hint 路径同样捕获执行前内容并复位 fitness 捕获槽
                            # （旧代码 hint 路径未复位，会读到上一轮残留 fitness）。
                            reset_fitness_capture()
                            _local_pre_ckpt = self._reg_gate_checkpoint
                            _local_target_files = list(self._reg_gate_files or [])
                            for _raw_t in (
                                str(_hint_target or ""),
                                str((hint.get("params") or {}).get("file_path") or ""),
                            ):
                                if _raw_t.endswith(".py") and _raw_t not in _local_target_files:
                                    _local_target_files.append(_raw_t)
                            _rroot_h = str(proposal.get("_project_root") or "") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                            for _tf in _local_target_files:
                                _tf_rel = str(_tf).replace("\\", "/")
                                while _tf_rel.startswith("./"):
                                    _tf_rel = _tf_rel[2:]
                                if os.path.isabs(_tf):
                                    try:
                                        _tf_rel = os.path.relpath(_tf, _rroot_h).replace("\\", "/")
                                    except ValueError:
                                        pass
                                try:
                                    _abs_h = _tf if os.path.isabs(_tf) else os.path.join(_rroot_h, _tf_rel)
                                    with open(_abs_h, "r", encoding="utf-8", errors="replace") as _fh_h:
                                        _pre_content_map[_tf_rel] = _fh_h.read()
                                except OSError:
                                    _pre_content_map.setdefault(_tf_rel, "")
                            action = EvolutionAction(
                                action=_hint_action,
                                target=_hint_target,
                                params=hint.get("params", {}),
                                reason=proposal.get("remedy", "规则式降级进化"),
                            )
                            result = self._executor._dispatch(action)
                            action.executed = True
                            action.result = result
                            evolution_actions = [{"action": action.action, "target": action.target, "result": result}]
                            logger.info("规则式降级进化动作执行: %s → %s", hint["action"], result[:100] if result else "空")
                    except Exception as exc:
                        logger.warning("规则式降级进化动作异常: %s", exc)

        # ── GUARD 回归门：执行后逐文件行为对比（2026-12-13 论文学习落地）──
        # GUARD (arXiv:2611.23476)：执行后逐项检查，把检查项分为
        # 新引入退步 / 修复 / 预存在缺口；「新引入退步」→ 拒绝 + 外科回滚 + 留档。
        # RSI-Prime (arXiv:2611.23138) 教训：「执行没报错不代表选择正确」——
        # 此门在文案级产出判据之上补行为级判据。
        # 语法/解析破坏属阻断级，一律拒绝（GUARD「阻断性错误严格归零」），
        # 即使净增益为正也回滚保旧版。
        if (self._regression_gate is not None and self._reg_gate_pre
                and evolution_actions):
            try:
                _gate = self._regression_gate.evaluate(
                    self._reg_gate_pre,
                    self._reg_gate_files,
                    proposal_text=json.dumps(
                        {k: proposal.get(k, "") for k in ("name", "remedy", "evolution_hint")},
                        ensure_ascii=False, default=str,
                    ),
                )
                _gate["round"] = round_num
                _gate["target"] = target
                # ── step2: 真 fitness 结构化结果上穿进回归门 ──
                # 旧路径里 evolve() 把 FitnessResult 转成字符串后逸出，门只看
                # 语法/AST → 89/89 放行、net_gain 恒 0。合并逻辑抽成模块级
                # 函数，便于生产路径验收直接驱动，不在脚本里复制逻辑。
                _gate = merge_fitness_into_gate(_gate, get_fitness_capture())
                if _gate["accepted"]:
                    self._regression_gate.record_decision(_gate, rolled_back=False)
                    logger.info(
                        "[回归门] 通过: target=%s net_gain=%d 修复=%d",
                        target, _gate["net_gain"], len(_gate["improvements"]),
                    )
                else:
                    _local_reg_ok = False
                    # 修复 CheckpointInfo.rollback AttributeError：数据对象无 rollback
                    # 方法，改由 RegressionGate 用缓存的 manager 做外科回滚。
                    _rb_ok = self._regression_gate.rollback_pre_checkpoint(
                        self._reg_gate_checkpoint,
                        files=(_local_target_files or _gate["files"]),
                    )
                    self._regression_gate.record_decision(_gate, rolled_back=_rb_ok)
                    _reg_reason = (
                        "[回归门拒绝] 行为回归检查失败: "
                        + "; ".join(
                            f"{r.get('file', '')}:{r.get('kind', '')}"
                            for r in _gate["regressions"][:3]
                        )
                        + (" → 已外科回滚" if _rb_ok
                           else " → 无执行前检查点，未回滚（仅判失败）")
                    )
                    # 回写进结果文案：含「失败」字样，下游 _corrected_adopted_value /
                    # weakness_cooldown / 失败签名账本都会按失败记账（不进采纳账）。
                    for _ea in evolution_actions:
                        _ea["result"] = str(_ea.get("result") or "") + "\n" + _reg_reason
                    logger.error("[回归门] target=%s: %s", target, _reg_reason)
            except Exception as _reg_eval_exc:  # noqa: BLE001
                _local_reg_ok = False
                logger.warning("[回归门] 评估异常（按不通过处理）: %s", _reg_eval_exc)
            finally:
                self._reg_gate_pre = None
                self._reg_gate_files = []
                self._reg_gate_checkpoint = None

        # ── 采纳标记修正 v2 + 2026-12-23 P0 机器四件套门禁 ──
        # 内置状态类采纳（skill/self_heal/伪程序参数）不走源码机器四件套；
        # 其余一切源码改动：LLM should_adopt 不再具有一票通过权，必须由
        # evaluate_source_machine_gate 在 archive.record 之前裁决，且先验收后落袋。
        _machine_reason = ""
        # P1-5(B)：champion 合入门裁决记录（None = 未评估 / 内置状态类采纳）。
        _champion_record: Optional[dict[str, Any]] = None
        if not _builtin_adopted:
            from .paired_verification import (
                evaluate_source_machine_gate,
            )
            _rroot_mg2 = str(proposal.get("_project_root") or "") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

            def _rel_norm(p: Any) -> str:
                s = str(p or "").replace("\\", "/")
                if os.path.isabs(s):
                    try:
                        s = os.path.relpath(s, _rroot_mg2).replace("\\", "/")
                    except ValueError:
                        pass
                while s.startswith("./"):
                    s = s[2:]
                return s

            _rel_targets = []
            for _t in _local_target_files:
                _rt = _rel_norm(_t)
                if _rt.endswith(".py") and _rt not in _rel_targets:
                    _rel_targets.append(_rt)
            for _ea in evolution_actions:
                _rt = _rel_norm((_ea or {}).get("target"))
                if _rt.endswith(".py") and _rt not in _rel_targets:
                    _rel_targets.append(_rt)
            for _rt in _rel_targets:
                if _rt not in _pre_content_map:
                    try:
                        with open(os.path.join(_rroot_mg2, _rt), "r",
                                  encoding="utf-8", errors="replace") as _fh_e:
                            _pre_content_map[_rt] = _fh_e.read()
                    except OSError:
                        _pre_content_map[_rt] = ""

            def _restore_pre_contents() -> bool:
                _all_ok = True
                for _rt, _orig in _pre_content_map.items():
                    _full = os.path.join(_rroot_mg2, _rt)
                    try:
                        _cur = None
                        if os.path.exists(_full):
                            with open(_full, "r", encoding="utf-8", errors="replace") as _fh_c:
                                _cur = _fh_c.read()
                        if _cur != _orig and _orig != "":
                            with open(_full, "w", encoding="utf-8", newline="") as _fh_w:
                                _fh_w.write(_orig)
                    except Exception as _rb_e:  # noqa: BLE001
                        _all_ok = False
                        logger.error("[机器门禁] 回写失败 %s: %s", _rt, _rb_e)
                return _all_ok

            _after_map: dict[str, str] = {}
            for _rt in _rel_targets:
                try:
                    with open(os.path.join(_rroot_mg2, _rt), "r",
                              encoding="utf-8", errors="replace") as _fh_a:
                        _after_map[_rt] = _fh_a.read()
                except OSError:
                    _after_map[_rt] = ""

            _fit_cap = aggregate_fitness_capture(get_fitness_capture())
            _acc_ids_mg = [
                str(n).strip() for n in (proposal.get("acceptance_test") or [])
                if str(n).strip()
            ]
            _acc_after = None
            _reg_mini_ok = bool(_local_reg_ok)
            try:
                if _acc_ids_mg:
                    _acc_judge = getattr(self._executor, "_fitness_judge", None)
                    if _acc_judge is None:
                        _acc_after = {
                            "all_passed": False, "degraded": False,
                            "summary": "fitness_judge_not_configured",
                        }
                    else:
                        _acc_after = _acc_judge.evaluate_acceptance(_acc_ids_mg)
                        proposal["_acceptance_after"] = _acc_after
                        proposal["_acceptance_total"] = _acc_after.get("total", 0)
                    _mini_g = merge_fitness_into_gate(
                        {"accepted": True, "net_gain": 0, "regressions": [],
                         "improvements": [], "files": []},
                        get_fitness_capture(),
                    )
                    _reg_mini_ok = bool(_reg_mini_ok and _mini_g.get("accepted", True))
                    if _acc_after.get("degraded"):
                        proposal["_acceptance_status"] = "judge_degraded"
                    elif _acc_after.get("all_passed") and _reg_mini_ok:
                        proposal["_acceptance_status"] = "resolved"
                    else:
                        proposal["_acceptance_status"] = "not_resolved"

                # 受控渐进采纳：每日限额内允许「12 门全过 + 真 fitness 0 新失败」
                # 的 NEUTRAL 干净补丁落袋，解开「测试只读 + 基线全绿」死锁。
                _progressive_allowed = False
                try:
                    _max_prog = int(
                        os.environ.get("YZT_PROGRESSIVE_ADOPT_MAX_PER_DAY", "2")
                    )
                    try:
                        from . import gate_governor as _gg
                        if _gg.is_enabled():
                            _max_prog = int(_gg.effective_params()["progressive_max_per_day"])
                    except Exception:  # noqa: BLE001
                        pass
                    if _max_prog > 0:
                        _arc_path = os.path.join(
                            os.path.dirname(os.path.abspath(__file__)),
                            "data", "evolution_archive.jsonl",
                        )
                        _today_utc = time.strftime("%Y-%m-%d", time.gmtime())
                        _prog_used = 0
                        if os.path.exists(_arc_path):
                            with open(_arc_path, "r", encoding="utf-8", errors="replace") as _af:
                                for _line in _af:
                                    if "machine_verified_progressive_no_regression" not in _line:
                                        continue
                                    try:
                                        _rec = json.loads(_line)
                                    except Exception:  # noqa: BLE001
                                        continue
                                    if str(_rec.get("ts", "")).startswith(_today_utc) and _rec.get("adopted"):
                                        _prog_used += 1
                        _progressive_allowed = _prog_used < _max_prog
                except Exception as _prog_exc:  # noqa: BLE001
                    logger.warning("[渐进采纳] 配额判定异常，按严格模式: %s", _prog_exc)

                _m_ok, _m_why = evaluate_source_machine_gate(
                    evolution_actions=evolution_actions,
                    changed_files=_rel_targets,
                    before_map=_pre_content_map,
                    after_map=_after_map,
                    fitness=_fit_cap,
                    acceptance_after=_acc_after,
                    regression_accepted=_reg_mini_ok,
                    proposal_name=str(proposal.get("name") or ""),
                    progressive_allowed=_progressive_allowed,
                )
                try:
                    from . import gate_governor as _gg
                    if _gg.is_enabled() and not _m_ok:
                        _gg._current().observe_rejection("MACHINE_GATE", _m_why)
                except Exception:  # noqa: BLE001
                    pass
            except Exception as _mg_exc:  # noqa: BLE001
                _m_ok, _m_why = False, f"machine_gate_exception:{type(_mg_exc).__name__}"
                logger.error("[机器门禁] 裁决异常，fail-closed 拒绝: %s", _mg_exc)

            # ── P1-5(B) champion 合入门（2026-12-23）──
            # 机器四件套回答「这条候选本身有没有真实改善」；champion 合入门
            # 回答「它是不是比 master 上已经落袋的最好版本更好」。只有不差于
            # 当前 champion（带分母漂移容忍带，见 champion_gate 模块注释）
            # 才允许合回主树 / 落袋；否则按机器门未通过处理——归档留种
            # （adopted=False，保留 code_commit / benchmark_score）、主树零改动。
            if _m_ok:
                try:
                    from .champion_gate import champion_gate_verdict
                    _champ_info = champion_gate_verdict(
                        _benchmark_score_from_capture(get_fitness_capture()),
                        self.archive.champion_entry(),
                        candidate_total=_benchmark_total_from_capture(get_fitness_capture()),
                    )
                    _champion_record = {
                        "verdict": str(_champ_info.get("verdict") or ""),
                        "reason": str(_champ_info.get("reason") or ""),
                        "candidate_score": float(_champ_info.get("candidate_score") or 0.0),
                        "champion_score": float(_champ_info.get("champion_score") or 0.0),
                        "champion_entry": str(_champ_info.get("champion_entry") or ""),
                        "tolerance": float(_champ_info.get("tolerance") or 0.0),
                    }
                    # 过期阀门 / 分母可比性证据（超龄或分母不可比放行时能对账）
                    for _ck in ("champion_age_days", "max_age_days",
                                "candidate_total", "champion_total"):
                        if _ck in _champ_info:
                            _champion_record[_ck] = _champ_info.get(_ck)
                    if not _champ_info.get("ok", True):
                        _m_ok = False
                        _m_why = (
                            "champion_gate_below_champion:"
                            f"cand={_champion_record['candidate_score']:.4f}"
                            f"<champ={_champion_record['champion_score']:.4f}"
                            f"(entry={_champion_record['champion_entry']},"
                            f"tol={_champion_record['tolerance']:.2f})"
                        )
                        logger.warning(
                            "[champion 合入门] 候选不优于 champion，拒绝合入: %s",
                            _m_why,
                        )
                    else:
                        logger.info(
                            "[champion 合入门] 通过: verdict=%s cand=%.4f champ=%.4f",
                            _champion_record["verdict"],
                            _champion_record["candidate_score"],
                            _champion_record["champion_score"],
                        )
                except Exception as _cg_exc:  # noqa: BLE001
                    # 合入门是「择优」不是「安全」：评估异常时放行（不制造
                    # 死锁），但必须留证据。
                    _champion_record = {
                        "verdict": "error",
                        "reason": f"champion_gate_exception:{type(_cg_exc).__name__}",
                    }
                    logger.warning(
                        "[champion 合入门] 评估异常，放行: %s", _cg_exc,
                    )

            # ── P1-5 worktree 分支：机器四件套通过后才把改动合回主树 ──
            # worktree 里候选只改了隔离工作树（主树在裁决期间零改动）；只有
            # 门通过才合回主树同名文件。合回被拒（主树已前进 → 冲突 / 无净改动）
            # 一律按机器门未通过处理，绝不静默覆盖别人的更新。
            if _m_ok and branch_ctx is not None:
                from .lineage_worktree import merge_worktree_changes_to_main
                _mb_ok, _mb_why = merge_worktree_changes_to_main(
                    main_root=str(branch_ctx.get("main_root") or ""),
                    worktree_root=str(branch_ctx.get("worktree") or ""),
                    rel_files=_rel_targets,
                    before_map=_pre_content_map,
                    after_map=_after_map,
                )
                if not _mb_ok:
                    _m_ok, _m_why = False, _mb_why
                    logger.warning(
                        "[P1-5 worktree] 机器门已通过，但合回主树被拒: %s",
                        _mb_why,
                    )

            _machine_reason = _m_why
            proposal["machine_verdict_reason"] = _m_why
            if _m_ok:
                adopted = True
                _correction_reason = ""
                proposal["paired_verdict"] = _m_why
                proposal["should_adopt"] = True
            else:
                adopted = False
                _correction_reason = _m_why
                proposal["paired_verdict"] = _m_why
                proposal["should_adopt"] = False
                _rb_restored = _restore_pre_contents()
                logger.warning(
                    "[机器门禁拒绝] target=%s: %s（工作树原始内容回写=%s）",
                    target, _m_why, _rb_restored,
                )
                _fail_tag = f"\n[机器验收门拒绝·失败] {_m_why}" + (
                    " → 已回滚" if _rb_restored else " → 回滚异常"
                )
                if not evolution_actions:
                    # 没有动作记录时保留 no_actions 记账语义
                    pass
                for _ea in evolution_actions:
                    _ea["result"] = str(_ea.get("result") or "") + _fail_tag
        else:
            adopted, _correction_reason = _corrected_adopted_value(
                adopted, _builtin_adopted, evolution_actions,
            )
            proposal["should_adopt"] = adopted
        _flipped_by_correction = bool(_correction_reason)
        if _correction_reason == "no_actions":
            logger.warning(
                "[采纳修正] target=%s: 无任何进化动作进入执行，修正 adopted=False（原为账面采纳）",
                target,
            )
        elif _correction_reason == "no_substantive_output":
            logger.warning(
                "[采纳修正] target=%s: %d 个动作全部无实质产出（失败/no-op/被拒），修正 adopted=False",
                target, len(evolution_actions),
            )

        # ── UCB1 策略老虎机结算（AIDE² 思想，2026-12-13）──
        # reward = 修正后真实采纳且有实质产出（不用 LLM 自报的 should_adopt）。
        if self._strategy_bandit is not None:
            _ucb1_strategy = str(proposal.get("_ucb1_strategy") or "")
            if _ucb1_strategy:
                try:
                    _ucb1_reward = 1 if (
                        adopted and evolution_actions
                        and _has_substantive_action(evolution_actions)
                    ) else 0
                    self._strategy_bandit.record(
                        _ucb1_strategy, _ucb1_reward,
                        round_num=round_num, target=target,
                    )
                except Exception as _ucb_rec_exc:  # noqa: BLE001
                    logger.debug("[策略老虎机] 结算异常（忽略）: %s", _ucb_rec_exc)

        # ── 导师目标完成检测（2026-11-14）──
        # 背景：mentor_goal.json 一旦写入就永不更新——即使目标函数早已
        # 从"空壳"变为有真实逻辑，守护进程仍每轮重读同一目标、重复修改
        # 同一函数（_refresh_oauth2_token 被改 6+ 次，5 个 applied commit）。
        # 修复：本轮进化动作成功修改了导师目标指向的 target 文件 →
        # 视为目标已交付，清除内存目标 + 磁盘 mentor_goal.json 标记完成；
        # 超过 _MENTOR_GOAL_MAX_ROUNDS 轮未交付 → 自动过期。
        if self._mentor_goal:
            self._check_mentor_goal_delivered(evolution_actions, round_num=round_num)

        # 记录弱点冷却结果：执行了进化动作 → 按产出判有效性；
        # no-op 拒绝（如伪程序 priority 到上限）没有 evolution_actions，
        # 但同样是一次「尝试过且无效」，必须记入冷却，否则同一弱点每轮被
        # 重新选中（实测 pp_unused 连续 76 轮空转、元学习检测死胡同却无法换策略）。
        if self._weakness_cooldown and (evolution_actions or not adopted):
            weakness_type = weakness.get("type", "")
            if weakness_type:
                # v2（2026-11-18）：按「实质有效产出」判定有效性。
                # 旧判断（不含 error 即有效）把「无配置变更」等 no-op 判为有效，
                # 冷却永不触发，同一弱点被反复空转（实测 update_config->config 连续多轮）。
                # 2026-11-23：无 evolution_actions 的 no-op 拒绝路径，effective=False
                # 走这里累加无效计数；真实采纳（adopted=True 且有动作）才判有效。
                effective = _has_substantive_action(evolution_actions) if evolution_actions else False
                strategy = (
                    "; ".join(f"{a['action']}->{a['target']}" for a in evolution_actions[:3])
                    if evolution_actions else f"no-op拒绝:{target}"
                )
                self._weakness_cooldown.record_result(
                    weakness_type=weakness_type,
                    effective=effective,
                    strategy=strategy,
                    round_num=round_num,
                    # 细分到具体实例记账：避免类别桶（tool_repeated_failure /
                    # pp_unused）僵尸冷却封杀同类别全部真实弱点（2026-12-08
                    # 生产实测 weaknesses=0 根因）。
                    weakness=weakness,
                )

        # 采样变异父本：HGM CMP Thompson 采样（2026-12-03），
        # 谱系聚合成败取代均匀随机——高产谱系获得更多扩展机会，
        # 未回滚的未采纳节点也参与竞争（元生产力-性能错配修正）。
        # P1-5：采样已前移到 _adopt_and_archive（执行前）——同一份 parent 既要
        # 写进归档 parent_id，也要用它的 code_commit 决定候选评估根（worktree/live）。
        # 无 parent 入参直接调 body（老测试/兼容）时在这里采样。
        if parent is None:
            parent = self._sample_parent_entry(round_num)
        parent_id = parent.get("entry_id", "") if parent else ""

        # 采集采纳前度量
        metrics_before = self._collect_metrics()

        # ── P1-5（2026-12-23）：真谱系锚点 ──
        # 旧档案节点只有 parent_id 字符串，没有任何代码状态指针（HGM 的「谱系树」
        # 不是代码树）。这里记两个机器事实：
        #   code_commit     = 本条裁决所依据的代码状态（HEAD SHA；落袋后会改写成落袋 commit）
        #   benchmark_score = 本轮机 fitness 的最保守通过率（无体检时为 0.0）
        _cc_root = (
            str(proposal.get("_project_root") or "")
            or os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))))
        )
        _entry_code_commit = _git_head_sha(_cc_root)
        _entry_benchmark = _benchmark_score_from_capture(get_fitness_capture())
        _entry_benchmark_total = _benchmark_total_from_capture(get_fitness_capture())

        # 记录到存档树
        entry = ArchiveEntry(
            entry_id=EvolutionArchive.new_entry_id(),
            round=round_num,
            weakness=weakness,
            proposal={
                "name": proposal.get("name", ""),
                "target": target,
                "remedy": proposal.get("remedy", ""),
                "confidence": proposal.get("confidence", 0.0),
                "evolution_actions": evolution_actions,
                # P0 配对裁决（2026-12-07）：归档必须记录执行后的真实裁决原因。
                # 之前只写在 proposal 临时 dict 上，被这里的白名单滤掉，
                # 导致归档永远看不到「验证说可采纳但执行没落地」的证据。
                "paired_verdict": proposal.get("paired_verdict", ""),
            },
            validation_result={
                "should_adopt": _llm_should_adopt,
                "validation_method": proposal.get("validation_method", ""),
                "risk": proposal.get("risk", ""),
                "reasoning": proposal.get("reasoning", ""),
                "machine_should_adopt": bool(adopted),
                "machine_reason": _machine_reason,
                # P1-5：裁决所依据的代码状态分支（worktree 隔离 / live 主树）
                "lineage_branch": ("worktree" if branch_ctx is not None else "live"),
                "lineage_parent_commit": (
                    str(branch_ctx.get("parent_commit") or "")
                    if branch_ctx is not None else ""
                ),
            },
            adopted=adopted,
            parent_id=parent_id,
            metrics_before=metrics_before,
            code_commit=_entry_code_commit,
            benchmark_score=_entry_benchmark,
            benchmark_total=_entry_benchmark_total,
            # P1-5(C)：本条候选的墙钟代价（执行+验收+fitness 全包，真实计时）
            cost_seconds=round(time.monotonic() - _t_body_start, 3),
        )
        # P1-5(B)：champion 合入门裁决写进归档（可审计的机器事实）。
        if _champion_record is not None:
            entry.validation_result["champion_gate"] = dict(_champion_record)

        # 采集采纳后度量
        entry.metrics_after = self._collect_metrics()

        # B5: 将因果分析报告写入 ArchiveEntry
        causal_report = weakness.get("causal_report")
        if causal_report:
            entry.metadata = entry.metadata or {}
            entry.metadata["causal_graph"] = causal_report.get("causal_graph", {})
            entry.metadata["causal_root_causes"] = causal_report.get("root_causes", [])
            entry.metadata["causal_confidence"] = causal_report.get("confidence", 0.0)

        # ── 经验资产化：提取结构化经验 + 失败归因链 ──
        entry.experience = self._extract_experience(proposal, entry, parent_id)
        entry.attribution = self._build_attribution(proposal, evolution_actions, adopted)

        # ── P0-3: 失败分类器——结构化失败分析 + 回流 ──
        failure_classification = self._classify_failure(
            proposal=proposal,
            validation_result={
                "validation_method": proposal.get("validation_method", ""),
                "should_adopt": proposal.get("should_adopt", False),
                "risk": proposal.get("risk", ""),
                "reasoning": proposal.get("reasoning", ""),
            },
            evolution_actions=evolution_actions,
            adopted=adopted,
        )
        if failure_classification:
            entry.metadata = entry.metadata or {}
            entry.metadata["failure_classification"] = {
                "category": failure_classification["category"].value
                    if hasattr(failure_classification["category"], "value")
                    else str(failure_classification["category"]),
                "root_cause": failure_classification.get("root_cause", ""),
                "severity": failure_classification.get("severity", 0.0),
                "suggested_strategy": failure_classification.get("suggested_strategy", ""),
                "reusable": failure_classification.get("reusable", False),
            }

        # ── P1-1: 伪改进检测器——检测表面改进和过拟合 ──
        if adopted and self._pseudo_detector is not None:
            try:
                pseudo_verdict = self._pseudo_detector.check(
                    entry_id=str(entry.round_num) if hasattr(entry, "round_num") else "",
                    metrics_before=self._last_cycle_result.get("metrics", {}) if self._last_cycle_result else {},
                    metrics_after=self._calculate_metrics() if hasattr(self, "_calculate_metrics") else {},
                    adopted=adopted,
                    evolution_actions=evolution_actions,
                )
                entry.metadata = entry.metadata or {}
                entry.metadata["pseudo_improvement"] = {
                    "is_pseudo": pseudo_verdict.is_pseudo,
                    "confidence": pseudo_verdict.confidence,
                    "reason": pseudo_verdict.reason,
                    "recommended_action": pseudo_verdict.recommended_action,
                    "ood_detected": pseudo_verdict.ood_detected,
                }
                if pseudo_verdict.is_pseudo and pseudo_verdict.recommended_action == "rollback":
                    logger.warning(
                        "伪改进检测: 建议回滚 (confidence=%.2f reason=%s)",
                        pseudo_verdict.confidence, pseudo_verdict.reason,
                    )
            except Exception:  # noqa: BLE001
                pass  # no_raise

        # ── AHE 决策可观测性（2026-12-24）：把本条提案结算成可证伪契约 ──
        # 预测（LLM 自评 validation_result.should_adopt + proposal.confidence）↔
        # 事实（机器 machine_should_adopt）：结算写进 validation_result（随归档留证），
        # 并 append 到校准账本（供下一轮 evolve prompt 的「自评校准」区块回灌）。
        # 纯观测层：绝不改变 adopted / 任何门的裁决；异常不打断进化。
        try:
            from .edit_contract import settle_contract
            _contract = settle_contract(entry.to_dict())
            entry.validation_result["edit_contract"] = {
                "verdict": _contract["verdict"],
                "brier": _contract["brier"],
                "llm_should_adopt": _contract["llm_should_adopt"],
                "machine_adopted": _contract["machine_adopted"],
            }
        except Exception:  # noqa: BLE001
            pass
        entry_id = self.archive.record(entry)
        try:
            _contract_ledger = self._edit_contract_ledger_for_archive()
            if _contract_ledger is not None:
                _contract_ledger.record(entry.to_dict())
        except Exception:  # noqa: BLE001 - 观测层绝不打断进化
            pass

        # 采纳修正翻转后回写提案标记（同一 dict 引用时生效）：防止正信号 B
        # （adopted_proposal）把已修正条目继续当「已验证采纳」计入成功率。
        # 放在存档之后，保证 ArchiveEntry.validation_result 保留评估器原判。
        if _flipped_by_correction:
            proposal["should_adopt"] = False

        # ── 程序数据库记录（OpenEvolve 式 Program Database + MAP-Elites 双选择压力）──
        # 采纳成功 → 记录灵感种子（含 fitness/novelty 双选择压力，供下一代变异采样）
        # 采纳失败 → 记录失败工件（工件反馈侧信道，注入下一代提示避坑）
        try:
            from .evolution_program_database import get_program_database
            _pdb = get_program_database()
            if adopted and evolution_actions:
                # ── P4 创新引擎：测量 fitness + novelty 双选择压力 ──
                _fitness_score = 0.0
                _novelty_score = 0.0
                try:
                    # 从动作中提取被修改的文件路径
                    # EvolutionAction.result 是 str 不是 dict，文件路径主要在 target 字段
                    _modified_files: set[str] = set()
                    for a in evolution_actions:
                        _fp = ""
                        # 1) target 字段最常携带模块路径（如 auto_evolve/engine/xxx.py）
                        _t = str(a.get("target", "") or "")
                        if _t.endswith(".py") and os.path.isfile(_t):
                            _fp = _t
                        # 2) params.file_path（modify_source_diff 等动作）
                        if not _fp and isinstance(a.get("params"), dict):
                            _pf = str(a["params"].get("file_path", "") or "")
                            if _pf.endswith(".py") and os.path.isfile(_pf):
                                _fp = _pf
                        # 3) result 为 dict 时（少数路径）
                        if not _fp and isinstance(a.get("result"), dict):
                            _rf = str(a["result"].get("file_path", "") or a["result"].get("path", "") or "")
                            if _rf.endswith(".py") and os.path.isfile(_rf):
                                _fp = _rf
                        if _fp:
                            _modified_files.add(os.path.normpath(_fp))
                    if _modified_files:
                        from .evolution_fitness import measure_code_quality
                        from .evolution_novelty import get_evolution_novelty
                        _nov = get_evolution_novelty()
                        _scores = []
                        _novs = []
                        for _mf in list(_modified_files)[:3]:  # 最多测3个文件
                            try:
                                _scores.append(measure_code_quality(_mf).quality_score())
                                _code = Path(_mf).read_text(encoding="utf-8", errors="replace")
                                _novs.append(_nov.assess(_code).novelty_score())
                            except Exception:  # noqa: BLE001
                                pass
                        if _scores:
                            _fitness_score = sum(_scores) / len(_scores)
                        if _novs:
                            _novelty_score = sum(_novs) / len(_novs)
                        logger.info(
                            "[Innovation] fitness=%.3f novelty=%.3f files=%d target=%s",
                            _fitness_score, _novelty_score, len(_modified_files), target,
                        )
                except Exception as _meas_exc:
                    logger.debug("fitness/novelty 测量异常（不影响记录）: %s", _meas_exc)
                if not _modified_files:
                    logger.info(
                        "[Innovation] 无.py修改文件可测量 target=%s actions=%d "
                        "（伪程序/配置类采纳，fitness/novelty 记 0）",
                        target, len(evolution_actions),
                    )

                _pdb.record_success(
                    proposal=proposal,
                    evolution_actions=evolution_actions,
                    improvement=0.0,
                    round_num=round_num,
                    fitness=_fitness_score,
                    novelty=_novelty_score,
                )
                logger.info(
                    "[ProgramDB] record_success: target=%s round=%d fit=%.3f nov=%.3f",
                    target, round_num, _fitness_score, _novelty_score,
                )

                # ── 第13门：语义新颖性信息门（P4 创新引擎）──
                # 不做硬拒绝（KILO 模型 bug-fix 风格 novelty≈0.42，硬拒绝会停摆进化），
                # 而是分级标记：novelty≥0.55 → 创新采纳（名人堂候选）；
                #               novelty<0.55 → 常规修复（维持进化连续性）。
                # 连续低新颖性由 goal_generator 的 ε 探索率自动补偿。
                _NOVELTY_THRESHOLD = 0.55
                if _novelty_score >= _NOVELTY_THRESHOLD:
                    logger.info(
                        "[Gate13-创新] ★ 创新采纳! target=%s novelty=%.3f fitness=%.3f"
                        " adoption_score=%.3f (进入创新名人堂候选)",
                        target, _novelty_score, _fitness_score,
                        _fitness_score * 0.6 + _novelty_score * 0.4,
                    )
                else:
                    logger.info(
                        "[Gate13-常规] 常规修复采纳 target=%s novelty=%.3f (< %.2f)"
                        " — 非创新但维持进化连续性",
                        target, _novelty_score, _NOVELTY_THRESHOLD,
                    )

                # 采纳后代码库符号已变化，失效 novelty 缓存
                try:
                    from .evolution_novelty import get_evolution_novelty
                    get_evolution_novelty().invalidate_cache()
                except Exception:  # noqa: BLE001
                    pass
            elif not adopted and target:
                # 收集失败信息
                _err_msgs = []
                for a in evolution_actions:
                    r = str(a.get("result", ""))
                    if "失败" in r or "error" in r.lower():
                        _err_msgs.append(r[:200])
                _pdb.record_failure(
                    target=target,
                    action=evolution_actions[0].get("action", "") if evolution_actions else "",
                    error_message="; ".join(_err_msgs)[:300] if _err_msgs else "",
                    reject_reason=proposal.get("risk", "") or proposal.get("reasoning", "")[:200],
                    round_num=round_num,
                )
                logger.info("[ProgramDB] record_failure: target=%s round=%d", target, round_num)
        except Exception as _pdb_exc:
            logger.warning("程序数据库记录异常（不影响进化）: %s", _pdb_exc)

        # 经验继承：如果有父本经验，标记继承关系
        if entry.experience and parent_id:
            self.archive.inherit_experience(parent_id, entry_id)

        if adopted:
            logger.info("已采纳候选: %s (entry=%s) actions=%d exp=%s attr=%s",
                        proposal.get("name", ""), entry_id, len(evolution_actions),
                        "✓" if entry.experience else "✗",
                        entry.attribution.get("failure_point", "") if entry.attribution else "N/A")
            return entry_id, evolution_actions

        # 未真实落地（含 v2 账面修正翻转）：条目已存档，但返回 None 使其不进入
        # result["adopted"]——心跳 Adopted 计数 / 改进分 / 自适调节奏由此保持诚实。
        # 旧实现一律返回 entry_id，被修正条目也被计入采纳，计数仍虚高。
        logger.info(
            "候选未真实落地，仅存档不计数: target=%s (entry=%s)", target, entry_id,
        )
        return None

    def _land_adopted_source(
        self,
        adopted_ids: list[str],
        round_num: int,
        result: dict[str, Any],
        root: str = "",
    ) -> None:
        """P1-5b（2026-12-23）：通用（非 real_task）采纳后的唯一窄提交合入口。

        P0 关掉 source_evolution 门11 的「提前 commit master」后，通用路径的
        采纳候选留在工作区却没人落袋（adopted=True 但 HEAD 不含该改动）。
        这里把落袋统一到一处：只对机器四件套已通过的条目，取动作 target 里
        **真实存在的非测试 .py** 做一次窄提交（显式 files，禁 git add -A）；
        落袋后把条目的 code_commit 改写为落袋 commit（真谱系锚点）。

        落袋失败 → 条目翻回 adopted=False / rolled_back 并从 result["adopted"]
        移除（双账本一致，不留虚假采纳）。无源码文件的内置状态类采纳跳过。
        """
        if not adopted_ids:
            return
        root = root or os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        landings: list[dict[str, Any]] = []
        for _eid in list(adopted_ids):
            try:
                _ent = self.archive.get(_eid)
                if not isinstance(_ent, dict):
                    continue
                _acts = list(
                    (_ent.get("proposal") or {}).get("evolution_actions") or [])
                _files: list[str] = []
                for _a in _acts:
                    _t = str((_a or {}).get("target") or "").replace("\\", "/")
                    if _t.endswith(".py") and _t not in _files:
                        _files.append(_t)
                if not _files:
                    # 内置状态类采纳（skill/self_heal/伪程序参数）无源码文件：不落袋
                    continue
                _title = str((_ent.get("proposal") or {}).get("name") or "")[:80]
                _land = land_real_task_change(
                    task_id=f"rsi-r{round_num}-{_eid}",
                    title=_title, files=_files, root=root,
                )
                landings.append({"entry_id": _eid, **_land})
                if _land.get("status") == "landed":
                    _head = _git_head_sha(root) or str(_land.get("commit") or "")
                    _ent["code_commit"] = _head
                    self.archive._persist_entry(_eid)
                    logger.info(
                        "[P1-5b 合入] entry=%s commit=%s files=%s",
                        _eid, str(_land.get("commit") or "")[:12],
                        _land.get("files"),
                    )
                elif _land.get("status") != "landed":
                    # 同轮前一条 entry 可能已把同一文件提交（HEAD 已含该内容，
                    # 后一条因无新 diff 得到 commit_failed）→ 视为已合入，不翻账。
                    if (_land.get("status") == "commit_failed"
                            and _git_paths_clean_vs_head(root, _files)):
                        _ent["code_commit"] = _git_head_sha(root)
                        self.archive._persist_entry(_eid)
                        logger.info(
                            "[P1-5b 已含] entry=%s 内容已在 HEAD（同轮前一条已落袋）",
                            _eid,
                        )
                        continue
                    # 落袋失败（任何非 landed 状态）：翻账，不许 adopted=True 悬空
                    _ent["adopted"] = False
                    _ent["status"] = "rolled_back"
                    _vr = _ent.setdefault("validation_result", {})
                    if isinstance(_vr, dict):
                        _vr["machine_should_adopt"] = False
                        _vr["landing_error"] = str(_land.get("status") or "")[:120]
                    self.archive._persist_entry(_eid)
                    if _eid in adopted_ids:
                        adopted_ids.remove(_eid)
                    logger.error(
                        "[P1-5b 合入失败] entry=%s status=%s reason=%s",
                        _eid, _land.get("status"),
                        str(_land.get("reason") or "")[:200],
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[P1-5b 合入异常] entry=%s: %s", _eid, exc)
        if landings:
            result["landings"] = landings

    def _autotune(self, result: dict[str, Any]) -> dict[str, Any]:
        """自适应节奏 + 收敛自检。

        依据本轮采纳/整体 effectiveness 动态调整 agent 大改进触发间隔：
        - 连续有效（有采纳）→ 放宽间隔（让已落地改进沉淀，少烧 token）；
        - 连续零效 → 收紧间隔（更快催化大改进打破僵局，但设下限 1）；
        - 零效超过阈值触发一次"收敛自检"：记入 selfcheck、强制紧节奏催化大改进，
          长期零效的具体隔离/淘汰由 evo_state 自行处置（不删除数据）。
        """
        adopted = result.get("adopted") or []
        eff = 0.0
        if self._evo_state is not None and hasattr(self._evo_state, "summary"):
            try:
                eff = (self._evo_state.summary() or {}).get("overall_effectiveness", 0.0)
            except Exception:
                pass

        if adopted:
            self._zero_effect_streak = 0
            self._effective_streak += 1
            # 系统恢复有效采纳，重置收敛自检标记，允许未来再次触发
            if self._selfcheck_claimed:
                self._selfcheck_claimed = False
                logger.info("收敛自检标记已重置：系统恢复有效采纳 (round=%d)", self._total_rounds)
        else:
            self._zero_effect_streak += 1
            self._effective_streak = 0

        cap = int(getattr(self, "_agent_refactor_every_cap", 10))
        if self._effective_streak >= 3:
            # 有效沉淀：放宽间隔，避免频繁大改进反复震荡
            self._agent_refactor_every = min(
                self._agent_refactor_every + 2, cap
            )
        elif self._zero_effect_streak >= 5 and self._agent_refactor_every > 1:
            # 连续零效：收紧间隔，更快催化大改进
            self._agent_refactor_every = max(1, self._agent_refactor_every - 1)

        # 收敛自检（阈值可经环境变量覆盖，默认连续 20 轮零效）
        reset_after = int(os.environ.get("YZT_RSI_ZERO_EFFECT_RESET", "20"))
        if self._zero_effect_streak >= reset_after and not self._selfcheck_claimed:
            self._selfcheck_claimed = True
            self._agent_refactor_every = 1
            self._last_selfcheck = {
                "at_round": self._total_rounds,
                "zero_effect_streak": self._zero_effect_streak,
                "overall_effectiveness": eff,
                "action": "diagnostic_expedite",
            }
            logger.warning(
                "收敛自检触发 (round=%d)：连续 %d 轮零效 (overall_effectiveness=%.3f)，"
                "收紧为每轮催化 agent 大改进；隔离/淘汰由 evo_state 自行处置",
                self._total_rounds, self._zero_effect_streak, eff,
            )

            # ── 自动方向建议（P3-5.1）──
            # 连续零效时分析失败模式和弱点冷却，生成方向建议推送到前端
            try:
                suggested = self._auto_suggest_direction()
                if suggested:
                    self._last_selfcheck["suggested_direction"] = suggested
                    emit(
                        RSIEventType.BUDGET_WARNING,  # 复用告警通道
                        round=self._total_rounds,
                        type="direction_suggestion",
                        direction=suggested,
                        message=f"连续 {self._zero_effect_streak} 轮无改进，建议切换方向: {suggested}",
                    )
                    logger.info(
                        "自动方向建议 (round=%d): %s",
                        self._total_rounds, suggested,
                    )
            except Exception as _dir_err:
                logger.debug("自动方向建议异常: %s", _dir_err)

        # 自适应门控：让门限自己看证据调松紧（有界、可逆、可自改进）
        snap = None
        # 真实采纳 + agent 大改进源码落地都算「系统确实动了」，避免把
        # 非 proposal 通道的真实进化误判成零采纳而过度放宽门限。
        _any_landed = bool(adopted)
        if not _any_landed:
            try:
                for _a in (result.get("evolution_actions") or []):
                    if "源码进化成功" in str(_a.get("result") or ""):
                        _any_landed = True
                        break
            except Exception:  # noqa: BLE001
                pass
        try:
            from . import gate_governor as _gg
            if _gg.is_enabled():
                _gov = _gg._current()
                _gov.observe_adoption(_any_landed)
                snap = _gov.recompute()
                logger.info(
                    "[GateGovernor] 自适应门限: %s (零采纳=%d)",
                    snap["params"], snap["zero_adopt_streak"],
                )
        except Exception as _gov_exc:  # noqa: BLE001
            logger.warning("自适应门控异常（不影响本轮）: %s", _gov_exc)

        return {
            "zero_effect_streak": self._zero_effect_streak,
            "effective_streak": self._effective_streak,
            "agent_refactor_every": self._agent_refactor_every,
            "overall_effectiveness": eff,
            "selfcheck": self._last_selfcheck,
            "selfcheck_triggered": self._selfcheck_claimed,
            "gate_adaptation": snap,
        }

    def _auto_suggest_direction(self) -> Optional[str]:
        """分析失败模式和弱点冷却，自动建议进化方向。

        策略：
        1. 从 failure_traces 统计最常见的错误类型
        2. 从 weakness_cooldown 找到冷却最久（最久没碰）的弱点
        3. 根据模式匹配建议方向：
           - 大量 TypeError/AttributeError → robustness
           - 大量性能相关 → performance
           - 大量日志缺失 → observability
           - 大量测试缺失 → test_coverage
           - 大量代码重复 → simplify
        """
        try:
            from .store import JsonlStore
            import os
            from collections import Counter

            data_dir = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "engine", "data"
            )
            if not os.path.isdir(data_dir):
                return None

            # 统计失败类型
            error_types = Counter()
            fail_path = os.path.join(data_dir, "failure_traces.jsonl")
            if os.path.isfile(fail_path):
                store = JsonlStore(fail_path)
                for rec in store.load():
                    err = str(rec.get("error_type", rec.get("error", "")))
                    if err:
                        # 提取错误类型名
                        for keyword in ["TypeError", "AttributeError", "ImportError",
                                        "ValueError", "KeyError", "TimeoutError",
                                        "ConnectionError", "JSONDecodeError"]:
                            if keyword in err:
                                error_types[keyword] += 1
                                break
                        else:
                            error_types[err[:50]] += 1

            # 分析弱点冷却
            weakness_path = os.path.join(data_dir, "weakness_cooldown.jsonl")
            stale_weaknesses = []
            if os.path.isfile(weakness_path):
                wstore = JsonlStore(weakness_path)
                for rec in wstore.load():
                    cooldown = rec.get("cooldown_until", "")
                    if cooldown:
                        stale_weaknesses.append(rec.get("target", rec.get("weakness", "")))

            # 根据错误模式匹配方向
            if error_types:
                top_errors = error_types.most_common(3)
                total_errors = sum(error_types.values())

                type_errors = sum(c for e, c in top_errors
                                  if "TypeError" in e or "AttributeError" in e
                                  or "KeyError" in e or "ValueError" in e)
                if type_errors > total_errors * 0.4:
                    return "robustness"

                if any("Timeout" in e or "Connection" in e for e, _ in top_errors):
                    return "performance"

                if any("JSON" in e or "Import" in e for e, _ in top_errors):
                    return "observability"

            # 如果有大量冷却中的弱点未解决
            if len(stale_weaknesses) > 10:
                return "test_coverage"

            # 默认建议：简化（消除重复）
            return "simplify"
        except Exception:
            return None

    def _maybe_trigger_frontend_foundry(self, round_num: int) -> Optional[dict]:
        """前端自进化通道：诊断 → 小步重构 → tsc 差分 + vitest 验收。"""
        import threading
        from . import frontend_foundry as _ff

        if not _ff.enabled() or round_num % _ff.every_rounds() != 0:
            return None
        # 与 FeatureFoundry（每 12 轮）错开，避免两个后台线程同时打 LLM
        if round_num % 12 == 0:
            return None
        if _ff.load_mission() is None:
            return None
        executor = getattr(self, "_executor", None)
        llm = getattr(executor, "llm", None)
        if llm is None:
            return None
        if getattr(self, "_frontend_foundry_busy", False):
            return None
        self._frontend_foundry_busy = True

        def _worker():
            try:
                _ff.run_once(llm, round_num)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[FrontendFoundry] 后台异常: %s", exc)
            finally:
                self._frontend_foundry_busy = False

        threading.Thread(target=_worker, daemon=True,
                         name="frontend-foundry").start()
        logger.info("[FrontendFoundry] 触发前端自主重构 (round=%d)", round_num)
        return {"round": round_num, "status": "triggered"}

    @staticmethod
    def _drift_revalidation_every() -> int:
        raw = os.environ.get("YZT_SKILL_MEMORY_DRIFT_EVERY", "50").strip()
        try:
            return int(raw)
        except ValueError:
            return 50

    def _run_drift_revalidation(self, round_num: int) -> Optional[dict]:
        """执行一次环境指纹检查/漂移重验证（异常隔离，不向主循环抛出）。"""
        try:
            from . import skill_memory as _skill_memory
            res = _skill_memory.revalidate_on_drift()
            self._last_drift_revalidation = {
                "round": round_num,
                "drift": bool((res or {}).get("drift")),
                "demoted": list((res or {}).get("demoted") or []),
                "initialized": bool((res or {}).get("initialized")),
            }
            return res if isinstance(res, dict) else None
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DriftRevalidation] 执行异常 (round=%d): %s", round_num, exc)
            self._last_drift_revalidation = {
                "round": round_num, "error": str(exc)[:200],
            }
            return None

    def _maybe_trigger_drift_revalidation(self, round_num: int) -> Optional[dict]:
        """每 N 轮触发一次；默认后台线程非阻塞，可 env 强制同步用于确定性验证。"""
        every = self._drift_revalidation_every()
        if every <= 0 or round_num % every != 0:
            return None
        if getattr(self, "_drift_revalidation_busy", False):
            return {"triggered": False, "reason": "already_running", "round": round_num}
        sync = os.environ.get("YZT_SKILL_MEMORY_DRIFT_SYNC", "0").strip().lower() in (
            "1", "true", "yes", "on")
        if sync:
            res = self._run_drift_revalidation(round_num)
            return {"triggered": True, "round": round_num, "sync": True,
                    "drift": bool((res or {}).get("drift")),
                    "initialized": bool((res or {}).get("initialized"))}
        self._drift_revalidation_busy = True

        def _work():
            try:
                self._run_drift_revalidation(round_num)
            finally:
                self._drift_revalidation_busy = False

        import threading
        threading.Thread(target=_work, name="drift-revalidation", daemon=True).start()
        logger.info("[DriftRevalidation] 触发环境指纹漂移重验证 (round=%d)", round_num)
        return {"triggered": True, "round": round_num, "sync": False}

    @staticmethod
    def _self_audit_every() -> int:
        raw = os.environ.get("YZT_SELF_AUDIT_EVERY", "10").strip()
        try:
            return int(raw)
        except ValueError:
            return 10

    def _run_self_audit(self, round_num: int) -> Optional[dict]:
        """执行一次二阶自审：只读出报告、写元发现账本并生成待审批元提案。

        异常隔离，不向主循环抛出；元提案只落盘待人工审批，绝不自动改代码。
        """
        try:
            from . import self_audit as _sa
            from .meta_finding_ledger import MetaFindingLedger
            from .meta_proposal import MetaProposalStore, build_meta_proposals

            backend_root = os.environ.get("YZT_SELF_AUDIT_BACKEND_ROOT") or str(
                Path(__file__).resolve().parents[2]
            )
            data_dir = os.environ.get("YZT_SELF_AUDIT_DATA_DIR") or engine_config().data_dir
            log_path = os.environ.get("YZT_SELF_AUDIT_LOG") or str(
                Path(__file__).resolve().parent / "data" / "rsi_daemon_runtime.log"
            )
            since = os.environ.get("YZT_SELF_AUDIT_SINCE", "AgentSourceEvolutionExecutor + EvolutionStateStore injected")
            report = _sa.run_self_audit(
                backend_root,
                log_path=log_path,
                since=since,
                since_occurrence="first",
                max_log_lines=int(os.environ.get("YZT_SELF_AUDIT_MAX_LOG_LINES", "40000")),
            )
            # 三阶闭环：方法论停滞 → 研究简报 → 自主外部学习 → 本地验收 → 元发现
            research_questions: list[dict[str, Any]] = []
            study_summary: dict[str, Any] = {}
            try:
                from . import meta_research as _mr
                _brief = _mr.record_research_brief(data_dir, report)
                _loop_qs = _mr.build_external_research_questions(report.signals.get("loop"))
                _seen_q = {q.get("id") for q in _brief.get("research_questions") or []}
                for _q in _loop_qs:
                    if _q["id"] not in _seen_q:
                        _brief.setdefault("research_questions", []).append(_q)
                        _seen_q.add(_q["id"])
                research_questions = list(_brief.get("research_questions") or [])
                if os.environ.get("YZT_EXTERNAL_STUDY", "1").strip().lower() not in (
                    "0", "false", "no", "off",
                ):
                    study_summary = _mr.study_brief(
                        _brief, data_dir=data_dir, backend_root=backend_root,
                    )
                    report.findings.extend(study_summary.get("learned_findings") or [])
            except Exception as exc:  # noqa: BLE001 - 外部学习失败绝不打断自审
                logger.debug("元研究/外部学习失败(忽略): %s", exc)

            ledger_res = MetaFindingLedger(data_dir).record_run(
                report.findings,
                report.run_id,
                meta={
                    "round": round_num,
                    "trigger": "daemon_periodic",
                    "backend_root": backend_root,
                    "log": report.signals.get("log"),
                    "study": study_summary.get("audit") or {},
                },
            )
            proposals = build_meta_proposals(
                report.findings, round_num=round_num, run_id=report.run_id,
            )
            prop_res = MetaProposalStore(data_dir).record(
                proposals, run_id=report.run_id, round_num=round_num,
            )
            summary = {
                "round": round_num,
                "run_id": report.run_id,
                "finding_count": len(report.findings),
                "new_findings": int(ledger_res.get("new_count", 0)),
                "high": sum(1 for f in report.findings if f.severity == "high"),
                "rules": sorted({f.rule_id for f in report.findings}),
                "proposals_total": int(prop_res.get("total", 0)),
                "proposals_new": int(prop_res.get("new_count", 0)),
                "research_questions": len(research_questions),
                "lessons_added": int(study_summary.get("lessons_added", 0)),
                "detector_errors": report.signals.get("detector_errors") or {},
            }
            self._last_self_audit = summary
            logger.info(
                "[SelfAudit] round=%d findings=%d new=%d high=%d proposals_new=%d rules=%s",
                round_num, summary["finding_count"], summary["new_findings"],
                summary["high"], summary["proposals_new"],
                ",".join(summary["rules"]) or "-",
            )
            return summary
        except Exception as exc:  # noqa: BLE001 - 自审异常绝不打断主循环
            logger.warning("[SelfAudit] 执行异常 (round=%d): %s", round_num, exc)
            self._last_self_audit = {"round": round_num, "error": str(exc)[:200]}
            return None

    def _maybe_trigger_self_audit(self, round_num: int) -> Optional[dict]:
        """每 N 轮触发一次二阶自审；默认后台线程非阻塞，可用 env 强制同步。"""
        every = self._self_audit_every()
        if every <= 0 or round_num % every != 0:
            return None
        if getattr(self, "_self_audit_busy", False):
            return {"triggered": False, "reason": "already_running", "round": round_num}
        sync = os.environ.get("YZT_SELF_AUDIT_SYNC", "0").strip().lower() in (
            "1", "true", "yes", "on")
        if sync:
            res = self._run_self_audit(round_num)
            return {
                "triggered": True, "round": round_num, "sync": True,
                "finding_count": int((res or {}).get("finding_count", 0)),
                "proposals_new": int((res or {}).get("proposals_new", 0)),
            }
        self._self_audit_busy = True

        def _work():
            try:
                self._run_self_audit(round_num)
            finally:
                self._self_audit_busy = False

        import threading
        threading.Thread(target=_work, name="self-audit", daemon=True).start()
        logger.info("[SelfAudit] 触发二阶自审 (round=%d, every=%d)", round_num, every)
        return {"triggered": True, "round": round_num, "sync": False}

    def _maybe_trigger_feature_foundry(self, round_num: int) -> Optional[dict]:
        """自主造功能通道：DGM 式日志诊断 → 新模块 + 隔离测试 → 真 fitness 验收。

        后台线程非阻塞执行，失败自动回滚，不影响主循环。
        """
        import threading
        from . import feature_foundry as _ff

        # 接线门每轮检测（内部按能力节流：同一能力两次检测间隔 ≥5 轮；
        # 5 轮观察窗到期且未入队的未接线能力会绕过节流在紧接下一轮入队），
        # 不依赖 foundry 12 轮触发周期，保证 adopted 能力是否被真实消费持续被记账。
        if _ff.enabled():
            try:
                _ff.check_wiring(current_round=round_num)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[FeatureFoundry] 接线检测异常: %s", exc)

        if not _ff.enabled() or round_num % _ff.FOUNDRY_EVERY() != 0:
            return None
        executor = getattr(self, "_executor", None)
        llm = getattr(executor, "llm", None)
        if llm is None:
            return None
        th = getattr(self, "_feature_foundry_thread", None)
        if th is not None and th.is_alive():
            logger.info(
                "[FeatureFoundry] 跳过触发 round=%d skipped=already_running"
                "（上一轮 FeatureFoundry 线程仍在运行）", round_num)
            return {"triggered": False, "reason": "already_running"}

        def _work():
            try:
                _ff.ensure_seed_records()
                # 元提案 mp-f575755e42a6：清扫默认 dry-run，由守护显式开启 apply
                _ff.sweep_orphans(apply=True)
                _ff.run_once(llm, round_num=round_num)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[FeatureFoundry] 后台执行异常: %s", exc)

        self._feature_foundry_thread = threading.Thread(
            target=_work, name="feature-foundry", daemon=True)
        self._feature_foundry_thread.start()
        logger.info("[FeatureFoundry] 触发自主造功能 (round=%d)", round_num)
        return {"triggered": True, "round": round_num}

    def _maybe_trigger_agent_refactor(self, round_num: int) -> Optional[dict]:
        """按周期间歇触发一次 Agent 驱动的大功能自进化（多文件重构）。

        触发条件（全部满足）：
        - 配置开启 agent_dev_enabled，且 source_refactor_every_rounds > 0；
        - 本轮号是该周期的倍数（round_num % every == 0）；
        - 执行器是 AgentSourceEvolutionExecutor（具有 _run_agent_feature）。

        用导师目标 + 元认知方向作 hint，主动让 agent 做一次多文件大改进。
        Returns 触发摘要 dict 或 None（未触发）。任何异常 no_raise。
        """
        try:
            from .config import engine_config
            cfg = engine_config()
        except Exception:
            return None
        if not getattr(cfg, "agent_dev_enabled", True):
            return None
        # 触发间隔走自适应值 self._agent_refactor_every（由 _autotune 动态调），
        # 不再硬读 config：有效沉淀时放宽、零效时收紧催化，避免高频白跑。
        every = int(getattr(self, "_agent_refactor_every", 3) or 0)
        if every <= 0:
            return None
        if round_num % every != 0:
            return None
        executor = self._executor
        if executor is None or not hasattr(executor, "_run_agent_feature"):
            return None
        if getattr(executor, "llm", None) is None:
            return None

        # 组装 hint（2026-12-30 第二轮）：按「冷却过滤 → 真实代码缺陷证据 →
        # 失败最少轮换」选目标；模拟外部工具故障不再驱动源码编辑，全部候选
        # 饱和时跳过本轮，避免把模型反复钉死在已饱和文件上空转。
        mentor = self._mentor_goal or ""
        hint = ""
        try:
            from .target_localization import format_target_hint, select_code_target
            _cfg_now = engine_config()
            _data_dir = _cfg_now.data_dir
            from .llm_rsi import _self_modifiable_files_for_prompt
            _allowed = _self_modifiable_files_for_prompt()
            _logs = [Path(_data_dir) / "rsi_daemon_runtime.log"]
            _target, _evidence = select_code_target(
                _allowed or [], data_dir=_data_dir, log_paths=_logs,
                round_num=round_num,
            )
            if not _target:
                logger.info(
                    "agent 定期大改进跳过 (round=%d): %s", round_num, _evidence,
                )
                return {"triggered": False, "reason": _evidence}
            hint = format_target_hint(_target, _evidence)
        except Exception as exc:  # noqa: BLE001
            logger.debug("定向源码目标选择失败(%s)，回退导师目标", exc)
        if mentor:
            hint = (hint + "\n导师目标：" + mentor).strip()
        if not hint:
            hint = (
                "做一次多文件大功能自进化：扫描 auto_evolve 源码，识别并消除阻碍自进化"
                "能力提升的缺陷（健壮性/日志/可观测/防腐烂），实现一处跨模块增强。"
            )
        from .llm_rsi import EvolutionAction
        action = EvolutionAction(
            action="improve_own_code", target="source",
            params={"hint": hint, "b": "big_feature_periodic"}, reason=hint,
        )
        # 后台线程非阻塞执行：agent 大改进可能耗时数分钟（感知+重构），
        # 不能让 RSI 主循环阻塞等它。结果存到 executor 供状态查看。
        import threading
        self._agent_refactor_thread: Optional[threading.Thread] = getattr(
            self, "_agent_refactor_thread", None)
        if self._agent_refactor_thread is not None and self._agent_refactor_thread.is_alive():
            logger.info("agent 大改进仍在运行，本轮跳过触发 (round=%d)", round_num)
            return {"triggered": False, "reason": "already_running"}
        summary_holder: dict[str, str] = {}

        def _worker() -> None:
            try:
                s = executor._run_agent_feature(action, hint)
            except Exception as exc:
                logger.warning("agent 定期大改进执行异常 (round=%d): %s", round_num, exc)
                s = f"执行异常: {exc}"
            summary_holder["summary"] = s
            logger.info("agent 定期大改进完成 (round=%d): %s", round_num, s[:120])
            # 完成事件（线程安全：EventBus.bind 后经 call_soon_threadsafe 发布；
            # 未绑定/无订阅者时为空转，不会破坏队列）
            emit(
                RSIEventType.AGENT_REFACTOR,
                round=round_num,
                status="done",
                summary=s or "",
            )

        self._agent_refactor_thread = threading.Thread(
            target=_worker, name="agent-refactor", daemon=True)
        self._agent_refactor_thread.start()
        emit(
            RSIEventType.AGENT_REFACTOR,
            round=round_num,
            status="started",
            hint=hint,
        )
        try:
            self._last_agent_refactor = summary_holder
        except Exception:
            pass
        return {"triggered": True, "round": round_num, "started": True}

    def _extract_experience(
        self,
        proposal: dict[str, Any],
        entry: ArchiveEntry,
        parent_id: str,
    ) -> Optional[dict]:
        """从进化尝试中提取结构化经验资产。

        将一次性 Token 消耗转化为可复用的经验，对齐 EvoMap 经验资产化理念。
        只有已采纳且产生了实际改进的条目才提取经验。

        参数：
            proposal: 改进候选
            entry: 已构建的存档条目（含 metrics_before/metrics_after）
            parent_id: 变异父本 ID（用于标记继承来源）
        返回：
            experience dict 或 None（未采纳或无改进时不提取）
        """
        if not entry.adopted:
            return None

        # 2026-12-23 P0-3：未过机器四件套门禁的采纳（如无源码改动的内部状态调整）
        # 不提取「经验资产」，杜绝把未经基准验证的调整当成功经验遗传给后代。
        validation = entry.validation_result or {}
        machine_ok = bool(validation.get("machine_should_adopt"))
        if not machine_ok:
            return None
        metrics_delta = {"deltas": {}}
        improved = True

        # 提取模式：从 remedy 和 weakness.type 提炼
        remedy = proposal.get("remedy", "")
        weakness_type = entry.weakness.get("type", "") if entry.weakness else ""
        target = proposal.get("target", "")
        pattern = remedy or f"{weakness_type}→{target}"
        if not pattern:
            return None

        # 适用条件：从 weakness 提炼
        applicable_when = weakness_type
        weakness_desc = entry.weakness.get("description", "") if entry.weakness else ""
        if weakness_desc:
            applicable_when = f"{weakness_type}: {weakness_desc[:100]}"

        # 实验依据：metrics 对比
        _mwhy = (entry.validation_result or {}).get("machine_reason", "")
        evidence = f"machine_verified:{_mwhy}" if machine_ok else "unverified"
        deltas = metrics_delta.get("deltas", {})
        if deltas:
            key_deltas = {k: v for k, v in list(deltas.items())[:3]}
            evidence = f"{evidence}; deltas={key_deltas}"

        # Token 消耗
        cost_tokens = self._tokens_used

        # 失效边界：从 validation risk 提炼
        validation = entry.validation_result or {}
        risk = validation.get("risk", "")
        failure_boundary = risk if risk else "unknown"

        # 继承来源
        inherited_from = [parent_id] if parent_id else []

        return EvolutionArchive.build_experience(
            pattern=pattern,
            applicable_when=applicable_when,
            evidence=evidence,
            cost_tokens=cost_tokens,
            failure_boundary=failure_boundary,
            inherited_from=inherited_from,
        )

    def _build_attribution(
        self,
        proposal: dict[str, Any],
        evolution_actions: list[dict],
        adopted: bool,
    ) -> dict:
        """构建失败归因链。

        精确定位失败/成功环节：hypothesis → method → code → params，
        对齐 EvoMap 归因理念，指导下一轮改进方向。

        参数：
            proposal: 改进候选
            evolution_actions: 已执行的进化动作列表
            adopted: 是否被采纳
        返回：
            attribution dict
        """
        # 假设：从 remedy 提炼
        hypothesis = proposal.get("remedy", "")

        # 方法：从 target 和 evolution_hint 提炼
        target = proposal.get("target", "")
        hint = proposal.get("evolution_hint", {})
        method = hint.get("action", target) if hint else target

        # 代码变更：从 evolution_actions 提炼
        code_changed = []
        for act in evolution_actions:
            act_target = act.get("target", "")
            if act_target:
                code_changed.append(act_target)

        # 参数变更：从 evolution_actions 的 params 提炼
        params_changed = {}
        for act in evolution_actions:
            act_params = act.get("params", act.get("result", ""))
            if isinstance(act_params, dict):
                for k, v in list(act_params.items())[:5]:
                    params_changed[k] = str(v)[:100]

        # 失败环节归因
        failure_point = ""
        if not adopted:
            # 采纳失败：根据验证结果判断失败环节
            validation = proposal.get("validation_method", "")
            confidence = proposal.get("confidence", 0.0)
            if confidence < 0.3:
                failure_point = "hypothesis"  # 假设本身有问题
            elif validation and "rule" in validation.lower():
                failure_point = "method"  # 方法不适用
            elif code_changed:
                failure_point = "code"  # 代码变更导致失败
            else:
                failure_point = "method"  # 默认方法问题
        elif evolution_actions:
            # 采纳成功但有动作结果需要记录
            for act in evolution_actions:
                result = act.get("result", "")
                if isinstance(result, str) and ("fail" in result.lower() or "error" in result.lower()):
                    failure_point = "code"
                    break

        return EvolutionArchive.build_attribution(
            hypothesis=hypothesis,
            method=method,
            code_changed=code_changed,
            params_changed=params_changed,
            failure_point=failure_point,
        )

    def _classify_failure(
        self,
        proposal: dict[str, Any],
        validation_result: dict[str, Any],
        evolution_actions: list[dict],
        adopted: bool,
    ) -> Optional[dict[str, Any]]:
        """P0-3: 使用失败分类器对进化尝试进行结构化分类。

        在 _build_attribution() 之后调用，提供更精细的失败分析。
        分类结果回流到 ErrorLedger 供后续反思使用。

        Returns:
            分类结果dict，或None（分类器不可用时）
        """
        if self._failure_classifier is None:
            return None
        try:
            return self._failure_classifier.classify(
                proposal=proposal,
                validation_result=validation_result,
                evolution_actions=evolution_actions,
                adopted=adopted,
            )
        except Exception as exc:
            logger.debug("失败分类异常: %s", exc)
            return None

    def _apply_pseudo_program_optimization(
        self, program_id: str, hint: dict[str, Any], spec: str = ""
    ) -> bool:
        """PAW 融合：应用伪程序优化动作。

        根据 evolution_hint 中的 adjustments 字段，对伪程序执行以下优化：
        1. priority_delta: 调整优先级（+/-）
        2. priority_set: 直接设置优先级
        3. on_error_strategy: 更新所有指令的 on_error 策略

        僵尸循环修复（2026-12-17）：store 中多个伪程序可共享同一
        program_id（不同 spec 各存一个文件）。旧实现取 list_all() 第一个
        ID 匹配，若该条目 priority 已在 clamp 上限则整体 no-op 拒绝，而
        弱点 spec 指向的另一个同 ID 条目永远修不到（生产实测 pp_unused
        连续 93 次无效空转）。现按 _pick_pp_candidate_order 依序尝试
        （spec 精确匹配优先），任一条目产出实质变更即保存并采纳。

        Returns True if the optimization was applied successfully.
        """
        try:
            import sys, os as _os
            _src = _os.path.join(
                _os.path.dirname(_os.path.dirname(_os.path.dirname(
                    _os.path.abspath(__file__)))),
                "src",
            )
            if _src not in sys.path:
                sys.path.insert(0, _src)
            from yanzhiti.agents.experience.pseudo_program import (
                PseudoProgram, get_pseudo_program_store,
            )

            store = get_pseudo_program_store()
            candidates = _pick_pp_candidate_order(store.list_all(), program_id, spec)

            if not candidates:
                logger.warning("PAW 优化：未找到伪程序 %s", program_id)
                return False

            params = hint.get("params", {})
            adjustments = params.get("adjustments", {})

            for pp_data in candidates:
                program = PseudoProgram.from_dict(pp_data)
                changes: list[str] = []

                # 1. Priority 调整
                # P0 空转修复（2026-11-23）：clamp 后无变化不得记入 changes。
                # 事故实证：priority 到 10.0 上限后 promote_pp 每轮 +1.0 被 clamp 掉，
                # 但旧实现仍记 "10.0 → 10.0" 并返回 True → 50/50 采纳零实质变化。
                if "priority_delta" in adjustments:
                    delta = adjustments["priority_delta"]
                    old_p = program.priority
                    program.priority = max(0.1, min(10.0, program.priority + delta))
                    if program.priority != old_p:
                        changes.append(f"priority: {old_p:.1f} → {program.priority:.1f}")

                if "priority_set" in adjustments:
                    new_p = float(adjustments["priority_set"])
                    old_p = program.priority
                    program.priority = max(0.1, min(10.0, new_p))
                    if program.priority != old_p:
                        changes.append(f"priority: {old_p:.1f} → {program.priority:.1f}")

                # 2. on_error 策略更新
                if "on_error_strategy" in adjustments:
                    new_strategy = adjustments["on_error_strategy"]
                    updated_steps = 0
                    for inst in program.instructions:
                        if hasattr(inst, "on_error") and inst.on_error != new_strategy:
                            inst.on_error = new_strategy
                            updated_steps += 1
                    if updated_steps > 0:
                        changes.append(f"on_error: {updated_steps} 步更新为 {new_strategy}")

                # 3. avoid_tools 追加
                if "add_avoid_tools" in adjustments:
                    new_tools = adjustments["add_avoid_tools"]
                    if isinstance(new_tools, list):
                        for t in new_tools:
                            if t not in program.avoid_tools:
                                program.avoid_tools.append(t)
                        changes.append(f"avoid_tools: +{len(new_tools)}")

                if changes:
                    store.save(program)
                    logger.info(
                        "PAW 优化已应用: %s(spec=%s) → [%s]",
                        program_id,
                        str(pp_data.get("spec", ""))[:40],
                        "; ".join(changes),
                    )
                    return True

            # P0 空转修复（2026-11-23）：no-op 明确判为不采纳（保留原语义）。
            # 2026-12-17 扩展：遍历完所有同 ID 候选仍无实质变更才走到这里。
            logger.debug(
                "PAW 优化：全部 %d 个同 ID 候选均无实质变更（判为 no-op，不采纳）",
                len(candidates),
            )
            return False
        except Exception as exc:
            logger.warning("PAW 优化执行异常: %s", exc)
            return False

    # ── F2: 意图护栏集成 ──────────────────────────────────────────

    def _prefilter_blocklist_actions(self, actions):
        """丢弃瞄准 RSI 红线文件的动作（执行前预过滤，返回保留列表）。

        红线清单复用 llm_rsi._SELF_MODIFY_BLOCKLIST 单一真源；全部被丢弃时
        返回空列表 → 上层走「无动作进入执行」采纳修正，冷却按无效记录。
        """
        return [a for a in (actions or []) if not _action_blocklist_hits(a)]

    def _prefilter_nonexistent_targets(self, actions) -> list:
        """丢弃**目标文件不存在**的进化动作（弱模型幻觉产物防线）。

        事故（2026-11-18 起持续 81 笔提交）：弱模型（kilo-auto/free）在
        生成进化动作时把 target 编成 ``test`` / ``target`` 之类**不存在的
        文件名**，执行器随即在**仓库根**创建该文件并提交，提交信息为
        ``[yzt-evolve] applied: test``。仓库根因此被 ``target.py``
        （内容仅 ``def hello(): return 'improved'``）污染 81 笔提交。

        根因：LLM 自由发挥文件名，而**没有任何一层校验目标是否真实存在**。
        本过滤器在执行前拦掉这类动作 —— 文件不存在 = 幻觉，不该被执行器
        "顺手创建"。这比事后清理仓库根更根本：不让幻觉落地。

        仅对源码修改类动作生效（``improve_own_code`` /
        ``modify_source`` / ``modify_source_diff``）；其他动作（技能、
        伪程序等）的 target 本就不是磁盘文件，不受影响。
        """
        _SOURCE_ACTIONS = frozenset({
            "improve_own_code", "modify_source", "modify_source_diff",
        })
        _repo_root = os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__))
        ))
        kept: list = []
        dropped = 0
        for a in (actions or []):
            if not isinstance(a, dict):
                continue
            if a.get("action") not in _SOURCE_ACTIONS:
                kept.append(a)
                continue
            target = str(a.get("target", "") or "")
            if not target or target == "rsi_self":
                kept.append(a)
                continue
            # 目标既不是绝对路径，也不是相对路径的 .py → 判为幻觉
            if not target.endswith(".py"):
                dropped += 1
                logger.warning(
                    "[幻觉目标过滤] 丢弃非 .py 目标的动作: action=%s target=%s",
                    a.get("action"), target,
                )
                continue
            full = target if os.path.isabs(target) else os.path.join(
                _repo_root, target
            )
            if not os.path.isfile(full):
                dropped += 1
                logger.warning(
                    "[幻觉目标过滤] 目标文件不存在，丢弃动作: action=%s target=%s",
                    a.get("action"), target,
                )
                continue
            kept.append(a)
        if dropped:
            logger.warning(
                "[幻觉目标过滤] 共丢弃 %d 个指向不存在文件的动作"
                "（弱模型编造文件名；不拦截则会在仓库根凭空创建文件）",
                dropped,
            )
        return kept

    def _filter_by_intent_guard(self, actions: list[dict]) -> list[dict]:
        """过滤进化动作：移除被意图护栏拦截的动作（require_confirm + blocked_auto_approve）。

        仅放行非危险动作或已获确认的动作。RSI 自动循环中无法弹出确认弹窗，
        因此 blocked_auto_approve=True 的动作直接跳过。
        """
        if not actions:
            return actions
        confirmed = []
        for act in actions:
            if not isinstance(act, dict):
                continue
            action_name = act.get("action", "")
            target = act.get("target", "")
            if not self._is_action_blocked_by_intent(action_name, target):
                confirmed.append(act)
            else:
                logger.info(
                    "进化动作被意图护栏拦截: action=%s target=%s",
                    action_name, target,
                )
        return confirmed

    def _is_action_blocked_by_intent(self, action_name: str, target: str) -> bool:
        """检查进化动作是否被意图护栏阻止。

        RSI 自修改动作（improve_own_code, modify_source_diff 等）不在
        dangerous_tool_prefixes 列表中，因此不会被拦截。
        仅当动作名命中危险前缀时才阻止。
        """
        try:
            cfg = engine_config()
            dangerous = cfg.dangerous_tool_prefixes or tuple()
            # 检查动作名是否命中危险前缀
            if any(action_name.startswith(p) or p in action_name for p in dangerous):
                return True
            # 检查目标是否为红线文件（InvariantGuard 守护）
            from .safety_classifier import SafetyClassifier
            classifier = SafetyClassifier()
            level = classifier.classify_file(target)
            if level.value in ("critical", "protected"):
                return True
            return False
        except Exception as exc:
            # 评估异常时保守放行（no_raise 原则）
            logger.debug("意图护栏评估异常，放行: %s", exc)
            return False

    def _collect_metrics(self) -> dict[str, Any]:
        """采集当前系统度量值。

        2026-12-23 P0-3：daemon 进程内 FeedbackLoop 无真实用户流量（实测 4294/4294
        轮 negative_rate=1.0 / tool_failures=6 恒定），其数值重命名为
        isolated_mem_* 并去掉负向指标语义，杜绝被 compare_metrics 当成「真实系统
        指标改善」计入改进分。真实改进只看机器验收/基准测试差分。
        """
        try:
            snap = self.engine.flywheel_snapshot()
            return {
                "isolated_mem_negative_rate": snap.get("feedback", {}).get("negative_rate", 0),
                "isolated_mem_tool_failures": snap.get("feedback", {}).get("tool_failures", 0),
                "open_candidates": snap.get("errors", {}).get("open_candidates", 0),
                "skills_mined": snap.get("skills", {}).get("skills_mined", 0),
            }
        except Exception:
            return {}

    def _calculate_improvement(self, result: dict[str, Any]) -> float:
        """计算本轮改进幅度（2026-12-23 P0-3 重写）。

        旧实现三层里两层是伪信号：daemon 内存 feedback 指标恒不变；文案有效动作
        比例加成 + 每个采纳 0.005 基础分让「无实质改进的采纳」也能得分。
        现改为只计机器验收证据与真实基准差分：
          - 真实任务 acceptance 改前复现红、改后全绿（machine_verified_acceptance）：+1.0
          - 非任务源码改动的真 fitness 净正收益（machine_verified_fitness）：+0.3
          - benchmark_delta 真实通过率/修复用例加成与新引入失败扣分（保留原尺度）
        无机器验收通过的采纳得分为 0（不再给空转兜底分）。
        """
        improvement_sum = 0.0
        for entry_id in result.get("adopted", []):
            try:
                ent = self.archive.get(entry_id) if hasattr(self.archive, "get") else None
            except Exception:  # noqa: BLE001
                ent = None
            if not ent:
                continue
            vr = ent.get("validation_result") or {}
            if not vr.get("machine_should_adopt"):
                continue
            verdict_tag = str((ent.get("proposal") or {}).get("paired_verdict") or "")
            if verdict_tag == "machine_verified_acceptance":
                improvement_sum += 1.0
            elif verdict_tag == "machine_verified_fitness":
                improvement_sum += 0.3

        # 基准测试差分（真实任务通过率变化）：无论是否账面采纳都计入，新失败必须扣分
        benchmark_delta = result.get("benchmark_delta")
        if benchmark_delta:
            new_failures = len(benchmark_delta.get("new_failures", []))
            resolved = len(benchmark_delta.get("resolved_failures", []))
            rate_delta = benchmark_delta.get("pass_rate_delta", 0)
            improvement_sum += max(0, rate_delta) * 3.0
            improvement_sum += resolved * 0.1
            improvement_sum -= new_failures * 0.5

        # 综合有效性：如果 evo_state 有 overall_effectiveness，作为乘数
        if improvement_sum > 0 and self._evo_state is not None and hasattr(self._evo_state, "summary"):
            try:
                eff = (self._evo_state.summary() or {}).get("overall_effectiveness", 0.0)
                if eff > 0:
                    improvement_sum *= (0.5 + eff)
            except Exception:  # noqa: BLE001
                pass

        return round(improvement_sum, 4)

    def _current_direction(self) -> str:
        """当前进化方向。"""
        return self.saturation.current_direction

    def _observe_step6_5_goals(self, ctx: Optional[dict[str, Any]] = None) -> list:
        """Step6.5 自目标生成的独立可测入口（SPEC-S2-M1）。

        observe() 内部也会走到 self_goal_system；这里抽出轻量方法，
        便于在不跑完整循环的情况下验证「自目标确实被调用」。no_raise。
        """
        if self._self_goal_system is None:
            return []
        try:
            goals = self._self_goal_system.generate_goals(ctx or {})
            return list(goals or [])
        except Exception:  # noqa: BLE001
            return []

    def report(self) -> dict[str, Any]:
        """status() 的契约别名（测试/外部统一用 report 取状态快照）。"""
        return self.status()

    # ---------- 状态查询 ----------

    def status(self) -> dict[str, Any]:
        """返回 RSI 循环完整状态。"""
        from .llm_rsi import ChatActivity  # 局部 import 防循环引用
        _result = {
            "phase": self._phase.value,
            "last_active_phase": self._last_active_phase.value,
            "paused_by_user": ChatActivity.active(),   # 用户聊天导致进化暂停
            "active_chat_sessions": ChatActivity.count(),
            "waiting_user_rounds": self._waiting_user_rounds,
            "zero_effect_streak": self._zero_effect_streak,
            "effective_streak": self._effective_streak,
            "agent_refactor_every": self._agent_refactor_every,
            "selfcheck_triggered": self._selfcheck_claimed,
            "selfcheck": self._last_selfcheck,
            "running": self._running,
            "halted": self._halted,
            "total_rounds": self._total_rounds,
            "current_round": self._round,
            "tokens_used": self._tokens_used,
            "budget": self.budget_tokens,
            "archive": self.archive.stats(),
            "edit_contract": self._edit_contract_stats(),
            "invariants": self.invariants.summary(),
            "saturation": self.saturation.summary(),
            "thinking_mode": self._thinking_mode.value,
            "thinking_stats": self._thinking_stats,
            "architecture_search": (
                self._architecture_search.stats()
                if self._architecture_search is not None
                else None
            ),
            "cognitive_upgrade": {
                "functional_evaluator": "connected" if self._functional_evaluator else "disconnected",
                "semantic_code_generator": "connected" if self._semantic_code_generator else "disconnected",
                "self_goal_system": (
                    self._self_goal_system.report()
                    if self._self_goal_system is not None
                    else None
                ),
            },
            "rrsi_regularization": {
                "proposal_budget": self._proposal_budget.stats() if self._proposal_budget else None,
                "proposal_pruner": self._proposal_pruner.stats if self._proposal_pruner else None,
                "failure_classifier": self._failure_classifier.stats if self._failure_classifier else None,
            },
            "p1_recursive_closure": {
                "pseudo_detector": self._pseudo_detector.stats if self._pseudo_detector else None,
                "veto_gate": self._veto_gate.stats if self._veto_gate else None,
                "policy_rewriter": self._policy_rewriter.stats if self._policy_rewriter else None,
            },
            "p2_dream_rsi": {
                "discovery_tree": self._discovery_tree.stats if self._discovery_tree else None,
                "replay_simulator": self._replay_simulator.stats if self._replay_simulator else None,
                "exploration_diversity": self._exploration_diversity.stats if self._exploration_diversity else None,
            },
            "last_cycle": self._last_cycle_result,
            "ts": utc_now_iso(),
        }

        # RSI 重构阶段 0-5 接线：追加可观测字段（纯读，不改任何决策）。
        # 采用 no_raise 包装：接线失败时 status() 仍返回原有字段。
        try:
            from .wiring import rsi_status_extras
            _result.update(rsi_status_extras(self))
        except Exception:  # noqa: BLE001
            pass
        return _result

    def resume(self) -> None:
        """从停机状态恢复（人工确认不变量违反已处理）。"""
        self._halted = False
        self.invariants.reset()
        self._set_phase(RSIPhase.IDLE)
        logger.info("RSI 循环已手动恢复")
