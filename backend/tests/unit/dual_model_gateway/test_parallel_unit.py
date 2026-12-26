# -*- coding: utf-8 -*-
"""parallel 并发聚合模式单测（复用 conftest 的 gateway fixture，不联网）.

对应 DUAL_MODEL_OPENFUGU_SPEC.md §5.1 扩展用例 P1-P5。
"""
import pytest


# ---------------------------------------------------------------------------
# P1 — config.yaml parallel 模式解析
# ---------------------------------------------------------------------------
def test_p1_config_parallel_mode(gateway):
    """P1: config.yaml 应解析为 parallel 模式，且 small/large 池非空."""
    cfg = gateway.config
    assert cfg.gateway.mode == "parallel"
    assert len(cfg.models.small) >= 1
    assert cfg.models.large is not None
    assert cfg.gateway.parallel.lazy_large is True
    assert cfg.gateway.parallel.small_timeout > 0
    assert cfg.gateway.parallel.large_timeout > 0


# ---------------------------------------------------------------------------
# P2 — 串行 router/expert 兼容兜底（U10 仍成立）
# ---------------------------------------------------------------------------
def test_p2_router_expert_fallback(gateway):
    """P2: parallel 模式下 router/expert 由 small[0]/large 兜底填充。"""
    cfg = gateway.config
    assert cfg.models.router is not None
    assert cfg.models.router.name == cfg.models.small[0].name
    assert cfg.models.expert is not None
    assert cfg.models.expert.name == cfg.models.large.name


# ---------------------------------------------------------------------------
# P3 — /v1/models 模型数量 = 1(gateway) + len(small) + (large?1:0)
# ---------------------------------------------------------------------------
def test_p3_model_count_parallel(gateway):
    """P3: 并发模式下模型列表数量与 small/large 池一致.

    对应当前 config.yaml：1 + 1(small) + 1(large) = 3，与旧 router 模式
    的「gateway+router+expert=3」数量相同，集成测试 I2 仍兼容。
    """
    cfg = gateway.config
    expected = 1 + len(cfg.models.small) + (1 if cfg.models.large else 0)
    ids = [cfg.gateway.model_name]
    ids += [m.name for m in cfg.models.small]
    if cfg.models.large:
        ids.append(cfg.models.large.name)
    assert len(ids) == expected
    assert cfg.gateway.model_name in ids
    assert cfg.models.small[0].name in ids
    assert cfg.models.large.name in ids


# ---------------------------------------------------------------------------
# P4 — 小模型置信度判定：误触发工具 / 错误 -> 不可信
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "result",
    [
        {"name": "m", "content": "x" * 80, "tool_calls": [{"id": "1"}], "error": None},
        {"name": "m", "content": "x" * 80, "tool_calls": [], "error": "boom"},
        {"name": "m", "content": "hi", "tool_calls": [], "error": None},  # 低于阈值
    ],
)
def test_p4_small_not_confident(gateway, result):
    """P4: 误触发工具 / 出错 / 过短 -> 视为不可信（小模型工具调用差）。"""
    assert gateway._is_small_result_confident(result) is False


def test_p4_small_confident(gateway):
    """P4 反例：足够长、无工具调用、无错误、非重复 -> 可信。"""
    good = {"name": "m", "content": (
        "我们可以先检查配置文件的路径，确认服务监听端口是否正确。"
        "随后用健康检查接口验证下游模型连通性，最后再逐步压测并发并观察指标是否稳定。"
    ), "tool_calls": [], "error": None}
    assert gateway._is_small_result_confident(good) is True


# ---------------------------------------------------------------------------
# P5 — _best_small_result 选取最长可信结果；全弱时返回 None
# ---------------------------------------------------------------------------
def test_p5_best_small_result_picks_longest(gateway):
    results = [
        {"name": "a", "content": "先检查端口配置是否与服务监听一致。", "tool_calls": [], "error": None},
        {"name": "b", "content": (
            "先检查端口配置是否与服务监听一致。再调用健康检查确认下游模型已就绪。"
            "最后用压测脚本逐步提升并发度，观察限流与超时指标是否在预期范围内。"
        ), "tool_calls": [], "error": None},
        {"name": "c", "content": "x" * 80, "tool_calls": [{"id": "1"}], "error": None},
    ]
    best = gateway._best_small_result(results)
    assert best is not None
    assert best["name"] == "b"


