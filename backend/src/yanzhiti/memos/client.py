# -*- coding: utf-8 -*-
"""HTTP client for the MemOS (memo_local) memory-enhanced LLM gateway.

Provides async methods to call all memo_local API endpoints:
- OpenAI-compatible chat completions and model listing
- Corpus management (upload, list, process, delete)
- Training engine (train, list tasks, get task detail)
- Memory version management (list, status, switch, merge, delete)
- System monitoring (health, stats, logs)

Design follows the same client pattern used elsewhere in the app:
- Lazy-initialized ``httpx.AsyncClient`` for connection reuse
- Unified ``_request`` method with exponential backoff retry
- No HMAC signing (memo_local is a trusted local service)
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any, Optional

import httpx

from .config import (
    MEMOS_API_KEY,
    MEMOS_BASE_URL,
    MEMOS_MAX_RETRIES,
    MEMOS_TIMEOUT,
)

logger = logging.getLogger(__name__)

# Retry configuration (can be overridden per-instance)
_RETRY_BASE_DELAY = 1.0  # seconds


class MemOSClient:
    """Async HTTP client for the memo_local MemOS gateway."""

    def __init__(
        self,
        base_url: str = MEMOS_BASE_URL,
        api_key: str = MEMOS_API_KEY,
        timeout: float = MEMOS_TIMEOUT,
        max_retries: int = MEMOS_MAX_RETRIES,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout
        self._max_retries = max_retries
        self._http: Optional[httpx.AsyncClient] = None

    def _get_http(self) -> httpx.AsyncClient:
        """Lazy-init HTTP client for connection reuse."""
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=self._timeout)
        return self._http

    def _build_headers(self) -> dict[str, str]:
        """Build request headers."""
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
        files: Optional[Any] = None,
    ) -> dict[str, Any]:
        """Send a request with retry logic.

        Args:
            method: HTTP method (GET, POST, DELETE, etc.)
            path: API path (e.g. "/health", "/api/v1/corpus/upload")
            payload: JSON body for POST/PUT requests
            files: Multipart files for upload endpoints

        Returns:
            Response JSON dict, or error dict on failure.
        """
        url = f"{self._base_url}{path}"
        headers = self._build_headers()
        # Don't set Content-Type for multipart uploads; httpx sets it
        if files is not None:
            headers.pop("Content-Type", None)

        body = (
            json.dumps(payload, ensure_ascii=False) if payload else None
        )

        last_error: Optional[Exception] = None
        for attempt in range(self._max_retries):
            try:
                client = self._get_http()
                response = await client.request(
                    method=method,
                    url=url,
                    headers=headers,
                    content=body,
                    files=files,
                )
                response.raise_for_status()
                return response.json()
            except httpx.HTTPStatusError as e:
                if e.response.status_code < 500:
                    # Client error - don't retry, return error info
                    try:
                        error_data = e.response.json()
                    except Exception:
                        error_data = {"detail": str(e)}
                    return error_data
                last_error = e
            except (httpx.ConnectError, httpx.TimeoutException) as e:
                last_error = e
                if isinstance(e, httpx.ConnectError):
                    return {"error": str(e), "status": "unreachable"}
            except Exception as e:
                last_error = e

            # Exponential backoff
            if attempt < self._max_retries - 1:
                delay = _RETRY_BASE_DELAY * (2**attempt)
                logger.debug(
                    "MemOS request failed (attempt %d/%d), "
                    "retrying in %.1fs: %s",
                    attempt + 1,
                    self._max_retries,
                    delay,
                    last_error,
                )
                await asyncio.sleep(delay)

        logger.error(
            "MemOS request failed after %d attempts: %s",
            self._max_retries,
            last_error,
        )
        return {"error": str(last_error), "status": "unreachable"}

    # ── System monitoring ────────────────────────────────────────────

    async def health_check(self) -> dict[str, Any]:
        """GET /health — Check gateway and backend connectivity."""
        return await self._request("GET", "/health")

    async def get_stats(self) -> dict[str, Any]:
        """GET /stats — Runtime statistics."""
        return await self._request("GET", "/stats")

    async def get_logs(self, limit: int = 50) -> dict[str, Any]:
        """GET /logs — Recent log entries."""
        return await self._request("GET", f"/logs?limit={limit}")

    # ── OpenAI-compatible endpoints ──────────────────────────────────

    async def list_models(self) -> dict[str, Any]:
        """GET /v1/models — List available models."""
        return await self._request("GET", "/v1/models")

    async def chat(
        self,
        messages: list[dict[str, Any]],
        model: str = "memos",
        stream: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """POST /v1/chat/completions — Chat completion.

        Args:
            messages: List of message dicts (role, content)
            model: Model ID (memos, vibethinker-3b, etc.)
            stream: Whether to stream the response
            **kwargs: Additional params (temperature, max_tokens,
                      extra_body with routing_mode, etc.)
        """
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": stream,
        }
        payload.update(kwargs)
        return await self._request("POST", "/v1/chat/completions", payload)

    # ── Corpus management ────────────────────────────────────────────

    async def upload_corpus(
        self,
        file_path: str | Path,
        filename: Optional[str] = None,
    ) -> dict[str, Any]:
        """POST /api/v1/corpus/upload — Upload a document for training.

        Args:
            file_path: Path to the file (DOCX/PDF/TXT/MD)
            filename: Override filename (defaults to file_path basename)
        """
        path = Path(file_path)
        fname = filename or path.name
        with open(path, "rb") as f:
            files = {"file": (fname, f.read())}
        return await self._request(
            "POST",
            "/api/v1/corpus/upload",
            files=files,
        )

    async def list_corpus(self) -> dict[str, Any]:
        """GET /api/v1/corpus/list — List all uploaded corpus."""
        return await self._request("GET", "/api/v1/corpus/list")

    async def get_corpus_stats(self, corpus_id: str) -> dict[str, Any]:
        """GET /api/v1/corpus/{id}/stats — Get corpus statistics."""
        return await self._request(
            "GET",
            f"/api/v1/corpus/{corpus_id}/stats",
        )

    async def process_corpus(
        self,
        corpus_id: str,
        enable_merge: bool = False,
        enable_entity: bool = False,
        enable_cross: bool = False,
    ) -> dict[str, Any]:
        """POST /api/v1/corpus/{id}/process — Trigger corpus processing.

        Runs extraction + cleaning + reflection synthesis as a background
        task. Poll corpus status to check progress.
        """
        payload = {
            "enable_merge": enable_merge,
            "enable_entity": enable_entity,
            "enable_cross": enable_cross,
        }
        return await self._request(
            "POST",
            f"/api/v1/corpus/{corpus_id}/process",
            payload,
        )

    async def delete_corpus(self, corpus_id: str) -> dict[str, Any]:
        """DELETE /api/v1/corpus/{id} — Delete a corpus."""
        return await self._request("DELETE", f"/api/v1/corpus/{corpus_id}")

    # ── Training engine ──────────────────────────────────────────────

    async def train_memory(
        self,
        corpus_id: str,
        memory_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """POST /api/v1/memory/train — Start a training task.

        Training runs as a background task. Use ``get_training_task`` to
        poll progress. Only one training task can run at a time.
        """
        payload: dict[str, Any] = {"corpus_id": corpus_id}
        if memory_id is not None:
            payload["memory_id"] = memory_id
        return await self._request("POST", "/api/v1/memory/train", payload)

    async def list_training_tasks(self) -> dict[str, Any]:
        """GET /api/v1/memory/tasks — List all training tasks."""
        return await self._request("GET", "/api/v1/memory/tasks")

    async def get_training_task(self, task_id: str) -> dict[str, Any]:
        """GET /api/v1/memory/tasks/{id} — Get training task detail."""
        return await self._request(
            "GET",
            f"/api/v1/memory/tasks/{task_id}",
        )

    # ── Memory version management ────────────────────────────────────

    async def list_memories(self) -> dict[str, Any]:
        """GET /api/v1/memory/list — List all trained memory versions."""
        return await self._request("GET", "/api/v1/memory/list")

    async def get_memory_status(self) -> dict[str, Any]:
        """GET /api/v1/memory/status — Current active memory model status."""
        return await self._request("GET", "/api/v1/memory/status")

    async def switch_memory(self, memory_id: str) -> dict[str, Any]:
        """POST /api/v1/memory/switch — Switch active memory version."""
        payload = {"memory_id": memory_id}
        return await self._request("POST", "/api/v1/memory/switch", payload)

    async def merge_memories(
        self,
        version_ids: list[str],
        new_memory_id: Optional[str] = None,
        description: Optional[str] = None,
    ) -> dict[str, Any]:
        """POST /api/v1/memory/merge — TIES merge multiple memory versions.

        Merge runs as a background task. Poll memory list to check result.
        """
        payload: dict[str, Any] = {"version_ids": version_ids}
        if new_memory_id is not None:
            payload["new_memory_id"] = new_memory_id
        if description is not None:
            payload["description"] = description
        return await self._request("POST", "/api/v1/memory/merge", payload)

    async def delete_memory(self, memory_id: str) -> dict[str, Any]:
        """DELETE /api/v1/memory/{id} — Delete a memory version.

        Cannot delete the currently active memory version.
        """
        return await self._request("DELETE", f"/api/v1/memory/{memory_id}")

    # ── Lifecycle ────────────────────────────────────────────────────

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._http and not self._http.is_closed:
            await self._http.aclose()
            self._http = None


# ── Singleton accessor ──────────────────────────────────────────────

_memos_client: Optional[MemOSClient] = None


def get_memos_client() -> MemOSClient:
    """Get the singleton MemOSClient instance.

    The client is lazily created on first call and reused thereafter.
    """
    global _memos_client
    if _memos_client is None:
        _memos_client = MemOSClient()
    return _memos_client
