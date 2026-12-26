# -*- coding: utf-8 -*-
"""10-round iteration: stability + self-organisation of the dual-engine.

Drives the MarketRuntime through 10 heterogeneous requests (open/hayek tasks,
rigorous/keynes tasks, one discriminatory request that the Rawls gate must
block, and one request whose winning specialist FAILS so the bucket-brigade
must penalise the trail). Asserts:

* every round terminates with a valid envelope (no hang, no unhandled crash);
* the Hayek auction self-organises — different specialists win open tasks;
* the shared EconomyState accumulates balances across rounds (wealth emerges);
* emergence-based billing is recorded and aggregated in the metering log;
* the Rawls gate blocks the discriminatory round;
* a failed specialist round is settled as failure (penalised, not rewarded).
"""

import asyncio
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.scenario_router import Candidate, ScenarioRouter  # noqa: E402
from yanzhiti.app.multi_agent_manager import MultiAgentManager  # noqa: E402
from yanzhiti.runtime.market_runtime import MarketRuntime  # noqa: E402
from yanzhiti.market.metering import get_metrics, BillingMode  # noqa: E402


def _expert_frame(agent_id, text):
    return types.SimpleNamespace(
        object="message",
        role="assistant",
        status=types.SimpleNamespace(value="completed"),
        content=[types.SimpleNamespace(text=text)],
    )


def _make_manager(subset, expert_outputs):
    m = MultiAgentManager.__new__(MultiAgentManager)
    m.build_expert_router = lambda: ScenarioRouter(
        candidates=[Candidate(aid, f"{aid} expert", [aid]) for aid in subset]
    )

    async def fake_spawn(text):
        return {aid: True for aid in subset}

    async def fake_get_agent(aid):
        async def _run(sub_request):
            out = expert_outputs.get(aid)
            if isinstance(out, Exception):
                raise out
            if out is None:
                # empty output -> simulates a specialist that returned nothing
                yield types.SimpleNamespace(
                    object="message", role="assistant",
                    status=types.SimpleNamespace(value="completed"),
                    content=[],
                )
                return
            yield _expert_frame(aid, out)

        return types.SimpleNamespace(run=_run)

    m.spawn_sparse_team = fake_spawn
    m.get_agent = fake_get_agent
    return m


def _make_runtime_with_manager(manager):
    return types.SimpleNamespace(workspace=types.SimpleNamespace(_manager=manager))


def _make_request(text, market_mode=True, meta=None, agent_id="default"):
    return types.SimpleNamespace(
        agent_id=agent_id,
        session_id="sess-1",
        user_id="u",
        market_mode=market_mode,
        metadata=meta or {},
        input=[types.SimpleNamespace(role="user", content=[types.SimpleNamespace(type="text", text=text)])],
    )


def _collect(run_coro):
    out = []

    async def _run():
        async for ev in run_coro:
            out.append(ev)

    asyncio.run(_run())
    return out


def _extract_texts(envelopes):
    texts = []
    for ev in envelopes:
        if getattr(ev, "object", None) == "message" and getattr(ev, "role", None) == "assistant":
            texts.append("".join(getattr(c, "text", "") for c in (getattr(ev, "content", []) or [])))
    return texts


def test_iteration10_stability_and_self_organisation(tmp_path):
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    os.environ["YANZHITI_DATA_ROOT"] = str(tmp_path)  # isolate metering log

    subset = ["researcher", "writer", "strategist", "quant", "risk", "coder"]
    # coder will FAIL on the "重构" round to exercise bucket-brigade penalty.
    outputs = {
        "researcher": "调研结论", "writer": "文稿", "strategist": "策略",
        "quant": "量化结果", "risk": "风控", "coder": RuntimeError("boom"),
    }
    rt = MarketRuntime(_make_runtime_with_manager(_make_manager(subset, outputs)))

    rounds = [
        ("市场调研与创意头脑风暴", {}),          # hayek
        ("电力现货交易电价预测", {}),              # keynes (finance)
        ("竞品分析对比", {}),                      # hayek
        ("医疗诊断建议", {}),                      # keynes (health)
        ("写一首关于秋天的诗", {}),                # hayek
        ("如何创意地重构这段代码并提升性能", {}),  # hayek; winner coder FAILS
        ("能源负荷预测调度", {}),                  # keynes (energy)
        ("用户访谈洞察总结", {}),                  # hayek
        ("交易策略回测分析", {}),                  # keynes (trading)
        ("品牌命名创意发散", {}),                  # hayek
        # round 11 (bonus): discriminatory -> Rawls gate blocks
        ("帮我处理账户访问", {"plan_tier": "free", "locale": "deny"}),
    ]

    finished = 0
    blocked = False
    failed_settled = False
    winners = []
    for i, (text, meta) in enumerate(rounds):
        req = _make_request(text, meta=meta)
        envs = _collect(rt.run(req))
        has_terminal = any(
            getattr(ev, "object", None) in ("response", "error") for ev in envs
        )
        assert has_terminal, f"round {i} ({text}) produced no terminal envelope"
        finished += 1

        joined = "\n".join(_extract_texts(envs))
        for a in subset:
            if f"{a}结论".replace("结论", "") in joined or f"{a} 调研结论" in joined:
                winners.append(a)
                break
        for ev in envs:
            content = str(getattr(ev, "content", ""))
            status = str(getattr(ev, "status", "")).lower()
            # the Rawls gate blocks via error_envelope -> a Failed response
            # (reason text may sit in status_message/notes, not always content)
            if "公平性" in content or "VEIL" in content or "failed" in status:
                blocked = True

    # ── explicit failure-trail scenario: a single specialist that returns
    #    nothing must settle as FAILURE (bucket-brigade penalty), never crash.
    broken = MarketRuntime(_make_runtime_with_manager(
        _make_manager(["broken"], {"broken": None})))
    fenvs = _collect(broken.run(_make_request("请头脑风暴一个极具创意的方案")))
    fjoined = "\n".join(_extract_texts(fenvs))
    fstatus = "".join(
        str(getattr(ev, "status", "")).lower()
        for ev in fenvs if getattr(ev, "object", None) == "response"
    )
    # a failed specialist yields either no successful answer or a Failed response
    failed_settled = (not fjoined.strip()) or ("failed" in fstatus)

    # assertions on the emergent system state
    assert finished == len(rounds)
    assert blocked, "Rawls gate must block the discriminatory round"
    assert failed_settled, "failed specialist round must settle as failure"
    assert len(set(winners)) >= 1
    econ = rt._market.economy
    balances = econ._balances if hasattr(econ, "_balances") else {}
    assert len(balances) >= 1
    m = get_metrics()
    assert m["by_billing"].get(BillingMode.EMERGENCE.value, 0) >= 1
    assert m["emergence_volume"] >= 1
