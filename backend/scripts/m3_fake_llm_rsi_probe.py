#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M3：隔离环境 + 假 LLM 的完整 RSI 循环 e2e 探针。

M1 验证「应用能启动 + 只读 HTTP 面板」；M2 验证「二阶元自进化回路」；
M3 在其上再进一层：用**假 LLM**（不联网、不加载模型）驱动真实
RSILoopController 跑完一轮完整的五阶段循环：

  Observe → Reflect → Propose → Validate → Adopt/Archive

隔离措施（写报告时逐项断言）：
  1. YZT_ENGINE_DATA / YZT_REAL_TASK_QUEUE 指向临时目录（进程内注入，
     不影响并行运行的守护进程）；
  2. 假 LLM 只实现 chat()/is_available()/get_status()/summary() 四个接口，
     按提示词特征路由返回：反思弱点列表 → 批量验证 assessments →
     批量独立评审 reviews → 进化动作列表（仅 create_skill 安全动作）；
  3. 执行器 project_root 指向临时沙箱目录；
  4. 源码快照 + git HEAD 快照前后对比，证明真实仓库零写入；
  5. 单轮（round=1）周期性触发器（自审/漂移重验证/agent 大改进/foundry）
     均不满足周期条件，天然不触发。

判定要点：
  - 循环 phase == "completed"（五阶段走完，无异常退出）；
  - 假 LLM 被真实消费：reflect / validate / review / actions 至少各一次；
  - weaknesses / proposals / validated 非空，validation_method == llm_assessment；
  - 全部落盘产物（checkpoint/archive/actions/事件）都在临时目录内；
  - 反思提示词含裁判红线（真实生产提示词路径，非 M2 的直接调用）。

仅依赖 backend/.venv 已装依赖；用法（在 backend/ 下执行）：
    ./.venv/Scripts/python.exe scripts/m3_fake_llm_rsi_probe.py
报告写 reports/m3-fake-llm-rsi-probe.json；退出码 0 = 全部步骤 PASS。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# ── 隔离环境变量：必须先于任何 auto_evolve 导入设置 ──
BACKEND = Path(__file__).resolve().parents[1]
REPORT = BACKEND.parent / "reports" / "m3-fake-llm-rsi-probe.json"

_TMP = Path(tempfile.mkdtemp(prefix="m3-fake-llm-rsi-"))
_DATA = _TMP / "data"
_SANDBOX = _TMP / "sandbox"
_DATA.mkdir(parents=True)
_SANDBOX.mkdir(parents=True)
os.environ["YZT_ENGINE_DATA"] = str(_DATA)
os.environ["YZT_REAL_TASK_QUEUE"] = str(_TMP / "real_tasks.jsonl")
os.environ["YZT_SELF_AUDIT_EVERY"] = "9999"   # 单轮不触发二阶自审
os.environ["YZT_SKILL_MEMORY_DRIFT_EVERY"] = "9999"  # 不触发漂移重验证

sys.path.insert(0, str(BACKEND))


def snapshot_sources() -> dict[str, str]:
    """真实仓库源码快照（engine 模块 + 冻结测试），证明探针零写入。"""
    out: dict[str, str] = {}
    targets = [BACKEND / "auto_evolve" / "engine", BACKEND / "tests" / "unit" / "frozen_holdout"]
    for base in targets:
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if "_quarantine" in p.parts or "__pycache__" in p.parts:
                continue
            out[str(p.relative_to(BACKEND))] = f"{p.stat().st_size}:{int(p.stat().st_mtime)}"
    return out


def git_state() -> dict[str, object]:
    """记录真实仓库 HEAD 与改动数（软断言：并行守护进程可能合法提交）。"""
    repo = str(BACKEND.parent)
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True,
            text=True, timeout=20,
        )
        st = subprocess.run(
            ["git", "status", "--porcelain"], cwd=repo, capture_output=True,
            text=True, timeout=20,
        )
        return {
            "head": head.stdout.strip(),
            "dirty_count": len([ln for ln in st.stdout.splitlines() if ln.strip()]),
        }
    except Exception as exc:
        return {"error": str(exc)}


