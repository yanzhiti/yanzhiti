"""
同进程双模型服务器 — 解决Intel Arc 130V Vulkan多进程冲突

根因：llama_cpp.server 每个进程都初始化Vulkan后端，
      Intel Arc 130V驱动不支持两个进程同时初始化Vulkan。
方案：在同一进程内加载两个模型(0.8B CPU + 9B GPU)，
      Vulkan只初始化一次，避免驱动冲突。

用法:
    python dual_model_server.py [--port 1234] [--host 127.0.0.1]

API:
    GET  /v1/models          — 列出可用模型
    POST /v1/chat/completions — 聊天补全（通过model字段路由）
    POST /v1/completions      — 文本补全（通过model字段路由）

模型路由:
    - model含"0.8b"/"small"/"qwen" → 0.8B小模型(CPU)
    - model含"9b"/"large"/"ornith" → 9B大模型(GPU)
    - 默认 → 0.8B小模型
"""

import argparse
import json
import os
import sys
import time
import uuid
import logging
import threading
import signal
import traceback
from typing import Optional

# ── 在import llama_cpp之前禁用Vulkan ──
# 即使ngl=0，llama_cpp仍可能初始化Vulkan后端导致驱动冲突
os.environ.setdefault("GGML_VULKAN", "0")
os.environ.setdefault("VK_ICD_FILENAMES", "")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("dual_model_server")

# ── 模型路径 ──
SMALL_MODEL_PATH = os.path.expanduser(
    "~/.lmstudio/models/ermiaazarkhalili/Qwen3.5-0.8B-SFT-Fable5-GGUF/"
    "qwen3.5-0.8b-sft-fable5.q8_0.gguf"
)
LARGE_MODEL_PATH = os.path.expanduser(
    "~/.lmstudio/models/ornith-ai/Ornith-1.5-9B-GGUF/"
    "Ornith-1.5-9B-Q4_K_M.gguf"
)

# ── 全局模型实例 + 推理锁 ──
small_llm = None  # 0.8B CPU
large_llm = None  # 9B GPU
_small_lock = threading.Lock()  # 0.8B推理锁
_large_lock = threading.Lock()  # 9B推理锁


def load_models(small_ctx: int = 2048, large_ctx: int = 4096,
                small_ngl: int = 0, large_ngl: int = -1):
    """在同一进程内加载两个模型"""
    global small_llm, large_llm

    from llama_cpp import Llama

    # ── 加载0.8B小模型(CPU) ──
    if os.path.exists(SMALL_MODEL_PATH):
        logger.info("加载0.8B小模型 (CPU, ngl=%d)...", small_ngl)
        t0 = time.time()
        small_llm = Llama(
            model_path=SMALL_MODEL_PATH,
            n_ctx=small_ctx,
            n_gpu_layers=small_ngl,
            verbose=False,
            seed=-1,
        )
        logger.info("  OK 0.8B加载完成 (%.1fs)", time.time() - t0)
    else:
        logger.warning("0.8B模型文件不存在: %s", SMALL_MODEL_PATH)

    # ── 加载9B大模型(GPU) ──
    if os.path.exists(LARGE_MODEL_PATH):
        logger.info("加载9B大模型 (GPU, ngl=%d)...", large_ngl)
        t0 = time.time()
        large_llm = Llama(
            model_path=LARGE_MODEL_PATH,
            n_ctx=large_ctx,
            n_gpu_layers=large_ngl,
            verbose=False,
            seed=-1,
        )
        logger.info("  OK 9B加载完成 (%.1fs)", time.time() - t0)
    else:
        logger.warning("9B模型文件不存在: %s", LARGE_MODEL_PATH)

    if small_llm is None and large_llm is None:
        raise RuntimeError("没有可用的模型！请检查模型文件路径")

    logger.info("双模型就绪: small=%s, large=%s",
                "OK" if small_llm else "MISSING",
                "OK" if large_llm else "MISSING")


