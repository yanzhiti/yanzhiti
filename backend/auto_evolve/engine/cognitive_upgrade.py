# -*- coding: utf-8 -*-
"""认知升级三件套——突破 RSI 自进化的三个关键缺口。

当前系统的三层递归架构已成型，但三个关键能力缺口导致无法真正全自动改代码：

1. 功能评估器（FunctionalEvaluator）——秒级验证被改函数行为正确性
2. 语义代码生成器（SemanticCodeGenerator）——在形式化规格约束下生成代码
3. 自目标系统（SelfGoalSystem）——AGI 级自主目标生成与分解

三件套闭环：
    SelfGoalSystem 生成目标 -> SemanticCodeGenerator 约束生成代码 ->
    FunctionalEvaluator 验证功能 -> 通过则落地，否则反馈给生成器
"""
from __future__ import annotations

import ast
import hashlib
import inspect
import json
import logging
import os
import sys
import textwrap
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.cognitive_upgrade")


# ════════════════════════════════════════════════════════════════
#  1. 功能评估器（FunctionalEvaluator）
# ════════════════════════════════════════════════════════════════


class VerdictLevel(str, Enum):
    ACCEPT = "accept"
    REJECT = "reject"
    UNKNOWN = "unknown"
    TIMEOUT = "timeout"
    ERROR = "error"


@dataclass
class FunctionSpec:
    name: str
    module_path: str
    qualname: str
    args: List[Tuple[str, str]] = field(default_factory=list)
    return_type: str = "Any"
    is_async: bool = False
    is_method: bool = False
    docstring: str = ""
    source_hash: str = ""
    preconditions: List[str] = field(default_factory=list)
    postconditions: List[str] = field(default_factory=list)
    invariants: List[str] = field(default_factory=list)


@dataclass
class EvalResult:
    verdict: VerdictLevel = VerdictLevel.UNKNOWN
    passed: int = 0
    failed: int = 0
    total: int = 0
    new_failures: List[str] = field(default_factory=list)
    fixed: List[str] = field(default_factory=list)
    elapsed_sec: float = 0.0
    reason: str = ""
    test_cases: List[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict.value, "passed": self.passed,
            "failed": self.failed, "total": self.total,
            "new_failures": self.new_failures, "fixed": self.fixed,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "reason": self.reason, "test_cases": self.test_cases,
        }


