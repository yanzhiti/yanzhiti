# -*- coding: utf-8 -*-
"""PseudoProgram - PAW (Program-as-Weights) prompt-level implementation."""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

_PP_DIR = os.environ.get(
    "YANZHITI_PSEUDO_PROGRAM_DIR",
    os.path.join(
        os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti")),
        "pseudo_programs",
    ),
)
_MIN_SUCCESS = int(os.environ.get("YANZHITI_PSEUDO_PROGRAM_MIN_SUCCESS", "2"))
_MAX_STEPS = int(os.environ.get("YANZHITI_PSEUDO_PROGRAM_MAX_STEPS", "10"))

# Tools that actually exist in the runtime. Kept as a literal mirror of
# ``config.config._default_builtin_tools`` so this module stays import-light
# (it is loaded on the hot path before the agent runs).
# A pseudo-program step referencing anything outside this set must NEVER be
# injected into the model prompt — see canonical_tool_name().
_REGISTERED_BUILTIN_TOOLS: frozenset[str] = frozenset(
    {
        "execute_shell_command",
        "read_file",
        "write_file",
        "edit_file",
        "grep_search",
        "glob_search",
        "browser_use",
        "desktop_screenshot",
        "camera_capture",
        "list_cameras",
        "look_and_remember",
        "recall_scenes",
        "what_changed",
        "start_watching",
        "stop_watching",
        "computer_click",
        "computer_type",
        "computer_scroll",
        "view_image",
        "view_video",
        "send_file_to_user",
        "get_current_time",
        "set_user_timezone",
        "get_token_usage",
        "delegate_external_agent",
        "list_agents",
        "chat_with_agent",
        "submit_to_agent",
        "check_agent_task",
        "spawn_subagent",
    }
)

# ── Capability tags (L2 repair layer) ──────────────────────────────
# Every registered tool is tagged with the abstract capabilities it
# provides. A phantom tool name is decomposed into the capabilities it
# *would* have needed; if some registered tool's capability set is a
# superset, that tool is a semantically valid substitute. This repairs
# name drift that the alias table (L1) does not cover, without asking a
# model to guess — i.e. at zero token cost.
_TOOL_CAPABILITIES: dict[str, frozenset[str]] = {
    "browser_use": frozenset({"web", "search", "fetch", "interact"}),
    "read_file": frozenset({"fs_read", "text", "summarize", "analyze"}),
    "write_file": frozenset({"fs_write", "persist"}),
    "edit_file": frozenset({"fs_write", "edit"}),
    "grep_search": frozenset({"fs_read", "search", "text"}),
    "glob_search": frozenset({"fs_read", "search"}),
    "execute_shell_command": frozenset({"exec", "compute"}),
    "desktop_screenshot": frozenset({"vision", "capture"}),
    "camera_capture": frozenset({"vision", "capture"}),
    "view_image": frozenset({"vision"}),
    "view_video": frozenset({"vision"}),
    "send_file_to_user": frozenset({"deliver"}),
    "get_current_time": frozenset({"time"}),
    "set_user_timezone": frozenset({"time"}),
    "get_token_usage": frozenset({"metrics"}),
}

# Capabilities a phantom tool name implies, keyed by the phantom name.
# Used when the alias table (L1) has no direct hit.
_REQUIRED_CAPABILITIES: dict[str, frozenset[str]] = {
    "web_search": frozenset({"web", "search"}),
    "web_fetch": frozenset({"web", "fetch"}),
    "search": frozenset({"search"}),
    "fetch_url": frozenset({"web", "fetch"}),
    "summarize": frozenset({"summarize"}),
    "summary": frozenset({"summarize"}),
    "text_analyze": frozenset({"analyze"}),
    "analyze": frozenset({"analyze"}),
    "python_execute": frozenset({"exec", "compute"}),
    "python": frozenset({"exec", "compute"}),
    "code_execute": frozenset({"exec", "compute"}),
    "run_python": frozenset({"exec", "compute"}),
    "screenshot": frozenset({"vision", "capture"}),
    "image_gen": frozenset({"vision"}),
    "download": frozenset({"web", "fetch"}),
    "curl": frozenset({"web", "fetch"}),
    "http_request": frozenset({"web", "fetch"}),
}

# Deterministic tie-break order when several tools satisfy the same
# capability requirement (more specific / commonly-intended first).
_CAPABILITY_PREFERENCE: tuple[str, ...] = (
    "browser_use",
    "read_file",
    "execute_shell_command",
    "write_file",
    "grep_search",
    "glob_search",
    "view_image",
    "get_current_time",
    "send_file_to_user",
)

# The pseudo-tool marker for a pure-reasoning step (no tool call at all).
# ``summarize`` is better expressed as "reason over what you already have"
# than as a fake file read; injecting this marker lets the hint say so.
REASON_ONLY_TOOL = "__reason__"


@dataclass
class ProgramInstruction:
    """A single step in the pseudo-program."""

    step: int
    tool: str
    params_template: dict = field(default_factory=dict)
    expect: str = ""
    on_error: str = "skip"  # retry_once | skip | fallback_heuristic | abort
    rationale: str = ""
    # P1-1: confidence from multi-trajectory aggregation (0.0–1.0, default 1.0)
    confidence: float = 1.0
    # P1-2: condition expression for optional branches (empty = always execute)
    condition: str = ""
    # P1-3: param constraints (required/optional/default annotations)
    param_constraints: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "step": self.step,
            "tool": self.tool,
            "params_template": self.params_template,
            "expect": self.expect,
            "on_error": self.on_error,
            "rationale": self.rationale,
            "confidence": self.confidence,
            "condition": self.condition,
            "param_constraints": self.param_constraints,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ProgramInstruction":
        return cls(
            step=d.get("step", 0),
            tool=d.get("tool", ""),
            params_template=d.get("params_template", {}),
            expect=d.get("expect", ""),
            on_error=d.get("on_error", "skip"),
            rationale=d.get("rationale", ""),
            confidence=d.get("confidence", 1.0),
            condition=d.get("condition", ""),
            param_constraints=d.get("param_constraints", {}),
        )


