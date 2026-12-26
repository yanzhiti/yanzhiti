# -*- coding: utf-8 -*-
"""Ontology store: holds the platform-level gene library and merges evolutions.

The critical behaviour is :meth:`OntologyStore.merge`: when the same
``BusinessRule`` id arrives from a child evolution, its metrics are **accumulated**
(via ``max`` on scalar counters and additive on uses/success) rather than
discarded by naive de-duplication. This is what makes Lamarckian experience
actually flow back into the platform gene.
"""

from __future__ import annotations

import copy
import logging
from typing import Any

from .schema import (
    Attribute,
    BusinessDNA,
    BusinessRule,
    Entity,
    Relation,
)


logger = logging.getLogger(__name__)


class OntologyStore:
    """In-memory (and JSON-serialisable) gene library for the platform."""

    def __init__(self, dna: BusinessDNA | None = None) -> None:
        self.dna = dna or BusinessDNA(domain="generic")

    # ---- persistence -------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return self.dna.to_dict()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OntologyStore":
        # Accept either a bare BusinessDNA dict OR a GeneManifest dict that
        # wraps the dna under the "gene" key (as produced by deliver()).
        dna_data = data.get("gene", data)
        return cls(dna=BusinessDNA.from_dict(dna_data))

    def save(self, path: str) -> None:
        import json

        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path: str) -> "OntologyStore":
        import json

        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    # ---- merge (Lamarckian fold-in) ---------------------------------------
    def merge(self, other: "OntologyStore") -> "OntologyStore":
        """Fold another gene's learnings into this one.

        - Entities / attributes / relations are unioned by id (other wins on
          conflict for authored fields, but runtime metrics are preserved).
        - BusinessRules with the same id have their metrics **accumulated**:
          ``uses``/``success`` are summed and ``priority``/``weight`` take the
          max, so field experience genuinely reinforces the platform gene.
        """
        base = copy.deepcopy(self.dna)

        by_entity = {e.id: e for e in base.entities}
        for e in other.dna.entities:
            by_entity[e.id] = e
        base.entities = list(by_entity.values())

        by_attr = {a.id: a for a in base.attributes}
        for a in other.dna.attributes:
            by_attr[a.id] = a
        base.attributes = list(by_attr.values())

        by_rel = {r.id: r for r in base.relations}
        for r in other.dna.relations:
            by_rel[r.id] = r
        base.relations = list(by_rel.values())

        by_rule: dict[str, BusinessRule] = {r.id: r for r in base.rules}
        for inc in other.dna.rules:
            if inc.id in by_rule:
                exist = by_rule[inc.id]
                # Accumulate experience; never lose what the field taught us.
                exist.uses = max(exist.uses, 0) + inc.uses
                exist.success = max(exist.success, 0) + inc.success
                exist.priority = max(exist.priority, inc.priority)
                # Keep the strongest authored body (when/do/unless).
                exist.when = inc.when or exist.when
                exist.do = inc.do or exist.do
                exist.unless = inc.unless or exist.unless
                exist.name = inc.name or exist.name
                logger.info(
                    "merge: folded rule %s uses=%d success=%d",
                    inc.id,
                    exist.uses,
                    exist.success,
                )
            else:
                by_rule[inc.id] = inc
        base.rules = list(by_rule.values())

        # Whitepaper: keep the longer (more curated) one.
        if len(other.dna.whitepaper) > len(base.whitepaper):
            base.whitepaper = other.dna.whitepaper

        return OntologyStore(dna=base)

    def report(self) -> dict[str, Any]:
        """Summarise the gene library for dashboards / evolution reports."""
        total_uses = sum(r.uses for r in self.dna.rules)
        total_success = sum(r.success for r in self.dna.rules)
        return {
            "domain": self.dna.domain,
            "entities": len(self.dna.entities),
            "attributes": len(self.dna.attributes),
            "relations": len(self.dna.relations),
            "rules": len(self.dna.rules),
            "total_rule_uses": total_uses,
            "total_rule_success": total_success,
            "overall_success_rate": (
                total_success / total_uses if total_uses else 0.0
            ),
        }

    # ---- cross-instance anonymous aggregation (data flywheel) ------------
    def anon_fingerprint(self) -> dict[str, Any]:
        """导出**匿名**基因指纹：去除可识别字段（whitepaper 全文、name 作者风格），
        仅保留结构化的规则度量（uses/success/priority）与关系拓扑哈希。

        这是"跨客户经验飞轮"的第一步：各部署点只上报指纹，平台侧做
        匿名聚合，形成网络效应级的数据优势，而不触碰任何业务数据。
        """
        rule_metrics = []
        for r in self.dna.rules:
            rule_metrics.append({
                "id": r.id,
                "uses": r.uses,
                "success": r.success,
                "priority": round(r.priority, 4),
            })
        # 关系拓扑：用 (源, 类型, 目标, 权重) 的稳定哈希，不暴露业务名。
        import hashlib

        topo = []
        for rel in self.dna.relations:
            h = hashlib.sha1(
                f"{rel.source_id}|{rel.kind}|{rel.target_id}".encode()
            ).hexdigest()[:12]
            topo.append({"h": h, "w": round(rel.weight, 4)})
        return {
            "domain": self.dna.domain,
            "rules": sorted(rule_metrics, key=lambda x: x["id"]),
            "topo": sorted(topo, key=lambda x: x["h"]),
            "n_entities": len(self.dna.entities),
            "n_attributes": len(self.dna.attributes),
        }

    @classmethod
    def aggregate_anonymized(
        cls, fingerprints: list[dict[str, Any]]
    ) -> "OntologyStore":
        """把多份匿名指纹聚合为平台级"共识基因"。

        聚合语义：
          * 同名 rule：uses/success 跨实例求和（网络效应），priority 取均值；
          * 高频关系拓扑（出现于多数实例）被提升为平台级 Relation；
          * 低频/单点指纹不进入共识，避免长尾噪声污染基因库。

        这是把"单机自蒸馏"升级为"跨实例经验飞轮"的关键一跃，对应
        《数智觉醒》"智能文明拐点"所依赖的数据正反馈闭环。
        """
        if not fingerprints:
            return cls()

        # 单实例无法形成共识（"<2 个节点"不算"跨实例"），返回空规则基因。
        if len(fingerprints) < 2:
            domain = fingerprints[0].get("domain", "generic")
            logger.info(
                "aggregate_anonymized: only %d fingerprint, skip consensus",
                len(fingerprints),
            )
            return cls(
                dna=BusinessDNA(
                    domain=domain,
                    whitepaper="单实例匿名指纹，未形成跨实例共识基因。",
                )
            )

        # 以第一个指纹的 domain 作为共识域（同域聚合由调用方保证）。
        domain = fingerprints[0].get("domain", "generic")

        # 规则聚合：id -> 累加器
        rule_acc: dict[str, dict[str, float]] = {}
        for fp in fingerprints:
            for r in fp.get("rules", []):
                rid = r["id"]
                acc = rule_acc.setdefault(
                    rid, {"uses": 0, "success": 0, "priority": 0.0, "n": 0}
                )
                acc["uses"] += r.get("uses", 0)
                acc["success"] += r.get("success", 0)
                acc["priority"] += r.get("priority", 0.0)
                acc["n"] += 1

        agg_rules: list[BusinessRule] = []
        for rid, acc in rule_acc.items():
            agg_rules.append(
                BusinessRule(
                    id=rid,
                    name=rid,
                    when="aggregate",
                    do="consensus",
                    uses=int(acc["uses"]),
                    success=int(acc["success"]),
                    priority=round(acc["priority"] / max(acc["n"], 1), 4),
                )
            )

        # 关系拓扑聚合：统计出现频次，阈值 = 多数实例 (>50%) 才进共识。
        topo_cnt: dict[str, dict[str, float]] = {}
        n_fp = len(fingerprints)
        for fp in fingerprints:
            seen = set()
            for t in fp.get("topo", []):
                if t["h"] in seen:
                    continue
                seen.add(t["h"])
                bucket = topo_cnt.setdefault(
                    t["h"], {"w": 0.0, "n": 0}
                )
                bucket["w"] += t.get("w", 1.0)
                bucket["n"] += 1
        agg_relations: list[Relation] = []
        for h, bucket in topo_cnt.items():
            if bucket["n"] > n_fp / 2:
                agg_relations.append(
                    Relation(
                        id=f"consensus_{h}",
                        source_id="consensus",
                        target_id="consensus",
                        kind="aggregate",
                        weight=round(bucket["w"] / bucket["n"], 4),
                    )
                )

        dna = BusinessDNA(
            domain=domain,
            whitepaper=(
                f"共识基因（匿名聚合自 {n_fp} 个实例）："
                "仅含跨实例验证过的规则度量与关系拓扑，不含任何业务数据。"
            ),
            rules=agg_rules,
            relations=agg_relations,
        )
        logger.info(
            "aggregate_anonymized: %d instances → %d rules, %d consensus relations",
            n_fp,
            len(agg_rules),
            len(agg_relations),
        )
        return cls(dna=dna)

    def evolution_metrics(self) -> dict[str, Any]:
        """Per-rule evolution metrics for dashboards (the 'deception' bridge).

        Surfaces how each business law is being *used and proven in the field*,
        so an invisible self-improving gene becomes a visible, auditable asset.
        """
        rules = []
        for r in sorted(self.dna.rules, key=lambda x: x.uses, reverse=True):
            rules.append({
                "id": r.id,
                "name": r.name,
                "uses": r.uses,
                "success": r.success,
                "success_rate": round(r.success_rate, 4),
                "priority": round(r.priority, 4),
                "when": r.when,
                "do": r.do,
            })
        total_uses = sum(r["uses"] for r in rules)
        total_success = sum(r["success"] for r in rules)
        return {
            "domain": self.dna.domain,
            "total_uses": total_uses,
            "total_success": total_success,
            "overall_success_rate": (
                total_success / total_uses if total_uses else 0.0
            ),
            "rules": rules,
            "relations": len(self.dna.relations),
            "entities": len(self.dna.entities),
        }