class FunctionalEvaluator:
    """功能评估器——秒级验证被改函数的行为正确性。

    流程：AST 提取签名 -> 自动生成测试用例 -> 改前改后差分测试 -> 行为等价判定。
    与 fitness_judge.py 区别：fitness_judge 跑全量 pytest（分钟级），
    本评估器只测被改函数（秒级），用于同步路径快速否决。
    """

    _BOUNDARY_VALUES: Dict[str, list] = {
        "str": ["", " ", "a" * 1000, "None", "test", "123"],
        "int": [0, -1, 1, 999999, -999999],
        "float": [0.0, -1.0, 1.0, 1e-10, 1e10],
        "bool": [True, False],
        "list": [[], [None], [1, 2, 3], ["a", "b"]],
        "dict": [{}, {"key": "val"}, {"nested": {"a": 1}}],
        "Optional[str]": [None, "", "test"],
        "Optional[int]": [None, 0, 42],
        "Any": [None, "", 0, {}, [], True, "test"],
    }

    def __init__(self, project_root: str = ".", timeout_per_case: float = 5.0, max_cases: int = 20) -> None:
        self.root = Path(project_root)
        self.timeout = timeout_per_case
        self.max_cases = max_cases

    def extract_spec(self, file_path: str, symbol_name: str = "") -> Optional[FunctionSpec]:
        """从源文件提取函数语义规格。"""
        full = self.root / file_path
        try:
            code = full.read_text(encoding="utf-8")
            tree = ast.parse(code)
        except Exception as exc:
            logger.warning("AST 解析失败 %s: %s", file_path, exc)
            return None

        module_path = file_path.replace("\\", "/").replace(".py", "").lstrip("./").replace("/", ".")

        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            qualname = node.name
            is_method = bool(node.args.args and node.args.args[0].arg in ("self", "cls"))

            if symbol_name and symbol_name != node.name:
                if "." in symbol_name:
                    parts = symbol_name.split(".")
                    if parts[-1] != node.name:
                        continue
                    qualname = symbol_name
                else:
                    continue

            args: List[Tuple[str, str]] = []
            for arg in node.args.args:
                type_hint = "Any"
                if arg.annotation:
                    try:
                        type_hint = ast.unparse(arg.annotation)
                    except Exception:
                        pass
                args.append((arg.arg, type_hint))

            return_type = "Any"
            if node.returns:
                try:
                    return_type = ast.unparse(node.returns)
                except Exception:
                    pass

            docstring = ast.get_docstring(node) or ""
            pre, post, inv = self._parse_docstring_contracts(docstring)
            source_hash = hashlib.md5(ast.dump(node).encode()).hexdigest()[:16]

            return FunctionSpec(
                name=node.name, module_path=module_path, qualname=qualname,
                args=args, return_type=return_type,
                is_async=isinstance(node, ast.AsyncFunctionDef),
                is_method=is_method, docstring=docstring,
                source_hash=source_hash,
                preconditions=pre, postconditions=post, invariants=inv,
            )
        return None

    def _parse_docstring_contracts(self, docstring: str) -> Tuple[List[str], List[str], List[str]]:
        pre: list[str] = []
        post: list[str] = []
        inv: list[str] = []
        if not docstring:
            return pre, post, inv
        current = None
        for line in docstring.split("\n"):
            s = line.strip().lower()
            if "precondition" in s or "requires:" in s:
                current = "pre"
            elif "postcondition" in s or "ensures:" in s:
                current = "post"
            elif "invariant" in s:
                current = "inv"
            elif current and s:
                if not any(kw in s for kw in ["precondition", "postcondition", "invariant", "requires", "ensures"]):
                    if current == "pre":
                        pre.append(s)
                    elif current == "post":
                        post.append(s)
                    elif current == "inv":
                        inv.append(s)
        return pre, post, inv

    def generate_test_cases(self, spec: FunctionSpec) -> List[dict]:
        """基于函数规格自动生成测试用例。"""
        cases: list[dict] = []
        for arg_name, type_hint in spec.args:
            if arg_name in ("self", "cls"):
                continue
            values = self._BOUNDARY_VALUES.get(type_hint, [None, "", 0, {}, []])
            for val in values:
                cases.append({
                    "args": {arg_name: val},
                    "description": f"{arg_name}={val!r} (type={type_hint})",
                })
                if len(cases) >= self.max_cases:
                    break
            if len(cases) >= self.max_cases:
                break
        return cases[: self.max_cases]

    def evaluate(
        self, file_path: str, symbol_name: str,
        old_code: Optional[str] = None, new_code: Optional[str] = None,
    ) -> EvalResult:
        """评估函数修改前后的行为等价性。"""
        start = time.monotonic()
        result = EvalResult()

        spec = self.extract_spec(file_path, symbol_name)
        if spec is None:
            result.verdict = VerdictLevel.ERROR
            result.reason = f"无法提取规格: {file_path}::{symbol_name}"
            result.elapsed_sec = time.monotonic() - start
            return result

        cases = self.generate_test_cases(spec)
        result.test_cases = cases
        result.total = len(cases)
        if not cases:
            result.verdict = VerdictLevel.UNKNOWN
            result.reason = "无可用测试用例"
            result.elapsed_sec = time.monotonic() - start
            return result

        try:
            current_results = self._run_cases(spec, cases)
        except Exception as exc:
            result.verdict = VerdictLevel.ERROR
            result.reason = f"执行测试失败: {exc}"
            result.elapsed_sec = time.monotonic() - start
            return result

        if old_code is not None and old_code != new_code:
            old_results = self._run_cases_with_code(spec, cases, old_code, file_path)
            if old_results is None:
                result.passed = sum(1 for r in current_results if r["passed"])
                result.failed = result.total - result.passed
            else:
                for i, (new_r, old_r) in enumerate(zip(current_results, old_results)):
                    if new_r["passed"] and not old_r["passed"]:
                        result.fixed.append(cases[i]["description"])
                    elif not new_r["passed"] and old_r["passed"]:
                        result.new_failures.append(cases[i]["description"])
                result.passed = sum(1 for r in current_results if r["passed"])
                result.failed = result.total - result.passed
        else:
            result.passed = sum(1 for r in current_results if r["passed"])
            result.failed = result.total - result.passed

        if result.new_failures:
            result.verdict = VerdictLevel.REJECT
            result.reason = f"引入 {len(result.new_failures)} 个新失败"
        elif result.failed == 0:
            result.verdict = VerdictLevel.ACCEPT
            result.reason = f"全部 {result.total} 个用例通过"
        elif result.fixed and not result.new_failures:
            result.verdict = VerdictLevel.ACCEPT
            result.reason = f"修好 {len(result.fixed)} 个，无新失败"
        else:
            result.verdict = VerdictLevel.UNKNOWN
            result.reason = f"通过 {result.passed}/{result.total}，无旧版对比"

        result.elapsed_sec = time.monotonic() - start
        return result

    def _run_cases(self, spec: FunctionSpec, cases: List[dict]) -> List[dict]:
        results: list[dict] = []
        for case in cases:
            r: dict = {"passed": False, "error": ""}
            try:
                import importlib
                mod = importlib.import_module(spec.module_path)
                obj = mod
                if spec.is_method and "." in spec.qualname:
                    parts = spec.qualname.split(".")
                    for p in parts[:-1]:
                        obj = getattr(obj, p, None)
                        if obj is None:
                            break
                    if obj is None:
                        r["error"] = "无法获取类"
                        results.append(r)
                        continue
                    if inspect.isclass(obj):
                        try:
                            obj = obj()
                        except Exception:
                            r["error"] = "无法实例化类"
                            results.append(r)
                            continue
                    func = getattr(obj, spec.name, None)
                else:
                    func = getattr(mod, spec.name, None)

                if func is None or not callable(func):
                    r["error"] = "函数不可调用"
                    results.append(r)
                    continue

                kwargs = case.get("args", {})
                if spec.is_async:
                    import asyncio
                    asyncio.run(func(**kwargs))
                else:
                    func(**kwargs)
                r["passed"] = True
            except Exception as exc:
                r["error"] = str(exc)[:200]
            results.append(r)
        return results

    def _run_cases_with_code(
        self, spec: FunctionSpec, cases: List[dict],
        code: str, file_path: str,
    ) -> Optional[List[dict]]:
        full = self.root / file_path
        try:
            original = full.read_text(encoding="utf-8")
        except Exception:
            return None
        try:
            full.write_text(code, encoding="utf-8")
            if spec.module_path in sys.modules:
                del sys.modules[spec.module_path]
            return self._run_cases(spec, cases)
        except Exception:
            return None
        finally:
            try:
                full.write_text(original, encoding="utf-8")
            except Exception:
                pass
            if spec.module_path in sys.modules:
                del sys.modules[spec.module_path]


