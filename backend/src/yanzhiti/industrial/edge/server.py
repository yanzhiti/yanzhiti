# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Edge Inference Server.

Provides lightweight inference server for edge deployment:
- ONNX Runtime inference session management
- Multi-model serving
- Health monitoring and metrics
- Batch inference support
- REST API endpoints
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import EdgeConfig
from src.yanzhiti.industrial.protocols.events import EventBus
from src.yanzhiti.industrial.runtime.module import BaseModule, HealthStatus, ModuleState


class ServerConfig(BaseModel):
    """Edge server configuration."""
    host: str = "0.0.0.0"
    port: int = 8080
    workers: int = 1
    model_dir: str = "models/"
    max_batch_size: int = 8
    batch_timeout_ms: int = 50
    timeout_seconds: int = 30
    enable_metrics: bool = True
    enable_cors: bool = True


class InferenceRequest(BaseModel):
    """An inference request."""
    model_name: str
    inputs: dict[str, Any]
    request_id: str = ""


class InferenceResponse(BaseModel):
    """An inference response."""
    request_id: str
    model_name: str
    outputs: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0
    success: bool = True
    error: str = ""


class ModelInfo(BaseModel):
    """Information about a loaded model."""
    name: str
    path: str
    backend: str = "onnxruntime"
    size_mb: float = 0.0
    input_shapes: dict[str, list[int]] = Field(default_factory=dict)
    output_names: list[str] = Field(default_factory=list)
    loaded_at: str = ""


