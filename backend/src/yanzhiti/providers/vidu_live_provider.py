# -*- coding: utf-8 -*-
"""Vidu S3 Avatar Live 实时会话 provider（数字主播 / 实时交互数字人）。

封装 Vidu MaaS 的 Avatar Real-time Edition，与离线版
:class:`yanzhiti.providers.vidu_avatar_provider.ViduAvatarProvider` 并列：

* 创建会话：``POST {base_url}/live/s_avatar/realtime``
* 查询会话：``GET  {base_url}/live/v1/lives/{live_id}``
* 会话列表：``GET  {base_url}/live/v1/lives?pager.page=...&pager.pagesz=...``
* 录制查询：``GET  {base_url}/live/v1/lives/{live_id}/recording``
* 控制连接：``wss://{host}/live/ws/live/connect?live_id=...&conn_id=...``

架构上分成两层：

1. :class:`ViduLiveProvider`：HTTP 会话管理 + WebSocket 地址构造 + 短连接便捷操作；
2. :class:`ViduLiveControlConnection`：长连接控制协议层，负责 ``conn_init`` 握手
   （含 ``NOT_READY`` 退避重试、60s 上限）、指令序号管理、回执关联与挂断。

WebSocket 传输层通过 ``ws_factory`` 注入，协议层本身不强制依赖 ``websockets``；
默认适配器在需要真实连接时延迟导入 ``websockets``（可选依赖 ``vidu-live``）。
音视频媒体（麦克风采集、RTC 入会、远端流订阅与播放）由浏览器按 ``rtc.provider``
对应的 SDK 完成，后端只负责签发会话凭证与下发控制指令，**API Key 永不下发浏览器**。

安全约定（与官方文档一致）：

* ``live.id`` 与 ``live_id`` 一律按字符串处理，避免大整数精度丢失；
* ``client_secret``（浏览器 WS 鉴权）与 ``rtc.token``（RTC 入会凭证）不可互换；
* 顶层 ``client_secret`` 才是 WS 浏览器凭证，不从 ``live.client_secret`` 读取；
* 不把完整创建响应、``client_secret``、``rtc.token`` 写入公开日志。

官方文档：https://platform.vidu.com/vidu-stream/doc/s3-avatar/realtime/introduction
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Literal, Mapping
from urllib.parse import quote, urlencode, urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .vidu_avatar_provider import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DEFAULT_RESOLUTION,
    VALID_RESOLUTIONS,
    ViduAPIError,
    ViduAuthError,
    ViduAvatarError,
    ViduTaskTimeoutError,
    _as_float,
    _as_int,
    _as_optional_str,
    _as_str,
    normalize_media_input,
    resolve_vidu_api_key,
)

logger = logging.getLogger(__name__)

#: 创建实时会话
_LIVE_CREATE_PATH = "/live/s_avatar/realtime"
#: 查询单个会话
_LIVE_QUERY_PATH = "/live/v1/lives/{live_id}"
#: 查询会话历史
_LIVE_LIST_PATH = "/live/v1/lives"
#: 查询录制
_LIVE_RECORDING_PATH = "/live/v1/lives/{live_id}/recording"
#: WebSocket 控制通道
_WS_PATH = "/live/ws/live/connect"

VALID_CALL_MODES = ("video", "audio")
VALID_RTC_PROVIDERS = ("artc", "trtc", "agora", "volcengine")
VALID_VOICE_MODEL_PROVIDERS = ("qwen_omni", "doubao")
VALID_LIVE_STATUSES = ("waiting", "prepared", "on_live", "ending", "ended")
VALID_VAD_TYPES = ("server", "semantic")
VALID_IDLE_MOTION_SOURCES = ("default", "custom", "mixed")
VALID_IDLE_MOTION_RECOMMENDS = ("random", "intelligent")

#: 控制信令 type（详见官方「控制信令索引」与「对话与视觉控制」）
SIG_CONN_INIT = 1
SIG_CONN_INIT_ACK = 2
SIG_CALL_HANGUP = 5
SIG_FORCE_HANGUP = 6
SIG_AUDIO_INTERRUPTED = 7
SIG_AVATAR_ACTION_TEXT = 9
SIG_AVATAR_RESPONSE_TEXT = 10
SIG_PROMPT_OPERATION = 11
SIG_PROMPT_OPERATION_ACK = 12
SIG_BASELINE_RESET = 15
SIG_SWITCH_AVATAR = 16
SIG_ERROR = 103
SIG_EXECUTION_RESULT = 104
SIG_SESSION_UPDATE = 97
SIG_SESSION_UPDATE_ACK = 98
SIG_TEXT_MSG = 99
SIG_TEXT_TTS = 100
SIG_TEXT_DIALOG = 102

#: conn_init 初始化最长等待（官方 60 秒总上限）
DEFAULT_INIT_TIMEOUT = 60.0
DEFAULT_INIT_RETRY_INTERVAL = 2.0
DEFAULT_EXECUTION_TIMEOUT = 30.0


# --------------------------------------------------------------------------- #
# Live 专属异常
# --------------------------------------------------------------------------- #


class ViduLiveSignalError(ViduAvatarError):
    """WebSocket 控制信令错误（服务端 ``type=103`` / ``type=6`` 或连接异常）。"""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "",
        error_msg: str = "",
        signal: "ViduLiveSignal | None" = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.error_msg = error_msg
        self.signal = signal


class ViduLiveInitError(ViduLiveSignalError):
    """``conn_init`` 初始化失败（含 ``NOT_READY`` 之外的错误、连接提前关闭）。"""


class ViduLiveInitTimeoutError(ViduLiveInitError):
    """``conn_init`` 在规定时限内未收到 ``success=true``（官方上限 60s）。"""

    def __init__(self, message: str, *, elapsed: float = 0.0) -> None:
        super().__init__(message, error_code="INIT_TIMEOUT")
        self.elapsed = elapsed


class ViduLiveExecutionError(ViduLiveSignalError):
    """``type=104`` 回执报告操作最终失败。"""

    def __init__(
        self,
        message: str,
        *,
        source: str = "",
        status: str = "",
        code: str = "",
        signal: "ViduLiveSignal | None" = None,
    ) -> None:
        super().__init__(message, error_code=code, error_msg=message, signal=signal)
        self.source = source
        self.status = status


# --------------------------------------------------------------------------- #
# 请求模型
# --------------------------------------------------------------------------- #


class ViduLiveAvatarConfig(BaseModel):
    """数字人形象与人设配置。``id`` 与 ``image_uri`` 必须二选一。"""

    model_config = ConfigDict(extra="allow")

    persona: str = Field(..., min_length=1, description="人设提示词（≤50000 字）")
    id: str | None = Field(default=None, description="已有数字人资产 ID（与 image_uri 二选一）")
    image_uri: str | None = Field(
        default=None,
        description="人物图片公网 URL 或 data URI（PNG/JPG/JPEG/WEBP，≤50MB，base64 解码 ≤20MB）",
    )
    voice: str | None = Field(default=None, description="音色 ID，默认 Tina；与 voice_model.provider 对应")
    greeting_disabled: bool | None = Field(default=None, description="是否禁用开场白")
    greeting_instruction: str | None = Field(default=None, max_length=200, description="开场白提示词（≤200 字）")
    farewell_enabled: bool | None = Field(default=None, description="是否自动生成告别视频")
    persona_enhance: bool | None = Field(default=None, description="是否自动优化人设提示词")

    @field_validator("id", "image_uri", "voice", "greeting_instruction", mode="before")
    @classmethod
    def _strip(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def _check_image_source(self) -> "ViduLiveAvatarConfig":
        has_id = bool(self.id)
        has_uri = bool(self.image_uri)
        if has_id and has_uri:
            raise ValueError("avatar.id 与 avatar.image_uri 只能二选一，不能同时填写")
        if not has_id and not has_uri:
            raise ValueError("avatar.id 与 avatar.image_uri 至少提供一个")
        if self.image_uri:
            self.image_uri = normalize_media_input(self.image_uri)
        return self


class ViduLiveRTCConfig(BaseModel):
    """RTC 服务商选择；不传整个对象时平台默认 artc。"""

    provider: Literal["artc", "trtc", "agora", "volcengine"] = "artc"


class ViduLiveVoiceModelConfig(BaseModel):
    """实时语音模型供应商（创建后不可更换）。"""

    provider: Literal["qwen_omni", "doubao"] = "qwen_omni"


class ViduLiveAudioConfig(BaseModel):
    """音频转写配置。开启后 WS 会额外下发 ``type=9`` / ``type=10`` 文本事件。"""

    enable_transcription: bool = False


class ViduLiveVadConfig(BaseModel):
    """VAD 断句与打断配置。"""

    type: Literal["server", "semantic"] | None = None
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    silence_duration_ms: int | None = Field(default=None, ge=200, le=6000)
    idle_timeout_ms: int | None = Field(default=None, description="0 或 [500, 30000]")

    @model_validator(mode="after")
    def _check_idle_timeout(self) -> "ViduLiveVadConfig":
        if self.idle_timeout_ms is not None and self.idle_timeout_ms != 0:
            if not 500 <= self.idle_timeout_ms <= 30000:
                raise ValueError("vad.idle_timeout_ms 只能是 0 或 [500, 30000]")
        return self


class ViduLiveIdleMotionConfig(BaseModel):
    """静默期小动作配置（仅创建时写入，不支持会话内热更新）。"""

    model_config = ConfigDict(extra="allow")

    enabled: bool | None = None
    source: Literal["default", "custom", "mixed"] | None = None
    recommend: Literal["random", "intelligent"] | None = None
    motions: list[dict[str, Any]] | None = None
    scheduling: dict[str, Any] | None = None
    motion_count: int | None = Field(default=None, description="仅响应返回，请求中会被服务端覆盖")


class ViduLiveLLMConfig(BaseModel):
    """语言模型采样参数（``voice_model.provider=doubao`` 时忽略）。"""

    model_config = ConfigDict(extra="allow")

    temperature: float | None = Field(default=None, ge=0.0, lt=2.0)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    top_k: int | None = Field(default=None, ge=0, le=100)
    frequency_penalty: float | None = Field(default=None, gt=0.0)
    presence_penalty: float | None = Field(default=None, ge=0.0, le=2.0)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    max_tokens: int | None = Field(default=None, ge=1, le=65536)


class ViduLiveKnowledgeRetrievalConfig(BaseModel):
    """对话知识检索配置（``provider=self`` 自建 HTTP 服务 / ``vidu`` 平台知识库）。"""

    model_config = ConfigDict(extra="allow")

    enabled: bool | None = None
    provider: Literal["self", "vidu", "unspecified"] | None = None
    endpoint: str | None = None
    authorization: str | None = None
    timeout_ms: int | None = Field(default=None, ge=1, le=30000)
    tool_instruction: str | None = Field(default=None, max_length=2000)
    knowledge_base_id: str | None = None
    force_search: bool | None = None


class ViduLiveMemoryRetrievalConfig(BaseModel):
    """用户长期记忆检索配置。"""

    model_config = ConfigDict(extra="allow")

    enabled: bool | None = None
    provider: Literal["self", "vidu", "unspecified"] | None = None
    endpoint: str | None = None
    authorization: str | None = None
    timeout_ms: int | None = Field(default=None, ge=1, le=30000)
    tool_instruction: str | None = Field(default=None, max_length=2000)
    user_id: str | None = Field(default=None, min_length=1, max_length=64)
    agent_id: str | None = Field(default=None, max_length=64)
    enable_write: bool | None = None


class ViduLiveSessionRequest(BaseModel):
    """``POST /live/s_avatar/realtime`` 的请求体。

    最小请求示例::

        ViduLiveSessionRequest(
            avatar=ViduLiveAvatarConfig(persona="你是友好客服", image_uri="https://.../a.png"),
        )
    """

    model_config = ConfigDict(extra="allow")

    model: str = Field(default=DEFAULT_MODEL, description="模型版本，S3 必须显式指定 vidu-s3")
    call_mode: Literal["video", "audio"] = Field(default="video", description="video=音视频，audio=纯语音")
    resolution: str = Field(default=DEFAULT_RESOLUTION, description="720p / 1080p / 2k")
    avatar: ViduLiveAvatarConfig = Field(..., description="数字人形象、人设与音色")
    rtc: ViduLiveRTCConfig | None = Field(default=None, description="RTC 供应商，不传默认 artc")
    voice_model: ViduLiveVoiceModelConfig | None = Field(default=None, description="实时语音模型供应商")
    audio: ViduLiveAudioConfig | None = None
    vad: ViduLiveVadConfig | None = None
    idle_motion: ViduLiveIdleMotionConfig | None = None
    llm: ViduLiveLLMConfig | None = None
    knowledge_retrieval: ViduLiveKnowledgeRetrievalConfig | None = None
    memory_retrieval: ViduLiveMemoryRetrievalConfig | None = None
    enable_recording: bool | None = Field(default=None, description="是否开启录制（会话结束后查询下载）")
    character_id: str | None = Field(default=None, description="兼容旧版 Demo 的角色 ID 字段")

    @field_validator("resolution", mode="before")
    @classmethod
    def _normalize_resolution(cls, value: Any) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_RESOLUTION
        text = str(value).strip().lower()
        if text not in VALID_RESOLUTIONS:
            raise ValueError(f"resolution 仅支持 {' / '.join(VALID_RESOLUTIONS)}，收到 {value!r}")
        return text

    def to_api_payload(self) -> dict[str, Any]:
        """构造发给 Vidu 的请求体（省略未设置的字段）。"""
        payload: dict[str, Any] = {
            "model": self.model or DEFAULT_MODEL,
            "call_mode": self.call_mode,
            "resolution": self.resolution,
            "avatar": self.avatar.model_dump(exclude_none=True),
        }
        groups = (
            "rtc",
            "voice_model",
            "audio",
            "vad",
            "idle_motion",
            "llm",
            "knowledge_retrieval",
            "memory_retrieval",
        )
        for key in groups:
            value = getattr(self, key)
            if value is None:
                continue
            dumped = value.model_dump(exclude_none=True)
            if dumped:
                payload[key] = dumped
        if self.enable_recording is not None:
            payload["enable_recording"] = self.enable_recording
        if self.character_id:
            payload["character_id"] = self.character_id
        # 兼容模型配置中的额外字段（例如平台新增参数）
        for key, value in self.model_extra.items():
            if key not in payload and value is not None:
                payload[key] = value
        return payload


class ViduLiveCommand(BaseModel):
    """通过服务端控制通道发送的运行期指令。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "text_msg",
        "text_tts",
        "text_dialog",
        "audio_interrupted",
        "session_update",
        "prompt_operation",
        "baseline_reset",
        "switch_avatar",
        "hangup",
    ]
    content: str | None = Field(default=None, description="文本类指令的内容")
    msg_id: str | None = Field(default=None, description="调用方消息 ID")
    payload: dict[str, Any] | None = Field(
        default=None,
        description="session_update / prompt_operation / switch_avatar 的完整 payload 对象",
    )

    @model_validator(mode="after")
    def _check_content(self) -> "ViduLiveCommand":
        if self.action in ("text_msg", "text_tts", "text_dialog") and not (self.content or "").strip():
            raise ValueError(f"{self.action} 需要非空 content")
        if self.action in ("session_update", "prompt_operation", "switch_avatar") and self.payload is None:
            raise ValueError(f"{self.action} 需要 payload 对象")
        return self