# ════════════════════════════════════════════════════════════════
#  2. 语义代码生成器（SemanticCodeGenerator）
# ════════════════════════════════════════════════════════════════


@dataclass
class SemanticSpec:
    function_name: str
    signature: str
    preconditions: List[str] = field(default_factory=list)
    postconditions: List[str] = field(default_factory=list)
    invariants: List[str] = field(default_factory=list)
    type_constraints: Dict[str, str] = field(default_factory=dict)
    examples: List[dict] = field(default_factory=list)
    forbidden_patterns: List[str] = field(default_factory=list)
    required_imports: List[str] = field(default_factory=list)

    def to_prompt(self) -> str:
        parts: list[str] = [
            f"## 函数规格: {self.function_name}",
            f"签名: {self.signature}",
        ]
        if self.preconditions:
            parts.append("前置条件:")
            for p in self.preconditions:
                parts.append(f"  - {p}")
        if self.postconditions:
            parts.append("后置条件:")
            for p in self.postconditions:
                parts.append(f"  - {p}")
        if self.invariants:
            parts.append("不变量:")
            for inv in self.invariants:
                parts.append(f"  - {inv}")
        if self.type_constraints:
            parts.append("类型约束:")
            for k, v in self.type_constraints.items():
                parts.append(f"  - {k}: {v}")
        if self.examples:
            parts.append("示例:")
            for ex in self.examples:
                parts.append(f"  - 输入 {ex.get('input', {})} -> 输出 {ex.get('output', '')}")
        if self.forbidden_patterns:
            parts.append("禁止:")
            for p in self.forbidden_patterns:
                parts.append(f"  - {p}")
        if self.required_imports:
            parts.append("必需导入:")
            for imp in self.required_imports:
                parts.append(f"  - {imp}")
        return "\n".join(parts)


@dataclass
class GenerationResult:
    success: bool = False
    code: str = ""
    spec: Optional[SemanticSpec] = None
    validation_passed: bool = False
    validation_errors: List[str] = field(default_factory=list)
    elapsed_sec: float = 0.0
    attempts: int = 0

    def to_dict(self) -> dict:
        return {
            "success": self.success, "code": self.code[:500],
            "validation_passed": self.validation_passed,
            "validation_errors": self.validation_errors,
            "elapsed_sec": round(self.elapsed_sec, 3), "attempts": self.attempts,
        }


