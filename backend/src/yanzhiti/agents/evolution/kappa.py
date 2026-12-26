# -*- coding: utf-8 -*-
"""Kappa 经验包 — 移植自 xingzierai-evoplatform 的 EvoAgent 进化内核。

原仓库 ``evoagent-sdk/evoagent/evolution/kappa.py`` 提供一套"失败→反思→结构化经验包
→复用"的自进化闭环。本文件做了两点适配，使其无侵入地融入 YANZHITI 已有的
``experience`` 经验库与 ``AegisLoop`` 质量门禁闭环：

1. 数据存储默认落到 ``YANZHITI_DATA_ROOT/kappa``（不再写死 ``.xingzierai``）。
2. 新增 ``KappaDistiller``：从现有 ``ExperienceStore`` 的成功轨迹聚类提炼经验包，
   并转换为 ``EvolveProposal`` 直接参与 AEGIS 闭环（红队 + 证伪门禁 + 落盘）。

保留原设计零依赖（仅标准库），可独立使用（``KappaEngine``），也可与 AEGIS 组合。

状态机（经验包成熟度）：
    DRAFT(草稿) → VALIDATED(验证) → ACTIVE(生效)
                     └── DEPRECATED(弃用，置信度过低)

核心价值：相似任务直接复用经验，而非每次重新推理（原仓库称"企业运维成本降 30%+")。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


# ─── 配置 ───────────────────────────────────────────────────────
_DATA_ROOT = os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti"))
_DEFAULT_STORAGE = os.path.join(_DATA_ROOT, "kappa")
# 聚类成包的门槛：同一 task_signature 至少需要这么多次成功轨迹才提炼。
_MIN_SUCCESS_FOR_KAPPA = int(os.environ.get("YANZHITI_KAPPA_MIN_SUCCESS", "2"))
# 经验包自动晋升 VALIDATED 所需成功复用次数。
_AUTO_VALIDATE_THRESHOLD = int(os.environ.get("YANZHITI_KAPPA_VALIDATE_THRESHOLD", "3"))


class ExperienceCategory(str, Enum):
    """经验类别（移植自原 Kappa，补充 TASK_PATTERN 默认类）。"""

    TASK_PATTERN = "task_pattern"
    TOOL_USAGE = "tool_usage"
    ERROR_RECOVERY = "error_recovery"
    WORKFLOW = "workflow"
    ANTI_PATTERN = "anti_pattern"
    OPTIMIZATION = "optimization"


class ExperienceStatus(str, Enum):
    """经验包成熟度状态机。"""

    DRAFT = "draft"
    VALIDATED = "validated"
    ACTIVE = "active"
    DEPRECATED = "deprecated"


@dataclass
class ExperiencePack:
    """结构化的"经验包"：从一次/多次失败或成功轨迹中提炼的可复用诀窍。

    与原 Kappa 字段一致；``confidence`` 由 success/failure 计数推导。
    """

    id: str = field(default_factory=lambda: f"kappa_{os.urandom(4).hex()}")
    name: str = ""
    category: ExperienceCategory = ExperienceCategory.TASK_PATTERN
    status: ExperienceStatus = ExperienceStatus.DRAFT
    description: str = ""                 # 根因 / 一句话说明
    trigger_conditions: List[str] = field(default_factory=list)  # 何时复用
    solution: str = ""                    # 提炼出的可执行方案
    anti_patterns: List[str] = field(default_factory=list)       # 反模式
    pre_conditions: List[str] = field(default_factory=list)
    post_conditions: List[str] = field(default_factory=list)
    source_task_id: Optional[str] = None
    source_error: Optional[str] = None
    success_count: int = 0
    failure_count: int = 0
    confidence: float = 0.0
    created_at: datetime = field(default_factory=datetime.now)
    updated_at: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    # ── 序列化 ──
    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category.value,
            "status": self.status.value,
            "description": self.description,
            "trigger_conditions": self.trigger_conditions,
            "solution": self.solution,
            "anti_patterns": self.anti_patterns,
            "pre_conditions": self.pre_conditions,
            "post_conditions": self.post_conditions,
            "source_task_id": self.source_task_id,
            "source_error": self.source_error,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "confidence": self.confidence,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ExperiencePack":
        return cls(
            id=data.get("id", f"kappa_{os.urandom(4).hex()}"),
            name=data.get("name", ""),
            category=ExperienceCategory(data.get("category", "task_pattern")),
            status=ExperienceStatus(data.get("status", "draft")),
            description=data.get("description", ""),
            trigger_conditions=data.get("trigger_conditions", []),
            solution=data.get("solution", ""),
            anti_patterns=data.get("anti_patterns", []),
            pre_conditions=data.get("pre_conditions", []),
            post_conditions=data.get("post_conditions", []),
            source_task_id=data.get("source_task_id"),
            source_error=data.get("source_error"),
            success_count=data.get("success_count", 0),
            failure_count=data.get("failure_count", 0),
            confidence=data.get("confidence", 0.0),
            metadata=data.get("metadata", {}),
        )


@dataclass
class ReflectionResult:
    """一次反思（失败或成功轨迹聚类）的中间结果。"""

    root_cause: str = ""
    lessons_learned: List[str] = field(default_factory=list)
    trigger_conditions: List[str] = field(default_factory=list)
    proposed_solution: str = ""
    anti_patterns: List[str] = field(default_factory=list)
    confidence: float = 0.0


class KappaEngine:
    """Kappa 自进化引擎（核心，零外部依赖）。

    工作流：任务失败 → 触发反思 → 抽取根因/口诀 → 生成结构化经验包 →
    相似任务直接复用。``YANZHITI`` 环境下默认存于 ``YANZHITI_DATA_ROOT/kappa``。

    用法::

        engine = KappaEngine(storage_dir="~/.yanzhiti/kappa")
        pack = await engine.reflect_and_create(
            task="部署应用", error="端口 8080 已被占用",
            context={"port": 8080, "service": "web"},
        )
        packs = engine.find_relevant("部署服务")
    """

    def __init__(
        self,
        storage_dir: Optional[str] = None,
        llm_fn: Optional[Callable] = None,
        auto_validate_threshold: int = _AUTO_VALIDATE_THRESHOLD,
    ):
        self._storage_dir = Path(storage_dir or _DEFAULT_STORAGE)
        self.llm_fn = llm_fn
        self.auto_validate_threshold = auto_validate_threshold
        self._packs: Dict[str, ExperiencePack] = {}
        self._load_packs()

    # ── 持久化 ──
    def _load_packs(self) -> None:
        if not self._storage_dir.exists():
            return
        for filepath in self._storage_dir.glob("*.json"):
            try:
                data = json.loads(filepath.read_text(encoding="utf-8"))
                self._packs[data.get("id", filepath.stem)] = ExperiencePack.from_dict(data)
            except Exception as e:  # noqa: BLE001
                logger.warning("kappa: 加载经验包失败 %s: %s", filepath, e)
        logger.info("kappa: 已加载 %d 个经验包", len(self._packs))

    def _save_pack(self, pack: ExperiencePack) -> None:
        self._storage_dir.mkdir(parents=True, exist_ok=True)
        (self._storage_dir / f"{pack.id}.json").write_text(
            json.dumps(pack.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    # ── 核心：失败反思 → 经验包 ──
    async def reflect_and_create(
        self,
        task: str,
        error: str,
        context: Optional[Dict[str, Any]] = None,
        task_id: Optional[str] = None,
    ) -> ExperiencePack:
        """对一次失败做反思并生成结构化经验包。"""
        reflection = await self._reflect(task, error, context)
        pack = ExperiencePack(
            name=self._generate_name(task, error),
            category=self._categorize(error, reflection),
            status=ExperienceStatus.DRAFT,
            description=reflection.root_cause,
            trigger_conditions=reflection.trigger_conditions,
            solution=reflection.proposed_solution,
            anti_patterns=reflection.anti_patterns,
            pre_conditions=reflection.lessons_learned[:3],
            source_task_id=task_id,
            source_error=error,
            confidence=reflection.confidence,
        )
        self._packs[pack.id] = pack
        self._save_pack(pack)
        logger.info("kappa: 创建经验包 %s (%s)", pack.name, pack.id)
        return pack

    async def _reflect(
        self, task: str, error: str, context: Optional[Dict[str, Any]] = None
    ) -> ReflectionResult:
        if self.llm_fn:
            try:
                prompt = (
                    "分析这次任务失败并提炼经验：\n\n"
                    f"任务: {task}\n错误: {error}\n"
                    f"上下文: {json.dumps(context or {}, ensure_ascii=False)}\n\n"
                    "输出 JSON，键：root_cause, trigger_conditions, "
                    "proposed_solution, anti_patterns, lessons_learned"
                )
                if asyncio.iscoroutinefunction(self.llm_fn):
                    response = await self.llm_fn(prompt)
                else:
                    response = self.llm_fn(prompt)
                parsed = self._parse_reflection_response(str(response))
                if parsed:
                    return parsed
            except Exception as e:  # noqa: BLE001
                logger.warning("kappa: LLM 反思失败，回退启发式: %s", e)
        return self._heuristic_reflect(task, error, context)

    @staticmethod
    def _parse_reflection_response(response: str) -> Optional[ReflectionResult]:
        try:
            start = response.find("{")
            end = response.rfind("}") + 1
            if start >= 0 and end > start:
                data = json.loads(response[start:end])
                return ReflectionResult(
                    root_cause=data.get("root_cause", ""),
                    lessons_learned=data.get("lessons_learned", []),
                    trigger_conditions=data.get("trigger_conditions", []),
                    proposed_solution=data.get("proposed_solution", ""),
                    anti_patterns=data.get("anti_patterns", []),
                    confidence=0.7,
                )
        except (json.JSONDecodeError, Exception):  # noqa: BLE001
            pass
        return None

    @staticmethod
    def _heuristic_reflect(
        task: str, error: str, context: Optional[Dict[str, Any]] = None
    ) -> ReflectionResult:
        error_lower = error.lower()
        trigger_conditions = [f"任务涉及: {task[:50]}"]
        anti_patterns: List[str] = []
        lessons: List[str] = []

        if "timeout" in error_lower:
            trigger_conditions.append("长耗时操作")
            anti_patterns.append("假设操作会立即完成")
            lessons.append("增加超时处理与重试逻辑")
        elif "permission" in error_lower or "access" in error_lower:
            trigger_conditions.append("文件或资源访问操作")
            anti_patterns.append("假设权限已授予")
            lessons.append("访问资源前先校验权限")
        elif "not found" in error_lower or "404" in error_lower:
            trigger_conditions.append("资源查找")
            anti_patterns.append("假设资源必然存在")
            lessons.append("使用前先确认资源存在")
        elif "syntax" in error_lower or "parse" in error_lower:
            trigger_conditions.append("代码生成或解析")
            anti_patterns.append("生成代码不做语法校验")
            lessons.append("执行前务必校验语法")
        else:
            trigger_conditions.append(f"与以下错误相似的上下文: {error[:50]}")
            lessons.append(f"处理错误: {error[:100]}")

        return ReflectionResult(
            root_cause=error,
            lessons_learned=lessons,
            trigger_conditions=trigger_conditions,
            proposed_solution=f"为以下错误增加处理: {error[:100]}",
            anti_patterns=anti_patterns,
            confidence=0.3,
        )

    # ── 复用检索 ──
    def find_relevant(
        self,
        task: str,
        category: Optional[ExperienceCategory] = None,
        min_confidence: float = 0.3,
        max_results: int = 5,
    ) -> List[ExperiencePack]:
        """为新任务检索可复用的经验包（相似任务直接复用，避免重推理）。"""
        task_lower = task.lower()
        task_words = set(re.sub(r"\W+", " ", task_lower).split())

        scored: List[tuple[ExperiencePack, float]] = []
        for pack in self._packs.values():
            if pack.status == ExperienceStatus.DEPRECATED:
                continue
            if category and pack.category != category:
                continue
            if pack.confidence < min_confidence:
                continue

            score = 0.0
            for condition in pack.trigger_conditions:
                cond_words = set(re.sub(r"\W+", " ", condition.lower()).split())
                score += len(task_words & cond_words) * 0.5
            if pack.name.lower() in task_lower:
                score += 2.0
            for word in task_words:
                if word in pack.description.lower():
                    score += 0.3
            score += pack.confidence * pack.success_count / max(
                pack.success_count + pack.failure_count, 1
            )
            if score > 0:
                scored.append((pack, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        return [p for p, _ in scored[:max_results]]

    # ── 反馈：成败计数驱动状态机 ──
    def record_success(self, pack_id: str) -> None:
        pack = self._packs.get(pack_id)
        if not pack:
            return
        pack.success_count += 1
        pack.updated_at = datetime.now()
        pack.confidence = pack.success_count / max(
            pack.success_count + pack.failure_count, 1
        )
        if pack.status == ExperienceStatus.DRAFT and \
                pack.success_count >= self.auto_validate_threshold:
            pack.status = ExperienceStatus.VALIDATED
        elif pack.status == ExperienceStatus.VALIDATED and \
                pack.success_count >= self.auto_validate_threshold * 2:
            pack.status = ExperienceStatus.ACTIVE
        self._save_pack(pack)

    def record_failure(self, pack_id: str) -> None:
        pack = self._packs.get(pack_id)
        if not pack:
            return
        pack.failure_count += 1
        pack.updated_at = datetime.now()
        pack.confidence = pack.success_count / max(
            pack.success_count + pack.failure_count, 1
        )
        if pack.confidence < 0.2 and pack.success_count + pack.failure_count >= 5:
            pack.status = ExperienceStatus.DEPRECATED
        self._save_pack(pack)

    # ── 工具方法 ──
    @staticmethod
    def _generate_name(task: str, error: str) -> str:
        return f"{task[:30].strip()} → {error[:30].strip()}"

    @staticmethod
    def _categorize(error: str, reflection: ReflectionResult) -> ExperienceCategory:
        e = error.lower()
        if any(w in e for w in ["timeout", "deadline", "slow"]):
            return ExperienceCategory.OPTIMIZATION
        if any(w in e for w in ["permission", "access", "denied", "forbidden"]):
            return ExperienceCategory.ANTI_PATTERN
        if any(w in e for w in ["tool", "function", "call"]):
            return ExperienceCategory.TOOL_USAGE
        if any(w in e for w in ["error", "exception", "fail"]):
            return ExperienceCategory.ERROR_RECOVERY
        if any(w in e for w in ["workflow", "step", "process"]):
            return ExperienceCategory.WORKFLOW
        return ExperienceCategory.TASK_PATTERN

    def get_all_packs(self) -> List[ExperiencePack]:
        return list(self._packs.values())

    def get_pack(self, pack_id: str) -> Optional[ExperiencePack]:
        return self._packs.get(pack_id)

    def get_stats(self) -> Dict[str, Any]:
        packs = list(self._packs.values())
        return {
            "total": len(packs),
            "active": sum(1 for p in packs if p.status == ExperienceStatus.ACTIVE),
            "validated": sum(1 for p in packs if p.status == ExperienceStatus.VALIDATED),
            "draft": sum(1 for p in packs if p.status == ExperienceStatus.DRAFT),
            "deprecated": sum(1 for p in packs if p.status == ExperienceStatus.DEPRECATED),
            "total_successes": sum(p.success_count for p in packs),
            "total_failures": sum(p.failure_count for p in packs),
        }


# ─── 与 AEGIS 闭环的桥接 ───────────────────────────────────────
@dataclass
class _SuccessCluster:
    """同一 task_signature 的成功轨迹聚合。"""

    signature: str
    intent_summary: str
    task_type: str
    records: List[Any] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.records)

    def best_sequence(self) -> List[str]:
        return max(
            (r.successful_tool_sequence for r in self.records if r.successful_tool_sequence),
            key=len, default=[],
        )


class KappaDistiller:
    """从 YANZHITI 现有 ``ExperienceStore`` 蒸馏经验包 → 转 ``EvolveProposal``。

    这是把对方 Kappa「经验提炼」接入 AEGIS 闭环的桥梁：

    1. 读取经验库里所有 *成功* 轨迹；
    2. 按 ``task_signature`` 聚类；
    3. 对达到 ``min_success`` 阈值的簇，提炼一个 ``ExperiencePack`` 经验包；
    4. 把经验包渲染成一段改进说明（口诀 + 工具序列 + 反模式），包成
       ``EvolveProposal`` 交给 ``AegisLoop.gate()`` 走红队 + 证伪门禁；
    5. 通过后由 ``AegisLoop.run_once`` 经 ``skill_system.evolution.evolve`` 落盘。

    用法（接 AEGIS）::

        loop = AegisLoop(distiller=KappaDistiller(agent="default").distill_proposals)
        loop.run_once()
    """

    def __init__(self, agent: str = "default", min_success: int = _MIN_SUCCESS_FOR_KAPPA):
        self.agent = agent
        self.min_success = min_success
        self._store = None  # 懒加载，避免无经验库时报错

    def _get_store(self):
        if self._store is None:
            from ..experience.store import get_experience_store

            self._store = get_experience_store()
        return self._store

    def distill_proposals(self) -> List["EvolveProposal"]:
        """从经验库蒸馏经验包并转换为 AEGIS 提案列表。"""
        from ..experience.store import get_experience_store
        from ..experience.schema import TaskOutcome
        from .aegis import EvolveProposal

        store = get_experience_store()
        # 拉取所有成功轨迹（跨分区）
        records = store.search(intent_summary="", task_type="", outcome=TaskOutcome.SUCCESS, top_k=100000)
        if not records:
            logger.info("kappa: 经验库无成功轨迹，蒸馏为空")
            return []

        # 按 signature 聚类
        clusters: Dict[str, _SuccessCluster] = {}
        for r in records:
            c = clusters.get(r.task_signature)
            if c is None:
                c = _SuccessCluster(
                    signature=r.task_signature,
                    intent_summary=r.intent_summary,
                    task_type=r.task_type,
                )
                clusters[r.task_signature] = c
            c.records.append(r)

        proposals: List[EvolveProposal] = []
        for c in clusters.values():
            if c.count < self.min_success:
                continue
            pack = self._cluster_to_pack(c)
            proposal = self._pack_to_proposal(pack, c)
            if proposal:
                proposals.append(proposal)
        logger.info("kappa: 蒸馏出 %d 个候选经验包提案", len(proposals))
        return proposals

    @staticmethod
    def _cluster_to_pack(c: _SuccessCluster) -> ExperiencePack:
        seq = c.best_sequence()
        trigger = [f"意图类似: {c.intent_summary[:60]}", f"task_type={c.task_type}"]
        solution = (
            "推荐工具序列: " + " → ".join(seq) if seq
            else "暂无稳定工具序列，需进一步复盘"
        )
        anti = [
            f"避免此前失败工具: {ft}"
            for ft in sorted({t for r in c.records for t in r.failed_tools})
        ]
        lessons = [r.workaround for r in c.records if r.workaround][:3]
        return ExperiencePack(
            name=f"{c.task_type}::{c.intent_summary[:24]}",
            category=ExperienceCategory.TASK_PATTERN,
            status=ExperienceStatus.DRAFT,
            description=f"成功模式 ×{c.count}: {c.intent_summary}",
            trigger_conditions=trigger,
            solution=solution,
            anti_patterns=anti,
            pre_conditions=lessons,
            success_count=c.count,
            confidence=min(0.9, 0.4 + 0.1 * c.count),
            metadata={"signature": c.signature, "agent": "distiller"},
        )

    @staticmethod
    def _pack_to_proposal(
        pack: ExperiencePack, c: _SuccessCluster
    ) -> Optional["EvolveProposal"]:
        from .aegis import EvolveProposal

        # 渲染成可落盘的改进说明（经验卡）
        anti_lines = [f"- {a}" for a in pack.anti_patterns] or ["- （无）"]
        lesson_lines = [f"- {p}" for p in pack.pre_conditions] or ["- （无）"]
        lines = [
            f"# 经验包（Kappa）: {pack.name}",
            "",
            f"> 来源：经验库成功轨迹 ×{pack.success_count}，signature={pack.metadata.get('signature','')}",
            "",
            f"## 触发条件",
            *[f"- {t}" for t in pack.trigger_conditions],
            "",
            f"## 推荐方案",
            pack.solution,
            "",
            f"## 反模式（避免）",
            *anti_lines,
            "",
            f"## 复盘要点",
            *lesson_lines,
        ]
        note = f"kappa distill: {pack.name} (conf={pack.confidence:.2f})"
        # 经验卡落盘目录：基于数据根，避免依赖 get_workspace_dir（其签名不稳定）。
        skill_dir = os.path.join(_DATA_ROOT, "kappa", "skills", c.task_type or "default")
        return EvolveProposal(
            skill_dir=skill_dir,
            new_content="\n".join(lines) + "\n",
            note=note,
            metadata={"kappa_pack": pack.to_dict()},
        )


__all__ = [
    "ExperienceCategory",
    "ExperienceStatus",
    "ExperiencePack",
    "ReflectionResult",
    "KappaEngine",
    "KappaDistiller",
]
