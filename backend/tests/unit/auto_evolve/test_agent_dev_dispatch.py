"""回归测试：AgentSourceEvolutionExecutor._dispatch 对 improve_own_code 的路由。

历史 bug（2026-10-08 实锤，生产日志复现）：
    [yzt.engine.agent_dev] ERROR: 动作分派失败: improve_own_code -> search_documents 工具进化模块
        for root, _, files in os.walk(target_dir):
    TypeError: expected str, bytes or os.PathLike object, not EvolutionAction

根因：_dispatch 把 improve_own_code 动作派给遗留扫描方法
_improve_own_code(self, target_dir: str)，后者对 EvolutionAction 调 os.walk 抛 TypeError，
被兜底成「执行失败」，并在生产中把 search_documents 等 target 的 improve_own_code
全部误判无效（因果倒置拉黑）。

修复：_dispatch 改为路由到真入口 _run_agent_feature（内部再按需降级 base 单文件通道），
并删除遗留扫描方法以消除「同名方法」陷阱。

这些测试绕过 AgentSourceEvolutionExecutor.__init__ 的重度依赖（_DevTools / FitnessJudge），
仅装配 _dispatch 实际用到的属性，聚焦验证分派路由本身。
"""
import pytest

from auto_evolve.engine.agent_dev import AgentSourceEvolutionExecutor
from auto_evolve.engine.llm_rsi import EvolutionAction


class _StubBase:
    """极简 base_executor：记录被调用的动作并返回成功标记。"""

    def __init__(self) -> None:
        self.llm = None
        self.calls: list = []

    def _improve_own_code(self, action):
        self.calls.append(action)
        return "BASE_OK"

    def _project_root(self):
        return "."


def _make_executor():
    # 绕过 __init__ 重度依赖，只装配 _dispatch 实际用到的属性
    ex = object.__new__(AgentSourceEvolutionExecutor)
    ex.base_executor = _StubBase()
    ex.tool_error_classifier = None

    # 拦截真实 agent 规划（无需 LLM/网络），直接委派给 base 以验证路由是否正确到达真入口
    def _fake_run_agent_feature(action, hint):  # noqa: ANN001
        return ex.base_executor._improve_own_code(action)

    ex._run_agent_feature = _fake_run_agent_feature
    return ex


def test_dispatch_improve_own_code_routes_to_agent_feature():
    """improve_own_code 必须路由到 _run_agent_feature（真入口），而非遗留扫描方法。"""
    ex = _make_executor()
    action = EvolutionAction(
        action="improve_own_code",
        target="search_documents 工具进化模块",
        params={"hint": "enhance search_documents evolution"},
        reason="regression: routing fix",
    )

    result = ex._dispatch(action)

    # 1) 必须真正到达真入口并委派给 base_executor._improve_own_code
    assert ex.base_executor.calls, (
        "improve_own_code 必须路由到 base_executor._improve_own_code，"
        "而非遗留扫描方法（os.walk(action) TypeError）"
    )
    # 2) 返回值必须是真入口产物，而不是被兜底成的「执行失败」
    assert result == "BASE_OK"
    assert "执行失败" not in result
    # 3) 绝不能出现旧 bug 的 os.walk / TypeError 痕迹
    assert "os.walk" not in result
    assert "TypeError" not in result


def test_agent_dev_has_no_legacy_scan_method_trap():
    """agent_dev 类自身不应再定义遗留扫描方法 _improve_own_code(self, target_dir: str)。

    查 __dict__（而非 hasattr）以排除父类继承的同名方法，确保「同名方法」陷阱已消除。
    """
    assert "_improve_own_code" not in AgentSourceEvolutionExecutor.__dict__, (
        "agent_dev 类上不应直接定义遗留扫描方法 _improve_own_code(self, target_dir:str)；"
        "若重现，分派极易再次错路调用它并触发 os.walk(action) TypeError"
    )
