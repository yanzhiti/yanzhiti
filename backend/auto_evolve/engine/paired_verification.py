# -*- coding: utf-8 -*-
"""配对验证门控（P0）。

把「验证阶段的结论」与「执行阶段的结果」绑定成单一裁决：只有执行成功
且有实质产出时，should_adopt 才允许为真。同时识别占位假闭环日志
（hypothesis=test / file=target.py / 零测试却 success），在写入前降级。

设计依据：EvoOntology 的配对验证门控——候选必须与父版本在同验证集、
同预算下对比，提升超阈值才采纳；去掉该门控消融掉 11.2 点。
"""
from __future__ import annotations

from typing import Any

PLACEHOLDER_HYPOTHESES = {"test", "testing", "todo", "n/a", "none", ""}
PLACEHOLDER_FILES = {"target.py", "test.py", "foo.py", "bar.py", "tmp.py"}

_FAILURE_MARKERS = ("失败", "被拒绝", "error", "traceback", "未达成")


def is_placeholder_log(entry: dict[str, Any]) -> bool:
    """识别占位假闭环日志。

    判据（满足任一即为占位）：
    - hypothesis 是 test/todo 等占位值；
    - changes 指向 target.py 等幻觉产物文件；
    - 声称 success 但零测试证据且改动了 .py 文件。
    """
    hyp = str(entry.get("hypothesis", "") or "").strip().lower()
    changes = entry.get("changes") or []
    files = {
        str(c.get("file", "") or "").replace("\\", "/").split("/")[-1].lower()
        for c in changes if isinstance(c, dict)
    }
    tests_run = 0
    try:
        tests_run = int(entry.get("tests_run", 0) or 0)
    except (TypeError, ValueError):
        pass
    outcome = str(entry.get("outcome", "") or "").lower()
    if hyp in PLACEHOLDER_HYPOTHESES:
        return True
    if files & PLACEHOLDER_FILES:
        return True
    if outcome == "success" and tests_run == 0 and any(f.endswith(".py") for f in files):
        return True
    return False


def compute_paired_verdict(
    validation_should_adopt: bool,
    evolution_actions: list[dict[str, Any]],
    tests_passed: bool | None = None,
) -> tuple[bool, str]:
    """执行后的配对裁决。返回 (是否可采纳, 裁决原因)。

    验证阶段说可采纳不算数：必须有至少一个实质成功动作、零失败动作，
    且测试未失败，才允许 should_adopt 为真。
    注：2026-12-23 P0 起，源码落地的最终判据为下方
    ``evaluate_source_machine_gate``（机器四件套），本函数保留供内置动作
    与兼容调用使用，LLM 的 should_adopt 不再单独决定源码能否落地。
    """
    if not validation_should_adopt:
        return False, "validation_rejected"
    return evaluate_action_string_evidence(evolution_actions, tests_passed)


def evaluate_action_string_evidence(
    evolution_actions: list[dict[str, Any]],
    tests_passed: bool | None = None,
) -> tuple[bool, str]:
    """动作文案层面的无失败/有实质产出判据（不含 LLM 采纳权）。"""
    if not evolution_actions:
        return False, "no_executed_action"
    try:
        from .rsi_loop import _has_substantive_result as _is_substantive
    except Exception:  # noqa: BLE001
        def _is_substantive(result: object) -> bool:
            return bool(str(result or "").strip())

    substantive = 0
    failed = 0
    for action in evolution_actions:
        if not isinstance(action, dict):
            continue
        result = str(action.get("result", "") or "")
        lowered = result.lower()
        if any(marker in result or marker in lowered for marker in _FAILURE_MARKERS):
            failed += 1
        elif _is_substantive(result):
            substantive += 1
    if failed and substantive == 0:
        return False, "all_actions_failed"
    if substantive == 0:
        return False, "no_substantive_output"
    if failed:
        return False, "partial_failure"
    if tests_passed is False:
        return False, "tests_failed"
    return True, "paired_verified"


# ---------------------------------------------------------------------------
# 2026-12-23 P0-2：机器四件套门禁（取代 LLM 自评采纳权）
# ---------------------------------------------------------------------------

PLACEHOLDER_BASENAMES = frozenset(
    {name.lower() for name in PLACEHOLDER_FILES} | {"hello.py"}
)
#: 自修改允许落地的源码目录前缀（测试目录一律只读，SWE-bench 铁律：
#: 模型只能改源码，验收测试由评测侧掌握，改测试过关 = 奖励黑客）。
SELF_MOD_ALLOWED_PREFIXES = ("auto_evolve/engine/", "src/yanzhiti/")


