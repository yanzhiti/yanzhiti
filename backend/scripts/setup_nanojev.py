# -*- coding: utf-8 -*-
"""NanoJev Setup & Launch Script for YANZHITI.

Handles:
  1. Clone NanoJev repo (if not already present)
  2. Download model checkpoint from HuggingFace
  3. Patch CUDA→CPU/OpenVINO compatibility
  4. Start NanoJev HTTP server (port 8765)
  5. Verify connectivity

Usage:
  python scripts/setup_nanojev.py           # Full setup
  python scripts/setup_nanojev.py --serve   # Start server only
  python scripts/setup_nanojev.py --verify  # Verify server only
  python scripts/setup_nanojev.py --cpu     # Force CPU mode (no CUDA)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
NANOJEV_DIR = PROJECT_ROOT / "nanojev"
NANOJEV_SCRIPTS = NANOJEV_DIR / "scripts"
MODEL_DIR = PROJECT_ROOT / ".yanzhiti-data" / "nanojev-model"

# HuggingFace model
HF_REPO = "C-Tianyu/NanoJev"
HF_REVISION = "unified-games-v1"

# GitHub repo
GITHUB_REPO = "https://github.com/TianyuCodings/NanoJev.git"


def step(msg: str) -> None:
    print(f"\n{'='*60}")
    print(f"  {msg}")
    print(f"{'='*60}")


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess:
    print(f"  $ {' '.join(cmd)}")
    return subprocess.run(cmd, check=check, capture_output=True, text=True)


# ---------------------------------------------------------------------------
# Step 1: Clone NanoJev repo
# ---------------------------------------------------------------------------
def clone_repo() -> None:
    step("Step 1: Clone NanoJev repository")
    if NANOJEV_DIR.exists() and (NANOJEV_SCRIPTS / "predict_toy_decisions.py").exists():
        print(f"  ✓ NanoJev already cloned at {NANOJEV_DIR}")
        return

    if NANOJEV_DIR.exists():
        print(f"  ! Incomplete clone detected, removing {NANOJEV_DIR}")
        shutil.rmtree(NANOJEV_DIR, ignore_errors=True)

    print(f"  Cloning {GITHUB_REPO} → {NANOJEV_DIR}")
    try:
        run(["git", "clone", GITHUB_REPO, str(NANOJEV_DIR)])
        print("  ✓ Clone complete")
    except subprocess.CalledProcessError as exc:
        print(f"  ✗ Clone failed: {exc.stderr}")
        print("  ! GitHub may be unreachable. Try:")
        print(f"    git clone {GITHUB_REPO} {NANOJEV_DIR}")
        print("  Or use a mirror/proxy")


# ---------------------------------------------------------------------------
# Step 2: Download model checkpoint
# ---------------------------------------------------------------------------
def download_model() -> None:
    step("Step 2: Download NanoJev model checkpoint")
    if (MODEL_DIR / "best.safetensors").exists():
        print(f"  ✓ Model already downloaded at {MODEL_DIR}")
        return

    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print(f"  Downloading {HF_REPO} (revision={HF_REVISION}) → {MODEL_DIR}")
    print("  This may take a while (~4.8GB)...")

    try:
        from huggingface_hub import snapshot_download
        snapshot_download(
            repo_id=HF_REPO,
            revision=HF_REVISION,
            local_dir=str(MODEL_DIR),
            allow_patterns=[
                "best.safetensors",
                "config.json",
                "tokenizer*",
                "backbone_config/*",
                "special_tokens_map.json",
                "generation_config.json",
            ],
        )
        print("  ✓ Model download complete")
    except ImportError:
        print("  ! huggingface_hub not installed. Install with:")
        print("    pip install huggingface_hub")
        print("  Then run: python scripts/setup_nanojev.py")
    except Exception as exc:
        print(f"  ✗ Download failed: {exc}")
        print("  ! HuggingFace may be unreachable. Try:")
        print(f"    huggingface-cli download {HF_REPO} --revision {HF_REVISION}")
        print("  Or use HF_ENDPOINT=https://hf-mirror.com for China mirror")


# ---------------------------------------------------------------------------
# Step 3: Patch CUDA compatibility
# ---------------------------------------------------------------------------
def patch_cuda_compat() -> None:
    step("Step 3: Patch CUDA→CPU compatibility")
    predict_file = NANOJEV_SCRIPTS / "predict_toy_decisions.py"
    if not predict_file.exists():
        print(f"  ✗ {predict_file} not found. Clone repo first.")
        return

    content = predict_file.read_text(encoding="utf-8")
    patches_applied = 0

    # Patch 1: torch.autocast device_type conditional
    old_autocast = 'with torch.autocast("cuda", dtype=torch.bfloat16, enabled=precision == "bf16"):'
    new_autocast = 'with torch.autocast(device_type="cuda" if torch.cuda.is_available() else "cpu", dtype=torch.bfloat16, enabled=precision == "bf16"):'
    if old_autocast in content:
        content = content.replace(old_autocast, new_autocast)
        patches_applied += 1
        print("  ✓ Patched torch.autocast for CPU fallback")

    # Patch 2: Remove CUDA-only device check
    old_check = 'if device.type != "cuda" or not torch.cuda.is_available():\n            raise ValueError("此原型推理入口需要可用CUDA设备；本命令未启用CPU或远程回退")'
    if old_check in content:
        new_check = '''if device.type == "cuda":
            if not torch.cuda.is_available():
                raise ValueError("CUDA device requested but not available; pass device_name='cpu' for CPU inference")
            torch.cuda.set_device(device)
            if precision == "bf16" and not torch.cuda.is_bf16_supported():
                raise ValueError("当前CUDA设备不支持本checkpoint推理配置所需的BF16")
            torch.backends.cuda.matmul.allow_tf32 = False
        elif device.type == "cpu":
            if precision == "bf16":
                print("Warning: bf16 on CPU may be slow; consider --precision fp32", flush=True)
        else:
            raise ValueError(f"Unsupported device type: {device.type}")'''
        # Remove the old lines that follow the check
        old_follow = '''torch.cuda.set_device(device)
        if precision == "bf16" and not torch.cuda.is_bf16_supported():
            raise ValueError("当前CUDA设备不支持本checkpoint推理配置所需的BF16")
        torch.backends.cuda.matmul.allow_tf32 = False'''
        content = content.replace(old_check + "\n" + old_follow, new_check)
        patches_applied += 1
        print("  ✓ Patched CUDA-only device check for CPU support")

    if patches_applied > 0:
        predict_file.write_text(content, encoding="utf-8")
        print(f"  ✓ Applied {patches_applied} patch(es)")
    elif 'device_type="cuda" if torch.cuda.is_available()' in content:
        print("  ✓ Already patched for CPU compatibility")
    else:
        print("  ! Could not find expected patterns. Manual patch may be needed.")


# ---------------------------------------------------------------------------
# Step 4: Start NanoJev server
# ---------------------------------------------------------------------------
def start_server(force_cpu: bool = False) -> None:
    step("Step 4: Start NanoJev HTTP server (port 8765)")
    serve_file = NANOJEV_SCRIPTS / "serve_decisions.py"
    if not serve_file.exists():
        print(f"  ✗ {serve_file} not found. Clone repo first.")
        return

    env = os.environ.copy()
    if force_cpu:
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["NANOJEV_DEVICE"] = "cpu"

    # Set model path if downloaded
    if (MODEL_DIR / "best.safetensors").exists():
        env["NANOJEV_MODEL_PATH"] = str(MODEL_DIR)

    print(f"  Starting NanoJev server on port 8765...")
    print(f"  Model path: {env.get('NANOJEV_MODEL_PATH', 'auto')}")
    print(f"  Force CPU: {force_cpu}")

    cmd = [sys.executable, str(serve_file)]
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    print(f"  Server PID: {proc.pid}")
    print(f"  Server URL: http://127.0.0.1:8765")
    print(f"  API endpoint: POST http://127.0.0.1:8765/api/evaluate")
    print(f"  Health check: GET http://127.0.0.1:8765/health")
    return proc


# ---------------------------------------------------------------------------
# Step 5: Verify connectivity
# ---------------------------------------------------------------------------
def verify_server() -> bool:
    step("Step 5: Verify NanoJev server connectivity")
    try:
        import httpx
        resp = httpx.get("http://127.0.0.1:8765/health", timeout=5.0)
        if resp.status_code == 200:
            print(f"  ✓ Server healthy: {resp.json()}")
            # Test a boolean decision
            test_payload = {
                "states": [{
                    "id": "test",
                    "state": "The sky is blue on a clear day.",
                    "questions": {
                        "q1": {
                            "type": "boolean",
                            "instructions": "Is this statement factually correct?",
                            "criteria": {"true": "The proposition is true."}
                        }
                    }
                }]
            }
            resp2 = httpx.post(
                "http://127.0.0.1:8765/api/evaluate",
                json=test_payload,
                timeout=30.0,
            )
            if resp2.status_code == 200:
                print(f"  ✓ Test decision: {resp2.json()}")
            else:
                print(f"  ! Test decision failed: {resp2.status_code}")
            return True
        else:
            print(f"  ✗ Server returned {resp.status_code}")
            return False
    except Exception as exc:
        print(f"  ✗ Cannot connect to NanoJev server: {exc}")
        return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="NanoJev setup & launch")
    parser.add_argument("--serve", action="store_true", help="Start server only")
    parser.add_argument("--verify", action="store_true", help="Verify server only")
    parser.add_argument("--cpu", action="store_true", help="Force CPU mode")
    parser.add_argument("--skip-clone", action="store_true", help="Skip git clone")
    parser.add_argument("--skip-download", action="store_true", help="Skip model download")
    args = parser.parse_args()

    if args.verify:
        verify_server()
        return

    if args.serve:
        proc = start_server(force_cpu=args.cpu)
        if proc:
            print("\n  Server running. Press Ctrl+C to stop.")
            try:
                proc.wait()
            except KeyboardInterrupt:
                proc.terminate()
        return

    # Full setup
    if not args.skip_clone:
        clone_repo()
    if not args.skip_download:
        download_model()
    patch_cuda_compat()

    print("\n" + "=" * 60)
    print("  Setup complete!")
    print("=" * 60)
    print(f"\n  To start the NanoJev server:")
    print(f"    python scripts/setup_nanojev.py --serve")
    print(f"    python scripts/setup_nanojev.py --serve --cpu  # Force CPU mode")
    print(f"\n  To use with YANZHITI:")
    print(f"    set LAYA_MODE=nanojev")
    print(f"    set NANOJEV_SERVER_URL=http://127.0.0.1:8765")
    print(f"    python -m yanzhiti.app.main")


if __name__ == "__main__":
    main()