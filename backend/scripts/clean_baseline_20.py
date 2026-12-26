#!/usr/bin/env python3
"""纯净基线收集脚本 — 20轮RSI，记录effect_confirmed/冷却/fix_pattern等关键指标。

使用方法：
    python scripts/clean_baseline_20.py

前提：
    - 后端在 localhost:8665 运行
    - 旧数据已归档（evolved_skills/hotfix_candidates → archive/）
    - negatives.jsonl 已创建
"""

import json
import os
import sys
import time
import urllib.request
import urllib.error

DEFAULT_API = "http://localhost:8665/api"
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "auto_evolve", "engine", "data")
MAX_ROUNDS = 20
ROUND_TIMEOUT = 600  # 单轮超时10分钟


def api_call(path: str, method: str = "GET", data: dict | None = None) -> dict:
    """调用RSI API。"""
    url = f"{DEFAULT_API}{path}"
    if method.upper() == "GET":
        req = urllib.request.Request(url, method="GET")
    else:
        body = json.dumps(data or {}).encode("utf-8")
        req = urllib.request.Request(url, data=body, method=method,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=ROUND_TIMEOUT) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:500]
        return {"error": f"HTTP {e.code}", "detail": body}
    except Exception as e:
        return {"error": str(e)}


def read_jsonl(filename: str) -> list[dict]:
    """读取JSONL文件。"""
    path = os.path.join(DATA_DIR, filename)
    if not os.path.isfile(path):
        return []
    entries = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return entries


def count_evolved_skills() -> dict:
    """统计evolved_skills目录中的技能。"""
    skills_dir = os.path.join(DATA_DIR, "evolved_skills")
    if not os.path.isdir(skills_dir):
        return {"total": 0, "with_3_elements": 0}
    total = 0
    with_3 = 0
    for f in os.listdir(skills_dir):
        if not f.endswith(".json"):
            continue
        total += 1
        try:
            with open(os.path.join(skills_dir, f), "r", encoding="utf-8") as fh:
                data = json.load(fh)
                if data.get("trigger_condition") and data.get("action_sequence") and data.get("expected_outcome"):
                    with_3 += 1
        except Exception:
            pass
    return {"total": total, "with_3_elements": with_3}