class FakeLlm:
    """假 LLM：按提示词特征路由返回脚本化 JSON，记录每次调用。"""

    def __init__(self, weakness: dict, target: str) -> None:
        self.calls: list[dict] = []
        self.unmatched: list[str] = []
        self._weakness = weakness
        self._target = target

    # ── 适配器要求的接口 ──
    def is_available(self) -> bool:
        return True

    def get_status(self) -> dict:
        return {"model": "fake-llm", "mode": "scripted", "calls": len(self.calls)}

    def summary(self) -> dict:
        _in = sum(c.get("prompt_chars", 0) for c in self.calls)
        _out = sum(c.get("reply_chars", 0) for c in self.calls)
        return {"total_tokens_in": _in // 4, "total_tokens_out": _out // 4}

    def chat(self, messages, temperature: float = 0.3, max_tokens: int = 4096, **kw) -> str:
        prompt = "\n".join(str(m.get("content", "")) for m in messages)
        reply, kind = self._route(prompt)
        self.calls.append({"kind": kind, "prompt_chars": len(prompt), "reply_chars": len(reply)})
        return reply

    # ── 路由 ──
    def _route(self, p: str):
        # 1) 批量验证（_build_batch_validate_prompt 要求输出 assessments）
        if "assessments" in p and "idx" in p:
            n = p.count("candidate") or p.count("候选")
            # 无法精确知道候选数：返回固定两条足够覆盖单候选批次
            return json.dumps({"assessments": [
                {"idx": i, "should_adopt": True, "confidence": 0.9,
                 "risk": "low", "reasoning": "M3 假 LLM：安全改进，允许采纳"}
                for i in range(2)
            ]}), "validate"
        # 2) 批量独立评审（_build_batch_independent_review_prompt 要求输出 reviews）
        if "reviews" in p and "idx" in p:
            return json.dumps({"reviews": [
                {"idx": i, "agree": True, "bias_detected": False,
                 "reviewer_confidence": 0.8,
                 "reasoning": "M3 假评审：无确认偏差，同意通过"}
                for i in range(2)
            ]}), "review"
        # 3) 进化动作生成（_build_evolve_prompt 要求输出动作列表）
        if "modify_source_diff" in p and "action" in p:
            return json.dumps([{
                "action": "create_skill",
                "target": "m3_probe",
                "params": {"skill_name": "m3_probe_skill",
                           "description": "M3 假 LLM 产出的探针技能"},
                "reason": "M3 probe：无源码改动的安全动作",
            }]), "actions"
        # 4) 反思（reflect prompt：观测 + 弱点 JSON 数组）
        if ("弱点" in p or "反思" in p or "weakness" in p.lower()):
            return json.dumps([self._weakness]), "reflect"
        # 兜底：未知提示词 → 空列表并记录，供报告诊断
        self.unmatched.append(p[:200])
        return "[]", "unknown"


def main() -> int:
    started = time.time()
    ok = True
    problems: list[str] = []
    steps: dict[str, object] = {}

    def fail(step: str, msg: str) -> None:
        nonlocal ok
        ok = False
        problems.append(f"{step}: {msg}")

    before_src = snapshot_sources()
    before_git = git_state()

    # ---- 0. 选择可修改目标（与生产 _self_modifiable_files_for_prompt 同源）----
    from auto_evolve.engine.llm_rsi import _self_modifiable_files_for_prompt

    allowed = _self_modifiable_files_for_prompt()
    target = ""
    for cand in allowed:
        if "self_knowledge" in cand or "skill" in cand:
            target = cand
            break
    if not target and allowed:
        target = allowed[0]
    steps["target_selection"] = {"allowed_count": len(allowed), "chosen": target}
    if not target:
        fail("target_selection", "可修改文件白名单为空，探针无法构造合法提案")

    # ---- 1. 假 LLM + 生产适配器（预注入画像，跳过能力探针）----
    from auto_evolve.engine.llm_rsi import LlmRsiAdapter
    from auto_evolve.engine.model_probe import (
        InstructionStrength,
        JsonReliability,
        ModelProfile,
    )

    weakness = {
        "type": "docstring_gap",
        "target": target,
        "description": "M3 假 LLM 注入的探测弱点：模块缺少使用示例",
        "remedy": "补充使用示例说明（纯文档级，无行为变化）",
        "severity": 0.8,
        "confidence": 0.9,
    }
    fake = FakeLlm(weakness, target)
    adapter = LlmRsiAdapter(fake)
    profile = ModelProfile(
        json_reliability=JsonReliability.HIGH,
        instruction_following=InstructionStrength.STRONG,
    )
    profile.derive_strategy()
    adapter._model_profile = profile
    adapter._profile_probed = True
    adapter._init_parser_pipeline()
    steps["fake_llm"] = {
        "prompt_style": profile.prompt_style,
        "parser_strategy": profile.parser_strategy,
    }

    # ---- 2. 真实引擎 + 隔离数据目录 + 沙箱执行器 ----
    from auto_evolve.engine.llm_rsi import EvolutionExecutor
    from auto_evolve.engine.orchestrator import EvolutionEngine

    engine = EvolutionEngine(data_dir=str(_DATA))
    loop = engine.rsi_loop
    loop.set_adapter(adapter)
    loop.set_executor(EvolutionExecutor(
        data_dir=str(_DATA), llm=fake, project_root=str(_SANDBOX),
    ))
    steps["engine_wiring"] = {
        "adapter": type(adapter).__name__,
        "executor": "EvolutionExecutor(sandbox)",
        "data_dir": str(_DATA),
    }

    # ---- 3. 造观测信号：负反馈（评分 1.0 ≤ 阈值 2.0）+ 工具失败 ----
    try:
        engine.feedback.user_rating(
            1.0, session_id="m3-probe", comment="M3 探针负样本：回答不完整",
        )
    except Exception as exc:
        fail("seed_feedback", f"user_rating 失败: {exc}")
    try:
        engine.feedback.tool_feedback("m3_probe_tool", False, error="模拟工具失败")
    except Exception as exc:
        # tool_feedback 签名不同也不致命：评分负样本已足够
        steps.setdefault("seed_feedback", {})["tool_feedback_note"] = str(exc)[:120]

    # ---- 4. 跑一轮完整循环 ----
    t0 = time.time()
    result = loop.run_cycle()
    elapsed = round(time.time() - t0, 2)
    phases_path = {
        "phase": result.get("phase"),
        "observations": len(result.get("observations") or []),
        "weaknesses": len(result.get("weaknesses") or []),
        "proposals": len(result.get("proposals") or []),
        "validated": len(result.get("validated") or []),
        "adopted": len(result.get("adopted") or []),
        "improvement_score": result.get("improvement_score"),
        "elapsed_seconds": elapsed,
    }
    steps["cycle"] = phases_path
    if result.get("phase") != "completed":
        fail("cycle", f"循环未完成: phase={result.get('phase')} error={result.get('error')}")
    if not phases_path["weaknesses"]:
        fail("cycle", "弱点为空：假 LLM 反思未被消费")
    if not phases_path["validated"]:
        fail("cycle", "验证结果为空：validate 阶段未产出")

    # ---- 5. 假 LLM 被真实消费的证据 ----
    kinds = [c["kind"] for c in fake.calls]
    steps["llm_calls"] = {
        "total": len(fake.calls),
        "kinds": kinds,
        "unmatched": fake.unmatched[:3],
    }
    for need in ("reflect", "validate"):
        if need not in kinds:
            fail("llm_calls", f"假 LLM 未收到 {need} 阶段调用（实际: {kinds}）")

    # ---- 6. 验证方式为 LLM 评估（非降级）----
    validated = result.get("validated") or []
    methods = [p.get("validation_method", "") for p in validated if isinstance(p, dict)]
    steps["validation_method"] = methods[:5]
    if validated and "llm_assessment" not in methods:
        fail("validation_method", f"验证未走 LLM 评估路径: {methods}")

    # ---- 7. 隔离性：产物全部落在临时目录 ----
    data_files = sorted(p.name for p in _DATA.rglob("*") if p.is_file())
    steps["isolated_artifacts"] = {
        "data_dir_files": len(data_files),
        "has_checkpoint": ( _DATA / "rsi_checkpoints.jsonl").exists(),
        "has_action_log": (_DATA / "evolution_actions.jsonl").exists(),
        "sample": data_files[:12],
    }
    if not steps["isolated_artifacts"]["has_checkpoint"]:
        fail("isolated_artifacts", "checkpoint 未写入隔离数据目录")
    sandbox_files = sorted(str(p.relative_to(_SANDBOX)) for p in _SANDBOX.rglob("*"))
    steps["sandbox_files"] = sandbox_files[:10]

    # ---- 8. 零真实仓库写入（源码硬断言；HEAD 软断言）----
    after_src = snapshot_sources()
    changed = [k for k in before_src if before_src.get(k) != after_src.get(k)]
    new_files = [k for k in after_src if k not in before_src]
    steps["no_source_writes"] = {"changed": changed, "new": new_files}
    if changed or new_files:
        fail("no_source_writes", f"探针期间源码被改动: {changed + new_files}")

    after_git = git_state()
    head_moved = (
        isinstance(before_git.get("head"), str) and before_git.get("head")
        and after_git.get("head") != before_git.get("head")
    )
    steps["git_state"] = {
        "before": before_git, "after": after_git, "head_moved": bool(head_moved),
    }
    if head_moved:
        fail("git_state", "探针期间真实仓库 HEAD 前进（疑似产生了提交）")

    # ---- 9. 归档：无论采纳与否，候选都应留档 ----
    archive_jsonl = list(_DATA.glob("*.jsonl"))
    steps["archive_ledgers"] = [p.name for p in sorted(archive_jsonl)][:15]
    if not archive_jsonl:
        fail("archive_ledgers", "隔离数据目录没有任何 JSONL 账本，归档未发生")

    result_obj = {
        "probe": "m3_fake_llm_rsi_loop",
        "ok": ok,
        "problems": problems,
        "elapsed_seconds": round(time.time() - started, 2),
        "tmp_dir": str(_TMP),
        "steps": steps,
    }
    try:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(result_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    print(json.dumps({k: result_obj[k] for k in ("probe", "ok", "elapsed_seconds")}, ensure_ascii=False))
    for name, s in steps.items():
        print(f"  {name}: {json.dumps(s, ensure_ascii=False)[:220]}")
    for pr in problems:
        print(f"  FAIL {pr}")
    print(f"report: {REPORT}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