def is_forbidden_self_mod_target(target: Any) -> tuple[bool, str]:
    """判断某目标文件路径是否禁止被自修改触碰。返回 (是否禁止, 原因码)。

    仅对 `.py` 路径生效；非文件型 target（如工具名 ``send_email``）返回 (False, "")。
    """
    raw = str(target or "").strip().replace("\\", "/")
    if not raw.lower().endswith(".py"):
        return False, ""
    while raw.startswith("./"):
        raw = raw[2:]
    if ".." in raw.split("/"):
        return True, "path_traversal"
    rel = raw
    if len(raw) > 2 and raw[1] == ":":  # Windows 绝对路径 → 尝试归一到仓库相对路径
        import os as _os
        _root = _os.path.dirname(_os.path.dirname(
            _os.path.dirname(_os.path.abspath(__file__))
        )).replace("\\", "/").rstrip("/") + "/"
        rel = raw[len(_root):] if raw.lower().startswith(_root.lower()) else raw[3:]
    base = rel.rsplit("/", 1)[-1].lower()
    if base in PLACEHOLDER_BASENAMES:
        return True, f"placeholder_file:{base}"
    if rel.startswith("tests/") or base.startswith("test_") or base == "conftest.py":
        return True, f"tests_readonly:{rel}"
    if "/" not in rel:
        return True, f"bare_root_py_forbidden:{rel}"
    if not rel.startswith(SELF_MOD_ALLOWED_PREFIXES):
        return True, f"outside_source_whitelist:{rel}"
    return False, ""


def _strip_docstrings(tree: Any) -> Any:
    import ast as _ast
    for node in _ast.walk(tree):
        if isinstance(node, (_ast.Module, _ast.FunctionDef,
                             _ast.AsyncFunctionDef, _ast.ClassDef)):
            body = getattr(node, "body", None)
            if (body and isinstance(body[0], _ast.Expr)
                    and isinstance(body[0].value, _ast.Constant)
                    and isinstance(body[0].value.value, str)):
                node.body = body[1:] or [_ast.Pass()]
    return tree


def has_meaningful_py_change(old_code: str, new_code: str) -> bool:
    """判断两个 Python 文本之间是否存在**非注释/非 docstring** 的真实代码差异。

    纯注释/纯 docstring/空白格式改动（如 commit 52e40d9c 仅改一行注释）返回 False。
    new_code 语法非法返回 False。
    """
    import ast as _ast
    if (old_code or "") == (new_code or ""):
        return False
    try:
        old_tree = _strip_docstrings(_ast.parse(old_code or ""))
        new_tree = _strip_docstrings(_ast.parse(new_code or ""))
    except SyntaxError:
        return False
    return _ast.dump(old_tree, include_attributes=False) != _ast.dump(
        new_tree, include_attributes=False
    )


