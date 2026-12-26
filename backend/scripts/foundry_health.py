#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Foundry 最近 N 次运行健康看板（只读，标准库）。

窗口口径（与 --help 一致）：
  按 ``round`` 去重后的最近 N 个 foundry 试次。只统计终态行
  （status=adopted/rejected）、round>0、排除 p1b_ 演示名与 P1- 手工晋升行；
  同一 round 的多行合并为一个试次（该轮只要出现 adopted 即记为采纳试次）。

用法::

    python scripts/foundry_health.py [--ledger PATH] [--limit 20] [--json]
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import sys
from typing import Any, Dict, List

DEFAULT_LEDGER = os.path.join("auto_evolve", "engine", "data", "feature_foundry.jsonl")
DEFAULT_QUEUE = os.path.join("auto_evolve", "engine", "data", "real_task_queue.jsonl")
DEFAULT_FEATURES_DIR = os.path.join("auto_evolve", "engine", "features")
DEFAULT_RUNTIME_LOG = os.path.join("auto_evolve", "engine", "data", "rsi_daemon_runtime.log")
FOUNDRY_EVERY_ENV = "YZT_FEATURE_FOUNDRY_EVERY"
DEFAULT_FOUNDRY_EVERY = 12

FOUNDRY_EVENT_PATTERNS = (
    ("skipped", ("skipped=already_running",)),
    ("trigger", ("触发自主造功能",)),
    ("contract_parse_failed", ("契约解析失败", "contract_parse_failed")),
    ("selfcheck_failed", ("自校验未过", "验收未过")),
    ("repeated_failure", ("重复失败点",)),
    ("capability_backfill", ("新能力回填", "新能力落袋")),
    ("terminal", ("终态落账", "unwired 达阈值")),
    ("rollback", ("新能力回滚", "新能力隔离")),
)

CATEGORIES = ("断言不匹配", "语法错", "未走 registry", "静态扫描", "其他")

REJECTION_CLASSES = (
    "assertion_mismatch", "import_error", "spec_unmet", "structure_mismatch",
    "negative_flip", "syntax_error", "registry_missing", "static_scan", "other",
)
REJECTION_CLASS_LABELS = {
    "assertion_mismatch": "真断言不匹配",
    "import_error": "ImportError",
    "spec_unmet": "spec_unmet",
    "structure_mismatch": "结构不匹配",
    "negative_flip": "负向翻转/新失败",
    "syntax_error": "语法错",
    "registry_missing": "未走 registry",
    "static_scan": "静态扫描",
    "other": "其他",
}

WIRING_STATUSES = ("wiring", "wiring_task_completed",
                   "wiring_task_expired", "wiring_task_queued")


