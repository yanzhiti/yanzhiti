# -*- coding: utf-8 -*-
"""Tests for the pipeline runner（pm-skills 移植：P0 编排 + P1 评审闭环）."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio
import json

import pytest

from yanzhiti.agents.skills.pipeline_runner import (
    extract_json_block,
    get_pipeline,
    get_run,
    list_pipelines,
    render_template,
    run_pipeline,
    set_completer,
)


@pytest.fixture(autouse=True)
def _reset_completer():
    set_completer(None)
    yield
    set_completer(None)


class FakeCompleter:
    """按 system 提示类型脚本化应答，并记录全部调用。"""

    def __init__(self, review_verdicts=None, ledger_items=None):
        self.calls: list[tuple[str, str]] = []
        self.review_verdicts = list(review_verdicts or [])
        self.ledger_items = ledger_items or [
            {"type": "insight", "content": "目标用户日均过图 200 张"},
            {"type": "decision", "content": "MVP 只做照片，不含视频 [D1]"},
        ]

    async def __call__(self, system: str, user: str) -> str:
        self.calls.append((system[:40], user))
        if "交接员" in system:
            return "摘要：本阶段结论已压缩。"
        if "JSON 数组" in system and "登记" not in system:
            return json.dumps(self.ledger_items, ensure_ascii=False)
        if "Review Board" in system or "评审会" in system:
            if self.review_verdicts:
                verdict = self.review_verdicts.pop(0)
                return json.dumps(verdict, ensure_ascii=False)
            return json.dumps({"verdict": "pass"})
        # 阶段产物 / 登记册提取等其余调用
        return f"# 产出\n针对以下输入的正文：{user[:80]}"


def test_list_and_get_builtin_pipeline():
    assert "product-delivery" in list_pipelines()
    spec = get_pipeline("product-delivery")
    ids = [s["id"] for s in spec["stages"]]
    assert ids == ["survey", "competitor", "prd", "tracking"]
    prd = spec["stages"][2]
    assert prd["review"]["roles"]
    assert prd["review"]["max_revisions"] >= 1


def test_extract_json_block_variants():
    assert extract_json_block('{"a": 1}') == {"a": 1}
    assert extract_json_block('```json\n[1, 2]\n```') == [1, 2]
    assert extract_json_block('前言 {"verdict": "pass"} 后记') == {
        "verdict": "pass",
    }
    assert extract_json_block("no json here") is None
    assert extract_json_block('{"s": "含}花括号"}') == {"s": "含}花括号"}


def test_render_template_tolerates_braces():
    out = render_template(
        "目标 {goal}，JSON 示例 {\"k\": 1}",
        {"goal": "相册清理"},
    )
    assert out == '目标 相册清理，JSON 示例 {"k": 1}'


def test_structural_mode_runs_end_to_end(data_root):
    result = asyncio.run(
        run_pipeline("product-delivery", {"goal": "iOS 相册清理 App"}),
    )
    assert set(result["stages"].values()) == {"done"}
    assert len(result["ledger"]) == 0  # 无 completer 不提取
    report = open(result["report"], encoding="utf-8").read()
    assert "决策登记册" in report


def test_full_flow_with_review_reject_then_pass(data_root):
    fake = FakeCompleter(
        review_verdicts=[
            {
                "verdict": "fail",
                "blockers": ["[研发] deleteAssets 原子性与逐张上报冲突"],
                "majors": [],
                "suggestions": [],
                "role_notes": {},
            },
            {"verdict": "pass", "blockers": [], "majors": [], "suggestions": []},
        ],
    )
    set_completer(fake)
    events: list[dict] = []
    result = asyncio.run(
        run_pipeline(
            "product-delivery",
            {"goal": "iOS 相册清理 App"},
            on_stage=events.append,
        ),
    )

    # 全部阶段完成；PRD 经历 fail→修订→pass 两轮评审
    assert result["stages"] == {
        "survey": "done",
        "competitor": "done",
        "prd": "done",
        "tracking": "done",
    }
    prd_event = next(
        e
        for e in events
        if e.get("event") == "stage_done" and e["stage_id"] == "prd"
    )
    assert [r["verdict"] for r in prd_event["rounds"]] == ["fail", "pass"]

    # 阻断项已注册并在复评通过后标记解决
    blockers = result["blockers"]
    assert len(blockers) == 1
    (entry,) = blockers.values()
    assert entry["text"].startswith("[研发]")
    assert entry["resolved_in"] == "prd"

    # 修订轮的 producer prompt 携带阻断项编号
    produce_calls = [u for s, u in fake.calls if "阶段任务" in u]
    assert any("[R1]" in u for u in produce_calls)

    # 落盘工件 + 登记册 + 断点状态
    survey_artifact = next(
        e["artifact"]
        for e in events
        if e.get("event") == "stage_done" and e["stage_id"] == "survey"
    )
    text = open(survey_artifact, encoding="utf-8").read()
    assert "# 产出" in text
    types = {e["type"] for e in result["ledger"]}
    assert types <= {"insight", "decision", "risk", "requirement"}
    state = json.loads(
        open(result["dir"] + "/state.json", encoding="utf-8").read(),
    )
    assert state["stages"]["prd"]["rounds"][0]["verdict"] == "fail"
    assert "决策登记册" in open(result["report"], encoding="utf-8").read()
    assert "[R1]（prd）已解决" in open(
        result["report"], encoding="utf-8",
    ).read()


def test_persistent_review_fail_marks_unresolved(data_root):
    def _fail_verdict():
        return {
            "verdict": "fail",
            "blockers": ["范围未定义"],
            "majors": [],
            "suggestions": [],
            "role_notes": {},
        }

    set_completer(FakeCompleter(review_verdicts=[_fail_verdict(), _fail_verdict()]))
    asyncio.run(run_pipeline("product-delivery", {"goal": "g"}))

    runs = list((data_root / "pipeline_runs").iterdir())
    assert len(runs) == 1
    state = json.loads(
        (runs[0] / "state.json").read_text(encoding="utf-8"),
    )
    assert state["stages"]["prd"]["status"] == "done_with_review_fail"
    # 两轮评审各注册一个阻断项，均未解决
    blockers = list(state["blockers"].values())
    assert [b["id"] for b in blockers] == ["R1", "R2"]
    assert all(not b["resolved_in"] for b in blockers)

    run_state = get_run(runs[0].name)
    assert run_state["pipeline_slug"] == "product-delivery"


def test_checkpoint_resume_skips_done_stages(data_root):
    asyncio.run(run_pipeline("product-delivery", {"goal": "g"}, run_id="r1"))
    # 二次执行同 run_id：全部阶段已完成 → 直接结算且不新增工件
    before = sorted(
        p.name for p in (data_root / "pipeline_runs" / "r1" / "artifacts").iterdir()
    )
    result = asyncio.run(
        run_pipeline("product-delivery", {"goal": "g"}, run_id="r1"),
    )
    after = sorted(
        p.name for p in (data_root / "pipeline_runs" / "r1" / "artifacts").iterdir()
    )
    assert before == after
    assert result["status"] in ("passed", "failed")
