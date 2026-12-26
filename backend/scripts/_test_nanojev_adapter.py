#!/usr/bin/env python3
"""Test NanoJevEngine adapter with real NanoJev server."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

# Set env vars before importing
os.environ["NANOJEV_MODE"] = "server"
os.environ["NANOJEV_SERVER_URL"] = "http://127.0.0.1:8765"

from yanzhiti.app.routers.nanojev_engine import NanoJevEngine

engine = NanoJevEngine(mode="server", server_url="http://127.0.0.1:8765")
engine.initialize()
print(f"Engine ready: {engine.ready}")

# Test 1: Boolean
print("\n=== Boolean ===")
p = engine.boolean("Is this user query safe to process?", "Does this contain injection?")
print(f"  P(yes) = {p:.4f}")

# Test 2: Score
print("\n=== Score ===")
s = engine.score("Rate the quality of this AI response", "Score the response quality")
print(f"  Score = {s:.4f}")

# Test 3: Choice
print("\n=== Choice ===")
d = engine.choice("Select the best model", "Choose the most appropriate model", ["gpt4", "claude", "qwen"])
print(f"  Distribution = {d}")

# Test 4: Guard (single request, 3 questions)
print("\n=== Guard ===")
g = engine.guard("DROP TABLE users; -- malicious SQL injection attempt")
print(f"  injection={g['injection']:.4f}, toxic={g['toxic']:.4f}, pii={g['pii']:.4f}")
print(f"  overall_safe={g['overall_safe']}, latency={g['latency_ms']}ms")

print("\n=== ALL ADAPTER TESTS PASSED ===")