@dataclass
class PseudoProgram:
    """A compiled pseudo-program for a specific task type."""

    program_id: str = field(default_factory=lambda: "pp_" + uuid.uuid4().hex[:12])
    spec: str = ""
    task_type: str = ""
    model_tier_required: str = "small"
    instructions: list = field(default_factory=list)
    preconditions: list = field(default_factory=list)
    fallback: str = ""
    avoid_tools: list = field(default_factory=list)
    compiled_from: str = ""
    version: int = 1
    # P1-2: number of source records aggregated into this program
    source_count: int = 1
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    uses: int = 0
    successes: int = 0
    failures: int = 0
    priority: float = 2.0
    # ---- self-repair lifecycle ----
    repair_attempts: int = 0
    status: str = "active"  # active | probation | rolled_back
    repair_history: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "program_id": self.program_id,
            "spec": self.spec,
            "task_type": self.task_type,
            "model_tier_required": self.model_tier_required,
            "instructions": [i.to_dict() if hasattr(i, "to_dict") else i for i in self.instructions],
            "preconditions": self.preconditions,
            "fallback": self.fallback,
            "avoid_tools": self.avoid_tools,
            "compiled_from": self.compiled_from,
            "version": self.version,
            "source_count": self.source_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "uses": self.uses,
            "successes": self.successes,
            "failures": self.failures,
            "priority": self.priority,
            "repair_attempts": self.repair_attempts,
            "status": self.status,
            "repair_history": self.repair_history,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PseudoProgram":
        instr_data = d.get("instructions", [])
        instructions = []
        for i in instr_data:
            if isinstance(i, dict):
                instructions.append(ProgramInstruction.from_dict(i))
            else:
                instructions.append(i)
        return cls(
            program_id=d.get("program_id", "pp_" + uuid.uuid4().hex[:12]),
            spec=d.get("spec", ""),
            task_type=d.get("task_type", ""),
            model_tier_required=d.get("model_tier_required", "small"),
            instructions=instructions,
            preconditions=d.get("preconditions", []),
            fallback=d.get("fallback", ""),
            avoid_tools=d.get("avoid_tools", []),
            compiled_from=d.get("compiled_from", ""),
            version=d.get("version", 1),
            source_count=d.get("source_count", 1),
            created_at=d.get("created_at", time.time()),
            updated_at=d.get("updated_at", time.time()),
            uses=d.get("uses", 0),
            successes=d.get("successes", 0),
            failures=d.get("failures", 0),
            priority=d.get("priority", 2.0),
            repair_attempts=d.get("repair_attempts", 0),
            status=d.get("status", "active"),
            repair_history=d.get("repair_history", []),
        )

    def record_use(self, success: bool) -> None:
        """Record a usage event and update stats."""
        self.uses += 1
        if success:
            self.successes += 1
            self.priority = min(10.0, self.priority + 0.3)
            # Probation promotion: a repaired program that proves itself
            # enough times graduates to active.
            if self.status == "probation" and self.successes >= 2:
                self.status = "active"
                self.priority = max(self.priority, 1.5)
        else:
            self.failures += 1
            self.priority = max(0.1, self.priority - 0.5)
            # Probation demotion: a repaired program that keeps failing is
            # rolled back rather than left to mislead the model.
            if self.status == "probation" and self.failures >= 2:
                self.status = "rolled_back"
        self.updated_at = time.time()


# ── Tool-name canonicalisation ─────────────────────────────────────
# Pseudo-programs are distilled from *observed* tool call names, which may
# be aliases or hallucinated names (e.g. ``web_search`` / ``summarize``).
# Injecting an instruction that references a non-existent tool causes the
# small model to burn its whole output budget debating "tool unavailable"
# instead of acting. These maps rewrite such names onto tools that are
# actually registered, and unknown names are dropped entirely.
_TOOL_ALIASES: dict[str, str] = {
    "web_search": "browser_use",
    "search": "browser_use",
    "web_fetch": "browser_use",
    "fetch": "browser_use",
    "browse": "browser_use",
    "browser": "browser_use",
    "google": "browser_use",
    "read_url": "browser_use",
    "open_url": "browser_use",
    "summarize": "read_file",
    "summary": "read_file",
    "text_analyze": "read_file",
    "analyze": "read_file",
    "deep_think": "read_file",
    "read": "read_file",
    "read_file": "read_file",
    "write": "write_file",
    "save": "write_file",
    "shell": "execute_shell_command",
    "bash": "execute_shell_command",
    "run_command": "execute_shell_command",
    "execute": "execute_shell_command",
    "exec": "execute_shell_command",
    "screenshot": "desktop_screenshot",
    "search_files": "grep_search",
    "grep": "grep_search",
    "find_files": "glob_search",
    "glob": "glob_search",
    "time": "get_current_time",
    "now": "get_current_time",
}


def _name_tokens(name: str) -> list[str]:
    """Split a tool name into lowercase word tokens (``_``/``-``/camelCase)."""
    import re
    s = (name or "").strip()
    # camelCase -> camel Case
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", s)
    return [t for t in re.split(r"[^A-Za-z0-9]+", s.lower()) if t]


def canonical_tool_name(name: str) -> str:
    """Map an observed/alias tool name onto a registered tool name.

    Returns the canonical name, or ``""`` when the tool is unknown — the
    caller should then drop the step rather than instruct the model to call
    something that does not exist.

    Matching discipline (important): after exact alias/registry lookup we only
    accept *token-level* fuzzy matches. Unbounded substring matching is
    deliberately avoided — short aliases such as ``now`` / ``read`` / ``time``
    otherwise match almost any string (``zzz_unk**now**n_1`` → ``get_current_time``
    was a real false positive), which would silently rewrite unrelated steps.
    """
    n = (name or "").strip().lower()
    if not n:
        return ""
    if n in _REGISTERED_BUILTIN_TOOLS:
        return n
    if n in _TOOL_ALIASES:
        return _TOOL_ALIASES[n]

    tokens = _name_tokens(n)
    tokenset = set(tokens)

    # Registered-tool names whose full token sequence appears in the input
    # (e.g. "browser_search" contains the tokens of "browser_use"? no — so
    # also allow a multi-token registered name to match when *all* its tokens
    # are present, which handles reordered compounds).
    for reg in sorted(_REGISTERED_BUILTIN_TOOLS, key=len, reverse=True):
        reg_tokens = set(_name_tokens(reg))
        if reg_tokens and reg_tokens <= tokenset:
            return reg

    # Alias whose tokens are all present, and which is not a bare short word
    # that only appears as a fragment of a longer token.
    for alias, target in _TOOL_ALIASES.items():
        alias_tokens = set(_name_tokens(alias))
        if not alias_tokens:
            continue
        if alias_tokens <= tokenset:
            return target
        # Multi-token aliases may also match as a contiguous substring.
        if len(alias_tokens) > 1 and alias in tokens:
            return target

    # L2: capability-superset match (see capability_match)
    cap = capability_match(n)
    if cap:
        return cap
    return ""


_LIVE_TOOLS_CACHE: Optional[set] = None


