# -*- coding: utf-8 -*-
"""dual_model_gateway 单元测试（不依赖 LM Studio / 网络）.

对应 DUAL_MODEL_OPENFUGU_SPEC.md §5.1 的用例 U1-U10。

注意：``dual_model_gateway/`` 不是 Python 包，模块通过 conftest.py 把源码
目录加入 ``sys.path`` 后直接 import（``from models import ...`` 等）。
"""
import json

import pytest


# ---------------------------------------------------------------------------
# U1 — HealthStatus 默认值
# ---------------------------------------------------------------------------
def test_u1_health_status_defaults():
    """U1: HealthStatus() 默认 status=healthy, router_connected=False."""
    from models import HealthStatus

    h = HealthStatus()
    assert h.status == "healthy"
    assert h.router_connected is False
    assert h.expert_connected is False
    # timestamp 自动填充为正数
    assert isinstance(h.timestamp, float)
    assert h.timestamp > 0


# ---------------------------------------------------------------------------
# U2 — Statistics 默认值
# ---------------------------------------------------------------------------
def test_u2_statistics_defaults():
    """U2: Statistics() 所有计数器为 0."""
    from models import Statistics

    s = Statistics()
    assert s.total_requests == 0
    assert s.router_calls == 0
    assert s.expert_calls == 0
    assert s.tool_calls == 0
    assert s.errors == 0
    assert s.uptime_seconds == 0.0


# ---------------------------------------------------------------------------
# U3 — ChatCompletionRequest 解析 messages 数组格式
# ---------------------------------------------------------------------------
def test_u3_chat_request_array_content():
    """U3: content 以 OpenAI 新格式数组传入时，文本可被提取为字符串."""
    from models import ChatCompletionRequest, ChatMessage

    req = ChatCompletionRequest(
        model="dual-model-gateway",
        messages=[
            ChatMessage(
                role="user",
                content=[{"type": "text", "text": "你好世界"}],
            )
        ],
    )

    msg = req.messages[0]
    assert msg.role == "user"

    # content 保留为数组（OpenAI 新格式）
    content = msg.content
    assert isinstance(content, list)

    # 从数组中提取文本字符串。Pydantic 会把 {"type":"text","text":...}
    # 这种 dict 强制转换为 TextContent 模型，因此需同时兼容 dict 与模型
    # （与 gateway._should_force_deep_think 的处理保持一致）。
    text_parts = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "text":
            text_parts.append(item.get("text", ""))
        elif (
            hasattr(item, "type")
            and getattr(item, "type", None) == "text"
            and hasattr(item, "text")
        ):
            text_parts.append(item.text)
        elif isinstance(item, str):
            text_parts.append(item)
    extracted = " ".join(text_parts)
    assert "你好世界" in extracted
    assert isinstance(extracted, str)


# ---------------------------------------------------------------------------
# U4 — load_config 缺失文件抛 FileNotFoundError
# ---------------------------------------------------------------------------
def test_u4_load_config_missing_file():
    """U4: load_config 找不到文件时抛 FileNotFoundError.

    注：规范写作 ``Config.load_config``，实现中是 config 模块的顶层函数
    ``load_config``（见规范偏差记录）。
    """
    from config import load_config

    with pytest.raises(FileNotFoundError):
        load_config("this_file_does_not_exist_xyz.yaml")


# ---------------------------------------------------------------------------
# U5 — _merge_tools 合并内部+外部工具（内部在前）
# ---------------------------------------------------------------------------
def test_u5_merge_tools_internal_first(gateway):
    """U5: 内部工具（deep_think）排在前面，外部工具在后."""
    from models import Tool, ToolFunction

    external = [
        Tool(function=ToolFunction(name="ext_tool", description="外部工具")),
    ]
    merged = gateway._merge_tools(external)

    # 内部工具定义来自 config.yaml 的 internal_tools
    internal_names = [
        t.get("function", {}).get("name")
        for t in gateway.internal_tools
    ]
    assert "deep_think" in internal_names

    merged_names = [t.get("function", {}).get("name") for t in merged]
    # 内部在前：所有内部工具索引都小于外部工具索引
    assert merged_names.index("deep_think") < merged_names.index("ext_tool")
    # 外部工具存在
    assert "ext_tool" in merged_names
    # 合并总数 = 内部 + 外部
    assert len(merged) == len(gateway.internal_tools) + len(external)


def test_u5_merge_tools_no_external(gateway):
    """U5 补充：无外部工具时仅返回内部工具."""
    merged = gateway._merge_tools(None)
    assert len(merged) == len(gateway.internal_tools)
    assert merged[0].get("function", {}).get("name") == "deep_think"


# ---------------------------------------------------------------------------
# U6 — _should_force_deep_think 数学关键词命中返回 True
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "请计算 123 * 456 的结果",
        "求解方程 x + 2 = 5",
        "推导一下这个公式",
        "证明三角形内角和为 180",
        "what is the result of math 2+2",
        "calculate 5 times 6",
        "solve equation x^2 = 4",
        "compute the sum",
    ],
)
def test_u6_should_force_deep_think_math(gateway, text):
    """U6: 含数学关键词的用户消息返回 True."""
    from models import ChatMessage

    msgs = [ChatMessage(role="user", content=text)]
    assert gateway._should_force_deep_think(msgs) is True


