# -*- coding: utf-8 -*-
"""协作模式库（Collaboration Pattern Library）——对标 agentUniverse 的 Pattern
Factory（PEER/DOE 等金融级验证模式）、CrewAI 的角色分工模板、MetaGPT 的 SOP 驱动
流水线，统一为一个"模式即 manifest"的团队编排底座。

核心思想：团队协作不再由 ``spawn_sparse_team`` 每次手写，而是由**模式 manifest**
声明（角色集合 + 阶段流程 + 工具倾向），开箱即用。

模式清单（内置）：
- ``peer``      ：Plan → Execute → Express → Review（agentUniverse PEER）
- ``doe``       ：Define data → Objectives → Execute（agentUniverse DOE）
- ``pipeline``  ：产品 → 架构 → 编码 → 测试 固定流水线（MetaGPT SOP 风格）
- ``circle``    ：多角色圆桌讨论（AutoGen GroupChat 的轻量落地）
- ``review``    ：提交者 + 独立审计员（Jeddak 行为审计思想的协作版）

设计约束：
- 零第三方依赖；manifest 可用 Python dict / YAML / JSON 表达。
- ``load_pattern`` 从内置注册表或文件系统（``patterns_dir``）加载。
- ``assemble_team`` 把模式展开为 ``spawn_sparse_team`` 可直接消费的角色子集
  （即被激活的 agent id 列表 + 每个角色的提示词前缀），默认仅返回 agent 列表，
  由调用方决定如何注入提示。

用法::

    from ..agents.patterns import load_pattern, list_patterns

    manifest = load_pattern("peer")          # 内置
    custom = load_pattern("/path/to/my.yaml")  # 外部 manifest
    activated = assemble_team(manifest, ["planner", "coder", "auditor"])
    # -> {"planner": {...}, "coder": {...}, "auditor": {...}}
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass
class PatternRole:
    """一个协作角色。"""

    id: str
    title: str
    prompt_prefix: str = ""
    tools: list[str] = field(default_factory=list)
    """工具倾向（可选，供工具注册/授权时参考）。"""


@dataclass
class PatternStage:
    """一个协作阶段。"""

    id: str
    role_id: str  # 负责该阶段的角色
    description: str = ""
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)


@dataclass
class PatternManifest:
    """协作模式 manifest。"""

    name: str
    description: str
    roles: list[PatternRole]
    stages: list[PatternStage]
    version: str = "1.0"
    source: str = "builtin"

    # -- 便捷查询 ------------------------------------------------------
    def role(self, role_id: str) -> PatternRole | None:
        for r in self.roles:
            if r.id == role_id:
                return r
        return None

    def stage_roles(self) -> list[str]:
        """按阶段顺序返回负责角色 id（去重）。"""
        seen: list[str] = []
        for s in self.stages:
            if s.role_id not in seen:
                seen.append(s.role_id)
        return seen


# ---------------------------------------------------------------------------
# 内置模式注册表
# ---------------------------------------------------------------------------


def _builtin_peer() -> PatternManifest:
    return PatternManifest(
        name="peer",
        description="Plan → Execute → Express → Review（agentUniverse PEER）",
        roles=[
            PatternRole(
                id="planner",
                title="规划者",
                prompt_prefix="你是团队规划者：先拆解目标、产出可执行计划。",
                tools=["think"],
            ),
            PatternRole(
                id="executor",
                title="执行者",
                prompt_prefix="你是执行者：按计划实施，产出具体结果。",
                tools=["bash", "write", "read"],
            ),
            PatternRole(
                id="reviewer",
                title="审查者",
                prompt_prefix="你是审查者：检查执行结果的质量、完整性与潜在风险。",
                tools=["read"],
            ),
        ],
        stages=[
            PatternStage(id="plan", role_id="planner", description="拆解目标产出计划"),
            PatternStage(id="execute", role_id="executor", description="按计划实施"),
            PatternStage(id="review", role_id="reviewer", description="审查执行结果"),
        ],
    )


def _builtin_doe() -> PatternManifest:
    return PatternManifest(
        name="doe",
        description="Define data → Objectives → Execute（agentUniverse DOE）",
        roles=[
            PatternRole(
                id="analyst",
                title="数据分析师",
                prompt_prefix="你是数据分析师：先明确数据来源与口径。",
                tools=["read", "search"],
            ),
            PatternRole(
                id="planner",
                title="目标规划者",
                prompt_prefix="你是目标规划者：基于数据明确可度量目标。",
                tools=["think"],
            ),
            PatternRole(
                id="executor",
                title="执行者",
                prompt_prefix="你是执行者：围绕目标实施并输出结论。",
                tools=["bash", "write"],
            ),
        ],
        stages=[
            PatternStage(id="define_data", role_id="analyst", description="定义数据与口径"),
            PatternStage(id="objectives", role_id="planner", description="明确可度量目标"),
            PatternStage(id="execute", role_id="executor", description="实施并输出结论"),
        ],
    )


def _builtin_pipeline() -> PatternManifest:
    return PatternManifest(
        name="pipeline",
        description="产品 → 架构 → 编码 → 测试 固定流水线（MetaGPT SOP 风格）",
        roles=[
            PatternRole(
                id="pm",
                title="产品经理",
                prompt_prefix="你是产品经理：产出需求文档与验收标准。",
                tools=["write", "think"],
            ),
            PatternRole(
                id="architect",
                title="架构师",
                prompt_prefix="你是架构师：设计技术方案与模块划分。",
                tools=["read", "write", "think"],
            ),
            PatternRole(
                id="engineer",
                title="工程师",
                prompt_prefix="你是工程师：按架构实现代码。",
                tools=["bash", "write", "read", "lsp"],
            ),
            PatternRole(
                id="qa",
                title="测试工程师",
                prompt_prefix="你是测试工程师：编写并执行测试，报告缺陷。",
                tools=["bash", "read"],
            ),
        ],
        stages=[
            PatternStage(id="requirements", role_id="pm", description="需求与验收标准"),
            PatternStage(id="design", role_id="architect", description="技术方案"),
            PatternStage(id="implement", role_id="engineer", description="编码实现"),
            PatternStage(id="verify", role_id="qa", description="测试验证"),
        ],
    )


def _builtin_circle() -> PatternManifest:
    return PatternManifest(
        name="circle",
        description="多角色圆桌讨论（AutoGen GroupChat 轻量落地）",
        roles=[
            PatternRole(
                id="moderator",
                title="主持人",
                prompt_prefix="你是圆桌主持人：控制议程、总结共识。",
                tools=["think"],
            ),
            PatternRole(
                id="critic",
                title="评论员",
                prompt_prefix="你是评论员：从批判视角指出方案缺陷。",
                tools=["read", "think"],
            ),
            PatternRole(
                id="advocate",
                title="提案者",
                prompt_prefix="你是提案者：提出并捍卫你的方案。",
                tools=["read", "write"],
            ),
        ],
        stages=[
            PatternStage(id="open", role_id="moderator", description="介绍议题"),
            PatternStage(id="propose", role_id="advocate", description="提出方案"),
            PatternStage(id="critique", role_id="critic", description="批判性讨论"),
            PatternStage(id="conclude", role_id="moderator", description="总结共识"),
        ],
    )


def _builtin_review() -> PatternManifest:
    return PatternManifest(
        name="review",
        description="提交者 + 独立审计员（Jeddak 行为审计思想的协作版）",
        roles=[
            PatternRole(
                id="author",
                title="提交者",
                prompt_prefix="你是提交者：完成任务并准备交付物。",
                tools=["bash", "write"],
            ),
            PatternRole(
                id="auditor",
                title="独立审计员",
                prompt_prefix=(
                    "你是独立审计员：不参与实现，仅审查交付物是否存在"
                    "安全、合规、质量问题。"
                ),
                tools=["read", "search"],
            ),
        ],
        stages=[
            PatternStage(id="authoring", role_id="author", description="完成交付物"),
            PatternStage(id="audit", role_id="auditor", description="独立审计"),
        ],
    )


_BUILTIN_PATTERNS: dict[str, PatternManifest] = {
    p.name: p
    for p in (
        _builtin_peer(),
        _builtin_doe(),
        _builtin_pipeline(),
        _builtin_circle(),
        _builtin_review(),
    )
}


# ---------------------------------------------------------------------------
# manifest 加载（dict / YAML / JSON / 内置名）
# ---------------------------------------------------------------------------


def _role_from_dict(d: dict[str, Any]) -> PatternRole:
    return PatternRole(
        id=str(d["id"]),
        title=str(d.get("title", d["id"])),
        prompt_prefix=str(d.get("prompt_prefix", "")),
        tools=[str(t) for t in d.get("tools", [])],
    )


def _stage_from_dict(d: dict[str, Any]) -> PatternStage:
    return PatternStage(
        id=str(d["id"]),
        role_id=str(d["role_id"]),
        description=str(d.get("description", "")),
        inputs=[str(i) for i in d.get("inputs", [])],
        outputs=[str(o) for o in d.get("outputs", [])],
    )


def manifest_from_dict(data: dict[str, Any], source: str = "dict") -> PatternManifest:
    """从 dict 构建 PatternManifest（校验必填字段）。"""
    if "name" not in data or "roles" not in data or "stages" not in data:
        raise ValueError(
            "pattern manifest requires 'name', 'roles', 'stages'"
        )
    return PatternManifest(
        name=str(data["name"]),
        description=str(data.get("description", "")),
        version=str(data.get("version", "1.0")),
        source=str(data.get("source", source)),
        roles=[_role_from_dict(r) for r in data["roles"]],
        stages=[_stage_from_dict(s) for s in data["stages"]],
    )


def _parse_manifest_file(path: str | Path) -> PatternManifest:
    """按扩展名解析 manifest 文件（.json / .yaml / .yml）。"""
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        import json

        data = json.loads(text)
    else:  # yaml / yml
        try:
            import yaml
        except ImportError as e:  # pragma: no cover
            raise RuntimeError(
                "PyYAML is required to load .yaml pattern manifests"
            ) from e
        data = yaml.safe_load(text) or {}
    return manifest_from_dict(data, source=str(p))


def load_pattern(
    pattern: str | Path | dict[str, Any],
    patterns_dir: str | Path | None = None,
) -> PatternManifest:
    """加载协作模式。

    Args:
        pattern: 内置名（"peer"/"doe"/...）、manifest 文件路径、或 manifest dict。
        patterns_dir: 额外搜索目录（内置名未命中时在 ``<patterns_dir>/<name>.yaml``
            查找；None 则只查内置注册表）。

    Returns:
        PatternManifest。

    Raises:
        ValueError: 模式不存在或 manifest 非法。
    """
    # dict 直接构建
    if isinstance(pattern, dict):
        return manifest_from_dict(pattern)
    # Path / 文件字符串
    if isinstance(pattern, Path) or (
        isinstance(pattern, str)
        and (pattern.endswith(".yaml") or pattern.endswith(".yml") or pattern.endswith(".json"))
        and Path(pattern).exists()
    ):
        return _parse_manifest_file(pattern)
    # 内置名
    if isinstance(pattern, str) and pattern in _BUILTIN_PATTERNS:
        return _BUILTIN_PATTERNS[pattern]
    # patterns_dir 兜底
    if patterns_dir is not None and isinstance(pattern, str):
        for ext in (".yaml", ".yml", ".json"):
            cand = Path(patterns_dir) / f"{pattern}{ext}"
            if cand.exists():
                return _parse_manifest_file(cand)
    raise ValueError(f"unknown pattern: {pattern}")


def list_patterns() -> list[str]:
    """内置模式名列表。"""
    return list(_BUILTIN_PATTERNS)


# ---------------------------------------------------------------------------
# 团队装配
# ---------------------------------------------------------------------------


def assemble_team(
    manifest: PatternManifest,
    available_agents: list[str],
    *,
    min_roles: int = 1,
) -> dict[str, PatternRole]:
    """把模式展开为可激活的团队角色子集。

    与 ``spawn_sparse_team`` 的稀疏激活对齐：只激活在 ``available_agents`` 中
    存在的角色（允许缺角降级），返回 {agent_id: PatternRole} 供提示词注入。

    Args:
        manifest: 协作模式。
        available_agents: 当前可用的 agent id 列表。
        min_roles: 允许的最少角色数（低于则抛 ValueError）。

    Returns:
        {agent_id: PatternRole}。若某角色 id 不在可用列表，将被跳过。
    """
    avail = set(available_agents)
    team: dict[str, PatternRole] = {}
    for role in manifest.roles:
        if role.id in avail:
            team[role.id] = role
    if len(team) < min_roles:
        raise ValueError(
            f"pattern '{manifest.name}' requires at least {min_roles} "
            f"matching agents (available={available_agents})"
        )
    return team


def build_team_prompt(
    team: dict[str, PatternRole],
    task: str,
    manifest_name: str = "",
) -> str:
    """生成团队提示词（角色 → 提示前缀 + 任务），供调用方注入每个 agent。"""
    lines: list[str] = []
    if manifest_name:
        lines.append(f"[协作模式：{manifest_name}]")
    lines.append(f"任务：{task}")
    lines.append("")
    lines.append("团队分工：")
    for agent_id, role in team.items():
        lines.append(f"  - {agent_id}（{role.title}）：{role.prompt_prefix}")
    lines.append("")
    lines.append("请各角色按分工协作，最终输出汇总。")
    return "\n".join(lines)


__all__ = [
    "PatternManifest",
    "PatternRole",
    "PatternStage",
    "assemble_team",
    "build_team_prompt",
    "list_patterns",
    "load_pattern",
    "manifest_from_dict",
]
