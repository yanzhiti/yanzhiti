# -*- coding: utf-8 -*-
"""RSI 30轮基线数据收集脚本。

通过 /rsi/run-cycle API 逐轮执行 RSI 循环，收集：
- 弱点分布（weakness_type → 出现次数）
- 动作类型及成功率（action_type → executed/effective）
- 冷却触发次数
- fix_pattern 创建与复用
- 每轮有效动作数趋势

用法:
    python scripts/baseline_collect.py [--rounds 30] [--api http://localhost:8665]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

# ── 配置 ──────────────────────────────────────────────
DEFAULT_ROUNDS = 30
DEFAULT_API = "http://localhost:8665/api"
DATA_DIR = os.path.join("auto_evolve", "engine", "data")
OUTPUT_DIR = os.path.join("auto_evolve", "engine", "data", "baselines")


def _api_call(method: str, path: str, api_base: str, data: dict | None = None) -> dict[str, Any]:
    """调用 RSI API。"""
    import urllib.request
    import urllib.error

    url = f"{api_base}{path}"
    if method.upper() == "GET":
        req = urllib.request.Request(url, method="GET")
    else:
        body = json.dumps(data or {}).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method=method,
            headers={"Content-Type": "application/json"},
        )
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            raw = resp.read().decode("utf-8")
            if not raw.strip():
                return {"error": "empty_response"}
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        print(f"  [ERROR] HTTP {exc.code}: {body_text[:300]}")
        return {"error": f"HTTP {exc.code}", "detail": body_text[:500]}
    except Exception as exc:
        print(f"  [ERROR] {exc}")
        return {"error": str(exc)}


def _read_jsonl(filename: str) -> list[dict]:
    """读取 JSONL 文件。"""
    path = os.path.join(DATA_DIR, filename)
    if not os.path.exists(path):
        return []
    lines = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    lines.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return lines


def _read_json(filename: str) -> dict | None:
    """读取 JSON 文件。"""
    path = os.path.join(DATA_DIR, filename)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def collect_round_metrics(round_result: dict[str, Any]) -> dict[str, Any]:
    """从单轮结果提取指标。"""
    metrics: dict[str, Any] = {
        "round": round_result.get("round", 0),
        "phase": round_result.get("phase", ""),
        "ts": round_result.get("ts", ""),
        "n_observations": len(round_result.get("observations", [])),
        "n_weaknesses": len(round_result.get("weaknesses", [])),
        "n_proposals": len(round_result.get("proposals", [])),
        "n_validated": len(round_result.get("validated", [])),
        "n_adopted": len(round_result.get("adopted", [])),
        "improvement_score": round_result.get("improvement_score", 0.0),
        "weakness_types": [],
        "action_types": [],
        "effective_actions": 0,
        "ineffective_actions": 0,
    }

    # 提取弱点类型
    for w in round_result.get("weaknesses", []):
        wtype = w.get("type", w.get("weakness_type", "unknown"))
        metrics["weakness_types"].append(wtype)

    # 提取动作类型和有效性
    for p in round_result.get("validated", []):
        action = p.get("action", "unknown")
        metrics["action_types"].append(action)
        if p.get("should_adopt"):
            if p.get("effect_confirmed", p.get("effective", True)):
                metrics["effective_actions"] += 1
            else:
                metrics["ineffective_actions"] += 1

    return metrics


def collect_file_snapshots() -> dict[str, Any]:
    """收集数据文件快照（用于前后对比）。"""
    snapshots: dict[str, Any] = {}

    # evolution_actions.jsonl
    actions = _read_jsonl("evolution_actions.jsonl")
    snapshots["total_actions"] = len(actions)
    snapshots["action_type_counts"] = dict(Counter(
        a.get("action", "unknown") for a in actions
    ))
    snapshots["effective_count"] = sum(
        1 for a in actions if a.get("effect_confirmed", a.get("effective", False))
    )
    snapshots["ineffective_count"] = sum(
        1 for a in actions if a.get("executed") and not a.get("effect_confirmed", a.get("effective", True))
    )

    # weakness_cooldown.jsonl
    cooldowns = _read_jsonl("weakness_cooldown.jsonl")
    snapshots["cooldown_entries"] = len(cooldowns)
    snapshots["cooldown_types"] = list(set(
        c.get("weakness_type", "unknown") for c in cooldowns
    ))

    # retry_rules.jsonl
    rules = _read_jsonl("retry_rules.jsonl")
    snapshots["retry_rules"] = len(rules)
    snapshots["retry_targets"] = [r.get("target", "") for r in rules]

    # rsi_config_overrides.json
    overrides = _read_json("rsi_config_overrides.json")
    snapshots["config_overrides"] = overrides or {}

    # evolved_skills
    skills_dir = os.path.join(DATA_DIR, "evolved_skills")
    if os.path.isdir(skills_dir):
        skill_files = [f for f in os.listdir(skills_dir) if f.endswith(".json")]
        snapshots["evolved_skills_count"] = len(skill_files)
    else:
        snapshots["evolved_skills_count"] = 0

    return snapshots


def run_baseline(rounds: int, api_base: str) -> dict[str, Any]:
    """执行基线收集。"""
    print(f"{'='*60}")
    print(f"RSI 基线数据收集 — {rounds} 轮")
    print(f"API: {api_base}")
    print(f"起始时间: {datetime.now().isoformat()}")
    print(f"{'='*60}")

    # 1. 收集起始快照
    print("\n[1/3] 收集起始数据快照...")
    start_snapshot = collect_file_snapshots()
    start_rounds = _api_call("GET", "/rsi/status", api_base).get("total_rounds", 0)
    print(f"  当前总轮次: {start_rounds}")
    print(f"  已有动作: {start_snapshot['total_actions']}")
    print(f"  动作类型分布: {start_snapshot['action_type_counts']}")
    print(f"  冷却条目: {start_snapshot['cooldown_entries']}")
    print(f"  重试规则: {start_snapshot['retry_rules']}")
    print(f"  进化技能: {start_snapshot['evolved_skills_count']}")

    # 2. 逐轮执行 RSI 循环
    print(f"\n[2/3] 开始执行 {rounds} 轮 RSI 循环...")
    round_metrics: list[dict[str, Any]] = []
    errors: list[str] = []

    for i in range(rounds):
        round_num = i + 1
        print(f"\n--- 第 {round_num}/{rounds} 轮 ---")

        # 调用 run-cycle API
        t0 = time.time()
        result = _api_call("POST", "/rsi/run-cycle", api_base)
        elapsed = time.time() - t0

        if "error" in result:
            errors.append(f"Round {round_num}: {result.get('detail', result.get('error', 'unknown'))}")
            print(f"  [FAIL] {result.get('error', 'unknown')} ({elapsed:.1f}s)")
            # 短暂等待后重试
            time.sleep(5)
            continue

        # 提取指标
        metrics = collect_round_metrics(result)
        metrics["elapsed_s"] = round(elapsed, 2)
        round_metrics.append(metrics)

        # 打印本轮摘要
        print(f"  Phase: {metrics['phase']}")
        print(f"  Obs→Weak→Prop→Valid→Adopt: "
              f"{metrics['n_observations']}→{metrics['n_weaknesses']}→"
              f"{metrics['n_proposals']}→{metrics['n_validated']}→{metrics['n_adopted']}")
        print(f"  Weakness types: {metrics['weakness_types']}")
        print(f"  Action types: {metrics['action_types']}")
        print(f"  Effective/Ineffective: {metrics['effective_actions']}/{metrics['ineffective_actions']}")
        print(f"  Score: {metrics['improvement_score']:.4f}  Time: {elapsed:.1f}s")

        # 轮间短暂等待（避免过快请求）
        if i < rounds - 1:
            time.sleep(2)

    # 3. 收集结束快照
    print(f"\n[3/3] 收集结束数据快照...")
    end_snapshot = collect_file_snapshots()
    end_rounds = _api_call("GET", "/rsi/status", api_base).get("total_rounds", 0)
    print(f"  结束总轮次: {end_rounds}")
    print(f"  新增动作: {end_snapshot['total_actions'] - start_snapshot['total_actions']}")
    print(f"  新增冷却: {end_snapshot['cooldown_entries'] - start_snapshot['cooldown_entries']}")
    print(f"  新增重试规则: {end_snapshot['retry_rules'] - start_snapshot['retry_rules']}")
    print(f"  新增进化技能: {end_snapshot['evolved_skills_count'] - start_snapshot['evolved_skills_count']}")

    # 4. 汇总分析
    baseline: dict[str, Any] = {
        "meta": {
            "rounds_requested": rounds,
            "rounds_completed": len(round_metrics),
            "rounds_failed": len(errors),
            "start_rounds": start_rounds,
            "end_rounds": end_rounds,
            "start_time": start_snapshot.get("_ts", ""),
            "end_time": datetime.now().isoformat(),
        },
        "start_snapshot": start_snapshot,
        "end_snapshot": end_snapshot,
        "round_metrics": round_metrics,
        "errors": errors,
        "summary": {},
    }

    # 计算汇总统计
    if round_metrics:
        all_weakness_types = []
        all_action_types = []
        effective_total = 0
        ineffective_total = 0
        scores = []
        effective_per_round = []

        for m in round_metrics:
            all_weakness_types.extend(m["weakness_types"])
            all_action_types.extend(m["action_types"])
            effective_total += m["effective_actions"]
            ineffective_total += m["ineffective_actions"]
            scores.append(m["improvement_score"])
            effective_per_round.append(m["effective_actions"])

        baseline["summary"] = {
            "weakness_distribution": dict(Counter(all_weakness_types)),
            "action_type_distribution": dict(Counter(all_action_types)),
            "total_effective_actions": effective_total,
            "total_ineffective_actions": ineffective_total,
            "effectiveness_rate": round(
                effective_total / max(effective_total + ineffective_total, 1), 4
            ),
            "avg_improvement_score": round(sum(scores) / len(scores), 4),
            "max_improvement_score": round(max(scores), 4),
            "min_improvement_score": round(min(scores), 4),
            "effective_per_round_trend": effective_per_round,
            "cooldown_triggered": end_snapshot["cooldown_entries"] - start_snapshot["cooldown_entries"],
            "fix_patterns_created": end_snapshot["evolved_skills_count"] - start_snapshot["evolved_skills_count"],
            "retry_rules_created": end_snapshot["retry_rules"] - start_snapshot["retry_rules"],
        }

    # 保存基线数据
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(OUTPUT_DIR, f"baseline_{timestamp}.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(baseline, f, ensure_ascii=False, indent=2)
    print(f"\n基线数据已保存: {output_path}")

    # 打印汇总
    _print_summary(baseline)

    return baseline


def _print_summary(baseline: dict[str, Any]) -> None:
    """打印基线汇总报告。"""
    s = baseline.get("summary", {})
    m = baseline.get("meta", {})

    print(f"\n{'='*60}")
    print(f"RSI 基线数据汇总")
    print(f"{'='*60}")
    print(f"完成轮次: {m.get('rounds_completed', 0)}/{m.get('rounds_requested', 0)}")
    print(f"失败轮次: {m.get('rounds_failed', 0)}")
    print(f"总轮次范围: {m.get('start_rounds', 0)} → {m.get('end_rounds', 0)}")
    print()

    if not s:
        print("  (无有效数据)")
        return

    print("弱点分布:")
    for wtype, count in sorted(s.get("weakness_distribution", {}).items(), key=lambda x: -x[1]):
        print(f"  {wtype}: {count}")

    print("\n动作类型分布:")
    for atype, count in sorted(s.get("action_type_distribution", {}).items(), key=lambda x: -x[1]):
        print(f"  {atype}: {count}")

    print(f"\n有效动作: {s.get('total_effective_actions', 0)}")
    print(f"无效动作: {s.get('total_ineffective_actions', 0)}")
    print(f"有效率: {s.get('effectiveness_rate', 0):.1%}")
    print(f"平均改进分: {s.get('avg_improvement_score', 0):.4f}")
    print(f"最大改进分: {s.get('max_improvement_score', 0):.4f}")

    print(f"\n冷却触发: {s.get('cooldown_triggered', 0)} 次")
    print(f"fix_pattern 创建: {s.get('fix_patterns_created', 0)} 个")
    print(f"重试规则创建: {s.get('retry_rules_created', 0)} 条")

    # 每轮有效动作数趋势
    trend = s.get("effective_per_round_trend", [])
    if trend:
        print(f"\n每轮有效动作数趋势:")
        # 分3段显示
        seg_len = max(len(trend) // 3, 1)
        for i, seg_name in enumerate(["前段", "中段", "后段"]):
            seg = trend[i * seg_len : (i + 1) * seg_len]
            if seg:
                avg = sum(seg) / len(seg)
                print(f"  {seg_name} (轮{1+i*seg_len}-{(i+1)*seg_len}): 平均 {avg:.2f}")


def main():
    parser = argparse.ArgumentParser(description="RSI 基线数据收集")
    parser.add_argument("--rounds", type=int, default=DEFAULT_ROUNDS, help="收集轮次")
    parser.add_argument("--api", type=str, default=DEFAULT_API, help="API 基地址")
    args = parser.parse_args()

    # 检查 API 可用性
    status = _api_call("GET", "/rsi/status", args.api)
    if "error" in status:
        print(f"[FATAL] 无法连接 RSI API ({args.api}): {status.get('error', 'unknown')}")
        print("请确认后端已启动: python -m uvicorn src.yanzhiti.app._app:app --port 8665")
        sys.exit(1)

    print(f"RSI 状态: running={status.get('running')}, rounds={status.get('total_rounds')}, phase={status.get('phase')}")

    baseline = run_baseline(args.rounds, args.api)
    return baseline


if __name__ == "__main__":
    main()