# --------------------------------------------------------------------------- #
# 响应模型
# --------------------------------------------------------------------------- #


class ViduLiveRTCCredentials(BaseModel):
    """RTC 入会凭证（由浏览器传给对应 RTC SDK，与 client_secret 不可互换）。"""

    model_config = ConfigDict(extra="allow")

    app_id: str = ""
    channel_id: str = ""
    user_id: str = ""
    token: str = ""
    token_expire_at: str = ""
    provider: str = "artc"

    @property
    def is_complete(self) -> bool:
        return bool(self.app_id and self.channel_id and self.user_id and self.token)

    def to_safe_dict(self) -> dict[str, Any]:
        """输出到前端的凭证（前端入会确实需要 token，但禁止打印到公开日志）。"""
        return self.model_dump()


class ViduLiveRecording(BaseModel):
    """录制信息；``enabled=true`` 仅表示开启，是否可下载以 ``video_url`` 为准。"""

    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    video_url: str = ""
    error_code: str = "unspecified"
    error_message: str = ""
    video_urls: list[str] = Field(default_factory=list)

    @classmethod
    def from_api(cls, data: Any) -> "ViduLiveRecording":
        if not isinstance(data, Mapping):
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            video_url=_as_str(data.get("video_url")),
            error_code=_as_str(data.get("error_code") or "unspecified"),
            error_message=_as_str(data.get("error_message")),
            video_urls=[_as_str(x) for x in (data.get("video_urls") or []) if _as_str(x)],
        )