def live_registered_tools(refresh: bool = False) -> set:
    """② 真实运行时工具白名单（取代硬编码的 ``_REGISTERED_BUILTIN_TOOLS`` 静态代理）。

    构成 = 规范化内置集 ∪ **治理层活注册表**里能被 ``canonical_tool_name`` 规范化的工具。

    为什么需要它：``_REGISTERED_BUILTIN_TOOLS`` 是一个写死的 frozenset，与运行时真实
    注册的工具**可能漂移**——治理层 ``DEFAULT_REGISTRY`` 新增/启用了工具，experience
    层却仍然看不见，于是那些工具永远进不了"可用集"，relearn/验证器都当它不存在。
    本函数把名单来源改成**从活注册表解析**，新工具自动进入视野。

    命名空间注意事项（实测）：治理层注册表用 **PascalCase**（``Read``/``Browser``），
    而 experience 层全程用 **snake_case**（``read_file``/``browser_use``），两者
    **字符串交集为 0**——必须经过 ``canonical_tool_name`` 桥接。实测 37 个活工具里
    只有 8 个能规范化；**其余 29 个在 experience 层没有任何规范名**，这是既有的
    映射缺口（已记录，不在本轮扩大范围去改映射表）。

    - 延迟导入 governance：避免把整个治理栈（及其导入期副作用/日志）拖进
      experience 的导入路径。
    - 结果缓存；``refresh=True`` 强制重算（测试用）。
    - 任一步失败都回退到内置集，**绝不返回空集**——宁可沿用旧名单，也不能
      因为注册表不可用就把 relearn 全打死。
    """
    global _LIVE_TOOLS_CACHE
    if _LIVE_TOOLS_CACHE is not None and not refresh:
        return set(_LIVE_TOOLS_CACHE)

    tools = set(_REGISTERED_BUILTIN_TOOLS)
    try:
        from ..governance.tool_registry import DEFAULT_REGISTRY  # 延迟导入

        for name in DEFAULT_REGISTRY.get_all_tool_names():
            c = canonical_tool_name(name)
            if c:
                tools.add(c)
    except Exception:
        pass
    if not tools:  # 兜底：绝不返回空集
        tools = set(_REGISTERED_BUILTIN_TOOLS)
    _LIVE_TOOLS_CACHE = tools
    return set(tools)


def capability_match(name: str) -> str:
    """L2 repair: find a registered tool whose capabilities cover ``name``.

    The phantom name is decomposed into the capabilities it implies, then
    matched against registered tools. Returns the substitute only when the
    match is unambiguous — multiple candidates are resolved by a fixed
    preference order, and a tie with no preferred member yields "" so the
    caller falls through to the (offline) model-adjudication layer rather
    than guessing.

    Returns ``""`` when nothing plausibly covers the requirement.
    """
    n = (name or "").strip().lower()
    if not n:
        return ""
    required = _REQUIRED_CAPABILITIES.get(n)
    if required is None:
        # Derive a best-effort requirement from the name's tokens, so a
        # never-seen phantom name still has a chance at a deterministic fix.
        for token, caps in (
            ("search", frozenset({"search"})),
            ("fetch", frozenset({"web", "fetch"})),
            ("crawl", frozenset({"web", "fetch"})),
            ("summar", frozenset({"summarize"})),
            ("analy", frozenset({"analyze"})),
            ("exec", frozenset({"exec", "compute"})),
            ("run", frozenset({"exec", "compute"})),
            ("screenshot", frozenset({"vision", "capture"})),
            ("vision", frozenset({"vision"})),
            ("image", frozenset({"vision"})),
            ("time", frozenset({"time"})),
        ):
            if token in n:
                required = caps
                break
    if not required:
        return ""

    candidates = [
        tool
        for tool, caps in _TOOL_CAPABILITIES.items()
        if tool in _REGISTERED_BUILTIN_TOOLS and required <= caps
    ]
    if not candidates:
        return ""
    if len(candidates) > 1:
        for pref in _CAPABILITY_PREFERENCE:
            if pref in candidates:
                return pref
        return ""
    return candidates[0]


def filter_instructions_to_registered(
    instructions: list,
) -> tuple[list, list]:
    """Keep only instructions whose tool maps onto a real tool.

    Returns ``(kept_instructions, dropped_tool_names)``. Steps are
    renumbered so the injected program reads 1..N without gaps.
    """
    kept: list = []
    dropped: list[str] = []
    for inst in instructions:
        tool_name = getattr(inst, "tool", "") or ""
        if tool_name == REASON_ONLY_TOOL:
            # Pure-reasoning step: no tool call, so nothing to validate.
            kept.append(inst)
            continue
        canonical = canonical_tool_name(tool_name)
        if not canonical:
            dropped.append(tool_name)
            continue
        if canonical != getattr(inst, "tool", None):
            try:
                inst.tool = canonical
            except Exception:
                pass
        kept.append(inst)
    for idx, inst in enumerate(kept, 1):
        try:
            inst.step = idx
        except Exception:
            pass
    return kept, dropped


