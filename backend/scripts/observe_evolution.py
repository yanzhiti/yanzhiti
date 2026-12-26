# -*- coding: utf-8 -*-
"""进化观测脚本（固化"观测演化方法"为可复跑工具）。

每次运行抓取一帧"自进化系统快照"，与上一帧对比，把增量（新轮次、新采纳、
新源码提交、限流熔断切换、自感知摘要）追加进观测日志，供随时回看其成长。

输入（全部只读，不干扰运行中的 RSI）：
- RSI 状态：  GET http://127.0.0.1:8665/api/rsi/status
- 自感知落盘： auto_evolve/engine/data/self_knowledge.json
- 后端日志：  （可选）若提供了日志路径则统计"主 LLM 失败/切兜底"次数
- git 提交：  项目根的 git log（查找 [yzt-evolve]/agent 进化提交）

状态： 自动追踪上次帧，第二次运行起即报告增量。可用 cron / PowerShell 定时每
N 分钟跑一次，形成持续观测时间线。

用法：
    python scripts/observe_evolution.py                 # 拍一帧并追加日志
    python scripts/observe_evolution.py --log <path>    # 指定后端日志文件统计限流
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "auto_evolve", "engine", "data")
STATE_FILE = os.path.join(DATA_DIR, "evolution_observe_state.json")
LOG_FILE = os.path.join(DATA_DIR, "evolution_observe.log")
SELF_KNOWLEDGE = os.path.join(DATA_DIR, "self_knowledge.json")

MAIN_URL = os.environ.get("YZT_RSI_LLM_BASE_URL", "") or ""
API = os.environ.get("YZT_OBSERVE_API", "http://127.0.0.1:8665/api/rsi/status")


def _now() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _read_status() -> dict:
    try:
        with urllib.request.urlopen(API, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:
        return {"__err__": str(exc)}


def _read_self_knowledge() -> dict:
    try:
        with open(SELF_KNOWLEDGE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _git_evolution_commits(since_ts: str | None = None) -> list[str]:
    cmd = ["git", "-C", ROOT, "log", "--oneline", "-30"]
    if since_ts:
        cmd = ["git", "-C", ROOT, "log", "--oneline",
               f"--since={since_ts}", "--all"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return []
    return [
        ln.strip()
        for ln in out.splitlines()
        if ("yzt-evolve" in ln or "agent" in ln.lower()
            or "进化" in ln or "refactor" in ln)
    ]


def _load_state() -> dict:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(st: dict) -> None:
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _grep_log(path: str | None) -> tuple[int, int]:
    """统计后端日志中"主 LLM 端点失败/切兜底"与"去重(dedup)"次数。"""
    if not path or not os.path.isfile(path):
        return 0, 0
    try:
        fallback = 0
        dedup = 0
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "切兜底端点" in line or "主 LLM 端点失败" in line:
                    fallback += 1
                if "进化动作去重" in line:
                    dedup += 1
        return fallback, dedup
    except Exception:
        return 0, 0


def snapshot(log: str | None = None) -> dict:
    prev = _load_state()
    s = _read_status()
    sk = _read_self_knowledge()

    round_now = s.get("current_round")
    adopted_now = (s.get("archive") or {}).get("adopted")
    effects = sk.get("recent_effects") or {}
    if isinstance(effects, list):
        # 落盘格式可能是 [ {...total_evolutions...} ]，取首条聚合
        effects = effects[0] if effects and isinstance(effects[0], dict) else {}
    total_now = effects.get("total_evolutions")
    tokens_now = s.get("tokens_used")

    sk_mtime = os.path.getmtime(SELF_KNOWLEDGE) if os.path.isfile(SELF_KNOWLEDGE) else 0
    # 只有自感知文件确实更新过才算"新观察"
    new_obs = sk_mtime > prev.get("sk_mtime", 0)

    commits_now = _git_evolution_commits()
    old_len = len(prev.get("commits", []))
    new_commits = commits_now[old_len:] if old_len <= len(commits_now) else commits_now

    fallback_now, dedup_now = _grep_log(log)
    new_fallback = max(0, fallback_now - prev.get("fallback", 0))
    new_dedup = max(0, dedup_now - prev.get("dedup", 0))

    delta_round = (round_now - prev.get("round")) if (round_now is not None and prev.get("round") is not None) else None
    delta_adopted = (adopted_now - prev.get("adopted")) if (adopted_now is not None and prev.get("adopted") is not None) else None
    delta_total = (total_now - prev.get("total")) if (total_now is not None and prev.get("total") is not None) else None

    frame = {
        "ts": _now(),
        "round": round_now,
        "delta_round": delta_round,
        "phase": s.get("phase"),
        "running": s.get("running"),
        "halted": s.get("halted"),
        "tokens": tokens_now,
        "adopted": adopted_now,
        "delta_adopted": delta_adopted,
        "total_evolutions": total_now,
        "delta_total": delta_total,
        "new_observations": new_obs,
        "new_source_commits": new_commits,
        "new_fallback_switches": new_fallback,
        "new_dedup": new_dedup,
        "archive": s.get("archive") or {},
        "sk_summary": (sk.get("summary") or "")[:120],
    }

    _save_state({
        "round": round_now,
        "adopted": adopted_now,
        "total": total_now,
        "tokens": tokens_now,
        "commits": commits_now,
        "fallback": fallback_now,
        "dedup": dedup_now,
        "sk_mtime": sk_mtime,
    })
    return frame


def render(f: dict) -> str:
    lines = [
        f"[{f['ts']}] round={f['round']} (+{f['delta_round']}) phase={f['phase']} "
        f"running={f['running']} tokens={f['tokens']}",
        f"  archive adopted={f['adopted']} (+{f['delta_adopted']})  "
        f"total_evolutions={f['total_evolutions']} (+{f['delta_total']})",
        f"  new_source_commits={len(f['new_source_commits'])} "
        f"new_fallback_switches={f['new_fallback_switches']} "
        f"new_dedup={f['new_dedup']} new_observations={f['new_observations']}",
    ]
    for c in f["new_source_commits"][-6:]:
        lines.append(f"    commit: {c}")
    if f["sk_summary"]:
        lines.append(f'  self_knowledge: {f["sk_summary"]}')
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=None, help="后端日志路径，用于统计限流熔断")
    ap.add_argument("--append", action="store_true",
                    help="追加到观测日志文件而非仅打印")
    args = ap.parse_args()

    f = snapshot(args.log)
    text = render(f)
    print(text)

    if args.append:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print(f"\n=> 已追加: {LOG_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())