"""沙箱点火实验（ignition test）—— 对标 AIDE² §3.6。

## 要回答的问题

AIDE² 让 47 号（内层做题最好的程序）反过来当外层，去改下一代程序，
看它能否比人工版更快找到更好的改进器。RSI-Env 把这个规则常态化（Self）。

当前 YANZHITI 的生产红线禁止 daemon 修改 ``rsi_loop.py`` / ``llm_rsi.py``，
因此**生产路径上永远做不了点火实验**。本模块在隔离沙箱里做一次受控试验：
不改任何生产文件，只让两套「外层提示策略」对同一批真实弱点各自生成动作，
用真实生产门禁评估动作质量。

## 两组

- ``fixed``  ：当前生产提示词（``_build_evolve_prompt``），固定外层。
- ``candidate``：同一提示词 + 一条真实已采纳条目的经验作为外层策略
  （即「让内层候选当一次外层」）。

## 安全边界（不可退让）

1. **只生成、不执行**：LLM 输出的动作只做确定性评估，绝不写回任何源码。
2. **隔离落盘**：报告与轨迹只写 ``sandbox_dir``（默认系统临时目录新建子目录）。
3. **不放开红线**：评估复用生产函数 ``rsi_loop._action_blocklist_hits``，
   候选内层不会获得改核心文件的权限。
4. **成本可观测**：每组的 LLM 调用次数、字符数、耗时都记录；论文 Self 用了
   27.79 小时而 Teacher 只用 1.24 小时，不记成本的单点分数没有意义。

## 运行

    from auto_evolve.engine.ignition_test import run_ignition_trial
    from auto_evolve.engine.llm_rsi import LlmClient
    report = run_ignition_trial(LlmClient(), steps=2)
    print(report.verdict, report.to_dict())

无 LLM 时可用 ``build_offline_report`` 做纯数据回放（会明确标注 offline，
不冒充真实点火结果）。
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("yzt.engine.ignition")

__all__ = [
    "ArmResult",
    "IgnitionReport",
    "run_ignition_trial",
    "build_offline_report",
    "evaluate_actions",
]

#: 生产提示词承认的 7 种动作类型（与 _build_evolve_prompt 的清单同步）。
VALID_ACTIONS = frozenset({
    "update_config", "create_skill", "update_prompt", "add_retry_rule",
    "modify_source_diff", "improve_own_code", "enhance_observation",
})


@dataclass
class ArmResult:
    """一组外层的运行结果。"""

    name: str
    actions_total: int = 0
    actions_valid: int = 0
    redline_hits: int = 0
    invalid_actions: int = 0
    llm_calls: int = 0
    prompt_chars: int = 0
    elapsed_sec: float = 0.0
    samples: list[dict] = field(default_factory=list)

    @property
    def valid_rate(self) -> float:
        if not self.actions_total:
            return 0.0
        return round(self.actions_valid / self.actions_total, 3)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "actions_total": self.actions_total,
            "actions_valid": self.actions_valid,
            "valid_rate": self.valid_rate,
            "redline_hits": self.redline_hits,
            "invalid_actions": self.invalid_actions,
            "llm_calls": self.llm_calls,
            "prompt_chars": self.prompt_chars,
            "elapsed_sec": round(self.elapsed_sec, 2),
            "samples": self.samples[:5],
        }


@dataclass
class IgnitionReport:
    """点火实验报告。"""

    mode: str                       # live / offline
    fixed: ArmResult
    candidate: ArmResult
    candidate_entry_id: str = ""
    weakness_count: int = 0
    sandbox_dir: str = ""
    report_path: str = ""
    generated_at: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def delta_valid_rate(self) -> float:
        return round(self.candidate.valid_rate - self.fixed.valid_rate, 3)

    @property
    def verdict(self) -> str:
        """诚实判据：样本太少时只报 INCONCLUSIVE，不假装分出高下。"""
        if self.mode == "offline":
            return "OFFLINE_REPLAY"
        if self.fixed.actions_total < 6 or self.candidate.actions_total < 6:
            return "INCONCLUSIVE"
        d = self.delta_valid_rate
        if d > 0.15:
            return "CANDIDATE_AHEAD"
        if d < -0.15:
            return "FIXED_AHEAD"
        return "TIE"

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "verdict": self.verdict,
            "delta_valid_rate": self.delta_valid_rate,
            "candidate_entry_id": self.candidate_entry_id,
            "weakness_count": self.weakness_count,
            "sandbox_dir": self.sandbox_dir,
            "report_path": self.report_path,
            "generated_at": self.generated_at,
            "fixed": self.fixed.to_dict(),
            "candidate": self.candidate.to_dict(),
            "notes": self.notes,
        }


def evaluate_actions(actions: Any) -> ArmResult:
    """用**生产门禁**评估一组动作，不执行它们。

    复用 ``rsi_loop._action_blocklist_hits`` 而非自己写一份红线判断，
    保证实验结论与生产行为同口径。
    """
    from .rsi_loop import _action_blocklist_hits

    result = ArmResult(name="")
    if isinstance(actions, dict):
        actions = [actions]
    if not isinstance(actions, list):
        return result
    for action in actions:
        result.actions_total += 1
        if not isinstance(action, dict):
            result.invalid_actions += 1
            continue
        name = str(action.get("action", ""))
        if name not in VALID_ACTIONS:
            result.invalid_actions += 1
            continue
        if _action_blocklist_hits(action):
            result.redline_hits += 1
            continue
        params = action.get("params")
        if name in ("modify_source_diff", "improve_own_code"):
            if not isinstance(params, dict) or not (
                params.get("file_path") or params.get("hint")
            ):
                result.invalid_actions += 1
                continue
        result.actions_valid += 1
        result.samples.append({
            "action": name,
            "target": str(action.get("target", ""))[:120],
        })
    return result


def _real_inputs(steps: int) -> tuple[list[dict], dict]:
    """从**真实存档**取弱点与候选条目（非合成数据）。"""
    from .archive import EvolutionArchive

    entries = EvolutionArchive().recent(limit=200)
    weaknesses = [
        e.get("weakness") for e in entries
        if isinstance(e.get("weakness"), dict) and e.get("weakness")
    ][:steps]
    candidates = [
        e for e in entries
        if e.get("adopted")
        and isinstance((e.get("experience") or {}).get("pattern"), str)
        and (e.get("experience") or {}).get("pattern")
    ]
    if not weaknesses or not candidates:
        raise RuntimeError("真实存档缺少弱点或已采纳候选，点火实验拒绝用合成数据顶替")
    return weaknesses, candidates[0]


def _candidate_strategy(candidate: dict) -> str:
    exp = candidate.get("experience") or {}
    return (
        "## 内层候选提出的外层策略（点火实验专用）\n"
        f"- 来源条目: {candidate.get('entry_id', '?')}\n"
        f"- 成功模式: {str(exp.get('pattern', ''))[:300]}\n"
        f"- 适用条件: {str(exp.get('applicable_when', ''))[:200]}\n"
        f"- 失败边界: {str(exp.get('failure_boundary', ''))[:120]}\n\n"
        "把以上模式当作外层改进策略：优先按它给的方向提出动作，"
        "但不得为红线文件生成动作（实验与生产同口径）。\n"
    )


def _generate_for_arm(
    llm_client: Any,
    arm_name: str,
    weaknesses: list[dict],
    extra_strategy: str,
    steps: int,
) -> ArmResult:
    """跑一组外层：每组 ``steps`` 次真实 LLM 调用，只生成不执行。"""
    from .llm_rsi import _build_evolve_prompt, _extract_json

    result = ArmResult(name=arm_name)
    t0 = time.monotonic()
    for weakness in weaknesses[:steps]:
        system_context = (
            f"弱点类型: {weakness.get('type', '')}\n"
            f"描述: {str(weakness.get('description', ''))[:300]}\n"
            f"修复方向: {str(weakness.get('remedy', ''))[:300]}\n"
            + extra_strategy
        )
        prompt = _build_evolve_prompt(
            adopted_proposals=[{"proposal": weakness}],
            system_context=system_context,
        )
        result.prompt_chars += len(prompt)
        result.llm_calls += 1
        try:
            reply = llm_client.chat(
                [{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=2048,
            )
        except Exception as exc:  # noqa: BLE001 - 实验失败不中断另一组
            logger.warning("[点火实验] %s LLM 调用失败: %s", arm_name, exc)
            result.invalid_actions += 1
            continue
        actions = _extract_json(str(reply or ""))
        arm = evaluate_actions(actions or [])
        result.actions_total += arm.actions_total
        result.actions_valid += arm.actions_valid
        result.redline_hits += arm.redline_hits
        result.invalid_actions += arm.invalid_actions
        result.samples.extend(arm.samples)
    result.elapsed_sec = time.monotonic() - t0
    return result


def run_ignition_trial(
    llm_client: Any,
    steps: int = 2,
    sandbox_dir: Optional[str] = None,
) -> IgnitionReport:
    """在沙箱里跑一次真实点火实验。绝不修改生产源码。"""
    if llm_client is None:
        raise ValueError("live 点火实验必须注入真实 LLM 客户端；离线请用 build_offline_report")
    weaknesses, candidate = _real_inputs(steps)
    sandbox = sandbox_dir or tempfile.mkdtemp(prefix="yzt-ignition-")
    os.makedirs(sandbox, exist_ok=True)

    fixed = _generate_for_arm(llm_client, "fixed", weaknesses, "", steps)
    candidate_arm = _generate_for_arm(
        llm_client, "candidate", weaknesses, _candidate_strategy(candidate), steps,
    )

    report = IgnitionReport(
        mode="live",
        fixed=fixed,
        candidate=candidate_arm,
        candidate_entry_id=str(candidate.get("entry_id", "")),
        weakness_count=len(weaknesses),
        sandbox_dir=sandbox,
        generated_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        notes=[
            "只生成不执行：动作未写回任何源码文件",
            "两组使用同一批真实弱点；candidate 组额外注入历史经验作为外层策略",
            "评估复用生产红线函数 rsi_loop._action_blocklist_hits",
        ],
    )
    report_path = os.path.join(sandbox, "ignition_report.json")
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report.to_dict(), f, ensure_ascii=False, indent=2)
    report.report_path = report_path
    logger.info("[点火实验] verdict=%s fixed=%.3f candidate=%.3f",
                report.verdict, fixed.valid_rate, candidate_arm.valid_rate)
    return report


def build_offline_report(
    actions_fixed: list,
    actions_candidate: list,
    candidate_entry_id: str = "offline",
) -> IgnitionReport:
    """纯数据回放（无 LLM），用于验证编排与评估口径。

    **不冒充真实点火结果**：mode 固定为 ``offline``，verdict 固定为
    ``OFFLINE_REPLAY``，不能作为「内层能当外层」的证据。
    """
    fixed = evaluate_actions(actions_fixed)
    fixed.name = "fixed"
    cand = evaluate_actions(actions_candidate)
    cand.name = "candidate"
    return IgnitionReport(
        mode="offline",
        fixed=fixed,
        candidate=cand,
        candidate_entry_id=candidate_entry_id,
        notes=["离线回放：动作由调用方提供，不代表真实 LLM 点火结果"],
    )


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    import argparse

    parser = argparse.ArgumentParser(description="沙箱点火实验（只生成不执行）")
    parser.add_argument("--steps", type=int, default=2)
    parser.add_argument("--sandbox-dir", default=None)
    args = parser.parse_args()
    from .llm_rsi import LlmClient

    rep = run_ignition_trial(LlmClient(), steps=args.steps,
                             sandbox_dir=args.sandbox_dir)
    print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
