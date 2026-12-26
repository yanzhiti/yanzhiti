# -*- coding: utf-8 -*-
"""分析已有RSI数据作为基线。

从 rsi_checkpoints.jsonl + evolution_actions.jsonl + 其他数据文件
提取：弱点分布/动作成功率/冷却触发/fix_pattern复用/趋势

用法:
    python scripts/analyze_existing_baseline.py
"""
from __future__ import annotations

import json
import os
import sys
from collections import Counter
from datetime import datetime
from typing import Any

DATA_DIR = os.path.join("auto_evolve", "engine", "data")
OUTPUT_DIR = os.path.join("auto_evolve", "engine", "data", "baselines")


def _read_jsonl(filename: str) -> list[dict]:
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
    path = os.path.join(DATA_DIR, filename)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def analyze_checkpoints() -> dict[str, Any]:
    """分析 rsi_checkpoints.jsonl — 每轮结果。"""
    checkpoints = _read_jsonl("rsi_checkpoints.jsonl")
    if not checkpoints:
        return {"error": "no checkpoints found"}

    rounds: list[dict[str, Any]] = []
    phase_counts: Counter = Counter()
    weakness_types_all: list[str] = []
    action_types_all: list[str] = []
    effective_total = 0
    ineffective_total = 0
    adopted_per_round: list[int] = []
    scores: list[float] = []
    obs_per_round: list[int] = []
    weak_per_round: list[int] = []

    for cp in checkpoints:
        result = cp.get("last_cycle_result", {})
        if not result:
            continue

        round_num = result.get("round", 0)
        phase = result.get("phase", "unknown")
        phase_counts[phase] += 1

        n_obs = len(result.get("observations", []))
        n_weak = len(result.get("weaknesses", []))
        n_prop = len(result.get("proposals", []))
        n_valid = len(result.get("validated", []))
        n_adopted = len(result.get("adopted", []))
        score = result.get("improvement_score", 0.0)

        obs_per_round.append(n_obs)
        weak_per_round.append(n_weak)
        adopted_per_round.append(n_adopted)
        scores.append(score)

        # 提取弱点类型
        for w in result.get("weaknesses", []):
            wtype = w.get("type", w.get("weakness_type", "unknown"))
            weakness_types_all.append(wtype)

        # 提取动作类型和有效性
        for p in result.get("validated", []):
            action = p.get("action", "unknown")
            action_types_all.append(action)
            if p.get("should_adopt"):
                if p.get("effect_confirmed", p.get("effective", True)):
                    effective_total += 1
                else:
                    ineffective_total += 1

        rounds.append({
            "round": round_num,
            "phase": phase,
            "n_obs": n_obs,
            "n_weak": n_weak,
            "n_prop": n_prop,
            "n_valid": n_valid,
            "n_adopted": n_adopted,
            "score": score,
            "ts": cp.get("ts", ""),
        })

    # 分段趋势（前/中/后各1/3）
    n = len(rounds)
    seg_size = max(n // 3, 1)

    def seg_avg(data: list, start: int, end: int) -> float:
        seg = data[start:end]
        return sum(seg) / len(seg) if seg else 0.0

    return {
        "total_rounds": n,
        "phase_distribution": dict(phase_counts),
        "weakness_distribution": dict(Counter(weakness_types_all)),
        "action_type_distribution": dict(Counter(action_types_all)),
        "total_effective": effective_total,
        "total_ineffective": ineffective_total,
        "effectiveness_rate": round(
            effective_total / max(effective_total + ineffective_total, 1), 4
        ),
        "avg_score": round(sum(scores) / len(scores), 4) if scores else 0,
        "max_score": round(max(scores), 4) if scores else 0,
        "min_score": round(min(scores), 4) if scores else 0,
        "adopted_per_round_trend": adopted_per_round,
        "score_trend": scores,
        "obs_per_round_trend": obs_per_round,
        "weak_per_round_trend": weak_per_round,
        "segments": {
            "early": {
                "range": f"R{rounds[0]['round']}-R{rounds[seg_size-1]['round']}" if seg_size <= n else "N/A",
                "avg_adopted": seg_avg(adopted_per_round, 0, seg_size),
                "avg_score": seg_avg(scores, 0, seg_size),
                "avg_obs": seg_avg(obs_per_round, 0, seg_size),
                "avg_weak": seg_avg(weak_per_round, 0, seg_size),
            },
            "mid": {
                "range": f"R{rounds[seg_size]['round']}-R{rounds[2*seg_size-1]['round']}" if 2*seg_size <= n else "N/A",
                "avg_adopted": seg_avg(adopted_per_round, seg_size, 2*seg_size),
                "avg_score": seg_avg(scores, seg_size, 2*seg_size),
                "avg_obs": seg_avg(obs_per_round, seg_size, 2*seg_size),
                "avg_weak": seg_avg(weak_per_round, seg_size, 2*seg_size),
            },
            "late": {
                "range": f"R{rounds[2*seg_size]['round']}-R{rounds[-1]['round']}" if 2*seg_size < n else "N/A",
                "avg_adopted": seg_avg(adopted_per_round, 2*seg_size, n),
                "avg_score": seg_avg(scores, 2*seg_size, n),
                "avg_obs": seg_avg(obs_per_round, 2*seg_size, n),
                "avg_weak": seg_avg(weak_per_round, 2*seg_size, n),
            },
        },
        "rounds": rounds[-30:],  # 最近30轮详情
    }


def analyze_evolution_actions() -> dict[str, Any]:
    """分析 evolution_actions.jsonl — 动作历史。"""
    actions = _read_jsonl("evolution_actions.jsonl")
    if not actions:
        return {"error": "no actions found"}

    action_types = Counter()
    targets = Counter()
    executed_count = 0
    effective_count = 0
    effect_confirmed_count = 0

    for a in actions:
        action = a.get("action", "unknown")
        action_types[action] += 1
        targets[a.get("target", "unknown")] += 1

        if a.get("executed"):
            executed_count += 1
        if a.get("effective") or a.get("effect_confirmed"):
            effective_count += 1
        if a.get("effect_confirmed"):
            effect_confirmed_count += 1

    return {
        "total_actions": len(actions),
        "action_type_counts": dict(action_types),
        "target_counts": dict(targets),
        "executed_count": executed_count,
        "effective_count": effective_count,
        "effect_confirmed_count": effect_confirmed_count,
        "execution_rate": round(executed_count / max(len(actions), 1), 4),
        "effectiveness_rate": round(effective_count / max(executed_count, 1), 4),
    }


def analyze_cooldown() -> dict[str, Any]:
    """分析 weakness_cooldown.jsonl — 冷却记录。"""
    cooldowns = _read_jsonl("weakness_cooldown.jsonl")
    if not cooldowns:
        return {"total_entries": 0, "note": "no cooldown data (new feature, not yet triggered)"}

    types = Counter(c.get("weakness_type", "unknown") for c in cooldowns)
    triggered = sum(1 for c in cooldowns if c.get("cooldown_remaining", 0) > 0)

    return {
        "total_entries": len(cooldowns),
        "weakness_types": dict(types),
        "currently_cooled": triggered,
    }


def analyze_retry_rules() -> dict[str, Any]:
    """分析 retry_rules.jsonl — 重试规则。"""
    rules = _read_jsonl("retry_rules.jsonl")
    if not rules:
        return {"total_rules": 0, "note": "no retry rules (new feature, not yet created)"}

    targets = [r.get("target", "unknown") for r in rules]
    integrated = sum(1 for r in rules if r.get("integrated"))

    return {
        "total_rules": len(rules),
        "targets": targets,
        "integrated_count": integrated,
    }


def analyze_evolved_skills() -> dict[str, Any]:
    """分析 evolved_skills/ — fix_pattern/技能。"""
    skills_dir = os.path.join(DATA_DIR, "evolved_skills")
    if not os.path.isdir(skills_dir):
        return {"total_skills": 0}

    skill_files = [f for f in os.listdir(skills_dir) if f.endswith(".json")]
    skills = []
    for sf in skill_files:
        path = os.path.join(skills_dir, sf)
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            skills.append({
                "name": data.get("name", sf),
                "trigger_condition": bool(data.get("trigger_condition")),
                "action_sequence": bool(data.get("action_sequence")),
                "expected_outcome": bool(data.get("expected_outcome")),
                "confidence": data.get("confidence", 0),
                "reuse_count": data.get("reuse_count", 0),
            })
        except Exception:
            pass

    return {
        "total_skills": len(skills),
        "skills_with_3_elements": sum(
            1 for s in skills if s["trigger_condition"] and s["action_sequence"] and s["expected_outcome"]
        ),
        "skills_detail": skills,
    }


def analyze_config_overrides() -> dict[str, Any]:
    """分析 rsi_config_overrides.json — 配置覆盖。"""
    overrides = _read_json("rsi_config_overrides.json")
    if not overrides:
        return {"total_overrides": 0, "note": "no config overrides yet"}
    return {
        "total_overrides": len(overrides),
        "keys": list(overrides.keys()),
        "values": overrides,
    }


def run_analysis() -> dict[str, Any]:
    """执行完整基线分析。"""
    print("=" * 60)
    print("RSI 基线数据分析（基于已有数据）")
    print(f"分析时间: {datetime.now().isoformat()}")
    print("=" * 60)

    # 1. Checkpoints 分析
    print("\n[1/6] 分析 rsi_checkpoints.jsonl...")
    cp_analysis = analyze_checkpoints()
    total = cp_analysis.get("total_rounds", 0)
    print(f"  总轮次: {total}")
    print(f"  阶段分布: {cp_analysis.get('phase_distribution', {})}")

    # 2. Evolution Actions 分析
    print("\n[2/6] 分析 evolution_actions.jsonl...")
    ea_analysis = analyze_evolution_actions()
    print(f"  总动作: {ea_analysis.get('total_actions', 0)}")
    print(f"  动作类型: {ea_analysis.get('action_type_counts', {})}")
    print(f"  执行率: {ea_analysis.get('execution_rate', 0):.1%}")
    print(f"  有效率: {ea_analysis.get('effectiveness_rate', 0):.1%}")

    # 3. Cooldown 分析
    print("\n[3/6] 分析 weakness_cooldown.jsonl...")
    cd_analysis = analyze_cooldown()
    print(f"  冷却条目: {cd_analysis.get('total_entries', 0)}")

    # 4. Retry Rules 分析
    print("\n[4/6] 分析 retry_rules.jsonl...")
    rr_analysis = analyze_retry_rules()
    print(f"  重试规则: {rr_analysis.get('total_rules', 0)}")

    # 5. Evolved Skills 分析
    print("\n[5/6] 分析 evolved_skills/...")
    es_analysis = analyze_evolved_skills()
    print(f"  进化技能: {es_analysis.get('total_skills', 0)}")
    print(f"  三要素完整: {es_analysis.get('skills_with_3_elements', 0)}")

    # 6. Config Overrides 分析
    print("\n[6/6] 分析 rsi_config_overrides.json...")
    co_analysis = analyze_config_overrides()
    print(f"  配置覆盖: {co_analysis.get('total_overrides', 0)}")

    # 汇总
    baseline = {
        "meta": {
            "analysis_time": datetime.now().isoformat(),
            "data_source": "existing_172_rounds",
        },
        "checkpoints": cp_analysis,
        "evolution_actions": ea_analysis,
        "cooldown": cd_analysis,
        "retry_rules": rr_analysis,
        "evolved_skills": es_analysis,
        "config_overrides": co_analysis,
    }

    # 保存
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(OUTPUT_DIR, f"baseline_existing_{timestamp}.json")
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(baseline, f, ensure_ascii=False, indent=2)
    print(f"\n基线数据已保存: {output_path}")

    # 打印汇总
    _print_summary(baseline)

    return baseline


def _print_summary(baseline: dict[str, Any]) -> None:
    """打印基线汇总报告。"""
    cp = baseline.get("checkpoints", {})
    ea = baseline.get("evolution_actions", {})
    cd = baseline.get("cooldown", {})
    rr = baseline.get("retry_rules", {})
    es = baseline.get("evolved_skills", {})
    co = baseline.get("config_overrides", {})

    print("\n" + "=" * 60)
    print("RSI 基线数据汇总")
    print("=" * 60)

    # 1. 循环健康度
    print("\n--- 循环健康度 ---")
    total = cp.get("total_rounds", 0)
    phases = cp.get("phase_distribution", {})
    completed = phases.get("completed", 0)
    skipped_no_weak = phases.get("skipped_no_weaknesses", 0)
    skipped_no_obs = phases.get("skipped_no_observations", 0)
    print(f"  总轮次: {total}")
    print(f"  完成: {completed} ({completed/max(total,1):.1%})")
    print(f"  跳过(无弱点): {skipped_no_weak}")
    print(f"  跳过(无观测): {skipped_no_obs}")
    print(f"  其他: {phases}")

    # 2. 弱点分布
    print("\n--- 弱点分布 ---")
    for wtype, count in sorted(cp.get("weakness_distribution", {}).items(), key=lambda x: -x[1])[:10]:
        print(f"  {wtype}: {count}")

    # 3. 动作分析
    print("\n--- 动作分析 ---")
    print(f"  总动作: {ea.get('total_actions', 0)}")
    print(f"  动作类型: {ea.get('action_type_counts', {})}")
    print(f"  执行率: {ea.get('execution_rate', 0):.1%}")
    print(f"  有效率: {ea.get('effectiveness_rate', 0):.1%}")
    print(f"  效果确认: {ea.get('effect_confirmed_count', 0)}")

    # 4. 趋势
    print("\n--- 趋势（前/中/后段）---")
    segs = cp.get("segments", {})
    for name in ["early", "mid", "late"]:
        seg = segs.get(name, {})
        print(f"  {name} ({seg.get('range', '?')}): "
              f"平均采纳={seg.get('avg_adopted', 0):.2f} "
              f"平均分={seg.get('avg_score', 0):.4f} "
              f"平均观测={seg.get('avg_obs', 0):.2f} "
              f"平均弱点={seg.get('avg_weak', 0):.2f}")

    # 5. 新功能状态
    print("\n--- 新功能状态（5步修复后）---")
    print(f"  冷却触发: {cd.get('total_entries', 0)} 条")
    print(f"  重试规则: {rr.get('total_rules', 0)} 条")
    print(f"  进化技能: {es.get('total_skills', 0)} 个 (三要素完整: {es.get('skills_with_3_elements', 0)})")
    print(f"  配置覆盖: {co.get('total_overrides', 0)} 项")

    # 6. 关键判断
    print("\n--- 关键判断 ---")
    eff_rate = ea.get("effectiveness_rate", 0)
    if eff_rate > 0.5:
        print(f"  [OK] 动作有效率 {eff_rate:.1%} > 50%")
    else:
        print(f"  [WARN] 动作有效率 {eff_rate:.1%} <= 50%，需要改进evolve prompt")

    seg_early = segs.get("early", {}).get("avg_adopted", 0)
    seg_late = segs.get("late", {}).get("avg_adopted", 0)
    if seg_late > seg_early:
        print(f"  [OK] 采纳数趋势上升: 前={seg_early:.2f} → 后={seg_late:.2f}")
    else:
        print(f"  [WARN] 采纳数趋势持平或下降: 前={seg_early:.2f} → 后={seg_late:.2f}")

    if cd.get("total_entries", 0) == 0:
        print("  [INFO] 冷却尚未触发（新功能，需更多轮次验证）")
    if rr.get("total_rules", 0) == 0:
        print("  [INFO] 重试规则尚未创建（新功能，需更多轮次验证）")
    if es.get("skills_with_3_elements", 0) == 0:
        print("  [INFO] 三要素fix_pattern尚未创建（新功能，需更多轮次验证）")


if __name__ == "__main__":
    run_analysis()