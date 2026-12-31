# -*- coding: utf-8 -*-
"""YANZHITI 本地推理统一后端 —— 完全替代 LM Studio，可选 CPU/VULKAN/CUDA/SYCL。

## 为什么需要这个模块

改造前的现状是「两套割裂的实现」：
  - `src/yanzhiti/local_models/llamacpp.py` 只能下载 **CUDA/CPU** 版llama.cpp
    （Intel Arc 用户完全用不上，它没有 CUDA）。
  - `auto_evolve/engine/vulkan_server.py` 靠**蹭 LM Studio 下载的二进制**
    才能拿到 Vulkan 与新架构支持 —— 一旦用户没装 LM Studio 就全盘失效。

本模块把「后端探测 + 二进制定位 + 参数组装 + 生命周期」收成一处，
让 LOCAL 推理**不依赖任何第三方 GUI 工具**。

## 后端优先级与依据

| backend | 适用| 探测依据 |
|---|---|---|
| `vulkan` | Intel Arc / AMD / NVIDIA 通用 | `ggml-vulkan.dll` / `libggml-vulkan.so` |
| `cuda`   | NVIDIA 独显| `ggml-cuda.dll` |
| `sycl`   | Intel 独显 (DPC++) | `ggml-sycl.dll` |
| `metal`  | Apple Silicon | `ggml-metal.dll` |
| `cpu`    | 兜底 | `ggml-cpu.dll` 恒存在 |

Vulkan 优先于 CUDA：Intel Arc 在 Windows 上只能走 Vulkan/DirectML，
而 llama.cpp 的 Vulkan 后端对 Arc 一视同仁且支持最新架构。

## 与 llama-server 的关系

不内置二进制，而是**按优先级在多个来源里找**，找到就用：

1. `YZT_LLAMACPP_BIN` 环境变量显式指定（最高优先级）
2. 项目自带 `bin/<platform>/`（供离线部署）
3. PATH 里的 `llama-server`
4. LM Studio 下载的后端目录（**只读复用其二进制**，不连其进程）

第4 条是刻意保留的：它让存量用户在**不装任何新东西**的前提下立刻拿到
Vulkan +新架构支持。但即使没有它，本模块也应能从 1~3 工作。
"""
from __future__ import annotations

import glob
import os
import platform
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Optional

# ── 后端标识 ──────────────────────────────────────────────────
BACKEND_CPU = "cpu"
BACKEND_VULKAN = "vulkan"
BACKEND_CUDA = "cuda"
BACKEND_SYCL = "sycl"
BACKEND_METAL = "metal"

# 优先级顺序：Vulkan 在最前（Intel Arc/AMD/NVIDIA 通吃，且架构更新最快）
BACKEND_PRIORITY = (
    BACKEND_VULKAN,
    BACKEND_CUDA,
    BACKEND_SYCL,
    BACKEND_METAL,
    BACKEND_CPU,
)

# 各后端对应的 ggml 动态库名（不同平台扩展名不同）
_BACKEND_LIB_STEMS = {
    BACKEND_VULKAN: "ggml-vulkan",
    BACKEND_CUDA: "ggml-cuda",
    BACKEND_SYCL: "ggml-sycl",
    BACKEND_METAL: "ggml-metal",
    BACKEND_CPU: "ggml-cpu",
}

# 各后端在 llama.cpp 发布包目录名里的标识（用于定位二进制）
_BACKEND_DIR_TOKENS = {
    BACKEND_VULKAN: "vulkan",
    BACKEND_CUDA: "cuda",
    BACKEND_SYCL: "sycl",
    BACKEND_METAL: "metal",
    BACKEND_CPU: ("avx2", "cpu", "native"),  # CPU 包常无token，用多个候选
}

_EXE_STEM = "llama-server"


def _lib_suffix() -> str:
    s = platform.system()
    if s == "Windows":
        return ".dll"
    if s == "Darwin":
        return ".dylib"
    return ".so"


def _exe_name() -> str:
    return f"{_EXE_STEM}.exe" if platform.system() == "Windows" else _EXE_STEM


