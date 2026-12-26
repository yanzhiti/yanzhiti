# -*- coding: utf-8 -*-
"""Dev server preview proxy for Coding Mode.

Provides endpoints to start/stop a dev server for the current coding project
and reverse-proxy requests (including WebSocket for HMR) to it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from ..agent_context import get_agent_for_request, get_coding_dir

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspace/preview", tags=["preview"])

# ---------------------------------------------------------------------------
# Module-level state: running dev servers keyed by agent_id
# ---------------------------------------------------------------------------

_running_previews: dict[str, dict] = {}
"""Each value is a dict with keys:
- process: asyncio.subprocess.Process
- port: int | None
- project_dir: str
- url: str | None
"""

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_PORT_PATTERN = re.compile(
    r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0):(\d{2,5})"
    r"|port\s+(\d{2,5})"
    r"|:\d{2,5}",
    re.IGNORECASE,
)


def _detect_port_from_output(text: str) -> Optional[int]:
    """Extract the first port number from dev server output text."""
    for match in _PORT_PATTERN.finditer(text):
        for group in match.groups():
            if group is not None:
                return int(group)
    return None


async def _wait_for_port(
    process: asyncio.subprocess.Process,
    timeout: float = 10.0,
) -> Optional[int]:
    """Read subprocess stdout/stderr for *timeout* seconds looking for a port.

    Returns the detected port or ``None`` if the process exits or times out.
    """
    assert process.stdout is not None
    deadline = asyncio.get_running_loop().time() + timeout
    buf = ""
    try:
        while asyncio.get_running_loop().time() < deadline:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            try:
                chunk = await asyncio.wait_for(
                    process.stdout.read(4096),
                    timeout=min(remaining, 0.5),
                )
            except asyncio.TimeoutError:
                # Check if process already exited
                if process.returncode is not None:
                    break
                continue
            if not chunk:
                break
            buf += chunk.decode("utf-8", errors="replace")
            port = _detect_port_from_output(buf)
            if port is not None:
                return port
    except Exception:  # noqa: BLE001
        logger.warning("Error while detecting dev server port", exc_info=True)
    # Fallback: scan whatever we collected
    return _detect_port_from_output(buf) if buf else None


def _find_dev_script(package_json_path: Path) -> Optional[list[str]]:
    """Read package.json and return the best dev script command.

    Looks for "dev", "serve", "start" scripts in order.
    Returns a list of shell args, e.g. ["npm", "run", "dev"].
    """
    try:
        data = json.loads(package_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to read package.json: %s", exc)
        return None

    scripts = data.get("scripts", {})
    for key in ("dev", "serve", "start"):
        if key in scripts:
            return ["npm", "run", key]
    return None


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class PreviewStartRequest(BaseModel):
    """Optional body for the start endpoint."""

    command: Optional[str] = None
    """Explicit command to run. If omitted, auto-detect from package.json."""


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.post("/start", summary="Start a dev server for the current coding project")
async def start_preview(
    request: Request,
    body: PreviewStartRequest | None = None,
) -> dict:
    """Start a dev server in the current coding project directory.

    If a dev server is already running for this agent, stop it first.
    Auto-detects the dev command from ``package.json`` scripts unless
    an explicit ``command`` is provided in the request body.
    """
    workspace = await get_agent_for_request(request)
    agent_id = workspace.agent_id
    project_dir = get_coding_dir(workspace)

    if not project_dir.exists():
        raise HTTPException(
            status_code=400,
            detail=f"Project directory does not exist: {project_dir}",
        )

    # Stop any existing preview for this agent
    if agent_id in _running_previews:
        await _stop_preview(agent_id)

    # Determine the command to run
    cmd: list[str]
    if body and body.command:
        cmd = body.command.split()
    else:
        # Try package.json detection
        pkg_path = project_dir / "package.json"
        if pkg_path.is_file():
            detected = _find_dev_script(pkg_path)
            if detected is None:
                raise HTTPException(
                    status_code=400,
                    detail="No dev/serve/start script found in package.json",
                )
            cmd = detected
        else:
            raise HTTPException(
                status_code=400,
                detail="No package.json found and no explicit command provided",
            )

    logger.info(
        "Starting dev server for agent %s in %s: %s",
        agent_id,
        project_dir,
        cmd,
    )

    try:
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            cwd=str(project_dir),
        )
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Command not found: {exc}",
        ) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Failed to start dev server: {exc}",
        ) from exc

    port = await _wait_for_port(process, timeout=10.0)

    if process.returncode is not None:
        # Process already exited — likely a startup error
        raise HTTPException(
            status_code=500,
            detail="Dev server exited immediately. Check the project configuration.",
        )

    url = f"http://localhost:{port}" if port else None

    _running_previews[agent_id] = {
        "process": process,
        "port": port,
        "project_dir": str(project_dir),
        "url": url,
    }

    return {
        "status": "running",
        "port": port,
        "url": url,
        "project_dir": str(project_dir),
        "command": " ".join(cmd),
    }


@router.get("/status", summary="Get current preview status")
async def preview_status(request: Request) -> dict:
    """Return the current dev server preview status for this agent."""
    workspace = await get_agent_for_request(request)
    agent_id = workspace.agent_id

    info = _running_previews.get(agent_id)
    if not info:
        return {
            "status": "stopped",
            "port": None,
            "url": None,
            "project_dir": None,
        }

    process: asyncio.subprocess.Process = info["process"]
    if process.returncode is not None:
        # Process has exited — clean up
        _running_previews.pop(agent_id, None)
        return {
            "status": "stopped",
            "port": None,
            "url": None,
            "project_dir": info.get("project_dir"),
        }

    return {
        "status": "running",
        "port": info["port"],
        "url": info["url"],
        "project_dir": info["project_dir"],
    }


@router.post("/stop", summary="Stop the running dev server")
async def stop_preview(request: Request) -> dict:
    """Stop the dev server for this agent."""
    workspace = await get_agent_for_request(request)
    agent_id = workspace.agent_id

    info = _running_previews.get(agent_id)
    if not info:
        return {"status": "stopped"}

    await _stop_preview(agent_id)
    return {"status": "stopped"}


@router.api_route(
    "/proxy/{path:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
    summary="Reverse proxy to the dev server",
)
async def proxy_to_dev_server(path: str, request: Request) -> StreamingResponse:
    """Forward HTTP requests to the running dev server."""
    import httpx

    workspace = await get_agent_for_request(request)
    agent_id = workspace.agent_id

    info = _running_previews.get(agent_id)
    if not info or not info.get("url"):
        raise HTTPException(
            status_code=502,
            detail="No dev server is running for this agent",
        )

    process: asyncio.subprocess.Process = info["process"]
    if process.returncode is not None:
        _running_previews.pop(agent_id, None)
        raise HTTPException(
            status_code=502,
            detail="Dev server has stopped",
        )

    target_url = f"{info['url']}/{path}"
    if request.url.query:
        target_url += f"?{request.url.query}"

    # Filter hop-by-hop headers
    headers = dict(request.headers)
    for hop_by_hop in (
        "host",
        "transfer-encoding",
        "connection",
        "keep-alive",
        "upgrade",
    ):
        headers.pop(hop_by_hop, None)
        headers.pop(hop_by_hop.title(), None)

    body = await request.body()

    async with httpx.AsyncClient() as client:
        try:
            upstream = await client.send(
                client.build_request(
                    method=request.method,
                    url=target_url,
                    headers=headers,
                    content=body,
                ),
                stream=True,
            )
        except httpx.ConnectError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Cannot connect to dev server: {exc}",
            ) from exc
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"Proxy request failed: {exc}",
            ) from exc

        # Filter response headers
        response_headers: dict[str, str] = {}
        for key, value in upstream.headers.items():
            lower = key.lower()
            if lower in (
                "transfer-encoding",
                "connection",
                "keep-alive",
            ):
                continue
            response_headers[key] = value

        async def stream_body():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()

        return StreamingResponse(
            stream_body(),
            status_code=upstream.status_code,
            headers=response_headers,
        )


@router.websocket("/proxy-ws/{path:path}")
async def proxy_websocket(websocket: WebSocket, path: str) -> None:
    """Forward WebSocket connections to the dev server for HMR support.

    Uses the ``websockets`` library if available; otherwise falls back to a
    simple text-only relay via raw TCP (sufficient for most Vite HMR setups).
    """
    agent_id = websocket.query_params.get("agent_id")
    if not agent_id:
        agent_id = websocket.headers.get("x-agent-id")

    if not agent_id:
        await websocket.close(code=4400, reason="Missing agent_id")
        return

    info = _running_previews.get(agent_id)
    if not info or not info.get("port"):
        await websocket.close(code=4502, reason="No dev server running")
        return

    port = info["port"]
    await websocket.accept()

    # Build the upstream WebSocket URL
    ws_url = f"ws://127.0.0.1:{port}/{path}"
    if websocket.url.query:
        ws_url += f"?{websocket.url.query}"

    # Try the websockets library first (proper WS-to-WS relay)
    try:
        import websockets  # type: ignore

        try:
            async with websockets.connect(ws_url) as upstream:
                async def _client_to_upstream():
                    try:
                        while True:
                            data = await websocket.receive()
                            if "text" in data:
                                await upstream.send(data["text"])
                            elif "bytes" in data:
                                await upstream.send(data["bytes"])
                            elif data.get("type") == "websocket.disconnect":
                                break
                    except WebSocketDisconnect:
                        pass
                    except Exception:  # noqa: BLE001
                        pass

                async def _upstream_to_client():
                    try:
                        async for message in upstream:
                            if isinstance(message, str):
                                await websocket.send_text(message)
                            else:
                                await websocket.send_bytes(message)
                    except Exception:  # noqa: BLE001
                        pass

                await asyncio.gather(_client_to_upstream(), _upstream_to_client())
        except (ConnectionRefusedError, OSError) as exc:
            await websocket.close(code=4502, reason=f"Cannot connect to dev server: {exc}")
        return
    except ImportError:
        pass

    # Fallback: raw TCP relay (works for simple text-based WS frames)
    logger.warning(
        "websockets library not installed; using raw TCP relay for WebSocket proxy. "
        "Install 'websockets' for full HMR support.",
    )
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
    except (ConnectionRefusedError, OSError) as exc:
        await websocket.close(code=4502, reason=f"Cannot connect to dev server: {exc}")
        return

    async def _client_to_server():
        try:
            while True:
                data = await websocket.receive_text()
                writer.write(data.encode("utf-8"))
                await writer.drain()
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            writer.close()

    async def _server_to_client():
        try:
            while True:
                data = await reader.read(65536)
                if not data:
                    break
                await websocket.send_text(data.decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            pass

    await asyncio.gather(_client_to_server(), _server_to_client())


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


async def _stop_preview(agent_id: str) -> None:
    """Terminate the running dev server for *agent_id*."""
    info = _running_previews.pop(agent_id, None)
    if not info:
        return

    process: asyncio.subprocess.Process = info["process"]
    if process.returncode is not None:
        return

    logger.info("Stopping dev server for agent %s (pid %s)", agent_id, process.pid)
    try:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
    except ProcessLookupError:
        pass
    except Exception:  # noqa: BLE001
        logger.warning(
            "Error stopping dev server for agent %s",
            agent_id,
            exc_info=True,
        )