def evaluate_source_machine_gate(
    *,
    evolution_actions: list[dict[str, Any]],
    changed_files: list[str],
    before_map: dict[str, str],
    after_map: dict[str, str],
    fitness: dict[str, Any] | None = None,
    acceptance_after: dict[str, Any] | None = None,
    regression_accepted: bool = True,
    proposal_name: str = "",
    progressive_allowed: bool = False,
) -> tuple[bool, str]:
    """源码落地机器四件套（单一裁决入口，纯函数便于测试与变异验证）。

    四关全过才允许 ``adopted=True`` 且归档在 master 落地：
      1. 占位/红线/只读测试目标零触碰（含 ``is_placeholder_log`` 占位假闭环识别）；
      2. 至少一个 ``.py`` 文件存在非注释/非 docstring 的真实净改动
         （且未被内层门回滚成净零差异）；
      3. 回归门通过，且真 fitness（若有）无 REJECT、无新增失败；
      4. 功能收益机器实证：
         - 真实任务（传了 ``acceptance_after``）：验收测试 ``all_passed``
           且裁判未劣化（before 不可复现已在执行前拦截）；
         - 非真实任务（无 acceptance_test）：必须有真 fitness 正收益裁决
           （``ACCEPT`` / ``IMPROVED``，纯 ``NEUTRAL`` 或没跑 fitness 一律拒）。
    """
    # 关1：占位 / 红线 / 测试只读
    # 注：文件占位（target.py 等）统一由下方 is_forbidden_self_mod_target 判定；
    # 提案名只拦显式占位词（不用空串，避免规则式/hint 无名提案被误杀）。
    if proposal_name.strip().lower() in (PLACEHOLDER_HYPOTHESES - {""}):
        return False, "placeholder_log_or_name"
    check_targets = list(changed_files or [])
    for act in evolution_actions or []:
        if isinstance(act, dict):
            t = str(act.get("target") or "")
            if t.endswith(".py"):
                check_targets.append(t)
    for f in check_targets:
        bad, why = is_forbidden_self_mod_target(f)
        if bad:
            return False, why

    # 关2：真实净代码差异（非纯注释 / 非被回滚净零）
    py_files = [f for f in dict.fromkeys(changed_files or []) if f.endswith(".py")]
    if not py_files:
        return False, "no_py_target_files"
    has_real_diff = any(
        has_meaningful_py_change(before_map.get(f, ""), after_map.get(f, ""))
        for f in py_files
    )
    if not has_real_diff:
        return False, "trivial_or_no_net_code_diff"

    # 关3：回归门 + 真 fitness 不退化
    if not regression_accepted:
        return False, "regression_gate_rejected"
    if fitness is not None:
        if not fitness.get("ok", True) or fitness.get("verdict") == "REJECT" \
                or fitness.get("new_failures"):
            return False, "fitness_regressed"

    # 动作层面至少有一个实质非失败产出（防御：diff 存在但执行结果被门判失败）
    _s_ok, _s_why = evaluate_action_string_evidence(evolution_actions)
    if not _s_ok and _s_why != "partial_failure":
        # 注意：若代码确有净 diff 但 result 文案命中了「错误」等词（如描述修好了 error），
        # 只在所有动作都被判失败时不放行，避免文案误杀真实代码改动。
        if _s_why in ("all_actions_failed", "no_substantive_output"):
            return False, f"action_evidence:{_s_why}"

    # 关4：功能收益机器实证（LLM 的 should_adopt 完全不参与此判断）
    if acceptance_after is not None:
        if acceptance_after.get("degraded"):
            return False, "acceptance_judge_degraded"
        if not acceptance_after.get("all_passed"):
            return False, "acceptance_not_resolved"
        return True, "machine_verified_acceptance"

    if fitness is None:
        return False, "no_machine_fitness_evidence"
    if fitness.get("verdict") not in ("ACCEPT", "IMPROVED"):
        # 受控渐进采纳（2026-12-25）：测试目录只读（P0-2 防改测试过关）且
        # 基线全绿 → 引擎既拿不到 IMPROVED（不能新增测试）也拿不到 ACCEPT
        # （没有可修失败），于是 12 门全过、真 fitness 零新失败的干净补丁
        # 仍永久卡死在 fitness_no_lift:NEUTRAL。
        # 仅在显式 progressive_allowed（每日限额，见 rsi_loop）且 0 新失败、
        # 评测有效、真实净 diff、回归门通过时放行；improvement 不虚增，
        # 归档 reason 明确标注渐进，不冒充能力提升。
        if (
            progressive_allowed
            and fitness.get("verdict") == "NEUTRAL"
            and fitness.get("ok", True)
            and not fitness.get("new_failures")
        ):
            return True, "machine_verified_progressive_no_regression"
        return False, f"fitness_no_lift:{fitness.get('verdict')}"
    return True, "machine_verified_fitness"


def adoption_honesty_rate(entries: list[dict[str, Any]]) -> float:
    """采纳账面诚实率（SPEC-S1-M1）。

    在所有 adopted=True 的条目中，实际有实质产出（非 no-op / 非被拒 / 非空）
    的比例。复用 rsi_loop 的 _has_substantive_result 作为单一判据。
    空样本返回 0.0（无可信采纳证据，保守）。
    """
    entries = entries or []
    try:
        from .rsi_loop import _has_substantive_result as _is_substantive
    except Exception:  # noqa: BLE001
        _NOOP_MARKERS = ("no-op", "noop", "none", "null", "rejected", "reject")

        def _is_substantive(result: object) -> bool:
            text = str(result or "").strip().lower()
            if not text:
                return False
            return text not in _NOOP_MARKERS
    adopted = [e for e in entries if isinstance(e, dict) and e.get("adopted")]
    if not adopted:
        return 0.0
    real = sum(1 for e in adopted if _is_substantive(e.get("result", "")))
    return round(real / len(adopted), 4)