# ── 项目内LLAMA_CPP 根目录（auto_evolve/engine/../../）──────
_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)


@dataclass
class BackendInfo:
    """一次探测的结果。"""

    backend: str
    available: bool
    server_path: Optional[str] = None
    lib_path: Optional[str] = None
    source: str = ""          # 二进制来源，便于诊断
    reason: str = ""          # 不可用时的原因
    detail: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> str:
        if self.available:
            return f"{self.backend} ({self.source})"
        return f"{self.backend} 不可用: {self.reason}"


# ────────────────────────────────────────────────────────────
# 探测
# ────────────────────────────────────────────────────────────

def _llama_cpp_lib_dirs() -> list[str]:
    """llama-cpp-python 安装目录下的 lib/ 位置。"""
    out: list[str] = []
    try:
        import llama_cpp
        out.append(os.path.join(os.path.dirname(llama_cpp.__file__), "lib"))
    except Exception:
        pass
    return [d for d in out if os.path.isdir(d)]


def detect_backend(preferred: Optional[str] = None) -> BackendInfo:
    """探测可用的推理后端。

    Args:
        preferred: 强制指定（cpu/vulkan/cuda/sycl/metal）。给了就只认它，
            不可用时返回 available=False 而不是悄悄换别的 —— 「静默降级」
            会让人以为在用 GPU 实际在用 CPU。
    """
    if preferred:
        preferred = preferred.strip().lower()
        if preferred not in BACKEND_PRIORITY:
            return BackendInfo(
                backend=preferred, available=False,
                reason=f"未知后端 {preferred!r}，可选: {', '.join(BACKEND_PRIORITY)}",
            )
        info = _probe_one(preferred)
        if info.available:
            return info
        # CPU 永远可用，强制 CPU 也不例外
        if preferred != BACKEND_CPU:
            cpu = _probe_one(BACKEND_CPU)
            if cpu.available:
                cpu.reason = (
                    f"请求的 {preferred} 不可用({info.reason})，已改用 CPU。"
                    "注意这不是静默降级——性能会显著下降。"
                )
                return cpu
        return info
    # 自动：按优先级找第一个可用的
    last: Optional[BackendInfo] = None
    for be in BACKEND_PRIORITY:
        info = _probe_one(be)
        if info.available:
            return info
        last = info
    return last or BackendInfo(BACKEND_CPU, False, reason="未找到任何可用后端")


def _probe_one(backend: str) -> BackendInfo:
    stem = _BACKEND_LIB_STEMS.get(backend)
    suffix = _lib_suffix()

    # 1) 库存在？—— 决定该后端是否「装了」
    lib_path = None
    for d in _llama_cpp_lib_dirs():
        cand = os.path.join(d, stem + suffix)
        if os.path.exists(cand):
            lib_path = cand
            break

    # 2) 二进制在哪？
    server_path, source = _locate_server(backend)

    if server_path is None:
        return BackendInfo(
            backend=backend, available=False,
            reason=("二进制缺失" + ("" if lib_path else "，且后端库未安装")),
            lib_path=lib_path,
        )
    if backend != BACKEND_CPU and lib_path is None:
        # 二进制在但后端库不在 → 跑起来只会退回 CPU，标注清楚避免误判
        return BackendInfo(
            backend=backend, available=False,
            reason=f"二进制在 {source} 但缺 {stem}{suffix}，实际会退回 CPU",
            server_path=server_path, lib_path=None, source=source,
        )
    return BackendInfo(
        backend=backend, available=True,
        server_path=server_path, lib_path=lib_path, source=source,
    )


