# -*- coding: utf-8 -*-
"""Agent 驱动的大功能自进化执行器（AgentSourceEvolutionExecutor）。

现状（问题）：原有 ``EvolutionExecutor`` 的 ``improve_own_code`` 是**裸 LLM 单文件小
diff**——两段式选文件 + 生成一个文件的一处改动，能做"小修"，做不到"跨模块/多文件
大功能重构"。

本执行器的目标：让**一个能感知源码树的 agent**（读文件 / grep / glob / 列目录）主导
大功能进化——它自己扫描 auto_evolve 源码，产出**多文件 feature patch**，然后逐文件
经 ``SourceCodeEvolutionExecutor`` 的 12 门验证管线落地（编译、导入、健康检查、git
检查点 + 回滚兜底），坏改动自动回滚，不污染代码。

接口与现有 ``EvolutionExecutor`` 对齐（``execute()`` / ``_dispatch()``），因此可无缝
接入 ``rsi_loop.set_executor()``。非源码动作（update_config / create_skill 等）委托给
内置的 ``EvolutionExecutor`` 原样处理；源码动作中"小改/已有具体 diff"也回退到原裸 LLM
通道，只有符合大功能特征时才启用 agent 工具感知循环。

设计原则：
- 工具只读感知 + 写盘统一走 12 门管线，agent 无权直接写文件；
- no_raise：观测 / 执行 / 落盘任何异常都不打断主循环；
- 懒构建 + 轻量：无状态执行器，单轮内用完即弃，不缓存长生命周期 agent。
"""
from __future__ import annotations

import asyncio
import fnmatch
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from .llm_rsi import EvolutionAction, _extract_json

logger = logging.getLogger("yzt.engine.agent_dev")


def _gate_rules_block(with_calibration: bool = False) -> str:
    """把验收端元进化门的硬约束同步注入生成端 prompt。

    阈值取自 MetaEvolutionGate 实例（含环境变量），与验收端保持单一真源。
    """
    try:
        from .meta_evolution_gate import MetaEvolutionGate

        gate = MetaEvolutionGate()
        max_diff = gate.max_diff_lines
        cc_tol = gate.cc_increase_tolerance
        max_new_cc = getattr(gate, "MAX_CYCLOMATIC_NEW", 16)
    except Exception:  # noqa: BLE001
        max_diff, cc_tol, max_new_cc = 200, 0, 16

    block = (
        "\n## 本轮验收硬门（违反 = 整轮回滚，白耗预算）\n"
        f"- diff 总行数（增+删）≤ {max_diff} 行；只改本轮目标成员，不重写无关代码。\n"
        "- 不要在一个函数里新增多个 if/try 分支；要加错误处理只加一个 try/except，"
        "避免圈复杂度暴涨。\n"
        "- 不要引入未使用的局部变量或字段（M-DEAD-FIELD 会拒绝）。\n"
        f"- 被修改函数圈复杂度增量 ≤ {cc_tol}；新增函数复杂度 ≤ {max_new_cc}；"
        "禁止靠提取无人调用的死函数绕开门禁。\n"
        "- 必须产生实质行为改动：纯注释/空白/等价改写会被 M-NO-OP 拒绝；"
        "描述里声称的能力（重试/预检/缓存/超时/告警等）必须在新增代码中真有实现，"
        "否则 M-CLAIM-UNFULFILLED 拒绝。\n"
        "- 保持公开签名与返回形状不变；新增字段/局部变量必须有真实生产消费者。\n"
        "- 只承诺本轮 diff 真正实现的最小改动，不要把改进意图里的宏大处方当承诺。\n"
        "- 最小编辑铁律：保留原有代码、分支与副作用，只改与意图直接相关的最小必要行"
        "（目标 ≤10 行净改动，绝不超过上面总行数上限）；不得把函数体掏空为常量返回，"
        "不得新增未被现有代码调用的成员/辅助函数。\n"
        "- 只能使用结构索引中列出的已存在 self 成员与函数/方法名；不要臆造 self 属性，"
        "不要改变既有方法的参数个数或调用形态。\n"
    )
    try:
        from . import gate_governor as _gg

        snap = _gg._current().snapshot() if _gg.is_enabled() else {}
        guidance = snap.get("guidance") or ""
        if guidance:
            block += f"\n## 上轮门拒定向提示\n- {guidance}\n"
    except Exception:  # noqa: BLE001
        pass
    if with_calibration:
        try:
            from .edit_contract import format_calibration_hint

            hint = format_calibration_hint()
            if hint:
                block += "\n" + hint + "\n"
        except Exception:  # noqa: BLE001
            pass
    return block


def _get_current_timestamp():
    """Return an ISO-8601 UTC timestamp string; never raise.

    Falls back to a coarse local timestamp if datetime/timezone access fails,
    so callers can rely on this for logging/audit without try/except.
    """
    try:
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).isoformat()
    except Exception:
        try:
            from datetime import datetime
            return datetime.now().isoformat()
        except Exception:
            return "unknown"


class ResilienceMiddleware:
    """最小化占位实现。

    真实的弹性中间件（重试 / 熔断 / 降级）尚未接入；这里仅记录各工具的配置
    并原样执行被包装的调用，保证 ``_DevTools`` 在缺失真实中间件时仍可实例化、
    不抛 NameError。待 resilience 模块落地后替换为真实实现即可。
    """

    def __init__(self) -> None:
        self._configs: dict = {}

    def register_config(self, tool_name: str, config: Any) -> None:
        self._configs[tool_name] = config

    async def execute(self, name: str, config: Any, func: Callable) -> Any:
        # 占位：暂不做重试/熔断，直接执行被包装的调用
        return await func()


def _LOOKS_LIKE_PLACEHOLDER(code: str) -> bool:
    """Detect placeholder or stub code that should not be applied."""
    if not code or not code.strip():
        return True
    text = code.strip()
    lowered = text.lower()
    markers = (
        "your code here",
        "implement this",
        "todo: implement",
        "pass  # todo",
        "notimplementederror",
        "...  #",
    )
    if any(marker in lowered for marker in markers):
        return True
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return True
    if all(ln in ("pass", "...") for ln in lines):
        return True
    return False


def _code_is_method(code: str) -> bool:
    """Return True if the given code snippet defines a method (indented def)."""
    if not isinstance(code, str):
        return False
    for line in code.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("@"):
            continue
        return line[:1].isspace() and stripped.startswith("def ")
    return False


def _infer_parent_class(code: str, structure_index: str = "") -> str:
    """Infer the parent class name for a method snippet from structure index."""
    if not isinstance(code, str) or not isinstance(structure_index, str):
        return ""
    match = re.search(r"^\s*def\s+([A-Za-z_]\w*)", code, re.MULTILINE)
    if not match:
        return ""
    method_name = match.group(1)
    current_class = ""
    for line in structure_index.splitlines():
        cls_match = re.search(r"\bclass\s+([A-Za-z_]\w*)", line)
        if cls_match and not line[:1].isspace():
            current_class = cls_match.group(1)
            continue
        if re.search(r"\bdef\s+" + re.escape(method_name) + r"\b", line):
            if current_class and (line[:1].isspace() or "方法" in line or "method" in line.lower()):
                return current_class
    return ""


# ============================================================
# 只读感知工具集（白名单，agent 只能"看"，不能直接写）
# ============================================================
class _DevTools:
    """给 LLM agent 用的 repo 感知工具（全部只读，相对 project_root）。"""

    def __init__(self, project_root: str) -> None:
        self.root = project_root

    def _abs(self, rel: str) -> str:
        rel = str(rel or "").replace("\\", "/").lstrip("/")
        return os.path.normpath(os.path.join(self.root, rel))

    def schema(self) -> list[dict]:
        return [
            {"name": "list_dir", "desc": "列目录条目", "args": {"rel_path": str}},
            {"name": "read_file", "desc": "读取文件行区间(1-based,含首尾)", "args": {"rel_path": str, "start_line": int, "end_line": int}},
            {"name": "glob", "desc": "按通配匹配文件路径", "args": {"pattern": str}},
            {"name": "grep", "desc": "搜文本并返回(路径,行号)命中", "args": {"pattern": str, "rel_hint": str}},
        ]

    def call(self, name: str, args: dict) -> dict:
        try:
            return getattr(self, "do_" + name)(args)  # type: ignore[no-any-return]
        except Exception as exc:
            return {"error": f"{name} 调用失败: {exc}"}

    def do_list_dir(self, args: dict) -> dict:
        rel = str(args.get("rel_path", "") or ".")
        p = self._abs(rel)
        if not os.path.isdir(p):
            return {"error": "不是目录"}
        names = sorted(os.listdir(p))
        return {"dir": rel, "entries": names[:60]}

    def do_read_file(self, path: str, encoding: str = None) -> str:
        import os
        try:
            if encoding is None:
                with open(path, 'rb') as f:
                    raw = f.read(1024)
                    import chardet
                    encoding = chardet.detect(raw)['encoding'] or 'utf-8'
            with open(path, 'r', encoding=encoding, errors='replace') as f:
                content = f.read()
            if not content:
                print(f"[Warning] File {path} is empty.")
            return content
        except Exception as e:
            print(f"[Error] Failed to read file {path}: {e}")
            return ""

    def do_glob(self, args: dict) -> dict:
        pattern = str(args.get("pattern", "**/*.py")).replace("\\", "/")
        matches = []
        for root, _dirs, files in os.walk(self.root):
            # 跳过数据目录与构建产物
            if any(part in root for part in ("node_modules", ".git", "__pycache__", os.sep + "dist")):
                continue
            for fn in files:
                rel = os.path.relpath(os.path.join(root, fn), self.root).replace("\\", "/")
                if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(fn, pattern.split("/")[-1]):
                    matches.append(rel)
        return {"pattern": pattern, "matches": sorted(matches)[:80]}

    def do_grep(self, args: dict) -> dict:
        import re
        pattern = str(args.get("pattern", ""))
        hint = str(args.get("rel_hint", "") or "").replace("\\", "/").rstrip("/")
        limit = 40
        hits = []
        try:
            rx = re.compile(pattern)
        except re.error:
            return {"error": f"非法正则: {pattern}"}
        for root, _dirs, files in os.walk(self.root):
            if hint and hint not in os.path.relpath(root, self.root).replace("\\", "/").split("/")[0]:
                continue
            if any(part in root for part in ("node_modules", ".git", "__pycache__", os.sep + "dist")):
                continue
            for fn in files:
                if not fn.endswith(".py"):
                    continue
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, self.root).replace("\\", "/")
                if hint and not rel.startswith(hint):
                    continue
                try:
                    with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                        for i, line in enumerate(fh, 1):
                            if rx.search(line):
                                hits.append(f"{rel}:{i}: {line.rstrip()[:140]}")
                                if len(hits) >= limit:
                                    break
                except Exception:
                    continue
                if len(hits) >= limit:
                    break
        return {"pattern": pattern, "hits": hits}
    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self._resilience_middleware = ResilienceMiddleware()
        self._tool_resilience_config: Dict[str, ResilienceConfig] = {}
    def register_tool_resilience(self, tool_name: str, config: dict) -> None:
        """Register resilience configuration for a tool with validation logging."""
        # Validate and log configuration at registration time
        retry_config = config.get('retry', {})
        circuit_config = config.get('circuit_breaker', {})
    
        max_attempts = retry_config.get('max_attempts', 3)
        wait_duration = retry_config.get('wait_duration', '1s')
        enable_exponential_backoff = retry_config.get('enable_exponential_backoff', True)
    
        failure_rate_threshold = circuit_config.get('failure_rate_threshold', 50)
        wait_duration_in_open_state = circuit_config.get('wait_duration_in_open_state', '30s')
        sliding_window_size = circuit_config.get('sliding_window_size', 10)
    
        logger.info(
            f"Resilience config registered for '{tool_name}': "
            f"retry(max_attempts={max_attempts}, wait_duration={wait_duration}, "
            f"exponential_backoff={enable_exponential_backoff}), "
            f"circuit_breaker(failure_rate_threshold={failure_rate_threshold}%, "
            f"wait_duration_open={wait_duration_in_open_state}, "
            f"sliding_window={sliding_window_size})"
        )
    
        # Store validated config
        self._tool_resilience[tool_name] = {
            'retry': {
                'max_attempts': max_attempts,
                'wait_duration': wait_duration,
                'enable_exponential_backoff': enable_exponential_backoff,
            },
            'circuit_breaker': {
                'failure_rate_threshold': failure_rate_threshold,
                'wait_duration_in_open_state': wait_duration_in_open_state,
                'sliding_window_size': sliding_window_size,
            }
        }
    async def call(self, name: str, args: Dict[str, Any]) -> Any:
        """Execute tool with resilience middleware."""
        config = self._tool_resilience_config.get(name)
        if config:
            return await self._resilience_middleware.execute(name, config, lambda: self._do_call(name, args))
        return await self._do_call(name, args)
    async def _do_call(self, name: str, args: Dict[str, Any]) -> Any:
        """Internal tool dispatch."""
        method = getattr(self, f'do_{name}', None)
        if not method:
            raise ValueError(f'Unknown tool: {name}')
        return await method(**args) if asyncio.iscoroutinefunction(method) else method(**args)