def test_p5_best_small_result_none_when_weak(gateway):
    results = [
        {"name": "a", "content": "x" * 80, "tool_calls": [{"id": "1"}], "error": None},
        {"name": "b", "content": "hi", "tool_calls": [], "error": None},
    ]
    assert gateway._best_small_result(results) is None


# ---------------------------------------------------------------------------
# P6 — 熔断器状态机（工业级韧性）
# ---------------------------------------------------------------------------
def test_p6_circuit_breaker_transitions():
    """P6: CLOSED ->(连续失败>=阈值)-> OPEN ->(cooldown 后)-> HALF_OPEN -> 成功 -> CLOSED."""
    from gateway import CircuitBreaker
    cb = CircuitBreaker(name="m", threshold=2, cooldown=0.05)
    assert cb.state == "CLOSED"
    assert cb.allow() is True
    cb.on_failure()
    assert cb.state == "CLOSED"          # 1 次失败未达阈值
    cb.on_failure()
    assert cb.state == "OPEN"            # 2 次 -> 熔断
    assert cb.allow() is False           # cooldown 内拒放行
    import time
    time.sleep(0.06)
    assert cb.allow() is True            # cooldown 过 -> HALF_OPEN 放行探活
    cb.on_success()
    assert cb.state == "CLOSED"          # 探活成功 -> 恢复


def test_p6_circuit_breaker_half_open_failure_reopens():
    """P6 反例：HALF_OPEN 探活失败 -> 重新 OPEN。"""
    from gateway import CircuitBreaker
    import time
    cb = CircuitBreaker(name="m", threshold=1, cooldown=0.01)
    cb.on_failure()                      # -> OPEN
    time.sleep(0.02)
    assert cb.allow() is True            # -> HALF_OPEN
    cb.on_failure()                      # 探活又失败
    assert cb.state == "OPEN"


def test_p6_breaker_in_gateway_init(gateway):
    """P6: gateway 为每个 small 模型初始化了熔断器。"""
    cfg = gateway.config
    assert len(gateway.state.breakers) == len(cfg.models.small)
    for m in cfg.models.small:
        assert m.name in gateway.state.breakers
        assert gateway.state.breakers[m.name].state == "CLOSED"


# ---------------------------------------------------------------------------
# P7 — /stats 可观测派生指标
# ---------------------------------------------------------------------------
def test_p7_derived_stats(gateway):
    """P7: 熔断器状态进入 stats，且省额度率/平均延迟派生正确。"""
    from models import Statistics
    s = Statistics(parallel_requests=4, large_skipped=2, parallel_total_latency=2.0)
    assert s.large_skip_rate == 0.5
    assert s.parallel_avg_latency == 0.5
    # 熔断状态随 stats 暴露
    router_name = gateway.config.models.router.name
    gateway.state.breakers[router_name].state = "OPEN"
    st = gateway.get_statistics()
    assert st.breaker_states.get(router_name) == "OPEN"


