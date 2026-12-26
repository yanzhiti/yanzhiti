# -*- coding: utf-8 -*-
"""MetaPatternMiner — P3-3: 元学习策略蒸馏。

从多个 task_type 的成功伪程序中提取元模式（抽象工具序列模式），
作为新任务类型的兜底程序注入。

元模式示例：
  - "搜索类" → [browser_use, read_file, __reason__]
  - "创作类" → [__reason__, write_file, read_file]
  - "分析类" → [read_file, __reason__, execute_shell_command]
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from .pseudo_program import (
    PseudoProgram,
    ProgramInstruction,
    PseudoProgramCompiler,
    REASON_ONLY_TOOL,
    canonical_tool_name,
    get_pseudo_program_store,
    format_program_as_hint,
)

_META_DIR = os.environ.get(
    "YANZHITI_META_PATTERN_DIR",
    os.path.join(
        os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti")),
        "meta_patterns",
    ),
)

_ENABLED = os.environ.get(
    "YANZHITI_META_PATTERN_ENABLED", "1"
) not in ("0", "false", "False")

# Task type categories for meta-pattern matching
_TASK_CATEGORIES = {
    "news": "search_type",
    "web_search": "search_type",
    "weather": "search_type",
    "translate": "transform_type",
    "summarize": "transform_type",
    "writing": "create_type",
    "generation": "create_type",
    "image_gen": "create_type",
    "coding": "analyze_type",
    "eda": "analyze_type",
    "general": "general",
}


@dataclass
class MetaPattern:
    """An abstract tool-sequence pattern extracted from multiple programs."""
    pattern_id: str = ""
    category: str = ""
    tool_sequence: list[str] = field(default_factory=list)
    source_count: int = 0
    avg_success_rate: float = 0.0
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "pattern_id": self.pattern_id,
            "category": self.category,
            "tool_sequence": self.tool_sequence,
            "source_count": self.source_count,
            "avg_success_rate": self.avg_success_rate,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MetaPattern":
        return cls(
            pattern_id=d.get("pattern_id", ""),
            category=d.get("category", ""),
            tool_sequence=d.get("tool_sequence", []),
            source_count=d.get("source_count", 0),
            avg_success_rate=d.get("avg_success_rate", 0.0),
            created_at=d.get("created_at", time.time()),
        )

    def to_program(self, task_type: str = "") -> PseudoProgram:
        """Convert this meta-pattern into an injectable PseudoProgram."""
        instructions = []
        for idx, tool in enumerate(self.tool_sequence, 1):
            instructions.append(ProgramInstruction(
                step=idx,
                tool=tool,
                params_template={},
                expect="return tool output",
                on_error="skip",
                rationale=f"meta-pattern step {idx} for {self.category}",
                confidence=0.5,  # meta-patterns are lower confidence
                condition=f"meta-pattern from {self.source_count} programs",
            ))
        return PseudoProgram(
            program_id=f"meta_{self.pattern_id}",
            spec=f"meta-pattern: {self.category}",
            task_type=task_type or self.category,
            model_tier_required="small",
            instructions=instructions,
            preconditions=[],
            fallback="If all steps fail, reason independently",
            avoid_tools=[],
            compiled_from="meta_pattern",
            version=1,
            source_count=self.source_count,
        )


class MetaPatternMiner:
    """P3-3: Mines meta-patterns from existing pseudo-programs."""

    def __init__(self, data_dir: str = _META_DIR):
        self.data_dir = data_dir
        os.makedirs(self.data_dir, exist_ok=True)

    def mine(self) -> list[MetaPattern]:
        """Mine meta-patterns from all existing pseudo-programs."""
        if not _ENABLED:
            return []
        try:
            store = get_pseudo_program_store()
            all_programs = store.list_all()
        except Exception:
            return []

        # Group programs by task category
        by_category: dict[str, list[dict]] = {}
        for data in all_programs:
            task_type = data.get("task_type", "general")
            category = _TASK_CATEGORIES.get(task_type, "general")
            by_category.setdefault(category, []).append(data)

        patterns = []
        for category, programs in by_category.items():
            if len(programs) < 2:
                continue
            # Extract tool sequences
            sequences = []
            for prog_data in programs:
                instrs = prog_data.get("instructions", [])
                seq = [
                    canonical_tool_name(i.get("tool", "")) or i.get("tool", "")
                    for i in instrs
                    if i.get("tool", "") != REASON_ONLY_TOOL
                ]
                seq = [t for t in seq if t]
                if seq:
                    sequences.append(seq)

            if len(sequences) < 2:
                continue

            # Find common prefix pattern (most common starting tools)
            # Use the most frequent tool at each position
            pattern = []
            max_len = max(len(s) for s in sequences)
            for pos in range(min(max_len, 5)):  # cap at 5 steps
                tools_at_pos = Counter()
                for seq in sequences:
                    if pos < len(seq):
                        tools_at_pos[seq[pos]] += 1
                if not tools_at_pos:
                    break
                most_common, count = tools_at_pos.most_common(1)[0]
                if count >= len(sequences) * 0.5:  # appears in >=50% of sequences
                    pattern.append(most_common)
                else:
                    break

            if not pattern:
                continue

            # Calculate stats
            total_uses = sum(p.get("uses", 0) for p in programs)
            total_successes = sum(p.get("successes", 0) for p in programs)
            avg_sr = total_successes / max(1, total_uses)

            meta = MetaPattern(
                pattern_id=f"mp_{category}_{int(time.time())}",
                category=category,
                tool_sequence=pattern,
                source_count=len(programs),
                avg_success_rate=round(avg_sr, 2),
            )
            patterns.append(meta)

        # Save patterns
        for p in patterns:
            self._save_pattern(p)

        return patterns

    def load_patterns(self) -> list[MetaPattern]:
        """Load all saved meta-patterns."""
        patterns = []
        if not os.path.isdir(self.data_dir):
            return patterns
        for fname in sorted(os.listdir(self.data_dir)):
            if not fname.endswith(".json"):
                continue
            try:
                with open(os.path.join(self.data_dir, fname), "r", encoding="utf-8") as f:
                    data = json.loads(f.read())
                patterns.append(MetaPattern.from_dict(data))
            except Exception:
                pass
        return patterns

    def match_pattern(self, task_type: str) -> Optional[MetaPattern]:
        """Find the best matching meta-pattern for a task type."""
        category = _TASK_CATEGORIES.get(task_type, "general")
        patterns = self.load_patterns()
        # Exact category match
        for p in patterns:
            if p.category == category:
                return p
        # Fallback to general
        for p in patterns:
            if p.category == "general":
                return p
        return None

    def get_hint_for_task(self, task_type: str) -> str:
        """Get a formatted hint string from the best matching meta-pattern."""
        pattern = self.match_pattern(task_type)
        if pattern is None:
            return ""
        program = pattern.to_program(task_type)
        return format_program_as_hint(program)

    def _save_pattern(self, pattern: MetaPattern) -> None:
        path = os.path.join(self.data_dir, f"{pattern.pattern_id}.json")
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps(pattern.to_dict(), ensure_ascii=False, indent=2))
        except Exception:
            pass


# Singleton
_miner: MetaPatternMiner | None = None


def get_meta_pattern_miner() -> MetaPatternMiner:
    global _miner
    if _miner is None:
        _miner = MetaPatternMiner()
    return _miner
