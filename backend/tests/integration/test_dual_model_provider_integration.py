# -*- coding: utf-8 -*-
"""YANZHITI04 接入 dual_model_gateway 的端到端测试。

对应 DUAL_MODEL_OPENFUGU_SPEC.md §5.3 的用例 A1-A7。

依赖：
- YANZHITI04 后端运行在 http://localhost:8665
- dual_model_gateway 运行在 http://127.0.0.1:8000（A5 通过 gateway /stats
  增量校验 chat 确实经过 gateway）

恢复策略（规范 R5）：模块级 autouse fixture 在所有用例前记录原始 global 与
default agent 的 active_model，并在所有用例结束后还原 + 删除 dual-model-gateway
provider，确保零残留、可回滚。
"""
import uuid

import httpx
import pytest

BACKEND_URL = "http://localhost:8665"
GATEWAY_URL = "http://127.0.0.1:8000"
# LM Studio 推理慢，chat 给足超时
CHAT_TIMEOUT = 120.0
DEFAULT_AGENT_ID = "default"
PROVIDER_ID = "dual-model-gateway"


# ---------------------------------------------------------------------------
# 模块级生命周期：可达性预检 + 原始状态捕获 + 清理/恢复
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module", autouse=True)
def _backend_lifecycle():
    """预检后端可达、捕获原始 active model、用例结束后还原并清理 provider。"""
    try:
        with httpx.Client(base_url=BACKEND_URL, timeout=10.0) as c:
            eff = c.get("/api/models/active").json()
            glob = c.get("/api/models/active?scope=global").json()
            # 清理上次残留的 dual-model-gateway provider（忽略错误）
            try:
                c.delete(f"/api/models/custom-providers/{PROVIDER_ID}")
            except Exception:
                pass
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"backend not reachable at {BACKEND_URL}: {e}")

    original = {
        "effective": eff.get("active_llm"),  # default agent 级
        "global": glob.get("active_llm"),
    }

    yield original

    # ---- 还原 ----
    try:
        with httpx.Client(base_url=BACKEND_URL, timeout=10.0) as c:
            eff_orig = original.get("effective") or {}
            if eff_orig.get("provider_id"):
                try:
                    c.put(
                        "/api/models/active",
                        json={
                            "provider_id": eff_orig["provider_id"],
                            "model": eff_orig.get("model", ""),
                            "scope": "agent",
                            "agent_id": DEFAULT_AGENT_ID,
                        },
                    )
                except Exception:
                    pass
            glob_orig = original.get("global") or {}
            if glob_orig.get("provider_id"):
                try:
                    c.put(
                        "/api/models/active",
                        json={
                            "provider_id": glob_orig["provider_id"],
                            "model": glob_orig.get("model", ""),
                            "scope": "global",
                        },
                    )
                except Exception:
                    pass
            try:
                c.delete(f"/api/models/custom-providers/{PROVIDER_ID}")
            except Exception:
                pass
    except Exception:
        pass


@pytest.fixture
async def client():
    async with httpx.AsyncClient(
        base_url=BACKEND_URL, timeout=httpx.Timeout(CHAT_TIMEOUT)
    ) as c:
        yield c


# ---------------------------------------------------------------------------
# A1 — 注册 custom provider dual-model-gateway
# ---------------------------------------------------------------------------
async def test_a1_register_provider(client):
    """A1: POST /api/models/custom-providers 注册成功。

    规范偏差：
    1. 规范 §3.6 期望 200，实现返回 201（status_code=201）——这里同时接受。
    2. 规范注册 body 未含 api_key 配置步骤，但 YANZHITI04 的 OpenAIProvider
       默认 require_api_key=True，缺 api_key 时 chat 无法发起；故注册后需
       PUT /{provider_id}/config 配置 api_key（gateway 不校验 auth，任意值即可）。
    """
    payload = {
        "id": PROVIDER_ID,
        "name": "Dual Model Gateway (OpenFugu router)",
        "default_base_url": "http://127.0.0.1:8000/v1",
        "api_key_prefix": "",
        "chat_model": "OpenAIChatModel",
        "models": [{"id": PROVIDER_ID, "name": "Dual Model Gateway"}],
    }
    r = await client.post("/api/models/custom-providers", json=payload)
    assert r.status_code in (200, 201), (
        f"register failed: {r.status_code} {r.text}"
    )
    data = r.json()
    assert data["id"] == PROVIDER_ID
    assert data["base_url"] == "http://127.0.0.1:8000/v1"

    # 配置 api_key（规范遗漏的必要步骤）
    rc = await client.put(
        f"/api/models/{PROVIDER_ID}/config",
        json={"api_key": "lm-studio", "base_url": "http://127.0.0.1:8000/v1"},
    )
    assert rc.status_code == 200, f"config api_key failed: {rc.status_code} {rc.text}"


