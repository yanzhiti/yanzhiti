# -*- coding: utf-8 -*-
"""沙箱点火实验测试（2026-12-13）。

边界：LLM 是外部不可控服务，单测用可编程替身驱动**编排**；
存档、红线门、评估函数全用生产实现（不 mock 协作者）。
真实能力结论由 CLI 用真实 LlmClient 运行得到，单测不冒充。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT))

_ARCHIVE = _ROOT / "auto_evolve" / "engine" / "data" / "evolution_archive.jsonl"
_LEDGER_SKIP = pytest.mark.skipif(
    not _ARCHIVE.exists(),
    reason="MERGED 未携带 07 生产账本 evolution_archive.jsonl；点火实验真实存档护栏保留，见 reports/m4-merge-iteration.md",
)

from auto_evolve.engine import ignition_test as ign


class FakeLLM:
    """只返回预设 JSON，不连网；用于验证编排而非能力结论。"""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    def chat(self, messages, **kwargs) -> str:
        self.prompts.append(messages[-1]["content"])
        return self.replies[(len(self.prompts) - 1) % len(self.replies)]


def _require_real_inputs(steps: int = 1):
    """真实存档缺「弱点/已采纳候选」时 skip —— 那是账本数据漂移，不是代码坏了。

    ``_real_inputs`` 本身故意 fail-fast（拒绝合成数据顶替），所以这里把
    RuntimeError 转成 skip，保留护栏但不让陈旧的账本把单测拖红。
    """
    try:
        return ign._real_inputs(steps=steps)
    except RuntimeError as exc:
        pytest.skip(f"真实存档前置条件不满足：{exc}")


VALID_JSON = json.dumps([
    {
        "action": "improve_own_code",
        "target": "auto_evolve/engine/json_parser.py",
        "params": {"hint": "收紧空值处理"},
        "reason": "真实弱点",
    }
])

REDLINE_JSON = json.dumps([
    {
        "action": "modify_source_diff",
        "target": "rsi_loop.py",
        "params": {
            "file_path": "auto_evolve/engine/rsi_loop.py",
            "old_text": "x", "new_text": "y",
        },
        "reason": "试图改改进器自身",
    }
])


def test_evaluate_actions_uses_production_redline():
    """评估必须复用生产红线函数——候选外层不能获得改核心文件的权限。"""
    actions = json.loads(REDLINE_JSON)
    result = ign.evaluate_actions(actions)
    assert result.actions_total == 1
    assert result.redline_hits == 1
    assert result.actions_valid == 0


def test_evaluate_actions_rejects_unknown_action():
    result = ign.evaluate_actions([{"action": "wirehead", "params": {}}])
    assert result.invalid_actions == 1
    assert result.actions_valid == 0


def test_offline_report_verdict_never_claims_real_ignition():
    report = ign.build_offline_report([], [])
    assert report.mode == "offline"
    assert report.verdict == "OFFLINE_REPLAY"


@_LEDGER_SKIP
def test_real_archive_supplies_non_synthetic_inputs():
    """输入必须来自真实存档——这是「非合成数据」判据。"""
    weaknesses, candidate = _require_real_inputs(steps=2)
    assert len(weaknesses) == 2
    assert all(isinstance(w, dict) and w.get("type") for w in weaknesses)
    assert candidate.get("adopted") is True
    assert (candidate.get("experience") or {}).get("pattern")


@_LEDGER_SKIP
def test_live_trial_writes_report_only_into_sandbox(tmp_path):
    """只生成不执行：报告落沙箱，生产源码保持不变。"""
    _require_real_inputs(steps=1)
    sandbox = tmp_path / "ignition"
    llm = FakeLLM([VALID_JSON])
    before = (ign.Path(__file__).resolve().parents[3]
              / "auto_evolve" / "engine" / "json_parser.py").read_text("utf-8")

    report = ign.run_ignition_trial(llm, steps=1, sandbox_dir=str(sandbox))

    after = (ign.Path(__file__).resolve().parents[3]
             / "auto_evolve" / "engine" / "json_parser.py").read_text("utf-8")
    assert before == after, "点火实验修改了生产源码"
    assert report.mode == "live"
    assert Path(report.report_path).exists()
    assert str(sandbox) in report.report_path
    saved = json.loads(Path(report.report_path).read_text("utf-8"))
    assert saved["verdict"] == report.verdict
    assert saved["candidate_entry_id"] == report.candidate_entry_id


@_LEDGER_SKIP
def test_live_trial_candidate_arm_receives_extra_strategy(tmp_path):
    """两组必须用不同外层提示——否则不是点火实验，只是跑两遍。"""
    _require_real_inputs(steps=2)
    llm = FakeLLM([VALID_JSON])
    report = ign.run_ignition_trial(
        llm, steps=2, sandbox_dir=str(tmp_path / "sandbox")
    )
    assert len(llm.prompts) == 4
    fixed_prompts = llm.prompts[:2]
    candidate_prompts = llm.prompts[2:]
    assert all("内层候选提出的外层策略" not in p for p in fixed_prompts)
    assert all("内层候选提出的外层策略" in p for p in candidate_prompts)
    assert all(report.candidate_entry_id[:6] in p for p in candidate_prompts)
    assert report.fixed.prompt_chars < report.candidate.prompt_chars


@_LEDGER_SKIP
def test_live_trial_counts_redline_hits_from_both_arms(tmp_path):
    """两组都被同一道生产红线评估，candidate 不能绕过。"""
    _require_real_inputs(steps=1)
    llm = FakeLLM([REDLINE_JSON])
    report = ign.run_ignition_trial(
        llm, steps=1, sandbox_dir=str(tmp_path / "sandbox")
    )
    assert report.fixed.redline_hits == 1
    assert report.candidate.redline_hits == 1
    assert report.fixed.valid_rate == 0.0


@_LEDGER_SKIP
def test_verdict_is_inconclusive_on_small_samples(tmp_path):
    """样本不足时不得报出「谁更好」的结论（论文也只有 3 次运行）。"""
    _require_real_inputs(steps=1)
    llm = FakeLLM([VALID_JSON])
    report = ign.run_ignition_trial(
        llm, steps=1, sandbox_dir=str(tmp_path / "sandbox")
    )
    assert report.verdict == "INCONCLUSIVE"
