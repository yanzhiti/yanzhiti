# -*- coding: utf-8 -*-
"""MemOS (memo_local) integration module.

Provides a client for the memo_local memory-enhanced LLM gateway,
exposing corpus management, training, memory versioning, and system
monitoring APIs.
"""
from .client import MemOSClient, get_memos_client

__all__ = ["MemOSClient", "get_memos_client"]