# ---------------------------------------------------------------------------
# A2 — GET /api/models 包含 dual-model-gateway
# ---------------------------------------------------------------------------
async def test_a2_models_contains_provider(client):
    """A2: 注册后 GET /api/models 列表包含 dual-model-gateway。"""
    r = await client.get("/api/models")
    assert r.status_code == 200
    ids = [p.get("id") for p in r.json()]
    assert PROVIDER_ID in ids


# ---------------------------------------------------------------------------
# A3 — 激活 dual-model-gateway 为 active model
# ---------------------------------------------------------------------------
async def test_a3_activate_model(client):
    """A3: PUT /api/models/active 激活模型。

    规范偏差：规范 body 为 ``{provider_id, model}``，但实现 ``ModelSlotRequest``
    要求 ``scope``（必填）。当前默认 agent 有 agent 级覆盖
    （qiu_lmstudio/qwen/qwen3.5-9b），仅设 scope=global 不会改变 chat 实际
    使用的模型，故这里设 scope=agent + agent_id=default 使 effective 生效。
    """
    payload = {
        "provider_id": PROVIDER_ID,
        "model": PROVIDER_ID,
        "scope": "agent",
        "agent_id": DEFAULT_AGENT_ID,
    }
    r = await client.put("/api/models/active", json=payload)
    assert r.status_code == 200, f"activate failed: {r.status_code} {r.text}"


# ---------------------------------------------------------------------------
# A4 — GET /api/models/active 验证
# ---------------------------------------------------------------------------
async def test_a4_active_model(client):
    """A4: GET /api/models/active (effective) 返回 dual-model-gateway。"""
    r = await client.get("/api/models/active")
    assert r.status_code == 200
    am = r.json()["active_llm"]
    assert am is not None
    assert am["provider_id"] == PROVIDER_ID
    assert am["model"] == PROVIDER_ID


# ---------------------------------------------------------------------------
# A5 — 发起一次 chat（「你好」）—— 关键用例
# ---------------------------------------------------------------------------
async def test_a5_console_chat(client):
    """A5: POST /api/console/chat SSE 流正常，且确实经过 dual_model_gateway。

    通过 gateway /stats 的 total_requests 增量强校验端到端路由：
    YANZHITI04 chat → OpenAIChatModel → dual_model_gateway → LM Studio。
    """
    # gateway 计数前值
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=10.0) as gw:
        before = (await gw.get("/stats")).json()

    payload = {
        "input": [
            {"role": "user", "content": [{"type": "text", "text": "你好"}]}
        ],
        "session_id": f"dual-model-test-{uuid.uuid4().hex[:8]}",
        "user_id": "dual-model-tester",
        "channel": "console",
    }
    data_frames = []
    async with client.stream(
        "POST", "/api/console/chat", json=payload, timeout=CHAT_TIMEOUT
    ) as r:
        assert r.status_code == 200, f"chat HTTP {r.status_code}"
        async for line in r.aiter_lines():
            if line.startswith("data:"):
                data_frames.append(line[len("data:"):].strip())

    # 应收到 SSE data 帧
    assert data_frames, "未收到任何 SSE data 帧"

    combined = " ".join(data_frames)
    # 正常结束标志：completed 状态、in_progress 内容或 [DONE]
    assert (
        '"status":"completed"' in combined
        or '"status": "completed"' in combined
        or "in_progress" in combined
        or "[DONE]" in combined
    ), f"未检测到正常结束标志，最后几帧: {data_frames[-3:]!r}"

    # 强校验：chat 确实经过 dual_model_gateway
    async with httpx.AsyncClient(base_url=GATEWAY_URL, timeout=10.0) as gw:
        after = (await gw.get("/stats")).json()
    assert after["total_requests"] >= before["total_requests"] + 1, (
        f"console chat 未经过 dual_model_gateway: "
        f"before={before['total_requests']} after={after['total_requests']}"
    )


# ---------------------------------------------------------------------------
# A6 — 删除 custom provider
# ---------------------------------------------------------------------------
async def test_a6_delete_provider(client):
    """A6: DELETE /api/models/custom-providers/{id} 返回 200 且列表不再包含。"""
    r = await client.delete(f"/api/models/custom-providers/{PROVIDER_ID}")
    assert r.status_code == 200, f"delete failed: {r.status_code} {r.text}"
    ids = [p.get("id") for p in r.json()]
    assert PROVIDER_ID not in ids


# ---------------------------------------------------------------------------
# A7 — 回滚后 GET /api/models 不含 dual-model-gateway
# ---------------------------------------------------------------------------
async def test_a7_models_not_contains(client):
    """A7: 删除后 GET /api/models 不再包含 dual-model-gateway。"""
    r = await client.get("/api/models")
    assert r.status_code == 200
    ids = [p.get("id") for p in r.json()]
    assert PROVIDER_ID not in ids
