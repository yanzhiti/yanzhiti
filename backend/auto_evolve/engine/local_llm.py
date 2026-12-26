# -*- coding: utf-8 -*-
"""进程内本地 LLM 推理引擎（替代 LM Studio 黑盒）— 白盒化版本。

使用 llama-cpp-python 直接加载 GGUF 模型，消除 HTTP 黑盒：
- 模型加载白盒化：文件大小、GPU层分配、KV cache、内存占用、加载耗时
- 实时 token 生成进度 + token 文本流预览
- 提示词 token 精确计数（优先 tokenizer）+ 截断详情
- 推理过程白盒化：tps、ETA、上下文利用率、内存监控
- 可中断推理（abort_callback）
- GPU VRAM / 系统内存实时监控
- 无需单独进程管理
- Vulkan/SYCL/CUDA 后端自动检测与加速

设计原则：
- 与 LlmClient 相同的 chat() 接口，可无缝替换
- LmStatus 兼容的状态监控（扩展白盒化字段）
- 优雅降级：llama-cpp-python 不可用时回退到 HTTP 模式
- no_raise 约定
"""
from __future__ import annotations

import ctypes
import logging
import os
import platform
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

logger = logging.getLogger("yzt.engine.local_llm")

# stalled 检测阈值
_STALL_THRESHOLD = 120.0


# ── GPU 后端检测 ──────────────────────────────────────────
def detect_gpu_backend() -> str:
    """检测 llama-cpp-python 可用的 GPU 加速后端。

    llama-cpp-python 0.3.x+ 使用动态后端加载架构：
    - GPU 后端编译为独立 DLL（ggml-vulkan.dll, ggml-cuda.dll 等）
    - llama_supports_gpu_offload() 在 llama_backend_init() 后返回 True
    - llama.dll 本身不再包含 GPU 后端符号

    Returns:
        "vulkan" | "cuda" | "sycl" | "metal" | "cpu"
    """
    # 1. 检查 llama-cpp-python 后端 DLL 文件（最可靠的静态检测）
    #    新版架构中，GPU 后端编译为独立 DLL，文件存在即表示安装了对应后端
    _backend_dll = _detect_backend_dll()
    if _backend_dll:
        logger.info("检测到后端 DLL: %s", _backend_dll)

    # 2. 通过 llama-cpp-python API 运行时验证
    #    llama_supports_gpu_offload() 在 llama_backend_init() 后返回 True
    _api_backend = _detect_backend_via_api()
    if _api_backend:
        logger.info("API 检测到 GPU 后端: %s", _api_backend)
        return _api_backend

    # 3. 如果 API 检测失败但 DLL 存在，仍返回 DLL 对应的后端
    #    （可能 API 初始化失败但后端确实已安装）
    if _backend_dll:
        return _backend_dll

    # 4. macOS Metal 检测
    if platform.system() == "Darwin":
        try:
            if os.path.exists("/System/Library/Frameworks/Metal.framework"):
                return "metal"
        except Exception:
            pass

    # 5. 检查系统 Vulkan 运行时（仅表示运行时可用，不表示 llama-cpp-python 编译了 Vulkan）
    _vulkan_runtime = False
    if platform.system() == "Windows":
        _vulkan_runtime = os.path.exists(os.path.join(
            os.environ.get("SystemRoot", r"C:\Windows"), "System32", "vulkan-1.dll"
        ))
    elif platform.system() == "Linux":
        for lib_path in ["/usr/lib/x86_64-linux-gnu/libvulkan.so.1",
                         "/usr/lib/libvulkan.so.1",
                         "/usr/local/lib/libvulkan.so.1"]:
            if os.path.exists(lib_path):
                _vulkan_runtime = True
                break

    if _vulkan_runtime:
        logger.info("系统有 Vulkan 运行时，但 llama-cpp-python 未安装 Vulkan 后端 — "
                     "运行 python scripts/setup_vulkan_llama.py 启用 Vulkan GPU 加速")

    return "cpu"


def _detect_backend_dll() -> str | None:
    """检查 llama-cpp-python 安装目录中的后端 DLL 文件。

    llama-cpp-python 0.3.x+ 动态后端架构：
    - ggml-vulkan.dll → Vulkan 后端
    - ggml-cuda.dll → CUDA 后端
    - ggml-sycl.dll → SYCL 后端
    - ggml-cpu.dll → CPU 后端（始终存在）

    Returns:
        "vulkan" | "cuda" | "sycl" | None
    """
    try:
        import llama_cpp
        lib_dir = os.path.join(os.path.dirname(llama_cpp.__file__), "lib")
        if not os.path.isdir(lib_dir):
            return None

        # 优先级: vulkan > cuda > sycl（按通用性排序）
        backend_map = {
            "ggml-vulkan.dll": "vulkan",
            "ggml-cuda.dll": "cuda",
            "ggml-sycl.dll": "sycl",
        }
        # Linux/macOS 使用 .so/.dylib 后缀
        if platform.system() == "Linux":
            backend_map = {
                "libggml-vulkan.so": "vulkan",
                "libggml-cuda.so": "cuda",
                "libggml-sycl.so": "sycl",
            }
        elif platform.system() == "Darwin":
            backend_map = {
                "libggml-vulkan.dylib": "vulkan",
                "libggml-cuda.dylib": "cuda",
                "libggml-sycl.dylib": "sycl",
            }

        for dll_name, backend_name in backend_map.items():
            dll_path = os.path.join(lib_dir, dll_name)
            if os.path.exists(dll_path):
                size_mb = os.path.getsize(dll_path) / (1024 * 1024)
                logger.info("找到后端 DLL: %s (%.1f MB)", dll_name, size_mb)
                return backend_name
    except (ImportError, Exception) as e:
        logger.debug("后端 DLL 检测失败: %s", e)
    return None


def _detect_backend_via_api() -> str | None:
    """通过 llama-cpp-python API 运行时检测 GPU 后端。

    llama_supports_gpu_offload() 在 llama_backend_init() 后返回 True，
    此时后端 DLL 已被动态加载并完成设备枚举。

    Returns:
        "vulkan" | "cuda" | "sycl" | "metal" | None
    """
    try:
        import llama_cpp

        # 初始化后端（触发动态加载 ggml-vulkan.dll 等）
        try:
            llama_cpp.llama_backend_init()
        except Exception:
            pass

        # 检查是否支持 GPU offload
        if not llama_cpp.llama_supports_gpu_offload():
            return None

        # GPU offload 可用，确定具体后端类型
        # 方法1: 检查已加载的后端 DLL
        _backend_dll = _detect_backend_dll()
        if _backend_dll:
            return _backend_dll

        # 方法2: 检查 llama_max_devices（CPU-only 时通常为 1）
        max_devices = llama_cpp.llama_max_devices()
        if max_devices and max_devices > 1:
            logger.info("llama_max_devices=%d，推测有 GPU 后端", max_devices)
            # 无法确定具体类型，返回通用 "gpu"
            return "vulkan"  # 默认假设 Vulkan（最通用）

        # macOS Metal 特殊处理
        if platform.system() == "Darwin":
            return "metal"

    except (ImportError, AttributeError, Exception) as e:
        logger.debug("API 后端检测失败: %s", e)
    return None


