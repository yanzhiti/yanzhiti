# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Natural Language 鈫?Skill Generator.

Uses LLM to automatically generate SkillDefinition from natural language
descriptions, with confidence scoring and iterative refinement.

Features:
- NL description 鈫?SkillDefinition auto-generation
- Confidence scoring and validation
- Iterative refinement through conversation
- Preview before committing
- Integration with SkillBuilder for immediate publish
"""

from __future__ import annotations

import json
import time
import uuid
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

from src.yanzhiti.industrial.skill_creator.builder import (
    SkillBuilder,
    SkillCategory,
    SkillDefinition,
    SkillParameter,
    SkillStatus,
)
from src.yanzhiti.industrial.skill_creator.llm_client import LLMClient, LLMMessage


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class GenerationStatus(StrEnum):
    """Skill generation status."""

    PENDING = "pending"
    GENERATING = "generating"
    PREVIEW = "preview"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    REFINING = "refining"
    FAILED = "failed"


class ConfidenceLevel(StrEnum):
    """Confidence level for generated skills."""

    HIGH = "high"        # >= 0.8
    MEDIUM = "medium"    # >= 0.5
    LOW = "low"          # < 0.5


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
class GeneratedSkillPreview(BaseModel):
    """Preview of a generated skill before committing."""

    preview_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    skill: SkillDefinition
    confidence: float = Field(ge=0.0, le=1.0, description="Confidence score 0-1")
    confidence_level: ConfidenceLevel = ConfidenceLevel.MEDIUM
    suggestions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    generated_code: str = ""
    generation_time_ms: float = 0.0
    llm_model: str = ""
    refinement_count: int = 0


class GenerationSession(BaseModel):
    """A generation session tracking the NL鈫扴kill conversation."""

    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    status: GenerationStatus = GenerationStatus.PENDING
    original_description: str = ""
    current_preview: GeneratedSkillPreview | None = None
    preview_history: list[GeneratedSkillPreview] = Field(default_factory=list)
    conversation: list[dict[str, str]] = Field(default_factory=list)
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)


# ---------------------------------------------------------------------------
# System Prompts
# ---------------------------------------------------------------------------
SKILL_GENERATION_SYSTEM_PROMPT = """You are an expert industrial AI skill designer.
Your task is to generate a complete SkillDefinition from a natural language description.

You must output a JSON object with the following structure:
{
  "name": "skill_name (snake_case)",
  "display_name": "Human Readable Name",
  "description": "Detailed description of what the skill does",
  "category": "one of: anomaly_detection, rag_query, edge_deployment, safety_check, "
              "protocol_read, protocol_write, workflow, data_processing, monitoring, control",
  "version": "1.0.0",
  "parameters": [
    {
      "name": "param_name",
      "display_name": "Parameter Display Name",
      "param_type": "string|integer|float|boolean|array|object",
      "required": true,
      "default_value": null,
      "description": "What this parameter does",
      "constraints": {}
    }
  ],
  "entry_point": "def execute(**kwargs):",
  "tags": ["tag1", "tag2"],
  "confidence": 0.85,
  "suggestions": ["Suggestion for improvement"],
  "warnings": ["Potential issue to watch for"]
}

Rules:
1. name must be snake_case, no spaces
2. category must be one of the valid categories listed above
3. Each parameter must have name, display_name, param_type, required, and description
4. constraints can include: min, max, enum (list of valid values), pattern (regex)
5. confidence should be 0.0-1.0 based on how well the description maps to a skill
6. Include at least 1 suggestion for improvement
7. If the description is ambiguous, add warnings and lower confidence
8. tags should include relevant industrial domain keywords
"""

REFINEMENT_SYSTEM_PROMPT = """You are an expert industrial AI skill designer
refining an existing skill definition based on user feedback.

You will receive:
1. The current skill definition (JSON)
2. The user's refinement request

