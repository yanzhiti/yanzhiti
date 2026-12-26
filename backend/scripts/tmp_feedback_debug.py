"""调试: 检查update_effectiveness收到的反馈来源和数量"""
import json, urllib.request

# 检查最近一轮的evo_state_update详情
r = urllib.request.urlopen('http://localhost:8665/api/rsi/status')
d = json.loads(r.read())
lc = d.get('last_cycle', {})

# 1. 检查observations数量和source分布
obs = lc.get('observations', [])
sources = {}
for o in obs:
    s = o.get('source', '?')
    sources[s] = sources.get(s, 0) + 1
print(f"=== Observations ({len(obs)} total) ===")
for s, c in sorted(sources.items(), key=lambda x: -x[1]):
    print(f"  {s}: {c}")

# 2. 检查feedback observations的tool分布
feedback_obs = [o for o in obs if o.get('source') == 'feedback']
tool_counts = {}
for o in feedback_obs:
    t = o.get('tool', '')[:30]
    tool_counts[t] = tool_counts.get(t, 0) + 1
print(f"\n=== Feedback tools ({len(feedback_obs)} total) ===")
for t, c in sorted(tool_counts.items(), key=lambda x: -x[1])[:10]:
    print(f"  {t}: {c}")

# 3. 检查evo_state_update
esu = lc.get('evo_state_update', {})
print(f"\n=== evo_state_update ===")
print(f"  updated_this_round: {esu.get('updated_this_round')}")
print(f"  positive_count: {esu.get('positive_count')}")
print(f"  negative_count: {esu.get('negative_count')}")
print(f"  no_match_count: {esu.get('no_match_count')}")
print(f"  total_evolutions: {esu.get('total_evolutions')}")

# 4. 检查validated和adopted
validated = lc.get('validated', [])
adopted = lc.get('adopted', [])
print(f"\n=== Proposals ===")
print(f"  validated: {len(validated)}")
print(f"  adopted: {len(adopted)}")
for v in validated[:5]:
    print(f"    {v.get('name','?')[:40]} adopt={v.get('should_adopt')} conf={v.get('confidence',0):.2f}")