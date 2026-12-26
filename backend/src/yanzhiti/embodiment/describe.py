# -*- coding: utf-8 -*-
"""One-shot VLM image description via the active chat provider.

Uses whatever OpenAI-compatible provider/model the user activated in the
UI (dashscope qwen-vl, gpt-4o, siliconflow, ...). Raises
:class:`DescribeError` with an actionable message when no vision-capable
provider is configured — callers degrade gracefully (store the event
without a description; the agent in chat can still look directly).
"""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path

from json_repair import loads as _repair_loads

__all__ = ["DescribeError", "describe_image", "vlm_available", "analyze_scene"]

DEFAULT_SCENE_PROMPT = (
    "用一两句话客观描述这个摄像头画面：场景、人物动作、重要物品及其状态。"
)


class DescribeError(RuntimeError):
    """No usable vision provider, or the VLM call failed."""


def _extract_reply_text(res) -> str:
    """Extract the assistant reply from an OpenAI-compatible response.

    Reasoning models (e.g. glm-4.5/5 flash, deepseek-r1) put their final
    answer in ``reasoning_content`` while ``content`` stays empty — the
    same fallback the multimodal probes in openai_provider.py use.
    """
    try:
        msg = res.choices[0].message
    except (AttributeError, IndexError):
        return ""
    text = (getattr(msg, "content", None) or "").strip()
    if text:
        return text
    reasoning = (getattr(msg, "reasoning_content", None) or "").strip()
    return reasoning


def _active_openai_target():
    """Return ``(client_factory, model_id)`` for the active model slot."""
    from yanzhiti.providers.provider_manager import ProviderManager

    manager = ProviderManager.get_instance()
    slot = manager.get_active_model()
    if slot and slot.provider_id and slot.model:
        provider = manager.get_provider(slot.provider_id)
        if provider is not None and hasattr(provider, "_client"):
            return provider, slot.model
    # Fall back to a dashscope provider even without an active slot.
    provider = manager.get_provider("dashscope")
    if provider is not None and hasattr(provider, "_client"):
        return provider, "qwen-vl-plus"
    raise DescribeError(
        "No vision-capable model provider configured. "
        "Configure a model in Settings first.",
    )


def vlm_available() -> bool:
    """Cheap check used by status endpoints."""
    try:
        _active_openai_target()
        return True
    except DescribeError:
        return False


async def describe_image(
    image_path: str | Path,
    prompt: str = "",
    max_tokens: int = 400,
    timeout: float = 30.0,
) -> str:
    """Describe one local image file with the active VLM."""
    provider, model = _active_openai_target()
    path = Path(image_path)
    if not path.is_file():
        raise DescribeError(f"image not found: {path}")
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    client = provider._client(timeout=timeout)  # noqa: SLF001 - internal use
    try:
        res = await client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime};base64,{b64}",
                            },
                        },
                        {
                            "type": "text",
                            "text": prompt or DEFAULT_SCENE_PROMPT,
                        },
                    ],
                },
            ],
            max_tokens=max_tokens,
        )
    except Exception as e:  # noqa: BLE001
        raise DescribeError(f"VLM call failed: {e!s}") from e
    try:
        content = _extract_reply_text(res)
    except (AttributeError, IndexError) as e:
        raise DescribeError(f"Unexpected VLM response: {e!s}") from e
    if not content:
        # Text-only models often silently ignore the image and answer
        # with nothing — treat that as a failure, not a description.
        raise DescribeError(
            "VLM returned an empty description — the active model "
            f"({model}) may not support image input",
        )
    return content


_ANALYZE_PROMPT = (
    "请分析摄像头画面，只输出 JSON，格式如下（注意大小写和双引号）：\n"
    '{"summary": "一两句话客观描述场景", '
    '"objects": [{"name": "物体名", "position": "方位或位置", '
    '"state": "状态(如 present/absent/moving)"}]}\n'
    "如果没有检测到物体，objects 可以是空数组 []。"
)


async def chat_text(
    prompt: str,
    max_tokens: int = 400,
    timeout: float = 30.0,
) -> str:
    """Send a text-only prompt to the active model and return its reply.

    Text sibling of :func:`describe_image`: same provider resolution and
    error contract, minus the image payload. Used by the cognition layer
    (surprise / reflect) and by ``kb_import.llm_extract``, none of which
    need vision.

    Raises:
        DescribeError: when no provider is configured, the call fails, or
            the model returns an empty reply.
    """
    provider, model = _active_openai_target()
    client = provider._client(timeout=timeout)  # noqa: SLF001 - internal use
    try:
        res = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
        )
    except Exception as e:  # noqa: BLE001
        raise DescribeError(f"LLM call failed: {e!s}") from e
    try:
        content = _extract_reply_text(res)
    except (AttributeError, IndexError) as e:
        raise DescribeError(f"Unexpected LLM response: {e!s}") from e
    if not content:
        raise DescribeError(
            f"LLM returned an empty reply — the active model ({model}) "
            "may be misconfigured",
        )
    return content


async def analyze_scene(
    image_path: str | Path,
    question: str = "",
) -> dict:
    """Describe an image and extract structured objects via the active VLM.

    Returns a dict with keys ``summary`` (str) and ``objects`` (a list of
        {"name", "position", "state"} dicts).

    If the VLM returns empty or the JSON cannot be parsed, a best‑effort
    fallback is returned: summary from the raw text, empty objects list.
    """
    provider, model = _active_openai_target()
    path = Path(image_path)
    if not path.is_file():
        raise DescribeError(f"image not found: {path}")
    mime = mimetypes.guess_type(str(path))[0] or "image/jpeg"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    client = provider._client(timeout=60.0)  # noqa: SLF001 - internal use
    # Build prompt — optionally include a user focus question
    focus_line = ""
    if question and question.strip():
        focus_line = f"\n用户关注：{question.strip()}"
    prompt = _ANALYZE_PROMPT + focus_line
    try:
        res = await client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime};base64,{b64}",
                            },
                        },
                        {"type": "text", "text": prompt},
                    ],
                },
            ],
            max_tokens=500,
        )
    except Exception as e:  # noqa: BLE001
        raise DescribeError(f"VLM call failed: {e!s}") from e
    try:
        raw = _extract_reply_text(res)
    except (AttributeError, IndexError) as e:
        raise DescribeError(f"Unexpected VLM response: {e!s}") from e
    if not raw:
        raise DescribeError(
            "VLM returned an empty description — the active model "
            f"({model}) may not support image input",
        )
    # Try to extract a JSON object from the response.
    try:
        parsed = _repair_loads(raw)
        has_keys = isinstance(parsed, dict)
        has_keys = has_keys and "summary" in parsed and "objects" in parsed
        if has_keys:
            objs = parsed["objects"]
            normed = []
            for o in objs:
                if isinstance(o, dict):
                    normed.append(
                        {
                            "name": o.get("name", "unknown"),
                            "position": o.get("position", ""),
                            "state": o.get("state", ""),
                        }
                    )
            return {"summary": parsed.get("summary", raw), "objects": normed}
        # Fallback: treat whole raw as summary
        return {"summary": raw, "objects": []}
    except Exception:  # noqa: BLE001
        # If JSON parse fails, fall back to plain-text summary
        return {"summary": raw, "objects": []}
