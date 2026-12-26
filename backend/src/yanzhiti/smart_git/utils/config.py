# -*- coding: utf-8 -*-
"""配置加载与校验。

实现 SPEC-CFG-01。使用 ``tomllib``（Python 3.11+ 标准库）解析 TOML，
回退到 ``tomli``（若可用）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:  # Python 3.11+
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover - fallback for 3.10
    import tomli as _toml  # type: ignore[no-redef]


@dataclass
class SmartGitConfig:
    """smart_git 子项目运行配置。"""

    api_base: str = ""
    api_key: str = ""
    model: str = ""
    max_diff_chars: int = 20000
    commit_prompt_template: str = ""
    conflict_prompt_template: str = ""


def load_config(config_path: Path | None = None) -> SmartGitConfig:
    """从 TOML 文件加载配置。

    * ``config_path`` 为 None 或不存在时返回全默认值。
    * TOML 节区为 ``[smart_git]``。
    """
    if config_path is None:
        return SmartGitConfig()
    if not Path(config_path).exists():
        return SmartGitConfig()

    try:
        with open(config_path, "rb") as fh:
            data: dict[str, Any] = _toml.load(fh)
    except Exception:  # noqa: BLE001
        return SmartGitConfig()

    section = data.get("smart_git", {})
    if not isinstance(section, dict):
        return SmartGitConfig()

    return SmartGitConfig(
        api_base=section.get("api_base", ""),
        api_key=section.get("api_key", ""),
        model=section.get("model", ""),
        max_diff_chars=int(section.get("max_diff_chars", 20000)),
        commit_prompt_template=section.get("commit_prompt_template", ""),
        conflict_prompt_template=section.get("conflict_prompt_template", ""),
    )
