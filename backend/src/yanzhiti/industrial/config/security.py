# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Security configuration and secret management.

Provides:
- Environment-based secret resolution with validation
- Secret masking for logs and error messages
- Security policy defaults (CORS, rate limits, TLS)
"""

from __future__ import annotations

import os
import re
from typing import Any

# 鈹€鈹€ Secret resolution 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

_SECRET_PATTERN = re.compile(
    r"(password|secret|key|token|credential|api_key|private_key)",
    re.IGNORECASE,
)


def get_secret(
    name: str,
    *,
    required: bool = True,
    default: str = "",
    env_var: str = "",
) -> str:
    """Resolve a secret value from environment variables.

    Resolution order:
    1. Explicit env_var if provided
    2. INDUSTRIAL_{name.upper()} environment variable
    3. {name.upper()} environment variable
    4. Default value (if not required)

    Args:
        name: Logical name of the secret (e.g., "database_password").
        required: Raise an error if the secret is not found.
        default: Default value when not required and not found.
        env_var: Explicit environment variable name to check first.

    Raises:
        industrial.exceptions.ConfigurationError: If required and not found.
    """
    candidates = []
    if env_var:
        candidates.append(env_var)
    candidates.append(f"INDUSTRIAL_{name.upper()}")
    candidates.append(name.upper())

    for candidate in candidates:
        value = os.environ.get(candidate, "")
        if value:
            return value

    if required:
        from src.yanzhiti.industrial.exceptions import ConfigurationError

        raise ConfigurationError(
            f"Required secret '{name}' not found. "
            f"Set one of: {', '.join(candidates)}",
            code="SECRET_MISSING",
            details={"secret_name": name, "env_candidates": candidates},
        )

    return default


# 鈹€鈹€ Secret masking 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

def mask_secrets(text: str, mask: str = "***") -> str:
    """Mask potential secret values in text for safe logging.

    Detects patterns like password=xxx, token: xxx, api_key=xxx etc.
    """
    # Match key=value or key: value patterns
    pattern = re.compile(
        r'((?:password|secret|key|token|credential|api_key|private_key|auth)'
        r'[\s]*[=:]\s*)[^\s,;}"\']+',
        re.IGNORECASE,
    )
    return pattern.sub(r'\1' + mask, text)


def mask_dict(data: dict, mask: str = "***") -> dict:
    """Return a copy of dict with sensitive values masked."""
    result: dict[str, Any] = {}
    for k, v in data.items():
        if _SECRET_PATTERN.search(k):
            result[k] = mask
        elif isinstance(v, dict):
            result[k] = mask_dict(v, mask)
        else:
            result[k] = v
    return result


# 鈹€鈹€ Security defaults 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

class SecurityDefaults:
    """Default security parameters for the platform."""

    # Rate limiting
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = 60
    RATE_LIMIT_BURST: int = 10

    # CORS
    CORS_MAX_AGE: int = 600
    CORS_ALLOW_CREDENTIALS: bool = True

    # TLS
    TLS_MIN_VERSION: str = "TLSv1.2"
    TLS_CERT_REQUIRED: bool = False

    # Authentication
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Session
    SESSION_COOKIE_HTTPONLY: bool = True
    SESSION_COOKIE_SECURE: bool = True
    SESSION_COOKIE_SAMESITE: str = "Lax"

    # Input validation
    MAX_REQUEST_BODY_SIZE_MB: int = 10
    MAX_UPLOAD_FILE_SIZE_MB: int = 100
    MAX_QUERY_LENGTH: int = 1000

    # Sandbox
    SANDBOX_MAX_EXECUTION_SECONDS: int = 300
    SANDBOX_MAX_MEMORY_MB: int = 512
    SANDBOX_MAX_PROCESSES: int = 4

    # Audit
    AUDIT_LOG_RETENTION_DAYS: int = 90
    AUDIT_HASH_CHAIN_ENABLED: bool = True


# 鈹€鈹€ Environment helpers 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

def is_production() -> bool:
    """Check if running in production environment."""
    return os.getenv("INDUSTRIAL_ENV", "development").lower() == "production"


def is_development() -> bool:
    """Check if running in development environment."""
    return os.getenv("INDUSTRIAL_ENV", "development").lower() == "development"


def get_environment() -> str:
    """Get current environment name."""
    return os.getenv("INDUSTRIAL_ENV", "development")
