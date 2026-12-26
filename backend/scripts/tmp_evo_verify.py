"""验证evo_state修复效果 — 检查最新round的evo_state_update"""
import json, urllib.request, time

# 1. 检查evo_state摘要
r = urllib.request.urlopen('http://localhost:8665/api/rsi/evo-state')
d = json.loads(r.read())
print("=== evo_state Summary ===")
print(f"  total_evolutions: {d.get('total_evolutions')}")
print(f"  active: {d.get('active')}")
print(f"  ineffective: {d.get('ineffective')}")
print(f"  overall_effectiveness: {d.get('overall_effectiveness', 0):.4f}")

# 2. 检查最新actions的effectiveness分布
actions = d.get('actions', [])
if actions:
    # 取最近10个action
    recent = actions[-10:]
    print(f"\n=== Recent 10 actions (of {len(actions)} total) ===")
    for a in recent:
        print(f"  {a.get('action_type','?')} -> {a.get('target','?')[:30]}: "
              f"triggered={a.get('times_triggered',0)} effective={a.get('times_effective',0)} "
              f"score={a.get('effectiveness_score',0):.3f} status={a.get('status','?')}")

    # 检查是否有任何action的times_effective > 0
    with_effective = [a for a in actions if a.get('times_effective', 0) > 0]
    print(f"\n=== Actions with times_effective > 0: {len(with_effective)} ===")
    for a in with_effective[:5]:
        print(f"  {a.get('action_type','?')} -> {a.get('target','?')[:30]}: "
              f"effective={a.get('times_effective',0)}/{a.get('times_triggered',0)}")

# 3. 检查RSI最近一轮结果
r2 = urllib.request.urlopen('http://localhost:8665/api/rsi/status')
status = json.loads(r2.read())
print(f"\n=== RSI Status ===")
print(f"  running: {status.get('running')}")
print(f"  current_round: {status.get('current_round')}")
print(f"  current_phase: {status.get('current_phase')}")
last_result = status.get('last_round_result', {})
if last_result:
    evo_update = last_result.get('evo_state_update', {})
    if evo_update:
        print(f"  evo_state_update: {json.dumps(evo_update, indent=2)}")
    else:
        print(f"  evo_state_update: (none in last_round_result)")
    adopted = last_result.get('adopted', [])
    validated = last_result.get('validated', [])
    print(f"  adopted: {len(adopted)} entries")
    print(f"  validated: {len(validated)} proposals")