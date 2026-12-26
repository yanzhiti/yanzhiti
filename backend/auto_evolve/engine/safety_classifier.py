# -*- coding: utf-8 -*-
"""文件安全等级分类器（SafetyClassifier）。

参考 XINGZIERAI44 的安全等级分类机制，为 YANZHITI 源码自进化提供
文件级别的安全分级，决定进化时需要经过的验证门数量。

安全等级：
- 🟢 绿色（GREEN）：文档/配置/样式/测试 → 仅基础验证（门1-6）
- 🟡 黄色（YELLOW）：后端业务/前端页面 → 中等验证（门1-9）
- 🔴 红色（RED）：核心模块/RSI自身 → 全部验证（门1-12）

设计原则：
- 不变量守卫：RSI核心代码（auto_evolve/engine/）标记为红色
- 渐进式验证：等级越高，验证门越多
- 可扩展：支持自定义规则和动态调整
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional, Set

logger = logging.getLogger("yzt.engine.safety_classifier")


class SafetyLevel(str, Enum):
    """文件安全等级。"""
    GREEN = "green"    # 文档/配置/样式/测试
    YELLOW = "yellow"  # 后端业务/前端页面
    RED = "red"        # 核心模块/RSI自身


@dataclass
class ClassificationResult:
    """分类结果。"""
    file_path: str
    level: SafetyLevel
    reason: str
    required_gates: int  # 需要通过的验证门数量
    risk_factors: List[str] = field(default_factory=list)


class SafetyClassifier:
    """文件安全等级分类器。

    根据文件路径、扩展名和内容特征，判断文件的安全等级，
    决定进化时需要经过的验证门数量。
    """

    # 红色文件模式：核心模块，修改需全部12层验证
    RED_PATTERNS: List[str] = [
        # RSI核心（不变量守卫：不能修改自己的进化代码）
        "auto_evolve/engine/rsi_loop.py",
        "auto_evolve/engine/llm_rsi.py",
        "auto_evolve/engine/source_evolution.py",
        "auto_evolve/engine/safety_classifier.py",
        "auto_evolve/engine/compilation_guard.py",
        "auto_evolve/engine/git_checkpoint.py",
        "auto_evolve/engine/blue_green_deployer.py",
        "auto_evolve/engine/service_supervisor.py",
        "auto_evolve/engine/invariants.py",
        "auto_evolve/engine/config.py",
        "auto_evolve/engine/intent_guard.py",
        # 后端核心
        "src/yanzhiti/app/_app.py",
        "src/yanzhiti/app/routers/",
        "src/yanzhiti/core/",
        # 前端核心
        "console/src/layouts/",
        "console/src/App.tsx",
    ]

    # 红色文件名关键字
    RED_KEYWORDS: List[str] = [
        "rsi_loop", "llm_rsi", "source_evolution", "safety_classifier",
        "compilation_guard", "git_checkpoint", "blue_green_deployer",
        "service_supervisor", "invariants", "engine_config",
        "intent_guard",
        "_app.py", "routers/",
    ]

    # 绿色文件扩展名
    GREEN_EXTENSIONS: Set[str] = {
        ".md", ".yaml", ".yml", ".json", ".less", ".css", ".scss",
        ".svg", ".png", ".jpg", ".ico", ".txt", ".toml",
    }

    # 绿色文件路径模式
    GREEN_PATH_PATTERNS: List[str] = [
        "docs/", "tests/", "test_", ".github/", "scripts/",
        "deploy/", "website/",
    ]

    # 绿色文件名模式
    GREEN_FILE_PATTERNS: List[str] = [
        r".*\.test\.", r".*\.spec\.", r".*\.stories\.",
        r"README", r"CHANGELOG", r"LICENSE", r"\.env\.",
    ]

    # 验证门数量映射
    GATE_COUNT: Dict[SafetyLevel, int] = {
        SafetyLevel.GREEN: 6,
        SafetyLevel.YELLOW: 9,
        SafetyLevel.RED: 12,
    }

    def __init__(self, project_root: str = ".") -> None:
        self.project_root = Path(project_root)
        self._custom_rules: List[dict] = []

    def classify(self, file_path: str) -> ClassificationResult:
        """对文件进行安全等级分类。

        Args:
            file_path: 相对于项目根目录的文件路径

        Returns:
            ClassificationResult: 分类结果
        """
        normalized = file_path.replace("\\", "/")
        risk_factors: List[str] = []

        # 1. 检查红色模式
        for pattern in self.RED_PATTERNS:
            if pattern in normalized or normalized.startswith(pattern):
                return ClassificationResult(
                    file_path=file_path,
                    level=SafetyLevel.RED,
                    reason=f"匹配红色模式: {pattern}",
                    required_gates=self.GATE_COUNT[SafetyLevel.RED],
                    risk_factors=["核心模块", "需全部12层验证"],
                )

        # 2. 检查红色关键字
        for keyword in self.RED_KEYWORDS:
            if keyword in normalized:
                risk_factors.append(f"包含红色关键字: {keyword}")

        if risk_factors:
            return ClassificationResult(
                file_path=file_path,
                level=SafetyLevel.RED,
                reason="包含红色关键字",
                required_gates=self.GATE_COUNT[SafetyLevel.RED],
                risk_factors=risk_factors,
            )

        # 3. 检查绿色扩展名
        ext = Path(normalized).suffix.lower()
        if ext in self.GREEN_EXTENSIONS:
            return ClassificationResult(
                file_path=file_path,
                level=SafetyLevel.GREEN,
                reason=f"绿色扩展名: {ext}",
                required_gates=self.GATE_COUNT[SafetyLevel.GREEN],
            )

        # 4. 检查绿色路径模式
        for pattern in self.GREEN_PATH_PATTERNS:
            if pattern in normalized:
                return ClassificationResult(
                    file_path=file_path,
                    level=SafetyLevel.GREEN,
                    reason=f"绿色路径: {pattern}",
                    required_gates=self.GATE_COUNT[SafetyLevel.GREEN],
                )

        # 5. 检查绿色文件名模式
        for pattern in self.GREEN_FILE_PATTERNS:
            if re.search(pattern, normalized):
                return ClassificationResult(
                    file_path=file_path,
                    level=SafetyLevel.GREEN,
                    reason=f"绿色文件名: {pattern}",
                    required_gates=self.GATE_COUNT[SafetyLevel.GREEN],
                )

        # 6. 默认为黄色
        return ClassificationResult(
            file_path=file_path,
            level=SafetyLevel.YELLOW,
            reason="默认黄色（业务代码）",
            required_gates=self.GATE_COUNT[SafetyLevel.YELLOW],
        )

    def is_rsi_self_modify(self, file_path: str) -> bool:
        """检查是否是修改RSI宪法代码（不变量守卫，防wireheading）。

        宪法文件（安全/守卫/管线基础设施）绝对不可由daemon修改，
        这是递归自进化的安全底线。引擎机制文件（rsi_loop等）已开放为
        元可进化，由 MetaEvolutionGate 约束（见 is_meta_evolvable）。
        """
        return self.is_constitution_file(file_path)

    def is_constitution_file(self, file_path: str) -> bool:
        """宪法文件：安全/管线基础设施，daemon绝对不可修改。"""
        from .meta_evolution_gate import MetaEvolutionGate
        return MetaEvolutionGate.is_constitution_file(file_path)

    def is_meta_evolvable(self, file_path: str) -> bool:
        """元可进化文件：引擎机制逻辑，在元进化规则约束下可修改。"""
        from .meta_evolution_gate import MetaEvolutionGate
        return MetaEvolutionGate.is_meta_evolvable(file_path)

    def add_custom_rule(self, pattern: str, level: SafetyLevel, reason: str) -> None:
        """添加自定义分类规则。"""
        self._custom_rules.append({
            "pattern": pattern,
            "level": level,
            "reason": reason,
        })
        logger.info("添加自定义规则: %s → %s (%s)", pattern, level.value, reason)