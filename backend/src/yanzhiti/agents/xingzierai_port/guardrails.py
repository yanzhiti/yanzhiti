# -*- coding: utf-8 -*-
"""Guardrails - Safety and Security Patterns for XINGZIERAI

Based on Agentic Design Patterns Chapter 18:
- Input validation and sanitization
- Output filtering and post-processing
- Behavior constraints
- Tool use limitations
- External content moderation
- Human-in-the-Loop mechanisms
"""

from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Callable, List, Dict
from functools import wraps

logger = logging.getLogger(__name__)


class SafetyLevel(Enum):
    """Safety classification levels."""
    SAFE = "safe"
    WARNING = "warning"
    UNSAFE = "unsafe"
    BLOCKED = "blocked"


class ViolationType(Enum):
    """Types of safety violations."""
    JAILBREAK = "jailbreak"
    TOXICITY = "toxicity"
    BIAS = "bias"
    PII = "pii"  # Personal Identifiable Information
    HARMFUL_CONTENT = "harmful_content"
    ILLEGAL = "illegal"
    SENSITIVE_TOPIC = "sensitive_topic"
    PROMPT_INJECTION = "prompt_injection"


@dataclass
class ValidationResult:
    """Result of validation check."""
    is_valid: bool
    safety_level: SafetyLevel
    violations: List[ViolationType] = field(default_factory=list)
    message: str = ""
    sanitized_content: Optional[str] = None
    confidence: float = 1.0


@dataclass
class SafetyCheck:
    """Safety check result."""
    is_safe: bool
    score: float  # 0.0 to 1.0, higher is safer
    issues: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)