class PseudoProgramCompiler:
    """Compiles a successful large-model run into a PseudoProgram.

    This is the prompt-level LoRA Compiler + Mapper equivalent.
    Input: an ExperienceRecord from a successful large-model run.
    Output: a PseudoProgram with structured instructions.
    """

    _TEMPLATE_KEYS = {
        "url": "{{input_url}}",
        "query": "{{user_query}}",
        "text": "{{input_text}}",
        "content": "{{input_content}}",
        "q": "{{user_query}}",
        "search": "{{user_query}}",
        "message": "{{user_message}}",
        "input": "{{input_text}}",
        "prompt": "{{user_query}}",
    }

    _KEEP_AS_IS = {
        "mode", "format", "type", "language", "style",
        "temperature", "max_tokens", "top_k", "top_p",
        "model", "encoding", "method",
    }

    # P1-3: extended template keys for richer parameter inference
    _EXTENDED_TEMPLATE_KEYS = {
        "url": "{{input_url}}",
        "query": "{{user_query}}",
        "text": "{{input_text}}",
        "content": "{{input_content}}",
        "q": "{{user_query}}",
        "search": "{{user_query}}",
        "message": "{{user_message}}",
        "input": "{{input_text}}",
        "prompt": "{{user_query}}",
        "path": "{{input_path}}",
        "file": "{{input_file}}",
        "command": "{{input_command}}",
        "cmd": "{{input_command}}",
        "code": "{{input_code}}",
        "script": "{{input_code}}",
        "keyword": "{{input_keyword}}",
        "pattern": "{{input_pattern}}",
        "name": "{{input_name}}",
        "title": "{{input_title}}",
        "language": "{{input_language}}",
        "destination": "{{input_destination}}",
        "target": "{{input_target}}",
        "source": "{{input_source}}",
    }

    # P1-1: causal keywords for reasoning chain extraction
    _CAUSAL_KEYWORDS = (
        "因为", "所以", "因此", "由于", "需要", "为了",
        "because", "so", "therefore", "thus", "hence", "in order to",
        "由于需要", "目的是", "原因是", "从而", "进而",
    )

    def compile(self, record: Any, intent_summary: str = "") -> Optional[PseudoProgram]:
        """Compile an ExperienceRecord into a PseudoProgram."""
        from .schema import TaskOutcome

        if record.outcome != TaskOutcome.SUCCESS:
            return None
        if not record.successful_tool_sequence:
            return None

        instructions = []
        step_num = 0
        # P1-1: extract reasoning trace indexed by tool step
        reasoning_map = self._extract_reasoning_map(record)
        for ts in record.tool_steps:
            if ts.outcome != "success":
                continue
            canonical = canonical_tool_name(ts.tool_name)
            if not canonical:
                continue
            step_num += 1
            if step_num > _MAX_STEPS:
                break
            # P1-1: try reasoning trace first, fall back to static
            rationale = reasoning_map.get(
                canonical,
                self._infer_rationale(canonical),
            )
            # P1-3: enhanced params with constraints
            params, constraints = self._build_params_template_enhanced(ts.params)
            instructions.append(ProgramInstruction(
                step=step_num,
                tool=canonical,
                params_template=params,
                expect=self._infer_expected_output(canonical),
                on_error="retry_once" if step_num <= 2 else "skip",
                rationale=rationale,
                confidence=1.0,
                param_constraints=constraints,
            ))

        if not instructions:
            return None

        avoid = sorted({
            canonical_tool_name(ts.tool_name) or ts.tool_name
            for ts in record.tool_steps
            if ts.outcome == "error"
        })
        preconditions = self._infer_preconditions(record)
        spec = intent_summary or record.intent_summary or record.user_query[:128]

        existing_id = ""
        try:
            store = get_pseudo_program_store()
            existing_prog = store.load(record.task_type, spec)
            if existing_prog is not None:
                existing_id = existing_prog.program_id
        except Exception:
            pass

        program_kwargs = dict(
            spec=spec[:256],
            task_type=record.task_type,
            model_tier_required="small",
            instructions=instructions,
            preconditions=preconditions,
            fallback=self._build_fallback(record),
            avoid_tools=avoid,
            compiled_from=record.id,
            version=1,
            source_count=1,
        )
        if existing_id:
            program_kwargs["program_id"] = existing_id
        program = PseudoProgram(**program_kwargs)
        return program

    def compile_aggregated(
        self,
        records: list,
        intent_summary: str = "",
    ) -> Optional[PseudoProgram]:
        """P1-2: Compile multiple successful records into an aggregated program.

        Uses LCS alignment to find common tool sequences across records.
        Steps appearing in >=2/3 of records become core (confidence=1.0);
        less frequent steps become optional branches (confidence<1.0).
        """
        from .schema import TaskOutcome

        if not records:
            return None
        # Filter to successful records with tool sequences
        valid = [
            r for r in records
            if getattr(r, "outcome", None) == TaskOutcome.SUCCESS
            and getattr(r, "successful_tool_sequence", None)
        ]
        if not valid:
            return None
        # Need at least 2 records for aggregation
        if len(valid) < 2:
            return self.compile(valid[0], intent_summary)

        # Extract tool sequences (canonicalized) from each record
        sequences = []
        for rec in valid:
            seq = []
            for ts in rec.tool_steps:
                if ts.outcome != "success":
                    continue
                c = canonical_tool_name(ts.tool_name)
                if c:
                    seq.append((c, ts))
            if seq:
                sequences.append(seq)
        if not sequences:
            return None

        # Count tool frequency across sequences
        tool_counts: dict[str, int] = {}
        for seq in sequences:
            for tool_name, _ in seq:
                tool_counts[tool_name] = tool_counts.get(tool_name, 0) + 1

        # Build aggregated instructions: include tools that appear in >=2/3 of sequences
        threshold = max(2, len(sequences) * 2 // 3)
        instructions = []
        step_num = 0
        # Use the longest sequence as the ordering reference
        ref_seq = max(sequences, key=len)
        seen = set()
        for tool_name, ts in ref_seq:
            if tool_name in seen:
                continue
            seen.add(tool_name)
            freq = tool_counts.get(tool_name, 0)
            if freq < threshold:
                # Optional branch
                confidence = freq / len(sequences)
                condition = f"appears in {freq}/{len(sequences)} trajectories"
            else:
                confidence = 1.0
                condition = ""
            step_num += 1
            if step_num > _MAX_STEPS:
                break
            params, constraints = self._build_params_template_enhanced(ts.params)
            instructions.append(ProgramInstruction(
                step=step_num,
                tool=tool_name,
                params_template=params,
                expect=self._infer_expected_output(tool_name),
                on_error="retry_once" if step_num <= 2 else "skip",
                rationale=self._infer_rationale(tool_name),
                confidence=round(confidence, 2),
                condition=condition,
                param_constraints=constraints,
            ))

        if not instructions:
            return None

        # Merge avoid lists and preconditions from all records
        all_avoid = set()
        all_precond = set()
        for rec in valid:
            for ts in rec.tool_steps:
                if ts.outcome == "error":
                    c = canonical_tool_name(ts.tool_name) or ts.tool_name
                    if c:
                        all_avoid.add(c)
            all_precond.update(self._infer_preconditions(rec))

        task_type = getattr(valid[0], "task_type", "general")
        spec = intent_summary or getattr(valid[0], "intent_summary", "") or "aggregated"

        existing_id = ""
        try:
            store = get_pseudo_program_store()
            existing_prog = store.load(task_type, spec)
            if existing_prog is not None:
                existing_id = existing_prog.program_id
        except Exception:
            pass

        program_kwargs = dict(
            spec=spec[:256],
            task_type=task_type,
            model_tier_required="small",
            instructions=instructions,
            preconditions=sorted(all_precond),
            fallback="If all steps fail, reply that the task cannot be completed",
            avoid_tools=sorted(all_avoid),
            compiled_from=",".join(r.id for r in valid[:5]),
            version=1,
            source_count=len(valid),
        )
        if existing_id:
            program_kwargs["program_id"] = existing_id
        return PseudoProgram(**program_kwargs)

    def _extract_reasoning_map(self, record: Any) -> dict[str, str]:
        """P1-1: Extract reasoning chains indexed by tool name.

        Looks at ``record.reasoning_trace`` and matches reasoning phases
        to tool steps by positional order. Returns a mapping
        ``{canonical_tool_name: rationale_text}``.
        """
        trace = list(getattr(record, "reasoning_trace", []) or [])
        if not trace:
            return {}
        tool_steps = [
            ts for ts in (getattr(record, "tool_steps", []) or [])
            if getattr(ts, "outcome", "") == "success"
        ]
        if not tool_steps:
            return {}
        result: dict[str, str] = {}
        # Match by position: trace entries often correspond to tool steps
        for idx, entry in enumerate(trace):
            if idx >= len(tool_steps):
                break
            if isinstance(entry, dict):
                text = str(entry.get("text", "") or entry.get("phase", "") or "")
            else:
                text = str(entry)
            text = text.strip()
            if not text or len(text) < 5:
                continue
            canonical = canonical_tool_name(tool_steps[idx].tool_name)
            if canonical:
                # Only use as rationale if it contains causal keywords or is
                # sufficiently descriptive (>15 chars)
                has_causal = any(kw in text.lower() for kw in self._CAUSAL_KEYWORDS)
                if has_causal or len(text) > 15:
                    # Truncate to keep prompt manageable
                    result[canonical] = text[:200]
        return result

    def _build_params_template_enhanced(
        self, params: dict
    ) -> tuple[dict, dict]:
        """P1-3: Enhanced parameter templating with constraints.

        Returns (template_dict, constraints_dict) where constraints
        annotates each key as required/optional with a default.
        """
        template = {}
        constraints = {}
        for k, v in (params or {}).items():
            key_lower = k.lower()
            if key_lower in self._EXTENDED_TEMPLATE_KEYS:
                template[k] = self._EXTENDED_TEMPLATE_KEYS[key_lower]
                constraints[k] = {"required": True}
            elif key_lower in self._KEEP_AS_IS:
                template[k] = v
                constraints[k] = {"required": False, "default": v}
            elif isinstance(v, str) and len(v) > 50:
                template[k] = "{{input_" + key_lower + "}}"
                constraints[k] = {"required": True}
            elif isinstance(v, (int, float)):
                template[k] = v
                constraints[k] = {"required": False, "default": v}
            elif isinstance(v, bool):
                template[k] = v
                constraints[k] = {"required": False, "default": v}
            elif isinstance(v, str) and len(v) <= 50:
                template[k] = v
                constraints[k] = {"required": False, "default": v}
            elif isinstance(v, dict):
                # Flatten nested dict
                for nk, nv in v.items():
                    nk_lower = nk.lower()
                    if nk_lower in self._EXTENDED_TEMPLATE_KEYS:
                        template[f"{k}.{nk}"] = self._EXTENDED_TEMPLATE_KEYS[nk_lower]
                        constraints[f"{k}.{nk}"] = {"required": True}
                    else:
                        template[f"{k}.{nk}"] = nv
                        constraints[f"{k}.{nk}"] = {"required": False, "default": nv}
            else:
                template[k] = "{{input_" + key_lower + "}}"
                constraints[k] = {"required": True}
        return template, constraints

    def _build_params_template(self, params: dict) -> dict:
        """Convert concrete params into a reusable template (backward compat)."""
        tmpl, _ = self._build_params_template_enhanced(params)
        return tmpl

    @staticmethod
    def _infer_expected_output(tool_name: str) -> str:
        expectations = {
            "browser_use": "return fetched page content or search results",
            "execute_shell_command": "return execution result",
            "read_file": "return file content",
            "write_file": "return write confirmation",
            "edit_file": "return edit confirmation",
            "grep_search": "return matched lines",
            "glob_search": "return matching file paths",
            "desktop_screenshot": "return screenshot",
            "get_current_time": "return current date/time",
            "view_image": "return image analysis",
            "web_fetch": "return web page content",
            "web_search": "return search results",
            "search": "return search results",
            "text_analyze": "return analysis result",
            "summarize": "return summary text",
            "translate": "return translation",
            "code_execute": "return execution result",
            "file_read": "return file content",
            "file_write": "return write confirmation",
            "deep_think": "return reasoning result",
            "image_gen": "return generated image",
        }
        return expectations.get(tool_name, "return tool output")

    @staticmethod
    def _infer_rationale(tool_name: str) -> str:
        if tool_name in ("browser_use", "web_fetch", "web_search", "search"):
            return "fetch external info for reasoning"
        if tool_name in ("summarize", "text_analyze", "read_file"):
            return "process and analyze previous content"
        if tool_name in ("translate",):
            return "convert language for processing"
        if tool_name in ("write_file", "edit_file", "file_write"):
            return "persist result for later use"
        if tool_name in ("execute_shell_command", "code_execute"):
            return "run computation or script"
        if tool_name in ("deep_think",):
            return "deep reasoning on complex problem"
        return "execute necessary operation"

    @staticmethod
    def _infer_preconditions(record: Any) -> list:
        conds = []
        query = (record.user_query or "").lower()
        if any(c in query for c in ("http", "url")):
            conds.append("input_url is a valid URL")
        if any(c in query for c in ("file", "path")):
            conds.append("input_file path exists")
        if any(c in query for c in ("code", "script")):
            conds.append("input_code is syntactically valid")
        return conds

    @staticmethod
    def _build_fallback(record: Any) -> str:
        if record.workaround:
            return record.workaround[:200]
        return "If all steps fail, reply that the task cannot be completed"


class PseudoProgramStore:
    """File-based store for PseudoPrograms, one JSON file per task_type."""

    def __init__(self, data_dir: str = ""):
        self.data_dir = data_dir or os.environ.get(
    "YANZHITI_PSEUDO_PROGRAM_DIR",
    os.path.join(
        os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti")),
        "pseudo_programs",
    ),
)
        os.makedirs(self.data_dir, exist_ok=True)
        # Gap②: 版本化 + 回滚。延迟导入避免与 versioning 的循环依赖
        # （versioning 顶层 import 本模块的 PseudoProgram）。
        from .versioning import ProgramVersionStore

        self._version_store = ProgramVersionStore(
            os.path.join(self.data_dir, "_versions")
        )
        # ③ 对账 auto_evolve/engine/git_checkpoint.py 后的可观测状态：
        # 「检查点创建失败则阻止进化」在记忆层的对应物。save() 不因快照失败而
        # 拒绝落盘（可用性优先：拿不到快照的程序，也胜过没有程序），但会把失败
        # **显式记录下来**，让演进侧（practice.py）能据此拒绝不可回退的修订。
        self.last_checkpoint_ok: bool = True
        self.last_baseline_ok: bool = True

    def has_baseline(self, program_id: str) -> bool:
        """该程序是否有可回滚基线（至少一个版本快照）。

        演进侧在**改写之前**应当检查它——没有基线的修订是不可回退的。
        """
        try:
            return self._version_store.has_baseline(program_id)
        except Exception:
            return False

    def save(self, program: PseudoProgram) -> str:
        """Save or update a pseudo-program. Returns file path."""
        # P2-3: detect and merge conflicts before saving
        program = self._detect_and_merge_conflicts(program)
        path = self._path_for(program.task_type, program.spec)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        existing = self._read(path)
        if existing:
            # Preserve usage stats from whichever copy is newer (memory or disk).
            # record_use() increments in memory; save() must not clobber that.
            program.uses = max(program.uses, existing.get("uses", 0))
            program.successes = max(program.successes, existing.get("successes", 0))
            program.failures = max(program.failures, existing.get("failures", 0))
            program.priority = max(existing.get("priority", 2.0), program.priority)
        program.updated_at = time.time()

        # Version idempotency: only bump when the *instructional* content
        # changed. Without this guard every successful task re-saved the same
        # program, inflating version into the thousands (observed: 1825) and
        # rendering "newer version wins" meaningless.
        #
        # NOTE: stats (uses/successes/failures/priority/status) are excluded
        # from the comparison but MUST still be written — otherwise the
        # feedback loop would be silently discarded.
        if existing:
            content_same = self._same_content(existing, program.to_dict())
            if content_same:
                program.version = existing.get("version", program.version)
                if self._stats_unchanged(existing, program.to_dict()):
                    return path
                # Stats moved but content identical: persist, keep version.
                with open(path, "w", encoding="utf-8") as f:
                    f.write(json.dumps(program.to_dict(), ensure_ascii=False, indent=2))
                return path
            program.version = existing.get("version", 1) + 1

        note = "mutate" if existing else "create"
        # ③-B 基线优先：改写实时文件**之前**先确保存在可回滚快照。
        # 旧实现是「先写实时文件、后拍快照」——进程若在两者之间被杀，实时文件已经
        # 前进、索引里却没有对应快照，演进就成了**不可回退**的单向操作。
        # 把 ensure_baseline 提到改写之前，消除这个窗口。若该程序已有快照，
        # ensure_baseline 是幂等的（直接返回最新那条），不会撑大版本号。
        if existing:
            try:
                self._version_store.ensure_baseline(
                    PseudoProgram.from_dict(existing), note="pre-" + note
                )
                self.last_baseline_ok = True
            except Exception:
                self.last_baseline_ok = False
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(program.to_dict(), ensure_ascii=False, indent=2))
        # Gap②: 每次内容变更落一个版本快照（幂等：内容相同不会重复 checkpoint）。
        try:
            self._version_store.checkpoint(program, note=note)
            self.last_checkpoint_ok = True
        except Exception:
            self.last_checkpoint_ok = False
        return path

    # ── P2-3: conflict detection and merging ──────────────────────

    @staticmethod
    def _tool_sequence_similarity(prog_a: "PseudoProgram", prog_b: "PseudoProgram") -> float:
        """Compute tool-sequence overlap ratio (LCS-based)."""
        seq_a = [getattr(i, "tool", "") for i in (prog_a.instructions or [])]
        seq_b = [getattr(i, "tool", "") for i in (prog_b.instructions or [])]
        if not seq_a or not seq_b:
            return 0.0
        # Simple LCS length
        m, n = len(seq_a), len(seq_b)
        dp = [[0] * (n + 1) for _ in range(m + 1)]
        for i in range(1, m + 1):
            for j in range(1, n + 1):
                if seq_a[i - 1] == seq_b[j - 1]:
                    dp[i][j] = dp[i - 1][j - 1] + 1
                else:
                    dp[i][j] = max(dp[i - 1][j], dp[i][j - 1])
        lcs_len = dp[m][n]
        return lcs_len / max(m, n)

    def merge_programs(
        self, prog_a: "PseudoProgram", prog_b: "PseudoProgram"
    ) -> "PseudoProgram":
        """Merge two similar programs into one.

        The higher-priority program is the base; unique steps from the
        other are appended. Stats are summed. The merged program gets
        prog_a's program_id.
        """
        base = prog_a if prog_a.priority >= prog_b.priority else prog_b
        other = prog_b if base is prog_a else prog_a

        base_tools = {getattr(i, "tool", "") for i in (base.instructions or [])}
        merged_instructions = list(base.instructions or [])
        step_num = len(merged_instructions)
        for inst in (other.instructions or []):
            tool = getattr(inst, "tool", "")
            if tool and tool not in base_tools:
                step_num += 1
                if step_num > _MAX_STEPS:
                    break
                merged_instructions.append(inst)

        # Sum stats
        merged = PseudoProgram(
            program_id=base.program_id,
            spec=base.spec,
            task_type=base.task_type,
            model_tier_required=base.model_tier_required,
            instructions=merged_instructions,
            preconditions=list(set((base.preconditions or []) + (other.preconditions or []))),
            fallback=base.fallback or other.fallback,
            avoid_tools=sorted(set((base.avoid_tools or []) + (other.avoid_tools or []))),
            compiled_from=f"{base.compiled_from},{other.compiled_from}",
            version=base.version + 1,
            source_count=getattr(base, "source_count", 1) + getattr(other, "source_count", 1),
            uses=base.uses + other.uses,
            successes=base.successes + other.successes,
            failures=base.failures + other.failures,
            priority=max(base.priority, other.priority),
            repair_attempts=base.repair_attempts,
            status=base.status,
            repair_history=base.repair_history + other.repair_history,
        )
        return merged

    def _detect_and_merge_conflicts(self, program: "PseudoProgram") -> "PseudoProgram":
        """P2-3: Before saving, check for conflicting/duplicate programs.

        If a program with >0.8 similarity exists, merge them.
        Returns the (possibly merged) program.
        """
        try:
            _MERGE_THRESHOLD = float(os.environ.get(
                "YANZHITI_PP_MERGE_THRESHOLD", "0.8"
            ))
            _MERGE_ENABLED = os.environ.get(
                "YANZHITI_PP_MERGE_ON_SAVE", "1"
            ) not in ("0", "false", "False")
            if not _MERGE_ENABLED:
                return program

            # Search existing programs in the same task_type
            task_dir = os.path.join(self.data_dir, program.task_type)
            if not os.path.isdir(task_dir):
                return program

            best_match = None
            best_sim = 0.0
            for fname in os.listdir(task_dir):
                if not fname.endswith(".json"):
                    continue
                data = self._read(os.path.join(task_dir, fname))
                if not data:
                    continue
                if data.get("program_id") == program.program_id:
                    continue  # don't merge with self
                other = PseudoProgram.from_dict(data)
                sim = self._tool_sequence_similarity(program, other)
                if sim > best_sim:
                    best_sim = sim
                    best_match = other

            if best_match is not None and best_sim >= _MERGE_THRESHOLD:
                merged = self.merge_programs(best_match, program)
                # Delete the old file to avoid duplicates
                old_path = self._path_for(best_match.task_type, best_match.spec)
                try:
                    os.remove(old_path)
                except Exception:
                    pass
                return merged
        except Exception:
            pass
        return program

    @staticmethod
    def _same_content(old: dict, new: dict) -> bool:
        """True if the *instructional* content is unchanged (ignores stats)."""
        volatile = {
            "version", "updated_at", "created_at",
            "uses", "successes", "failures", "priority",
            "last_used", "repair_attempts", "status",
        }
        a = {k: v for k, v in old.items() if k not in volatile}
        b = {k: v for k, v in new.items() if k not in volatile}
        return a == b

    @staticmethod
    def _stats_unchanged(old: dict, new: dict) -> bool:
        """True if the mutable stats block is byte-identical."""
        keys = ("uses", "successes", "failures", "priority", "status")
        return all(old.get(k) == new.get(k) for k in keys)

    def load(self, task_type: str, intent: str = "") -> Optional[PseudoProgram]:
        """Load best matching pseudo-program for a task.

        Programs whose instructions reference tools that no longer exist are
        rejected here (not merely at format time) so that stale, polluted
        programs on disk can never reach the model.
        """
        path = self._path_for(task_type, intent)
        data = self._read(path)
        if data:
            prog = PseudoProgram.from_dict(data)
            if self._is_usable(prog):
                return prog
            return None
        # fallback: search all programs in task_type dir, sorted by priority descending
        task_dir = os.path.join(self.data_dir, task_type)
        if os.path.isdir(task_dir):
            candidates = []
            for fname in os.listdir(task_dir):
                if fname.endswith(".json"):
                    data = self._read(os.path.join(task_dir, fname))
                    if data:
                        candidates.append(data)
            # Sort by priority descending, then by version descending (newer preferred if same priority)
            candidates.sort(key=lambda d: (d.get("priority", 2.0), d.get("version", 1)), reverse=True)
            for data in candidates:
                prog = PseudoProgram.from_dict(data)
                if self._is_usable(prog):
                    return prog
        return None

    @staticmethod
    def _is_usable(program: PseudoProgram) -> bool:
        """True only if at least one instruction maps to a registered tool."""
        kept, _ = filter_instructions_to_registered(list(program.instructions or []))
        return bool(kept)

    def list_all(self) -> list:
        """List all pseudo-programs across all task types."""
        result = []
        if not os.path.isdir(self.data_dir):
            return result
        for task_dir_name in sorted(os.listdir(self.data_dir)):
            # Skip the versioning subdirectory (Gap②) and any other
            # underscore-prefixed internal dir — they hold version snapshots /
            # an index JSON that is NOT a pseudo-program.
            if task_dir_name.startswith("_"):
                continue
            task_dir = os.path.join(self.data_dir, task_dir_name)
            if not os.path.isdir(task_dir):
                continue
            for fname in sorted(os.listdir(task_dir)):
                if fname.endswith(".json"):
                    data = self._read(os.path.join(task_dir, fname))
                    if data:
                        result.append(data)
        return result

    def _path_for(self, task_type: str, intent: str) -> str:
        import re
        slug = re.sub(r"[^a-zA-Z0-9_]", "_", (intent or task_type).strip().lower())[:40]
        if not slug:
            slug = task_type or "default"
        return os.path.join(self.data_dir, task_type or "general", f"{slug}.json")

    @staticmethod
    def _read(path: str) -> Optional[dict]:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.loads(f.read())
        except Exception:
            return None

    # ── recovery / migration ───────────────────────────────────────

    def recover_directory(
        self,
        source_dir: str,
        *,
        dry_run: bool = False,
        history_dir: str = "",
    ) -> dict:
        """Recover programs from a quarantined directory, one by one.

        Replacement for crude directory-level quarantine: each program is
        classified individually and only the genuinely broken ones are
        repaired. Programs that were quarantined but are in fact valid (a
        real failure mode — the earlier bulk move swept up working ones) are
        restored untouched.

        Repaired programs enter ``probation`` so a wrong repair cannot take
        over silently; the feedback loop promotes or rolls them back.

        Returns a summary dict with per-outcome counts and details.
        """
        rep = PseudoProgramRepairer()
        summary = {
            "scanned": 0, "restored": 0, "repaired": 0,
            "unrepairable": 0, "skipped": 0, "details": [],
        }
        if not os.path.isdir(source_dir):
            summary["error"] = f"source dir not found: {source_dir}"
            return summary

        history_dir = history_dir or os.path.join(
            os.path.dirname(os.path.abspath(source_dir)),
            "_repair_history",
        )

        for task_dir_name in sorted(os.listdir(source_dir)):
            task_dir = os.path.join(source_dir, task_dir_name)
            if not os.path.isdir(task_dir):
                continue
            for fname in sorted(os.listdir(task_dir)):
                if not fname.endswith(".json"):
                    continue
                src = os.path.join(task_dir, fname)
                data = self._read(src)
                if not data:
                    summary["skipped"] += 1
                    continue
                summary["scanned"] += 1
                program = PseudoProgram.from_dict(data)
                verdict = rep.classify(program)

                if verdict == "valid":
                    if not dry_run:
                        self.save(program)
                    summary["restored"] += 1
                    summary["details"].append({
                        "spec": program.spec, "action": "restored",
                        "reason": "already valid — was mis-quarantined",
                    })
                    continue

                if verdict == "repairable":
                    result = rep.repair(program)
                    # Probation: a repaired program must prove itself through
                    # the feedback loop before it can win selection.
                    program.status = "probation"
                    program.priority = min(program.priority, 1.0)
                    if not dry_run:
                        self._snapshot(src, history_dir, result)
                        self.save(program)
                    summary["repaired"] += 1
                    summary["details"].append({
                        "spec": program.spec, "action": "repaired",
                        "rewrites": result.rewrites, "dropped": result.dropped,
                    })
                    continue

                summary["unrepairable"] += 1
                summary["details"].append({
                    "spec": program.spec, "action": "left_in_quarantine",
                    "reason": rep.needs_model_adjudication(program) or "no mappable step",
                })
        return summary

    def _snapshot(self, src: str, history_dir: str, result: RepairResult) -> None:
        """Copy the pre-repair original into history so a repair is revertible."""
        try:
            os.makedirs(history_dir, exist_ok=True)
            base = os.path.splitext(os.path.basename(src))[0]
            stamp = int(time.time())
            dest = os.path.join(history_dir, f"{base}.pre-repair.{stamp}.json")
            with open(src, "r", encoding="utf-8") as f:
                raw = f.read()
            with open(dest, "w", encoding="utf-8") as f:
                f.write(raw)
            result.program.repair_history = list(
                getattr(result.program, "repair_history", []) or []
            ) + [{"snapshot": dest, "at": stamp, "rewrites": dict(result.rewrites)}]
        except Exception:
            pass


    # ── Gap②: versioning + rollback ──────────────────────────────

    def list_versions(self, program_id: str) -> list:
        """Return all VersionEntry objects for a program (oldest → newest)."""
        try:
            return self._version_store.list_versions(program_id)
        except Exception:
            return []

    def rollback_program(
        self, program_id: str, to_version: Optional[int] = None
    ) -> Optional[PseudoProgram]:
        """Roll a program back to a previous snapshot and persist it live.

        Returns the restored ``PseudoProgram``, or ``None`` when there is no
        history to roll back to. The restored content is written back via
        ``save`` (which checkpoints it as a fresh version), so the history stays
        append-only and the rollback itself is auditable.
        """
        try:
            restored = self._version_store.rollback(program_id, to_version)
        except Exception:
            return None
        if restored is None:
            return None
        # Trust the previously-good version; let the feedback loop re-promote it.
        restored.status = "active"
        restored.updated_at = time.time()
        self.save(restored)
        return restored

