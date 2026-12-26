# -*- coding: utf-8 -*-
"""守卫：src/ 下的测试文件不得腐烂、不得新增。

背景（2026-09-16）：
``pyproject.toml`` 的 ``testpaths = ["tests"]``，因此 ``src/**/test_*.py``
里的用例**从不进入 CI**。这些文件处于"无主"状态：

* ``src/yanzhiti/runtime/tests/test_runtime_save_persistence.py`` 曾同时有两处
  致命缺陷却无人察觉——文件被 U+FFFD 转码损坏（吃掉字符串闭合引号，导致
  语法错误），以及 ``from yanzhiti.app.chats.utils import YanZhiTi_msg_to_message``
  导入了一个品牌改名后早已不存在的符号。该文件的 2 个用例从未执行过。

本守卫不负责"让它们进 CI"（那是独立的工程决策），只保证：
1. 现有孤儿测试不得再出现字符损坏 / 语法错误（腐烂即红）；
2. 不得**新增**孤儿测试文件（新增必须显式抬高基线，促使作者想清楚）。

三项断言均只读、无副作用、秒级完成。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"

# 基线：仓库在 2026-09-16 清点得到的孤儿测试文件数量。
# 若你确实要在 src/ 下新增测试，请先思考"它会不会被执行"；
# 若确认要加，把此常量抬高并在提交信息里说明理由。
ORPHAN_BASELINE = 55

MOJIBAKE = "�"  # U+FFFD replacement character


def _orphan_test_files() -> list[Path]:
    if not SRC.is_dir():
        return []
    return sorted(
        p
        for p in SRC.rglob("test_*.py")
        if "__pycache__" not in p.parts
    )


def test_src_test_files_parse() -> None:
    """每个孤儿测试文件都必须能被解析——语法一坏，用例就静默消失。"""
    broken: list[str] = []
    for path in _orphan_test_files():
        try:
            ast.parse(path.read_bytes().decode("utf-8"))
        except (SyntaxError, UnicodeDecodeError) as exc:
            broken.append(f"{path.relative_to(REPO_ROOT)}: {type(exc).__name__}: {exc}")

    assert not broken, "以下 src 测试文件已损坏（语法错误会让用例静默消失）:\n" + "\n".join(
        broken
    )


def test_src_test_files_have_no_mojibake() -> None:
    """不得出现 U+FFFD——它曾吃掉字符串闭合引号，让整个文件语法错误。"""
    polluted: list[str] = []
    for path in _orphan_test_files():
        raw = path.read_bytes()
        if MOJIBAKE.encode("utf-8") in raw:
            polluted.append(str(path.relative_to(REPO_ROOT)))

    assert not polluted, "以下文件含 U+FFFD 转码损坏:\n" + "\n".join(polluted)


def test_no_new_orphan_src_tests() -> None:
    """孤儿测试数量不得增长：新增测试请放进 tests/，让它真的被执行。"""
    count = len(_orphan_test_files())
    assert count <= ORPHAN_BASELINE, (
        f"src/ 下孤儿测试文件从基线 {ORPHAN_BASELINE} 增长到 {count}。"
        "这些文件不会被 CI 收集（testpaths=['tests']），请把新测试放到 tests/ 下。"
    )


def test_src_tests_do_not_import_via_src_prefix() -> None:
    """不得用 ``src.`` 前缀导入——它把同一文件加载成两个模块对象。

    实测（2026-09-16）：``import yanzhiti.agents.red_team`` 与
    ``import src.yanzhiti.agents.red_team`` 得到的是**两个不同的模块对象**，
    其内部的 enum 类也各自一份，于是 ``a is b`` 与 ``==`` 全部为假。
    这类失败不会报 ImportError，只会表现为"明明相等却不相等"的诡异断言。
    """
    offenders: list[str] = []
    for path in _orphan_test_files():
        try:
            tree = ast.parse(path.read_bytes().decode("utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue  # 语法问题由 test_src_test_files_parse 负责
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] == "src":
                    offenders.append(
                        f"{path.relative_to(REPO_ROOT)}:{node.lineno} from src.{node.module}"
                    )
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] == "src":
                        offenders.append(
                            f"{path.relative_to(REPO_ROOT)}:{node.lineno} import {alias.name}"
                        )

    assert not offenders, (
        "以下 src 测试用 'src.' 前缀导入，会把同一模块加载两份（enum/单例不再相等），"
        "请改用 'yanzhiti.' 前缀:\n" + "\n".join(offenders)
    )


if __name__ == "__main__":
    pytest.main([__file__])
