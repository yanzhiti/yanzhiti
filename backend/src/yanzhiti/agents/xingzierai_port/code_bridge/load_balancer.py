# -*- coding: utf-8 -*-
"""Simple HTTP load balancer for blue-green deployment.

Routes traffic between A and B versions based on active version.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import aiohttp
from aiohttp import web

logger = logging.getLogger(__name__)


class LoadBalancer:
    """Simple reverse proxy load balancer."""
    
    def __init__(self, listen_port: int = 8080):
        self.listen_port = listen_port
        self.active_backend = "http://localhost:8565"  # Default to A
        self.app = web.Application()
        self.app.router.add_route("*", "/{path:.*}", self._handle_request)
        self._session: Optional[aiohttp.ClientSession] = None
    
    async def start(self):
        """Start the load balancer."""
        self._session = aiohttp.ClientSession()
        runner = web.AppRunner(self.app)
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", self.listen_port)
        await site.start()
        logger.info(f"Load balancer started on port {self.listen_port}")
        logger.info(f"Routing to: {self.active_backend}")
    
    async def stop(self):
        """Stop the load balancer."""
        if self._session:
            await self._session.close()
    
    def switch_backend(self, version: str):
        """Switch backend to A or B."""
        if version == "A":
            self.active_backend = "http://localhost:8565"
        elif version == "B":
            self.active_backend = "http://localhost:8566"
        else:
            raise ValueError("Version must be A or B")
        
        logger.info(f"Switched backend to {version}: {self.active_backend}")
    
    async def _handle_request(self, request: web.Request) -> web.Response:
        """Handle incoming request and proxy to backend."""
        target_url = f"{self.active_backend}{request.path}"
        
        # Prepare headers
        headers = dict(request.headers)
        headers.pop("Host", None)
        
        try:
            # Read request body
            body = await request.read()
            
            # Forward request
            async with self._session.request(
                method=request.method,
                url=target_url,
                headers=headers,
                data=body,
                params=request.query,
                timeout=aiohttp.ClientTimeout(total=60),
            ) as resp:
                
                # Read response
                response_body = await resp.read()
                
                # Return response
                return web.Response(
                    status=resp.status,
                    headers=dict(resp.headers),
                    body=response_body,
                )
                
        except Exception as e:
            logger.error(f"Proxy error: {e}")
            return web.Response(
                status=502,
                text=f"Bad Gateway: {e}",
            )


# Singleton
_balancer: Optional[LoadBalancer] = None


async def get_load_balancer() -> LoadBalancer:
    """Get or create global load balancer."""
    global _balancer
    if _balancer is None:
        _balancer = LoadBalancer()
    return _balancer
