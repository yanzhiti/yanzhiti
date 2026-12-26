# -*- coding: utf-8 -*-
"""幻觉目标过滤 + 导师删除硬门 真实路径测试。

验证 2026-12-04 新增的两道防线：

1. **幻觉目标过滤**（``_prefilter_nonexistent_targets``）
   事故：弱模型（kilo-auto/free）生成进化动作时把 target 编成 ``test`` /
   ``target`` 之类**不存在的文件名**，执行器随即在**仓库根**创建该文件并
   提交（提交信息 ``[yzt-evolve] applied: test``）→ 仓库根被 ``target.py``
   污染 81 笔提交。根因：没有任何一层校验目标文件是否真实存在。

2. **导师删除硬门**（``_enforce_mentor_deletion_goal``）
   事故 fd7b6f1d：导师明确要求「真正删除
   ``json_parser.py::_try_llm_repair_layer``（含 def 与方法体）」，执行器把
   方法体掏空成 ``return None`` 就提交 —— 符号还在、能力已移除，测试全绿、
   门禁全过。此前只有**交付时**校验（事后才发现），执行前没有硬拦。

设计原则（沿用本仓既有铁律）：
- 驱动**真实生产函数**，不 mock 被测控制流；
- 包含**变异对照**：把防线改坏，断言测试真的变红；
- 只在真实文件系统上验证「文件不存在」这一事实，不伪造执行器行为。
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

_repo_root = Path(__file__).parent.parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from auto_evolve.engine.rsi_loop import RSILoopController  # noqa: E402

#: 只调用过滤逻辑用的最小替身（不构造完整控制器，避免拉起 LLM/数据库）。
class _FilterOnly:
    """把 ``_prefilter_nonexistent_targets`` 绑到裸对象上调用。"""

    _prefilter_nonexistent_targets = RSILoopController._prefilter_nonexistent_targets


class TestHallucinatedTargetFilter:
    """幻觉目标过滤：目标文件不存在 → 执行前拦掉。"""

    def test_non_py_target_is_dropped(self) -> None:
        """``target="test"``（弱模型最常编的名字）必须被拦。"""
        actions = [{"action": "improve_own_code", "target": "test"}]
        kept = _FilterOnly()._prefilter_nonexistent_targets(actions)
        assert kept == []

    def test_nonexistent_py_target_is_dropped(self) -> None:
        """指向不存在 .py 的动作必须被拦。"""
        actions = [{"action": "improve_own_code", "target": "definitely_not_here_9x.py"}]
        kept = _FilterOnly()._prefilter_nonexistent_targets(actions)
        assert kept == []

    def test_existing_real_file_is_kept(self) -> None:
        """真实存在的源码文件必须放行 —— 不能误伤正常进化。"""
        actions = [{
            "action": "improve_own_code",
            "target": "auto_evolve/engine/json_parser.py",
        }]
        kept = _FilterOnly()._prefilter_nonexistent_targets(actions)
        assert len(kept) == 1

    def test_non_source_actions_unaffected(self) -> None:
        """技能/伪程序等动作的 target 本就不是磁盘文件，不受影响。"""
        actions = [
            {"action": "create_skill", "target": "whatever"},
            {"action": "add_retry_rule", "target": "some_skill"},
        ]
        kept = _FilterOnly()._prefilter_nonexistent_targets(actions)
        assert len(kept) == 2

    def test_rsi_self_target_kept(self) -> None:
        """``rsi_self`` 是自指目标（由执行器解析），必须放行。"""
        actions = [{"action": "improve_own_code", "target": "rsi_self"}]
        kept = _FilterOnly()._prefilter_nonexistent_targets(actions)
        assert len(kept) == 1

    def test_target_py_is_gitignored(self) -> None:
        """target.py 必须被 gitignore 拦住（弱模型幻觉产物曾污染 81 笔提交）。

        注意：守护进程运行期间**仍会**在磁盘上生成 target.py（幻觉过滤是
        执行前防线，拦的是"落到 git 历史"，不是"拦磁盘写入"），
        所以不变式不是"文件不存在"，而是"**不会被提交**"。
        """
        import subprocess as _sp
        _r = _sp.run(
            ["git", "check-ignore", "-v", "target.py"],
            capture_output=True, text=True, cwd=str(_repo_root),
        )
        assert _r.returncode == 0, (
            "target.py 未被 gitignore —— 幻觉产物会再次进入提交历史"
        )
        _s = _sp.run(
            ["git", "status", "--short", "--", "target.py"],
            capture_output=True, text=True, cwd=str(_repo_root),
        )
        assert "target.py" not in _s.stdout.replace("!! target.py", ""), (
            f"target.py 出现在待提交列表: {_s.stdout!r}"
        )


class TestMentorDeletionHardGate:
    """导师删除硬门：删除没真发生 → 动作判失败 + 回滚。"""

    @staticmethod
    def _make_controller(tmp_root: Path):
        """造一个只用于调用删除硬门的最小控制器替身。"""
        ctrl = types.SimpleNamespace()
        ctrl._rollback_executed_change = types.MethodType(
            RSILoopController._rollback_executed_change, ctrl
        )
        return ctrl

    def test_symbol_still_present_is_rejected(self, tmp_path: Path) -> None:
        """导师要求删除的符号仍存在（含被掏空）→ 动作被判失败。"""
        # 造一个真实的 .py 文件，里面保留被要求删除的符号
        target_file = tmp_path / "json_parser.py"
        target_file.write_text(
            "class P:\n"
            "    def _try_llm_repair_layer(self):\n"
            "        return None\n",
            encoding="utf-8",
        )

        class _Act:
            def __init__(self, t):
                self.action = "improve_own_code"
                self.target = str(target_file)
                self.result = "成功"

        ctrl = self._make_controller(tmp_path)
        acted = []
        ctrl._rollback_executed_change = lambda t: acted.append(t)

        kept = RSILoopController._enforce_mentor_deletion_goal(
            ctrl,
            [_Act(str(target_file))],
            "请真正删除 json_parser.py::_try_llm_repair_layer 死代码（含 def 与方法体）",
        )
        assert kept == [], "符号仍在却被判为交付 —— 删除硬门失效"
        assert acted == [str(target_file)], "未触发回滚"

    def test_real_deletion_is_accepted(self, tmp_path: Path) -> None:
        """符号真的消失了 → 动作保留（不能把正确行为也拦掉）。"""
        target_file = tmp_path / "json_parser.py"
        target_file.write_text("class P:\n    pass\n", encoding="utf-8")

        class _Act:
            def __init__(self, t):
                self.action = "improve_own_code"
                self.target = str(target_file)
                self.result = "成功"

        ctrl = self._make_controller(tmp_path)
        kept = RSILoopController._enforce_mentor_deletion_goal(
            ctrl,
            [_Act(str(target_file))],
            "请真正删除 json_parser.py::_try_llm_repair_layer 死代码（含 def 与方法体）",
        )
        assert len(kept) == 1

    def test_non_deletion_goal_is_not_gated(self, tmp_path: Path) -> None:
        """非删除类目标不受硬门影响。"""
        target_file = tmp_path / "json_parser.py"
        target_file.write_text("def f():\n    return 1\n", encoding="utf-8")

        class _Act:
            def __init__(self, t):
                self.action = "improve_own_code"
                self.target = str(target_file)
                self.result = "成功"

        ctrl = self._make_controller(tmp_path)
        kept = RSILoopController._enforce_mentor_deletion_goal(
            ctrl, [_Act(str(target_file))],
            "优化 json_parser.py 的错误信息",
        )
        assert len(kept) == 1
