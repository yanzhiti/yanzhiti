# -*- coding: utf-8 -*-
"""Facade for local llama.cpp and model download management."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from ..constant import DEFAULT_LOCAL_PROVIDER_DIR
from ..utils import system_info

from .llamacpp import LlamaCppBackend, LlamaCppServerSetupResult
from .model_manager import LocalModelInfo as RecommendedLocalModelInfo
from .model_manager import ModelManager, DownloadSource


logger = logging.getLogger(__name__)


class LocalModelConfig(BaseModel):
    """Persistent local runtime settings for embedded llama.cpp."""

    max_context_length: int = Field(
        default=65536,
        description="Maximum context length passed to llama.cpp on startup.",
        ge=32768,
    )
    port: int | None = Field(
        default=None,
        description=(
            "Optional fixed port for llama.cpp startup. Null means auto."
        ),
        ge=1,
        le=65535,
    )
    gpu_layers: int = Field(
        default=-1,
        description=(
            "Number of model layers to offload to GPU. "
            "-1 means auto (all layers), 0 means CPU only."
        ),
        ge=-1,
    )
    threads: int = Field(
        default=0,
        description=(
            "Number of threads for llama.cpp. 0 means auto."
        ),
        ge=0,
    )
    batch_size: int = Field(
        default=512,
        description="Logical batch size for prompt processing (-b).",
        ge=1,
    )
    ubatch_size: int = Field(
        default=512,
        description="Physical batch size for prompt processing (-ub).",
        ge=1,
    )
    flash_attention: bool = Field(
        default=False,
        description="Enable Flash Attention for faster inference.",
    )
    model_path: str | None = Field(
        default=None,
        description=(
            "Optional custom model path (GGUF file or directory). "
            "When set, overrides model_id for server startup."
        ),
    )
    llamacpp_bin_path: str | None = Field(
        default=None,
        description=(
            "Optional custom path to llama.cpp binary directory. "
            "When set, overrides the default bin directory for finding "
            "llama-server and ggml backend DLLs (e.g. Vulkan build)."
        ),
    )


class LocalModelManager:  # pylint: disable=too-many-public-methods
    """Single entry point for local runtime downloads and server control."""

    _instance: LocalModelManager | None = None

    DEFAULT_LLAMA_CPP_BASE_URL = (
        # Mirror of "https://github.com/ggml-org/llama.cpp/releases/download"
        "https://download.yanzhiti.yanzhiticore.io/files/models/llama_cpp"
    )
    DEFAULT_LLAMA_CPP_RELEASE_TAG = "b8744"
    CONFIG_FILE_NAME = "config.json"

    def __init__(
        self,
        *,
        model_manager: ModelManager | None = None,
        llamacpp_backend: LlamaCppBackend | None = None,
    ) -> None:
        self._model_manager = model_manager or ModelManager()
        self._llamacpp_backend = llamacpp_backend or LlamaCppBackend()
        self._server_lifecycle_lock = asyncio.Lock()
        self._config_path = DEFAULT_LOCAL_PROVIDER_DIR / self.CONFIG_FILE_NAME
        self._config = self._load_config()

    def _load_config(self) -> LocalModelConfig:
        """Load persisted local runtime settings from disk."""
        if not self._config_path.exists():
            return LocalModelConfig()

        try:
            with open(self._config_path, "r", encoding="utf-8") as file_obj:
                payload = json.load(file_obj)
            return LocalModelConfig.model_validate(payload)
        except (OSError, ValueError, ValidationError) as exc:
            logger.warning(
                "Failed to load local model config from %s: %s",
                self._config_path,
                exc,
            )
            return LocalModelConfig()

    def _detect_vulkan_build(self) -> str | None:
        """Detect a Vulkan-enabled llama.cpp build directory.

        Search order:
        1. Project-relative ``llama-prism-vulkan/`` directory
        2. ``<default_bin>/vulkan/`` subdirectory
        3. ``<default_bin>/`` itself (if it already contains ggml-vulkan.dll)

        Returns the directory path as a string if found, else None.
        """
        default_bin = DEFAULT_LOCAL_PROVIDER_DIR / "bin"
        server_name = "llama-server.exe" if os.name == "nt" else "llama-server"
        vulkan_lib = "ggml-vulkan.dll" if os.name == "nt" else "libggml-vulkan.so"

        # Candidate directories to check
        candidates: list[Path] = []

        # 1. Project-relative: src/yanzhiti/local_models/ → YANZHITI07/
        try:
            project_root = Path(__file__).resolve().parents[3]
            candidates.append(project_root / "llama-prism-vulkan")
        except (IndexError, ValueError):
            pass

        # 2. Vulkan subdirectory under default bin
        candidates.append(default_bin / "vulkan")

        # 3. Default bin itself
        candidates.append(default_bin)

        for candidate in candidates:
            if (candidate / server_name).is_file() and (candidate / vulkan_lib).is_file():
                return str(candidate.resolve())

        return None

    @staticmethod
    def _write_config_file(
        config_path,
        payload: dict[str, Any],
    ) -> None:
        """Write local runtime settings to disk in a worker thread."""
        config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(config_path, "w", encoding="utf-8") as file_obj:
            json.dump(
                payload,
                file_obj,
                ensure_ascii=False,
                indent=2,
            )
        try:
            config_path.chmod(0o600)
        except OSError:
            pass

    async def _save_config(self) -> None:
        """Persist local runtime settings to disk without blocking the loop."""
        await asyncio.to_thread(
            self._write_config_file,
            self._config_path,
            self._config.model_dump(),
        )

    def get_config(self) -> LocalModelConfig:
        """Return a defensive copy of the current local runtime settings."""
        return self._config.model_copy(deep=True)

    async def set_max_context_length(self, max_context_length: int) -> None:
        """Persist the max context length for future llama.cpp startups."""
        async with self._server_lifecycle_lock:
            self._config.max_context_length = max_context_length
            await self._save_config()

    async def set_port(self, port: int | None) -> None:
        """Persist the llama.cpp server port for future startups."""
        async with self._server_lifecycle_lock:
            self._config.port = port
            await self._save_config()

    async def set_gpu_layers(self, gpu_layers: int) -> None:
        """Persist the GPU layers setting for future llama.cpp startups."""
        async with self._server_lifecycle_lock:
            self._config.gpu_layers = gpu_layers
            await self._save_config()

    async def set_threads(self, threads: int) -> None:
        """Persist the threads setting for future llama.cpp startups."""
        async with self._server_lifecycle_lock:
            self._config.threads = threads
            await self._save_config()

    async def set_batch_size(self, batch_size: int) -> None:
        """Persist the logical batch size for future llama.cpp startups."""
        async with self._server_lifecycle_lock:
            self._config.batch_size = batch_size
            await self._save_config()

    async def set_ubatch_size(self, ubatch_size: int) -> None:
        """Persist the physical batch size for future llama.cpp startups."""
        async with self._server_lifecycle_lock:
            self._config.ubatch_size = ubatch_size
            await self._save_config()

    async def set_flash_attention(self, flash_attention: bool) -> None:
        """Persist the Flash Attention setting for future llama.cpp startups."""
        async with self._server_lifecycle_lock:
            self._config.flash_attention = flash_attention
            await self._save_config()

    async def set_model_path(self, model_path: str | None) -> None:
        """Persist the custom model path for future llama.cpp startups."""
        async with self._server_lifecycle_lock:
            self._config.model_path = model_path
            await self._save_config()

    async def set_llamacpp_bin_path(self, llamacpp_bin_path: str | None) -> None:
        """Persist the custom llama.cpp binary directory path."""
        async with self._server_lifecycle_lock:
            self._config.llamacpp_bin_path = llamacpp_bin_path
            await self._save_config()

    def check_llamacpp_installation(self) -> tuple[bool, str]:
        """Return whether llama.cpp is already installed locally."""
        return self._llamacpp_backend.check_llamacpp_installation()

    def check_llamacpp_installability(self) -> tuple[bool, str]:
        """Return whether the current environment can install llama.cpp."""
        return self._llamacpp_backend.check_llamacpp_installability()

    async def start_llamacpp_download(self) -> bool:
        """Start the llama.cpp binary download task.

        Returns whether a running llama.cpp server was stopped first.
        """
        async with self._server_lifecycle_lock:
            server_was_running = bool(
                self._llamacpp_backend.get_server_status().get("running"),
            )
            if server_was_running:
                await self._llamacpp_backend.shutdown_server()

            self._llamacpp_backend.download(
                self.DEFAULT_LLAMA_CPP_BASE_URL,
                self.DEFAULT_LLAMA_CPP_RELEASE_TAG,
            )
            return server_was_running

    async def has_update(self) -> bool:
        """Return whether a llama.cpp update is available for download."""
        return await self._llamacpp_backend.has_update(
            self.DEFAULT_LLAMA_CPP_RELEASE_TAG,
        )

    async def check_llamacpp_server_ready(
        self,
        timeout: float = 120.0,
    ) -> bool:
        """Return whether the llama.cpp server is ready."""
        return await self._llamacpp_backend.server_ready(timeout=timeout)

    def get_llamacpp_download_progress(self) -> dict[str, Any]:
        """Return the current llama.cpp download progress."""
        return self._llamacpp_backend.get_download_progress()

    def get_llamacpp_server_status(self) -> dict[str, Any]:
        """Return the current llama.cpp server status."""
        return self._llamacpp_backend.get_server_status()

    def is_llamacpp_server_transitioning(self) -> bool:
        """Return whether the llama.cpp server is starting or stopping."""
        return self._llamacpp_backend.is_server_transitioning()

    def cancel_llamacpp_download(self) -> None:
        """Cancel the current llama.cpp download task."""
        self._llamacpp_backend.cancel_download()

    def get_recommended_models(
        self,
    ) -> list[RecommendedLocalModelInfo]:
        """Return recommended local models for the current machine."""
        return self._model_manager.get_recommended_models()

    def is_model_downloaded(self, model_name: str) -> bool:
        """Return whether the requested model is already downloaded."""
        return self._model_manager.is_downloaded(model_name)

    def list_downloaded_models(self) -> list[RecommendedLocalModelInfo]:
        """Return all downloaded local model repositories."""
        return self._model_manager.list_downloaded_models()

    def start_model_download(
        self,
        model_id: str,
        source: DownloadSource | None = None,
    ) -> None:
        """Start downloading the requested model."""
        self._model_manager.download_model(model_id, source=source)

    def get_model_download_progress(self) -> dict[str, Any]:
        """Return the current model download progress."""
        return self._model_manager.get_download_progress()

    def cancel_model_download(self) -> None:
        """Cancel the current model download task."""
        self._model_manager.cancel_download()

    def remove_downloaded_model(self, model_id: str) -> None:
        """Delete a downloaded local model by repo id or directory name."""
        self._model_manager.remove_downloaded_model(model_id)

    async def setup_server(
        self,
        model_id: str,
    ) -> LlamaCppServerSetupResult:
        """Start the llama.cpp server for the specified model."""
        async with self._server_lifecycle_lock:
            # If a custom model_path is configured, use it instead of model_id
            model_path = (
                Path(self._config.model_path)
                if self._config.model_path
                else self._model_manager.get_model_dir(model_id)
            )
            return await self._llamacpp_backend.setup_server(
                model_path=model_path,
                model_name=model_id,
                max_context_length=self._config.max_context_length,
                port=self._config.port,
                gpu_layers=self._config.gpu_layers,
                threads=self._config.threads,
                batch_size=self._config.batch_size,
                ubatch_size=self._config.ubatch_size,
                flash_attention=self._config.flash_attention,
                bin_path=self._config.llamacpp_bin_path,
            )

    async def shutdown_server(self) -> None:
        """Stop the current llama.cpp server if it is running."""
        async with self._server_lifecycle_lock:
            await self._llamacpp_backend.shutdown_server()

    def shutdown_server_sync(self) -> None:
        """Best-effort synchronous shutdown for process teardown paths."""
        self._llamacpp_backend.shutdown_server_sync()

    async def auto_optimize_config(self) -> LocalModelConfig:
        """Auto-detect hardware and compute optimal llama.cpp parameters.

        Strategy:
        - GPU layers: -1 (auto) if GPU detected, else 0 (CPU-only)
        - Threads: physical CPU cores (capped at 16)
        - Batch size: 1024 for GPU, 512 for CPU-only
        - Ubatch size: 512 (safe default for most hardware)
        - Flash attention: enabled if GPU is available
        - Context length: based on available memory
        """
        hw = system_info.get_system_info()
        memory_gb = hw.get("memory_gb", 8.0)
        cuda_version = hw.get("cuda_version")
        has_gpu = cuda_version is not None
        vram_gb = hw.get("vram_gb", 0.0)

        # Detect Intel Vulkan GPU (non-CUDA but still GPU-capable)
        has_vulkan_gpu = False
        if not has_gpu and system_info.get_os_name() == "windows":
            try:
                import subprocess
                # Use PowerShell Get-CimInstance (wmic is deprecated on Win11+)
                result = subprocess.run(
                    [
                        "powershell", "-Command",
                        "Get-CimInstance Win32_VideoController "
                        "| Select-Object -ExpandProperty Name",
                    ],
                    capture_output=True, text=True, timeout=8,
                )
                gpu_names = result.stdout.lower()
                # Intel Arc / Iris / UHD are Vulkan-capable iGPUs/dGPUs
                intel_gpu_keywords = ("arc", "iris", "uhd", "xess", "xe graphics")
                if "intel" in gpu_names and any(kw in gpu_names for kw in intel_gpu_keywords):
                    has_vulkan_gpu = True
                    logger.info("Detected Intel Vulkan GPU via PowerShell: %s", gpu_names.strip())
            except Exception:
                pass

        # Also check for Vulkan GPU on Linux
        if not has_gpu and not has_vulkan_gpu and system_info.get_os_name() == "linux":
            if Path("/dev/dri").exists():
                has_vulkan_gpu = True
                logger.info("Detected Vulkan GPU via /dev/dri")

        effective_gpu = has_gpu or has_vulkan_gpu

        # Detect Intel GPU VRAM (not covered by nvidia-smi)
        intel_vram_gb = 0.0
        intel_gpu_raw_names = ""
        if has_vulkan_gpu and system_info.get_os_name() == "windows":
            try:
                import subprocess
                # Get GPU names for VRAM parsing from name string
                result_name = subprocess.run(
                    [
                        "powershell", "-Command",
                        "Get-CimInstance Win32_VideoController "
                        "| Select-Object -ExpandProperty Name",
                    ],
                    capture_output=True, text=True, timeout=8,
                )
                intel_gpu_raw_names = result_name.stdout

                # Get AdapterRAM (may underreport for iGPU/dGPU shared memory)
                result_ram = subprocess.run(
                    [
                        "powershell", "-Command",
                        "Get-CimInstance Win32_VideoController "
                        "| Select-Object -ExpandProperty AdapterRAM",
                    ],
                    capture_output=True, text=True, timeout=8,
                )
                for line in result_ram.stdout.strip().splitlines():
                    line = line.strip()
                    if line and line.isdigit():
                        vram_bytes = int(line)
                        intel_vram_gb = max(intel_vram_gb, vram_bytes / (1024 ** 3))

                # Parse VRAM from GPU name: e.g. "Intel(R) Arc(TM) 130V GPU (16GB)"
                import re
                vram_match = re.search(r"\((\d+)\s*GB\)", intel_gpu_raw_names, re.IGNORECASE)
                if vram_match:
                    name_vram_gb = float(vram_match.group(1))
                    # GPU name VRAM is more reliable for discrete Intel Arc
                    adapter_vram_gb = intel_vram_gb  # save original AdapterRAM value
                    if name_vram_gb > intel_vram_gb:
                        intel_vram_gb = name_vram_gb
                    logger.info(
                        "VRAM detection: name_parsed=%.1f GB, adapter_ram=%.1f GB, using=%.1f GB",
                        name_vram_gb, adapter_vram_gb, intel_vram_gb,
                    )

                if intel_vram_gb > 0:
                    logger.info("Detected Intel GPU VRAM: %.1f GB", intel_vram_gb)
            except Exception:
                pass

        effective_vram_gb = vram_gb if has_gpu else intel_vram_gb

        # GPU layers
        if effective_gpu:
            gpu_layers = -1  # auto: let llama.cpp detect all layers
        else:
            gpu_layers = 0   # CPU-only

        # Threads: physical cores, capped
        cpu_count = os.cpu_count() or 4
        # Use half of logical cores (approximate physical cores for hyperthreading)
        physical_cores = max(1, cpu_count // 2)
        threads = min(physical_cores, 16)

        # Batch sizes
        if effective_gpu:
            batch_size = 1024
            ubatch_size = 512
        else:
            batch_size = 512
            ubatch_size = 256

        # Flash attention: enable if GPU available
        flash_attention = effective_gpu

        # Context length: scale with available memory
        # Rule of thumb: ~2GB per 32K context for a 27B model
        # Conservative: use 32K for <16GB, 64K for 16-32GB, 128K for >32GB
        if memory_gb >= 32:
            max_context_length = 131072
        elif memory_gb >= 16:
            max_context_length = 65536
        else:
            max_context_length = 32768

        # If we have VRAM info and it's small, reduce context
        if effective_gpu and effective_vram_gb > 0 and effective_vram_gb < 4:
            max_context_length = min(max_context_length, 32768)

        # Detect model file size to refine context length
        model_path = self._config.model_path
        if model_path:
            try:
                model_file = Path(model_path)
                if model_file.exists():
                    model_size_gb = model_file.stat().st_size / (1024 ** 3)
                    # For very large models (>8GB), reduce context to fit memory
                    if model_size_gb > 8 and memory_gb < 32:
                        max_context_length = min(max_context_length, 32768)
                    # For Q1/Q2 quantized models, they're smaller, can afford more context
                    if model_size_gb < 5 and effective_gpu:
                        ubatch_size = 1024  # Larger ubatch for small models on GPU
            except OSError:
                pass

        # Detect Vulkan-enabled llama.cpp build directory
        vulkan_bin_path = None
        if effective_gpu and has_vulkan_gpu:
            vulkan_bin_path = self._detect_vulkan_build()
            if vulkan_bin_path:
                logger.info("Detected Vulkan-enabled llama.cpp build: %s", vulkan_bin_path)

        # Apply optimized values
        async with self._server_lifecycle_lock:
            self._config.gpu_layers = gpu_layers
            self._config.threads = threads
            self._config.batch_size = batch_size
            self._config.ubatch_size = ubatch_size
            self._config.flash_attention = flash_attention
            self._config.max_context_length = max_context_length
            if vulkan_bin_path:
                self._config.llamacpp_bin_path = vulkan_bin_path
            # Keep model_path and port as-is (user-set values)
            await self._save_config()

        logger.info(
            "Auto-optimized config: gpu_layers=%d, threads=%d, batch=%d, "
            "ubatch=%d, flash_attn=%s, ctx=%d, vulkan_bin=%s (mem=%.1fGB, gpu=%s, vram=%.1fGB)",
            gpu_layers, threads, batch_size, ubatch_size,
            flash_attention, max_context_length,
            vulkan_bin_path or "(default)",
            memory_gb, effective_gpu, effective_vram_gb,
        )

        return self.get_config()

    def _detect_vulkan_build(self) -> str | None:
        """Detect a Vulkan-enabled llama.cpp build directory.

        Search order:
        1. Project-relative ``llama-prism-vulkan/`` directory
        2. ``<default_bin>/vulkan/`` subdirectory
        3. ``<default_bin>/`` itself (if it already contains ggml-vulkan.dll)

        Returns the directory path as a string if found, else None.
        """
        default_bin = DEFAULT_LOCAL_PROVIDER_DIR / "bin"
        server_name = "llama-server.exe" if os.name == "nt" else "llama-server"
        vulkan_lib = "ggml-vulkan.dll" if os.name == "nt" else "libggml-vulkan.so"

        # Candidate directories to check
        candidates: list[Path] = []

        # 1. Project-relative: src/yanzhiti/local_models/ → YANZHITI07/
        try:
            project_root = Path(__file__).resolve().parents[3]
            candidates.append(project_root / "llama-prism-vulkan")
        except (IndexError, ValueError):
            pass

        # 2. Vulkan subdirectory under default bin
        candidates.append(default_bin / "vulkan")

        # 3. Default bin itself
        candidates.append(default_bin)

        for candidate in candidates:
            if (candidate / server_name).is_file() and (candidate / vulkan_lib).is_file():
                return str(candidate.resolve())

        return None

    @staticmethod
    def get_instance() -> LocalModelManager:
        """Return the singleton LocalModelManager instance."""
        # This is a simple module-level singleton pattern. In a more complex
        # application, you might want to use a dependency injection framework.
        if LocalModelManager._instance is None:
            LocalModelManager._instance = LocalModelManager()
        return LocalModelManager._instance