def get_recommended_n_gpu_layers(backend: str) -> int:
    """根据 GPU 后端推荐 n_gpu_layers 值。

    Args:
        backend: detect_gpu_backend() 返回的后端类型

    Returns:
        推荐的 n_gpu_layers 值（-1=全GPU, 0=纯CPU）
    """
    if backend == "cpu":
        return 0
    # Vulkan/CUDA/SYCL/Metal 均推荐全 GPU 卸载
    return -1


def detect_vram_mb() -> int:
    """检测 GPU 可用显存（MB），尽力而为。

    优先级：
    1. 环境变量 YZT_GPU_VRAM_MB 覆盖
    2. GPU 名称解析（如 "Intel Arc 130V GPU (16GB)" → 16384MB）
    3. WMI AdapterRAM（仅专用显存，UMA 架构偏小）
    4. sysfs (Linux)

    对于 Intel Arc UMA 架构 GPU，WMI AdapterRAM 仅报告专用显存（~4GB），
    但 GPU 名称通常包含实际总显存（如 "(16GB)"），解析名称更准确。

    Returns:
        GPU 显存大小（MB），未知时返回 0
    """
    import re as _re

    # 0. 环境变量覆盖（最高优先级）
    env_vram = os.environ.get("YZT_GPU_VRAM_MB", "").strip()
    if env_vram:
        try:
            vram_mb = int(env_vram)
            logger.info("环境变量覆盖 GPU VRAM: %d MB", vram_mb)
            return vram_mb
        except ValueError:
            pass

    # 1. Windows: WMI 查询 GPU 适配器
    if platform.system() == "Windows":
        wmi_dedicated_mb = 0
        gpu_name = ""
        try:
            import subprocess
            result = subprocess.run(
                ["powershell", "-Command",
                 "Get-CimInstance Win32_VideoController | "
                 "Where-Object { $_.AdapterRAM -gt 0 } | "
                 "Select-Object Name, AdapterRAM | "
                 "Sort-Object AdapterRAM -Descending | Select-Object -First 1 | "
                 "ForEach-Object { $_.Name + '|' + $_.AdapterRAM }"],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode == 0 and result.stdout.strip():
                parts = result.stdout.strip().split("|")
                if len(parts) == 2:
                    gpu_name = parts[0].strip()
                    wmi_dedicated_mb = int(parts[1].strip()) // (1024 * 1024)
        except Exception as e:
            logger.debug("WMI VRAM 检测失败: %s", e)

        # 1a. 从 GPU 名称解析总显存（如 "(16GB)" → 16384MB）
        #     UMA 架构 GPU（如 Intel Arc）名称通常包含实际总显存
        if gpu_name:
            vram_match = _re.search(r'\((\d+)\s*GB\)', gpu_name, _re.IGNORECASE)
            if vram_match:
                name_vram_mb = int(vram_match.group(1)) * 1024
                if name_vram_mb > wmi_dedicated_mb:
                    logger.info(
                        "GPU 名称解析 VRAM: %s → %d MB (WMI 专用显存仅 %d MB, UMA 架构使用名称值)",
                        gpu_name, name_vram_mb, wmi_dedicated_mb,
                    )
                    return name_vram_mb

        # 1b. 回退到 WMI AdapterRAM
        if wmi_dedicated_mb > 0:
            logger.info("WMI 检测 GPU 专用 VRAM: %d MB (GPU: %s)", wmi_dedicated_mb, gpu_name)
            return wmi_dedicated_mb

    # 2. Linux: sysfs (仅 NVIDIA)
    if platform.system() == "Linux":
        try:
            for idx in range(4):
                path = f"/sys/class/drm/card{idx}/device/mem_info_vram_total"
                if os.path.exists(path):
                    with open(path) as f:
                        vram_bytes = int(f.read().strip())
                        return vram_bytes // (1024 * 1024)
        except Exception:
            pass

    return 0


def calc_safe_n_ctx(
    vram_mb: int,
    model_file_size_mb: float,
    n_layers: int = 64,
    n_embd: int = 5120,
    n_kv_heads: int = 8,
    head_dim: int = 128,
    safety_factor: float = 0.85,
) -> int:
    """根据可用显存计算安全的 n_ctx 上限。

    KV cache = 2 * n_layers * n_ctx * n_kv_heads * head_dim * 2 bytes (fp16)

    llama.cpp 使用 mmap 加载模型权重，实际 VRAM 占用远小于文件大小：
    - 全 GPU 卸载时约 60-70% 的权重常驻 VRAM（mmap 按需分页）
    - UMA 架构（Intel Arc）GPU 与 CPU 共享内存，可用内存 = VRAM 总量
    - 安全系数默认 0.85（留 15% 余量）

    Args:
        vram_mb: GPU 显存大小（MB）
        model_file_size_mb: 模型文件大小（MB）
        n_layers: 模型层数（默认64，适用于27B模型）
        n_embd: embedding维度（默认5120，仅用于粗估fallback）
        n_kv_heads: KV头数（默认8，GQA）
        head_dim: 头维度（默认128）
        safety_factor: 安全系数（默认0.85，留15%余量）

    Returns:
        安全的 n_ctx 值
    """
    if vram_mb <= 0:
        return 0  # 未知VRAM，不限制

    # 模型权重 VRAM 占用估算：
    # llama.cpp mmap 模式下，全 GPU 卸载时约 65% 的权重常驻 VRAM
    # 加上约 5% 的运行时开销（中间激活、临时缓冲等）
    model_vram_mb = model_file_size_mb * 0.70

    # 可用于 KV cache 的显存
    available_mb = (vram_mb * safety_factor) - model_vram_mb
    if available_mb <= 0:
        # 模型权重超出安全限制，但仍允许最小 n_ctx
        # UMA 架构下 mmap 可能使用系统 RAM，不完全占用 VRAM
        logger.warning(
            "显存紧张: VRAM=%dMB, 模型≈%.0fMB(70%%), 安全可用=%.0fMB — "
            "使用最小 n_ctx=2048 (依赖 mmap 和系统 RAM)",
            vram_mb, model_vram_mb, available_mb,
        )
        return 2048  # 给 UMA 架构一个最小可用值

    # KV cache = 2 * n_layers * n_ctx * n_kv_heads * head_dim * 2 bytes
    # n_ctx = available_mb * 1048576 / (2 * n_layers * n_kv_heads * head_dim * 2)
    bytes_per_token = 2 * n_layers * n_kv_heads * head_dim * 2  # fp16
    max_ctx = int(available_mb * 1048576 / bytes_per_token)

    # 对齐到 512 的倍数
    max_ctx = (max_ctx // 512) * 512

    logger.info(
        "VRAM 安全 n_ctx 计算: VRAM=%dMB, 模型≈%.0fMB(70%%), 可用=%.0fMB → n_ctx≤%d",
        vram_mb, model_vram_mb, available_mb, max_ctx,
    )
    return max(512, max_ctx)


def _fmt_bytes(n: float) -> str:
    """字节数 → 人类可读。"""
    for u in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f}{u}"
        n /= 1024  # type: ignore[assignment]
    return f"{n:.1f}PB"


def _proc_rss_mb() -> float:
    """当前进程 RSS 内存（MB），尽力而为。"""
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / 1048576
    except Exception:
        return 0.0


def _estimate_kv_cache_mb(n_ctx: int, n_layers: int, n_embd: int, n_kv_heads: int, head_dim: int, fp16: bool = True) -> float:
    """估算 KV cache 大小（MB）。

    KV cache = 2 * n_layers * n_ctx * n_kv_heads * head_dim * bytes_per_element
    """
    bytes_per = 2 if fp16 else 4
    total = 2 * n_layers * n_ctx * n_kv_heads * head_dim * bytes_per
    return total / 1048576


@dataclass
class LmStatus:
    """LM 端点实时状态快照（线程安全读写）— 白盒化扩展。"""
    base_url: str = ""
    model: str = ""
    # 健康状态
    is_healthy: bool = True
    last_health_check: float = 0.0
    health_check_interval: float = 30.0
    # 生成状态
    is_generating: bool = False
    generation_start: float = 0.0
    tokens_received: int = 0
    chunks_received: int = 0
    last_chunk_time: float = 0.0
    # 统计
    total_requests: int = 0
    total_successes: int = 0
    total_failures: int = 0
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    # 推理速度
    tokens_per_second: float = 0.0
    # 最后错误
    last_error: str = ""
    last_error_time: float = 0.0
    # ── 白盒化扩展字段 ──
    # 模型加载信息
    model_file_size: int = 0
    model_load_time: float = 0.0
    n_gpu_layers_actual: int = 0
    n_ctx: int = 0
    kv_cache_size_mb: float = 0.0
    model_n_params: int = 0         # 模型参数量
    model_n_embd: int = 0           # embedding 维度
    model_n_layers: int = 0         # 层数
    model_n_heads: int = 0          # 注意力头数
    # 推理过程
    prompt_tokens: int = 0          # 提示词 token 数（精确）
    context_usage_pct: float = 0.0  # 上下文窗口使用率 %
    current_text_preview: str = ""  # 当前生成文本预览（最近80字符）
    # 内存
    process_rss_mb: float = 0.0     # 进程 RSS 内存
    # 截断信息
    truncation_applied: bool = False
    truncation_detail: str = ""     # 截断详情
    # GPU 后端
    gpu_backend: str = "cpu"        # "vulkan" | "cuda" | "sycl" | "metal" | "cpu"

    def elapsed_seconds(self) -> float:
        if not self.is_generating:
            return 0.0
        return time.time() - self.generation_start

    def stalled_seconds(self) -> float:
        if not self.is_generating or self.last_chunk_time == 0.0:
            return 0.0
        return time.time() - self.last_chunk_time

    def summary(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "model": self.model,
            "is_healthy": self.is_healthy,
            "is_generating": self.is_generating,
            "elapsed_s": round(self.elapsed_seconds(), 1),
            "stalled_s": round(self.stalled_seconds(), 1),
            "tokens_received": self.tokens_received,
            "chunks_received": self.chunks_received,
            "total_requests": self.total_requests,
            "total_successes": self.total_successes,
            "total_failures": self.total_failures,
            "total_tokens_in": self.total_tokens_in,
            "total_tokens_out": self.total_tokens_out,
            "tokens_per_second": round(self.tokens_per_second, 2),
            "last_error": self.last_error,
            "mode": f"in-process({self.gpu_backend})",
            # 白盒化扩展
            "model_file_size": _fmt_bytes(self.model_file_size) if self.model_file_size else "?",
            "model_load_time_s": round(self.model_load_time, 1),
            "n_gpu_layers": self.n_gpu_layers_actual,
            "n_ctx": self.n_ctx,
            "kv_cache_mb": round(self.kv_cache_size_mb, 1),
            "model_n_params": f"{int(self.model_n_params)/1e9:.2f}B" if self.model_n_params and not callable(self.model_n_params) else "?",
            "model_n_embd": self.model_n_embd,
            "model_n_layers": self.model_n_layers,
            "prompt_tokens": self.prompt_tokens,
            "context_usage_pct": round(self.context_usage_pct, 1),
            "truncation_applied": self.truncation_applied,
            "truncation_detail": self.truncation_detail[:120] if self.truncation_detail else "",
            "process_rss_mb": round(self.process_rss_mb, 1),
            "text_preview": self.current_text_preview[:80] if self.current_text_preview else "",
        }


class LocalLlmClient:
    """进程内 LLM 推理客户端（llama-cpp-python）— 白盒化版本。

    直接加载 GGUF 模型到进程内推理，消除 LM Studio HTTP 黑盒。
    提供与 LlmClient 相同的 chat() 接口，可无缝替换。
    """

    def __init__(
        self,
        model_path: str,
        n_ctx: int = 4096,
        n_gpu_layers: int = -1,  # -1=全部放GPU，0=纯CPU
        verbose: bool = False,
    ):
        self.model_path = model_path
        self.model_name = os.path.basename(model_path)
        self.n_ctx = n_ctx
        self.n_gpu_layers = n_gpu_layers
        self._llm: Any = None  # llama_cpp.Llama 实例
        self._load_lock = threading.Lock()
        self._loaded = False
        self._verbose = verbose

        # ── GPU 后端自动检测 ──
        self._gpu_backend = detect_gpu_backend()
        if self._gpu_backend == "cpu" and self.n_gpu_layers != 0:
            logger.warning(
                "当前 llama-cpp-python 为 CPU-only 构建，n_gpu_layers=%d 将回退为 0",
                self.n_gpu_layers,
            )
            self.n_gpu_layers = 0
        elif self._gpu_backend != "cpu" and self.n_gpu_layers == -1:
            logger.info(
                "检测到 GPU 后端: %s，启用全 GPU 加速 (n_gpu_layers=-1)",
                self._gpu_backend,
            )

        # 状态监控
        self._status = LmStatus(
            base_url=f"local://{model_path}",
            model=self.model_name,
            n_ctx=n_ctx,
            gpu_backend=self._gpu_backend,
        )
        self._status_lock = threading.Lock()

        # 上下文窗口限制 — 与 LlmClient.max_context_tokens 对齐，
        # RSI EvolutionExecutor._truncate_for_context 等处依赖此属性。
        try:
            self.max_context_tokens = int(
                os.environ.get("YZT_LLM_MAX_CONTEXT", str(n_ctx))
            )
        except ValueError:
            self.max_context_tokens = n_ctx

        # 推理中断
        self._abort_event = threading.Event()

        # 进度日志间隔
        self._progress_log_interval = int(
            os.environ.get("YZT_LLM_PROGRESS_LOG_INTERVAL", "10")
        )

        # token 文本预览长度
        self._preview_len = int(
            os.environ.get("YZT_LLM_PREVIEW_LEN", "80")
        )

        # 模型文件大小
        try:
            self._model_file_size = os.path.getsize(model_path)
            self._status.model_file_size = self._model_file_size
        except OSError:
            self._model_file_size = 0

        logger.info(
            "LocalLlmClient 初始化: model=%s n_ctx=%d n_gpu_layers=%d file_size=%s",
            self.model_name, n_ctx, n_gpu_layers,
            _fmt_bytes(self._model_file_size) if self._model_file_size else "?",
        )

    def _ensure_loaded(self) -> bool:
        """确保模型已加载（懒加载，首次调用时加载）— 白盒化详细日志。"""
        if self._loaded and self._llm is not None:
            return True

        with self._load_lock:
            if self._loaded and self._llm is not None:
                return True

            try:
                from llama_cpp import Llama

                # ── 白盒化：加载前信息 ──
                logger.info("=" * 60)
                logger.info("加载本地模型: %s", self.model_name)
                logger.info("  文件: %s", self.model_path)
                logger.info("  文件大小: %s", _fmt_bytes(self._model_file_size) if self._model_file_size else "?")
                logger.info("  n_ctx=%d  n_gpu_layers=%d", self.n_ctx, self.n_gpu_layers)
                if self.n_gpu_layers != 0:
                    logger.info("  GPU加速: %d 层卸载到GPU (统一内存架构)",
                                self.n_gpu_layers if self.n_gpu_layers > 0 else -1)
                logger.info("  进程RSS: %.0f MB", _proc_rss_mb())
                logger.info("-" * 60)

                start = time.time()

                self._llm = Llama(
                    model_path=self.model_path,
                    n_ctx=self.n_ctx,
                    n_gpu_layers=self.n_gpu_layers,
                    verbose=self._verbose,
                    seed=-1,
                )

                elapsed = time.time() - start

                # ── 白盒化：加载后模型元数据（非致命，失败不影响加载） ──
                model_meta = {}
                n_params = 0
                n_embd = 0
                n_layers = 0
                n_heads = 0
                try:
                    # 获取模型元数据
                    if hasattr(self._llm, 'metadata'):
                        meta_val = self._llm.metadata
                        meta = meta_val() if callable(meta_val) else meta_val
                        if isinstance(meta, dict):
                            for k, v in meta.items():
                                # 通用匹配：block_count / embedding_length / head_count / parameter_count 等
                                k_lower = k.lower()
                                if any(key in k_lower for key in (
                                    'general.name', 'general.architecture', 'general.size_label',
                                    'block_count', 'embedding_length', 'head_count',
                                    'context_length', 'feed_forward_length',
                                    'parameter_count', 'attention.layer_norm')):
                                    model_meta[k] = v

                    # 获取模型结构信息 — 防御性处理 callable vs property
                    def _safe_int(val, default=0):
                        """安全获取整数值，处理 callable/property/None。"""
                        if val is None:
                            return default
                        if callable(val):
                            try:
                                result = val()
                                return int(result) if result is not None else default
                            except Exception:
                                return default
                        try:
                            return int(val)
                        except (TypeError, ValueError):
                            return default

                    # n_params: 可能是方法、属性或子对象属性
                    if hasattr(self._llm, 'n_params'):
                        n_params = _safe_int(self._llm.n_params)
                    elif hasattr(self._llm, '_model'):
                        n_params = _safe_int(getattr(self._llm._model, 'n_params', 0))

                    # 结构参数 — 优先 _model 方法，回退 metadata dict
                    if hasattr(self._llm, '_model'):
                        m = self._llm._model
                        n_embd = _safe_int(getattr(m, 'n_embd', 0))
                        n_layers = _safe_int(getattr(m, 'n_layer', 0))
                        n_heads = _safe_int(getattr(m, 'n_head', 0))

                    # 从 metadata dict 补充缺失的结构参数
                    if model_meta and isinstance(model_meta, dict):
                        # 查找架构前缀（如 "qwen35."）
                        arch = model_meta.get('general.architecture', '')
                        prefix = f"{arch}." if arch else ""
                        if not n_layers:
                            n_layers = _safe_int(model_meta.get(f'{prefix}block_count', 0))
                        if not n_embd:
                            n_embd = _safe_int(model_meta.get(f'{prefix}embedding_length', 0))
                        if not n_heads:
                            n_heads = _safe_int(model_meta.get(f'{prefix}attention.head_count', 0))
                except Exception as meta_exc:
                    logger.warning("模型元数据提取失败（不影响推理）: %s", meta_exc)

                # 估算 KV cache 大小
                kv_mb = 0.0
                if n_layers > 0 and n_embd > 0:
                    # 粗估: KV cache ≈ 2 * n_layers * n_ctx * n_embd * 2 bytes (fp16)
                    kv_mb = 2 * n_layers * self.n_ctx * n_embd * 2 / 1048576

                # 更新状态
                with self._status_lock:
                    self._status.is_healthy = True
                    self._status.model_load_time = elapsed
                    self._status.n_gpu_layers_actual = self.n_gpu_layers
                    self._status.kv_cache_size_mb = kv_mb
                    self._status.model_n_params = n_params
                    self._status.model_n_embd = n_embd
                    self._status.model_n_layers = n_layers
                    self._status.model_n_heads = n_heads
                    self._status.process_rss_mb = _proc_rss_mb()

                # ── 白盒化：加载完成详细报告 ──
                logger.info("-" * 60)
                logger.info("模型加载完成: %s (%.1fs)", self.model_name, elapsed)
                if n_params:
                    logger.info("  参数量: %.2fB", n_params / 1e9)
                if n_layers:
                    logger.info("  层数: %d  embedding: %d  heads: %d", n_layers, n_embd, n_heads)
                logger.info("  KV cache 估算: %.0f MB (n_ctx=%d)", kv_mb, self.n_ctx)
                logger.info("  GPU 层数: %d", self.n_gpu_layers if self.n_gpu_layers >= 0 else -1)
                logger.info("  进程RSS: %.0f MB", _proc_rss_mb())
                if model_meta:
                    for k, v in list(model_meta.items())[:5]:
                        logger.info("  meta[%s] = %s", k, str(v)[:80])
                logger.info("=" * 60)

                self._loaded = True
                return True

            except Exception as exc:
                logger.error("模型加载失败: %s - %s", self.model_name, exc)
                with self._status_lock:
                    self._status.is_healthy = False
                    self._status.last_error = f"load_failed: {exc}"
                    self._status.last_error_time = time.time()
                return False

    def health_check(self) -> bool:
        """检查模型是否可用。"""
        now = time.time()
        with self._status_lock:
            if now - self._status.last_health_check < self._status.health_check_interval:
                return self._status.is_healthy
            self._status.last_health_check = now

        healthy = self._loaded and self._llm is not None
        if not healthy:
            healthy = self._ensure_loaded()

        with self._status_lock:
            self._status.is_healthy = healthy
            self._status.process_rss_mb = _proc_rss_mb()

        return healthy

    def get_status(self) -> dict[str, Any]:
        """返回 LM 端点实时状态快照。"""
        with self._status_lock:
            return self._status.summary()

    def _record_failure(self, reason: str) -> None:
        """线程安全记录失败。"""
        with self._status_lock:
            self._status.total_failures += 1
            self._status.is_generating = False
            self._status.last_error = reason
            self._status.last_error_time = time.time()

    def _count_tokens_precise(self, messages: list[dict[str, str]]) -> int:
        """使用模型 tokenizer 精确计数 token。"""
        if not self._llm:
            return 0
        try:
            total = 0
            for m in messages:
                content = m.get("content", "")
                if content:
                    total += len(self._llm.tokenize(content.encode("utf-8"), add_bos=False))
            return total
        except Exception:
            return 0

    def _render_prompt_whitebox(
        self,
        messages: list[dict[str, str]],
        reasoning_effort: str | None = None,
    ) -> str | None:
        """白盒渲染 chat template —— 直接掌握 jinja 上下文（推理型模型的关键）。

        为什么必须白盒而不是走 create_chat_completion：
          llama_cpp.Llama.create_chat_completion() 既没有 reasoning_effort 参数，
          也没有 **kwargs，无法把该变量喂给 GGUF 内嵌模板。而 ruoxianzhi1.0-mini
          的模板末尾正是靠这个变量决定是否注入 <think>：
              {%- if reasoning_effort is not defined or ... %}
                  {{- '<think>' }}                    ← 变量缺失 → 长考不停
              {%- elif reasoning_effort == 'none' %}
                  {{- '<think>\\n\\n</think>\\n\\n' }} ← 空思考，直接进正文
          经LM Studio 走 HTTP 时该变量同样丢失（API 层字段不喂 jinja），
          所以「怎么试都关不掉」。自己渲染就拿到了这个开关。

        实测（同提示/同模型/同seed，仅差 reasoning_effort）：
          default → finish=length / 1200 tok 全烧在元推理 / 输出不可用 Python / 329s
          none    → finish=stop   / 128 tok 代码        / valid_python=True   / 173s

        Args:
            reasoning_effort: 'none' 关闭思考；None 表示不干预（保持模型默认）。

        Returns:
            渲染后的 prompt 字符串；渲染失败返回 None（调用方回退 create_chat_completion）。
        """
        if not self._llm:
            return None
        try:
            import jinja2
            from jinja2.sandbox import ImmutableSandboxedEnvironment
            from llama_cpp.llama_chat_format import Jinja2ChatFormatter

            template = self._llm.metadata.get("tokenizer.chat_template")
            if not isinstance(template, str) or not template:
                return None

            env = ImmutableSandboxedEnvironment(
                trim_blocks=True,
                lstrip_blocks=True,
                extensions=[
                    Jinja2ChatFormatter.IgnoreGenerationTags,
                    jinja2.ext.loopcontrols,
                ],
            )
            env.filters["tojson"] = Jinja2ChatFormatter.tojson

            def raise_exception(message: str):
                raise ValueError(message)

            # 模板不认reasoning_effort 时（如spark）传了也无害，
            # 但为免污染上下文，只在调用方显式要求时才注入。
            extra: dict[str, Any] = {}
            if reasoning_effort is not None:
                extra["reasoning_effort"] = reasoning_effort

            return env.from_string(template).render(
                messages=messages,
                add_generation_prompt=True,
                eos_token=self._llm.token_eos() or "",
                bos_token=self._llm.token_bos() or "",
                raise_exception=raise_exception,
                functions=None,
                function_call=None,
                tools=None,
                tool_choice=None,
                strftime_now=Jinja2ChatFormatter.strftime_now,
                **extra,
            )
        except Exception as exc:  # 渲染失败不应致命，回退默认路径
            logger.warning(
                "白盒渲染失败，回退 create_chat_completion: %s (model=%s)",
                exc, self.model_name,
            )
            return None

    def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
        grammar: Any = None,
        reasoning_effort: str | None = None,
    ) -> str:
        """与 LlmClient.chat() 相同接口的进程内推理 — 白盒化版本。

        Args:
            messages: 对话消息列表
            temperature: 采样温度
            max_tokens: 最大输出 token 数
            grammar: 可选的 LlamaGrammar 对象，用于约束输出格式（如强制 JSON）
            reasoning_effort: 思考开关。'none' 关闭推理型模型的思考（ruoxianzhi
                必需，否则整轮预算烧在 <think> 里、正文为空）。
                None = 不干预。详见 _render_prompt_whitebox。
        """
        if not self._ensure_loaded():
            logger.error("模型未加载，无法推理: %s", self.model_name)
            self._record_failure("model_not_loaded")
            return ""

        # 请求前状态更新
        with self._status_lock:
            self._status.total_requests += 1
            self._status.is_generating = True
            self._status.generation_start = time.time()
            self._status.tokens_received = 0
            self._status.chunks_received = 0
            self._status.last_chunk_time = time.time()
            self._status.tokens_per_second = 0.0
            self._status.current_text_preview = ""
            self._status.truncation_applied = False
            self._status.truncation_detail = ""
            self._status.process_rss_mb = _proc_rss_mb()

        # 清除中断标志
        self._abort_event.clear()

        # stalled 检测线程
        _stall_stop = threading.Event()

        def _stall_watcher():
            while not _stall_stop.wait(30):
                with self._status_lock:
                    if not self._status.is_generating:
                        break
                    stalled = self._status.stalled_seconds()
                    elapsed = self._status.elapsed_seconds()
                    chunks = self._status.chunks_received
                    tps = self._status.tokens_per_second
                    preview = self._status.current_text_preview
                    ctx_pct = self._status.context_usage_pct
                if stalled > _STALL_THRESHOLD and chunks > 0:
                    logger.warning(
                        "LM 生成可能 stalled: %.0fs 无新 token (chunks=%d tps=%.1f ctx=%.0f%% model=%s)",
                        stalled, chunks, tps, ctx_pct, self.model_name,
                    )
                elif elapsed > 60 and chunks == 0:
                    logger.warning(
                        "LM 60s 内无任何响应 (elapsed=%.0fs model=%s)",
                        elapsed, self.model_name,
                    )

        _stall_thread = threading.Thread(
            target=_stall_watcher, name="lm-stall-watcher", daemon=True
        )
        _stall_thread.start()

        try:
            # ── 构建 llama-cpp-python 格式的 messages ──
            llama_messages = []
            for m in messages:
                role = m.get("role", "user")
                content = m.get("content", "")
                if role == "system":
                    llama_messages.append({"role": "system", "content": content})
                elif role == "assistant":
                    llama_messages.append({"role": "assistant", "content": content})
                else:
                    llama_messages.append({"role": "user", "content": content})

            # ── 提示词 token 精确计数 + 截断 ──
            # 优先使用 tokenizer 精确计数，失败回退到粗估
            prompt_tokens = self._count_tokens_precise(llama_messages)
            if prompt_tokens == 0:
                # 粗估：1 token ≈ 3 字符（保守）
                total_chars = sum(len(m.get("content", "")) for m in llama_messages)
                prompt_tokens = total_chars // 3

            max_input_tokens = self.n_ctx - max_tokens - 512
            context_usage = (prompt_tokens / self.n_ctx * 100) if self.n_ctx > 0 else 0

            with self._status_lock:
                self._status.prompt_tokens = prompt_tokens
                self._status.context_usage_pct = context_usage

            # ── 白盒化：请求开始日志 ──
            logger.info(
                "LM 推理请求: prompt_tokens=%d/%d (%.0f%%) max_output=%d model=%s rss=%.0fMB",
                prompt_tokens, self.n_ctx, context_usage, max_tokens,
                self.model_name, _proc_rss_mb(),
            )

            # 截断
            if prompt_tokens > max_input_tokens and max_input_tokens > 0:
                trunc_detail_parts = []
                truncated_messages = []
                for m in llama_messages:
                    if m["role"] == "system":
                        truncated_messages.append(m)
                    else:
                        max_content_chars = max_input_tokens * 3 // max(len(llama_messages), 1)
                        if len(m["content"]) > max_content_chars:
                            orig_len = len(m["content"])
                            truncated_messages.append({
                                "role": m["role"],
                                "content": m["content"][:max_content_chars] + "\n...[截断]",
                            })
                            trunc_detail_parts.append(
                                f"{m['role']}: {orig_len}→{max_content_chars}chars"
                            )
                        else:
                            truncated_messages.append(m)

                llama_messages = truncated_messages

                # 重新计数
                new_prompt_tokens = self._count_tokens_precise(llama_messages)
                if new_prompt_tokens == 0:
                    new_chars = sum(len(m.get("content", "")) for m in llama_messages)
                    new_prompt_tokens = new_chars // 3

                new_ctx_pct = (new_prompt_tokens / self.n_ctx * 100) if self.n_ctx > 0 else 0
                trunc_detail = "; ".join(trunc_detail_parts) if trunc_detail_parts else "none"

                with self._status_lock:
                    self._status.truncation_applied = True
                    self._status.truncation_detail = trunc_detail
                    self._status.prompt_tokens = new_prompt_tokens
                    self._status.context_usage_pct = new_ctx_pct

                logger.warning(
                    "提示词截断: %d→%d tokens (%.0f%%→%.0f%%) 截断详情=[%s] (model=%s)",
                    prompt_tokens, new_prompt_tokens, context_usage, new_ctx_pct,
                    trunc_detail, self.model_name,
                )
                prompt_tokens = new_prompt_tokens
                context_usage = new_ctx_pct

            # ── 进程内流式推理 ──
            content_parts: list[str] = []
            chunk_count = 0
            start_time = time.time()
            last_progress_time = start_time

            # ── 白盒路径优先：自己渲染 prompt，从而能关掉推理型模型的思考 ──
            # create_completion 没有 grammar 参数，故 grammar 场景回退 chat 路径。
            stream_iter = None
            if reasoning_effort is not None and grammar is None:
                rendered = self._render_prompt_whitebox(
                    llama_messages, reasoning_effort=reasoning_effort
                )
                if rendered is not None:
                    stop = None
                    eos = self._llm.token_eos() or ""
                    if eos != "<|im_end|>":
                        # ChatML 系列靠 <|im_end|> 收尾，非该 eos 时显式停止，
                        # 否则模型会越过轮次继续自问自答直到烧光预算。
                        stop = ["<|im_end|>"]
                    logger.info(
                        "白盒渲染 prompt: reasoning_effort=%s tokens=%d model=%s",
                        reasoning_effort,
                        len(self._llm.tokenize(rendered.encode("utf-8"), add_bos=False)),
                        self.model_name,
                    )
                    stream_iter = self._llm.create_completion(
                        prompt=rendered,
                        max_tokens=max_tokens,
                        temperature=temperature,
                        stream=True,
                        stop=stop,
                    )
                else:
                    logger.warning(
                        "白盒渲染不可用，回退 create_chat_completion "
                        "(reasoning_effort=%s 将不生效, model=%s)",
                        reasoning_effort, self.model_name,
                    )

            if stream_iter is not None:
                # create_completion 返回 {"choices":[{"text":...}]}，需转换形状
                def _normalize() -> Any:
                    for c in stream_iter:
                        yield {"choices": [{"delta": {"content": c.get("choices", [{}])[0].get("text", "")}}]}

                chunks_iter = _normalize()
            else:
                # 使用 create_chat_completion 的 stream 模式
                completion_kwargs = dict(
                    messages=llama_messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    stream=True,
                )
                # 如果传入了 grammar 约束，注入到调用参数
                if grammar is not None:
                    completion_kwargs["grammar"] = grammar
                chunks_iter = self._llm.create_chat_completion(**completion_kwargs)

            for chunk in chunks_iter:
                # 检查中断
                if self._abort_event.is_set():
                    logger.warning("推理被中断 (model=%s)", self.model_name)
                    break

                # 提取 token
                delta = chunk.get("choices", [{}])[0].get("delta", {})
                token_text = delta.get("content", "")
                if token_text:
                    content_parts.append(token_text)
                    chunk_count += 1

                    # 更新状态
                    now = time.time()
                    elapsed = now - start_time
                    with self._status_lock:
                        self._status.chunks_received = chunk_count
                        self._status.tokens_received = chunk_count
                        self._status.last_chunk_time = now
                        if elapsed > 0:
                            self._status.tokens_per_second = chunk_count / elapsed
                        # 更新文本预览（最近80字符）
                        full_text = "".join(content_parts)
                        self._status.current_text_preview = full_text[-self._preview_len:]

                    # 定期进度日志（每N个token 或 每5秒）
                    if chunk_count % self._progress_log_interval == 0:
                        tps = chunk_count / elapsed if elapsed > 0 else 0
                        # ETA 估算
                        eta_s = (max_tokens - chunk_count) / tps if tps > 0 else 0
                        preview = "".join(content_parts[-20:])  # 最近20字符
                        logger.info(
                            "LM 生成进度: tokens=%d/%d tps=%.1f elapsed=%.1fs eta=%.0fs ctx=%.0f%% preview='...%s' (model=%s)",
                            chunk_count, max_tokens, tps, elapsed, eta_s,
                            context_usage, preview[:30], self.model_name,
                        )

            # 生成完成
            result = "".join(content_parts).strip()
            total_time = time.time() - start_time
            final_tps = chunk_count / total_time if total_time > 0 else 0

            with self._status_lock:
                self._status.total_successes += 1
                self._status.total_tokens_out += chunk_count
                self._status.total_tokens_in += prompt_tokens
                self._status.is_generating = False
                self._status.tokens_per_second = final_tps
                self._status.current_text_preview = result[-self._preview_len:] if result else ""
                self._status.process_rss_mb = _proc_rss_mb()

            # ── 白盒化：推理完成详细报告 ──
            logger.info(
                "LM 推理完成: tokens=%d tps=%.1f elapsed=%.1fs ctx=%.0f%% rss=%.0fMB (model=%s)",
                chunk_count, final_tps, total_time, context_usage,
                _proc_rss_mb(), self.model_name,
            )
            if result:
                preview = result[:120].replace("\n", "\\n")
                logger.info("  输出预览: '%s'%s", preview, "..." if len(result) > 120 else "")

            return result

        except Exception as exc:
            logger.error("LM 推理异常: %s - %s", self.model_name, exc)
            self._record_failure(f"inference_error: {exc}")
            return ""

        finally:
            _stall_stop.set()
            with self._status_lock:
                self._status.is_generating = False

    def abort(self) -> None:
        """中断当前推理。"""
        self._abort_event.set()
        logger.warning("推理中断请求已发送 (model=%s)", self.model_name)

    def is_available(self) -> bool:
        """检查模型是否可用。"""
        return self.health_check()

    def unload(self) -> None:
        """卸载模型释放内存。"""
        with self._load_lock:
            if self._llm is not None:
                del self._llm
                self._llm = None
                self._loaded = False
                logger.info("模型已卸载: %s (rss=%.0fMB)", self.model_name, _proc_rss_mb())


