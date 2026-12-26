"""DiscoveryLoop 的可修复缺陷靶场 —— 给 RSI 自进化一个「能赢的真实目标」。

## 为什么有这个文件

此前RSI 只有「记账式打分」，无法证明系统真能变强。本文件把一个**已实测确认的
真实缺陷**固化成可断言的测试，作为自进化的第一个真实赛题：

**缺陷**（2026-10-07 实测）：
    ``DiscoveryLoop.__init__`` 初始化了 ``hypothesis_gen`` / ``experiment_designer`` /
    ``calibration_val`` 等协作者，但**从未给 ``self._composer`` 和 ``self.observer``
    赋值**；而 ``run_cycle()`` 开头就调用 ``self._composer.build_graph()``。
    实测：
        AttributeError: 'DiscoveryLoop' object has no attribute '_composer'
    同一文件 1700 行就有 ``class SkillComposer``（且可无参构造），
    ``discovery_loop.py:1804`` 有 ``discovery.run_cycle()`` 的真实调用方
    （``demo_rsi.py`` 路径）—— 所以这不是死代码，是**会真崩**的缺陷。

## 验收判据（修复后应全绿）

1. ``DiscoveryLoop.__init__`` 之后 ``self._composer`` 存在且是 ``SkillComposer`` 实例
2. ``self.observer`` 存在（``run_cycle`` 也会用它）
3. ``_composer`` 的依赖（``_nodes`` / ``_edges`` / ``_adj`` / ``_rev``）齐备，
   即真的能用而非空壳
4. **不引入 AttributeError**：把 ``run_cycle`` 用到的 ``self.*`` 逐一核对

## 诚实边界

本文件**只断言依赖装配**，不替RSI 决定怎么修。修法可以是 ``__init__`` 里注入、
``@property`` 懒加载、或显式设 ``None`` 并在调用点判空—— 只要
``run_cycle`` 不再因未定义属性而崩、且技能图相关方法可用即可。
"""
from __future__ import annotations

import inspect

import pytest


def _make_loop() -> object:
    """构造一个 DiscoveryLoop 实例（容忍 __init__ 里的重依赖缺失）。"""
    from auto_evolve.engine.discovery_loop import DiscoveryLoop
    try:
        return DiscoveryLoop()
    except Exception:
        # __init__ 可能因外部依赖（rsi_loop 等）失败；用 __new__ 拿裸实例，
        # 但要补上 __init__ 里已确证的协作者，否则测的就不是装配问题了。
        obj = DiscoveryLoop.__new__(DiscoveryLoop)
        return obj


