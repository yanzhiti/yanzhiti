# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_config.py

SPEC-CFG-01 行为规范测试。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from yanzhiti.smart_git.utils.config import (
    SmartGitConfig,
    load_config,
)


class TestSmartGitConfigDefaults:
    def test_default_values(self) -> None:
        cfg = SmartGitConfig()
        assert cfg.api_base == ""
        assert cfg.api_key == ""
        assert cfg.model == ""
        assert cfg.max_diff_chars == 20000
        assert cfg.commit_prompt_template == ""
        assert cfg.conflict_prompt_template == ""


class TestLoadConfig:
    def test_missing_path_returns_defaults(self, tmp_path: Path) -> None:
        missing = tmp_path / "nonexistent.toml"
        cfg = load_config(missing)
        assert isinstance(cfg, SmartGitConfig)
        assert cfg.api_base == ""
        assert cfg.max_diff_chars == 20000

    def test_none_path_returns_defaults(self) -> None:
        cfg = load_config(None)
        assert isinstance(cfg, SmartGitConfig)
        assert cfg.model == ""

    def test_loads_toml_with_smart_git_section(self, tmp_path: Path) -> None:
        toml_path = tmp_path / "sgc_config.toml"
        toml_path.write_text(
            '[smart_git]\n'
            'api_base = "https://api.example.com/v1"\n'
            'api_key = "sk-test"\n'
            'model = "gpt-4o"\n'
            'max_diff_chars = 5000\n',
            encoding="utf-8",
        )
        cfg = load_config(toml_path)
        assert cfg.api_base == "https://api.example.com/v1"
        assert cfg.api_key == "sk-test"
        assert cfg.model == "gpt-4o"
        assert cfg.max_diff_chars == 5000

    def test_loads_toml_without_smart_git_section(self, tmp_path: Path) -> None:
        toml_path = tmp_path / "other.toml"
        toml_path.write_text(
            '[other]\nkey = "value"\n', encoding="utf-8"
        )
        cfg = load_config(toml_path)
        # Falls back to defaults
        assert cfg.api_base == ""
        assert cfg.max_diff_chars == 20000

    def test_partial_section_uses_defaults_for_missing_fields(
        self, tmp_path: Path
    ) -> None:
        toml_path = tmp_path / "partial.toml"
        toml_path.write_text(
            '[smart_git]\nmodel = "qwen-coder"\n',
            encoding="utf-8",
        )
        cfg = load_config(toml_path)
        assert cfg.model == "qwen-coder"
        assert cfg.api_base == ""  # default
        assert cfg.max_diff_chars == 20000  # default

    def test_custom_prompt_templates_loaded(self, tmp_path: Path) -> None:
        toml_path = tmp_path / "prompts.toml"
        toml_path.write_text(
            '[smart_git]\n'
            'commit_prompt_template = "Custom: {diff}"\n'
            'conflict_prompt_template = "Resolve: {conflict}"\n',
            encoding="utf-8",
        )
        cfg = load_config(toml_path)
        assert cfg.commit_prompt_template == "Custom: {diff}"
        assert cfg.conflict_prompt_template == "Resolve: {conflict}"
