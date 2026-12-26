# -*- coding: utf-8 -*-
"""Phase3b A2A协议 TDD — 对齐A2A v1.0七态 + AAP JWT + agent:// URI."""
import time

import pytest

from yanzhiti.agents.decision_bus.a2a import (
    A2ARouter,
    A2ATask,
    A2ATaskState,
    AAPClaims,
)


# ── A2ATaskState ──────────────────────────────────────────────────
class TestA2ATaskState:
    """A2A v1.0 七态模型."""

    def test_seven_states_exist(self):
        """必须有7个状态."""
        assert len(A2ATaskState) == 7

    def test_state_values(self):
        """状态值必须是标准小写字符串."""
        assert A2ATaskState.SUBMITTED.value == "submitted"
        assert A2ATaskState.WORKING.value == "working"
        assert A2ATaskState.INPUT_REQUIRED.value == "input-required"
        assert A2ATaskState.COMPLETED.value == "completed"
        assert A2ATaskState.FAILED.value == "failed"
        assert A2ATaskState.CANCELED.value == "canceled"
        assert A2ATaskState.REJECTED.value == "rejected"

    def test_is_str_enum(self):
        """A2ATaskState必须继承str."""
        assert isinstance(A2ATaskState.SUBMITTED, str)


# ── AAPClaims ─────────────────────────────────────────────────────
class TestAAPClaims:
    """AAP (Agent Authorization Profile) 5个JWT声明."""

    def test_default_values(self):
        """默认值：空字符串+空列表."""
        claims = AAPClaims()
        assert claims.agent == ""
        assert claims.capabilities == []
        assert claims.task == ""
        assert claims.delegation == []
        assert claims.oversight == ""

    def test_custom_values(self):
        """自定义值."""
        claims = AAPClaims(
            agent="agent-1",
            capabilities=["read", "write"],
            task="analyze",
            delegation=["agent-0"],
            oversight="strict",
        )
        assert claims.agent == "agent-1"
        assert claims.capabilities == ["read", "write"]
        assert claims.task == "analyze"
        assert claims.delegation == ["agent-0"]
        assert claims.oversight == "strict"

    def test_to_dict(self):
        """to_dict返回5个字段."""
        claims = AAPClaims(agent="a1", capabilities=["c1"])
        d = claims.to_dict()
        assert set(d.keys()) == {"agent", "capabilities", "task", "delegation", "oversight"}
        assert d["agent"] == "a1"
        assert d["capabilities"] == ["c1"]

    def test_to_jwt_payload(self):
        """to_jwt_payload必须包含iss/cap/task/del/ovs/iat."""
        claims = AAPClaims(agent="a1", capabilities=["c1"], task="t1")
        payload = claims.to_jwt_payload()
        assert payload["iss"] == "a1"
        assert payload["cap"] == ["c1"]
        assert payload["task"] == "t1"
        assert "iat" in payload
        assert isinstance(payload["iat"], int)

    def test_capabilities_independent(self):
        """两个AAPClaims的capabilities列表必须独立."""
        c1 = AAPClaims(capabilities=["x"])
        c2 = AAPClaims()
        c2.capabilities.append("y")
        assert "y" not in c1.capabilities