class ViduLiveInfo(BaseModel):
    """会话主信息（``live`` 对象）。"""

    model_config = ConfigDict(extra="allow")

    id: str = ""
    status: str = Field(default="waiting", description="waiting / prepared / on_live / ending / ended")
    call_mode: str = ""
    model: str = ""
    resolution: str = ""
    billed_seconds: int = 0
    credits_cost: int = 0
    created_at: int | str | None = None
    start_time: int | str | None = None
    end_time: int | str | None = None
    close_reason: str = ""
    trace_id: str = ""
    live_duration: int = 0
    voice_model: dict[str, Any] = Field(default_factory=dict)
    idle_motion: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> "ViduLiveInfo":
        fields = {
            k: v
            for k, v in data.items()
            if k != "id" and (k in cls.model_fields or k in ("voice_model", "idle_motion"))
        }
        return cls(**fields, id=_as_str(data.get("id") or data.get("live_id")))

    @property
    def is_ended(self) -> bool:
        return self.status == "ended"


class ViduLiveSession(BaseModel):
    """创建会话响应的完整结构。"""

    model_config = ConfigDict(extra="allow")

    live: ViduLiveInfo
    rtc: ViduLiveRTCCredentials = Field(default_factory=ViduLiveRTCCredentials)
    client_secret: str = Field(default="", description="浏览器 WS 鉴权凭证（顶层字段，不可与 rtc.token 混用）")
    recording: ViduLiveRecording = Field(default_factory=ViduLiveRecording)
    ignored_params: list[Any] = Field(default_factory=list)

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> "ViduLiveSession":
        live_data = data.get("live")
        live = ViduLiveInfo.from_api(live_data if isinstance(live_data, Mapping) else {})
        rtc_data = data.get("rtc")
        rtc = ViduLiveRTCCredentials.model_validate(rtc_data) if isinstance(rtc_data, Mapping) else ViduLiveRTCCredentials()
        recording = ViduLiveRecording.from_api(data.get("recording"))
        return cls(
            live=live,
            rtc=rtc,
            client_secret=_as_str(data.get("client_secret")),
            recording=recording,
            ignored_params=list(data.get("ignored_params") or []),
        )

    @property
    def live_id(self) -> str:
        return self.live.id

    @property
    def status(self) -> str:
        return self.live.status

    def to_client_handoff(self, ws_url: str | None = None) -> dict[str, Any]:
        """返回给可信前端的交接信息（绝不包含 API Key）。"""
        return {
            "live_id": self.live_id,
            "status": self.status,
            "call_mode": self.live.call_mode,
            "model": self.live.model,
            "resolution": self.live.resolution,
            "client_secret": self.client_secret,
            "rtc": self.rtc.to_safe_dict(),
            "recording": self.recording.model_dump(),
            "ignored_params": self.ignored_params,
            "ws_url": ws_url,
        }


