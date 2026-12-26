"""临时脚本: 检查evo_state的action target和feedback tool_name的匹配情况"""
import json, urllib.request

# 1. 获取evo_state中的action targets
r = urllib.request.urlopen('http://localhost:8665/api/rsi/evo-state')
d = json.loads(r.read())
actions = d.get('actions', [])
targets = set()
types = set()
for a in actions[:100]:
    targets.add(a.get('target', '')[:60])
    types.add(a.get('action_type', '')[:40])
print("=== Action Types ===")
for t in sorted(types)[:15]:
    print(f"  {t}")
print(f"\n=== Action Targets (top 20 of {len(targets)}) ===")
for t in sorted(targets)[:20]:
    print(f"  {t}")

# 2. 检查feedback中常见的tool_name
print("\n=== Checking RSI loop observations ===")
r2 = urllib.request.urlopen('http://localhost:8665/api/rsi/status')
status = json.loads(r2.read())
print(f"RSI status: running={status.get('running')}, round={status.get('current_round')}")

# 3. 检查effectiveness分布
eff_dist = {"0%": 0, "1-19%": 0, "20-49%": 0, "50-79%": 0, "80-100%": 0}
for a in actions:
    score = a.get('effectiveness_score', 0)
    if score == 0: eff_dist["0%"] += 1
    elif score < 0.2: eff_dist["1-19%"] += 1
    elif score < 0.5: eff_dist["20-49%"] += 1
    elif score < 0.8: eff_dist["50-79%"] += 1
    else: eff_dist["80-100%"] += 1
print(f"\n=== Effectiveness Distribution ({len(actions)} actions) ===")
for k, v in eff_dist.items():
    print(f"  {k}: {v}")

# 4. 检查times_triggered分布
trig_dist = {"0": 0, "1-4": 0, "5-9": 0, "10+": 0}
for a in actions:
    t = a.get('times_triggered', 0)
    if t == 0: trig_dist["0"] += 1
    elif t < 5: trig_dist["1-4"] += 1
    elif t < 10: trig_dist["5-9"] += 1
    else: trig_dist["10+"] += 1
print(f"\n=== Times Triggered Distribution ===")
for k, v in trig_dist.items():
    print(f"  {k}: {v}")