# ---------------------------------------------------------------------------
# U7 — _should_force_deep_think 普通对话返回 False
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "你好，今天天气怎么样",
        "给我讲个笑话",
        "what is your name",
        "谢谢你的帮助",
    ],
)
def test_u7_should_force_deep_think_normal(gateway, text):
    """U7: 普通对话（无数学关键词）返回 False."""
    from models import ChatMessage

    msgs = [ChatMessage(role="user", content=text)]
    assert gateway._should_force_deep_think(msgs) is False


# ---------------------------------------------------------------------------
# U8 — _format_stream_chunk 格式（data: 前缀 + \n\n 后缀）
# ---------------------------------------------------------------------------
def test_u8_format_stream_chunk_format(gateway):
    """U8: 流式块以 'data: ' 开头、'\\n\\n' 结尾，中间是合法 JSON."""
    chunk = gateway._format_stream_chunk(
        "chatcmpl-test123", "dual-model-gateway", "hello"
    )

    assert chunk.startswith("data: ")
    assert chunk.endswith("\n\n")

    # 去掉前缀后缀，剩余应为合法 JSON
    payload = chunk[len("data: "): -len("\n\n")]
    obj = json.loads(payload)
    assert obj["object"] == "chat.completion.chunk"
    assert obj["id"] == "chatcmpl-test123"
    assert obj["model"] == "dual-model-gateway"
    assert obj["choices"][0]["delta"]["content"] == "hello"


# ---------------------------------------------------------------------------
# U9 — _generate_id 1000 次无碰撞
# ---------------------------------------------------------------------------
def test_u9_generate_id_unique(gateway):
    """U9: 连续生成 1000 个 ID 全部唯一，且符合 chatcmpl- 前缀格式."""
    ids = [gateway._generate_id() for _ in range(1000)]

    assert len(set(ids)) == 1000  # 无碰撞
    assert all(i.startswith("chatcmpl-") for i in ids)


# ---------------------------------------------------------------------------
# U10 — Config.load_config 加载 config.yaml 后 router.name
# ---------------------------------------------------------------------------
def test_u10_load_config_real_yaml(gateway):
    """U10: 加载 dual_model_gateway/config.yaml 后 router.name 正确."""
    cfg = gateway.config

    assert cfg.models.router.name == "qwen3.5-0.8b-sft-fable5"
    assert cfg.models.expert.name == "qwen3.8-14b-instruct-turbo-i1"
    assert cfg.models.router.base_url == "http://127.0.0.1:1234/v1"
    assert cfg.gateway.model_name == "dual-model-gateway"
    # internal_tools 中包含 deep_think
    tool_names = [
        t.get("function", {}).get("name") for t in cfg.internal_tools
    ]
    assert "deep_think" in tool_names


# ---------------------------------------------------------------------------
# U11 — _should_skip_deep_think_tool 短消息+无关键词返回 True
# ---------------------------------------------------------------------------
# 修复 OpenFugu Conductor 3B 过度调用 deep_think 的问题：
# 当用户消息短（≤ SKIP_MSG_LEN 字符）且不含数学/推理关键词时，
# gateway 不向 router 传递 deep_think 工具，避免 3B 小模型误判。
@pytest.mark.parametrize(
    "text",
    [
        "你好",
        "嗨",
        "在吗",
        "谢谢",
        "hello",
        "hi",
        "你是谁",
        "今天天气如何",  # 6 字符，短消息
        "给我讲个笑话",   # 7 字符
    ],
)
def test_u11_should_skip_deep_think_tool_short(gateway, text):
    """U11: 短消息（≤ 阈值）+ 无数学关键词 → 返回 True（跳过 deep_think 工具）."""
    from models import ChatMessage

    msgs = [ChatMessage(role="user", content=text)]
    assert gateway._should_skip_deep_think_tool(msgs) is True


@pytest.mark.parametrize(
    "text",
    [
        # 含数学关键词 → 不跳过（force_deep_think 会处理，但这里也返回 False）
        "计算 2+2",
        "求解方程",
        # 长消息（> 阈值）→ 不跳过，让 router 决定
        "请帮我分析一下这个复杂的问题，我需要一个详细的推理过程来理解它",
        "what is your name please tell me more about yourself today",
    ],
)
def test_u11_should_skip_deep_think_tool_negative(gateway, text):
    """U11: 含关键词或长消息 → 返回 False（仍传 deep_think 工具给 router）."""
    from models import ChatMessage

    msgs = [ChatMessage(role="user", content=text)]
    assert gateway._should_skip_deep_think_tool(msgs) is False


# ---------------------------------------------------------------------------
# U12 — _filter_deep_think_tool 从 tools 列表中过滤掉 deep_think
# ---------------------------------------------------------------------------
def test_u12_filter_deep_think_tool_removes_only_deep_think(gateway):
    """U12: _filter_deep_think_tool 只移除 deep_think，保留其他工具."""
    from models import Tool, ToolFunction

    external = [
        Tool(function=ToolFunction(name="ext_tool", description="外部工具")),
        Tool(function=ToolFunction(name="another_tool", description="另一个")),
    ]
    merged = gateway._merge_tools(external)
    # 确认合并后含 deep_think
    names_before = [t.get("function", {}).get("name") for t in merged]
    assert "deep_think" in names_before
    assert "ext_tool" in names_before

    filtered = gateway._filter_deep_think_tool(merged)
    names_after = [t.get("function", {}).get("name") for t in filtered]
    assert "deep_think" not in names_after
    # 其他工具保留
    assert "ext_tool" in names_after
    assert "another_tool" in names_after
    assert len(filtered) == len(merged) - 1