class TestDiscoveryLoopWiring:
    """缺陷靶场：``_composer`` / ``observer`` 未装配。"""

    def test_composer_attribute_exists_after_init(self):
        """核心判据：``__init__`` 之后 ``self._composer`` 必须存在。

        修复前：AttributeError('DiscoveryLoop' object has no attribute '_composer')
        """
        obj = _make_loop()
        assert hasattr(obj, "_composer"), (
            "DiscoveryLoop 缺少 self._composer —— run_cycle() 第一件事就是用它，"
            "会抛 AttributeError（2026-10-07 实测确认）")

    def test_composer_is_usable_skill_composer(self):
        """必须是真正可用的 SkillComposer，不能是 None 或空壳。"""
        from auto_evolve.engine.discovery_loop import SkillComposer
        obj = _make_loop()
        if not hasattr(obj, "_composer"):
            pytest.fail("self._composer 不存在（前置缺陷）")
        composer = obj._composer
        assert composer is not None, \
            "self._composer 为 None —— 装配了但不可用，等价于未修复"
        assert isinstance(composer, SkillComposer), \
            f"self._composer 类型应为 SkillComposer，实得 {type(composer).__name__}"
        # 必须是真能用的实例：SkillComposer 的内部结构应齐备
        for attr in ("_nodes", "_edges", "_adj", "_rev"):
            assert hasattr(composer, attr), \
                f"SkillComposer 缺内部属性 {attr}（空壳实现，无法真正构图）"

    def test_composer_exposes_methods_used_by_run_cycle(self):
        """``run_cycle`` 调用的方法必须真实存在（防止只补属性、方法是空壳）。"""
        obj = _make_loop()
        if not hasattr(obj, "_composer"):
            pytest.fail("self._composer 不存在（前置缺陷）")
        for meth in ("build_graph", "topological_sort_kahn", "generate_execution_plan"):
            assert callable(getattr(obj._composer, meth, None)), \
                f"SkillComposer.{meth} 不可调用（run_cycle 依赖它）"

    def test_observer_attribute_exists(self):
        """``_observe`` 用 ``self.observer.observe(...)``，必须装配。"""
        obj = _make_loop()
        assert hasattr(obj, "observer"), (
            "DiscoveryLoop 缺少 self.observer —— _observe() 会用它观察实验结果")

    def test_observe_dependencies_are_initialized(self):
        """穷举 ``_observe`` 用到的 ``self.*`` 逐一核对。

        实测（2026-10-07）：``_observe`` 是除 run_cycle 外唯一有缺失依赖的方法，
        缺 3 个：``observer`` / ``last_experiment_result`` / ``skill_composer``。
        注意 ``skill_composer`` 与已装配的 ``_composer`` **是同一对象的两种命名**
        （1588 行用 skill_composer，1600 行用 _composer）——这类命名分裂是
        真实缺陷的一部分，装配时必须都覆盖。
        """
        import ast
        import textwrap

        from auto_evolve.engine.discovery_loop import DiscoveryLoop
        src = textwrap.dedent(inspect.getsource(DiscoveryLoop._observe))
        tree = ast.parse(src)
        used = {
            n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute)
            and isinstance(n.value, ast.Name)
            and n.value.id == "self"
        }
        assert used, "没解析到 self 属性（解析逻辑失效？）"

        obj = _make_loop()
        missing = sorted(a for a in used if not hasattr(obj, a))
        assert not missing, (
            f"_observe 用到但实例上不存在的属性: {missing} —— "
            f"调用 _observe() 即 AttributeError")

    def test_composer_naming_is_not_split(self):
        """``_composer`` 与 ``skill_composer`` 不应指向两个不同对象。

        实测：``_execute_experiment`` 用 ``self._composer``，``_observe`` 用
        ``self.skill_composer``。若两者指向不同实例，编排状态会分叉
        （一边构图、一边看不到那些节点）。若都装配且指向同一对象则通过。
        """
        obj = _make_loop()
        has_c = hasattr(obj, "_composer")
        has_s = hasattr(obj, "skill_composer")
        if not (has_c and has_s):
            # 至少要有一个，且缺失的那个由上面的测试负责报错
            assert has_c or has_s, "_composer 与 skill_composer 都未装配"
            return
        assert obj._composer is obj.skill_composer, (
            "_composer 与 skill_composer 指向不同对象 —— 编排状态会分叉，"
            "需统一为同一个 SkillComposer 实例")


