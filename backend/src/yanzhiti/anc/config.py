# -*- coding: utf-8 -*-
"""ANC 客户端配置。

默认**关闭**。这不是保守，而是隐私底线：把员工的工作数据同步到任何地方
都必须是显式的、知情的选择，绝不能靠默认值偷偷打开。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional  # noqa: F401 - Any 用于设置覆盖层签名

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..constant import WORKING_DIR

logger = logging.getLogger(__name__)

#: ANC 客户端状态目录（游标、令牌、待发队列）。
ANC_DIR: Path = WORKING_DIR / "anc"

#: 持久化的注册结果与同步游标。
STATE_FILE = "state.json"

#: 尚未成功上行的 op（断网期间的出站缓冲）。
OUTBOX_FILE = "outbox.jsonl"

_PREFIX = "YANZHITI_ANC__"
_FLAT = "YANZHITI_ANC_"


def _choice(name: str) -> AliasChoices:
    return AliasChoices(_PREFIX + name, _FLAT + name)


class ANCConfig(BaseSettings):
    """ANC 接入参数。所有项均可用环境变量覆盖。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        validate_assignment=True,
        populate_by_name=True,
    )

    enabled: bool = Field(
        default=False,
        validation_alias=_choice("ENABLED"),
        description="总开关。默认关闭——数据外发必须是显式选择。",
    )
    base_url: str = Field(
        default="http://127.0.0.1:18099",
        validation_alias=_choice("BASE_URL"),
        description="ANC 服务端地址。",
    )
    org_id: str = Field(
        default="",
        validation_alias=_choice("ORG_ID"),
        description="所属组织。首次注册必填。",
    )
    join_secret: str = Field(
        default="",
        validation_alias=_choice("JOIN_SECRET"),
        description="组织入伙凭据，由管理员分发。",
    )
    node_label: str = Field(
        default="",
        validation_alias=_choice("NODE_LABEL"),
        description="本节点的可读名称，显示在组织面板上。",
    )
    human_name: str = Field(
        default="",
        validation_alias=_choice("HUMAN_NAME"),
        description="使用者姓名，用于把多台设备归到同一人。",
    )
    privacy_tier: str = Field(
        default="semantic",
        validation_alias=_choice("PRIVACY_TIER"),
        description="isolated（不传）/ semantic（只传语义，默认）/ full。",
    )
    sync_interval_seconds: float = Field(
        default=300.0,
        gt=0.0,
        validation_alias=_choice("SYNC_INTERVAL_SECONDS"),
        description="后台同步周期。",
    )
    auto_sync: bool = Field(
        default=True,
        validation_alias=_choice("AUTO_SYNC"),
        description="启用后台周期同步（总开关打开后才生效）。",
    )
    timeout_seconds: float = Field(
        default=15.0,
        gt=0.0,
        validation_alias=_choice("TIMEOUT_SECONDS"),
        description="单次 HTTP 请求超时。宁可放弃本轮同步也不拖住主流程。",
    )
    max_outbox: int = Field(
        default=5000,
        ge=10,
        validation_alias=_choice("MAX_OUTBOX"),
        description="出站缓冲上限，防止长期离线撑爆磁盘。",
    )
    min_reward_to_share: float = Field(
        default=0.0,
        validation_alias=_choice("MIN_REWARD_TO_SHARE"),
        description="低于此收益的经验不上行，减少噪音。",
    )

    def resolved_dir(self) -> Path:
        ANC_DIR.mkdir(parents=True, exist_ok=True)
        return ANC_DIR


#: 设置页写入的配置覆盖层，落盘后重启依然生效。
SETTINGS_FILE = "settings.json"