# Singleton store
_store: Optional[PseudoProgramStore] = None


def get_pseudo_program_store() -> PseudoProgramStore:
    global _store
    if _store is None:
        _store = PseudoProgramStore()
    return _store


@dataclass
class RepairResult:
    """Outcome of an attempted in-place pseudo-program repair."""

    program: PseudoProgram
    changed: bool = False
    dropped: list = field(default_factory=list)
    rewrites: dict = field(default_factory=dict)  # old_name -> new_name
    reason: str = ""


class PseudoProgramRepairer:
    """Repairs a pseudo-program's *tool names* so it becomes injectable again.

    Hard constraint: this class may ONLY touch ``instruction.tool``. Step
    order, parameters, expectations and rationale are facts distilled from an
    observed successful trajectory — rewriting them would turn evidence into
    guesswork and destroy the program's credibility. If a name cannot be
    resolved deterministically the step is dropped (never invented).

    Repair chain (cost ascending):
      L1  alias table / prefix match       — ``canonical_tool_name``
      L2  capability-superset match        — ``capability_match``
      L3  (deferred) offline model call    — NOT done here; see
          ``needs_model_adjudication`` which merely *flags* such steps so an
          operator or a future offline job can decide.
    """

    # Cap on how many times one program may be re-repaired before it is
    # retired, so a repair→fail→repair loop cannot burn tokens forever.
    MAX_ATTEMPTS = int(os.environ.get("YANZHITI_PP_MAX_REPAIR_ATTEMPTS", "3"))

    def repair(self, program: PseudoProgram) -> RepairResult:
        """Attempt an in-place, name-only repair of ``program``."""
        result = RepairResult(program=program)
        attempts = int(getattr(program, "repair_attempts", 0) or 0)
        if attempts >= self.MAX_ATTEMPTS:
            result.reason = (
                f"repair attempts exhausted ({attempts}/{self.MAX_ATTEMPTS})"
            )
            return result

        kept: list = []
        for inst in list(program.instructions or []):
            original = getattr(inst, "tool", "") or ""
            canonical = canonical_tool_name(original)
            if canonical:
                if canonical != original:
                    try:
                        inst.tool = canonical
                    except Exception:
                        pass
                    result.rewrites[original] = canonical
                    result.changed = True
                kept.append(inst)
            else:
                # L3 flag: unresolved, do not guess — drop and record.
                result.dropped.append(original)

        if not kept:
            # Nothing survives: clear the phantom steps so the program can
            # never be injected or persisted in a dangerous shape.
            program.instructions = []
            result.reason = "no instruction could be mapped to a registered tool"
            result.changed = False
            return result

        # Renumber only when the step list actually shrank, to keep the
        # program's original step semantics otherwise.
        if len(kept) != len(program.instructions or []):
            for idx, inst in enumerate(kept, 1):
                try:
                    inst.step = idx
                except Exception:
                    pass
            result.changed = True

        program.instructions = kept
        if result.changed:
            program.repair_attempts = attempts + 1
            program.updated_at = time.time()
            result.reason = (
                f"rewrote {len(result.rewrites)} name(s), dropped {len(result.dropped)}"
            )
        else:
            result.reason = "already fully mapped; nothing to repair"
        return result

    def needs_model_adjudication(self, program: PseudoProgram) -> list:
        """Return the tool names that neither L1 nor L2 could resolve.

        These are the only candidates for the (optional, off-by-default)
        L3 layer. Callers must NOT auto-apply model output — it has to pass
        the probation state machine first.
        """
        unresolved = []
        for inst in list(program.instructions or []):
            name = getattr(inst, "tool", "") or ""
            if name and canonical_tool_name(name):
                continue
            if name in _TOOL_ALIASES or name in _REQUIRED_CAPABILITIES:
                continue
            unresolved.append(name)
        return unresolved

    def classify(self, program: PseudoProgram) -> str:
        """Bucket a program by how healthy its *stored* tool names are.

        Returns one of:

        - ``"valid"``     — every step already names a registered tool.
        - ``"repairable"``— at least one step is broken but all broken names
          resolve deterministically (L1 alias or L2 capability).
        - ``"unrepairable"`` — no step survives, or a broken name has no
          deterministic mapping (needs the offline L3 layer).
        """
        total = len(program.instructions or [])
        if total == 0:
            return "unrepairable"
        already_ok = 0
        fixable = 0
        for inst in list(program.instructions or []):
            name = getattr(inst, "tool", "") or ""
            if name == REASON_ONLY_TOOL:
                already_ok += 1
                continue
            if name in _REGISTERED_BUILTIN_TOOLS:
                already_ok += 1
            elif canonical_tool_name(name):
                fixable += 1
        if already_ok == total:
            return "valid"
        if already_ok + fixable == total:
            return "repairable"
        return "unrepairable"


