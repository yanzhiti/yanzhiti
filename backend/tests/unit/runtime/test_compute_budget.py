# -*- coding: utf-8 -*-
"""差距1回归：算力底座调度（三元底座的算力一角）。

对应《数智觉醒》"算力-大模型-智能引擎"乘法效应中的算力调度底座。
"""

import asyncio

import pytest

from yanzhiti.runtime.compute_budget import (
    ComputeBudgetConfig,
    ComputeScheduler,
    get_scheduler,
)


def test_config_from_env(monkeypatch):
    monkeypatch.setenv("YZT_COMPUTE_MAX_CONCURRENT", "4")
    monkeypatch.setenv("YZT_COMPUTE_TOKEN_BUDGET", "100000")
    monkeypatch.setenv("YZT_COMPUTE_REMOTE", "true")
    cfg = ComputeBudgetConfig.from_env()
    assert cfg.max_concurrent == 4
    assert cfg.per_task_token_budget == 100000
    assert cfg.enable_remote is True


@pytest.mark.asyncio
async def test_acquire_release_local_quota():
    sched = ComputeScheduler(ComputeBudgetConfig(max_concurrent=2))
    assert await sched.acquire("t1") is True
    assert await sched.acquire("t2") is True
    # 第 3 个应在本地信号量排队（acquire 阻塞直到释放）——用超时避免真卡死
    task = asyncio.create_task(sched.acquire("t3"))
    await asyncio.sleep(0.05)
    assert not task.done(), "超过 max_concurrent 应排队等待"
    await sched.release("t1")
    await asyncio.wait_for(task, timeout=1.0)
    assert task.result() is True
    await sched.release("t2")
    await sched.release("t3")


@pytest.mark.asyncio
async def test_remote_dispatch_bypasses_local_quota():
    sched = ComputeScheduler(
        ComputeBudgetConfig(max_concurrent=1, enable_remote=True)
    )
    sentinel = {"called": False}

    # 远程钩子返回真协程（模拟 K8s job），本地不应占用名额
    async def fake_remote(task):
        sentinel["called"] = True
        return {"ok": True}

    sched.set_remote_dispatch(lambda t: fake_remote(t))
    assert await sched.acquire("remote1") is True
    assert sentinel["called"] is True
    # 远程任务不占本地信号量 → 本地仍可拿到名额
    assert await sched.acquire("local1") is True
    await sched.release("local1")


def test_scheduler_singleton():
    a = get_scheduler()
    b = get_scheduler()
    assert a is b


def test_snapshot_observability():
    sched = ComputeScheduler(ComputeBudgetConfig(max_concurrent=3))
    snap = sched.snapshot()
    assert snap["max_concurrent"] == 3
    assert snap["active"] == 0
    assert "tasks" in snap
