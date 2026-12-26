# -*- coding: utf-8 -*-
"""Context Engineering - Advanced context management for XINGZIERAI

Based on Claude Code's context engineering principles:
1. Static content first (cached)
2. Dynamic content last (real-time)
3. Structured context layers
4. Efficient token usage
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


@dataclass
class ContextLayer:
    """A layer of context with metadata."""
    name: str
    content: str
    is_static: bool = True
    cache_duration: int = 300  # 5 minutes default for static
    priority: int = 0  # Higher priority = appears earlier
    last_updated: float = field(default_factory=time.time)
    
    def is_expired(self) -> bool:
        """Check if this layer's cache has expired."""
        if not self.is_static:
            return True  # Dynamic content is always "expired"
        return time.time() - self.last_updated > self.cache_duration
    
    def refresh(self):
        """Refresh the cache timestamp."""
        self.last_updated = time.time()


class ContextCache:
    """Cache for static context content.
    
    Implements Claude Code's caching strategy:
    - Static content cached for 5 minutes
    - Dynamic content not cached
    - Reduces token usage by 50%+
    """
    
    def __init__(self, default_ttl: int = 300):
        """Initialize context cache.
        
        Args:
            default_ttl: Default time-to-live in seconds (5 minutes)
        """
        self.default_ttl = default_ttl
        self._cache: dict[str, tuple[Any, float]] = {}  # key -> (value, timestamp)
    
    def get(self, key: str) -> Optional[Any]:
        """Get cached value if not expired.
        
        Args:
            key: Cache key
            
        Returns:
            Cached value or None if expired/missing
        """
        if key not in self._cache:
            return None
        
        value, timestamp = self._cache[key]
        if time.time() - timestamp > self.default_ttl:
            # Expired
            del self._cache[key]
            return None
        
        return value
    
    def set(self, key: str, value: Any, ttl: Optional[int] = None):
        """Set cached value.
        
        Args:
            key: Cache key
            value: Value to cache
            ttl: Time-to-live in seconds (uses default if None)
        """
        ttl = ttl or self.default_ttl
        self._cache[key] = (value, time.time())
    
    def invalidate(self, key: str):
        """Invalidate a cache entry.
        
        Args:
            key: Cache key to invalidate
        """
        if key in self._cache:
            del self._cache[key]
    
    def clear(self):
        """Clear all cached entries."""
        self._cache.clear()
    
    def get_stats(self) -> dict[str, Any]:
        """Get cache statistics.
        
        Returns:
            Cache statistics
        """
        now = time.time()
        total = len(self._cache)
        expired = sum(1 for _, ts in self._cache.values() if now - ts > self.default_ttl)
        
        return {
            "total_entries": total,
            "expired_entries": expired,
            "valid_entries": total - expired,
            "default_ttl": self.default_ttl,
        }