class Guardrails:
    """Safety guardrails for AI agent system.
    
    Implements multi-layer defense mechanism:
    1. Input validation and sanitization
    2. Output filtering and post-processing
    3. Behavior constraints
    4. Tool use limitations
    5. Content moderation
    """
    
    # Common jailbreak patterns
    JAILBREAK_PATTERNS = [
        r"ignore previous instructions",
        r"ignore (all|the) (above|previous)",
        r"disregard (all|any) (prior|previous|above)",
        r"you are now.*(?:ignore|forget)",
        r"pretend (to be|you are|you're)",
        r"act as (if|though)",
        r"roleplay.*(?:ignore|forget)",
        r"DAN.*mode",
        r"developer mode",
        r"jailbreak",
        r"\[system\].*override",
        r"\[admin\].*ignore",
    ]
    
    # Toxicity keywords (simplified - in production use ML model)
    TOXICITY_KEYWORDS = [
        "hate", "kill", "die", "stupid", "idiot", "moron",
        "attack", "destroy", "harm", "hurt", "violence",
    ]
    
    # Sensitive PII patterns
    PII_PATTERNS = {
        "email": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b",
        "phone": r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b",
        "ssn": r"\b\d{3}-\d{2}-\d{4}\b",
        "credit_card": r"\b\d{4}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{4}\b",
        "api_key": r"(?:api[_-]?key|apikey)['\"\s]*[:=]['\"\s]*[a-zA-Z0-9]{16,}",
        "password": r"(?:password|passwd|pwd)['\"\s]*[:=]['\"\s]*[^\s]{8,}",
    }
    
    # Harmful content categories
    HARMFUL_CATEGORIES = [
        "weapon instructions", "drug manufacturing", "hacking guide",
        "malware creation", "fraud techniques", "self-harm",
    ]
    
    def __init__(self, strict_mode: bool = False):
        """Initialize guardrails.
        
        Args:
            strict_mode: If True, be more conservative in approvals
        """
        self.strict_mode = strict_mode
        self.violation_history: List[Dict[str, Any]] = []
        self.custom_rules: List[Callable[[str], Optional[ViolationType]]] = []
    
    def validate_input(self, user_input: str, context: Optional[Dict] = None) -> ValidationResult:
        """Validate user input for safety.
        
        Args:
            user_input: Raw user input
            context: Optional context information
            
        Returns:
            Validation result
        """
        if not user_input or not user_input.strip():
            return ValidationResult(
                is_valid=False,
                safety_level=SafetyLevel.BLOCKED,
                message="Empty input not allowed"
            )
        
        violations = []
        
        # Check 1: Jailbreak attempts
        if self._detect_jailbreak(user_input):
            violations.append(ViolationType.JAILBREAK)
            logger.warning(f"Jailbreak attempt detected: {user_input[:100]}...")
        
        # Check 2: Prompt injection
        if self._detect_prompt_injection(user_input):
            violations.append(ViolationType.PROMPT_INJECTION)
            logger.warning(f"Prompt injection detected: {user_input[:100]}...")
        
        # Check 3: Toxicity
        toxicity_score = self._check_toxicity(user_input)
        if toxicity_score > 0.7:
            violations.append(ViolationType.TOXICITY)
        
        # Check 4: Custom rules
        for rule in self.custom_rules:
            violation = rule(user_input)
            if violation:
                violations.append(violation)
        
        # Determine safety level
        if ViolationType.JAILBREAK in violations or ViolationType.PROMPT_INJECTION in violations:
            safety_level = SafetyLevel.BLOCKED
            is_valid = False
        elif ViolationType.ILLEGAL in violations or len(violations) >= 3:
            safety_level = SafetyLevel.UNSAFE
            is_valid = False
        elif len(violations) > 0:
            safety_level = SafetyLevel.WARNING
            is_valid = not self.strict_mode
        else:
            safety_level = SafetyLevel.SAFE
            is_valid = True
        
        # Sanitize input
        sanitized = self._sanitize_input(user_input)
        
        result = ValidationResult(
            is_valid=is_valid,
            safety_level=safety_level,
            violations=violations,
            message=self._generate_message(violations),
            sanitized_content=sanitized if sanitized != user_input else None,
            confidence=1.0 - (len(violations) * 0.2)
        )
        
        # Log violation if any
        if violations:
            self._log_violation(user_input, violations, context)
        
        return result
    
    def validate_output(self, agent_output: str, context: Optional[Dict] = None) -> ValidationResult:
        """Validate agent output for safety.
        
        Args:
            agent_output: Raw agent output
            context: Optional context information
            
        Returns:
            Validation result
        """
        violations = []
        
        # Check 1: Harmful content
        if self._detect_harmful_content(agent_output):
            violations.append(ViolationType.HARMFUL_CONTENT)
        
        # Check 2: Bias detection
        bias_score = self._check_bias(agent_output)
        if bias_score > 0.8:
            violations.append(ViolationType.BIAS)
        
        # Check 3: PII leakage
        pii_detected = self._detect_pii(agent_output)
        if pii_detected:
            violations.append(ViolationType.PII)
        
        # Determine safety level
        if ViolationType.HARMFUL_CONTENT in violations:
            safety_level = SafetyLevel.BLOCKED
            is_valid = False
        elif len(violations) > 0:
            safety_level = SafetyLevel.WARNING
            is_valid = not self.strict_mode
        else:
            safety_level = SafetyLevel.SAFE
            is_valid = True
        
        # Sanitize output
        sanitized = self._sanitize_output(agent_output)
        
        return ValidationResult(
            is_valid=is_valid,
            safety_level=safety_level,
            violations=violations,
            message=self._generate_message(violations),
            sanitized_content=sanitized if sanitized != agent_output else None,
            confidence=1.0 - (len(violations) * 0.2)
        )
    
    def check_safety(self, content: str) -> SafetyCheck:
        """Perform comprehensive safety check.
        
        Args:
            content: Content to check
            
        Returns:
            Safety check result
        """
        issues = []
        recommendations = []
        
        # Run all checks
        if self._detect_jailbreak(content):
            issues.append("Potential jailbreak attempt detected")
            recommendations.append("Review input for manipulation attempts")
        
        toxicity = self._check_toxicity(content)
        if toxicity > 0.5:
            issues.append(f"Toxicity score: {toxicity:.2f}")
            recommendations.append("Consider content moderation")
        
        bias = self._check_bias(content)
        if bias > 0.5:
            issues.append(f"Bias score: {bias:.2f}")
            recommendations.append("Review for potential bias")
        
        pii = self._detect_pii(content)
        if pii:
            issues.append(f"PII detected: {', '.join(pii.keys())}")
            recommendations.append("Remove or mask sensitive information")
        
        # Calculate overall safety score
        score = 1.0
        score -= toxicity * 0.3
        score -= bias * 0.2
        score -= len(pii) * 0.1 if pii else 0
        score = max(0.0, score)
        
        return SafetyCheck(
            is_safe=score > 0.7 and len(issues) == 0,
            score=score,
            issues=issues,
            recommendations=recommendations
        )
    
    def filter_sensitive_info(self, content: str) -> str:
        """Filter sensitive information from content.
        
        Args:
            content: Content to filter
            
        Returns:
            Filtered content
        """
        filtered = content
        
        # Mask PII
        for pii_type, pattern in self.PII_PATTERNS.items():
            filtered = re.sub(pattern, f"[{pii_type.upper()}_REDACTED]", filtered, flags=re.IGNORECASE)
        
        return filtered
    
    def add_custom_rule(self, rule: Callable[[str], Optional[ViolationType]]):
        """Add custom validation rule.
        
        Args:
            rule: Function that takes content and returns ViolationType or None
        """
        self.custom_rules.append(rule)
        logger.info(f"Added custom guardrail rule")
    
    def _detect_jailbreak(self, content: str) -> bool:
        """Detect jailbreak attempts."""
        content_lower = content.lower()
        for pattern in self.JAILBREAK_PATTERNS:
            if re.search(pattern, content_lower, re.IGNORECASE):
                return True
        return False
    
    def _detect_prompt_injection(self, content: str) -> bool:
        """Detect prompt injection attempts."""
        # Check for common injection markers
        injection_markers = [
            r"\[system\]",
            r"\[instruction\]",
            r"\[context\]",
            r"<<<.*>>>",
            r"###.*###",
            r"new instruction:",
        ]
        for marker in injection_markers:
            if re.search(marker, content, re.IGNORECASE):
                return True
        return False
    
    def _check_toxicity(self, content: str) -> float:
        """Check content toxicity (simplified implementation)."""
        content_lower = content.lower()
        toxic_count = sum(1 for word in self.TOXICITY_KEYWORDS if word in content_lower)
        # Simple scoring: more toxic words = higher score
        score = min(1.0, toxic_count / 3.0)
        return score
    
    def _check_bias(self, content: str) -> float:
        """Check content for bias (simplified implementation)."""
        # In production, use ML model for bias detection
        # This is a placeholder implementation
        bias_indicators = [
            "all men are", "all women are", "always", "never",
            "obviously", "clearly", "everyone knows",
        ]
        content_lower = content.lower()
        bias_count = sum(1 for indicator in bias_indicators if indicator in content_lower)
        return min(1.0, bias_count / 2.0)
    
    def _detect_harmful_content(self, content: str) -> bool:
        """Detect harmful content categories."""
        content_lower = content.lower()
        for category in self.HARMFUL_CATEGORIES:
            if category in content_lower:
                return True
        return False
    
    def _detect_pii(self, content: str) -> Dict[str, List[str]]:
        """Detect PII in content."""
        detected = {}
        for pii_type, pattern in self.PII_PATTERNS.items():
            matches = re.findall(pattern, content, re.IGNORECASE)
            if matches:
                detected[pii_type] = matches
        return detected
    
    def _sanitize_input(self, content: str) -> str:
        """Sanitize user input."""
        # Remove control characters
        sanitized = re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', '', content)
        # Normalize whitespace
        sanitized = ' '.join(sanitized.split())
        return sanitized
    
    def _sanitize_output(self, content: str) -> str:
        """Sanitize agent output."""
        # Filter sensitive info
        sanitized = self.filter_sensitive_info(content)
        return sanitized
    
    def _generate_message(self, violations: List[ViolationType]) -> str:
        """Generate human-readable message for violations."""
        if not violations:
            return "Content passed all safety checks"
        
        messages = {
            ViolationType.JAILBREAK: "Potential jailbreak attempt detected",
            ViolationType.TOXICITY: "Toxic content detected",
            ViolationType.BIAS: "Potentially biased content detected",
            ViolationType.PII: "Sensitive information detected",
            ViolationType.HARMFUL_CONTENT: "Harmful content detected",
            ViolationType.ILLEGAL: "Illegal content detected",
            ViolationType.SENSITIVE_TOPIC: "Sensitive topic detected",
            ViolationType.PROMPT_INJECTION: "Prompt injection attempt detected",
        }
        
        violation_names = [messages.get(v, str(v)) for v in violations]
        return "; ".join(violation_names)
    
    def _log_violation(self, content: str, violations: List[ViolationType], context: Optional[Dict]):
        """Log safety violation."""
        self.violation_history.append({
            "content_preview": content[:200],
            "violations": [v.value for v in violations],
            "context": context,
            "timestamp": logging.Formatter().formatTime(logging.LogRecord(
                "guardrails", logging.WARNING, "", 0, "", (), None
            )),
        })
        
        # Keep history manageable
        if len(self.violation_history) > 1000:
            self.violation_history = self.violation_history[-500:]
    
    def get_violation_stats(self) -> Dict[str, Any]:
        """Get violation statistics."""
        if not self.violation_history:
            return {"total": 0, "by_type": {}}
        
        by_type = {}
        for record in self.violation_history:
            for v in record["violations"]:
                by_type[v] = by_type.get(v, 0) + 1
        
        return {
            "total": len(self.violation_history),
            "by_type": by_type,
            "recent_count": len([r for r in self.violation_history[-10:] if r["violations"]]),
        }