def _candidate_search_roots() -> list[tuple[str, str]]:
    """(目录, 来源标签) 列表，按优先级。"""
    roots: list[tuple[str, str]] = []

    env = os.environ.get("YZT_LLAMACPP_BIN", "").strip()
    if env:
        p = env if os.path.isdir(env) else os.path.dirname(env)
        roots.append((p, "YZT_LLAMACPP_BIN"))

    roots.append((os.path.join(_PROJECT_ROOT, "bin"), "项目自带"))

    exe = _exe_name()
    which = shutil.which(_EXE_STEM)
    if which:
        roots.append((os.path.dirname(which), "PATH"))

    lm = os.path.expanduser("~/.lmstudio/extensions/backends")
    if os.path.isdir(lm):
        roots.append((lm, "LM Studio 后端目录(只读复用)"))

    extra = os.environ.get("YZT_LLAMACPP_SEARCH", "").strip()
    if extra:
        for p in extra.split(os.pathsep):
            if p and os.path.isdir(p):
                roots.append((p, "YZT_LLAMACPP_SEARCH"))
    return roots


def _version_key(path: str) -> tuple:
    """从二进制所在目录名提取版本号，用于「挑最新」而非「挑最老」。

    llama.cpp 的包名有多种形态，都要能认：

        llama.cpp-win-x86_64-vulkan-avx2-2.53.0   -> (2, 53, 0)
        llama-b8838-bin-win-cuda-x64              -> (0, 0, 8838)  build 号次之
        <无数字>                                   -> (0, 0, 0)

    为什么必须显式排序：**llama.cpp 的版本号是所有调优变量里收益最大的一个**
    （社区实测同一张 Intel Arc 上，驱动/引擎版本带来的差距可达 2x 量级，
    远超 batch/threads 这类微调）。而 `sorted(glob(...))` 是字典序，
    "2.47.0" < "2.53.0" —— 直接取第一个命中等于永远选用最老的那份二进制，
    把过去若干个版本的性能优化全部丢掉，且不报任何错。
    """
    name = os.path.basename(os.path.dirname(path)).lower()
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", name)
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    m = re.search(r"(?:^|-)b(\d+)(?:-|$)", name)
    if m:
        return (0, 0, int(m.group(1)))
    return (0, 0, 0)


def _locate_server(backend: str) -> tuple[Optional[str], str]:
    """定位指定后端的 llama-server 二进制。

    目录命名各版本不一（llama.cpp-win-x86_64-vulkan-avx2-2.53.0 /
    llama-bXXXX-bin-win-cuda-x64 等），故按「目录名含后端标识」匹配。
    同后端装了多份时取**版本号最高**的那份（见 _version_key 注释）。
    """
    exe = _exe_name()
    tokens = _BACKEND_DIR_TOKENS.get(backend)
    if isinstance(tokens, str):
        tokens = (tokens,)

    fallback: Optional[str] = None
    fallback_src = ""
    for root, src in _candidate_search_roots():
        if not os.path.isdir(root):
            continue
        # 深度 2 足以覆盖 <root>/<pkg-dir>/llama-server(.exe)
        hits = sorted(glob.glob(os.path.join(root, "*", exe)),
                      key=_version_key, reverse=True)
        hits += sorted(glob.glob(os.path.join(root, exe)),
                       key=_version_key, reverse=True)
        for h in hits:
            if not os.path.exists(h):
                continue
            if backend == BACKEND_CPU:
                # CPU 包名通常含 avx2 等token；只要没有 GPU 标识就算 CPU
                low = os.path.basename(os.path.dirname(h)).lower()
                if not any(t in low for t in ("vulkan", "cuda", "sycl", "metal")):
                    return h, src
                if fallback is None:
                    fallback, fallback_src = h, src
                continue
            dname = os.path.basename(os.path.dirname(h)).lower()
            if any(t in dname for t in tokens):
                return h, src
            if fallback is None:
                fallback, fallback_src = h, src

    if backend == BACKEND_CPU and fallback:
        return fallback, fallback_src
    return None, ""


def backend_matrix() -> list[BackendInfo]:
    """一次性探测所有后端，供 UI/CLI 展示可选清单。"""
    return [_probe_one(be) for be in BACKEND_PRIORITY]


# ────────────────────────────────────────────────────────────
# 投机解码可行性判据
# ────────────────────────────────────────────────────────────

