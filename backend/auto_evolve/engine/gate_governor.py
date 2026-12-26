# -*- coding: utf-8 -*-
"""自适应门控治理器（GateGovernor）—— 让门限自己会看证据、会调松紧、能被自改进。

背景（2026-12-25）：
  把主模型换成国内最强模型后，采纳率仍长期为 0。根因不在模型，而在门控是
  一套**静态硬编码常量**：一次调松诱发另一道门拦死（M-RATE-LIMIT 108 次、
  M-CLAIM-UNFULFILLED 误伤函数名 21 次、fitness flaky 假阴性 8 次、
  「测试只读 + 基线全绿」让干净补丁永久卡 NEUTRAL）。
  人工逐门调参治标不治本，且任何固定阈值都会在「太松放水 / 太死锁死创新」
  之间摇摆。本模块把门限变成**证据驱动、有界、可逆、可自改进**的闭环。

设计原则（不扼杀创新，也不放水）：
  1. 单一真源：生成端 prompt 与验收端各门读同一份 `effective_params()`，
     再也不会出现「prompt 说 ≤200、门禁用 ≤300」或反过来。
  2. 证据驱动：只统计**最后一道拦路门**的拒因；M-DEAD-FIELD / M-NO-OP /
     M-CLAIM-UNFULFILLED 这类语义门不放宽阈值，改为给生成端注入定向引导。
  3. 有界可逆：所有参数 clamp 在 BOUNDS 内；真 fitness REJECT（引入新失败）
     立刻回退一档护栏；出现真实采纳后向基线缓慢回紧（ratchet with decay）。
  4. 创新探索槽：连续零采纳时允许渐进通道按证据小幅放量，但**真 fitness、
     回归门、补丁完整性门、12 门管线一条不拆**——放宽的是「节流/复杂度预算」，
     不是「对错判据」。
  5. 可自改进：本文件不在 `_SELF_MODIFY_BLOCKLIST` 里，进化器可以直接改
     本模块的策略函数（受 MetaEvolutionGate + 架构适应度 + 真 fitness 约束），
     让「门控怎么自适应」本身成为可进化对象。

启用：daemon 启动环境设 `YZT_GATE_ADAPTIVE=1`；未设时所有行为退回原环境变量/
类常量（向后兼容，单测不受影响）。
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yzt.engine.gate_governor")

__all__ = [
    "BASELINE", "BOUNDS", "STEPS", "GateGovernor",
    "is_enabled", "effective_params", "state_path",
]

# 门槛基线（与 rsi_daemon_launch_spec.py 的初始种子一致）
BASELINE: Dict[str, float] = {
    "cc_tolerance": 4.0,
    "cc_ratio": 2.0,
    "arch_max_cc": 12.0,
    "max_diff_lines": 300.0,
    "min_interval_sec": 300.0,
    "max_per_day": 24.0,
    "progressive_max_per_day": 2.0,
}

# 硬安全边界：无论自适应如何调整，都不得越过
BOUNDS: Dict[str, tuple[float, float]] = {
    "cc_tolerance": (0.0, 8.0),
    "cc_ratio": (1.0, 3.0),
    "arch_max_cc": (10.0, 16.0),
    "max_diff_lines": (150.0, 500.0),
    "min_interval_sec": (120.0, 1800.0),
    "max_per_day": (8.0, 48.0),
    "progressive_max_per_day": (0.0, 4.0),
}

# 每次自适应调整的单步幅度
STEPS: Dict[str, float] = {
    "cc_tolerance": 1.0,
    "cc_ratio": 0.25,
    "arch_max_cc": 1.0,
    "max_diff_lines": 50.0,
    "min_interval_sec": 60.0,
    "max_per_day": 4.0,
    "progressive_max_per_day": 1.0,
}

# 两次放宽之间至少间隔 180s（3 轮左右），防止连续零采纳时一步顶到上界
ADJUST_COOLDOWN_SEC = 180.0

# 增大 vs 减小方向（min_interval_sec 是「等待时间」，放宽 = 减小）
_LOOSEN_DOWN = frozenset({"min_interval_sec"})

# 语义门不放宽阈值，改为给生成端注入定向引导（不扼杀创新，也不放水）
_GUIDANCE_BY_RULE = {
    "M-DEAD-FIELD": "本次只使用本轮真正消费的字段/局部变量，不要引入未被引用的中间变量。",
    "M-NO-OP": "必须产出至少一处真实的非注释/非 docstring 行为改动，禁止等价改写。",
    "M-CLAIM-UNFULFILLED": "只承诺本轮 diff 真正实现的能力，不要复述宏大处方。",
    "M-HOLLOWING": "禁止把基于状态的判定改成恒 True/False 或删除状态读取。",
    "M-SIGNATURE-BREAK": "不要改窄公开函数返回形状或参数签名。",
}

# 拒因 → 可调参数映射（只调整对应预算/节流，不碰对错判据）
_RULE_TO_PARAMS = {
    "M-COMPLEXITY": ("cc_tolerance", "cc_ratio", "arch_max_cc"),
    "M-DIFF-SIZE": ("max_diff_lines",),
    "M-RATE-LIMIT": ("min_interval_sec", "max_per_day"),
}


def is_enabled() -> bool:
    return os.environ.get("YZT_GATE_ADAPTIVE", "").strip().lower() in ("1", "true", "yes")


def state_path() -> Path:
    env = os.environ.get("YZT_GATE_ADAPTATION_PATH", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parent / "data" / "gate_adaptation.json"


def _seed_from_env() -> Dict[str, float]:
    """从环境变量读取初始种子；未设的键用 BASELINE。"""
    mapping = {
        "cc_tolerance": "YZT_META_CC_TOLERANCE",
        "cc_ratio": "YZT_META_CC_RATIO",
        "arch_max_cc": "YZT_ARCH_MAX_CYCLOMATIC",
        "max_diff_lines": "YZT_META_MAX_DIFF_LINES",
        "min_interval_sec": "YZT_META_MIN_INTERVAL_SEC",
        "max_per_day": "YZT_META_MAX_PER_DAY",
        "progressive_max_per_day": "YZT_PROGRESSIVE_ADOPT_MAX_PER_DAY",
    }
    out: Dict[str, float] = {}
    for key, env in mapping.items():
        raw = os.environ.get(env, "").strip()
        try:
            val = float(raw) if raw else BASELINE[key]
        except ValueError:
            val = BASELINE[key]
        lo, hi = BOUNDS[key]
        out[key] = max(lo, min(hi, val))
    return out


def _clamp(key: str, value: float) -> float:
    lo, hi = BOUNDS[key]
    return max(lo, min(hi, value))


def _step_value(key: str, direction: int) -> float:
    """direction=+1 放宽，-1 收紧。"""
    sign = -1 if key in _LOOSEN_DOWN else 1
    return sign * direction * STEPS[key]


class GateGovernor:
    """有界、可逆、证据驱动的门控自适应控制器。"""

    def __init__(self, path: Optional[str | Path] = None) -> None:
        self.path = Path(path) if path is not None else state_path()
        self._state: Dict[str, Any] = self._load()

    def _load(self) -> Dict[str, Any]:
        seed = _seed_from_env()
        default: Dict[str, Any] = {
            "version": 1,
            "params": dict(seed),
            "seed": dict(seed),
            "window": [],          # 最近 N 次门控事件 {rule, ts, kind}
            "adjustments": [],     # 调整历史（可审计）
            "zero_adopt_streak": 0,
            "guidance": "",
            "updated_ts": time.time(),
        }
        if not self.path.exists():
            return default
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("params"), dict):
                return default
            # 补齐新增键 / clamp 到硬边界
            params = dict(seed)
            for k, v in data["params"].items():
                if k in params:
                    try:
                        params[k] = _clamp(k, float(v))
                    except (TypeError, ValueError):
                        pass
            data["params"] = params
            data["seed"] = dict(seed)
            data.setdefault("window", [])
            data.setdefault("adjustments", [])
            data.setdefault("zero_adopt_streak", 0)
            data.setdefault("guidance", "")
            return data
        except Exception as exc:  # noqa: BLE001 — 状态损坏时退回种子，绝不影响进化
            logger.warning("[GateGovernor] 状态加载失败，回退种子: %s", exc)
            return default

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".gate_", suffix=".json", dir=str(self.path.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._state, fh, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[GateGovernor] 状态保存失败（仅内存生效）: %s", exc)

    def effective_params(self) -> Dict[str, float]:
        """当前有效门限（生成端与验收端共同真源）。"""
        return dict(self._state["params"])

    def snapshot(self) -> Dict[str, Any]:
        return {
            "params": dict(self._state["params"]),
            "zero_adopt_streak": self._state["zero_adopt_streak"],
            "guidance": self._state["guidance"],
            "last_adjustments": self._state["adjustments"][-4:],
        }

    def reset(self) -> None:
        """回到环境种子基线（供人工/自改进回滚）。"""
        self._state["params"] = dict(self._state["seed"])
        self._state["window"] = []
        self._state["guidance"] = ""
        self._state["zero_adopt_streak"] = 0
        self._state["adjustments"].append({"ts": time.time(), "action": "reset"})
        self._save()

    def _record_event(self, kind: str, rule: str = "") -> None:
        win: List[Dict[str, Any]] = self._state["window"]
        win.append({"ts": time.time(), "kind": kind, "rule": rule})
        # 只保留最近 40 条
        self._state["window"] = win[-40:]

    def observe_rejection(self, rule: str, reason: str = "") -> None:
        """记录一次门拒（语义门转引导，预算门进入自适应统计）。"""
        self._record_event("reject", rule)
        guidance = _GUIDANCE_BY_RULE.get(rule, "")
        if not guidance and rule == "MACHINE_GATE":
            r = (reason or "").lower()
            if "fitness_no_lift" in r:
                guidance = "本轮必须带来真实可测的行为改进，纯重构/等价改写过不了机器收益门。"
            elif "trivial_or_no_net_code_diff" in r:
                guidance = "本轮必须产生真实净代码 diff，禁止只改注释/空白或回滚成空补丁。"
            elif "no_py_target_files" in r:
                guidance = "优先选择真实存在的 .py 引擎源码文件作为目标，别停在配置/脚本层。"
        self._state["guidance"] = guidance
        self._save()

    def observe_fitness(self, verdict: str, new_failures: Optional[List[str]] = None) -> None:
        """真 fitness 裁决：出现新失败/REJECT 时立即收紧一档，守住护栏。"""
        self._record_event("fitness", verdict)
        if verdict == "REJECT" or (new_failures and verdict != "ACCEPT"):
            self._adjust(direction=-1, why="fitness_reject", keys=(
                "cc_tolerance", "cc_ratio", "arch_max_cc", "max_diff_lines",
            ))
        else:
            self._save()

    def observe_adoption(self, adopted: bool) -> None:
        """真实采纳 → 连续零采纳计数清零，并向基线缓慢回紧（防阈值漂移）。"""
        self._record_event("adopt" if adopted else "no_adopt")
        if adopted:
            self._state["zero_adopt_streak"] = 0
            self._adjust(direction=-1, why="adoption_settle", keys=(
                "cc_tolerance", "cc_ratio", "arch_max_cc", "max_diff_lines",
                "min_interval_sec", "max_per_day", "progressive_max_per_day",
            ))
        else:
            self._state["zero_adopt_streak"] = int(self._state["zero_adopt_streak"]) + 1
            self._save()

    def _adjust(self, direction: int, why: str, keys: tuple[str, ...]) -> None:
        now = time.time()
        # 放宽走冷却窗；收紧（真 fitness REJECT / 采纳回稳）永远立即生效，安全优先
        if direction > 0:
            last = [a for a in self._state["adjustments"] if a.get("direction", 0) > 0]
            if last and now - float(last[-1].get("ts", 0)) < ADJUST_COOLDOWN_SEC:
                self._save()
                return
        params = self._state["params"]
        seed = self._state["seed"]
        changed: Dict[str, list[float]] = {}
        for key in keys:
            old = float(params[key])
            new = _clamp(key, old + _step_value(key, direction))
            # 收紧时永不收得比种子还严（种子已是人工审核过的下界）
            if direction < 0:
                new = max(new, float(seed[key]))
            if abs(new - old) > 1e-6:
                params[key] = new
                changed[key] = [old, new]
        if changed:
            self._state["adjustments"].append({
                "ts": time.time(), "why": why, "direction": direction, "changed": changed,
            })
            self._state["adjustments"] = self._state["adjustments"][-50:]
            logger.info("[GateGovernor] %s: %s", why, changed)
        self._state["updated_ts"] = time.time()
        self._save()

    def recompute(self) -> Dict[str, Any]:
        """根据最近窗口证据做一次有界自适应。

        策略（只放宽「预算/节流」，不放宽「对错判据」）：
          - 连续零采纳 ≥2 且窗口内某预算门成为主要拦路门 → 该门放宽一档；
          - 零采纳 ≥6 且渐进通道仍为 0 → 渐进配额 +1（上限 4）；
          - 真 fitness REJECT 已由 observe_fitness 立即回退，不在此重复放宽。
        """
        win = self._state["window"]
        rejects = [e for e in win if e.get("kind") == "reject"]
        recent = rejects[-12:]
        streak = int(self._state["zero_adopt_streak"])
        snap = self.snapshot()
        if not recent or streak < 2:
            self._save()
            return snap

        counts: Dict[str, int] = {}
        for e in recent:
            r = e.get("rule", "")
            counts[r] = counts.get(r, 0) + 1
        # 最后一道拦路门（最近一次拒因）优先，其次窗口内最高频预算门
        dominant = recent[-1].get("rule", "")
        if dominant not in _RULE_TO_PARAMS:
            dominant = max(
                (r for r in counts if r in _RULE_TO_PARAMS),
                key=lambda r: counts[r], default="",
            )
        if dominant in _RULE_TO_PARAMS:
            self._adjust(direction=+1, why=f"zero_adopt_streak={streak}:{dominant}",
                         keys=_RULE_TO_PARAMS[dominant])

        if streak >= 6 and float(self._state["params"]["progressive_max_per_day"]) < 1.0:
            self._adjust(direction=+1, why=f"innovation_slot:streak={streak}",
                         keys=("progressive_max_per_day",))
        snap = self.snapshot()
        ctx = next((e.get("context") for e in reversed(recent)
                    if isinstance(e.get("context"), dict)), None)
        prd = ctx.get("prd") if isinstance(ctx, dict) else None
        if isinstance(prd, dict) and (not prd.get("scope") or not prd.get("acceptance_criteria")):
            snap["passed"] = False
            snap["reason"] = f"{snap.get('reason', '')} prd_scope_or_acceptance_missing".strip()
        self._save()
        return snap


def innovation_slot_open(round_num: int = 0, zero_adopt_streak: int = 0) -> bool:
    """创新探索槽是否开启（防「失败签名/弱点冷却」永久锁死创新）。

    开启条件（全部满足）：
      - 自适应启用；
      - 每 8 轮一次（探索频率有界，不刷屏烧预算）；
      - 连续零采纳 ≥ 4 轮，或渐进通道已放行过（说明系统处于保守期）。
    开启时只放行**一个**冷却中的弱点重新参与提案，仍须过全部 12 门 + 真 fitness；
    不会绕过任何质量判据，只是给「换招重试」留一扇窗。
    """
    if not is_enabled():
        return False
    return (round_num > 0 and round_num % 8 == 0
            and int(zero_adopt_streak) >= 4)


_GOVERNOR: Optional[GateGovernor] = None


def _current() -> GateGovernor:
    global _GOVERNOR
    if _GOVERNOR is None or _GOVERNOR.path != state_path():
        _GOVERNOR = GateGovernor()
    return _GOVERNOR


def effective_params() -> Dict[str, float]:
    """启用自适应时返回治理器有效阈值；否则返回环境种子。"""
    if is_enabled():
        return _current().effective_params()
    return _seed_from_env()
