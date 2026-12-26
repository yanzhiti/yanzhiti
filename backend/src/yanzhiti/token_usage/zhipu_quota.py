"""智谱 GLM Coding Plan 真实用量查询。

智谱提供用量查询接口（密钥仅在服务端使用，不下发前端）：

* 国内版：``GET https://open.bigmodel.cn/api/monitor/usage/quota/limit``
* 国际版：``GET https://api.z.ai/api/monitor/usage/quota/limit``

鉴权：``Authorization: <API_KEY>``。

返回结构（节选）::

    {
      "data": {
        "level": "lite" | "pro" | "max",
        "limits": [
          {
            "type": "TIME_LIMIT" | "TOKENS_LIMIT",
            "name": "5小时额度" | "每周额度" | "MCP每月额度",
            "percentage": 12.3,                              # 已用百分比（真实）
            "currentValue": 1234,                            # 已用量
            "usage": 10000,                                  # 总额度（非已用！）
            "remaining": 8766,                               # 剩余额度
            "nextResetTime": 1700000000000                   # epoch 毫秒（真实下次重置时刻）
          }
        ]
      }
    }

与旧实现（``manager.py`` 里用 ``now + offset`` 估算重置时间）不同，这里使用
接口返回的 ``nextResetTime``，因此重置时间固定为真实锚点，不会随每次刷新漂移。
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

_USAGE_PATH = "/api/monitor/usage/quota/limit"
_HTTP_TIMEOUT_SECONDS = 10.0

# 用于识别智谱（CODINGPLAN）provider 的 base_url 关键字。
_ZHIPU_HOST_KEYWORDS = ("bigmodel.cn", "z.ai")

# 用于识别智谱（CODINGPLAN）provider 的 base_url 关键字。
_ZHIPU_HOST_KEYWORDS = ("bigmodel.cn", "z.ai")


def _usage_url_for_api_base(api_base: str) -> str:
    """从 provider 的 api_base 推导用量查询 URL。

    例如 ``https://open.bigmodel.cn/api/coding/paas/v4``
    → ``https://open.bigmodel.cn/api/monitor/usage/quota/limit``。
    无法解析时回退国内版。
    """
    try:
        parsed = urlparse(api_base or "")
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}{_USAGE_PATH}"
    except Exception:  # noqa: BLE001
        logger.debug(
            "Failed to parse api_base=%r; fallback to domestic host",
            api_base,
            exc_info=True,
        )
    return f"https://open.bigmodel.cn{_USAGE_PATH}"


def _normalize_limit(raw: dict[str, Any]) -> dict[str, Any]:
    """把智谱单条 limit 归一化为内部统一结构（缺字段安全取默认）。"""
    return {
        "type": str(raw.get("type", "")),
        "name": str(raw.get("name", "")),
        "percentage": raw.get("percentage"),
        "usage": raw.get("usage"),
        "current_value": raw.get("currentValue"),
        "remaining": raw.get("remaining"),
        "next_reset_time": raw.get("nextResetTime"),
    }


async def _call_quota_api(api_key: str, api_base: str) -> dict[str, Any]:
    """查询单个智谱账号的真实用量。失败抛异常，由调用方捕获隔离。"""
    url = _usage_url_for_api_base(api_base)
    headers = {"Authorization": api_key}
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        payload = resp.json()
    data = (payload or {}).get("data", {}) or {}
    limits = [_normalize_limit(item) for item in (data.get("limits") or [])]
    return {
        "level": str(data.get("level", "")).upper(),
        "limits": limits,
    }


def _find_zhipu_provider():
    """从 ProviderManager 找一个已配置且含 api_key 的智谱 provider。

    按 base_url 含 bigmodel.cn / z.ai 识别，返回 (label, api_key, api_base)
    或 None（未配置智谱 / 未填 key）。
    """
    try:
        from ..providers.provider_manager import ProviderManager
    except Exception:  # noqa: BLE001
        logger.debug("provider_manager import failed", exc_info=True)
        return None
    try:
        pm = ProviderManager.get_instance()
    except Exception:  # noqa: BLE001
        logger.warning("Failed to init ProviderManager", exc_info=True)
        return None
    # 已激活/用户自定义的 provider 优先。
    providers = list(getattr(pm, "custom_providers", {}).values())
    # 内置智谱 provider（base_url 含 bigmodel.cn/z.ai）也可能已填 key。
    builtins = getattr(pm, "builtin_providers", {}) or {}
    providers += [p for p in builtins.values()]

    for provider in providers:
        base_url = (getattr(provider, "base_url", "") or "").lower()
        api_key = getattr(provider, "api_key", "") or ""
        if not any(kw in base_url for kw in _ZHIPU_HOST_KEYWORDS):
            continue
        if api_key:
            label = (
                getattr(provider, "name", "")
                or getattr(provider, "id", "")
                or base_url
            )
            return (label, api_key, getattr(provider, "base_url", ""))

    # 回退：从环境变量读取智谱 key（与 XINGZIERAI 体系一致）。
    env_key = (
        os.environ.get("ZHIPU_API_KEY")
        or os.environ.get("ZHIPI_API_KEY")
        or os.environ.get("BIGMODEL_API_KEY")
        or ""
    ).strip()
    if env_key:
        env_base = (
            os.environ.get("ZHIPU_API_BASE")
            or os.environ.get("ZHIPU_API_URL", "").replace("/api/paas/v4", "")
            or "https://open.bigmodel.cn/api/coding/paas/v4"
        )
        logger.info("[zhipu_quota] using ZHIPU_API_KEY from environment")
        return ("智谱 GLM", env_key, env_base)

    logger.info("[zhipu_quota] no ZhiPu provider/key configured")
    return None
    return None


async def fetch_coding_plan_quota() -> dict[str, Any] | None:
    """查询智谱 Coding Plan 真实用量。

    返回归一化结构::

        {
          "level": "PRO",
          "provider_label": "智谱 GLM",
          "limits": [
            {
              "period_label": "5小时",
              "type": "TOKENS_LIMIT",
              "used": 1234,
              "quota": 10000,
              "percent": 12.3,
              "next_reset_ms": 1700000000000,
            },
            ...
          ],
        }

    未配置智谱 / 查询失败时返回 ``None``（由调用方回退到模拟数据）。
    """
    found = _find_zhipu_provider()
    if not found:
        return None
    label, api_key, api_base = found
    try:
        result = await _call_quota_api(api_key, api_base)
    except httpx.TimeoutException as exc:
        logger.warning("[zhipu_quota] timeout: %s", exc)
        return None
    except httpx.HTTPStatusError as exc:
        logger.warning("[zhipu_quota] http %s", exc.response.status_code)
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("[zhipu_quota] failed: %s", exc)
        return None

    limits: list[dict[str, Any]] = []
    for item in result["limits"]:
        nrt = item.get("next_reset_time")
        # 智谱字段真实语义（参考文档与前端 CodingPlanUsage）：
        #   currentValue = 已用量
        #   usage        = 总额度（不是已用！）
        #   remaining    = 剩余额度
        #   percentage   = 已用百分比（接口已给出真实值，直接用）
        #   nextResetTime= 真实下次重置时刻（epoch 毫秒）
        used = item.get("current_value") or 0
        quota = item.get("usage") or 0
        percent = item.get("percentage")
        if percent is None and quota:
            percent = round(used / quota * 100, 1) if quota else 0.0
        limits.append(
            {
                "period_label": (item.get("name", "") or "").strip(),
                "type": item.get("type", ""),
                "used": used,
                "quota": quota,
                "percent": percent,
                "next_reset_ms": nrt,
            }
        )

    return {
        "level": result["level"],
        "provider_label": label,
        "limits": limits,
    }
