#!/usr/bin/env python3
"""Diffusers 本地生图常驻 worker —— 模型加载一次、反复生成。

跨平台（Windows / macOS / Linux），支持 CUDA / Intel XPU / CPU 三档设备。
用于在 Windows 等非 Apple Silicon 平台上提供本地文生图能力，模型路径由
用户自行配置（指向含 model_index.json 的 diffusers 格式目录），或从
HuggingFace / ModelScope 下载预设模型。

协议（stdout 逐行 JSON；stderr 保留 tqdm 步进，主进程据此解析「生成中 3/30」）：
  <- load {"modelPath":"D:/models/Qwen-Image-2.1","device":"auto","torchDtype":"fp16"}
  -> {"type":"phase","phase":"loading","seconds":N}
  -> {"type":"loaded","seconds":12.3,"device":"cuda"}
  <- generate {"prompt":"...","negativePrompt":"...","width":1024,"height":1024,
               "steps":30,"seed":42,"guidance":7.5,"output":"/abs/path.png"}
  -> {"type":"phase","phase":"generating"}
  -> {"type":"done","seconds":5.2,"output":"/abs/path.png"}
  <- quit
出错时输出 {"type":"error","message":"..."} 并继续等待下一条指令（或退出）。
"""

import json
import os
import sys
import threading
import time


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _detect_device():
    """检测可用推理设备：cuda > xpu > cpu。返回 (device_str, has_xpu)。"""
    try:
        import torch  # noqa: F401
    except ImportError:
        return "cpu", False

    import torch
    if hasattr(torch, "cuda") and torch.cuda.is_available():
        return "cuda", False
    # Intel XPU 需要 intel-extension-for-pytorch
    try:
        import intel_extension_for_pytorch  # noqa: F401
        if hasattr(torch, "xpu") and torch.xpu.is_available():
            return "xpu", True
    except ImportError:
        pass
    return "cpu", False


def _resolve_dtype(name: str, device: str):
    import torch
    if name == "fp16" and device != "cpu":
        return torch.float16
    if name == "bf16" and device != "cpu":
        try:
            return torch.bfloat16
        except AttributeError:
            return torch.float16
    return torch.float32


_model = None
_pipe = None
_model_key = None  # (modelPath, device, dtype)
_device = "cpu"
_busy = threading.Lock()


def _load_model(req):
    global _model, _pipe, _model_key, _device
    model_path = req.get("modelPath")
    if not model_path or not os.path.isdir(model_path):
        raise ValueError(f"模型路径不存在或不是目录：{model_path}")
    index_file = os.path.join(model_path, "model_index.json")
    if not os.path.isfile(index_file):
        raise ValueError(f"路径下未找到 model_index.json，不是有效的 diffusers 模型目录：{model_path}")

    device_req = req.get("device") or "auto"
    dtype_name = req.get("torchDtype") or "fp16"

    if device_req == "auto":
        device, _ = _detect_device()
    else:
        device = device_req

    dtype = _resolve_dtype(dtype_name, device)

    stop = threading.Event()

    def ticker():
        t0 = time.time()
        while not stop.wait(2.0):
            emit({"type": "phase", "phase": "loading", "seconds": round(time.time() - t0, 1)})

    emit({"type": "phase", "phase": "loading", "seconds": 0})
    ticker_thread = threading.Thread(target=ticker, daemon=True)
    ticker_thread.start()
    t0 = time.time()
    try:
        from diffusers import AutoPipelineForText2Image
        pipe = AutoPipelineForText2Image.from_pretrained(
            model_path, torch_dtype=dtype, variant="fp16" if dtype_name == "fp16" else None
        )
        pipe = pipe.to(device)
        # 启用内存优化以降低显存占用（CPU 下不启用，避免拖慢）。
        if device != "cpu":
            try:
                pipe.enable_model_cpu_offload()
            except Exception:
                pass
        _pipe = pipe
        _device = device
        _model_key = (model_path, device, dtype_name)
    finally:
        stop.set()
        ticker_thread.join(timeout=0.5)

    emit({"type": "loaded", "seconds": round(time.time() - t0, 1), "device": device})


def _generate(req):
    if not _busy.acquire(blocking=False):
        raise ValueError("worker 正在生成上一条图片，请稍候")

    def _cleanup(exc=None):
        _busy.release()
        if exc:
            emit({"type": "error", "message": str(exc)})

    try:
        if _pipe is None:
            raise ValueError("模型尚未加载，先发送 load")
        emit({"type": "phase", "phase": "generating"})
        t0 = time.time()

        prompt = str(req["prompt"])
        negative = req.get("negativePrompt") or req.get("negative_prompt") or None
        kwargs = dict(
            prompt=prompt,
            width=int(req.get("width") or 1024),
            height=int(req.get("height") or 1024),
            num_inference_steps=int(req.get("steps") or 30),
            guidance_scale=float(req.get("guidance") or 7.5),
        )
        if negative:
            kwargs["negative_prompt"] = negative
        seed = req.get("seed")
        if seed is not None and int(seed) > 0:
            import torch
            gen = torch.Generator(device=_device if _device != "cpu" else "cpu")
            gen.manual_seed(int(seed))
            kwargs["generator"] = gen

        result = _pipe(**kwargs)
        image = result.images[0]
        out = str(req["output"])
        os.makedirs(os.path.dirname(out), exist_ok=True)
        image.save(out)
        emit({"type": "done", "seconds": round(time.time() - t0, 1), "output": out})
    except Exception as e:  # noqa: BLE001
        _cleanup(e)
        return
    _busy.release()


def main():
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "0")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as e:
            emit({"type": "error", "message": f"JSON 解析失败：{e}"})
            continue
        msg = req.get("msg")
        try:
            if msg == "load":
                _load_model(req)
            elif msg == "generate":
                _generate(req)
            elif msg == "quit":
                break
            else:
                emit({"type": "error", "message": f"未知指令 {msg}"})
        except Exception as e:  # noqa: BLE001
            emit({"type": "error", "message": str(e)})
    sys.exit(0)


if __name__ == "__main__":
    main()