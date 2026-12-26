# -*- coding: utf-8 -*-
"""团队协同四零件集成测试。

运行：``python -m pytest src/yanzhiti/agents/team/tests/test_collab.py``
或     ``python src/yanzhiti/agents/team/tests/test_collab.py``

覆盖：原子认领（含并发）/ freshness gate / 成本账本 / per-role 归因不连坐 /
依赖 DAG / 共享 playbook。
"""

from __future__ import annotations

import os
import tempfile
import threading
import sys

import pytest

# 让本测试在 pytest 之外也能直接跑
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))

from yanzhiti.agents.team import (  # noqa: E402
    TeamCollab,
    StaleWriteError,
    PLAYBOOK_THRESHOLD,
)


@pytest.fixture()
def collab():
    os.environ["YANZHITI_TEAM_COLLAB_ENABLED"] = "1"
    os.environ["YANZHITI_TEAM_DB_DIR"] = tempfile.mkdtemp()
    # 重置单例，保证每个用例独立库
    import yanzhiti.agents.team.store as store_mod

    store_mod._store = None
    yield TeamCollab("test-team")
    store_mod.get_store().close()


# ----------------------------------------------------------------- 认领


def test_claim_is_mutually_exclusive(collab: TeamCollab):
    tid = collab.create_task("争抢任务")
    assert collab.claim_next("a") is not None
    assert collab.claim_next("b") is None
    assert collab.complete(tid, "a", "done")


def test_claim_concurrent_only_one_wins(collab: TeamCollab):
    collab.create_task("hot-task")
    winners: list[str] = []
    lock = threading.Lock()

    def worker(name: str):
        t = collab.claim_next(name)
        if t:
            with lock:
                winners.append(name)

    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(32)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(winners) == 1, f"期望恰好 1 个胜出，得到 {winners}"


def test_fail_releases_task_for_retry(collab: TeamCollab):
    tid = collab.create_task("易错任务")
    assert collab.claim_next("a") is not None
    assert collab.fail(tid, "a", "崩了")
    # 失败退回 pending，他人可重试
    assert collab.claim_next("b") is not None
    assert collab.complete(tid, "b", "修好了")


def test_dependency_dag_blocks_unmet(collab: TeamCollab):
    parent = collab.create_task("父任务")
    child = collab.create_task("子任务", depends_on=[parent])
    # 父未完成，子不可运行
    assert [t["id"] for t in collab.runnable()] == [parent]
    collab.claim_next("a")
    collab.complete(parent, "a", "done")
    assert [t["id"] for t in collab.runnable()] == [child]


# ----------------------------------------------------------------- freshness


def test_freshness_gate_blocks_stale_reply(collab: TeamCollab):
    collab.post("alice", "初步判断")
    seen = collab.cursor("bob")
    collab.post("alice", "更正：结论相反")  # bob 还没读
    with pytest.raises(StaleWriteError):
        collab.post("bob", "基于旧判断的回复", seen_seq=seen)


def test_freshness_retry_after_catch_up(collab: TeamCollab):
    collab.post("alice", "一")
    seen = collab.cursor("bob")
    collab.post("alice", "二")
    try:
        collab.post("bob", "旧回复", seen_seq=seen)
    except StaleWriteError as e:
        collab.mark_seen("bob")  # 读到最新
        m = collab.post("bob", "新回复")  # 不带 seen_seq，直接发
        assert m["content"] == "新回复"


# ----------------------------------------------------------------- 成本


def test_cost_ledger_accumulates(collab: TeamCollab):
    assert collab.record("a", "qwen-max", tokens_in=1000, tokens_out=500) > 0
    assert collab.record("b", "deepseek-chat", tokens_in=2000, tokens_out=800) > 0
    cost = collab.cost()
    assert cost["calls"] == 2
    assert cost["cost"] > 0
    # 按成员维度可定位烧钱者
    by_member = {b["member_id"]: b["cost"] for b in collab.breakdown()}
    assert set(by_member) == {"a", "b"}


def test_budget_circuit_breaker(collab: TeamCollab):
    collab.record("a", "claude-opus-4", tokens_in=10_000_000, tokens_out=5_000_000)
    from yanzhiti.agents.team import BudgetExceeded

    with pytest.raises(BudgetExceeded):
        collab.check_budget(limit=0.01)


# ----------------------------------------------------------------- 归因


def test_attribution_targets_only_relevant_member(collab: TeamCollab):
    task = collab.create_task("方案设计")
    collab.contribute(task, "planner", weight=0.7)
    collab.contribute(task, "coder", weight=0.3)

    # 注入语义归因器：反馈（"规划严重遗漏需求"）明确只指向 planner
    results = collab.attribute(
        "规划严重遗漏需求",
        -0.8,
        task_id=task,
        attributer=lambda feedback, members: {"planner": 1.0},
    )
    affected = {r.member_id for r in results}
    assert affected == {"planner"}, f"被归因成员应为 planner，得到 {affected}"

    planner = next(p for p in collab.profiles() if p.member_id == "planner")
    assert planner.mean_score < 0, "planner 均分应为负"
    # 无辜的 coder 没有任何归因记录 —— 不出现在画像里，即"不被连坐"
    member_ids = {p.member_id for p in collab.profiles()}
    assert "coder" not in member_ids, "无辜的 coder 不应被连坐"


def test_attribution_fallback_proportional(collab: TeamCollab):
    task = collab.create_task("实现")
    collab.contribute(task, "x", weight=1)
    collab.contribute(task, "y", weight=3)
    results = collab.attribute("总体一般", -0.4, task_id=task)
    by = {r.member_id: r.score for r in results}
    # y 权重 3 倍于 x，承担的分值也应约 3 倍
    assert abs(by["y"] / by["x"] - 3.0) < 0.01


def test_playbook_promotes_repeated_lessons(collab: TeamCollab):
    import yanzhiti.agents.team.attribution as A

    lesson = "涉及金额时必须二次校验单位（元/万元）"
    promoted = None
    for _ in range(PLAYBOOK_THRESHOLD):
        pid = A.promote_playbook("test-team", lesson)
        promoted = pid or promoted
    assert promoted is not None, "达到阈值应提升为 playbook"
    books = collab.playbooks()
    assert any(b["content"] == lesson for b in books)
    # 新成员可继承
    prompt = A.playbook_prompt("test-team")
    assert lesson in prompt


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
