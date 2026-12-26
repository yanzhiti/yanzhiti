# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Centralized settings management for the Industrial AI Platform.

Uses pydantic-settings for environment-variable-driven configuration
with YAML file fallback and validation.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Project paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROJECT_NAME = PROJECT_ROOT.name
CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_CONFIG_FILE = CONFIG_DIR / "default.yaml"


# ---------------------------------------------------------------------------
# Sub-configs
# ---------------------------------------------------------------------------
class APIConfig(BaseModel):
    """API server configuration."""
    host: str = "0.0.0.0"
    port: int = 8080
    workers: int = 4
    cors_origins: list[str] = Field(default_factory=lambda: ["*"])
    api_prefix: str = "/api/v1"
    debug: bool = False


class LoggingConfig(BaseModel):
    """Logging configuration."""
    level: str = "INFO"
    format: str = (
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
        "<level>{message}</level>"
    )
    rotation: str = "100 MB"
    retention: str = "30 days"
    log_dir: str = "logs"


class DatabaseConfig(BaseModel):
    """Database configuration for metadata and results."""
    url: str = "sqlite:///industrial.db"
    echo: bool = False
    pool_size: int = 5


class RedisConfig(BaseModel):
    """Redis configuration for caching and task queue."""
    url: str = "redis://localhost:6379/0"
    enabled: bool = False


# ---------------------------------------------------------------------------
# Main Settings
# ---------------------------------------------------------------------------
class Settings(BaseModel):
    """Top-level settings for the entire platform."""

    model_config = ConfigDict(env_prefix="XZ_", env_nested_delimiter="__", case_sensitive=False)  # type: ignore[typeddict-item]

    # Project metadata
    project_name: str = PROJECT_NAME
    version: str = "0.1.0"
    environment: str = Field(default="development", pattern="^(development|staging|production)$")

    # Sub-configs
    api: APIConfig = Field(default_factory=APIConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)

    # Module enable flags
    enable_anomaly: bool = True
    enable_rag: bool = True
    enable_edge: bool = True
    enable_safety: bool = True
    enable_enterprise: bool = True
    enable_digital_twin: bool = True
    enable_protocols: bool = True
    enable_mlops: bool = True
    enable_skill_creator: bool = True


def _load_yaml_config(path: Path) -> dict:
    """Load configuration from YAML file if it exists."""
    if not path.exists():
        logger.debug(f"Config file not found: {path}, using defaults")
        return {}
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data if isinstance(data, dict) else {}


def load_settings(config_path: Path | None = None) -> Settings:
    """
    Load settings with the following priority (highest to lowest):
    1. Environment variables (XZ_ prefix)
    2. Custom YAML config file
    3. Default YAML config file
    4. Pydantic defaults
    """
    # Try custom config first, then default
    yaml_data = {}
    if config_path and config_path.exists():
        yaml_data = _load_yaml_config(config_path)
        logger.info(f"Loaded config from: {config_path}")
    elif DEFAULT_CONFIG_FILE.exists():
        yaml_data = _load_yaml_config(DEFAULT_CONFIG_FILE)
        logger.info(f"Loaded config from: {DEFAULT_CONFIG_FILE}")

    # Environment variables override YAML
    settings = Settings(**yaml_data)
    return settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Get cached settings instance (singleton pattern)."""
    config_path_env = os.environ.get("XZ_CONFIG_FILE")
    config_path = Path(config_path_env) if config_path_env else None
    return load_settings(config_path)
