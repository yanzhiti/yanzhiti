# -*- coding: utf-8 -*-
"""OpenVINO GenAI backend for managing the OpenVINO server subprocess.

Manages the lifecycle of the OpenVINO GenAI server process, which provides
an OpenAI-compatible API for Intel Arc GPU / CPU / NPU accelerated inference.
"""
from __future__ import annotations

import asyncio
import atexit
import logging
import sys
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator, Optional

import httpx
from pydantic import BaseModel

from yanzhiti.constant import DEFAULT_LOCAL_PROVIDER_DIR
from yanzhiti.providers.provider import ModelInfo

from ..utils.command_runner import (
    ManagedProcess,
    shutdown_process,
    shutdown_process_sync,
    start_command_async,
)

logger = logging.getLogger(__name__)

# Default OpenVINO server script location (within the project)
_DEFAULT_SERVER_SCRIPT = Path(__file__).parent.parent.parent.parent / "openvino_server" / "server.py"


class OpenVINOServerSetupResult(BaseModel):
    """Runtime information for a started OpenVINO server."""

    port: int
    device: str  # "GPU", "CPU", or "NPU"
    model_info: ModelInfo


class OpenVINOBackend:
    """YanZhiTi local model backend for managing OpenVINO GenAI server.

    Similar to LlamaCppBackend but for OpenVINO IR format models.
    Starts an OpenVINO GenAI server as a subprocess that provides
    an OpenAI-compatible API endpoint.
    """

    def __init__(self, server_script: Path | None = None):
        self._server_script = server_script or _DEFAULT_SERVER_SCRIPT
        self._server_process: ManagedProcess | None = None
        self._server_log_task: asyncio.Task[None] | None = None
        self._server_port: int | None = None
        self._server_model_name: str | None = None
        self._server_device: str = "GPU"
        self._server_transitioning = False
        atexit.register(self._shutdown_server_at_exit)

    # -----------------------------
    # Public APIs
    # -----------------------------
    @property
    def server_script(self) -> Path:
        """The path to the OpenVINO server script."""
        return self._server_script

    def check_installation(self) -> tuple[bool, str]:
        """Check if the OpenVINO server script and dependencies exist."""
        if not self._server_script.exists():
            return False, f"OpenVINO server script not found: {self._server_script}"

        # Check if openvino_genai is installed
        try:
            import openvino_genai  # noqa: F401
        except ImportError:
            return False, "openvino-genai package is not installed"

        return True, ""

    def get_server_status(self) -> dict[str, Any]:
        """Return the current OpenVINO server status snapshot."""
        process = self._server_process
        running = bool(process is not None and process.returncode is None)
        return {
            "running": running,
            "port": self._server_port,
            "device": self._server_device,
            "model_name": self._server_model_name,
            "pid": process.pid if running and process is not None else None,
        }

    def is_server_transitioning(self) -> bool:
        """Return whether the OpenVINO server is starting or stopping."""
        return self._server_transitioning

    async def setup_server(
        self,
        model_path: Path,
        model_name: str,
        device: str = "GPU",
        port: int | None = None,
        max_context_length: int | None = None,
    ) -> OpenVINOServerSetupResult:
        """Setup OpenVINO server and return the runtime port and model info.

        Args:
            model_path: Path to an OpenVINO IR model directory
            model_name: Name of the model to be used in the server
            device: Target device ("GPU", "CPU", or "NPU")
            port: Optional fixed server port. None means auto select.
            max_context_length: Not used for OpenVINO (kept for API compat)
        """
        installed, message = self.check_installation()
        if not installed:
            raise RuntimeError(message or "OpenVINO server is not available")

        if not model_path.exists():
            raise FileNotFoundError(f"Model path not found: {model_path}")

        # If the same model is already running on the same port, reuse it
        if (
            model_name == self._server_model_name
            and self._server_process is not None
        ):
            if self._server_process.returncode is None and (
                port is None or port == self._server_port
            ):
                logger.info(
                    "Requested model %s is already served on port %s",
                    model_name,
                    self._server_port,
                )
                return OpenVINOServerSetupResult(
                    port=self._server_port,
                    device=self._server_device,
                    model_info=self._build_model_info(model_name),
                )
            else:
                logger.warning(
                    "Previous OpenVINO server process for model %s exited "
                    "unexpectedly with code %s. Restarting server.",
                    self._server_model_name,
                    self._server_process.returncode,
                )

        if self._server_process and self._server_process.returncode is None:
            await self.shutdown_server()

        self._server_transitioning = True
        port = self._resolve_server_port(port)
        process_kwargs: dict[str, Any] = {}
        if sys.platform != "win32":
            process_kwargs["start_new_session"] = True

        process = await self._create_server_process(
            model_path=model_path,
            model_name=model_name,
            device=device,
            port=port,
            process_kwargs=process_kwargs,
        )

        self._server_process = process
        self._server_port = port
        self._server_model_name = model_name
        self._server_device = device
        self._server_log_task = asyncio.create_task(
            self._drain_server_logs(),
            name="openvino_server_logs",
        )

        try:
            logger.info("Waiting for OpenVINO server to become ready...")
            await self.server_ready()
            logger.info("OpenVINO server is ready")
        except Exception:
            await self.shutdown_server()
            raise
        finally:
            self._server_transitioning = False

        logger.info(
            "OpenVINO server started on port %s for model %s (device: %s)",
            port,
            model_name,
            device,
        )
        return OpenVINOServerSetupResult(
            port=port,
            device=device,
            model_info=self._build_model_info(model_name),
        )

    async def shutdown_server(self) -> None:
        """Shutdown the OpenVINO server if it's running."""
        with self._server_shutdown_context() as process:
            await self._cancel_server_log_task()

            if process and process.returncode is None:
                await shutdown_process(
                    process,
                    graceful_timeout=5.0,
                    kill_timeout=3.0,
                )

    def shutdown_server_sync(self) -> None:
        """Best-effort synchronous cleanup for shutdown and atexit paths."""
        with self._server_shutdown_context() as process:
            self._cancel_server_log_task_nowait()

            if process and process.returncode is None:
                shutdown_process_sync(
                    process,
                    graceful_timeout=5.0,
                    kill_timeout=1.0,
                )

    async def server_ready(
        self,
        timeout: float = 120.0,
    ) -> bool:
        """Check if the OpenVINO server is ready."""
        if not self._server_process or self._server_port is None:
            raise RuntimeError("OpenVINO server process was not created")

        health_url = f"http://127.0.0.1:{self._server_port}/health"
        deadline = asyncio.get_running_loop().time() + timeout
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            while asyncio.get_running_loop().time() < deadline:
                if self._server_process.returncode is not None:
                    raise RuntimeError(
                        "OpenVINO server exited before becoming ready",
                    )
                try:
                    response = await client.get(health_url)
                    if response.status_code < 500:
                        data = response.json()
                        if data.get("status") == "ok":
                            return True
                        # Model still loading
                        logger.info(
                            "OpenVINO health check: status=%s",
                            data.get("status"),
                        )
                except httpx.HTTPError as exc:
                    logger.info(
                        "OpenVINO health check failed for %s: %s",
                        health_url,
                        exc,
                    )

                await asyncio.sleep(2)
        raise RuntimeError("Timed out waiting for OpenVINO server to start")

    # -----------------------------
    # Internal helpers
    # -----------------------------
    async def _create_server_process(
        self,
        model_path: Path,
        model_name: str,
        device: str,
        port: int,
        process_kwargs: dict[str, Any],
    ) -> ManagedProcess:
        """Create the OpenVINO server subprocess."""
        command = [
            sys.executable,
            str(self._server_script),
            "--model_path", str(model_path),
            "--device", device,
            "--host", "127.0.0.1",
            "--port", str(port),
        ]
        logger.info(
            "Start OpenVINO server with command:\n  > %s",
            " ".join(command),
        )
        logger.info(
            "Setting up OpenVINO server for model %s at path %s (device: %s)",
            model_name,
            model_path,
            device,
        )
        return await start_command_async(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **process_kwargs,
        )

    @staticmethod
    def _build_model_info(model_name: str) -> ModelInfo:
        """Build ModelInfo for the OpenVINO model."""
        return ModelInfo(
            id=model_name,
            name=model_name,
            supports_multimodal=False,
            supports_image=False,
            supports_video=False,
            probe_source="probed",
        )

    @staticmethod
    def _resolve_server_port(port: int | None) -> int:
        """Resolve the server port, auto-selecting if None."""
        if port is not None:
            return port
        # Default to 1235 to avoid conflict with LM Studio (1234)
        return 1235

    async def _drain_server_logs(self) -> None:
        """Drain and log the OpenVINO server stdout."""
        if not self._server_process or not self._server_process.stdout:
            return

        while True:
            line = await self._server_process.stdout.readline()
            if not line:
                break
            logger.debug(
                "openvino-server: %s",
                line.decode("utf-8", errors="replace").rstrip(),
            )

    async def _cancel_server_log_task(self) -> None:
        task = self._server_log_task
        if task and not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def _cancel_server_log_task_nowait(self) -> None:
        task = self._server_log_task
        if task and not task.done():
            task.cancel()

    @contextmanager
    def _server_shutdown_context(self) -> Iterator[ManagedProcess | None]:
        self._server_transitioning = True
        process = self._server_process
        try:
            yield process
        finally:
            self._reset_server_state()

    def _reset_server_state(self) -> None:
        self._server_process = None
        self._server_log_task = None
        self._server_port = None
        self._server_model_name = None
        self._server_device = "GPU"
        self._server_transitioning = False

    def _shutdown_server_at_exit(self) -> None:
        with suppress(Exception):
            self.shutdown_server_sync()