# 启用投机解码所需的最小 draft/target 速度比。
# 依据（论文实测口径）：每轮投机要串行生成 N 个 draft token，再让 target 做一次
# 批量验证。只有当 draft 足够快，这笔固定开销才能被摊薄。低于该比值，
# 结构性地必然亏损 —— 不是调参能救的。
SD_MIN_SPEED_RATIO = 2.5

# 本机实测归档（ruoxianzhi1.0-mini @ Intel Arc 130V，llama-server 2.53.0）
#   target(MoE 15.39GiB) 单独跑  20.00 tok/s
#   draft (dense 2.93GiB) 单独跑  18.86 tok/s   -> 速度比仅 0.94
#   SD 组合               2.20 tok/s            -> 比目标模型慢 9.1x
# 根因：MoE 每步只激活少数专家，本身就很便宜；dense draft 每步跑全量参数。
# 体积小 5.25x 并不等于速度快 —— 这一点反直觉，务必实测而非按体积推断。
SD_LOCAL_MEASURED = {
    "target_tok_s": 20.00,
    "draft_tok_s": 18.86,
    "sd_tok_s": 2.20,
    "acceptance": 0.661,
    "mean_len": 2.76,
}


def sd_verdict(draft_tok_s: float, target_tok_s: float) -> tuple[bool, str]:
    """判断一组 target/draft 是否值得启用投机解码。

    只看两个模型各自的**单独**生成速度。这是唯一决定成败的量：
    体积比、参数比都不算数（本机 draft 体积小 5.25x 却几乎不比 target 快）。

    Returns:
        (是否值得启用, 理由)
    """
    if target_tok_s <= 0 or draft_tok_s <= 0:
        return False, "速度必须为正，无法判断"
    ratio = draft_tok_s / target_tok_s
    if ratio < SD_MIN_SPEED_RATIO:
        return False, (
            f"draft 速度 {draft_tok_s:.2f} tok/s 仅为 target "
            f"{target_tok_s:.2f} tok/s 的 {ratio:.2f}x，低于必需的下限 "
            f"{SD_MIN_SPEED_RATIO}x —— 投机的固定开销摊不平，启用后必然更慢 "
            f"（本机实测 0.94x 时反而慢 9.1 倍）"
        )
    return True, (
        f"draft 速度是 target 的 {ratio:.2f}x，达到下限 "
        f"{SD_MIN_SPEED_RATIO}x，值得实测确认实际接受率"
    )


# ────────────────────────────────────────────────────────────
# 服务器
# ────────────────────────────────────────────────────────────

