# -*- coding: utf-8 -*-
"""DGM 式档案化多候选代码编辑档案（Darwin Gödel Machine 对齐）。

依据：Zhang et al., "Darwin Gödel Machine: Open-Ended Evolution of
Self-Improving Agents" (ICLR 2026, arXiv:2505.22954) 与 jennyzzt/dgm
`DGM_outer.py` / `utils/evo_utils.py`：

- **全留档案（keep_all）**：不仅保存采纳成功的版本，失败但能编译、
  保留编辑能力的分支同样入档，作为后续突破的「垫脚石」。论文消融显示
  只保留当前最优（DGM Greedy）在 SWE-bench 上比全留低 10.3 个百分点。
- **父代权重**：`w_i = sigmoid(10 * (score_i - 0.5)) / (1 + children_i)`，
  偏向高分且尚未被充分展开的血缘，**每个档案成员概率严格大于 0**，
  避免早熟收敛与单条血缘爬山。
- **外循环固定**：档案维护与父代采样是纯数据结构、不可被候选自改，
  与评测/裁判隔离（防 objective hacking / 奖励黑客）。
- **逐代持久化**：`dgm_archive.jsonl` 存全部候选，`dgm_metadata.jsonl`
  每代追加一行完整档案快照，支持进程重启续跑与谱系回溯。

纯数据模块，不执行任何代码变更，全部公共方法 no_raise。
"""
from __future__ import annotations

import json
import math
import random
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from .store import utc_now_iso

#: DGM 论文默认：sigmoid 陡度 λ 与中点 α0
DGM_LAMBDA = 10.0
DGM_ALPHA0 = 0.5


@dataclass
class DgmCandidate:
    """档案中的一个候选代码编辑节点。"""

    parent_id: str
    defect_id: str
    file: str
    generation: int = 0
    round: int = 0
    strategy: str = ""
    score: float = 0.0
    compiled: bool = False
    verifier_passed: bool = False
    machine_adopted: bool = False
    diff_patch: str = ""
    entry_id: str = ""
    children_count: int = 0
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DgmArchive:
    """全留档案 + 权重父代采样 + 逐代持久化。"""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "dgm_archive.jsonl"
        self.meta_path = self.data_dir / "dgm_metadata.jsonl"
        self._entries: list[dict[str, Any]] = self._load()

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        out: list[dict[str, Any]] = []
        try:
            for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                row = json.loads(line)
                if isinstance(row, dict) and row.get("id"):
                    out.append(row)
        except Exception:  # noqa: BLE001
            return []
        return out

    def _children_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for row in self._entries:
            pid = str(row.get("parent_id") or "")
            if pid:
                counts[pid] = counts.get(pid, 0) + 1
        return counts

    def _with_counts(self, rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
        counts = self._children_counts()
        out = []
        for row in rows:
            item = dict(row)
            item["children_count"] = int(counts.get(str(item.get("id") or ""), 0))
            out.append(item)
        return out

    def all_entries(self) -> list[dict[str, Any]]:
        return self._with_counts(self._entries)

    def entry(self, entry_id: str) -> Optional[dict[str, Any]]:
        for row in self._entries:
            if row.get("id") == entry_id:
                return self._with_counts([row])[0]
        return None

    def record(self, candidate: DgmCandidate | dict[str, Any]) -> str:
        """追加一个候选节点（含失败分支）；异常时返回空串。"""
        try:
            row = candidate.to_dict() if isinstance(candidate, DgmCandidate) else dict(candidate)
            if not row.get("id"):
                row["id"] = uuid.uuid4().hex[:12]
            if not row.get("ts"):
                row["ts"] = utc_now_iso()
            # children_count 统一表示「该节点已展开的子代数」，由 _with_counts()
            # 动态计算，不落盘静态值（避免历史行随后代增长而过期）。
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            self._entries.append(row)
            return str(row["id"])
        except Exception as exc:  # noqa: BLE001
            return ""

    @staticmethod
    def selection_weight(entry: dict[str, Any]) -> float:
        """DGM 父代权重：sigmoid(λ(α−α0)) · 1/(1+n_children)。"""
        try:
            score = float(entry.get("score", 0.0) or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        score = min(1.0, max(0.0, score))
        s = 1.0 / (1.0 + math.exp(-DGM_LAMBDA * (score - DGM_ALPHA0)))
        try:
            children = int(entry.get("children_count", 0) or 0)
        except (TypeError, ValueError):
            children = 0
        h = 1.0 / (1.0 + max(0, children))
        return s * h

    def sample_parents(
        self, k: int = 2, *, rng: Optional[random.Random] = None,
    ) -> list[dict[str, Any]]:
        """按 DGM 权重不重复采样 k 个父代；全员非零概率。

        空档案自动播种 `initial` 根节点（score=0.0，与论文一致），
        保证首轮也有可回溯的谱系起点。
        """
        r = rng or random
        entries = [dict(e) for e in self._entries]
        if not entries:
            entries = [{
                "id": "initial", "parent_id": "", "defect_id": "",
                "file": "", "score": 0.0, "children_count": 0,
                "compiled": True, "machine_adopted": False,
            }]
        counts = self._children_counts()
        for e in entries:
            e["children_count"] = int(counts.get(str(e.get("id") or ""), 0))
        k = max(1, int(k))
        picked: list[dict[str, Any]] = []
        pool = list(entries)
        while pool and len(picked) < k:
            weights = [max(1e-9, self.selection_weight(e)) for e in pool]
            chosen = r.choices(pool, weights=weights, k=1)[0]
            picked.append(dict(chosen))
            pool = [e for e in pool if e.get("id") != chosen.get("id")]
        return picked

    def record_generation(
        self,
        generation: int,
        round_num: int,
        candidate_ids: Iterable[str],
        *,
        adopted_ids: Iterable[str] = (),
    ) -> bool:
        """逐代追加 `dgm_metadata.jsonl`（与论文 dgm_metadata.jsonl 同职责）。"""
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            row = {
                "generation": int(generation),
                "round": int(round_num),
                "children": list(candidate_ids),
                "children_adopted": list(adopted_ids),
                "archive": [e.get("id") for e in self._entries],
                "ts": utc_now_iso(),
            }
            with self.meta_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            return True
        except Exception:  # noqa: BLE001
            return False

    def stats(self) -> dict[str, Any]:
        """档案统计（供 status.json / 自审观测消费）。"""
        entries = self._entries
        n = len(entries)
        if n == 0:
            return {
                "total": 0, "compiled": 0, "verifier_passed": 0,
                "machine_adopted": 0, "best_score": 0.0,
                "mean_children": 0.0, "generations": 0,
            }
        counts = self._children_counts()
        scores = [float(e.get("score", 0.0) or 0.0) for e in entries]
        generations = 0
        if self.meta_path.is_file():
            try:
                generations = sum(1 for l in self.meta_path.read_text(
                    encoding="utf-8", errors="replace").splitlines() if l.strip())
            except OSError:
                generations = 0
        return {
            "total": n,
            "compiled": sum(1 for e in entries if e.get("compiled")),
            "verifier_passed": sum(1 for e in entries if e.get("verifier_passed")),
            "machine_adopted": sum(1 for e in entries if e.get("machine_adopted")),
            "best_score": round(max(scores), 4),
            "mean_children": round(sum(counts.values()) / max(1, len(counts)), 3),
            "generations": generations,
        }
