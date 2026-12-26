"""
并发聚合模式（parallel）单元测试

不依赖真实模型服务，验证：
- config.yaml 解析 parallel 模式 / small 池 / large / 超时参数
- 小模型结果置信度判定与「最佳小模型」选取逻辑
- lazy_large 命中时跳过好大模型（省额度）的聚合决策路径
"""

import os
import sys
from pathlib import Path

import pytest

# 让测试能 import 同目录模块
# imports use explicit dual_model_gateway package path

from dual_model_gateway.config import load_config, Config, ModelsConfig, GatewayConfig, ParallelConfig
from dual_model_gateway.gateway import DualModelGateway


@pytest.fixture
def parallel_config():
    cfg_path = Path(__file__).parent / "config.yaml"
    cfg = load_config(str(cfg_path))
    assert cfg.gateway.mode == "parallel"
    return cfg


def test_config_parallel_mode(parallel_config):
    """config.yaml 应解析出 parallel 模式与 small/large 池。"""
    assert parallel_config.gateway.mode == "parallel"
    assert len(parallel_config.models.small) >= 1
    assert parallel_config.models.large is not None
    assert parallel_config.gateway.parallel.lazy_large is True
    assert parallel_config.gateway.parallel.small_timeout > 0


def test_config_router_expert_fallback(parallel_config):
    """parallel 模式下 router/expert 仍被 small[0]/large 兜底填充，保证兼容。"""
    assert parallel_config.models.router is not None
    assert parallel_config.models.expert is not None


def _make_gateway(cfg: Config) -> DualModelGateway:
    """构造网关，但不触发任何网络调用（仅配置层）。"""
    gw = DualModelGateway.__new__(DualModelGateway)
    gw.config = cfg
    gw.state = type("S", (), {"statistics": __import__("dual_model_gateway.models", fromlist=["Statistics"]).Statistics()})()
    gw.logger = __import__("logging").getLogger("test")
    gw.router_system_prompt = ""
    gw.internal_tools = []
    gw.small_clients = [None] * len(cfg.models.small)  # 桩，_call_small_model 已 monkeypatch
    gw.large_client = None
    return gw


def test_small_confident_detection(parallel_config):
    gw = _make_gateway(parallel_config)
    # 足够长（>=50字）、无错误、无工具调用、非重复 -> 置信
    good = {"name": "m", "content": (
        "先检查端口配置是否与服务监听一致，再调用健康检查确认下游模型已就绪。"
        "若连通性正常，则继续用压测脚本逐步提升并发度，观察限流与超时指标是否稳定。"
    ), "tool_calls": [], "error": None}
    assert gw._is_small_result_confident(good) is True
    # 触发了外部工具 -> 不可信（小模型工具调用差）
    bad_tool = {"name": "m", "content": (
        "建议先确认配置文件路径，然后验证下游连通性是否正常。"
    ), "tool_calls": [{"id": "1"}], "error": None}
    assert gw._is_small_result_confident(bad_tool) is False
    # 有错误 -> 不可信
    errored = {"name": "m", "content": "", "tool_calls": [], "error": "boom"}
    assert gw._is_small_result_confident(errored) is False


def test_best_small_result_picks_longest_confident(parallel_config):
    gw = _make_gateway(parallel_config)
    results = [
        {"name": "a", "content": "先检查端口配置是否与监听一致。", "tool_calls": [], "error": None},
        {"name": "b", "content": (
            "先检查端口配置是否与监听一致。再调用健康检查确认下游模型已就绪。"
            "最后用压测脚本逐步提升并发度，观察限流与超时指标是否在预期范围内。"
        ), "tool_calls": [], "error": None},
        {"name": "c", "content": "x" * 80, "tool_calls": [{"id": "1"}], "error": None},  # 误触发工具
    ]
    best = gw._best_small_result(results)
    assert best is not None
    assert best["name"] == "b"


def test_best_small_result_none_when_all_weak(parallel_config):
    gw = _make_gateway(parallel_config)
    # 全部误触发工具或太短 -> 无可用最佳小模型
    results = [
        {"name": "a", "content": "x" * 80, "tool_calls": [{"id": "1"}], "error": None},
        {"name": "b", "content": "hi", "tool_calls": [], "error": None},  # 低于阈值
    ]
    assert gw._best_small_result(results) is None


def test_lazy_large_skip_decision():
    """lazy_large=True 且最佳小模型置信 -> 聚合决策应走「省大模型」分支。

    通过 monkeypatch 小模型调用与大模型调用，验证 expert_calls 不被 +1。
    """
    import asyncio
    cfg = load_config(str(Path(__file__).parent / "config.yaml"))
    gw = _make_gateway(cfg)

    # 替换网络调用为桩
    async def fake_small(*a, **k):
        return {"name": "s", "content": (
            "我们可以先检查配置文件的路径，确认服务监听端口是否正确。"
            "随后用健康检查接口验证下游模型连通性，最后再逐步压测并发。"
        ), "tool_calls": [], "finish_reason": "stop", "error": None}

    async def fake_large(*a, **k):
        raise AssertionError("large 不应被调用（lazy_large 命中应跳过）")

    gw._call_small_model = fake_small
    gw._call_large_model = fake_large

    from dual_model_gateway.models import ChatCompletionRequest
    req = ChatCompletionRequest(model="dual-model-gateway",
                                messages=[{"role": "user", "content": "你好"}])

    async def run():
        resp = await gw.chat_completion_parallel(req)
        return resp

    resp = asyncio.new_event_loop().run_until_complete(run())
    assert gw.state.statistics.expert_calls == 0
    assert "健康检查" in resp.choices[0].message.content


def test_prometheus_metrics_format():
    """P8: /metrics 输出标准 Prometheus 文本格式，含并发聚合关键指标。"""
    import asyncio
    import dual_model_gateway.main as m
    # 初始化 main 的模块级 gateway/config（与 start 路径一致）
    if m.gateway is None:
        m.config = m.load_config("config.yaml")
        m.gateway = m.DualModelGateway(m.config)
    text = asyncio.new_event_loop().run_until_complete(m.prometheus_metrics())
    # HELP/TYPE 头 + 指标行
    assert "# TYPE dual_gateway_total_requests counter" in text
    assert "dual_gateway_parallel_requests" in text
    assert "dual_gateway_large_skip_rate" in text
    assert "dual_gateway_breaker_state{" in text
    # 每行符合 name{labels} value 或 # 注释
    for line in text.strip().splitlines():
        if line.startswith("#"):
            continue
        assert " " in line, f"非法 Prometheus 行: {line}"
        name_part, val = line.rsplit(" ", 1)
        float(val)  # 值必须是数值
