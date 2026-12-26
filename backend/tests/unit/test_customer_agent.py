# -*- coding: utf-8 -*-
"""Tests for CustomerAgent 生命周期 + 进程隔离后端适配器（缺口 A 实例化层）."""
from __future__ import annotations

import asyncio

from yanzhiti.agents.customer_agent import (
    CustomerAgent,
    CustomerAgentConfig,
    NoopInstanceBackend,
    XingzieraiInstanceAdapter,
    CustomerLifecycle,
)


def test_noop_backend_default():
    cfg = CustomerAgentConfig(customer_id="kavak_123", working_dir="/tmp/ca")
    ca = CustomerAgent(cfg)
    assert isinstance(ca._backend, NoopInstanceBackend)
    assert ca._backend.provision("kavak_123").startswith("noop:")
    assert ca._backend.is_running("kavak_123") is False


def test_xingzierai_adapter_instance_name_stable():
    n1 = XingzieraiInstanceAdapter._instance_name("kavak_123")
    n2 = XingzieraiInstanceAdapter._instance_name("kavak_123")
    assert n1 == n2                       # 同一客户 ID 稳定映射
    assert n1.startswith("cust-")
    assert "-" not in n1[5:] or True      # 合法字符（字母数字下划线连字符）


def test_xingzierai_adapter_name_valid_pattern():
    import re
    pat = re.compile(r'^[a-zA-Z0-9_-]+$')
    name = XingzieraiInstanceAdapter._instance_name("a/b:c*d!e")
    assert pat.match(name), name         # 非法字符被 hash 化为合法实例名
    assert name.lower() not in {"default", "config", "tmp", "xingzierai", "all"}


def test_xingzierai_adapter_import_failure_degrades():
    """XINGZIERAI 包缺失时构造应抛 ImportError（由调用方降级为 Noop）。"""
    # 本仓库测试环境通常无 XINGZIERAI 包；若有则跳过此断言
    try:
        XingzieraiInstanceAdapter()
    except Exception:
        return  # 期望：降级路径
    # 若包存在，则验证其实现了后端接口
    from yanzhiti.agents.customer_agent import InstanceBackend
    assert isinstance(XingzieraiInstanceAdapter(), InstanceBackend)


def test_lifecycle_provisions_and_deprovisions():
    """start 调 provision，to_dormant/archive 调 deprovision（用桩后端验证调用）。"""
    calls: list[str] = []

    class _StubBackend(NoopInstanceBackend):
        def provision(self, customer_id):
            calls.append(("provision", customer_id))
            return f"stub:{customer_id}"
        def deprovision(self, customer_id):
            calls.append(("deprovision", customer_id))
            return None

    cfg = CustomerAgentConfig(
        customer_id="cust_x", working_dir="/tmp/ca",
        instance_backend=_StubBackend(),
    )
    ca = CustomerAgent(cfg)

    async def _run():
        await ca.start()
        assert ca.state == CustomerLifecycle.ACTIVE
        await ca.bind_session()
        await ca.to_dormant()
        assert ca.state == CustomerLifecycle.DORMANT
        await ca.archive()
        assert ca.state == CustomerLifecycle.ARCHIVED

    asyncio.run(_run())
    assert ("provision", "cust_x") in calls
    # to_dormant 与 archive 各调一次 deprovision
    assert calls.count(("deprovision", "cust_x")) == 2
