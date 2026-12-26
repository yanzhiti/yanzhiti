"""用 Windows SAPI 生成测试语音 WAV（16kHz mono）。"""
import os, subprocess, sys, tempfile

import comtypes.client

FFMPEG = r"C:\Users\LML\AppData\Local\Programs\Python\Python313\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v7.1.exe"

def speak_to_wav(text: str, out_path: str):
    engine = comtypes.client.CreateObject("SAPI.SpVoice")
    stream = comtypes.client.CreateObject("SAPI.SpFileStream")
    stream.Open(out_path, 3)
    engine.AudioOutputStream = stream
    engine.Speak(text, 0)
    stream.Close()

def convert_to_16k(in_path: str, out_path: str):
    subprocess.run([FFMPEG, "-y", "-i", in_path, "-ar", "16000",
                    "-ac", "1", "-f", "wav", out_path],
                   capture_output=True)

if __name__ == "__main__":
    tests = [
        ("你好，这是一段中文测试音频，用于测试同声传译的性能。", "zh"),
        ("Hello, this is an English test audio for testing simultaneous interpretation performance.", "en"),
    ]
    out_dir = os.path.join(os.path.dirname(__file__), "test-audio")
    os.makedirs(out_dir, exist_ok=True)
    for text, lang in tests:
        raw = os.path.join(out_dir, f"test-{lang}-raw.wav")
        wav = os.path.join(out_dir, f"test-{lang}.wav")
        speak_to_wav(text, raw)
        convert_to_16k(raw, wav)
        os.unlink(raw)
        import wave
        with wave.open(wav, "rb") as wf:
            dur = wf.getnframes() / wf.getframerate()
        print(f"{lang}: {wav} ({dur:.1f}s)")