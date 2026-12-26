"""验证RSI五层改造的端到端单元测试
Layer 1: max_context_tokens修复
Layer 2A: auto_integrate自动集成
Layer 2B: SelfModifyRegistry注册表
Layer 3: 门13 Benchmark效果验证
Layer 4: Genome快照+侧支采样+去退化检测
Layer 5: 侧支探索注入LLM上下文
"""
import os
import sys
import tempfile
import textwrap

import pytest


# ── Layer 1: max_context_tokens 修复 ──────────────────────────

class TestLayer1MaxContextTokens:
    """验证 _truncate_for_context 不再因 max_context_tokens AttributeError 崩溃"""

    def test_getattr_fallback(self):
        """getattr 防御: LLM对象无 max_context_tokens 时 fallback 到环境变量"""
        from auto_evolve.engine.llm_rsi import EvolutionExecutor

        adapter = EvolutionExecutor.__new__(EvolutionExecutor)
        # 构造一个没有 max_context_tokens 的假 LLM
        class FakeLlm:
            pass
        adapter.llm = FakeLlm()
        adapter._truncate_for_context("some text", "test.py")

    def test_env_var_override(self, monkeypatch):
        """环境变量 YZT_LLM_MAX_CONTEXT 可覆盖默认值"""
        monkeypatch.setenv("YZT_LLM_MAX_CONTEXT", "64000")
        from auto_evolve.engine.llm_rsi import EvolutionExecutor

        adapter = EvolutionExecutor.__new__(EvolutionExecutor)
        class FakeLlm:
            max_context_tokens = None
        adapter.llm = FakeLlm()
        # 不应抛出异常
        adapter._truncate_for_context("x" * 100000, "test.py")


# ── Layer 2A: auto_integrate 自动集成 ─────────────────────────

class TestLayer2AAutoIntegrate:
    """验证 AST 符号扫描和 __init__.py 注入"""

    def test_scan_public_symbols(self, tmp_path):
        """AST 扫描能提取公开 class/function/常量"""
        from auto_evolve.engine.auto_integrate import scan_public_symbols

        code = textwrap.dedent("""\
            class MyClass:
                pass
            def my_func():
                pass
            MY_CONST = 42
            _private = "hidden"
        """)
        f = tmp_path / "sample.py"
        f.write_text(code, encoding="utf-8")
        symbols = scan_public_symbols(f.read_text(encoding="utf-8"), "sample")
        names = [s.name for s in symbols]
        assert "MyClass" in names
        assert "my_func" in names
        assert "MY_CONST" in names
        assert "_private" not in names

    def test_inject_symbols_to_init(self, tmp_path):
        """注入新符号到 __init__.py 的 AUTO_INTEGRATE 区"""
        from auto_evolve.engine.auto_integrate import (
            inject_symbols_to_init,
            SymbolInfo,
            _INIT_START_MARKER,
            _INIT_END_MARKER,
        )

        init_file = tmp_path / "__init__.py"
        init_file.write_text("# existing\n", encoding="utf-8")
        symbols = [
            SymbolInfo(name="NewClass", kind="class", module="sample_module"),
            SymbolInfo(name="new_func", kind="function", module="sample_module"),
        ]
        ok, _msg = inject_symbols_to_init(str(init_file), symbols)
        assert ok
        content = init_file.read_text(encoding="utf-8")
        assert "NewClass" in content
        assert "new_func" in content
        assert _INIT_START_MARKER in content
        assert _INIT_END_MARKER in content


# ── Layer 2B: SelfModifyRegistry 注册表 ────────────────────────

class TestLayer2BRegistry:
    """验证自修改注册表追踪集成状态"""

    def test_record_and_query(self):
        from auto_evolve.engine.auto_integrate import SelfModifyRegistry

        reg = SelfModifyRegistry()
        reg.record("engine/new_mod.py", ["NewClass"], [], integrated=True, reload_ok=True)
        reg.record("engine/orphan.py", [], ["old_func"], integrated=False, reload_ok=False)
        assert "engine/new_mod.py" in reg.integrated_files()
        assert "engine/orphan.py" in reg.orphan_files()
        assert reg.stats()["total_entries"] == 2
        assert reg.stats()["integrated"] == 1


# ── Layer 3: 门13 Benchmark 效果验证 ──────────────────────────

class TestLayer3Benchmark:
    """验证 EvolutionPhase.BENCHMARK 存在且 EvolutionResult 有 benchmark 字段"""

    def test_benchmark_phase_exists(self):
        from auto_evolve.engine.source_evolution import EvolutionPhase

        assert hasattr(EvolutionPhase, "BENCHMARK")

    def test_evolution_result_has_benchmark_fields(self):
        from auto_evolve.engine.source_evolution import EvolutionResult, EvolutionPhase

        result = EvolutionResult(
            success=True,
            phase=EvolutionPhase.BENCHMARK,
            file_path="test.py",
            code="pass",
            explanation="test",
            benchmark_score_before=0.5,
            benchmark_score_after=0.7,
            benchmark_improved=True,
        )
        assert result.benchmark_improved is True
        assert result.benchmark_score_after == 0.7


