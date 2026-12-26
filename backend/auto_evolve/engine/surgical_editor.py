# -*- coding: utf-8 -*-
"""外科式编辑器（Surgical Editor）—— 精准定位 + 最小上下文修改。

当前 modify_source_diff 的致命问题：
1. 传整个文件给 LLM（2900+ 行的 rsi_loop.py → 4B 模型无法理解）
2. LLM 需要生成完整文件或大段 diff → 幻觉率 99%
3. 白名单只防路径幻觉，不防内容幻觉

外科式编辑器解决方案：
1. 根据"弱点描述"（如"JsonlStore 空输入处理异常"），用 AST 定位目标函数/类
2. 只提取目标函数及其直接依赖（调用链 1 跳）的代码片段（通常 < 50 行）
3. LLM 只需修改这个小片段 → 幻觉率大幅降低
4. 修改后用 AST 合并回原文件，保持其余代码不变

使用方法::

    from auto_evolve.engine.surgical_editor import SurgicalEditor

    editor = SurgicalEditor(project_root="/path/to/project")
    snippet = editor.extract(
        file_path="auto_evolve/engine/store.py",
        target_symbol="JsonlStore.append",
        context_lines=5,
    )
    # snippet 包含 JsonlStore.append 方法 + 上下文行
    # LLM 只需返回修改后的方法体
    new_code = editor.apply_patch(
        file_path="auto_evolve/engine/store.py",
        target_symbol="JsonlStore.append",
        new_body="    def append(self, record):\n        ...",
    )
"""
from __future__ import annotations

import ast
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.surgical_editor")


@dataclass
class CodeSnippet:
    """从源文件中提取的代码片段。"""

    file_path: str
    symbol_name: str          # 目标符号名（如 "JsonlStore.append"）
    start_line: int           # 片段起始行（1-based）
    end_line: int             # 片段结束行（1-based）
    code: str                 # 片段代码内容
    context_before: str = ""  # 前置上下文（import 等）
    context_after: str = ""   # 后置上下文
    dependencies: list[str] = field(default_factory=list)  # 依赖的其他符号

    def to_prompt(self) -> str:
        """转换为 LLM prompt 格式。"""
        parts = [
            f"# 文件: {self.file_path}",
            f"# 目标: {self.symbol_name} (行 {self.start_line}-{self.end_line})",
        ]
        if self.context_before:
            parts.append(f"# 前置上下文:\n{self.context_before}")
        parts.append(f"# 待修改代码:\n{self.code}")
        if self.dependencies:
            parts.append(f"# 依赖符号: {', '.join(self.dependencies)}")
        return "\n".join(parts)


