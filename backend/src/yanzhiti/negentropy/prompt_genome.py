# -*- coding: utf-8 -*-
"""第17轮 — Prompt 作为可变异基因 (Prompt as a mutable gene).

不调模型，也能让行为"进化":把 System Prompt 拆成若干**基因位 (locus)**,
每个位点是一段可被保留 / 强化 / 变异 / 淘汰的指令文本。系统用真实反馈
(工具成败、梦境验证) 驱动位点的达尔文式选择,成功的片段被强化并拉马克式
回流入 T4 基因层 (:mod:`.cross_line_gene`),失败的片段被变异或降权。

这是"只增不破"哲学在指令层面的落地:我们不改变模型权重,只改变 *喂给模型
的指令*——相当于在硅基生命的"基因组"上做可遗传的编辑,而不动大脑本身。
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import NegentropyConfig
from .store import utc_now_iso

logger = logging.getLogger(__name__)


@dataclass
class PromptGeneLocus:
    """One mutable gene locus — a self-contained prompt fragment.

    A locus is selected *into* the live prompt when its ``weight`` is high and
    *out* when it has been repeatedly condemned by failure. Evolution is
    Lamarckian: a locus that demonstrably improves outcomes is folded back into
    the inherited gene layer (T4).
    """

    locus_id: str
    text: str
    #: Times this locus was active during a success vs a failure.
    success_count: int = 0
    fail_count: int = 0
    #: Selection weight; higher ⇒ more likely to be injected into the prompt.
    weight: float = 1.0
    generation: int = 0
    #: Free-form tags (e.g. "tool:api", "domain:eda") for subset selection.
    tags: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now_iso)
    last_active_at: str = field(default_factory=utc_now_iso)

    @property
    def trials(self) -> int:
        return self.success_count + self.fail_count

    @property
    def success_rate(self) -> float:
        if self.trials == 0:
            return 0.5  # maximally uncertain before evidence
        return self.success_count / self.trials

    def to_dict(self) -> dict[str, Any]:
        return {
            "locus_id": self.locus_id,
            "text": self.text,
            "success_count": self.success_count,
            "fail_count": self.fail_count,
            "weight": round(self.weight, 4),
            "generation": self.generation,
            "tags": list(self.tags),
            "success_rate": round(self.success_rate, 4),
            "created_at": self.created_at,
            "last_active_at": self.last_active_at,
        }


class PromptGenomeLedger:
    """The mutable genome of the agent's instruction set (第17轮).

    Pure-stdlib, no model call. ``evolve`` applies selection pressure;
    ``suggest_prompt`` returns the surviving fragments to splice into the live
    System Prompt; ``to_gene_delta`` exports proven loci for Lamarckian
    inheritance into the gene layer.

    Args:
        cfg: negentropy config (``gene_feedback`` gates T4 fold-in).
        loci: optional seed loci (e.g. from an inherited gene package).
    """

    def __init__(
        self,
        cfg: NegentropyConfig,
        loci: Optional[list[PromptGeneLocus]] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self._cfg = cfg
        self._loci: dict[str, PromptGeneLocus] = {}
        for loc in loci or []:
            self._loci[loc.locus_id] = loc
        self._rng = rng or random.Random(getattr(cfg, "seed", 0) or 0)

    # ── selection pressure (达尔文式进化) ──────────────────────────────
    def evolve(self, locus_id: str, success: bool, tags: Optional[list[str]] = None) -> None:
        """Apply one round of selection pressure to a locus.

        Success reinforces the locus (weight up, counters a prior failure);
        failure condemns it (weight down, and when thoroughly discredited a
        new generation is spawned via a cheap, model-free mutation).
        """
        loc = self._loci.get(locus_id)
        if loc is None:
            loc = PromptGeneLocus(locus_id=locus_id, text=locus_id, tags=list(tags or []))
            self._loci[locus_id] = loc
        if tags:
            for t in tags:
                if t not in loc.tags:
                    loc.tags.append(t)
        if success:
            loc.success_count += 1
            loc.weight = min(2.0, loc.weight + 0.1)
        else:
            loc.fail_count += 1
            loc.weight = max(0.1, loc.weight - 0.15)
            # Thoroughly condemned → mutate to a fresh generation rather than
            # silently die, so the lineage can try a different wording.
            if loc.trials >= 3 and loc.success_rate < 0.34:
                loc.generation += 1
                loc.text = self._mutate(loc.text, loc.generation)
                # Reset evidence so the new generation earns its keep fairly.
                loc.success_count, loc.fail_count = 0, 0
                loc.weight = 0.6
        loc.last_active_at = utc_now_iso()

    @staticmethod
    def _mutate(text: str, generation: int) -> str:
        """Model-free mutation: append a generation-stamped caveat.

        Without touching model weights we still diversify the instruction pool
        so selection has variants to choose between. A real deployment may
        later substitute an LLM-rewritten variant here.
        """
        return f"{text} [gen-{generation}: reconsider when prior attempts failed]"

    # ── prompt assembly (把存活基因注入 live prompt) ───────────────────
    def suggest_prompt(
        self, tags: Optional[list[str]] = None, top_k: int = 8
    ) -> list[str]:
        """Return the surviving prompt fragments worth injecting.

        Fragments are ranked by ``weight * success_rate`` so proven, strong
        loci win. An optional tag filter selects a domain subset (e.g. only
        EDA-related loci for an EDA task).
        """
        cands = list(self._loci.values())
        if tags:
            wanted = set(tags)
            cands = [c for c in cands if wanted & set(c.tags)]
        cands.sort(key=lambda c: c.weight * c.success_rate, reverse=True)
        return [c.text for c in cands[:top_k] if c.weight * c.success_rate > 0.2]

    # ── Lamarckian inheritance (回流 T4 基因层) ────────────────────────
    def to_gene_delta(self) -> list[dict[str, Any]]:
        """Export proven loci as gene deltas for :class:`.cross_line_gene`.

        Only loci with enough evidence and a healthy success rate are worth
        heriting — noise stays out of the inherited genome.
        """
        deltas: list[dict[str, Any]] = []
        for loc in self._loci.values():
            if loc.trials < 3 or loc.success_rate < 0.7:
                continue
            deltas.append(
                {
                    "kind": "prompt_gene",
                    "payload": {
                        "locus_id": loc.locus_id,
                        "text": loc.text,
                        "tags": loc.tags,
                        "success_rate": round(loc.success_rate, 4),
                        "generation": loc.generation,
                    },
                    "confidence": round(loc.success_rate, 4),
                    "source": "prompt_genome.evolve",
                }
            )
        return deltas

    def inherit(self, gene_deltas: list[dict[str, Any]]) -> int:
        """Absorb inherited prompt-gene deltas (Lamarckian load at boot).

        Returns the number of loci absorbed. Inherited genes seed the genome so
        a fresh session starts from the species' accumulated wisdom, not tabula
        rasa.
        """
        count = 0
        for d in gene_deltas or []:
            if d.get("kind") != "prompt_gene":
                continue
            payload = d.get("payload", {})
            lid = payload.get("locus_id")
            if not lid:
                continue
            loc = self._loci.get(lid) or PromptGeneLocus(
                locus_id=lid, text=payload.get("text", lid)
            )
            loc.tags = list(payload.get("tags", loc.tags))
            loc.weight = max(loc.weight, float(d.get("confidence", 0.7)))
            self._loci[lid] = loc
            count += 1
        return count

    # ── introspection ─────────────────────────────────────────────────
    def summary(self) -> dict[str, Any]:
        if not self._loci:
            return {"loci": 0, "avg_success_rate": 0.5, "generations": 0}
        rates = [c.success_rate for c in self._loci.values()]
        gens = max((c.generation for c in self._loci.values()), default=0)
        return {
            "loci": len(self._loci),
            "avg_success_rate": round(sum(rates) / len(rates), 4),
            "generations": gens,
            "top": [
                c.to_dict()
                for c in sorted(
                    self._loci.values(),
                    key=lambda c: c.weight * c.success_rate,
                    reverse=True,
                )[:5]
            ],
        }

    def __contains__(self, locus_id: str) -> bool:
        return locus_id in self._loci

    def __len__(self) -> int:
        return len(self._loci)
