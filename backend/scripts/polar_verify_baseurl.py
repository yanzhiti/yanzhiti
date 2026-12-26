# -*- coding: utf-8 -*-
"""Polar 接入前提验证 —— 证伪/证实「YANZHITI 的 OpenAIChatModel 会把请求发到
自定义 base_url（即 Polar Gateway）」。

为什么需要这个脚本
------------------
docs/polar_integration_assessment.md 的核心结论是：本项目接入 Polar 零代码改造，
前提是 ``OpenAICredential.base_url`` 真的会被 ``OpenAIChatModel`` 用作请求地址。
本脚本用一个**本地 mock OpenAI-compatible server** 替代 Polar Gateway，
把 credential.base_url 指向它，然后驱动 ``OpenAIChatModel`` 发一条 chat 请求，
断言 mock server 确实收到了请求。若通过，则「零改造接入」前提成立。

这不需要真实部署 Polar，也不依赖 Polar 的具体 task 字段，纯粹验证本项目侧能力。

运行：
    python scripts/polar_verify_baseurl.py
"""
from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

# 把 src 加入路径以便直接运行脚本
import os
import sys

_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from yanzhiticore.credential import OpenAICredential  # noqa: E402
from yanzhiticore.model import OpenAIChatModel  # noqa: E402
from yanzhiticore.message import Msg  # noqa: E402
from yanzhiticore.message._block import TextBlock  # noqa: E402


# ---- 本地 mock OpenAI-compatible server（替代 Polar Gateway） ----
_RECEIVED: dict[str, Any] = {}


class _MockHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        _RECEIVED["path"] = self.path
        _RECEIVED["body"] = body.decode("utf-8", errors="replace")
        # 返回一个最小合法的 OpenAI chat completion 响应
        resp = {
            "id": "chatcmpl-mock",
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "ok-from-gateway"},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        payload = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args: Any) -> None:  # 静默
        pass


def _start_mock(port: int) -> HTTPServer:
    server = HTTPServer(("127.0.0.1", port), _MockHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


async def _main() -> int:
    port = 8731
    server = _start_mock(port)
    base_url = f"http://127.0.0.1:{port}/v1"

    # 关键：构造指向自定义 base_url 的 credential（与 Polar 接入方式完全一致）
    cred = OpenAICredential(api_key="test", base_url=base_url)
    model = OpenAIChatModel(credential=cred, model="polar-proxy-model", stream=False)

    # 模型以消息列表形式调用（与真实 Agent 一致）
    msg = Msg(name="user", role="user", content=[TextBlock(text="ping")])
    resp = await model(messages=[msg])
    # content 为 list[TextBlock]，取首个文本块内容做断言
    blocks = resp.content if hasattr(resp, "content") else []
    text = blocks[0].text if blocks else str(resp)

    server.shutdown()

    # ---- 断言：请求确实到达了自定义 base_url（而非默认 OpenAI 域名） ----
    reached = _RECEIVED.get("path") == "/v1/chat/completions"
    got_expected = "ok-from-gateway" in text

    print("=" * 60)
    print(f"[verify] mock server received path : {_RECEIVED.get('path')}")
    print(f"[verify] model reply               : {text!r}")
    print(f"[verify] request reached base_url  : {reached}")
    print(f"[verify] reply from custom endpoint: {got_expected}")
    print("=" * 60)

    if reached and got_expected:
        print(
            "[PASS] OpenAIChatModel 使用 credential.base_url 作为请求地址。"
            "把 base_url 改为 Polar Gateway 即可零改造接入 Agentic RL。"
        )
        return 0
    print("[FAIL] 请求未到达自定义 base_url，接入前提不成立，需排查。")
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
