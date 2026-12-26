#!/usr/bin/env python3
"""人声/伴奏分离 worker（demucs）——JSON-lines stdio 协议，一次性进程。

与 rembg-worker 相同采用一次性模式：主进程每次分离 spawn 一个 worker，
进程内 import torch + 加载模型 + 分离 + 落盘 + 退出。demucs 模型加载约
10-20s，CPU 分离约为音频时长的 10-20 倍（真机实测），加载开销占比很小；
常驻进程的内存占用（torch + 模型 ~1.5GB）与僵尸风险不值得，
ppocr 因识别高频才常驻。

协议（stdout 逐行 JSON，stderr 留给 torch/demucs/tqdm 日志）：
  <- {"op":"separate","input":"/abs/input.wav","stems":2,
      "outDir":"/abs/out","model":"htdemucs"}
     -> {"type":"phase","phase":"loading"}
     -> {"type":"phase","phase":"separating"}
     -> {"type":"done","files":{"vocals":"/abs/out/vocals.wav",
                                "accompaniment":"/abs/out/accompaniment.wav"},
         "seconds":123.4}
     -> {"type":"error","message":"..."}

模型权重由 torch.hub 下载到 TORCH_HOME（主进程通过 env 指到
userData/engines/demucs/models，离线可复用）。输入必须是 wav（主进程
已用 ffmpeg 统一抽好音轨），worker 内部只走 soundfile 读取，不再依赖 ffmpeg。
"""

import json
import os
import sys
import time


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


_loaded = {"name": None, "model": None, "device": None}


def get_model(name):
    if _loaded["model"] is not None and _loaded["name"] == name:
        return _loaded["model"], _loaded["device"]
    emit({"type": "phase", "phase": "loading"})
    import torch

    from demucs.pretrained import get_model as load_demucs_model

    model = load_demucs_model(name)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    model.eval()
    _loaded.update({"name": name, "model": model, "device": device})
    return model, device


def op_separate(req):
    started = time.time()
    input_path = str(req.get("input") or "")
    out_dir = str(req.get("outDir") or "")
    stems = int(req.get("stems") or 2)
    model_name = str(req.get("model") or "htdemucs")
    if not input_path or not os.path.isfile(input_path):
        raise ValueError(f"输入音频不存在：{input_path}")
    if not out_dir:
        raise ValueError("缺少 outDir")
    if stems not in (2, 4):
        raise ValueError(f"stems 只支持 2 或 4，收到：{stems}")
    os.makedirs(out_dir, exist_ok=True)

    model, device = get_model(model_name)
    names = list(model.sources)
    if stems == 2 and "vocals" not in names:
        raise ValueError(f"模型 {model_name} 不含 vocals 声部（sources={names}），无法二轨分离")

    import torch
    from demucs.apply import apply_model
    from demucs.audio import AudioFile, save_audio

    emit({"type": "phase", "phase": "separating"})
    # AudioFile 对 wav 直接走 soundfile；按模型采样率/声道数读取并重采样。
    wav = AudioFile(input_path).read(
        streams=0, samplerate=model.samplerate, channels=model.audio_channels
    )
    if wav.numel() == 0:
        raise ValueError("输入音频没有可解码的音轨")
    # 与 demucs.separate 相同的归一化：按整体均值/方差缩放，避免数值溢出。
    ref = wav.mean(0)
    wav = (wav - ref.mean()) / (ref.std() + 1e-8)
    with torch.no_grad():
        try:
            sources = apply_model(
                model, wav[None], device=device, shifts=1, split=True,
                overlap=0.25, progress=True,
            )
        except TypeError:
            # 旧版 apply_model 没有 progress 参数
            sources = apply_model(
                model, wav[None], device=device, shifts=1, split=True, overlap=0.25,
            )
    sources = sources[0] * ref.std() + ref.mean()  # (nstems, channels, frames)

    files = {}
    if stems == 2:
        vi = names.index("vocals")
        vocals = sources[vi]
        accompaniment = sources.sum(0) - vocals  # 其余声部之和即伴奏
        voc_path = os.path.join(out_dir, "vocals.wav")
        acc_path = os.path.join(out_dir, "accompaniment.wav")
        save_audio(vocals, voc_path, model.samplerate, clip="rescale")
        save_audio(accompaniment, acc_path, model.samplerate, clip="rescale")
        files = {"vocals": voc_path, "accompaniment": acc_path}
    else:
        for i, name in enumerate(names):
            stem_path = os.path.join(out_dir, f"{name}.wav")
            save_audio(sources[i], stem_path, model.samplerate, clip="rescale")
            files[name] = stem_path

    emit({
        "type": "done",
        "files": files,
        "seconds": round(time.time() - started, 1),
    })


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as e:  # noqa: BLE001 - worker 边界，任何异常都要回给主进程
            emit({"type": "error", "message": f"无效 JSON：{e}"})
            continue
        op = req.get("op")
        try:
            if op == "separate":
                op_separate(req)
            elif op == "quit":
                break
            else:
                emit({"type": "error", "message": f"未知 op：{op}"})
        except Exception as e:  # noqa: BLE001
            emit({"type": "error", "message": str(e)})


if __name__ == "__main__":
    main()
