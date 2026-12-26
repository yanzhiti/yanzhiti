# -*- coding: utf-8 -*-
"""dual_model_gateway 集成测试（依赖 gateway 运行在 127.0.0.1:8000 + LM Studio）.

对应 DUAL_MODEL_OPENFUGU_SPEC.md §5.2 的用例 I1-I10。

LM Studio 本地推理较慢，所有 chat 请求 timeout 设为 120s。流式测试用
``httpx.AsyncClient.stream`` 读取 SSE。
"""
import httpx
import pytest

GATEWAY_URL = "http://127.0.0.1:8000"
# LM Studio 本地推理慢，chat 请求给足超时
CHAT_TIMEOUT = 120.0


@pytest.fixture(scope="module", autouse=True)
def _require_gateway():
    """模块级预检：gateway 不可达时跳过整个模块（而非逐个 ERROR）。"""
    try:
        with httpx.Client(base_url=GATEWAY_URL, timeout=5.0) as c:
            r = c.get("/health")
            if r.status_code != 200:
                pytest.skip(f"gateway /health -> {r.status_code}")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"gateway not reachable at {GATEWAY_URL}: {e}")
    yield


@pytest.fixture
async def client():
    async with httpx.AsyncClient(
        base_url=GATEWAY_URL, timeout=httpx.Timeout(CHAT_TIMEOUT)
    ) as c:
        yield c


# ---------------------------------------------------------------------------
# I1 — GET /health
# ---------------------------------------------------------------------------
async def test_i1_health(client):
    """I1: /health 200, router_connected=True, expert_connected=True."""
    r = await client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "healthy"
    assert data["router_connected"] is True
    assert data["expert_connected"] is True


# ---------------------------------------------------------------------------
# I2 — GET /v1/models
# ---------------------------------------------------------------------------
async def test_i2_models(client):
    """I2: /v1/models 200, 含 3 个模型（gateway + router + expert）。"""
    r = await client.get("/v1/models")
    assert r.status_code == 200
    data = r.json()
    assert data["object"] == "list"
    ids = [m["id"] for m in data["data"]]
    assert "dual-model-gateway" in ids
    assert "openfugu-conductor-3b" in ids
    assert "vibethinker-3b-mlx" in ids
    assert len(data["data"]) == 3


# ---------------------------------------------------------------------------
# I3 — GET /stats
# ---------------------------------------------------------------------------
async def test_i3_stats_initial(client):
    """I3: /stats 200, 字段齐全且为非负整数。

    注：规范写「初始计数为 0」，但服务可能已被先前请求命中过，这里只校验
    结构与类型（绝对 0 值由 I9 的递增语义间接覆盖）。
    """
    r = await client.get("/stats")
    assert r.status_code == 200
    data = r.json()
    for key in ("total_requests", "router_calls", "expert_calls",
                "tool_calls", "errors"):
        assert key in data, f"missing {key}"
        assert isinstance(data[key], int)
        assert data[key] >= 0
    assert isinstance(data["uptime_seconds"], (int, float))
    assert data["uptime_seconds"] >= 0


# ---------------------------------------------------------------------------
# I4 — POST /v1/chat/completions 普通对话 stream=false
# ---------------------------------------------------------------------------
async def test_i4_chat_normal_nonstream(client):
    """I4: 普通对话非流式 200, content 非空。"""
    payload = {
        "model": "dual-model-gateway",
        "messages": [{"role": "user", "content": "你好，请用一句话介绍你自己"}],
        "stream": False,
    }
    r = await client.post("/v1/chat/completions", json=payload)
    assert r.status_code == 200
    data = r.json()
    assert data["object"] == "chat.completion"
    assert data["model"] == "dual-model-gateway"
    content = data["choices"][0]["message"]["content"]
    assert content, "content 不应为空"
    assert isinstance(content, str)