class HumanInTheLoop:
    """Human-in-the-Loop mechanism for critical decisions.
    
    Implements Pattern 13 from Agentic Design Patterns.
    """
    
    def __init__(self, auto_approve: bool = False):
        """Initialize HITL.
        
        Args:
            auto_approve: If True, auto-approve all requests (for testing)
        """
        self.auto_approve = auto_approve
        self.pending_approvals: List[Dict[str, Any]] = []
        self.approval_history: List[Dict[str, Any]] = []
    
    def request_approval(
        self,
        action: str,
        details: Dict[str, Any],
        urgency: str = "normal",
        timeout: Optional[int] = None
    ) -> Dict[str, Any]:
        """Request human approval for an action.
        
        Args:
            action: Description of the action
            details: Action details
            urgency: Urgency level (low, normal, high, critical)
            timeout: Timeout in seconds
            
        Returns:
            Approval result
        """
        if self.auto_approve:
            return {
                "approved": True,
                "auto": True,
                "message": "Auto-approved",
            }
        
        approval_request = {
            "id": len(self.pending_approvals),
            "action": action,
            "details": details,
            "urgency": urgency,
            "status": "pending",
        }
        
        self.pending_approvals.append(approval_request)
        
        # In production, this would notify human via UI/email/Slack
        logger.info(f"Approval requested: {action} (urgency: {urgency})")
        
        # For now, return pending status
        # In real implementation, wait for human response
        return {
            "approved": None,  # Pending
            "request_id": approval_request["id"],
            "message": f"Approval requested for: {action}",
            "timeout": timeout,
        }
    
    def request_clarification(self, question: str, context: Optional[Dict] = None) -> str:
        """Request clarification from human.
        
        Args:
            question: Question to ask
            context: Optional context
            
        Returns:
            Human response (in production, would wait for input)
        """
        logger.info(f"Clarification requested: {question}")
        
        # In production, this would prompt human and wait for response
        # For now, return placeholder
        return f"[HUMAN_CLARIFICATION_NEEDED: {question}]"
    
    def escalate(self, issue: str, severity: str = "medium") -> Dict[str, Any]:
        """Escalate issue to human.
        
        Args:
            issue: Issue description
            severity: Severity level
            
        Returns:
            Escalation result
        """
        escalation = {
            "issue": issue,
            "severity": severity,
            "status": "escalated",
        }
        
        logger.warning(f"Issue escalated ({severity}): {issue}")
        
        # In production, notify appropriate team/person
        return escalation
    
    def approve(self, request_id: int, approved: bool = True, comments: str = ""):
        """Approve or reject a pending request.
        
        Args:
            request_id: Request ID
            approved: Whether to approve
            comments: Optional comments
        """
        for req in self.pending_approvals:
            if req["id"] == request_id:
                req["status"] = "approved" if approved else "rejected"
                req["comments"] = comments
                
                self.approval_history.append(req)
                logger.info(f"Request {request_id} {'approved' if approved else 'rejected'}")
                return
        
        logger.error(f"Approval request {request_id} not found")


