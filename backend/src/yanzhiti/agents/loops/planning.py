# -*- coding: utf-8 -*-
"""Planning Phase 协调器 — 华为 CodeArts 式 Spec → Design → Tasks 工作流。

在真正调用 Coding Tool 之前，强制经过三个子 Agent（Prompt Chain）：
  Spec Agent  → spec.md
  Design Agent → design.md
  Task Agent   → tasks.md

特性：
- 三阶段 Prompt 固化（见本文件常量）
- Review Gate：阶段间人工/自动审查节点
- 文档即上下文：三文档作为持久化上下文注入 Coding Agent
- 增量 diff 更新：需求变更时只更新受影响片段
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# 模板位于仓库 docs/planning/ 下（与试点文档同目录，便于维护）
_TEMPLATE_DIR = (
    Path(__file__).resolve().parents[4] / "docs" / "planning"
)

SPEC_TEMPLATE = "spec_template.md"
DESIGN_TEMPLATE = "design_template.md"
TASKS_TEMPLATE = "tasks_template.md"

SPEC_AGENT_PROMPT = """# Role: 高级需求分析师 (Spec Agent)
# Task: 基于用户的原始模糊需求，输出结构化 spec.md
## 输入: 用户的原始需求（可能模糊、不完整）
## 输出要求（spec.md 必须包含以下四段）
1. Core Capabilities：按 [User Action] → [System Response] 格式，每条带验收标准
2. Exception Scenarios：至少 3-5 个异常场景及系统行为
3. DFX Constraints：性能/安全/可靠性量化指标
4. Data Constraints：字段长度/格式/枚举值硬性约束
## 关键技巧：自我质疑，生成后检查遗漏边界，列入 Open Questions
## 输出格式：严格遵循 spec_template.md 章节结构。"""

DESIGN_AGENT_PROMPT = """# Role: 资深软件架构师 (Design Agent)
# Task: 基于确认后的 spec.md，输出 design.md
## 输入: 确认后的 spec.md
## 输出要求（design.md 必须包含）
1. 状态机图：有状态流转模块用 PlantUML 状态图
2. 接口定义：TypeScript Interface 或伪代码，带 JSDoc
3. 数据模型：类图 + 对象关系
4. 双向追溯矩阵：每个 spec 能力点都有 design 承载（表格）
5. 事务设计：边界/原子性/回滚
6. 外部依赖：依赖及稳定性等级
## 关键技巧：Design 与 Spec 双向追溯，无悬空设计
## 输出格式：严格遵循 design_template.md 章节结构。"""

TASK_AGENT_PROMPT = """# Role: 技术经理 (Task Planner Agent)
# Task: 基于 spec.md + design.md，输出 tasks.md
## 输入: spec.md + design.md
## 输出要求（tasks.md 必须遵循）
1. 分层分模块：基础设施 → 核心服务 → UI → 集成测试
2. 原子粒度：单次对话可完成（~100-300 行）
3. 包含验证：每 Task 附单测或验证标准
4. 显式依赖：标注前置任务
5. Checklist 格式：[ ] 标记
## 输出格式：严格遵循 tasks_template.md 章节结构。"""

PLANNING_PHASES = ("spec", "design", "tasks")
PHASE_PROMPTS = {
    "spec": SPEC_AGENT_PROMPT,
    "design": DESIGN_AGENT_PROMPT,
    "tasks": TASK_AGENT_PROMPT,
}
PHASE_TEMPLATES = {
    "spec": SPEC_TEMPLATE,
    "design": DESIGN_TEMPLATE,
    "tasks": TASKS_TEMPLATE,
}

# Review Gate 类型
ReviewGate = Callable[[str, str], bool]  # (phase, content) -> approved


@dataclass
class PlanningResult:
    """三阶段产出聚合。"""

    spec: str = ""
    design: str = ""
    tasks: str = ""
    docs_dir: Optional[str] = None
    approved: dict[str, bool] = field(default_factory=dict)


def load_template(name: str) -> str:
    """读取某个阶段模板的原始 Markdown 文本。"""
    return (_TEMPLATE_DIR / name).read_text(encoding="utf-8")


def build_phase_prompt(phase: str, *, extra_context: str = "") -> str:
    """拼接某阶段的 system prompt（固化模板 + 用户上下文）。"""
    base = PHASE_PROMPTS[phase]
    template = load_template(PHASE_TEMPLATES[phase])
    prompt = f"{base}\n\n## 参考模板\n{template}"
    if extra_context:
        prompt += f"\n\n## 上游上下文\n{extra_context}"
    return prompt