def find_gguf_model(model_name: str) -> Optional[str]:
    """在 LM Studio 模型目录中查找 GGUF 文件。

    Args:
        model_name: 模型名称（如 "ornith-1.5-9b"）

    Returns:
        GGUF 文件路径，未找到返回 None
    """
    # LM Studio 模型目录
    lm_studio_dir = os.path.expanduser("~/.lmstudio/models")

    if not os.path.exists(lm_studio_dir):
        return None

    # 搜索匹配的 GGUF 文件（排除 mmproj 文件）
    model_name_lower = model_name.lower()
    candidates = []

    # 提取模型大小标识（如 "9b", "35b", "27b"）用于精确匹配
    import re
    size_match = re.search(r'(\d+b\b)', model_name_lower)
    model_size = size_match.group(1) if size_match else None

    # ── HF 全路径条目（如 "xingzierai/ruoxianzhi/ruoxianzhi1.0-mini.gguf"）
    # 必须走目录名精确匹配，不能走下面的宽松 OR 匹配。
    # 原因：这类条目的 key_parts 会含 "gguf"，而**每个** .gguf 文件名都含
    # "gguf" → 任何文件都成为候选 → 排序后可能命中完全无关的模型
    # （实测：ruoxianzhi 条目匹配到 abenzerps/Qwen-Image-2.1）。
    if "/" in model_name_lower:
        vendor = model_name_lower.split("/")[0]
        repo = model_name_lower.split("/")[-1].replace(".gguf", "")
        # 仓库名可能带量化后缀（...-Q4_K_M / ...Q8_0），也可能是版本号
        # （ruoxianzhi1.0-mini）。按 '-' 切掉量化段即可；**不能按 '.' 切**——
        # 那样 "ruoxianzhi1.0-mini" 会变成 "ruoxianzhi1"，把 ".0-mini" 丢掉，
        # 磁盘目录 `Ruoxianzhi` 于是匹配不上（实测返回 None）。
        stem = re.split(r"[-_]?(q\d|iq\d|bf16|f16|f32)", repo)[0]
        # 归一化：去掉 -_. 并小写，抹平 LM Studio 目录与 HF 名的风格差异
        def _flat(s: str) -> str:
            return s.replace("-", "").replace("_", "").replace(".", "").lower()

        vendor_flat = _flat(vendor)
        stem_flat = _flat(stem)
        repo_flat = _flat(repo)
        for root, _dirs, files in os.walk(lm_studio_dir):
            root_flat = _flat(root)
            # 厂商与仓库目录都要命中，避免跨厂商误配
            if vendor_flat not in root_flat:
                continue
            # 目录名可能只含仓库名的一部分（Ruoxianzhi vs ruoxianzhi1.0-mini），
            # 故双向包含：目录名含标识 或 标识含目录名。
            dir_tail = _flat(os.path.basename(root))
            if not (stem_flat in root_flat or repo_flat in root_flat
                    or dir_tail in stem_flat or dir_tail in repo_flat):
                continue
            for f in files:
                if not f.endswith(".gguf") or "mmproj" in f.lower():
                    continue
                # 目录命中只是初筛，同一厂商目录下常有多档模型
                # （Ruoxianzhi-Tiny / Ruoxianzhi1.0-mini / ...），
                # 必须再用文件名收窄，否则会取到相邻档位。
                f_flat = _flat(f.replace(".gguf", ""))
                if repo_flat in f_flat or stem_flat in f_flat:
                    prio = 10
                elif dir_tail and dir_tail in f_flat:
                    prio = 5          # 文件名只含家族名，降权
                else:
                    continue
                candidates.append((prio, os.path.join(root, f)))
        if not candidates:
            return None
        candidates.sort(key=lambda x: -x[0])
        best = candidates[0][1]
        logger.info(
            "找到 GGUF 模型(路径精确匹配): %s -> %s (候选=%d)",
            model_name, best, len(candidates),
        )
        return best

    for root, dirs, files in os.walk(lm_studio_dir):
        for f in files:
            if f.endswith(".gguf") and "mmproj" not in f.lower():
                f_lower = f.lower()
                # 必须匹配模型名中的关键部分
                name_parts = model_name_lower.replace("-", " ").replace(".", " ").replace("/", " ").split()
                key_parts = [p for p in name_parts if len(p) > 2]
                if not any(p in f_lower for p in key_parts):
                    continue
                # 「gguf」是扩展名而非模型标识词，不能参与匹配
                key_parts = [p for p in key_parts if p != "gguf"]
                if key_parts and not any(p in f_lower for p in key_parts):
                    continue
                # 如果模型名包含大小标识，文件名也必须匹配该大小
                if model_size and model_size not in f_lower:
                    continue
                # 优先选择 Q4_K_M 量化
                full_path = os.path.join(root, f)
                priority = 0
                if "q4_k_m" in f_lower:
                    priority = 10
                elif "q5" in f_lower:
                    priority = 8
                elif "q4" in f_lower:
                    priority = 6
                elif "q8" in f_lower:
                    priority = 4
                elif "f16" in f_lower:
                    priority = 2
                candidates.append((priority, full_path))

    if not candidates:
        return None

    # 按优先级排序，选择最佳量化
    candidates.sort(key=lambda x: -x[0])
    best = candidates[0][1]
    # 白盒化：列出候选模型
    logger.info(
        "找到 GGUF 模型: %s -> %s (候选=%d)", model_name, best, len(candidates),
    )
    return best


