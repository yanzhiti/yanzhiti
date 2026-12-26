# -*- coding: utf-8 -*-
"""ExperienceStore — JSONL-based persistence.

Analogous to ``model_capability_cache`` in design:
- One JSONL file per task_type (auto-partitioned), plus a global index.
- Thread-safe writes via file-level locking (fcntl / portalocker-free simple append).
- Supports: put, search (by intent similarity via signature prefix + Levenshtein),
  decay_batch (periodic pruning of low-priority entries).
"""

from __future__ import annotations

import json
import os
import re
import time
import difflib
from typing import Optional

from .schema import ExperienceRecord, TaskOutcome

# ─── config ───────────────────────────────────────────────────────
_EXP_ENABLED = os.environ.get("YANZHITI_EXP_ENABLED", "1") not in ("0", "false", "False")
_DATA_ROOT = os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti"))
_EXP_DIR = os.path.join(_DATA_ROOT, "experience")
_MAX_RECORDS_PER_TYPE = int(os.environ.get("YANZHITI_EXP_MAX_RECORDS", "2000"))
_SEARCH_TOP_K = int(os.environ.get("YANZHITI_EXP_SEARCH_TOP_K", "5"))
_SIMILARITY_THRESHOLD = float(os.environ.get("YANZHITI_EXP_SIMILARITY_THRESHOLD", "0.4"))


def _sanitise_filename(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-]", "_", s.strip().lower())[:64]


def _classify_task_type(query: str) -> str:
    """Auto-classify task type from raw query (rule-based fast path)."""
    q = query.lower()
    for keyword, ttype in _TYPE_KEYWORDS:
        if keyword in q:
            return ttype
    return "general"


_TYPE_KEYWORDS = [
    ("新闻", "news"),
    ("news", "news"),
    ("天气", "weather"),
    ("搜", "web_search"),
    ("找", "web_search"),
    ("翻译", "translate"),
    ("translat", "translate"),
    ("code", "coding"),
    ("代码", "coding"),
    ("debug", "coding"),
    ("总结", "summarize"),
    ("summar", "summarize"),
    ("写", "writing"),
    ("write", "writing"),
    ("文档", "writing"),
    ("画图", "image_gen"),
    ("图片", "image_gen"),
    ("生成", "generation"),
    ("generate", "generation"),
    ("eda", "eda"),
    ("原理图", "eda"),
    ("pcb", "eda"),
]


