# -*- coding: utf-8 -*-
"""Viking Protocol Adapter - 虚拟路径协议适配器

将 viking:// 虚拟路径映射到物理存储，实现统一的上下文访问接口。

虚拟路径结构:
    viking://memory/              -> 长期记忆 (MEMORY.md)
    viking://memory/daily/       -> 每日日志 (memory/YYYY-MM-DD.md)
    viking://skills/              -> 技能目录 (active_skills/)
    viking://context/             -> 当前会话上下文
    viking://resources/          -> 项目资源
    viking://knowledge/           -> RAG 知识库

示例:
    adapter = VikingProtocolAdapter()
    content = await adapter.read("viking://memory")
    await adapter.write("viking://context/session.md", "session content")
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ...constant import WORKING_DIR

PROTOCOL_PREFIX = "viking://"

DEFAULT_MAPPINGS: Dict[str, str] = {
    "memory": "MEMORY.md",
    "memory/daily": "memory/{date}.md",
    "skills": "active_skills/",
    "context": "sessions/{session_id}/context.md",
    "resources": "resources/",
    "knowledge": "knowledge_base/",
}


class VirtualPathResolver:
    """虚拟路径解析器

    将 viking:// 路径解析为物理路径和实际资源
    """

    def __init__(
        self,
        base_dir: Optional[str] = None,
        mappings: Optional[Dict[str, str]] = None
    ):
        self.base_dir = Path(base_dir) if base_dir else Path(WORKING_DIR)
        self.mappings = mappings or DEFAULT_MAPPINGS.copy()
        self._context_cache: Dict[str, str] = {}

    def resolve(self, vfs_path: str) -> ResolvedPath:
        """解析虚拟路径为物理路径

        Args:
            vfs_path: viking:// 格式的虚拟路径

        Returns:
            ResolvedPath 对象，包含物理路径和元数据
        """
        if not vfs_path.startswith(PROTOCOL_PREFIX):
            raise ValueError(f"Invalid viking path: {vfs_path}")

        path = vfs_path[len(PROTOCOL_PREFIX):].strip("/")
        parts = path.split("/") if path else []

        if not parts:
            return ResolvedPath(
                vfs_path=vfs_path,
                physical_path=None,
                resource_type="directory",
                exists=False
            )

        resource_type = self._determine_resource_type(parts)
        physical_path = self._resolve_physical_path(parts)

        return ResolvedPath(
            vfs_path=vfs_path,
            physical_path=physical_path,
            resource_type=resource_type,
            exists=physical_path.exists() if physical_path else False
        )

    def _determine_resource_type(self, parts: List[str]) -> str:
        """确定资源类型"""
        if parts[0] == "memory":
            return "memory"
        elif parts[0] == "skills":
            return "skill"
        elif parts[0] == "context":
            return "context"
        elif parts[0] == "resources":
            return "resource"
        elif parts[0] == "knowledge":
            return "knowledge"
        return "unknown"

    def _resolve_physical_path(self, parts: List[str]) -> Optional[Path]:
        """解析物理路径"""
        if not parts:
            return None

        key = parts[0]
        if key not in self.mappings:
            return self.base_dir / key

        template = self.mappings[key]

        try:
            resolved = template.format(
                date=datetime.now().strftime("%Y-%m-%d"),
                session_id=self._context_cache.get("session_id", "default"),
            )
            suffix = "/".join(parts[1:]) if len(parts) > 1 else ""
            if suffix:
                return self.base_dir / resolved / suffix
            return self.base_dir / resolved
        except KeyError:
            return self.base_dir / key


@dataclass
class ResolvedPath:
    """解析后的路径信息"""
    vfs_path: str
    physical_path: Optional[Path]
    resource_type: str
    exists: bool


@dataclass
class VikingResource:
    """Viking 资源对象"""
    path: str
    content: Optional[str]
    metadata: Dict[str, Any]
    resource_type: str
    size: int = 0
    modified: Optional[datetime] = None


class VikingProtocolAdapter:
    """Viking 协议适配器

    提供统一的虚拟文件系统操作接口，灵感来自 OpenViking 的文件系统范式。
    支持按需加载、增量更新、智能缓存。
    """

    def __init__(
        self,
        base_dir: Optional[str] = None,
        max_cache_size: int = 100,
        enable_lazy_load: bool = True
    ):
        self.base_dir = Path(base_dir) if base_dir else Path(WORKING_DIR)
        self.resolver = VirtualPathResolver(base_dir=str(self.base_dir))
        self.enable_lazy_load = enable_lazy_load
        self.max_cache_size = max_cache_size

        self._read_cache: Dict[str, VikingResource] = {}
        self._write_buffer: Dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def read(self, vfs_path: str) -> Optional[str]:
        """读取虚拟路径内容

        Args:
            vfs_path: viking:// 格式的虚拟路径

        Returns:
            文件内容，如果不存在返回 None
        """
        async with self._lock:
            cached = self._read_cache.get(vfs_path)
            if cached and cached.content:
                return cached.content

            resolved = self.resolver.resolve(vfs_path)
            if not resolved.physical_path or not resolved.exists:
                return None

            try:
                content = resolved.physical_path.read_text(encoding="utf-8")

                self._read_cache[vfs_path] = VikingResource(
                    path=vfs_path,
                    content=content,
                    metadata={"size": len(content)},
                    resource_type=resolved.resource_type,
                    size=len(content)
                )
                self._trim_cache()

                return content
            except Exception:
                return None

    async def write(self, vfs_path: str, content: str) -> bool:
        """写入虚拟路径内容

        Args:
            vfs_path: viking:// 格式的虚拟路径
            content: 要写入的内容

        Returns:
            是否写入成功
        """
        async with self._lock:
            resolved = self.resolver.resolve(vfs_path)
            if not resolved.physical_path:
                return False

            try:
                resolved.physical_path.parent.mkdir(parents=True, exist_ok=True)
                resolved.physical_path.write_text(content, encoding="utf-8")

                self._read_cache[vfs_path] = VikingResource(
                    path=vfs_path,
                    content=content,
                    metadata={"dirty": False},
                    resource_type=resolved.resource_type,
                    size=len(content)
                )

                return True
            except Exception:
                return False

    async def list(self, vfs_dir: str) -> List[VikingResource]:
        """列出虚拟目录内容

        Args:
            vfs_dir: viking:// 格式的虚拟目录路径

        Returns:
            资源列表
        """
        async with self._lock:
            resolved = self.resolver.resolve(vfs_dir)
            if not resolved.physical_path or not resolved.exists:
                return []

            try:
                resources = []
                for item in resolved.physical_path.iterdir():
                    item_vfs = f"{PROTOCOL_PREFIX}{vfs_dir.strip('/')}/{item.name}"

                    is_dir = item.is_dir()
                    content = None
                    if is_dir:
                        content = "[DIR]"
                    elif self.enable_lazy_load and item.stat().st_size < 1024 * 10:
                        content = item.read_text(encoding="utf-8")[:500]

                    resources.append(VikingResource(
                        path=item_vfs,
                        content=content,
                        metadata={"is_dir": is_dir},
                        resource_type=resolved.resource_type,
                        size=item.stat().st_size if item.is_file() else 0,
                        modified=datetime.fromtimestamp(item.stat().st_mtime)
                    ))

                return resources
            except Exception:
                return []

    async def exists(self, vfs_path: str) -> bool:
        """检查虚拟路径是否存在"""
        resolved = self.resolver.resolve(vfs_path)
        return resolved.exists if resolved.physical_path else False

    async def delete(self, vfs_path: str) -> bool:
        """删除虚拟路径资源"""
        async with self._lock:
            resolved = self.resolver.resolve(vfs_path)
            if not resolved.physical_path or not resolved.exists:
                return False

            try:
                if resolved.physical_path.is_file():
                    resolved.physical_path.unlink()
                elif resolved.physical_path.is_dir():
                    import shutil
                    shutil.rmtree(resolved.physical_path)

                self._read_cache.pop(vfs_path, None)
                return True
            except Exception:
                return False

    def set_context(self, session_id: str, **kwargs):
        """设置上下文信息，用于路径替换"""
        self.resolver._context_cache["session_id"] = session_id
        for key, value in kwargs.items():
            self.resolver._context_cache[key] = value

    def _trim_cache(self):
        """修剪缓存以保持大小"""
        if len(self._read_cache) > self.max_cache_size:
            oldest_keys = list(self._read_cache.keys())[:len(self._read_cache) - self.max_cache_size]
            for key in oldest_keys:
                self._read_cache.pop(key, None)

    async def flush(self):
        """刷新写缓冲区"""
        async with self._lock:
            for path, content in self._write_buffer.items():
                await self.write(path, content)
            self._write_buffer.clear()

    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return {
            "cache_size": len(self._read_cache),
            "buffer_size": len(self._write_buffer),
            "base_dir": str(self.base_dir),
            "mappings": list(self.resolver.mappings.keys()),
            "enable_lazy_load": self.enable_lazy_load
        }


class ContextIndex:
    """上下文索引 - 用于智能上下文管理

    类似于 OpenViking 的索引机制，维护上下文的元数据索引
    以支持快速检索和增量加载
    """

    def __init__(self):
        self._index: Dict[str, ContextEntry] = {}
        self._lock = asyncio.Lock()

    async def add(self, vfs_path: str, entry: ContextEntry):
        """添加索引条目"""
        async with self._lock:
            self._index[vfs_path] = entry

    async def get(self, vfs_path: str) -> Optional[ContextEntry]:
        """获取索引条目"""
        async with self._lock:
            return self._index.get(vfs_path)

    async def search(self, query: str, filters: Optional[Dict] = None) -> List[ContextEntry]:
        """搜索索引条目"""
        async with self._lock:
            results = []
            for entry in self._index.values():
                if query.lower() in entry.summary.lower():
                    if filters:
                        if entry.resource_type == filters.get("type"):
                            results.append(entry)
                    else:
                        results.append(entry)
            return results

    async def remove(self, vfs_path: str):
        """移除索引条目"""
        async with self._lock:
            self._index.pop(vfs_path, None)

    async def list_by_type(self, resource_type: str) -> List[ContextEntry]:
        """按类型列出索引"""
        async with self._lock:
            return [e for e in self._index.values() if e.resource_type == resource_type]

    def clear(self):
        """清空索引"""
        self._index.clear()


@dataclass
class ContextEntry:
    """上下文索引条目"""
    path: str
    summary: str
    resource_type: str
    importance: float = 0.5
    last_accessed: Optional[datetime] = None
    access_count: int = 0
    tokens_estimate: int = 0


from dataclasses import dataclass