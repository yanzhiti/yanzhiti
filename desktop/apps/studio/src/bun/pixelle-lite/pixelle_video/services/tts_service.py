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
        # Offline fallback chain: Edge TTS needs network (speech.platform.bing.com)
        # and is blocked on plenty of networks, so Windows SAPI (System.Speech)
        # is used as a local engine. config: comfyui.tts.local.engine = auto|edge|sapi
        local_config = self.config.get("comfyui", {}).get("tts", {}).get("local", {})
        engine = str(local_config.get("engine") or "auto").lower()

        if inference_mode and inference_mode not in ("local", "sapi"):
            raise NotImplementedError(
                f"inference_mode='{inference_mode}' is not supported in lite version "
                f"(ComfyUI removed). Available: 'local' (Edge TTS), 'sapi' (offline)."
            )

        if inference_mode == "sapi" or engine == "sapi":
            return await self._call_sapi_tts(
                text=text,
                voice=voice,
                speed=speed,
                output_path=output_path
            )

        try:
            return await self._call_local_tts(
                text=text,
                voice=voice,
                speed=speed,
                output_path=output_path
            )
        except Exception as exc:  # noqa: BLE001
            if engine == "edge":
                raise
            logger.warning(
                f"⚠️  Edge TTS failed ({exc}); falling back to offline Windows SAPI "
                f"(set comfyui.tts.local.engine='edge' to disable the fallback)"
            )
            return await self._call_sapi_tts(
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

    # ------------------------------------------------------------------
    # Offline engine: Windows SAPI (System.Speech), no network required
    # ------------------------------------------------------------------
    async def _call_sapi_tts(
        self,
        text: str,
        voice: Optional[str] = None,
        speed: Optional[float] = None,
        output_path: Optional[str] = None,
    ) -> str:
        """Synthesize speech offline with the Windows SAPI voice.

        Writes a temporary WAV through PowerShell (System.Speech) and transcodes
        it to mp3 with ffmpeg, so the rest of the pipeline keeps getting mp3.
        Voice names differ from Edge TTS: the configured ``sapi_voice`` is matched
        as a substring against installed voices, then any zh-* voice, then the
        system default.
        """
        import os
        import subprocess
        import tempfile
        from pathlib import Path as _Path

        local_config = self.config.get("comfyui", {}).get("tts", {}).get("local", {})
        final_speed = speed if speed is not None else local_config.get("speed", 1.2)
        voice_pref = voice or local_config.get("sapi_voice") or ""

        # SAPI Rate is -10..10 (0 = normal); map the 0.5x..2.0x multiplier onto it.
        rate = max(-10, min(10, int(round((float(final_speed) - 1.0) * 10))))

        if not output_path:
            unique_id = uuid.uuid4().hex
            output_path = f"output/{unique_id}.mp3"
            Path("output").mkdir(parents=True, exist_ok=True)
        else:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)

        logger.info(
            f"🎙️  Using offline Windows SAPI TTS: voice={voice_pref or 'auto(zh)'}, "
            f"speed={final_speed}x (rate={rate})"
        )

        tmp_dir = tempfile.mkdtemp(prefix="pixelle_sapi_")
        text_path = os.path.join(tmp_dir, "text.txt")
        wav_path = os.path.join(tmp_dir, "speech.wav")
        ps1_path = os.path.join(tmp_dir, "speak.ps1")

        with open(text_path, "w", encoding="utf-8") as fh:
            fh.write(text)

        ps1 = r"""
    param([string]$TextPath, [string]$WavPath, [int]$Rate = 0, [string]$VoiceName = "")
    $ErrorActionPreference = "Stop"
    Add-Type -AssemblyName System.Speech
    $text = [System.IO.File]::ReadAllText($TextPath, [System.Text.Encoding]::UTF8)
    $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
    $voices = $synth.GetInstalledVoices()
    $chosen = $null
    if ($VoiceName) {
      foreach ($v in $voices) { if ($v.VoiceInfo.Name -like "*$VoiceName*") { $chosen = $v.VoiceInfo.Name; break } }
    }
    if (-not $chosen) {
      foreach ($v in $voices) { if ($v.VoiceInfo.Culture.Name -like "zh*") { $chosen = $v.VoiceInfo.Name; break } }
    }
    if (-not $chosen -and $voices.Count -gt 0) { $chosen = $voices[0].VoiceInfo.Name }
    if ($chosen) { $synth.SelectVoice($chosen) }
    $synth.Rate = $Rate
    $synth.SetOutputToWaveFile($WavPath)
    $synth.Speak($text)
    $synth.Dispose()
    Write-Output "voice=$chosen"
    """
        with open(ps1_path, "w", encoding="utf-8", newline="\r\n") as fh:
            fh.write(ps1)

        try:
            proc = subprocess.run(
                [
                    "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", ps1_path,
                    "-TextPath", text_path,
                    "-WavPath", wav_path,
                    "-Rate", str(rate),
                    "-VoiceName", voice_pref,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode != 0 or not os.path.exists(wav_path) or os.path.getsize(wav_path) == 0:
                raise RuntimeError(
                    f"Windows SAPI synthesis failed (rc={proc.returncode}): "
                    f"{(proc.stderr or proc.stdout or '').strip()[:400]}"
                )
            if proc.stdout.strip():
                logger.debug(f"  SAPI: {proc.stdout.strip()}")

            transcode = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", wav_path,
                 "-codec:a", "libmp3lame", "-q:a", "3", output_path],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            if transcode.returncode != 0 or not os.path.exists(output_path):
                raise RuntimeError(
                    f"ffmpeg failed to transcode SAPI audio: "
                    f"{(transcode.stderr or '').strip()[:400]}"
                )

            logger.info(f"✅ Generated audio (offline Windows SAPI): {output_path}")
            return output_path
        finally:
            for leftover in (text_path, wav_path, ps1_path):
                _Path(leftover).unlink(missing_ok=True)
            _Path(tmp_dir).rmdir()
