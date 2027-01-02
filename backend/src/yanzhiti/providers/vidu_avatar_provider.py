# -*- coding: utf-8 -*-
"""Vidu S3 Avatar 离线生成 provider（数字主播 / 数字人口播视频）。

封装 Vidu MaaS 的 Avatar Offline API，供 YANZHITI 后端在云端生成
"人物图片 + 音频 / 文本" 驱动的口播数字人视频（口型同步，可选水印），
不占用本机 GPU / 显存：

* 创建任务：``POST {base_url}/ent/s_avatar/offline``
* 查询任务：``GET  {base_url}/ent/v2/tasks/{task_id}/creations``
* 结果回调：平台向 ``callback_url`` 发 ``POST``，用 HMAC-SHA256 签名校验

与 ``yanzhiti.providers`` 下的 LLM provider 不同，视频生成不是 chat model，
因此这里不继承 ``ChatModelBase``，而是一个自包含的异步 provider：

* 输入：``ViduAvatarRequest``（``image`` 公共 URL / ``data:`` URI，``audio``
  或 ``text``+``voice``，``resolution`` 720p / 1080p / 2k 等）；
* 任务：``create_task`` → ``get_task`` / ``wait_for_task``（按墙钟超时、
  3~8s 退避轮询，遵守官方"不要用 progress 判定卡死"的约定）；
* 结果：``generate`` 一步产出 ``ViduAvatarResult``，``download_result``
  在结果 URL 的 24 小时有效期内把视频 / 封面落盘留存；
* 回调：``verify_callback_signature`` 按官方签名算法校验回调请求头。

API Key 从 ``VIDU_API_KEY``（环境变量或 :func:`yanzhiti.envs.load_envs`）
读取，基地址可用 ``VIDU_API_BASE``（默认 ``https://api.vidu.com``）覆盖。

官方文档：https://platform.vidu.com/vidu-stream/doc/s3-avatar/async/introduction
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import logging
import mimetypes
import os
import re
import time
from pathlib import Path
from typing import Any, Literal, Mapping
from urllib.parse import quote, urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

logger = logging.getLogger(__name__)

#: 默认 API 基地址（海外/国际站；国内站可用 ``VIDU_API_BASE`` 覆盖）
DEFAULT_BASE_URL = "https://api.vidu.com"
#: 官方要求显式指定 ``vidu-s3``，不要依赖接口默认的 ``vidu-s2``
DEFAULT_MODEL = "vidu-s3"
DEFAULT_RESOLUTION = "720p"
VALID_RESOLUTIONS = ("720p", "1080p", "2k")
#: 平台文本模式上限（UTF-8 字符数）
MAX_TEXT_LENGTH = 10000
#: 视频、封面、水印视频 URL 的有效期
RESULT_URL_TTL_HOURS = 24
#: 回调签名固定 access key（见官方回调协议）
CALLBACK_ACCESS_KEY = "vidu"

_CREATE_PATH = "/ent/s_avatar/offline"
_TASK_PATH = "/ent/v2/tasks/{task_id}/creations"
_POLL_STATES = frozenset({"created", "queueing", "processing"})
_TERMINAL_STATES = frozenset({"success", "failed"})

# 明确的内容类型映射（避免 Windows 注册表把 .wav 等猜成非标准 MIME）
_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
}
_CONTENT_TYPE_EXT = {
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


# --------------------------------------------------------------------------- #
# 异常
# --------------------------------------------------------------------------- #


class ViduAvatarError(Exception):
    """Vidu Avatar provider 基础异常。"""


class ViduAuthError(ViduAvatarError):
    """未配置 API Key，或鉴权失败。"""


class ViduAPIError(ViduAvatarError):
    """Vidu HTTP 接口返回错误或不可解析响应。"""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        err_code: str = "",
        err_msg: str = "",
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.err_code = err_code
        self.err_msg = err_msg
        self.detail = detail


class ViduTaskFailedError(ViduAvatarError):
    """任务进入 ``failed`` 终态（携带 ``err_code`` / ``err_msg`` 与状态对象）。"""

    def __init__(
        self,
        message: str,
        *,
        task_id: str = "",
        err_code: str = "",
        err_msg: str = "",
        status: "ViduAvatarTaskStatus | None" = None,
    ) -> None:
        super().__init__(message)
        self.task_id = task_id
        self.err_code = err_code
        self.err_msg = err_msg
        self.status = status


class ViduTaskTimeoutError(ViduAvatarError):
    """等待任务完成超时（非终态）。任务在 Vidu 侧仍可能继续执行。"""

    def __init__(
        self,
        message: str,
        *,
        task_id: str = "",
        last_state: str = "",
        elapsed: float = 0.0,
    ) -> None:
        super().__init__(message)
        self.task_id = task_id
        self.last_state = last_state
        self.elapsed = elapsed


# --------------------------------------------------------------------------- #
# 请求 / 响应模型
# --------------------------------------------------------------------------- #


class ViduAvatarRequest(BaseModel):
    """``POST /ent/s_avatar/offline`` 的请求体。

    字段语义（与官方文档一致）：
    * ``image``：人物图片，公网 URL 或 ``data:image/png;base64,...``，仅 1 张；
    * ``audio`` / ``text``：至少提供一个，同时提供时以 ``audio`` 为准；
    * ``voice``：仅文本模式生效，不传用平台默认音色；
    * ``resolution``：``720p``（默认）/ ``1080p`` / ``2k``；
    * ``watermark``：不传默认加水印，``False`` 时不加（无水印视频取 ``url``）；
    * ``payload``：业务透传参数，会在查询结果里原样返回。
    """

    model_config = ConfigDict(populate_by_name=True)

    image: str = Field(
        ...,
        min_length=1,
        description="人物图片：公网 URL 或 data URI（data:image/png;base64,...），仅 1 张",
    )
    audio: str | None = Field(
        default=None,
        description="驱动音频：公网 URL 或 data URI；与 text 至少提供一个，同时提供时以 audio 为准",
    )
    text: str | None = Field(
        default=None,
        max_length=MAX_TEXT_LENGTH,
        description=f"口播文本（UTF-8，≤{MAX_TEXT_LENGTH} 字符），未提供 audio 时由平台合成语音",
    )
    voice: str | None = Field(
        default=None,
        description="音色 ID，仅文本模式（未传 audio）生效；不传使用默认音色",
    )
    resolution: str = Field(
        default=DEFAULT_RESOLUTION,
        description="输出分辨率：720p（默认）/ 1080p / 2k",
    )
    model: str = Field(
        default=DEFAULT_MODEL,
        description="模型标识，S3 必须显式传 vidu-s3",
    )
    callback_url: str | None = Field(
        default=None,
        description="任务状态回调地址；不传则使用轮询查询",
    )
    payload: str | None = Field(
        default=None,
        description="业务透传参数，查询结果原样返回",
    )
    watermark: bool | None = Field(
        default=None,
        description="是否加水印；不传默认加水印，False 表示不加水印",
    )
    wm_position: Literal[
        "top_left", "top_right", "bottom_left", "bottom_right"
    ] | None = Field(
        default=None,
        description="AI 生成合规标识位置，仅 watermark=true 时生效，默认 bottom_right",
    )
    wm_url: str | None = Field(
        default=None,
        description="自定义水印图片 URL",
    )
    meta_data: str | None = Field(
        default=None,
        description="透传元数据（JSON 字符串），为空时用 Vidu 默认元数据 ID",
    )

    @field_validator("resolution", mode="before")
    @classmethod
    def _normalize_resolution(cls, value: Any) -> str:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_RESOLUTION
        text = str(value).strip().lower()
        if text not in VALID_RESOLUTIONS:
            raise ValueError(
                f"resolution 仅支持 {' / '.join(VALID_RESOLUTIONS)}，收到 {value!r}",
            )
        return text

    @field_validator("image", "audio", "text", "voice", mode="before")
    @classmethod
    def _strip_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value

    @model_validator(mode="after")
    def _require_audio_or_text(self) -> "ViduAvatarRequest":
        has_audio = bool(self.audio)
        has_text = bool(self.text)
        if not has_audio and not has_text:
            raise ValueError("audio 与 text 至少提供一个")
        return self

    def to_api_payload(self) -> dict[str, Any]:
        """构造发给 Vidu 的 JSON 请求体（省略未设置的字段）。"""
        payload: dict[str, Any] = {
            "model": self.model or DEFAULT_MODEL,
            "image": self.image,
            "resolution": self.resolution,
        }
        for key in (
            "audio",
            "text",
            "voice",
            "callback_url",
            "payload",
            "watermark",
            "wm_position",
            "wm_url",
            "meta_data",
        ):
            value = getattr(self, key)
            if value is None:
                continue
            if isinstance(value, str) and not value:
                continue
            payload[key] = value
        return payload


class ViduAvatarTask(BaseModel):
    """创建任务接口的响应。"""

    task_id: str = Field(..., description="任务 ID，后续查询 / 等待都用它")
    state: str = Field(default="created", description="初始状态，通常为 created")
    model: str = Field(default="", description="实际使用的模型标识")
    resolution: str = Field(default="", description="实际输出分辨率")
    created_at: str = Field(default="", description="创建时间（ISO8601）")


class ViduCreation(BaseModel):
    """任务产出的单个作品（视频 / 封面 / 水印视频，URL 24 小时有效）。"""

    id: str = ""
    url: str | None = Field(default=None, description="无水印视频 URL")
    cover_url: str | None = Field(default=None, description="封面图 URL")
    watermarked_url: str | None = Field(default=None, description="带水印视频 URL")


class ViduAvatarTaskStatus(BaseModel):
    """任务查询 / 回调返回的完整状态。"""

    task_id: str = ""
    state: str = Field(
        default="unknown",
        description="created / queueing / processing / success / failed",
    )
    progress: float = Field(default=0.0, description="进度百分比（仅展示用，不可用于判卡死）")
    err_code: str = Field(default="", description="错误分类码；无错误为空字符串")
    err_msg: str = Field(default="", description="错误详情；排查错误时以该字段为准")
    credits: int = Field(default=0, description="实际消耗点数（等于视频秒数）")
    duration: int = Field(default=0, description="生成视频时长（秒）")
    type: str = Field(default="offline_avatar", description="任务类型")
    model: str = Field(default="", description="实际模型标识")
    resolution: str = Field(default="", description="实际输出分辨率")
    payload: str = Field(default="", description="创建任务时透传的 payload")
    blocked_resources: list[Any] = Field(default_factory=list, description="被风控拦截的资源")
    creations: list[ViduCreation] = Field(default_factory=list, description="生成结果列表（仅 success 后读取）")

    @classmethod
    def from_api(cls, data: Mapping[str, Any]) -> "ViduAvatarTaskStatus":
        """从 Vidu 查询 / 回调 JSON 解析状态对象。"""
        creations: list[ViduCreation] = []
        for item in data.get("creations") or []:
            if not isinstance(item, Mapping):
                continue
            creations.append(
                ViduCreation(
                    id=_as_str(item.get("id")),
                    url=_as_optional_str(item.get("url")),
                    cover_url=_as_optional_str(item.get("cover_url")),
                    watermarked_url=_as_optional_str(item.get("watermarked_url")),
                ),
            )
        return cls(
            task_id=_as_str(data.get("id") or data.get("task_id")),
            state=_as_str(data.get("state") or "unknown"),
            progress=_as_float(data.get("progress")),
            err_code=_as_str(data.get("err_code")),
            err_msg=_as_str(data.get("err_msg")),
            credits=_as_int(data.get("credits")),
            duration=_as_int(data.get("duration")),
            type=_as_str(data.get("type") or "offline_avatar"),
            model=_as_str(data.get("model")),
            resolution=_as_str(data.get("resolution")),
            payload=_as_str(data.get("payload")),
            blocked_resources=list(data.get("blocked_resources") or []),
            creations=creations,
        )

    @property
    def is_terminal(self) -> bool:
        return self.state in _TERMINAL_STATES

    @property
    def is_success(self) -> bool:
        return self.state == "success"

    @property
    def is_failed(self) -> bool:
        return self.state == "failed"

    def _first_creation(self) -> ViduCreation | None:
        for creation in self.creations:
            if creation.url or creation.watermarked_url:
                return creation
        return self.creations[0] if self.creations else None

    @property
    def video_url(self) -> str | None:
        """无水印视频 URL（优先）。"""
        for creation in self.creations:
            if creation.url:
                return creation.url
        return None

    @property
    def watermarked_video_url(self) -> str | None:
        for creation in self.creations:
            if creation.watermarked_url:
                return creation.watermarked_url
        return None

    @property
    def cover_url(self) -> str | None:
        for creation in self.creations:
            if creation.cover_url:
                return creation.cover_url
        return None

    def to_result(self) -> "ViduAvatarResult":
        """终态 ``success`` 时转换为结果对象；失败 / 未完成时抛异常。"""
        if self.state == "failed":
            raise ViduTaskFailedError(
                f"Vidu 任务失败（task_id={self.task_id}, err_code={self.err_code}）: {self.err_msg}",
                task_id=self.task_id,
                err_code=self.err_code,
                err_msg=self.err_msg,
                status=self,
            )
        if self.state != "success":
            raise ViduAvatarError(
                f"Vidu 任务尚未成功（state={self.state}），无法读取结果",
            )
        creation = self._first_creation()
        if creation is None:
            raise ViduAPIError(
                f"Vidu 任务已成功但未返回 creations（task_id={self.task_id}）",
            )
        video_url = creation.url or creation.watermarked_url
        if not video_url:
            raise ViduAPIError(
                f"Vidu 任务已成功但作品缺少视频 URL（task_id={self.task_id}）",
            )
        return ViduAvatarResult(
            task_id=self.task_id,
            video_url=video_url,
            cover_url=creation.cover_url,
            watermarked_url=creation.watermarked_url,
            duration=self.duration,
            credits=self.credits,
            resolution=self.resolution,
            model=self.model,
            payload=self.payload,
        )


class ViduAvatarResult(BaseModel):
    """成功任务的最终产物；``local_*`` 在归档到本地后填充。"""

    task_id: str
    video_url: str = Field(..., description="视频 URL（无水印优先），24 小时内有效")
    cover_url: str | None = Field(default=None, description="封面图 URL，24 小时内有效")
    watermarked_url: str | None = Field(default=None, description="带水印视频 URL，24 小时内有效")
    duration: int = Field(default=0, description="视频时长（秒）")
    credits: int = Field(default=0, description="消耗点数")
    resolution: str = Field(default="", description="实际输出分辨率")
    model: str = Field(default="", description="实际模型标识")
    payload: str = Field(default="", description="业务透传参数")
    local_video_path: str | None = Field(default=None, description="归档后的本地视频路径")
    local_cover_path: str | None = Field(default=None, description="归档后的本地封面路径")


# --------------------------------------------------------------------------- #
# 工具函数
# --------------------------------------------------------------------------- #


def resolve_vidu_api_key() -> str:
    """读取 Vidu API Key：环境变量 ``VIDU_API_KEY`` 优先，再查持久化 envs。"""
    key = os.environ.get("VIDU_API_KEY", "").strip()
    if key:
        return key
    try:
        from yanzhiti.envs import load_envs  # 局部导入，保持模块可独立加载

        key = str((load_envs() or {}).get("VIDU_API_KEY", "") or "").strip()
    except Exception:  # noqa: BLE001 - env store 是可选的
        key = ""
    return key


def guess_content_type(filename: str) -> str:
    """按文件后缀猜 MIME，未知时退回 ``application/octet-stream``。"""
    suffix = Path(filename).suffix.lower()
    if suffix in _MIME_BY_SUFFIX:
        return _MIME_BY_SUFFIX[suffix]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def to_data_uri(data: bytes, content_type: str) -> str:
    """把二进制内容编码为 ``data:<mime>;base64,...`` 形式。"""
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{content_type};base64,{encoded}"


def file_to_data_uri(path: str | Path) -> str:
    """读取本地文件并编码为 data URI。"""
    file_path = Path(path)
    return to_data_uri(file_path.read_bytes(), guess_content_type(file_path.name))


def normalize_media_input(value: str | Path) -> str:
    """把图片 / 音频输入规范为 Vidu 接受的字符串。

    * ``http(s)://`` 或 ``data:`` 原样返回；
    * 其他情况视为本地文件路径，读取并编码为 data URI。
    """
    text = str(value).strip()
    if text.startswith(("http://", "https://", "data:")):
        return text
    return file_to_data_uri(text)


# --------------------------------------------------------------------------- #
# 回调签名校验
# --------------------------------------------------------------------------- #


def build_callback_signing_string(
    callback_url: str,
    headers: Mapping[str, str],
    *,
    method: str = "POST",
) -> str:
    """按官方回调协议拼接待签名字符串。

    ``method\\n uri\\n query\\n access_key\\n Date\\n signed_headers_string``，
    其中 ``signed_headers_string`` 按 ``X-HMAC-SIGNED-HEADERS`` 给出的顺序以
    ``Name:Value\\n`` 拼接（保留结尾换行）。
    """
    parsed = urlparse(callback_url)
    uri = parsed.path or "/"
    canonical_query = parsed.query or ""
    lowered = {key.lower(): value for key, value in headers.items()}
    date_header = lowered.get("date", "")
    access_key = lowered.get("x-hmac-access-key", "") or CALLBACK_ACCESS_KEY
    signed_names = [
        name.strip()
        for name in (lowered.get("x-hmac-signed-headers", "") or "").split(";")
        if name.strip()
    ]
    signed_headers = "".join(
        f"{name}:{lowered.get(name.lower(), '')}\n" for name in signed_names
    )
    return (
        f"{method.upper()}\n"
        f"{uri}\n"
        f"{canonical_query}\n"
        f"{access_key}\n"
        f"{date_header}\n"
        f"{signed_headers}"
    )


def verify_callback_signature(
    callback_url: str,
    headers: Mapping[str, str],
    *,
    secret_key: str,
    method: str = "POST",
) -> bool:
    """校验 Vidu 任务回调的 ``X-HMAC-SIGNATURE``（HMAC-SHA256 + Base64）。"""
    lowered = {key.lower(): value for key, value in headers.items()}
    signature = (lowered.get("x-hmac-signature", "") or "").strip()
    if not signature or not secret_key:
        return False
    signing_string = build_callback_signing_string(
        callback_url,
        headers,
        method=method,
    )
    digest = hmac.new(
        secret_key.encode("utf-8"),
        signing_string.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature)


# --------------------------------------------------------------------------- #
# Provider
# --------------------------------------------------------------------------- #


def _as_str(value: Any) -> str:
    return "" if value is None else str(value)


def _as_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text or None


def _as_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _as_float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _extract_error(data: Any) -> tuple[str, str]:
    """从错误响应体里提取 (err_code, err_msg)。"""
    if not isinstance(data, Mapping):
        return "", ""
    err_code = ""
    for key in ("err_code", "code", "error_code"):
        if data.get(key) not in (None, ""):
            err_code = str(data.get(key))
            break
    err_msg = ""
    for key in ("err_msg", "message", "msg", "detail", "error"):
        value = data.get(key)
        if isinstance(value, Mapping):
            err_msg = _as_str(value.get("message") or value.get("err_msg") or value)
        elif value not in (None, ""):
            err_msg = str(value)
        if err_msg:
            break
    return err_code, err_msg


class ViduAvatarProvider:
    """Vidu S3 Avatar 离线生成异步 provider。

    用法::

        provider = ViduAvatarProvider(api_key="vda_xxx")   # 或从 VIDU_API_KEY 读取
        result = await provider.generate(
            ViduAvatarRequest(image="https://.../portrait.png", text="大家好", voice="female-shaonv"),
            download_dir=Path("data/vidu_avatar"),
        )
    """

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        *,
        timeout: float = 60.0,
        download_timeout: float = 300.0,
        poll_interval: float = 3.0,
        max_poll_interval: float = 8.0,
        max_wait: float = 3600.0,
        max_retries: int = 3,
        retry_backoff: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """创建 provider。

        Args:
            api_key: Vidu API Key（``vda_`` 开头）；为 ``None`` 时读 ``VIDU_API_KEY``。
            base_url: API 基地址；为 ``None`` 时读 ``VIDU_API_BASE``，否则用默认值。
            timeout: 普通 JSON 请求超时（秒）。
            download_timeout: 下载结果文件超时（秒）。
            poll_interval: 轮询初始间隔（秒，官方建议 3~5s，且不低于 2s）。
            max_poll_interval: 轮询退避上限（秒）。
            max_wait: 默认最大等待时间（秒），按墙钟计算。
            max_retries: 429 / 5xx / 网络错误的重试次数。
            retry_backoff: 重试退避基数（秒），实际延迟为 base * 2^attempt，封顶 4s。
            transport: 可选的 httpx transport（测试注入 ``httpx.MockTransport``）。
        """
        resolved_key = api_key if api_key is not None else resolve_vidu_api_key()
        self.api_key = (resolved_key or "").strip()
        env_base = os.environ.get("VIDU_API_BASE", "").strip()
        self.base_url = (base_url or env_base or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.download_timeout = download_timeout
        self.poll_interval = poll_interval
        self.max_poll_interval = max_poll_interval
        self.max_wait = max_wait
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = retry_backoff
        self._transport = transport

    # -- 基础 ------------------------------------------------------------ #

    @property
    def configured(self) -> bool:
        """是否已配置 API Key。"""
        return bool(self.api_key)

    @property
    def model(self) -> str:
        return DEFAULT_MODEL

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

    def _new_client(self, timeout: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers=self._headers(),
            timeout=self.timeout if timeout is None else timeout,
            transport=self._transport,
        )

    def _retry_delay(self, attempt: int, response: httpx.Response | None = None) -> float:
        """本次重试前的等待秒数：Retry-After 优先，否则指数退避（封顶 4s）。"""
        if response is not None:
            retry_after = response.headers.get("retry-after", "").strip()
            if retry_after:
                try:
                    return min(float(retry_after), 4.0)
                except ValueError:
                    pass
        return min(self.retry_backoff * (2**attempt), 4.0)

    def _parse_response(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.status_code >= 400:
            err_code, err_msg = _extract_error(data)
            detail = data if data is not None else response.text[:500]
            message = f"Vidu API 错误（HTTP {response.status_code}）"
            if err_code or err_msg:
                message = f"{message}: [{err_code}] {err_msg}".strip()
            raise ViduAPIError(
                message,
                status_code=response.status_code,
                err_code=err_code,
                err_msg=err_msg,
                detail=detail,
            )
        if not isinstance(data, dict):
            raise ViduAPIError(
                f"Vidu API 返回了非 JSON 对象响应（HTTP {response.status_code}）",
                status_code=response.status_code,
                detail=response.text[:500],
            )
        return data

    async def _request_json(
        self,
        client: httpx.AsyncClient,
        method: str,
        path: str,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """发起 JSON 请求；对 429 / 5xx / 网络异常按退避重试。"""
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = await client.request(method, path, **kwargs)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    raise ViduAPIError(
                        f"Vidu API 请求失败: {exc}",
                    ) from exc
                await asyncio.sleep(self._retry_delay(attempt))
                continue
            if (
                response.status_code == 429 or response.status_code >= 500
            ) and attempt < self.max_retries:
                await asyncio.sleep(self._retry_delay(attempt, response))
                continue
            return self._parse_response(response)
        raise ViduAPIError(f"Vidu API 请求失败: {last_error}")

    # -- 任务接口 --------------------------------------------------------- #

    async def create_task(
        self,
        request: ViduAvatarRequest | Mapping[str, Any],
    ) -> ViduAvatarTask:
        """创建离线 Avatar 生成任务（``POST /ent/s_avatar/offline``）。"""
        if isinstance(request, ViduAvatarRequest):
            payload = request.to_api_payload()
        else:
            payload = ViduAvatarRequest.model_validate(request).to_api_payload()
        async with self._new_client() as client:
            data = await self._request_json(client, "POST", _CREATE_PATH, json=payload)
        task_id = _as_str(data.get("task_id") or data.get("id")).strip()
        if not task_id:
            raise ViduAPIError(
                f"Vidu 创建任务响应缺少 task_id: {data}",
                detail=data,
            )
        task = ViduAvatarTask(
            task_id=task_id,
            state=_as_str(data.get("state") or "created"),
            model=_as_str(data.get("model")),
            resolution=_as_str(data.get("resolution")),
            created_at=_as_str(data.get("created_at")),
        )
        logger.info(
            "Vidu avatar task created: task_id=%s state=%s model=%s",
            task.task_id,
            task.state,
            task.model,
        )
        return task

    async def get_task(
        self,
        task_id: str,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> ViduAvatarTaskStatus:
        """查询任务状态与生成结果（``GET /ent/v2/tasks/{task_id}/creations``）。"""
        normalized = (task_id or "").strip()
        if not normalized:
            raise ValueError("task_id 不能为空")
        path = _TASK_PATH.format(task_id=quote(normalized, safe=""))
        if client is not None:
            data = await self._request_json(client, "GET", path)
        else:
            async with self._new_client() as own_client:
                data = await self._request_json(own_client, "GET", path)
        status = ViduAvatarTaskStatus.from_api(data)
        if not status.task_id:
            status.task_id = normalized
        return status

    async def wait_for_task(
        self,
        task_id: str,
        *,
        timeout: float | None = None,
        poll_interval: float | None = None,
    ) -> ViduAvatarTaskStatus:
        """轮询直到任务进入 ``success`` / ``failed``。

        以墙钟时间判超时（官方明确 progress 不能用于判卡死），轮询间隔从
        ``poll_interval`` 起按 1.25 倍退避，封顶 ``max_poll_interval``。

        Raises:
            ViduTaskFailedError: 任务进入 ``failed``（携带 err_code / err_msg）。
            ViduTaskTimeoutError: 超过 ``timeout`` 仍非终态。
        """
        effective_timeout = self.max_wait if timeout is None else timeout
        interval = max(0.0, self.poll_interval if poll_interval is None else poll_interval)
        started = time.monotonic()
        deadline = started + max(0.0, effective_timeout)
        last_status: ViduAvatarTaskStatus | None = None

        async with self._new_client() as client:
            while True:
                status = await self.get_task(task_id, client=client)
                last_status = status
                if status.state == "success":
                    return status
                if status.state == "failed":
                    raise ViduTaskFailedError(
                        f"Vidu 任务失败（task_id={status.task_id}, "
                        f"err_code={status.err_code}）: {status.err_msg}",
                        task_id=status.task_id,
                        err_code=status.err_code,
                        err_msg=status.err_msg,
                        status=status,
                    )
                elapsed = time.monotonic() - started
                if time.monotonic() >= deadline:
                    raise ViduTaskTimeoutError(
                        f"等待 Vidu 任务超时（task_id={status.task_id}, "
                        f"state={status.state}, 已等待 {elapsed:.1f}s）",
                        task_id=status.task_id,
                        last_state=status.state,
                        elapsed=elapsed,
                    )
                remaining = max(0.0, deadline - time.monotonic())
                await asyncio.sleep(min(interval, remaining))
                if interval > 0:
                    interval = min(
                        interval * 1.25,
                        max(self.max_poll_interval, interval),
                    )

        # 理论上不可达（循环内只会 return / raise）
        raise ViduTaskTimeoutError(  # pragma: no cover
            f"等待 Vidu 任务超时（task_id={task_id}）",
            task_id=task_id,
            last_state=last_status.state if last_status else "",
        )

    async def get_result(
        self,
        task_id: str,
        *,
        download_dir: str | Path | None = None,
    ) -> ViduAvatarResult:
        """查询一次任务，成功时返回结果；未完成 / 失败会抛异常。"""
        status = await self.get_task(task_id)
        result = status.to_result()
        if download_dir is not None:
            result = await self.download_result(result, download_dir)
        return result

    async def generate(
        self,
        request: ViduAvatarRequest | Mapping[str, Any],
        *,
        timeout: float | None = None,
        poll_interval: float | None = None,
        download_dir: str | Path | None = None,
    ) -> ViduAvatarResult:
        """创建任务 → 等待完成 → 返回结果（可选顺手归档到本地目录）。"""
        task = await self.create_task(request)
        status = await self.wait_for_task(
            task.task_id,
            timeout=timeout,
            poll_interval=poll_interval,
        )
        result = status.to_result()
        if download_dir is not None:
            result = await self.download_result(result, download_dir)
        return result

    # -- 结果下载 --------------------------------------------------------- #

    async def download_to(
        self,
        url: str,
        directory: str | Path,
        stem: str,
        *,
        default_suffix: str = "",
    ) -> Path:
        """把远程文件流式下载到 ``directory/stem<suffix>``。"""
        dest_dir = Path(directory)
        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_stem = re.sub(r"[^A-Za-z0-9_.-]", "_", stem) or "asset"
        async with self._new_client(timeout=self.download_timeout) as client:
            try:
                async with client.stream("GET", url) as response:
                    if response.status_code >= 400:
                        raise ViduAPIError(
                            f"下载 Vidu 结果文件失败（HTTP {response.status_code}）: {url}",
                            status_code=response.status_code,
                        )
                    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    suffix = _CONTENT_TYPE_EXT.get(content_type) or default_suffix
                    if suffix and not suffix.startswith("."):
                        suffix = f".{suffix}"
                    dest = dest_dir / f"{safe_stem}{suffix}"
                    with dest.open("wb") as handle:
                        async for chunk in response.aiter_bytes():
                            handle.write(chunk)
            except httpx.HTTPError as exc:
                raise ViduAPIError(f"下载 Vidu 结果文件失败: {exc}") from exc
        logger.info("Vidu avatar artifact saved: %s", dest)
        return dest

    async def download_result(
        self,
        result: ViduAvatarResult,
        directory: str | Path,
    ) -> ViduAvatarResult:
        """在 24 小时有效期内把视频与封面下载到本地并回填路径。"""
        updated = result.model_copy()
        if result.video_url:
            video_path = await self.download_to(
                result.video_url,
                directory,
                f"{result.task_id}_video",
                default_suffix=".mp4",
            )
            updated.local_video_path = str(video_path)
        if result.cover_url:
            cover_path = await self.download_to(
                result.cover_url,
                directory,
                f"{result.task_id}_cover",
                default_suffix=".jpg",
            )
            updated.local_cover_path = str(cover_path)
        return updated


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "DEFAULT_RESOLUTION",
    "MAX_TEXT_LENGTH",
    "RESULT_URL_TTL_HOURS",
    "VALID_RESOLUTIONS",
    "ViduAPIError",
    "ViduAuthError",
    "ViduAvatarError",
    "ViduAvatarProvider",
    "ViduAvatarRequest",
    "ViduAvatarResult",
    "ViduAvatarTask",
    "ViduAvatarTaskStatus",
    "ViduCreation",
    "ViduTaskFailedError",
    "ViduTaskTimeoutError",
    "build_callback_signing_string",
    "file_to_data_uri",
    "guess_content_type",
    "normalize_media_input",
    "resolve_vidu_api_key",
    "to_data_uri",
    "verify_callback_signature",
]