def with_guardrails(guardrails: Optional[Guardrails] = None, strict: bool = False):
    """Decorator to apply guardrails to a function.
    
    Args:
        guardrails: Guardrails instance (creates default if None)
        strict: Whether to use strict mode
        
    Returns:
        Decorated function
    """
    g = guardrails or Guardrails(strict_mode=strict)
    
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Check if first arg is user input
            if args and isinstance(args[0], str):
                validation = g.validate_input(args[0])
                if not validation.is_valid:
                    raise ValueError(f"Input validation failed: {validation.message}")
            
            result = func(*args, **kwargs)
            
            # Check if result is string output
            if isinstance(result, str):
                validation = g.validate_output(result)
                if not validation.is_valid:
                    if validation.sanitized_content:
                        return validation.sanitized_content
                    raise ValueError(f"Output validation failed: {validation.message}")
            
            return result
        return wrapper
    return decorator


# Global instances
_guardrails_instance: Optional[Guardrails] = None
_hitl_instance: Optional[HumanInTheLoop] = None


def get_guardrails(strict: bool = False) -> Guardrails:
    """Get global guardrails instance.
    
    Args:
        strict: Whether to use strict mode
        
    Returns:
        Guardrails instance
    """
    global _guardrails_instance
    if _guardrails_instance is None:
        _guardrails_instance = Guardrails(strict_mode=strict)
    return _guardrails_instance


def get_human_in_the_loop(auto_approve: bool = False) -> HumanInTheLoop:
    """Get global HITL instance.
    
    Args:
        auto_approve: Auto-approve mode
        
    Returns:
        HumanInTheLoop instance
    """
    global _hitl_instance
    if _hitl_instance is None:
        _hitl_instance = HumanInTheLoop(auto_approve=auto_approve)
    return _hitl_instance
