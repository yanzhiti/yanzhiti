# -*- coding: utf-8 -*-
"""PlaybookDistiller — when a large model succeeds at a task that the small model
previously failed at, distill a reusable "playbook" (YAML card) that teaches the
small model how to do it next time.

Playbooks are stored per-skill, e.g.::

    skills/news-zh/playbooks/daily_news.yaml

The playbook is a simple YAML document containing:
  - intent / task_type
  - model_tier_required (should always be "small" — that's the point)
  - verified tool sequence with params
  - tools to avoid
  - failure lessons
  - stats (uses, successes, priority)

When the retriever finds a high-confidence playbook, it injects a more
actionable hint than raw experience records.
"""

from __future__ import annotations

import json
import os
from typing import Optional

from .schema import ExperienceRecord, TaskOutcome
from .store import get_experience_store, _classify_task_type

# PAW prompt-level: pseudo-program compiler
from .pseudo_program import (
    PseudoProgram,
    PseudoProgramCompiler,
    PseudoProgramStore,
    get_pseudo_program_store,
    format_program_as_hint,
)

# ``__file__`` is <repo>/src/yanzhiti/agents/experience/distiller.py.
# Walk up from the file until we find the directory that actually contains
# ``src/yanzhiti/agents/skills`` — robust against the package being imported
# from a different nesting depth (which previously produced a doubled path
# ``<repo>/src/yanzhiti/src/yanzhiti/agents/skills`` and wrote playbooks into
# a stray directory inside the source tree).
_PLAYBOOK_DIRNAME = "playbooks"


