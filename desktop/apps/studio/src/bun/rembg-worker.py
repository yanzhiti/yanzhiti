#!/usr/bin/env python3
"""背景移除 worker（rembg / u2net）——JSON-lines stdio 协议。

为什么单独一个 worker：rembg 依赖 onnxruntime + 模型权重，首次加载有几秒冷启动。
常驻进程让「抠多张图」只付一次加载成本，也和 ppocr/jev 等 worker 保持同一套运维方式
（统一 spawn、日志转发、进程组清理）。

协议（stdout 逐行 JSON，stderr 留给 rembg/onnxruntime 日志）：
  <- {"op":"remove","input":"/abs/a.png","output":"/abs/a_nobg.png","model":"u2net"}
     -> {"type":"progress","phase":"loading"}          # 首次加载模型时
     -> {"type":"done","output":"/abs/a_nobg.png","seconds":1.2}
     -> {"type":"error","message":"..."}               # 失败
  <- {"op":"status"}
     -> {"type":"status","ready":true,"model":"u2net"}
  <- {"op":"quit"}

依赖由主进程在专用 venv 里安装（rembg[cpu]），worker 不自己 pip、不联网下载模型之外的东西。
模型首次由 rembg 自动下载到 U2NET_HOME（主进程通过 env 指定到 userData，便于复用与离线）。
"""

import json
import os
import sys
import time


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


_session = None
_current_model = None


def get_session(model_name):
    global _session, _current_model
    if _session is not None and _current_model == model_name:
        return _session
    emit({"type": "progress", "phase": "loading"})
    try:
        from rembg import new_session
    except ImportError:
        raise RuntimeError(
            "rembg 未安装。请在应用的 Python 环境里执行：pip install 'rembg[cpu]'"
        )
    _session = new_session(model_name)
    _current_model = model_name
    return _session


def op_remove(req):
    started = time.time()
    input_path = str(req.get("input") or "")
    output_path = str(req.get("output") or "")
    model_name = str(req.get("model") or "u2net")
    if not input_path or not os.path.isfile(input_path):
        raise ValueError(f"输入图片不存在：{input_path}")
    if not output_path:
        raise ValueError("缺少 output 路径")

    session = get_session(model_name)
    from rembg import remove
    from PIL import Image

    with open(input_path, "rb") as f:
        src = f.read()
    result = remove(src, session=session)  # bytes -> PNG with alpha
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(output_path, "wb") as f:
        f.write(result)
    emit({"type": "done", "output": output_path, "seconds": round(time.time() - started, 2)})


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as e:
            emit({"type": "error", "message": f"无效 JSON：{e}"})
            continue
        op = req.get("op")
        try:
            if op == "remove":
                op_remove(req)
            elif op == "status":
                emit({
                    "type": "status",
                    "ready": _session is not None,
                    "model": _current_model,
                })
            elif op == "quit":
                break
            else:
                emit({"type": "error", "message": f"未知 op：{op}"})
        except Exception as e:  # noqa: BLE001 - worker 边界，任何异常都要回给主进程
            emit({"type": "error", "message": str(e)})


if __name__ == "__main__":
    main()