class ViduLiveStatus(BaseModel):
    """``GET /live/v1/lives/{live_id}`` 的解析结果。"""

    live: ViduLiveInfo

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> "ViduLiveStatus":
        live_data = data.get("live") if isinstance(data.get("live"), Mapping) else data
        return cls(live=ViduLiveInfo.from_api(live_data))

    @property
    def live_id(self) -> str:
        return self.live.id

    @property
    def status(self) -> str:
        return self.live.status

    @property
    def is_ended(self) -> bool:
        return self.live.is_ended


class ViduLiveRecordingStatus(BaseModel):
    """``GET /live/v1/lives/{live_id}/recording`` 的解析结果。"""

    recording: ViduLiveRecording

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> "ViduLiveRecordingStatus":
        rec = data.get("recording") if isinstance(data.get("recording"), Mapping) else data
        return cls(recording=ViduLiveRecording.from_api(rec))

    @property
    def download_url(self) -> str:
        return self.recording.video_url


class ViduLiveSignal(BaseModel):
    """一条 WebSocket 下行/上行控制信令的规范化表示。"""

    model_config = ConfigDict(extra="allow")

    type: int = 0
    live_id: str = ""
    conn_id: str = ""
    user_id: str = ""
    seq_id: int = 0
    payload: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def from_message(cls, message: Any) -> "ViduLiveSignal":
        if isinstance(message, cls):
            return message
        if isinstance(message, (bytes, bytearray)):
            message = message.decode("utf-8", errors="replace")
        if isinstance(message, str):
            try:
                message = json.loads(message)
            except ValueError as exc:
                raise ViduLiveSignalError(f"WebSocket 收到非法 JSON 消息: {message[:200]}") from exc
        if not isinstance(message, Mapping):
            raise ViduLiveSignalError(f"WebSocket 消息不是 JSON 对象: {type(message).__name__}")
        payload = message.get("payload")
        return cls(
            type=_as_int(message.get("type")),
            live_id=_as_str(message.get("live_id")),
            conn_id=_as_str(message.get("conn_id")),
            user_id=_as_str(message.get("user_id")),
            seq_id=_as_int(message.get("seq_id")),
            payload=dict(payload) if isinstance(payload, Mapping) else {},
        )

    # -- 语义便捷属性 ------------------------------------------------------ #

    @property
    def init_ack(self) -> dict[str, Any]:
        ack = self.payload.get("conn_init_ack")
        return ack if isinstance(ack, Mapping) else {}

    @property
    def is_init_ack(self) -> bool:
        return self.type == SIG_CONN_INIT_ACK and bool(self.init_ack)

    @property
    def init_ack_success(self) -> bool:
        return self.is_init_ack and self.init_ack.get("success") is True

    @property
    def is_force_hangup(self) -> bool:
        return self.type == SIG_FORCE_HANGUP

    @property
    def hangup_reason(self) -> str:
        hangup = self.payload.get("hangup")
        if isinstance(hangup, Mapping):
            return _as_str(hangup.get("hangup_reason"))
        return ""

    @property
    def is_error(self) -> bool:
        return self.type == SIG_ERROR

    @property
    def error_code(self) -> str:
        if self.is_init_ack:
            return _as_str(self.init_ack.get("error_code"))
        if self.is_error:
            err = self.payload.get("error")
            if isinstance(err, Mapping):
                return _as_str(err.get("code") or err.get("error_code"))
        if self.type == SIG_EXECUTION_RESULT:
            msg = self.execution_msg
            return _as_str(msg.get("code"))
        return ""

    @property
    def error_msg(self) -> str:
        if self.is_init_ack:
            return _as_str(self.init_ack.get("error_msg"))
        if self.is_error:
            err = self.payload.get("error")
            if isinstance(err, Mapping):
                return _as_str(err.get("message") or err.get("error_msg"))
        if self.type == SIG_EXECUTION_RESULT:
            msg = self.execution_msg
            return _as_str(msg.get("message"))
        return ""

    @property
    def execution_msg(self) -> dict[str, Any]:
        msg = self.payload.get("msg")
        return msg if isinstance(msg, Mapping) else {}

    @property
    def execution_source(self) -> str:
        return _as_str(self.execution_msg.get("source"))

    @property
    def execution_status(self) -> str:
        return _as_str(self.execution_msg.get("status"))

    @property
    def execution_success(self) -> bool | None:
        if self.type != SIG_EXECUTION_RESULT:
            return None
        success = self.execution_msg.get("success")
        return success if isinstance(success, bool) else None

    @property
    def is_execution_final(self) -> bool:
        """``type=104`` 的最终帧（switch_avatar 的 preparing/running 不是最终帧）。"""
        return self.type == SIG_EXECUTION_RESULT and self.execution_status in ("", "finished")

    @property
    def text_content(self) -> str:
        """``type=9``（动作文本）/ ``type=10``（回复音频对应文本）等下发的文本。"""
        for key in ("text_msg", "text", "assistant_text"):
            item = self.payload.get(key)
            if isinstance(item, Mapping) and _as_str(item.get("content")):
                return _as_str(item.get("content"))
        if isinstance(self.payload.get("content"), str):
            return self.payload["content"]
        return ""


# --------------------------------------------------------------------------- #
# 辅助函数
# --------------------------------------------------------------------------- #


def _extract_signal_error(signal: ViduLiveSignal) -> ViduLiveSignalError:
    return ViduLiveSignalError(
        signal.error_msg or signal.error_code or f"Vidu Live 信令错误（type={signal.type}）",
        error_code=signal.error_code,
        error_msg=signal.error_msg,
        signal=signal,
    )


def _make_conn_id() -> str:
    return f"yz-{secrets.token_hex(8)}"


def _ws_base_from_http(base_url: str, ws_base: str | None = None) -> str:
    if ws_base:
        return ws_base.rstrip("/")
    parsed = urlparse(base_url)
    scheme = "wss" if parsed.scheme == "https" else "ws"
    return f"{scheme}://{parsed.netloc}".rstrip("/")


