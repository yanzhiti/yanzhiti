# -*- coding: utf-8 -*-
"""门3.12（新增模块级符号必须有非测试生产消费者）测试。

事故背景（2029be75）：RSI 给 local_llm.py 新增 STRICT_JSON_PROMPT /
STRUCTURED_OUTPUT_KWARGS 两个模块级常量，提交信息声称"强制结构化 JSON 输出"，
实际全仓只有定义 + __init__.py 的 re-export，零真实消费者 —— 又一次
"改了个文件就算交付"的能力空心化。

门3.10 拦不住（它只收类成员/方法/self.X，不收模块级常量；其跨文件引用用
正则，不认 `from x import CONST` 与 `x.CONST`，且不排除 tests/）。

本测试分两层：
1. 单元层：直接驱动 check_new_symbol_consumers，验证判定口径；
2. 集成层：驱动**真实门链** SourceCodeEvolutionExecutor.evolve()，
   证明门 3.12 真的挂在生产路径上（不是只有 helper 正确）。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from auto_evolve.engine.dead_code_guard import (
    check_new_symbol_consumers,
)

REPO_ROOT = Path(__file__).resolve().parents[3]

OLD_CODE = '''def compute(x):
    if x > 0:
        return x
    return 0
'''

# 新增模块级常量但不使用 —— 应被拦
DEAD_CONST = '''UNUSED_CONST = 42


def compute(x):
    if x > 0:
        return x
    return 0
'''

# 新增模块级常量且被既有函数使用 —— 应放行
USED_CONST = '''USED_CONST = 42


def compute(x):
    if x > 0:
        return x + USED_CONST
    return 0
'''


def _write_project(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp_path


# ── 单元层：判定口径 ──────────────────────────────────────────────

def test_dead_module_constant_blocked(tmp_path):
    _write_project(tmp_path, {"pkg/mod.py": OLD_CODE})
    res = check_new_symbol_consumers(
        "pkg/mod.py", DEAD_CONST, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is False
    assert "UNUSED_CONST" in res["orphans"]


def test_used_module_constant_allowed(tmp_path):
    _write_project(tmp_path, {"pkg/mod.py": OLD_CODE})
    res = check_new_symbol_consumers(
        "pkg/mod.py", USED_CONST, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is True
    assert res["orphans"] == []


def test_pure_reexport_is_not_a_consumer(tmp_path):
    """只 import 不使用（re-export）不算生产消费者 —— 正是 2029be75 的形态。"""
    _write_project(tmp_path, {
        "pkg/mod.py": OLD_CODE,
        "pkg/__init__.py": "from .mod import NEW_CONST\n",
    })
    new = "NEW_CONST = 1\n" + OLD_CODE
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is False
    assert "NEW_CONST" in res["orphans"]


def test_reexport_then_real_use_is_a_consumer(tmp_path):
    """re-export 之后**真的用了**才算消费者。"""
    _write_project(tmp_path, {
        "pkg/mod.py": OLD_CODE,
        "pkg/__init__.py": "from .mod import NEW_CONST\n\nVALUE = NEW_CONST\n",
    })
    new = "NEW_CONST = 1\n" + OLD_CODE
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is True


def test_test_file_reference_is_not_a_consumer(tmp_path):
    """tests/ 里的引用不算生产消费者（门3.10 的盲区之一）。"""
    _write_project(tmp_path, {
        "pkg/mod.py": OLD_CODE,
        "tests/test_mod.py": "from pkg.mod import NEW_CONST\n\ndef test_x():\n    assert NEW_CONST == 1\n",
    })
    new = "NEW_CONST = 1\n" + OLD_CODE
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is False
    assert "NEW_CONST" in res["orphans"]


def test_cross_file_real_use_is_a_consumer(tmp_path):
    _write_project(tmp_path, {
        "pkg/mod.py": OLD_CODE,
        "pkg/other.py": "from pkg.mod import NEW_CONST\n\nVALUE = NEW_CONST\n",
    })
    new = "NEW_CONST = 1\n" + OLD_CODE
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is True


def test_dead_code_island_blocked(tmp_path):
    """新增 A、新增 B，B 里用 A —— 互引不算消费者（死代码岛）。"""
    _write_project(tmp_path, {"pkg/mod.py": OLD_CODE})
    new = (
        "NEW_A = 1\n"
        "NEW_B = NEW_A + 1\n"
        "\n\n"
        + OLD_CODE
    )
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is False
    assert "NEW_A" in res["orphans"] and "NEW_B" in res["orphans"]


def test_public_api_exemption(tmp_path):
    """定义处写 # evolve: public-api 可显式豁免。"""
    _write_project(tmp_path, {"pkg/mod.py": OLD_CODE})
    new = "# evolve: public-api\nNEW_CONST = 1\n" + OLD_CODE
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is True


