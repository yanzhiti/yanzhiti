# -*- coding: utf-8 -*-
"""B2 修复能力：启发式补丁 + 本地模型补丁（不联网、不烧云）。

两条路径
--------
1. ``heuristic_patch``：``--no-llm`` 启发式。只做"可由失败断言机械推导"的最小改动，
   例如测试断言 ``assert "<literal>" in SOME_LIST`` 时，把该字面量补进模块级集合。
   推导不出就返回 ``None`` + 原因，绝不做猜测性乱改。
2. ``llm_patch``：调用**本机** llama-server（默认 ``http://127.0.0.1:1234/v1``，
   即 rsi_daemon_launch_spec.FALLBACK_BASE_URL）。只允许 loopback，远程/云端一律拒绝。

两条路径都不写入仓库：补丁只作用于调用方给的临时副本。
"""

from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

LOCAL_BASE_URL = "http://127.0.0.1:1234/v1"
LOCAL_MODEL = "t1"

_ASSERT_MEMBER_RE = re.compile(r'assert\s+"([^"]{1,200})"\s+in\s+([A-Za-z_][\w.]*)')


# ------------------------------------------------------------------ 端点探测


def probe_local_endpoint(base_url: str = LOCAL_BASE_URL, timeout: float = 1.0) -> Dict[str, Any]:
    """只探测 loopback 端点连通性；非 loopback 直接判为不允许。"""
    parsed = urlparse(base_url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if host not in ("127.0.0.1", "localhost", "::1"):
        return {
            "ok": False,
            "error": f"refused_non_loopback_endpoint: {host}",
            "requires": "a loopback llama-server base_url (e.g. http://127.0.0.1:1234/v1)",
        }
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return {"ok": True, "error": "", "host": host, "port": port}
    except OSError as exc:
        return {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "requires": f"start a local llama-server listening on {host}:{port}",
        }
    finally:
        sock.close()


# ------------------------------------------------------------------ 启发式补丁


def _find_assign_block(text: str, name: str) -> Optional[Tuple[int, int]]:
    """定位模块级 ``NAME = ( ... )`` 或 ``NAME = [ ... ]`` 的字符区间（含结束符）。"""
    m = re.search(rf"^{re.escape(name)}\s*=\s*([\(\[])", text, re.MULTILINE)
    if not m:
        return None
    open_ch = m.group(1)
    close_ch = ")" if open_ch == "(" else "]"
    start = m.start()
    depth = 0
    for i in range(m.end() - 1, len(text)):
        ch = text[i]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return start, i + 1
    return None


def heuristic_patch(
    module_text: str,
    test_text: str,
    *,
    module_name: str = "",
) -> Tuple[Optional[str], str]:
    """返回 ``(new_module_text | None, reason)``。

    规则 R1（membership）：测试里有 ``assert "<lit>" in <NAME>``，
    且模块里存在模块级 ``NAME = (...)`` / ``NAME = [...]`` → 把 ``<lit>`` 追加进去。
    """
    asserts = _ASSERT_MEMBER_RE.findall(test_text or "")
    if not asserts:
        return None, "no_membership_assertion_found"

    for literal, dotted in asserts:
        name = dotted.split(".")[-1]
        span = _find_assign_block(module_text, name)
        if span is None:
            continue
        start, end = span
        block = module_text[start:end]
        if f'"{literal}"' in block or f"'{literal}'" in block:
            continue  # 已经在集合里，规则不适用
        insert_at = block.rstrip().rfind(")")
        if insert_at < 0:
            insert_at = block.rstrip().rfind("]")
        if insert_at < 0:
            continue
        new_block = block[:insert_at].rstrip() + f'\n    "{literal}",\n' + block[insert_at:]
        return module_text[:start] + new_block + module_text[end:], f"r1_membership:{name}"

    return None, "membership_rule_not_applicable"


# --------------------------------------------------------------- 输出解析层


_FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)[ \t]*\n(.*?)```", re.S)
_TABLE_RE = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)
_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:\-|]+\|\s*$", re.MULTILINE)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CODE_START_RE = re.compile(r"^(?:import\s+\w|from\s+\w+\s+import|def\s+\w+\s*\(|class\s+\w+|@\w+|#|_?\w+\s*=|__all__)", re.MULTILINE)


def _is_python_source(code: str) -> bool:
    """粗略判定是否为可编译的 Python 模块。"""
    if not code or not code.strip():
        return False
    try:
        compile(code, "<model_output>", "exec")
        return True
    except SyntaxError:
        return False


def _score_python_block(code: str) -> int:
    score = 0
    if "def " in code or "class " in code:
        score += 3
    if re.search(r"^(import|from)\s", code, re.MULTILINE):
        score += 2
    if _is_python_source(code):
        score += 5
    if _TABLE_RE.search(code):
        score -= 5
    return score


def _trim_prose(text: str) -> str:
    """去掉首尾解释文字：从第一行像代码的地方起，到最后一个像代码的块结束。"""
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if _CODE_START_RE.match(line.strip()):
            start = i
            break
    if start is None:
        return ""
    return "\n".join(lines[start:])


def _outermost_def_or_class(text: str) -> str:
    """从整段里截取最外层 def/class 到文件末尾可编译的最长前缀。"""
    m = re.search(r"^(?:@[\w.]+(?:\([^)]*\))?\s*\n)*(?:async\s+def|def|class)\s+\w+", text, re.MULTILINE)
    if not m:
        return ""
    candidate = text[m.start():]
    lines = candidate.splitlines()
    for end in range(len(lines), 0, -1):
        chunk = "\n".join(lines[:end]) + "\n"
        if _is_python_source(chunk):
            return chunk
    return ""


def extract_python_module(text: str) -> Tuple[Optional[str], str]:
    """从模型输出里稳健抽取 Python 模块。

    返回 ``(code | None, reason)``，reason 细分用于失败归因：
    - ``empty_output``            空/纯空白
    - ``markdown_table_only``     只有 markdown 表格
    - ``no_python_fence``         有围栏但都不像 Python
    - ``prose_only``              去首尾解释后仍无可编译代码
    - ``ok:fence`` / ``ok:trim`` / ``ok:outermost``  成功路径
    """
    raw = (text or "").strip()
    if not raw:
        return None, "empty_output"

    if "CANNOT_FIX" in raw and not re.search(r"^\s*(def|class|import|from)\s", raw, re.MULTILINE):
        return None, "cannot_fix"

    if _TABLE_SEP_RE.search(raw) and not re.search(r"^\s*(def|class|import|from)\s", raw, re.MULTILINE):
        return None, "markdown_table_only"

    # 1) 优先 ```python 围栏，其次任意围栏里最像 Python 的块
    fenced = _FENCE_RE.findall(raw)
    if fenced:
        python_fenced = [(lang.lower(), body) for lang, body in fenced if lang.lower() in ("python", "py", "")]
        pool = python_fenced or fenced
        best = max(pool, key=lambda lb: _score_python_block(lb[1]))[1]
        if _is_python_source(best) and _score_python_block(best) > 0:
            return best, "ok:fence"

    # 2) 整段去前后解释文字
    trimmed = _trim_prose(raw)
    if trimmed and _is_python_source(trimmed):
        return trimmed, "ok:trim"

    # 3) 最外层 def/class 起止
    outermost = _outermost_def_or_class(trimmed or raw)
    if outermost and _is_python_source(outermost):
        return outermost, "ok:outermost"

    if fenced:
        return None, "no_python_fence"
    return None, "prose_only"


