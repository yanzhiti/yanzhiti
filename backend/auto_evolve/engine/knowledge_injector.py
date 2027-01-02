# -*- coding: utf-8 -*-
"""领域知识注入框架（Knowledge Injector）—— 从外部知识源向 RSI 注入结构化知识。

纯自进化无法发明它不知道的东西。本模块提供三个知识注入通道：

1. **论文知识**：预置的论文摘要和方法索引，RSI 可引用
   - AlphaEvolve (DeepMind, 2025): LLM + 进化算法自动发现算法
   - FunSearch (DeepMind, 2023): LLM + 搜索发现数学构造
   - Self-Refine (2023): LLM 自我反思改进
   - DGM (Darwin Gödel Machine): 开放式自改代码

2. **API 知识**：YANZHITI 可用工具/API 的结构化描述
   - 哪些工具可用于处理什么类型的问题
   - 工具的参数、返回值、已知限制

3. **经验知识**：从用户反馈中提取的模式
   - 哪种修改策略对哪类问题有效
   - 失败模式和规避策略

产出：KnowledgeContext 对象，注入到 LLM 的 prompt 中，
让 LLM "知道"它不知道的东西，从而突破纯自进化的表示力限制。
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.knowledge_injector")


@dataclass
class KnowledgeEntry:
    """单条知识条目。"""

    entry_id: str
    source: str         # paper / api / experience / doc
    title: str
    summary: str        # 一句话摘要
    content: str        # 完整内容
    tags: list[str] = field(default_factory=list)
    relevance: float = 0.0  # 与当前任务的相关性 0.0-1.0


@dataclass
class KnowledgeContext:
    """注入到 LLM prompt 的知识上下文。"""

    entries: list[KnowledgeEntry] = field(default_factory=list)
    paper_summaries: str = ""
    api_descriptions: str = ""
    experience_patterns: str = ""
    total_tokens_est: int = 0

    def to_prompt_section(self) -> str:
        """转换为 prompt 中的知识段落。"""
        parts: list[str] = []
        for section, content in (
            ("## 参考论文知识", self.paper_summaries),
            ("## 可用 API 与工具", self.api_descriptions),
            ("## 经验模式", self.experience_patterns),
        ):
            if content and content.strip():
                parts.append(f"{section}\n{content.strip()}")

        if not parts:
            return ""

        return "# 领域知识注入\n\n" + "\n\n".join(parts) + "\n"


# ============================================================
# 预置论文知识
# ============================================================

_PAPER_KNOWLEDGE: list[dict[str, Any]] = [
    {
        "entry_id": "paper_alphaevolve",
        "title": "AlphaEvolve (DeepMind, 2025)",
        "summary": "LLM + 进化算法自动发现和优化算法",
        "content": (
            "AlphaEvolve 使用 LLM 生成代码变体，用进化算法维护种群，"
            "通过真实评估函数筛选。关键设计："
            "(1) 维护存档树（archive），每条变体记录父代和评估分数；"
            "(2) LLM 看到高分变体作为 few-shot 示例，做条件生成；"
            "(3) 不是贪心搜索——低分变体不丢弃，可能作为未来突变的素材。"
            "YANZHITI 的 EvolutionArchive 已实现此设计。"
        ),
        "tags": ["evolution", "code-generation", "archive"],
    },
    {
        "entry_id": "paper_funsearch",
        "title": "FunSearch (DeepMind, 2023)",
        "summary": "LLM + 搜索发现数学构造",
        "content": (
            "FunSearch 将 LLM 作为函数生成器，在搜索空间中探索数学构造。"
            "关键：评估函数必须真实——不是 LLM 自评，而是实际运行结果。"
            "YANZHITI 的 fitness_judge 实现了这一原则。"
        ),
        "tags": ["search", "math", "evaluation"],
    },
    {
        "entry_id": "paper_self_refine",
        "title": "Self-Refine (2023)",
        "summary": "LLM 自我反思改进",
        "content": (
            "Self-Refine 框架：生成 → 自评 → 改进 → 再生成循环。"
            "关键发现：LLM 可以通过多轮自我反思改进输出质量，"
            "但需要明确的评估标准——模糊的自评不会产生改进。"
            "YANZHITI 的 RSI observe→reflect→propose 循环对齐此设计。"
        ),
        "tags": ["self-improvement", "reflection", "llm"],
    },
    {
        "entry_id": "paper_dgm",
        "title": "Darwin Gödel Machine (DGM)",
        "summary": "开放式自改代码机器",
        "content": (
            "DGM 是开放式自改进系统的设计框架："
            "(1) 系统可以修改自己的代码；"
            "(2) 修改通过验证门（编译、测试）；"
            "(3) 维护存档树，失败的变体保留用于学习；"
            "(4) 通过真实任务评估——不是自评。"
            "YANZHITI 的 12 门验证管线 + EvolutionArchive 对齐此设计。"
        ),
        "tags": ["self-modification", "evolution", "archive"],
    },
    {
        "entry_id": "paper_curriculum",
        "title": "Curriculum Learning",
        "summary": "从简单到复杂的渐进学习",
        "content": (
            "课程学习：先学简单的，再逐步增加难度。"
            "在自进化中：先修复语法（L0），再修功能（L1），"
            "再修集成（L2），最后做端到端（L3）。"
            "每层通过后才解锁更复杂的进化动作。"
        ),
        "tags": ["learning", "curriculum", "progressive"],
    },
    {
        "entry_id": "paper_metacognition",
        "title": "元认知（Metacognition）",
        "summary": "反思'反思策略本身'是否有效",
        "content": (
            "元认知是'关于认知的认知'。在 RSI 中："
            "当前只能反思'我的代码修改是否有效'，"
            "但不能反思'我的反思策略本身是否有效'。"
            "突破方向：引入元评估层——定期评估反思策略的质量，"
            "并调整反思方法本身。"
        ),
        "tags": ["metacognition", "reflection", "meta-learning"],
    },
]

# ============================================================
# 预置 API 知识
# ============================================================

_API_KNOWLEDGE: list[dict[str, Any]] = [
    {
        "entry_id": "api_jsonl_store",
        "title": "JsonlStore",
        "summary": "JSONL 格式的持久化存储",
        "content": (
            "JsonlStore 提供追加、读取、过滤、计数、覆写等操作。"
            "关键方法：append(record), all(), filter(pred), count(), "
            "overwrite(records), force_compact(), file_size_mb()。"
            "64MB 上限触发滚动清理，force_compact 可手动压缩。"
        ),
        "tags": ["store", "persistence", "jsonl"],
    },
    {
        "entry_id": "api_evolution_archive",
        "title": "EvolutionArchive",
        "summary": "进化存档树",
        "content": (
            "EvolutionArchive 管理进化变体的存档树。"
            "关键方法：record(entry), lineage(id), is_duplicate(remedy), "
            "sample_variant(), compare_metrics(id)。"
            "每条 ArchiveEntry 记录 weakness, proposal, validation_result, "
            "metrics_before, metrics_after。"
        ),
        "tags": ["archive", "evolution", "lineage"],
    },
    {
        "entry_id": "api_rsi_loop",
        "title": "RSILoop",
        "summary": "RSI 主循环控制器",
        "content": (
            "RSILoop 实现 observe→reflect→propose→validate→adopt 循环。"
            "关键方法：run_cycle(), _build_credit_evidence(result), "
            "_calculate_improvement(result), _restore_from_checkpoint()。"
            "包含 5 阶段实现和熔断限流机制。"
        ),
        "tags": ["rsi", "loop", "controller"],
    },
    {
        "entry_id": "api_source_evolution",
        "title": "SourceCodeEvolutionExecutor",
        "summary": "12 层验证门管线",
        "content": (
            "12 门管线：PreCheck→Generate→Validate→GitCheckpoint→Apply→"
            "ImportCheck→HotSwap→SystemTests→GitCommit→SelfReflect。"
            "关键方法：evolve(file_path, code, description)。"
            "失败时自动回滚。"
        ),
        "tags": ["source-evolution", "12-gate", "pipeline"],
    },
]


class KnowledgeInjector:
    """领域知识注入器。

    使用方法::

        from auto_evolve.engine.knowledge_injector import KnowledgeInjector

        injector = KnowledgeInjector()
        ctx = injector.inject(
            task="修复 JsonlStore 空输入处理",
            tags=["store", "boundary"],
        )
        prompt_section = ctx.to_prompt_section()
        # 将 prompt_section 拼接到 LLM 的 system prompt 中
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._papers: list[KnowledgeEntry] = [
            self._dict_to_entry(d) for d in _PAPER_KNOWLEDGE
        ]
        self._apis: list[KnowledgeEntry] = [
            self._dict_to_entry(d) for d in _API_KNOWLEDGE
        ]
        self._experiences: list[KnowledgeEntry] = []

        # 从磁盘加载经验知识
        if data_dir:
            self._load_experiences(data_dir)

    def inject(
        self,
        task: str = "",
        tags: Optional[list[str]] = None,
        max_entries: int = 5,
    ) -> KnowledgeContext:
        """根据当前任务和标签选择相关知识。

        Args:
            task: 当前任务描述
            tags: 相关标签
            max_entries: 每个通道最多注入的条目数

        Returns:
            KnowledgeContext 对象
        """
        tags = tags or []

        # 计算相关性
        all_entries = self._papers + self._apis + self._experiences
        for entry in all_entries:
            entry.relevance = self._compute_relevance(entry, task, tags)

        # 选择最相关的条目
        def select(entries: list[KnowledgeEntry], n: int) -> list[KnowledgeEntry]:
            return sorted(entries, key=lambda e: -e.relevance)[:n]

        top_papers = select(self._papers, max_entries)
        top_apis = select(self._apis, max_entries)
        top_exp = select(self._experiences, max_entries)

        # 构建各段落
        paper_summaries = "\n".join(
            f"- {e.title}: {e.summary}\n  {e.content[:200]}"
            for e in top_papers if e.relevance > 0
        )
        api_descriptions = "\n".join(
            f"- {e.title}: {e.summary}\n  {e.content[:200]}"
            for e in top_apis if e.relevance > 0
        )
        experience_patterns = "\n".join(
            f"- {e.title}: {e.summary}\n  {e.content[:200]}"
            for e in top_exp if e.relevance > 0
        )

        total = len(top_papers) + len(top_apis) + len(top_exp)

        return KnowledgeContext(
            entries=top_papers + top_apis + top_exp,
            paper_summaries=paper_summaries,
            api_descriptions=api_descriptions,
            experience_patterns=experience_patterns,
            total_tokens_est=total * 100,
        )

    def add_experience(
        self,
        title: str,
        summary: str,
        content: str,
        tags: Optional[list[str]] = None,
    ) -> None:
        """添加一条经验知识。"""
        entry = KnowledgeEntry(
            entry_id=f"exp_{int(time.time())}",
            source="experience",
            title=title,
            summary=summary,
            content=content,
            tags=tags or [],
        )
        self._experiences.append(entry)
        logger.info("经验知识已添加: %s", title)

    def _load_experiences(self, data_dir: str) -> None:
        """从磁盘加载经验知识。"""
        path = Path(data_dir) / "experience_knowledge.jsonl"
        if not path.exists():
            return
        try:
            import json
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    d = json.loads(line)
                    self._experiences.append(self._dict_to_entry(d))
        except Exception as exc:
            logger.warning("加载经验知识失败: %s", exc)

    def _compute_relevance(
        self,
        entry: KnowledgeEntry,
        task: str,
        tags: list[str],
    ) -> float:
        """计算条目与当前任务的相关性。"""
        score = 0.0
        task_lower = task.lower()

        # 标签匹配
        for tag in tags:
            if tag.lower() in [t.lower() for t in entry.tags]:
                score += 0.3

        # 关键词匹配
        task_words = set(task_lower.split())
        title_words = set(entry.title.lower().split())
        summary_words = set(entry.summary.lower().split())

        overlap_title = len(task_words & title_words)
        overlap_summary = len(task_words & summary_words)

        score += overlap_title * 0.2
        score += overlap_summary * 0.1

        # 内容关键词匹配
        content_lower = entry.content.lower()
        for word in task_words:
            if len(word) > 3 and word in content_lower:
                score += 0.05

        return min(score, 1.0)

    def _dict_to_entry(self, d: dict[str, Any]) -> KnowledgeEntry:
        return KnowledgeEntry(
            entry_id=d.get("entry_id", ""),
            source=d.get("source", "paper"),
            title=d.get("title", ""),
            summary=d.get("summary", ""),
            content=d.get("content", ""),
            tags=d.get("tags", []),
        )

    def status(self) -> dict[str, Any]:
        return {
            "papers": len(self._papers),
            "apis": len(self._apis),
            "experiences": len(self._experiences),
        }
