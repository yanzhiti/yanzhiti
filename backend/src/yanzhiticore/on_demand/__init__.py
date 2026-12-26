# -*- coding: utf-8 -*-
"""按需供给架构 (On-Demand Supply)

S1: 代码按需加载 — module_lifecycle, optional_dep
S2: 数据按需供给 — few_shot_selector, smart_truncate, rag_reorder
S3: 上下文按需压缩 — adaptive_config
S4: 输出按需披露 — progressive_disclosure, quality_cost
S5: 缓存按需命中 — response_cache, prompt_cache_stats
"""
from .adaptive_config import AdaptiveContextConfig
from .few_shot_selector import FewShotSelector, FewShotExample
from .module_lifecycle import load_optional, evict_stale
from .optional_dep import requires
from .progressive_disclosure import ProgressiveDiscloser, DisclosureLevel
from .prompt_cache_stats import PromptCacheStats
from .quality_cost import QualityCostProfile, PROFILES
from .rag_reorder import reorder_by_relevance
from .response_cache import ResponseCache
from .smart_truncate import smart_truncate

__all__ = [
    "AdaptiveContextConfig",
    "DisclosureLevel",
    "FewShotExample",
    "FewShotSelector",
    "PROFILES",
    "ProgressiveDiscloser",
    "PromptCacheStats",
    "QualityCostProfile",
    "ResponseCache",
    "evict_stale",
    "load_optional",
    "reorder_by_relevance",
    "requires",
    "smart_truncate",
]