# ----------------------------------------------------------- 函数级补丁（大文件）


_TRACEBACK_FUNC_RE = re.compile(r":\d+:?\s+in\s+([A-Za-z_]\w*)")


def find_target_function(failure_text: str) -> Optional[str]:
    """从 pytest 堆栈里取目标函数名（形如 ``file.py:82 in split_target_terms``）。"""
    m = _TRACEBACK_FUNC_RE.search(failure_text or "")
    return m.group(1) if m else None


def guess_function_from_failure(
    module_text: str,
    failure_text: str,
    test_text: str = "",
) -> Optional[str]:
    """推断"该修哪个函数"。

    优先级：
    1. traceback 里的 ``file.py:NN in func``；
    2. FAILED 断言行里被调用、且真在本模块存在的标识符；
    3. 测试文件里出现次数最多、且真在本模块存在的函数名（覆盖"断言只读字段、
       不直接调用被测函数"的情况）。
    """
    candidates: List[str] = []
    tb = find_target_function(failure_text)
    if tb:
        candidates.append(tb)

    # 只看断言/traceback 区域，避免把测试名、路径当成函数
    for line in (failure_text or "").splitlines():
        s = line.strip()
        if not (s.startswith(">") or s.startswith("assert") or s.startswith("E ")):
            continue
        for name in re.findall(r"\b([A-Za-z_]\w*)\s*\(", s):
            if name in ("assert", "print", "len", "str", "int", "set", "list", "dict", "isinstance"):
                continue
            if name not in candidates:
                candidates.append(name)

    for name in candidates:
        src, _ = extract_function_source(module_text, name)
        if src:
            return name

    # 3) 兜底：按测试文件里的出现频次挑模块内真实存在的函数
    if test_text:
        import ast as _ast

        try:
            tree = _ast.parse(module_text)
        except SyntaxError:
            return None
        scored: List[Tuple[int, str]] = []
        for node in tree.body:
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                hits = len(re.findall(rf"\b{re.escape(node.name)}\b", test_text))
                if hits:
                    scored.append((hits, node.name))
        if scored:
            scored.sort(reverse=True)
            return scored[0][1]
    return None


