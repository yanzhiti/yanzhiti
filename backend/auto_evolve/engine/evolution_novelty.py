# -*- coding: utf-8 -*-
"""语义新颖性评估器（EvolutionNovelty）——创新引擎的"探索压力"来源。

根因：当前去退化检测用**文本相似度**（gen_42~47 连续 100%），但文本相似 ≠ 语义相同——
换个变量名就绕过了；文本不同 ≠ 语义新颖——加个空行也算"新"。系统既挡不住真重复，
也认不出真创新。

本模块实现 **AST 级语义新颖性**，作为 12 门验证之后的**第 13 门**：

  1. 结构签名（AST node type histogram）：变更区域的 AST 节点类型分布向量，
     余弦相似度对比程序数据库中所有历史种子——结构不同才是真不同。
  2. 能力签名（新增符号检测）：变更引入的新函数名/新类名/新 import，
     与代码库已有符号对比——引入代码库从未有过的新能力才是真创新。
  3. 行为签名（调用图变化）：变更是否引入了新的函数间调用模式。

新颖性分数 = 结构新颖性 × 0.4 + 能力新颖性 × 0.4 + 行为新颖性 × 0.2

选择压力合成（与 fitness 联合）：
  adoption_score = fitness_score × 0.6 + novelty_score × 0.4
  只有 fitness 高 **且** novelty 高的进化才进入创新名人堂（MAP-Elites）。
  fitness 高但 novelty 低 → 普通修 bug，进普通存档。
  novelty 高但 fitness 低 → 有趣但无用，记录但不采纳。
  两者都高 → 真创新，进入名人堂 + 优先采样。

设计原则：
  - AST 解析失败返回中性新颖性 0.5，不阻断进化；
  - 对比基准从程序数据库读取（单例），空数据库时返回高新颖性（首次=最新）；
  - 快速：只解析变更区域（old_text→new_text 的 diff），不解析整个文件。
"""
from __future__ import annotations

import ast
import logging
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.evolution_novelty")


# ============================================================
# 数据结构
# ============================================================

@dataclass
class NoveltyReport:
    """语义新颖性评估报告。"""
    structural_novelty: float = 0.5      # AST 结构新颖性 [0,1]
    capability_novelty: float = 0.5      # 新增能力新颖性 [0,1]
    behavioral_novelty: float = 0.5      # 调用模式新颖性 [0,1]
    new_symbols: list[str] = field(default_factory=list)   # 引入的新符号名
    new_imports: list[str] = field(default_factory=list)   # 引入的新 import
    compared_against: int = 0            # 对比的历史种子数
    is_novel: bool = False               # 综合判定：是否为语义新颖

    def novelty_score(self) -> float:
        """合成单一新颖性分数 [0,1]。"""
        return (
            0.4 * self.structural_novelty
            + 0.4 * self.capability_novelty
            + 0.2 * self.behavioral_novelty
        )


# ============================================================
# AST 签名提取
# ============================================================

def extract_ast_signature(code: str) -> dict[str, int]:
    """提取代码的 AST 节点类型直方图（结构签名）。

    Args:
        code: Python 源码片段。

    Returns:
        {节点类型名: 出现次数}。语法错误返回空 dict。
    """
    if not code or not code.strip():
        return {}
    try:
        tree = ast.parse(code)
    except SyntaxError:
        # 尝试包装成函数体再解析（diff 片段可能不是完整语句）
        try:
            tree = ast.parse(f"def _wrap_():\n" + "\n".join(
                f"    {line}" for line in code.splitlines()
            ))
        except SyntaxError:
            return {}
    sig: dict[str, int] = {}
    for node in ast.walk(tree):
        name = type(node).__name__
        sig[name] = sig.get(name, 0) + 1
    return sig


