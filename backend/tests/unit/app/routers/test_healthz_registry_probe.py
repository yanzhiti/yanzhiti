# -*- coding: utf-8 -*-
"""防回退守卫：/healthz 的 agent 注册表探测（2026-09-15 修复）。

============================================================
缺陷
============================================================

``healthz`` 曾调用 ``registry.list_agents()``，但 ``WorkspaceRegistry``
（``MultiAgentManager`` 子类）**没有该方法**——真实访问器是
``list_loaded_agents()`` / ``list_agents_for_tenant(tenant_id)``。

因为探测被 ``_safe()`` 包裹，异常被吞掉：线上日志里重复了 88 次
``has no attribute 'list_agents'``，而 /healthz 永远把 agents 报成
``agent_count: 0``（静默降级）。

============================================================
守卫策略
============================================================

构造一个**只暴露 ``list_loaded_agents``** 的假 registry（与真实注册表一致），
打真实 ``/healthz`` 端点，断言 agent 数量被正确读出。

变异对照：把 ``_list_agents`` 改回只用 ``"list_agents"`` → 异常被 ``_safe``
吞掉 → ``agent_count`` 变 0 → 本例变红。
"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.routers.healthz import router as healthz_router


class _FakeRegistry:
    """刻意只暴露 ``list_loaded_agents``——与真实 WorkspaceRegistry 一致。"""

    def list_loaded_agents(self):
        return [
            SimpleNamespace(id="default"),
            SimpleNamespace(id="scientific"),
        ]


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(healthz_router)
    app.state.workspace_registry = _FakeRegistry()
    return TestClient(app)


def test_healthz_reports_agent_count_via_real_accessor():
    with _client() as client:
        resp = client.get("/healthz")

    assert resp.status_code == 200
    body = resp.json()
    agents = body.get("components", {}).get("agents", {})
    assert agents.get("agent_count") == 2, (
        f"注册表探测失效（很可能又调用了不存在的 list_agents）: {agents}"
    )
    assert set(agents.get("agents", [])) == {"default", "scientific"}


def test_healthz_survives_registry_without_any_accessor():
    """没有任何访问器时也必须返回 200 并降级，不能 500。"""

    class _Dead:
        pass

    app = FastAPI()
    app.include_router(healthz_router)
    app.state.workspace_registry = _Dead()

    with TestClient(app) as client:
        resp = client.get("/healthz")

    assert resp.status_code == 200
    agents = resp.json().get("components", {}).get("agents", {})
    assert agents.get("agent_count") == 0