def extract_function_source(module_text: str, name: str) -> Tuple[Optional[str], Optional[Tuple[int, int]]]:
    """按 AST 取出顶层/类内函数的源码片段与行区间（1-based，含 end_lineno）。"""
    import ast

    try:
        tree = ast.parse(module_text)
    except SyntaxError:
        return None, None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
            end = getattr(node, "end_lineno", None)
            if not end:
                return None, None
            lines = module_text.splitlines()
            return "\n".join(lines[start - 1:end]), (start, end)
    return None, None


_PROMPT_FUNC_STAGE1 = """你是代码修复器。只修复下面这一个函数。

严格要求：
1. 只输出**这一个函数**的完整源码（含 def 行与函数体，保留原有缩进）。
2. 不要输出 import、其他函数、解释文字、markdown 表格。
3. 不要续写；不要输出任何代码以外的内容。
4. 无法修复时只输出一行：# CANNOT_FIX

失败信息：
{failure}

【以下为旧函数，只能阅读】
----- BEGIN OLD FUNCTION -----
{func_src}
----- END OLD FUNCTION -----
现在输出修复后的完整函数：
"""

_PROMPT_FUNC_STAGE2 = """你上一次的输出不能被用作该函数的替换，原因：{prev_reason}。
上一次输出片段：{prev_snippet}

严格要求：只输出**这一个函数**的完整源码（含 def 行，保留缩进），不要解释、不要表格、不要其他函数。

失败信息：
{failure}

【以下为旧函数，只能阅读】
----- BEGIN OLD FUNCTION -----
{func_src}
----- END OLD FUNCTION -----
现在输出修复后的完整函数：
"""


def build_function_prompt(
    stage: int,
    func_src: str,
    failure_text: str,
    *,
    prev_output: str = "",
    prev_reason: str = "",
) -> str:
    failure = failure_text[-1500:]
    if stage <= 1:
        return _PROMPT_FUNC_STAGE1.format(failure=failure, func_src=func_src[-6000:])
    return _PROMPT_FUNC_STAGE2.format(
        prev_reason=prev_reason or "unknown",
        prev_snippet=(prev_output or "")[:400].replace("\n", "\\n"),
        failure=failure,
        func_src=func_src[-6000:],
    )


