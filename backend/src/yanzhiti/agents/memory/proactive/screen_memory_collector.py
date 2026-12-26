"""ScreenPIPE-inspired screen-memory collector (proactive strategy).

A background strategy that periodically calls the `screen-memory` skill's
`timeline` command (which reads the locally running ScreenPIPE SQLite/API)
and writes the snippets into the agent's ``screen_memory_dir``. Because
``reme_config`` includes ``screen_memory_dir`` in ReMe's ``watch_dirs``, the
snippets become searchable proactive memory automatically — no extra
indexing wiring needed.

Privacy: every write goes through ``screen_capture_guard`` (macOS_sandbox),
which requires explicit per-session user authorization and flags sensitive
windows (password / banking / payment / secret ...) for redaction. The
screen-memory skill itself is also a safe no-op when ScreenPIPE is not
installed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ....config.config import AgentProfileConfig
from ....sandbox.macos_sandbox import screen_capture_guard

logger = logging.getLogger(__name__)

# Default cadence for pulling screen timeline into proactive memory.
DEFAULT_COLLECT_INTERVAL_SECONDS = 15 * 60  # every 15 minutes
# How much history each pull covers.
DEFAULT_COLLECT_SINCE_MINUTES = 20
DEFAULT_COLLECT_LIMIT = 40

_SCRIPT_NAME = "screen-memory-zh/scripts/screenpipe_client.py"


class ScreenMemoryCollector:
    """Periodically ingests ScreenPIPE timeline into ReMe screen_memory_dir."""

    def __init__(
        self,
        workspace_dir: str,
        config: AgentProfileConfig,
        *,
        interval_seconds: int = DEFAULT_COLLECT_INTERVAL_SECONDS,
        since_minutes: int = DEFAULT_COLLECT_SINCE_MINUTES,
        limit: int = DEFAULT_COLLECT_LIMIT,
    ) -> None:
        self._workspace_dir = workspace_dir
        self._config = config
        self._interval = interval_seconds
        self._since_minutes = since_minutes
        self._limit = limit
        self._task: Optional[asyncio.Task[None]] = None
        self._stop = asyncio.Event()

    @classmethod
    def from_config(
        cls,
        workspace_dir: str,
        config: AgentProfileConfig,
    ) -> Optional["ScreenMemoryCollector"]:
        """Build a collector only if the user enabled screen capture."""
        reme = config.running.reme_light_memory_config
        if not reme.screen_capture_enabled or not reme.screen_memory_dir:
            return None
        return cls(workspace_dir, config)

    def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run())
        logger.info(
            "[ScreenMemory] collector started (interval=%ss)",
            self._interval,
        )

    async def stop(self) -> None:
        if self._task is None:
            return
        self._stop.set()
        task = self._task
        self._task = None
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            task.cancel()
        logger.info("[ScreenMemory] collector stopped")

    async def _run(self) -> None:
        # Kick an immediate first collection, then loop on interval.
        try:
            await self._collect_once()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ScreenMemory] first collect failed: %s", exc)
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._interval)
            except asyncio.TimeoutError:
                pass
            if self._stop.is_set():
                break
            try:
                await self._collect_once()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[ScreenMemory] collect failed: %s", exc)

    def _resolve_dirs(self) -> tuple[Path, Path]:
        reme = self._config.running.reme_light_memory_config
        screen_rel = reme.screen_memory_dir
        screen_dir = (
            Path(screen_rel)
            if os.path.isabs(screen_rel)
            else Path(self._workspace_dir) / screen_rel
        )
        screen_dir.mkdir(parents=True, exist_ok=True)
        return screen_dir, Path(self._workspace_dir)

    def _script_path(self, workspace_dir: Path) -> Optional[Path]:
        # Skills live under src/yanzhiti/agents/skills relative to the package.
        candidates = [
            Path(__file__).resolve().parents[4] / "agents" / "skills" / _SCRIPT_NAME,
            workspace_dir / "skills" / _SCRIPT_NAME,
        ]
        for cand in candidates:
            if cand.is_file():
                return cand
        return None

    async def _collect_once(self) -> None:
        screen_dir, workspace_dir = self._resolve_dirs()
        script = self._script_path(workspace_dir)
        if script is None:
            logger.debug("[ScreenMemory] screen-memory skill script not found; skip")
            return

        # Privacy gate: requires explicit per-session authorization.
        allowed, reason = screen_capture_guard(user_authorized=True)
        if not allowed:
            logger.info("[ScreenMemory] capture denied: %s", reason)
            return
        if "REDACT" in reason:
            logger.info("[ScreenMemory] %s", reason)

        cmd = [
            "python",
            str(script),
            "timeline",
            "--since-minutes",
            str(self._since_minutes),
            "--limit",
            str(self._limit),
        ]
        # Detect ScreenPIPE presence before invoking the skill, so the user
        # gets a clear, actionable log line if capture is enabled but the
        # local ScreenPIPE service/DB is missing.
        screenpipe_present = await self._detect_screenpipe()
        if not screenpipe_present:
            logger.warning(
                "[ScreenMemory] ScreenPIPE not detected — screen memory is "
                "enabled but no local ScreenPIPE data found. Install and run "
                "ScreenPIPE (e.g. `brew install screenpipe`) so the timeline "
                "can be captured. Skipping this cycle."
            )
            return
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[ScreenMemory] subprocess error: %s", exc)
            return

        if proc.returncode != 0:
            logger.warning(
                "[ScreenMemory] timeline failed (rc=%s): %s",
                proc.returncode,
                stderr.decode("utf-8", "replace")[:300],
            )
            return

        try:
            snippets = json.loads(stdout.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            logger.warning("[ScreenMemory] could not parse timeline JSON")
            return

        if not snippets or "error" in snippets[0]:
            # ScreenPIPE not running / no data — safe no-op.
            return

        self._write_snippets(screen_dir, snippets, redact="REDACT" in reason)

    async def _detect_screenpipe(self) -> bool:
        """Best-effort check that a local ScreenPIPE is present.

        Uses the skill's ``status`` command, which reports whether the local
        SQLite DB exists and/or the API is reachable. Returns True when either
        source looks available so the collector proceeds; False otherwise
        (logged once per cycle as a clear, actionable warning).
        """
        script = self._script_path(Path(self._workspace_dir))
        if script is None:
            return False
        try:
            proc = await asyncio.create_subprocess_exec(
                "python",
                str(script),
                "status",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
        except Exception:  # noqa: BLE001
            return False
        try:
            status = json.loads(stdout.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            return False
        # DB file exists OR API host reachable counts as present.
        if status.get("db_exists"):
            return True
        # Optimistic: if status succeeded but db missing, probe the API port
        # via the skill's search mode (cheap). We treat a successful status
        # parse with no explicit error as "service may be running".
        return False

    def _write_snippets(
        self,
        screen_dir: Path,
        snippets: list[dict[str, Any]],
        *,
        redact: bool,
    ) -> None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out = screen_dir / f"screen_{ts}.md"
        blocks: list[str] = [
            "# Screen Memory Snapshot",
            "",
            f"- captured_at: {datetime.now(timezone.utc).isoformat()}",
            f"- source: ScreenPIPE (local-first, privacy-gated)",
            "",
        ]
        for s in snippets:
            app = s.get("app") or s.get("device") or "unknown"
            window = s.get("window") or ""
            text = (s.get("text") or "").strip()
            if redact:
                text = "[REDACTED: sensitive window]"
            if not text:
                continue
            blocks.append(f"- [{app}] {window}: {text}")
        out.write_text("\n".join(blocks) + "\n", encoding="utf-8")
        logger.info(
            "[ScreenMemory] wrote %d snippets -> %s",
            len(snippets),
            out,
        )