def test_no_new_symbol_passes(tmp_path):
    _write_project(tmp_path, {"pkg/mod.py": OLD_CODE})
    res = check_new_symbol_consumers(
        "pkg/mod.py", OLD_CODE, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is True


# ── 真实历史回放：2029be75 的假绿采纳必须被拦 ────────────────────

def test_real_history_2029be75_dead_constants_blocked(tmp_path):
    """MERGED 自包含夹具回放：新增两个无消费者常量必须被门3.12 拦下。

    原用例从上游 07 git 历史 `git show 2029be75` 取码；MERGED 为独立
    git 仓库不含上游提交，改为等价夹具（同样的两个死常量 + 旧版本代码），
    断言语义保持不变。
    """
    path = "pkg/local_llm.py"
    old = "def build_json_prompt():\n    return '{}'\n"
    new = (
        old
        + '\nSTRICT_JSON_PROMPT = "只输出 JSON"\n'
        + 'STRUCTURED_OUTPUT_KWARGS = {"response_format": {"type": "json_object"}}\n'
    )
    _write_project(tmp_path, {path: old})
    res = check_new_symbol_consumers(
        path, new, project_root=str(tmp_path), old_code=old
    )
    assert res["ok"] is False, "死常量夹具必须被门3.12 拦下"
    assert "STRICT_JSON_PROMPT" in res["orphans"]
    assert "STRUCTURED_OUTPUT_KWARGS" in res["orphans"]


def test_real_history_2029be75_blocked_without_old_code_arg(tmp_path):
    """不传 old_code 时也要能从磁盘旧版判定（生产路径用法）。"""
    path = "pkg/local_llm.py"
    old = "def build_json_prompt():\n    return '{}'\n"
    new = (
        old
        + '\nSTRICT_JSON_PROMPT = "只输出 JSON"\n'
        + 'STRUCTURED_OUTPUT_KWARGS = {"response_format": {"type": "json_object"}}\n'
    )
    # 磁盘当前版本与 new 相同 → 差分为空 → 放行（不误伤存量）
    _write_project(tmp_path, {path: new})
    res = check_new_symbol_consumers(path, new, project_root=str(tmp_path))
    assert res["ok"] is True


# ── 集成层：真实门链 ────────────────────────────────────────────

def test_real_gate_chain_blocks_dead_constant(tmp_path):
    """驱动真实门链 SourceCodeEvolutionExecutor.evolve()，门3.12 必须拦下。"""
    from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor

    _write_project(tmp_path, {"pkg/__init__.py": "", "pkg/mod.py": OLD_CODE})
    executor = SourceCodeEvolutionExecutor(str(tmp_path))
    result = executor.evolve(
        "pkg/mod.py", DEAD_CONST, description="新增无用常量", skip_health_check=True
    )
    assert result.success is False
    assert "新增符号无消费者" in str(result.error_detail)
    assert "UNUSED_CONST" in str(result.error_detail)


def test_real_gate_chain_allows_used_constant(tmp_path):
    """有消费者的新增不应被门3.12 拦下（后面别的门拦不算）。"""
    from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor

    _write_project(tmp_path, {"pkg/__init__.py": "", "pkg/mod.py": OLD_CODE})
    executor = SourceCodeEvolutionExecutor(str(tmp_path))
    result = executor.evolve(
        "pkg/mod.py", USED_CONST, description="新增被使用的常量", skip_health_check=True
    )
    assert "新增符号无消费者" not in str(result.error_detail)


def test_new_symbol_used_by_live_new_function_is_allowed(tmp_path):
    """可达性分析：新增常量被「活着的新增函数」使用时，整条链都有效。

    回归来源：历史回放 486a7415（新增 10 个模块级常量 + 使用它们的函数，
    该函数接入生产）。早期实现把这 10 个常量全判成死代码（误报），
    修复后需保持放行。
    """
    _write_project(tmp_path, {
        "pkg/mod.py": OLD_CODE,
        "pkg/other.py": "from pkg.mod import helper\n\nVALUE = helper()\n",
    })
    new = (
        "NEW_CONST = 7\n"
        "\n"
        "def helper():\n"
        "    return NEW_CONST\n"
        "\n\n"
        + OLD_CODE
    )
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is True, f"应放行，实际拦截: {res.get('orphans')}"
    assert res["orphans"] == []


def test_new_symbol_used_only_by_dead_new_function_blocked(tmp_path):
    """新增函数自己也没有外部消费者 → 它与它用的常量都是死代码。"""
    _write_project(tmp_path, {"pkg/mod.py": OLD_CODE})
    new = (
        "NEW_CONST = 7\n"
        "\n"
        "def helper():\n"
        "    return NEW_CONST\n"
        "\n\n"
        + OLD_CODE
    )
    res = check_new_symbol_consumers(
        "pkg/mod.py", new, project_root=str(tmp_path), old_code=OLD_CODE
    )
    assert res["ok"] is False
    assert "NEW_CONST" in res["orphans"]
    assert "helper" in res["orphans"]


# ============================================================================
# 门3.13：已有符号被掏空 / 删除类目标未真删除
#
# 事故（fd7b6f1d，2026-12-04 12:23）：RSI 把
#   def _try_llm_repair_layer(self, raw_text):
#       return self._schema_contract_fallback(raw_text, None, self)
# 掏空成
#   def _try_llm_repair_layer(self):
#       return None
# 符号还在（门3.12 的「新增符号」差分看不见它），但**能力已被移除**；
# 测试全绿、门禁全过，提交信息还宣称"零复杂度增加的删除方案"。
#
# 与门3.7 的分工（实测互补）：门3.7 需「有非 None 返回注解」+
# 「公开或名字带取值暗示」+「work==0」三重限制叠加，无返回注解的私有方法
# 被直接 skip —— fd7b6f1d 正是这样漏过的。门3.13 不看返回注解、覆盖私有方法。
# ============================================================================

from auto_evolve.engine.dead_code_guard import (  # noqa: E402
    check_symbol_hollowing,
)


class TestSymbolHollowing:
    """门3.13 判定口径。"""

    def test_real_incident_hollowing_is_blocked(self) -> None:
        """真实事故 fd7b6f1d：掏空必须被拦。"""
        old = (
            "class P:\n"
            "    def _try_llm_repair_layer(self, raw_text):\n"
            "        return self._fallback(raw_text)\n"
        )
        new = (
            "class P:\n"
            "    def _try_llm_repair_layer(self):\n"
            "        return None\n"
        )
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is False
        assert "_try_llm_repair_layer" in res["hollowed"]

    def test_pass_body_is_hollowing(self) -> None:
        old = "def f(x):\n    return x * 2\n"
        new = "def f(x):\n    pass\n"
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is False
        assert "f" in res["hollowed"]

    def test_ellipsis_body_is_hollowing(self) -> None:
        old = "def f(x):\n    return x * 2\n"
        new = "def f(x):\n    ...\n"
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is False

    def test_empty_container_return_is_hollowing(self) -> None:
        old = "def f(x):\n    return {'a': x}\n"
        new = "def f(x):\n    return {}\n"
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is False

    def test_real_deletion_passes(self) -> None:
        """真删除（def 整个消失）必须放行 —— 这是门要鼓励的形态。"""
        old = (
            "class P:\n"
            "    def _try_llm_repair_layer(self, raw_text):\n"
            "        return self._fallback(raw_text)\n"
        )
        new = "class P:\n    pass\n"
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is True
        assert res["hollowed"] == []

    def test_already_hollow_old_version_is_not_regression(self) -> None:
        """旧版本来就是空壳 → 不算掏空（避免对存量协议桩反复卡死）。"""
        old = "def f(x):\n    return None\n"
        new = "def f(x):\n    return None\n"
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is True

    def test_normal_refactor_passes(self) -> None:
        """正常改写（仍是实质实现）必须放行 —— 防止误伤正常进化。"""
        old = "def f(x):\n    return x * 2\n"
        new = "def f(x):\n    y = x * 2\n    return y\n"
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is True
        assert res["hollowed"] == []

    def test_public_api_exemption_allows_hollowing(self) -> None:
        old = "def f(x):\n    return x * 2\n"
        new = (
            "# evolve: public-api\n"
            "def f(x):\n"
            "    return None\n"
        )
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is True

    def test_allow_hollow_exemption(self) -> None:
        old = "def f(x):\n    return x * 2\n"
        new = (
            "# evolve: allow-hollow\n"
            "def f(x):\n"
            "    return None\n"
        )
        res = check_symbol_hollowing("x.py", new, old_code=old)
        assert res["ok"] is True

    def test_fake_deletion_is_blocked(self) -> None:
        """导师要求删除 xxx.py::sym，但 sym 仍存在 → 拦（哪怕已掏空）。"""
        old = "def sym():\n    return 1\n"
        new = "def sym():\n    return None\n"
        res = check_symbol_hollowing(
            "json_parser.py", new, old_code=old,
            goal="请真正删除 json_parser.py::sym 死代码",
        )
        assert res["ok"] is False
        assert res["not_deleted"]

    def test_fake_deletion_passes_when_symbol_gone(self) -> None:
        old = "def sym():\n    return 1\n"
        new = "def other():\n    return 1\n"
        res = check_symbol_hollowing(
            "json_parser.py", new, old_code=old,
            goal="请真正删除 json_parser.py::sym 死代码",
        )
        assert res["ok"] is True

    def test_non_deletion_goal_not_affected(self) -> None:
        """无删除意图的目标文本不应触发假删除判定。"""
        old = "def sym():\n    return 1\n"
        new = "def sym():\n    return 2\n"
        res = check_symbol_hollowing(
            "json_parser.py", new, old_code=old,
            goal="优化 json_parser.py::sym 的错误信息",
        )
        assert res["ok"] is True


class TestDeadShellDetection:
    """门3.13 形态3：新增空壳函数且零生产消费者 → 拦。"""

    def test_new_empty_shell_without_consumer_is_blocked(self) -> None:
        old = "def keep():\n    return 1\n"
        new = (
            "def keep():\n"
            "    return 1\n"
            "\n"
            "def brand_new_shell():\n"
            "    return None\n"
        )
        res = check_symbol_hollowing(
            "auto_evolve/engine/dead_code_guard.py", new, old_code=old,
        )
        assert res["ok"] is False
        assert "brand_new_shell" in res.get("dead_shells", [])

    def test_new_shell_with_consumer_is_allowed(self, tmp_path) -> None:
        """空壳但**有真实生产消费者** → 放行（可能是协议桩）。"""
        pkg = tmp_path / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        target = pkg / "mod_a.py"
        target.write_text(
            "def used_shell():\n    return None\n", encoding="utf-8",
        )
        # 另一个文件真正调用它 → 有生产消费者
        (pkg / "mod_b.py").write_text(
            "from pkg.mod_a import used_shell\n\n"
            "def caller():\n    return used_shell()\n",
            encoding="utf-8",
        )
        old = "def keep():\n    return 1\n"
        new = (
            "def keep():\n"
            "    return 1\n"
            "\n"
            "def used_shell():\n"
            "    return None\n"
        )
        res = check_symbol_hollowing(
            str(target), new, old_code=old, project_root=str(tmp_path),
        )
        assert res["ok"] is True, res["reason"]

    def test_new_shell_in_dead_code_island_is_blocked(self) -> None:
        """空壳只被同文件的新增函数调用、而那个函数也无外部消费者
        → 死代码岛 → 拦（与门3.12 口径一致）。"""
        old = "def keep():\n    return 1\n"
        new = (
            "def keep():\n"
            "    return 1\n"
            "\n"
            "def used_shell():\n"
            "    return None\n"
            "\n"
            "def caller():\n"
            "    return used_shell()\n"
        )
        res = check_symbol_hollowing(
            "auto_evolve/engine/dead_code_guard.py", new, old_code=old,
        )
        assert res["ok"] is False
        assert "used_shell" in res.get("dead_shells", [])

    def test_new_real_function_is_allowed(self) -> None:
        """新增有实质实现的函数 → 放行（正常进化不能被拦）。"""
        old = "def keep():\n    return 1\n"
        new = (
            "def keep():\n"
            "    return 1\n"
            "\n"
            "def real_new(x):\n"
            "    y = x * 2\n"
            "    return y\n"
        )
        res = check_symbol_hollowing(
            "auto_evolve/engine/dead_code_guard.py", new, old_code=old,
        )
        assert res["ok"] is True


class TestHollowingVsGate37:
    """门3.13 与门3.7 互补，不是重复造轮子（实测 fd7b6f1d 门3.7 放行）。"""

    def test_gate37_misses_but_gate313_catches(self) -> None:
        from auto_evolve.engine.source_evolution import (
            SourceCodeEvolutionExecutor,
        )
        old = subprocess.run(
            ["git", "show", "fd7b6f1d^:auto_evolve/engine/json_parser.py"],
            capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT),
        ).stdout
        new = subprocess.run(
            ["git", "show", "fd7b6f1d:auto_evolve/engine/json_parser.py"],
            capture_output=True, text=True, encoding="utf-8", cwd=str(REPO_ROOT),
        ).stdout
        if not old or not new:
            pytest.skip("取不到 fd7b6f1d 历史版本")
        ex = SourceCodeEvolutionExecutor(project_root=str(REPO_ROOT))
        r37 = ex._check_hollow_or_dead_functions(
            str(REPO_ROOT / "auto_evolve/engine/json_parser.py"), new,
        )
        assert r37["ok"] is True, "前提：门3.7 对该事故本就放行"
        r313 = check_symbol_hollowing(
            "auto_evolve/engine/json_parser.py", new, old_code=old,
        )
        assert r313["ok"] is False
        assert "_try_llm_repair_layer" in r313["hollowed"]
