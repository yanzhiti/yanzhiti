# -*- coding: utf-8 -*-
"""自管 llama-server 客户端 —— 不依赖 LM Studio UI/进程。

## 本模块的定位

通用能力已抽到 `auto_evolve/engine/llama_backends.py`（后端探测 CPU/VULKAN/
CUDA/SYCL/METAL + 二进制定位 + 参数组装 + 生命周期）。本文件只做两件事：

1. `LocalVulkanServer` —— 保持原有类名与接口不变，内部委托给通用实现。
   守护与既有调用方无需改动（接口对齐 LlmClient：chat/is_available/health_check）。
2. `create_vulkan_server()` —— 守护接线用的便捷工厂。

## 为什么不直接删掉这个类

它是2026-10-07 打通 XPU 时先落地的，守护已依赖。直接删会打断生产接线；
保留一层薄封装既维持兼容，又让后端能力可复用。

## 为什么当初需要绕过 LM Studio（背景）

`llama-cpp-python` 的 pip wheel **不支持 `spark2_5` 架构**：
    llama_model_load: error loading model: unknown model architecture: 'spark2_5'
元数据读得到、计算图建不了，所以进程内加载对 spark 必然失败。
而 llama.cpp 官方发布包支持该架构，故走外部 server 二进制。
（如今通用模块已支持从 YZT_LLAMACPP_BIN / 项目 bin / PATH 多源定位，
LM Studio 后端目录只是「存量用户的加速来源」之一，不再是唯一依赖。）
"""
from __future__ import annotations

import os
from typing import Any, Optional

from .llama_backends import (
    BACKEND_CPU,
    BACKEND_VULKAN,
    BackendInfo,
    LlamaServerRunner,
    backend_matrix,
    detect_backend,
    to_gbnf_text as _to_gbnf_text,
)

__all__ = [
    "LocalVulkanServer",
    "create_vulkan_server",
    "detect_backend",
    "backend_matrix",
    "BackendInfo",
]


class LocalVulkanServer(LlamaServerRunner):
    """Vulkan 后端的 llama-server 客户端（通用实现的 Vulkan 特例）。

    与通用 `LlamaServerRunner` 的差别：默认 backend 固定 vulkan，其余
    （定位/启动/等待/调用/grammar 转换）全部继承。
    """

    def __init__(
        self,
        model_path: str,
        port: Optional[int] = None,
        n_ctx: int = 8192,
        api_key: str = "yzt-local",
        host: str = "127.0.0.1",
        server_path: Optional[str] = None,
        reason_preserve: bool = False,
        backend: str = BACKEND_VULKAN,
        verbose: bool = False,
        **kwargs: Any,
    ):
        if server_path:
            # 显式给了二进制就跳过探测（保留旧行为）
            info = BackendInfo(
                backend=backend, available=True,
                server_path=server_path, source="显式指定",
            )
            object.__setattr__(self, "_forced_info", info)
        super().__init__(
            model_path=model_path,
            backend=backend,
            n_ctx=n_ctx,
            n_gpu_layers=0 if backend == BACKEND_CPU else -1,
            port=port,
            host=host,
            api_key=api_key,
            disable_reasoning=not reason_preserve,
            **kwargs,
        )
        self.verbose = verbose
        if server_path:
            self.info = info
            self.n_gpu_layers = 0 if backend == BACKEND_CPU else -1

    # ── 兼容旧字段 ──
    @property
    def reason_preserve(self) -> bool:
        return not self.disable_reasoning

    def chat(self, *args: Any, **kwargs: Any) -> str:
        """返回正文；额外打印一条含数值的日志便于观测（旧接口无日志，故保留）。"""
        out = super().chat(*args, **kwargs)
        print(
            f"[VULKAN] {self.model_name} backend={self.backend} "
            f"content_len={len(out.strip())} port={self.port}"
        )
        return out
    def health_check(self):
        """Probe server availability; returns True if reachable."""
        import urllib.request
        import urllib.error
        try:
            url = f"http://localhost:{self.port}/health"
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status == 200
        except (urllib.error.URLError, OSError):
            return False


def create_vulkan_server(
    model_name: Optional[str] = None,
    model_path: Optional[str] = None,
    n_ctx: int = 8192,
    port: Optional[int] = None,
    backend: str = BACKEND_VULKAN,
    **kwargs: Any,
) -> Optional[LocalVulkanServer]:
    """按名字或路径创建并启动。失败返回 None（调用方回退其它模式）。"""
    from .local_llm import find_gguf_model

    if not model_path:
        if not model_name:
            return None
        model_path = find_gguf_model(model_name)
    if not model_path or not os.path.exists(model_path):
        return None

    try:
        srv = LocalVulkanServer(
            model_path=model_path, n_ctx=n_ctx, port=port, backend=backend, **kwargs
        )
    except Exception as exc:
        print(f"[VULKAN-WARN] 创建 server 失败: {exc}")
        return None
    if not srv.start():
        try:
            log_tail = srv._tail_log()[-300:]
        except Exception:
            log_tail = "<日志不可用>"
        print(f"[VULKAN-WARN] 启动失败，后端={srv.backend}，日志: {log_tail}")
        srv.stop()
        return None
    return srv


# 保留旧名（内部曾用过的 grammar 转换器）
_grammar_to_gbnf = _to_gbnf_text
