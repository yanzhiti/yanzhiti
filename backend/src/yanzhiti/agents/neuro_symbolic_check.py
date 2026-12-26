# -*- coding: utf-8 -*-
"""神经符号校验层（Neuro-Symbolic Verification）—— 蓝图 P1-F。

理论来源（2025 前沿）：
  * 神经符号 AI：纯神经生成易产生"语法合法但结构错误/幻觉"的输出；
    叠加一层轻量符号校验（语法解析 + 约束检查）可显著降低此类错误，
    失败即触发 slow thinking 重生成（呼应双过程：系统2 复核）。
  * 对 YANZHITI：在 post-stream 对最终消息里的代码块（Python/JS）与
    裸 JSON 做一次**标准库级语法校验**，不通过则标记，交由上层决定
    是否触发自验证/重生成。不调用 LLM，零成本。

实现：纯标准库（ast / json / re）。零依赖、默认关闭
（``YANZHITI_NEURO_SYMBOLIC_CHECK_ENABLED=1``）。
"""

from __future__ import annotations

import ast
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"```(\w+)?\n(.*?)```", re.DOTALL)
_JSON_LIKELY_RE = re.compile(r"^\s*[\{\[]")


@dataclass
class CheckResult:
    ok: bool
    issues: list[str]
    checked_blocks: int

    def to_dict(self) -> dict:
        return {"ok": self.ok, "issues": self.issues, "checked_blocks": self.checked_blocks}


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_NEURO_SYMBOLIC_CHECK_ENABLED", False)


def _check_python(code: str) -> Optional[str]:
    try:
        ast.parse(code)
        return None
    except SyntaxError as e:
        return f"Python 语法错误: {e.msg} (行 {e.lineno})"
    except Exception as e:  # noqa: BLE001
        return f"Python 解析异常: {e}"


def _check_json(text: str) -> Optional[str]:
    try:
        json.loads(text)
        return None
    except json.JSONDecodeError as e:
        return f"JSON 解析错误: {e.msg} (位置 {e.pos})"
    except Exception as e:  # noqa: BLE001
        return f"JSON 解析异常: {e}"


def check_output(text: str) -> CheckResult:
    """对一段模型输出做符号校验（代码块 + 裸 JSON）。"""
    issues: list[str] = []
    checked = 0

    for lang, body in _CODE_FENCE_RE.findall(text or ""):
        checked += 1
        lang = (lang or "").lower()
        if lang in ("py", "python"):
            err = _check_python(body)
            if err:
                issues.append(err)
        elif lang in ("json",):
            err = _check_json(body)
            if err:
                issues.append(err)
        # 其他语言暂不校验（需对应解析器）

    # 裸 JSON（无代码块围栏，但整段像 JSON）
    stripped = (text or "").strip()
    if checked == 0 and _JSON_LIKELY_RE.match(stripped):
        checked += 1
        err = _check_json(stripped)
        if err:
            issues.append(err)

    return CheckResult(ok=len(issues) == 0, issues=issues, checked_blocks=checked)


__all__ = [
    "CheckResult",
    "enabled",
    "check_output",
]
