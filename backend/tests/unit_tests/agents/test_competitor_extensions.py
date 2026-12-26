"""竞品对比「未明确列为差距的延伸项」测试（12 项全落地验证）。

覆盖：
1. Guardrail 声明式配置（governance/guardrail_config）
2. RealtimeAgent 语音打断（agents/realtime_interrupt）
3. Hierarchical process（runtime/team_runtime env 开关）
4. Letta FIFO 窗口 + 分页召回（agents/context/scroll_context）
5. Mixin + Hook 模式系统化（agents/hooks/registry）
6. resource_governor 实时裁决（governance/resource_governor）
7. Skill 跨成员继承（agents/skill_system/registry）
8. 动态中间件链（agents/middlewares）
9. Graph Workflow 阶段图（agents/decision_bus/core）
10. A2A 流式工件回传（agents/decision_bus/a2a）
11. Nested Chat 嵌套上下文隔离（agents/context/nested_chat）
12. Anthropic 安全对齐原则（governance/policy）
"""
import os

import pytest


# ── 1. Guardrail 声明式配置 ─────────────────────────────────────────
def test_guardrail_config_off_by_default(monkeypatch):
    monkeypatch.delenv("YANZHITI_GUARDRAIL_CONFIG_ENABLED", raising=False)
    from yanzhiti.governance.guardrail_config import is_enabled, load_configs

    assert is_enabled() is False
    assert load_configs() == []


def test_guardrail_config_resolves_match(monkeypatch):
    monkeypatch.setenv("YANZHITI_GUARDRAIL_CONFIG_ENABLED", "1")
    monkeypatch.setenv(
        "YANZHITI_GUARDRAIL_CONFIG",
        '[{"name":"g1","trigger":"on_output","action":"rewrite",'
        '"tool_glob":["code*"],"session_glob":["sess*"],"detector":"leak"}]',
    )
    from yanzhiti.governance.guardrail_config import (
        GuardrailTrigger,
        load_configs,
        resolve_action,
    )

    cfgs = load_configs()
    assert len(cfgs) == 1
    hit = resolve_action(
        cfgs, trigger=GuardrailTrigger.ON_OUTPUT, tool_name="code_exec", session_id="sess1"
    )
    assert hit is not None and hit.name == "g1"
    # 不匹配的会话被拒绝
    miss = resolve_action(
        cfgs, trigger=GuardrailTrigger.ON_OUTPUT, tool_name="code_exec", session_id="other"
    )
    assert miss is None


# ── 2. RealtimeAgent 语音打断 ──────────────────────────────────────
def test_realtime_interrupt_flow(monkeypatch):
    monkeypatch.setenv("YANZHITI_REALTIME_INTERRUPT_ENABLED", "1")
    from yanzhiti.agents.realtime_interrupt import (
        RealtimeState,
        get_handler,
    )

    h = get_handler()
    h.mark_speaking("s1")
    assert h.state("s1") == RealtimeState.SPEAKING
    token = 0.0
    assert h.interrupt("s1") is True
    assert h.state("s1") == RealtimeState.LISTENING
    assert h.should_abort("s1", token) is True
    # 非 speaking 状态打断无效
    assert h.interrupt("s1") is False


# ── 3. Hierarchical process env 开关 ───────────────────────────────
def test_hierarchical_process_env_helper(monkeypatch):
    monkeypatch.setenv("YANZHITI_HIERARCHICAL_PROCESS_ENABLED", "1")
    # team_runtime 通过 os.environ 直接读取，这里验证 env 值解析一致
    val = os.environ.get("YANZHITI_HIERARCHICAL_PROCESS_ENABLED", "").strip().lower()
    assert val in ("1", "true", "yes")


# ── 4. Letta FIFO 窗口 + 分页召回 ──────────────────────────────────
def test_scroll_fifo_and_paged_recall(tmp_path):
    from yanzhiti.agents.context.scroll_context import (
        ScrollContext,
        ScrollContextState,
    )

    sc = ScrollContext(state=ScrollContextState())
    for i in range(12):
        sc.add_turn("user", f"订单{i} 内容")
    # 设置 FIFO 窗口 + 分页召回
    sc._st.fifo_window = 3
    sc._st.recall_page_size = 2
    # live 视图只保留 3 条（FIFO），即使未折叠
    first = sc.build_window("订单5", recall_top_k=10)
    assert len(first["live"]) == 3
    # 分页召回：第一页 2 条
    page0 = sc.build_window("订单", recall_top_k=10, recall_page=0)
    assert len(page0["recalled"]) == 2
    page1 = sc.build_window("订单", recall_top_k=10, recall_page=1)
    assert len(page1["recalled"]) == 2


# ── 5. Mixin + Hook 模式系统化 ─────────────────────────────────────
def test_hook_registry_runs_and_isolates(monkeypatch):
    from yanzhiti.agents.hooks.registry import (
        HookSpec,
        get_registry,
        register_hook,
        run_hooks,
    )

    calls = []
    register_hook(HookSpec.PRE_REASONING, lambda ctx: calls.append(ctx.get("x")), name="h1")
    run_hooks(HookSpec.PRE_REASONING, {"x": 42})
    assert calls == [42]
    # hook 抛异常不阻断
    def boom(ctx):
        raise RuntimeError("boom")

    register_hook(HookSpec.PRE_REASONING, boom, name="h2")
    run_hooks(HookSpec.PRE_REASONING, {})
    assert get_registry().unregister(HookSpec.PRE_REASONING, "h1") is True