def collect_round_metrics(round_num: int, cycle_result: dict) -> dict:
    """收集单轮指标。"""
    # 从evolution_actions获取最新记录
    actions = read_jsonl("evolution_actions.jsonl")
    
    # 从cooldown获取状态
    cooldowns = read_jsonl("weakness_cooldown.jsonl")
    
    # 从retry_rules获取
    retry_rules = read_jsonl("retry_rules.jsonl") if os.path.isfile(os.path.join(DATA_DIR, "retry_rules.jsonl")) else []
    
    # 从config_overrides获取
    overrides_path = os.path.join(DATA_DIR, "rsi_config_overrides.json")
    overrides = {}
    if os.path.isfile(overrides_path):
        try:
            with open(overrides_path, "r", encoding="utf-8") as f:
                overrides = json.load(f)
        except Exception:
            pass
    
    # evolved_skills
    skills = count_evolved_skills()
    
    # 本轮动作（从cycle_result提取）
    cycle_actions = cycle_result.get("evolution_actions", [])
    
    # 统计effect_confirmed
    effect_confirmed_count = sum(1 for a in actions if a.get("effect_confirmed") is True)
    effective_count = sum(1 for a in actions if a.get("effective") is True)
    
    # 动作类型分布
    action_types = {}
    for a in actions:
        t = a.get("action", "unknown")
        action_types[t] = action_types.get(t, 0) + 1
    
    # 弱点类型分布（从checkpoints最新条目提取）
    checkpoints = read_jsonl("rsi_checkpoints.jsonl")
    last_cp = checkpoints[-1] if checkpoints else {}
    lc = last_cp.get("last_cycle_result", {})
    obs = lc.get("observations", [])
    weakness_obs = [o for o in obs if "weakness" in o.get("source", "")]
    
    return {
        "round": round_num,
        "phase": cycle_result.get("phase", "unknown"),
        "cycle_actions": len(cycle_actions),
        "action_details": [
            {
                "action": a.get("action"),
                "target": a.get("target"),
                "effective": a.get("effective"),
                "effect_confirmed": a.get("effect_confirmed"),
                "result_preview": (a.get("result", "") or "")[:80],
            }
            for a in cycle_actions
        ],
        "total_effect_confirmed": effect_confirmed_count,
        "total_effective": effective_count,
        "total_actions": len(actions),
        "action_type_distribution": action_types,
        "cooldown_entries": len(cooldowns),
        "retry_rules_count": len(retry_rules),
        "config_overrides_count": len(overrides),
        "evolved_skills_total": skills["total"],
        "evolved_skills_with_3_elements": skills["with_3_elements"],
        "weakness_observations": len(weakness_obs),
        "improvement_score": lc.get("improvement_score", 0),
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def main():
    print("=" * 60)
    print("纯净基线收集 — 20轮RSI")
    print("=" * 60)
    
    # 检查后端状态
    status = api_call("/rsi/status")
    if "error" in status:
        print(f"❌ 后端不可用: {status}")
        sys.exit(1)
    
    print(f"后端状态: rounds={status.get('round', '?')}, phase={status.get('phase', '?')}")
    
    # 记录基线起点
    baseline_start = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "starting_round": status.get("round", 0),
        "starting_phase": status.get("phase", "unknown"),
    }
    
    all_metrics = []
    success_count = 0
    skip_count = 0
    error_count = 0
    
    for i in range(MAX_ROUNDS):
        round_num = i + 1
        print(f"\n--- 轮次 {round_num}/{MAX_ROUNDS} ---")
        
        start_time = time.time()
        
        # 触发一轮RSI
        result = api_call("/rsi/run-cycle", method="POST", data={})
        
        elapsed = time.time() - start_time
        
        if "error" in result:
            print(f"  ❌ 错误: {result['error']} ({elapsed:.1f}s)")
            error_count += 1
            if error_count >= 3:
                print("  连续3次错误，停止收集")
                break
            continue
        
        phase = result.get("phase", "unknown")
        
        if phase == "skipped_no_proposals":
            print(f"  ⏭ 跳过(无提议) ({elapsed:.1f}s)")
            skip_count += 1
            metrics = collect_round_metrics(round_num, result)
            all_metrics.append(metrics)
            continue
        
        if phase == "skipped_no_weaknesses":
            print(f"  ⏭ 跳过(无弱点) ({elapsed:.1f}s)")
            skip_count += 1
            metrics = collect_round_metrics(round_num, result)
            all_metrics.append(metrics)
            continue
        
        # 收集指标
        metrics = collect_round_metrics(round_num, result)
        all_metrics.append(metrics)
        success_count += 1
        
        # 打印关键指标
        print(f"  ✅ 完成 ({elapsed:.1f}s)")
        print(f"     动作数: {metrics['cycle_actions']}")
        for ad in metrics.get("action_details", []):
            eff = "✓" if ad.get("effective") else "✗"
            conf = "✓" if ad.get("effect_confirmed") else "✗"
            print(f"     - {ad['action']}→{ad['target']}: eff={eff} conf={conf}")
        print(f"     总effect_confirmed: {metrics['total_effect_confirmed']}")
        print(f"     冷却条目: {metrics['cooldown_entries']}")
        print(f"     重试规则: {metrics['retry_rules_count']}")
        print(f"     三要素技能: {metrics['evolved_skills_with_3_elements']}")
        print(f"     配置覆盖: {metrics['config_overrides_count']}")
        
        # 检查关键里程碑
        if metrics['total_effect_confirmed'] > 0 and not baseline_start.get("first_effect_confirmed"):
            baseline_start["first_effect_confirmed"] = round_num
            print(f"  🎯 首个effect_confirmed出现在轮次{round_num}!")
        
        if metrics['retry_rules_count'] > 0 and not baseline_start.get("first_retry_rule"):
            baseline_start["first_retry_rule"] = round_num
            print(f"  🎯 首个retry_rule注入出现在轮次{round_num}!")
        
        if metrics['evolved_skills_with_3_elements'] > 0 and not baseline_start.get("first_3elem_skill"):
            baseline_start["first_3elem_skill"] = round_num
            print(f"  🎯 首个三要素fix_pattern出现在轮次{round_num}!")
    
    # 汇总
    print("\n" + "=" * 60)
    print("纯净基线收集完成")
    print("=" * 60)
    print(f"成功: {success_count}, 跳过: {skip_count}, 错误: {error_count}")
    
    # 最终4个检查指标
    final = all_metrics[-1] if all_metrics else {}
    print("\n📊 最终检查指标:")
    print(f"  1. effect_confirmed≥1: {'✅' if final.get('total_effect_confirmed', 0) >= 1 else '❌'} (实际: {final.get('total_effect_confirmed', 0)})")
    print(f"  2. retry_rules≥1: {'✅' if final.get('retry_rules_count', 0) >= 1 else '❌'} (实际: {final.get('retry_rules_count', 0)})")
    print(f"  3. 三要素fix_pattern≥1: {'✅' if final.get('evolved_skills_with_3_elements', 0) >= 1 else '❌'} (实际: {final.get('evolved_skills_with_3_elements', 0)})")
    
    # 保存结果
    output = {
        "baseline_start": baseline_start,
        "metrics": all_metrics,
        "summary": {
            "total_rounds": MAX_ROUNDS,
            "success_count": success_count,
            "skip_count": skip_count,
            "error_count": error_count,
            "final_effect_confirmed": final.get("total_effect_confirmed", 0),
            "final_retry_rules": final.get("retry_rules_count", 0),
            "final_3elem_skills": final.get("evolved_skills_with_3_elements", 0),
            "final_config_overrides": final.get("config_overrides_count", 0),
            "first_effect_confirmed_round": baseline_start.get("first_effect_confirmed"),
            "first_retry_rule_round": baseline_start.get("first_retry_rule"),
            "first_3elem_skill_round": baseline_start.get("first_3elem_skill"),
        },
    }
    
    out_path = os.path.join(DATA_DIR, "baselines", f"clean_baseline_{time.strftime('%Y%m%d_%H%M%S')}.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"\n结果已保存: {out_path}")


if __name__ == "__main__":
    main()