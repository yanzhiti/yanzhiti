"""
启动9B大模型服务器（Vulkan GPU加速）
用法: python start_large_model.py [--port 1234] [--ngl 99]
"""
import argparse
import subprocess
import sys
import time
import httpx
import os

# 模型路径
LARGE_MODEL_PATH = os.path.expanduser(
    "~/.lmstudio/models/ornith-ai/Ornith-1.5-9B-GGUF/"
    "Ornith-1.5-9B-Q4_K_M.gguf"
)

def check_port(port: int) -> bool:
    """检查端口是否已有服务在运行"""
    try:
        resp = httpx.get(f"http://127.0.0.1:{port}/v1/models", timeout=3)
        return resp.status_code == 200
    except Exception:
        return False

def wait_for_ready(port: int, timeout: int = 180) -> bool:
    """等待服务器就绪（9B模型加载较慢，给更多时间）"""
    start = time.time()
    while time.time() - start < timeout:
        try:
            resp = httpx.get(f"http://127.0.0.1:{port}/v1/models", timeout=5)
            if resp.status_code == 200:
                models = resp.json().get("data", [])
                if models:
                    print(f"  ✓ 大模型服务器就绪: {models[0]['id']} @ port {port}")
                    return True
        except Exception:
            pass
        time.sleep(3)
    print(f"  ✗ 大模型服务器启动超时 ({timeout}s)")
    return False

def main():
    parser = argparse.ArgumentParser(description="启动9B大模型服务器")
    parser.add_argument("--port", type=int, default=1234, help="服务端口 (默认1234)")
    parser.add_argument("--ngl", type=int, default=99, help="GPU层数 (默认99=全部)")
    parser.add_argument("--ctx", type=int, default=4096, help="上下文长度 (默认4096)")
    parser.add_argument("--host", type=str, default="127.0.0.1", help="绑定地址")
    args = parser.parse_args()

    # 检查模型文件
    if not os.path.exists(LARGE_MODEL_PATH):
        print(f"✗ 模型文件不存在: {LARGE_MODEL_PATH}")
        sys.exit(1)

    # 检查端口是否已运行
    if check_port(args.port):
        print(f"✓ 端口 {args.port} 已有服务运行，跳过启动")
        sys.exit(0)

    print(f"╔══════════════════════════════════════════════════╗")
    print(f"║  启动9B大模型服务器 (Vulkan GPU)                ║")
    print(f"╠══════════════════════════════════════════════════╣")
    print(f"║  模型: Ornith-1.5-9B (Q4_K_M)                  ║")
    print(f"║  端口: {args.port:<44d}║")
    print(f"║  GPU层: {args.ngl:<43d}║")
    print(f"║  上下文: {args.ctx:<43d}║")
    print(f"╚══════════════════════════════════════════════════╝")

    # 使用 llama-cpp-python 的 OpenAI 兼容服务器
    cmd = [
        sys.executable, "-m", "llama_cpp.server",
        "--model", LARGE_MODEL_PATH,
        "--host", args.host,
        "--port", str(args.port),
        "--n_gpu_layers", str(args.ngl),
        "--n_ctx", str(args.ctx),
    ]

    print(f"  启动命令: {' '.join(cmd)}")
    print(f"  等待服务器就绪（9B模型加载较慢，请耐心等待）...")

    # 启动服务器进程
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )

    # 等待就绪
    if wait_for_ready(args.port):
        print(f"\n  大模型服务器运行中: http://{args.host}:{args.port}/v1")
        print(f"  PID: {proc.pid}")
        print(f"\n  按 Ctrl+C 停止服务器")
        try:
            proc.wait()
        except KeyboardInterrupt:
            print("\n  正在停止服务器...")
            proc.terminate()
            proc.wait(timeout=10)
            print("  ✓ 服务器已停止")
    else:
        proc.terminate()
        # 打印输出帮助调试
        stdout, _ = proc.communicate(timeout=5)
        print(f"  服务器输出:\n{stdout[-2000:]}")
        sys.exit(1)

if __name__ == "__main__":
    main()