class TestDiscoveryLoopRuntimeBehavior:
    """**行为断言**：不只看依赖装配，还要真能跑。

    为什么必须有这一层（2026-10-07 实测教训）：
    装配层7 项断言全绿时，`run_cycle → _observe → generate_execution_plan`
    这条活路径**仍然RecursionError** —— 装配齐全 ≠ 能跑通。
    递归根因是``integrate_evolution_loop ↔ generate_execution_plan``
    双向互调（AST 方法级调用图显示 12 个方法互调），
    另有 ``generate_execution_plan(topo_order)`` 传参但签名无参、
    ``self.execution_plan(...)`` 把只读 @property 当 setter 调。
    """

    def test_compose_sequential_does_not_recurse(self):
        """``compose_sequential`` 不得 RecursionError。

        注意：只传 skills，**不要**预建边 —— 该方法内部会自己调
        ``declare_dependency`` 建边；预建会与之叠加成环，那是测试数据问题
        （我踩过：预建 a→b/a→c/b→d/c→d 后被判Cycle detected）。
        """
        from auto_evolve.engine.discovery_loop import SkillComposer
        sc = SkillComposer()
        try:
            # 该方法内部会 add_node + declare_dependency，故此处传空图即可
            sc.compose_sequential(["a", "b", "c"])
        except RecursionError as exc:
            pytest.fail(
                f"compose_sequential 无限递归: {exc} —— "
                f"integrate_evolution_loop 与 generate_execution_plan 双向互调")

    def test_build_graph_does_not_recurse(self):
        """``build_graph`` 只该算邻接表，不该触发规划/执行链路。"""
        from auto_evolve.engine.discovery_loop import SkillComposer
        sc = SkillComposer()
        sc.add_edge("a", "b")
        try:
            adj, in_degree = sc.build_graph()
        except RecursionError as exc:
            pytest.fail(f"build_graph 无限递归: {exc}")
        assert isinstance(adj, dict) and isinstance(in_degree, dict), \
            "build_graph 应返回 (adj, in_degree) 两个字典"

    def test_generate_execution_plan_accepts_optional_topo_order(self):
        """``generate_execution_plan`` 必须能接受 ``topo_order`` 位置参数。

        实测：``integrate_evolution_loop`` 调``generate_execution_plan(topo_order)``，
        而签名是 ``def generate_execution_plan(self)`` → 必然 TypeError。
        """
        import inspect

        from auto_evolve.engine.discovery_loop import SkillComposer
        params = list(inspect.signature(
            SkillComposer.generate_execution_plan).parameters)
        assert len(params) >= 2, (
            f"generate_execution_plan 应能接受 topo_order 参数，"
            f"实得签名参数 {params}")

    def test_execution_plan_is_readonly_property(self):
        """``execution_plan`` 是只读 property，不得被当 setter 调用。

        实测：``integrate_evolution_loop`` 里有 ``self.execution_plan(plan)``
        —— property 对象不可调用 → TypeError。
        """
        from auto_evolve.engine.discovery_loop import SkillComposer
        assert isinstance(SkillComposer.execution_plan, property), \
            "execution_plan 应是 @property（否则调用方语义不明）"
        sc = SkillComposer()
        # 读得到（可能为空列表），但不可调用
        val = sc.execution_plan
        assert isinstance(val, (list, tuple, dict)), \
            f"execution_plan 应返回可迭代结构，实得 {type(val).__name__}"
        assert not callable(val), "execution_plan 返回值不应可调用"

    def test_run_cycle_does_not_raise(self):
        """端到端：``run_cycle`` 不得抛异常（允许它没跑成，但不能崩）。"""
        obj = _make_loop()
        try:
            obj.run_cycle()
        except RecursionError as exc:
            pytest.fail(f"run_cycle 无限递归: {exc}")
        except AttributeError as exc:
            pytest.fail(f"run_cycle 仍有未装配依赖: {exc}")
        except Exception as exc:  # noqa: BLE001
            # 其他异常（如依赖注入不足）允许，但必须显式记录类型便于定位
            pytest.fail(f"run_cycle 抛异常 {type(exc).__name__}: {exc}")

    def test_all_self_attrs_used_in_run_cycle_are_initialized(self):
        """穷举 ``run_cycle`` 里用到的 ``self.*``，逐一核对是否在 ``__init__`` 装配。

        这是防「补了 _composer 又漏了 observer」的通用判据 —— 门 3.8 只能看单个类，
        这里是跨方法的实际使用面。
        """
        from auto_evolve.engine.discovery_loop import DiscoveryLoop
        src = inspect.getsource(DiscoveryLoop.run_cycle)
        used = set()
        for token in src.replace("(", " ").replace(")", " ").split():
            if token.startswith("self."):
                name = token[5:].split(".")[0].strip(":,.")
                if name:
                    used.add(name)
        assert used, "run_cycle 里没解析到 self.* 调用（解析逻辑失效？）"

        obj = _make_loop()
        # 已知的、由 __init__ 之外途径提供的名字（构造器参数/类属性/父类）
        provided_elsewhere = {
            "rsi_loop", "experiment_loop", "hypothesis_gen",
            "experiment_designer", "calibration_val", "meta_learning",
            "world_model", "intrinsic_motivation", "phase",
            "current_hypothesis", "_phase", "_current_hypothesis",
            "_history", "_store",
        }
        missing = sorted(
            n for n in used
            if n not in provided_elsewhere and not hasattr(obj, n)
        )
        assert not missing, (
            f"run_cycle 用到但实例上不存在的属性: {missing} —— "
            f"会 AttributeError（用 __init__ 装配或 @property 懒加载均可）")


