# -*- coding: utf-8 -*-
"""Pure-ASGI middleware base that does NOT consume the request body.

Starlette's ``BaseHTTPMiddleware`` reads the request body internally,
which can cause downstream handlers to receive an empty body — the
root cause of the infamous 422 "Expecting value: line 1 column 1
(char 0)" error on POST/PUT endpoints.

This module provides :class:`PureASGIMiddleware`, a lightweight
alternative that works at the ASGI level and never touches the
request body.

**Design**: all middleware in this project only need *pre-processing*
(inspect headers / path, decide whether to block).  None need to
modify or even observe the response.  Therefore the API is a simple
:meth:`process_request` that returns a ``Response`` to short-circuit
or ``None`` to pass through — no ``call_next`` needed.
"""

from __future__ import annotations

import logging

from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)


class PureASGIMiddleware:
    """ASGI middleware that never consumes the request body.

    Subclasses override :meth:`process_request`:

    * Return a ``Response`` to short-circuit (send that response
      immediately, skip the downstream app).
    * Return ``None`` to pass through to the next app unchanged.

    The request body stream is **never** read by this base class, so
    downstream endpoints can parse it normally.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def process_request(self, request: Request) -> Response | None:
        """Override in subclass.

        Returns
        -------
        Response or None
            Return a ``Response`` to block the request (the response is
            sent to the client and the downstream app is never called).
            Return ``None`` to allow the request through.
        """
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            # WebSocket / lifespan / etc. — pass through unchanged
            await self.app(scope, receive, send)
            return

        # Build a lightweight Request for header / path inspection.
        # We pass the *original* receive so the body stream is untouched.
        request = Request(scope, receive, send)

        response = await self.process_request(request)
        if response is not None:
            # Short-circuit: send our response, skip downstream app
            await response(scope, receive, send)
            return

        # Pass through to the next app — body stream is still intact
        await self.app(scope, receive, send)
