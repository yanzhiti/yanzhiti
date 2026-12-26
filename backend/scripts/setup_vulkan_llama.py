# -*- coding: utf-8 -*-
"""Vulkan 加速 llama-cpp-python 一键安装脚本。

适用于 Intel Arc / AMD / NVIDIA GPU（通过 Vulkan API 加速）。

使用方法:
    python scripts/setup_vulkan_llama.py

功能:
    1. 检测系统 GPU 和 Vulkan 运行时
    2. 尝试安装预编译 Vulkan wheel（从 GitHub releases）
    3. 如果预编译 wheel 不可用，安装编译工具链并从源码编译
    4. 验证 Vulkan 后端可用

环境要求:
    - Windows 10/11 + Vulkan 运行时（GPU 驱动自带）
    - Python 3.10+ (当前: {python_version})

Intel Arc GPU 特别说明:
    - Vulkan 是 Intel Arc 推荐的 llama.cpp 加速后端
    - 16GB VRAM 可运行 Q4_K_M 量化的 9B-14B 模型
    - 推荐设置: YZT_LLM_N_GPU_LAYERS=-1
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys


def run(cmd: str, **kwargs) -> subprocess.CompletedProcess:
    """运行命令并打印。"""
    print(f"  > {cmd}")
    return subprocess.run(cmd, shell=True, **kwargs)


def check_gpu() -> str:
    """检测 GPU 类型。"""
    print("\n[1/5] 检测 GPU ...")
    if platform.system() != "Windows":
        print("  非 Windows 系统，跳过 GPU 检测")
        return "unknown"

    try:
        r = subprocess.run(
            ["powershell", "-Command",
             "Get-CimInstance Win32_VideoController | Select-Object Name, AdapterCompatibility | Format-List"],
            capture_output=True, text=True, timeout=10
        )
        output = r.stdout
        print(f"  GPU 信息:\n{output}")

        if "Intel" in output and "Arc" in output:
            return "intel_arc"
        if "NVIDIA" in output:
            return "nvidia"
        if "AMD" in output or "Radeon" in output:
            return "amd"
        return "unknown"
    except Exception as e:
        print(f"  GPU 检测失败: {e}")
        return "unknown"


def check_vulkan_runtime() -> bool:
    """检测 Vulkan 运行时是否可用。"""
    print("\n[2/5] 检测 Vulkan 运行时 ...")
    vulkan_dll = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "vulkan-1.dll")
    if os.path.exists(vulkan_dll):
        print(f"  Vulkan 运行时可用: {vulkan_dll}")
        return True
    print("  Vulkan 运行时未找到！请安装 GPU 驱动或 Vulkan Runtime")
    return False


def check_current_llama() -> dict:
    """检查当前 llama-cpp-python 安装状态。"""
    print("\n[3/5] 检查当前 llama-cpp-python ...")
    info = {"installed": False, "version": "", "backend": "cpu"}

    try:
        import llama_cpp
        info["installed"] = True
        info["version"] = llama_cpp.__version__
        print(f"  已安装: v{info['version']}")

        # 检测后端
        from auto_evolve.engine.local_llm import detect_gpu_backend
        info["backend"] = detect_gpu_backend()
        print(f"  当前后端: {info['backend']}")
    except ImportError:
        print("  未安装 llama-cpp-python")

    return info


def install_vulkan_wheel() -> bool:
    """尝试安装预编译 Vulkan wheel。

    安装策略（按优先级）：
    1. pip --extra-index-url 直接安装（GitHub 直连）
    2. GitHub 镜像代理下载 wheel 文件 + pip 本地安装
    """
    print("\n[4a/5] 尝试安装预编译 Vulkan wheel ...")

    # 获取当前版本
    try:
        import llama_cpp
        version = llama_cpp.__version__
    except ImportError:
        version = "0.3.35"

    # 策略1: pip --extra-index-url
    wheel_index = f"https://abetlen.github.io/llama-cpp-python/whl/vulkan"
    cmd = (
        f'pip install llama-cpp-python=={version} '
        f'--force-reinstall --no-deps '
        f'--extra-index-url {wheel_index} '
        f'--timeout 120'
    )
    print(f"  [策略1] pip 直连安装 ...")
    print(f"  命令: {cmd}")
    r = run(cmd, capture_output=True, text=True, timeout=300)

    if r.returncode == 0:
        print("  预编译 Vulkan wheel 安装成功！")
        return True

    print(f"  pip 直连安装失败 (exit={r.returncode})")
    if "timeout" in (r.stderr or "").lower() or "connection" in (r.stderr or "").lower():
        print("  原因: GitHub 连接超时，尝试镜像下载 ...")

    # 策略2: GitHub 镜像代理下载
    # 预编译 wheel 在 GitHub releases 上，直接下载经常超时
    # 使用国内可用的 GitHub 镜像代理
    wheel_filename = f"llama_cpp_python-{version}-py3-none-win_amd64.whl"
    github_release_url = (
        f"https://github.com/abetlen/llama-cpp-python/releases/download/"
        f"v{version}-vulkan/{wheel_filename}"
    )

    # 镜像列表（按优先级排序）
    mirrors = [
        "https://ghfast.top/",
        "https://mirror.ghproxy.com/",
        "https://gh-proxy.com/",
    ]

    import tempfile

    for mirror in mirrors:
        mirror_url = mirror + github_release_url
        local_wheel = os.path.join(tempfile.gettempdir(), wheel_filename)
        print(f"  [策略2] 通过镜像下载: {mirror}")
        print(f"  URL: {mirror_url}")

        # 使用 curl 下载（支持断点续传和超时控制）
        curl_cmd = (
            f'curl -L -o "{local_wheel}" "{mirror_url}" '
            f'--connect-timeout 30 --max-time 600 -w "\\nHTTP_CODE:%{{http_code}} SIZE:%{{size_download}}\\n"'
        )
        r = run(curl_cmd, capture_output=True, text=True, timeout=660)

        if r.returncode == 0 and os.path.exists(local_wheel):
            file_size = os.path.getsize(local_wheel)
            if file_size > 1_000_000:  # > 1MB，应该是有效的 wheel
                print(f"  下载完成: {file_size / 1024 / 1024:.1f} MB")
                # 从本地文件安装
                install_cmd = f'pip install "{local_wheel}" --force-reinstall --no-deps'
                print(f"  安装命令: {install_cmd}")
                ri = run(install_cmd, capture_output=True, text=True, timeout=60)
                if ri.returncode == 0:
                    print("  Vulkan wheel 安装成功！")
                    return True
                else:
                    print(f"  安装失败: {ri.stderr[-300:] if ri.stderr else 'unknown'}")
            else:
                print(f"  下载文件过小 ({file_size} bytes)，可能不是有效的 wheel")
        else:
            print(f"  镜像下载失败，尝试下一个镜像 ...")

    print("  所有安装策略均失败")
    return False


def install_from_source() -> bool:
    """从源码编译安装 Vulkan 版本。"""
    print("\n[4b/5] 从源码编译 Vulkan 版本 ...")

    # 检查编译工具
    has_cmake = shutil.which("cmake") is not None
    if not has_cmake:
        # 尝试用 pip 安装的 cmake
        try:
            import cmake
            cmake_bin = os.path.join(cmake.CMAKE_BIN_DIR, "cmake.exe")
            if os.path.exists(cmake_bin):
                has_cmake = True
                os.environ["PATH"] = cmake.CMAKE_BIN_DIR + ";" + os.environ.get("PATH", "")
                print(f"  使用 pip 安装的 cmake: {cmake_bin}")
        except ImportError:
            pass

    has_gcc = shutil.which("g++.exe") is not None or shutil.which("gcc.exe") is not None
    has_cl = shutil.which("cl.exe") is not None

    print(f"  cmake: {'✓' if has_cmake else '✗'}")
    print(f"  g++/gcc: {'✓' if has_gcc else '✗'}")
    print(f"  MSVC cl: {'✓' if has_cl else '✗'}")

    if not has_cmake:
        print("  安装 cmake ...")
        run("pip install cmake", capture_output=True, text=True, timeout=60)
        try:
            import cmake
            os.environ["PATH"] = cmake.CMAKE_BIN_DIR + ";" + os.environ.get("PATH", "")
            has_cmake = True
        except ImportError:
            print("  cmake 安装失败！")
            return False

    if not has_gcc and not has_cl:
        print("  未找到 C++ 编译器！")
        print("  请安装以下任一编译器：")
        print("    - MinGW-w64: winget install BrechtSanders.WinLibs.POSIX.UCRT")
        print("    - Visual Studio Build Tools (C++ 工作负载)")
        print("    - LLVM/Clang: winget install LLVM.LLVM")
        return False

    # 检查 Vulkan SDK
    vulkan_sdk = os.environ.get("VULKAN_SDK", "")
    if not vulkan_sdk or not os.path.exists(vulkan_sdk):
        print("  Vulkan SDK 未安装！")
        print("  安装方法: winget install KhronosGroup.VulkanSDK")
        print("  或从 https://vulkan.lunarg.com/sdk/home 下载")
        print("")
        print("  注意：仅 Vulkan 运行时(vulkan-1.dll)不够，需要 SDK 提供开发头文件")
        return False

    # 设置编译环境
    os.environ["CMAKE_ARGS"] = "-DGGML_VULKAN=on"
    print(f"  CMAKE_ARGS = {os.environ['CMAKE_ARGS']}")

    # 确保 Vulkan SDK 在 PATH 中
    if vulkan_sdk:
        bin_dir = os.path.join(vulkan_sdk, "Bin")
        if os.path.exists(bin_dir):
            os.environ["PATH"] = bin_dir + ";" + os.environ.get("PATH", "")

    # 从源码编译安装
    cmd = "pip install llama-cpp-python --force-reinstall --no-binary llama-cpp-python"
    print(f"  编译命令: {cmd}")
    print("  （编译可能需要 10-30 分钟，请耐心等待）")
    r = run(cmd, capture_output=True, text=True, timeout=1800)

    if r.returncode == 0:
        print("  源码编译安装成功！")
        return True

    print(f"  源码编译失败 (exit={r.returncode})")
    if r.stderr:
        print(f"  错误: {r.stderr[-1000:]}")
    return False


def verify_vulkan() -> bool:
    """验证 Vulkan 后端可用。"""
    print("\n[5/5] 验证 Vulkan 后端 ...")

    try:
        from auto_evolve.engine.local_llm import detect_gpu_backend
        backend = detect_gpu_backend()
        print(f"  检测到 GPU 后端: {backend}")

        if backend == "vulkan":
            print("  ✓ Vulkan 后端验证成功！")
            print("")
            print("  推荐环境变量设置:")
            print("    set YZT_LLM_N_GPU_LAYERS=-1")
            print("    set YZT_LLM_MODE=in-process")
            return True
        elif backend == "cpu":
            print("  ✗ 仍为 CPU-only 构建，Vulkan 安装可能未成功")
            return False
        else:
            print(f"  检测到其他 GPU 后端: {backend}")
            return True
    except Exception as e:
        print(f"  验证失败: {e}")
        return False


def main():
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    print(f"Vulkan llama-cpp-python 安装脚本 (Python {python_version})")
    print("=" * 60)

    # Step 1: GPU 检测
    gpu_type = check_gpu()

    # Step 2: Vulkan 运行时
    vulkan_ok = check_vulkan_runtime()
    if not vulkan_ok:
        print("\n⚠ Vulkan 运行时不可用，请先安装 GPU 驱动")
        sys.exit(1)

    # Step 3: 当前状态
    current = check_current_llama()
    if current["backend"] == "vulkan":
        print("\n✓ Vulkan 后端已就绪，无需重新安装")
        sys.exit(0)

    # Step 4: 安装
    success = install_vulkan_wheel()
    if not success:
        print("\n预编译 wheel 安装失败，尝试源码编译 ...")
        success = install_from_source()

    if not success:
        print("\n✗ 安装失败！")
        print("\n手动安装步骤:")
        print("  方案A（预编译 wheel，需 GitHub 连接）:")
        print("    pip install llama-cpp-python --force-reinstall --no-deps \\")
        print("      --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/vulkan")
        print("")
        print("  方案B（源码编译，需 C++ 编译器 + Vulkan SDK）:")
        print("    1. winget install KhronosGroup.VulkanSDK")
        print("    2. winget install BrechtSanders.WinLibs.POSIX.UCRT")
        print("    3. set CMAKE_ARGS=-DGGML_VULKAN=on")
        print("    4. pip install llama-cpp-python --force-reinstall --no-binary llama-cpp-python")
        sys.exit(1)

    # Step 5: 验证
    if verify_vulkan():
        print("\n" + "=" * 60)
        print("✓ Vulkan 加速 llama-cpp-python 安装完成！")
        print("=" * 60)
    else:
        print("\n⚠ 安装完成但验证失败，请手动检查")
        sys.exit(1)


if __name__ == "__main__":
    main()