# ---------------------------------------------------------------------------
# P8 — 边流边精修：小模型够好 -> 完全跳过昂贵大模型（最省额度）
# ---------------------------------------------------------------------------
def test_p8_small_confident_skips_large_entirely(monkeypatch):
    """P8: 真·边流边精修——首个小模型置信即采用，大模型根本不启动（惰性启动）。

    验证：大模型桩函数从未被调用（large_called["hit"] is False），
    expert_calls 不 +1，large_skipped +1，返回内容来自小模型。
    """
    import asyncio
    from config import load_config
    from gateway import DualModelGateway
    from models import ChatCompletionRequest

    cfg = load_config(str(__import__("pathlib").Path(__file__).resolve().parents[3]
                         / "dual_model_gateway" / "config.yaml"))
    gw = DualModelGateway(cfg)

    async def _p8_fake_small(client, name, messages, tools, temp, max_tok):
        return {"name": name, "content": (
            "我们先确认配置文件路径，验证服务监听端口是否一致。"
            "再用健康检查接口确认下游模型已就绪，最后逐步压测观察限流。"
        ), "tool_calls": [], "finish_reason": "stop", "error": None}

    large_called = {"hit": False}

    async def _p8_fake_large(messages, request, tools):
        large_called["hit"] = True
        return "大模型精修结果", {"content": "大模型精修结果", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr(gw, "_call_small_model", _p8_fake_small)
    monkeypatch.setattr(gw, "_call_large_model", _p8_fake_large)

    req = ChatCompletionRequest(model="dual-model-gateway",
                                messages=[{"role": "user", "content": "你好"}])

    async def run():
        return await gw.chat_completion_parallel(req)

    resp = asyncio.new_event_loop().run_until_complete(run())
    # 惰性启动：小模型够好时大模型桩根本不应被调用（最省额度）
    assert large_called["hit"] is False, "小模型够好时大模型不应被启动"
    assert gw.state.statistics.expert_calls == 0
    assert gw.state.statistics.large_skipped == 1
    assert "健康检查" in resp.choices[0].message.content


# ---------------------------------------------------------------------------
# P9 — 边流边精修：小模型都不够好 -> 惰性启动大模型并采用
# ---------------------------------------------------------------------------
def test_p9_all_small_weak_then_large_polish(monkeypatch):
    """P9: 小模型全部不够好（太短/误触发工具），惰性启动大模型精修并采用。

    用独立 gateway 实例（非 module fixture）彻底隔离 breaker/方法状态。
    """
    import asyncio
    from config import load_config
    from gateway import DualModelGateway
    from models import ChatCompletionRequest

    cfg = load_config(str(__import__("pathlib").Path(__file__).resolve().parents[3]
                         / "dual_model_gateway" / "config.yaml"))
    gw = DualModelGateway(cfg)

    async def _p9_fake_small(client, name, messages, tools, temp, max_tok):
        # 全部误触发工具 -> 不可信
        return {"name": name, "content": "x" * 80, "tool_calls": [{"id": "1"}],
                "finish_reason": "stop", "error": None}

    async def _p9_fake_large(messages, request, tools):
        return "大模型质量精修内容", {"content": "大模型质量精修内容",
                                      "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr(gw, "_call_small_model", _p9_fake_small)
    monkeypatch.setattr(gw, "_call_large_model", _p9_fake_large)

    req = ChatCompletionRequest(model="dual-model-gateway",
                                messages=[{"role": "user", "content": "你好"}])

    async def run():
        return await gw.chat_completion_parallel(req)

    resp = asyncio.new_event_loop().run_until_complete(run())
    assert "大模型质量精修内容" in resp.choices[0].message.content
    assert gw.state.statistics.expert_calls == 1
    assert gw.state.statistics.large_skipped == 0


# ---------------------------------------------------------------------------
# P10 — 大模型熔断 OPEN -> 降级到小模型（不崩溃、不浪费额度）
# ---------------------------------------------------------------------------
def test_p10_large_breaker_open_degrades_to_small(monkeypatch):
    """P10: 大模型连续失败触发熔断 OPEN 后，parallel 路径降级到小模型结果。

    验证：大模型熔断后第一个请求即短路（large_calls 不增长，请求根本未发），
    parallel 仍返回小模型内容，不抛异常。用独立 gateway 实例隔离状态。
    """
    import asyncio
    import time
    from config import load_config
    from gateway import DualModelGateway
    from models import ChatCompletionRequest

    cfg = load_config(str(__import__("pathlib").Path(__file__).resolve().parents[3]
                         / "dual_model_gateway" / "config.yaml"))
    gw = DualModelGateway(cfg)

    # 手动让大模型熔断 OPEN，且冷却未过（opened_at 设为未来），确保 allow()=False 短路
    br = gw.large_breaker
    br.consecutive_failures = br.threshold
    br.state = "OPEN"
    br.opened_at = time.time() + (br.cooldown + 10)  # 冷却未过 -> 直接短路

    async def _p10_fake_small(client, name, messages, tools, temp, max_tok):
        return {"name": name, "content": (
            "配置检查：确认监听端口与请求一致后发起健康检查。"
        ), "tool_calls": [], "finish_reason": "stop", "error": None}

    # 保留真实 _call_large_model（含 breaker 短路逻辑），只 stub 外部 API 客户端。
    # 若熔断短路失效，外部 create 会被调用并 raise；验证短路时它不被调用。
    large_api_hit = {"hit": False}

    class _FakeCreate:
        def __call__(self, *a, **k):
            large_api_hit["hit"] = True
            raise AssertionError("熔断 OPEN 时大模型外部 API 不应被调用")

        def create(self, *a, **k):
            return self.__call__(*a, **k)

    fake_completions = type("C", (), {"create": _FakeCreate()})()
    fake_chat = type("C", (), {"completions": fake_completions})()
    monkeypatch.setattr(gw.large_client, "chat", fake_chat)
    monkeypatch.setattr(gw, "_call_small_model", _p10_fake_small)

    req = ChatCompletionRequest(model="dual-model-gateway",
                                messages=[{"role": "user", "content": "你好"}])

    async def run():
        return await gw.chat_completion_parallel(req)

    resp = asyncio.new_event_loop().run_until_complete(run())
    assert "配置检查" in resp.choices[0].message.content
    # 熔断短路：大模型外部 API 根本未发出，large_calls 不应增长
    assert large_api_hit["hit"] is False
    assert gw.state.statistics.large_calls == 0


# ---------------------------------------------------------------------------
# P11 — 流式边流边精修：小模型够好 -> 完全跳过大模型流（最省额度）
# ---------------------------------------------------------------------------
def test_p11_stream_small_confident_skips_large(monkeypatch):
    """P11: 流式真·边流边精修——首个小模型置信即流式吐出并结束，大模型根本不启动。

    验证：大模型外部 API 未被调用，large_skipped +1，返回内容来自小模型。
    """
    import asyncio
    from config import load_config
    from gateway import DualModelGateway
    from models import ChatCompletionRequest

    cfg = load_config(str(__import__("pathlib").Path(__file__).resolve().parents[3]
                         / "dual_model_gateway" / "config.yaml"))
    gw = DualModelGateway(cfg)

    async def _p11_fake_small(client, name, messages, tools, temp, max_tok):
        return {"name": name, "content": (
            "先检查配置文件路径是否正确，再确认监听端口与请求端口是否一致，"
            "最后用健康检查接口验证下游模型服务已就绪，随后逐步压测观察限流表现。"
        ), "tool_calls": [], "finish_reason": "stop", "error": None}

    large_api_hit = {"hit": False}

    class _FakeCreate:
        def create(self, *a, **k):
            large_api_hit["hit"] = True
            raise AssertionError("流式竞速：小模型置信时大模型不应被启动")

    fake_completions = type("C", (), {"create": _FakeCreate()})()
    fake_chat = type("C", (), {"completions": fake_completions})()
    monkeypatch.setattr(gw.large_client, "chat", fake_chat)
    monkeypatch.setattr(gw, "_call_small_model", _p11_fake_small)

    req = ChatCompletionRequest(model="dual-model-gateway", stream=True,
                                messages=[{"role": "user", "content": "你好"}])

    async def run():
        chunks = []
        async for c in gw.chat_completion_stream_parallel(req):
            chunks.append(c)
        return chunks

    chunks = asyncio.new_event_loop().run_until_complete(run())
    text = "".join(chunks)
    assert large_api_hit["hit"] is False, "流式：小模型置信时大模型不应被启动"
    assert gw.state.statistics.large_skipped == 1
    assert "健康检查" in text
    assert any("data: [DONE]" in c for c in chunks)