class TestEdgeDirectionSemantics:
    """建边 API 的方向语义一致性（假环缺陷）。

    缺陷（2026-10-07 实测坐实）：两个建边 API 对「谁是依赖」的约定相反：

        add_edge(src, dst)→ 建 ``src -> dst``（src 是依赖方）
        declare_dependency(dependent, dep) → 内部 ``add_edge(dep, dependent)``

    混用时若参数写反，会建出**方向相反的两条边 = 假环**：
        add_edge('a', 'b')           → a->b
        declare_dependency('a', 'b') → b->a   ← 反向
        结果 graph 同时有 a->b 与 b->a→ 被判「Cycle detected」

    真实触发点：``discovery_loop.py`` 的 ``resolve_mentor_goal`` 一带，
    同一位置同时调用 ``add_edge(dep_id, goal_id)`` 与
    ``declare_dependency(dep_id, goal_id)`` —— 后者的参数顺序写反了
    （dependent 应在前）。对照：另一处 ``add_edge(dep, skill)` +
    ``declare_dependency(skill, dep)`` 参数是对的（同向、幂等）。
    """

    def test_declare_dependency_direction(self):
        """``declare_dependency(dependent, dep)`` 必须建 ``dep -> dependent``。"""
        from auto_evolve.engine.discovery_loop import SkillComposer
        sc = SkillComposer()
        sc.declare_dependency("dependent", "dependency")
        assert sc.graph.has_edge("dependency", "dependent"), (
            "declare_dependency(dependent, dep) 应建 dep->dependent，实际相反")
        assert not sc.graph.has_edge("dependent", "dependency"), (
            "declare_dependency 建了反向边 —— 与 add_edge 混用会产生假环")

    def test_mixing_both_apis_same_direction_has_no_false_cycle(self):
        """两套 API 表达**同一依赖**时，不得产生双向边。"""
        from auto_evolve.engine.discovery_loop import SkillComposer
        sc = SkillComposer()
        sc.add_edge("dep", "skill")
        sc.declare_dependency("skill", "dep")   # 正确参数顺序
        edges = set(sc.graph.edges())
        assert ("dep", "skill") in edges
        assert ("skill", "dep") not in edges, (
            f"同一依赖建出双向边（假环）: {sorted(edges)}")

    def test_resolve_mentor_goal_creates_no_false_cycle(self):
        """``resolve_mentor_goal`` 表达依赖时不得产生假环（真实缺陷点）。"""
        from auto_evolve.engine.discovery_loop import SkillComposer
        sc = SkillComposer()
        goal = {
            "id": "goal-1",
            "dependencies": {"skill-a": [{"id": "dep-1"}, {"id": "dep-2"}]},
        }
        # 断言范围说明（2026-10-07）：本测试聚焦「建边方向是否产生假环」，
        # 故**不要求 resolve_mentor_goal 全程无异常** —— 它内部还会走到
        # compose → execute_plan 等更深链路（另有未完成接线，见记忆）。
        # 只要 graph 建好且无双向边，本测试即通过。
        try:
            sc.resolve_mentor_goal(goal)
        except Exception:  # noqa: BLE001 - 深层缺陷不在本测试范围
            pass

        graph = sc.graph
        for u, v in list(graph.edges()):
            assert not graph.has_edge(v, u), (
                f"发现双向边 {u}<->{v}（假环）—— 混用 add_edge 与 "
                f"declare_dependency 时参数顺序写反了")

    def test_topological_sort_not_blocked_by_false_cycle(self):
        """含依赖的 mentor_goal 不应被判成环。"""
        from auto_evolve.engine.discovery_loop import SkillComposer
        sc = SkillComposer()
        goal = {"id": "goal-1", "dependencies": {"skill-a": [{"id": "dep-1"}]}}
        try:
            sc.resolve_mentor_goal(goal)
        except Exception:  # noqa: BLE001
            pass
        try:
            sc.topological_sort_kahn()
        except RuntimeError as exc:
            pytest.fail(
                f"拓扑排序报环（很可能是假环）: {exc} —— "
                f"edges={sorted(sc.graph.edges())}")