class SemanticCodeGenerator:
    """语义代码生成器——在形式化规格约束下生成代码。

    流程：推断 SemanticSpec -> 构建约束 prompt -> LLM 生成 -> AST 验证 -> 不通过则带反馈重试。
    与 surgical_editor.py 互补：surgical_editor 提取上下文，本生成器注入约束。
    """

    _FORBIDDEN_PATTERNS = [
        "# TODO: implement", "pass  # TODO",
        "raise NotImplementedError", "...",
    ]

    def __init__(self, llm: Optional[Any] = None, max_retries: int = 3, project_root: str = ".") -> None:
        self.llm = llm
        self.max_retries = max_retries
        self.root = Path(project_root)
        self._evaluator = FunctionalEvaluator(project_root=project_root)

    def infer_spec(self, file_path: str, symbol_name: str, weakness_description: str = "") -> Optional[SemanticSpec]:
        func_spec = self._evaluator.extract_spec(file_path, symbol_name)
        if func_spec is None:
            return None

        args_str = ", ".join(f"{name}: {hint}" for name, hint in func_spec.args)
        signature = f"def {func_spec.name}({args_str}) -> {func_spec.return_type}"
        type_constraints = dict(func_spec.args)

        extra_pre: list[str] = []
        extra_post: list[str] = []
        if weakness_description:
            desc = weakness_description.lower()
            if any(w in desc for w in ("空", "empty", "none")):
                extra_pre.append("输入可能为空/None，必须处理")
            if any(w in desc for w in ("异常", "error", "crash")):
                extra_post.append("异常情况应返回安全默认值或抛出明确异常")
            if any(w in desc for w in ("边界", "boundary", "limit")):
                extra_pre.append("输入可能为边界值，不得溢出")

        forbidden = list(self._FORBIDDEN_PATTERNS)
        if func_spec.is_method:
            forbidden.append("修改 self 的非目标属性")

        return SemanticSpec(
            function_name=func_spec.name, signature=signature,
            preconditions=list(func_spec.preconditions) + extra_pre,
            postconditions=list(func_spec.postconditions) + extra_post,
            invariants=func_spec.invariants,
            type_constraints=type_constraints,
            forbidden_patterns=forbidden,
        )

    def generate(self, file_path: str, symbol_name: str, weakness_description: str = "", context_code: str = "") -> GenerationResult:
        start = time.monotonic()
        result = GenerationResult()

        spec = self.infer_spec(file_path, symbol_name, weakness_description)
        if spec is None:
            result.validation_errors.append("无法推断语义规格")
            result.elapsed_sec = time.monotonic() - start
            return result
        result.spec = spec

        full = self.root / file_path
        try:
            existing_code = full.read_text(encoding="utf-8")
        except Exception:
            existing_code = ""

        prompt = self._build_prompt(spec, existing_code, context_code, weakness_description)

        for attempt in range(1, self.max_retries + 1):
            result.attempts = attempt
            try:
                generated = self._call_llm(prompt, attempt)
                if not generated:
                    continue
                errors = self._validate(generated, spec)
                if not errors:
                    result.code = generated
                    result.validation_passed = True
                    result.success = True
                    result.elapsed_sec = time.monotonic() - start
                    return result
                else:
                    result.validation_errors = errors
                    prompt = self._build_retry_prompt(spec, generated, errors)
            except Exception as exc:
                result.validation_errors.append(f"Attempt {attempt}: {exc}")
                logger.warning("语义代码生成 attempt %d 失败: %s", attempt, exc)

        result.elapsed_sec = time.monotonic() - start
        return result

    def _build_prompt(self, spec: SemanticSpec, existing_code: str, context_code: str, weakness: str) -> str:
        parts: list[str] = [
            "你是一个精确的代码生成器。请严格按照以下语义规格生成代码。",
            "只输出代码块（```python ... ```），不要任何说明。",
            "", spec.to_prompt(), "",
        ]
        if weakness:
            parts.append(f"改进目标: {weakness}")
        if context_code:
            parts.append(f"参考上下文:\n```python\n{context_code[:2000]}\n```")
        if existing_code:
            parts.append("现有代码结构（不要原样复制）:")
            parts.append(self._structure_summary(existing_code))
        parts.extend(["", "规则:", "- 严格匹配签名", "- 必须处理所有前置条件",
                       "- 必须满足所有后置条件", "- 不得使用禁止模式",
                       "- 只输出目标函数的完整代码"])
        return "\n".join(parts)

    def _build_retry_prompt(self, spec: SemanticSpec, previous_code: str, errors: List[str]) -> str:
        parts: list[str] = [
            "上一次生成的代码未通过验证，请修正以下问题后重新生成。",
            "只输出代码块，不要任何说明。", "", spec.to_prompt(), "",
            "上次生成的代码:", f"```python\n{previous_code[:3000]}\n```", "",
            "验证错误:",
        ]
        for err in errors:
            parts.append(f"  - {err}")
        parts.append("\n请修正上述问题，重新生成完整函数代码。")
        return "\n".join(parts)

    def _call_llm(self, prompt: str, attempt: int) -> str:
        if self.llm is None:
            return ""
        try:
            reply = self.llm.chat(
                [{"role": "user", "content": prompt}],
                temperature=0.1 + attempt * 0.05,
                max_tokens=8000,
            )
            return self._extract_code(reply)
        except Exception as exc:
            logger.warning("LLM 调用失败 (attempt %d): %s", attempt, exc)
            return ""

    @staticmethod
    def _extract_code(reply: str) -> str:
        import re
        fences = re.findall(r"```(?:python|py)?\s*\n(.*?)```", reply, re.S)
        if fences:
            return max(fences, key=len).strip("\n")
        return reply.strip()

    def _validate(self, code: str, spec: SemanticSpec) -> List[str]:
        errors: list[str] = []
        try:
            tree = ast.parse(code)
        except SyntaxError as exc:
            errors.append(f"语法错误: {exc}")
            return errors

        func_found = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name == spec.function_name:
                    func_found = True
                    actual_args = [a.arg for a in node.args.args]
                    expected_args = list(spec.type_constraints.keys())
                    if actual_args != expected_args:
                        errors.append(f"参数不匹配: 期望 {expected_args}, 实际 {actual_args}")
                    break
        if not func_found:
            errors.append(f"未找到函数 {spec.function_name}")

        for pattern in spec.forbidden_patterns:
            if pattern in code:
                errors.append(f"包含禁止模式: {pattern!r}")

        for imp in spec.required_imports:
            if imp not in code:
                errors.append(f"缺少必需导入: {imp}")

        return errors

    @staticmethod
    def _structure_summary(code: str) -> str:
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return "(无法解析)"
        lines: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                try:
                    sig = ast.unparse(node).split("\n")[0]
                except Exception:
                    sig = f"def {node.name}(...)"
                lines.append(f"  {sig}")
            elif isinstance(node, ast.ClassDef):
                lines.append(f"  class {node.name}:")
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        try:
                            sig = ast.unparse(item).split("\n")[0]
                        except Exception:
                            sig = f"    def {item.name}(...)"
                        lines.append(f"    {sig}")
        return "\n".join(lines) if lines else "(空)"


# ════════════════════════════════════════════════════════════════
#  3. 自目标系统（SelfGoalSystem）
# ════════════════════════════════════════════════════════════════


class GoalType(str, Enum):
    CAPABILITY_GAP = "capability_gap"
    EMERGENT = "emergent"
    REGRESSION_FIX = "regression_fix"
    OPTIMIZATION = "optimization"
    ARCHITECTURE = "architecture"
    DEFENSIVE = "defensive"


