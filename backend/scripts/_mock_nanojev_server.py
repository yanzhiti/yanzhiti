# -*- coding: utf-8 -*-
"""Mock NanoJev Server — simulates NanoJev API for integration testing.

This server mimics the NanoJev /api/evaluate endpoint without requiring
the actual 0.6B model. Useful for:
  - Verifying the YANZHITI → NanoJev adapter pipeline
  - Testing payload format compatibility
  - Benchmarking latency overhead (excludes model inference time)

Usage:
  python scripts/_mock_nanojev_server.py              # Start on port 8765
  python scripts/_mock_nanojev_server.py --port 8766  # Custom port

Then set:
  LAYA_MODE=nanojev
  NANOJEV_SERVER_URL=http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import json
import math
import time
import hashlib
from http.server import HTTPServer, BaseHTTPRequestHandler


def mock_decision(question_type: str, instructions: str, criteria: dict | list) -> dict:
    """Generate deterministic mock decision based on question content."""
    # Use hash of instructions for deterministic but varied output
    h = int(hashlib.md5(instructions.encode()).hexdigest()[:8], 16)
    p_base = (h % 100) / 100.0  # 0.0 - 1.0

    if question_type == "boolean":
        # Return P(yes) with some variation
        return {
            "type": "boolean",
            "probability": round(0.3 + 0.5 * p_base, 4),
            "answer": p_base > 0.4,
        }
    elif question_type == "choice":
        # Generate probability distribution over criteria keys
        if isinstance(criteria, dict):
            keys = list(criteria.keys())
        else:
            keys = [str(i) for i in range(len(criteria))]
        n = len(keys)
        # Create varied distribution
        raw = [(h >> (i * 3)) % 100 + 1 for i in range(n)]
        total = sum(raw)
        dist = {k: round(v / total, 4) for k, v in zip(keys, raw)}
        return {
            "type": "choice",
            "distribution": dist,
        }
    elif question_type == "score":
        # Return discrete level
        if isinstance(criteria, list):
            n_levels = len(criteria)
        else:
            n_levels = 5
        level = h % n_levels
        return {
            "type": "score",
            "level": level,
            "probability": round(0.5 + 0.3 * (p_base - 0.5), 4),
        }
    else:
        return {"type": question_type, "error": "unknown type"}


class MockNanoJevHandler(BaseHTTPRequestHandler):
    """HTTP handler that mimics NanoJev server."""

    def do_GET(self):
        if self.path == "/health":
            self._json_response(200, {
                "status": "healthy",
                "model": "mock-nanojev",
                "version": "0.1.0",
            })
        else:
            self._json_response(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/api/evaluate":
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                self._json_response(400, {"error": "invalid JSON"})
                return

            # Validate basic structure
            if "states" not in payload:
                self._json_response(400, {"error": "missing 'states' field"})
                return

            # Process each state
            results = []
            for state in payload["states"]:
                answers = {}
                questions = state.get("questions", {})
                for qid, qdef in questions.items():
                    qtype = qdef.get("type", "boolean")
                    instructions = qdef.get("instructions", "")
                    criteria = qdef.get("criteria", {})
                    answers[qid] = mock_decision(qtype, instructions, criteria)
                results.append({
                    "id": state.get("id", "unknown"),
                    "answers": answers,
                })

            self._json_response(200, {"results": results})
        else:
            self._json_response(404, {"error": "not found"})

    def _json_response(self, status: int, data: dict):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode())

    def log_message(self, format, *args):
        # Suppress default logging
        pass


def main():
    parser = argparse.ArgumentParser(description="Mock NanoJev Server")
    parser.add_argument("--port", type=int, default=8765, help="Port (default: 8765)")
    parser.add_argument("--verbose", action="store_true", help="Enable request logging")
    args = parser.parse_args()

    if args.verbose:
        MockNanoJevHandler.log_message = BaseHTTPRequestHandler.log_message

    server = HTTPServer(("127.0.0.1", args.port), MockNanoJevHandler)
    print(f"Mock NanoJev Server running on http://127.0.0.1:{args.port}")
    print(f"  Health:  GET  /health")
    print(f"  Evaluate: POST /api/evaluate")
    print(f"  Press Ctrl+C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()