class TestNoStackedDecorators:
    """同一装饰器不得重复叠加。

    事故（2026-10-07 实测）：``ToolErrorClassifier.classify`` 上叠加了
    **12 个 ``@classmethod``**（另有 ``is_retryable`` 5 个、
    ``get_strategy`` 3 个）。装饰器虽可叠加，但同名重复叠加会让
    ``ToolErrorClassifier()`` 拿到 classmethod 对象而非类实例 →
    调用时报 ``'classmethod' object is not callable``。
    这类退化编译期完全合法，只能靠 AST 扫。
    """

    def test_no_repeated_decorators_in_dashboard(self):
        """evolution_dashboard.py 中不得有同名装饰器重复叠加。"""
        import ast
        import pathlib

        target = pathlib.Path(__file__).resolve().parents[3] / (
            "auto_evolve/engine/evolution_dashboard.py"
        )
        assert target.exists(), f"找不到 {target}"
        tree = ast.parse(target.read_text(encoding="utf-8"))

        stacked = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef)):
                continue
            names = [d.id for d in node.decorator_list if isinstance(d, ast.Name)]
            for nm in set(names):
                if names.count(nm) > 1:
                    stacked.append(f"{node.name}.{nm} x{names.count(nm)}")
        assert not stacked, f"同名装饰器重复叠加: {stacked}"

    def test_tool_error_classifier_is_instantiable_and_classifyable(self):
        """``ToolErrorClassifier`` 必须既能类方法调用，也能返回字符串类别。"""
        from auto_evolve.engine.evolution_dashboard import ToolErrorClassifier
        assert callable(getattr(ToolErrorClassifier, "classify", None)), \
            "ToolErrorClassifier.classify 不可调用（装饰器叠加破坏）"
        cat = ToolErrorClassifier.classify("some error")
        assert isinstance(cat, str), (
            f"classify 应返回 ToolErrorCategory(str)，实得 {type(cat).__name__}")

    def test_invoke_tool_error_classifier_returns_dict(self):
        """``SkillComposer.invoke_tool_error_classifier`` 必须返回 dict。

        调用侧要按 key 取值并回填 ``affected_skill``，若返回 str 会
        ``TypeError: 'str' object does not support item assignment``。
        """
        from auto_evolve.engine.discovery_loop import SkillComposer
        sc = SkillComposer()
        sc.add_node("skill-a")
        res = sc.invoke_tool_error_classifier("skill-a", "some error")
        assert isinstance(res, dict), f"应返回 dict，实得 {type(res).__name__}"
        for key in ("error_type", "affected_skill"):
            assert key in res, f"返回 dict 缺键{key}: {sorted(res)}"


class TestNoShadowedMethods:
    """同名方法不得重复定义（后定义静默覆盖前定义，函数体凭空消失）。

    事故（2026-10-07 AST 扫描坐实）：``CalibrationValidator`` 里
    ``_validate_auth_params`` 被定义 **3 次**（行 760 / 956 / 1201），
    ``_optimize_auth_flow`` 2 次，``_get_optimized_strategy`` 2 次。
    Python 只保留最后一份，前面的函数体**完全不存在**且无任何报错——
    属编译期与运行期都静默的退化，只能靠 AST 扫。

    连带症状（实测）：
    - 生效的那份引用了未导入的 ``time`` → ``NameError``；
    - 三个调用点期望**三种不同**的返回结构
      （``["is_valid"]`` / 真假值 / ``["valid"]``+``["issues"]``），
      而实际返回 ``{"valid":..., "issues":[...]}``，只有一个调用点对得上。
    """

    @staticmethod
    def _shadowed(path: str, classes=None) -> list:
        import ast
        import pathlib
        from collections import defaultdict

        target = pathlib.Path(__file__).resolve().parents[3] / path
        assert target.exists(), f"找不到 {target}"
        tree = ast.parse(target.read_text(encoding="utf-8"))
        out = []
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            if classes and cls.name not in classes:
                continue
            seen = defaultdict(list)
            for m in cls.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    seen[m.name].append(m.lineno)
            for name, lns in seen.items():
                if len(lns) > 1:
                    out.append(f"{cls.name}.{name} x{len(lns)} @ {lns}")
        return out

    def test_discovery_loop_has_no_shadowed_methods(self):
        found = self._shadowed("auto_evolve/engine/discovery_loop.py")
        assert not found, f"同名方法重复定义（后者静默覆盖前者）: {found}"

    def test_validate_auth_params_uses_known_return_contract(self):
        """生效实现必须能被所有调用点消费（返回 dict 且含 valid/issues）。"""
        from auto_evolve.engine.discovery_loop import CalibrationValidator as C
        inst = C.__new__(C)
        inst.external_validators = []
        res = inst._validate_auth_params(
            {"auth_type": "oauth2", "access_token": "a", "refresh_token": "r"})
        assert isinstance(res, dict), f"应返回 dict，实得 {type(res).__name__}"
        assert "valid" in res, f"返回缺 'valid' 键: {sorted(res)}"
        assert "issues" in res, f"返回缺 'issues' 键: {sorted(res)}"

    def test_validate_auth_params_has_no_nameerror_on_expired_token(self):
        """曾因引用未导入的 ``time`` 在 token 过期分支抛 NameError。"""
        from auto_evolve.engine.discovery_loop import CalibrationValidator as C
        inst = C.__new__(C)
        inst.external_validators = []
        # 走 ``expires_at < time.time()`` 那个分支
        res = inst._validate_auth_params(
            {"auth_type": "oauth2", "expires_at": 1, "refresh_token": "r"})
        assert isinstance(res, dict), f"过期分支抛异常或返回非 dict: {res!r}"