async def _call_maybe_awaitable(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


async def _recv_text(ws: Any) -> str:
    recv = getattr(ws, "recv", None)
    if recv is None:
        raise ViduLiveSignalError("注入的 WebSocket 对象缺少 recv() 方法")
    data = await _call_maybe_awaitable(recv())
    if isinstance(data, (bytes, bytearray)):
        return data.decode("utf-8", errors="replace")
    if isinstance(data, str):
        return data
    raise ViduLiveSignalError(f"WebSocket recv() 返回了非文本数据: {type(data).__name__}")


async def _close_ws(ws: Any) -> None:
    close = getattr(ws, "close", None)
    if close is None:
        return
    try:
        await _call_maybe_awaitable(close())
    except Exception:  # noqa: BLE001 - 关闭异常不应覆盖主流程结果
        logger.debug("Vidu Live WebSocket close raised", exc_info=True)


# --------------------------------------------------------------------------- #
# 控制连接（长连接）
# --------------------------------------------------------------------------- #


class ViduLiveControlConnection:
    """Vidu Live WebSocket 控制连接。

    支持两种使用方式：

    * 直接由 :meth:`ViduLiveProvider.open_control_connection` 创建；
    * 在测试中注入满足 ``send(str)`` / ``recv()`` / ``close()`` 的 ws 对象。

    指令发送自动递增 ``seq_id``，回执按 ``conn_id`` + ``seq_id`` + ``source`` 关联；
    对 ``switch_avatar`` 的 ``preparing`` / ``running`` 进度帧不会误判为失败。
    """

    def __init__(
        self,
        ws: Any,
        live_id: str,
        conn_id: str | None = None,
        *,
        init_timeout: float = DEFAULT_INIT_TIMEOUT,
        init_retry_interval: float = DEFAULT_INIT_RETRY_INTERVAL,
        execution_timeout: float = DEFAULT_EXECUTION_TIMEOUT,
    ) -> None:
        self.ws = ws
        self.live_id = str(live_id)
        if not self.live_id:
            raise ValueError("live_id 不能为空")
        self.conn_id = conn_id or _make_conn_id()
        self.init_timeout = init_timeout
        self.init_retry_interval = init_retry_interval
        self.execution_timeout = execution_timeout
        self._seq_id = 0
        self.initialized = False
        self.closed = False
        self.pending_signals: list[ViduLiveSignal] = []
        self.init_ack: ViduLiveSignal | None = None

    async def __aenter__(self) -> "ViduLiveControlConnection":
        await self.initialize()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    def next_seq_id(self) -> int:
        self._seq_id += 1
        return self._seq_id

    async def _send_raw(self, signal: Mapping[str, Any]) -> None:
        send = getattr(self.ws, "send", None)
        if send is None:
            raise ViduLiveSignalError("注入的 WebSocket 对象缺少 send() 方法")
        try:
            await _call_maybe_awaitable(send(json.dumps(signal, ensure_ascii=False)))
        except Exception as exc:  # noqa: BLE001
            raise ViduLiveSignalError(f"WebSocket 发送失败: {exc}") from exc

    async def receive(self, *, timeout: float | None = None) -> ViduLiveSignal:
        """读取并解析一条下行信令。"""
        try:
            raw = await asyncio.wait_for(_recv_text(self.ws), timeout=timeout) if timeout else await _recv_text(self.ws)
        except asyncio.TimeoutError as exc:
            raise ViduLiveSignalError("等待 WebSocket 消息超时") from exc
        except ViduLiveSignalError:
            raise
        except Exception as exc:  # noqa: BLE001 - 连接关闭/网络异常
            raise ViduLiveSignalError(f"WebSocket 接收失败: {exc}") from exc
        return ViduLiveSignal.from_message(raw)

    async def initialize(self) -> ViduLiveSignal:
        """发送 ``conn_init`` 并等待 ``conn_init_ack.success=true``。

        ``NOT_READY`` 按官方约定在当前 WS 上重试（间隔逐步拉长，上限 8s），
        总等待不超过 ``init_timeout``（默认 60s）；其他错误码立即失败。
        """
        if self.initialized and self.init_ack is not None:
            return self.init_ack
        started = time.monotonic()
        delay = self.init_retry_interval
        while True:
            elapsed = time.monotonic() - started
            if elapsed >= self.init_timeout:
                raise ViduLiveInitTimeoutError(
                    f"conn_init 等待 ack 超时（{elapsed:.1f}s，上限 {self.init_timeout}s）",
                    elapsed=elapsed,
                )
            await self._send_raw(
                {
                    "type": SIG_CONN_INIT,
                    "live_id": self.live_id,
                    "conn_id": self.conn_id,
                    "seq_id": self.next_seq_id(),
                    "payload": {"conn_init": {"version": 1}},
                },
            )
            remaining = max(0.1, self.init_timeout - (time.monotonic() - started))
            try:
                signal = await self.receive(timeout=remaining)
            except ViduLiveSignalError as exc:
                raise ViduLiveInitError(f"conn_init 期间连接异常: {exc}") from exc
            if signal.is_force_hangup:
                raise ViduLiveInitError(
                    f"服务端强制挂断（reason={signal.hangup_reason}），conn_init 无法完成",
                    error_code=signal.hangup_reason,
                    signal=signal,
                )
            if signal.is_error:
                raise ViduLiveInitError(
                    signal.error_msg or signal.error_code or "conn_init 收到 type=103 错误",
                    error_code=signal.error_code,
                    error_msg=signal.error_msg,
                    signal=signal,
                )
            if signal.is_init_ack:
                if signal.init_ack_success:
                    self.initialized = True
                    self.init_ack = signal
                    return signal
                if signal.error_code == "NOT_READY":
                    wait = min(delay, 8.0, max(0.1, self.init_timeout - (time.monotonic() - started)))
                    await asyncio.sleep(wait)
                    delay = min(delay * 1.5, 8.0)
                    continue
                raise ViduLiveInitError(
                    signal.error_msg or signal.error_code or "conn_init_ack.success=false",
                    error_code=signal.error_code,
                    error_msg=signal.error_msg,
                    signal=signal,
                )
            # 其他信令先缓存，不丢弃
            self.pending_signals.append(signal)

    async def send_signal(
        self,
        signal_type: int,
        payload: Mapping[str, Any] | None = None,
        *,
        wait_for_result: bool = False,
        result_source: str | None = None,
        timeout: float | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> ViduLiveSignal | None:
        """发送一条控制信令；``wait_for_result=True`` 时等待 ``type=104`` 最终回执。

        ``type=98`` / ``type=12`` 等中间回执会被缓存到 :attr:`pending_signals`，
        不会与 ``type=104`` 最终结果混淆。
        """
        if not self.initialized:
            await self.initialize()
        seq_id = self.next_seq_id()
        frame: dict[str, Any] = {
            "type": signal_type,
            "live_id": self.live_id,
            "conn_id": self.conn_id,
            "seq_id": seq_id,
            "payload": dict(payload or {}),
        }
        if extra:
            frame.update(dict(extra))
        await self._send_raw(frame)
        if not wait_for_result:
            return None
        deadline = time.monotonic() + (timeout or self.execution_timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ViduLiveExecutionError(
                    f"等待 type=104 最终回执超时（type={signal_type}, seq_id={seq_id}）",
                    source=result_source or "",
                )
            signal = await self.receive(timeout=remaining)
            if signal.is_force_hangup:
                raise ViduLiveSignalError(
                    f"服务端强制挂断（reason={signal.hangup_reason}）",
                    error_code=signal.hangup_reason,
                    signal=signal,
                )
            if signal.is_error:
                raise _extract_signal_error(signal)
            if signal.type == SIG_CONN_INIT_ACK and not signal.init_ack_success:
                raise ViduLiveInitError(
                    signal.error_msg or signal.error_code or "conn_init_ack.success=false",
                    error_code=signal.error_code,
                    error_msg=signal.error_msg,
                    signal=signal,
                )
            if signal.type == SIG_EXECUTION_RESULT:
                if signal.conn_id and signal.conn_id != self.conn_id:
                    self.pending_signals.append(signal)
                    continue
                if signal.seq_id and signal.seq_id != seq_id:
                    self.pending_signals.append(signal)
                    continue
                if result_source and signal.execution_source and signal.execution_source != result_source:
                    self.pending_signals.append(signal)
                    continue
                # switch_avatar 的 preparing / running 进度帧不是最终结果
                if not signal.is_execution_final:
                    self.pending_signals.append(signal)
                    continue
                if signal.execution_success is False:
                    raise ViduLiveExecutionError(
                        signal.execution_msg.get("message")
                        or f"指令执行失败（source={signal.execution_source}, code={signal.error_code}）",
                        source=signal.execution_source,
                        status=signal.execution_status,
                        code=signal.error_code,
                        signal=signal,
                    )
                return signal
            self.pending_signals.append(signal)

    async def send_text(self, content: str, msg_id: str | None = None) -> None:
        """``type=99`` 发送对话文本（无业务 ack；``qwen_omni`` 支持）。"""
        await self.send_signal(
            SIG_TEXT_MSG,
            {
                "text_msg": {
                    "msg_id": msg_id or _make_conn_id(),
                    "content": content,
                    "timestamp": int(time.time() * 1000),
                },
            },
        )

    async def speak_text(self, content: str, msg_id: str | None = None) -> None:
        """``type=100`` 指定文本直接播报（不进入对话上下文；``doubao`` 支持）。"""
        await self.send_signal(
            SIG_TEXT_TTS,
            {"text_tts": {"msg_id": msg_id or _make_conn_id(), "content": content}},
        )

    async def send_dialog(self, content: str, msg_id: str | None = None) -> None:
        """``type=102`` 仅生成对话回复，不触发数字人动作（``qwen_omni`` 支持）。"""
        await self.send_signal(
            SIG_TEXT_DIALOG,
            {"text_dialog": {"msg_id": msg_id or _make_conn_id(), "content": content}},
        )

    async def interrupt_audio(self) -> None:
        """``type=7`` 打断当前数字人输出（无独立 ack）。"""
        await self.send_signal(SIG_AUDIO_INTERRUPTED, {})

    async def update_session(
        self,
        patch: Mapping[str, Any],
        *,
        timeout: float | None = None,
    ) -> ViduLiveSignal:
        """``type=97`` 动态更新会话配置，等待 ``type=104`` 最终执行结果。"""
        result = await self.send_signal(
            SIG_SESSION_UPDATE,
            {"session_update": dict(patch)},
            wait_for_result=True,
            result_source="session_update",
            timeout=timeout,
        )
        assert result is not None
        return result

    async def prompt_operation(
        self,
        payload: Mapping[str, Any],
        *,
        timeout: float | None = None,
    ) -> ViduLiveSignal:
        """``type=11`` 参考图 / 画面操作，等待 ``type=104`` 最终执行结果。"""
        result = await self.send_signal(
            SIG_PROMPT_OPERATION,
            {"prompt_operation": dict(payload)},
            wait_for_result=True,
            result_source="prompt_operation",
            timeout=timeout,
        )
        assert result is not None
        return result

    async def baseline_reset(self, *, timeout: float | None = None) -> ViduLiveSignal:
        """``type=15`` 重置画面至静息态，等待 ``type=104`` 最终执行结果。"""
        result = await self.send_signal(
            SIG_BASELINE_RESET,
            {},
            wait_for_result=True,
            result_source="baseline_reset",
            timeout=timeout,
        )
        assert result is not None
        return result

    async def switch_avatar(
        self,
        image_uri: str | None = None,
        *,
        switch_videos: list[str] | None = None,
        payload: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> ViduLiveSignal:
        """``type=16`` 切换形象；``preparing`` / ``running`` 进度帧不算失败。"""
        body = dict(payload) if payload is not None else {
            "switch_videos": switch_videos or [],
            "image_uri": normalize_media_input(image_uri) if image_uri else "",
        }
        result = await self.send_signal(
            SIG_SWITCH_AVATAR,
            {"switch_avatar": body},
            wait_for_result=True,
            result_source="switch_avatar",
            timeout=timeout,
        )
        assert result is not None
        return result

    async def hangup(self) -> None:
        """``type=5`` 主动挂断（需先完成 conn_init，否则服务端忽略）。"""
        if not self.initialized:
            await self.initialize()
        await self.send_signal(SIG_CALL_HANGUP, {})

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            await _close_ws(self.ws)


# --------------------------------------------------------------------------- #
# Provider
# --------------------------------------------------------------------------- #


class ViduLiveProvider:
    """Vidu S3 Avatar Live 实时会话 provider。

    用法::

        provider = ViduLiveProvider(api_key="vda_xxx")
        session = await provider.create_session(
            ViduLiveSessionRequest(
                avatar=ViduLiveAvatarConfig(persona="你是直播助手", image_uri="https://.../a.png"),
            ),
        )
        # 把 client_secret / rtc 交给浏览器；浏览器连 WS + RTC
        conn = await provider.open_control_connection(session.live_id, session.client_secret)
        await conn.send_text("大家好，欢迎来到直播间")
        await conn.hangup()
        await conn.close()
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        *,
        ws_base: str | None = None,
        timeout: float = 60.0,
        max_retries: int = 3,
        retry_backoff: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
        ws_factory: Callable[..., Any] | None = None,
        init_timeout: float = DEFAULT_INIT_TIMEOUT,
        init_retry_interval: float = DEFAULT_INIT_RETRY_INTERVAL,
        execution_timeout: float = DEFAULT_EXECUTION_TIMEOUT,
    ) -> None:
        resolved_key = api_key if api_key is not None else resolve_vidu_api_key()
        self.api_key = (resolved_key or "").strip()
        env_base = os.environ.get("VIDU_API_BASE", "").strip()
        self.base_url = (base_url or env_base or DEFAULT_BASE_URL).rstrip("/")
        self.ws_base = (ws_base or os.environ.get("VIDU_LIVE_WS_BASE", "").strip() or "").rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = retry_backoff
        self._transport = transport
        self._ws_factory = ws_factory
        self.init_timeout = init_timeout
        self.init_retry_interval = init_retry_interval
        self.execution_timeout = execution_timeout

    # -- 基础 ------------------------------------------------------------ #

    @property
    def configured(self) -> bool:
        return bool(self.api_key)

    @property
    def model(self) -> str:
        return DEFAULT_MODEL

    @property
    def ws_url_base(self) -> str:
        return _ws_base_from_http(self.base_url, self.ws_base)

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise ViduAuthError(
                "VIDU_API_KEY 未配置：请设置环境变量 VIDU_API_KEY=vda_xxx（或在后台 envs 中配置）",
            )
        return {
            "Authorization": f"Token {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers=self._headers(),
            timeout=self.timeout,
            transport=self._transport,
        )

    def _retry_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        if response is not None:
            retry_after = response.headers.get("retry-after", "").strip()
            if retry_after:
                try:
                    return min(float(retry_after), 4.0)
                except ValueError:
                    pass
        return min(self.retry_backoff * (2**attempt), 4.0)

    @staticmethod
    def _parse_response(response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code >= 400:
            code, msg = "", ""
            if isinstance(data, Mapping):
                code = _as_str(data.get("err_code") or data.get("error_code") or data.get("code"))
                msg = _as_str(data.get("err_msg") or data.get("error_msg") or data.get("message"))
            detail = data if data is not None else response.text[:500]
            text = f"Vidu Live API 错误（HTTP {response.status_code}）"
            if code or msg:
                text = f"{text}: [{code}] {msg}".strip()
            raise ViduAPIError(text, status_code=response.status_code, err_code=code, err_msg=msg, detail=detail)
        if not isinstance(data, dict):
            raise ViduAPIError(
                f"Vidu Live API 返回非 JSON 对象（HTTP {response.status_code}）",
                status_code=response.status_code,
                detail=response.text[:500],
            )
        return data

    async def _request_json(self, client: httpx.AsyncClient, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = await client.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    raise ViduAPIError(f"Vidu Live API 请求失败: {exc}") from exc
                await asyncio.sleep(self._retry_delay(attempt))
                continue
            if (response.status_code == 429 or response.status_code >= 500) and attempt < self.max_retries:
                await asyncio.sleep(self._retry_delay(attempt, response))
                continue
            return self._parse_response(response)
        raise ViduAPIError(f"Vidu Live API 请求失败: {last_error}")

    # -- WS 地址与连接 ---------------------------------------------------- #

    def build_ws_url(
        self,
        live_id: str,
        conn_id: str | None = None,
        *,
        client_secret: str | None = None,
        authorization: str | None = None,
        use_query_auth: bool = False,
    ) -> str:
        """构造 WebSocket 控制地址。

        服务端用 ``Authorization: Token vda_xxx`` 握手头；浏览器不能设置请求头时，
        用顶层 ``client_secret`` 作为 query 参数（绝不可把 API Key 交给浏览器）。
        """
        live_id = str(live_id or "").strip()
        if not live_id:
            raise ValueError("live_id 不能为空")
        query: dict[str, str] = {"live_id": live_id}
        if conn_id:
            query["conn_id"] = str(conn_id)
        if use_query_auth:
            secret = (client_secret or authorization or "").strip()
            if not secret:
                raise ValueError("浏览器 WS 连接需要 client_secret")
            query["client_secret"] = secret
        elif authorization:
            query["authorization"] = authorization
        return f"{self.ws_url_base}{_WS_PATH}?{urlencode(query)}"

    def build_browser_ws_url(
        self,
        live_id: str,
        client_secret: str,
        conn_id: str | None = None,
    ) -> str:
        """构造浏览器可直接使用的 WSS 地址（带 URL 编码的 client_secret）。"""
        return self.build_ws_url(live_id, conn_id, client_secret=client_secret, use_query_auth=True)

    def _ws_headers(self, client_secret: str | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Token {self.api_key}"}
        if client_secret:
            headers["X-Vidu-Client-Secret"] = client_secret
        return headers

    async def _connect_ws(self, url: str, headers: dict[str, str]) -> Any:
        if self._ws_factory is not None:
            return await _call_maybe_awaitable(self._ws_factory(url, headers))
        try:
            import websockets
        except ImportError as exc:
            raise ViduLiveSignalError(
                "建立 Vidu Live WebSocket 控制连接需要 websockets 依赖：pip install websockets（或安装 extras: vidu-live）",
            ) from exc
        connect = websockets.connect
        kwargs: dict[str, Any] = {"open_timeout": 15.0}
        params = inspect.signature(connect).parameters
        if "additional_headers" in params:
            kwargs["additional_headers"] = headers
        elif "extra_headers" in params:
            kwargs["extra_headers"] = headers
        return await connect(url, **kwargs)

    async def open_control_connection(
        self,
        live_id: str,
        client_secret: str | None = None,
        conn_id: str | None = None,
        *,
        initialize: bool = True,
    ) -> ViduLiveControlConnection:
        """建立服务端 WebSocket 控制连接；``initialize=False`` 时由调用方手动握手。"""
        if not self.api_key:
            raise ViduAuthError("VIDU_API_KEY 未配置，无法建立控制连接")
        cid = conn_id or _make_conn_id()
        url = self.build_ws_url(live_id, cid, client_secret=client_secret)
        try:
            ws = await self._connect_ws(url, self._ws_headers(client_secret))
        except ViduLiveSignalError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise ViduLiveSignalError(f"WebSocket 握手失败: {exc}") from exc
        connection = ViduLiveControlConnection(
            ws,
            live_id,
            cid,
            init_timeout=self.init_timeout,
            init_retry_interval=self.init_retry_interval,
            execution_timeout=self.execution_timeout,
        )
        if initialize:
            await connection.initialize()
        return connection

    # -- HTTP 会话接口 ---------------------------------------------------- #

    async def create_session(
        self,
        request: ViduLiveSessionRequest | Mapping[str, Any],
    ) -> ViduLiveSession:
        """创建实时数字人会话（``POST /live/s_avatar/realtime``）。"""
        if isinstance(request, ViduLiveSessionRequest):
            payload = request.to_api_payload()
        else:
            payload = ViduLiveSessionRequest.model_validate(request).to_api_payload()
        async with self._new_client() as client:
            data = await self._request_json(client, "POST", _LIVE_CREATE_PATH, json=payload)
        session = ViduLiveSession.from_api(data)
        if not session.live_id:
            raise ViduAPIError(
                f"Vidu 创建实时会话响应缺少 live.id: {list(data.keys())}",
                detail=data,
            )
        if session.status != "waiting":
            raise ViduAPIError(
                f"Vidu 创建实时会话状态异常（期望 waiting，收到 {session.status}）",
                detail=data,
            )
        if not session.client_secret:
            raise ViduAPIError("Vidu 创建实时会话响应缺少顶层 client_secret", detail=data)
        if not session.rtc.is_complete:
            raise ViduAPIError("Vidu 创建实时会话响应缺少完整的 rtc 入会凭证", detail=data)
        # 禁止把 client_secret / rtc.token 写入日志
        logger.info(
            "Vidu live session created: live_id=%s status=%s call_mode=%s model=%s rtc_provider=%s",
            session.live_id,
            session.status,
            session.live.call_mode,
            session.live.model,
            session.rtc.provider,
        )
        return session

    async def get_session(self, live_id: str) -> ViduLiveStatus:
        """查询单个实时会话的状态与账单（``GET /live/v1/lives/{live_id}``）。"""
        lid = str(live_id or "").strip()
        if not lid:
            raise ValueError("live_id 不能为空")
        async with self._new_client() as client:
            data = await self._request_json(client, "GET", _LIVE_QUERY_PATH.format(live_id=quote(lid, safe="")))
        return ViduLiveStatus.from_api(data)

    async def list_sessions(self, page: int = 0, page_size: int = 10) -> dict[str, Any]:
        """分页查询会话历史（页码从 0 开始，``page_size`` 上限 100）。"""
        async with self._new_client() as client:
            return await self._request_json(
                client,
                "GET",
                _LIVE_LIST_PATH,
                params={"pager.page": max(0, int(page)), "pager.pagesz": min(100, max(1, int(page_size)))},
            )

    async def get_recording(self, live_id: str) -> ViduLiveRecordingStatus:
        """查询会话录制下载地址（需创建时 ``enable_recording=True``，会话结束后约 2 分钟生成）。"""
        lid = str(live_id or "").strip()
        if not lid:
            raise ValueError("live_id 不能为空")
        async with self._new_client() as client:
            data = await self._request_json(
                client,
                "GET",
                _LIVE_RECORDING_PATH.format(live_id=quote(lid, safe="")),
            )
        return ViduLiveRecordingStatus.from_api(data)

    async def wait_for_session_status(
        self,
        live_id: str,
        *,
        target_statuses: tuple[str, ...] = ("ended",),
        timeout: float = 300.0,
        poll_interval: float = 3.0,
        max_poll_interval: float = 8.0,
    ) -> ViduLiveStatus:
        """按墙钟超时轮询会话状态，直到进入 ``target_statuses`` 之一。"""
        started = time.monotonic()
        interval = poll_interval
        last: ViduLiveStatus | None = None
        while True:
            last = await self.get_session(live_id)
            if last.status in target_statuses:
                return last
            elapsed = time.monotonic() - started
            if elapsed >= timeout:
                raise ViduTaskTimeoutError(
                    f"等待 Vidu Live 会话进入 {target_statuses} 超时（当前 {last.status}，已等待 {elapsed:.1f}s）",
                    task_id=live_id,
                    last_state=last.status,
                    elapsed=elapsed,
                )
            await asyncio.sleep(min(interval, max(0.1, timeout - elapsed)))
            interval = min(interval * 1.25, max_poll_interval)

    # -- 短连接便捷操作 ---------------------------------------------------- #

    async def _run_command(
        self,
        live_id: str,
        client_secret: str | None,
        command: Callable[[ViduLiveControlConnection], Any],
    ) -> Any:
        conn = await self.open_control_connection(live_id, client_secret)
        try:
            return await command(conn)
        finally:
            await conn.close()

    async def hangup(self, live_id: str, client_secret: str | None = None) -> None:
        """建立控制连接、初始化并发送挂断（服务端随后需查询确认 ``status=ended``）。"""
        await self._run_command(live_id, client_secret, lambda conn: conn.hangup())

    async def send_command(
        self,
        live_id: str,
        command: ViduLiveCommand | Mapping[str, Any],
        client_secret: str | None = None,
    ) -> dict[str, Any]:
        """通过短连接发送一条运行期指令；需要回执的指令等待 ``type=104`` 最终结果。"""
        cmd = command if isinstance(command, ViduLiveCommand) else ViduLiveCommand.model_validate(command)
        action = cmd.action
        content = cmd.content or ""
        msg_id = cmd.msg_id
        payload = cmd.payload or {}

        async def _execute(conn: ViduLiveControlConnection) -> dict[str, Any]:
            if action == "text_msg":
                await conn.send_text(content, msg_id)
                return {"action": action, "sent": True, "awaiting_ack": False}
            if action == "text_tts":
                await conn.speak_text(content, msg_id)
                return {"action": action, "sent": True, "awaiting_ack": False}
            if action == "text_dialog":
                await conn.send_dialog(content, msg_id)
                return {"action": action, "sent": True, "awaiting_ack": False}
            if action == "audio_interrupted":
                await conn.interrupt_audio()
                return {"action": action, "sent": True, "awaiting_ack": False}
            if action == "hangup":
                await conn.hangup()
                return {"action": action, "sent": True, "awaiting_ack": False}
            if action == "session_update":
                result = await conn.update_session(payload)
                return {"action": action, "result": result.model_dump()}
            if action == "prompt_operation":
                result = await conn.prompt_operation(payload)
                return {"action": action, "result": result.model_dump()}
            if action == "baseline_reset":
                result = await conn.baseline_reset()
                return {"action": action, "result": result.model_dump()}
            if action == "switch_avatar":
                result = await conn.switch_avatar(payload=payload)
                return {"action": action, "result": result.model_dump()}
            raise ValueError(f"不支持的指令: {action}")

        return await self._run_command(live_id, client_secret, _execute)


__all__ = [
    "DEFAULT_INIT_TIMEOUT",
    "DEFAULT_INIT_RETRY_INTERVAL",
    "DEFAULT_EXECUTION_TIMEOUT",
    "VALID_CALL_MODES",
    "VALID_RTC_PROVIDERS",
    "VALID_VOICE_MODEL_PROVIDERS",
    "VALID_LIVE_STATUSES",
    "ViduLiveSignalError",
    "ViduLiveInitError",
    "ViduLiveInitTimeoutError",
    "ViduLiveExecutionError",
    "ViduLiveAvatarConfig",
    "ViduLiveRTCConfig",
    "ViduLiveVoiceModelConfig",
    "ViduLiveAudioConfig",
    "ViduLiveVadConfig",
    "ViduLiveIdleMotionConfig",
    "ViduLiveLLMConfig",
    "ViduLiveKnowledgeRetrievalConfig",
    "ViduLiveMemoryRetrievalConfig",
    "ViduLiveSessionRequest",
    "ViduLiveCommand",
    "ViduLiveRTCCredentials",
    "ViduLiveRecording",
    "ViduLiveInfo",
    "ViduLiveSession",
    "ViduLiveStatus",
    "ViduLiveRecordingStatus",
    "ViduLiveSignal",
    "ViduLiveControlConnection",
    "ViduLiveProvider",
]
