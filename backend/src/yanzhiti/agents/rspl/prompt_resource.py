# -*- coding: utf-8 -*-
"""RSPL Prompt resource - template variable substitution, versioning, A/B tests."""
from dataclasses import dataclass, field
from string import Template
from typing import Any, Dict, List, Optional

from .resource import ResourceEntity, ResourceType


@dataclass
class PromptVariant:
    """A prompt variant used for A/B testing."""

    name: str
    template: str
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PromptResource(ResourceEntity):
    """Prompt resource with template and variants support."""

    type: ResourceType = field(default=ResourceType.PROMPT, init=False)
    template: str = ""
    variants: List[PromptVariant] = field(default_factory=list)

    def __post_init__(self):
        if not self.template and self.state.get("template"):
            self.template = self.state["template"]
        self.state["template"] = self.template
        self.state["variants"] = [
            {"name": v.name, "template": v.template, "metadata": v.metadata}
            for v in self.variants
        ]

    def render(
        self, variables: Dict[str, Any], variant_name: Optional[str] = None,
    ) -> str:
        if variant_name:
            template_str = self._get_variant_template(variant_name)
        else:
            template_str = self.template
        tmpl = Template(template_str)
        return tmpl.safe_substitute(variables)

    def add_variant(
        self, name: str, template: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> PromptVariant:
        variant = PromptVariant(name=name, template=template, metadata=metadata or {})
        self.variants.append(variant)
        self.state["variants"] = [
            {"name": v.name, "template": v.template, "metadata": v.metadata}
            for v in self.variants
        ]
        return variant

    def get_variant(self, name: str) -> Optional[PromptVariant]:
        for v in self.variants:
            if v.name == name:
                return v
        return None

    def list_variants(self) -> List[str]:
        return [v.name for v in self.variants]

    def _get_variant_template(self, name: str) -> str:
        variant = self.get_variant(name)
        if variant is None:
            raise ValueError(f"变体不存在: {name}")
        return variant.template