def _find_repo_root() -> str:
    """Locate the repo root that holds ``src/yanzhiti/agents/skills``.

    A polluted tree from an earlier bug can contain a *stray* copy of the
    skills path (``<repo>/src/yanzhiti/src/yanzhiti/agents/skills``) holding
    nothing but playbooks. We therefore require the candidate to look like a
    real skills directory — i.e. it must contain at least one actual skill
    folder, not just ``playbooks/`` subdirs.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    probe = here
    for _ in range(8):
        skills = os.path.join(probe, "src", "yanzhiti", "agents", "skills")
        if os.path.isdir(skills) and _looks_like_skills_dir(skills):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    # Fallback: four levels up from the file (best-effort).
    return os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(here)))
    )


def _looks_like_skills_dir(skills: str) -> bool:
    """True if ``skills`` contains a real skill (not only bare playbooks)."""
    try:
        for name in os.listdir(skills):
            entry = os.path.join(skills, name)
            if not os.path.isdir(entry) or name.startswith((".", "_")):
                continue
            # A real skill folder has something other than playbooks/ inside.
            inner = [
                x
                for x in os.listdir(entry)
                if not x.startswith(".")
            ]
            if any(x != _PLAYBOOK_DIRNAME for x in inner):
                return True
    except OSError:
        return False
    return False


_YANZHITI_ROOT = os.environ.get("YANZHITI_REPO_ROOT") or _find_repo_root()
_SKILLS_DIR = os.path.join(_YANZHITI_ROOT, "src", "yanzhiti", "agents", "skills")
_MIN_SUCCESS_FOR_PLAYBOOK = int(os.environ.get("YANZHITI_EXP_PLAYBOOK_MIN_SUCCESS", "2"))


class PlaybookDistiller:
    """Distil successful large-model runs into playbooks for small models.

    Also supports PAW prompt-level pseudo-program compilation: when a large
    model succeeds, its tool-call trajectory is compiled into a structured
    PseudoProgram (JSON with ordered instructions, param templates, etc.)
    that can be injected into the small model's system prompt.
    """

    def __init__(self):
        self._store = get_experience_store()
        self._skills_dir = _SKILLS_DIR
        self._pp_compiler = PseudoProgramCompiler()
        self._pp_store = get_pseudo_program_store()

    def maybe_distill(self, record: ExperienceRecord) -> Optional[str]:
        """If this record represents a successful run that merits a playbook,
        create/update one. Returns the playbook path or None.

        Accepts any model tier — small-model successes are equally valuable
        for playbook distillation since they represent proven tool paths."""
        if record.outcome != TaskOutcome.SUCCESS:
            return None
        if not record.successful_tool_sequence:
            return None
        if record.uses < _MIN_SUCCESS_FOR_PLAYBOOK:
            return None
        # 借鉴④ 防刷分闸：`maybe_distill` 不要求「有成功工具步」——因此一个
        # **声称成功、却被自身真实工具轨迹反驳**（所有观测步都失败）的记录，
        # 若不拦就会被固化成可注入的 playbook 提示（reward hacking）。
        # 注：编译路径 (maybe_compile_pseudo_program) 天然免疫此形态，因为它
        # 只编译**被观测到成功**的步骤（无成功步 → 无程序可编译）。
        try:
            from .schema import is_externally_corroborated

            if not is_externally_corroborated(record):
                return None
        except Exception:
            pass

        playbook_path = self._playbook_path(record.task_type, record.intent_summary)
        existing = self._read_playbook(playbook_path)

        if existing:
            # Update: bump uses/successes, refresh priority
            existing["uses"] = existing.get("uses", 0) + 1
            existing["successes"] = existing.get("successes", 0) + 1
            existing["priority"] = min(10.0, existing.get("priority", 1.0) + 0.5)
            # Merge new tool sequence if better (longer success chain)
            if len(record.successful_tool_sequence) >= len(
                existing.get("successful_tool_sequence", [])
            ):
                existing["successful_tool_sequence"] = record.successful_tool_sequence
                existing["key_params"] = record.key_params
        else:
            existing = {
                "task_type": record.task_type,
                "intent_summary": record.intent_summary[:128],
                "model_tier_required": "small",
                "successful_tool_sequence": record.successful_tool_sequence,
                "key_params": record.key_params,
                "avoid_tools": record.failed_tools,
                "workaround": record.workaround,
                "uses": 1,
                "successes": 1,
                "priority": 2.0,
                "created_from_record": record.id,
            }

        os.makedirs(os.path.dirname(playbook_path), exist_ok=True)
        with open(playbook_path, "w", encoding="utf-8") as f:
            f.write("# YanZhiTi Auto-Generated Playbook\n")
            f.write("# Do not edit by hand — this is regenerated from successful runs.\n")
            f.write(json.dumps(existing, ensure_ascii=False, indent=2))
        return playbook_path

    def load_playbook(
        self, task_type: str, intent_summary: str = ""
    ) -> Optional[dict]:
        """Load the best matching playbook for a task."""
        path = self._playbook_path(task_type, intent_summary)
        pb = self._read_playbook(path)
        if pb:
            return pb
        # Fallback: search all playbooks in the task_type directory
        skill_dir = self._skill_dir_for(task_type)
        if skill_dir and os.path.isdir(skill_dir):
            playbooks_dir = os.path.join(skill_dir, _PLAYBOOK_DIRNAME)
            if os.path.isdir(playbooks_dir):
                for fname in sorted(os.listdir(playbooks_dir)):
                    if fname.endswith((".yaml", ".json")):
                        pb = self._read_playbook(
                            os.path.join(playbooks_dir, fname)
                        )
                        if pb:
                            return pb
        return None

    # ── PAW pseudo-program compilation ────────────────────────────

    def maybe_compile_pseudo_program(
        self, record: ExperienceRecord
    ) -> Optional[str]:
        """Compile a successful run into a PseudoProgram.

        P1-2: Now attempts multi-trajectory aggregation first — if there
        are 2+ successful records for the same task_type, compiles an
        aggregated program. Falls back to single-record compilation.
        """
        # P1-2: Try aggregated compilation from existing records
        try:
            existing_records = self._store.search(
                intent_summary=record.intent_summary,
                task_type=record.task_type,
                top_k=10,
            )
            # Include the current record
            all_records = [record] + [
                r for r in existing_records
                if r.outcome == TaskOutcome.SUCCESS and r.id != record.id
            ]
            if len(all_records) >= 2:
                program = self._pp_compiler.compile_aggregated(
                    all_records, record.intent_summary
                )
                if program is not None:
                    return self._pp_store.save(program)
        except Exception:
            pass
        # Fallback: single-record compilation
        program = self._pp_compiler.compile(record)
        if program is None:
            return None
        path = self._pp_store.save(program)
        return path

    def load_pseudo_program(
        self, task_type: str, intent: str = ""
    ) -> Optional[PseudoProgram]:
        """Load the best matching pseudo-program for a task.

        This is the PAW prompt-level "load LoRA adapter" equivalent:
        instead of loading weights, we load a structured program and inject
        it into the small model's context.
        """
        return self._pp_store.load(task_type, intent)

    def get_pseudo_program_hint(
        self, task_type: str, intent: str = ""
    ) -> str:
        """Get a formatted hint string from the best matching pseudo-program.

        Returns empty string if no program found.
        """
        program = self.load_pseudo_program(task_type, intent)
        if program is None:
            return ""
        return format_program_as_hint(program)

    def list_pseudo_programs(self) -> list:
        """List all compiled pseudo-programs (for UI/debugging)."""
        return self._pp_store.list_all()

    # ── internal ───────────────────────────────────────────────────

    def _playbook_path(self, task_type: str, intent_summary: str) -> str:
        skill_dir = self._skill_dir_for(task_type) or os.path.join(
            self._skills_dir, task_type
        )
        playbooks_dir = os.path.join(skill_dir, _PLAYBOOK_DIRNAME)
        # Derive a stable filename from intent
        slug = (
            intent_summary.strip()
            .lower()
            .replace(" ", "_")
            .replace("/", "_")[:40]
        )
        if not slug:
            slug = task_type
        return os.path.join(playbooks_dir, f"{slug}.json")

    @staticmethod
    def _read_playbook(path: str) -> Optional[dict]:
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = f.read()
            # Skip leading comments
            lines = raw.split("\n")
            json_start = 0
            for i, line in enumerate(lines):
                if line.strip() and not line.strip().startswith("#"):
                    json_start = i
                    break
            return json.loads("\n".join(lines[json_start:]))
        except Exception:
            return None

    def _skill_dir_for(self, task_type: str) -> Optional[str]:
        """Map task_type → closest skill directory."""
        mapping = {
            "news": "news-zh",
            "web_search": "browser_cdp-zh",
            "coding": "code-generator",
            "writing": "doc-writer",
            "summarize": "summarizer",
        }
        name = mapping.get(task_type, task_type)
        path = os.path.join(self._skills_dir, name)
        return path if os.path.isdir(path) else None