def load_rows(path: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not os.path.isfile(path):
        return rows
    with io.open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def is_trial_row(row: Dict[str, Any]) -> bool:
    if str(row.get("status") or "") not in ("adopted", "rejected"):
        return False
    try:
        if int(row.get("round") or 0) <= 0:
            return False
    except (TypeError, ValueError):
        return False
    if str(row.get("name") or "").startswith("p1b_"):
        return False
    if str(row.get("note") or "").startswith("P1-"):
        return False
    return True


def classify_rejection(reason: str) -> str:
    """细粒度拒绝归因：ImportError / spec_unmet / 结构不匹配 / 真断言不匹配 分列。

    判定顺序对应真实根因优先级：导入错误与复核 spec_unmet 的 reason 里常夹带
    「断言/错误」「结构不匹配」等字样，必须先于断言类识别；结构不匹配再先于
    contract_mismatch 前缀。
    """
    text = str(reason or "")
    low = text.lower()
    if ("importerror" in low or "modulenotfounderror" in low
            or "cannot import name" in low or "导入符号不存在" in text):
        return "import_error"
    if "spec_unmet" in low or "spec unmet" in low:
        return "spec_unmet"
    if ("test_impl_structure_mismatch" in low
            or "结构严重不匹配" in text or "结构不一致" in text
            or "结构不匹配" in text or "结构一致性预检" in text
            or "structure_mismatch" in low):
        return "structure_mismatch"
    if ("assertion_mismatch" in low or "assert_weakened" in low
            or "contract_mismatch" in low or "selfcheck_failed" in low
            or "断言不匹配" in text or "assertionerror" in low
            or "assert " in low):
        return "assertion_mismatch"
    if ("negative_flip" in low or "新失败" in text or "fitness_regressed" in low
            or ("引入" in text and "失败" in text)):
        return "negative_flip"
    if "syntax" in low or "语法错误" in text or "语法" in text:
        return "syntax_error"
    if "registry" in low or "feature_registry" in text or "未注册" in text:
        return "registry_missing"
    if "static" in low or "静态检查" in text or "危险调用" in text or "静态扫描" in text:
        return "static_scan"
    return "other"


_CLASS_TO_LEGACY = {
    "assertion_mismatch": "断言不匹配",
    "syntax_error": "语法错",
    "registry_missing": "未走 registry",
    "static_scan": "静态扫描",
}


def categorize(reason: str) -> str:
    """兼容旧看板的 5 类口径；「断言不匹配」只计真断言不匹配（assertion_mismatch）。"""
    return _CLASS_TO_LEGACY.get(classify_rejection(reason), "其他")


def build_trials(rows: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    by_round: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        if not is_trial_row(row):
            continue
        rnd = int(row.get("round"))
        trial = by_round.setdefault(rnd, {"round": rnd, "adopted": False,
                                          "adopted_rows": [], "rejected_rows": []})
        if row.get("status") == "adopted":
            trial["adopted"] = True
            trial["adopted_rows"].append(row)
        else:
            trial["rejected_rows"].append(row)
    trials = [by_round[r] for r in sorted(by_round)]
    if limit > 0:
        trials = trials[-limit:]
    return trials


def _adopted_improved(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    seen = set()
    for row in rows:
        if row.get("status") != "adopted":
            continue
        fit = row.get("fitness") if isinstance(row.get("fitness"), dict) else {}
        if fit.get("verdict") != "IMPROVED":
            continue
        key = (row.get("name"), row.get("round"))
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "name": row.get("name"), "round": row.get("round"),
            "baseline_pass": fit.get("baseline_pass"),
            "candidate_pass": fit.get("candidate_pass"),
            "baseline_fitness": fit.get("baseline_fitness"),
            "candidate_fitness": fit.get("candidate_fitness"),
        })
    return out


def _wired_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    adopted: Dict[str, int] = {}
    for row in rows:
        if row.get("status") == "adopted" and row.get("name"):
            adopted[str(row["name"])] = int(row.get("round") or 0)
    latest: Dict[str, bool] = {}
    latest_key: Dict[str, float] = {}
    for idx, row in enumerate(rows):
        if str(row.get("status") or "") not in WIRING_STATUSES or not row.get("name"):
            continue
        name = str(row["name"])
        ts = row.get("ts")
        key = float(ts) if isinstance(ts, (int, float)) else float(idx)
        if name not in latest_key or key >= latest_key[name]:
            latest_key[name] = key
            latest[name] = bool(row.get("wired", False))
    items = []
    for name in sorted(adopted):
        items.append({"name": name, "wired": bool(latest.get(name, False)),
                      "round": adopted[name]})
    wired = sum(1 for i in items if i["wired"])
    total = len(items)
    return {"wired": wired, "total": total,
            "ratio": round(wired / total, 4) if total else 0.0, "items": items}


WIRING_QUEUE_THRESHOLD_ROUNDS = 5


def _row_key(row: Dict[str, Any], idx: int) -> float:
    ts = row.get("ts")
    return float(ts) if isinstance(ts, (int, float)) else float(idx)


def _wiring_queue_summary(
    rows: List[Dict[str, Any]],
    threshold_rounds: int = WIRING_QUEUE_THRESHOLD_ROUNDS,
) -> Dict[str, Any]:
    """账本口径的 wiring 待执行统计（未 wired/未过期且已入队）。

    waiting 判定只看账本事件序（与 append-only 账本一致）：
    - wiring_task_queued 记入队信息（round/task_id/proposal/bad_targets）；
    - 之后出现 wiring_task_completed(wired=True) / wiring(wired=True) 视为已 wired；
    - 之后出现 wiring_task_expired 视为终态过期；均不再算待执行。
    老 age 以当前账本已知最大 round 减去入队 round 计算；超过阈值轮次给出告警。
    """
    max_round = 0
    adopted: Dict[str, int] = {}
    for row in rows:
        try:
            rnd = int(row.get("round") or 0)
        except (TypeError, ValueError):
            rnd = 0
        if rnd > max_round:
            max_round = rnd
        if row.get("status") == "adopted" and row.get("name") and rnd > 0:
            adopted[str(row["name"])] = rnd

    queued: Dict[str, Dict[str, Any]] = {}
    resolved_key: Dict[str, float] = {}
    expired_key: Dict[str, float] = {}
    for idx, row in enumerate(rows):
        name = row.get("name")
        if not name:
            continue
        name = str(name)
        status = str(row.get("status") or "")
        key = _row_key(row, idx)
        if status == "wiring_task_queued":
            queued[name] = {"row": row, "key": key}
        elif status == "wiring_task_completed" and row.get("wired"):
            resolved_key[name] = max(resolved_key.get(name, 0.0), key)
        elif status == "wiring" and row.get("wired"):
            resolved_key[name] = max(resolved_key.get(name, 0.0), key)
        elif status == "wiring_task_expired":
            expired_key[name] = max(expired_key.get(name, 0.0), key)

    items: List[Dict[str, Any]] = []
    pending_names = set()
    for name in sorted(queued):
        q = queued[name]
        if resolved_key.get(name, -1.0) >= q["key"]:
            continue
        if expired_key.get(name, -1.0) >= q["key"]:
            continue
        row = q["row"]
        try:
            q_round = int(row.get("round") or 0)
        except (TypeError, ValueError):
            q_round = 0
        if q_round <= 0:
            q_round = adopted.get(name, 0)
        age = max(0, max_round - q_round) if q_round > 0 else 0
        awaiting = bool(row.get("awaiting_external_executor", True))
        proposal = row.get("wiring_proposal") if isinstance(row.get("wiring_proposal"), dict) else None
        bad_targets = row.get("bad_targets")
        if not isinstance(bad_targets, list):
            bad_targets = []
        pending_names.add(name)
        items.append({
            "name": name,
            "task_id": str(row.get("task_id") or f"wiring_{name}"),
            "queued_round": q_round,
            "age_rounds": age,
            "awaiting_external_executor": awaiting,
            "whitelist_ok": bool(row.get("whitelist_ok", True)),
            "bad_targets": bad_targets,
            "has_wiring_proposal": bool(proposal),
            "over_threshold": age > threshold_rounds,
        })
    awaiting_count = sum(1 for i in items if i["awaiting_external_executor"])
    oldest_age = max((i["age_rounds"] for i in items), default=0)
    over = [i for i in items if i["over_threshold"]]
    return {
        "pending": len(items),
        "awaiting_external_executor": awaiting_count,
        "oldest_age_rounds": oldest_age,
        "threshold_rounds": threshold_rounds,
        "over_threshold_count": len(over),
        "warning": bool(over),
        "pending_names": sorted(pending_names),
        "items": items,
    }


def analyze(rows: List[Dict[str, Any]], limit: int = 20) -> Dict[str, Any]:
    trials = build_trials(rows, limit)
    adopted_trials = sum(1 for t in trials if t["adopted"])
    rejected_trials = len(trials) - adopted_trials
    adopted_rows = [r for t in trials for r in t["adopted_rows"]]
    rejected_rows = [r for t in trials for r in t["rejected_rows"]]
    counts = {c: 0 for c in CATEGORIES}
    class_counts = {c: 0 for c in REJECTION_CLASSES}
    items = []
    for row in rejected_rows:
        reason = str(row.get("reason") or "")
        rclass = classify_rejection(reason)
        cat = _CLASS_TO_LEGACY.get(rclass, "其他")
        counts[cat] += 1
        class_counts[rclass] += 1
        items.append({"round": row.get("round"), "name": row.get("name"),
                      "category": cat, "rejection_class": rclass,
                      "reason": reason[:240]})
    impl_rounds = []
    for row in adopted_rows + rejected_rows:
        val = row.get("attempts_impl")
        if isinstance(val, int) and val >= 1:
            impl_rounds.append(val)
        elif (val is None and row.get("status") == "rejected"
              and isinstance(row.get("selfcheck_failures"), list)
              and row["selfcheck_failures"]):
            impl_rounds.append(len(row["selfcheck_failures"]))
    impl_metrics = {
        "samples": len(impl_rounds),
        "avg_impl_rounds": round(sum(impl_rounds) / len(impl_rounds), 2) if impl_rounds else 0.0,
        "first_pass_rate": round(sum(1 for v in impl_rounds if v == 1) / len(impl_rounds), 4)
        if impl_rounds else 0.0,
    }
    wired_summary = _wired_summary(rows)
    wiring_queue = _wiring_queue_summary(rows)
    pending_names = set(wiring_queue.pop("pending_names", []))
    for item in wired_summary["items"]:
        item["awaiting_external_executor"] = item["name"] in pending_names
    return {
        "window": {"limit": limit, "round_dedup": True,
                   "definition": "按 round 去重后的最近 N 个 foundry 试次（终态 adopted/rejected，round>0，排除 p1b_ 与 P1- 手工行）"},
        "rounds": [t["round"] for t in trials],
        "total_trials": len(trials),
        "adopted_trials": adopted_trials,
        "rejected_trials": rejected_trials,
        "adoption_rate": round(adopted_trials / len(trials), 4) if trials else 0.0,
        "adopted_rows": len(adopted_rows),
        "rejected_rows": len(rejected_rows),
        "rejection_counts": counts,
        "rejection_class_counts": class_counts,
        "rejections": items,
        "improved": _adopted_improved(adopted_rows),
        "impl_metrics": impl_metrics,
        "wired": wired_summary,
        "wiring_queue": wiring_queue,
    }


def format_text(result: Dict[str, Any]) -> str:
    lines = []
    lines.append("Foundry Health — %s" % result["window"]["definition"])
    lines.append("窗口轮次(%d): %s" % (result["total_trials"],
                                      ", ".join(str(r) for r in result["rounds"]) or "-"))
    lines.append("总试次=%d adopted=%d rejected=%d adoption_rate=%.2f%%"
                 % (result["total_trials"], result["adopted_trials"],
                    result["rejected_trials"], result["adoption_rate"] * 100))
    impl = result.get("impl_metrics") or {}
    lines.append("实现自校验: 平均 impl 轮次=%.2f, 一次通过率=%.1f%% (样本 %d)"
                 % (impl.get("avg_impl_rounds", 0.0),
                    impl.get("first_pass_rate", 0.0) * 100,
                    impl.get("samples", 0)))
    lines.append("拒绝原因分布:")
    for cat in CATEGORIES:
        lines.append("  - %s: %d" % (cat, result["rejection_counts"].get(cat, 0)))
    class_counts = result.get("rejection_class_counts") or {}
    lines.append("拒绝分类明细(rejection_class):")
    for rclass in REJECTION_CLASSES:
        lines.append("  - %s(%s): %d"
                     % (REJECTION_CLASS_LABELS.get(rclass, rclass), rclass,
                        class_counts.get(rclass, 0)))
    lines.append("拒绝明细:")
    if not result["rejections"]:
        lines.append("  (无)")
    for item in result["rejections"]:
        lines.append("  [%s|%s] round=%s name=%s :: %s"
                     % (item["category"], item.get("rejection_class", ""),
                        item["round"], item["name"],
                        item["reason"].replace("\n", " ")[:120]))
    lines.append("adopted 且 IMPROVED 条数=%d" % len(result["improved"]))
    for item in result["improved"]:
        lines.append("  - %s round=%s baseline_pass=%s candidate_pass=%s (%.4f->%.4f)"
                     % (item["name"], item["round"], item["baseline_pass"],
                        item["candidate_pass"], item["baseline_fitness"] or 0.0,
                        item["candidate_fitness"] or 0.0))
    wired = result["wired"]
    lines.append("wired 比例: %d/%d = %.1f%%"
                 % (wired["wired"], wired["total"], wired["ratio"] * 100))
    for item in wired["items"]:
        extra = " awaiting_external_executor=True" if item.get("awaiting_external_executor") else ""
        lines.append("  - %s wired=%s (adopted round=%s)%s"
                     % (item["name"], item["wired"], item["round"], extra))
    wq = result.get("wiring_queue") or {}
    lines.append(
        "接线待执行: pending=%d awaiting_external_executor=%d "
        "oldest_age=%d 轮 超%d轮=%d%s"
        % (wq.get("pending", 0), wq.get("awaiting_external_executor", 0),
           wq.get("oldest_age_rounds", 0), wq.get("threshold_rounds", 5),
           wq.get("over_threshold_count", 0),
           " ⚠ 超5轮告警" if wq.get("warning") else "")
    )
    for item in wq.get("items", []):
        lines.append(
            "  - %s pending age=%d round (queued round=%s awaiting_external_executor=%s "
            "whitelist_ok=%s bad_targets=%s proposal=%s)"
            % (item["name"], item["age_rounds"], item["queued_round"],
               item["awaiting_external_executor"], item["whitelist_ok"],
               item["bad_targets"], item["has_wiring_proposal"])
        )
    return "\n".join(lines)


def check_orphan_feature_files(
    rows: List[Dict[str, Any]], features_dir: str | None = None
) -> Dict[str, Any]:
    """顶层 features/ 下 feat_*.py 是否都能在账本（adopted/seeded）找到归属。"""
    fdir = features_dir or DEFAULT_FEATURES_DIR
    ledger_names = set()
    for row in rows:
        status = str(row.get("status") or "")
        if row.get("name") and (
            status in ("adopted", "seeded")
            or status.startswith("wiring")
            or row.get("wired") is True
        ):
            ledger_names.add(str(row["name"]))
    top_files: List[str] = []
    orphans: List[str] = []
    if os.path.isdir(fdir):
        try:
            for name in sorted(os.listdir(fdir)):
                if not name.startswith("feat_") or not name.endswith(".py"):
                    continue
                full = os.path.join(fdir, name)
                if not os.path.isfile(full):
                    continue
                top_files.append(name)
                cap_name = name[len("feat_"):-len(".py")]
                if cap_name not in ledger_names:
                    orphans.append(name)
        except OSError:
            pass
    return {
        "features_dir": fdir,
        "top_level_files": len(top_files),
        "orphans": orphans,
        "ok": len(orphans) == 0,
    }


def _pending_wiring_from_queue(queue_path: str | None) -> List[str]:
    path = queue_path or DEFAULT_QUEUE
    if not os.path.isfile(path):
        return []
    out: List[str] = []
    try:
        with io.open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(row, dict) or row.get("status") != "pending":
                    continue
                tid = str(row.get("task_id") or "")
                if (str(row.get("kind") or "") == "wiring"
                        or str(row.get("consumer") or "") == "wiring_worker"
                        or tid.startswith("wiring_")):
                    out.append(tid or "wiring_unknown")
    except OSError:
        return []
    return out


def evaluate_acceptance(
    rows: List[Dict[str, Any]],
    limit: int = 20,
    features_dir: str | None = None,
    queue_path: str | None = None,
) -> Dict[str, Any]:
    """Item 2 验收原文对照：全部口径来自同一账本/队列/文件系统，无硬编码通过。"""
    base = analyze(rows, limit)
    wq = dict(base.get("wiring_queue") or {})
    wq_items = [dict(i) for i in (wq.get("items") or [])]
    seen_pending = {str(i.get("name")) for i in wq_items}
    for tid in _pending_wiring_from_queue(queue_path):
        name = tid[len("wiring_"):] if tid.startswith("wiring_") else tid
        if name in seen_pending:
            continue
        seen_pending.add(name)
        wq_items.append({
            "name": name,
            "task_id": tid,
            "queued_round": 0,
            "age_rounds": 0,
            "awaiting_external_executor": True,
            "whitelist_ok": False,
            "bad_targets": [],
            "has_wiring_proposal": False,
            "over_threshold": False,
        })
    if wq_items:
        wq["items"] = wq_items
        wq["pending"] = len(wq_items)
        wq["awaiting_external_executor"] = sum(
            1 for i in wq_items if i.get("awaiting_external_executor"))
        wq["oldest_age_rounds"] = max((int(i.get("age_rounds") or 0) for i in wq_items), default=0)
        threshold = int(wq.get("threshold_rounds") or WIRING_QUEUE_THRESHOLD_ROUNDS)
        wq["over_threshold_count"] = sum(
            1 for i in wq_items if int(i.get("age_rounds") or 0) > threshold)
        wq["warning"] = wq["over_threshold_count"] > 0

    orphan_info = check_orphan_feature_files(rows, features_dir)
    class_counts = dict(base.get("rejection_class_counts") or {})
    assertion_mismatch = int(class_counts.get("assertion_mismatch", 0))
    import_error_count = int(class_counts.get("import_error", 0))
    spec_unmet_count = int(class_counts.get("spec_unmet", 0))
    structure_mismatch_count = int(class_counts.get("structure_mismatch", 0))
    negative_flip_count = int(class_counts.get("negative_flip", 0))
    improved_count = len(base.get("improved") or [])
    wired = base.get("wired") or {}
    wired_count = int(wired.get("wired", 0))
    wired_total = int(wired.get("total", 0))
    unwired_names = [str(i.get("name")) for i in (wired.get("items") or []) if not i.get("wired")]
    over_rounds = int(wq.get("over_threshold_count", 0))
    checks = [
        {
            "id": "assertion_mismatch_le_2",
            "ok": assertion_mismatch <= 2,
            "detail": ("断言不匹配(真)=%d（要求 ≤2）；另列: ImportError=%d "
                       "spec_unmet=%d 结构不匹配=%d 负向翻转/新失败=%d")
                      % (assertion_mismatch, import_error_count, spec_unmet_count,
                         structure_mismatch_count, negative_flip_count),
        },
        {
            "id": "adopted_improved_ge_3",
            "ok": improved_count >= 3,
            "detail": "adopted 且 fitness=IMPROVED=%d（要求 ≥3）" % improved_count,
        },
        {
            "id": "adopted_all_wired",
            "ok": wired_total > 0 and wired_count == wired_total,
            "detail": "wired=%d/%d；unwired=%s" % (
                wired_count, wired_total, ", ".join(unwired_names) or "-"),
        },
        {
            "id": "wiring_pending_age_le_5",
            "ok": over_rounds == 0,
            "detail": "pending=%d awaiting_external_executor=%d oldest_age=%d 轮 超%d轮=%d" % (
                int(wq.get("pending", 0)), int(wq.get("awaiting_external_executor", 0)),
                int(wq.get("oldest_age_rounds", 0)),
                int(wq.get("threshold_rounds", WIRING_QUEUE_THRESHOLD_ROUNDS)),
                over_rounds),
        },
        {
            "id": "features_no_orphans",
            "ok": bool(orphan_info.get("ok")),
            "detail": "features 顶层文件=%d 账本外孤儿=%d %s" % (
                int(orphan_info.get("top_level_files", 0)),
                len(orphan_info.get("orphans") or []),
                orphan_info.get("orphans") or ""),
        },
    ]
    overall = all(bool(c["ok"]) for c in checks)
    return {
        "window": base["window"],
        "rounds": base["rounds"],
        "total_trials": base["total_trials"],
        "adopted_trials": base["adopted_trials"],
        "rejected_trials": base["rejected_trials"],
        "assertion_mismatch_count": assertion_mismatch,
        "import_error_count": import_error_count,
        "spec_unmet_count": spec_unmet_count,
        "structure_mismatch_count": structure_mismatch_count,
        "negative_flip_count": negative_flip_count,
        "rejection_class_counts": class_counts,
        "improved_count": improved_count,
        "wired": wired,
        "unwired": unwired_names,
        "wiring_queue": wq,
        "orphans": orphan_info,
        "checks": checks,
        "overall": overall,
    }


def format_acceptance(result: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("Item 2 验收原文对照（最近 %d 试次窗口）"
                 % int((result.get("window") or {}).get("limit", 20)))
    lines.append("窗口轮次(%d): %s"
                 % (int(result.get("total_trials", 0)),
                    ", ".join(str(r) for r in result.get("rounds") or []) or "-"))
    lines.append("adopted 试次=%d 断言不匹配=%d adopted+IMPROVED=%d"
                 % (int(result.get("adopted_trials", 0)),
                    int(result.get("assertion_mismatch_count", 0)),
                    int(result.get("improved_count", 0))))
    lines.append("另列拒绝分类: ImportError=%d spec_unmet=%d 结构不匹配=%d "
                 "负向翻转/新失败=%d"
                 % (int(result.get("import_error_count", 0)),
                    int(result.get("spec_unmet_count", 0)),
                    int(result.get("structure_mismatch_count", 0)),
                    int(result.get("negative_flip_count", 0))))
    for c in result.get("checks") or []:
        lines.append("[%s] %s: %s"
                     % ("PASS" if c.get("ok") else "FAIL", c.get("id"), c.get("detail")))
    lines.append("OVERALL: %s" % ("PASS" if result.get("overall") else "FAIL"))
    return "\n".join(lines)


def _foundry_every(env: Dict[str, str] | None = None) -> int:
    source = os.environ if env is None else env
    try:
        return max(1, int(str(source.get(FOUNDRY_EVERY_ENV, DEFAULT_FOUNDRY_EVERY))))
    except (TypeError, ValueError):
        return DEFAULT_FOUNDRY_EVERY


def _classify_foundry_event(line: str) -> str | None:
    for kind, needles in FOUNDRY_EVENT_PATTERNS:
        for needle in needles:
            if needle in line:
                return kind
    return None


def _parse_log_time(text: str) -> int | None:
    m = re.search(r"(\d{2}):(\d{2}):(\d{2})", text)
    if not m:
        return None
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def extract_foundry_events(
    log_path: str | None = None,
    limit: int = 10,
    every: int | None = None,
    env: Dict[str, str] | None = None,
) -> Dict[str, Any]:
    """只读提取 runtime log 中最近 N 次 FeatureFoundry 触发及其关联事件。"""
    path = log_path or DEFAULT_RUNTIME_LOG
    cycle = every if isinstance(every, int) and every > 0 else _foundry_every(env)
    events: List[Dict[str, Any]] = []
    trigger_rounds_all: List[int] = []
    skipped_rounds_all: List[int] = []
    current_round: int | None = None
    if os.path.isfile(path):
        try:
            with io.open(path, encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    line = raw.rstrip("\r\n")
                    if "[FeatureFoundry]" not in line:
                        continue
                    kind = _classify_foundry_event(line)
                    if kind is None:
                        continue
                    ts = _parse_log_time(line[:40])
                    m_round = re.search(r"round=(\d+)", line)
                    rnd = int(m_round.group(1)) if m_round else None
                    if kind == "trigger":
                        if rnd is not None:
                            trigger_rounds_all.append(rnd)
                            current_round = rnd
                    elif kind == "skipped":
                        if rnd is not None and rnd not in skipped_rounds_all:
                            skipped_rounds_all.append(rnd)
                    elif rnd is None:
                        rnd = current_round
                    summary = line.split(": ", 1)[-1] if ": " in line else line
                    events.append({
                        "time": line[:8] if re.match(r"^\d{2}:\d{2}:\d{2}", line) else "",
                        "ts": ts,
                        "round": rnd,
                        "kind": kind,
                        "summary": summary[:180],
                    })
        except OSError:
            events = []
    selected_rounds: List[int] = []
    if limit > 0:
        selected_rounds = trigger_rounds_all[-limit:]
    elif limit == 0:
        selected_rounds = list(trigger_rounds_all)
    selected_set = set(selected_rounds)
    skipped_set = set(skipped_rounds_all)
    shown = [e for e in events
             if e.get("round") in selected_set
             or (e.get("kind") == "skipped" and e.get("round") in skipped_set)]
    last_event_ts: Dict[int, int] = {}
    for e in events:
        rnd = e.get("round")
        if isinstance(rnd, int) and isinstance(e.get("ts"), int):
            last_event_ts[rnd] = max(last_event_ts.get(rnd, 0), e["ts"])
    for e in shown:
        if e["kind"] == "trigger" and isinstance(e.get("round"), int):
            start = e.get("ts")
            end = last_event_ts.get(e["round"])
            if isinstance(start, int) and isinstance(end, int):
                delta = end - start
                e["elapsed_s"] = delta if delta >= 0 else delta + 86400
    last_trigger = trigger_rounds_all[-1] if trigger_rounds_all else None
    next_expected = None
    if isinstance(last_trigger, int):
        next_expected = ((last_trigger // cycle) + 1) * cycle
        while next_expected in skipped_set:
            next_expected += cycle
    return {
        "log_path": path,
        "every": cycle,
        "trigger_limit": limit,
        "last_trigger_round": last_trigger,
        "next_expected_round": next_expected,
        "skipped_rounds": skipped_rounds_all,
        "trigger_rounds": selected_rounds,
        "total_events": len(events),
        "events": shown,
    }


def format_foundry_events(result: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("Foundry Events — 只读提取 %s（最近 %d 次触发；FOUNDRY_EVERY=%d）"
                 % (result.get("log_path"), int(result.get("trigger_limit", 10)),
                    int(result.get("every", DEFAULT_FOUNDRY_EVERY))))
    last_trigger = result.get("last_trigger_round")
    if last_trigger is None:
        lines.append("最后一次触发 round=- → 下一次预期触发 round=-")
    else:
        lines.append("最后一次触发 round=%s → 下一次预期触发 round=%s"
                     % (last_trigger, result.get("next_expected_round")))
    lines.append("触发轮次(%d): %s"
                 % (len(result.get("trigger_rounds") or []),
                    ", ".join(str(r) for r in result.get("trigger_rounds") or []) or "-"))
    skipped = result.get("skipped_rounds") or []
    if skipped:
        lines.append("跳过触发轮次(%d): %s"
                     % (len(skipped),
                        ", ".join(str(r) for r in skipped) or "-"))
    lines.append("最近事件列表(%d):" % len(result.get("events") or []))
    if not result.get("events"):
        lines.append("  (无)")
    for item in result.get("events") or []:
        elapsed = item.get("elapsed_s")
        extra = (" elapsed=%ds" % elapsed) if isinstance(elapsed, int) else ""
        lines.append("  [%s] %s round=%s%s :: %s"
                     % (item.get("kind"), item.get("time") or "-",
                        item.get("round") if item.get("round") is not None else "-",
                        extra, item.get("summary") or ""))
    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=("Foundry 最近 N 次运行健康看板（只读）。窗口=按 round 去重后的"
                     "最近 N 个 foundry 试次：终态 adopted/rejected、round>0、"
                     "排除 p1b_ 演示名与 P1- 手工晋升行；同一 round 多行合并为一个试次。"))
    parser.add_argument("--ledger", default=DEFAULT_LEDGER, help="feature_foundry.jsonl 路径")
    parser.add_argument("--limit", type=int, default=20, help="窗口试次数（默认 20；<=0 表示全部）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（便于自动化）")
    parser.add_argument("--acceptance", action="store_true",
                        help="输出 Item 2 验收原文对照（一屏 PASS/FAIL 汇总）")
    parser.add_argument("--features-dir", default=DEFAULT_FEATURES_DIR,
                        help="顶层 features/ 目录（用于账本外文件检查）")
    parser.add_argument("--queue", default=DEFAULT_QUEUE,
                        help="real_task_queue.jsonl 路径（用于待执行接线任务检查）")
    parser.add_argument("--foundry-events", action="store_true",
                        help="只读子视图：提取 runtime log 中最近 N 次 FeatureFoundry 触发/失败/回填/终态事件")
    parser.add_argument("--runtime-log", default=DEFAULT_RUNTIME_LOG,
                        help="rsi_daemon_runtime.log 路径（用于 --foundry-events）")
    parser.add_argument("--events-limit", type=int, default=10,
                        help="--foundry-events 提取最近 N 次触发及其关联事件（默认 10）")
    args = parser.parse_args(argv)
    if args.foundry_events:
        events_result = extract_foundry_events(args.runtime_log, args.events_limit)
        if args.json:
            print(json.dumps(events_result, ensure_ascii=False, indent=2))
        else:
            print(format_foundry_events(events_result))
        return 0
    rows = load_rows(args.ledger)
    if args.acceptance:
        acc = evaluate_acceptance(rows, args.limit, args.features_dir, args.queue)
        if args.json:
            print(json.dumps(acc, ensure_ascii=False, indent=2))
        else:
            print(format_acceptance(acc))
        return 0
    result = analyze(rows, args.limit)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_text(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