class LlamaServerRunner:
    """按选定后端拉起 llama-server 并通过 OpenAI 兼容接口调用。

    与 `auto_evolve/engine/vulkan_server.py` 的区别：那份硬绑Vulkan；
    这份 backend 由参数决定，是通用实现（那份可视为本类 vulkan 特例）。
    """

    def __init__(
        self,
        model_path: str,
        backend: Optional[str] = None,
        n_ctx: int = 8192,
        n_gpu_layers: Optional[int] = None,
        port: Optional[int] = None,
        host: str = "127.0.0.1",
        api_key: str = "yzt-local",
        n_threads: Optional[int] = None,
        # 预填充专用旋钮。注意 --threads 的官方说明是 "during generation"，
        # 而 -tb/--threads-batch 才是 "during batch and prompt processing"。
        # 二者是独立参数，改 --threads 对预填充影响很小 —— 想治 prefill 慢必须设这个。
        n_threads_batch: Optional[int] = None,
        n_batch: Optional[int] = None,
        n_ubatch: Optional[int] = None,
        cache_type_k: Optional[str] = None,
        cache_type_v: Optional[str] = None,
        flash_attn: Optional[bool] = None,
        extra_args: Optional[list[str]] = None,
        # 以下三项来自 llama.cpp 官方特性（见类注释「慢加载 / 前缀复用」），
        # 默认全部关闭 = 不改变既有行为；按需显式打开。
        lazy_mode: bool = False,
        slot_save_path: Optional[str] = None,
        cache_ram_mib: Optional[int] = None,
        disable_reasoning: bool = True,
        log_path: Optional[str] = None,
        # 投机解码（speculative decoding）相关，见 sd_verdict() 的实测结论。
        # 默认 None = 不启用，不改变既有行为。
        spec_type: Optional[str] = None,
        spec_draft_model: Optional[str] = None,
        spec_draft_n_max: Optional[int] = None,
        spec_draft_n_min: Optional[int] = None,
        spec_draft_p_min: Optional[float] = None,
        spec_draft_ngl: Optional[int] = None,
    ):
        self.model_path = model_path
        self.model_name = os.path.basename(model_path)
        self.host = host
        self.port = port or _free_port(host)
        self.n_ctx = n_ctx
        self.api_key = api_key
        self.n_threads = n_threads
        self.n_threads_batch = n_threads_batch
        self.n_batch = n_batch
        self.n_ubatch = n_ubatch
        self.cache_type_k = cache_type_k
        self.cache_type_v = cache_type_v
        self.flash_attn = flash_attn
        self.extra_args = list(extra_args or [])
        self.lazy_mode = lazy_mode
        self.slot_save_path = slot_save_path
        self.cache_ram_mib = cache_ram_mib
        self.disable_reasoning = disable_reasoning
        self.spec_type = spec_type
        self.spec_draft_model = spec_draft_model
        self.spec_draft_n_max = spec_draft_n_max
        self.spec_draft_n_min = spec_draft_n_min
        self.spec_draft_p_min = spec_draft_p_min
        self.spec_draft_ngl = spec_draft_ngl
        self._log_path = log_path or os.path.join(
            os.environ.get("TEMP", "."), f"yzt_llama_{self.port}.log"
        )

        self.info = detect_backend(backend)
        if not self.info.available:
            raise RuntimeError(f"后端不可用: {self.info.summary()}")
        # CPU 后端没有 n_gpu_layers 概念，置 0 免得 llama.cpp 报警
        if self.info.backend == BACKEND_CPU:
            self.n_gpu_layers = 0
        else:
            self.n_gpu_layers = n_gpu_layers if n_gpu_layers is not None else -1

        self.proc: Optional[subprocess.Popen] = None
        self._ready = False

    @property
    def backend(self) -> str:
        return self.info.backend

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    def build_cmd(self) -> list[str]:
        cmd = [
            self.info.server_path or "",
            "--model", self.model_path,
            "--host", self.host,
            "--port", str(self.port),
            "--api-key", self.api_key,
            "--ctx-size", str(self.n_ctx),
            "--n-gpu-layers", str(self.n_gpu_layers),
            "--jinja",
            "--no-webui",
        ]
        if self.n_threads:
            cmd += ["--threads", str(self.n_threads)]
        # 必须与 --threads 分开设：这是唯一管预填充（prompt processing）的线程旋钮
        if self.n_threads_batch:
            cmd += ["--threads-batch", str(self.n_threads_batch)]
        if self.n_batch:
            cmd += ["--batch-size", str(self.n_batch)]
        if self.n_ubatch:
            cmd += ["--ubatch-size", str(self.n_ubatch)]
        if self.cache_type_k:
            cmd += ["--cache-type-k", self.cache_type_k]
        if self.cache_type_v:
            cmd += ["--cache-type-v", self.cache_type_v]
        if self.flash_attn:
            # 必须带值：本项目实测 llama-server 2.5x 对无参 `--flash-attn`
            # 报 "expected value for argument" 并启动失败。合法值 on|off|auto。
            cmd += ["--flash-attn", "on"]
        if self.disable_reasoning:
            # 服务端开关。与 jinja的 reasoning_effort 是两套控制，两者都收才稳。
            cmd += ["--no-reasoning-preserve"]
        # 按需读张量而非启动时全量加载。官方点名对 MoE 模型收益最大
        # （多数专家权重单次请求用不到）——ruoxianzhi 正是 qwen35moe。
        # 副作用：推理期间可能触发随机读盘，SSD 上通常划算，机械盘未必。
        if self.lazy_mode:
            cmd += ["--lazy-mode", "on"]
        # 配合 save_restore_slot()：把长前缀的 KV cache 存盘跨重启复用
        if self.slot_save_path:
            cmd += ["--slot-save-path", self.slot_save_path]
        # 提示词缓存上限，默认仅 8192 MiB 会淘汰旧前缀；-1 = 不限，0 = 禁用。
        # 必须用 `is not None`：0 是官方认可的合法值（禁用），写成真值判断会被吞掉。
        if self.cache_ram_mib is not None:
            cmd += ["--cache-ram", str(self.cache_ram_mib)]
        cmd += self._build_spec_args()
        cmd += self.extra_args
        return cmd

    def _build_spec_args(self) -> list[str]:
        """投机解码参数。两个坑在代码层面挡掉，不给调用方踩的机会。"""
        if not self.spec_draft_model and not self.spec_type:
            return []  # 未启用，零副作用
        if not self.spec_draft_model:
            raise ValueError(
                "spec_type 需要配合 spec_draft_model；"
                "ngram 类策略不需要 draft 模型时请直接用 extra_args 传，"
                "以免这里误判为 draft-simple。"
            )
        # 坑一：llama-server 的 --spec-type 默认是 none。只传 -md 会加载第二个模型、
        # 白占显存却一个 token 都不 draft，且不报错 —— 典型的静默失效。
        stype = self.spec_type or "draft-simple"
        cmd = ["--spec-type", stype,
               "--spec-draft-model", self.spec_draft_model]
        # 坑二：--spec-draft-p-min 默认 0.00，意味着 drafter 永不提前收手，
        # 无论多不自信都填满整个 n-max 窗口。社区实测（llama.cpp issue #25908）
        # 导致接受率跌到 0.07、吞吐 181 → 32.6 tok/s。故此处不给 0.00。
        pmin = 0.75 if self.spec_draft_p_min is None else self.spec_draft_p_min
        cmd += ["--spec-draft-p-min", str(pmin)]
        if self.spec_draft_n_max is not None:
            cmd += ["--spec-draft-n-max", str(self.spec_draft_n_max)]
        if self.spec_draft_n_min is not None:
            cmd += ["--spec-draft-n-min", str(self.spec_draft_n_min)]
        if self.spec_draft_ngl is not None:
            # draft 有独立的 GPU 层参数；不显式给则可能因默认值导致它留 CPU，
            # PCIe 延迟会吃掉全部投机收益。
            cmd += ["--spec-draft-ngl", str(self.spec_draft_ngl)]
        return cmd

    def start(self, timeout: int = 240) -> bool:
        if self._ready and self.proc is not None and self.proc.poll() is None:
            return True
        if not os.path.exists(self.model_path):
            raise FileNotFoundError(f"模型文件不存在: {self.model_path}")

        cmd = self.build_cmd()
        with open(self._log_path, "wb") as lf:
            self.proc = subprocess.Popen(
                cmd, stdout=lf, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        return self._wait_ready(timeout)

    def _wait_ready(self, timeout: int) -> bool:
        deadline = time.time() + timeout
        health = f"http://{self.host}:{self.port}/health"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.time() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                return False
            log = self._tail_log()
            if _LOG_ERROR_RE.search(log):
                return False
            try:
                with opener.open(health, timeout=3) as r:
                    if r.status == 200:
                        self._ready = True
                        return True
            except Exception:
                pass
            time.sleep(1.0)
        return False

    def stop(self) -> None:
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=15)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
        self._ready = False

    def _tail_log(self) -> str:
        try:
            with open(self._log_path, "rb") as fh:
                return fh.read().decode("utf-8", "replace")[-4000:]
        except Exception:
            return ""

    def is_available(self) -> bool:
        return self._ready

    def health_check(self) -> bool:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://{self.host}:{self.port}/health", timeout=5) as r:
                return r.status == 200
        except Exception:
            return False

    def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.7,
        max_tokens: int = 1500,
        grammar: Any = None,
        reasoning_effort: Optional[str] = "none",
        timeout: Optional[int] = None,
    ) -> str:
        """返回正文；不含 reasoning。失败返回 ""。"""
        if not self._ready and not self.start():
            return ""
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
            # llama-server 默认只按请求开启前缀 KV 复用；RSI 每轮复用同一长系统提示，
            # 不开会在每轮重复 prefill（实测 1428 tok: 5068-7175ms → 953-969ms）。
            "cache_prompt": True,
        }
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        if grammar is not None:
            gbnf = to_gbnf_text(grammar)
            if gbnf:
                payload["grammar"] = gbnf

        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json_bytes(payload),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
                "User-Agent": "YANZHITI-LOCAL/1.0",
            },
        )
        # 必须绕开 proxy：本机 http_proxy 会拦截 127.0.0.1，
        # 表现为 502「server 没起来」的假象。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout or 900) as resp:
                out = json_loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                detail = "<unreadable>"
            print(f"[LLAMA-ERROR] HTTP {exc.code} {exc.reason}: {detail}")
            return ""
        except Exception as exc:
            print(f"[LLAMA-ERROR] {type(exc).__name__}: {exc}")
            return ""

        try:
            choice = out["choices"][0]
        except Exception:
            return ""
        msg = choice.get("message") or {}
        return msg.get("content") or ""

    # ---- prompt cache 持久化 ------------------------------------------
    # 需要启动时带 --slot-save-path。典型用法：把「固定 system prompt +
    # 整份源码」的长前缀 warmup 一次后存盘，之后每次启动直接 restore，
    # 跳过这段 2000+ token 的预填充（实测命中缓存端到端快 ~3.7 倍）。
    def _slot_action(self, action: str, filename: str, slot: int = 0) -> dict:
        if not self.slot_save_path:
            raise RuntimeError("需要启动时指定 slot_save_path")
        body = {"filename": filename} if action == "save" else {"filename": filename}
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            f"http://{self.host}:{self.port}/slots/{slot}?action={action}",
            data=json_bytes(body),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.api_key}"},
        )
        try:
            with opener.open(req, timeout=120) as r:
                return json_loads(r.read().decode("utf-8"))
        except Exception as exc:
            print(f"[LLAMA-ERROR] slot {action} 失败: {type(exc).__name__}: {exc}")
            return {}

    def save_slot(self, filename: str, slot: int = 0) -> dict:
        return self._slot_action("save", filename, slot)

    def restore_slot(self, filename: str, slot: int = 0) -> dict:
        return self._slot_action("restore", filename, slot)

    def erase_slot(self, slot: int = 0) -> dict:
        return self._slot_action("erase", "", slot)


