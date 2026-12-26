"""自进化引擎关键模块的**冒烟 / 契约测试**。

## 为什么必须有这个文件（2026-10-07 事故驱动的硬结论）

审计发现：`json_parser` / `skill_atoms` / `agent_dev` 这三个**被进化反复破坏**的模块，
在 `tests/` 下的引用数**全为 0** —— 零测试覆盖。后果是：

- 坏进化 `a63acea` 把 `JsonParserPipeline.parse()` 的容错层掏空成空壳，
  严格解析失败时**隐式返回 None**；
- 坏进化 `b93e925` 用富 schema 关键字构造 `SkillAtom`，而 dataclass 不收那些字段
  也没传必填 `id` → `SkillLibrary()` **实例化即 TypeError**，守护启动即崩；
- 两者都**通过了全部 12 道门**（编译/符号保全/未定义名/空壳/self成员全部放行），
  连「导入验证」也拦不住——import 成功，只有真正**调用/实例化**才炸。

即：12 道门查的是「源码形状」，而真实破坏发生在「运行时调用契约」。
**没有测试覆盖 = 裁判再准也咬不住它**。本文件补的就是这一维：
对关键类做**实例化冒烟**、对关键入口做**行为断言**，让运行时契约破坏变成可测失败。

判据（来自事故）：
    parse() 对合法 JSON 必须返回非 None 的 ParseResult（不能隐式 None）；
    SkillLibrary() 必须能实例化且原子带 id（否则 register_atom 按 id 建索引失效）；
    引擎 get_engine() 必须能初始化（守护启动前提）。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest


# ==================================================================
# json_parser —— 防「parse() 掏空后隐式返回 None」
# ==================================================================
class TestJsonParserContract:
    def test_pipeline_instantiates(self):
        from auto_evolve.engine.json_parser import JsonParserPipeline
        assert JsonParserPipeline() is not None

    def test_parse_valid_json_returns_result(self):
        """合法 JSON 必须解析成功且 data 非 None。

        这是坏进化 a63acea 的直接判据：该进化把容错层删成空壳后，
        parse() 对某些输入隐式返回 None，调用方 `result.data` 直接 AttributeError。
        """
        from auto_evolve.engine.json_parser import JsonParserPipeline
        p = JsonParserPipeline()
        res = p.parse('[1, 2, 3]')
        assert res is not None, "parse() 返回 None —— 容错层可能被掏空"
        assert hasattr(res, "data"), "返回值不是 ParseResult（契约破坏）"
        assert res.data == [1, 2, 3], f"合法 JSON 解析结果不对: {res.data!r}"

    def test_parse_dict_returns_result(self):
        from auto_evolve.engine.json_parser import JsonParserPipeline
        p = JsonParserPipeline()
        res = p.parse('{"k": "v"}', expected_type=dict)
        assert res is not None, "parse() 返回 None"
        assert getattr(res, "data", None) == {"k": "v"}, f"dict 解析不对: {res!r}"

    def test_parse_fenced_json_does_not_crash(self):
        """```json 围栏包裹是LLM 输出的常见形态，容错层必须能处理。"""
        from auto_evolve.engine.json_parser import JsonParserPipeline
        p = JsonParserPipeline()
        res = p.parse('```json\n[1,2]\n```')
        assert res is not None, "围栏 JSON 触发隐式 None（容错层被掏空？）"

    # ---- 容错层真的被掏空的判据（事故 a63acea）----
    # 严格 JSON 路径（strict）在坏版本里仍正常，故只测严格 JSON 会假绿
    # （2026-10-07 实测踩到：坏样本对 [1,2,3] 照常返回，测试全绿）。
    # 坏掉的正是Layer 2/3（lenient/regex），必须用**非标准 JSON** 才打得到。
    #
    # 只断言实现**真实承诺**的容错范围（读 _lenient_json_parse 确认）：
    #   - 尾随逗号 → 修好（strategy=lenient，data 正确）✅
    #   - 中文标点 → 修好 ✅
    #   - 单引号   → **设计上不修**（代码注释：不全局替换，字符串内容可能含单引号），
    #     故好版本也返回 None —— 断言它会「抓到」好版本，属于我早前写错的过宽断言。
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ('[1, 2, ]', [1, 2]),                # list 尾随逗号
            ('[1, 2, 3, ]', [1, 2, 3]),
        ],
    )
    def test_lenient_json_is_recovered(self, raw, expected):
        """非标准 JSON（尾随逗号）必须被容错层救回——被掏空时这里返回 None。"""
        from auto_evolve.engine.json_parser import JsonParserPipeline
        p = JsonParserPipeline()
        res = p.parse(raw)
        assert res is not None, (
            f"非标准 JSON {raw!r} 解析返回 None —— "
            f"容错层(Layer2/3/4) 很可能被掏空（事故 a63acea 的形态）")
        assert getattr(res, "data", None) == expected, \
            f"{raw!r} 容错结果不对: {getattr(res, 'data', None)!r}"
        # 2026-12-23：尾随逗号的修复已前置到 Layer1 之前（
        # _repair_trailing_commas_and_unquoted_keys）→ strategy_used 现在是 "strict"。
        # 断言只要求「走了成功路径、不是 failed / 正则脆抽」，重点是上面两条
        #（None 与 data 正确）对「容错层被掏空」的守卫。
        assert getattr(res, "strategy_used", "") in ("lenient", "strict"), \
            f"{raw!r} 未走容错路径（strategy={getattr(res, 'strategy_used', '?')}）"

    def test_lenient_fixes_chinese_punctuation(self):
        """中文标点是LLM 输出的高频形态，容错层应能修复。"""
        from auto_evolve.engine.json_parser import JsonParserPipeline
        p = JsonParserPipeline()
        res = p.parse('[1，2，3]')          # 全角逗号
        assert res is not None and getattr(res, "data", None) == [1, 2, 3], \
            f"全角逗号未被修复: {getattr(res, 'data', None)!r}"

    def test_parse_result_has_to_dict(self):
        from auto_evolve.engine.json_parser import JsonParserPipeline
        p = JsonParserPipeline()
        res = p.parse('[1]')
        assert res is not None
        d = res.to_dict()
        assert isinstance(d, dict), "to_dict() 未返回 dict"


# ==================================================================
# skill_atoms —— 防「dataclass 关键字契约破坏导致实例化崩溃」
# ==================================================================
class TestSkillAtomsContract:
    def test_skill_atom_requires_id(self):
        """SkillAtom 必须带 id —— register_atom 按 id 建索引，缺 id 则能力库失效。"""
        from auto_evolve.engine.skill_atoms import SkillAtom
        with pytest.raises(TypeError):
            SkillAtom(name="x", domain="y")  # 缺必填 id 应报错

    def test_skill_library_instantiates(self):
        """坏进化 b93e925 使这一行抛 TypeError（unexpected keyword 'description'）。"""
        from auto_evolve.engine.skill_atoms import SkillLibrary
        lib = SkillLibrary()
        assert lib is not None

    def test_skill_library_has_base_atoms_with_ids(self):
        from auto_evolve.engine.skill_atoms import SkillLibrary
        lib = SkillLibrary()
        # 注意：atom_count 是 @property（不是方法）
        assert lib.atom_count > 0, "基础原子集为空（_init_base_atoms 可能被掏空）"
        # 每个原子都必须有非空 id，否则查找/去重/继承全部失效
        atoms = lib.top_atoms(n=100)
        assert atoms, "top_atoms 返回空"
        for a in atoms:
            assert getattr(a, "id", ""), f"原子 {getattr(a, 'name', '?')} 缺 id"

    def test_register_atom_roundtrip(self):
        from auto_evolve.engine.skill_atoms import SkillLibrary, SkillAtom
        lib = SkillLibrary()
        atom = SkillAtom(id="atom-smoke-1", name="smoke", domain="test")
        lib.register_atom(atom)
        got = lib.get_atom("atom-smoke-1")
        assert got is not None, "register_atom 后get_atom 取不到（id 索引失效）"
        assert got.name == "smoke"


# ==================================================================
# agent_dev —— 防「self 成员未初始化 / 签名接线断裂」
# ==================================================================
class TestAgentDevContract:
    def test_executor_class_importable(self):
        import auto_evolve.engine.agent_dev as m
        assert hasattr(m, "AgentSourceEvolutionExecutor"), \
            "AgentSourceEvolutionExecutor 不存在（模块被进化掏空？）"

    def test_run_agent_feature_signature_accepts_hint(self):
        """_run_agent_feature(action, hint, progress) —— 历史上被误改成
        收error=/prompt= 关键字，导致生产路径必然 TypeError。"""
        import inspect

        import auto_evolve.engine.agent_dev as m
        sig = inspect.signature(m.AgentSourceEvolutionExecutor._run_agent_feature)
        params = set(sig.parameters)
        assert "hint" in params, f"签名缺 hint 参数，实得 {sorted(params)}"
        # 旧错法传的是 error=/prompt=，签名里不该有这些
        assert "error" not in params, "签名残留 error 关键字（旧错法痕迹）"

    def test_root_cause_fix_does_not_pass_unknown_kwargs(self):
        """_root_cause_fix 曾调用 _run_agent_feature(strategy, error=..., prompt=...)
        而签名不收这些关键字 → 该路径历史上从未跑通。"""
        import ast
        import inspect

        import auto_evolve.engine.agent_dev as m
        src = inspect.getsource(m.AgentSourceEvolutionExecutor._root_cause_fix)
        tree = ast.parse(src.strip())
        target_sig = inspect.signature(m.AgentSourceEvolutionExecutor._run_agent_feature)
        accepts = set(target_sig.parameters)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "_run_agent_feature"):
                kws = {k.arg for k in node.keywords if k.arg}
                bad = kws - accepts
                assert not bad, f"_run_agent_feature 被传入未声明关键字: {bad}"

    def test_production_executor_inherits_fitness_judge(self):
        """守护真正用的类必须能拿到真fitness 裁判。

        坑（2026-10-07 实测）：真裁判初始化写在父类 SourceCodeEvolutionExecutor，
        而 AgentSourceEvolutionExecutor.__init__ **不调 super().__init__()**（独立初始化），
        导致设了 YZT_EVOLVE_FITNESS_JUDGE=1 时生产执行器的 _fitness_judge 恒为 None
        ——「类自身有代码」但「生产调用点没接上」。
        """
        import auto_evolve.engine.agent_dev as m
        ex = m.AgentSourceEvolutionExecutor(".")
        # 属性必须存在（否则门 5.9 的 self._fitness_judge 会 AttributeError）
        assert hasattr(ex, "_fitness_judge"), \
            "AgentSourceEvolutionExecutor 缺 _fitness_judge 属性（门5.9 会 AttributeError）"

    def test_fitness_judge_actually_binds_when_switch_on(self):
        """**开关打开时裁判必须真的就位** —— 抓「静默降级」这个最危险形态。

        变异对照实测：把子类里的 `from .fitness_judge import FitnessJudge`
        改指向不存在的模块后，import 异常被 except 吞掉、judge 静默变None，
        而只断言「judge is None（默认关）」的测试**会全绿** —— 典型的假绿。
        故这里必须**开开关**后断言 judge 非 None。
        """
        import importlib
        import os
        import sys

        from auto_evolve.engine.fitness_judge import FAST_TEST_DIR

        os.environ["YZT_EVOLVE_FITNESS_JUDGE"] = "1"
        try:
            import auto_evolve.engine.agent_dev as m
            importlib.reload(m)          # 让 __init__ 重新读环境变量
            ex = m.AgentSourceEvolutionExecutor(".")
            assert ex._fitness_judge is not None, (
                "YZT_EVOLVE_FITNESS_JUDGE=1 但裁判未就位 —— "
                "多半是构造代码被摘/ import 失败被 except 吞掉（静默降级）")
            #裁判必须真能用（能读到基线），不是空壳对象。
            # 显式指定 fast 档：baseline() 的默认档由test_baseline_defaults_to_fast_not_full
            # 单独守护，此处不依赖默认值（reload 顺序会影响默认值观察）。
            base = ex._fitness_judge.baseline(test_path=FAST_TEST_DIR)
            assert base is not None, "裁判对象存在但读不到基线（空壳？）"
        finally:
            os.environ.pop("YZT_EVOLVE_FITNESS_JUDGE", None)
            importlib.reload(importlib.import_module("auto_evolve.engine.agent_dev"))

    def test_fitness_judge_wiring_present_in_production_path(self):
        """生产类里必须真的存在「构造裁判」的代码（防再次被静默摘掉）。"""
        import inspect

        import auto_evolve.engine.agent_dev as m
        src = inspect.getsource(m.AgentSourceEvolutionExecutor.__init__)
        assert "FitnessJudge" in src, \
            "AgentSourceEvolutionExecutor.__init__ 不再构造 FitnessJudge —— " \
            "子类不调 super().__init__()，裁判接线会静默失效"
        assert "YZT_EVOLVE_FITNESS_JUDGE" in src, \
            "裁判开关判断被摘掉，YZT_EVOLVE_FITNESS_JUDGE 将失效"


# ==================================================================
# harness / fitness —— 两条新路的最小契约
# ==================================================================
class TestNewLayersContract:
    def test_harness_module_importable(self):
        """harness 模块及最小公开 API 可导入（原 HarnessEvolution 类已重构为函数式 API）。"""
        from auto_evolve.engine import harness_evolution as h
        assert callable(h.preregister_variant)
        assert callable(h.evaluate_variant)
        assert callable(h.apply_prompt_variant)
        assert callable(h.rollback_variant)

    def test_fitness_judge_importable(self):
        from auto_evolve.engine.fitness_judge import FitnessJudge
        assert FitnessJudge is not None

    def test_fitness_verdict_gate_is_fail_closed(self):
        """裁判对「跑不出结果」必须 fail-closed（REJECT/UNKNOWN），绝不默认放行。"""
        from auto_evolve.engine.fitness_judge import FitnessJudge
        j = FitnessJudge(".", enabled=True)
        res = j.evaluate(baseline_fails=set(), mode="full",
                         test_path="tests/unit/__不存在的路径__", timeout=30)
        assert not res.ok, "评测失败却声称 ok=True"
        assert res.verdict in ("REJECT", "UNKNOWN"), \
            f"评测失败时裁决应为 REJECT/UNKNOWN，实得 {res.verdict}"


class TestNoTempFilesInSourceTree:
    """编译门不得把临时 .py 落在源码树里。

    事故（2026-10-07）：``CompilationGuard._check_import`` 用
    ``tempfile.NamedTemporaryFile(dir=project_root, suffix=".py", delete=False)``
    在**项目根**创建临时文件，只靠 ``finally: os.unlink`` 清理 ——
    进程被强杀（宿主回收 / SIGKILL）时 finally 不执行，文件永久残留。
    实测在项目根积累了 4 个 23KB~104KB 的源码副本，还触发 safe-delete 钩子。
    """

    def test_check_import_does_not_write_into_project_root(self, tmp_path, monkeypatch):
        """编译门的临时文件**必须建在系统临时目录**，不能建在项目根。

        断言方式说明（2026-10-07 踩坑修正）：
        原先断言「跑完 _check_import 后项目根没有新 tmp*.py」——
        **抓不住变异**：因为正常路径下 `finally: os.unlink` 会删掉，
        泄漏只发生在进程被强杀（finally 不执行）时，单元测试无法自然复现。
        变异对照时把 dir= 加回去，测试依然全绿 → 假绿。
        正确判据是**临时文件路径本身**：监控 NamedTemporaryFile 的 dir 参数。
        """
        from auto_evolve.engine import compilation_guard as cg

        created: list[str] = []
        _orig = tempfile.NamedTemporaryFile

        def _spy(*args, **kwargs):
            created.append(str(kwargs.get("dir", "")))
            # 不真的落盘（交给被测代码的 finally 处理）
            return _orig(*args, **kwargs)

        monkeypatch.setattr(cg.tempfile, "NamedTemporaryFile", _spy)

        root = tmp_path / "proj"
        root.mkdir()
        guard = cg.CompilationGuard(str(root))
        guard._check_import("some/module.py", "print(1)\n")

        assert created, "未捕获到临时文件创建（_check_import 可能未走该分支）"
        for d in created:
            assert Path(d).resolve() != root.resolve(), (
                f"临时文件被建在项目根内（dir={d}）—— 进程被强杀时会永久残留，"
                f"必须用系统临时目录")

    def test_stale_tmp_files_are_cleaned_on_init(self, tmp_path):
        """旧版残留的 tmp*.py 应在初始化时被清理。"""
        import time

        from auto_evolve.engine.compilation_guard import CompilationGuard
        root = tmp_path / "proj"
        root.mkdir()
        stale = root / "tmpold1234.py"
        fresh = root / "tmpnew5678.py"
        stale.write_text("# stale", encoding="utf-8")
        fresh.write_text("# fresh", encoding="utf-8")
        old_ts = time.time() - 7200
        os.utime(stale, (old_ts, old_ts))     # 2 小时前→ 陈旧

        CompilationGuard(str(root))

        assert not stale.exists(), "陈旧的旧版残留 tmp*.py 未被清理"
        assert fresh.exists(), "新鲜的同名文件被误删了（清理条件过宽）"

    def test_cleanup_keeps_fresh_matching_files(self, tmp_path):
        """年龄不足的文件必须保留 —— 避免误删用户自建的 tmp*.py。"""
        from auto_evolve.engine.compilation_guard import CompilationGuard
        root = tmp_path / "proj"
        root.mkdir()
        keep = root / "tmpkeep9999.py"
        keep.write_text("# keep", encoding="utf-8")
        CompilationGuard(str(root))
        assert keep.exists(), "未过期的 tmp*.py 被误删"

    def test_cleanup_ignores_non_matching_names(self, tmp_path):
        """只清理 `tmp + 6~10 位随机字符 + .py`，其他文件不动。"""
        import time

        from auto_evolve.engine.compilation_guard import CompilationGuard
        root = tmp_path / "proj"
        root.mkdir()
        keep = root / "tmp.py"              # 不匹配（无随机段）
        keep2 = root / "my_tmp_helper.py"   # 不匹配（前缀）
        for p in (keep, keep2):
            p.write_text("# keep", encoding="utf-8")
            old = time.time() - 7200
            os.utime(p, (old, old))
        CompilationGuard(str(root))
        assert keep.exists(), "tmp.py 不该被清理（不是旧版命名形态）"
        assert keep2.exists(), "my_tmp_helper.py 不该被清理"


class TestFitnessTieredJudge:
    """两档裁判（快速/全量/held-out）的分档基线隔离。

    背景（2026-10-07）：全量档实测 5050 用例 / 11分42秒，而快速档
    tests/unit/auto_evolve 只有 36 用例 / 约 21 秒 —— 702 倍差距。
    全量档放进每轮同步路径会把进化循环拖死，故必须分档。
    """

    def test_each_scope_gets_its_own_baseline_file(self):
        """**每档必须有各自的基线文件** —— 混用会导致假 ACCEPT。"""
        from auto_evolve.engine.fitness_judge import (
            FitnessJudge, FULL_TEST_DIR, FAST_TEST_DIR, HELDOUT_TEST_DIR,
        )
        j = FitnessJudge(".", enabled=True)
        paths = {
            FULL_TEST_DIR: j.baseline_path_for(FULL_TEST_DIR),
            FAST_TEST_DIR: j.baseline_path_for(FAST_TEST_DIR),
            HELDOUT_TEST_DIR: j.baseline_path_for(HELDOUT_TEST_DIR),
        }
        uniq = set(paths.values())
        assert len(uniq) == 3, \
            f"三档基线路径必须互不相同，实得 {len(uniq)} 个：{uniq}"
        for scope, p in paths.items():
            assert os.path.basename(p).startswith("baseline_"), \
                f"基线文件名应带 baseline_ 前缀：{p}"

    def test_default_mode_is_fast_not_full(self):
        """默认必须是 fast 档 —— full 档每轮 11 分钟会把循环拖死。"""
        import inspect

        from auto_evolve.engine.fitness_judge import FitnessJudge
        sig = inspect.signature(FitnessJudge.evaluate)
        assert sig.parameters["mode"].default == "fast", \
            f"evaluate 默认档位应为 fast，实得 {sig.parameters['mode'].default}"

    def test_scope_constants_point_at_real_dirs(self):
        """档位常量必须指向真实存在的测试目录（写错就等于静默零覆盖）。"""
        from auto_evolve.engine.fitness_judge import (
            FAST_TEST_DIR, FULL_TEST_DIR, HELDOUT_TEST_DIR,
        )
        for d in (FULL_TEST_DIR, FAST_TEST_DIR, HELDOUT_TEST_DIR):
            assert os.path.isdir(d), f"档位目录不存在: {d}"

    def test_fast_scope_is_much_smaller_than_full(self):
        """快速档必须显著小于全量，否则分档没有意义（成本约束）。"""
        from auto_evolve.engine.fitness_judge import FAST_TEST_DIR, FULL_TEST_DIR

        def count(root: str) -> int:
            n = 0
            for dirpath, _d, files in os.walk(root):
                n += sum(1 for f in files
                         if f.startswith("test_") and f.endswith(".py"))
            return n

        n_fast = count(FAST_TEST_DIR)
        n_full = count(FULL_TEST_DIR)
        assert n_fast > 0, "快速档没有测试文件（等于静默零覆盖）"
        # 合并基线中 auto_evolve 用例增长到 116 / 全量 417（约 27.8%），仍显著小于全量；
        # 保留「快速档必须远小于全量」的成本护栏，阈值按当前实测重标定为 < 1/3。
        assert n_fast * 3 < n_full, (
            f"快速档（{n_fast} 文件）相对全量（{n_full} 文件）不够小，"
            f"分档无法降低每轮成本")

    def test_production_gate_uses_fast_mode(self):
        """门5.9 必须走 fast 档，且 ACCEPT 后才做 held-out 复核。"""
        import inspect

        from auto_evolve.engine.source_evolution import (
            SourceCodeEvolutionExecutor as S,
        )
        # 门管线主体在 _evolve_inner（evolve() 是失败记账包装层，2026-12-07 拆分）
        # → 必须看真主体，同时确认包装层真的调了它。
        assert "_evolve_inner" in inspect.getsource(S.evolve), \
            "evolve() 不再调 _evolve_inner —— 下面这段断言看错对象"
        src = inspect.getsource(S._evolve_inner)
        assert 'evaluate(mode="fast")' in src, \
            "门5.9 未使用 fast 档（会把每轮拖到十几分钟）"
        assert '"heldout"' in src, \
            "快速档 ACCEPT 后缺 held-out 复核（防快速档视野内的假象）"

    def test_full_mode_requires_explicit_opt_in(self):
        """full 档必须显式 allow_full=True —— 它有两个已实测的坑。

        坑①：11 分 42 秒，会拖死进化循环；
        坑②：守护长期进程内出现过 0.003 秒返回 tests=0 的静默失败。
        误用必须**显式暴露**（REJECT），不能静默降级。
        """
        from auto_evolve.engine.fitness_judge import FitnessJudge
        j = FitnessJudge(".", enabled=True)
        r = j.evaluate(mode="full")           # 未传 allow_full
        assert r.verdict == "REJECT" and not r.ok, \
            f"full 档未显式许可时应 REJECT，实得 {r.verdict} ok={r.ok}"

    def test_baseline_defaults_to_fast_not_full(self):
        """``baseline()`` 默认必须是 fast 档。

        踩坑记录：早先默认 test_path=FULL_TEST_DIR，导致随手调一次
        ``baseline()`` 就触发 11 分钟全量跑（并使依赖它的测试变红）。
        """
        import inspect

        from auto_evolve.engine.fitness_judge import (
            FAST_TEST_DIR, FitnessJudge,
        )
        default = inspect.signature(FitnessJudge.baseline).parameters[
            "test_path"].default
        assert default == FAST_TEST_DIR, \
            f"baseline() 默认档应为 fast({FAST_TEST_DIR})，实得 {default}"

    def test_full_baseline_requires_opt_in(self):
        """建立全量基线同样需要显式许可。"""
        from auto_evolve.engine.fitness_judge import (
            FULL_TEST_DIR, FitnessJudge,
        )
        j = FitnessJudge(".", enabled=True)
        got = j.baseline(test_path=FULL_TEST_DIR)   # 未传 allow_full
        assert got is None, "全量基线未显式许可时不应建立（会跑 11 分钟）"


def _iter_pytest(root: str, *subdirs: str):
    """粗略统计指定子目录下的 test_*.py 数量（用于量级断言）。"""
    for sd in subdirs:
        base = os.path.join(root, sd)
        for dirpath, _d, files in os.walk(base):
            for f in files:
                if f.startswith("test_") and f.endswith(".py"):
                    yield f


class TestSkillComposerNoShadowedMethods:
    """``skill_atoms.SkillComposer`` 的同名方法覆盖（全engine 最严重的一处）。

    实测（2026-10-07 AST 扫描）：4 个方法**各被定义 3 次**（中/英/中文三版），
    **181 行函数体完全消失**且Python 不给任何警告：

        build_dependency_graph  @387/@475/@576
        kahn_topological_sort   @405/@496/@609
        dfs_cycle_detection     @432/@525/@627
        generate_execution_plan @467/@563/@659

    危害实证：三份版本签名不同（有的收``graph`` 参数、有的无参），
    按源码"看起来"的样子调用（``kahn_topological_sort(graph)``）必然
    ``TypeError: takes 1 positional argument but 2 were given``——
    **死定义不仅浪费代码，还在误导调用方**。
    """

    @staticmethod
    def _shadowed() -> list:
        import ast
        from collections import defaultdict

        import auto_evolve.engine.skill_atoms as m
        tree = ast.parse(
            (m.__file__ and open(m.__file__, encoding="utf-8").read()) or ""
        )
        out = []
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            seen = defaultdict(list)
            for node in cls.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    seen[node.name].append(node)
            for name, defs in seen.items():
                if len(defs) > 1:
                    dead = sum(d.end_lineno - d.lineno + 1 for d in defs[:-1])
                    out.append(f"{cls.name}.{name} x{len(defs)}（{dead} 行消失）")
        return out

    def test_skill_atoms_has_no_shadowed_methods(self):
        found = self._shadowed()
        assert not found, f"同名方法重复定义（死函数体误导调用方）: {found}"

    def test_composer_topology_methods_are_callable_without_args(self):
        """按生产方式（orchestrator.py:104）构造后，四个拓扑方法应可无参调用。

        真实消费者：``orchestrator.py`` 用 ``SkillComposer(library=...)``
        构造并注入引擎，所以这些方法必须真的能跑。
        """
        from auto_evolve.engine.skill_atoms import SkillComposer, SkillLibrary
        sc = SkillComposer(library=SkillLibrary())
        adj, indeg = sc.build_dependency_graph()
        assert isinstance(adj, dict) and isinstance(indeg, dict), \
            "build_dependency_graph 应返回 (邻接表, 入度表)"
        order = sc.kahn_topological_sort()          # 无参
        assert isinstance(order, list), "kahn_topological_sort 应返回列表"
        assert sc.dfs_cycle_detection() is None or isinstance(
            sc.dfs_cycle_detection(), list), "dfs_cycle_detection 应返回 None 或列表"
        plan = sc.generate_execution_plan()
        assert isinstance(plan, list), "generate_execution_plan 应返回列表"

    def test_composer_methods_do_not_accept_stale_graph_argument(self):
        """旧版本签名收graph 参数；保留会让调用方按错语义写→ TypeError。"""
        import inspect

        from auto_evolve.engine.skill_atoms import SkillComposer
        for name in ("kahn_topological_sort", "dfs_cycle_detection",
                     "generate_execution_plan", "build_dependency_graph"):
            params = list(inspect.signature(
                getattr(SkillComposer, name)).parameters)
            assert params == ["self"], (
                f"{name} 期望无参，实际签名 {params} —— "
                f"疑似仍有旧版定义残留")


class TestStructuralDegradationGate:
    """门 3.9：结构退化必须被拦，且**不能误伤合法进化**。

    背景（2026-10-07 全engine AST 扫描）：三类退化都是**编译期+运行期
    双静默**的，前8 道门一道都拦不住——

    1. **同名覆盖**：方法在同一个类里定义多次 → 后者**静默**覆盖前者，
       旧函数体完全不存在且 Python 不给任何警告。
       实测 ``CalibrationValidator._validate_auth_params`` 定义 3 次，
       **76 行函数体凭空消失**，且它是多处参数不匹配的**根因**。
    2. **同名装饰器叠加** → ``'classmethod' object is not callable``。
    3. **同步方法调 async 方法** → 拿到 coroutine 对象，
       **函数体一行都不执行且无任何报错**（静默失效）。
    """

    @staticmethod
    def _gate():
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        return SourceCodeEvolutionExecutor(".")

    @staticmethod
    def _write(tmp_path, name: str, code: str) -> str:
        p = tmp_path / name
        p.write_text(code, encoding="utf-8")
        return str(p)

    def test_gate_blocks_newly_introduced_shadowed_method(self, tmp_path):
        old = "class A:\n    def foo(self):\n        return 1\n"
        path = self._write(tmp_path, "m.py", old)
        new = old + "\n    def foo(self):\n        return 2\n"
        res = self._gate()._check_structural_degradation(path, new)
        assert not res["ok"], "新引入同名覆盖未被拦（旧函数体会凭空消失）"

    def test_gate_blocks_stacked_decorators(self, tmp_path):
        old = "class A:\n    def foo(self):\n        return 1\n"
        path = self._write(tmp_path, "m.py", old)
        new = old.replace("    def foo", "    @classmethod\n    @classmethod\n    def foo")
        res = self._gate()._check_structural_degradation(path, new)
        assert not res["ok"], "新引入同名装饰器叠加未被拦"

    def test_gate_blocks_sync_calling_async(self, tmp_path):
        path = self._write(tmp_path, "n.py", "class B:\n    pass\n")
        new = ("class B:\n    async def go(self):\n        return 1\n"
               "    def sync_call(self):\n        return self.go()\n")
        res = self._gate()._check_structural_degradation(path, new)
        assert not res["ok"], "同步调 async（coroutine 静默不执行）未被拦"

    def test_gate_does_not_block_preexisting_degradation(self, tmp_path):
        """存量退化**不得**卡门——否则相关文件的合法进化全被挡住。"""
        bad = "class A:\n    def foo(self):\n        return 1\n    def foo(self):\n        return 2\n"
        path = self._write(tmp_path, "m.py", bad)
        res = self._gate()._check_structural_degradation(path, bad)
        assert res["ok"], f"存量退化被误当新引入而卡门: {res.get('reason')}"

    def test_gate_allows_legitimate_evolution(self, tmp_path):
        """合法改动（新增方法/改方法体）必须放行——这是门的基本可用性。"""
        old = "class A:\n    def foo(self):\n        return 1\n"
        path = self._write(tmp_path, "m.py", old)
        new = old + "\n    def bar(self):\n        return 2\n"
        res = self._gate()._check_structural_degradation(path, new)
        assert res["ok"], f"合法新增方法被误拦: {res.get('reason')}"

    def test_gate_is_wired_into_evolve_pipeline(self):
        """门 3.9 必须真的在 evolve() 管线里被调用（类里有代码≠已接线）。"""
        import inspect

        from auto_evolve.engine.source_evolution import (
            SourceCodeEvolutionExecutor as S,
        )
        # 门管线主体在 _evolve_inner（evolve() 是失败记账包装层，2026-12-07 拆分）
        assert "_evolve_inner" in inspect.getsource(S.evolve), \
            "evolve() 不再调 _evolve_inner —— 下面这段断言看错对象"
        src = inspect.getsource(S._evolve_inner)
        assert "_check_structural_degradation" in src, \
            "evolve() 未调用门3.9 —— 退化检查形同虚设"
        assert "门3.9失败" in src, "门3.9 拒绝后未中断管线（仍会落盘）"

    def test_fingerprint_ignores_line_numbers(self):
        """指纹必须不含行号——行号会随无关编辑漂移，导致差分误判为新引入。"""
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor as S
        a = "class A:\n    def foo(self):\n        return 1\n    def foo(self):\n        return 2\n"
        b = "\n\n\n\nclass A:\n    def foo(self):\n        return 111\n    def foo(self):\n        return 222\n"
        fa = S._structural_degradations(a)
        fb = S._structural_degradations(b)
        assert fa == fb, f"指纹受行号/内容影响，无法用于差分: {fa} vs {fb}"


class TestCapabilityHollowingGate:
    """门 3.10：新增的公开成员必须真有人用（防「能力空心化」）。

    事故（2026-10-07 守护实测，进化提交 ``18b66ca``）：进化给
    ``auto_integrate.IntegrateResult`` 新增 **10 个方法 + 13 个字段**，
    全部通过前 9 道门落地，但**7 个方法零生产调用方、5 个字段零读取**
    —— 纯消耗维护面、零收益。

    这是**门 3.7 的盲区**：门 3.7 只查「函数体被掏空」（``_real_work == 0``），
    而这些方法都有真实语句（``return True``），故``_real_work > 0`` 放行。
    与记忆里「reward hacking 的通道＝能力空心化」是同一类。

    **本测试用的是真实事故的差分**（``18b66ca~1`` vs ``18b66ca``），
    不是构造样例 —— 门能抓住真实退化才说明它真的在岗。
    """

    @staticmethod
    def _gate():
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        return SourceCodeEvolutionExecutor(".")

    def test_gate_catches_real_hollowing_incident(self, tmp_path):
        """MERGED 自包含夹具回放：新增 19 个零引用成员必须判 REJECT。

        原用例取上游 18b66ca 差分（MERGED 无上游 git 历史），改为等价夹具。
        """
        p = "auto_evolve/engine/auto_integrate.py"
        old = "class Integrator:\n    def run(self):\n        return 0\n"
        added = "".join(
            f"    def hollow_cap_{i}(self):\n        return {i}\n" for i in range(19)
        )
        new = old + added
        disk = tmp_path / "auto_integrate.py"
        disk.write_text(old, encoding="utf-8")
        res = self._gate()._check_capability_hollowing(str(disk), new)
        assert not res["ok"], (
            "空心化夹具（19 个零引用成员）未被拦——门 3.10 失效")
        assert "零引用" in res.get("reason", ""), \
            f"拒绝理由未指出能力空心化: {res.get('reason')}"

    def test_gate_allows_members_with_consumers(self, tmp_path):
        """有真实消费者的新成员必须放行（否则门会误伤合法进化）。

        用 tmp_path 作 project_root，消费者文件也落在 tmp_path 内，
        跨文件扫描才能真正扫到它（不能用真实仓库根，否则消费者不在扫描范围）。
        """
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        consumer = tmp_path / "consumer.py"
        consumer.write_text(
            "def use(obj):\n    obj.new_capability()\n", encoding="utf-8")
        old = "class X:\n    pass\n"
        disk = tmp_path / "x.py"
        disk.write_text(old, encoding="utf-8")
        new = "class X:\n    def new_capability(self):\n        return 1\n"
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        res = ex._check_capability_hollowing(str(disk), new)
        assert res["ok"], f"有消费者的新成员被误拦: {res.get('reason')}"

    def test_gate_allows_no_new_members(self, tmp_path):
        """没新增成员就不该拦（存量代码满是零消费者的老成员）。"""
        old = "class X:\n    def a(self):\n        return 1\n"
        disk = tmp_path / "x.py"
        disk.write_text(old, encoding="utf-8")
        res = self._gate()._check_capability_hollowing(str(disk), old)
        assert res["ok"], f"无新增成员却被拦: {res.get('reason')}"

    def test_declared_members_covers_instance_attributes(self, tmp_path):
        """dataclass 式字段写在 __init__ 的 self.x:T=... 形态也必须被识别。"""
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor as S
        code = (
            "from dataclasses import dataclass, field\n"
            "@dataclass\n"
            "class R:\n"
            "    name: str = ''\n"
            "    def __init__(self):\n"
            "        self.error_log = []\n"
            "        self.circuit_breaker_open = False\n"
        )
        members = S._declared_members(code)
        for m in ("name", "error_log", "circuit_breaker_open"):
            assert m in members, f"漏识别 {m}（声明形态覆盖不全）: {sorted(members)}"

    def test_gate_is_wired_into_evolve_pipeline(self):
        """门 3.10 必须真的在evolve() 管线里被调用。"""
        import inspect

        from auto_evolve.engine.source_evolution import (
            SourceCodeEvolutionExecutor as S,
        )
        src = inspect.getsource(S._evolve_inner)
        assert "_check_capability_hollowing" in src, "evolve() 未调用门3.10"
        assert "门3.10失败" in src, "门3.10 拒绝后未中断管线"
    def test_gate_blocks_zero_reference_private_method(self, tmp_path):
        """门 3.10 修订后必须拦「新私有方法全仓零引用」（da9dacd 式规避）。

        进化曾用私有命名绕过公开成员检查（da9dacd 加 3 个零引用私有方法）。
        门 3.10 现同时扫私有方法：连本文件都未调用即死代码，必须 REJECT。
        """
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        old = """class A:
    def existing(self):
        return 1
"""
        disk = tmp_path / "a.py"
        disk.write_text(old, encoding="utf-8")
        new = old + """    def _dead_helper(self):
        return 2
"""
        res = ex._check_capability_hollowing(str(disk), new)
        assert not res["ok"], "零引用私有方法未被拦（私有命名规避未封堵）"

    def test_gate_allows_private_method_called_by_preexisting_code(self, tmp_path):
        """新私有方法被同文件「既有代码」调用 -> 放行（合法接线不误伤）。"""
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        old = """class B:
    def existing(self):
        return self._helper()
"""
        disk = tmp_path / "b.py"
        disk.write_text(old, encoding="utf-8")
        new = old + """    def _helper(self):
        return 1
"""
        res = ex._check_capability_hollowing(str(disk), new)
        assert res["ok"], f"被既有代码调用的私有方法被误拦: {res.get('reason')}"

    def test_gate_blocks_dead_code_island(self, tmp_path):
        """死代码岛（pub/_helper 都是新加、互调但无人从外部调用）-> REJECT。"""
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        old = """class BB:
    pass
"""
        disk = tmp_path / "bb.py"
        disk.write_text(old, encoding="utf-8")
        new = """class BB:
    def pub(self):
        return self._helper()

    def _helper(self):
        return 1
"""
        res = ex._check_capability_hollowing(str(disk), new)
        assert not res["ok"], "死代码岛（互调但无外部调用）未被拦"

    def test_gate_ignores_bare_string_literal_mentions(self, tmp_path):
        """回归：跨文件扫描只认上下文用法，裸字符串字面量提到名字不算引用。

        第一版门用「整词正则」误把 "audit_trail" 这类日志/断言字面量当成
        被引用，导致漏拦。现改用 ".m(" / "self.m" / ".m =" 等上下文匹配。
        """
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        old = """class A:
    def existing(self):
        return 1
"""
        disk = tmp_path / "a.py"
        disk.write_text(old, encoding="utf-8")
        new = old + """    def _lonely(self):
        return 2
"""
        (tmp_path / "neighbor.py").write_text(
            "LOG = 'note: _lonely will be used later'", encoding="utf-8")
        res = ex._check_capability_hollowing(str(disk), new)
        assert not res["ok"], "裸字符串字面量被误认为引用，导致漏拦"

    def test_gate_catches_da9dacd_private_method_evasion(self, tmp_path):
        """MERGED 自包含夹具回放：新增 3 个零引用私有方法 -> REJECT。

        原用例取上游 da9dacd 差分（MERGED 无上游 git 历史），改为等价夹具。
        """
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor

        pre = "class AgentDev:\n    def run(self):\n        return 0\n"
        post = (
            pre
            + "    def _evade_a(self):\n        return 1\n"
            + "    def _evade_b(self):\n        return 2\n"
            + "    def _evade_c(self):\n        return 3\n"
        )
        disk = tmp_path / "agent_dev.py"
        disk.write_text(pre, encoding="utf-8")
        (tmp_path / "consumer.py").write_text(
            "def use(a):\n    return a.run()\n", encoding="utf-8"
        )
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        res = ex._check_capability_hollowing(str(disk), post)
        assert not res["ok"], "零引用私有方法未被拦（规避未封堵）"

    def test_gate_catches_334a2ea_same_name_attribute_falsegreen(self, tmp_path):
        """真实事故回归（334a2ea）：同名属性跨类误判 -> 必须 REJECT。

        事故：守护给 ``IntegrateResult`` 新增 ``__init__``，只**写** ``self.status``、
        从不**读**（纯空心字段）。但旧版门按**裸成员名**跨文件扫描，仓库里
        大量无关类（如 ``CheckResult.status`` / ``TaskResult.status``）都写
        ``.status``，于是 ``status`` 被误判为「已引用」而放行 —— 这正是门 3.10
        docstring 明说要拦的「字段零读取」。

        类限定修复后：只有「声明类 ``IntegrateResult`` 的 ``IntegrateResult.status``」
        才算引用；无关类的 ``.status`` 不再能冒充消费者。
        """
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        ex = SourceCodeEvolutionExecutor(str(tmp_path))

        old = '''@dataclass
class IntegrateResult:
    """自动集成结果。"""
    success: bool = False
'''
        disk = tmp_path / "auto_integrate.py"
        disk.write_text(old, encoding="utf-8")

        # 新增 __init__：唯一的新成员是只写不读的 self.status（全文无任何读取）
        new = old + '''
    def __init__(self, entries):
        if not entries:
            self.status = 'degraded'
        else:
            self.status = 'integrated'
'''
        # 无关类使用 .status（旧版门会误判为 status 已引用）
        (tmp_path / "other.py").write_text(
            "class CheckResult:\n"
            "    def __init__(self):\n"
            "        self.status = 'ok'\n"
            "    def render(self):\n"
            "        return self.status\n",
            encoding="utf-8")

        res = ex._check_capability_hollowing(str(disk), new)
        assert not res["ok"], (
            "同名属性跨类误判导致假绿放行（334a2ea 事故重现）："
            f"reason={res.get('reason')}")
        assert "status" in res["reason"], "拒绝理由应点名 status 字段"
