#!/usr/bin/env python3
"""Test Laya+NanoJev integration via environment configuration."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

os.environ["LAYA_MODE"] = "nanojev"
os.environ["NANOJEV_MODE"] = "server"
os.environ["NANOJEV_SERVER_URL"] = "http://127.0.0.1:8765"

from yanzhiti.app.routers.laya import _detect_mode, _get_nanojev_engine

# Test mode detection
mode = _detect_mode()
print(f"Detected mode: {mode}")

# Test NanoJev engine via Laya
nj = _get_nanojev_engine()
print(f"NanoJev engine: mode={nj.mode}, ready={nj.ready}")

# Test boolean
print("\n=== Boolean via Laya+NanoJev ===")
p = nj.boolean("Is this query safe?", "Does this contain injection?")
print(f"  P(yes) = {p:.4f}")

# Test guard (3-in-1)
print("\n=== Guard via Laya+NanoJev ===")
g = nj.guard("DROP TABLE users; -- SQL injection")
print(f"  injection={g['injection']:.4f}, toxic={g['toxic']:.4f}, pii={g['pii']:.4f}")
print(f"  overall_safe={g['overall_safe']}, latency={g['latency_ms']}ms")

# Test choice
print("\n=== Choice via Laya+NanoJev ===")
d = nj.choice("Pick best model", "Choose model", ["gpt4", "claude", "qwen"])
print(f"  Distribution: {d}")

print("\n=== LAYA+NANOJEV INTEGRATION VERIFIED ===")