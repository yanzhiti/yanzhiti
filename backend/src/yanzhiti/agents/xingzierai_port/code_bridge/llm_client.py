# -*- coding: utf-8 -*-
"""Simple LLM client for code generation using MiniMax API directly."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Optional

import aiohttp

logger = logging.getLogger(__name__)


class SimpleLLMClient:
    """Simple LLM client that calls MiniMax API directly."""
    
    def __init__(self):
        self.api_key = os.getenv("MINIMAX_API_KEY") or os.getenv("OPENAI_API_KEY")
        self.base_url = os.getenv("MINIMAX_BASE_URL", "https://api.minimaxi.com/v1")
        self.model = os.getenv("MINIMAX_MODEL", "MiniMax-M2.5")
        
        if not self.api_key:
            logger.warning("No API key found, using mock mode")
    
    async def generate(
        self,
        prompt: str,
        system: Optional[str] = None,
        timeout: float = 60.0,
    ) -> str:
        """Generate text using MiniMax API."""
        if not self.api_key:
            return self._mock_response(prompt)
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.7,
            "max_tokens": 4096,
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=timeout),
                ) as response:
                    if response.status == 200:
                        data = await response.json()
                        return data["choices"][0]["message"]["content"]
                    else:
                        error_text = await response.text()
                        logger.error(f"API error: {response.status} - {error_text}")
                        return self._mock_response(prompt)
                        
        except asyncio.TimeoutError:
            logger.error("API timeout")
            return self._mock_response(prompt)
        except Exception as e:
            logger.error(f"API error: {e}")
            return self._mock_response(prompt)
    
    def _mock_response(self, prompt: str) -> str:
        """Return mock response for testing."""
        return f"""This is a mock response for testing.

```python
# Generated code for: {prompt[:50]}...
def example():
    print("Hello from XINGZIERAI!")
    return "success"
```

This is a placeholder response. To get real code generation, configure the MiniMax API key."""


# Singleton
_llm_client: Optional[SimpleLLMClient] = None


async def get_llm_client() -> SimpleLLMClient:
    """Get or create global LLM client."""
    global _llm_client
    if _llm_client is None:
        _llm_client = SimpleLLMClient()
    return _llm_client
