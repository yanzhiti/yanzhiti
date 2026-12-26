#!/usr/bin/env python3
"""Diffusers 模型下载 / 校验脚本。

子命令：
  download <repo_id> <dest_dir>   从 HuggingFace（优先 hf-mirror.com 镜像）下载整个模型仓库到 dest_dir
  check <path>                    校验 path 是否为有效的 diffusers 模型目录（含 model_index.json）
  size <path>                     统计目录总大小（字节）

进度协议（stdout，供主进程解析，与 mlx-model.py 一致）：
  FILE <relpath> <start> <size>     开始下载某文件
  DONE <relpath>                    某文件下载完成
  OK                                全部完成
  ERR <message>                     失败
stderr 保留 huggingface_hub 的 tqdm 进度条。
"""

import json
import os
import sys


def _set_mirror():
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")


def cmd_download(repo_id: str, dest_dir: str):
    _set_mirror()
    from huggingface_hub import snapshot_download

    os.makedirs(dest_dir, exist_ok=True)
    print(f"FILE model_index.json 0 0", flush=True)
    snapshot_download(
        repo_id=repo_id,
        local_dir=dest_dir,
        local_dir_use_symlinks=False,
        resume_download=True,
    )
    print("DONE model_index.json", flush=True)
    print("OK", flush=True)


def cmd_check(model_path: str):
    if not os.path.isdir(model_path):
        print(json.dumps({"ok": False, "error": "路径不是目录"}))
        sys.exit(1)
    index = os.path.join(model_path, "model_index.json")
    if not os.path.isfile(index):
        print(json.dumps({"ok": False, "error": "未找到 model_index.json"}))
        sys.exit(1)
    try:
        with open(index, "r", encoding="utf-8") as f:
            data = json.load(f)
        pipe_class = data.get("_class_name", "?")
        print(json.dumps({"ok": True, "pipeline": pipe_class}))
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        sys.exit(1)


def cmd_size(model_path: str):
    if not os.path.isdir(model_path):
        print("0")
        return
    total = 0
    for root, _dirs, files in os.walk(model_path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    print(str(total))


def main():
    if len(sys.argv) < 2:
        print("usage: diffusers-model.py <download|check|size> ...", file=sys.stderr)
        sys.exit(2)
    cmd = sys.argv[1]
    if cmd == "download" and len(sys.argv) >= 4:
        cmd_download(sys.argv[2], sys.argv[3])
    elif cmd == "check" and len(sys.argv) >= 3:
        cmd_check(sys.argv[2])
    elif cmd == "size" and len(sys.argv) >= 3:
        cmd_size(sys.argv[2])
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()