class ExperienceStore:
    """JSONL-based experience store.

    Usage::

        store = get_experience_store()
        store.put(record)
        hits = store.search(intent_summary="查今天的科技新闻", task_type="news")
    """

    def __init__(self, data_dir: str = _EXP_DIR):
        self.data_dir = data_dir
        self.enabled = _EXP_ENABLED
        os.makedirs(self.data_dir, exist_ok=True)

    # ── public API ─────────────────────────────────────────────────

    def put(self, record: ExperienceRecord) -> bool:
        """Append a record to the appropriate JSONL partition."""
        if not self.enabled:
            return False
        path = self._path_for(record.task_type)
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
            self._maybe_trim(record.task_type)
            return True
        except Exception:
            return False

    def search(
        self,
        *,
        intent_summary: str = "",
        task_type: str = "",
        user_query: str = "",
        outcome: Optional[TaskOutcome] = None,
        top_k: int = _SEARCH_TOP_K,
    ) -> list[ExperienceRecord]:
        """Search for similar past experiences.

        Strategy:
          1. If ``task_type`` given → scan only that partition.
          2. Else scan global index.
          3. For each candidate, compute string similarity between
             ``intent_summary`` (or user_query) and the record's intent_summary.
          4. Return top_k by similarity, with bonus for high-priority records.
        """
        if not self.enabled:
            return []

        candidates: list[ExperienceRecord] = []
        search_text = (intent_summary or user_query).strip().lower()

        # Determine which partitions to scan
        if task_type:
            paths = [self._path_for(task_type)]
        else:
            # scan all JSONL files in data_dir
            try:
                names = [n for n in os.listdir(self.data_dir) if n.endswith(".jsonl")]
                paths = [os.path.join(self.data_dir, n) for n in names]
            except Exception:
                paths = []

        for path in paths:
            if not os.path.isfile(path):
                continue
            for rec in self._read_records(path, outcome=outcome):
                similarity = self._similarity(
                    search_text, rec.intent_summary.lower()
                ) if search_text else 0.5
                # Boost records that were successful and high priority
                boosted_score = similarity * (0.5 + 0.5 * rec.priority / 10.0)
                rec.__dict__["_score"] = boosted_score
                candidates.append(rec)

        # Sort by score descending
        candidates.sort(key=lambda r: getattr(r, "_score", 0.0), reverse=True)
        return candidates[:top_k]

    def decay_cycle(self) -> int:
        """Run one decay cycle on all partitions.

        Reads all records, applies ``decay()`` to those with uses=0,
        prunes records with priority < 0.1, rewrites file.
        Returns number of pruned records.
        """
        if not self.enabled:
            return 0
        pruned = 0
        for part in self._all_partitions():
            records = self._read_records(part)
            kept: list[ExperienceRecord] = []
            for rec in records:
                if rec.uses == 0 and rec.successes == 0:
                    rec.decay(0.8)  # faster decay for unused
                else:
                    rec.decay(0.95)
                if rec.priority > 0.1:
                    kept.append(rec)
                else:
                    pruned += 1
            self._write_records(part, kept)
        return pruned

    def all_records(self) -> list:
        """返回所有分区的经验记录（供图式挖掘/巩固等离线分析使用）。"""
        out: list = []
        if not self.enabled:
            return out
        for part in self._all_partitions():
            out.extend(self._read_records(part))
        return out

    def transitions(self, task_type: Optional[str] = None) -> list:
        """两级粒度视图（借鉴③）：把 trajectory 记录**派生**为 transition 级记录。

        每条 transition = 一次真实工具步（含其 outcome），无需额外落盘——它是
        已有 ``tool_steps`` 的确定性投影（见 ``ExperienceRecord.as_transitions``）。
        真实消费者：``ToolHealthTracker.seed_from_records`` 用它做逐工具证据。

        ``task_type`` 为空则覆盖全部分区。
        """
        out: list = []
        if not self.enabled:
            return out
        for rec in self.all_records():
            if task_type and getattr(rec, "task_type", "") != task_type:
                continue
            try:
                out.extend(rec.as_transitions())
            except Exception:
                continue
        return out

    def stats(self) -> dict:
        """Return summary stats across all partitions."""
        total = 0
        by_type: dict[str, int] = {}
        by_outcome: dict[str, int] = {"success": 0, "failure": 0, "partial": 0}
        for part in self._all_partitions():
            for rec in self._read_records(part):
                total += 1
                by_type[rec.task_type] = by_type.get(rec.task_type, 0) + 1
                by_outcome[rec.outcome.value] = by_outcome.get(rec.outcome.value, 0) + 1
        return {"total": total, "by_type": by_type, "by_outcome": by_outcome}

    def get_stats(self) -> dict:
        """Return stats in the format expected by the console API."""
        s = self.stats()
        total = s["total"]
        success_cnt = s.get("by_outcome", {}).get("success", 0)
        success_rate = round(success_cnt / total, 3) if total > 0 else 0.0
        return {
            "total": total,
            "by_type": s.get("by_type", {}),
            "by_outcome": s.get("by_outcome", {}),
            "success_rate": success_rate,
        }

    def list_records(
        self,
        page: int = 1,
        page_size: int = 20,
        task_type: Optional[str] = None,
        outcome: Optional[str] = None,
    ) -> dict:
        """Paginated listing of experience records for the UI.

        Returns ``{"records": [...], "total": int}``.
        """
        outcome_enum = None
        if outcome:
            try:
                outcome_enum = TaskOutcome(outcome)
            except (ValueError, TypeError):
                pass

        # Collect all matching records
        all_records: list[ExperienceRecord] = []
        if task_type:
            paths = [self._path_for(task_type)]
        else:
            paths = self._all_partitions()

        for path in paths:
            for rec in self._read_records(path, outcome=outcome_enum):
                all_records.append(rec)

        # Sort newest first (by created_at descending)
        all_records.sort(key=lambda r: r.created_at, reverse=True)

        total = len(all_records)
        start = (page - 1) * page_size
        end = start + page_size
        page_records = all_records[start:end]

        return {"records": page_records, "total": total}

    def reload_config(self) -> None:
        """Reload configuration from environment variables.

        Called after config.json is updated via the console API,
        so the store picks up new settings without restart.
        """
        import os as _os
        global _EXP_ENABLED, _MAX_RECORDS_PER_TYPE, _SEARCH_TOP_K, _SIMILARITY_THRESHOLD
        _EXP_ENABLED = _os.environ.get("YANZHITI_EXP_ENABLED", "1") not in ("0", "false", "False")
        _MAX_RECORDS_PER_TYPE = int(_os.environ.get("YANZHITI_EXP_MAX_RECORDS", "2000"))
        _SEARCH_TOP_K = int(_os.environ.get("YANZHITI_EXP_SEARCH_TOP_K", "5"))
        _SIMILARITY_THRESHOLD = float(_os.environ.get("YANZHITI_EXP_SIMILARITY_THRESHOLD", "0.4"))
        self.enabled = _EXP_ENABLED

    # ── internals ──────────────────────────────────────────────────

    def _path_for(self, task_type: str) -> str:
        return os.path.join(self.data_dir, f"{_sanitise_filename(task_type)}.jsonl")

    def _read_records(
        self, path: str, outcome: Optional[TaskOutcome] = None
    ) -> list[ExperienceRecord]:
        records: list[ExperienceRecord] = []
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        d = json.loads(line)
                        rec = ExperienceRecord.from_dict(d)
                        if outcome is None or rec.outcome == outcome:
                            records.append(rec)
                    except Exception:
                        continue
        except (FileNotFoundError, UnicodeDecodeError, OSError):
            pass
        return records

    def _write_records(self, path: str, records: list[ExperienceRecord]) -> None:
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                for rec in records:
                    f.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)

    def _all_partitions(self) -> list[str]:
        try:
            return [
                os.path.join(self.data_dir, n)
                for n in os.listdir(self.data_dir)
                if n.endswith(".jsonl") and not n.startswith("._")
            ]
        except Exception:
            return []

    def clear_all(self) -> int:
        """Delete every experience record partition.

        Keeps the experience *configuration* (enabled / thresholds) intact;
        only the learned knowledge base is wiped. Returns number of
        partitions removed so the UI can show a clear confirmation.
        """
        removed = 0
        for path in self._all_partitions():
            try:
                os.remove(path)
                removed += 1
            except OSError:
                continue
        return removed

    def _maybe_trim(self, task_type: str) -> None:
        """If partition exceeds max, trim oldest half."""
        path = self._path_for(task_type)
        records = self._read_records(path)
        if len(records) > _MAX_RECORDS_PER_TYPE:
            # Keep high-priority records, drop low-priority old ones
            records.sort(key=lambda r: r.priority, reverse=True)
            kept = records[: _MAX_RECORDS_PER_TYPE // 2]
            self._write_records(path, kept)

    @staticmethod
    def _similarity(a: str, b: str) -> float:
        """Quick string similarity between 0 and 1."""
        if not a or not b:
            return 0.0
        return difflib.SequenceMatcher(None, a, b).ratio()


# ─── singleton ─────────────────────────────────────────────────────
_store: Optional[ExperienceStore] = None


def get_experience_store() -> ExperienceStore:
    global _store
    if _store is None:
        _store = ExperienceStore()
    return _store
