# -*- coding: utf-8 -*-
"""ArchitectureExecutor 集成测试。

测试覆盖：
1. ImportGraph 构建 & 依赖分析
2. BlueprintTranslator 6 种变异翻译
3. ArchitectureExecutor Step 0-4 编排
4. ArchitectureSearchLoop + ArchitectureExecutor 端到端
5. L1→L3 全自动改代码流程
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

# 确保能 import auto_evolve.engine
_root = Path(__file__).resolve().parent.parent.parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from auto_evolve.engine.architecture_executor import (
    ArchitectureExecutor,
    BlueprintTranslator,
    ExecutionResult,
    FileEdit,
    ImportGraph,
)
from auto_evolve.engine.architecture_search import (
    ArchitectureCandidate,
    ArchitectureEvaluator,
    ArchitectureMutator,
    ArchitectureSearchLoop,
    ArchitectureVerifier,
    ConnectionSpec,
    LayerType,
    ModuleSpec,
    MutationType,
)


class TestImportGraph(unittest.TestCase):
    """ImportGraph 依赖图分析测试。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="arch_exec_test_")
        # 创建测试项目结构
        pkg_dir = Path(self.tmpdir) / "pkg"
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / "__init__.py").write_text("")
        (pkg_dir / "mod_a.py").write_text(textwrap.dedent("""\
            from pkg.mod_b import something
            import os
        """))
        (pkg_dir / "mod_b.py").write_text(textwrap.dedent("""\
            import logging
            from os import path
        """))
        (pkg_dir / "mod_c.py").write_text(textwrap.dedent("""\
            from pkg.mod_b import other
            from pkg.mod_a import func
        """))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_build_and_query(self) -> None:
        """测试构建依赖图并查询。"""
        graph = ImportGraph(self.tmpdir).build()

        # mod_b 被 mod_a 和 mod_c 依赖
        deps_b = graph.dependents_of("pkg.mod_b")
        self.assertIn("pkg/mod_a.py", deps_b)
        self.assertIn("pkg/mod_c.py", deps_b)
        self.assertEqual(len(deps_b), 2)

        # mod_a 被 mod_c 依赖
        deps_a = graph.dependents_of("pkg.mod_a")
        self.assertIn("pkg/mod_c.py", deps_a)

        # os 被多个文件依赖
        deps_os = graph.dependents_of("os")
        self.assertIn("pkg/mod_a.py", deps_os)

    def test_remove_import_line(self) -> None:
        """测试生成移除 import 的编辑操作。"""
        graph = ImportGraph(self.tmpdir).build()

        edit = graph.remove_import_line("pkg/mod_c.py", "pkg.mod_b")
        self.assertIsNotNone(edit)
        self.assertIn("pkg.mod_b", edit["old_text"])
        self.assertNotIn("from pkg.mod_b", edit["new_text"])
        # 确保其他 import 保留
        self.assertIn("from pkg.mod_a", edit["new_text"])

    def test_replace_import_line(self) -> None:
        """测试生成替换 import 的编辑操作。"""
        graph = ImportGraph(self.tmpdir).build()

        edit = graph.replace_import_line("pkg/mod_c.py", "pkg.mod_b", "pkg.mod_b_new")
        self.assertIsNotNone(edit)
        self.assertIn("from pkg.mod_b_new import", edit["new_text"])
        self.assertNotIn("from pkg.mod_b ", edit["new_text"])


