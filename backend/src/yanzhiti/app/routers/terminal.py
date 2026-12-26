# -*- coding: utf-8 -*-
"""Terminal WebSocket router for Coding Mode.

Provides WebSocket-based terminal access so the IDE can spawn interactive
shells inside the active coding project directory.

Endpoints
---------
- ``WS /workspace/terminal/ws``           – live PTY over WebSocket
- ``GET /workspace/terminal/sessions``    – list active terminal sessions
- ``POST /workspace/terminal/create``     – create a new session (returns id)
- ``POST /workspace/terminal/{sid}/kill`` – kill a session
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import signal
import struct
import sys
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from ..agent_context import get_agent_for_request, get_coding_dir

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspace/terminal", tags=["terminal"])

# ---------------------------------------------------------------------------
# Session storage
# ---------------------------------------------------------------------------

_sessions: dict[str, dict[str, Any]] = {}


class TerminalSessionInfo(BaseModel):
    session_id: str
    cwd: str
    pid: int | None = None
    alive: bool = True


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _default_shell() -> str:
    """Return the platform-appropriate default shell."""
    if sys.platform == "win32":
        return "cmd.exe"
    if platform.system() == "Darwin":
        return "/bin/zsh"
    return "/bin/bash"


def _get_project_dir(request: Request) -> str:
    """Synchronously resolve the coding project directory.

    Must be called from an async context that can ``await`` the helper.
    """
    # This is a sync helper used inside the WS handler where we already
    # resolved the workspace.  The actual resolution happens in the WS
    # endpoint and the result is passed around.
    raise NotImplementedError("Use the async version instead")


async def _resolve_project_dir(request_or_ws) -> str:
    """Resolve the coding project directory for the current agent.

    Works with both ``Request`` and ``WebSocket`` objects.
    """
    try:
        from fastapi import Request as _Req

        if isinstance(request_or_ws, _Req):
            workspace = await get_agent_for_request(request_or_ws)
        else:
            # WebSocket – build a lightweight Request-like object
            # get_agent_for_request reads headers from the request,
            # but for WebSocket we can pass the agent_id header directly.
            workspace = await get_agent_for_request(
                request_or_ws,  # type: ignore[arg-type]
                agent_id=request_or_ws.headers.get("x-agent-id"),  # type: ignore[union-attr]
            )
        return str(get_coding_dir(workspace))
    except Exception:
        # Fallback to cwd
        return os.getcwd()


# ---------------------------------------------------------------------------
# Unix PTY helpers
# ---------------------------------------------------------------------------

if sys.platform != "win32":
    import fcntl
    import pty
    import termios

    def _create_pty(
        cwd: str,
        shell: str | None = None,
        cols: int = 80,
        rows: int = 24,
    ) -> tuple[int, int, int]:
        """Fork a child process with a new PTY.

        Returns ``(pid, master_fd, child_pid)`` where *pid* is the PGID
        of the child (same as child_pid on most systems) and *master_fd*
        is the file descriptor for the master side.
        """
        shell = shell or _default_shell()
        env = os.environ.copy()
        env.update(
            {
                "TERM": "xterm-256color",
                "COLUMNS": str(cols),
                "LINES": str(rows),
            },
        )

        child_pid, master_fd = pty.fork()
        if child_pid == 0:
            # Child process
            os.chdir(cwd)
            os.execvpe(shell, [shell], env)  # noqa: S606
            # If exec fails (shouldn't reach here)
            os._exit(1)  # noqa: PLW0217

        return child_pid, master_fd, child_pid

    def _set_pty_size(fd: int, cols: int, rows: int) -> None:
        """Resize the PTY associated with *fd*."""
        try:
            winsize = struct.pack("HHHH", rows, cols, 0, 0)
            fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)
        except OSError:
            logger.debug("Failed to resize PTY fd=%d", fd, exc_info=True)


# ---------------------------------------------------------------------------
# Windows subprocess helpers
# ---------------------------------------------------------------------------

async def _create_subprocess_win32(
    cwd: str,
    shell: str | None = None,
) -> asyncio.subprocess.Process:
    """Create a subprocess with pipes on Windows."""
    shell = shell or _default_shell()
    env = os.environ.copy()
    env.update(
        {
            "TERM": "xterm-256color",
            "COLUMNS": "80",
            "LINES": "24",
        },
    )
    return await asyncio.create_subprocess_exec(
        shell,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd,
        env=env,
    )


# ---------------------------------------------------------------------------
# Session management
# ---------------------------------------------------------------------------


def _cleanup_session(session_id: str) -> None:
    """Remove session from the global dict and close resources."""
    session = _sessions.pop(session_id, None)
    if session is None:
        return

    # Unix: close master fd
    master_fd = session.get("master_fd")
    if master_fd is not None:
        try:
            os.close(master_fd)
        except OSError:
            pass

    # Kill the child process
    pid = session.get("pid")
    if pid is not None:
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    # Windows: terminate subprocess
    proc = session.get("proc")
    if proc is not None:
        try:
            proc.terminate()
        except (ProcessLookupError, OSError):
            pass

    logger.info("Terminal session %s cleaned up", session_id)


# ---------------------------------------------------------------------------
# WebSocket endpoint
# ---------------------------------------------------------------------------


@router.websocket("/ws")
async def terminal_ws(ws: WebSocket) -> None:
    """WebSocket endpoint for an interactive terminal.

    Protocol
    --------
    - Binary frames: raw bytes written to the PTY stdin.
    - Text frames: JSON control messages.

    Supported control messages:

    * ``{"type": "resize", "cols": 120, "rows": 40}``
    """
    await ws.accept()

    project_dir = await _resolve_project_dir(ws)
    session_id = str(uuid.uuid4())

    if sys.platform == "win32":
        await _handle_ws_win32(ws, session_id, project_dir)
    else:
        await _handle_ws_unix(ws, session_id, project_dir)


# ---------------------------------------------------------------------------
# Unix WebSocket handler
# ---------------------------------------------------------------------------


async def _handle_ws_unix(
    ws: WebSocket,
    session_id: str,
    project_dir: str,
) -> None:
    """Handle a terminal WebSocket session using Unix PTY."""
    pid: int | None = None
    master_fd: int | None = None

    try:
        child_pid, mfd, _ = _create_pty(cwd=project_dir)
        pid = child_pid
        master_fd = mfd

        # Set master_fd to non-blocking
        flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
        fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

        _sessions[session_id] = {
            "session_id": session_id,
            "cwd": project_dir,
            "pid": pid,
            "master_fd": master_fd,
            "alive": True,
        }

        logger.info(
            "Terminal session %s started (pid=%d, cwd=%s)",
            session_id,
            pid,
            project_dir,
        )

        # Send session id to client
        await ws.send_text(json.dumps({"type": "session", "session_id": session_id}))

        # Two concurrent tasks: read from PTY → WS, read from WS → PTY
        read_pty_task = asyncio.create_task(
            _read_pty_to_ws(master_fd, ws, session_id),
        )
        read_ws_task = asyncio.create_task(
            _read_ws_to_pty(master_fd, ws, session_id, pid),
        )

        done, pending = await asyncio.wait(
            [read_pty_task, read_ws_task],
            return_when=asyncio.FIRST_COMPLETED,
        )

        for task in pending:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    except WebSocketDisconnect:
        logger.debug("WebSocket disconnected for session %s", session_id)
    except Exception:
        logger.exception("Terminal session %s error", session_id)
    finally:
        # Mark as dead
        session = _sessions.get(session_id)
        if session is not None:
            session["alive"] = False
        _cleanup_session(session_id)
        logger.info("Terminal session %s ended", session_id)


async def _read_pty_to_ws(
    master_fd: int,
    ws: WebSocket,
    session_id: str,
) -> None:
    """Read output from the PTY master and forward to WebSocket."""
    loop = asyncio.get_running_loop()
    try:
        while True:
            try:
                data = await loop.run_in_executor(None, os.read, master_fd, 65536)
            except OSError:
                # PTY closed (child exited)
                break
            if not data:
                break
            try:
                await ws.send_bytes(data)
            except Exception:  # noqa: BLE001
                break
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        logger.debug("PTY→WS reader stopped for session %s", session_id)


async def _read_ws_to_pty(
    master_fd: int,
    ws: WebSocket,
    session_id: str,
    pid: int,
) -> None:
    """Read messages from WebSocket and forward to PTY stdin."""
    try:
        while True:
            msg = await ws.receive()

            if msg.get("text") is not None:
                # Text frame – control message
                try:
                    payload = json.loads(msg["text"])
                except json.JSONDecodeError:
                    continue

                msg_type = payload.get("type")

                if msg_type == "resize":
                    cols = payload.get("cols", 80)
                    rows = payload.get("rows", 24)
                    _set_pty_size(master_fd, int(cols), int(rows))
                    # Update session metadata
                    session = _sessions.get(session_id)
                    if session is not None:
                        session["cols"] = cols
                        session["rows"] = rows

            elif msg.get("bytes") is not None:
                # Binary frame – raw stdin data
                try:
                    os.write(master_fd, msg["bytes"])
                except OSError:
                    break

            # Check for WebSocket close
            if msg.get("type") == "websocket.disconnect":
                break

    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        logger.debug("WS→PTY reader stopped for session %s", session_id)


# ---------------------------------------------------------------------------
# Windows WebSocket handler
# ---------------------------------------------------------------------------


async def _handle_ws_win32(
    ws: WebSocket,
    session_id: str,
    project_dir: str,
) -> None:
    """Handle a terminal WebSocket session on Windows (subprocess + pipes)."""
    proc: asyncio.subprocess.Process | None = None

    try:
        proc = await _create_subprocess_win32(cwd=project_dir)

        _sessions[session_id] = {
            "session_id": session_id,
            "cwd": project_dir,
            "pid": proc.pid,
            "proc": proc,
            "alive": True,
        }

        logger.info(
            "Terminal session %s started (pid=%d, cwd=%s)",
            session_id,
            proc.pid,
            project_dir,
        )

        await ws.send_text(json.dumps({"type": "session", "session_id": session_id}))

        read_stdout_task = asyncio.create_task(
            _read_stream_to_ws(proc.stdout, ws),
        )
        read_stderr_task = asyncio.create_task(
            _read_stream_to_ws(proc.stderr, ws),
        )
        read_ws_task = asyncio.create_task(
            _read_ws_to_proc(proc, ws),
        )

        done, pending = await asyncio.wait(
            [read_stdout_task, read_stderr_task, read_ws_task],
            return_when=asyncio.FIRST_COMPLETED,
        )

        for task in pending:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass

    except WebSocketDisconnect:
        logger.debug("WebSocket disconnected for session %s", session_id)
    except Exception:
        logger.exception("Terminal session %s error", session_id)
    finally:
        session = _sessions.get(session_id)
        if session is not None:
            session["alive"] = False
        _cleanup_session(session_id)
        logger.info("Terminal session %s ended", session_id)


async def _read_stream_to_ws(
    stream: asyncio.StreamReader | None,
    ws: WebSocket,
) -> None:
    """Read from an asyncio stream and forward to WebSocket."""
    if stream is None:
        return
    try:
        while True:
            data = await stream.read(65536)
            if not data:
                break
            await ws.send_bytes(data)
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass


async def _read_ws_to_proc(
    proc: asyncio.subprocess.Process,
    ws: WebSocket,
) -> None:
    """Read messages from WebSocket and write to subprocess stdin."""
    if proc.stdin is None:
        return
    try:
        while True:
            msg = await ws.receive()

            if msg.get("bytes") is not None:
                try:
                    proc.stdin.write(msg["bytes"])
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    break

            if msg.get("type") == "websocket.disconnect":
                break

    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass
    finally:
        try:
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/sessions",
    response_model=list[TerminalSessionInfo],
    summary="List active terminal sessions",
)
async def list_sessions(request: Request) -> list[TerminalSessionInfo]:
    """Return all terminal sessions for the current agent."""
    workspace = await get_agent_for_request(request)
    project_dir = str(get_coding_dir(workspace))

    result: list[TerminalSessionInfo] = []
    for sid, session in _sessions.items():
        if session.get("cwd") != project_dir:
            continue
        alive = session.get("alive", False)
        pid = session.get("pid")
        # Verify the process is actually running (Unix only)
        if alive and pid is not None and sys.platform != "win32":
            try:
                os.killpg(pid, 0)
            except (ProcessLookupError, PermissionError, OSError):
                alive = False
                session["alive"] = False
        result.append(
            TerminalSessionInfo(
                session_id=sid,
                cwd=session["cwd"],
                pid=pid,
                alive=alive,
            ),
        )
    return result


class CreateSessionResponse(BaseModel):
    session_id: str
    ws_url: str


@router.post(
    "/create",
    response_model=CreateSessionResponse,
    summary="Create a new terminal session",
)
async def create_session(request: Request) -> CreateSessionResponse:
    """Pre-register a terminal session.

    The returned ``session_id`` can be used when connecting to the
    WebSocket endpoint (passed as a query parameter ``?session_id=…``).
    The ``ws_url`` is a convenience field pointing to the WebSocket
    endpoint.
    """
    session_id = str(uuid.uuid4())
    workspace = await get_agent_for_request(request)
    project_dir = str(get_coding_dir(workspace))

    # Pre-register so the session appears in /sessions immediately
    _sessions[session_id] = {
        "session_id": session_id,
        "cwd": project_dir,
        "pid": None,
        "master_fd": None,
        "alive": False,  # not alive until WS connects
    }

    # Build the WS URL relative to the current request
    base = str(request.base_url).rstrip("/")
    ws_url = f"{base.replace('http', 'ws')}/workspace/terminal/ws?session_id={session_id}"

    return CreateSessionResponse(session_id=session_id, ws_url=ws_url)


@router.post(
    "/{session_id}/kill",
    summary="Kill a terminal session",
)
async def kill_session(session_id: str, request: Request) -> dict:
    """Kill and clean up the specified terminal session."""
    session = _sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    _cleanup_session(session_id)
    return {"killed": True, "session_id": session_id}
