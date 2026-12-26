"""
Supervisor 双模型路由网关 — 主管拍板，下属干活

架构：集中式 Supervisor 路由（禁止模型间互相商量）
  ├─ 意图识别路由(Supervisor)：简单→模型A(轻量)，复杂→模型B(深度推理)
  ├─ 模型A：MiniCPM5-2B（Q8_0）—— 秒回简单任务，保留6轮历史
  ├─ 模型B：Qwen3.8-14B（Q5_K_M）—— Step-by-Step + JSON 工具调用，保留3轮历史
  └─ 高容错：模型B超时/报错 → 兜底返回友好提示，绝不崩溃；信号量限流防 OOM

用法：
    python main.py            # 读取 config.yaml，默认端口 8600

对外接口：POST /v1/chat/completions （OpenAI 兼容，支持流式）
    { "messages": [...], "stream": true/false, "session_id": "abc" }
    - 不传 session_id：按 session_id 隔离历史；传 force_model 可强制指定 A/B。
"""

import asyncio
import hashlib
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

import httpx
import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

# ======================================================================
# 配置加载
# ======================================================================

def _load_config() -> dict:
    path = os.path.join(os.path.dirname(__file__), "config.yaml")
    with open(path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    # 允许环境变量覆盖（便于部署时切换引擎）
    env_map = {
        "SUPERVISOR_A_URL": ("model_a", "base_url"),
        "SUPERVISOR_A_NAME": ("model_a", "name"),
        "SUPERVISOR_A_KEY": ("model_a", "api_key"),
        "SUPERVISOR_B_URL": ("model_b", "base_url"),
        "SUPERVISOR_B_NAME": ("model_b", "name"),
        "SUPERVISOR_B_KEY": ("model_b", "api_key"),
        "SUPERVISOR_PORT": ("server", "port"),
    }
    for env, (sec, key) in env_map.items():
        if env in os.environ:
            val = os.environ[env]
            try:
                val = int(val)
            except (ValueError, TypeError):
                pass
            cfg.setdefault(sec, {})[key] = val
    return cfg


# ======================================================================
# 独立 System Prompt 规范
# ======================================================================

SYSTEM_PROMPT_A = """你是一个轻量级响应助手。规则：
1. 回答要简短、直接，一句话能说完就不要展开。
2. 严禁进行复杂的逻辑推演、多步推理或尝试调用任何外部工具/函数。
3. 若用户提出的问题明显超出你的能力（复杂计算、写代码、长文分析），
   请直接告诉用户"这个问题较复杂，已升级给高级引擎处理"，然后结束回答。
不要在回答中出现 JSON 函数调用或 tool_calls。"""

SYSTEM_PROMPT_B = """你是一个高级 Agent 引擎。规则：
1. 处理复杂问题时必须 Step-by-Step 思考：先拆解问题，再逐步求解，最后给出清晰结论。
2. 如果需要调用外部工具/函数，必须严格按如下 JSON 格式输出一条 Function Calling 指令：
   {"tool_calls": [{"name": "<函数名>", "arguments": <JSON对象>}]}
   且除了该 JSON 外不要输出多余解释。
3. 对于代码生成：给出完整可运行的代码，并简要解释关键步骤。
4. 对于长文本总结/分析：先给出结论性的摘要，再按要点展开。
5. 用中文回答。"""


# ======================================================================
# 请求 / 会话模型
# ======================================================================

class ChatMessage(BaseModel):
    role: str
    content: Optional[str] = ""


class ChatRequest(BaseModel):
    model: Optional[str] = None
    messages: List[ChatMessage]
    stream: Optional[bool] = False
    session_id: Optional[str] = None
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    force_model: Optional[str] = None  # "a" / "b" 强制路由
    tools: Optional[Any] = None


class Supervisor:
    """主管：意图识别 + 双模型异步并发 + 历史隔离 + 兜底。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.gw = cfg["gateway"]
        self.ma = cfg["model_a"]
        self.mb = cfg["model_b"]
        self.rt = cfg["routing"]
        self._isolate = self.gw.get("isolate_sessions", True)

        # 每模型并发信号量（OOM / 打爆引擎防护）
        self._sem_a = asyncio.Semaphore(int(self.gw["concurrency"]))
        self._sem_b = asyncio.Semaphore(int(self.gw["concurrency"]))

        # 会话历史隔离：session_id -> {"a": [msgs], "b": [msgs]}
        self._sessions: Dict[str, Dict[str, List[dict]]] = {}

        # 异步客户端池
        self._client_a = httpx.AsyncClient(
            base_url=self.ma["base_url"],
            timeout=httpx.Timeout(self.ma["timeout"]),
            headers={"Authorization": f"Bearer {self.ma.get('api_key','')}"},
        )
        self._client_b = httpx.AsyncClient(
            base_url=self.mb["base_url"],
            timeout=httpx.Timeout(self.mb["timeout"]),
            headers={"Authorization": f"Bearer {self.mb.get('api_key','')}"},
        )

        # 统计
        self._stats = {"total": 0, "to_a": 0, "to_b": 0, "b_fail": 0, "b_fallback": 0}

    async def close(self) -> None:
        await self._client_a.aclose()
        await self._client_b.aclose()

    # ── 会话管理 ─────────────────────────────────────────────
    def _session_key(self, req: ChatRequest) -> str:
        if self._isolate and req.session_id:
            return req.session_id
        # 无 session_id：用消息内容哈希生成无状态 key（手动带一轮历史也能续接）
        blob = json.dumps(
            [m.model_dump() for m in req.messages], ensure_ascii=False
        )
        return "stateless:" + hashlib.md5(blob.encode("utf-8")).hexdigest()[:16]

    def _history(self, model_key: str, req: ChatRequest) -> List[dict]:
        """取某个模型的会话历史（消息原始格式，去掉此前注入的 system 开头）。"""
        key = self._session_key(req)
        sess = self._sessions.setdefault(key, {"a": [], "b": []})
        return sess[model_key]

    def _remember(self, model_key: str, key: str, user_msg: str, reply: str,
                  rounds: int) -> None:
        sess = self._sessions.setdefault(key, {"a": [], "b": []})
        lst = sess[model_key]
        lst.append({"role": "user", "content": user_msg})
        if reply:
            lst.append({"role": "assistant", "content": reply})
        # 按轮数裁剪（每轮=1条user+1条assistant => 2N条）
        keep = rounds * 2
        if len(lst) > keep:
            sess[model_key] = lst[-keep:]

    # ── 意图识别（Supervisor 拍板）────────────────────────────
    def _classify(self, user_msg: str) -> str:
        """返回 "a" 或 "b"。"""
        if user_msg is None:
            user_msg = ""
        text = user_msg.strip()

        # 长文本默认复杂（长文本总结）
        if len(text) >= int(self.rt.get("complex_min_chars", 200)):
            return "b"
        low = text.lower()
        # 命中复杂关键词 → B
        for kw in self.rt.get("complex_keywords", []):
            if kw.lower() in low:
                return "b"
        # 命中简单关键词 → A
        for kw in self.rt.get("simple_keywords", []):
            if kw.lower() in low:
                return "a"
        # 默认走轻量模型 A（秒回优先）
        return "a"

    # ── 底层模型调用 ─────────────────────────────────────────
    def _build_messages(self, model_key: str, history: List[dict],
                        user_msg: str) -> List[dict]:
        system = SYSTEM_PROMPT_A if model_key == "a" else SYSTEM_PROMPT_B
        rounds = self.ma["history_rounds"] if model_key == "a" else self.mb["history_rounds"]
        trimmed = history[-rounds * 2:]
        return [{"role": "system", "content": system}] + trimmed + [
            {"role": "user", "content": user_msg}
        ]

    async def _call(self, model_key: str, messages: List[dict],
                    temperature: float, max_tokens: int,
                    stream: bool) -> Any:
        """异步调用模型。返回 httpx 响应对象（stream 时为流对象）。"""
        m = self.ma if model_key == "a" else self.mb
        client = self._client_a if model_key == "a" else self._client_b
        payload: dict = {
            "model": m["name"],
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        }
        resp = await client.post("/chat/completions", json=payload)
        resp.raise_for_status()
        return resp

    def _extract_text(self, resp: httpx.Response) -> str:
        data = resp.json()
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError):
            return ""
        content = msg.get("content") or ""
        # 忽略纯工具调用（除非无文本）
        if not content.strip() and msg.get("tool_calls"):
            return json.dumps(msg["tool_calls"], ensure_ascii=False)
        return content

    async def complete(self, req: ChatRequest, msgs: List[dict],
                       model_key: str) -> str:
        temp = req.temperature if req.temperature is not None else float(self.gw["temperature"])
        mtok = req.max_tokens if req.max_tokens else int(self.gw["max_tokens"])
        sem = self._sem_a if model_key == "a" else self._sem_b
        async with sem:
            resp = await self._call(model_key, msgs, temp, mtok, stream=False)
        return self._extract_text(resp)

    async def complete_with_fallback(self, req: ChatRequest, msgs: List[dict],
                                     user_msg: str, model_key: str) -> tuple:
        """非流式：执行模型调用，模型 B 失败时兜底，返回 (text, actual_model_key)。"""
        key = self._session_key(req)
        if model_key == "b":
            self._stats["to_b"] += 1
            try:
                text = await self.complete(req, msgs, "b")
                self._remember("b", key, user_msg, text, self.mb["history_rounds"])
                return text, "b"
            except Exception as e:
                self._stats["b_fail"] += 1
                if self.mb.get("fallback_to_a", True):
                    self._stats["b_fallback"] += 1
                    msgs_a = self._build_messages("a", self._history("a", req), user_msg)
                    text_a = await self.complete(req, msgs_a, "a")
                    self._remember("a", key, user_msg, text_a, self.ma["history_rounds"])
                    return text_a, "a"
                detail = str(e) if self.mb.get("expose_error") else "上游复杂推理引擎暂时不可用"
                return (f"[supervisor] 高级引擎未能处理你的请求，请稍后重试。"
                        f"({detail[:120]})"), "b"
        # 模型 A
        self._stats["to_a"] += 1
        text = await self.complete(req, msgs, "a")
        self._remember("a", key, user_msg, text, self.ma["history_rounds"])
        return text, "a"

    # ── 流式：转发上游 SSE 块 ─────────────────────────────────
    async def stream(self, req: ChatRequest, msgs: List[dict],
                     model_key: str):
        """异步生成器：透传模型 A/B 的 SSE 流，遇 B 失败返回友好错误流。"""
        chat_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())
        key = self._session_key(req)

        def sse_done_chunk() -> str:
            return 'data: [DONE]\n\n'

        def sse_text_chunk(content: str, mdl: str) -> str:
            chunk = {
                "id": chat_id, "object": "chat.completion.chunk", "created": created,
                "model": mdl,
                "choices": [{"index": 0, "delta": {"content": content},
                             "finish_reason": None}],
            }
            return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"

        def sse_error_chunk(text: str, mdl: str) -> str:
            chunk = {
                "id": chat_id, "object": "chat.completion.chunk", "created": created,
                "model": mdl,
                "choices": [{"index": 0, "delta": {"content": text},
                             "finish_reason": "stop"}],
            }
            return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"

        mdl_name = (self.ma if model_key == "a" else self.mb)["name"]

        try:
            temp = req.temperature if req.temperature is not None else float(self.gw["temperature"])
            mtok = req.max_tokens if req.max_tokens else int(self.gw["max_tokens"])
            sem = self._sem_a if model_key == "a" else self._sem_b
            async with sem:
                async with self._call(model_key, msgs, temp, mtok, stream=True) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[len("data:"):].strip()
                        if data == "[DONE]":
                            break
                        try:
                            obj = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        # 透传文本增量
                        choices = obj.get("choices") or []
                        if choices:
                            delta = choices[0].get("delta") or {}
                            content = delta.get("content")
                            if content:
                                yield sse_text_chunk(content, mdl_name)
                            # 模型 B 的工具调用增量也透传（保留 Function Calling）
                            tc = delta.get("tool_calls")
                            if tc:
                                tc_chunk = {
                                    "id": chat_id, "object": "chat.completion.chunk",
                                    "created": created, "model": mdl_name,
                                    "choices": [{"index": 0,
                                                 "delta": {"tool_calls": tc},
                                                 "finish_reason": None}],
                                }
                                yield f"data: {json.dumps(tc_chunk, ensure_ascii=False)}\n\n"
        except Exception as e:
            # 模型 B 超时/报错兜底
            if model_key == "b":
                self._stats["b_fail"] += 1
                if self.mb.get("fallback_to_a", True):
                    self._stats["b_fallback"] += 1
                    msgs_a = self._build_messages("a", self._history("a", req), self._last_user(req))
                    text_a = await self.complete(req, msgs_a, "a")
                    self._remember("a", key, self._last_user(req), text_a,
                                   self.ma["history_rounds"])
                    yield sse_error_chunk(f"[高级引擎暂时不可用，已由轻量引擎处理] {text_a}",
                                          self.ma["name"])
                else:
                    detail = str(e) if self.mb.get("expose_error") else "上游复杂推理引擎暂时不可用"
                    yield sse_error_chunk(
                        f"[supervisor] 高级引擎未能处理你的请求：{detail} 请稍后重试。",
                        mdl_name)
                yield sse_done_chunk()
                return
            yield sse_error_chunk(f"模型调用失败：{e}", mdl_name)
            yield sse_done_chunk()
            return

        # 成功收尾，回写历史
        if model_key == "b":
            self._stats["to_b"] += 1
        else:
            self._stats["to_a"] += 1
        yield sse_done_chunk()

    def _last_user(self, req: ChatRequest) -> str:
        for m in reversed(req.messages):
            if m.role == "user":
                return m.content or ""
        return ""


# ======================================================================
# FastAPI 应用
# ======================================================================

_config = _load_config()
_supervisor: Optional[Supervisor] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _supervisor
    _supervisor = Supervisor(_config)
    yield
    await _supervisor.close()


app = FastAPI(title="Supervisor Dual-Model Router", version="1.0.0",
              lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "model_a": _config["model_a"],
        "model_b": _config["model_b"],
        "stats": _supervisor._stats if _supervisor else {},
    }


@app.post("/v1/chat/completions")
async def chat(req: ChatRequest):
    if not req.messages:
        raise HTTPException(400, "messages cannot be empty")
    su = _supervisor

    # 解析当前用户消息
    user_msg = su._last_user(req)
    if not user_msg:
        raise HTTPException(400, "missing user message")

    # Supervisor 拍板：force_model > 意图识别
    if req.force_model in ("a", "b"):
        model_key = req.force_model
    else:
        model_key = su._classify(user_msg)
    su._stats["total"] += 1

    # 构建本次调用上下文（差异化历史隔离）
    history = su._history(model_key, req)
    msgs = su._build_messages(model_key, history, user_msg)

    if req.stream:
        stream_gen = su.stream(req, msgs, model_key)
        return StreamingResponse(stream_gen, media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})
    text, actual = await su.complete_with_fallback(req, msgs, user_msg, model_key)
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": su.ma["name"] if actual == "a" else su.mb["name"],
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                     "finish_reason": "stop"}],
    }


if __name__ == "__main__":
    import uvicorn

    _cfg = _config
    uvicorn.run(
        "main:app",
        host=_cfg["server"]["host"],
        port=int(_cfg["server"]["port"]),
        timeout_keep_alive=300,
        limit_concurrency=10,
    )