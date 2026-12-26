# -*- coding: utf-8 -*-
"""Knowledge-base import wizard (see docs/commercial-kit/09).

Turns raw chat exports / FAQ docs into structured QA entries on disk,
fully local: parse -> mask PII -> pair Q/A -> human review -> commit.
"""

from .pii import mask_pii
from .parsers import Segment, detect_type, parse_content
from .extractor import CandidateQA, extract_candidates
from .writer import commit_entries, pack_root

__all__ = [
    "mask_pii",
    "Segment",
    "detect_type",
    "parse_content",
    "CandidateQA",
    "extract_candidates",
    "commit_entries",
    "pack_root",
]