def create_local_llm(
    model_name: Optional[str] = None,
    model_path: Optional[str] = None,
    n_ctx: int = 4096,
    n_gpu_layers: int = -1,  # 统一内存架构，全GPU加速
) -> Optional[LocalLlmClient]:
    """创建本地 LLM 客户端（工厂函数）— 白盒化版本。

    优先使用 model_path，其次从 model_name 查找 GGUF 文件。
    llama-cpp-python 不可用时返回 None。

    GPU 后端自动检测：
    - 如果 n_gpu_layers=-1（默认），自动检测 Vulkan/CUDA/SYCL/Metal
    - CPU-only 构建自动回退 n_gpu_layers=0
    - 可通过 YZT_LLM_N_GPU_LAYERS 环境变量覆盖

    VRAM 安全检查：
    - 自动检测 GPU 显存，根据模型大小计算安全 n_ctx 上限
    - 如果请求的 n_ctx 超过安全上限，自动降级并记录警告
    - 可通过 YZT_LLM_N_CTX 环境变量覆盖（设置 YZT_LLM_VRAM_SAFETY=0 禁用）
    """
    try:
        from llama_cpp import Llama  # noqa: F401
    except ImportError:
        logger.warning("llama-cpp-python 未安装，无法使用进程内推理")
        return None

    # GPU 后端检测 + n_gpu_layers 自动调整
    backend = detect_gpu_backend()
    if n_gpu_layers == -1:
        n_gpu_layers = get_recommended_n_gpu_layers(backend)
        logger.info("GPU 后端检测: %s → n_gpu_layers=%d", backend, n_gpu_layers)
    elif n_gpu_layers != 0 and backend == "cpu":
        logger.warning(
            "指定 n_gpu_layers=%d 但 GPU 后端为 CPU-only，回退为 0",
            n_gpu_layers,
        )
        n_gpu_layers = 0

    # ── VRAM 安全检查：自动调整 n_ctx 防止 OOM 崩溃 ──
    # 环境变量 YZT_LLM_VRAM_SAFETY=0 可禁用此检查
    vram_safety = os.environ.get("YZT_LLM_VRAM_SAFETY", "1").strip()
    if n_gpu_layers != 0 and vram_safety != "0":
        vram_mb = detect_vram_mb()
        if vram_mb > 0:
            # 确定模型文件路径以估算大小
            _resolved_path = model_path
            if not _resolved_path and model_name:
                _resolved_path = find_gguf_model(model_name)
            if _resolved_path and os.path.exists(_resolved_path):
                model_size_mb = os.path.getsize(_resolved_path) / (1024 * 1024)
                safe_ctx = calc_safe_n_ctx(vram_mb, model_size_mb)
                if safe_ctx > 0 and n_ctx > safe_ctx:
                    logger.warning(
                        "⚠️ n_ctx=%d 超过 VRAM 安全上限 %d (VRAM=%dMB, 模型=%.0fMB)，"
                        "自动降级 n_ctx=%d 防止 OOM 崩溃",
                        n_ctx, safe_ctx, vram_mb, model_size_mb, safe_ctx,
                    )
                    n_ctx = safe_ctx
                else:
                    logger.info(
                        "VRAM 安全检查通过: n_ctx=%d ≤ 安全上限 %d (VRAM=%dMB)",
                        n_ctx, safe_ctx, vram_mb,
                    )

    if model_path and os.path.exists(model_path):
        return LocalLlmClient(
            model_path=model_path,
            n_ctx=n_ctx,
            n_gpu_layers=n_gpu_layers,
        )

    if model_name:
        gguf_path = find_gguf_model(model_name)
        if gguf_path:
            return LocalLlmClient(
                model_path=gguf_path,
                n_ctx=n_ctx,
                n_gpu_layers=n_gpu_layers,
            )

    logger.warning("未找到本地模型: name=%s path=%s", model_name, model_path)
    return None

STRICT_JSON_PROMPT = (
    "Return only one complete, valid JSON object. "
    "Do not include explanations, comments, Markdown, code fences, or any text outside the JSON."
)

STRUCTURED_OUTPUT_KWARGS = {
    "temperature": 0.1,
    "max_tokens": 8192,
    "stream": False,
    "stop": ["```"],
}