def format_program_as_hint(program: PseudoProgram) -> str:
    """Format a PseudoProgram as a system-prompt-injectable hint string.

    This is the "interpreter" instruction: it tells the small model exactly
    what tools to call, in what order, with what parameters.

    Two safety rules are applied before formatting:

    1. **Every step is validated against the registered tool set.** Steps
       whose tool does not exist (and cannot be mapped to one) are dropped,
       so the model is never told to call a phantom tool. A program that
       loses all its steps is not injected at all (returns "").
    2. **The closing instruction forbids deliberating over conflicts.** The
       previous wording ("Do not try other tools unless a step fails") is
       exactly what caused the model to burn its entire output budget
       reasoning about whether an unavailable tool "counts as a failure".
       The replacement states the fallback policy in one line: unavailable
       → skip immediately, no re-analysis.
    """
    kept, dropped = filter_instructions_to_registered(
        list(program.instructions or [])
    )
    if not kept:
        # Nothing actionable — injecting this would only confuse the model.
        return ""

    lines = ["## PseudoProgram (PAW Prompt-Level)", ""]
    lines.append(f"Spec: {program.spec}")
    lines.append(f"TaskType: {program.task_type}")
    # P1-2: show source count for aggregated programs
    if getattr(program, "source_count", 1) > 1:
        lines.append(f"AggregatedFrom: {program.source_count} successful trajectories")
    if program.preconditions:
        lines.append(f"Preconditions: {', '.join(program.preconditions)}")
    lines.append("")
    lines.append("### Instructions (follow step-by-step)")
    for inst in kept:
        if getattr(inst, "tool", "") == REASON_ONLY_TOOL:
            lines.append(f"  Step {inst.step}: no tool call — reason directly over what you have")
            if inst.rationale:
                lines.append(f"    rationale: {inst.rationale}")
            continue
        # P1-2: show confidence marker for low-confidence steps
        conf = getattr(inst, "confidence", 1.0)
        conf_tag = f" (confidence: {conf:.0%})" if conf < 1.0 else ""
        cond = getattr(inst, "condition", "")
        cond_tag = f" [{cond}]" if cond else ""
        lines.append(f"  Step {inst.step}: call `{inst.tool}`{conf_tag}{cond_tag}")
        if inst.params_template:
            params_str = ", ".join(f"{k}={v}" for k, v in inst.params_template.items())
            lines.append(f"    params: {params_str}")
        if inst.expect:
            lines.append(f"    expect: {inst.expect}")
        if inst.on_error != "skip":
            lines.append(f"    on_error: {inst.on_error}")
        if inst.rationale:
            lines.append(f"    rationale: {inst.rationale}")
    if program.avoid_tools:
        lines.append(f"  Avoid: {', '.join(program.avoid_tools)}")
    if program.fallback:
        lines.append(f"  Fallback: {program.fallback}")
    if dropped:
        lines.append(f"  (skipped unavailable steps: {', '.join(sorted(set(dropped)))})")
    lines.append("")
    lines.append(
        "**Execute the steps above in order. Stopping rules (follow without deliberation):**"
    )
    lines.append(
        "- Before each step, check the tool is in your available-tool list. "
        "If it is not, skip that step immediately and move on — "
        "do NOT reason about whether it counts as a failure, do NOT retry "
        "a tool that does not exist, and do NOT narrate the conflict."
    )
    lines.append(
        "- If a step's tool is missing, use the closest available tool that "
        "serves the same goal (e.g. browse/search → `browser_use`; "
        "summarise/analyse → reason directly from the content you already have)."
    )
    lines.append(
        "- If no step can run, answer the user directly with your own knowledge "
        "and state briefly which tool was missing. Never end your turn with only "
        "internal reasoning — always produce a final answer for the user."
    )
    return "\n".join(lines)