# -*- coding: utf-8 -*-
"""Quick test for NanoJevEngine adapter logic (no server needed)."""
import sys
sys.path.insert(0, "src")

from yanzhiti.app.routers.nanojev_engine import (
    NanoJevEngine,
    _GUARD_TEMPLATES,
)

# Test payload construction
print("=== Payload Construction ===")
bp = NanoJevEngine._build_single_payload("test state", "Is this true?", "boolean")
print(f"Boolean payload: {bp}")

sp = NanoJevEngine._build_single_payload("test state", "Rate quality", "score")
print(f"Score payload: {sp}")

cp = NanoJevEngine._build_choice_payload("test state", "Which?", ["A", "B", "C"])
print(f"Choice payload: {cp}")

# Test response extraction
print("\n=== Response Extraction ===")
r_bool = {"results": [{"answers": {"q_boolean": {"type": "boolean", "probability": 0.87, "answer": True}}}]}
print(f"Boolean extract: {NanoJevEngine._extract_boolean(r_bool)}")

r_score = {"results": [{"answers": {"q_score": {"type": "score", "probability": 0.75, "level": 3}}}]}
print(f"Score extract: {NanoJevEngine._extract_score(r_score)}")

r_choice = {"results": [{"answers": {"q_choice": {"type": "choice", "distribution": {"A": 0.6, "B": 0.3, "C": 0.1}}}}]}
print(f"Choice extract: {NanoJevEngine._extract_distribution(r_choice, ['A', 'B', 'C'])}")

# Test fallback for malformed response
print("\n=== Fallback for Malformed ===")
print(f"Boolean fallback: {NanoJevEngine._extract_boolean({})}")
print(f"Score fallback: {NanoJevEngine._extract_score({})}")
print(f"Choice fallback: {NanoJevEngine._extract_distribution({}, ['X', 'Y'])}")

# Guard templates
print(f"\n=== Guard Templates ===")
print(f"Keys: {list(_GUARD_TEMPLATES.keys())}")

# Engine creation
print("\n=== Engine Creation ===")
e = NanoJevEngine(mode="server")
print(f"Mode: {e.mode}")
print(f"Server URL: {e.server_url}")
print(f"Ready: {e.ready}")

print("\n✓ All adapter logic tests passed!")