def route_model(model_name: str):
    """根据model字段路由到对应模型实例，返回 (llm, lock)"""
    if model_name is None:
        if small_llm:
            return small_llm, _small_lock
        return large_llm, _large_lock

    m = model_name.lower()
    # 9B大模型关键词
    if any(k in m for k in ("9b", "large", "ornith", "expert")):
        if large_llm:
            return large_llm, _large_lock
        logger.warning("9B模型未加载，回退到0.8B")
        return (small_llm, _small_lock) if small_llm else (large_llm, _large_lock)
    # 0.8B小模型关键词（含默认）
    if any(k in m for k in ("0.8b", "small", "qwen", "router")):
        if small_llm:
            return small_llm, _small_lock
        logger.warning("0.8B模型未加载，回退到9B")
        return (large_llm, _large_lock) if large_llm else (small_llm, _small_lock)
    # 未知模型名，默认小模型
    if small_llm:
        return small_llm, _small_lock
    return large_llm, _large_lock


def model_id_for(llm_instance) -> str:
    """获取模型实例的模型ID"""
    if llm_instance is small_llm:
        return "qwen3.5-0.8b-sft-fable5"
    elif llm_instance is large_llm:
        return "ornith-1.5-9b"
    return "unknown"


# ── 线程安全HTTP服务器 ──
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    """多线程HTTP服务器，支持并发请求"""
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """覆盖ThreadingMixIn的handle_error，防止线程异常导致进程崩溃"""
        logger.error("请求处理异常: %s %s", client_address, 
                     traceback.format_exc())