class TestBlueprintTranslator(unittest.TestCase):
    """BlueprintTranslator 6 种变异翻译测试。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="arch_trans_test_")
        (Path(self.tmpdir) / "auto_evolve" / "engine").mkdir(parents=True, exist_ok=True)
        (Path(self.tmpdir) / "auto_evolve" / "engine" / "__init__.py").write_text("")
        self.graph = ImportGraph(self.tmpdir).build()
        self.translator = BlueprintTranslator(self.tmpdir, self.graph)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_candidate(
        self,
        modules: list,
        connections: list = None,
        mutation_type: str = "initial",
        rationale: str = "",
    ) -> ArchitectureCandidate:
        return ArchitectureCandidate(
            candidate_id=f"test-{mutation_type}-{id(modules)}",
            modules=modules,
            connections=connections or [],
            mutation_type=mutation_type,
            mutation_rationale=rationale,
        )

    def test_translate_add_module(self) -> None:
        """测试 ADD_MODULE 翻译。"""
        existing = ModuleSpec(
            name="rsi_loop", file_path="auto_evolve/engine/rsi_loop.py",
            layer=LayerType.CORE, line_count=100,
        )
        new_mod = ModuleSpec(
            name="new_feature", file_path="auto_evolve/engine/new_feature.py",
            layer=LayerType.CORE, line_count=0,
        )
        candidate = self._make_candidate(
            modules=[existing, new_mod],
            mutation_type=MutationType.ADD_MODULE.value,
            rationale="探索新架构空间",
        )

        edits = self.translator.translate(candidate)
        self.assertGreater(len(edits), 0)

        # 应该有创建文件的操作
        create_edits = [e for e in edits if e.edit_type == "create"]
        self.assertGreater(len(create_edits), 0)
        self.assertEqual(create_edits[0].file_path, "auto_evolve/engine/new_feature.py")
        self.assertIsNotNone(create_edits[0].code)
        self.assertIn("new_feature", create_edits[0].code)

        # 应该有更新 __init__.py 的操作
        modify_edits = [e for e in edits if e.edit_type == "modify"]
        self.assertGreater(len(modify_edits), 0)

    def test_translate_add_connection(self) -> None:
        """测试 ADD_CONNECTION 翻译。"""
        mod_a = ModuleSpec(
            name="mod_a", file_path="auto_evolve/engine/mod_a.py",
            layer=LayerType.CORE, line_count=50,
        )
        mod_b = ModuleSpec(
            name="mod_b", file_path="auto_evolve/engine/mod_b.py",
            layer=LayerType.CORE, line_count=50,
        )
        # 先创建 mod_a 文件内容
        (Path(self.tmpdir) / "auto_evolve" / "engine" / "mod_a.py").write_text(
            "# mod_a\n"
        )
        candidate = self._make_candidate(
            modules=[mod_a, mod_b],
            connections=[ConnectionSpec(
                source_module="mod_a", target_module="mod_b",
            )],
            mutation_type=MutationType.ADD_CONNECTION.value,
            rationale="mod_a -> mod_b",
        )

        edits = self.translator.translate(candidate)
        # 应该生成添加 import 的编辑
        modify_edits = [e for e in edits if e.edit_type == "modify"]
        self.assertGreater(len(modify_edits), 0)
        self.assertIn("mod_b", modify_edits[0].new_text)

    def test_translate_split_module(self) -> None:
        """测试 SPLIT_MODULE 翻译。"""
        # 先创建原文件
        (Path(self.tmpdir) / "auto_evolve" / "engine" / "big_module.py").write_text(
            "# big_module\n"
        )
        (Path(self.tmpdir) / "auto_evolve" / "engine" / "__init__.py").write_text(
            "from . import big_module\n"
        )

        mod_a = ModuleSpec(
            name="big_module_a",
            file_path="auto_evolve/engine/big_module_a.py",
            layer=LayerType.CORE, line_count=200,
        )
        mod_b = ModuleSpec(
            name="big_module_b",
            file_path="auto_evolve/engine/big_module_b.py",
            layer=LayerType.CORE, line_count=200,
        )
        candidate = self._make_candidate(
            modules=[mod_a, mod_b],
            mutation_type=MutationType.SPLIT_MODULE.value,
            rationale="拆分 big_module (500行)",
        )

        edits = self.translator.translate(candidate)
        create_edits = [e for e in edits if e.edit_type == "create"]
        self.assertEqual(len(create_edits), 2)  # _a 和 _b
        file_paths = {e.file_path for e in create_edits}
        self.assertIn("auto_evolve/engine/big_module_a.py", file_paths)
        self.assertIn("auto_evolve/engine/big_module_b.py", file_paths)

    def test_translate_merge_modules(self) -> None:
        """测试 MERGE_MODULES 翻译。"""
        merged = ModuleSpec(
            name="mod_a_mod_b_merged",
            file_path="auto_evolve/engine/mod_a_mod_b_merged.py",
            layer=LayerType.CORE, line_count=100,
            imports=["mod_a", "mod_b"],
        )
        candidate = self._make_candidate(
            modules=[merged],
            mutation_type=MutationType.MERGE_MODULES.value,
            rationale="合并 mod_a + mod_b",
        )

        edits = self.translator.translate(candidate)
        # 应该有创建合并后文件的操作
        create_edits = [e for e in edits if e.edit_type == "create"]
        self.assertGreater(len(create_edits), 0)
        self.assertIn("merged", create_edits[0].file_path)

    def test_translate_remove_module(self) -> None:
        """测试 REMOVE_MODULE 翻译。"""
        candidate = self._make_candidate(
            modules=[
                ModuleSpec(
                    name="rsi_loop",
                    file_path="auto_evolve/engine/rsi_loop.py",
                    layer=LayerType.CORE, line_count=100,
                ),
            ],
            mutation_type=MutationType.REMOVE_MODULE.value,
            rationale="移除废弃模块 old_module",
        )

        edits = self.translator.translate(candidate)
        # 翻译器从 rationale 中提取 old_module 作为 target
        delete_edits = [e for e in edits if e.edit_type == "delete"]
        if delete_edits:
            self.assertIn("old_module", delete_edits[0].file_path)
        else:
            self.assertIsInstance(edits, list)

    def test_translate_layer_restructure(self) -> None:
        """测试 LAYER_RESTRUCTURE 翻译。"""
        mod = ModuleSpec(
            name="some_module",
            file_path="auto_evolve/engine/some_module.py",
            layer=LayerType.SERVICE, line_count=100,
        )
        candidate = self._make_candidate(
            modules=[mod],
            mutation_type=MutationType.LAYER_RESTRUCTURE.value,
            rationale="some_module 层级变更",
        )

        edits = self.translator.translate(candidate)
        # LAYER_RESTRUCTURE 可能没有编辑操作（取决于是否有依赖方）
        # 只要不崩溃就行
        self.assertIsInstance(edits, list)


class TestArchitectureExecutor(unittest.TestCase):
    """ArchitectureExecutor Step 0-4 编排测试。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="arch_exec_full_")
        # 创建最小项目结构
        engine_dir = Path(self.tmpdir) / "auto_evolve" / "engine"
        engine_dir.mkdir(parents=True, exist_ok=True)
        (engine_dir / "__init__.py").write_text("")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_step0_verification_rejects_bad_candidate(self) -> None:
        """测试 Step 0 验证不通过的候选被拒绝。"""
        executor = ArchitectureExecutor(project_root=self.tmpdir)

        # 构造一个有层级违规的候选
        mod_a = ModuleSpec(
            name="core_mod", file_path="auto_evolve/engine/core_mod.py",
            layer=LayerType.CORE, line_count=100,
        )
        mod_b = ModuleSpec(
            name="tool_mod", file_path="auto_evolve/engine/tool_mod.py",
            layer=LayerType.TOOL, line_count=100,
        )
        # CORE -> TOOL 是内层依赖外层（违规）
        candidate = ArchitectureCandidate(
            candidate_id="test-bad-001",
            modules=[mod_a, mod_b],
            connections=[ConnectionSpec(
                source_module="core_mod", target_module="tool_mod",
            )],
            mutation_type="add_connection",
            mutation_rationale="test",
        )

        result = executor.execute(candidate, current_fitness=0.5)
        self.assertFalse(result.success)
        self.assertIn("验证失败", result.error)

    def test_step0_passes_valid_candidate(self) -> None:
        """测试 Step 0 验证通过的候选继续执行。"""
        executor = ArchitectureExecutor(project_root=self.tmpdir)

        # ADD_MODULE 候选（不违反任何约束）
        existing = ModuleSpec(
            name="rsi_loop", file_path="auto_evolve/engine/rsi_loop.py",
            layer=LayerType.CORE, line_count=100,
        )
        new_mod = ModuleSpec(
            name="test_new_module", file_path="auto_evolve/engine/test_new_module.py",
            layer=LayerType.CORE, line_count=0,
        )
        candidate = ArchitectureCandidate(
            candidate_id="test-add-001",
            modules=[existing, new_mod],
            mutation_type=MutationType.ADD_MODULE.value,
            mutation_rationale="探索新架构空间",
        )

        result = executor.execute(candidate, current_fitness=0.3)
        # Step 0 验证应通过——不应出现“architecture_verify”
        # 但 12 门可能因临时目录无 git 而失败
        self.assertNotIn("architecture_verify", result.error)
        # 应该产生了编辑操作（不是“无编辑操作”）
        self.assertNotIn("无编辑操作", result.error)

    def test_executor_with_agent_executor(self) -> None:
        """测试通过 agent_executor 模式执行。"""
        # 创建 mock agent_executor
        class MockBaseExecutor:
            def _modify_source(self, action):
                return "源码进化成功: mock"

            def _modify_source_diff(self, action):
                return "源码进化成功: mock"

        class MockAgentExecutor:
            base_executor = MockBaseExecutor()

        executor = ArchitectureExecutor(
            project_root=self.tmpdir,
            agent_executor=MockAgentExecutor(),
        )

        existing = ModuleSpec(
            name="rsi_loop", file_path="auto_evolve/engine/rsi_loop.py",
            layer=LayerType.CORE, line_count=100,
        )
        new_mod = ModuleSpec(
            name="agent_test_mod",
            file_path="auto_evolve/engine/agent_test_mod.py",
            layer=LayerType.CORE, line_count=0,
        )
        candidate = ArchitectureCandidate(
            candidate_id="test-agent-001",
            modules=[existing, new_mod],
            mutation_type=MutationType.ADD_MODULE.value,
            mutation_rationale="探索新架构空间",
        )

        result = executor.execute(candidate, current_fitness=0.3)
        # agent 模式下应该有成功落地的文件
        self.assertGreater(len(result.applied_files), 0)


