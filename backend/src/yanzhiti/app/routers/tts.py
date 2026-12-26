# -*- coding: utf-8 -*-
"""Chat TTS router — read assistant messages aloud.

``POST /api/voice/tts``    markdown text → filtered speakable prose →
                            DashScope CosyVoice synthesis → WAV audio.
``GET  /api/voice/tts/status``
                            whether synthesis is configured, so the web
                            console can fall back to browser speech.

The synthesis core is shared with the SIP voice channel
(:mod:`yanzhiti.app.channels.sip.stt_tts`); the text filter lives in
:mod:`yanzhiti.voice.tts_text`.
"""

from __future__ import annotations

import io
import logging
import os
import wave

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from ...voice.tts_text import prepare_speech_text

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/voice", tags=["tts"])

DEFAULT_TTS_VOICE = "longxiaochun"
_TTS_SAMPLE_RATE = 24000


class TtsRequest(BaseModel):
    """Request body for ``POST /voice/tts``."""

    text: str = Field(..., min_length=1, description="Markdown message text")
    voice: str = Field("", description="CosyVoice voice id (optional)")
    max_chars: int = Field(
        800,
        ge=50,
        le=5000,
        description="Max speakable characters to synthesize",
    )


def _resolve_dashscope_key() -> str:
    """Env var first, then the managed env-var store."""
    key = os.environ.get("DASHSCOPE_API_KEY", "")
    if key:
        return key
    try:
        from ...envs import load_envs

        key = (load_envs() or {}).get("DASHSCOPE_API_KEY", "")
    except Exception:  # noqa: BLE001 - env store is optional
        key = ""
    return key or ""


def _pcm16_to_wav(pcm: bytes, sample_rate: int) -> bytes:
    """Wrap mono 16-bit PCM bytes in a WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()


@router.get("/tts/status")
async def tts_status() -> dict:
    """Report whether server-side TTS synthesis is usable."""
    return {
        "configured": bool(_resolve_dashscope_key()),
        "voice": DEFAULT_TTS_VOICE,
    }


@router.post("/tts")
async def synthesize_message_audio(body: TtsRequest) -> Response:
    """Synthesize the speakable part of a markdown message to WAV."""
    prepared = prepare_speech_text(body.text, body.max_chars)
    if not prepared["has_speech"]:
        raise HTTPException(
            422,
            detail="No speakable content (message is only code/symbols)",
        )
    api_key = _resolve_dashscope_key()
    if not api_key:
        raise HTTPException(
            503,
            detail="DASHSCOPE_API_KEY not configured on the server",
        )

    try:
        from ..channels.sip.stt_tts import synthesize_tts_stream
    except Exception as e:  # noqa: BLE001 - optional deps may be absent
        logger.warning("TTS engine import failed: %s", e)
        raise HTTPException(
            503,
            detail=f"TTS engine unavailable: {e!s}",
        ) from e

    pcm = bytearray()
    try:
        async for chunk in synthesize_tts_stream(
            "aliyun",
            prepared["text"],
            body.voice or DEFAULT_TTS_VOICE,
            api_key=api_key,
            sample_rate=_TTS_SAMPLE_RATE,
        ):
            pcm.extend(chunk)
    except Exception as e:  # noqa: BLE001
        logger.warning("TTS synthesis failed: %s", e)
        raise HTTPException(
            502,
            detail=f"TTS synthesis failed: {e!s}",
        ) from e

    if not pcm:
        raise HTTPException(502, detail="TTS returned empty audio")

    wav = _pcm16_to_wav(bytes(pcm), _TTS_SAMPLE_RATE)
    return Response(
        content=wav,
        media_type="audio/wav",
        headers={
            "X-TTS-Truncated": "1" if prepared["truncated"] else "0",
            "X-TTS-Speakable-Chars": str(prepared["speakable_chars"]),
        },
    )
