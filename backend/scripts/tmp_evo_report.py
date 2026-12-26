"""临时脚本：汇报今天和昨天的进化成果"""
import json, urllib.request, sys
from collections import defaultdict

def fetch_archive(limit=500):
    url = f"http://localhost:8665/api/rsi/archive?limit={limit}"
    r = urllib.request.urlopen(url)
    return json.loads(r.read())

def fetch_status():
    r = urllib.request.urlopen("http://localhost:8665/api/rsi/status")
    return json.loads(r.read())

def fetch_evo_state():
    r = urllib.request.urlopen("http://localhost:8665/api/rsi/evo-state")
    return json.loads(r.read())

# Current status
status = fetch_status()
print("=== RSI 当前状态 ===")
print(f"  运行: {status.get('running')} | 阶段: {status.get('phase')} | 轮次: {status.get('total_rounds')}")
print(f"  采纳: {status.get('archive',{}).get('adopted',0)} | 拒绝: {status.get('archive',{}).get('rejected',0)} | 采纳率: {status.get('archive',{}).get('adoption_rate',0):.1%}")
print(f"  改进分: {status.get('improvement_score',0)} | 休眠: {status.get('sleep_between_rounds',0)}s")

# Evo state
try:
    evo = fetch_evo_state()
    print(f"\n=== 进化动作统计 ===")
    print(f"  总动作: {evo.get('summary',{}).get('total_evolutions',0)}")
    print(f"  活跃: {evo.get('summary',{}).get('active',0)} | 无效: {evo.get('summary',{}).get('ineffective',0)}")
    print(f"  总体有效率: {evo.get('autotune',{}).get('overall_effectiveness',0)}")
except Exception as exc:
    print(f"  evo-state获取失败: {exc}")

# Archive by date
archive = fetch_archive(500)
entries = archive.get("entries", [])

# Also fetch today's entries with offset
all_entries = list(entries)
try:
    for offset in [500, 1000, 1500, 2000, 2500, 3000, 3500, 4000]:
        extra = fetch_archive(500)
        # Use offset parameter
        url = f"http://localhost:8665/api/rsi/archive?limit=500&offset={offset}"
        r = urllib.request.urlopen(url)
        extra_data = json.loads(r.read())
        extra_entries = extra_data.get("entries", [])
        if not extra_entries:
            break
        all_entries.extend(extra_entries)
        # Check if we found today's entries
        has_today = any("2026-09-06" in (e.get("ts","") or "") for e in extra_entries)
        has_yesterday = any("2026-09-05" in (e.get("ts","") or "") for e in extra_entries)
        if has_today and has_yesterday:
            break
except Exception:
    pass

entries = all_entries
by_date = defaultdict(lambda: {"total": 0, "adopted": 0, "rejected": 0, "targets": defaultdict(int), "names": defaultdict(int)})
for e in entries:
    ts = e.get("ts", "")
    dt = ts[:10] if ts else "unknown"
    by_date[dt]["total"] += 1
    if e.get("adopted"):
        by_date[dt]["adopted"] += 1
    else:
        by_date[dt]["rejected"] += 1
    target = e.get("proposal", {}).get("target", "") or "unknown"
    if isinstance(target, list):
        target = ", ".join(str(t) for t in target) if target else "unknown"
    by_date[dt]["targets"][target] += 1
    name = e.get("proposal", {}).get("name", "") or "unknown"
    if len(name) > 40:
        name = name[:40] + "..."
    by_date[dt]["names"][name] += 1

print(f"\n=== 按日期统计 (最近500条) ===")
for dt in sorted(by_date.keys(), reverse=True):
    d = by_date[dt]
    rate = d["adopted"] / d["total"] * 100 if d["total"] > 0 else 0
    print(f"\n  {dt}: {d['total']}条 | 采纳{d['adopted']} 拒绝{d['rejected']} 采纳率{rate:.1f}%")
    # Top targets
    top_targets = sorted(d["targets"].items(), key=lambda x: -x[1])[:5]
    if top_targets:
        print(f"    目标分布: {', '.join(f'{t}({c})' for t,c in top_targets)}")
    # Top names
    top_names = sorted(d["names"].items(), key=lambda x: -x[1])[:3]
    if top_names:
        print(f"    热门方案: {', '.join(f'{n}({c})' for n,c in top_names)}")