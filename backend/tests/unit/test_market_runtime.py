# -*- coding: utf-8 -*-
"""MarketRuntime: Hayek/Keynes dual-engine end-to-end.

Covers the full wiring:
  * high-entropy open tasks  -> Hayek auction picks ONE specialist, bucket-brigade
    settles, emergence billing recorded
  * finance/low-fault tasks   -> Keynes branch delegates to TeamRuntime (parallel)
  * Rawls veil-of-ignorance   -> blocks discriminatory actions
  * 10-round iteration        -> no crash, every round yields a valid envelope,
    and the market self-organises (specialists win, metrics accumulate)

Reuses the fake-manager harness from test_team_runtime.py.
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
from yanzhiti.runtime import market_runtime as _mr  # noqa: E402
from yanzhiti.runtime.market_runtime import MarketRuntime, MarketRuntimeFallback  # noqa: E402

# Decouple from yanzhiticore.message (same trick as the team test).
_mr._get_last_user_text = lambda msgs: (msgs[-1] if msgs else None)
_mr._request_input_to_msgs = lambda inp: [getattr(inp[0], "content", [{}])[0].text if inp else None]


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
            yield _expert_frame(aid, out or f"结论 from {aid}")

        return types.SimpleNamespace(run=_run)

    m.spawn_sparse_team = fake_spawn
    m.get_agent = fake_get_agent
    return m


def _make_runtime_with_manager(manager):
    return types.SimpleNamespace(workspace=types.SimpleNamespace(_manager=manager))


def _make_request(text, market_mode=True, meta=None, agent_id="default"):
    req = types.SimpleNamespace(
        agent_id=agent_id,
        session_id="sess-1",
        user_id="u",
        market_mode=market_mode,
        metadata=meta or {},
        input=[types.SimpleNamespace(role="user", content=[types.SimpleNamespace(type="text", text=text)])],
    )
    return req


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


# ── 1) Hayek branch: open task -> one specialist wins ──────────────────────
def test_hayek_branch_picks_single_specialist():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["researcher", "writer", "strategist"]
    outputs = {a: f"{a} 结论" for a in subset}
    rt = MarketRuntime(_make_runtime_with_manager(_make_manager(subset, outputs)))
    req = _make_request("请调研一下竞品并做创意头脑风暴")
    envs = _collect(rt.run(req))
    texts = _extract_texts(envs)
    joined = "\n".join(texts)
    # exactly ONE specialist's content should appear (auction winner), not all
    present = [a for a in subset if f"{a} 结论" in joined]
    assert len(present) == 1, present
    assert any(getattr(ev, "object", None) == "response" for ev in envs)


# ── 2) Keynes branch: finance domain -> parallel hub ──────────────────────
def test_keynes_branch_delegates_to_hub():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["quant", "risk", "trader"]
    outputs = {a: f"{a} 结论" for a in subset}
    rt = MarketRuntime(_make_runtime_with_manager(_make_manager(subset, outputs)))
    req = _make_request("电力现货交易电价预测与风险调度")
    envs = _collect(rt.run(req))
    joined = "\n".join(_extract_texts(envs))
    # hub runs ALL experts in parallel and aggregates -> every conclusion present
    for a in subset:
        assert f"{a} 结论" in joined, a


# ── 3) Rawls veil blocks discriminatory action ────────────────────────────
def test_veil_of_ignorance_blocks_discrimination():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["gatekeeper"]
    outputs = {"gatekeeper": "allowed"}
    rt = MarketRuntime(_make_runtime_with_manager(_make_manager(subset, outputs)))
    # a protected attribute sneaks into the request params via metadata
    req = _make_request("帮我处理访问", meta={"plan_tier": "free", "locale": "deny"})
    envs = _collect(rt.run(req))
    # the fairness gate must block the turn — either via an explicit error
    # envelope or a Failed response (Envelope.error_envelope emits a response
    # with Failed status in this runtime). The key is: NO successful answer.
    blocked = False
    for ev in envs:
        obj = getattr(ev, "object", None)
        if obj == "error":
            blocked = True
        if obj == "response":
            status = str(getattr(ev, "status", "")).lower()
            content = str(getattr(ev, "content", ""))
            if "failed" in status or "公平性" in content or "VEIL" in content:
                blocked = True
    assert blocked, "discriminatory request must be blocked by the veil gate"


# ── 4) 10-round iteration: stability + self-organisation ──────────────────
def test_ten_round_iteration_stable_and_accumulating():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    subset = ["researcher", "writer", "strategist", "quant", "risk"]
    outputs = {a: f"{a} 结论" for a in subset}
    rt = MarketRuntime(_make_runtime_with_manager(_make_manager(subset, outputs)))

    tasks = [
        "市场调研与创意头脑风暴",          # hayek
        "金融电价预测",                     # keynes (finance)
        "竞品分析对比",                     # hayek
        "医疗诊断建议",                     # keynes (health)
        "写一首诗",                         # hayek (open)
        "重构这段代码",                     # keynes-ish (low entropy + low ft)
        "能源负荷预测",                     # keynes (energy)
        "用户访谈洞察",                     # hayek
        "交易策略回测",                     # keynes (trading)
        "品牌命名创意",                     # hayek
    ]
    winners_per_round = []
    for i, t in enumerate(tasks):
        req = _make_request(t, meta={"session_round": i})
        envs = _collect(rt.run(req))
        # every round must produce a finalised response or a graceful error
        assert any(getattr(ev, "object", None) == "response" for ev in envs) or \
               any(getattr(ev, "object", None) == "error" for ev in envs), i
        # record the winner for the hayek rounds
        joined = "\n".join(_extract_texts(envs))
        for a in subset:
            if f"{a} 结论" in joined:
                winners_per_round.append(a)
                break

    # across 10 rounds the market must have executed (specialists emerged)
    assert len(winners_per_round) >= 5
    # the shared economy must have accrued balances for at least one winner
    econ = rt._market.economy
    balances = econ._balances if hasattr(econ, "_balances") else {}
    assert len(balances) >= 1
