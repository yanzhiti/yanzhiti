#!/usr/bin/env python3
"""
Pixelle-Video Lite - Offline Smoke Test (Phase 0)

Verifies the trimmed pipeline end-to-end WITHOUT network access:
  - Mock TTS: generates silent mp3 via ffmpeg (replaces edge-tts online call)
  - Mock LLM: skipped via mode="fixed" + title param (zero LLM calls)
  - Static template: 1080x1920/static_default.html (zero media generation)
  - Target: ~30s playable mp4 (6 frames x 5s silent audio)

Run:
  venv\\Scripts\\python.exe smoke_test.py
"""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ["PIXELLE_VIDEO_ROOT"] = str(ROOT)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# ---------------------------------------------------------------------------
# Mock TTS - generate silent mp3 via ffmpeg (no network)
# ---------------------------------------------------------------------------
SILENT_DURATION = 5.0  # seconds per frame -> 6 frames * 5s = 30s


async def mock_tts_call(self, text, voice=None, speed=None,
                        inference_mode=None, output_path=None, **params):
    """Replace TTSService.__call__: produce a silent mp3 of fixed duration."""
    if not output_path:
        import uuid
        output_path = str(ROOT / "output" / f"tts_{uuid.uuid4().hex}.mp3")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-y",
         "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
         "-t", str(SILENT_DURATION),
         "-q:a", "9", "-acodec", "libmp3lame",
         output_path],
        check=True, capture_output=True,
    )
    print(f"[mock-tts] silent {SILENT_DURATION}s -> {Path(output_path).name}")
    return output_path


# Patch BEFORE importing pixelle_video services
from pixelle_video.services.tts_service import TTSService  # noqa: E402
TTSService.__call__ = mock_tts_call

from pixelle_video.service import PixelleVideoCore  # noqa: E402

# ---------------------------------------------------------------------------
# Smoke input: 6 paragraphs -> 6 frames (paragraph split mode)
# ---------------------------------------------------------------------------
SMOKE_TEXT = "\n\n".join([
    "第一段旁白：坚持是一种力量，它让平凡变得不平凡。",
    "第二段旁白：每一次跌倒，都是为了更好地站起来。",
    "第三段旁白：行动是治愈恐惧的最好良药。",
    "第四段旁白：成长的道路上从来没有捷径可走。",
    "第五段旁白：收获的喜悦来自日复一日的默默耕耘。",
    "第六段旁白：未来属于那些始终相信梦想之美的人。",
])


async def main() -> int:
    core = PixelleVideoCore()
    await core.initialize()

    output_path = str(ROOT / "output" / "smoke_test.mp4")

    print("\n=== RUNNING SMOKE TEST ===")
    result = await core.generate_video(
        text=SMOKE_TEXT,
        pipeline="standard",
        mode="fixed",                          # skip LLM narration generation
        title="冒烟测试",                       # skip LLM title generation
        split_mode="paragraph",
        frame_template="1080x1920/static_default.html",
        media_width=1080,
        media_height=1920,
        tts_inference_mode="local",
        output_path=output_path,
    )

    print("\n=== SMOKE TEST RESULT ===")
    print(f"video_path : {result.video_path}")
    print(f"duration   : {result.duration:.2f}s")
    print(f"file_size  : {result.file_size:,} bytes ({result.file_size / 1048576:.2f} MB)")

    # --- ffprobe verification ---
    probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", result.video_path],
        capture_output=True, text=True,
    )
    if probe.returncode != 0:
        print(f"[FAIL] ffprobe error: {probe.stderr}")
        return 1

    info = json.loads(probe.stdout)
    fmt = info.get("format", {})
    print("\n=== FFPROBE ===")
    print(f"format     : {fmt.get('format_name')}")
    print(f"duration   : {fmt.get('duration')}s")

    has_video = False
    has_audio = False
    for s in info.get("streams", []):
        ct = s.get("codec_type")
        print(f"stream     : {ct} {s.get('codec_name')} "
              f"{s.get('width', '')}x{s.get('height', '')}" if ct == "video"
              else f"stream     : {ct} {s.get('codec_name')} "
                   f"{s.get('sample_rate', '')}Hz")
        if ct == "video":
            has_video = True
        if ct == "audio":
            has_audio = True

    # --- Assertions ---
    duration = float(fmt.get("duration", 0))
    ok = True
    if not has_video:
        print("[FAIL] no video stream")
        ok = False
    if not has_audio:
        print("[FAIL] no audio stream")
        ok = False
    if duration < 25 or duration > 35:
        print(f"[FAIL] duration {duration:.1f}s outside 25-35s target")
        ok = False
    else:
        print(f"[OK] duration {duration:.1f}s within 25-35s target")

    await core.cleanup()
    print("\n[SMOKE TEST PASSED]" if ok else "\n[SMOKE TEST FAILED]")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))