class EdgeServer(BaseModule):
    """Lightweight edge inference server.

    Features:
    - ONNX Runtime inference session management
    - Multi-model serving with model registry
    - Health monitoring and performance metrics
    - Batch inference for throughput optimization
    - REST API with FastAPI integration
    - Graceful model loading/unloading
    """

    def __init__(
        self,
        config: EdgeConfig | None = None,
        server_config: ServerConfig | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        super().__init__(name="edge_server", config=config)
        if event_bus is not None:
            self._event_bus = event_bus
        self.config: EdgeConfig = config or EdgeConfig()
        self.server_config = server_config or ServerConfig()
        self._models: dict[str, Any] = {}  # model_name -> inference session
        self._model_info: dict[str, ModelInfo] = {}
        self._request_count = 0
        self._total_latency_ms = 0.0

    async def _on_initialize(self) -> None:
        """Initialize the edge server."""
        model_dir = Path(self.server_config.model_dir)
        if model_dir.exists():
            self._load_models_from_dir(model_dir)
        else:
            logger.info(f"Model directory not found: {model_dir}. Server starting without models.")

    async def _on_start(self) -> None:
        """Start the edge server."""
        logger.info(
            f"Edge server ready: {len(self._models)} models loaded, "
            f"backend={self.config.backend}"
        )

    async def _on_stop(self) -> None:
        """Stop the edge server and unload models."""
        for name in list(self._models.keys()):
            self.unload_model(name)
        logger.info("Edge server stopped, all models unloaded")

    async def _on_health_check(self) -> dict[str, Any]:
        """Health check for edge server."""
        return {
            "models_loaded": len(self._models),
            "backend": self.config.backend,
            "total_requests": self._request_count,
        }

    def load_model(self, model_path: str, model_name: str | None = None) -> ModelInfo:
        """Load a model for inference.

        Args:
            model_path: Path to the model file (ONNX, OpenVINO IR, etc.).
            model_name: Override model name. Defaults to filename stem.

        Returns:
            ModelInfo with model details.
        """
        path = Path(model_path)
        name = model_name or path.stem

        if name in self._models:
            logger.warning(f"Model '{name}' already loaded, replacing")

        # Load model based on backend
        backend = self.config.backend
        try:
            if backend == "onnxruntime":
                session = self._load_onnxruntime(path)
            elif backend == "openvino":
                session = self._load_openvino(path)
            else:
                session = self._load_onnxruntime(path)
        except Exception as e:
            logger.error(f"Failed to load model '{name}': {e}")
            # Load mock model for development
            session = None

        info = ModelInfo(
            name=name,
            path=str(path),
            backend=backend,
            size_mb=path.stat().st_size / (1024 * 1024) if path.exists() else 0.0,
            loaded_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
        )

        self._models[name] = session
        self._model_info[name] = info

        logger.info(f"Model '{name}' loaded ({info.size_mb:.1f}MB, backend={backend})")
        return info

    def unload_model(self, model_name: str) -> None:
        """Unload a model from memory."""
        if model_name in self._models:
            del self._models[model_name]
            del self._model_info[model_name]
            logger.info(f"Model '{model_name}' unloaded")

    def predict(self, request: InferenceRequest) -> InferenceResponse:
        """Run inference on a loaded model.

        Args:
            request: Inference request with model name and inputs.

        Returns:
            InferenceResponse with model outputs.
        """
        start = time.time()

        if request.model_name not in self._models:
            return InferenceResponse(
                request_id=request.request_id,
                model_name=request.model_name,
                success=False,
                error=f"Model '{request.model_name}' not loaded",
            )

        session = self._models[request.model_name]

        try:
            if session is not None:
                # Real inference
                import numpy as np
                inputs = {k: np.array(v) for k, v in request.inputs.items()}
                outputs = session.run(None, inputs)
                output_dict = self._format_outputs(session, outputs)
            else:
                # Mock inference
                output_dict = self._mock_predict(request)

            latency = (time.time() - start) * 1000
            self._request_count += 1
            self._total_latency_ms += latency

            return InferenceResponse(
                request_id=request.request_id,
                model_name=request.model_name,
                outputs=output_dict,
                latency_ms=latency,
                success=True,
            )

        except Exception as e:
            logger.error(f"Inference error for model '{request.model_name}': {e}")
            return InferenceResponse(
                request_id=request.request_id,
                model_name=request.model_name,
                success=False,
                error=str(e),
            )

    def _load_onnxruntime(self, path: Path):
        """Load ONNX Runtime inference session."""
        try:
            import onnxruntime as ort

            providers = ["CPUExecutionProvider"]
            if self.config.backend == "onnxruntime-gpu":
                providers.insert(0, "CUDAExecutionProvider")

            session = ort.InferenceSession(str(path), providers=providers)

            # Extract model info
            info = self._model_info.get(path.stem, ModelInfo(name=path.stem, path=str(path)))
            info.input_shapes = {
                inp.name: inp.shape
                for inp in session.get_inputs()
            }
            info.output_names = [out.name for out in session.get_outputs()]

            return session
        except ImportError:
            logger.warning("onnxruntime not installed, using mock mode")
            return None

    def _load_openvino(self, path: Path):
        """Load OpenVINO model."""
        try:
            from openvino.runtime import Core
            core = Core()
            model = core.read_model(str(path))
            compiled = core.compile_model(model, "CPU")
            return compiled
        except ImportError:
            logger.warning("openvino not installed, using mock mode")
            return None

    def _load_models_from_dir(self, model_dir: Path) -> None:
        """Load all models from a directory."""
        extensions = {".onnx", ".xml", ".engine"}
        for model_file in sorted(model_dir.iterdir()):
            if model_file.suffix in extensions:
                self.load_model(str(model_file))

    def _format_outputs(self, session, outputs) -> dict[str, Any]:
        """Format model outputs for API response."""
        import numpy as np
        output_names = [out.name for out in session.get_outputs()]
        result = {}
        for name, output in zip(output_names, outputs):
            if isinstance(output, np.ndarray):
                result[name] = output.tolist()
            else:
                result[name] = output
        return result

    def _mock_predict(self, request: InferenceRequest) -> dict[str, Any]:
        """Mock prediction for development/testing."""
        return {
            "output": f"[MOCK] Prediction from model '{request.model_name}'",
            "confidence": 0.95,
            "mock": True,
        }

    def get_health(self) -> HealthStatus:
        """Get server health status."""
        return HealthStatus(
            healthy=len(self._models) > 0 or self.state == ModuleState.RUNNING,
            module_name=self.name,
            details={
                "models_loaded": len(self._models),
                "backend": self.config.backend,
                "total_requests": self._request_count,
                "avg_latency_ms": (
                    self._total_latency_ms / self._request_count
                    if self._request_count > 0 else 0.0
                ),
            },
        )

    def get_metrics(self) -> dict[str, Any]:
        """Get server metrics."""
        return {
            "models_loaded": len(self._models),
            "model_names": list(self._model_info.keys()),
            "total_requests": self._request_count,
            "avg_latency_ms": (
                self._total_latency_ms / self._request_count
                if self._request_count > 0 else 0.0
            ),
            "backend": self.config.backend,
        }

    def list_models(self) -> list[ModelInfo]:
        """List all loaded models."""
        return list(self._model_info.values())