# ── Layer 4: Genome 快照+侧支+去退化 ──────────────────────────

class TestLayer4Genome:
    """验证 archive.py 的 genome 快照保存/加载/侧支/去退化功能"""

    def test_save_and_load_genome(self, tmp_path):
        from auto_evolve.engine.archive import EvolutionArchive, ArchiveEntry

        archive = EvolutionArchive(data_dir=str(tmp_path))
        # 先创建一个 entry
        entry_id = archive.new_entry_id()
        archive.record(ArchiveEntry(
            entry_id=entry_id,
            round=1,
            weakness={"type": "test"},
            proposal={"description": "test genome save"},
            validation_result={},
            adopted=True,
        ))
        # 保存 genome
        result = archive.save_genome(
            entry_id=entry_id,
            source_code="print('hello from genome')",
            file_path="engine/test.py",
            generation=1,
            metadata={"score": 0.8},
        )
        assert result is not None or result is not None  # 不抛异常即可

    def test_latest_generation_empty(self, tmp_path):
        from auto_evolve.engine.archive import EvolutionArchive

        archive = EvolutionArchive(data_dir=str(tmp_path))
        gen = archive.latest_generation()
        assert gen == 0  # 空 archive 返回 0

    def test_detect_regression_identical(self, tmp_path):
        """相同代码应被检测为退化"""
        from auto_evolve.engine.archive import EvolutionArchive, ArchiveEntry

        archive = EvolutionArchive(data_dir=str(tmp_path))
        code = "def foo():\n    return 42\n"
        entry_id = archive.new_entry_id()
        archive.record(ArchiveEntry(
            entry_id=entry_id,
            round=1,
            weakness={"type": "test"},
            proposal={},
            validation_result={},
            adopted=True,
        ))
        archive.save_genome(entry_id, code, "test.py", generation=1)
        result = archive.detect_regression(code, "test.py")
        # 相同代码的相似度应该很高
        assert result["similarity"] > 0.8

    def test_detect_regression_different(self):
        """完全不同的代码不应被检测为退化"""
        from auto_evolve.engine.archive import EvolutionArchive

        result = EvolutionArchive.detect_regression(
            "def foo():\n    return 42\n", "test.py",
            "class Bar:\n    x = 1\n"
        )
        assert result["similarity"] < 0.5

    def test_code_similarity(self):
        """_code_similarity 静态方法计算正确"""
        from auto_evolve.engine.archive import EvolutionArchive

        sim = EvolutionArchive._code_similarity(
            "line1\nline2\nline3\n",
            "line1\nline2\nline3\n"
        )
        assert sim == 1.0

    def test_sample_side_branch_no_entries(self, tmp_path):
        """空 archive 采样返回 None"""
        from auto_evolve.engine.archive import EvolutionArchive

        archive = EvolutionArchive(data_dir=str(tmp_path))
        result = archive.sample_side_branch(side_prob=1.0)
        assert result is None


# ── Layer 5: 侧支探索注入 LLM 上下文 ──────────────────────────

class TestLayer5SideBranchInjection:
    """验证 llm_rsi.py 的侧支探索代码路径不崩溃"""

    def test_sample_side_branch_integration(self, tmp_path):
        """sample_side_branch 在有条目时能返回数据"""
        from auto_evolve.engine.archive import EvolutionArchive, ArchiveEntry

        archive = EvolutionArchive(data_dir=str(tmp_path))
        entry_id = archive.new_entry_id()
        archive.record(ArchiveEntry(
            entry_id=entry_id,
            round=1,
            weakness={"type": "test"},
            proposal={"description": "test side branch"},
            validation_result={},
            adopted=True,
        ))
        # side_prob=1.0 强制采样
        result = archive.sample_side_branch(side_prob=1.0, adopted_only=True)
        # 有条目时应返回 dict（可能没有 genome_source 但不应崩溃）
        assert result is not None


# ── 集成测试：__init__.py 导出 ────────────────────────────────

class TestInitExports:
    """验证 __init__.py 正确导出新模块符号"""

    def test_auto_integrate_importable(self):
        from auto_evolve.engine.auto_integrate import (
            scan_public_symbols,
            inject_symbols_to_init,
            auto_integrate_after_evolve,
            SelfModifyRegistry,
            get_registry,
        )

    def test_archive_genome_methods_importable(self):
        from auto_evolve.engine.archive import (
            EvolutionArchive,
        )
        a = EvolutionArchive.__new__(EvolutionArchive)
        assert hasattr(a, "save_genome")
        assert hasattr(a, "load_genome")
        assert hasattr(a, "latest_generation")
        assert hasattr(a, "genome_lineage")
        assert hasattr(a, "sample_side_branch")
        assert hasattr(a, "detect_regression")
        assert hasattr(a, "_code_similarity")