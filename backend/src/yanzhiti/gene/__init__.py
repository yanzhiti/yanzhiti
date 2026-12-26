# -*- coding: utf-8 -*-
"""Digital Gene Engineering: incubate, deliver, evolve, and monetise genes.

Public surface:
  * ``incubate`` / ``deliver`` — hatch a self-contained gene package
  * ``OntologyStore`` / ``BusinessDNA`` — the gene data model & library
  * ``GeneRuntime`` — the executable engine embedded in child apps
  * ``GaaSService`` — subscription billing + Lamarckian evolution buyback
  * ``presets`` — domain skeletons for one-flag incubation
"""

from __future__ import annotations

from .gaas import GaaSService, Subscription
from .incubate import deliver, incubate, incubate_and_deliver
from .presets import build_preset, list_domains, presets_info
from .realtime import (
    GeneMetricsBroadcaster,
    GeneMetricsWebSocketServer,
    StdioGeneClient,
)
from .runtime import GeneRuntime, get_runtime, init_runtime
from .schema import (
    Attribute,
    BusinessDNA,
    BusinessRule,
    Entity,
    GeneManifest,
    Relation,
)
from .store import OntologyStore
from .federation import (
    GeneFederation,
    FederationScheduler,
    start_gene_federation,
    stop_gene_federation,
)

__all__ = [
    "BusinessDNA",
    "BusinessRule",
    "Entity",
    "Attribute",
    "Relation",
    "GeneManifest",
    "OntologyStore",
    "GeneFederation",
    "FederationScheduler",
    "start_gene_federation",
    "stop_gene_federation",
    "GeneRuntime",
    "get_runtime",
    "init_runtime",
    "GeneMetricsBroadcaster",
    "GeneMetricsWebSocketServer",
    "StdioGeneClient",
    "incubate",
    "deliver",
    "incubate_and_deliver",
    "GaaSService",
    "Subscription",
    "build_preset",
    "list_domains",
    "presets_info",
]