# ---------------------------------------------------------------------------
# I5 — POST /v1/chat/completions 数学问题 stream=false -> expert_calls +1
# ---------------------------------------------------------------------------
async def test_i5_chat_math_nonstream(client):
    """I5: 数学问题非流式 200, expert_calls 递增。

    规范偏差：规范 §3.3 要求非流式路径也按关键词强制走 expert，但实现中
    ``chat_completion``（非流式）并未调用 ``_should_force_deep_think``，
    仅依赖 router 模型自行决定是否调用 deep_think 工具。openfugu-conductor-3b
    在系统提示词引导下通常会调用，因此 expert_calls 一般会 +1；若 router
    直接作答则本用例失败 —— 失败即暴露规范与实现的偏差。
    """
    before = (await client.get("/stats")).json()

    payload = {
        "model": "dual-model-gateway",
        "messages": [
            {"role": "user", "content": "计算 15 乘以 12 等于多少？给出结果"}
        ],
        "stream": False,
    }
    r = await client.post("/v1/chat/completions", json=payload)
    assert r.status_code == 200
    data = r.json()
    assert data["choices"][0]["message"]["content"], "content 不应为空"

    after = (await client.get("/stats")).json()
    assert after["expert_calls"] >= before["expert_calls"] + 1, (
        f"expert_calls 未递增: before={before['expert_calls']} "
        f"after={after['expert_calls']}（可能 router 未调用 deep_think，"
        f"见规范偏差：非流式路径未实现关键词强制路由）"
    )


# ---------------------------------------------------------------------------
# I6 — POST /v1/chat/completions 普通对话 stream=true
# ---------------------------------------------------------------------------
async def test_i6_chat_normal_stream(client):
    """I6: 普通对话流式，SSE 含 'data: ' 前缀与 'data: [DONE]' 结束。"""
    payload = {
        "model": "dual-model-gateway",
        "messages": [{"role": "user", "content": "你好"}],
        "stream": True,
    }
    lines = []
    async with client.stream("POST", "/v1/chat/completions", json=payload) as r:
        assert r.status_code == 200
        async for line in r.aiter_lines():
            lines.append(line)

    text = "\n".join(lines)
    assert "data: " in text, "应包含 SSE data: 帧"
    assert "data: [DONE]" in text, "应以 data: [DONE] 结束"


# ---------------------------------------------------------------------------
# I7 — POST /v1/chat/completions 数学问题 stream=true -> expert 被触发
# ---------------------------------------------------------------------------
async def test_i7_chat_math_stream(client):
    """I7: 数学问题流式，expert 被触发（流式路径有关键词强制路由）。"""
    before = (await client.get("/stats")).json()

    payload = {
        "model": "dual-model-gateway",
        "messages": [
            {"role": "user", "content": "计算 8 乘以 8 等于多少，给出结果"}
        ],
        "stream": True,
    }
    lines = []
    async with client.stream("POST", "/v1/chat/completions", json=payload) as r:
        assert r.status_code == 200
        async for line in r.aiter_lines():
            lines.append(line)

    after = (await client.get("/stats")).json()
    text = "\n".join(lines)

    assert "data: [DONE]" in text
    # 流式路径 _should_force_deep_think 命中关键词 -> 直接调 expert
    assert after["expert_calls"] >= before["expert_calls"] + 1, (
        f"流式数学问题未触发 expert: before={before['expert_calls']} "
        f"after={after['expert_calls']}"
    )


# ---------------------------------------------------------------------------
# I8 — POST /v1/chat/completions 空消息 -> 400
# ---------------------------------------------------------------------------
async def test_i8_chat_empty_messages(client):
    """I8: messages 为空数组返回 400。"""
    payload = {"model": "dual-model-gateway", "messages": [], "stream": False}
    r = await client.post("/v1/chat/completions", json=payload)
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# I9 — /stats 在请求后计数器递增
# ---------------------------------------------------------------------------
async def test_i9_stats_counter_increment(client):
    """I9: 发起一次 chat 后 total_requests / router_calls 递增。

    规范写「total_requests=1」，但服务可能已有先前请求；这里用 before/after
    增量校验，语义等价且对历史状态鲁棒。
    """
    before = (await client.get("/stats")).json()

    payload = {
        "model": "dual-model-gateway",
        "messages": [{"role": "user", "content": "说一句鼓励的话"}],
        "stream": False,
    }
    r = await client.post("/v1/chat/completions", json=payload)
    assert r.status_code == 200

    after = (await client.get("/stats")).json()
    assert after["total_requests"] >= before["total_requests"] + 1
    assert after["router_calls"] >= before["router_calls"] + 1


# ---------------------------------------------------------------------------
# I10 — GET /v1/models/{invalid_id} -> 404
# ---------------------------------------------------------------------------
async def test_i10_models_invalid_id(client):
    """I10: 不存在的 model_id 返回 404。"""
    r = await client.get("/v1/models/this-model-does-not-exist")
    assert r.status_code == 404