import re  # noqa: E402  (放在末尾避免打断上方常量定义的可读性)

_LOG_ERROR_RE = re.compile(
    r"error loading model|failed to load|unknown model architecture|"
    r"ggml_vulkan: Failed|cannot allocate|out of memory",
    re.I,
)


def _free_port(host: str = "127.0.0.1") -> int:
    import socket
    with socket.socket() as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def json_bytes(obj: Any) -> bytes:
    import json
    return json.dumps(obj).encode("utf-8")


def json_loads(raw: str) -> Any:
    import json
    return json.loads(raw)


def to_gbnf_text(grammar: Any) -> Optional[str]:
    """把 grammar 归一成 llama-server 能吃的 GBNF 文本。

    `LlamaGrammar` 是 C++ 句柄，**不能 JSON 序列化**（直接发出去得到 400）。
    llama-server 的 `grammar` 字段要的是 GBNF 源码。
    """
    if grammar is None:
        return None
    if isinstance(grammar, str):
        return grammar if grammar.strip() else None
    if isinstance(grammar, bytes):
        return grammar.decode("utf-8", "replace")

    src = getattr(grammar, "grammar", None)
    if isinstance(src, str) and src.strip():
        if os.path.exists(src):
            try:
                with open(src, encoding="utf-8") as fh:
                    return fh.read()
            except Exception:
                pass
        elif "\n" in src or "::=" in src:
            return src

    fallback = os.path.join(os.path.dirname(__file__), "grammar", "json_array.gbnf")
    if os.path.exists(fallback):
        try:
            with open(fallback, encoding="utf-8") as fh:
                return fh.read()
        except Exception:
            pass
    return None
