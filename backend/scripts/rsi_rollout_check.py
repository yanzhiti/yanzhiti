#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""RSI 重构灰度体检（只读）。

用途：在任何灰度步骤前后运行，输出「当前可以开到哪一步」的决策依据。
严格只读：不启动 daemon、不打开开关、不改存档、不写源码。

运行：
    PYTHONPATH=src <python> scripts/rsi_rollout_check.py
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

# 与代码里完全一致的开关名（改动代码时请同步这里）
SWITCHES = (
    "YZT_EVOLVE_FITNESS_JUDGE",
    "YZT_ROUTER_SEMANTIC",
    "YZT_FEEDBACK_CAUSAL",
    "YZT_SELFHEAL_PIVOT_REFINE",
    "RSI_WATCHDOG_LIVENESS",
    "RSI_WATCHDOG_STALLED_STRIKES",
)


def _hr(title: str) -> None:
    print(f"\n=== {title} ===")


def check_switches() -> None:
    _hr("1. 开关状态（默认应为 关）")
    for name in SWITCHES:
        print(f"  {name:32s} = {os.environ.get(name, '<未设置=默认>')}")


def check_status_extras() -> None:
    _hr("2. 观测层（永久接线，无需开关）")
    try:
        from auto_evolve.engine.rsi_loop import RSILoopController
        rep = RSILoopController().report()
        vp = rep.get("verification_policy", {})
        ah = rep.get("adoption_honesty", {})
        vr = rep.get("verifiable_reward", {})
        print(f"  verification_policy.fail_closed = {vp.get('fail_closed')}  (应为 True)")
        print(f"  adoption_honesty.rate           = {ah.get('rate')}  (闸门 >= {ah.get('gate')})")
        print(f"  adoption_honesty.adopted_total  = {ah.get('adopted_total')}  (0=样本不足，非失败)")
        print(f"  adoption_honesty.passed         = {ah.get('passed')}")
        print(f"  verifiable_reward.all_levels    = {vr.get('all_levels')}")
        print(f"  evolution_budget                = {rep.get('evolution_budget')}")
    except Exception as exc:  # noqa: BLE001
        print(f"  [不可用] {exc}")


def check_archive() -> None:
    _hr("3. 真存档新鲜度")
    candidates = [
        ROOT / "auto_evolve" / "data" / "evolution_actions.jsonl",
        ROOT / "auto_evolve" / "engine" / "data" / "evolution_archive.jsonl",
    ]
    for p in candidates:
        if not p.exists():
            print(f"  {p.relative_to(ROOT)}: 不存在")
            continue
        lines = sum(1 for _ in p.open(encoding="utf-8", errors="ignore") if _.strip())
        age_h = (time.time() - p.stat().st_mtime) / 3600
        print(f"  {p.relative_to(ROOT)}: {lines} 条, 距今 {age_h:.1f}h")


def check_heartbeat() -> None:
    _hr("4. daemon 心跳（运行期验收前提）")
    hb = ROOT / "auto_evolve" / "engine" / "data" / "rsi_heartbeat.json"
    if not hb.exists():
        print("  无心跳文件 → daemon 未运行，运行期验收无法开始")
        return
    try:
        d = json.loads(hb.read_text(encoding="utf-8"))
        ts = d.get("timestamp")
        age_s = -1
        if ts:
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age_s = time.time() - dt.timestamp()
        print(f"  round={d.get('round')} status={d.get('status')} age={age_s:.0f}s")
    except Exception as exc:  # noqa: BLE001
        print(f"  [读取失败] {exc}")


def check_models() -> None:
    _hr("5. LLM 后端（KILO 网关 / 本地兜底）")
    lm = Path(os.path.expanduser("~")) / ".lmstudio" / "models"
    gguf = list(lm.glob("**/*.gguf")) if lm.exists() else []
    print(f"  本地 gguf 数量 = {len(gguf)}  ({'本地兜底可用' if gguf else '本地兜底不可用，需 KILO 网关'})")


def verdict() -> None:
    _hr("灰度建议")
    tips = []
    if not any(os.environ.get(s) == "1" for s in SWITCHES):
        tips.append("当前所有开关关闭 = 安全基线，可先跑 Step 0/1 复核")
    if os.environ.get("YZT_FEEDBACK_CAUSAL") != "1" or os.environ.get("YZT_ROUTER_SEMANTIC") != "1":
        tips.append("可进 Step 2：开低风险只读开关 YZT_FEEDBACK_CAUSAL / YZT_ROUTER_SEMANTIC")
    hb = ROOT / "auto_evolve" / "engine" / "data" / "rsi_heartbeat.json"
    if not hb.exists():
        tips.append("⚠ daemon 未运行：Step 4/5 运行期验收与 watchdog 开关暂不可开")
    lm = Path(os.path.expanduser("~")) / ".lmstudio" / "models"
    if not (lm.exists() and any(lm.glob("**/*.gguf"))):
        tips.append("⚠ 本地模型缺失：确认 KILO 网关可用，否则 daemon 无后端")
    for t in tips:
        print(f"  - {t}")


def main() -> None:
    print("RSI 灰度只读体检（不改状态 / 不启进程）")
    check_switches()
    check_status_extras()
    check_archive()
    check_heartbeat()
    check_models()
    verdict()


if __name__ == "__main__":
    main()
