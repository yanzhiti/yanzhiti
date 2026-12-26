"""回归测试：外科式编辑 shadowed 方法重复定义修复。

历史 bug（2026-11-17 round 803 实锤，生产日志复现）：
    元进化门通过：evo_state.py（元进化规则全部通过，diff=152行）
    但被门3.9结构退化拦截：5处 shadowed——
        shadowed.EvolutionStateStore: __init__
        shadowed.EvolutionStateStore._find_active_duplicate
        shadowed.EvolutionStateStore._target_in_cooldown

根因：_surgical_per_member Phase2 / _apply_surgical replace 路径中，
LLM 为单个成员（如 __init__）输出的代码块**夹带其他方法定义**（如
_find_active_duplicate），整块原样拼接后，夹带的方法与计划中单独新增的
同名方法重复 → 同类内同名方法出现两次 → 门3.9 shadowed 拦截。

修复：新增 _filter_member_code 静态方法，从 LLM 单成员输出中只保留目标
成员定义块（按同缩进 def/class 边界切块），在两处拼接入口调用。
"""
import textwrap

import pytest

from auto_evolve.engine.agent_dev import AgentSourceEvolutionExecutor


# ──────────────────────────────────────────────────────────────
# 单元测试：_filter_member_code
# ──────────────────────────────────────────────────────────────

class TestFilterMemberCode:
    """_filter_member_code：从多定义代码块中只保留目标成员。"""

    def test_single_def_unchanged(self):
        """单个定义的代码块应原样返回。"""
        code = textwrap.dedent("""\
            def __init__(self, data_dir):
                self._data_dir = data_dir
                self._cooldowns = {}
        """)
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "EvolutionStateStore.__init__")
        assert result == code

    def test_multiple_defs_keep_target(self):
        """LLM 在 __init__ 块中夹带 _find_active_duplicate → 只保留 __init__。"""
        code = textwrap.dedent("""\
            def __init__(self, data_dir):
                self._data_dir = data_dir
                self._cooldowns = {}

            def _find_active_duplicate(self, target):
                return None
        """)
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "EvolutionStateStore.__init__")
        assert "def __init__" in result
        assert "_find_active_duplicate" not in result

    def test_multiple_defs_keep_new_member(self):
        """新增成员块中夹带 __init__ 副本（风格参考被照抄）→ 只保留新成员。"""
        code = textwrap.dedent("""\
            def __init__(self, data_dir):
                self._data_dir = data_dir

            def _find_active_duplicate(self, target):
                return None
        """)
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "EvolutionStateStore._find_active_duplicate")
        assert "def _find_active_duplicate" in result
        assert "def __init__" not in result

    def test_indented_class_method_code(self):
        """类方法形态（4空格缩进）的代码也应正确切块过滤。"""
        code = (
            "    def __init__(self, data_dir):\n"
            "        self._data_dir = data_dir\n"
            "        self._cooldowns = {}\n"
            "\n"
            "    def _target_in_cooldown(self, target):\n"
            "        return False\n"
        )
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "EvolutionStateStore.__init__")
        assert "def __init__" in result
        assert "_target_in_cooldown" not in result
        # 保留原缩进（4空格）
        assert result.startswith("    def __init__")

    def test_target_not_found_keep_first(self):
        """目标名未命中时保留第一块（最可能是目标）。"""
        code = textwrap.dedent("""\
            def method_a(self):
                pass

            def method_b(self):
                pass
        """)
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "EvolutionStateStore.nonexistent")
        assert "def method_a" in result
        assert "def method_b" not in result

    def test_no_defs_return_as_is(self):
        """无定义行（纯注释/散文）原样返回。"""
        code = "# just a comment\n# no defs here"
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "Foo.bar")
        assert result == code

    def test_empty_code(self):
        result = AgentSourceEvolutionExecutor._filter_member_code("", "Foo.bar")
        assert result == ""

    def test_decorator_preserved(self):
        """装饰器行应随目标定义一起保留。"""
        code = textwrap.dedent("""\
            def __init__(self):
                pass

            @staticmethod
            def helper():
                return 1
        """)
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "Foo.helper")
        assert "@staticmethod" in result
        assert "def helper" in result
        assert "def __init__" not in result

    def test_three_defs_keep_middle(self):
        """三个定义中保留中间的目标。"""
        code = textwrap.dedent("""\
            def _cleanup_expired(self):
                pass

            def _find_active_duplicate(self, target):
                return None

            def _target_in_cooldown(self, target):
                return False
        """)
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "EvolutionStateStore._find_active_duplicate")
        assert "def _find_active_duplicate" in result
        assert "_cleanup_expired" not in result
        assert "_target_in_cooldown" not in result

    def test_trailing_blank_lines_stripped(self):
        """块尾部多余空行应去除（保持拼接紧凑）。"""
        code = (
            "def __init__(self):\n"
            "    pass\n"
            "\n"
            "\n"
            "def other(self):\n"
            "    pass\n"
        )
        result = AgentSourceEvolutionExecutor._filter_member_code(code, "Foo.__init__")
        assert not result.endswith("\n\n")
        assert "def other" not in result


