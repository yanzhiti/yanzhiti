# -*- coding: utf-8 -*-
"""代码本体层（P2）。

把源码从「文件路径」升级为「符号 + 调用方 + 证据」的可查询结构，
让提议阶段基于证据而不是猜。设计依据：
- EvoOntology：每条本体条目必须锚定在探测证据上（Evidence 消融掉 8.7 点）；
- Palantir：建模现实世界的语义概念，不做源列的 1:1 搬运。

本模块只做只读索引，不改任何源码。消费者是 _collect_source_context
（每轮 evolve prompt 都会调用），因此不是无消费者的死代码。
"""
from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

MAX_SYMBOLS = 400
MAX_EVIDENCE_LINES = 8
# 单行内所有「标识符(」出现位置；一次扫描建索引，避免逐符号全仓正则扫描
_CALL_RE = re.compile(r"\b([A-Za-z_]\w*)\s*\(")


@dataclass
class SymbolInfo:
    name: str
    file: str
    line: int
    kind: str  # class / function / method
    callers: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)

    def is_dead(self) -> bool:
        """定义在源码里、但全仓无调用方（排除定义处与测试）。"""
        return not self.callers


class CodeOntology:
    """轻量代码本体：AST 抽符号，正则抽调用方，落点为证据。"""

    def __init__(self, repo_root: str = "", scan_paths: Iterable[str] | None = None) -> None:
        if not repo_root:
            repo_root = os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)
            )))
        self.repo_root = repo_root
        self.scan_paths = list(scan_paths or [
            "auto_evolve/engine",
            "src",
        ])
        self._symbols: dict[str, list[SymbolInfo]] = {}
        # 一次扫描建立「符号 → 调用点」倒排索引，避免对每个符号重扫全仓（O(符号×文件) 爆炸）
        self._call_index: dict[str, list[str]] = {}
        self._built = False

    def build(self) -> "CodeOntology":
        if self._built:
            return self
        definitions: list[SymbolInfo] = []
        call_index: dict[str, list[str]] = {}
        for rel_dir in self.scan_paths:
            full_dir = os.path.join(self.repo_root, rel_dir)
            if not os.path.isdir(full_dir):
                continue
            for root, dirs, files in os.walk(full_dir):
                dirs[:] = [d for d in dirs if d not in {
                    "__pycache__", "data", "genomes", ".git", "node_modules"
                }]
                for fname in files:
                    if not fname.endswith(".py"):
                        continue
                    full = os.path.join(root, fname)
                    rel = os.path.relpath(full, self.repo_root).replace("\\", "/")
                    try:
                        with open(full, encoding="utf-8", errors="replace") as fh:
                            source = fh.read()
                    except OSError:
                        continue
                    try:
                        tree = ast.parse(source, filename=rel)
                    except (SyntaxError, ValueError):
                        tree = None
                    if tree is not None:
                        definitions.extend(self._parse_tree(tree, rel))
                    # 一次线性扫描建倒排索引；跳过测试文件与定义行
                    if "/tests/" in rel or fname.startswith("test_"):
                        continue
                    for idx, line in enumerate(source.splitlines(), 1):
                        stripped = line.lstrip()
                        if stripped.startswith(("def ", "async def ", "class ")):
                            continue
                        for token in _CALL_RE.findall(line):
                            places = call_index.setdefault(token, [])
                            if len(places) < 8:
                                places.append(f"{rel}:{idx}")
        self._call_index = call_index
        for info in definitions:
            needle = info.name.split(".")[-1] if "." in info.name else info.name
            info.callers = self._find_callers(needle, info.file, info.line)
            info.evidence = [
                f"定义 {info.file}:{info.line}",
                *(f"调用 {c}" for c in info.callers[:3]),
            ]
            bucket = self._symbols.setdefault(info.name, [])
            if len(bucket) < 3:
                bucket.append(info)
        self._built = True
        return self

    @staticmethod
    def _parse_tree(tree: ast.AST, rel: str) -> list[SymbolInfo]:
        out: list[SymbolInfo] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append(SymbolInfo(node.name, rel, node.lineno, "function"))
            elif isinstance(node, ast.ClassDef):
                out.append(SymbolInfo(node.name, rel, node.lineno, "class"))
        return out[:MAX_SYMBOLS]

    def _find_callers(self, name: str, def_file: str, def_line: int) -> list[str]:
        """从倒排索引取调用点；O(1) 查找，不再对每个符号重扫全仓。"""
        if len(name) < 4:
            return []
        found: list[str] = []
        for place in self._call_index.get(name, ()):
            path, _, line_no = place.rpartition(":")
            if path == def_file and line_no == str(def_line):
                continue
            # 与旧行为一致：定义文件整体不算生产调用方（避免自调用误判）
            if path == def_file:
                continue
            found.append(place)
            if len(found) >= 3:
                break
        return found

    def query(self, terms: Iterable[str], limit: int = 5) -> list[SymbolInfo]:
        """按名称相关性查询符号，带证据。"""
        self.build()
        wanted: list[str] = []
        for t in terms:
            s = str(t).strip().lower()
            if len(s) >= 4:
                wanted.append(s)
            # 点号形式（Class.method）拆段：不然整串子串匹配会让
            # Error/retry/policy 这类短名排在真正的 classify_error 前面。
            for part in re.split(r"[.\s:]+", s):
                if len(part) >= 4 and part not in wanted:
                    wanted.append(part)
        if not wanted:
            return []
        # 同一符号可能被多个查询词命中：必须保留**最佳**排名，
        # 不能让先出现的弱匹配（整串子串）占坑后把精确匹配去重掉。
        best: dict[tuple[str, str, int], tuple[tuple[int, int, str], SymbolInfo]] = {}
        for term in wanted:
            for name, infos in self._symbols.items():
                n = name.lower()
                if len(n) < 4 and n != term:
                    continue
                if n == term:
                    rank = (0, -len(n), name)          # 精确段名最优
                elif term in n:
                    rank = (1, -len(n), name)          # 名称包含查询词
                elif n in term:
                    rank = (2, -len(n), name)          # 短名只是查询串的子串，最弱
                else:
                    continue
                for info in infos:
                    key = (info.name, info.file, info.line)
                    prev = best.get(key)
                    if prev is None or rank < prev[0]:
                        best[key] = (rank, info)
        scored = sorted(best.values(), key=lambda pair: (pair[0], pair[1].name))
        return [info for _, info in scored[:limit]]

    def format_for_prompt(self, terms: Iterable[str]) -> str:
        """渲染成 prompt 区块；无证据时返回空串。"""
        infos = self.query(terms)
        if not infos:
            return ""
        lines: list[str] = []
        for info in infos[:MAX_EVIDENCE_LINES]:
            status = "无生产调用方（疑似死代码）" if info.is_dead() else \
                     f"生产调用方 {len(info.callers)} 处"
            lines.append(
                f"- {info.kind} {info.name} @ {info.file}:{info.line}：{status}；"
                + "；".join(info.evidence[:2])
            )
        return "\n".join(lines)

    def stats(self) -> dict[str, Any]:
        self.build()
        total = sum(len(v) for v in self._symbols.values())
        dead = sum(
            1 for infos in self._symbols.values() for i in infos if i.is_dead()
        )
        return {"symbols": total, "dead_candidates": dead, "roots": self.scan_paths}


_ONTOLOGY: CodeOntology | None = None


def get_code_ontology() -> CodeOntology:
    """进程内共享本体索引（扫描一次，多轮复用）。"""
    global _ONTOLOGY
    if _ONTOLOGY is None:
        _ONTOLOGY = CodeOntology()
    return _ONTOLOGY