# ── A2ATask ───────────────────────────────────────────────────────
class TestA2ATask:
    """A2A任务 — 对齐A2A v1.0规范."""

    def test_default_construction(self):
        """默认构造：SUBMITTED状态."""
        task = A2ATask(task_id="t1", agent_id="a1")
        assert task.task_id == "t1"
        assert task.agent_id == "a1"
        assert task.state == A2ATaskState.SUBMITTED
        assert task.description == ""
        assert task.input_data is None
        assert task.output_data is None
        assert task.error == ""
        assert task.aap_claims is None
        assert task.artifacts == []

    def test_custom_construction(self):
        """自定义构造."""
        claims = AAPClaims(agent="a1")
        task = A2ATask(
            task_id="t2", agent_id="a2",
            state=A2ATaskState.WORKING,
            description="test task",
            input_data={"key": "val"},
            aap_claims=claims,
        )
        assert task.state == A2ATaskState.WORKING
        assert task.description == "test task"
        assert task.input_data == {"key": "val"}
        assert task.aap_claims is claims

    def test_add_artifact(self):
        """add_artifact登记中间产物."""
        task = A2ATask(task_id="t1", agent_id="a1")
        task.add_artifact("art-1", "result", "hello", mime_type="text/markdown", index=1)
        assert len(task.artifacts) == 1
        art = task.artifacts[0]
        assert art["artifactId"] == "art-1"
        assert art["name"] == "result"
        assert art["index"] == 1
        assert art["parts"][0]["text"] == "hello"
        assert art["mimeType"] == "text/markdown"

    def test_to_artifacts_payload(self):
        """to_artifacts_payload导出A2A约定格式."""
        task = A2ATask(task_id="t1", agent_id="a1")
        task.add_artifact("a1", "code", "print(1)")
        payload = task.to_artifacts_payload()
        assert payload["taskId"] == "t1"
        assert len(payload["artifacts"]) == 1

    def test_to_event_state_change(self):
        """to_event导出状态变更事件."""
        task = A2ATask(task_id="t1", agent_id="a1")
        event = task.to_event("status")
        assert event["taskId"] == "t1"
        assert event["state"] == "submitted"
        assert event["eventType"] == "status"
        assert "timestamp" in event

    def test_to_event_artifact(self):
        """to_event导出artifact事件包含artifacts字段."""
        task = A2ATask(task_id="t1", agent_id="a1")
        task.add_artifact("a1", "code", "x")
        event = task.to_event("artifact")
        assert "artifacts" in event
        assert len(event["artifacts"]) == 1

    def test_transition_valid(self):
        """有效状态转换：SUBMITTED→WORKING."""
        task = A2ATask(task_id="t1", agent_id="a1")
        assert task.state == A2ATaskState.SUBMITTED
        task.transition(A2ATaskState.WORKING)
        assert task.state == A2ATaskState.WORKING

    def test_transition_invalid(self):
        """无效状态转换：SUBMITTED→COMPLETED应被拒绝."""
        task = A2ATask(task_id="t1", agent_id="a1")
        task.transition(A2ATaskState.COMPLETED)
        assert task.state == A2ATaskState.SUBMITTED  # 未变

    def test_transition_terminal_state(self):
        """终态不可转换：COMPLETED→WORKING应被拒绝."""
        task = A2ATask(task_id="t1", agent_id="a1", state=A2ATaskState.COMPLETED)
        task.transition(A2ATaskState.WORKING)
        assert task.state == A2ATaskState.COMPLETED  # 终态不变

    def test_transition_updates_timestamp(self):
        """状态转换更新updated_at."""
        task = A2ATask(task_id="t1", agent_id="a1")
        old_ts = task.updated_at
        time.sleep(0.01)
        task.transition(A2ATaskState.WORKING)
        assert task.updated_at >= old_ts

    def test_to_agent_uri(self):
        """生成agent:// URI."""
        task = A2ATask(task_id="t1", agent_id="agent-x")
        uri = task.to_agent_uri("host1")
        assert uri.startswith("agent://host1/agent-x")
        assert "task=t1" in uri

    def test_to_agent_uri_default_host(self):
        """默认host为localhost."""
        task = A2ATask(task_id="t1", agent_id="a1")
        uri = task.to_agent_uri()
        assert uri.startswith("agent://localhost/a1")

    def test_working_to_input_required(self):
        """WORKING→INPUT_REQUIRED有效."""
        task = A2ATask(task_id="t1", agent_id="a1", state=A2ATaskState.WORKING)
        task.transition(A2ATaskState.INPUT_REQUIRED)
        assert task.state == A2ATaskState.INPUT_REQUIRED

    def test_input_required_to_working(self):
        """INPUT_REQUIRED→WORKING有效."""
        task = A2ATask(task_id="t1", agent_id="a1", state=A2ATaskState.INPUT_REQUIRED)
        task.transition(A2ATaskState.WORKING)
        assert task.state == A2ATaskState.WORKING


# ── A2ARouter ─────────────────────────────────────────────────────
class TestA2ARouter:
    """A2A路由器 — Agent Gateway ID解析 + agent:// URI."""

    def test_register_agent(self):
        """注册Agent Card."""
        router = A2ARouter()
        router.register_agent("agent-1", {"name": "TestAgent", "version": "1.0"})
        stats = router.get_stats()
        assert stats["registered_agents"] == 1

    def test_resolve_uri_valid(self):
        """解析有效agent:// URI."""
        router = A2ARouter()
        router.register_agent("my-agent", {"name": "MyAgent"})
        card = router.resolve_uri("agent://host/my-agent?task=t1")
        assert card is not None
        assert card["name"] == "MyAgent"

    def test_resolve_uri_invalid_scheme(self):
        """非agent:// URI返回None."""
        router = A2ARouter()
        result = router.resolve_uri("https://host/agent-1")
        assert result is None

    def test_resolve_uri_unknown_agent(self):
        """未知Agent返回None."""
        router = A2ARouter()
        result = router.resolve_uri("agent://host/unknown")
        assert result is None

    def test_resolve_uri_malformed(self):
        """格式错误的URI返回None."""
        router = A2ARouter()
        result = router.resolve_uri("agent://hostonly")
        assert result is None

    def test_create_task(self):
        """创建A2A任务."""
        router = A2ARouter()
        task = router.create_task("agent-1", "do something")
        assert task.task_id  # 非空
        assert task.agent_id == "agent-1"
        assert task.description == "do something"
        assert task.state == A2ATaskState.SUBMITTED

    def test_create_task_with_claims(self):
        """创建带AAP声明的任务."""
        router = A2ARouter()
        claims = AAPClaims(agent="a1", capabilities=["read"])
        task = router.create_task("agent-1", "task", aap_claims=claims)
        assert task.aap_claims is claims

    def test_get_task(self):
        """获取已创建的任务."""
        router = A2ARouter()
        task = router.create_task("agent-1", "test")
        retrieved = router.get_task(task.task_id)
        assert retrieved is task

    def test_get_task_not_found(self):
        """获取不存在的任务返回None."""
        router = A2ARouter()
        assert router.get_task("nonexistent") is None

    def test_get_stats_empty(self):
        """空路由器统计."""
        router = A2ARouter()
        stats = router.get_stats()
        assert stats["registered_agents"] == 0
        assert stats["total_tasks"] == 0
        assert stats["task_states"] == {}

    def test_get_stats_with_tasks(self):
        """有任务时的统计."""
        router = A2ARouter()
        router.register_agent("a1", {"name": "A1"})
        t1 = router.create_task("a1", "task1")
        t2 = router.create_task("a1", "task2")
        t1.transition(A2ATaskState.WORKING)
        stats = router.get_stats()
        assert stats["registered_agents"] == 1
        assert stats["total_tasks"] == 2
        assert stats["task_states"]["working"] == 1
        assert stats["task_states"]["submitted"] == 1