def extract_symbols(code: str) -> tuple[list[str], list[str]]:
    """提取代码中定义的新符号名和 import 的模块名。

    Returns:
        (新符号名列表, 新 import 模块名列表)
    """
    if not code or not code.strip():
        return [], []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        try:
            tree = ast.parse(f"def _wrap_():\n" + "\n".join(
                f"    {line}" for line in code.splitlines()
            ))
        except SyntaxError:
            return [], []

    symbols: list[str] = []
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                symbols.append(node.name)
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                symbols.append(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.append(node.module.split(".")[0])
    return symbols, imports


def extract_symbols_typed(code: str) -> tuple[list[str], list[str], list[str]]:
    """提取代码中的符号，区分函数名和类名（用于能力新颖性分级）。

    Returns:
        (函数名列表, 类名列表, import 模块名列表)
    """
    if not code or not code.strip():
        return [], [], []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        try:
            tree = ast.parse(f"def _wrap_():\n" + "\n".join(
                f"    {line}" for line in code.splitlines()
            ))
        except SyntaxError:
            return [], [], []

    funcs: list[str] = []
    classes: list[str] = []
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not node.name.startswith("_"):
                funcs.append(node.name)
        elif isinstance(node, ast.ClassDef):
            if not node.name.startswith("_"):
                classes.append(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imports.append(node.module.split(".")[0])
    return funcs, classes, imports


def extract_call_patterns(code: str) -> set[str]:
    """提取代码中的函数调用模式（调用者→被调用者的粗粒度签名）。

    Returns:
        被调用函数名集合（不含内置/属性访问）。
    """
    if not code or not code.strip():
        return set()
    try:
        tree = ast.parse(code)
    except SyntaxError:
        try:
            tree = ast.parse(f"def _wrap_():\n" + "\n".join(
                f"    {line}" for line in code.splitlines()
            ))
        except SyntaxError:
            return set()

    calls: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                calls.add(func.id)
            elif isinstance(func, ast.Attribute):
                calls.add(func.attr)
    return calls


# ============================================================
# 相似度计算
# ============================================================

def cosine_similarity(sig_a: dict[str, int], sig_b: dict[str, int]) -> float:
    """两个直方图的余弦相似度 [0,1]。"""
    if not sig_a or not sig_b:
        return 0.0
    all_keys = set(sig_a) | set(sig_b)
    dot = sum(sig_a.get(k, 0) * sig_b.get(k, 0) for k in all_keys)
    norm_a = math.sqrt(sum(v * v for v in sig_a.values()))
    norm_b = math.sqrt(sum(v * v for v in sig_b.values()))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


# ============================================================
# 主类：EvolutionNovelty
# ============================================================

class EvolutionNovelty:
    """语义新颖性评估器——创新引擎的探索压力来源。

    用法（在 rsi_loop._adopt_and_archive 中，12 门验证通过后）::

        novelty = get_evolution_novelty()
        report = novelty.assess(new_code=action_params_new_text)
        if report.is_novel and fitness_report.is_improvement():
            # 进入创新名人堂
    """

    # 新颖性阈值：超过此值判定为"语义新颖"
    NOVELTY_THRESHOLD = 0.55

    def __init__(self) -> None:
        self._known_symbols: set[str] | None = None  # 惰性加载代码库已有符号

    def _load_known_symbols(self) -> set[str]:
        """扫描 auto_evolve/engine 下所有 .py 的公开符号（惰性，缓存）。"""
        if self._known_symbols is not None:
            return self._known_symbols
        engine_dir = Path(__file__).parent
        symbols: set[str] = set()
        for py in engine_dir.glob("*.py"):
            try:
                tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"))
            except Exception:  # noqa: BLE001
                continue
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    symbols.add(node.name)
        self._known_symbols = symbols
        return symbols

    def assess(
        self,
        new_code: str,
        historical_signatures: list[dict[str, int]] | None = None,
    ) -> NoveltyReport:
        """评估一段新代码的语义新颖性。

        Args:
            new_code: 新增/变更的代码片段（如 modify_source_diff 的 new_text）。
            historical_signatures: 历史种子的 AST 签名列表（默认从程序数据库读取）。

        Returns:
            新颖性评估报告。
        """
        if not new_code or not new_code.strip():
            return NoveltyReport()

        # 1. 结构新颖性：与历史种子的最大余弦相似度取反
        new_sig = extract_ast_signature(new_code)
        if historical_signatures is None:
            historical_signatures = self._load_seed_signatures()
        compared = len(historical_signatures)
        if not new_sig or not historical_signatures:
            structural = 1.0 if new_sig else 0.5  # 首次=最新
        else:
            max_sim = max(
                cosine_similarity(new_sig, hs) for hs in historical_signatures
            )
            structural = max(0.0, 1.0 - max_sim)

        # 2. 能力新颖性：新符号是否为代码库中从未有过的
        # 分级评估：新类名=强能力信号(1.0)，新import=中能力信号(0.6)，
        #           新函数名=弱能力信号(0.3)——普通函数名不等于能力创新
        new_funcs, new_classes, new_imports = extract_symbols_typed(new_code)
        new_symbols = new_funcs + new_classes
        known = self._load_known_symbols()
        if new_classes or new_imports or new_funcs:
            capability = 0.2  # 基线
            # 新类名（不在代码库中）→ 强能力信号
            new_cls = [c for c in new_classes if c not in known]
            if new_cls:
                capability = max(capability, 0.5 + 0.5 * len(new_cls) / max(len(new_classes), 1))
            # 新 import → 中能力信号
            if new_imports:
                capability = min(1.0, max(capability, 0.6) + 0.15 * min(len(new_imports), 2))
            # 新函数名（不在代码库中）→ 弱能力信号
            new_fn = [f for f in new_funcs if f not in known]
            if new_fn and capability < 0.5:
                capability = max(capability, 0.3)
        else:
            # 无新符号定义：修改已有代码，能力新颖性中性偏低
            capability = 0.2

        # 3. 行为新颖性：调用模式是否包含代码库不常见的调用
        calls = extract_call_patterns(new_code)
        if calls:
            # 简单度量：调用集合中不常见调用的比例
            # （不常见 = 不在已知符号中且不是 print/open/len 等内置）
            _BUILTINS = {"print", "len", "str", "int", "float", "bool", "list",
                         "dict", "set", "tuple", "range", "enumerate", "zip",
                         "isinstance", "hasattr", "getattr", "setattr", "open",
                         "super", "min", "max", "sum", "abs", "round", "sorted"}
            uncommon = [c for c in calls if c not in known and c not in _BUILTINS]
            behavioral = len(uncommon) / len(calls) if calls else 0.5
        else:
            behavioral = 0.5

        report = NoveltyReport(
            structural_novelty=round(structural, 3),
            capability_novelty=round(capability, 3),
            behavioral_novelty=round(behavioral, 3),
            new_symbols=new_symbols[:10],
            new_imports=new_imports[:5],
            compared_against=compared,
        )
        report.is_novel = report.novelty_score() >= self.NOVELTY_THRESHOLD
        return report

    def _load_seed_signatures(self) -> list[dict[str, int]]:
        """从程序数据库加载历史种子的 AST 签名。"""
        try:
            from .evolution_program_database import get_program_database
            pdb = get_program_database()
            signatures: list[dict[str, int]] = []
            for seed in pdb._state.seeds:
                # 从种子的 diff_summary / params_snapshot 重建签名
                # 种子存储的是摘要文本，重新解析为 AST 签名
                code = seed.get("diff_summary", "") or seed.get("params_snapshot", "")
                if code:
                    sig = extract_ast_signature(code)
                    if sig:
                        signatures.append(sig)
            return signatures
        except Exception:  # noqa: BLE001
            return []

    def invalidate_cache(self) -> None:
        """代码库符号缓存失效（每次采纳后调用，确保下次扫描到新符号）。"""
        self._known_symbols = None


# ============================================================
# 模块级单例
# ============================================================

_NOVELTY_INSTANCE: Optional[EvolutionNovelty] = None


def get_evolution_novelty() -> EvolutionNovelty:
    global _NOVELTY_INSTANCE
    if _NOVELTY_INSTANCE is None:
        _NOVELTY_INSTANCE = EvolutionNovelty()
    return _NOVELTY_INSTANCE


def reset_evolution_novelty() -> None:
    global _NOVELTY_INSTANCE
    _NOVELTY_INSTANCE = None