# ──────────────────────────────────────────────────────────────
# 集成测试：_surgical_per_member 防止 shadowed
# ──────────────────────────────────────────────────────────────

class _StubLLM:
    """按调用序号返回预设回复的桩 LLM。

    call 0 → 计划阶段：返回要修改的成员名 JSON 数组
    call 1..N → 逐成员编辑：返回各成员的代码（可含夹带）
    """

    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self._i = 0
        self.calls: list[dict] = []

    def chat(self, messages, temperature=0.1, max_tokens=4000):
        self.calls.append({"messages": messages, "temperature": temperature})
        if self._i >= len(self._replies):
            return ""
        reply = self._replies[self._i]
        self._i += 1
        return reply


_OLD_EVO_STATE = textwrap.dedent('''\
    """evo_state 模块（测试用精简版）。"""
    import json
    import os


    class EvolutionStateStore:
        """进化状态存储。"""

        def __init__(self, data_dir):
            self._data_dir = data_dir
            self._archive = []

        def record_applied(self, target):
            self._archive.append(target)
            return True
''')


class TestSurgicalPerMemberNoShadowed:
    """_surgical_per_member：LLM 夹带多余方法时结果不得出现 shadowed。"""

    def _make_executor(self, llm):
        ex = object.__new__(AgentSourceEvolutionExecutor)
        ex.llm = llm
        return ex

    def test_no_shadowed_when_llm_includes_extra_methods(self):
        """LLM 在 __init__ 编辑中夹带 _find_active_duplicate → 过滤后无重复。"""
        llm = _StubLLM([
            # 计划：修改 __init__ + 新增 _find_active_duplicate
            '["EvolutionStateStore.__init__", "EvolutionStateStore._find_active_duplicate"]',
            # __init__ 编辑：夹带了 _find_active_duplicate（bug 场景）
            "```python\n"
            "    def __init__(self, data_dir):\n"
            "        self._data_dir = data_dir\n"
            "        self._cooldowns = {}\n"
            "\n"
            "    def _find_active_duplicate(self, target):\n"
            "        return None\n"
            "```",
            # _find_active_duplicate 新增成员：正常输出
            "```python\n"
            "    def _find_active_duplicate(self, target):\n"
            "        return None\n"
            "```",
        ])
        ex = self._make_executor(llm)
        index = ex._structure_index(_OLD_EVO_STATE)

        result = ex._surgical_per_member(
            "auto_evolve/engine/evo_state.py", _OLD_EVO_STATE, index,
            "给 EvolutionStateStore 加冷却机制：__init__ 加 _cooldowns 属性，"
            "新增 _find_active_duplicate 方法", debug=False,
        )

        assert result is not None, "外科式编辑应产出有效结果"
        # 关键断言：__init__ 和 _find_active_duplicate 各只出现一次（无 shadowed）
        assert result.count("def __init__") == 1, (
            f"__init__ 出现 {result.count('def __init__')} 次，存在 shadowed 重复"
        )
        assert result.count("def _find_active_duplicate") == 1, (
            f"_find_active_duplicate 出现 {result.count('def _find_active_duplicate')} 次，存在 shadowed"
        )
        # _cooldowns 属性应被加入（编辑生效）
        assert "_cooldowns" in result

    def test_no_shadowed_when_new_member_copies_init(self):
        """新增成员块照抄 __init__ 作风格参考 → 过滤后 __init__ 不重复。"""
        llm = _StubLLM([
            '["EvolutionStateStore._find_active_duplicate"]',
            # 新增成员：LLM 照抄了 __init__ + 新方法
            "```python\n"
            "    def __init__(self, data_dir):\n"
            "        self._data_dir = data_dir\n"
            "\n"
            "    def _find_active_duplicate(self, target):\n"
            "        return None\n"
            "```",
        ])
        ex = self._make_executor(llm)
        index = ex._structure_index(_OLD_EVO_STATE)

        result = ex._surgical_per_member(
            "auto_evolve/engine/evo_state.py", _OLD_EVO_STATE, index,
            "新增 _find_active_duplicate 方法", debug=False,
        )

        assert result is not None
        assert result.count("def __init__") == 1, "照抄的 __init__ 应被过滤"
        assert result.count("def _find_active_duplicate") == 1

    def test_plan_allows_five_targets(self):
        """V9 场景：2改+3新增=5成员，计划上限须容纳5个，否则门3.8拦截。

        历史 bug（round 817 实锤）：计划限3目标，record_applied 被改为调用
        _target_in_cooldown/set_cooldown，但这两个方法因3目标上限未被添加
        → 门3.8 self 成员存在性检查失败。
        """
        llm = _StubLLM([
            # 计划：5 个成员（2 改 + 3 新增）
            '["EvolutionStateStore.__init__", "EvolutionStateStore.record_applied", '
            '"EvolutionStateStore._find_active_duplicate", '
            '"EvolutionStateStore._target_in_cooldown", '
            '"EvolutionStateStore.set_cooldown"]',
            # __init__：加 _cooldowns
            "```python\n"
            "    def __init__(self, data_dir):\n"
            "        self._data_dir = data_dir\n"
            "        self._archive = []\n"
            "        self._cooldowns = {}\n"
            "```",
            # record_applied：调用新方法
            "```python\n"
            "    def record_applied(self, target):\n"
            "        if self._target_in_cooldown(target):\n"
            "            return None\n"
            "        self._archive.append(target)\n"
            "        self.set_cooldown(target, 300.0)\n"
            "        return target\n"
            "```",
            # 3 个新方法
            "```python\n"
            "    def _find_active_duplicate(self, target):\n"
            "        return None\n"
            "```",
            "```python\n"
            "    def _target_in_cooldown(self, target):\n"
            "        return False\n"
            "```",
            "```python\n"
            "    def set_cooldown(self, target, seconds):\n"
            "        pass\n"
            "```",
        ])
        ex = self._make_executor(llm)
        index = ex._structure_index(_OLD_EVO_STATE)

        result = ex._surgical_per_member(
            "auto_evolve/engine/evo_state.py", _OLD_EVO_STATE, index,
            "给 EvolutionStateStore 加冷却机制：__init__ 加 _cooldowns，"
            "record_applied 重构，新增 _find_active_duplicate/_target_in_cooldown/set_cooldown",
            debug=False,
        )

        assert result is not None, "5 成员计划应产出有效结果"
        # 所有 5 个成员各出现一次
        assert result.count("def __init__") == 1
        assert result.count("def record_applied") == 1
        assert result.count("def _find_active_duplicate") == 1
        assert result.count("def _target_in_cooldown") == 1
        assert result.count("def set_cooldown") == 1
        # 修改生效
        assert "_cooldowns" in result