class DualModelHandler(BaseHTTPRequestHandler):
    """OpenAI兼容API处理器"""

    def log_message(self, format, *args):
        logger.debug("%s", format % args)

    def _send_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw)

    def do_GET(self):
        if self.path == "/v1/models" or self.path == "/models":
            models = []
            if small_llm:
                models.append({
                    "id": "qwen3.5-0.8b-sft-fable5",
                    "object": "model",
                    "owned_by": "local",
                    "permission": [],
                })
            if large_llm:
                models.append({
                    "id": "ornith-1.5-9b",
                    "object": "model",
                    "owned_by": "local",
                    "permission": [],
                })
            self._send_json({"object": "list", "data": models})
        elif self.path == "/health":
            self._send_json({"status": "ok"})
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path in ("/v1/chat/completions", "/chat/completions"):
            self._handle_chat()
        elif self.path in ("/v1/completions", "/completions"):
            self._handle_completion()
        else:
            self._send_json({"error": "not found"}, 404)

    def _handle_chat(self):
        try:
            body = self._read_body()
        except Exception as e:
            self._send_json({"error": f"invalid json: {e}"}, 400)
            return

        model_name = body.get("model", "qwen3.5-0.8b-sft-fable5")
        messages = body.get("messages", [])
        max_tokens = body.get("max_tokens", 512)
        temperature = body.get("temperature", 0.7)
        stream = body.get("stream", False)

        llm, lock = route_model(model_name)
        if llm is None:
            self._send_json({"error": "no model available"}, 503)
            return

        actual_model = model_id_for(llm)

        try:
            if stream:
                self._handle_chat_stream(llm, lock, messages, max_tokens, temperature, actual_model)
            else:
                with lock:
                    result = llm.create_chat_completion(
                        messages=messages,
                        max_tokens=max_tokens,
                        temperature=temperature,
                    )
                # 替换model名为实际模型
                result["model"] = actual_model
                self._send_json(result)
        except Exception as e:
            logger.error("chat completion error: %s", e)
            self._send_json({"error": str(e)}, 500)

    def _handle_chat_stream(self, llm, lock, messages, max_tokens, temperature, actual_model):
        """流式聊天补全"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        req_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
        created = int(time.time())

        with lock:
            for chunk in llm.create_chat_completion(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                stream=True,
            ):
                chunk["model"] = actual_model
                line = f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()

        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def _handle_completion(self):
        try:
            body = self._read_body()
        except Exception as e:
            self._send_json({"error": f"invalid json: {e}"}, 400)
            return

        model_name = body.get("model", "qwen3.5-0.8b-sft-fable5")
        prompt = body.get("prompt", "")
        max_tokens = body.get("max_tokens", 256)
        temperature = body.get("temperature", 0.7)

        llm, lock = route_model(model_name)
        if llm is None:
            self._send_json({"error": "no model available"}, 503)
            return

        actual_model = model_id_for(llm)

        try:
            with lock:
                result = llm.create_completion(
                    prompt=prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                )
            result["model"] = actual_model
            self._send_json(result)
        except Exception as e:
            logger.error("completion error: %s", e)
            self._send_json({"error": str(e)}, 500)


def _global_excepthook(exc_type, exc_value, exc_tb):
    """全局未捕获异常钩子，防止进程静默崩溃"""
    logger.error("未捕获异常: %s: %s", exc_type.__name__, exc_value)
    logger.error("".join(traceback.format_tb(exc_tb)))


def _threading_excepthook(args):
    """线程未捕获异常钩子(Python 3.8+)"""
    logger.error("线程异常: %s", args.exc_value)
    logger.error("".join(traceback.format_tb(args.exc_traceback)))


def main():
    # ── 全局异常防护 ──
    sys.excepthook = _global_excepthook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _threading_excepthook

    # ── Windows信号隔离：完全忽略SIGINT ──
    # Windows控制台CTRL_C_EVENT会传播到同控制台组的所有进程，
    # 导致dual_model_server被意外杀掉(exit code 130)。
    # 解决方案：忽略SIGINT，改用SIGTERM或直接kill进程关闭。
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    logger.info("SIGINT已忽略(Windows控制台信号隔离)")

    parser = argparse.ArgumentParser(description="同进程双模型服务器")
    parser.add_argument("--host", default="127.0.0.1", help="绑定地址")
    parser.add_argument("--port", type=int, default=1234, help="服务端口")
    parser.add_argument("--small-ctx", type=int, default=2048, help="0.8B上下文长度")
    parser.add_argument("--large-ctx", type=int, default=4096, help="9B上下文长度")
    parser.add_argument("--small-ngl", type=int, default=0, help="0.8B GPU层数(0=CPU)")
    parser.add_argument("--large-ngl", type=int, default=0, help="9B GPU层数(0=CPU,默认CPU模式)")
    args = parser.parse_args()

    logger.info("=" * 60)
    logger.info("同进程双模型服务器")
    logger.info("  0.8B: ngl=%d, ctx=%d (CPU)", args.small_ngl, args.small_ctx)
    logger.info("  9B:   ngl=%d, ctx=%d", args.large_ngl, args.large_ctx)
    logger.info("  端口: %d", args.port)
    logger.info("  GGML_VULKAN=%s", os.environ.get("GGML_VULKAN", "(unset)"))
    logger.info("=" * 60)

    # 加载模型
    try:
        load_models(
            small_ctx=args.small_ctx,
            large_ctx=args.large_ctx,
            small_ngl=args.small_ngl,
            large_ngl=args.large_ngl,
        )
    except Exception as e:
        logger.error("模型加载失败: %s", e)
        logger.error(traceback.format_exc())
        sys.exit(1)

    # 启动多线程HTTP服务器
    server = ThreadingHTTPServer((args.host, args.port), DualModelHandler)
    logger.info("服务器启动: http://%s:%d/v1", args.host, args.port)
    logger.info("  模型列表: http://%s:%d/v1/models", args.host, args.port)
    logger.info("  聊天补全: POST http://%s:%d/v1/chat/completions", args.host, args.port)
    logger.info("  模型路由: model含'9b/large/ornith'→9B, 其他→0.8B")

    # 在单独线程中运行服务器
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    logger.info("服务器线程已启动 (daemon=True)")

    # 主线程保持存活，用time.sleep替代信号等待
    # SIGINT已被忽略，所以不会收到KeyboardInterrupt
    try:
        while True:
            time.sleep(3600)  # 每小时醒一次，保持进程存活
    except Exception as e:
        logger.error("主线程异常: %s", e)
        logger.error(traceback.format_exc())
    finally:
        logger.info("正在关闭服务器...")
        try:
            server.shutdown()
        except Exception:
            pass
        logger.info("OK 服务器已停止")


if __name__ == "__main__":
    main()