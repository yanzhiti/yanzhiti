# -*- coding: utf-8 -*-
"""Auto Mode API -- application-layer thin shell.

The actual endpoint implementation lives in the core package
``yanzhiticore.app._router._auto_mode``. This module only wires the core
router into the application's ``/api`` namespace and makes sure the host
application's ``ProviderManager`` is reachable via ``app.state`` (it already
is, configured in ``app/_app.py``).

Endpoint paths (under the application's ``/api`` prefix):
  POST /api/auto-mode/analyze
  POST /api/auto-mode/execute
  GET  /api/auto-mode/status
"""

from fastapi import APIRouter

from yanzhiticore.app._router._auto_mode import auto_mode_router

router = APIRouter()
router.include_router(auto_mode_router)

__all__ = ["router"]
