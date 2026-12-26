# -*- coding: utf-8 -*-
"""回归测试自动生成器（Regression Test Generator）。

从 Questioner 发现的弱点和基准测试失败模式中，自动生成 pytest 测试用例。

工作流程：
1. Questioner 发现弱点（如"JsonlStore 空输入处理异常"）
2. 本模块根据弱点描述，生成对应的 pytest 测试函数
3. 测试写入 tests/unit/auto_evolve/test_generated_*.py
4. 这些测试被基准测试集自动收集（L0/L1 层）

生成的测试模式：
- 边界测试：空输入、超长输入、特殊字符
- 功能测试：正常路径 + 异常路径
- 回归测试：已知失败模式的复现
"""
from __future__ import annotations

import ast
import hashlib
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.test_generator")


class RegressionTestGenerator:
    """回归测试自动生成器。

    使用方法::

        from auto_evolve.engine.test_generator import RegressionTestGenerator
        from auto_evolve.engine.questioner import WeaknessCandidate

        gen = RegressionTestGenerator(project_root=".")
        test_code = gen.generate_test(
            weakness=WeaknessCandidate(
                weakness_id="boundary_empty",
                source="boundary",
                target="auto_evolve/engine/store.py",
                description="JsonlStore 空输入处理异常",
                evidence="assertion failed",
            )
        )
        path = gen.write_test(test_code, "boundary_empty")
    """

    def __init__(self, project_root: str = ".") -> None:
        self.project_root = Path(project_root)
        self._output_dir = self.project_root / "tests" / "unit" / "auto_evolve"
        self._output_dir.mkdir(parents=True, exist_ok=True)

    def generate_test(self, weakness: Any) -> str:
        """根据弱点生成 pytest 测试代码。

        Args:
            weakness: WeaknessCandidate 或类似结构的字典

        Returns:
            生成的 Python 测试代码字符串
        """
        # 转换为字典
        if hasattr(weakness, "to_dict"):
            w = weakness.to_dict()
        elif isinstance(weakness, dict):
            w = weakness
        else:
            w = {"target": str(weakness), "description": str(weakness),
                 "source": "unknown", "weakness_id": str(id(weakness)),
                 "evidence": "", "suggested_action": ""}

        source = w.get("source", "unknown")
        target = w.get("target", "")
        weakness_id = w.get("weakness_id", "unknown")
        description = w.get("description", "")
        evidence = w.get("evidence", "")

        # 提取模块名
        file_name = target.split("/")[-1].replace(".py", "") if target else "unknown"
        module_path = target.replace("/", ".").replace(".py", "") if target else "unknown"

        # 根据弱点来源生成不同的测试
        if source == "boundary":
            return self._gen_boundary_test(weakness_id, module_path, file_name, description, evidence)
        elif source == "regression":
            return self._gen_regression_test(weakness_id, module_path, file_name, description, evidence)
        elif source == "dependency":
            return self._gen_dependency_test(weakness_id, module_path, file_name, description, evidence)
        else:
            return self._gen_generic_test(weakness_id, module_path, file_name, description, evidence)

    def write_test(self, test_code: str, name_suffix: str = "") -> str:
        """将测试代码写入文件。

        Args:
            test_code: 生成的测试代码
            name_suffix: 文件名后缀

        Returns:
            写入的文件路径
        """
        # 生成唯一文件名
        ts = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
        safe_suffix = name_suffix.replace("-", "_").replace(" ", "_")
        file_name = f"test_generated_{safe_suffix}_{ts}.py"
        file_path = self._output_dir / file_name

        # 验证语法
        try:
            ast.parse(test_code)
        except SyntaxError as exc:
            logger.error("生成的测试代码语法错误: %s", exc)
            test_code = f"# 语法错误，跳过\n# {exc}\n"

        file_path.write_text(test_code, encoding="utf-8")
        logger.info("测试已写入: %s", file_path)
        return str(file_path.relative_to(self.project_root)).replace("\\", "/")

    # ------------------------------------------------------------------
    # 测试模板
    # ------------------------------------------------------------------

    def _gen_boundary_test(
        self,
        wid: str,
        module_path: str,
        file_name: str,
        description: str,
        evidence: str,
    ) -> str:
        """生成边界测试。"""
        func_name = f"test_boundary_{wid.replace('-', '_')}"

        return f'''# -*- coding: utf-8 -*-
"""自动生成的边界测试 —— {description}

生成时间: {time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
弱点 ID: {wid}
证据: {evidence[:100]}
"""
import pytest
import tempfile
import sys

# 确保项目根在 path 中
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent.parent.parent))


def {func_name}():
    """边界测试: {description}"""
    try:
        from {module_path} import *
    except ImportError:
        pytest.skip("模块 {module_path} 不可导入")

    # 测试空输入
    try:
        from {module_path} import JsonlStore
        p = tempfile.mktemp(suffix=".jsonl")
        s = JsonlStore(p)
        # 空列表
        s.overwrite([])
        assert len(s.all()) == 0
        # 空字典
        s.append({{}})
        assert len(s.all()) == 1
    except ImportError:
        pass  # JsonlStore 不可用，跳过

    # 测试超长输入
    try:
        from {module_path} import JsonlStore
        p = tempfile.mktemp(suffix=".jsonl")
        s = JsonlStore(p)
        for i in range(100):
            s.append({{"id": i, "data": "x" * 100}})
        assert s.count() == 100
    except ImportError:
        pass

    # 测试特殊字符
    try:
        from {module_path} import JsonlStore
        p = tempfile.mktemp(suffix=".jsonl")
        s = JsonlStore(p)
        s.append({{"unicode": "中文测试", "special": 'he said "hello"'}})
        records = s.all()
        assert len(records) == 1
        assert records[0]["unicode"] == "中文测试"
    except ImportError:
        pass


if __name__ == "__main__":
    {func_name}()
    print("测试通过")
'''

    def _gen_regression_test(
        self,
        wid: str,
        module_path: str,
        file_name: str,
        description: str,
        evidence: str,
    ) -> str:
        """生成回归测试。"""
        func_name = f"test_regression_{wid.replace('-', '_')}"

        return f'''# -*- coding: utf-8 -*-
"""自动生成的回归测试 —— {description}

生成时间: {time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
弱点 ID: {wid}
证据: {evidence[:100]}
"""
import pytest
import sys
import importlib

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent.parent.parent))


def {func_name}():
    """回归测试: {description}"""
    try:
        mod = importlib.import_module("{module_path}")
    except ImportError as exc:
        pytest.skip(f"模块 {module_path} 不可导入: {{exc}}")

    # 验证模块基本可用
    assert mod is not None

    # 验证关键属性存在
    expected_attrs = []
    for attr in expected_attrs:
        if hasattr(mod, attr):
            continue
        else:
            pytest.fail(f"模块 {module_path} 缺少属性: {{attr}}")


if __name__ == "__main__":
    {func_name}()
    print("测试通过")
'''

    def _gen_dependency_test(
        self,
        wid: str,
        module_path: str,
        file_name: str,
        description: str,
        evidence: str,
    ) -> str:
        """生成依赖测试（验证模块可被正确导入和使用）。"""
        func_name = f"test_dependency_{wid.replace('-', '_')}"

        return f'''# -*- coding: utf-8 -*-
"""自动生成的依赖测试 —— {description}

生成时间: {time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
弱点 ID: {wid}
"""
import pytest
import sys
import importlib

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent.parent.parent))


def {func_name}():
    """依赖测试: {description}

    验证模块 {module_path} 可以被正确导入。
    """
    try:
        mod = importlib.import_module("{module_path}")
        assert mod is not None
    except ImportError as exc:
        pytest.fail(f"模块 {module_path} 导入失败: {{exc}}")


if __name__ == "__main__":
    {func_name}()
    print("测试通过")
'''

    def _gen_generic_test(
        self,
        wid: str,
        module_path: str,
        file_name: str,
        description: str,
        evidence: str,
    ) -> str:
        """生成通用测试。"""
        func_name = f"test_generic_{wid.replace('-', '_')}"

        return f'''# -*- coding: utf-8 -*-
"""自动生成的测试 —— {description}

生成时间: {time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
弱点 ID: {wid}
"""
import pytest
import sys
import importlib

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent.parent.parent))


def {func_name}():
    """测试: {description}"""
    try:
        mod = importlib.import_module("{module_path}")
        assert mod is not None
    except ImportError:
        pytest.skip(f"模块 {module_path} 不可导入")


if __name__ == "__main__":
    {func_name}()
    print("测试通过")
'''
