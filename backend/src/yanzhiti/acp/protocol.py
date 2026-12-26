# -*- coding: utf-8 -*-
"""JSON-RPC 2.0 基础件（只做 ACP 需要的那一小部分）。"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

#: 标准 JSON-RPC 2.0 错误码
ERR_PARSE = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL = -32603


class JsonRpcError(Exception):
    """可携带 JSON-RPC 错误码与 data 的异常。"""

    def __init__(self, code: int, message: str, data: Optional[Any] = None) -> None:
        super().__init__(message)
        self.code = int(code)
        self.message = str(message)
        self.data = data

    def to_error(self) -> Dict[str, Any]:
        err: Dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        return err


def parse_message(line: str) -> Dict[str, Any]:
    """把一行文本解析成 JSON-RPC 对象；非法 JSON 抛 -32700。"""
    try:
        obj = json.loads(line.lstrip("\ufeff"))
    except (TypeError, ValueError) as exc:
        raise JsonRpcError(ERR_PARSE, "Parse error", {"detail": str(exc)}) from exc
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0":
        raise JsonRpcError(ERR_INVALID_REQUEST, "Invalid Request", {"detail": "jsonrpc must be '2.0'"})
    if "method" not in obj:
        raise JsonRpcError(ERR_INVALID_REQUEST, "Invalid Request", {"detail": "missing method"})
    return obj


def ok_response(msg_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def error_response(msg_id: Any, err: JsonRpcError) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": err.to_error()}


def notification(method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "method": method, "params": params}


def dumps(obj: Dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False)