def run_planning_phase(
    phase: str,
    llm_call: Callable[[str], str],
    *,
    review_gate: Optional[ReviewGate] = None,
    extra_context: str = "",
) -> str:
    """执行单个规划阶段。

    :param phase: "spec" | "design" | "tasks"
    :param llm_call: 接收拼接好的 prompt，返回生成的文档文本
    :param review_gate: 可选审查节点；返回 False 时中断
    :param extra_context: 上游阶段产出（文档即上下文）
    :returns: 生成的文档 Markdown
    """
    if phase not in PHASE_PROMPTS:
        raise ValueError(f"unknown planning phase: {phase}")
    prompt = build_phase_prompt(phase, extra_context=extra_context)
    content = llm_call(prompt)
    if review_gate is not None and not review_gate(phase, content):
        raise RuntimeError(f"planning phase '{phase}' rejected by review gate")
    return content


def run_full_planning(
    llm_call: Callable[[str], str],
    *,
    review_gate: Optional[ReviewGate] = None,
    docs_dir: Optional[str] = None,
    start_phase: str = "spec",
) -> PlanningResult:
    """串联执行 Spec → Design → Tasks 三阶段。

    :param llm_call: 统一 LLM 调用入口
    :param review_gate: 每阶段后审查；None 表示自动通过
    :param docs_dir: 若提供，将三文档落盘为该目录下 spec/design/tasks.md
    :param start_phase: 支持从 design 或 tasks 续跑（增量更新场景）
    """
    result = PlanningResult()
    ctx: dict[str, str] = {}

    for phase in PLANNING_PHASES:
        if PLANNING_PHASES.index(phase) < PLANNING_PHASES.index(start_phase):
            continue
        extra = "\n".join(ctx.values())
        content = run_planning_phase(
            phase, llm_call, review_gate=review_gate, extra_context=extra
        )
        setattr(result, phase, content)
        result.approved[phase] = True
        ctx[phase] = content

    if docs_dir:
        d = Path(docs_dir)
        d.mkdir(parents=True, exist_ok=True)
        (d / "spec.md").write_text(result.spec, encoding="utf-8")
        (d / "design.md").write_text(result.design, encoding="utf-8")
        (d / "tasks.md").write_text(result.tasks, encoding="utf-8")
        result.docs_dir = str(d)

    return result


def as_coding_context(result: PlanningResult) -> str:
    """将三文档拼为持久化上下文，注入 Coding Agent 的 System Prompt。"""
    return (
        "# Planning Phase 上下文（Spec → Design → Tasks）\n\n"
        f"## SPEC\n{result.spec}\n\n"
        f"## DESIGN\n{result.design}\n\n"
        f"## TASKS\n{result.tasks}\n"
    )


def write_planning_doc(workspace_dir: str, result: PlanningResult) -> str:
    """把三文档合并落盘为工作区 PLANNING.md（文档即上下文的落地点）。

    后续 Coding Agent 通过 :func:`build_system_prompt_from_working_dir` 自动
    读取该文件注入 System Prompt，即使对话上下文溢出也能回溯设计意图。

    :returns: PLANNING.md 的绝对路径
    """
    d = Path(workspace_dir)
    d.mkdir(parents=True, exist_ok=True)
    path = d / "PLANNING.md"
    content = (
        "<!-- AUTO-GENERATED by PlanningLoop. 请勿手改；需求变更请重跑规划。 -->\n\n"
        "# PLANNING（Spec → Design → Tasks）\n\n"
        "以下文档由华为 CodeArts 式规划阶段自动生成，作为本次任务的持久化上下文。\n"
        "Coding Agent 须严格遵循其中的约束、接口契约与任务清单。\n\n"
        "## SPEC\n\n" + result.spec + "\n\n"
        "## DESIGN\n\n" + result.design + "\n\n"
        "## TASKS\n\n" + result.tasks + "\n"
    )
    path.write_text(content, encoding="utf-8")
    return str(path)


def read_planning_doc(workspace_dir: str) -> Optional[str]:
    """读取工作区 PLANNING.md；不存在返回 None。"""
    path = Path(workspace_dir) / "PLANNING.md"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return None


__all__ = [
    "SPEC_TEMPLATE",
    "DESIGN_TEMPLATE",
    "TASKS_TEMPLATE",
    "SPEC_AGENT_PROMPT",
    "DESIGN_AGENT_PROMPT",
    "TASK_AGENT_PROMPT",
    "PLANNING_PHASES",
    "PHASE_PROMPTS",
    "PHASE_TEMPLATES",
    "ReviewGate",
    "PlanningResult",
    "load_template",
    "build_phase_prompt",
    "run_planning_phase",
    "run_full_planning",
    "as_coding_context",
    "write_planning_doc",
    "read_planning_doc",
]
