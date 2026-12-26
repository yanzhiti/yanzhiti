# -*- coding: utf-8 -*-
"""Gene-as-a-Service (GaaS): subscription billing + evolution buyback.

Implements the *dematerialization* (own -> use) and *democratization*
(low entry barrier) commercial levers from the six-D framework:

  * Customers subscribe to a gene package instead of buying the platform.
  * Usage is metered by rule ``uses``/``success`` and relation traversals.
  * Field evolution is bought back via ``ingest_evolution`` and folded into
    the platform gene, so the more customers use it, the smarter the gene gets.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .incubate import incubate, deliver
from .runtime import GeneRuntime
from .schema import BusinessDNA, GeneManifest
from .store import OntologyStore


logger = logging.getLogger(__name__)


@dataclass
class Subscription:
    """A customer's subscription to a gene package."""

    tenant: str
    domain: str
    package_dir: str
    plan: str = "standard"  # free | standard | enterprise
    created_at: float = field(default_factory=time.time)
    # accumulated usage meters
    metered_uses: int = 0
    metered_success: int = 0
    metered_traversals: int = 0

    PRICE_PER_1K = {"free": 0.0, "standard": 9.0, "enterprise": 49.0}

    def bill(self) -> float:
        """Compute the current cycle charge from meters."""
        per_call = self.PRICE_PER_1K.get(self.plan, 0.0)
        return round((self.metered_uses / 1000.0) * per_call, 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant": self.tenant,
            "domain": self.domain,
            "package_dir": self.package_dir,
            "plan": self.plan,
            "created_at": self.created_at,
            "metered_uses": self.metered_uses,
            "metered_success": self.metered_success,
            "metered_traversals": self.metered_traversals,
            "current_bill": self.bill(),
        }


class GaaSService:
    """Manages subscriptions, metering, and evolution buyback."""

    def __init__(self, registry_path: str | None = None) -> None:
        self._subs: dict[str, Subscription] = {}
        self._registry_path = registry_path
        if registry_path and Path(registry_path).exists():
            try:
                data = json.loads(Path(registry_path).read_text(encoding="utf-8"))
                for item in data.get("subscriptions", []):
                    sub = Subscription(**{k: v for k, v in item.items()
                                         if k in Subscription.__dataclass_fields__})
                    self._subs[sub.tenant] = sub
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("GaaS: failed loading registry: %s", exc)

    # ---- subscribe (the "use not own" lever) -----------------------------
    def subscribe(
        self,
        tenant: str,
        domain: str,
        out: str,
        plan: str = "standard",
        dna: BusinessDNA | None = None,
    ) -> Subscription:
        """Incubate+deliver a package for ``tenant`` and record a subscription."""
        manifest = incubate(child=tenant, domain=domain, dna=dna)
        pkg_dir = str(deliver(manifest, out))
        sub = Subscription(
            tenant=tenant, domain=domain, package_dir=pkg_dir, plan=plan
        )
        self._subs[tenant] = sub
        self._persist()
        return sub

    # ---- metering ---------------------------------------------------------
    def meter(self, tenant: str, delta: dict[str, Any]) -> None:
        """Add usage meters from a child's evolution delta."""
        sub = self._subs.get(tenant)
        if sub is None:
            logger.warning("GaaS: unknown tenant %s", tenant)
            return
        sub.metered_uses += int(delta.get("uses", 0))
        sub.metered_success += int(delta.get("success", 0))
        sub.metered_traversals += int(delta.get("traversals", 0))

    # ---- buyback (Lamarckian fold-in) ------------------------------------
    def ingest_evolution(
        self,
        parent_gene_path: str,
        delta: dict[str, Any],
        out: str,
    ) -> OntologyStore:
        """Fold a child's evolved delta into the platform gene and re-deliver.

        Mirrors the platform's ``ingest_evolution`` CLI but operates on the
        persisted ``gene.json`` + ``evolved_delta.json`` pair. Returns the
        merged :class:`OntologyStore`.
        """
        store = OntologyStore.load(parent_gene_path)
        evolved_dna = _dna_from_delta(delta, store.dna.domain)
        evolved_store = OntologyStore(dna=evolved_dna)
        merged = store.merge(evolved_store)
        Path(out).mkdir(parents=True, exist_ok=True)
        merged.save(str(Path(out) / "gene.json"))
        (Path(out) / "evolved_delta.json").write_text(
            json.dumps(delta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._persist()
        return merged

    # ---- reporting --------------------------------------------------------
    def report(self) -> dict[str, Any]:
        return {
            "subscriptions": len(self._subs),
            "total_metered_uses": sum(s.metered_uses for s in self._subs.values()),
            "by_tenant": {
                t: s.to_dict() for t, s in self._subs.items()
            },
        }

    def _persist(self) -> None:
        if not self._registry_path:
            return
        Path(self._registry_path).parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "subscriptions": [s.to_dict() for s in self._subs.values()]
        }
        Path(self._registry_path).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def _dna_from_delta(delta: dict[str, Any], domain: str) -> BusinessDNA:
    """Reconstruct a minimal DNA carrying only the evolved rule metrics."""
    rules = [
        type("R", (), {
            "id": r["id"],
            "domain": domain,
            "uses": r.get("uses", 0),
            "success": r.get("success", 0),
            "priority": r.get("priority", 1.0),
            "when": "",
            "do": "",
            "unless": "",
            "name": r.get("id", ""),
        })()
        for r in delta.get("rules", [])
    ]
    # Map to real BusinessRule objects.
    from .schema import BusinessRule

    real_rules = [
        BusinessRule(
            id=r.id, name=r.name, when="", do="", unless="",
            priority=r.priority, uses=r.uses, success=r.success,
        )
        for r in rules
    ]
    return BusinessDNA(domain=domain, rules=real_rules)
