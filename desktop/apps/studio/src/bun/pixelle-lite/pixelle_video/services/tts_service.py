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
TTS (Text-to-Speech) Service - Lite version

Local Edge TTS only. ComfyUI workflow inference has been removed.
"""

import uuid
from pathlib import Path
from typing import Optional

from loguru import logger

from pixelle_video.utils.tts_util import edge_tts
from pixelle_video.tts_voices import speed_to_rate


class TTSService:
    """
    TTS service - local Edge TTS only

    Usage:
        audio_path = await pixelle_video.tts(
            text="你好，世界！",
            voice="zh-CN-YunjianNeural",
            speed=1.2
        )
    """

    def __init__(self, config: dict, core=None):
        """
        Initialize TTS service

        Args:
            config: Full application config dict
            core: PixelleVideoCore instance (unused in lite, kept for API compat)
        """
        self.config = config
        self.core = core

    async def __call__(
        self,
        text: str,
        voice: Optional[str] = None,
        speed: Optional[float] = None,
        inference_mode: Optional[str] = None,
        output_path: Optional[str] = None,
        **params
    ) -> str:
        """
        Generate speech using local Edge TTS

        Args:
            text: Text to convert to speech
            voice: Edge TTS voice ID (default: from config)
            speed: Speech speed multiplier (1.0 = normal, >1.0 = faster)
            inference_mode: Kept for API compatibility, only "local" is supported
            output_path: Custom output path (auto-generated if None)
            **params: Ignored (kept for backward compatibility)

        Returns:
            Generated audio file path
        """
        if inference_mode and inference_mode != "local":
            raise NotImplementedError(
                f"inference_mode='{inference_mode}' is not supported in lite version "
                f"(ComfyUI removed). Only 'local' is available."
            )

        return await self._call_local_tts(
            text=text,
            voice=voice,
            speed=speed,
            output_path=output_path
        )

    async def _call_local_tts(
        self,
        text: str,
        voice: Optional[str] = None,
        speed: Optional[float] = None,
        output_path: Optional[str] = None,
    ) -> str:
        """
        Generate speech using local Edge TTS

        Args:
            text: Text to convert to speech
            voice: Edge TTS voice ID (default: from config)
            speed: Speech speed multiplier (default: from config)
            output_path: Custom output path (auto-generated if None)

        Returns:
            Generated audio file path
        """
        # Get config defaults (schema path: comfyui.tts.local)
        local_config = self.config.get("comfyui", {}).get("tts", {}).get("local", {})

        # Determine voice and speed (param > config)
        final_voice = voice or local_config.get("voice", "zh-CN-YunjianNeural")
        final_speed = speed if speed is not None else local_config.get("speed", 1.2)

        # Convert speed to rate parameter
        rate = speed_to_rate(final_speed)

        logger.info(f"🎙️  Using local Edge TTS: voice={final_voice}, speed={final_speed}x (rate={rate})")

        # Generate output path if not provided
        if not output_path:
            unique_id = uuid.uuid4().hex
            output_path = f"output/{unique_id}.mp3"
            Path("output").mkdir(parents=True, exist_ok=True)

        # Call Edge TTS
        try:
            audio_bytes = await edge_tts(
                text=text,
                voice=final_voice,
                rate=rate,
                output_path=output_path
            )

            logger.info(f"✅ Generated audio (local Edge TTS): {output_path}")
            return output_path

        except Exception as e:
            logger.error(f"Local TTS generation error: {e}")
            raise