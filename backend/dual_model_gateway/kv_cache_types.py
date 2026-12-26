"""
KV缓存数据类型定义

独立模块，避免kv_cache_manager和tiered_memory_manager之间的循环导入。
"""

import base64
import time
from dataclasses import dataclass, field


@dataclass
class KVCacheEntry:
    """KV缓存条目

    Attributes:
        session_id: 会话ID，用于隔离不同对话
        model_name: 模型名称，标识KV缓存对应的模型
        token_count: 该KV缓存对应的token数量
        data: KV缓存的二进制数据
        created_at: 创建时间戳
        last_accessed_at: 最后访问时间戳
        access_count: 访问次数
    """
    session_id: str
    model_name: str
    token_count: int
    data: bytes
    created_at: float = field(default_factory=time.time)
    last_accessed_at: float = field(default_factory=time.time)
    access_count: int = 0

    @property
    def size_bytes(self) -> int:
        """数据大小(字节)"""
        return len(self.data)

    def touch(self):
        """更新访问时间与计数"""
        self.last_accessed_at = time.time()
        self.access_count += 1

    def is_expired(self, ttl_seconds: float) -> bool:
        """是否已过期"""
        return (time.time() - self.created_at) > ttl_seconds

    def to_dict(self) -> dict:
        """序列化为字典（data用base64编码）"""
        return {
            "session_id": self.session_id,
            "model_name": self.model_name,
            "token_count": self.token_count,
            "data": base64.b64encode(self.data).decode("ascii"),
            "created_at": self.created_at,
            "last_accessed_at": self.last_accessed_at,
            "access_count": self.access_count,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "KVCacheEntry":
        """从字典反序列化"""
        return cls(
            session_id=d["session_id"],
            model_name=d["model_name"],
            token_count=d["token_count"],
            data=base64.b64decode(d["data"]),
            created_at=d.get("created_at", time.time()),
            last_accessed_at=d.get("last_accessed_at", time.time()),
            access_count=d.get("access_count", 0),
        )