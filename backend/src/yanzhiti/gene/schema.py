# -*- coding: utf-8 -*-
"""Data models for the Digital Gene Engineering subsystem.

These dataclasses form the *BusinessDNA* composite: entities, attributes,
relations and executable business rules. They are deliberately dependency-free
(only stdlib) so that both the platform and the delivered ``gene_package`` can
share them without pulling in the full ``yanzhiti`` package.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Entity:
    """A first-class concept in the domain (e.g. "Net", "Component")."""

    id: str
    name: str
    description: str = ""
    # Free-form tags used by the democratization / discovery layer.
    tags: list[str] = field(default_factory=list)


@dataclass
class Attribute:
    """A property attached to an entity."""

    id: str
    entity_id: str
    name: str
    type: str = "string"  # string | int | float | bool | enum
    description: str = ""


@dataclass
class Relation:
    """A typed link between two entities, carrying a gravity weight."""

    id: str
    source_id: str
    target_id: str
    kind: str  # e.g. "depends_on", "produces", "controls"
    weight: float = 1.0
    description: str = ""


@dataclass
class BusinessRule:
    """An executable business law: when/do/unless.

    The runtime fires these via :meth:`GeneRuntime.fire`. Metrics (``uses``,
    ``success``, ``priority``) are accumulated across instances and folded back
    into the platform gene via Lamarckian ``ingest_evolution``.
    """

    id: str
    name: str
    when: str  # condition expression / predicate key
    do: str  # action key
    unless: str = ""  # optional guard
    priority: float = 1.0
    # ---- runtime-evolved metrics (not part of the authored constitution) ----
    uses: int = 0
    success: int = 0

    @property
    def success_rate(self) -> float:
        return (self.success / self.uses) if self.uses else 0.0


@dataclass
class BusinessDNA:
    """The composite "digital genome" of a domain application.

    Four layers (entities / attributes / relations / rules) make up the
    inheritable kernel. This is the unit that is *incubated* into a child
    application and *ingested* back after field evolution.
    """

    domain: str
    version: str = "1.0.0"
    entities: list[Entity] = field(default_factory=list)
    attributes: list[Attribute] = field(default_factory=list)
    relations: list[Relation] = field(default_factory=list)
    rules: list[BusinessRule] = field(default_factory=list)
    # Curated natural-language constitution (the "digital bill of rights").
    whitepaper: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "version": self.version,
            "whitepaper": self.whitepaper,
            "entities": [vars(e) for e in self.entities],
            "attributes": [vars(a) for a in self.attributes],
            "relations": [vars(r) for r in self.relations],
            "rules": [vars(r) for r in self.rules],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BusinessDNA":
        return cls(
            domain=data.get("domain", "generic"),
            version=data.get("version", "1.0.0"),
            whitepaper=data.get("whitepaper", ""),
            entities=[Entity(**e) for e in data.get("entities", [])],
            attributes=[Attribute(**a) for a in data.get("attributes", [])],
            relations=[Relation(**r) for r in data.get("relations", [])],
            rules=[BusinessRule(**r) for r in data.get("rules", [])],
        )


@dataclass
class GeneManifest:
    """The *innate kernel* delivered to a child application.

    Wraps a :class:`BusinessDNA` plus metadata needed by the recipient to load
    and enforce the constitution at startup.
    """

    child: str
    domain: str
    gene: BusinessDNA
    created_at: float = field(default_factory=time.time)
    gene_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> dict[str, Any]:
        return {
            "child": self.child,
            "domain": self.domain,
            "gene_id": self.gene_id,
            "created_at": self.created_at,
            "gene": self.gene.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GeneManifest":
        return cls(
            child=data.get("child", "unknown"),
            domain=data.get("domain", "generic"),
            gene=BusinessDNA.from_dict(data.get("gene", {})),
            created_at=data.get("created_at", time.time()),
            gene_id=data.get("gene_id", uuid.uuid4().hex[:12]),
        )