class SurgicalEditor:
    """外科式编辑器——精准提取、最小修改、安全合并。

    通过 AST 分析精确定位目标符号，只提取相关代码片段，
    大幅降低 LLM 需要理解的代码量（从 2900 行 → 20 行）。
    """

    def __init__(self, project_root: str = ".") -> None:
        self.project_root = Path(project_root)

    def extract(
        self,
        file_path: str,
        target_symbol: str,
        context_lines: int = 5,
    ) -> Optional[CodeSnippet]:
        """从源文件中提取目标符号的代码片段。

        Args:
            file_path: 相对于项目根的文件路径
            target_symbol: 符号路径（如 "JsonlStore.append" 或 "JsonlStore"）
            context_lines: 上下文行数

        Returns:
            CodeSnippet 或 None（找不到符号时）
        """
        full_path = self.project_root / file_path
        if not full_path.exists():
            logger.warning("文件不存在: %s", full_path)
            return None

        try:
            source = full_path.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning("读取文件失败: %s: %s", full_path, exc)
            return None

        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            logger.warning("语法错误: %s: %s", full_path, exc)
            return None

        # 解析符号路径
        parts = target_symbol.split(".")
        target_name = parts[-1]
        parent_name = parts[0] if len(parts) > 1 else None

        # 查找目标节点
        target_node = self._find_symbol(tree, target_name, parent_name)
        if target_node is None:
            logger.warning("找不到符号: %s in %s", target_symbol, file_path)
            return None

        # 提取代码片段
        start_line = max(1, target_node.lineno - context_lines)
        end_line = target_node.end_lineno + context_lines if hasattr(target_node, "end_lineno") else target_node.lineno + 50

        lines = source.split("\n")
        snippet_code = "\n".join(lines[start_line - 1:end_line])

        # 提取上下文（import 语句）
        context_before = self._extract_imports(tree, source)

        # 提取依赖（调用的函数/方法）
        dependencies = self._extract_dependencies(target_node)

        return CodeSnippet(
            file_path=file_path,
            symbol_name=target_symbol,
            start_line=start_line,
            end_line=end_line,
            code=snippet_code,
            context_before=context_before,
            dependencies=dependencies,
        )

    def apply_patch(
        self,
        file_path: str,
        target_symbol: str,
        new_body: str,
    ) -> dict[str, Any]:
        """将修改后的代码片段合并回原文件。

        Args:
            file_path: 文件路径
            target_symbol: 目标符号
            new_body: LLM 返回的修改后代码

        Returns:
            {"success": bool, "file_path": str, "changed_lines": int, "error": str}
        """
        full_path = self.project_root / file_path
        if not full_path.exists():
            return {"success": False, "error": f"文件不存在: {file_path}"}

        try:
            source = full_path.read_text(encoding="utf-8")
        except Exception as exc:
            return {"success": False, "error": str(exc)}

        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            return {"success": False, "error": f"原文件语法错误: {exc}"}

        # 验证新代码语法
        try:
            ast.parse(new_body)
        except SyntaxError as exc:
            return {"success": False, "error": f"新代码语法错误: {exc}"}

        # 查找目标节点
        parts = target_symbol.split(".")
        target_name = parts[-1]
        parent_name = parts[0] if len(parts) > 1 else None
        target_node = self._find_symbol(tree, target_name, parent_name)

        if target_node is None:
            return {"success": False, "error": f"找不到符号: {target_symbol}"}

        # 替换目标行的代码
        lines = source.split("\n")
        start_idx = target_node.lineno - 1  # 0-based
        end_idx = target_node.end_lineno if hasattr(target_node, "end_lineno") else target_node.lineno

        new_lines = new_body.strip().split("\n")
        old_count = end_idx - start_idx
        new_count = len(new_lines)

        # 执行替换
        result_lines = lines[:start_idx] + new_lines + lines[end_idx:]
        new_source = "\n".join(result_lines)

        # 验证合并后的语法
        try:
            ast.parse(new_source)
        except SyntaxError as exc:
            return {"success": False, "error": f"合并后语法错误: {exc}"}

        # 写回文件
        try:
            full_path.write_text(new_source, encoding="utf-8")
        except Exception as exc:
            return {"success": False, "error": f"写入失败: {exc}"}

        logger.info(
            "外科式修改完成: %s::%s (%d 行 → %d 行)",
            file_path, target_symbol, old_count, new_count,
        )

        return {
            "success": True,
            "file_path": file_path,
            "symbol": target_symbol,
            "changed_lines": new_count - old_count,
            "old_lines": old_count,
            "new_lines": new_count,
        }

    def list_symbols(self, file_path: str) -> list[dict[str, Any]]:
        """列出文件中所有可修改的符号。

        Returns:
            符号列表，每个包含 name, type, line, end_line
        """
        full_path = self.project_root / file_path
        if not full_path.exists():
            return []

        try:
            source = full_path.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except Exception:
            return []

        symbols: list[dict[str, Any]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # 找到所属类
                parent = self._find_parent_class(tree, node)
                full_name = f"{parent}.{node.name}" if parent else node.name
                symbols.append({
                    "name": full_name,
                    "simple_name": node.name,
                    "type": "method" if parent else "function",
                    "line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                    "lines": getattr(node, "end_lineno", node.lineno) - node.lineno + 1,
                })
            elif isinstance(node, ast.ClassDef):
                symbols.append({
                    "name": node.name,
                    "simple_name": node.name,
                    "type": "class",
                    "line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                    "lines": getattr(node, "end_lineno", node.lineno) - node.lineno + 1,
                })

        return sorted(symbols, key=lambda s: s["line"])

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _find_symbol(
        self,
        tree: ast.AST,
        target_name: str,
        parent_name: Optional[str] = None,
    ) -> Optional[ast.AST]:
        """在 AST 中查找目标符号。"""
        if parent_name:
            # 先找父类
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef) and node.name == parent_name:
                    # 在类中找方法
                    for child in ast.walk(node):
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            if child.name == target_name:
                                return child
        else:
            # 直接找顶层函数或类
            for node in ast.iter_child_nodes(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if node.name == target_name:
                        return node
        return None

    def _find_parent_class(self, tree: ast.AST, target: ast.AST) -> Optional[str]:
        """找到目标节点的父类名。"""
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for child in ast.walk(node):
                    if child is target:
                        return node.name
        return None

    def _extract_imports(self, tree: ast.AST, source: str) -> str:
        """提取文件顶部的 import 语句。"""
        lines = source.split("\n")
        import_lines: list[str] = []
        for node in ast.iter_child_nodes(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                start = node.lineno - 1
                end = getattr(node, "end_lineno", node.lineno)
                import_lines.extend(lines[start:end])
        return "\n".join(import_lines[:20])  # 最多 20 行 import

    def _extract_dependencies(self, node: ast.AST) -> list[str]:
        """提取节点中调用的其他函数/方法名。"""
        deps: set[str] = set()
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                if isinstance(child.func, ast.Attribute):
                    deps.add(child.func.attr)
                elif isinstance(child.func, ast.Name):
                    deps.add(child.func.id)
        # 过滤内置函数
        builtins = {"print", "len", "str", "int", "float", "dict", "list",
                     "set", "tuple", "range", "isinstance", "hasattr",
                     "getattr", "setattr", "sorted", "enumerate", "zip",
                     "map", "filter", "open", "max", "min", "sum", "any", "all"}
        return sorted(deps - builtins)
