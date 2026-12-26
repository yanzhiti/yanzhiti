"""
启动0.8B小模型服务器（纯CPU模式，禁用Vulkan）
用法: python start_small_model_cpu.py [--port 1235]

关键：通过环境变量禁用Vulkan后端，避免与9B GPU进程冲突
"""
import argparse
import subprocess
import sys
import time
import httpx
import os

# 模型路径
SMALL_MODEL_PATH = os.path.expanduser(
    "~/.lmstudio/models/ermiaazarkhalili/Qwen3.5-0.8B-SFT-Fable5-GGUF/"
    "qwen3.5-0.8b-sft-fable5.q8_0.gguf"
)

def check_port(port: int) -> bool:
    """检查端口是否已有服务在运行"""
    try:
        resp = httpx.get(f"http://127.0.0.1:{port}/v1/models", timeout=3)
        return resp.status_code == 200
    except Exception:
        return False

def wait_for_ready(port: int, timeout: int = 120) -> bool:
    """等待服务器就绪"""
    start = time.time()
    while time.time() - start < timeout:
        try:
            resp = httpx.get(f"http://127.0.0.1:{port}/v1/models", timeout=5)
            if resp.status_code == 200:
                models = resp.json().get("data", [])
                if models:
                    print(f"  OK 小模型服务器就绪: {models[0]['id']} @ port {port}")
                    return True
        except Exception:
            pass
        time.sleep(2)
    print(f"  FAIL 小模型服务器启动超时 ({timeout}s)")
    return False

def main():
    parser = argparse.ArgumentParser(description="启动0.8B小模型服务器(CPU-only)")
    parser.add_argument("--port", type=int, default=1235, help="服务端口 (默认1235)")
    parser.add_argument("--ctx", type=int, default=2048, help="上下文长度 (默认2048)")
    parser.add_argument("--threads", type=int, default=4, help="CPU线程数 (默认4)")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="绑定地址")
    args = parser.parse_args()

    # 检查模型文件
    if not os.path.exists(SMALL_MODEL_PATH):
        print(f"FAIL 模型文件不存在: {SMALL_MODEL_PATH}")
        sys.exit(1)

    # 检查端口是否已运行
    if check_port(args.port):
        print(f"OK 端口 {args.port} 已有服务运行，跳过启动")
        sys.exit(0)

    print(f"=== 启动0.8B小模型服务器 (CPU-only, Vulkan禁用) ===")
    print(f"  模型: qwen3.5-0.8b-sft-fable5 (Q8_0)")
    print(f"  端口: {args.port}")
    print(f"  GPU层: 0 (纯CPU)")
    print(f"  上下文: {args.ctx}")
    print(f"  线程: {args.threads}")

    # 构建禁用Vulkan的环境变量
    env = os.environ.copy()
    env["GGML_VULKAN"] = "0"
    env["GGML_VULKAN_DISABLE"] = "1"
    env["VK_ICD_FILENAMES"] = ""  # 清空Vulkan ICD路径
    env["VULKAN_SDK"] = ""        # 清空Vulkan SDK路径
    env["GGML_VULKAN_DEVICE"] = "-1"  # 无效设备号

    # 使用 llama-cpp-python 的 OpenAI 兼容服务器
    cmd = [
        sys.executable, "-m", "llama_cpp.server",
        "--model", SMALL_MODEL_PATH,
        "--host", args.host,
        "--port", str(args.port),
        "--n_gpu_layers", "0",  # 纯CPU
        "--n_ctx", str(args.ctx),
    ]

    print(f"  启动命令: {' '.join(cmd)}")
    print(f"  环境变量: GGML_VULKAN=0, GGML_VULKAN_DISABLE=1, VK_ICD_FILENAMES=''")
    print(f"  等待服务器就绪...")

    # 启动服务器进程 - 使用CREATE_NEW_PROCESS_GROUP隔离
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0,
    )

    # 等待就绪
    if wait_for_ready(args.port):
        print(f"\n  小模型服务器运行中: http://{args.host}:{args.port}/v1")
        print(f"  PID: {proc.pid}")
        print(f"\n  按 Ctrl+C 停止服务器")
        try:
            proc.wait()
        except KeyboardInterrupt:
            print("\n  正在停止服务器...")
            proc.terminate()
            proc.wait(timeout=10)
            print("  OK 服务器已停止")
    else:
        proc.terminate()
        stdout, _ = proc.communicate(timeout=5)
        print(f"  服务器输出:\n{stdout[-2000:]}")
        sys.exit(1)

if __name__ == "__main__":
    main()