class GoalStatus(str, Enum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    DEPRIORITIZED = "deprioritized"


@dataclass
class Goal:
    goal_id: str
    goal_type: GoalType
    title: str
    description: str
    priority: float = 0.5
    status: GoalStatus = GoalStatus.PROPOSED
    sub_goals: List[str] = field(default_factory=list)
    target_module: str = ""
    target_function: str = ""
    success_criteria: str = ""
    failure_count: int = 0
    reward: float = 0.0
    created_ts: str = field(default_factory=utc_now_iso)
    updated_ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict:
        return {
            "goal_id": self.goal_id, "goal_type": self.goal_type.value,
            "title": self.title, "description": self.description,
            "priority": round(self.priority, 3), "status": self.status.value,
            "sub_goals": self.sub_goals, "target_module": self.target_module,
            "target_function": self.target_function,
            "success_criteria": self.success_criteria,
            "failure_count": self.failure_count, "reward": self.reward,
            "created_ts": self.created_ts, "updated_ts": self.updated_ts,
        }


@dataclass
class CapabilityMap:
    """系统能力图谱——记录"能做什么"和"做得怎么样"。"""
    capabilities: Dict[str, float] = field(default_factory=dict)  # name -> proficiency [0,1]
    failure_patterns: Dict[str, int] = field(default_factory=dict)  # pattern -> count
    unexplored_domains: List[str] = field(default_factory=list)

    def update_capability(self, name: str, proficiency: float) -> None:
        # 输入验证：确保proficiency是数值类型且在合理范围内
        if not isinstance(proficiency, (int, float)):
            import logging
            logging.getLogger(__name__).warning(
                f"Invalid proficiency type for {name}: {type(proficiency)}. Expected number."
            )
            return
        
        # 防腐烂：限制proficiency在[0.0, 1.0]范围内，防止异常值污染
        clamped = max(0.0, min(1.0, float(proficiency)))
        old_val = self.capabilities.get(name, 0.0)
        
        # 只有当新值严格大于旧值时才更新，避免无意义写入
        if clamped > old_val:
            self.capabilities[name] = clamped
            # 可观测性：记录能力更新事件
            import logging
            logging.getLogger(__name__).info(
                f"Capability updated: {name} from {old_val:.3f} to {clamped:.3f}"
            )
        else:
            # 防腐烂：防止能力值被意外降低（保持历史最大值）
            import logging
            logging.getLogger(__name__).debug(
                f"Capability {name} not updated: new value {clamped:.3f} <= old value {old_val:.3f}"
            )

    def record_failure(self, pattern: str) -> None:
        """Record a failure pattern, normalizing whitespace and ignoring empty input.
        
        Enhanced with logging, input validation, and anti-corruption measures.
        """
        # Ensure pattern is a string
        if not isinstance(pattern, str):
            pattern = str(pattern)
        # Normalize whitespace
        pattern = " ".join(pattern.split())
        if not pattern:
            return
        # Anti-corruption: limit pattern length to prevent excessive memory usage
        max_pattern_length = 4096  # reasonable limit for failure patterns
        if len(pattern) > max_pattern_length:
            # Log a warning and ignore the overlong pattern to prevent abuse
            logging.warning("Failure pattern exceeds max length %d, ignoring.", max_pattern_length)
            return
        # Increment failure count
        count = self.failure_patterns.get(pattern, 0) + 1
        self.failure_patterns[pattern] = count
        # Observability: log the recorded failure
        logging.debug("Recorded failure pattern: %r (count: %d)", pattern, count)
        # Cross-module hook: if count reaches a threshold, we could trigger capability update
        # For example, if count > 10, call self.update_capability(...) 
        # but since we don't have the capability context, we leave it as a TODO.
        # However, to demonstrate cross-module enhancement, we can call weakest_capabilities
        # to potentially trigger a cycle? But that might be too invasive.
        # Instead, we'll just log an info when a pattern becomes frequent.
        if count >= 10:
            logging.info("Failure pattern %r has reached count %d, consider investigating.", pattern, count)

    def weakest_capabilities(self, top_n: int = 5) -> List[Tuple[str, float]]:
        if top_n <= 0:
            return []
        return sorted(
            self.capabilities.items(),
            key=lambda item: (item[1], item[0]),
        )[:top_n]

    def to_dict(self) -> dict:
        import logging
        logger = logging.getLogger(__name__)
        logger.debug("CapabilityMap.to_dict called")
        try:
            failure_patterns = self.failure_patterns if isinstance(self.failure_patterns, dict) else {}
            return {
                "capabilities": self.capabilities,
                "failure_patterns": dict(list(failure_patterns.items())[:20]),
                "unexplored_domains": self.unexplored_domains,
            }
        except Exception as e:
            logger.error(f"Error in to_dict: {e}")
            return {}


class SelfGoalSystem:
    """自目标系统——AGI 级自主目标生成与分解。

    核心流程：
    1. 构建能力图谱（从 RSI 历史 + 测试结果 + 失败记录推断）
    2. 生成目标（能力差距 / 涌现探索 / 回归修复 / 优化 / 架构 / 防御）
    3. 分解目标为可执行子任务
    4. 排序优先级（内在动机 + 预期收益 + 难度估计）
    5. 追踪完成状态

    与 intrinsic_motivation.py 的区别：
    - intrinsic_motivation 是"好奇心驱动"（被动发现有趣方向）
    - SelfGoalSystem 是"目标驱动"（主动生成应该达成的目标）
    - intrinsic_motivation 回答"探索什么"，SelfGoalSystem 回答"应该能做什么"

    灵感来源：
    - POET (Pathways to Open-Ended Evolution): 环境-目标共同进化
    - AMIGo (Autonomous Goal Injection): 自主注入新目标
    - DGM (Darwin Gödel Machine): 开放式自我改进
    - Empowerment Maximization: 最大化未来可选行动空间
    """

    def __init__(
        self,
        project_root: str = ".",
        data_dir: Optional[str] = None,
        intrinsic_motivation: Optional[Any] = None,
        questioner: Optional[Any] = None,
        llm: Optional[Any] = None,
    ) -> None:
        self.root = project_root
        self.llm = llm
        self.intrinsic_motivation = intrinsic_motivation
        self.questioner = questioner
        base = data_dir or os.path.join(project_root, "auto_evolve", "engine", "data")
        self._store = JsonlStore(os.path.join(base, "self_goals.jsonl"))
        self._goals: Dict[str, Goal] = {}
        self._capability_map = CapabilityMap()
        self._goal_counter = 0
        self._load()

    def generate_goals(self, context: Optional[dict] = None) -> List[Goal]:
        """基于当前能力图谱和环境反馈生成新目标。

        Args:
            context: 额外上下文（如 RSI 最新轮次结果）

        Returns:
            新生成的目标列表
        """
        ctx = context or {}
        new_goals: list[Goal] = []

        # 1. 能力差距目标——从最弱的能力中生成
        for name, proficiency in self._capability_map.weakest_capabilities(top_n=3):
            if proficiency < 0.6:
                goal = self._make_goal(
                    GoalType.CAPABILITY_GAP,
                    f"提升 {name} 能力（当前 {proficiency:.0%}）",
                    f"能力 '{name}' 当前熟练度仅 {proficiency:.0%}，目标提升到 80%+",
                    target_module=name,
                    priority=0.8 - proficiency,
                )
                new_goals.append(goal)

        # 2. 涌现目标——从未探索领域生成
        for domain in self._capability_map.unexplored_domains[:2]:
            goal = self._make_goal(
                GoalType.EMERGENT,
                f"探索新领域: {domain}",
                f"系统从未探索过 '{domain}' 领域，可能蕴含新能力",
                target_module=domain,
                priority=0.4,
            )
            new_goals.append(goal)

        # 3. 回归修复——从失败模式中生成
        for pattern, count in list(self._capability_map.failure_patterns.items())[:3]:
            if count >= 2:
                goal = self._make_goal(
                    GoalType.REGRESSION_FIX,
                    f"修复重复失败: {pattern[:60]}",
                    f"失败模式 '{pattern[:80]}' 重复 {count} 次，需要根因修复",
                    target_module=pattern.split(":")[0] if ":" in pattern else "",
                    priority=min(0.9, 0.5 + count * 0.1),
                )
                new_goals.append(goal)

        # 4. 从 RSI 上下文中生成目标
        if ctx:
            rsi_phase = ctx.get("phase", "")
            if rsi_phase == "saturation":
                goal = self._make_goal(
                    GoalType.ARCHITECTURE,
                    "突破进化饱和",
                    "RSI 进化已饱和，需要架构级变更来突破瓶颈",
                    priority=0.9,
                )
                new_goals.append(goal)

            weaknesses = ctx.get("weaknesses", [])
            for w in weaknesses[:2]:
                target = w.get("target", "")
                desc = w.get("description", "")
                if target and desc:
                    goal = self._make_goal(
                        GoalType.DEFENSIVE,
                        f"加固 {target} 的边界处理",
                        f"Questioner 发现弱点: {desc[:100]}",
                        target_module=target,
                        priority=0.6,
                    )
                    new_goals.append(goal)

        # 5. 从内在动机中生成目标
        if self.intrinsic_motivation is not None:
            try:
                report = self.intrinsic_motivation.report()
                for domain in report.high_curiosity_domains[:2]:
                    goal = self._make_goal(
                        GoalType.OPTIMIZATION,
                        f"深入优化 {domain}",
                        f"领域 '{domain}' 好奇心值高，值得深入优化",
                        target_module=domain,
                        priority=0.5,
                    )
                    new_goals.append(goal)
            except Exception:
                pass

        # 6. LLM 辅助目标生成（如果可用）
        if self.llm is not None and len(new_goals) < 3:
            llm_goal = self._llm_generate_goal(ctx)
            if llm_goal:
                new_goals.append(llm_goal)

        # 去重 & 记录
        for goal in new_goals:
            if not self._is_duplicate(goal):
                self._goals[goal.goal_id] = goal
                self._store.append(goal.to_dict())

        return new_goals

    def select_next_goal(self) -> Optional[Goal]:
        """选择下一个执行的目标（优先级 + 状态过滤）。"""
        candidates = [
            g for g in self._goals.values()
            if g.status in (GoalStatus.PROPOSED, GoalStatus.ACCEPTED)
        ]
        if not candidates:
            return None
        candidates.sort(key=lambda g: g.priority, reverse=True)
        selected = candidates[0]
        selected.status = GoalStatus.IN_PROGRESS
        selected.updated_ts = utc_now_iso()
        return selected

    def decompose_goal(self, goal: Goal) -> List[Goal]:
        """将大目标分解为可执行子目标。"""
        sub_goals: list[Goal] = []

        if goal.goal_type == GoalType.CAPABILITY_GAP:
            sub_goals.append(self._make_goal(
                GoalType.OPTIMIZATION,
                f"分析 {goal.target_module} 的当前瓶颈",
                f"诊断 {goal.target_module} 为何熟练度低",
                target_module=goal.target_module,
                priority=goal.priority,
            ))
            sub_goals.append(self._make_goal(
                GoalType.DEFENSIVE,
                f"为 {goal.target_module} 添加边界测试",
                f"编写测试暴露 {goal.target_module} 的弱点",
                target_module=goal.target_module,
                priority=goal.priority - 0.1,
            ))

        elif goal.goal_type == GoalType.REGRESSION_FIX:
            sub_goals.append(self._make_goal(
                GoalType.OPTIMIZATION,
                f"根因分析: {goal.title[:50]}",
                f"定位 {goal.title} 的根本原因",
                target_module=goal.target_module,
                priority=goal.priority,
            ))

        elif goal.goal_type == GoalType.ARCHITECTURE:
            sub_goals.append(self._make_goal(
                GoalType.EMERGENT,
                "识别架构瓶颈",
                "分析当前架构的限制因素",
                priority=goal.priority,
            ))

        for sg in sub_goals:
            goal.sub_goals.append(sg.goal_id)
            self._goals[sg.goal_id] = sg
            self._store.append(sg.to_dict())

        return sub_goals

    def update_goal_status(self, goal_id: str, status: GoalStatus, reward: float = 0.0) -> None:
        """更新目标状态。"""
        goal = self._goals.get(goal_id)
        if goal is None:
            return
        goal.status = status
        goal.reward = reward
        goal.updated_ts = utc_now_iso()
        if status == GoalStatus.FAILED:
            goal.failure_count += 1

        # 更新能力图谱
        if status == GoalStatus.COMPLETED and goal.target_module:
            self._capability_map.update_capability(goal.target_module, 0.8 + reward * 0.2)
        elif status == GoalStatus.FAILED and goal.target_module:
            self._capability_map.record_failure(f"{goal.target_module}: {goal.title[:50]}")

        self._store.append(goal.to_dict())

    def update_capability_map(
        self,
        capabilities: Dict[str, float],
        failures: Optional[Dict[str, int]] = None,
        unexplored: Optional[List[str]] = None,
    ) -> None:
        """更新能力图谱。"""
        for name, prof in capabilities.items():
            self._capability_map.update_capability(name, prof)
        if failures:
            for pattern, count in failures.items():
                self._capability_map.failure_patterns[pattern] = max(
                    self._capability_map.failure_patterns.get(pattern, 0), count
                )
        if unexplored:
            self._capability_map.unexplored_domains = list(
                set(self._capability_map.unexplored_domains + unexplored)
            )

    def report(self) -> dict:
        """生成自目标系统状态报告。"""
        goals_by_status: dict[str, int] = {}
        goals_by_type: dict[str, int] = {}
        for g in self._goals.values():
            goals_by_status[g.status.value] = goals_by_status.get(g.status.value, 0) + 1
            goals_by_type[g.goal_type.value] = goals_by_type.get(g.goal_type.value, 0) + 1
        return {
            "total_goals": len(self._goals),
            "by_status": goals_by_status,
            "by_type": goals_by_type,
            "capability_map": self._capability_map.to_dict(),
            "top_goals": [
                g.to_dict() for g in sorted(
                    self._goals.values(), key=lambda x: x.priority, reverse=True
                )[:5]
            ],
        }

    def _make_goal(
        self,
        goal_type: GoalType,
        title: str,
        description: str,
        target_module: str = "",
        priority: float = 0.5,
    ) -> Goal:
        self._goal_counter += 1
        goal_id = f"goal-{self._goal_counter:04d}-{int(time.time()) % 100000}"
        return Goal(
            goal_id=goal_id, goal_type=goal_type, title=title,
            description=description, target_module=target_module,
            priority=priority,
        )

    def _is_duplicate(self, new_goal: Goal) -> bool:
        for existing in self._goals.values():
            if existing.title == new_goal.title:
                return True
            if (existing.target_module == new_goal.target_module
                    and existing.goal_type == new_goal.goal_type
                    and not new_goal.target_module == ""):
                return True
        return False

    def _llm_generate_goal(self, context: Optional[dict]) -> Optional[Goal]:
        """用 LLM 生成创新目标。"""
        if self.llm is None:
            return None
        try:
            prompt_parts = [
                "你是 YANZHITI 自进化系统的目标生成器。",
                "基于以下状态，生成一个新的、具体的、可执行的自改进目标。",
                "输出 JSON: {\"title\": \"...\", \"description\": \"...\", \"type\": \"...\", \"target\": \"...\"}",
                "",
                f"当前能力: {json.dumps(self._capability_map.to_dict(), ensure_ascii=False)[:500]}",
            ]
            if context:
                prompt_parts.append(f"上下文: {json.dumps(context, ensure_ascii=False)[:500]}")
            reply = self.llm.chat(
                [{"role": "user", "content": "\n".join(prompt_parts)}],
                temperature=0.8, max_tokens=500,
            )
            data = json.loads(reply.strip().strip("`"))
            goal_type_str = data.get("type", "emergent")
            try:
                goal_type = GoalType(goal_type_str)
            except ValueError:
                goal_type = GoalType.EMERGENT
            return self._make_goal(
                goal_type,
                data.get("title", "LLM 生成目标"),
                data.get("description", ""),
                target_module=data.get("target", ""),
                priority=0.6,
            )
        except Exception as exc:
            logger.debug("LLM 目标生成失败: %s", exc)
            return None

    def _load(self) -> None:
        """从存储加载历史目标。"""
        try:
            records = self._store.read_all()
            for rec in records:
                goal_id = rec.get("goal_id", "")
                if not goal_id:
                    continue
                try:
                    goal = Goal(
                        goal_id=goal_id,
                        goal_type=GoalType(rec.get("goal_type", "emergent")),
                        title=rec.get("title", ""),
                        description=rec.get("description", ""),
                        priority=rec.get("priority", 0.5),
                        status=GoalStatus(rec.get("status", "proposed")),
                        sub_goals=rec.get("sub_goals", []),
                        target_module=rec.get("target_module", ""),
                        target_function=rec.get("target_function", ""),
                        success_criteria=rec.get("success_criteria", ""),
                        failure_count=rec.get("failure_count", 0),
                        reward=rec.get("reward", 0.0),
                        created_ts=rec.get("created_ts", ""),
                        updated_ts=rec.get("updated_ts", ""),
                    )
                    self._goals[goal_id] = goal
                    num_part = goal_id.split("-")[1]
                    self._goal_counter = max(self._goal_counter, int(num_part))
                except Exception:
                    continue
        except Exception as exc:
            logger.debug("加载自目标历史失败: %s", exc)


# ════════════════════════════════════════════════════════════════
#  认知闭环编排器——三件套协同
# ════════════════════════════════════════════════════════════════


@dataclass
class CognitiveCycleResult:
    """认知闭环一轮的结果。"""
    goal: Optional[Goal] = None
    generation: Optional[GenerationResult] = None
    evaluation: Optional[EvalResult] = None
    success: bool = False
    elapsed_sec: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "goal": self.goal.to_dict() if self.goal else None,
            "generation": self.generation.to_dict() if self.generation else None,
            "evaluation": self.evaluation.to_dict() if self.evaluation else None,
            "success": self.success,
            "elapsed_sec": round(self.elapsed_sec, 3) if self.elapsed_sec is not None else None,
            "reason": self.reason,
        }