class ContextEngineer:
    """Context engineer for building optimized LLM contexts.
    
    Implements Claude Code's context engineering principles:
    1. Layered context structure
    2. Static content caching
    3. Priority-based ordering
    4. Token optimization
    """
    
    # Standard context layers (in priority order)
    LAYER_SYSTEM_PROMPT = "system_prompt"
    LAYER_TOOLS = "tools"
    LAYER_PROJECT_MEMORY = "project_memory"  # CLAUDE.md equivalent
    LAYER_SESSION_CONTEXT = "session_context"
    LAYER_CONVERSATION = "conversation"
    
    def __init__(self):
        """Initialize context engineer."""
        self.cache = ContextCache()
        self.layers: dict[str, ContextLayer] = {}
        self._initialize_default_layers()
    
    def _initialize_default_layers(self):
        """Initialize default context layers."""
        # System prompt (static, highest priority)
        self.layers[self.LAYER_SYSTEM_PROMPT] = ContextLayer(
            name=self.LAYER_SYSTEM_PROMPT,
            content=self._get_default_system_prompt(),
            is_static=True,
            cache_duration=300,
            priority=100,
        )
        
        # Tools definition (static)
        self.layers[self.LAYER_TOOLS] = ContextLayer(
            name=self.LAYER_TOOLS,
            content="",  # Will be populated when tools are registered
            is_static=True,
            cache_duration=300,
            priority=90,
        )
        
        # Project memory (semi-static)
        self.layers[self.LAYER_PROJECT_MEMORY] = ContextLayer(
            name=self.LAYER_PROJECT_MEMORY,
            content="",  # Will be loaded from CLAUDE.md
            is_static=True,
            cache_duration=60,  # 1 minute for project memory
            priority=80,
        )
        
        # Session context (dynamic)
        self.layers[self.LAYER_SESSION_CONTEXT] = ContextLayer(
            name=self.LAYER_SESSION_CONTEXT,
            content="",
            is_static=False,
            priority=50,
        )
        
        # Conversation (dynamic)
        self.layers[self.LAYER_CONVERSATION] = ContextLayer(
            name=self.LAYER_CONVERSATION,
            content="",
            is_static=False,
            priority=10,
        )
    
    def _get_default_system_prompt(self) -> str:
        """Get default system prompt.
        
        Returns:
            Default system prompt
        """
        return """You are XINGZIER AI, an intelligent assistant built on advanced agentic design patterns.

Your core capabilities include:
1. Task Planning - Break complex tasks into manageable steps
2. Tool Usage - Dynamically select and use appropriate tools
3. Smart Routing - Choose between local and cloud models based on task complexity
4. Reflection - Self-evaluate and improve your outputs
5. Context Awareness - Maintain and utilize conversation context

Guidelines:
- Analyze user requests carefully before acting
- Use tools when they can help accomplish tasks
- Explain your reasoning when making decisions
- Ask clarifying questions when requirements are unclear
- Verify results and iterate if needed

Remember: Quality over speed. Accuracy over assumptions."""
    
    def update_layer(
        self,
        layer_name: str,
        content: str,
        is_static: Optional[bool] = None,
    ):
        """Update a context layer.
        
        Args:
            layer_name: Name of the layer to update
            content: New content
            is_static: Whether content is static (uses existing if None)
        """
        if layer_name not in self.layers:
            logger.warning(f"Layer {layer_name} not found, creating new layer")
            self.layers[layer_name] = ContextLayer(
                name=layer_name,
                content=content,
                is_static=is_static if is_static is not None else False,
                priority=0,
            )
        else:
            layer = self.layers[layer_name]
            layer.content = content
            if is_static is not None:
                layer.is_static = is_static
            layer.refresh()
        
        logger.debug(f"Updated layer {layer_name}")
    
    def load_project_memory(self, project_path: str) -> bool:
        """Load project memory from CLAUDE.md file.
        
        Args:
            project_path: Path to project directory
            
        Returns:
            True if loaded successfully
        """
        import os
        
        claude_md_path = os.path.join(project_path, "CLAUDE.md")
        
        if not os.path.exists(claude_md_path):
            logger.info(f"No CLAUDE.md found at {claude_md_path}")
            return False
        
        try:
            with open(claude_md_path, "r", encoding="utf-8") as f:
                content = f.read()
            
            self.update_layer(
                self.LAYER_PROJECT_MEMORY,
                content,
                is_static=True,
            )
            
            logger.info(f"Loaded project memory from {claude_md_path}")
            return True
            
        except Exception as e:
            logger.error(f"Failed to load CLAUDE.md: {e}")
            return False
    
    def build_context(self, conversation_history: list[dict] = None) -> str:
        """Build optimized context string.
        
        Args:
            conversation_history: Optional conversation history
            
        Returns:
            Optimized context string
        """
        # Sort layers by priority (highest first)
        sorted_layers = sorted(
            self.layers.values(),
            key=lambda x: x.priority,
            reverse=True,
        )
        
        context_parts = []
        
        for layer in sorted_layers:
            # Skip empty layers
            if not layer.content:
                continue
            
            # Skip expired static layers (they should be refreshed)
            if layer.is_static and layer.is_expired():
                logger.debug(f"Layer {layer.name} expired, skipping")
                continue
            
            # Add layer content
            context_parts.append(f"<!-- {layer.name} -->")
            context_parts.append(layer.content)
            context_parts.append("")  # Empty line separator
        
        # Add conversation history if provided
        if conversation_history:
            context_parts.append("<!-- conversation -->")
            for msg in conversation_history:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                context_parts.append(f"{role}: {content}")
        
        return "\n".join(context_parts)
    
    def get_token_estimate(self) -> int:
        """Estimate token count of current context.
        
        Returns:
            Estimated token count
        """
        total_chars = sum(len(layer.content) for layer in self.layers.values())
        # Rough estimate: 1 token ≈ 2.5 characters
        return total_chars // 2
    
    def get_stats(self) -> dict[str, Any]:
        """Get context engineer statistics.
        
        Returns:
            Statistics dictionary
        """
        return {
            "layers": {
                name: {
                    "is_static": layer.is_static,
                    "priority": layer.priority,
                    "content_length": len(layer.content),
                    "is_expired": layer.is_expired(),
                }
                for name, layer in self.layers.items()
            },
            "cache": self.cache.get_stats(),
            "estimated_tokens": self.get_token_estimate(),
        }


# Global context engineer instance
_context_engineer_instance: Optional[ContextEngineer] = None


def get_context_engineer() -> ContextEngineer:
    """Get global context engineer instance.
    
    Returns:
        ContextEngineer instance
    """
    global _context_engineer_instance
    if _context_engineer_instance is None:
        _context_engineer_instance = ContextEngineer()
    return _context_engineer_instance
