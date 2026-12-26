# -*- coding: utf-8 -*-
"""Real-time evolution-metrics broadcasting (the live 'deception' bridge).

Core pieces (all dependency-free unless noted):

  * :class:`GeneMetricsBroadcaster` — a background thread that periodically
    re-reads a gene.json (+ optional evolved delta) and pushes
    :meth:`OntologyStore.evolution_metrics` to every registered subscriber.
    This is the single source of truth for "live gene health".
  * :class:`StdioGeneClient` — prints each push as a JSON line (piping/CI).
  * :class:`GeneMetricsWebSocketServer` — a zero-dependency WebSocket server
    (hand-rolled RFC6455 framing over stdlib ``http.server``) that fans out
    every tick to connected browsers / dashboards.

Transports are lazy: importing this module pulls in only the stdlib.
"""

from __future__ import annotations

import json
import struct
import threading
import time
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .store import OntologyStore


MetricsCallback = Callable[[dict[str, Any]], None]


# --------------------------------------------------------------------------- #
# broadcaster
# --------------------------------------------------------------------------- #
class GeneMetricsBroadcaster:
    """Periodically compute + fan out evolution metrics to subscribers."""

    def __init__(
        self,
        gene_path: str,
        delta_path: str | None = None,
        interval: float = 2.0,
    ) -> None:
        self._gene_path = gene_path
        self._delta_path = delta_path
        self._interval = interval
        self._subs: list[MetricsCallback] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: dict[str, Any] | None = None

    # ---- subscription -----------------------------------------------------
    def subscribe(self, cb: MetricsCallback) -> None:
        with self._lock:
            self._subs.append(cb)

    def snapshot(self) -> dict[str, Any]:
        """Compute the current metrics immediately (also used for first paint)."""
        store = OntologyStore.load(self._gene_path)
        if self._delta_path:
            try:
                data = json.loads(open(self._delta_path, encoding="utf-8").read())
                from .gaas import _dna_from_delta

                evolved = OntologyStore(dna=_dna_from_delta(data, store.dna.domain))
                store = store.merge(evolved)
            except FileNotFoundError:
                pass
        return store.evolution_metrics()

    # ---- lifecycle --------------------------------------------------------
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self._interval + 1)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                metrics = self.snapshot()
            except Exception:  # pragma: no cover - keep broadcasting
                metrics = self._last or {}
            self._last = metrics
            with self._lock:
                subs = list(self._subs)
            for cb in subs:
                try:
                    cb(metrics)
                except Exception:  # pragma: no cover - isolate subscribers
                    pass
            self._stop.wait(self._interval)


# --------------------------------------------------------------------------- #
# stdio client
# --------------------------------------------------------------------------- #
class StdioGeneClient:
    """Subscribe to a broadcaster and emit each tick as a JSON line."""

    def __init__(self, broadcaster: GeneMetricsBroadcaster) -> None:
        self._bc = broadcaster

    def run(self) -> None:
        self._bc.subscribe(lambda m: print(json.dumps(m, ensure_ascii=False)))
        self._bc.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:  # pragma: no cover - interactive
            self._bc.stop()


# --------------------------------------------------------------------------- #
# zero-dependency WebSocket server (RFC6455 framing)
# --------------------------------------------------------------------------- #
def _ws_accept_key(key: str) -> str:
    import hashlib

    GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    return b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def _ws_encode_frame(text: str) -> bytes:
    payload = text.encode("utf-8")
    n = len(payload)
    if n < 126:
        header = struct.pack("!BB", 0x81, n)
    elif n < 65536:
        header = struct.pack("!BBH", 0x81, 126, n)
    else:
        header = struct.pack("!BBQ", 0x81, 127, n)
    return header + payload


class _WSHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802 - stdlib name
        if "upgrade" not in self.headers.get("connection", "").lower():
            self.send_response(426)
            self.end_headers()
            return
        key = self.headers.get("Sec-WebSocket-Key", "")
        accept = _ws_accept_key(key)
        self.send_response(101)
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()

        bc: GeneMetricsBroadcaster = self.server._broadcaster  # type: ignore[attr-defined]

        def _push(metrics: dict[str, Any]) -> None:
            try:
                self.wfile.write(_ws_encode_frame(json.dumps(metrics, ensure_ascii=False)))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        bc.subscribe(_push)
        # initial paint
        _push(bc.snapshot())
        try:
            # Keep the connection alive; read loop just absorbs client frames.
            while not self.server._stop.is_set():  # type: ignore[attr-defined]
                try:
                    self.rfile.read(1)
                except Exception:
                    break
        finally:
            pass

    def log_message(self, *args: Any) -> None:  # silence default logging
        pass


class GeneMetricsWebSocketServer:
    """A tiny WebSocket server that fans out live gene metrics to browsers."""

    def __init__(
        self,
        broadcaster: GeneMetricsBroadcaster,
        host: str = "127.0.0.1",
        port: int = 8765,
    ) -> None:
        self._bc = broadcaster
        self._host = host
        self._port = port
        self._httpd: ThreadingHTTPServer | None = None

    def run(self) -> None:  # pragma: no cover - network server
        self._bc.start()
        self._httpd = ThreadingHTTPServer((self._host, self._port), _WSHandler)
        self._httpd._broadcaster = self._bc  # type: ignore[attr-defined]
        self._httpd._stop = threading.Event()  # type: ignore[attr-defined]
        try:
            self._httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            self._bc.stop()

    def shutdown(self) -> None:
        if self._httpd is not None:
            self._httpd._stop.set()  # type: ignore[attr-defined]
            self._httpd.shutdown()
            self._bc.stop()