def replace_function(module_text: str, name: str, new_func_src: str) -> Optional[str]:
    """把模块里的 name 函数替换成 new_func_src；行数不同也能正确拼接。"""
    _, span = extract_function_source(module_text, name)
    if not span:
        return None
    start, end = span
    lines = module_text.splitlines()
    return "\n".join(lines[:start - 1] + [new_func_src.rstrip("\n")] + lines[end:]) + "\n"


def llm_patch_function(
    module_text: str,
    function_name: str,
    failure_text: str,
    *,
    stage: int = 1,
    prev_output: str = "",
    prev_reason: str = "",
    base_url: str = LOCAL_BASE_URL,
    model: str = LOCAL_MODEL,
    timeout: float = 120.0,
    max_tokens: int = 1024,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """函数级修复：只让模型重写一个函数，再替换回模块。"""
    func_src, span = extract_function_source(module_text, function_name)
    if not func_src:
        return None, {"error": f"target_function_not_found:{function_name}", "tokens": 0, "elapsed_ms": 0}

    code, meta = _post_chat(
        build_function_prompt(
            stage, func_src, failure_text,
            prev_output=prev_output, prev_reason=prev_reason,
        ),
        base_url=base_url,
        model=model,
        timeout=timeout,
        max_tokens=max_tokens,
        stage=stage,
    )
    if not code:
        return None, meta
    func_replacement, reason = _extract_function(code, function_name)
    if not func_replacement:
        meta = dict(meta)
        meta["error"] = f"model_output_not_python_function:{reason}"
        meta["extract_reason"] = reason
        return None, meta
    new_module = replace_function(module_text, function_name, func_replacement)
    if new_module is None:
        meta = dict(meta)
        meta["error"] = f"replace_function_failed:{function_name}"
        return None, meta
    return new_module, meta


def _extract_function(code: str, name: str) -> Tuple[Optional[str], str]:
    """从（可能含噪声的）输出里取出名为 name 的函数源码。"""
    src, reason = extract_python_module(code)
    if not src:
        return None, reason
    lines = src.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(rf"^\s*(?:async\s+)?def\s+{re.escape(name)}\s*\(", line):
            start = i
            break
    if start is None:
        # 允许输出里函数体被整体缩进（模型把函数包在 class/if 里）
        for i, line in enumerate(lines):
            if re.search(rf"(?:async\s+)?def\s+{re.escape(name)}\s*\(", line):
                start = i
                break
    if start is None:
        return None, "no_matching_function"
    # 找到同缩进的结束：直到遇到缩进 <= 起始缩进的新 def/class 或文件结束
    base_indent = len(lines[start]) - len(lines[start].lstrip())
    end = len(lines)
    for j in range(start + 1, len(lines)):
        line = lines[j]
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        if indent <= base_indent:
            end = j
            break
    return "\n".join(lines[start:end]).rstrip() + "\n", "ok"


def _post_chat(
    prompt: str,
    *,
    base_url: str,
    model: str,
    timeout: float,
    max_tokens: int,
    stage: int,
) -> Tuple[Optional[str], Dict[str, Any]]:
    parsed = urlparse(base_url)
    if (parsed.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        return None, {"error": "refused_non_loopback_endpoint", "tokens": 0, "elapsed_ms": 0, "raw_output": ""}

    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        return None, {
            "error": f"{type(exc).__name__}: {exc}",
            "tokens": 0,
            "elapsed_ms": int((time.time() - started) * 1000),
            "raw_output": "",
        }

    usage = body.get("usage") or {}
    tokens = int(usage.get("total_tokens") or 0)
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None, {
            "error": "malformed_response: no choices[0].message.content",
            "tokens": tokens,
            "elapsed_ms": int((time.time() - started) * 1000),
            "raw_output": "",
        }

    code, reason = extract_python_module(content)
    return code, {
        "error": "" if code else f"model_output_not_python_module:{reason}",
        "extract_reason": reason,
        "tokens": tokens,
        "elapsed_ms": int((time.time() - started) * 1000),
        "raw_output": (content or "")[:600],
        "stage": stage,
    }


# --------------------------------------------------------------- 本地模型补丁

_PROMPT_STAGE1 = """你是代码修复器。任务：修复一个 pytest 断言失败。

严格要求：
1. 输出**完整 Python 模块**，必须从文件第 1 行开始（通常是 import / from / 注释 / def / class）。
2. 这是"重写整个文件"，**不是续写**。旧代码只是给你阅读的，绝对不要从旧代码中间接着写。
3. 不要输出解释、不要 markdown 表格、不要在代码前后加任何文字。
4. 如果你确实无法修复，只输出一行：# CANNOT_FIX

失败信息：
{failure}

【以下为旧代码，只能阅读，禁止续写】
----- BEGIN OLD FILE -----
{module}
----- END OLD FILE -----
现在从第 1 行开始输出完整的新文件：
"""

_PROMPT_STAGE2 = """你上一次的输出不是合法 Python 模块，原因：{prev_reason}。
上一次输出片段：{prev_snippet}

严格要求（重试）：
1. 输出**完整 Python 模块**，从文件第 1 行开始。
2. 不要续写旧代码，不要输出解释或表格。
3. 无法修复时只输出一行：# CANNOT_FIX

失败信息：
{failure}

【以下为旧代码，只能阅读，禁止续写】
----- BEGIN OLD FILE -----
{module}
----- END OLD FILE -----
现在从第 1 行开始输出完整的新文件：
"""


def build_prompt(
    stage: int,
    module_text: str,
    failure_text: str,
    *,
    prev_output: str = "",
    prev_reason: str = "",
) -> str:
    """stage=1 首条 prompt；stage>=2 带上次失败原因的重试 prompt。"""
    failure = failure_text[-1500:]
    module = module_text[-6000:]
    if stage <= 1:
        return _PROMPT_STAGE1.format(failure=failure, module=module)
    return _PROMPT_STAGE2.format(
        prev_reason=prev_reason or "unknown",
        prev_snippet=(prev_output or "")[:400].replace("\n", "\\n"),
        failure=failure,
        module=module,
    )


def llm_patch(
    module_text: str,
    failure_text: str,
    *,
    stage: int = 1,
    prev_output: str = "",
    prev_reason: str = "",
    base_url: str = LOCAL_BASE_URL,
    model: str = LOCAL_MODEL,
    timeout: float = 120.0,
    max_tokens: int = 1024,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """调用本地 llama-server 生成补丁；只允许 loopback。"""
    parsed = urlparse(base_url)
    if (parsed.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        return None, {"error": "refused_non_loopback_endpoint", "tokens": 0, "elapsed_ms": 0}

    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": max_tokens,
        "messages": [
            {
                "role": "user",
                "content": build_prompt(
                    stage, module_text, failure_text,
                    prev_output=prev_output, prev_reason=prev_reason,
                ),
            }
        ],
    }
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        return None, {
            "error": f"{type(exc).__name__}: {exc}",
            "tokens": 0,
            "elapsed_ms": int((time.time() - started) * 1000),
            "raw_output": "",
        }

    usage = body.get("usage") or {}
    tokens = int(usage.get("total_tokens") or 0)
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return None, {
            "error": "malformed_response: no choices[0].message.content",
            "tokens": tokens,
            "elapsed_ms": int((time.time() - started) * 1000),
            "raw_output": "",
        }

    code, reason = extract_python_module(content)
    meta = {
        "error": "" if code else f"model_output_not_python_module:{reason}",
        "extract_reason": reason,
        "tokens": tokens,
        "elapsed_ms": int((time.time() - started) * 1000),
        "raw_output": (content or "")[:600],
        "stage": stage,
    }
    return code, meta