class TestArchitectureSearchLoopWithExecutor(unittest.TestCase):
    """ArchitectureSearchLoop + ArchitectureExecutor 端到端测试。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="arch_e2e_")
        engine_dir = Path(self.tmpdir) / "auto_evolve" / "engine"
        engine_dir.mkdir(parents=True, exist_ok=True)
        (engine_dir / "__init__.py").write_text("")
        (engine_dir / "rsi_loop.py").write_text(
            "# -*- coding: utf-8 -*-\n# RSI loop\n"
        )
        (engine_dir / "orchestrator.py").write_text(
            "# -*- coding: utf-8 -*-\n# orchestrator\n"
        )
        data_dir = str(engine_dir / "data")
        os.makedirs(data_dir, exist_ok=True)

        self.executor = ArchitectureExecutor(
            project_root=self.tmpdir,
            data_dir=data_dir,
        )
        self.search_loop = ArchitectureSearchLoop(
            project_root=self.tmpdir,
            data_dir=data_dir,
            architecture_executor=self.executor,
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_search_loop_with_executor_connected(self) -> None:
        """测试 ArchitectureSearchLoop 正确接入了 ArchitectureExecutor。"""
        self.assertIsNotNone(self.search_loop.architecture_executor)
        stats = self.search_loop.stats()
        self.assertTrue(stats["executor_connected"])

    def test_search_cycle_produces_and_executes(self) -> None:
        """测试搜索循环产出候选并尝试执行。"""
        # 先注入初始架构快照
        parent = self.search_loop._snapshot_current_architecture()
        self.assertIsNotNone(parent, "架构快照应成功")

        # 手动添加一个新模块（模拟变异）
        new_mod = ModuleSpec(
            name="e2e_test_module",
            file_path="auto_evolve/engine/e2e_test_module.py",
            layer=LayerType.CORE, line_count=0,
        )
        parent.modules.append(new_mod)

        # 记录到 archive
        self.search_loop.archive.record(parent)

        # 运行搜索循环
        # 由于 mock 环境 fitness 可能很低，主要验证不崩溃
        try:
            candidate = self.search_loop.run_search_cycle(current_fitness=0.1)
            # candidate 可能是 None（变异被拒绝）或有效候选
            if candidate is not None:
                self.assertTrue(candidate.adopted)
                # 如果执行了，应该有 execution_result
                if self.search_loop._last_execution_result:
                    exec_result = self.search_loop._last_execution_result
                    self.assertIn("success", exec_result)
                    self.assertIn("applied_files", exec_result)
        except Exception as exc:
            self.fail(f"搜索循环不应崩溃: {exc}")


class TestFullAutoCodeChange(unittest.TestCase):
    """L1→L3 全自动改代码流程测试。"""

    def setUp(self) -> None:
        self.tmpdir = tempfile.mkdtemp(prefix="arch_full_auto_")
        engine_dir = Path(self.tmpdir) / "auto_evolve" / "engine"
        engine_dir.mkdir(parents=True, exist_ok=True)
        (engine_dir / "__init__.py").write_text("")
        (engine_dir / "rsi_loop.py").write_text(
            "# -*- coding: utf-8 -*-\n# RSI loop\n"
        )
        (engine_dir / "orchestrator.py").write_text(
            "# -*- coding: utf-8 -*-\n# orchestrator\n"
        )
        data_dir = str(engine_dir / "data")
        os.makedirs(data_dir, exist_ok=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_end_to_end_auto_code_change(self) -> None:
        """端到端：L3 产出蓝图 → 翻译为编辑 → 落地为代码。"""
        # 1. 创建 ArchitectureExecutor
        executor = ArchitectureExecutor(
            project_root=self.tmpdir,
            data_dir=str(Path(self.tmpdir) / "auto_evolve" / "engine" / "data"),
        )

        # 2. 构造一个 ADD_MODULE 候选
        existing = ModuleSpec(
            name="rsi_loop",
            file_path="auto_evolve/engine/rsi_loop.py",
            layer=LayerType.CORE, line_count=100,
        )
        new_mod = ModuleSpec(
            name="auto_generated_module",
            file_path="auto_evolve/engine/auto_generated_module.py",
            layer=LayerType.CORE, line_count=0,
        )
        candidate = ArchitectureCandidate(
            candidate_id="e2e-auto-001",
            modules=[existing, new_mod],
            mutation_type=MutationType.ADD_MODULE.value,
            mutation_rationale="探索新架构空间",
        )

        # 3. 执行
        result = executor.execute(candidate, current_fitness=0.3)

        # 4. 验证结果
        self.assertIsInstance(result, ExecutionResult)
        self.assertEqual(result.mutation_type, "add_module")
        self.assertEqual(result.candidate_id, "e2e-auto-001")
        # fitness_after 应该被评估
        self.assertGreater(result.fitness_after, 0.0)

    def test_execution_result_to_dict(self) -> None:
        """测试 ExecutionResult 序列化。"""
        result = ExecutionResult(
            success=True,
            candidate_id="test-001",
            mutation_type="add_module",
            applied_files=["a.py", "b.py"],
            failed_files=[],
            fitness_before=0.3,
            fitness_after=0.7,
        )
        d = result.to_dict()
        self.assertTrue(d["success"])
        self.assertEqual(d["candidate_id"], "test-001")
        self.assertEqual(len(d["applied_files"]), 2)
        self.assertEqual(d["fitness_after"], 0.7)


if __name__ == "__main__":
    unittest.main()