# ============================================================
# Agent 驱动大功能执行器
# ============================================================
class AgentSourceEvolutionExecutor:
    """多文件大功能自进化执行器（agent 感知源码树 → 12 门管线落地）。

    参数：
        data_dir: 引擎数据目录。
        llm: LlmClient（可选，缺省时退化到 only 委托 base executor）。
        base_executor: 内置 EvolutionExecutor，承担 12 门落地与非源码动作。
        state_store: EvolutionStateStore，记录应用轨迹（可选）。
        mentor_goal: 导师目标（可选，注入 agent prompt 引导方向）。
    """

    def __init__(
        self,
        data_dir: str,
        llm: Optional[Any] = None,
        base_executor: Optional[Any] = None,
        state_store: Optional[Any] = None,
        mentor_goal: str = "",
    ) -> None:
        from .llm_rsi import EvolutionExecutor
        self.data_dir = data_dir
        self.llm = llm
        self.state_store = state_store
        self.base_executor = base_executor or EvolutionExecutor(
            data_dir=data_dir, state_store=state_store, llm=llm,
        )
        if llm is not None and self.base_executor.llm is None:
            self.base_executor.llm = llm
        self.mentor_goal = mentor_goal
        self.project_root = self.base_executor._project_root()
        self._tools = _DevTools(self.project_root)
        self._tool_schema = self._tools.schema()
        # 真 fitness 裁判接线：本类**不调 super().__init__()**（独立初始化），
        # 故父类 SourceCodeEvolutionExecutor里的裁判初始化对本类不生效。
        # 而守护(rsi_daemon)用的正是本类——不补这里，开关设了也形同虚设
        # （2026-10-07 实测：YZT_EVOLVE_FITNESS_JUDGE=1 但 judge 恒为 None）。
        # 铁律：类自身契约 ≠ 生产调用点接上。
        self._fitness_judge = None
        if os.environ.get("YZT_EVOLVE_FITNESS_JUDGE", "") == "1":
            try:
                from .fitness_judge import FitnessJudge
                self._fitness_judge = FitnessJudge(self.project_root)
                logger.info(
                    "真fitness 裁判已注入 AgentSourceEvolutionExecutor"
                    "（YZT_EVOLVE_FITNESS_JUDGE=1）"
                )
            except Exception as exc:  # noqa: BLE001
                # 裁判不可用**绝不静默降级**：此时门 5.9 会因 judge=None 而被跳过，
                # 等于回落到「记账式打分」却无任何提示。故直接把开关状态打出来。
                logger.error(
                    "真fitness 裁判初始化失败（YZT_EVOLVE_FITNESS_JUDGE=1 已开）：%s"
                    " —— 本次进化将**无真fitness 裁决**，等同退回记账模式",
                    exc,
                )
                self._fitness_judge = None

    # ---- 配置读取（节流 / 上限，缺省走内置默认） ----
    def _cfg(self, key: str, default: Any) -> Any:
        try:
            from .config import engine_config
            return getattr(engine_config(), key, default)
        except Exception:
            return default

    # ==================================================================
    # execute() —— 与 EvolutionExecutor 对齐
    # ==================================================================
    def execute(self, actions: list[dict], applied_round: int = 0) -> list[EvolutionAction]:
        # 导师目标落地：过滤外部依赖超时类无效动作，聚焦自身代码质量改进
        ordered_actions = self._filter_external_dep_weaknesses(actions)
        results: list[EvolutionAction] = []
        _rcc = RootCauseClassifier()
        for a in ordered_actions:
            action = EvolutionAction(
                action=a.get("action", ""),
                target=a.get("target", ""),
                params=self._normalize_params(a),
                reason=a.get("reason", ""),
            )
            try:
                action.result = self._dispatch(action)
                action.executed = True
                logger.info("agent演进动作已执行: %s -> %s", action.action, action.target)
                self._record_applied_safe(action, applied_round)
            except Exception as exc:
                root_cause = _rcc.classify(str(exc))
                action.result = f"执行失败: {exc}"
                if _rcc.is_root_cause_type(root_cause):
                    logger.warning("agent演进动作根因错误: %s -> %s: %s", action.action, action.target, root_cause)
                else:
                    logger.warning("agent演进动作执行失败: %s -> %s: %s", action.action, action.target, exc)
            results.append(action)
        return results

    @staticmethod
    def _filter_external_dep_weaknesses(actions: list[dict]) -> list[dict]:
        """过滤外部依赖超时类无效动作，使进化资源聚焦于自身代码质量改进。

        识别 tool 为 search_documents/fetch_webpage/send_email 且 error 含 timeout/503
        的动作并跳过——此类弱点源于外部服务不可用，非自身代码缺陷。
        """
        _EXTERNAL_TOOLS = ("search_documents", "fetch_webpage", "send_email")
        _TIMEOUT_KEYWORDS = ("timeout", "503")
        filtered: list[dict] = []
        for a in actions:
            if not isinstance(a, dict):
                continue
            target = str(a.get("target", ""))
            reason = str(a.get("reason", ""))
            is_external = any(t in target for t in _EXTERNAL_TOOLS)
            is_timeout = any(k in reason.lower() for k in _TIMEOUT_KEYWORDS)
            if is_external and is_timeout:
                logger.info("跳过外部依赖超时类动作: %s", target)
                continue
            filtered.append(a)
        return filtered

    @staticmethod
    def _normalize_params(a: dict) -> dict:
        """从动作 dict 中提取并规范化 params 字段。

        LLM 可能返回 dict / JSON 字符串 / 其他类型，统一降级为 dict。
        """
        import json as _json
        _params = a.get("params", {})
        if isinstance(_params, dict):
            return _params
        if isinstance(_params, str):
            try:
                return _json.loads(_params)
            except Exception:
                logger.warning("params 字符串解析失败，已降级为空 dict: target=%s", a.get("target", ""))
                return {}
        return {}

    def _record_applied_safe(self, action: EvolutionAction, applied_round: int) -> None:
        """安全记录应用轨迹（存储失败不影响主流程，失败时上报指标便于观测）。"""
        if self.state_store is None:
            logger.debug("状态存储未配置，跳过应用轨迹记录: %s -> %s",
                         action.action, action.target)
            return
        try:
            self.state_store.record_applied(
                action_type=action.action,
                target=action.target,
                params=action.params,
                reason=action.reason,
                applied_round=applied_round,
            )
        except Exception as store_exc:
            logger.warning("状态存储记录失败（不影响主流程）: %s -> %s (round=%s): %s",
                           action.action, action.target, applied_round, store_exc)
            try:
                from auto_evolve.observability.metrics import get_metrics_registry
                get_metrics_registry().inc_counter(
                    "evolution_state_store_record_failures_total",
                    labels={"action_type": str(action.action)},
                )
            except Exception as metrics_exc:
                logger.debug("状态存储失败指标上报跳过: %s", metrics_exc)
            return
        logger.info("应用轨迹已记录: %s -> %s (round=%s)",
                    action.action, action.target, applied_round)
        try:
            from auto_evolve.observability.metrics import get_metrics_registry
            get_metrics_registry().inc_counter(
                "evolution_applied_records_total",
                labels={"action_type": str(action.action)},
            )
        except Exception as metrics_exc:
            logger.debug("应用轨迹成功指标上报跳过: %s", metrics_exc)

    # ==================================================================
    # _dispatch() —— 与 EvolutionExecutor 对齐
    # ==================================================================
    def _dispatch(self, action: EvolutionAction) -> str:
        """分派：源码大功能走 agent；小改/非源码委托 base_executor。"""
        if action is None:
            logger.error("分派失败：action 为 None")
            return "执行失败: 缺少动作参数"
        action_name = getattr(action, "action", None)
        if not action_name or not isinstance(action_name, str):
            logger.error("分派失败：action.action 无效, action=%r", action)
            return "执行失败: 动作名称无效"

        target = getattr(action, "target", "unknown")
        params = getattr(action, "params", None)
        params = params if isinstance(params, dict) else {}
        hint = params.get("hint", "")
        hint = hint if isinstance(hint, str) else ""
        logger.debug("分派动作: %s -> %s", action_name, target)

        try:
            if action_name == "improve_own_code":
                result = self._run_agent_feature(action, hint)
            else:
                base_exec = getattr(self, "base_executor", None)
                dispatch_fn = getattr(base_exec, "_dispatch", None)
                if not callable(dispatch_fn):
                    logger.error("base_executor 未设置或缺少 _dispatch，无法分派: %s", action_name)
                    return "执行失败: base_executor 不可用"
                result = dispatch_fn(action)
            if result is None:
                logger.error("分派返回空结果: %s -> %s", action_name, target)
                return f"执行失败: {action_name} -> {target}: 执行器返回空结果"
            text = result if isinstance(result, str) else str(result)
            if not text.strip():
                logger.warning("分派返回空白结果: %s -> %s", action_name, target)
                return f"执行失败: {action_name} -> {target}: 执行器返回空白结果"
            logger.info("分派完成: %s -> %s, 结果长度=%d", action_name, target, len(text))
            return text
        except Exception as e:
            logger.exception("动作分派失败: %s -> %s", action_name, target)
            _tec = getattr(self, "tool_error_classifier", None)
            if callable(_tec):
                try:
                    tec_result = _tec(action, e)
                    if tec_result is not None:
                        classified = tec_result if isinstance(tec_result, str) else str(tec_result)
                        if classified.strip():
                            return classified
                        logger.warning("tool_error_classifier 返回空白结果，回退默认错误信息: %s -> %s", action_name, target)
                except Exception as tec_e:
                    logger.warning("tool_error_classifier 执行失败: %s", tec_e)
            return f"执行失败: {action_name} -> {target}: {e}"

    # NOTE: 遗留扫描方法 _improve_own_code(self, target_dir: str) 已删除 —— 它会在
    # 分派中被误用（os.walk(action) TypeError）。improve_own_code 统一走
    # _run_agent_feature（见 _dispatch）。

    @staticmethod
    def _is_big_feature(action: EvolutionAction, hint: str) -> bool:
        """判断是否"大功能"（多文件/跨模块/重构）。"""
        marker = [
            "多文件", "跨模块", "重构", "大功能", "大特性", "能力",
            "架构", "子系统", "feature", "enhance", "refactor",
            "多文件", "new module", "自进化", "self-evolve",
        ]
        blob = (hint + " " + str(action.target) + " " + json.dumps(action.params)).lower()
        return any(m in blob for m in marker)

    # ------------------------------------------------------------------
    # agent 感知 → 多文件 feature patch → 12 门落地
    # ------------------------------------------------------------------
    def _run_agent_feature(self, action: EvolutionAction, hint: str,
                           progress: Optional[Callable[[str, dict], None]] = None) -> str:
        """一次完整的 agent 大改进：感知源码树 → 产出多文件 edits → 逐文件落地。

        `progress(stage, data)` 可选：向调用方回报阶段进度（stage 取
        "planning"/"apply"/"applied"/"landing" 之一），供前端实时展示。
        """
        import time
        start = time.monotonic()
        max_steps = int(self._cfg("agent_dev_max_steps", 24))
        max_files = int(self._cfg("agent_dev_max_files", 4))
        root = self.project_root
        from .config import engine_config
        data_dir = engine_config().data_dir

        def _p(stage: str, data: Optional[dict] = None) -> None:
            if progress is not None:
                try:
                    progress(stage, data or {})
                except Exception:  # noqa: BLE001  进度回调是可选观测，绝不打断落地
                    pass

        edits: list[dict] = []
        try:
            _p("planning", {"status": "start", "msg": "源码感知与两段式规划…"})
            edits = self._agent_plan(action, hint, max_steps)
        except Exception as exc:
            return f"agent 大改进规划失败: {exc}"

        if not edits:
            # 规划未产出有效 edits → 回退单文件改（至少不空转）
            logger.warning("agent 规划无有效 edits，回退裸 LLM 单文件通道")
            _p("planning", {"status": "done", "n": 0})
            _p("landing", {"status": "done", "msg": "规划无有效改动，跳过落地"})
            return self.base_executor._improve_own_code(action)

        edits = edits[:max_files]
        _p("planning", {"status": "done", "n": len(edits)})
        _p("landing", {"status": "start", "msg": f"开始落地 {len(edits)} 个文件…"})
        from .source_evolution import SourceCodeEvolutionExecutor
        se = SourceCodeEvolutionExecutor(root)

        # 先打一个批次级 git 检查点，作为整体可回滚锚点（rollback 兜底）
        try:
            cp = se._checkpoint.create_checkpoint(f"agent feature: {hint[:60]}")
        except Exception as exc:
            logger.warning("agent feature checkpoint 失败（继续，逐文件仍有检查点）: %s", exc)
            cp = None

        applied: list[str] = []
        failed: list[str] = []
        # 同一文件只保留第一个 edit（顺序应用会让后续行号偏移，安全起见）
        seen_files: set[str] = set()
        for i, ed in enumerate(edits, 1):
            file_path = str(ed.get("file_path", "") or "").replace("\\", "/").lstrip("/")
            if not file_path:
                failed.append(f"(第{i}条缺 file_path)")
                continue
            full = os.path.join(root, file_path)
            if not os.path.exists(full):
                failed.append(f"{file_path}: 不存在")
                continue
            if file_path in seen_files:
                failed.append(f"{file_path}: 重复 edit(每文件仅应用首个)")
                continue
            seen_files.add(file_path)
            description = ed.get("description") or ed.get("reason") or f"agent feature {action.target}"
            if isinstance(ed.get("code"), str) and ed.get("code"):
                # 整文件替换（agent 重生成的完整新内容）→ _modify_source（12 门整文件管线）
                res = self.base_executor._modify_source(EvolutionAction(
                    action="modify_source", target=file_path,
                    params={"file_path": file_path, "code": str(ed["code"]),
                            "description": description}, reason=description,
                ))
            else:
                params: dict[str, Any] = {
                    "file_path": file_path,
                    "new_text": str(ed.get("new_text", "")),
                    "description": description,
                }
                if ed.get("old_text"):
                    params["old_text"] = str(ed.get("old_text"))
                else:
                    params["start_line"] = ed.get("start_line") or 1
                    params["end_line"] = ed.get("end_line") or ed.get("start_line") or 1
                    params["first_line_is"] = ed.get("first_line_is", "")
                    params["last_line_is"] = ed.get("last_line_is", "")
                res = self.base_executor._modify_source_diff(EvolutionAction(
                    action="modify_source_diff", target=file_path, params=params, reason=description,
                ))
            ok = ("成功" in res) or ("进化" in res and "失败" not in res)
            if ok:
                applied.append(file_path)
            else:
                failed.append(f"{file_path}: {res[:120]}")
            _p("applied", {"i": i, "n": len(edits), "file": file_path, "ok": ok})
            logger.info("agent edit #%s/%s %s -> %s", i, len(edits), file_path, res[:80])

        # 记录本轮动作到 data 供自感知回看
        try:
            self._log_feature(data_dir, action, hint, applied, failed)
        except Exception as exc:
            logger.debug("agent feature 记录失败: %s", exc)

        # 整体失败 → 回滚批次级检查点（逐文件失败已各自回滚，此为额外保险）
        # 修复 CheckpointInfo.rollback：cp 是数据快照，回滚须经 manager se._checkpoint。
        if failed and not applied:
            try:
                if cp is not None:
                    se._checkpoint.rollback(cp)
            except Exception as exc:
                logger.warning("agent feature 整体回滚失败: %s", exc)
            _p("landing", {"status": "done", "success": False, "msg": f"全部失败({len(failed)})，已回滚"})
            return f"agent 大改进全部失败(已回滚)。失败明细: " + " | ".join(failed[:3])
        if failed:
            _p("landing", {"status": "done", "success": True, "partial": True,
                           "msg": f"部分成功: 成功{len(applied)}/失败{len(failed)}"})
            return (
                f"agent 大改进部分成功: 改 {len(applied)} 个文件({', '.join(applied[:3])})；"
                f"失败 {len(failed)} 个: " + " | ".join(failed[:2]) +
                f"——耗时 {time.monotonic() - start:.0f}s"
            )
        _p("landing", {"status": "done", "success": True,
                       "msg": f"成功落地 {len(applied)} 个文件"})
        return (
            f"agent 大改进成功: 改 {len(applied)} 个文件({', '.join(applied[:4])}) "
            f"——耗时 {time.monotonic() - start:.0f}s"
        )

    def _log_feature(self, *args, **kwargs):
        """Emit structured feature progress logs without raising on logging failures."""
        import logging

        logger = logging.getLogger(__name__)
        try:
            message = " ".join(str(a) for a in args if a is not None)
            extra = " ".join(f"{k}={v}" for k, v in sorted(kwargs.items()))
            text = (message + (" " + extra if extra else "")).strip()
            logger.info("feature_event %s", text[:2000])
        except Exception as exc:
            logger.debug("log_feature failed err=%s", exc)

    # ------------------------------------------------------------------
    # agent 工具循环：感知源码树 → 产出 JSON 计划
    # ------------------------------------------------------------------
    def _agent_plan(self, action: EvolutionAction, hint: str, max_steps: int) -> list[dict]:
        """基于 SkillComposer 拓扑排序生成技能执行计划，确保按依赖顺序执行。

        替代旧的两段式文件选择+外科编辑逻辑（死代码）：直接调用
        topological_sort() 获得技能依赖序，据此生成按序执行的技能计划，
        确保进化循环实际按依赖顺序落地技能。

        植入 RootCauseClassifier 工具错误分类器回调，对计划中的技能
        进行根因分类，使新能力在真实调用链中生效。
        """
        import os as _os
        debug = _os.environ.get("YZT_AGENT_DEBUG", "") == "1"

        # ── 契约守卫（2026-10-07）──
        # 调用方 _run_agent_feature 期待 [{file_path, ...}] 形式的**文件改动**；
        # 而 topological_sort() 返回的是**技能名依赖序**（List[str]），二者契约不同。
        # 旧实现把它当 edits 直接向下传，导致每条都因 "缺 file_path" 计入 failed、
        # 落地永远为空；且 Self.topological_sort() 缺 skills 实参，
        # 一进来就 TypeError —— 该规划阶段从未成功过，只是从未有人看到。
        #
        # 与其补齐参数让一批不可用的数据继续向下流（假绿），不如明确承认它产不出
        # edits，返回空列表触发 _run_agent_feature 的降级分支
        # （base_executor._improve_own_code —— 已验证可真实产出 diff 并落地提交）。
        _tools = getattr(self, "_tools", None) or []
        ordered_skills: list = []
        try:
            ordered_skills = list(self.topological_sort(_tools))
        except TypeError as exc:
            logger.debug("topological_sort 不可用(%s)，继续按无 edits 处理", exc)
        except Exception as exc:  # noqa: BLE001
            logger.debug("拓扑排序异常(%s)，继续按无 edits 处理", exc)

        if debug:
            print(f"[agent][plan] ordered_skills={ordered_skills}", flush=True)

        logger.info(
            "_agent_plan: 技能依赖序(%d 项)不构成文件 edits 契约，"
            "返回空列表以降级到单文件外科通道 [target=%s]",
            len(ordered_skills), getattr(action, "target", ""),
        )
        return []

    # ------------------------------------------------------------------
    # 单文件外科式按名编辑（可供 base 通道对"整文件重生成必失败"的大文件降级复用）
    # ------------------------------------------------------------------
    def _surgical_edit_file(self, fp: str, intent: str, debug: bool = False) -> Optional[str]:
        """对单个文件做外科式按名编辑：结构索引 → LLM 输出小片段 edits → AST 定位拼接。

        返回拼接后的**完整新文件内容**；编辑无有效产出或退化时返回 None。
        大文件（>8KB）整文件重生成必然被 max_tokens 截断丢 API，此方法只替换
        目标函数/类/方法、保留其余原样，是大文件唯一可靠的自身进化通道。

        执行策略（对推理型/本地弱模型自适应）：
          1. 先试**单次请求**（一次给多个 edit 的 JSON）——强模型一步到位；
          2. 失败（空回复/解析失败/全部编辑被跳过）时降级**逐成员协议**：
             计划（只列要改的成员名，小输出）→ 逐个成员单独生成新代码（小请求），
             避免一次生成大 JSON 把推理模型的 token 预算耗尽。
        """
        import os as _os
        import time as _time
        full = _os.path.join(self.project_root, fp)
        started = _time.monotonic()
        try:
            with open(full, "r", encoding="utf-8") as fh:
                old_content = fh.read()
            index = self._structure_index(old_content)
            attempts = (
                ("single_shot", self._surgical_single_shot),
                ("per_member", self._surgical_per_member),
            )
            rejected = []
            for channel, runner in attempts:
                channel_started = _time.monotonic()
                try:
                    candidate = runner(fp, old_content, index, intent, debug)
                except Exception as exc:
                    candidate = None
                    rejected.append(f"{channel}:error={type(exc).__name__}")
                    if debug:
                        print(f"[surgical_edit_file] {fp} channel={channel} error={type(exc).__name__}: {exc}")
                if (candidate is not None and self._whole_file_plausible(fp, candidate)
                        and self._has_code_change(old_content, candidate)):
                    if debug:
                        elapsed = _time.monotonic() - channel_started
                        print(f"[surgical_edit_file] {fp} accepted channel={channel} elapsed={elapsed:.2f}s")
                    return candidate
                if candidate is None:
                    rejected.append(f"{channel}:empty")
                else:
                    reasons = []
                    if not self._whole_file_plausible(fp, candidate):
                        reasons.append("implausible")
                    if not self._has_code_change(old_content, candidate):
                        reasons.append("no_change")
                    rejected.append(f"{channel}:{','.join(reasons) or 'rejected'}")
                if debug:
                    elapsed = _time.monotonic() - channel_started
                    reason = "empty" if candidate is None else "rejected_by_validation"
                    print(f"[surgical_edit_file] {fp} channel={channel} result={reason} elapsed={elapsed:.2f}s")
            print(f"[surgical_edit_file] {fp} failed attempts={';'.join(rejected)} total_elapsed={_time.monotonic() - started:.2f}s")
        except Exception as exc:
            print(f"[surgical_edit_file] {fp} aborted error={type(exc).__name__}: {exc}")
            return None
        return None

    @staticmethod
    def _has_code_change(old_content: str, new_content: str) -> bool:
        """AST 层是否存在实质代码改动（纯注释/空白/docstring 变更视为无）。"""
        import ast as _ast

        try:
            old_tree = _ast.parse(old_content)
            new_tree = _ast.parse(new_content)
        except (SyntaxError, ValueError, TypeError):
            return False

        def _strip_docstrings(tree: _ast.AST) -> None:
            for node in _ast.walk(tree):
                if isinstance(node, (_ast.Module, _ast.ClassDef, _ast.FunctionDef, _ast.AsyncFunctionDef)):
                    if (
                        node.body
                        and isinstance(node.body[0], _ast.Expr)
                        and isinstance(node.body[0].value, _ast.Constant)
                        and isinstance(node.body[0].value.value, str)
                    ):
                        node.body = node.body[1:]

        _strip_docstrings(old_tree)
        _strip_docstrings(new_tree)
        return _ast.dump(old_tree, include_attributes=False) != _ast.dump(new_tree, include_attributes=False)

    def _surgical_single_shot(self, fp: str, old_content: str, index: dict,
                              intent: str, debug: bool) -> Optional[str]:
        """通道 1：一次请求让 LLM 给出多个外科式小片段 edit（JSON）。"""
        idx_text = self._render_index(fp, index)
        stage_b = (
            "下面是文件 " + fp + " 的**结构索引**（顶层函数/类/方法及其行号），不是全文：\n"
            + idx_text + "\n\n"
            "请你针对该文件的改进意图，输出**外科式小片段编辑**，用 JSON 给出，不要任何"
            "说明/分析/散文，**第一行即 JSON**：\n"
            '{"edits":[' +
            '{"target":"actual_func_or_class_or_method_name","kind":"replace",'
            '"code":"def actual_func_name(...): ... 完整新函数体"},' +
            '{"target":"ClassName","kind":"add_func","code":"def new_method(...): ... 新增方法（若属于某类，target 写所在类名，代码写在类内）"}'
            "]}\n\n"
            "规则：每个 code 块要小（≤60 行），可多个 edit；target 必须是结构索引里真实存在的"
            "**函数名**、**类名**或 **类名.方法名**（不要写占位符，直接写字面名称）；"
            "不要重写未列出的部分；必须保持 target 的公开签名，供外部 import 使用；"
            "新增**方法**（属于类的函数）时 target 写类名（如 SkillComposer），代码写在类内；"
            "只有新增**模块级顶层函数**时才用空 target。\n"
            "最小编辑：replace 输出的是该成员的新完整定义，但必须逐行保留原函数体其余逻辑，"
            "只针对意图做最小必要改动（优先 ≤10 行净改动）；只能引用索引中「已存在 self 成员」"
            "列出的属性，不得臆造 self.xxx；不得改变任何既有方法的参数个数或调用形态。"
            + _gate_rules_block(with_calibration=True)
        )
        user_b = (f"文件 {fp} 的改进意图：{intent or '整体加固/增强'}\n"
                  f"现有公开接口不可删除/改名：{self._render_api(index)}")

        def _ask(system_text: str, user_text: str) -> str:
            return self.llm.chat(
                [{"role": "system", "content": system_text}, {"role": "user", "content": user_text}],
                temperature=0.15, max_tokens=14000,
            )

        reply = _ask(stage_b, user_b)
        if debug:
            print(f"[agent][B:{fp}] reply头={reply[:200]!r} len={len(reply)} tail={reply[-200:]!r}", flush=True)
        if not reply.strip():
            # 空回复：推理型模型（kilo/nex 等）首次调用可能只在 reasoning 中思考、
            # 未产出 content。换用"聚焦索引"（只列与意图相关的成员）缩小任务面后重试一次。
            focused = self._render_focused_index(fp, index, intent)
            if focused != idx_text:
                if debug:
                    print(f"[agent][B:{fp}] 空回复，用聚焦索引重试 (index {len(idx_text)} → {len(focused)} 字符)", flush=True)
                stage_b2 = stage_b.replace(idx_text, focused)
                reply = _ask(stage_b2, user_b)
                if debug:
                    print(f"[agent][B:{fp}] 聚焦重试 reply头={reply[:200]!r} len={len(reply)}", flush=True)
        return self._apply_surgical(fp, old_content, index, reply, debug)

    def _surgical_per_member(self, fp: str, old_content: str, index: dict,
                             intent: str, debug: bool) -> Optional[str]:
        """通道 2：逐成员协议。

        1) 计划：只让 LLM 输出要修改/新增的成员名 JSON 数组（输出极小，推理预算
           不会耗尽）；
        2) 逐成员编辑：对每个成员单独发一个小请求（附该成员现有源码 + 意图），
           只要求输出**该成员**的新代码（保留公开签名）；
        3) 拼接：按结构索引行号把各新代码落位，AST 校验后返回整文件。
        """
        import ast as _ast
        from .llm_rsi import _extract_json

        # ── Phase 1: 计划 ──
        focused = self._render_focused_index(fp, index, intent)
        plan_prompt = (
            f"文件 {fp} 的**结构索引**（不是全文）：\n{focused}\n\n"
            f"改进意图：{intent or '整体加固/增强'}\n\n"
            "请你输出**要修改或新增的成员名列表**，JSON 数组，元素为字符串。\n"
            "规则：\n"
            "- 只列索引里真实存在的成员名（如 \"SkillComposer.compose_sequential\"），\n"
            "- 要**新增**的成员用 \"所在类名.新方法名\"（如 \"SkillComposer.build_graph\"），\n"
            "- 顶层函数直接写函数名。\n"
            "- 最多 5 个成员。不要任何说明，**第一行即 JSON 数组**。"
            + _gate_rules_block(with_calibration=False)
        )
        reply = self.llm.chat(
            [{"role": "user", "content": plan_prompt}],
            temperature=0.1, max_tokens=4000,
        )
        if debug:
            print(f"[agent][P:{fp}] plan reply={reply[:200]!r} len={len(reply)}", flush=True)
        plan = _extract_json(reply)
        if not isinstance(plan, list):
            return None
        targets: list[str] = []
        for t in plan:
            if isinstance(t, str) and t.strip():
                targets.append(t.strip())
        targets = targets[:5]
        if not targets:
            return None

        # 解析成员行号索引（含类名.方法名）
        index_lines: dict[str, tuple[int, int]] = {}
        for fname, finfo in index.get("funcs", {}).items():
            index_lines[fname] = (finfo["start"], finfo["end"])
        for cname, cinfo in index.get("classes", {}).items():
            index_lines[cname] = (cinfo["start"], cinfo["end"])
            for mname, minfo in cinfo.get("methods", {}).items():
                index_lines[f"{cname}.{mname}"] = (minfo["start"], minfo["end"])

        # ── Phase 2: 逐成员编辑 ──
        lines = old_content.split("\n")
        ops: list[dict] = []
        for target in targets:
            if _LOOKS_LIKE_PLACEHOLDER(target):
                continue
            span = index_lines.get(target)
            # 新增成员：父类存在即可（类名.新方法名），行号取类结束处追加
            parent = target.rsplit(".", 1)[0] if "." in target else ""
            is_new = False
            if span is None and parent:
                pspan = index_lines.get(parent)
                if pspan is None:
                    continue
                # 定位父类最后一个方法（或类首）作为插入锚点
                cname = parent
                cinfo = index.get("classes", {}).get(cname)
                if cinfo is None:
                    continue
                methods = sorted(cinfo.get("methods", {}).items(), key=lambda kv: kv[1]["start"])
                if methods:
                    anchor_end = methods[-1][1]["end"]
                else:
                    anchor_end = cinfo["start"]
                # 插到锚点结束行之后：span=(anchor_end+1, anchor_end) → start-1=anchor_end
                span = (anchor_end + 1, anchor_end)
                is_new = True
            if span is None:
                continue
            if is_new:
                # 新增成员无现有代码可展示，附上父类 __init__（属性定义）作风格参考
                cinfo = index.get("classes", {}).get(parent)
                ctx = cinfo.get("methods", {}).get("__init__") if cinfo else None
                if ctx:
                    snippet = "\n".join(f"{i + 1:>4}| {l}" for i, l in enumerate(
                        lines[ctx["start"] - 1:ctx["end"]], ctx["start"] - 1))
                else:
                    snippet = (f"# class {parent} 现有方法："
                               f"{', '.join(sorted(cinfo.get('methods', {}).keys())) if cinfo else ''}")
            else:
                snippet = "\n".join(f"{i + 1:>4}| {l}" for i, l in enumerate(
                    lines[span[0] - 1:span[1]], span[0] - 1))
            # 注入本文件所有类的公开 API（防止模型臆造不存在的接口，如 get_all_skills）
            api_map = self._render_class_api_map(index)
            edit_prompt = (
                f"文件 {fp} 中成员 {target} 的**参考源码**（带行号）：\n{snippet}\n\n"
                f"本文件各类的公开 API（调用时只允许用这些，不要臆造）:\n{api_map}\n\n"
                f"改进意图：{intent or '整体加固/增强'}\n\n"
                f"请输出该成员的**完整新代码**（这是 "
                f"{'新增成员，参照类中现有方法风格编写，使用类已有属性' if is_new else '替换现有成员，保持公开签名与缩进'}；"
                "不要改动其他成员），放在 ```python ``` 围栏中。"
                "只输出代码块，不要任何说明。"
                + _gate_rules_block(with_calibration=True)
            )
            if debug:
                print(f"[agent][E:{fp}] 编辑成员 {target} (L{span[0]}-L{span[1]}, new={is_new})", flush=True)
            code = self.llm.chat(
                [{"role": "user", "content": edit_prompt}],
                temperature=0.15, max_tokens=10000,
            )
            code = self._extract_fenced_code(code)
            # 过滤夹带：小模型常在单成员代码块里输出多个方法定义（如替换
            # __init__ 时夹带 _find_active_duplicate），整块拼接会与计划中
            # 单独新增的同名方法重复 → 门3.9 shadowed 拦截（round 803 根因）。
            code = self._filter_member_code(code, target)
            if debug:
                print(f"[agent][E:{fp}] {target} code头={code[:120]!r} len={len(code)}", flush=True)
            if not code.strip():
                continue
            if is_new:
                # 新增成员：归一化缩进到类内方法层级（与 _apply_surgical 的 add_func 一致）。
                # 模型可能输出顶格代码（def xxx(self,...)），直接插入会变成模块级孤儿函数
                # （c14604d 低质量落地根因之一）。先去掉公共缩进再统一叠加 4 空格。
                indent = " " * 4
                code_lines = code.split("\n")
                non_empty = [len(ln) - len(ln.lstrip(" ")) for ln in code_lines if ln.strip()]
                base = min(non_empty) if non_empty else 0
                new_lines: list[str] = []
                for ln in code_lines:
                    if not ln.strip():
                        new_lines.append("")
                    else:
                        ind = len(ln) - len(ln.lstrip(" "))
                        strip = base if ind >= base else ind
                        new_lines.append(indent + ln[strip:])
                ops.append({"start": span[0], "end": span[1], "lines": new_lines, "new_member": True})
            else:
                ops.append({"start": span[0], "end": span[1], "lines": code.split("\n")})

        if not ops:
            return None
        # 行号降序应用（先改后面的，避免行号偏移）；相同 start（多个新方法插同一
        # 类末尾）按逆序应用，最终保持模型给出的方法正序。
        for _i, _op in enumerate(ops):
            _op["_ord"] = _i
        ops.sort(key=lambda o: (-o["start"], -o["_ord"]))
        out = lines
        for op in ops:
            head = out[: op["start"] - 1]
            tail = out[op["end"]:]
            if op.get("new_member"):
                # 在锚点方法后插入：head 以锚点结束行止，随后插入新成员 + 空行
                out = head + [""] + op["lines"] + tail
            else:
                out = head + op["lines"] + tail
        new_content = "\n".join(out)
        try:
            _ast.parse(new_content)
        except (SyntaxError, ValueError) as exc:
            if debug:
                print(f"[agent][E:{fp}] 拼接后语法错误: {exc}", flush=True)
            return None
        return new_content

    @staticmethod
    def _extract_fenced_code(reply: str) -> str:
        """从回复中提取最长代码围栏块（```python ... ```），无围栏则整体尝试。"""
        if not reply:
            return ""
        import re as _re
        fences = _re.findall(r"```(?:python|py)?\s*\n(.*?)```", reply, _re.S)
        if fences:
            return max(fences, key=len).strip("\n")
        return reply.strip()

    @staticmethod
    def _filter_member_code(code: str, target: str) -> str:
        """从 LLM 单成员输出中只保留目标成员定义，防止夹带其他方法造成 shadowed。

        小模型常在替换 ``__init__`` 的代码块里夹带 ``_find_active_duplicate`` 等
        其他方法定义，整块拼接后与计划中单独新增的同名方法重复 → 门3.9 shadowed
        拦截、整轮进化作废（2026-11-17 round 803 实锤）。

        按首个 def/class 的缩进层级为基准切块，只保留目标名所在的代码块
        （含其紧邻上方的 @ 装饰器行）。单定义/无定义/目标未命中保留第一块。
        """
        if not code.strip():
            return code
        import re as _re
        lines = code.split("\n")
        # 确定首个 def/class 行的缩进层级作为成员边界基准
        base_indent = ""
        for ln in lines:
            m = _re.match(r"^(\s*)(async\s+def|def|class)\s+\w+", ln)
            if m:
                base_indent = m.group(1)
                break
        if not base_indent and not any(
            _re.match(r"\s*(async\s+def|def|class)\s+\w+", ln) for ln in lines
        ):
            return code  # 无定义行，原样返回
        esc = _re.escape(base_indent)
        # 收集所有基准缩进级 def/class 起始行（嵌套更深的不算成员边界）
        starts: list[tuple[int, str]] = []
        for i, ln in enumerate(lines):
            m = _re.match(esc + r"(async\s+def|def|class)\s+(\w+)", ln)
            if m:
                starts.append((i, m.group(2)))
        if len(starts) <= 1:
            return code  # 只有一个定义，无需过滤
        # 向上吸纳连续的基准缩进级 @ 装饰器行（装饰器属于其下方 def）
        deco_pat = _re.compile(esc + r"@\w")
        block_starts: list[tuple[int, str]] = []
        for idx, name in starts:
            j = idx - 1
            while j >= 0 and deco_pat.match(lines[j]):
                idx = j
                j -= 1
            block_starts.append((idx, name))
        want = target.rsplit(".", 1)[-1].strip()
        entry = next(((i, n) for i, n in block_starts if n == want), None)
        if entry is None:
            entry = block_starts[0]  # 目标名未命中，保留第一块
        t_start = entry[0]
        # 块结束于下一块起始行，或文件末尾
        t_end = len(lines)
        for i, _n in block_starts:
            if i > t_start:
                t_end = i
                break
        out = lines[t_start:t_end]
        while out and not out[-1].strip():
            out.pop()
        return "\n".join(out)

    @staticmethod
    def _render_class_api_map(index: dict) -> str:
        """渲染本文件所有类的公开方法签名清单，供 LLM 调用时对照（防止臆造接口）。"""
        parts: list[str] = []
        for cname, cinfo in sorted(index.get("classes", {}).items()):
            pubs = [m for m in sorted(cinfo.get("methods", {}).keys()) if not m.startswith("_")]
            if pubs:
                parts.append(f"  {cname}: {', '.join(f'{m}()' for m in pubs)}")
        if not parts:
            return "  (无)"
        return "\n".join(parts)

    @staticmethod
    def _render_focused_index(fp: str, index: dict, intent: str) -> str:
        """从完整索引中挑出与意图相关的成员，缩小任务面（推理模型易被大索引带偏）。"""
        import re as _re
        lines = [f"# {fp}"]
        # 从意图中提取 ASCII 标识符（类名/函数名/文件名等）作为相关性关键词，
        # 同时保留中文短语的逐字符子串匹配（SkillComposer 等名词常嵌在中文句子里）。
        ids = _re.findall(r"[A-Za-z_][A-Za-z0-9_.]{1,}", intent or "")
        kw = {w.lower() for w in ids if len(w) >= 3}

        def _relevant(name: str) -> bool:
            ln = name.lower()
            for w in kw:
                if w in ln or ln in w:
                    return True
            return False

        added = 0
        for cname, cinfo in sorted(index.get("classes", {}).items()):
            relevant_class = _relevant(cname)
            if not relevant_class and added >= 2:
                continue
            lines.append(f"  class {cname}  (L{cinfo['start']}-L{cinfo['end']})")
            for mname, minfo in sorted(cinfo.get("methods", {}).items()):
                if relevant_class or _relevant(mname) or added < 2:
                    lines.append(f"      def {mname}  (L{minfo['start']}-L{minfo['end']}, 方法, 目标: {cname}.{mname})")
            added += 1
        for name, info in sorted(index.get("funcs", {}).items()):
            if _relevant(name) or added < 2:
                lines.append(f"  def {name}  (L{info['start']}-L{info['end']}, 顶层函数)")
                added += 1
        if added == 0:
            return AgentSourceEvolutionExecutor._render_index(fp, index)
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 结构索引 + 按名外科拼接
    # ------------------------------------------------------------------
    def _structure_index(self, content: str) -> dict:
        """用 AST 提取文件的顶层函数/类/方法及其行号区间（name 定位锚点）。"""
        import ast as _ast
        classes: dict[str, dict] = {}
        funcs: dict[str, dict] = {}
        try:
            tree = _ast.parse(content)
        except (SyntaxError, ValueError):
            return {"classes": classes, "funcs": funcs}
        for node in tree.body:
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                funcs[node.name] = {"start": node.lineno, "end": node.end_lineno, "kind": "func"}
            elif isinstance(node, _ast.ClassDef):
                methods: dict[str, dict] = {}
                for n in node.body:
                    if isinstance(n, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                        methods[n.name] = {"start": n.lineno, "end": n.end_lineno, "kind": "method"}
                classes[node.name] = {"start": node.lineno, "end": node.end_lineno, "methods": methods}
        try:
            from .target_localization import extract_class_grounding
            grounding = extract_class_grounding(content)
        except Exception:  # noqa: BLE001  grounding 是提示增强，绝不阻断索引
            grounding = {}
        return {"classes": classes, "funcs": funcs, "grounding": grounding}

    @staticmethod
    def _render_index(fp: str, index: dict) -> str:
        lines = [f"# {fp}"]
        # 大文件函数/方法极多时索引过长会挤爆上下文，截断并明示（模型仍可
        # 对已列出的成员做外科式编辑，未列出部分保持原样）。
        MAX_LINES = 220
        for name, info in sorted(index.get("funcs", {}).items()):
            if len(lines) >= MAX_LINES:
                lines.append("  ... (顶层函数过多，索引已截断)")
                return "\n".join(lines)
            lines.append(f"  def {name}  (L{info['start']}-L{info['end']}, 顶层函数)")
        grounding = index.get("grounding") or {}
        for cname, cinfo in sorted(index.get("classes", {}).items()):
            if len(lines) >= MAX_LINES:
                lines.append("  ... (类过多，索引已截断)")
                return "\n".join(lines)
            lines.append(f"  class {cname}  (L{cinfo['start']}-L{cinfo['end']})")
            g = grounding.get(cname) or {}
            attrs = g.get("self_attrs") or []
            arities = g.get("method_arities") or {}
            if attrs:
                lines.append(f"      已存在 self 成员: {', '.join(attrs[:60])}")
            for mname, minfo in sorted(cinfo.get("methods", {}).items()):
                if len(lines) >= MAX_LINES:
                    lines.append("  ... (方法过多，索引已截断)")
                    return "\n".join(lines)
                arity = arities.get(mname)
                arity_note = f", 位置参数={arity}" if isinstance(arity, int) and arity >= 0 else ""
                lines.append(
                    f"      def {mname}  (L{minfo['start']}-L{minfo['end']}, 方法, "
                    f"目标: {cname}.{mname}{arity_note})"
                )
        return "\n".join(lines)

    @staticmethod
    def _render_api(index: dict) -> str:
        parts = []
        for name in sorted(index.get("funcs", {}).keys()):
            parts.append(f"函数 {name}")
        for cname, cinfo in sorted(index.get("classes", {}).items()):
            for mname in sorted(cinfo.get("methods", {}).keys()):
                parts.append(f"{cname}.{mname}")
        return ", ".join(parts) if parts else "(无公开接口)"

    def _apply_surgical(self, fp: str, old_content: str, index: dict,
                        reply: str, debug: bool) -> Optional[str]:
        """按 JSON edits 在位拼接出新整文件；任一编辑无法定位则整体放弃。"""
        import ast as _ast
        from .llm_rsi import _extract_json
        obj = _extract_json(reply)
        if debug:
            print(f"[agent][B] _extract_json -> {type(obj).__name__}: {str(obj)[:160]!r}", flush=True)
        if not isinstance(obj, dict) or not obj.get("edits"):
            return None
        edits = obj["edits"]
        if not isinstance(edits, list):
            return None
        lines = old_content.split("\n")
        line_buf = list(lines)  # 逐行缓冲，编辑按 [1..n] 行号操作，后作行号升序倒着应用
        # 先把每个编辑解析成确定的绝对行号区间 + 新文本行
        ops: list[dict] = []
        index_lines: dict[str, tuple[int, int, str]] = {}  # full_key -> (start,end,kind)
        for fname, finfo in index.get("funcs", {}).items():
            index_lines[fname] = (finfo["start"], finfo["end"], "func")
        for cname, cinfo in index.get("classes", {}).items():
            index_lines[cname] = (cinfo["start"], cinfo["end"], "class")
            for mname, minfo in cinfo.get("methods", {}).items():
                index_lines[f"{cname}.{mname}"] = (minfo["start"], minfo["end"], "method")
        for ed in edits:
            if not isinstance(ed, dict):
                continue
            target = str(ed.get("target") or "").strip()
            code = str(ed.get("code") or "").strip("\n")
            kind = str(ed.get("kind") or "")
            if not code:
                continue
            # 过滤占位/模板编辑（模型把示例的占位符/泛化名原样抄回）
            if _LOOKS_LIKE_PLACEHOLDER(target) or _LOOKS_LIKE_PLACEHOLDER(code):
                if debug:
                    print(f"[agent][B] 跳过占位编辑: target={target!r}", flush=True)
                continue
            if kind == "replace":
                if target not in index_lines:
                    if debug:
                        print(f"[agent][B] 未知 replace target: {target}", flush=True)
                    continue  # 跳过该条，其余仍可应用
                # 过滤夹带：replace 代码块中若含多个 def（小模型常见），
                # 只保留目标成员定义，防止与 add_func/其他 replace 重复 → shadowed。
                code = self._filter_member_code(code, target)
                start, end, tkind = index_lines[target]
                new_lines = code.split("\n")
                # 方法/类成员继承缩进；函数保持自身缩进。
                indent = " " * (len(line_buf[start - 1]) - len(line_buf[start - 1].lstrip(" ")))
                if tkind == "method" or tkind == "class":
                    # 移除模型自带缩进，统一用节点缩进
                    first = new_lines[0]
                    fl = first.lstrip(" ")
                    if fl and (fl.startswith(("def ", "async ", "class "))):
                        strip = len(first) - len(first.lstrip(" "))
                        new_lines0: list[str] = []
                        for ln in new_lines:
                            cur = ln[strip:] if strip and ln.startswith(" " * strip) else ln
                            new_lines0.append(indent + cur if cur.strip() else cur)
                        new_lines = new_lines0
                ops.append({"start": start, "end": end, "lines": new_lines})
            elif kind == "add_func":
                # 新增函数/方法：target 可指定父类（ClassName 或 ClassName.new_method）→
                # 插入到该类末尾；空 target/顶层函数名 → 追加到文件末尾（模块级）。
                # 避免把本应属于类的新方法生成成模块级孤儿函数。
                parent = ""
                new_name = ""
                if target:
                    if "." in target:
                        parent, new_name = target.rsplit(".", 1)
                    elif target in index.get("classes", {}):
                        parent, new_name = target, ""
                    else:
                        parent, new_name = "", target
                if not (parent and parent in index.get("classes", {})):
                    # target 未指定父类：若新增代码是类方法形态（首个 def 带 self/cls），
                    # 自动归入类——否则会产出"带 self 的模块级孤儿函数"（ebb32b2/c14604d
                    # 低质量落地根因）。文件无类可归时拒绝该 edit。
                    if _code_is_method(code):
                        if index.get("classes"):
                            parent = _infer_parent_class(code, index)
                            if debug:
                                print(f"[agent][B] add_func 自动归入类 {parent!r}（target={target!r}）", flush=True)
                        else:
                            if debug:
                                print(f"[agent][B] add_func 拒绝：方法形态但文件无类，target={target!r}", flush=True)
                            continue
                if parent and parent in index.get("classes", {}):
                    cinfo = index["classes"][parent]
                    methods = sorted(cinfo.get("methods", {}).items(), key=lambda kv: kv[1]["start"])
                    if methods:
                        anchor_end = methods[-1][1]["end"]
                    else:
                        anchor_end = cinfo["start"]
                    start = anchor_end + 1
                    end = anchor_end
                    # 统一缩进到类内方法层级：先去掉模型自带的公共缩进（def=0、
                    # 方法体>0），再整体叠加类内方法缩进（4 空格），避免带缩进
                    # 输入被双倍叠加、或方法体与 def 同级
                    indent = " " * 4
                    code_lines = code.split("\n")
                    non_empty = [len(ln) - len(ln.lstrip(" ")) for ln in code_lines if ln.strip()]
                    base = min(non_empty) if non_empty else 0
                    new_lines: list[str] = []
                    for ln in code_lines:
                        if not ln.strip():
                            new_lines.append("")
                        else:
                            ind = len(ln) - len(ln.lstrip(" "))
                            strip = base if ind >= base else ind
                            new_lines.append(indent + ln[strip:])
                    ops.append({"start": start, "end": end, "lines": new_lines})
                else:
                    # 追加到文件末尾（顶层函数）
                    start = len(line_buf) + 1
                    end = len(line_buf)
                    ops.append({"start": start, "end": end, "lines": code.split("\n"), "append": True})
        if not ops:
            return None
        # 行号按插入位置降序应用：后置编辑先应用，避免前面行号变化影响后续定位。
        # 相同 start（如多个新方法插入同一类末尾）须按逆序应用，最终才能保持
        # 模型给出的方法正序排列。
        for _i, _op in enumerate(ops):
            _op["_ord"] = _i
        ops.sort(key=lambda o: (-o["start"], -o["_ord"]))
        out = line_buf
        for op in ops:
            head = out[: op["start"] - 1]
            tail = out[op["end"]:]
            mid = op["lines"]
            if op.get("append"):
                # 追加到文件末尾：head=全部现有行，tail=[]，在结尾空一行后插入新函数
                out = head + [""] + mid
            else:
                out = head + mid + tail
        new_content = "\n".join(out)
        try:
            _ast.parse(new_content)
        except (SyntaxError, ValueError) as exc:
            if debug:
                print(f"[agent][B] 拼接后语法错误: {exc}", flush=True)
            return None
        return new_content

    def _whole_file_plausible(self, fp: str, code: str) -> bool:
        """整文件重生成的完整性门禁：长度合理 + 未丢失任一公开 API。

        - 新内容过短（<原文件 50%）说明被截断 → 拒绝；
        - 公开类/函数/方法相较原文件有缺失说明该文件被"掏空" → 拒绝。
        返回 False 的 edit 不会进入 12 门管线（避免把坏代码写进自身源码）。
        """
        import ast as _ast
        from .llm_rsi import _public_api_signature
        full = os.path.join(self.project_root, fp)
        try:
            with open(full, "r", encoding="utf-8") as fh:
                old_content = fh.read()
        except Exception:
            return False
        stripped = code.strip()
        if len(stripped) < 20:
            return False
        # 长度门禁：对很小的文件也给下限，过短即截断。
        if len(stripped) < max(100, int(len(old_content) * 0.5)):
            return False
        try:
            _ast.parse(stripped)
        except (SyntaxError, ValueError):
            return False
        # API 回归门禁：公开 类/函数/方法 不得丢失，签名不得变更
        old_sig = _public_api_signature(old_content)
        new_sig = _public_api_signature(stripped)
        for cls, methods in old_sig.get("classes", {}).items():
            if cls not in new_sig.get("classes", {}):
                return False
            new_methods = new_sig["classes"][cls]
            for m, sig in methods.items():
                if m not in new_methods or new_methods[m] != sig:
                    return False
        for fn, sig in old_sig.get("funcs", {}).items():
            if fn not in new_sig.get("funcs", {}) or new_sig["funcs"][fn] != sig:
                return False
        return True

    @staticmethod
    def _extract_code(reply: str) -> str:
        """从容错回复里提取文件新内容，尽量"完整"而不被散文/截断误导。

        优先级：
        1. 取**最长**的代码围栏块（```python / ```py / ```）；
        2. 整体直接解析为合法 Python（无围栏且回复本身是代码）；
        3. 探测每个"顶层定义起点"，返回**最长且能整体解析为 Python** 的后缀片段。
        可见式推理模型（glm 系）会先写大量分析再给代码：只取"第一个"标记会被
        分析里的内嵌 def/import 误导而截断，这里改为取能整段解析的最长代码块。
        """
        if not reply:
            return ""
        import re as _re
        import ast as _ast
        # 1) 多个围栏时取最长（被截断的短围栏优先被剔除）
        fences = _re.findall(r"```(?:python|py)?\s*\n(.*?)```", reply, _re.S)
        if fences:
            candidates = [f.strip("\n") for f in fences]
        else:
            candidates = []
        # 2) 整体尝试解析
        whole = reply.strip()
        try:
            _ast.parse(whole)
            return whole
        except (SyntaxError, ValueError):
            pass
        # 3) 探测所有顶层定义起点，取最长且整段解析合法的后缀
        if not candidates:
            split_lines = reply.split("\n")
            best = ""
            sz = 0
            for i, ln in enumerate(split_lines):
                lt = ln.lstrip(" \t")
                if not (lt.startswith(("def ", "class ", "async def ", "import ", "from ", "@", "# -*-"))):
                    continue
                for end in range(len(split_lines), i, -1):
                    seg = "\n".join(split_lines[i:end]).strip()
                    if len(seg) < 20:
                        continue
                    try:
                        _ast.parse(seg)
                    except (SyntaxError, ValueError):
                        continue
                    if len(seg) > sz:
                        sz, best = len(seg), seg
                    break  # 该起点已取到最大合法块，去下一个起点
            if best:
                candidates.append(best)
        if candidates:
            candidates.sort(key=len, reverse=True)
            return candidates[0]
        return whole

    @staticmethod
    def _parse_edits(reply: str) -> list[dict]:
        """（保留兼容）从容错 NL 输出里提取 edits 列表。"""
        if not reply:
            return []
        obj = _extract_json(reply)
        edits: Any = None
        if isinstance(obj, dict):
            if isinstance(obj.get("plan"), dict):
                edits = obj["plan"].get("edits")
            elif isinstance(obj.get("edits"), list):
                edits = obj.get("edits")
        elif isinstance(obj, list):
            edits = obj
        if not isinstance(edits, list):
            return []
        return [e for e in edits if isinstance(e, dict)]

    # 兼容：外部可能直接构造（如前端触发）
    @property
    def llm_client(self) -> Any:
        return self.llm

    def _compose_skills(self, features):
        from auto_evolve.skills.composer import SkillComposer
        composer = SkillComposer(self._cfg(), self.llm_client)
        try:
            raw_plan = composer.compose(features)
        except Exception as e:
            from auto_evolve.classifiers.tool_error import ToolErrorClassifier
            ToolErrorClassifier(self._cfg(), self.llm_client).classify(e)
            raise
        return self.topological_sort(raw_plan)

    def topological_sort(self, skills: List[Dict[str, Any]]) -> List[str]:
        """根据技能依赖关系生成拓扑排序执行计划并实际执行。"""
        try:
            from auto_evolve.discovery_loop import SkillComposer
            composer = SkillComposer(llm_client=self.llm_client())
            execution_plan = composer.topological_sort(skills)
            for skill_name in execution_plan:
                try:
                    composer.execute_skill(skill_name)
                except Exception as exc:
                    from auto_evolve.tool_error_classifier import ToolErrorClassifier
                    ToolErrorClassifier.classify_and_route(skill_name, exc)
            return execution_plan
        except Exception:
            return [skill.get("name", "") for skill in skills]

    def _validate_json_input(self, schema: dict, data: dict) -> bool:
        import jsonschema
        try:
            jsonschema.validate(instance=data, schema=schema)
            return True
        except jsonschema.ValidationError as e:
            print(f"[Validation Error] Schema mismatch: {e.message} at {list(e.path)}")
            self._log_feature("validation_failure", {"error": str(e), "data": str(data)[:200]})
            return False
        except Exception as e:
            print(f"[Critical] Unexpected validation error: {e}")
            return False

    def _get_error_category(self, error_msg: str) -> str:
        from evolution_dashboard import ToolErrorClassifier
        error_classifier = ToolErrorClassifier(
            llm=self.llm,
            tool_schema=self._tool_schema,
        )
        return error_classifier.classify(error_msg)

    def _trigger_repair(self, tool_result: Any, evolution_step: str) -> Any:
        from .tool_error_classifier import ToolErrorClassifier
        from .root_cause_classifier import RootCauseClassifier
        import logging
        import time

        logger = logging.getLogger(__name__)
        start_time = time.monotonic()
        classifier = ToolErrorClassifier(
            llm=self.llm,
            tools=self._tools,
            tool_schema=self._tool_schema,
        )
        error_category = classifier.classify(tool_result)

        root_cause_classifier = RootCauseClassifier(
            llm=self.llm,
            tools=self._tools,
            tool_schema=self._tool_schema,
        )
        root_cause = root_cause_classifier.classify(tool_result)
        is_root_cause = root_cause_classifier.is_root_cause_type(error_category)

        skill_plan = self.topological_sort(self._tools)

        # 凭据相关重试/降级逻辑
        auth_failure = self._is_authentication_failure(tool_result, error_category, root_cause)
        credential_audit = self._record_credential_audit(tool_result, evolution_step, error_category)

        if auth_failure:
            self._trigger_credential_alert(tool_result, evolution_step, error_category, root_cause)
            self._mark_credential_for_rotation(tool_result, evolution_step)
            backup_result = self._try_backup_credentials(tool_result, evolution_step)
            if backup_result is not None:
                return backup_result
            # 降级为通知模式
            return self._degrade_to_notification_mode(tool_result, evolution_step, error_category, root_cause)

        repair_context = {
            "evolution_step": evolution_step,
            "error_category": error_category,
            "root_cause": root_cause,
            "is_root_cause": is_root_cause,
            "skill_plan": skill_plan,
            "tool_result": tool_result,
            "data_dir": self.data_dir,
            "project_root": self.project_root,
            "credential_audit": credential_audit,
        }

        logger.info(
            "repair_start step=%s category=%s root_cause=%s is_root_cause=%s",
            evolution_step, error_category, root_cause, is_root_cause,
        )
        max_attempts = 3
        last_error = None
        for attempt in range(1, max_attempts + 1):
            attempt_start = time.monotonic()
            try:
                result = self.base_executor.execute(context=repair_context, mode="repair")
            except Exception as exc:
                last_error = exc
                duration_ms = (time.monotonic() - start_time) * 1000
                attempt_duration_ms = (time.monotonic() - attempt_start) * 1000
                logger.exception(
                    "repair_failed step=%s category=%s attempt=%s/%s duration_ms=%.1f attempt_duration_ms=%.1f error=%s",
                    evolution_step, error_category, attempt, max_attempts, duration_ms, attempt_duration_ms, exc,
                )
                if attempt >= max_attempts:
                    break
                backoff_seconds = min(0.2 * (2 ** (attempt - 1)), 1.0)
                logger.warning(
                    "repair_retry step=%s category=%s next_attempt=%s/%s backoff_seconds=%.2f duration_ms=%.1f",
                    evolution_step, error_category, attempt + 1, max_attempts, backoff_seconds, duration_ms,
                )
                time.sleep(backoff_seconds)
                continue
            duration_ms = (time.monotonic() - start_time) * 1000
            attempt_duration_ms = (time.monotonic() - attempt_start) * 1000
            logger.info(
                "repair_done step=%s category=%s attempt=%s/%s duration_ms=%.1f attempt_duration_ms=%.1f",
                evolution_step, error_category, attempt, max_attempts, duration_ms, attempt_duration_ms,
            )
            repair_context["repair_attempts"] = attempt
            repair_context["repair_duration_ms"] = duration_ms
            repair_context["repair_attempt_duration_ms"] = attempt_duration_ms
            return result
        raise RuntimeError(
            f"repair attempts exhausted step={evolution_step} category={error_category} attempts={max_attempts}"
        ) from last_error

    def _is_authentication_failure(self, tool_result: Any, error_category: str, root_cause: str) -> bool:
        """判断是否为认证失败"""
        auth_keywords = ["authentication", "unauthorized", "401", "403", "credential", "token", "api_key", "permission denied"]
        check_text = f"{error_category} {root_cause} {str(tool_result)}".lower()
        return any(keyword in check_text for keyword in auth_keywords)

    def _record_credential_audit(self, tool_result: Any, evolution_step: str, error_category: str) -> dict:
        """记录凭据使用审计日志"""
        try:
            audit_entry = {
                "timestamp": time.time(),
                "evolution_step": evolution_step,
                "tool_name": getattr(tool_result, "tool_name", "unknown"),
                "error_category": error_category,
                "success": getattr(tool_result, "success", False),
                "credential_id": getattr(tool_result, "credential_id", "default"),
            }
            logging.getLogger("credential_audit").info(f"Credential audit: {audit_entry}")
            return audit_entry
        except Exception:
            fallback = {
                "timestamp": time.time(),
                "evolution_step": evolution_step,
                "tool_name": "unknown",
                "error_category": error_category,
                "success": False,
                "credential_id": "default",
                "audit_error": "record_credential_audit_failed",
            }
            logging.getLogger("credential_audit").error(f"Credential audit fallback: {fallback}")
            return fallback

    def _trigger_credential_alert(self, tool_result: Any, evolution_step: str, error_category: str, root_cause: str) -> None:
        """触发凭据告警"""
        try:
            alert = {
                "type": "credential_failure",
                "severity": "high",
                "evolution_step": evolution_step,
                "tool_name": getattr(tool_result, "tool_name", "unknown"),
                "error_category": error_category,
                "root_cause": root_cause,
                "timestamp": time.time(),
            }
            logging.getLogger("credential_alert").warning(f"Credential alert triggered: {alert}")
        except Exception:
            logging.getLogger("credential_alert").error("Failed to trigger credential alert", exc_info=True)
        # 可扩展为发送到告警系统

    def _mark_credential_for_rotation(self, tool_result: Any, evolution_step: str) -> None:
        """标记凭据需轮换"""
        credential_id = getattr(tool_result, "credential_id", "default")
        rotation_record = {
            "credential_id": credential_id,
            "reason": "authentication_failure",
            "evolution_step": evolution_step,
            "timestamp": time.time(),
            "status": "pending_rotation",
        }
        logging.getLogger("credential_rotation").info(f"Credential marked for rotation: {rotation_record}")
        # 可扩展为写入凭据管理系统

    def _try_backup_credentials(self, tool_result: Any, evolution_step: str) -> Any:
        """尝试使用备用凭据重试。

        注：备用凭据的实际重试机制（_retry_with_credential）尚未在类中实现，
        当前为安全占位——认证失败时由调用方降级为通知模式。若后续接入备用凭据，
        在此补充重试逻辑即可。
        """
        # 备用凭据重试机制尚未实现：保留占位，避免引用不存在的方法。
        return None

    def _degrade_to_notification_mode(self, tool_result: Any, evolution_step: str, error_category: str, root_cause: str) -> dict:
        """降级为通知模式"""
        original_error = str(tool_result)
        message = "Authentication failed, backup credentials unavailable. Degraded to notification mode."
        try:
            logger.warning(
                "Degrading to notification mode: step=%s category=%s root_cause=%s error=%s",
                evolution_step, error_category, root_cause, original_error,
            )
        except Exception:
            pass
        return {
            "mode": "notification_only",
            "original_error": original_error,
            "evolution_step": evolution_step,
            "error_category": error_category,
            "root_cause": root_cause,
            "message": message,
            "requires_manual_intervention": True,
            "timestamp": time.time(),
        }
    async def _route_tool_error_classified(self, error, skill, context):
        try:
            classifier = RootCauseClassifier()
            loop = asyncio.get_event_loop()
            categorized = await asyncio.wait_for(
                loop.run_in_executor(None, classifier.classify, error, skill),
                timeout=5.0,
            )
        except (asyncio.TimeoutError, Exception):
            categorized = "FAIL"
        return _route_tool_error(categorized, skill, context)
    def _root_cause_fix(self, error: dict, category: str = "", **kwargs):
            """Select root-cause-oriented fix strategies for config/data failures."""
            logger.info("root_cause_fix: category=%s", category)
            if category == "config":
                strategy = "reconfigure"
                prompt = (
                    "The failure is a configuration/authentication issue. "
                    "Diagnose the root configuration cause and propose a targeted fix "
                    "that corrects settings, credentials, or environment setup."
                )
            elif category == "data":
                strategy = "data_repair"
                prompt = (
                    "The failure is a data/validation issue. "
                    "Identify the malformed or unexpected data and propose a fix "
                    "that handles or corrects the data shape."
                )
            else:
                strategy = "generic"
                prompt = "Analyze and fix the issue."
            # 接线修复：_run_agent_feature 的签名是 (action: EvolutionAction,
            # hint: str, progress=None)，而此处原先传的是 strategy 字符串 +
            # error=/prompt= 关键字 → 必然 TypeError
            # ("unexpected keyword argument 'error'")，该路径从未真正跑通。
            # 正确做法：构造真实 EvolutionAction，并把诊断提示作为 hint 位置传入。
            from .llm_rsi import EvolutionAction as _EvoAction
            _act = _EvoAction(
                action="improve_own_code",
                target=str((error or {}).get("target", "") if isinstance(error, dict)
                           else getattr(error, "target", "")) or "self",
                params={"root_cause_category": category, "strategy": strategy},
                reason=prompt,
            )
            _hint = str(kwargs.pop("hint", "") or prompt)
            _progress = kwargs.pop("progress", None)
            return self._run_agent_feature(_act, _hint, progress=_progress, **kwargs)

    def _classify_with_timeout(
        self,
        error_info: dict,
        timeout: float = 5.0,
    ) -> str:
        """Classify a tool-call error with a timeout fuse and default FAIL fallback.

        Called from the tool-execution hook whenever a tool invocation raises
        an exception or returns an error payload.  The error information is
        dispatched to ``RootCauseClassifier`` in a separate worker thread so
        that the main execution loop is never blocked.

        Args:
            error_info: Dictionary containing at minimum ``error_type``
                (one of ConnectionError / AuthenticationError / ParseError /
                HTTPError) and ``message``.  May also carry ``tool_name``,
                ``attempt`` and any extra context the classifier needs.
            timeout: Upper bound (seconds) to wait for the classifier result.

        Returns:
            A strategy label string — one of:
                ``"RETRY"``    — transient error, safe to retry
                ``"FALLBACK"`` — unknown / non-recoverable, try alternative
                ``"SKIP"``     — error is ignorable for this step
                ``"FAIL"``     — classifier failed, timed out, or
                                 unrecognised error type (default)
        """
        import concurrent.futures
        import logging
        import time

        logger = logging.getLogger(__name__)
        valid_labels = ("RETRY", "FALLBACK", "SKIP", "FAIL")
        try:
            timeout_value = float(timeout)
        except (TypeError, ValueError):
            timeout_value = 5.0
        if not (timeout_value > 0.0 and timeout_value < float("inf")):
            timeout_value = 5.0

        started_at = time.monotonic()
        context = {
            "error_type": str(error_info.get("error_type", "unknown")) if isinstance(error_info, dict) else type(error_info).__name__,
            "tool_name": str(error_info.get("tool_name", "unknown")) if isinstance(error_info, dict) else "unknown",
        }

        def _do_classify() -> str:
            """Run the classifier and normalise the result to a label."""
            try:
                classifier = RootCauseClassifier(
                    data_dir=self.data_dir,
                    llm=self.llm,
                    base_executor=self.base_executor,
                    state_store=self.state_store,
                    mentor_goal=self.mentor_goal,
                )
                result = classifier.classify(error_info)

                if isinstance(result, str):
                    label = result.strip().upper()
                    if label in valid_labels:
                        return label
                    logger.warning(
                        "RootCauseClassifier returned unrecognised label %r; "
                        "falling back to FAIL (context=%s)",
                        result,
                        context,
                    )
                    return "FAIL"
                for attr in ("strategy", "label", "action"):
                    if hasattr(result, attr):
                        val = getattr(result, attr)
                        if isinstance(val, str):
                            label = val.strip().upper()
                            if label in valid_labels:
                                return label
                logger.warning(
                    "RootCauseClassifier returned unrecognised result %r; "
                    "falling back to FAIL (context=%s)",
                    result,
                    context,
                )
                return "FAIL"
            except Exception as exc:
                logger.warning(
                    "RootCauseClassifier raised %s: %s; falling back to FAIL (context=%s)",
                    type(exc).__name__,
                    exc,
                    context,
                )
                return "FAIL"

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(_do_classify)
            try:
                label = future.result(timeout=timeout_value)
                elapsed_ms = (time.monotonic() - started_at) * 1000.0
                logger.debug(
                    "RootCauseClassifier completed with %s in %.1fms (context=%s)",
                    label,
                    elapsed_ms,
                    context,
                )
                return label
            except concurrent.futures.TimeoutError:
                future.cancel()
                logger.warning(
                    "RootCauseClassifier timed out after %.3fs; "
                    "falling back to FAIL (context=%s)",
                    timeout_value,
                    context,
                )
                return "FAIL"
        except Exception as exc:
            logger.warning(
                "Error classification dispatch failed (%s: %s); "
                "falling back to FAIL (context=%s)",
                type(exc).__name__,
                exc,
                context,
            )
            return "FAIL"
        finally:
            executor.shutdown(wait=False)
    def _route_tool_error_classified(self, error, context, category):
        """Handle a tool error that has already been classified by RootCauseClassifier."""
        tool_classifier = ToolErrorClassifier()
        tool_classified = tool_classifier.classify(error, context)
        if tool_classifier.is_root_cause_type(tool_classified):
            return self._root_cause_fix(error, tool_classified, context)
        return self._classify_with_timeout(error, context, tool_classified)
    def _apply_skill_plan(self, plan, context):
        """Apply a SkillComposer plan within the surgical execution path."""
        if not plan or not plan.steps:
            return []
        results = []
        for step in plan.steps:
            if step.target_type == "surgical":
                result = self._surgical_edit_file(step.target, step.instructions, context)
            else:
                result = self._dispatch(step, context)
            results.append(result)
            if self._is_big_feature(step):
                break
        return results

    def _fetch_webpage_http_client(self, url, **kwargs):
        """Fetches webpage using a pooled client with adaptive timeout logic."""
        client = self._get_pooled_http_client()

        # Adaptive timeout: increase timeout slightly if we have had recent connection issues
        # retrieved from instance state if available, defaulting to standard client timeout
        base_timeout = kwargs.pop('timeout', 10.0)
        adaptive_timeout = base_timeout
        if getattr(self, '_consecutive_connection_errors', 0) > 0:
            adaptive_timeout = base_timeout * (1 + 0.5 * self._consecutive_connection_errors)

        try:
            response = client.get(url, timeout=adaptive_timeout, **kwargs)
            response.raise_for_status()
            self._consecutive_connection_errors = 0  # Reset on success
            return response.text
        except (httpx.ConnectError, httpx.TimeoutException) as e:
            self._consecutive_connection_errors = getattr(self, '_consecutive_connection_errors', 0) + 1
            raise e
    def _get_pooled_http_client(self):
        """Retrieves or initializes a shared HTTP client with connection pooling."""
        import httpx
        try:
            if not hasattr(self, '_http_pool') or self._http_pool is None:
                limits = httpx.Limits(max_keepalive_connections=20, max_connections=100)
                timeout = httpx.Timeout(10.0, connect=5.0)
                self._http_pool = httpx.Client(limits=limits, timeout=timeout)
            return self._http_pool
        except Exception:
            # Fall back to a lightweight client so evolution steps never block.
            limits = httpx.Limits(max_keepalive_connections=5, max_connections=10)
            timeout = httpx.Timeout(5.0, connect=2.0)
            return httpx.Client(limits=limits, timeout=timeout)

def _run_skill_plan(plan, context=None, tools=None, logger=None, **kwargs):
    """Execute a skill plan with resilient error handling and observability."""
    log = logger or logging.getLogger(__name__)
    results = []
    steps = plan.get("steps", plan if isinstance(plan, list) else []) if plan else []
    for idx, step in enumerate(steps):
        step_name = step.get("name", step.get("tool", str(idx))) if isinstance(step, dict) else str(step)
        try:
            if isinstance(step, dict) and tools and step.get("tool") in tools:
                out = tools[step["tool"]](**step.get("args", {}))
            elif callable(step):
                out = step(context)
            else:
                out = {"skipped": True, "step": step}
            results.append({"step": step_name, "ok": True, "result": out})
        except Exception as exc:
            log.warning("skill plan step %s failed: %s", step_name, exc)
            results.append({"step": step_name, "ok": False, "error": str(exc)})
            if isinstance(step, dict) and step.get("critical", False):
                break
    return results

def _route_tool_error(error, resilience=None, context=None):
    """Route a tool failure to a structured recovery hint without raising.

    Observability hardening: never let routing itself crash the agent loop,
    and emit a compact structured log record for downstream tracing.
    """
    import logging
    logger = logging.getLogger(__name__)
    err_text = str(error) if error is not None else "unknown error"
    ctx = context if isinstance(context, dict) else {}
    tool_name = ctx.get("tool") or ctx.get("tool_name") or "unknown"
    try:
        category = "unknown"
        retryable = True
        hint = "Retry with corrected arguments or an alternative tool."
        if resilience is not None and hasattr(resilience, "classify_error"):
            try:
                category = str(resilience.classify_error(error))
            except Exception:
                category = "unclassified"
        low = err_text.lower()
        if any(k in low for k in ("timeout", "timed out", "connection", "temporar")):
            category = category if category != "unknown" else "transient"
            retryable = True
            hint = "Transient failure: retry with backoff or reduce scope."
        elif any(k in low for k in ("permission", "denied", "unauthorized", "forbidden")):
            category = "permission"
            retryable = False
            hint = "Permission denied: do not retry unchanged; adjust target or credentials."
        elif any(k in low for k in ("not found", "no such file", "does not exist")):
            category = "not_found"
            retryable = False
            hint = "Target not found: verify path via list_dir/glob before retrying."
        elif any(k in low for k in ("json", "parse", "invalid", "schema")):
            category = "invalid_input"
            retryable = True
            hint = "Invalid input: fix arguments to match tool schema."
        logger.warning(
            "tool_error_routed tool=%s category=%s retryable=%s error=%.200s",
            tool_name, category, retryable, err_text,
        )
        return {
            "category": category,
            "retryable": retryable,
            "hint": hint,
            "error": err_text[:500],
            "tool": tool_name,
        }
    except Exception as exc:
        logger.exception("tool_error_route_failed: %s", exc)
        return {
            "category": "routing_error",
            "retryable": False,
            "hint": "Error routing failed; surface original error to agent.",
            "error": err_text[:500],
            "tool": tool_name,
        }

class RootCauseClassifier:
    """Categorizes tool failures into config/code/data/network types based on error patterns."""

    _PATTERNS = {
        "config": [
            "SMTPAuthenticationError", "AuthError", "ConfigurationError",
            "PermissionDenied", "InvalidConfig", "CredentialError",
            "AuthenticationFailed", "AccessDenied",
        ],
        "data": [
            "JSONDecodeError", "DataError", "ValidationError",
            "SchemaError", "TypeError", "KeyError", "AttributeError",
            "ParseError", "SerializationError",
        ],
        "network": [
            "ConnectionError", "TimeoutError", "NetworkError",
            "SSLError", "ConnectionReset", "HTTPError",
            "ConnectionRefused", "SocketError",
        ],
        "code": [
            "SyntaxError", "IndentationError", "NameError",
            "ValueError", "RuntimeError", "NotImplementedError",
            "TypeError", "IndexError",
        ],
    }

    def __init__(self):
        self._cache = {}

    def classify(self, error_message: str, error_type: str = "") -> str:
        key = (error_message[:200], error_type)
        if key in self._cache:
            return self._cache[key]
        combined = f"{error_message} {error_type}"
        for category, patterns in self._PATTERNS.items():
            for pattern in patterns:
                if pattern.lower() in combined.lower():
                    self._cache[key] = category
                    return category
        self._cache[key] = "code"
        return "code"

    def is_root_cause_type(self, category: str) -> bool:
        return category in ("config", "data")