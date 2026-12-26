# -*- coding: utf-8 -*-
"""VariablePool —— DAG 节点间变量传递池（对齐 Astron VariablePool）。

设计目标：
  - 全局变量池：节点间数据传递的核心机制
  - 作用域：global（全局）+ node-local（节点局部）
  - 变量引用解析：支持 {{node_id.field}} 语法从节点结果中取值
  - 线程安全：asyncio 场景下安全读写
  - 快照/回滚：支持检查点恢复（配合 DAG 断点续跑）
"""
from __future__ import annotations

import copy
import re
import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class Scope(str, Enum):
    """变量作用域。"""

    GLOBAL = "global"
    NODE = "node"


@dataclass
class VariableReference:
    """变量引用 —— 解析 {{node_id.field.subfield}} 或 {{global_var}} 语法。

    Attributes:
        raw: 原始引用字符串，如 ``{{search.docs}}`` 或 ``{{model}}``。
    """

    raw: str

    def __post_init__(self) -> None:
        # 提取 {{...}} 内部内容
        m = re.match(r"^\{\{(.+?)\}\}$", self.raw.strip())
        if not m:
            raise ValueError(f"无效变量引用格式: {self.raw!r}，期望 {{{{key.path}}}}")
        self.path: str = m.group(1).strip()

    @property
    def parts(self) -> List[str]:
        """解析路径为各段，如 ``search.output.score`` -> ["search", "output", "score"]。"""
        return self.path.split(".")

    def is_node_reference(self) -> bool:
        """判断是否为节点结果引用（多段路径，第一段为 node_id）。"""
        return len(self.parts) > 1

    def is_global_reference(self) -> bool:
        """判断是否为全局变量引用（单段路径）。"""
        return len(self.parts) == 1


_SENTINEL = object()