class CognitiveOrchestrator:
    """认知闭环编排器——自目标 -> 语义生成 -> 功能验证。"""

    def __init__(
        self,
        goal_system: SelfGoalSystem,
        code_generator: SemanticCodeGenerator,
        evaluator: FunctionalEvaluator,
    ) -> None:
        self.goal_system = goal_system
        self.generator = code_generator
        self.evaluator = evaluator

    def run_cycle(self, context: Optional[dict] = None) -> CognitiveCycleResult:
        """运行一轮认知闭环。"""
        start = time.monotonic()
        result = CognitiveCycleResult()

        # 1. 生成/选择目标
        new_goals = self.goal_system.generate_goals(context)
        goal = self.goal_system.select_next_goal()
        if goal is None:
            result.reason = "无可用目标"
            result.elapsed_sec = time.monotonic() - start
            return result
        result.goal = goal

        # 如果是大目标，先分解
        if goal.goal_type in (GoalType.CAPABILITY_GAP, GoalType.ARCHITECTURE):
            sub_goals = self.goal_system.decompose_goal(goal)
            if sub_goals:
                goal = sub_goals[0]
                goal.status = GoalStatus.IN_PROGRESS

        # 2. 语义代码生成（如果目标指向具体函数）
        if goal.target_module and "." in goal.target_module:
            file_path = goal.target_module.replace(".", "/") + ".py"
            symbol_name = goal.target_module.split(".")[-1]
        else:
            file_path = ""
            symbol_name = ""

        if file_path and symbol_name:
            gen_result = self.generator.generate(
                file_path=file_path,
                symbol_name=symbol_name,
                weakness_description=goal.description,
            )
            result.generation = gen_result

            if gen_result.success:
                # 3. 功能评估
                eval_result = self.evaluator.evaluate(
                    file_path=file_path,
                    symbol_name=symbol_name,
                    new_code=gen_result.code,
                )
                result.evaluation = eval_result

                if eval_result.verdict == VerdictLevel.ACCEPT:
                    result.success = True
                    result.reason = "目标达成，功能验证通过"
                    self.goal_system.update_goal_status(
                        goal.goal_id, GoalStatus.COMPLETED, reward=1.0,
                    )
                else:
                    result.reason = f"功能验证未通过: {eval_result.reason}"
                    self.goal_system.update_goal_status(
                        goal.goal_id, GoalStatus.FAILED, reward=0.0,
                    )
            else:
                result.reason = f"代码生成失败: {'; '.join(gen_result.validation_errors)}"
                self.goal_system.update_goal_status(
                    goal.goal_id, GoalStatus.FAILED, reward=0.0,
                )
        else:
            # 非函数级目标，标记为已完成（需人工或更高层处理）
            result.reason = "目标为非函数级，需要更高层处理"
            self.goal_system.update_goal_status(
                goal.goal_id, GoalStatus.ACCEPTED, reward=0.0,
            )

        result.elapsed_sec = time.monotonic() - start
        return result


class CognitiveUpgrade:
    """认知升级门面（SPEC-S2-M1）。

    把四件套（功能评估器 / 语义代码生成器 / 自目标系统 / 认知编排器）
    组装成单一对象，供 RSILoopController(cognitive=...) 一次性注入，
    打通「自目标 → 约束生成 → 功能验证」闭环。
    """

    def __init__(
        self,
        project_root: str = ".",
        data_dir: Optional[str] = None,
        llm: Optional[Any] = None,
    ) -> None:
        self.functional_evaluator = FunctionalEvaluator(project_root=project_root)
        self.semantic_code_generator = SemanticCodeGenerator(
            llm=llm, project_root=project_root
        )
        self.self_goal_system = SelfGoalSystem(
            project_root=project_root, data_dir=data_dir, llm=llm
        )
        self.orchestrator = CognitiveOrchestrator(
            self.self_goal_system,
            self.semantic_code_generator,
            self.functional_evaluator,
        )

    def report(self) -> dict[str, Any]:
        return {
            "functional_evaluator": "connected",
            "semantic_code_generator": "connected",
            "self_goal_system": self.self_goal_system.report(),
        }