# Copyright (C) 2025 AIDC-AI
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#     http://www.apache.org/licenses/LICENSE-2.0
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
Pixelle-Video Lite - Service Layer (trimmed)

Removed vs upstream: image/video analysis services, api_asset_analysis,
persistence, history manager, custom/asset_based pipelines.
ComfyKit lazy initialization restored (selfhost ComfyUI workflows).
"""

import hashlib
import json
from typing import Optional

from comfykit import ComfyKit
from loguru import logger

from pixelle_video.config import config_manager
from pixelle_video.services.llm_service import LLMService
from pixelle_video.services.tts_service import TTSService
from pixelle_video.services.media import MediaService
from pixelle_video.services.api_media import APIProviderMediaService
from pixelle_video.services.video import VideoService
from pixelle_video.services.frame_processor import FrameProcessor
from pixelle_video.pipelines.standard import StandardPipeline


class PixelleVideoCore:
    """
    Pixelle-Video Lite Core - Service Layer

    Architecture:
        PixelleVideoCore (this class)
          ├── config (configuration)
          ├── llm (LLM service - direct OpenAI SDK)
          ├── tts (TTS service - local edge-tts only)
          ├── media (placeholder, ComfyUI removed)
          ├── api_media (API provider media)
          └── pipelines
              └── standard (standard workflow)
    """

    def __init__(self, config_path: str = "config.yaml"):
        self.config = config_manager.config.to_dict()
        self._initialized = False

        # ComfyKit lazy initialization (created on first use, recreated on config change)
        self._comfykit: Optional[ComfyKit] = None
        self._comfykit_config_hash: Optional[str] = None

        # Core services (initialized in initialize())
        self.llm: Optional[LLMService] = None
        self.tts: Optional[TTSService] = None
        self.media: Optional[MediaService] = None
        self.api_media: Optional[APIProviderMediaService] = None
        self.video: Optional[VideoService] = None
        self.frame_processor: Optional[FrameProcessor] = None

        # Video generation pipelines
        self.pipelines = {}

        # Default pipeline callable (for backward compatibility)
        self.generate_video = None

    async def initialize(self):
        """Initialize core capabilities. Must be called before use."""
        if self._initialized:
            logger.warning("Pixelle-Video already initialized")
            return

        logger.info("🚀 Initializing Pixelle-Video Lite...")

        # 1. Initialize core services
        self.llm = LLMService(self.config)
        self.tts = TTSService(self.config, core=self)
        self.api_media = APIProviderMediaService(self.config, core=self)
        self.media = MediaService(self.config, core=self)
        self.image = self.media  # Alias for backward compatibility
        self.video = VideoService()
        self.frame_processor = FrameProcessor(self)

        # 2. Register video generation pipelines
        self.pipelines = {
            "standard": StandardPipeline(self),
        }
        logger.info(f"📹 Registered pipelines: {', '.join(self.pipelines.keys())}")

        # 3. Set default pipeline callable
        self.generate_video = self._create_generate_video_wrapper()

        self._initialized = True
        logger.info("✅ Pixelle-Video Lite initialized successfully\n")

    def _get_comfykit_config(self) -> dict:
        """Get current ComfyKit configuration from config_manager."""
        self.config = config_manager.config.to_dict()
        comfyui_config = self.config.get("comfyui", {})
        kit_config = {}
        if comfyui_config.get("comfyui_url"):
            kit_config["comfyui_url"] = comfyui_config["comfyui_url"]
        if comfyui_config.get("comfyui_api_key"):
            kit_config["api_key"] = comfyui_config["comfyui_api_key"]
        if comfyui_config.get("runninghub_api_key"):
            kit_config["runninghub_api_key"] = comfyui_config["runninghub_api_key"]
        instance_type = comfyui_config.get("runninghub_instance_type")
        if instance_type and instance_type.strip():
            kit_config["runninghub_instance_type"] = instance_type
        return kit_config

    def _compute_comfykit_config_hash(self, config: dict) -> str:
        """Compute hash of ComfyKit configuration for change detection."""
        config_str = json.dumps(config, sort_keys=True)
        return hashlib.md5(config_str.encode()).hexdigest()

    async def _get_or_create_comfykit(self) -> ComfyKit:
        """Get or create ComfyKit instance (lazy init + config change detection)."""
        current_config = self._get_comfykit_config()
        current_hash = self._compute_comfykit_config_hash(current_config)
        if self._comfykit is None or self._comfykit_config_hash != current_hash:
            if self._comfykit is not None:
                logger.info("🔄 ComfyUI configuration changed, recreating ComfyKit instance...")
                try:
                    await self._comfykit.close()
                except Exception as e:
                    logger.warning(f"Failed to close old ComfyKit instance: {e}")
                self._comfykit = None
            logger.info("✨ Creating ComfyKit instance...")
            self._comfykit = ComfyKit(**current_config)
            self._comfykit_config_hash = current_hash
            logger.info("✅ ComfyKit instance created")
        return self._comfykit

    async def cleanup(self):
        """Cleanup resources (close ComfyKit session if any)."""
        if self._comfykit is not None:
            try:
                await self._comfykit.close()
            except Exception as e:
                logger.warning(f"Failed to close ComfyKit: {e}")
            self._comfykit = None

    async def __aenter__(self):
        """Async context manager entry"""
        await self.initialize()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit"""
        await self.cleanup()

    def _create_generate_video_wrapper(self):
        """Create a wrapper function for generate_video with pipeline selection."""

        async def generate_video_wrapper(
            text: str,
            pipeline: str = "standard",
            **kwargs
        ):
            if pipeline not in self.pipelines:
                available = ", ".join(self.pipelines.keys())
                raise ValueError(
                    f"Unknown pipeline: '{pipeline}'. "
                    f"Available pipelines: {available}"
                )

            pipeline_instance = self.pipelines[pipeline]
            return await pipeline_instance(text=text, **kwargs)

        return generate_video_wrapper

    @property
    def project_name(self) -> str:
        """Get project name from config"""
        return self.config.get("project_name", "Pixelle-Video-Lite")

    def __repr__(self) -> str:
        """String representation"""
        status = "initialized" if self._initialized else "not initialized"
        pipelines = f"pipelines={list(self.pipelines.keys())}" if self._initialized else ""
        return f"<PixelleVideoCore project={self.project_name!r} status={status} {pipelines}>"


# Global instance
pixelle_video = PixelleVideoCore()