Output the refined skill definition in the same JSON format, incorporating the user's feedback.
Adjust the confidence score based on how well the refinement addresses the feedback.
Add new suggestions if applicable, and remove warnings that have been addressed.
"""


# ---------------------------------------------------------------------------
# Skill Generator
# ---------------------------------------------------------------------------
class SkillGenerator:
    """Natural Language 鈫?Skill Definition generator using LLM.

    Provides a conversational interface for generating skills from natural
    language descriptions, with confidence scoring, preview, and iterative
    refinement.

    Usage::

        from src.yanzhiti.industrial.skill_creator.skill_generator import SkillGenerator
        from config.model_config import RAGConfig

        config = RAGConfig(llm_api_key="sk-...")
        generator = SkillGenerator(config)

        # Generate from description
        preview = generator.generate("Detect anomalies in vibration sensor data")

        # Refine with feedback
        refined = generator.refine(preview.preview_id, "Add a threshold parameter")

        # Accept and publish
        skill = generator.accept(preview.preview_id)
    """

    def __init__(
        self,
        rag_config: Any | None = None,
        llm_client: LLMClient | None = None,
        skill_builder: SkillBuilder | None = None,
    ) -> None:
        """Initialize SkillGenerator.

        Args:
            rag_config: RAGConfig for LLM settings (reused from RAG module).
            llm_client: Optional pre-configured LLMClient.
            skill_builder: Optional SkillBuilder for publishing skills.
        """
        self._llm = llm_client or LLMClient(rag_config)
        self._builder = skill_builder or SkillBuilder()
        self._sessions: dict[str, GenerationSession] = {}
        self._previews: dict[str, GeneratedSkillPreview] = {}
        logger.info("SkillGenerator initialized")

    # ------------------------------------------------------------------
    # Core Generation
    # ------------------------------------------------------------------
    def generate(
        self,
        description: str,
        context: str | None = None,
        category_hint: SkillCategory | None = None,
    ) -> GeneratedSkillPreview:
        """Generate a skill definition from a natural language description.

        Args:
            description: Natural language description of the desired skill.
            context: Optional additional context (e.g., existing system info).
            category_hint: Optional category hint to guide generation.

        Returns:
            GeneratedSkillPreview with the generated skill and confidence score.
        """
        start_time = time.time()
        session = GenerationSession(
            status=GenerationStatus.GENERATING,
            original_description=description,
        )
        self._sessions[session.session_id] = session

        # Build prompt
        user_content = f"Generate a skill for: {description}"
        if context:
            user_content += f"\n\nContext: {context}"
        if category_hint:
            user_content += f"\n\nCategory hint: {category_hint.value}"

        session.conversation.append({"role": "user", "content": user_content})

        try:
            # Call LLM
            result = self._llm.chat_json(
                messages=[
                    LLMMessage(role="system", content=SKILL_GENERATION_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=user_content),
                ],
                temperature=0.3,  # Lower temperature for more deterministic output
            )

            # Parse into SkillDefinition
            skill = self._parse_skill_result(result)
            confidence = result.get("confidence", 0.5)
            confidence_level = self._get_confidence_level(confidence)

            preview = GeneratedSkillPreview(
                skill=skill,
                confidence=confidence,
                confidence_level=confidence_level,
                suggestions=result.get("suggestions", []),
                warnings=result.get("warnings", []),
                generation_time_ms=(time.time() - start_time) * 1000,
                llm_model=self._llm.model,
            )

            # Generate code preview
            try:
                preview.generated_code = self._builder.generate_code(skill, {})
            except Exception as e:
                logger.warning(f"Code generation preview failed: {e}")
                preview.generated_code = f"# Code generation preview unavailable: {e}"

            session.current_preview = preview
            session.preview_history.append(preview)
            session.status = GenerationStatus.PREVIEW
            self._previews[preview.preview_id] = preview

            # Add assistant response to conversation
            session.conversation.append({
                "role": "assistant",
                "content": json.dumps(result, indent=2, ensure_ascii=False),
            })

            logger.info(
                f"Generated skill '{skill.name}' with confidence {confidence:.2f} "
                f"({preview.generation_time_ms:.0f}ms)"
            )

        except Exception as e:
            session.status = GenerationStatus.FAILED
            logger.error(f"Skill generation failed: {e}")
            raise

        finally:
            session.updated_at = time.time()

        return preview

    def refine(
        self,
        preview_id: str,
        feedback: str,
    ) -> GeneratedSkillPreview:
        """Refine a generated skill based on user feedback.

        Args:
            preview_id: ID of the preview to refine.
            feedback: User's refinement feedback.

        Returns:
            New GeneratedSkillPreview with the refined skill.
        """
        old_preview = self._previews.get(preview_id)
        if old_preview is None:
            raise ValueError(f"Preview not found: {preview_id}")

        # Find the session
        session = None
        for s in self._sessions.values():
            if s.current_preview and s.current_preview.preview_id == preview_id:
                session = s
                break
        if session is None:
            raise ValueError(f"No session found for preview: {preview_id}")

        session.status = GenerationStatus.REFINING

        # Build refinement prompt
        current_skill_json = old_preview.skill.model_dump_json(indent=2)
        user_content = (
            f"Current skill definition:\n```json\n{current_skill_json}\n```\n\n"
            f"User feedback: {feedback}"
        )
        session.conversation.append({"role": "user", "content": user_content})

        try:
            result = self._llm.chat_json(
                messages=[
                    LLMMessage(role="system", content=REFINEMENT_SYSTEM_PROMPT),
                    LLMMessage(role="user", content=user_content),
                ],
                temperature=0.3,
            )

            skill = self._parse_skill_result(result)
            confidence = result.get("confidence", old_preview.confidence)
            confidence_level = self._get_confidence_level(confidence)

            new_preview = GeneratedSkillPreview(
                skill=skill,
                confidence=confidence,
                confidence_level=confidence_level,
                suggestions=result.get("suggestions", []),
                warnings=result.get("warnings", []),
                generation_time_ms=0,
                llm_model=self._llm.model,
                refinement_count=old_preview.refinement_count + 1,
            )

            # Generate code preview
            try:
                new_preview.generated_code = self._builder.generate_code(skill, {})
            except Exception as e:
                logger.warning(f"Code generation preview failed: {e}")

            session.current_preview = new_preview
            session.preview_history.append(new_preview)
            session.status = GenerationStatus.PREVIEW
            self._previews[new_preview.preview_id] = new_preview

            session.conversation.append({
                "role": "assistant",
                "content": json.dumps(result, indent=2, ensure_ascii=False),
            })

            logger.info(f"Refined skill '{skill.name}' (iteration {new_preview.refinement_count})")

        except Exception as e:
            session.status = GenerationStatus.FAILED
            logger.error(f"Skill refinement failed: {e}")
            raise

        finally:
            session.updated_at = time.time()

        return new_preview

    def accept(self, preview_id: str) -> SkillDefinition:
        """Accept a preview and publish it as a skill.

        Args:
            preview_id: ID of the preview to accept.

        Returns:
            The published SkillDefinition.
        """
        preview = self._previews.get(preview_id)
        if preview is None:
            raise ValueError(f"Preview not found: {preview_id}")

        # Update skill status
        preview.skill.status = SkillStatus.PUBLISHED

        # Register with SkillBuilder
        self._builder._skills[preview.skill.skill_id] = preview.skill

        # Update session
        for session in self._sessions.values():
            if session.current_preview and session.current_preview.preview_id == preview_id:
                session.status = GenerationStatus.ACCEPTED
                session.updated_at = time.time()
                break

        logger.info(f"Accepted and published skill: {preview.skill.name}")
        return preview.skill

    def reject(self, preview_id: str, reason: str = "") -> None:
        """Reject a preview.

        Args:
            preview_id: ID of the preview to reject.
            reason: Optional reason for rejection.
        """
        preview = self._previews.get(preview_id)
        if preview is None:
            raise ValueError(f"Preview not found: {preview_id}")

        for session in self._sessions.values():
            if session.current_preview and session.current_preview.preview_id == preview_id:
                session.status = GenerationStatus.REJECTED
                session.updated_at = time.time()
                break

        logger.info(f"Rejected skill preview: {preview.skill.name} (reason: {reason})")

    # ------------------------------------------------------------------
    # Preview & Session management
    # ------------------------------------------------------------------
    def get_preview(self, preview_id: str) -> GeneratedSkillPreview | None:
        """Get a preview by ID."""
        return self._previews.get(preview_id)

    def get_session(self, session_id: str) -> GenerationSession | None:
        """Get a generation session by ID."""
        return self._sessions.get(session_id)

    def list_sessions(
        self, status: GenerationStatus | None = None, limit: int = 50
    ) -> list[GenerationSession]:
        """List generation sessions."""
        sessions = list(self._sessions.values())
        if status:
            sessions = [s for s in sessions if s.status == status]
        sessions.sort(key=lambda s: s.created_at, reverse=True)
        return sessions[:limit]

    # ------------------------------------------------------------------
    # Batch generation
    # ------------------------------------------------------------------
    def generate_batch(
        self,
        descriptions: list[str],
        context: str | None = None,
    ) -> list[GeneratedSkillPreview]:
        """Generate multiple skills from a list of descriptions.

        Args:
            descriptions: List of natural language descriptions.
            context: Optional shared context.

        Returns:
            List of GeneratedSkillPreview objects.
        """
        previews = []
        for desc in descriptions:
            try:
                preview = self.generate(desc, context=context)
                previews.append(preview)
            except Exception as e:
                logger.error(f"Batch generation failed for '{desc[:50]}...': {e}")
        return previews

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _parse_skill_result(self, result: dict[str, Any]) -> SkillDefinition:
        """Parse LLM JSON result into a SkillDefinition."""
        # Parse parameters
        parameters = []
        for param_data in result.get("parameters", []):
            param = SkillParameter(
                name=param_data.get("name", "param"),
                display_name=param_data.get("display_name", param_data.get("name", "Param")),
                param_type=param_data.get("param_type", "string"),
                required=param_data.get("required", True),
                default=param_data.get("default_value"),
                description=param_data.get("description", ""),
            )
            parameters.append(param)

        # Parse category
        category_str = result.get("category", "data_processing")
        try:
            category = SkillCategory(category_str)
        except ValueError:
            category = SkillCategory.DATA_PROCESSING

        skill = SkillDefinition(
            name=result.get("name", "unnamed_skill"),
            display_name=result.get("display_name", result.get("name", "Unnamed Skill")),
            description=result.get("description", ""),
            category=category,
            version=result.get("version", "1.0.0"),
            parameters=parameters,
            code=result.get("entry_point", "def execute(**kwargs):"),
            tags=result.get("tags", []),
        )
        return skill

    @staticmethod
    def _get_confidence_level(confidence: float) -> ConfidenceLevel:
        """Map confidence score to level."""
        if confidence >= 0.8:
            return ConfidenceLevel.HIGH
        elif confidence >= 0.5:
            return ConfidenceLevel.MEDIUM
        else:
            return ConfidenceLevel.LOW

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------
    def get_stats(self) -> dict[str, Any]:
        """Get skill generator statistics."""
        sessions = list(self._sessions.values())
        return {
            "total_sessions": len(sessions),
            "accepted": sum(1 for s in sessions if s.status == GenerationStatus.ACCEPTED),
            "rejected": sum(1 for s in sessions if s.status == GenerationStatus.REJECTED),
            "pending": sum(1 for s in sessions if s.status in (GenerationStatus.PREVIEW, GenerationStatus.REFINING)),
            "failed": sum(1 for s in sessions if s.status == GenerationStatus.FAILED),
            "total_previews": len(self._previews),
            "avg_confidence": (
                sum(p.confidence for p in self._previews.values()) / len(self._previews)
                if self._previews else 0.0
            ),
        }
