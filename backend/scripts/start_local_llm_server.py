#!/usr/bin/env python3
"""拉起自管 llama-server（本地推理后端），供 RSI 守护进程使用。

背景（2026-12-21 实测）：
  外网主端点 api.kilo.ai 经本机代理 CONNECT 恒 502，llm7.io 免费额度 429，
  LM Studio 未运行 → 守护进程没有可用 LLM，会降级成「规则模式」空转
  （源码自改进永远产不出真实 diff，见 llm_rsi.py 的 executor 注入说明）。
  本脚本起一个**完全本地**的 OpenAI 兼容端点，绕开外网。

特点：
  * 用 DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP 启动 → 不随 harness 会话回收
  * 幂等：先探 /health，已在跑就直接返回
  * 默认加载 /d/models 下已有的 GGUF，alias 固定为 t1（与生产兜底配置同名）

环境变量：
  YZT_LOCAL_MODEL_PATH   GGUF 绝对路径（默认 t1 = Inkling-2-Mini-Fast-IQ4_NL-16GB）
  YZT_LOCAL_LLM_ALIAS    对外模型名（默认 t1）
  YZT_LOCAL_LLM_PORT     监听端口（默认 1234）
  YZT_LOCAL_LLM_CTX      上下文长度（默认 16384）
  YZT_LLAMACPP_BIN       llama-server.exe 路径（默认取 LM Studio 最新 Vulkan 后端）
"""
from __future__ import annotations

import glob
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULT_MODELS = [
    r"D:\models\temp\t1\Inkling-2-Mini-Fast-IQ4_NL-16GB.gguf",
    r"D:\models\inkling\Inkling-2-Mini-UD-Q4_K_M.gguf",
    r"D:\models\openbmb\MiniCPM5-15B-A2.5B-GGUF\MiniCPM5-15B-A2.5B-Q4_K_M.gguf",
    r"D:\models\Nanbeige\Nanbeige4.3-3B-GGUF\Nanbeige4.3-3B-Q4_K_M.gguf",
]

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
FLAGS = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _find_binary() -> str:
    env = os.environ.get("YZT_LLAMACPP_BIN", "").strip()
    if env and os.path.exists(env):
        return env
    # 优先 LM Studio 最新 Vulkan 后端：支持 --lazy-mode / --reasoning 等新参数。
    # 项目内 llama-prism-vulkan 那份是旧 build，--lazy-mode 直接报
    # "invalid argument" 起不来（2026-12-21 实测），只能当兜底。
    pat = os.path.expanduser(
        r"~\.lmstudio\extensions\backends\llama.cpp-win-x86_64-vulkan-avx2-*"
    )
    cands = sorted(glob.glob(pat))
    for d in reversed(cands):
        exe = os.path.join(d, "llama-server.exe")
        if os.path.exists(exe):
            return exe
    local = ROOT / "llama-prism-vulkan" / "llama-server.exe"
    if local.exists():
        return str(local)
    raise FileNotFoundError("找不到 llama-server.exe")


def _pick_model() -> str:
    env = os.environ.get("YZT_LOCAL_MODEL_PATH", "").strip()
    if env and os.path.exists(env):
        return env
    for p in DEFAULT_MODELS:
        if os.path.exists(p):
            return p
    raise FileNotFoundError("找不到本地 GGUF 模型")


def _health(port: int, timeout: float = 3.0) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def main() -> int:
    port = int(os.environ.get("YZT_LOCAL_LLM_PORT", "1234"))
    alias = os.environ.get("YZT_LOCAL_LLM_ALIAS", "t1")
    ctx = int(os.environ.get("YZT_LOCAL_LLM_CTX", "16384"))
    threads = int(os.environ.get("YZT_LOCAL_LLM_THREADS", "8"))
    parallel = int(os.environ.get("YZT_LOCAL_LLM_PARALLEL", "1"))

    if _health(port):
        print(f"[llm] 端点已在跑 127.0.0.1:{port}，不重复启动", flush=True)
        return 0

    binary = _find_binary()
    model = _pick_model()
    log_path = ROOT / "rsi_local_llm.log"

    cmd = [
        binary,
        "--model", model,
        "--alias", alias,
        "--host", "127.0.0.1",
        "--port", str(port),
        "--ctx-size", str(ctx),
        "--n-gpu-layers", "-1",
        "--jinja",
        "--no-webui",
        # ⚠️ 不要再加 --reasoning off / --reasoning-budget 0（2026-12-21 实测）：
        #   t1（Inkling-2-Mini-Fast）在被强制关思考时进入退化循环，只吐
        #   <|message_model|><|content_thinking|><|end_message|> 标记、
        #   正文恒 0 字符，且 SSE 中间无 chunk → 客户端 120s 读超时。
        #   去掉这两个开关后同一权重稳定输出严格 JSON。
        "--threads", str(threads),
        "--threads-batch", str(threads),
        "--flash-attn", "on",
        # MoE 模型按需读张量，省冷启动内存
        "--lazy-mode", "on",
        # ⚠️ --parallel 1 是必需的（2026-12-21 实测）：llama.cpp 默认开 4 个 slot，
        #   每个 slot 都按 --ctx-size 分配 KV（n_ctx_slot=16384，kv_unified=true）
        #   → 总 KV 显存/内存 4 份，llama-server RSS 飙到 17.5GB，整机内存占用 92%，
        #   只剩 2.5GB 可用 → 守护进程要拉起的 pytest/git 子进程无处安放。
        #   守护进程是单并发串行调用，1 个 slot 足够，KV 立刻降到 1/4。
        "--parallel", str(parallel),
    ]

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["NO_PROXY"] = "127.0.0.1,localhost"
    env["no_proxy"] = "127.0.0.1,localhost"

    lf = open(log_path, "ab", buffering=0)
    proc = subprocess.Popen(
        cmd,
        cwd=str(ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=lf,
        stderr=lf,
        creationflags=FLAGS,
        close_fds=True,
    )
    print(f"[llm] spawned pid={proc.pid} model={os.path.basename(model)} "
          f"alias={alias} port={port} ctx={ctx}", flush=True)

    deadline = time.time() + 600
    while time.time() < deadline:
        if proc.poll() is not None:
            print(f"[llm] 进程已退出 rc={proc.returncode}，日志: {log_path}", flush=True)
            return 1
        if _health(port):
            print(f"[llm] 就绪 127.0.0.1:{port}/v1", flush=True)
            return 0
        time.sleep(2.0)
    print(f"[llm] 等待就绪超时，日志: {log_path}", flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
