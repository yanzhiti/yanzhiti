# -*- coding: utf-8 -*-
"""``python -m yanzhiti.acp`` 入口。

- ``--self-check``：离线自检（假 agent），打印支持的方法，退出码 0；
- 默认：stdio 服务。需要 ``--agent-module pkg.mod:factory`` 指定既有 agent 工厂
  （本包不新造对话引擎，也不读 provider 配置）。
"""

from __future__ import annotations

import argparse
import importlib
import sys
from typing import Any, Callable, List, Optional, Sequence

from .adapters import EchoAgent, ReactAgentAdapter
from .server import SUPPORTED_METHODS, AcpServer


def _load_factory(spec: str) -> Callable[[], Any]:
    """``pkg.module:factory`` → 可调用对象。"""
    if ":" not in spec:
        raise ValueError("--agent-module must look like 'pkg.module:factory'")
    module_name, attr = spec.split(":", 1)
    module = importlib.import_module(module_name)
    factory = getattr(module, attr, None)
    if not callable(factory):
        raise ValueError(f"{spec} is not callable")
    return factory


def self_check() -> int:
    """不复用真实模型的一次端到端自检。"""
    server = AcpServer(lambda: ReactAgentAdapter(EchoAgent()))
    init = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    if not init or init[0].get("error"):
        print("self-check failed: initialize", init)
        return 1
    new = server.handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "."}})
    session_id = (new[0].get("result") or {}).get("sessionId") if new else None
    if not session_id:
        print("self-check failed: session/new", new)
        return 1
    frames = server.handle({
        "jsonrpc": "2.0", "id": 3, "method": "session/prompt",
        "params": {"sessionId": session_id, "prompt": [{"type": "text", "text": "ping"}]},
    })
    chunks = [f for f in frames if f.get("method") == "session/update"]
    final = [f for f in frames if "result" in f]
    if not chunks or not final or final[-1]["result"].get("stopReason") != "end_turn":
        print("self-check failed: session/prompt", frames)
        return 1
    print("ACP self-check OK")
    print("protocolVersion: 1")
    print("supported methods: " + ", ".join(SUPPORTED_METHODS))
    print(f"streamed chunks: {len(chunks)}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="YanZhiTi minimal ACP server (JSON-RPC 2.0 over stdio)")
    ap.add_argument("--self-check", action="store_true", help="离线自检并打印支持的方法")
    ap.add_argument("--agent-module", default="", help="pkg.module:factory，返回既有 agent 实例")
    ap.add_argument("--list-methods", action="store_true", help="打印支持的方法后退出")
    args = ap.parse_args(argv)

    if args.list_methods:
        print("\n".join(SUPPORTED_METHODS))
        return 0
    if args.self_check:
        return self_check()
    if not args.agent_module:
        print(
            "ACP server needs an agent factory; pass --agent-module pkg.module:factory\n"
            "or run --self-check for an offline smoke test.",
            file=sys.stderr,
        )
        return 2

    agent = _load_factory(args.agent_module)()
    server = AcpServer(lambda: ReactAgentAdapter(agent))

    def _write(line: str) -> None:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()

    server.serve(sys.stdin, _write)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