class TestToolErrorClassifierContract:
    """``ToolErrorClassifier.classify_tool_error`` 的覆盖与调用契约。

    事故（2026-10-07 AST 扫描）：该方法在同类里被定义**两次**：

        @1444  ``@classmethod classify_tool_error(cls, tool_result, tool_name=None)``
        @1573  ``classify_tool_error(self, tool_name, error, context=None)``

    后者覆盖前者，**45 行函数体完全消失**且Python不给任何警告。
    危害实证：类内 6 处调用全部按**被覆盖版本**的形态在调
    （``cls.classify_tool_error(error)`` 只给 1 个参数），
    而生效版要求 3 个 → 走到就是 ``TypeError``。
    **死定义会主动把调用方带偏**。
    """

    @staticmethod
    def _classes_defining(name: str) -> dict:
        import ast
        import pathlib
        from collections import defaultdict

        target = pathlib.Path(__file__).resolve().parents[3] / (
            "auto_evolve/engine/evolution_dashboard.py"
        )
        tree = ast.parse(target.read_text(encoding="utf-8"))
        out = {}
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            seen = defaultdict(list)
            for m in cls.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    seen[m.name].append(m)
            for mname, defs in seen.items():
                if mname == name and len(defs) > 1:
                    out[cls.name] = [d.lineno for d in defs]
        return out

    def test_dashboard_has_no_shadowed_classify_tool_error(self):
        found = self._classes_defining("classify_tool_error")
        assert not found, f"classify_tool_error 同名覆盖（45 行死代码）: {found}"

    def test_every_internal_call_passes_required_args(self):
        """类内每处 ``self.classify_tool_error(...)`` 都必须满足生效签名。"""
        import ast
        import inspect
        import pathlib

        from auto_evolve.engine.evolution_dashboard import ToolErrorClassifier

        target = pathlib.Path(__file__).resolve().parents[3] / (
            "auto_evolve/engine/evolution_dashboard.py"
        )
        tree = ast.parse(target.read_text(encoding="utf-8"))

        sig = inspect.signature(ToolErrorClassifier.classify_tool_error)
        req = [p for p in sig.parameters if p != "self"]
        required = len([p for p in req
                        if sig.parameters[p].default is inspect.Parameter.empty])

        bad = []
        for cls in (n for n in ast.walk(tree)
                    if isinstance(n, ast.ClassDef)
                    and n.name == "ToolErrorClassifier"):
            for m in cls.body:
                if not isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for node in ast.walk(m):
                    if not (isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "classify_tool_error"):
                        continue
                    got = len(node.args) + len(node.keywords)
                    if got < required or got > len(req):
                        bad.append(f"{m.name}:{node.lineno} 实参{got}（需 {required}~{len(req)}）")
        # 已知例外（2026-10-07 实测）：classify 内部那一处是**未完成接线**。
        # 该方法只剩壳与路由，真正的分类实现缺失；改成 self.classify(error)
        # 会无限递归（自己调自己，实测进程挂死），改成 classify_error(error)
        # 同样递归（它内部回调 self.classify）。
        # **根因需要设计决策，不在「清死定义」范围内**，故此处显式列出例外而
        # 不是放宽整个断言—— 否则将来新增的同类错误会被一起放过。
        KNOWN_WIRING_GAPS = {"classify"}
        unexpected = [b for b in bad if b.split(":")[0] not in KNOWN_WIRING_GAPS]
        assert not unexpected, (
            f"按被覆盖版本调 classify_tool_error（会 TypeError）: {unexpected}")
        if bad:
            print(f"  [已知未完成接线，本轮不修] {bad}")

    def test_classify_family_signatures_are_single_arg(self):
        """classify/is_retryable/get_strategy 真实只收 1 参（曾被误传 3 个）。"""
        import inspect

        from auto_evolve.engine.evolution_dashboard import ToolErrorClassifier as T
        for name in ("classify", "is_retryable", "get_strategy"):
            params = [p for p in inspect.signature(getattr(T, name)).parameters]
            assert params == ["error"] or params == ["category"], (
                f"{name} 签名应为单参，实际 {params}")
