# -*- coding: utf-8 -*-
"""Pipeline Stage PRD Review Tool — validates schema, retries up to 3 times, then falls back to chat model."""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.pipeline_stage_prd")


# Expected fields for a PRD stage blocker payload.
PIPELINE_STAGE_PRD_SCHEMA: dict[str, Any] = {
    "name": str,
    "description": str,
    "owner": str,
    "version": int,
}


def validate_schema(blocker: dict[str, Any], schema: dict[str, Any]) -> bool:
    """Check that blocker contains all required fields with correct types."""
    for field, expected_type in schema.items():
        if field not in blocker:
            logger.warning("Missing field %s in PRD blocker", field)
            return False
        if not isinstance(blocker[field], expected_type):
            logger.warning("Field %s has wrong type (expected %s)", field, expected_type)
            return False
    return True


def call_pipeline_stage_prd(blocker: dict[str, Any]) -> dict[str, Any]:
    """Execute the actual PRD stage tool — placeholder for real implementation."""
    # In reality this would invoke the pipeline stage engine.
    result = {"status": "resolved", "details": f"PRD executed for {blocker['name']}"}
    return result


def retry_chat_model(result: dict[str, Any], blocker: dict[str, Any]) -> dict[str, Any]:
    """Fallback to chat model when tool fails — mirrors the candidate's pattern."""
    # Simulate a chat model call that enriches the result.
    enriched = {"status": "resolved", "details": f"Chat fallback for {blocker['name']}", "source": "chat_model"}
    return enriched


def pipeline_review(blocker: dict[str, Any]) -> dict[str, Any]:
    """Review a PRD stage blocker with schema validation and 3-attempt retry loop."""
    if not validate_schema(blocker, PIPELINE_STAGE_PRD_SCHEMA):
        raise ValueError("PRD blocker failed schema validation")

    for attempt in range(3):
        r = call_pipeline_stage_prd(blocker)
        logger.info("Attempt %d: status=%s", attempt + 1, r.get("status"))
        if r["status"] == "resolved":
            return r

    # All attempts exhausted; fall back to chat model.
    return retry_chat_model(r, blocker)


# Export the main function for router wiring.
__all__ = ["pipeline_review", "validate_schema", "call_pipeline_stage_prd", "retry_chat_model"]