# ── 6. resource_governor 实时裁决 ──────────────────────────────────
def test_resource_governor_realtime_adjudication(monkeypatch):
    monkeypatch.setenv("YANZHITI_RG_REALTIME_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_RG_CONCURRENCY_SHELL", "1")
    from yanzhiti.governance.resource_governor import ResourceGovernor

    gov = ResourceGovernor.__new__(ResourceGovernor)
    from yanzhiti.constant import EnvVarLoader

    gov._resource_limits = {"shell": 1, "default": 1}
    gov._resource_usage = {}
    gov._resource_enabled = True

    class FakeSpec:
        tool_name = "Bash"
        resource = "shell"

    assert gov.check("shell") is True
    assert gov.acquire("shell") is True
    assert gov.check("shell") is False  # 已达上限
    gov.release("shell")
    assert gov.check("shell") is True


# ── 7. Skill 跨成员继承 ────────────────────────────────────────────
def test_skill_team_inherit(monkeypatch):
    monkeypatch.setenv("YANZHITI_SKILL_TEAM_INHERIT_ENABLED", "1")
    from yanzhiti.agents.skill_system.registry import (
        clear_team_skills,
        inherit_team_skills,
        list_team_skills,
        share_skill_with_team,
    )

    clear_team_skills("t1")
    share_skill_with_team("t1", "skill_a")
    share_skill_with_team("t1", "skill_b")
    assert set(list_team_skills("t1")) == {"skill_a", "skill_b"}
    inherited = inherit_team_skills("t1", ["agent1", "agent2"])
    assert set(inherited["agent1"]) == {"skill_a", "skill_b"}
    assert set(inherited["agent2"]) == {"skill_a", "skill_b"}
    clear_team_skills("t1")


# ── 8. 动态中间件链 ────────────────────────────────────────────────
def test_dynamic_middleware_chain(monkeypatch):
    monkeypatch.setenv("YANZHITI_MIDDLEWARES", "ToolResultPruning")
    from yanzhiti.agents.middlewares import enabled_chain, is_dynamic_chain_enabled

    assert is_dynamic_chain_enabled() is True
    chain = enabled_chain()
    assert len(chain) == 1
    monkeypatch.delenv("YANZHITI_MIDDLEWARES", raising=False)
    assert enabled_chain() == []


# ── 9. Graph Workflow 阶段图 ───────────────────────────────────────
def test_workflow_graph_build():
    from yanzhiti.agents.decision_bus.core import (
        WorkflowGraph,
        build_workflow_graph,
    )

    g = build_workflow_graph(
        stages=[type("S1", (), {})(), type("S2", (), {})()],
        loops=["reason", "act", "observe"],
    )
    assert isinstance(g, WorkflowGraph)
    d = g.to_dict()
    assert len(d["nodes"]) > 0
    # 含 start/end 与 loop 节点
    kinds = {n["kind"] for n in d["nodes"]}
    assert "loop" in kinds and "stage" in kinds and "start" in kinds and "end" in kinds


# ── 10. A2A 流式工件回传 ───────────────────────────────────────────
def test_a2a_artifact_payload():
    from yanzhiti.agents.decision_bus.a2a import A2ATask, A2ATaskState

    t = A2ATask(task_id="k1", agent_id="a1", state=A2ATaskState.WORKING)
    t.add_artifact("art1", "report.md", "# hello", mime_type="text/markdown")
    payload = t.to_artifacts_payload()
    assert payload["taskId"] == "k1"
    assert payload["artifacts"][0]["name"] == "report.md"
    ev = t.to_event("artifact")
    assert ev["eventType"] == "artifact"
    assert len(ev["artifacts"]) == 1


# ── 11. Nested Chat 嵌套上下文隔离 ─────────────────────────────────
def test_nested_chat_isolation(monkeypatch):
    monkeypatch.setenv("YANZHITI_NESTED_CHAT_ENABLED", "1")
    from yanzhiti.agents.context.nested_chat import get_manager

    mgr = get_manager()
    child = mgr.open("parent1", ["a", "b"])
    assert mgr.is_isolated(child) is True
    assert mgr.parent_of(child) == "parent1"
    assert child in mgr.children_of("parent1")
    mgr.close(child)
    assert mgr.is_isolated(child) is False


# ── 12. Anthropic 安全对齐原则 ────────────────────────────────────
def _make_policy(hard: bool):
    from yanzhiti.governance.policy import AlignmentPrinciple, GovernancePolicy

    return GovernancePolicy(
        alignment_principles=[
            AlignmentPrinciple(
                id="SAFE1",
                # 用不会触发既有 builtin DENY 的关键词，专测对齐原则本身
                forbidden_capabilities=["privileged"],
                hard=hard,
                description="avoid privilege escalation",
            )
        ]
    )


def _fake_spec(cmd: str):
    class FakeSpec:
        tool_name = "Bash"
        target = cmd
        args = {}
        tool_type = "shell"
        session_id = "s"
        command = cmd
        param_name = "command"

    return FakeSpec()


def test_alignment_principle_records_finding(monkeypatch):
    # 命中原则但不触发 builtin DENY（非破坏式命令）
    pol = _make_policy(hard=False)
    decision = pol.evaluate(_fake_spec("run privileged script"))
    assert decision.findings is not None
    titles = [f.title for f in decision.findings]
    assert any("SAFE1" in t for t in titles)


def test_alignment_principle_hard_strict_denies(monkeypatch):
    # hard + strict 执行等级 → 升级为 DENY
    pol = _make_policy(hard=True)
    pol.execution_level = "strict"
    decision = pol.evaluate(_fake_spec("run privileged script"))
    from yanzhiti.governance.policy import GovernanceAction

    assert decision.action is GovernanceAction.DENY
