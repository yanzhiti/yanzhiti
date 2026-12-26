# -*- coding: utf-8 -*-
"""回归测试：modify_source_diff 的 old_text 失配降级路径。

## 为什么要测这条路径

2026-12-21 实测：22 条真实任务里模型真正出手的 16 条全败，失败模式完全一致：
    old_text 未命中 → _regenerate_whole_file（整文件重生成，max_tokens=6000）
    → 大文件被截断丢公开 API → 门 3.5 API 回归保护拒绝（丢失方法 server_ready）
    → 动作 no-op → 回滚检查点 → acceptance_not_resolved

根因不是模型不会修，而是降级路径选错：真实任务目标文件 9KB~44KB，整文件
重生成必然截断。improve_own_code 路径早有大文件守卫转外科式按名编辑，但
modify_source_diff 路径没有 —— 本测试锁死这条接线。

## 验收口径
- 从 `_degrade_diff_miss` 决策入口驱动（_modify_source_diff 的两个失配分支
  都汇聚到这里），用真实文件系统读大小，不 mock 决策本身；
- 大文件失配 → 外科式按名编辑；小文件失配 → 原整文件重生成；上下文钳制
  → 强制外科式；
- 变异对照：把守卫的条件改回恒走 regenerate 后，大文件用例转红 —— 已实测。
"""
import pytest

from auto_evolve.engine.llm_rsi import EvolutionAction, EvolutionExecutor


class _StubExecutor(EvolutionExecutor):
    """只桩掉两个昂贵协作者（LLM 调用点 / 落地管线），决策逻辑走真实实现。"""

    def __init__(self, data_dir: str, *, clamped: bool = False):
        super().__init__(data_dir=data_dir)
        self.calls: list[str] = []
        self._clamped = clamped
        self.llm = object()  # 非 None，保证降级决策不被提前 return

    def _source_char_budget(self):
        if self._clamped:
            return 4000, True
        return 200000, False

    def _regenerate_whole_file(self, project_root, file_path, reason, cause):
        self.calls.append("regenerate")
        return "whole-file"

    def _surgical_improve_file(self, rel, hint, action, project_root):
        self.calls.append("surgical")
        return "surgical"


def _action() -> EvolutionAction:
    return EvolutionAction(
        action="modify_source_diff",
        target="src/yanzhiti/local_models/llamacpp.py",
        params={"file_path": "src/yanzhiti/local_models/llamacpp.py",
                "old_text": "不存在的文本", "new_text": "def fixed(): pass"},
        reason="修复 get_version 的 NameError",
    )


class TestDiffMissDegradesToSurgical:
    """大文件 old_text 失配必须转外科式编辑，不再整文件重生成。"""

    def _run(self, tmp_path, *, size_bytes: int, clamped: bool = False):
        rel = "src/yanzhiti/local_models/llamacpp.py"
        full = tmp_path / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text("x = 1\n" * size_bytes, encoding="utf-8")
        ex = _StubExecutor(str(tmp_path / "data"), clamped=clamped)
        res = ex._degrade_diff_miss(str(tmp_path), rel, _action(), "old_text 未命中")
        return ex, res

    def test_large_file_old_text_miss_goes_surgical(self, tmp_path):
        ex, res = self._run(tmp_path, size_bytes=4000)  # ~24KB > regen_guard 12000
        assert ex.calls == ["surgical"], (
            f"大文件失配应转外科式编辑，实际调用={ex.calls}"
        )
        assert res == "surgical"

    def test_small_file_old_text_miss_still_regenerates(self, tmp_path):
        ex, res = self._run(tmp_path, size_bytes=500)  # ~3KB < regen_guard
        assert ex.calls == ["regenerate"], (
            f"小文件失配应维持整文件重生成，实际调用={ex.calls}"
        )
        assert res == "whole-file"

    def test_clamped_context_forces_surgical_even_for_small_file(self, tmp_path):
        ex, res = self._run(tmp_path, size_bytes=500, clamped=True)
        assert ex.calls == ["surgical"], (
            "上下文被钳制时即便小文件也必须转外科式编辑（否则残片重生成必丢 API）"
        )

    def test_missing_file_falls_back_to_whole_file(self, tmp_path):
        """读不到文件（size=0）时保守走原整文件重生成，不误转外科。"""
        ex = _StubExecutor(str(tmp_path / "data"))
        ex._degrade_diff_miss(str(tmp_path), "no/such/file.py", _action(), "cause")
        assert ex.calls == ["regenerate"]