#: 允许被持久化的字段。``join_secret`` 刻意在列——它是设备本地的入伙凭据，
#: 和令牌一样存在 ``~/.yanzhiti`` 下，不落盘就意味着每次重启都要人工重填。
_PERSISTED_FIELDS = (
    "enabled",
    "base_url",
    "org_id",
    "join_secret",
    "node_label",
    "human_name",
    "privacy_tier",
    "auto_sync",
    "sync_interval_seconds",
    "min_reward_to_share",
)


def _settings_path() -> Path:
    ANC_DIR.mkdir(parents=True, exist_ok=True)
    return ANC_DIR / SETTINGS_FILE


def load_persisted_overrides() -> dict[str, Any]:
    """读取落盘的设置覆盖层。文件缺失或损坏都返回空字典。"""
    try:
        path = _settings_path()
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {k: v for k, v in data.items() if k in _PERSISTED_FIELDS}
    except (OSError, ValueError):
        logger.warning("anc: settings file unreadable, using defaults")
        return {}


def persist_overrides(config: "ANCConfig") -> None:
    """把当前配置的可持久化字段写盘，使其跨重启生效。"""
    try:
        path = _settings_path()
        data = {k: getattr(config, k) for k in _PERSISTED_FIELDS}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        try:
            tmp.chmod(0o600)  # 内含 join_secret，收紧权限
        except OSError:
            pass
        tmp.replace(path)
    except OSError as exc:
        logger.warning("anc: settings save failed: %s", exc)


_config: Optional[ANCConfig] = None


def get_anc_config() -> ANCConfig:
    """返回进程级配置单例。

    优先级：环境变量 > 落盘设置 > 默认值。环境变量在最上层，是为了让
    运维能用它强制关停某台机器的同步，而不被本地设置页覆盖。
    """
    global _config
    if _config is None:
        overrides = load_persisted_overrides()
        env_config = ANCConfig()
        if overrides:
            # 只有环境变量未显式设置的字段才采用落盘值
            import os

            explicit = {
                field
                for field in _PERSISTED_FIELDS
                if (_PREFIX + field.upper()) in os.environ
                or (_FLAT + field.upper()) in os.environ
            }
            merged = env_config.model_dump()
            for key, value in overrides.items():
                if key not in explicit:
                    merged[key] = value
            try:
                _config = ANCConfig(**merged)
            except Exception:  # noqa: BLE001 - 落盘值非法时退回环境配置
                logger.warning("anc: persisted settings invalid, ignoring")
                _config = env_config
        else:
            _config = env_config
    return _config


def set_anc_config(config: ANCConfig, persist: bool = True) -> None:
    """替换单例。``persist=True`` 时同步落盘，使设置跨重启生效。"""
    global _config
    _config = config
    if persist:
        persist_overrides(config)


class ANCState:
    """节点注册结果与同步游标的本地持久化。

    落在 ``~/.yanzhiti/anc/state.json``。读写都吞异常——状态文件损坏最多
    导致重新注册一次，不该让实例起不来。
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path or (get_anc_config().resolved_dir() / STATE_FILE)
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        try:
            if self._path.exists():
                data = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
        except (OSError, ValueError):
            logger.warning("anc: state file unreadable, starting fresh")
        return {}

    def save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(self._path)
        except OSError as exc:
            logger.warning("anc: state save failed: %s", exc)

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value
        self.save()

    def update(self, **kwargs: Any) -> None:
        self._data.update(kwargs)
        self.save()

    @property
    def token(self) -> str:
        return str(self._data.get("token") or "")

    @property
    def node_id(self) -> str:
        return str(self._data.get("node_id") or "")

    @property
    def cursor(self) -> int:
        try:
            return int(self._data.get("cursor") or 0)
        except (TypeError, ValueError):
            return 0

    @property
    def registered(self) -> bool:
        return bool(self.token and self.node_id)

    def as_dict(self) -> dict[str, Any]:
        """脱敏后的状态快照（令牌只留前 8 字符）。"""
        out = dict(self._data)
        if out.get("token"):
            out["token"] = str(out["token"])[:8] + "..."
        return out