class VariablePool:
    """DAG 节点间变量传递池。

    用法::

        pool = VariablePool()
        pool.set("query", "What is RSI?")
        pool.set_node_result("search", {"docs": ["d1"], "count": 1})
        ref = VariableReference("{{search.docs}}")
        assert pool.resolve(ref) == ["d1"]
    """

    def __init__(self) -> None:
        self._global: Dict[str, Any] = {}
        self._node_local: Dict[str, Dict[str, Any]] = {}  # node_id -> {key: value}
        self._node_results: Dict[str, Any] = {}  # node_id -> result
        self._snapshots: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()

    # ---- 全局作用域 CRUD -----------------------------------------------

    def set(
        self,
        key: str,
        value: Any,
        *,
        scope: Scope = Scope.GLOBAL,
        node_id: Optional[str] = None,
    ) -> None:
        """设置变量值。

        Args:
            key: 变量名。
            value: 变量值。
            scope: 作用域（GLOBAL 或 NODE）。
            node_id: 节点局部作用域时必须指定。
        """
        with self._lock:
            if scope == Scope.GLOBAL:
                self._global[key] = value
            elif scope == Scope.NODE:
                if node_id is None:
                    raise ValueError("NODE 作用域必须指定 node_id")
                self._node_local.setdefault(node_id, {})[key] = value

    def get(
        self,
        key: str,
        *,
        scope: Scope = Scope.GLOBAL,
        node_id: Optional[str] = None,
        default: Any = _SENTINEL,
    ) -> Any:
        """获取变量值。

        Args:
            key: 变量名。
            scope: 作用域。
            node_id: 节点局部作用域时必须指定。
            default: 缺省值（不提供则 KeyError）。

        Returns:
            变量值。

        Raises:
            KeyError: 变量不存在且未提供 default。
        """
        with self._lock:
            if scope == Scope.GLOBAL:
                if key in self._global:
                    return self._global[key]
            elif scope == Scope.NODE:
                if node_id is None:
                    raise ValueError("NODE 作用域必须指定 node_id")
                local = self._node_local.get(node_id, {})
                if key in local:
                    return local[key]
            if default is not _SENTINEL:
                return default
            raise KeyError(f"变量不存在: {key!r} (scope={scope.value})")

    def delete(
        self,
        key: str,
        *,
        scope: Scope = Scope.GLOBAL,
        node_id: Optional[str] = None,
    ) -> None:
        """删除变量。"""
        with self._lock:
            if scope == Scope.GLOBAL:
                self._global.pop(key, None)
            elif scope == Scope.NODE:
                if node_id is None:
                    raise ValueError("NODE 作用域必须指定 node_id")
                local = self._node_local.get(node_id, {})
                local.pop(key, None)

    def list_keys(
        self,
        *,
        scope: Scope = Scope.GLOBAL,
        node_id: Optional[str] = None,
    ) -> List[str]:
        """列出指定作用域的所有 key。"""
        with self._lock:
            if scope == Scope.GLOBAL:
                return list(self._global.keys())
            elif scope == Scope.NODE:
                if node_id is None:
                    raise ValueError("NODE 作用域必须指定 node_id")
                return list(self._node_local.get(node_id, {}).keys())
            return []

    # ---- 节点结果 -------------------------------------------------------

    def set_node_result(self, node_id: str, result: Any) -> None:
        """设置节点执行结果（用于变量引用解析）。"""
        with self._lock:
            self._node_results[node_id] = result

    def get_node_result(self, node_id: str) -> Any:
        """获取节点执行结果。"""
        with self._lock:
            if node_id not in self._node_results:
                raise KeyError(f"节点结果不存在: {node_id!r}")
            return self._node_results[node_id]

    # ---- 变量引用解析 ---------------------------------------------------

    def resolve(self, ref: VariableReference) -> Any:
        """解析单个变量引用。

        Args:
            ref: VariableReference 实例。

        Returns:
            解析后的值。

        Raises:
            KeyError: 引用的节点或变量不存在。
        """
        parts = ref.parts
        with self._lock:
            if ref.is_node_reference():
                # 第一段为 node_id
                node_id = parts[0]
                if node_id not in self._node_results:
                    # 也可能是全局变量的点路径（如 config.model.name）
                    if node_id in self._global:
                        value = self._global[node_id]
                        return _traverse_path(value, parts[1:])
                    raise KeyError(f"节点结果不存在: {node_id!r}")
                value = self._node_results[node_id]
                return _traverse_path(value, parts[1:])
            else:
                # 全局变量
                key = parts[0]
                if key not in self._global:
                    raise KeyError(f"全局变量不存在: {key!r}")
                return self._global[key]

    def resolve_string(self, template: str) -> str:
        """解析字符串模板中的所有 {{...}} 引用。

        Args:
            template: 含 ``{{ref}}`` 占位符的字符串。

        Returns:
            替换后的字符串。
        """
        def _replacer(m: re.Match) -> str:
            ref = VariableReference(m.group(0))
            return str(self.resolve(ref))

        return re.sub(r"\{\{.+?\}\}", _replacer, template)

    # ---- 快照 / 回滚 ---------------------------------------------------

    def snapshot(self) -> str:
        """创建快照，返回快照 ID。

        Returns:
            快照 ID（可用于 rollback）。
        """
        snap_id = uuid.uuid4().hex[:12]
        with self._lock:
            self._snapshots[snap_id] = {
                "global": copy.deepcopy(self._global),
                "node_local": copy.deepcopy(self._node_local),
                "node_results": copy.deepcopy(self._node_results),
            }
        return snap_id

    def rollback(self, snapshot_id: str) -> None:
        """回滚到指定快照。

        Args:
            snapshot_id: snapshot() 返回的快照 ID。

        Raises:
            KeyError: 快照不存在。
        """
        with self._lock:
            if snapshot_id not in self._snapshots:
                raise KeyError(f"快照不存在: {snapshot_id!r}")
            snap = self._snapshots[snapshot_id]
            self._global = copy.deepcopy(snap["global"])
            self._node_local = copy.deepcopy(snap["node_local"])
            self._node_results = copy.deepcopy(snap["node_results"])


# ---- 内部辅助 -----------------------------------------------------------

def _traverse_path(value: Any, path_parts: List[str]) -> Any:
    """沿路径逐层取值，支持 dict 和 object 属性。"""
    current = value
    for part in path_parts:
        if isinstance(current, dict):
            if part not in current:
                raise KeyError(f"路径不存在: {part!r} in {list(current.keys())}")
            current = current[part]
        else:
            if not hasattr(current, part):
                raise KeyError(f"属性不存在: {part!r} on {type(current).__name__}")
            current = getattr(current, part)
    return current